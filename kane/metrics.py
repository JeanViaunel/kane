"""Usage and health numbers for the people running Kanè (the daily digest, alerts and the admin page).

A "day" is a calendar day in Haiti (METRICS_TIMEZONE). "Active" means the seller sent at least one message.
Everything here is counts and sums: no message text and no phone number ever leaves these functions.
A nightly rollup keeps one row per day in daily_metrics, so history survives when a seller deletes their data.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal

from . import clock
from .access import day_bounds, local_day
from .db import fetchall, fetchone, fetchval

LOW_CONFIDENCE = 0.85


def _num(v):
    if isinstance(v, Decimal):
        return float(v)
    return v


async def _one(conn, sql: str, params) -> dict:
    row = await fetchone(conn, sql, params)
    return {k: _num(v) for k, v in (row or {}).items()}


async def window(conn, start: datetime, end: datetime) -> dict:
    """What happened between start and end."""
    w = (start, end)
    d: dict = {}

    rows = await fetchall(conn, """select direction, channel, kind, count(*) as n from messages
                                   where created_at >= %s and created_at < %s and seller_id is not null
                                   group by 1, 2, 3""", w)
    d["msgs_in"] = sum(r["n"] for r in rows if r["direction"] == "inbound")
    d["msgs_out"] = sum(r["n"] for r in rows if r["direction"] == "outbound")
    d["voice_in"] = sum(r["n"] for r in rows if r["direction"] == "inbound" and r["kind"] == "audio")
    by_channel: dict = {}
    for r in rows:
        c = by_channel.setdefault(r["channel"], {"in": 0, "out": 0})
        c["in" if r["direction"] == "inbound" else "out"] += r["n"]
    d["by_channel"] = by_channel

    d["active"] = await fetchval(conn, """select count(distinct m.seller_id) from messages m join sellers s on s.id = m.seller_id
                                          where m.direction = 'inbound' and m.created_at >= %s and m.created_at < %s
                                          and s.activated_at is not null""", w)
    d["msgs_per_active"] = round(d["msgs_in"] / d["active"], 1) if d["active"] else 0

    s = await _one(conn, """select count(*) as n, count(*) filter (where m.kind = 'audio') as voice,
                                   coalesce(sum(e.total_amount) filter (where e.total_amount > 0), 0) as amount,
                                   count(distinct e.seller_id) as sellers
                            from sale_events e join messages m on m.id = e.message_id
                            where e.created_at >= %s and e.created_at < %s and e.status = 'active' and e.kind = 'sale'""", w)
    d["sales"], d["sales_voice"], d["sales_amount_htg"], d["selling_sellers"] = s["n"], s["voice"], s["amount"], s["sellers"]

    rows = await fetchall(conn, """select coalesce(s.source, 'unknown') as source,
                                          coalesce((select c.channel from seller_channels c where c.seller_id = s.id
                                                    order by c.verified_at nulls last limit 1), 'unknown') as channel,
                                          count(*) as n
                                   from sellers s where s.activated_at >= %s and s.activated_at < %s group by 1, 2""", w)
    d["new_sellers"] = sum(r["n"] for r in rows)
    d["new_by_source"] = _group(rows, "source")
    d["new_by_channel"] = _group(rows, "channel")
    d["signups_started"] = await fetchval(conn, "select count(*) from sellers where created_at >= %s and created_at < %s", w)

    rows = await fetchall(conn, """select status, count(*) as n from summaries where created_at >= %s and created_at < %s
                                   group by 1""", w)
    d["summaries"] = {r["status"]: r["n"] for r in rows}
    d["report_views"] = await fetchval(conn, "select count(*) from report_views where created_at >= %s and created_at < %s", w)

    c = await _one(conn, """select (select coalesce(sum(cost_usd_estimate), 0) from parse_runs
                                    where created_at >= %(s)s and created_at < %(e)s) as llm,
                                   (select coalesce(sum(cost_usd_estimate), 0) from messages
                                    where direction = 'outbound' and created_at >= %(s)s and created_at < %(e)s) as messaging""",
                     {"s": start, "e": end})
    d["cost_llm_usd"], d["cost_messaging_usd"] = round(c["llm"], 4), round(c["messaging"], 4)
    d["cost_usd"] = round(c["llm"] + c["messaging"], 4)
    d["cost_per_active_usd"] = round(d["cost_usd"] / d["active"], 4) if d["active"] else 0

    h = await _one(conn, """select
        (select count(*) from job_failures where created_at >= %(s)s and created_at < %(e)s) as job_failures,
        (select count(*) from parse_runs where created_at >= %(s)s and created_at < %(e)s
           and error is not null and parser <> 'rules') as parse_errors,
        (select count(*) from parse_runs where created_at >= %(s)s and created_at < %(e)s and error is null
           and (output->>'confidence')::real < %(low)s) as low_confidence,
        (select count(*) from parse_runs where created_at >= %(s)s and created_at < %(e)s
           and output->>'clarification_needed' is not null) as clarify,
        (select count(*) from sale_event_revisions where created_at >= %(s)s and created_at < %(e)s) as corrections,
        (select count(*) from messages where direction = 'inbound' and kind = 'audio' and transcript is null
           and created_at >= %(s)s and created_at < %(e)s) as voice_failed,
        (select count(*) from messages where direction = 'outbound' and status = 'failed'
           and created_at >= %(s)s and created_at < %(e)s) as send_failed,
        (select count(*) from messages where direction = 'outbound' and status = 'held'
           and created_at >= %(s)s and created_at < %(e)s) as held,
        (select count(*) from messages where direction = 'inbound' and status = 'rate_limited'
           and created_at >= %(s)s and created_at < %(e)s) as rate_limited""",
                     {"s": start, "e": end, "low": LOW_CONFIDENCE})
    d["health"] = h

    lat = await _one(conn, """
        select percentile_cont(0.5) within group (order by secs) as p50, percentile_cont(0.9) within group (order by secs) as p90
        from (select extract(epoch from (select min(o.created_at) from messages o
                                         where o.seller_id = i.seller_id and o.direction = 'outbound'
                                         and o.created_at >= i.created_at and o.created_at < i.created_at + interval '10 minutes')
                                   - i.created_at) as secs
              from messages i where i.direction = 'inbound' and i.created_at >= %s and i.created_at < %s) x
        where secs is not null""", w)
    d["reply_seconds_p50"] = round(lat.get("p50") or 0, 1)
    d["reply_seconds_p90"] = round(lat.get("p90") or 0, 1)
    return d


def _group(rows: list[dict], key: str) -> dict:
    out: dict = {}
    for r in rows:
        out[r[key]] = out.get(r[key], 0) + r["n"]
    return out


async def snapshot(conn, at: datetime) -> dict:
    """Where things stood at one moment: sellers, active in the last 7 and 30 days, retention."""
    s = await _one(conn, """select
        count(*) filter (where activated_at < %(at)s and access <> 'blocked') as sellers,
        count(*) filter (where activated_at is null and created_at < %(at)s) as signing_up,
        count(*) filter (where access = 'paused') as paused,
        count(*) filter (where access = 'blocked') as blocked,
        count(*) filter (where activated_at < %(at)s and not messaging_opt_in) as opted_out
        from sellers""", {"at": at})

    async def active_between(a, b) -> int:
        return await fetchval(conn, """select count(distinct m.seller_id) from messages m join sellers s on s.id = m.seller_id
                                       where m.direction = 'inbound' and m.created_at >= %s and m.created_at < %s
                                       and s.activated_at is not null""", (a, b))

    s["active_7d"] = await active_between(at - timedelta(days=7), at)
    s["active_30d"] = await active_between(at - timedelta(days=30), at)
    for days in (7, 30):
        r = await _one(conn, """select count(*) as cohort,
                                       count(*) filter (where exists (select 1 from messages m where m.seller_id = s.id
                                           and m.direction = 'inbound' and m.created_at >= %(from)s and m.created_at < %(at)s)) as kept
                                from sellers s where s.activated_at < %(from)s and s.access <> 'blocked'""",
                         {"from": at - timedelta(days=days), "at": at})
        s[f"retention_{days}d"] = {"kept": r["kept"], "of": r["cohort"]}
    s["parse_pending"] = await fetchval(conn, "select count(*) from messages where status = 'parse_pending'")
    return s


async def counters(conn, day: date) -> dict:
    rows = await fetchall(conn, "select name, n from ops_counters where day = %s", (day,))
    return {r["name"]: r["n"] for r in rows}


async def day_metrics(conn, day: date) -> dict:
    """The full set for one Haiti day. For today, it covers the day so far."""
    start, end = day_bounds(day)
    end = min(end, clock.now())
    d = await window(conn, start, end)
    d.update(await snapshot(conn, end))
    c = await counters(conn, day)
    d["turned_away"] = c.get("turned_away", 0)
    d["signup_full"] = c.get("signup_full", 0)
    d["day"] = day.isoformat()
    d["complete"] = end >= day_bounds(day)[1]
    return d


async def rollup(conn, max_days: int = 60) -> int:
    """Stores every finished day not stored yet (yesterday at most). Cheap to call every minute."""
    yesterday = local_day() - timedelta(days=1)
    last = await fetchval(conn, "select max(day) from daily_metrics")
    if last is not None and last >= yesterday:
        return 0
    if last is None:
        first = await fetchval(conn, "select min(created_at) from sellers")
        if first is None:
            return 0
        start_day = max(local_day(first), yesterday - timedelta(days=max_days - 1))
    else:
        start_day = last + timedelta(days=1)
    n = 0
    day = start_day
    while day <= yesterday and n < max_days:
        data = await day_metrics(conn, day)
        await conn.execute("""insert into daily_metrics (day, data, computed_at) values (%s,%s,%s)
                              on conflict (day) do update set data = excluded.data, computed_at = excluded.computed_at""",
                           (day, json.dumps(data, default=str), clock.now()))
        day += timedelta(days=1)
        n += 1
    return n


async def series(conn, days: int = 30) -> list[dict]:
    """The last `days` days, oldest first: stored days from the rollup, today live."""
    today = local_day()
    first = today - timedelta(days=days - 1)
    rows = await fetchall(conn, "select day, data from daily_metrics where day >= %s and day < %s order by day",
                          (first, today))
    stored = {r["day"]: r["data"] for r in rows}
    out = []
    for i in range(days):
        day = first + timedelta(days=i)
        if day == today:
            out.append(await day_metrics(conn, day))
        else:
            out.append(stored.get(day) or {"day": day.isoformat(), "missing": True})
    return out
