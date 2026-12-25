"""Everything Kanè sends goes through here (§5.3 cost guard, §6 quiet hours, §4.1 STOP).

Replies are queued inside the handling transaction (so a rollback drops them) and sent after
commit. Each one is a row in the immutable messages log with a cost estimate.
"""
from __future__ import annotations

import logging
from datetime import datetime, time, timedelta

from . import clock
from .config import get_settings
from .db import fetchall, fetchone, fetchval, transaction
from . import catalog as C
from . import channels, sms
from .access import outbound_held

log = logging.getLogger("kane.outbound")

QUIET_START = time(21, 30)
QUIET_END = time(6, 30)


class Outbox:
    """Collects message ids queued during one transaction; flush() sends them after commit."""

    def __init__(self, channel: str | None = None) -> None:
        self.channel = channel        # None = the channel the seller wrote on last
        self.ids: list = []
        self.texts: list[str] = []
        self.direct: list[tuple[str, str]] = []   # (phone, text) sent without a log row: after DELETE EVERYTHING

    async def queue(self, conn, seller: dict, text: str, kind: str = "text") -> None:
        channel = self.channel or await last_channel(conn, seller["id"])
        mid = await fetchval(conn, """
            insert into messages (seller_id, direction, channel, kind, body, status, created_at)
            values (%s, 'outbound', %s, %s, %s, 'queued', %s) returning id""",
                             (seller["id"], channel, kind, text, clock.now()))
        self.ids.append(mid)
        self.texts.append(text)

    def send_unlogged(self, phone: str, text: str) -> None:
        self.direct.append((phone, text))
        self.texts.append(text)

    async def flush(self) -> None:
        for mid in self.ids:
            await send_queued(mid)
        if self.direct:
            async with transaction() as conn:
                if await outbound_held(conn):
                    return
            for phone, text in self.direct:
                await channels.send(self.channel or "whatsapp", phone, text, [])


def in_quiet_hours(local: datetime) -> bool:
    t = local.time()
    return t >= QUIET_START or t < QUIET_END


async def last_channel(conn, seller_id) -> str:
    """Where the seller wrote last: the summary goes there."""
    return await fetchval(conn, """select channel from seller_channels where seller_id = %s
                                   order by last_inbound_at desc nulls last limit 1""", (seller_id,)) or "whatsapp"


async def window_open(conn, seller_id) -> bool:
    """WhatsApp 24-hour customer service window (§5.3). Other channels have no such limit."""
    if await last_channel(conn, seller_id) != "whatsapp":
        return True
    last = await fetchval(conn, """select max(last_inbound_at) from seller_channels
                                   where seller_id = %s and channel = 'whatsapp'""", (seller_id,))
    return last is not None and clock.now() - last < timedelta(hours=24)


async def _cost_estimate(conn) -> float:
    """Service replies: 1,000 free per number per month, then the utility rate (§5.3, §21)."""
    s = get_settings()
    now = clock.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    n = await fetchval(conn, """select count(*) from messages where direction='outbound' and channel='whatsapp'
                                and status in ('sent','delivered','read','logged') and created_at >= %s""", (month_start,))
    return s.wa_reply_cost_usd if (n or 0) >= s.wa_free_replies_per_month else 0.0


async def _buttons(conn, seller: dict) -> list[list[str]]:
    """The answers to the open question, or the menu when there is none."""
    p = await fetchone(conn, "select kind, payload from pending_prompts where seller_id=%s and expires_at > %s",
                       (seller["id"], clock.now()))
    kind = p["kind"] if p else None
    if kind == "delete_confirm":
        kind = f"delete_{(p['payload'] or {}).get('stage', 1)}"
    if kind == "note_review":                # a read-back of entries: the buttons follow its open question
        payload = p["payload"] or {}
        kind = f"review_{(payload.get('ask') or {}).get('what') or ('many' if len(payload.get('entries', [])) > 1 else 'one')}"
    if kind in C.ANSWERS:
        return [C.word(C.ANSWERS[kind])]
    if kind or seller["status"] == "pending":
        return []                          # the answer is a name or an amount: nothing to tap
    return [[C.word(C.TELEGRAM_MENU[c][1]) for c in row] for row in C.TELEGRAM_BUTTONS]


MAX_SENDS = 3                                                  # tries for one reply (§7.12)
BACKOFF = (timedelta(seconds=30), timedelta(minutes=5))        # wait after the 1st and the 2nd failed try
STALE_SENDING = timedelta(minutes=5)                           # a claim this old was cut off by a restart
GIVE_UP_AFTER = timedelta(hours=6)                             # an older reply would only confuse: it is left alone


