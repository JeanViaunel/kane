"""The conversation: one inbound message in (WhatsApp, SMS, Telegram or the test page), ledger changes and replies out (§4, §5.1, §19).

Every message goes through three steps, so that what the seller said is never lost (§3.2):

  receive()   its own short transaction: admit the sender, store the raw message (deduplicated on the
              provider id, status 'received') and refresh the 24-hour window. Committed before anything else.
  prefetch    no transaction: the slow outside calls (the model, speech-to-text) are made here, so no
              database connection is held while they run.
  work        one transaction under the seller's advisory lock:
                1. rate limit (§16.4)
                2. signup steps for new sellers (§4.1)
                3. a pending yes/no or follow-up question, if one is open (one per seller; a new one replaces it)
                4. fixed commands (STOP, START, help, export, delete) without calling the model
                5. the parser's result (Claude Haiku, escalation, rules fallback), then the handler for its type.
                   A note with several entries, and any voice note that records something, is first read back
                   by meaning and saved on a typed yes (review.py).
              Replies are queued in this transaction and sent after commit.

If the work fails, its transaction rolls back, the stored message is marked 'parse_pending', the seller gets the
fixed "I got it, I'll record it shortly" sentence, and the retry job tries again (three times, then it gives up,
says so, and records the failure). A message left 'received' by a restart is picked up by the same job.
One sender is handled one message at a time, in arrival order; different senders are handled side by side.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import weakref
from dataclasses import dataclass, field
from datetime import time, timedelta
from typing import Any

from . import catalog as C
from . import access, channels, clock, ledger, questions, rates, report, review, smalltalk, smscode, stt, tools_flow, whatsapp
from .config import get_settings
from .db import advisory_key, fetchall, fetchone, fetchval, transaction
from .masking import Mask
from .export import delete_everything, new_export_url, new_token
from .normalize import currency_answer, UNIT_WORDS, money, norm_word, parse_clock, resolve_currency, to_htg
from .outbound import Outbox
from .parser import ParseContext, ParseOutcome, RulesOnlyParser, RunInfo, get_parser
from .rules_parser import NO, SKIP, YES, RulesParser, _prep, language_request
from .schema import PromptAnswer, Item, ParseResult, Question, Sale, entries_of

log = logging.getLogger("kane.conversation")

HIGH = 0.85      # store and reply (§9.4)
LOW = 0.60       # below this: raw only, ask to rephrase
SUMMARY_MIN = time(6, 30)
SUMMARY_MAX = time(21, 30)
PENDING_HOURS = {"clarify": 24, "amount_only": 12, "credit_who": 24, "credit_amount": 24, "customer_match": 24,
                 "language": 1, "dola_check": 24, "voice_confirm": 2, "note_review": 2, "delete_confirm": 0.25, "sale_pick": 1,
                 "payment_match": 24, "supplier_match": 24, "supplier_same": 24,
                 "signup_profile": 24 * 14, "signup_currency": 24 * 14, "signup_time": 24 * 14, "signup_consent": 24 * 14,
                 **tools_flow.PENDING_KINDS}


MAX_ATTEMPTS = 3            # retries of a message that could not be processed, before giving up
STALE_RECEIVED = timedelta(minutes=5)     # a message still 'received' after this long was cut off by a restart


@dataclass
class Prefetched:
    """What was fetched from outside before the work transaction opened. A handler uses a piece only when it is
    about to ask for exactly the same thing; otherwise it makes the call itself, as it always did."""
    text: str | None = None                  # the text the model read
    pending_kind: str | None = None          # ... while this question was open
    pending_question: str | None = None
    outcome: ParseOutcome | None = None      # the model's reading of that text
    used: bool = False                       # a handler took the reading (it is used once)
    audio_done: bool = False                 # the voice note was downloaded (audio may still be None)
    audio: bytes | None = None
    stt: Any = None                          # what the speech service answered, in that service's own shape
    stt_done: bool = False


@dataclass
class Received:
    """One inbound message after receive(): stored and committed (msg_id set), or turned away."""
    inb: whatsapp.Inbound
    box: Outbox
    seller_id: Any = None
    msg_id: Any = None
    seq: int | None = None


@dataclass
class Batch:
    """Several entries being saved from one note (review.py). While it is open, what the handlers say is collected
    into one reply, and the questions they would open are kept back: one is asked afterwards, the rest wait in line."""
    lines: list[str] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)       # {"kind", "payload"} with the question under "q"


@dataclass
class Turn:
    conn: Any
    seller: dict
    msg_id: Any
    text: str
    box: Outbox
    lex: dict[str, str] = field(default_factory=dict)
    pending: dict | None = None
    seq: int | None = None                   # the message's place in the log: history is what came before it
    pre: Prefetched | None = None
    batch: Batch | None = None
    queue: list[dict] = field(default_factory=list)          # questions waiting behind the open one (see set_pending)

    async def say(self, text: str) -> None:
        if self.batch is not None:
            self.batch.lines.append(text)
            return
        await self.box.queue(self.conn, self.seller, text)


# ---------------------------------------------------------------------------
# Entry points

_gates: "weakref.WeakValueDictionary[str, asyncio.Lock]" = weakref.WeakValueDictionary()


def _gate(sender: str) -> asyncio.Lock:
    """One message per sender at a time, in arrival order, inside this process. The advisory locks in the
    transactions keep the ledger safe across processes; this keeps the order while no transaction is open."""
    lock = _gates.get(sender)
    if lock is None:
        lock = _gates[sender] = asyncio.Lock()
    return lock


async def handle_inbound(inb: whatsapp.Inbound) -> list[str]:
    """Process one inbound message. Returns the reply texts (used by tests and the simulator)."""
    return await process(await receive(inb))


async def receive(inb: whatsapp.Inbound) -> Received:
    """Step 1, in its own transaction: admit the sender and store the raw message. Once this returns with a
    msg_id, the message is in the log whatever happens next. Raises only when the database can't be written:
    the caller must then leave the message with its channel so it is delivered again."""
    rec = Received(inb, Outbox(inb.channel))
    async with transaction() as conn:
        await conn.execute("select pg_advisory_xact_lock(%s)", (advisory_key("phone:" + inb.phone_e164),))
        seller = await fetchone(conn, "select * from sellers where phone_e164 = %s", (inb.phone_e164,))
        C.use(seller["language"] if seller else None)
        if seller is not None and seller["access"] == "blocked":
            return rec       # nothing stored, nothing sent
        if inb.channel == "sms" and not await smscode.verified(conn, inb.phone_e164):
            await _sms_unconfirmed(conn, inb, seller, rec.box)
            return rec       # nothing is processed for a number nobody has confirmed
        if seller is None:
            seller = await _admit(conn, inb, rec.box)
        if seller is None:
            return rec       # turned away: one polite line, no row
        await conn.execute("""insert into seller_channels (seller_id, channel, address, verified_at)
                              values (%s, %s, %s, %s) on conflict (channel, address) do update
                              set verified_at = coalesce(seller_channels.verified_at, excluded.verified_at)""",
                           (seller["id"], inb.channel, inb.phone_e164, clock.now()))
        row = await fetchone(conn, """
            insert into messages (seller_id, direction, channel, provider_message_id, kind, body, media_uri, status, created_at)
            values (%s, 'inbound', %s, %s, %s, %s, %s, 'received', %s)
            on conflict (channel, provider_message_id) do nothing returning id, seq""",
                             (seller["id"], inb.channel, inb.provider_message_id, inb.kind, inb.text, inb.media_id, clock.now()))
        if row is None:
            return rec       # duplicate delivery
        await conn.execute("""update seller_channels set last_inbound_at = %s
                              where seller_id = %s and channel = %s""", (clock.now(), seller["id"], inb.channel))
        rec.seller_id, rec.msg_id, rec.seq = seller["id"], row["id"], row["seq"]
    return rec


async def _sms_unconfirmed(conn, inb: whatsapp.Inbound, seller: dict | None, box: Outbox) -> None:
    """An SMS from a number that has not sent a code back yet (see smscode). The right code confirms the number.
    Anything else gets a code texted to the number. A seller's message is kept in the log as 'held' and is never
    processed, before or after the code: nothing tells her own message from a forged one sent "from" her number
    while it was unconfirmed. She is asked to send it again."""
    address = inb.phone_e164
    if smscode.looks_like_code(inb.text) and await smscode.check(conn, address, "link", inb.text):
        await smscode.mark_verified(conn, address)
        box.send_unlogged(address, C.t("sms_confirmed"))
        return
    if seller is None:
        if access.refused_too_often(address):
            return
        ok, why, _ = await access.admit(conn, inb.channel, address, inb.text)
        if not ok:                         # not someone Kanè would take anyway: the usual one line, no code
            access.note_refusal(address)
            await access.bump(conn, "signup_full" if why == "signup_full" else "turned_away")
            box.send_unlogged(address, C.t(why))
            return
    if seller:
        await conn.execute("""
            insert into messages (seller_id, direction, channel, provider_message_id, kind, body, media_uri, status, created_at)
            values (%s, 'inbound', 'sms', %s, %s, %s, %s, 'held', %s) on conflict (channel, provider_message_id) do nothing""",
                           (seller["id"], inb.provider_message_id, inb.kind, inb.text, inb.media_id, clock.now()))
    code = await smscode.issue(conn, address, "link")
    if code:
        box.send_unlogged(address, C.t("sms_code", code=code))


async def process(rec: Received) -> list[str]:
    """Steps 2 and 3 for a stored message, then send the replies. Never raises for a failure in the work itself:
    the message is parked for the retry job and the seller is told it is safe."""
    if rec.msg_id is not None:
        async with _gate(rec.inb.phone_e164):
            pre = None
            try:
                pre = await _prefetch(rec)
                await _work(rec, pre)
            except Exception as e:
                log.exception("failed to handle message %s: parked for retry", rec.msg_id)
                rec.box = Outbox(rec.inb.channel)       # what was queued went away with the rolled-back transaction
                await _park(rec, e, pre)
    await rec.box.flush()
    return rec.box.texts


async def _work(rec: Received, pre: Prefetched | None) -> None:
    inb = rec.inb
    async with transaction() as conn:
        await conn.execute("select pg_advisory_xact_lock(%s)", (advisory_key(f"seller:{rec.seller_id}"),))
        seller = await fetchone(conn, "select * from sellers where id = %s", (rec.seller_id,))
        if seller is None:
            return           # the notebook was deleted in the meantime
        C.use(seller["language"])
        turn = Turn(conn, seller, rec.msg_id, (inb.text or "").strip(), rec.box, seq=rec.seq, pre=pre)
        if await _rate_limited(turn):
            pass
        elif seller["access"] == "paused" and not await _allowed_while_paused(turn):
            await _paused(turn)
        else:
            await _route(turn, inb)
            await _ask_next(turn)
        if turn.pre and turn.pre.outcome and not turn.pre.used:      # fetched but not used: its cost still counts
            await _log_runs(turn, ParseOutcome(None, turn.pre.outcome.runs))
        await conn.execute("update messages set status = null where id = %s and status = 'received'", (rec.msg_id,))


async def _park(rec: Received, error: Exception, pre: Prefetched | None = None) -> None:
    """The work failed and rolled back. The raw message is already stored: hand it to the retry job, record the
    failure, and tell the seller once that the message is safe."""
    async with transaction() as conn:
        await conn.execute("select pg_advisory_xact_lock(%s)", (advisory_key(f"seller:{rec.seller_id}"),))
        seller = await fetchone(conn, "select * from sellers where id = %s", (rec.seller_id,))
        if seller is None:
            return
        C.use(seller["language"])
        await conn.execute("update messages set status = 'parse_pending' where id = %s and status = 'received'", (rec.msg_id,))
        await conn.execute("insert into job_failures (job, key, error, created_at) values ('inbound', %s, %s, %s)",
                           (str(rec.msg_id), type(error).__name__, clock.now()))
        turn = Turn(conn, seller, rec.msg_id, (rec.inb.text or "").strip(), rec.box, seq=rec.seq)
        if pre and pre.outcome:
            await _log_runs(turn, ParseOutcome(None, pre.outcome.runs))
        await _say_processing_later(turn)


async def _say_processing_later(turn: Turn) -> None:
    """The fixed "I got it" sentence, at most once in 15 minutes."""
    recent = await fetchval(turn.conn, """select count(*) from messages where seller_id=%s and direction='outbound'
                                          and body=%s and created_at > %s""",
                            (turn.seller["id"], C.t("processing_later"), clock.now() - timedelta(minutes=15)))
    if not recent:
        await turn.say(C.t("processing_later"))


async def _prefetch(rec: Received) -> Prefetched | None:
    """Step 2: make the slow outside calls before the work transaction opens. A short read-only transaction
    decides what the handlers are going to ask for; the calls themselves run with no connection held.
    Returns None when there is nothing worth fetching: the handlers then do everything themselves."""
    inb = rec.inb
    if inb.kind in ("image", "other"):
        return None
    s = get_settings()
    async with transaction() as conn:
        seller = await fetchone(conn, "select * from sellers where id = %s", (rec.seller_id,))
        if seller is None or seller["access"] != "ok" or seller["status"] == "pending":
            return None
        C.use(seller["language"])
        turn = Turn(conn, seller, rec.msg_id, (inb.text or "").strip(), rec.box, seq=rec.seq)
        if await _over_rate_limit(turn):
            return None
        turn.lex = await ledger.load_lexicon(conn, seller["id"])
        turn.pending = p = await get_pending(conn, seller["id"])
        kind = p["kind"] if p else None
        if inb.kind != "audio" and kind == review.KIND and review.settles(turn, turn.text):
            return None                      # yes, no, a line number, an amount: read without the model
        if inb.kind == "audio":
            if not stt.enabled() or not inb.media_id:
                return None
            mode = "openai" if stt.openai() else "english" if stt.english_only() else "assemblyai"
            parser = await _parser(turn)
            budget_spent = isinstance(parser, RulesOnlyParser) and s.parser_mode != "rules"
            if mode != "assemblyai" and (budget_spent or mode == "openai" and kind == "delete_confirm"):
                return None
            names = [n["name_raw"] for n in await _known_names(turn)] if mode == "openai" else []
            ctx = await _context(turn)
        else:
            text = turn.text
            if not text or len(text) > s.max_message_chars:
                return None
            if kind != "delete_confirm" and language_request(text):
                return None
            if kind == "delete_confirm" or kind in tools_flow.PENDING_KINDS:
                return None
            if _answers_without_model(turn, text):
                return None
            parser = await _parser(turn)
            if isinstance(parser, RulesOnlyParser):
                return None                  # free and instant: nothing to gain
            ctx = await _context(turn)
    if inb.kind != "audio":
        return Prefetched(text=text, pending_kind=ctx.pending_kind, pending_question=ctx.pending_question,
                          outcome=await parser.parse(text, ctx))
    pre = Prefetched(audio_done=True, audio=await channels.download_media(inb.channel, inb.media_id))
    if not pre.audio:
        return pre
    if mode == "assemblyai":
        pre.stt, pre.stt_done = await stt.transcribe(pre.audio), True
        return pre
    pre.stt = await (stt.transcribe_openai if mode == "openai" else stt.transcribe_english)(pre.audio)
    pre.stt_done = True
    heard = pre.stt[0]
    if heard is not None and len(heard) <= s.max_message_chars:
        heard = stt.known_names(heard, names) if mode == "openai" else heard
        pre.text, pre.pending_kind, pre.pending_question = heard, ctx.pending_kind, ctx.pending_question
        pre.outcome = await parser.parse(heard, ctx)
    return pre


def _take_prefetched(turn: Turn, text: str, ctx: ParseContext) -> ParseOutcome | None:
    """The model's reading fetched ahead, if it is of this very text under this very question. Used once."""
    pre = turn.pre
    if pre and pre.outcome and not pre.used and pre.text == text and pre.pending_kind == ctx.pending_kind \
            and pre.pending_question == ctx.pending_question:
        pre.used = True
        return pre.outcome
    return None


