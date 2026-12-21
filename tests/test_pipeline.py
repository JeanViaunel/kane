"""The path of one message from the channel to the ledger and back, when things go wrong on the way
(review findings 2, 12, 13 and 16): nothing the seller said may be lost, and one slow or failing message
may not hold up the others."""
from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest

from kane import catalog, channels, clock, conversation, db, parser, sms, smscode, telegram, whatsapp
from kane.config import reset_settings
from kane.db import fetchall, fetchone, fetchval, transaction
from kane.main import app
from kane.parser import ParseOutcome, RunInfo
from kane.rules_parser import RulesParser
from kane.whatsapp import Inbound
from tests.conftest import Chat

pytestmark = pytest.mark.db


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


async def q1(sql, *args):
    async with transaction() as c:
        return await fetchone(c, sql, args)


async def qall(sql, *args):
    async with transaction() as c:
        return await fetchall(c, sql, args)


@pytest.fixture
def env(monkeypatch):
    def set_(**kw):
        for k, v in kw.items():
            monkeypatch.setenv(k, v)
        reset_settings()
    yield set_
    monkeypatch.undo()
    reset_settings()


@pytest.fixture
def sent(monkeypatch):
    out = []

    async def fake(channel, address, body, buttons=None):
        out.append((channel, address, body))
        return "sent", None
    monkeypatch.setattr(channels, "send", fake)
    return out


class Broken(Exception):
    pass


@pytest.fixture
def breakable(monkeypatch):
    """Makes the work on a message fail after the raw message is stored, while .on is set."""
    state = type("State", (), {"on": True, "calls": 0})()
    real = conversation._route

    async def route(turn, inb):
        state.calls += 1
        if state.on:
            await turn.say("this reply must never be sent")      # rolled back with the rest
            await turn.conn.execute("update sellers set display_name = 'HALF DONE' where id = %s", (turn.seller["id"],))
            raise Broken("boom")
        await real(turn, inb)
    monkeypatch.setattr(conversation, "_route", route)

    async def retry_route(turn, retry=False):
        state.calls += 1
        if state.on:
            raise Broken("boom again")
        await real_process(turn, retry)
    real_process = conversation._process_text
    monkeypatch.setattr(conversation, "_process_text", retry_route)
    return state


class FakeModel:
    """Stands in for Claude: reads with the rules parser, counts its calls, and can run a check while it 'thinks'."""

    def __init__(self, during=None, delay: float = 0.0):
        self.calls: list[str] = []
        self.during, self.delay = during, delay

    async def parse(self, text, ctx):
        self.calls.append(text)
        if self.during:
            await self.during()
        if self.delay:
            await asyncio.sleep(self.delay)
        r = RulesParser(ctx.known).parse(text, ctx.pending_kind)
        return ParseOutcome(r, [RunInfo(parser="fake-model", prompt_version="t", output=r.model_dump(), cost_usd=0.0001)])


# --- finding 2: a message is never lost -----------------------------------------------------------

async def test_a_failing_handler_keeps_the_raw_message_and_tells_the_seller(chat, breakable):
    replies = await chat.send("2 diri 60", mid="wamid.lost-1")
    assert replies == [catalog.t("processing_later")]
    msg = await q1("select * from messages where provider_message_id = 'wamid.lost-1'")
    assert msg is not None and msg["body"] == "2 diri 60" and msg["status"] == "parse_pending"
    # everything the failed attempt did is gone: no sale, no half-written change, no stray reply
    assert await qval("select count(*) from sale_events") == 0
    assert await qval("select display_name from sellers") == "Mari"
    assert await qval("select count(*) from messages where body = 'this reply must never be sent'") == 0
    fail = await q1("select * from job_failures where job = 'inbound'")
    assert fail["key"] == str(msg["id"]) and fail["error"] == "Broken"


