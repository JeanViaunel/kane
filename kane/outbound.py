"""Everything Kanè sends goes through here (§5.3 cost guard, §6 quiet hours, §4.1 STOP).

Replies are queued inside the handling transaction (so a rollback drops them) and sent after
commit. Each one is a row in the immutable messages log with a cost estimate.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from . import clock
from .config import get_settings
from .db import fetchall, fetchone, fetchval, transaction
from . import catalog as C
from . import channels, sms
from .access import outbound_held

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
    if kind in C.ANSWERS:
        return [C.word(C.ANSWERS[kind])]
    if kind or seller["status"] == "pending":
        return []                          # the answer is a name or an amount: nothing to tap
    return [[C.word(C.TELEGRAM_MENU[c][1]) for c in row] for row in C.TELEGRAM_BUTTONS]


async def send_queued(message_id) -> None:
    async with transaction() as conn:
        row = await fetchone(conn, """select m.id, m.body, m.status, m.channel, s.phone_e164, s.language, s.status as seller_status, s.id as seller_id from messages m
                                      join sellers s on s.id = m.seller_id where m.id = %s for update""", (message_id,))
        if not row or row["status"] != "queued":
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
    status, provider_id = await channels.send(row["channel"], row["phone_e164"], row["body"], buttons)
    async with transaction() as conn:
        await conn.execute("""update messages set status=%s, provider_message_id=coalesce(%s, provider_message_id),
                              cost_usd_estimate=%s where id=%s""", (status, provider_id, cost, message_id))


async def update_status(provider_message_id: str, status: str) -> None:
    async with transaction() as conn:
        await conn.execute("""update messages set status=%s where provider_message_id=%s and direction='outbound'
                              and status <> 'read'""", (status, provider_message_id))


async def resend_failed_queued() -> int:
    """Messages left 'queued' (the process stopped between commit and send) are sent by the scheduler."""
    async with transaction() as conn:
        rows = await fetchall(conn, """select id from messages where direction='outbound' and status='queued'
                                       and created_at < %s limit 50""", (clock.now() - timedelta(minutes=2),))
    for r in rows:
        await send_queued(r["id"])
    return len(rows)