async def _parse(turn: Turn, text: str) -> ParseOutcome:
    """The model's reading of this text: the one fetched ahead when there is one, else a call now."""
    ctx = await _context(turn)
    return _take_prefetched(turn, text, ctx) or await (await _parser(turn)).parse(text, ctx)


async def retry_pending_parses() -> int:
    """Scheduler job (§19): messages that could not be processed are tried again, MAX_ATTEMPTS times at most.
    That covers messages stored while the model was down, messages parked after an error, and messages a
    restart cut off. One message failing never stops the others."""
    now = clock.now()
    async with transaction() as conn:
        rows = await fetchall(conn, """select id, seller_id from messages where direction='inbound'
                                       and (status = 'parse_pending' and created_at < %s
                                            or status = 'received' and created_at < %s)
                                       order by seq limit 20""",
                              (now - timedelta(minutes=1), now - STALE_RECEIVED))
    n = 0
    for r in rows:
        try:
            n += await _retry_one(r["id"], r["seller_id"])
        except Exception as e:
            log.exception("retry of message %s failed", r["id"])
            await _record_failure("parse_retry", str(r["id"]), type(e).__name__)
    return n


async def _record_failure(job: str, key: str | None, error: str) -> None:
    try:
        async with transaction() as conn:
            await conn.execute("insert into job_failures (job, key, error, created_at) values (%s,%s,%s,%s)",
                               (job, key, error[:300], clock.now()))
    except Exception:
        log.exception("could not record the failure of %s", job)


async def _retry_one(message_id, seller_id) -> int:
    # Count the try first, in its own transaction: a message that fails every time still reaches the limit.
    async with transaction() as conn:
        counted = await fetchone(conn, """update messages set attempts = attempts + 1 where id = %s
                                          and status in ('parse_pending', 'received')
                                          returning attempts, (select phone_e164 from sellers where id = %s) as phone""",
                                 (message_id, seller_id))
    if not counted:
        return 0
    box = Outbox()
    async with _gate(counted["phone"] or str(seller_id)):
        async with transaction() as conn:
            await conn.execute("select pg_advisory_xact_lock(%s)", (advisory_key(f"seller:{seller_id}"),))
            msg = await fetchone(conn, """select * from messages where id = %s and status in ('parse_pending', 'received')
                                          for update""", (message_id,))
            seller = await fetchone(conn, "select * from sellers where id = %s", (seller_id,))
            if not msg or not seller:
                return 0
            box.channel = msg["channel"]
            C.use(seller["language"])
            turn = Turn(conn, seller, message_id, (msg["transcript"] or msg["body"] or "").strip(), box, seq=msg["seq"])
            turn.lex = await ledger.load_lexicon(conn, seller["id"])
            await _load_pending(turn)
            await conn.execute("update messages set status = null where id = %s", (message_id,))
            if counted["attempts"] > MAX_ATTEMPTS:
                await conn.execute("update messages set status = 'parse_failed' where id = %s", (message_id,))
                await conn.execute("""insert into job_failures (job, key, error, created_at)
                                      values ('parse_retry', %s, %s, %s)""",
                                   (str(message_id), f"gave up after {MAX_ATTEMPTS} tries", clock.now()))
                await turn.say(C.t("rephrase"))
            elif msg["kind"] == "audio" and not msg["transcript"]:
                await turn.say(C.t("voice_unclear"))       # the note itself is gone from this run: ask for it again
            elif msg["kind"] == "image":
                await turn.say(C.t("photo"))
            elif not (seller["status"] == "pending" and await _signup(turn)):
                await _process_text(turn, retry=True)
            await _ask_next(turn)
    await box.flush()
    return 1


async def _admit(conn, inb: whatsapp.Inbound, box: Outbox) -> dict | None:
    """Someone Kanè doesn't know yet. Turned-away people leave no row: one polite line and a count."""
    if access.refused_too_often(inb.phone_e164):
        return None          # turned away several times this hour already: no answer, and no further try at a code
    ok, why, code = await access.admit(conn, inb.channel, inb.phone_e164, inb.text)
    if ok and code is not None and not await access.use_code(conn, code["code"]):
        ok, why = False, "code_not_valid"
    if not ok:
        access.note_refusal(inb.phone_e164)
        await access.bump(conn, "signup_full" if why == "signup_full" else "turned_away")
        box.send_unlogged(inb.phone_e164, C.t(why))
        return None
    return await fetchone(conn, """insert into sellers (phone_e164, created_at, source, invite_code) values (%s,%s,%s,%s)
                                   on conflict (phone_e164) do nothing returning *""",
                          (inb.phone_e164, clock.now(), why, code["code"] if code else None))


PAUSE_ALLOWED = {"stop", "start", "export", "delete_all"}


async def _allowed_while_paused(turn: Turn) -> bool:
    """A paused seller can still stop messages, get their data or delete it."""
    if turn.pending is None:
        await _load_pending(turn)
    if turn.pending and turn.pending["kind"] == "delete_confirm":
        return True
    r = RulesParser({}).parse(turn.text)
    return r.type == "settings" and r.settings is not None and r.settings.action in PAUSE_ALLOWED