async def test_the_parked_message_is_processed_by_the_retry_job(chat, breakable):
    await chat.send("2 diri 60", mid="wamid.lost-2")
    breakable.on = False
    clock.advance(minutes=2)
    assert await conversation.retry_pending_parses() == 1
    ev = await q1("select * from sale_events")
    assert float(ev["total_amount"]) == 60 and ev["status"] == "active"
    msg = await q1("select status, attempts from messages where provider_message_id = 'wamid.lost-2'")
    assert msg == {"status": None, "attempts": 1}
    assert await qval("select body from messages where direction = 'outbound' order by seq desc limit 1") == \
        catalog.t("ack", readback=await _readback())
    assert await conversation.retry_pending_parses() == 0            # once


async def _readback() -> str:
    from kane import ledger
    async with transaction() as c:
        ev = await fetchone(c, "select * from sale_events")
        seller = await fetchone(c, "select * from sellers")
        return ledger.make_readback(ev, await ledger.event_items(c, ev["id"]), seller)


async def test_a_message_that_keeps_failing_is_given_up_after_three_retries(chat, breakable):
    await chat.send("2 diri 60", mid="wamid.lost-3")
    for attempt in (1, 2, 3):
        clock.advance(minutes=2)
        assert await conversation.retry_pending_parses() == 0        # failed again
        msg = await q1("select status, attempts from messages where provider_message_id = 'wamid.lost-3'")
        assert msg == {"status": "parse_pending", "attempts": attempt}   # still there, and counted
    clock.advance(minutes=2)
    assert await conversation.retry_pending_parses() == 1            # the fourth look gives up
    msg = await q1("select status, attempts, body from messages where provider_message_id = 'wamid.lost-3'")
    assert msg["status"] == "parse_failed" and msg["body"] == "2 diri 60"    # the words are still in the log
    assert await qval("select body from messages where direction = 'outbound' order by seq desc limit 1") == catalog.t("rephrase")
    assert await qval("select count(*) from job_failures where job = 'parse_retry' and error like 'gave up%%'") == 1
    clock.advance(minutes=2)
    assert await conversation.retry_pending_parses() == 0            # and it is left alone afterwards


async def test_one_failing_message_does_not_stop_the_retry_of_the_others(db, breakable, monkeypatch):
    a, b = Chat("+50937000011"), Chat("+50937000012")
    breakable.on = False
    await a.signup("Ana, m vann diri")
    await b.signup("Bob, m vann lwil")
    breakable.on = True
    await a.send("2 diri 60")
    await b.send("1 lwil 40")
    breakable.on = False
    seller_a = await qval("select id from sellers where phone_e164 = '+50937000011'")
    working = conversation._process_text

    async def only_a_fails(turn, retry=False):
        if turn.seller["id"] == seller_a:
            raise Broken("a is still broken")
        await working(turn, retry)
    monkeypatch.setattr(conversation, "_process_text", only_a_fails)
    clock.advance(minutes=2)
    assert await conversation.retry_pending_parses() == 1
    assert await qval("""select count(*) from sale_events e join sellers s on s.id = e.seller_id
                         where s.phone_e164 = '+50937000012'""") == 1
    assert await qval("select status from messages where body = '2 diri 60'") == "parse_pending"
    assert await qval("select count(*) from job_failures where job = 'parse_retry' and error = 'Broken'") == 1


async def test_a_message_cut_off_by_a_restart_is_picked_up(chat):
    """Stored, then the process stopped before the work: status stays 'received'."""
    rec = await conversation.receive(Inbound("wamid.cut-1", chat.phone, "text", "2 diri 60"))
    assert rec.msg_id and await qval("select status from messages where id = %s", rec.msg_id) == "received"
    assert await conversation.retry_pending_parses() == 0            # too fresh: it may still be in work
    clock.advance(minutes=6)
    assert await conversation.retry_pending_parses() == 1
    assert await qval("select count(*) from sale_events") == 1
    assert await qval("select status from messages where id = %s", rec.msg_id) is None


async def test_duplicate_delivery_is_still_answered_once(chat):
    assert await chat.send("2 diri 60", mid="wamid.dup") != []
    assert await chat.send("2 diri 60", mid="wamid.dup") == []
    assert await qval("select count(*) from sale_events") == 1


async def test_processed_messages_leave_no_received_status_behind(chat):
    await chat.send("2 diri 60")
    await chat.send("kiyès ki dwe m?")
    assert await qval("select count(*) from messages where direction = 'inbound' and status = 'received'") == 0