async def send_queued(message_id) -> None:
    """Send one reply, once. It is claimed ('sending') in the database before the network call, so two senders
    can't both send it. A failed send stays 'failed' with the time of its next try (resend_failed_queued)."""
    now = clock.now()
    async with transaction() as conn:
        row = await fetchone(conn, """select m.id, m.body, m.status, m.channel, m.send_attempts, m.next_send_at,
                                             s.phone_e164, s.language, s.status as seller_status, s.id as seller_id
                                      from messages m join sellers s on s.id = m.seller_id where m.id = %s for update of m""",
                             (message_id,))
        if not row or row["status"] not in ("queued", "failed"):
            return
        if row["status"] == "failed" and (row["send_attempts"] >= MAX_SENDS or row["next_send_at"] is None
                                          or row["next_send_at"] > now):
            return
        if await outbound_held(conn):
            # The admin switched sending off: the reply is kept, marked 'held', and never sent later.
            await conn.execute("update messages set status='held' where id=%s", (message_id,))
            return
        if row["channel"] == "whatsapp":
            cost = await _cost_estimate(conn)
        else:
            cost = sms.cost(row["body"]) if row["channel"] == "sms" else 0.0
        buttons = None
        if row["channel"] == "telegram":
            C.use(row["language"])
            buttons = await _buttons(conn, {"id": row["seller_id"], "status": row["seller_status"]})
        await conn.execute("update messages set status='sending', send_attempts = send_attempts + 1, next_send_at = %s where id=%s",
                           (now, message_id))
    attempt = row["send_attempts"] + 1
    try:
        result = await channels.send(row["channel"], row["phone_e164"], row["body"], buttons)
    except Exception as e:                       # a channel must never take the reply down with it
        log.exception("send of %s raised %s", message_id, type(e).__name__)
        result = ("failed", None)
    status, provider_id = result
    retry = getattr(result, "retry", None)
    async with transaction() as conn:
        if status == "failed":
            if retry is False or attempt >= MAX_SENDS:
                again, attempt = None, max(attempt, MAX_SENDS) if retry is False else attempt     # final
            else:
                wait = timedelta(seconds=float(retry)) if retry else BACKOFF[min(attempt, len(BACKOFF)) - 1]
                again = clock.now() + wait
            await conn.execute("""update messages set status='failed', next_send_at=%s, send_attempts=%s
                                  where id=%s and status='sending'""", (again, attempt, message_id))
        else:
            await conn.execute("""update messages set status=%s, provider_message_id=coalesce(%s, provider_message_id),
                                  cost_usd_estimate=%s, next_send_at=null where id=%s and status='sending'""",
                               (status, provider_id, cost, message_id))


# A delivery report only moves a reply forward. Meta's reports can arrive out of order ("read" before "delivered").
_MAY_FOLLOW = {"sent": ("queued", "sending"), "delivered": ("queued", "sending", "sent"),
               "read": ("queued", "sending", "sent", "delivered"), "failed": ("queued", "sending", "sent")}


async def update_status(provider_message_id: str, status: str) -> None:
    before = _MAY_FOLLOW.get(status)
    if not before or not provider_message_id:
        return
    async with transaction() as conn:
        # A reply the provider reports as failed after taking it is final: sending the same text again won't help.
        await conn.execute("""update messages set status=%s, next_send_at=null,
                                     send_attempts = case when %s = 'failed' then greatest(send_attempts, %s) else send_attempts end
                              where provider_message_id=%s and direction='outbound' and status = any(%s)""",
                           (status, status, MAX_SENDS, provider_message_id, list(before)))


async def resend_failed_queued() -> int:
    """Scheduler job, once a minute. Sends what is still owed to sellers:
      - replies left 'queued' (the process stopped between commit and send),
      - replies whose send failed, when their next try is due (MAX_SENDS tries in all, then they stay 'failed'),
      - replies left 'sending' by a restart in the middle of a send (that try counts).
    Returns how many it tried."""
    now = clock.now()
    async with transaction() as conn:
        await conn.execute("""update messages set status='failed', next_send_at=%s where direction='outbound'
                              and status='sending' and next_send_at < %s""", (now, now - STALE_SENDING))
        rows = await fetchall(conn, """select id from messages where direction='outbound' and created_at > %s
                                       and (status='queued' and created_at < %s
                                            or status='failed' and send_attempts < %s and next_send_at <= %s)
                                       order by seq limit 50""",
                              (now - GIVE_UP_AFTER, now - timedelta(minutes=2), MAX_SENDS, now))
    for r in rows:
        await send_queued(r["id"])
    return len(rows)