async def _paused(turn: Turn) -> None:
    await turn.conn.execute("update messages set status='paused' where id=%s", (turn.msg_id,))
    last = turn.seller["paused_notice_at"]
    if last is None or clock.now() - last > timedelta(hours=24):
        await turn.conn.execute("update sellers set paused_notice_at=%s where id=%s", (clock.now(), turn.seller["id"]))
        await turn.say(C.t("paused"))


# ---------------------------------------------------------------------------
# Plumbing

async def _inbound_counts(turn: Turn) -> tuple[int, int]:
    now = clock.now()
    per_min = await fetchval(turn.conn, """select count(*) from messages where seller_id=%s and direction='inbound'
                                           and created_at > %s""", (turn.seller["id"], now - timedelta(minutes=1)))
    per_day = await fetchval(turn.conn, """select count(*) from messages where seller_id=%s and direction='inbound'
                                           and created_at > %s""", (turn.seller["id"], now - timedelta(days=1)))
    return per_min, per_day


async def _over_rate_limit(turn: Turn) -> bool:
    s = get_settings()
    per_min, per_day = await _inbound_counts(turn)
    return per_min > s.rate_limit_per_minute or per_day > s.rate_limit_per_day


async def _rate_limited(turn: Turn) -> bool:
    s = get_settings()
    per_min, per_day = await _inbound_counts(turn)
    if per_min > s.rate_limit_per_minute or per_day > s.rate_limit_per_day:
        await turn.conn.execute("update messages set status='rate_limited' where id=%s", (turn.msg_id,))
        if per_min == s.rate_limit_per_minute + 1 or per_day == s.rate_limit_per_day + 1:
            await turn.say(C.t("rate_limited"))
        return True
    return False


async def get_pending(conn, seller_id) -> dict | None:
    return await fetchone(conn, "select * from pending_prompts where seller_id=%s and expires_at > %s",
                          (seller_id, clock.now()))


async def _load_pending(turn: Turn) -> None:
    """The open question, and the questions waiting behind it."""
    turn.pending = await get_pending(turn.conn, turn.seller["id"])
    turn.queue = list((turn.pending["payload"] or {}).get("_next") or []) if turn.pending else []


async def set_pending(turn: Turn, kind: str, payload: dict, question: str | None = None) -> None:
    """Open a question. One is open per seller. Questions that wait behind it (asked while several entries of one
    note were saved) travel inside it under "_next", so they are not lost when it is asked again or answered."""
    payload = dict(payload)
    if question:
        payload["q"] = question
    if turn.batch is not None:               # saving several entries: kept back, see Batch
        turn.batch.questions.append({"kind": kind, "payload": payload})
        turn.pending = {"kind": kind, "payload": payload}
        return
    if turn.queue and "_next" not in payload:
        payload["_next"] = turn.queue
    hours = PENDING_HOURS.get(kind, 24)
    await turn.conn.execute("""
        insert into pending_prompts (seller_id, kind, payload, expires_at, created_at) values (%s,%s,%s,%s,%s)
        on conflict (seller_id) do update set kind=excluded.kind, payload=excluded.payload,
            expires_at=excluded.expires_at, created_at=excluded.created_at""",
                            (turn.seller["id"], kind, json.dumps(payload, default=str),
                             clock.now() + timedelta(hours=hours), clock.now()))
    turn.pending = {"kind": kind, "payload": payload}


async def clear_pending(turn: Turn) -> None:
    if turn.batch is None:
        await turn.conn.execute("delete from pending_prompts where seller_id=%s", (turn.seller["id"],))
    turn.pending = None


async def ask(turn: Turn, kind: str, payload: dict, text: str) -> None:
    await set_pending(turn, kind, payload, text)
    if turn.batch is None:                   # while a batch is open the question waits its turn; it is said then
        await turn.say(text)


async def _ask_next(turn: Turn) -> None:
    """The open question was answered or set aside: ask the next one that was waiting, if any."""
    if turn.pending is not None or not turn.queue or turn.batch is not None:
        return
    nxt, turn.queue = turn.queue[0], turn.queue[1:]
    payload = {k: v for k, v in (nxt.get("payload") or {}).items() if k != "_next"}
    await set_pending(turn, nxt["kind"], payload)
    if payload.get("q"):
        await turn.say(payload["q"])


async def _reload_seller(turn: Turn) -> None:
    turn.seller = await fetchone(turn.conn, "select * from sellers where id=%s", (turn.seller["id"],))