# --- finding 13: no database connection is held during a model call --------------------------------

async def test_the_model_is_called_with_no_connection_held_and_once_per_message(chat):
    async def take_every_connection():
        pool = await db.open_pool()
        async def one():
            async with pool.connection(timeout=3):
                await asyncio.sleep(0.05)
        # the whole pool at once: this times out if the handler is still holding a connection
        await asyncio.gather(*(one() for _ in range(db.POOL_MAX)))
    model = FakeModel(during=take_every_connection)
    parser.set_parser(model)
    assert "Got it ✓" in await chat.say("2 diri 60")
    assert model.calls == ["2 diri 60"]                              # fetched ahead once, not asked again inside
    run = await q1("select parser, cost_usd_estimate from parse_runs order by created_at desc limit 1")
    assert run["parser"] == "fake-model" and float(run["cost_usd_estimate"]) == 0.0001


async def test_fixed_commands_and_plain_answers_never_reach_the_model(chat):
    model = FakeModel()
    parser.set_parser(model)
    await chat.send("ede m")
    await chat.send("EFASE TOUT")
    await chat.send("non")
    await chat.send("VOYE DONE M")
    assert model.calls == []


def test_a_model_reading_is_used_once_and_only_for_its_own_text_and_question():
    outcome = ParseOutcome(None, [])
    pre = conversation.Prefetched(text="2 diri 60", pending_kind="clarify", pending_question="old question?", outcome=outcome)
    turn = conversation.Turn(None, {}, None, "2 diri 60", None, pre=pre)
    same = parser.ParseContext(pending_kind="clarify", pending_question="old question?")
    assert conversation._take_prefetched(turn, "2 diri 60", parser.ParseContext()) is None          # the question is gone
    assert conversation._take_prefetched(turn, "2 diri 60", parser.ParseContext("clarify", "new question?")) is None
    assert conversation._take_prefetched(turn, "another text", same) is None
    assert conversation._take_prefetched(turn, "2 diri 60", same) is outcome
    assert conversation._take_prefetched(turn, "2 diri 60", same) is None                           # used once


async def test_a_failure_after_a_paid_model_call_still_counts_its_cost(chat, monkeypatch):
    parser.set_parser(FakeModel())

    async def dispatch(turn, r):
        raise Broken("after the model answered")
    monkeypatch.setattr(conversation, "_dispatch", dispatch)
    assert await chat.send("2 diri 60") == [catalog.t("processing_later")]
    assert float(await qval("select sum(cost_usd_estimate) from parse_runs where parser = 'fake-model'")) == 0.0001


# --- finding 13: Telegram sellers are handled side by side, each in order ------------------------------

def tg(update_id: int, chat_id: int, text: str) -> dict:
    return {"update_id": update_id, "message": {"message_id": update_id, "chat": {"id": chat_id, "type": "private"},
                                                "from": {"first_name": "X"}, "date": 1, "text": text}}


async def _drain(tasks: set) -> None:
    while tasks:
        await asyncio.gather(*list(tasks), return_exceptions=True)


async def test_a_slow_seller_does_not_hold_up_another(db, env, sent):
    env(ALLOWED_TELEGRAM_IDS="*")
    for chat_id in (1, 2):
        c = Chat(f"tg:{chat_id}")
        for t in ["Bonjou", "Mari, m vann diri", "goud", "7è", "wi"]:
            await conversation.handle_inbound(Inbound(str(uuid.uuid4()), c.phone, "text", t, channel="telegram"))
    sent.clear()
    order: list[str] = []
    real = conversation._work

    async def work(rec, pre):
        if rec.inb.phone_e164 == "tg:1" and rec.inb.text == "2 diri 60":
            await asyncio.sleep(0.3)                               # seller 1's first message is slow
        await real(rec, pre)
        order.append(f"{rec.inb.phone_e164} {rec.inb.text}")
    conversation._work = work
    slots, tasks, failed = asyncio.Semaphore(telegram.MAX_PARALLEL), set(), {}
    try:
        offset = await telegram.take_updates([tg(10, 1, "2 diri 60"), tg(11, 1, "1 lwil 40"), tg(12, 2, "3 pwa 90")],
                                             None, slots, tasks, failed)
        assert offset == 13
        # all three are already in the log, before any of them is worked on
        assert await qval("select count(*) from messages where direction = 'inbound' and status = 'received'") == 3
        await _drain(tasks)
    finally:
        conversation._work = real
    assert order == ["tg:2 3 pwa 90", "tg:1 2 diri 60", "tg:1 1 lwil 40"]   # 2 did not wait; 1 stayed in order
    assert await qval("select count(*) from sale_events") == 3


