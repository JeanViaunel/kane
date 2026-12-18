"""Market-closed days (seller tool 6): days the market didn't take place (rain, roadblocks, unrest).

They stay out of averages and comparisons, so a closed day doesn't read as a bad day.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import clock
from .db import fetchall, fetchval
from .ledger import local_now
from .tools_parser import WEEKDAY_WORDS


def resolve_day(hint: str | None, seller: dict) -> date | None:
    """'jodi a', 'ye', 'avanye', 'demen', a weekday (the latest one, today included) or 'dd/mm'."""
    today = local_now(seller).date()
    h = (hint or "jodi a").strip()
    if h in ("jodi a", "jodi", "today"):
        return today
    if h in ("ye", "aye", "yesterday"):
        return today - timedelta(days=1)
    if h == "avanye":
        return today - timedelta(days=2)
    if h in ("demen", "tomorrow"):
        return today + timedelta(days=1)
    if h in WEEKDAY_WORDS:
        back = (today.weekday() - WEEKDAY_WORDS[h]) % 7
        return today - timedelta(days=back)
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})", h)
    if m:
        d, mo = int(m.group(1)), int(m.group(2))
        try:
            day = date(today.year, mo, d)
        except ValueError:
            return None
        if day > today + timedelta(days=7):
            day = day.replace(year=today.year - 1)
        return day
    return None


async def close_day(conn, seller_id, day: date, reason: str | None, msg_id) -> bool:
    """Returns False when the day was already marked (the reason is updated)."""
    existed = await fetchval(conn, "select 1 from closed_days where seller_id=%s and local_date=%s", (seller_id, day))
    await conn.execute("""insert into closed_days (seller_id, local_date, reason, message_id, created_at)
                          values (%s,%s,%s,%s,%s)
                          on conflict (seller_id, local_date) do update set reason=coalesce(excluded.reason, closed_days.reason)""",
                       (seller_id, day, reason, msg_id, clock.now()))
    return not existed


async def open_day(conn, seller_id, day: date) -> bool:
    n = await fetchval(conn, "with d as (delete from closed_days where seller_id=%s and local_date=%s returning 1) "
                             "select count(*) from d", (seller_id, day))
    return bool(n)


async def closed_between(conn, seller_id, start: date, end: date) -> dict[date, str | None]:
    """Closed days in [start, end)."""
    rows = await fetchall(conn, """select local_date, reason from closed_days where seller_id=%s
                                   and local_date >= %s and local_date < %s""", (seller_id, start, end))
    return {r["local_date"]: r["reason"] for r in rows}