async def _log_runs(turn: Turn, outcome: ParseOutcome) -> None:
    for r in outcome.runs:
        await turn.conn.execute("""
            insert into parse_runs (seller_id, message_id, parser, prompt_version, output, error, input_tokens,
                                    output_tokens, cache_read_tokens, latency_ms, cost_usd_estimate, created_at)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                                (turn.seller["id"], turn.msg_id, r.parser, r.prompt_version,
                                 json.dumps(r.output, default=str) if r.output is not None else None, r.error,
                                 r.input_tokens, r.output_tokens, r.cache_read_tokens, r.latency_ms, r.cost_usd,
                                 clock.now()))


def _short(text: str) -> str:
    return norm_word(text).strip(" .!?")


# Polite words that are not an answer: they leave the open question for later instead of asking it again.
_NOT_AN_ANSWER = {"mesi", "mesi anpil", "merci", "thanks", "thank you", "ok mesi", "bonjou", "bonswa", "hello", "hi",
                  "salut", "bonjour", "bonsoir"}


def _yes(text: str) -> bool:
    return _short(text) in YES


def _no(text: str) -> bool:
    return _short(text) in NO


# ---------------------------------------------------------------------------
# Routing

async def _route(turn: Turn, inb: whatsapp.Inbound) -> None:
    turn.lex = await ledger.load_lexicon(turn.conn, turn.seller["id"])
    await _load_pending(turn)
    if inb.kind == "image":
        await turn.say(C.t("photo"))
        return
    if inb.kind == "other":
        await turn.say(C.t("other_reply"))
        return
    if inb.kind == "audio":
        await _voice(turn, inb)
        return
    if len(turn.text) > get_settings().max_message_chars:
        await turn.say(C.t("too_long"))
        return
    if not (turn.pending and turn.pending["kind"] == "delete_confirm"):
        wanted = language_request(turn.text)
        if wanted and await _language(turn, None if wanted == "ask" else wanted):
            return
    if turn.seller["status"] == "pending":
        if await _signup(turn):
            return
    await _process_text(turn)


async def _voice(turn: Turn, inb: whatsapp.Inbound) -> None:
    if not stt.enabled():
        await turn.say(C.t("voice_off"))
        return
    if turn.seller["status"] == "pending":
        await turn.say(C.t("voice_signup"))        # names and times are typed; the open question stays
        return
    pre = turn.pre
    if pre and pre.audio_done:
        audio = pre.audio
    else:
        audio = await channels.download_media(inb.channel, inb.media_id) if inb.media_id else None
    if stt.openai():
        await _voice_openai(turn, audio)
        return
    if stt.english_only():
        await _voice_english(turn, audio)
        return
    if pre and pre.stt_done:
        result = pre.stt
    else:
        result = await stt.transcribe(audio) if audio else None
    if not result or not result[0]:
        await turn.say(C.t("voice_off"))
        return
    transcript, conf = result
    await turn.conn.execute("update messages set transcript=%s, stt_confidence=%s where id=%s",
                            (transcript, conf, turn.msg_id))
    if _typed_only(turn, transcript):
        await turn.say(C.t("voice_type_yes"))
        return
    heard = await _parse(turn, transcript)
    await _log_runs(turn, heard)
    await _confirm_heard(turn, transcript, heard.result)


def _typed_only(turn: Turn, text: str) -> bool:
    """A spoken yes, no or line number to a read-back is not taken: a noisy clip can come out as "wi"."""
    p = turn.pending
    return bool(p) and p["kind"] in ("voice_confirm", review.KIND) and (
        _yes(text) or _no(text) or _short(text).isdigit())


def _resume(turn: Turn) -> dict | None:
    """The question that was open when a voice note came in. It is kept inside the read-back and put back when
    the seller answers it. An open read-back of entries is kept the same way: it is a draft, never dropped."""
    p = turn.pending
    if not p:
        return None
    if p["kind"] == "voice_confirm":
        return (p["payload"] or {}).get("resume")
    return {"kind": p["kind"], "payload": {k: v for k, v in (p["payload"] or {}).items() if k != "_next"}}


def _answers_open_question(turn: Turn, text: str, r: ParseResult | None) -> bool:
    """True when the words answer the question that is open: "100 goud" to "how much is it?", "40" to "how many
    mamit in a sack?". Such a note is read back as heard and goes to its question on a typed yes. A note that
    reports goods, or several things, is never an answer: it is said back by its meaning like any other."""
    resume = _resume(turn)
    if not resume or r is not None and r.type == "multi":
        return False
    shown, turn.pending = turn.pending, resume
    try:
        if _answers_without_model(turn, text):
            return True
    finally:
        turn.pending = shown
    if resume["kind"] in tools_flow.PENDING_KINDS:
        found = entries_of(r) if r is not None else []
        return all(e.sale is not None and not e.sale.items for e in found)       # a bare amount, or no entry at all
    return False


async def _confirm_heard(turn: Turn, text: str, r: ParseResult | None) -> None:
    """A voice note that would record something: say what was understood and wait for a typed yes. Nothing a
    voice note says is saved before that: speech recognition for Kreyòl is the least proven part.

    - What Kanè read as entries (sales, purchases, payments) is read back by its meaning, one line per entry, and
      a part that is unclear gets one question about that part (review.py). The words are not repeated.
    - A reading too unsure to state is not dressed up as one: she sees what was heard and is asked to say it again.
    - Everything else (an answer to an open question, a correction, a command) is read back as heard: the words
      are short and they are the meaning."""
    answers = r is not None and r.type == "prompt_answer" or _answers_open_question(turn, text, r)
    if r is not None and not answers and entries_of(r):
        if r.confidence < LOW:
            await turn.say(C.t("voice_heard", transcript=text) + "\n" + C.t("rephrase"))
            return
        await review.start(turn, r, heard=text)
        return
    await _read_back(turn, text, None if answers else r)


async def _read_back(turn: Turn, text: str, parsed: ParseResult | None = None) -> None:
    """Show the words that were heard and wait for a typed yes: for an answer to an open question, a correction
    or a command by voice, and when no reading could be made (the model is down).

    - A spoken yes or no to a read-back is not taken: the seller types it.
    - A spoken answer to an open question (an amount, a name, a yes) is read back like anything else. The question
      is kept inside the read-back and put back when the seller answers, so a typed yes then counts as if she had
      typed what was heard, and a no asks the question again.
    - `parsed` is what the words were read as: on yes, that reading is carried out, unless the words answer the
      open question."""
    if _typed_only(turn, text):
        await turn.say(C.t("voice_type_yes"))
        return
    payload = {"msg_id": str(turn.msg_id), "transcript": text}
    if parsed is not None:
        payload["parsed"] = parsed.model_dump(mode="json")
    resume = _resume(turn)
    if resume:
        payload["resume"] = resume
    await ask(turn, "voice_confirm", payload, C.t("voice_readback", transcript=text))


async def _known_names(turn: Turn) -> list[dict]:
    return await fetchall(turn.conn, """select name_raw from customers where seller_id=%s
                                        union select name_raw from suppliers where seller_id=%s""",
                          (turn.seller["id"], turn.seller["id"]))


async def _transcribed(turn: Turn, audio: bytes | None, service) -> tuple[str | None, float]:
    """(text, cost) from the speech service: the answer fetched ahead when there is one, else a call now."""
    if not audio:
        return None, 0.0
    if turn.pre and turn.pre.stt_done:
        return turn.pre.stt
    return await service(audio)


async def _voice_openai(turn: Turn, audio: bytes | None) -> None:
    """Kreyòl, French or English. Anything that would record or change something is confirmed first, an answer to
    Kanè's own question included: entries by their meaning, the rest as heard (_confirm_heard). Questions and small
    talk are answered right away, after showing what was heard."""
    if turn.pending and turn.pending["kind"] == "delete_confirm":
        await turn.say(C.t("voice_type_this"))      # deleting everything is never done by ear
        return
    if isinstance(await _parser(turn), RulesOnlyParser) and get_settings().parser_mode != "rules":
        await turn.say(C.t("voice_later"))          # today's model budget is spent
        return
    if stt.too_long_for_openai(audio):
        await turn.say(C.t("voice_too_long"))       # said as it is, so she does not send the same long note again
        return
    text, cost = await _transcribed(turn, audio, stt.transcribe_openai)
    if text is None or len(text) > get_settings().max_message_chars:
        await _log_runs(turn, ParseOutcome(None, [RunInfo(parser="openai-asr", prompt_version="asr", cost_usd=cost)]))
        await turn.say(C.t("voice_unclear"))
        return
    text = stt.known_names(text, [n["name_raw"] for n in await _known_names(turn)])
    await turn.conn.execute("update messages set transcript=%s where id=%s", (text, turn.msg_id))
    heard = await _parse(turn, text)
    await _log_runs(turn, ParseOutcome(None, [RunInfo(parser="openai-asr", prompt_version="asr", cost_usd=cost), *heard.runs]))
    r = heard.result
    by_rules = bool(heard.runs) and heard.runs[-1].parser == "rules" and get_settings().parser_mode != "rules"
    if by_rules and len(text.split()) > 25:
        await turn.say(C.t("voice_split", transcript=text))   # the AI gave up and the backup reader can't do a story
        return
    if r is not None and r.type in ("question", "help", "other"):
        await turn.say(C.t("voice_heard", transcript=text))
        turn.text = text
        await _dispatch(turn, r)
        return
    # On "yes", entries are saved from this reading (a second one could differ); an answer goes back to its question.
    # A guess from the backup reader is not kept: it gets the heard words back, and "yes" then reads the note again.
    if by_rules:
        await _read_back(turn, text, None)
        return
    await _confirm_heard(turn, text, r)


async def _voice_english(turn: Turn, audio: bytes | None) -> None:
    """Nothing is stored until the seller confirms what was heard. Kreyòl comes out as nonsense, so a note that
    doesn't read as business is answered with "please speak English" instead of being read back."""
    if isinstance(await _parser(turn), RulesOnlyParser) and get_settings().parser_mode != "rules":
        await turn.say(C.t("voice_off"))            # today's model budget is spent
        return
    text, cost = await _transcribed(turn, audio, stt.transcribe_english)
    if text is None or len(text) > get_settings().max_message_chars:
        await turn.say(C.t("voice_english"))
        return
    await turn.conn.execute("update messages set transcript=%s where id=%s", (text, turn.msg_id))
    heard = await _parse(turn, text)
    await _log_runs(turn, ParseOutcome(None, [RunInfo(parser="deepseek-asr", prompt_version="asr", cost_usd=cost), *heard.runs]))
    r = heard.result
    if r is None or r.type == "other" or r.confidence < LOW:
        await turn.say(C.t("voice_english"))
        return
    await _confirm_heard(turn, text, r)


# ---------------------------------------------------------------------------
# Signup (§4.1). No PIN in the first version.

NAME_PREFIX = re.compile(r"^(mwen rele|m rele|mrele|non m se|non mwen se|my name is|i am|i'm|je m'appelle|je suis|se)\s+", re.I)


def _split_profile(text: str) -> tuple[str, str | None]:
    t = text.strip()
    parts = re.split(r"[,.\n;]|\b(?:e|epi|and|m vann|mwen vann|i sell|je vends)\b", t, maxsplit=1)
    name = NAME_PREFIX.sub("", parts[0].strip()).strip()
    name = " ".join(name.split()[:3]) or t[:30]
    business = t[len(parts[0]):].strip(" ,.;\n") or None
    return name[:40], (business[:120] if business else None)


def _could_be_name(text: str) -> bool:
    """The name goes into summaries and reminders: no questions, commands, links or essays."""
    if len(text) > 160 or re.search(r"[?<>{}]|https?:|www\.", text) or not re.search(r"[^\W\d_]", text):
        return False
    return RulesParser({}).parse(text).type not in ("question", "settings", "help", "void", "prompt_answer")


async def _signup(turn: Turn) -> bool:
    """Returns True when the message was used by a signup step."""
    p = turn.pending
    kind = p["kind"] if p else None
    if kind is None and not await fetchval(turn.conn, "select count(*) from pending_prompts where seller_id=%s",
                                           (turn.seller["id"],)):
        if turn.seller["display_name"] is None:
            await ask(turn, "signup_profile", {}, C.t("welcome" if turn.box.channel == "whatsapp" else "welcome_other"))
            return True
    text = turn.text
    if kind == "signup_profile":
        if not _could_be_name(text):
            await ask(turn, "signup_profile", {}, C.t("ask_name"))
            return True
        name, business = _split_profile(text)
        await turn.conn.execute("update sellers set display_name=%s, business_type=%s where id=%s",
                                (name, business, turn.seller["id"]))
        await _reload_seller(turn)
        await ask(turn, "signup_currency", {}, C.t("ask_currency", name=name))
        return True
    if kind in ("signup_currency", "signup_time", "signup_consent"):
        if await _maybe_sale_during_signup(turn, kind):
            return True
    if kind == "signup_currency":
        cur = _currency_answer(text)
        if cur is None:
            await ask(turn, "signup_currency", {}, C.t("ask_currency", name=turn.seller["display_name"] or ""))
            return True
        await turn.conn.execute("update sellers set currency_default=%s, dola_means=%s where id=%s",
                                (cur, None if cur == "HTG" else cur, turn.seller["id"]))
        await _reload_seller(turn)
        await ask(turn, "signup_time", {}, C.t("ask_summary_time"))
        return True
    if kind == "signup_time":
        pt = parse_clock(text, prefer_evening=True)
        tries = int((p["payload"] or {}).get("tries", 0))
        if pt is None and tries == 0:
            await ask(turn, "signup_time", {"tries": 1}, C.t("ask_summary_time"))
            return True
        chosen, note = _clamp_time(pt.as_time() if pt else time(19, 0))
        await turn.conn.execute("update sellers set summary_time=%s where id=%s", (chosen, turn.seller["id"]))
        await _reload_seller(turn)
        if note or pt is None:
            await turn.say(C.t("summary_time_bad", time=_hhmm(chosen)))
        await ask(turn, "signup_consent", {}, C.t("ask_consent"))
        return True
    if kind == "signup_consent":
        if not (_yes(text) or _no(text)):
            await ask(turn, "signup_consent", {}, C.t("ask_consent"))
            return True
        await turn.conn.execute("""update sellers set training_consent=%s, status='active', activated_at=%s,
                                   opt_in_at=%s, opt_in_message_id=%s where id=%s""",
                                (_yes(text), clock.now(), clock.now(), turn.msg_id, turn.seller["id"]))
        await _reload_seller(turn)
        await clear_pending(turn)
        await turn.say(C.t("ready", time=_hhmm(turn.seller["summary_time"])) + "\n\n" + C.t("privacy_line"))
        return True
    return False


SIGNUP_QUESTIONS = {"signup_currency": "ask_currency", "signup_time": "ask_summary_time", "signup_consent": "ask_consent"}


async def _language(turn: Turn, code: str | None) -> bool:
    """Switch to this language, or ask which one. False = let the message go on (a new seller's first message)."""
    step = turn.pending if turn.pending and turn.pending["kind"].startswith("signup_") else None
    if code is None:
        if step or turn.seller["status"] == "pending":
            await turn.say(C.t("language_ask"))     # the sign-up question stays open
        else:
            await ask(turn, "language", {}, C.t("language_ask"))
        return True
    await turn.conn.execute("update sellers set language=%s where id=%s", (code, turn.seller["id"]))
    await _reload_seller(turn)
    C.use(code)
    if step:
        key = SIGNUP_QUESTIONS.get(step["kind"], "welcome" if turn.box.channel == "whatsapp" else "welcome_other")
        payload = {k: v for k, v in (step["payload"] or {}).items() if k != "q"}
        await turn.say(C.t("language_set"))
        await ask(turn, step["kind"], payload, C.t(key, name=turn.seller["display_name"] or ""))
        return True
    if turn.seller["status"] == "pending":
        return False
    if turn.pending and turn.pending["kind"] == "language":
        await clear_pending(turn)
    await turn.say(C.t("language_set"))
    return True


async def _maybe_sale_during_signup(turn: Turn, kind: str) -> bool:
    """A seller who starts logging before finishing signup keeps the sale; we re-ask the step (§4.1)."""
    if not re.search(r"\d", turn.text) or parse_clock(turn.text) and kind == "signup_time" and len(turn.text) < 12:
        return False
    r = RulesParser(turn.lex).parse(turn.text)
    if r.type not in ("sale", "return") or r.confidence < HIGH:
        return False
    outcome = await _parse(turn, turn.text)
    await _log_runs(turn, outcome)
    res = outcome.result or r
    if res.type not in ("sale", "return") or res.confidence < HIGH:
        return False
    rbs = []
    for sale in res.sales:
        rec = await ledger.record_sale(turn.conn, turn.seller, turn.msg_id, sale, res.type, res.confidence)
        rbs.append(rec.readback)
    q = turn.pending["payload"].get("q") or C.t("ask_consent")
    await turn.say(C.t("signup_reask", readback="; ".join(rbs)))
    await ask(turn, kind, turn.pending["payload"], q)
    return True


def _currency_answer(text: str) -> str | None:
    n = norm_word(text)
    if re.search(r"\b(ameriken|meriken|usd|us|vet|american)\b", n):
        return "USD"
    if re.search(r"\b(dola|dollar|dollars)\b", n):
        return "HTD"
    if re.search(r"\b(goud|gourde|gourdes|htg|g)\b", n) or n.strip() == "1":
        return "HTG"
    if n.strip() == "2":
        return "HTD"
    return None


def _clamp_time(t: time) -> tuple[time, bool]:
    if t < SUMMARY_MIN:
        return SUMMARY_MIN, True
    if t > SUMMARY_MAX:
        return SUMMARY_MAX, True
    return t, False


def _hhmm(t: time) -> str:
    return f"{t.hour}:{t.minute:02d}" if t.minute else f"{t.hour}{C.word(('è', ':00', 'h'))}"


# ---------------------------------------------------------------------------
# Parsing and dispatch

async def _context(turn: Turn) -> ParseContext:
    return ParseContext(
        pending_kind=turn.pending["kind"] if turn.pending else None,
        pending_question=_open_question(turn.pending),
        seller_aliases=await ledger.seller_aliases(turn.conn, turn.seller["id"]),
        price_book=await ledger.price_book(turn.conn, turn.seller["id"]),
        known=turn.lex,
        history=[("Seller" if h["direction"] == "inbound" else "Kanè", " ".join(h["body"].split())[:200])
                 for h in await _recent(turn, 6, 2)],
        names=await _names(turn),
    )


def _open_question(pending: dict | None) -> str | None:
    """The open question as the model is shown it. For a read-back of entries, the lines come with it: the
    question alone ("Line 2: how much?") does not say what the lines are."""
    if not pending:
        return None
    payload = pending["payload"] or {}
    q, lines = payload.get("q"), payload.get("lines")
    if pending["kind"] == review.KIND and lines and lines not in (q or ""):
        return C.t("review_so_far", lines=lines) + ("\n" + q if q else "")
    return q


async def _names(turn: Turn) -> list[tuple[str, str]]:
    """Every name in this seller's notebook, hers included: what must not go to a model provider as written."""
    rows = await fetchall(turn.conn, """select 'customer' as kind, name_raw from customers where seller_id = %s
                                        union all select 'supplier', name_raw from suppliers where seller_id = %s""",
                          (turn.seller["id"], turn.seller["id"]))
    own = [("seller", turn.seller["display_name"])] if turn.seller.get("display_name") else []
    return own + [(r["kind"], r["name_raw"]) for r in rows]


async def _recent(turn: Turn, n: int, hours: int) -> list[dict]:
    """The last n messages before this one, oldest first. Links are cut: they open the seller's data."""
    rows = await fetchall(turn.conn, """select direction, coalesce(transcript, body) as body from messages
        where seller_id=%s and id <> %s and (%s::bigint is null or seq < %s) and created_at > %s
        and coalesce(transcript, body, '') <> '' order by seq desc limit %s""",
                          (turn.seller["id"], turn.msg_id, turn.seq, turn.seq, clock.now() - timedelta(hours=hours), n))
    return [{"direction": r["direction"], "body": re.sub(r"https?://\S+", "[link]", r["body"])} for r in reversed(rows)]


async def _parser(turn: Turn) -> Any:
    """The configured parser, or the free rules parser when the admin switched it on, this seller is past
    today's model spend cap (SELLER_DAILY_SPEND_CAP_USD), or today's model budget for everyone is spent
    (DAILY_LLM_BUDGET_USD). Days are counted in Haiti time."""
    p = get_parser()
    if isinstance(p, RulesOnlyParser):
        return p
    if await access.rules_only(turn.conn):
        return RulesOnlyParser()
    start, _ = access.day_bounds(access.local_day())
    spent = await fetchval(turn.conn, """select coalesce(sum(cost_usd_estimate), 0) from parse_runs
                                         where seller_id=%s and created_at >= %s""", (turn.seller["id"], start))
    if float(spent) >= get_settings().seller_daily_spend_cap_usd:
        return RulesOnlyParser()
    budget = get_settings().daily_llm_budget_usd
    if budget:
        total = await fetchval(turn.conn, "select coalesce(sum(cost_usd_estimate), 0) from parse_runs where created_at >= %s", (start,))
        if float(total) >= budget:
            log.warning("daily model budget of $%s is spent: using the rules parser", budget)
            return RulesOnlyParser()
    return p


async def _process_text(turn: Turn, retry: bool = False) -> None:
    text = turn.text
    if not text:
        await turn.say(C.t("other_reply"))
        return
    p = turn.pending
    # Delete confirmation is matched exactly, never by the model (§4.7).
    if p and p["kind"] == "delete_confirm":
        if await _delete_step(turn):
            return
    # Number answers to "How much is it?"
    if p and p["kind"] == "credit_amount":
        m = _credit_amount_answer(text)
        if m:
            await _answer_credit_amount(turn, float(m.group(1).replace(",", ".")), m.group(2).strip() or None)
            return
    # "Which sale?" is answered with its number ("1" and "2" would otherwise read as yes and no).
    pick = _pick_number(turn, text)
    if pick:
        await _answer_sale_pick(turn, pick)
        return
    # Answers to a read-back of entries: yes, no, the number of a line, or the answer to its one question.
    if p and p["kind"] == review.KIND and await review.answer(turn):
        return
    # Answers to the seller tools' follow-up questions (conversion, supplier, sòl setup, loan page).
    if p and p["kind"] in tools_flow.PENDING_KINDS and await tools_flow.handle_pending(turn):
        return
    if not p and _yes(text) and not text.strip().isdigit():
        last = await _recent(turn, 1, 12)
        if last and last[0]["direction"] == "outbound" and not last[0]["body"].rstrip().endswith("?"):
            await turn.say(C.t("clarify_ok"))     # "wi" after something was recorded: nothing left to decide
            return
    if p and p["kind"] == "clarify" and currency_answer(text):       # "dola", "non, se dola": must not count as yes or no
        await _answer_pending(turn, ParseResult(type="prompt_answer", confidence=0.95,
                                                prompt_answer=PromptAnswer(answer="value", value_text=text)))
        return
    quick = RulesParser(turn.lex).parse(text, p["kind"] if p else None)
    result: ParseResult | None = quick if _quick_decides(quick, p) else None
    if result is None:
        outcome = await _parse(turn, text)
        await _log_runs(turn, outcome)
        result = outcome.result
        if result is None:
            await turn.conn.execute("update messages set status='parse_pending' where id=%s", (turn.msg_id,))
            if not retry:
                await _say_processing_later(turn)
            return
    await _dispatch(turn, result)


def _credit_amount_answer(text: str):
    return re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*([a-z$ ]*)", _prep(text).replace(" zzsep ", " "))


def _quick_decides(quick: ParseResult, pending: dict | None) -> bool:
    """Fixed commands, help, the exchange rate and plain answers to an open question never go to the model."""
    if quick.type in ("settings", "help") and quick.confidence >= 0.95:
        return True
    if quick.question and quick.question.intent == "exchange_rate":
        return True
    return bool(pending) and quick.type == "prompt_answer" and quick.confidence >= 0.9


def _answers_without_model(turn: Turn, text: str) -> bool:
    """True when _process_text settles this text itself, or may: the same checks, in the same order.
    Only used to decide whether a model call is worth making ahead of time."""
    p = turn.pending
    kind = p["kind"] if p else None
    if kind == "credit_amount" and _credit_amount_answer(text):
        return True
    if _pick_number(turn, text):
        return True
    if kind == review.KIND and review.settles(turn, text):
        return True
    if not p and _yes(text) and not text.strip().isdigit():
        return True
    if kind == "clarify" and currency_answer(text):
        return True
    return _quick_decides(RulesParser(turn.lex).parse(text, kind), p)



async def _dispatch(turn: Turn, r: ParseResult) -> None:
    p = turn.pending
    if r.type == "prompt_answer" and r.prompt_answer:
        if p:
            await _answer_pending(turn, r)
        elif r.prompt_answer.answer == "yes":
            await turn.say(C.t("clarify_ok"))
        else:
            await _smalltalk(turn, "other_reply")
        return
    if p and r.type == "other" and p["kind"] in tools_flow.PENDING_KINDS and _short(turn.text) not in _NOT_AN_ANSWER:
        # Nothing Kanè can read, while its question is open: ask again rather than guess or chat.
        if await tools_flow.reask(turn):
            return
    draft = None
    if p and p["kind"] == review.KIND:
        # An open read-back is a draft: what she says next changes it, joins it, or is handled beside it.
        how = await review.interrupted(turn, r)
        if how == "done":
            return
        draft = (review.held(p), how == "quiet")
    if p and p["kind"] not in ("delete_confirm",):
        # A new message that is not an answer replaces the open question (one pending prompt per seller).
        await clear_pending(turn)
    await _carry_out(turn, r)
    if draft:
        await review.put_back(turn, *draft)


async def _carry_out(turn: Turn, r: ParseResult) -> None:
    if review.wanted(r):
        # Several entries in one note, or an amount that may be for each or for all: said back first, saved on yes.
        await review.start(turn, r)
    elif r.type in ("sale", "return", "debt"):
        await _sales(turn, r)
    elif r.type in ("correction", "void"):
        await _correction(turn, r)
    elif r.type == "price_statement":
        saved = []
        for ps in r.price_statement:
            pnorm, htg = await ledger.save_price(turn.conn, turn.seller, turn.msg_id, ps.product_raw, ps.price,
                                                 ps.currency_raw, ps.unit, ps.bundle_size)
            unit = f" / {ps.bundle_size:g}" if ps.bundle_size else ""
            saved.append(f"{pnorm} {ledger.fmt_amount(htg, turn.seller)}{unit}")
        await turn.say(C.t("price_saved", items=", ".join(saved)) if saved else C.t("rephrase"))
    elif r.type == "debt_payment" and r.debt_payment:
        await _payment(turn, r)
    elif r.type == "purchase":
        await tools_flow.handle_purchase(turn, r)
    elif r.type == "supplier" and r.supplier:
        await tools_flow.handle_supplier(turn, r)
    elif r.type == "sol" and r.sol:
        await tools_flow.handle_sol(turn, r)
    elif r.type == "market" and r.market:
        await tools_flow.handle_market(turn, r)
    elif r.type == "question" and r.question:
        await _question(turn, r.question)
    elif r.type == "settings" and r.settings:
        await _settings(turn, r)
    elif r.type == "help":
        await turn.say(C.t("help") + "\n\n" + C.t("help_tools"))
    else:
        await _smalltalk(turn, "other_reply")


async def _smalltalk(turn: Turn, fallback: str) -> None:
    """A real answer when the parser can write one (DeepSeek), else the fixed text."""
    chat = getattr(await _parser(turn), "chat", None)
    reply = None
    used = await fetchone(turn.conn, """select count(*) as chats, count(*) filter (where output->>'topic' in ('off_topic','harmful')) as refusals
        from parse_runs where seller_id=%s and output->>'topic' is not null and created_at > %s""",
                          (turn.seller["id"], clock.now() - timedelta(days=1)))
    if used["refusals"] >= smalltalk.MAX_REFUSALS_PER_DAY:
        fallback = "off_topic"
    # On WhatsApp every reply is a fixed text: Meta's rules for business accounts do not allow open chat with a
    # model, and a ban there would take the main channel down (spec §5.1.1). Elsewhere the model may write the reply.
    free = turn.box.channel != "whatsapp" or get_settings().smalltalk_on_whatsapp
    if chat and free and turn.text and smalltalk.allowed(used["chats"], used["refusals"]):
        mask = Mask(await _names(turn), frozenset(turn.lex or ()), enabled=get_settings().mask_names)
        history = [{**h, "body": mask.hide(h["body"])} for h in await _recent(turn, 10, 12)]
        reply, topic, run = await chat(mask.hide(turn.text), history, C.lang())
        reply = mask.show(reply)
        fallback = smalltalk.FIXED_REPLY.get(topic, fallback)
        await _log_runs(turn, ParseOutcome(None, [run]))
    await turn.say(reply or C.t(fallback, url=get_settings().public_base_url + "/privacy"))


# ---------------------------------------------------------------------------
# Sales, returns, credit (§4.2, §4.8, §9.4)

async def _sales(turn: Turn, r: ParseResult) -> None:
    conf = r.confidence
    sales = [s for s in r.sales if s.items or s.total_amount is not None]
    if conf < LOW or not sales:
        await turn.say(C.t("rephrase"))
        return
    low = conf < HIGH
    lines: list[str] = []
    followups: list[tuple[str, dict, str]] = []   # (kind, payload, question) - only the first is asked
    event_ids = []
    dola = []
    for sale in sales:
        kind = "return" if r.type == "return" or (sale.items and all(i.is_return for i in sale.items)) else "sale"
        on_credit = r.type == "debt" or sale.on_credit
        rec = await ledger.record_sale(turn.conn, turn.seller, turn.msg_id, sale, kind, conf, low_confidence=low)
        event_ids.append(str(rec.event["id"]))
        if rec.needs_dola_check and not turn.seller.get("dola_means"):
            dola.append(str(rec.event["id"]))
        if on_credit and kind == "sale":
            await _credit(turn, sale, rec, lines, followups)
            continue
        if not sale.items and sale.total_amount is not None and turn.batch is None:
            lines.append(C.t("amount_only", total=money(rec.event["total_amount"])))
            followups.insert(0, ("amount_only", {"event_id": str(rec.event["id"])}, None))
            continue
        if rec.conflict:
            lines.append(C.t("flag_conflict", readback=rec.readback, product=rec.conflict["product"], price=money(rec.conflict["price"])))
        elif kind == "return":
            lines.append(C.t("ack_return", readback=rec.readback))
        elif not low and turn.seller.get("reply_policy") != "quiet":
            lines.append(C.t("ack", readback=rec.readback))
        for it, item in zip(sale.items, rec.items):
            if item["product_id"] and it.product_raw and ledger.norm_name(it.product_raw) not in turn.lex and not low:
                await ledger.learn_alias(turn.conn, turn.seller["id"], item["product_id"], it.product_raw)
    if low:
        readbacks = []
        for eid in event_ids:
            ev = await fetchone(turn.conn, "select * from sale_events where id=%s", (eid,))
            readbacks.append(ledger.make_readback(ev, await ledger.event_items(turn.conn, eid), turn.seller))
        followups.insert(0, ("clarify", {"event_ids": event_ids, "model": r.model_dump()},
                             C.t("clarify_readback", readback="; ".join(readbacks))))
    if dola:
        followups.append(("dola_check", {"event_ids": dola}, C.t("dola_check")))
    if lines:
        await turn.say("\n".join(lines))
    if followups:
        kind, payload, q = followups[0]
        if kind == "amount_only":
            await set_pending(turn, kind, payload, lines[-1] if lines else None)
        else:
            await ask(turn, kind, payload, q)


async def _credit(turn: Turn, sale: Sale, rec: ledger.Recorded, lines: list[str], followups: list) -> None:
    if sale.customer_raw:
        cust, similar = await ledger.find_or_create_customer(turn.conn, turn.seller["id"], sale.customer_raw)
    else:
        cust, similar = await ledger.unknown_customer(turn.conn, turn.seller["id"]), None
    await ledger.record_credit(turn.conn, turn.seller, rec, cust, turn.msg_id)
    lines.append(C.t("ack", readback=rec.readback))
    if not sale.customer_raw:
        followups.insert(0, ("credit_who", {"event_id": str(rec.event["id"])}, C.t("credit_who").split("✓ ")[-1]))
        return
    if rec.event["total_amount"] is None:
        followups.insert(0, ("credit_amount", {"event_id": str(rec.event["id"])},
                             C.t("credit_logged_nobal", customer=cust["name_raw"]).split("✓ ")[-1]))
        return
    bal = await ledger.balance(turn.conn, cust["id"])
    lines.append(C.t("credit_balance", customer=cust["name_raw"], balance=ledger.fmt_amount(bal, turn.seller)))
    due = ledger.due_date_from_hint(sale.due_hint, turn.seller)
    if due:                                  # "l ap peye jedi": kept with the debt, as a date
        await ledger.set_due(turn.conn, rec.debt_entry_id, due)
        lines.append(C.t("credit_due", customer=cust["name_raw"], day=report.day_label(due)))
    if similar:
        followups.append(("customer_match", {"new_id": str(cust["id"]), "old_id": str(similar["id"])},
                          C.t("customer_same", new=cust["name_raw"], old=similar["name_raw"])))


async def _answer_credit_amount(turn: Turn, amount: float, currency_raw: str | None) -> None:
    eid = turn.pending["payload"]["event_id"]
    cur, _ = resolve_currency(currency_raw, turn.seller["currency_default"], turn.seller.get("dola_means"))
    htg = to_htg(amount, cur, rates.usd_htg())
    await ledger.set_credit_amount(turn.conn, turn.seller, eid, htg, turn.msg_id)
    ev = await fetchone(turn.conn, "select customer_id from sale_events where id=%s", (eid,))
    cust = await fetchone(turn.conn, "select * from customers where id=%s", (ev["customer_id"],))
    await clear_pending(turn)
    bal = await ledger.balance(turn.conn, cust["id"])
    await turn.say(C.t("credit_logged", customer=cust["name_raw"], balance=ledger.fmt_amount(bal, turn.seller)))


# ---------------------------------------------------------------------------
# Pending prompt answers

async def _answer_pending(turn: Turn, r: ParseResult) -> None:
    p = turn.pending
    kind, payload = p["kind"], p["payload"] or {}
    a = r.prompt_answer.answer
    val = (r.prompt_answer.value_text or "").strip()
    if a == "value" and kind in ("credit_who", "amount_only") and len(turn.text) <= 60:
        val = turn.text.strip(" .!?")   # keep the seller's own spelling and accents
    conn, seller = turn.conn, turn.seller
    if kind == "clarify":
        ids = payload.get("event_ids", [])
        if a == "value":                    # not a yes or no: apply it or say so, never just "thanks"
            fix = currency_answer(turn.text)
            if fix and (fix[0] is None or len(ids) == 1):
                await clear_pending(turn)
                await _fix_amounts(turn, ids, *fix)
            else:
                await ask(turn, "clarify", payload, C.t("rephrase_answer"))
            return
        await clear_pending(turn)
        if a == "no":
            for eid in ids:
                ev = await fetchone(conn, "select * from sale_events where id=%s", (eid,))
                if ev and ev["status"] == "active":
                    await ledger.void_sale(conn, seller, ev, turn.msg_id)
            await turn.say(C.t("clarify_removed"))
            return
        if a == "yes":
            await conn.execute("update sale_events set flag=null where id = any(%s::uuid[]) and flag='low_confidence'", (ids,))
            for eid in ids:                 # she read the sale back and said yes: her words for its products are hers
                for it in await ledger.event_items(conn, eid):
                    if it["product_id"] and it["product_raw"] and ledger.norm_name(it["product_raw"]) not in turn.lex:
                        await ledger.learn_alias(conn, seller["id"], it["product_id"], it["product_raw"], confirmed=True)
            await _labeled(turn, ids, payload.get("model"), payload.get("model"), "clarify_answer")
        await turn.say(C.t("clarify_ok"))
        return
    if kind == "amount_only":
        await clear_pending(turn)
        if a in ("value",) and val:
            items = _items_from_text(turn, val)
            ev = await fetchone(conn, "select * from sale_events where id=%s", (payload["event_id"],))
            rb, _ = await ledger.edit_sale(conn, seller, ev, turn.msg_id, new_items=items)
            await turn.say(C.t("corrected", readback=rb))
        else:
            await turn.say(C.t("clarify_ok"))
        return
    if kind == "credit_who":
        await clear_pending(turn)
        if a == "value" and val:
            cust, similar = await ledger.find_or_create_customer(conn, seller["id"], val)
            await ledger.assign_credit_customer(conn, seller["id"], payload["event_id"], cust["id"])
            ev = await fetchone(conn, "select total_amount from sale_events where id=%s", (payload["event_id"],))
            if ev["total_amount"] is None:
                await ask(turn, "credit_amount", {"event_id": payload["event_id"]},
                          C.t("credit_logged_nobal", customer=cust["name_raw"]))
                return
            bal = await ledger.balance(conn, cust["id"])
            await turn.say(C.t("credit_balance", customer=cust["name_raw"], balance=ledger.fmt_amount(bal, seller)))
            if similar:
                await ask(turn, "customer_match", {"new_id": str(cust["id"]), "old_id": str(similar["id"])},
                          C.t("customer_same", new=cust["name_raw"], old=similar["name_raw"]))
        else:
            await turn.say(C.t("clarify_ok"))
        return
    if kind == "customer_match":
        await clear_pending(turn)
        old = await fetchone(conn, "select * from customers where id=%s", (payload["old_id"],))
        if a == "yes" and old:
            await ledger.move_customer(conn, seller["id"], payload["new_id"], payload["old_id"])
            bal = await ledger.balance(conn, old["id"])
            await turn.say(C.t("customer_merged", old=old["name_raw"], balance=ledger.fmt_amount(bal, seller)))
        else:
            await turn.say(C.t("customer_kept"))
        return
    if kind == "payment_match" and a in ("yes", "no"):
        await clear_pending(turn)
        cust = await fetchone(conn, "select * from customers where id=%s and seller_id=%s", (payload["customer_id"], seller["id"]))
        result = ParseResult.model_validate(payload["result"])
        if a == "yes" and cust:
            await _apply_payment(turn, result, cust)
        else:
            await turn.say(C.t("customer_unknown", customer=result.debt_payment.customer_raw.strip().title()))
        return
    if kind == "supplier_match" and a in ("yes", "no"):
        await tools_flow.answer_supplier_match(turn, a == "yes")
        return
    if kind == "supplier_same" and a in ("yes", "no"):
        await tools_flow.answer_supplier_same(turn, a == "yes")
        return
    if kind == "dola_check":
        await clear_pending(turn)
        if a == "no":
            await conn.execute("update sellers set dola_means='USD' where id=%s", (seller["id"],))
            rate = rates.usd_htg()
            for eid in payload.get("event_ids", []):
                ev = await fetchone(conn, "select * from sale_events where id=%s", (eid,))
                if ev and ev["amount_raw"] is not None:
                    sign = -1 if ev["kind"] == "return" else 1
                    before = await ledger.snapshot(conn, eid)
                    await conn.execute("update sale_events set total_amount=%s where id=%s",
                                       (sign * round(float(ev["amount_raw"]) * rate, 2), eid))
                    await conn.execute("update sale_items set line_amount = round(line_amount / 5 * %s::numeric, 2) where sale_event_id=%s and line_amount is not null",
                                       (rate, eid))
                    await ledger._revise(conn, eid, before, turn.msg_id)
                    await ledger._sync_credit(conn, seller, eid, turn.msg_id)
            await turn.say(C.t("dola_usd"))
        else:
            await conn.execute("update sellers set dola_means='HTD' where id=%s", (seller["id"],))
            await turn.say(C.t("dola_htd"))
        return
    if kind == "voice_confirm":
        resume = payload.get("resume")
        if resume:
            await set_pending(turn, resume["kind"], resume["payload"])      # the question the voice note answered
        else:
            await clear_pending(turn)
        if a == "yes":
            turn.text = payload.get("transcript", "")
            answers = resume and (resume["kind"] in tools_flow.PENDING_KINDS or _answers_without_model(turn, turn.text))
            if payload.get("parsed") and not answers:
                await _dispatch(turn, ParseResult.model_validate(payload["parsed"]))
            else:
                await _process_text(turn)
        elif resume:
            q = resume["payload"].get("q")
            await turn.say(C.t("voice_retype_answer") + (f"\n{q}" if q else ""))
        else:
            await turn.say(C.t("voice_retype"))
        return
    if kind.startswith("signup_"):
        return
    if kind == "loan_consent":
        await clear_pending(turn)
        if a == "yes":
            await tools_flow._make_loan_page(turn)
        else:
            await turn.say(C.t("loan_declined"))
        return
    if kind == "purchase_link_debt" and a in ("yes", "no"):
        await tools_flow.link_decision(turn, a == "yes")
        return
    # Never drop an answer with "thanks": if it doesn't fit the open question, ask again in other words.
    if await tools_flow.reask(turn):
        return
    if payload.get("q"):
        await turn.say(C.t("reask_generic", q=payload["q"]))
        return
    await clear_pending(turn)
    await turn.say(C.t("clarify_ok"))


async def _fix_amounts(turn: Turn, event_ids: list[str], amount: float | None, currency_raw: str) -> None:
    """The seller named the currency of what was just recorded ("dola"). Say the new amount, and the customer's balance."""
    lines = []
    for eid in event_ids:
        ev = await fetchone(turn.conn, "select * from sale_events where id=%s", (eid,))
        if not ev or ev["status"] != "active":
            continue
        rb, _ = await ledger.edit_sale(turn.conn, turn.seller, ev, turn.msg_id, new_total=amount, currency_raw=currency_raw)
        lines.append(C.t("corrected", readback=rb))
        if ev["on_credit"] and ev["customer_id"]:
            cust = await fetchone(turn.conn, "select * from customers where id=%s", (ev["customer_id"],))
            bal = await ledger.balance(turn.conn, cust["id"])
            lines.append(C.t("credit_balance", customer=cust["name_raw"], balance=ledger.fmt_amount(bal, turn.seller)))
    await turn.say("\n".join(lines) or C.t("nothing_to_fix"))
    if lines and resolve_currency(currency_raw, turn.seller["currency_default"], turn.seller.get("dola_means"))[1]:
        await ask(turn, "dola_check", {"event_ids": event_ids}, C.t("dola_check"))


def _items_from_text(turn: Turn, text: str) -> list[Item]:
    r = RulesParser(turn.lex).parse(text)
    for s in r.sales:
        if s.items:
            return [Item(product_raw=i.product_raw, product_guess=i.product_guess, quantity=i.quantity, unit=i.unit)
                    for i in s.items]
    return [Item(product_raw=text[:40], quantity=1)]


_ROW_IDS = {"id", "seller_id", "customer_id", "message_id", "sale_event_id"}     # they point back at one seller's rows


def _without_ids(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_ids(v) for k, v in value.items() if k not in _ROW_IDS}
    if isinstance(value, list):
        return [_without_ids(v) for v in value]
    return value


async def _labeled(turn: Turn, event_ids: list, model_output: dict | None, gold: dict | None, source: str) -> None:
    if not model_output or not gold:
        return
    body = await fetchval(turn.conn, "select body from messages where id = (select message_id from sale_events where id=%s)",
                          (event_ids[0],)) if event_ids else turn.text
    has_customer = await fetchval(turn.conn, "select bool_or(on_credit) from sale_events where id = any(%s::uuid[])",
                                  (event_ids,)) if event_ids else False
    # Anonymized as it is written (§14.8): every name in the notebook and every phone number becomes a stand-in, in
    # the text and in both readings. Always, whatever MASK_NAMES says: this text is kept, not just passed on.
    mask = Mask(await _names(turn), frozenset(turn.lex or ()), strict=True)

    def plain(reading) -> str:
        return json.dumps(mask.hide_all(_without_ids(json.loads(json.dumps(reading, default=str)))))
    await turn.conn.execute("""
        insert into labeled_examples (seller_id, input_text, input_kind, model_output, gold_output, label_source,
                                      model_version, shareable, anonymized)
        values (%s,%s,'text',%s,%s,%s,%s,%s,true)""",
                            (turn.seller["id"], mask.hide(body or "") or "", plain(model_output), plain(gold),
                             source, (model_output or {}).get("parser", "unknown"),
                             bool(turn.seller["training_consent"]) and not has_customer))


# ---------------------------------------------------------------------------
# Corrections (§4.4)

MAX_PICK = 5


async def _correction(turn: Turn, r: ParseResult) -> None:
    c = r.correction
    if c and c.target == "by_time":
        # "Cancel the 3:30 sale": that sale, or a question. Never some other sale.
        target, could_be = await ledger.find_by_time(turn.conn, turn.seller, c.target_hint)
        if target is None and could_be:
            await _ask_which_sale(turn, r, could_be[-MAX_PICK:])
            return
        if target is None:
            await turn.say(C.t("sale_time_none", time=c.target_hint or "?"))
            return
    else:
        target = await ledger.find_target(turn.conn, turn.seller["id"], c.target if c else "last",
                                          c.target_hint if c else None, c.product_from if c else None)
        said_last = re.search(r"\b(denye|last|dernier|derniere)\b", norm_word(turn.text or ""))
        if target is not None and (c is None or c.target == "last" and not c.product_from) and not said_last:
            # "retire l" after a note that saved several sales: which one? Never the last one on a guess.
            same_note = await fetchall(turn.conn, """
                select e.* from sale_events e where e.seller_id = %s and e.message_id = %s and e.status = 'active'
                order by e.created_at, e.id""",
                                       (turn.seller["id"], target["message_id"]))
            if len(same_note) > 1:
                await _ask_which_sale(turn, r, same_note[-MAX_PICK:], "sale_pick_note")
                return
    if target is None:
        await turn.say(C.t("nothing_to_fix"))
        return
    await _apply_correction(turn, r, target)


async def _ask_which_sale(turn: Turn, r: ParseResult, sales: list[dict], key: str = "sale_pick") -> None:
    tz = ledger.tz_of(turn.seller)
    lines = []
    for n, ev in enumerate(sales, 1):
        at = ev["occurred_at"].astimezone(tz)
        rb = ledger.make_readback(ev, await ledger.event_items(turn.conn, ev["id"]), turn.seller)
        who = ev.get("customer_id") and await fetchval(turn.conn, "select name_raw from customers where id = %s", (ev["customer_id"],))
        lines.append(f"{n}. {at.hour}:{at.minute:02d}  {rb}" + (f" ({who})" if who else ""))
    await ask(turn, "sale_pick", {"event_ids": [str(ev["id"]) for ev in sales], "result": r.model_dump(mode="json")},
              C.t(key, n=len(sales), options="\n".join(lines)))


def _pick_number(turn: Turn, text: str) -> int | None:
    """The number typed in answer to "which sale?", if it is one of the choices."""
    p = turn.pending
    if not p or p["kind"] != "sale_pick":
        return None
    m = re.fullmatch(r"\s*#?\s*(\d{1,2})\s*[.)]?\s*", text)
    n = int(m.group(1)) if m else 0
    return n if 1 <= n <= len((p["payload"] or {}).get("event_ids", [])) else None


async def _answer_sale_pick(turn: Turn, n: int) -> None:
    payload = turn.pending["payload"]
    await clear_pending(turn)
    target = await fetchone(turn.conn, "select * from sale_events where id = %s and seller_id = %s and status = 'active'",
                            (payload["event_ids"][n - 1], turn.seller["id"]))
    if target is None:
        await turn.say(C.t("nothing_to_fix"))
        return
    await _apply_correction(turn, ParseResult.model_validate(payload["result"]), target)


async def _apply_correction(turn: Turn, r: ParseResult, target: dict) -> None:
    c = r.correction
    action = "void" if r.type == "void" or (c and c.action == "void") else "edit"
    model_before = await fetchval(turn.conn, """select output from parse_runs where message_id=%s
                                                order by created_at desc limit 1""", (target["message_id"],))
    if action == "void":
        rb = await ledger.void_sale(turn.conn, turn.seller, target, turn.msg_id)
        await turn.say(C.t("voided", readback=rb))
        return
    if c and c.currency_raw and not (c.product_to or c.new_items):
        await _fix_amounts(turn, [str(target["id"])], c.new_total, c.currency_raw)
        return
    if not c or not (c.product_to or c.new_items or c.new_total is not None):
        await turn.say(C.t("rephrase"))
        return
    rb, after = await ledger.edit_sale(turn.conn, turn.seller, target, turn.msg_id, product_from=c.product_from,
                                       product_to=c.product_to, new_items=c.new_items or None, new_total=c.new_total)
    await _labeled(turn, [str(target["id"])], model_before, after, "seller_correction")
    await turn.say(C.t("corrected", readback=rb))


# ---------------------------------------------------------------------------
# Payments (§4.8)

async def _payment(turn: Turn, r: ParseResult) -> None:
    """A customer paid. The payment goes to the customer the seller named. When only a close name is on record
    ("Jak" with "Jan" in the list), the seller is asked first: a payment on the wrong person changes two balances."""
    dp = r.debt_payment
    cust, sure = await ledger.match_customer(turn.conn, turn.seller["id"], dp.customer_raw)
    if cust is None:
        await turn.say(C.t("customer_unknown", customer=dp.customer_raw.strip().title()))
        return
    if not sure:
        said = " ".join(w.capitalize() if w.islower() else w for w in dp.customer_raw.strip().split())
        await ask(turn, "payment_match", {"customer_id": str(cust["id"]), "result": r.model_dump(mode="json")},
                  C.t("customer_same", new=said, old=cust["name_raw"]))
        return
    await _apply_payment(turn, r, cust)


async def _apply_payment(turn: Turn, r: ParseResult, cust: dict) -> None:
    dp = r.debt_payment
    bal = await ledger.balance(turn.conn, cust["id"])
    name = cust["name_raw"]
    if dp.clears_all:
        if bal > 0:
            await ledger.add_debt(turn.conn, turn.seller["id"], cust["id"], "adjustment" if dp.is_forgiven else "payment",
                                  -bal, turn.msg_id)
        key = "debt_cleared" if dp.is_forgiven else "payment_done"
        await turn.say(C.t(key, customer=name, amount=ledger.fmt_amount(bal, turn.seller)))
        return
    if dp.amount is None:
        await turn.say(C.t("rephrase"))
        return
    cur, _ = resolve_currency(dp.currency_raw, turn.seller["currency_default"], turn.seller.get("dola_means"))
    htg = to_htg(dp.amount, cur, rates.usd_htg())
    if dp.of_total:
        # "Jak peye 500 sou 2000": a part payment of a 2000 debt. Record the debt first if the notebook has less.
        total = to_htg(dp.of_total, cur, rates.usd_htg())
        if bal < total:
            await ledger.add_debt(turn.conn, turn.seller["id"], cust["id"], "adjustment", total - max(bal, 0), turn.msg_id)
    await ledger.add_debt(turn.conn, turn.seller["id"], cust["id"], "payment", -htg, turn.msg_id)
    new = await ledger.balance(turn.conn, cust["id"])
    amt = ledger.fmt_amount(htg, turn.seller)
    if abs(new) < 0.01:
        await turn.say(C.t("payment_done", customer=name, amount=amt))
    elif new < 0:
        await turn.say(C.t("payment_over", customer=name, amount=amt, credit=ledger.fmt_amount(-new, turn.seller)))
    else:
        await turn.say(C.t("payment_logged", customer=name, amount=amt, balance=ledger.fmt_amount(new, turn.seller)))


# ---------------------------------------------------------------------------
# Questions (§12)

async def _question(turn: Turn, q: Question) -> None:
    if q.intent in tools_flow.INTENTS:
        explained = await tools_flow.answer(turn.conn, turn.seller, q)
    elif q.intent == "exchange_rate":
        explained = rates.answer(turn.text)
    else:
        explained = await questions.explain(turn.conn, turn.seller, turn.text) if q.intent == "explain_amount" else None
    if q.intent == "explain_amount" and explained is None:      # not one sale's amount: show the sales behind it
        q = q.model_copy(update={"intent": "recent_sales"})
    text, result = explained or await questions.answer(turn.conn, turn.seller, q)
    await turn.conn.execute("""insert into questions (seller_id, message_id, intent, params, result, created_at)
                               values (%s,%s,%s,%s,%s,%s)""",
                            (turn.seller["id"], turn.msg_id, q.intent, json.dumps(q.model_dump()),
                             json.dumps(result, default=str), clock.now()))
    if q.intent == "reminder_draft" and "reminder" in result:
        intro, msg = text.split("\n\n", 1)
        await turn.say(intro)
        await turn.say(msg)   # on its own, so the seller can forward it as is
    elif text == C.t("question_unknown"):
        await _smalltalk(turn, "question_unknown")
    else:
        await turn.say(text)


# ---------------------------------------------------------------------------
# Settings, export, delete (§4.7)

async def _settings(turn: Turn, r: ParseResult) -> None:
    a = r.settings.action
    conn, sid = turn.conn, turn.seller["id"]
    if a == "stop":
        await conn.execute("update sellers set messaging_opt_in=false where id=%s", (sid,))
        await turn.say(C.t("stop_ack"))
    elif a == "start":
        await conn.execute("update sellers set messaging_opt_in=true, opt_in_at=%s, opt_in_message_id=%s where id=%s",
                           (clock.now(), turn.msg_id, sid))
        await turn.say(C.t("start_ack"))
    elif a == "language":
        await _language(turn, r.settings.value_text if r.settings.value_text in C.CODES else None)
    elif a == "training_off":
        await conn.execute("update sellers set training_consent=false where id=%s", (sid,))
        await conn.execute("update labeled_examples set shareable=false where seller_id=%s", (sid,))
        await turn.say(C.t("consent_no"))
    elif a == "training_on":
        await conn.execute("update sellers set training_consent=true where id=%s", (sid,))
        await turn.say(C.t("consent_yes"))
    elif a == "summary_time":
        pt = parse_clock(r.settings.value_text or turn.text, prefer_evening=True)
        if pt is None:
            await turn.say(C.t("ask_summary_time"))
            return
        chosen, note = _clamp_time(pt.as_time())
        await conn.execute("update sellers set summary_time=%s where id=%s", (chosen, sid))
        await turn.say(C.t("summary_time_bad" if note else "settings_time", time=_hhmm(chosen)))
    elif a == "currency":
        cur = _currency_answer(r.settings.value_text or turn.text)
        if cur is None:
            await turn.say(C.t("ask_currency", name=turn.seller.get("display_name") or ""))
            return
        await conn.execute("update sellers set currency_default=%s, dola_means=%s where id=%s",
                           (cur, None if cur == "HTG" else cur, sid))
        await turn.say(C.t("settings_currency", currency=C.word(C.CURRENCY_NAMES[cur])))
    elif a == "export":
        await turn.say(C.t("export_link", hours=get_settings().export_link_hours, url=await new_export_url(conn, sid)))
    elif a == "report":
        p, anchor = report.period_from_text(r.settings.value_text or turn.text, turn.seller)
        await turn.say(C.t("report_link", period=report.chat_label(p, anchor, turn.seller),
                           url=report.report_url(sid, p, anchor, token=await new_token(conn, sid)),
                           hours=get_settings().export_link_hours))
    elif a == "delete_all":
        days = get_settings().backup_retention_days
        await ask(turn, "delete_confirm", {"stage": 1},
                  C.t("delete_confirm_1") + ("\n" + C.t("delete_backups", days=days) if days > 0 else ""))
    elif a == "loan_page":
        await tools_flow.ask_loan_page(turn)
    elif a == "loan_page_off":
        await tools_flow.loan_page_off(turn)
    elif a == "void_purchase":
        await tools_flow.void_last_purchase(turn)
    elif a in ("quiet", "keep"):
        quiet = a == "quiet" and get_settings().quiet_offer_enabled
        await conn.execute("update sellers set reply_policy=%s where id=%s", ("quiet" if quiet else "confirm", sid))
        await turn.say(C.t("quiet_on" if quiet else "quiet_off"))
    else:
        await turn.say(C.t("help"))


_DELETE_WORDS = ("efase", "delete", "effacer", "wi efase", "ui efase", "yes delete", "oui efase", "oui effacer")


async def _delete_step(turn: Turn) -> bool:
    """Two exact confirmations: EFASE, then WI EFASE. Anything else cancels (§4.7)."""
    stage = int((turn.pending["payload"] or {}).get("stage", 1))
    t = _short(turn.text)
    by_sms = turn.box.channel == "sms"
    if stage == 1 and t in ("efase", "delete", "effacer"):
        if not by_sms:
            await ask(turn, "delete_confirm", {"stage": 2}, C.t("delete_confirm_2"))
            return True
        # An SMS can be forged, a code texted to the phone cannot be read by the forger: the last step is that code.
        code = await smscode.issue(turn.conn, turn.seller["phone_e164"], "delete")
        if code:
            await set_pending(turn, "delete_confirm", {"stage": 2})
            turn.box.send_unlogged(turn.seller["phone_e164"], C.t("delete_confirm_sms", code=code))   # never logged
            return True
        await clear_pending(turn)
        await turn.say(C.t("delete_sms_later"))
        return True
    confirmed = (await smscode.check(turn.conn, turn.seller["phone_e164"], "delete", turn.text) if by_sms
                 else t in ("wi efase", "ui efase", "yes delete", "oui efase", "oui effacer"))
    if stage == 2 and confirmed:
        phone = turn.seller["phone_e164"]
        await delete_everything(turn.conn, turn.seller)
        turn.pending, turn.queue = None, []           # nothing is left to ask about
        turn.box.ids.clear()
        turn.box.texts.clear()
        turn.box.send_unlogged(phone, C.t("delete_done"))
        return True
    await clear_pending(turn)
    await turn.say(C.t("delete_cancelled"))
    # A no, or a confirmation that did not count (the wrong step, or words where a code was needed), ends here.
    # Anything else is an ordinary message and is read as one.
    return (_no(turn.text) or t in ("non", "no", "anile") or t in _DELETE_WORDS
            or by_sms and smscode.looks_like_code(turn.text) is not None)