async def test_telegram_offset_waits_until_the_message_is_stored(db, env, sent, monkeypatch):
    env(ALLOWED_TELEGRAM_IDS="*")
    real = conversation.receive
    down = {"on": True}

    async def receive(inb):
        if down["on"]:
            raise OSError("database is away")
        return await real(inb)
    monkeypatch.setattr(conversation, "receive", receive)
    slots, tasks, failed = asyncio.Semaphore(2), set(), {}
    updates = [tg(20, 5, "Bonjou"), tg(21, 5, "Mari")]
    assert await telegram.take_updates(updates, 20, slots, tasks, failed) == 20       # not passed: Telegram gives it again
    assert failed == {20: 1} and await qval("select count(*) from messages") == 0
    down["on"] = False
    assert await telegram.take_updates(updates, 20, slots, tasks, failed) == 22
    await _drain(tasks)
    assert failed == {} and await qval("select count(*) from messages where direction = 'inbound'") == 2


async def test_an_update_that_can_never_be_stored_is_skipped_after_three_tries(db, env, sent, monkeypatch):
    env(ALLOWED_TELEGRAM_IDS="*")
    real = conversation.receive

    async def receive(inb):
        if inb.text == "poison":
            raise ValueError("cannot be stored")
        return await real(inb)
    monkeypatch.setattr(conversation, "receive", receive)
    slots, tasks, failed = asyncio.Semaphore(2), set(), {}
    updates = [tg(30, 6, "poison"), tg(31, 6, "Bonjou")]
    offset = 30
    for _ in range(telegram.STORE_TRIES):
        offset = await telegram.take_updates(updates, offset, slots, tasks, failed)
    await _drain(tasks)
    assert offset == 32 and failed == {}
    assert await qval("select count(*) from messages where direction = 'inbound' and body = 'Bonjou'") == 1


# --- WhatsApp and SMS: stored before the channel is told "done" ----------------------------------------

def wa_body(text: str, mid: str) -> bytes:
    return json.dumps({"entry": [{"changes": [{"value": {"messages": [
        {"id": mid, "from": "50937000001", "timestamp": "1798124400", "type": "text", "text": {"body": text}}]}}]}]}).encode()


async def test_whatsapp_webhook_asks_meta_to_deliver_again_when_storing_fails(chat, monkeypatch):
    real = conversation.receive
    down = {"on": True}

    async def receive(inb):
        if down["on"]:
            raise OSError("database is away")
        return await real(inb)
    monkeypatch.setattr(conversation, "receive", receive)
    body = wa_body("2 diri 60", "wamid.retry-1")
    headers = {"Content-Type": "application/json", "X-Hub-Signature-256": whatsapp.sign(body, "test-app-secret")}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as h:
        assert (await h.post("/webhooks/whatsapp", content=body, headers=headers)).status_code == 503
        assert await qval("select count(*) from sale_events") == 0
        down["on"] = False
        assert (await h.post("/webhooks/whatsapp", content=body, headers=headers)).status_code == 200     # Meta's redelivery
        assert (await h.post("/webhooks/whatsapp", content=body, headers=headers)).status_code == 200     # and a duplicate
    assert await qval("select count(*) from sale_events") == 1


class FakeTwilio:
    def __init__(self):
        self.messages = []

    def add(self, sid, body, sender="+50937000001"):
        self.messages.insert(0, {"sid": sid, "from": sender, "body": body, "direction": "inbound", "num_media": "0"})

    async def get(self, url, params=None):
        return httpx.Response(200, json={"messages": self.messages, "next_page_uri": None},
                              request=httpx.Request("GET", "https://api.twilio.com"))


async def test_an_sms_that_could_not_be_stored_comes_back_at_the_next_poll(chat, env, sent, monkeypatch):
    env(TWILIO_ACCOUNT_SID="AC1", TWILIO_AUTH_TOKEN="t", TWILIO_FROM_NUMBER="+15550001111", SMS_ENABLED="true")
    async with transaction() as c:
        await c.execute("delete from sms_seen")
    sms._failed.clear()
    async with transaction() as c:
        await smscode.mark_verified(c, "+50937000001")              # the owner has sent a one-time code back
    tw = FakeTwilio()
    assert await sms.poll_once(tw) == 0                             # first run: nothing old is answered
    real = conversation.receive
    down = {"on": True}

    async def receive(inb):
        if down["on"]:
            raise OSError("database is away")
        return await real(inb)
    monkeypatch.setattr(conversation, "receive", receive)
    tw.add("SMx1", "2 diri 60")
    assert await sms.poll_once(tw) == 0
    assert await qval("select count(*) from sms_seen where sid = 'SMx1'") == 0
    down["on"] = False
    assert await sms.poll_once(tw) == 1
    assert await qval("select count(*) from sale_events") == 1
    assert await sms.poll_once(tw) == 0


# --- finding 12: one error does not stop the scheduler -----------------------------------------------

async def test_one_failing_job_does_not_stop_the_other_scheduled_jobs(chat, monkeypatch):
    from kane import main, summary
    ran = []

    async def broken():
        raise Broken("summaries are broken")

    async def fine():
        ran.append("ops")
        return {"ok": True}
    monkeypatch.setattr(summary, "run_due", broken)
    monkeypatch.setattr(main.ops, "tick", fine)
    await chat.send("konbyen m fè jodi a?")
    async with transaction() as c:
        await c.execute("update pending_prompts set expires_at = now() - interval '1 hour'")
        await c.execute("""insert into pending_prompts (seller_id, kind, payload, expires_at, created_at)
                           select id, 'clarify', '{}', now() - interval '1 hour', now() from sellers
                           on conflict (seller_id) do update set expires_at = excluded.expires_at""")
    out = await main.scheduler_tick()
    assert out["summaries"] == "error" and out["error"] is True
    assert ran == ["ops"] and out["ops"] == {"ok": True}                 # the job after the broken one ran
    assert out["retried"] == 0 and out["resent"] == 0 and out["sol_reminders"] == []
    assert await qval("select count(*) from pending_prompts") == 0       # and so did the last one
    assert await qval("select error from job_failures where job = 'scheduler_summaries'") == "Broken: see logs"
    assert (await main.scheduler_tick()).get("skipped") is None          # the lock was given back


async def test_one_seller_whose_summary_fails_does_not_stop_the_others(db, monkeypatch):
    from kane import summary
    a, b, c3 = Chat("+50937000021"), Chat("+50937000022"), Chat("+50937000023")
    for c, name in ((a, "Ana, m vann diri"), (b, "Bob, m vann lwil"), (c3, "Cici, m vann pwa")):
        await c.signup(name)
        await c.send("2 diri 60")
    bad = await qval("select id from sellers where phone_e164 = '+50937000022'")
    real = summary.build

    async def build(conn, seller):
        if seller["id"] == bad:
            raise Broken("this seller's row can't be summarised")
        return await real(conn, seller)
    monkeypatch.setattr(summary, "build", build)
    clock.set_now(clock.now().replace(hour=23, minute=30))               # 18:30 in Haiti, before quiet hours
    async with transaction() as c:
        await c.execute("update sellers set summary_time = '18:00'")
    out = await summary.run_due()
    assert sorted(o["status"] for o in out) == ["sent", "sent"]
    assert await qval("select count(*) from summaries") == 2
    assert await qval("select count(*) from job_failures where job = 'summary'") == 1
    await summary.run_due()                                              # a minute later: still failing, recorded once
    assert await qval("select count(*) from job_failures where job = 'summary'") == 1
