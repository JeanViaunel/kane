"""Sales report page: how much a seller sold over a day, a week or a month.

Sellers ask for it in the chat (RAPÒ, RAPÒ YÈ, RAPÒ SEMÈN, RAPÒ MWA, RAPÒ 15/12) and get a signed link
like the data export. The page lets them move to the day, week or month before or after.

Every number comes from the ledger (sale_events, sale_items, debt_entries), never from the model.
The page is plain HTML with inline CSS and an inline SVG chart: no scripts, no outside files, so it
loads on a slow phone connection and prints cleanly.

Layout, top to bottom (the order a seller reads it in):
  1. Period: Day / Week / Month switch, with arrows to the period before and after.
  2. Headline: total sold, change against the same span of the period before, number of sales.
  3. Money: cash sales, credit given, credit paid back, and what came into their hands.
  4. Chart: sales per hour (day) or per day (week, month), with the average and the best bar named.
  5. Best sellers: top products by amount, with their share of the total.
  6. Day only: every sale of the day. Week and month: a day-by-day table under the chart.
  7. Profit, when the seller has logged purchases: profit on the sales that have a cost.
  8. Credit: who owes money now, and who she owes (suppliers).
  9. Sòl: her savings circle, one dot per round.
 10. To check: returns, cancelled, unpriced and flagged sales, only when there are some.
 11. Footnote: sales, not profit (or how profit is worked out, once there are purchases).

Days the seller marked "no market" are left out of the averages and shown as closed in the chart.
"""
from __future__ import annotations

import html
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import quote

from . import catalog as C
from . import clock, market, stock, suppliers
from . import sol as solmod
from .config import get_settings
from .db import fetchall, fetchone
from .ledger import debtors, fmt_amount, item_text, tz_of
from .normalize import money, norm_word

PERIODS = ("day", "week", "month")
TOP_PRODUCTS = 5
DEBTORS_SHOWN = 3
SALES_LISTED = 60


# ---------------------------------------------------------------------------
# Periods

def _month_start(d: date) -> date:
    return d.replace(day=1)


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def period_dates(p: str, anchor: date) -> tuple[date, date]:
    """First day and the day after the last day of the day, week (Monday first) or month holding anchor."""
    if p == "day":
        return anchor, anchor + timedelta(days=1)
    if p == "week":
        start = anchor - timedelta(days=anchor.weekday())
        return start, start + timedelta(days=7)
    start = _month_start(anchor)
    return start, _add_months(start, 1)


def shift(p: str, anchor: date, n: int) -> date:
    """The anchor of the period n steps before (n < 0) or after (n > 0)."""
    if p == "day":
        return anchor + timedelta(days=n)
    if p == "week":
        return anchor + timedelta(days=7 * n)
    return _add_months(anchor, n)


def today_local(seller: dict) -> date:
    return clock.now().astimezone(tz_of(seller)).date()


def period_from_text(text: str, seller: dict) -> tuple[str, date]:
    """'rapo' -> today, 'rapo ye' -> yesterday, 'rapo semen (pase)', 'rapo mwa (pase)', 'rapo 15/12' -> that day."""
    s = norm_word(text or "")
    today = today_local(seller)
    last = bool(re.search(r"\b(pase|last|previous|denye)\b", s))
    if re.search(r"\b(semen|week|semaine)\b", s):
        return "week", shift("week", today, -1) if last else today
    if re.search(r"\b(mwa|month|mois)\b", s):
        return "month", shift("month", today, -1) if last else today
    if re.search(r"\b(ye|aye|yesterday|hier)\b", s):
        return "day", today - timedelta(days=1)
    m = re.search(r"\b(\d{1,2})[ ./-](\d{1,2})(?:[ ./-](\d{2,4}))?\b", s)
    if m:
        day, month = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else today.year
        if year < 100:
            year += 2000
        try:
            d = date(year, month, day)
        except ValueError:
            return "day", today
        if not m.group(3) and d > today:
            d = d.replace(year=d.year - 1)
        return "day", min(d, today)
    return "day", today


def parse_query(p: str | None, d: str | None, seller: dict) -> tuple[str, date]:
    p = p if p in PERIODS else "day"
    today = today_local(seller)
    try:
        anchor = date.fromisoformat(d) if d else today
    except ValueError:
        anchor = today
    return p, min(anchor, today)


def report_url(seller_id, p: str, anchor: date, token: str | None = None) -> str:
    from .export import make_token   # export imports nothing from here; kept local to avoid a cycle
    token = token or make_token(seller_id)
    return f"{get_settings().public_base_url.rstrip('/')}/r/{token}/rapo?p={p}&d={anchor.isoformat()}"


def _month_name(d: date) -> str:
    return C.word(C.MONTHS[d.month - 1])


def _weekday(d: date) -> str:
    return C.word(C.WEEKDAYS[d.weekday()])


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def day_label(d: date, weekday: bool = True) -> str:
    text = f"{d.day} {_month_name(d)} {d.year}"
    return f"{_cap(_weekday(d))} {text}" if weekday else text


def period_label(p: str, anchor: date) -> str:
    start, end = period_dates(p, anchor)
    last = end - timedelta(days=1)
    if p == "day":
        return day_label(start)
    if p == "month":
        return _cap(f"{_month_name(start)} {start.year}")
    if start.month == last.month:
        return f"{start.day} – {last.day} {_month_name(last)} {last.year}"
    if start.year == last.year:
        return f"{start.day} {_month_name(start)} – {last.day} {_month_name(last)} {last.year}"
    return f"{day_label(start, False)} – {day_label(last, False)}"


def chat_label(p: str, anchor: date, seller: dict) -> str:
    """Short name of the period for the chat message: 'jodi a', 'semèn sa a', '15 desanm 2026'."""
    today = today_local(seller)
    if p == "day" and anchor == today:
        return C.word(C.RANGE_NAMES["today"]).lower()
    if p == "day" and anchor == today - timedelta(days=1):
        return C.word(C.RANGE_NAMES["yesterday"]).lower()
    if p == "week":
        cur = period_dates("week", today)[0]
        start = period_dates("week", anchor)[0]
        if start == cur:
            return C.word(C.RANGE_NAMES["this_week"]).lower()
        if start == cur - timedelta(days=7):
            return C.word(C.RANGE_NAMES["last_week"]).lower()
    if p == "month":
        cur = _month_start(today)
        start = _month_start(anchor)
        if start == cur:
            return C.word(C.RANGE_NAMES["this_month"]).lower()
        if start == _add_months(cur, -1):
            return C.word(C.RANGE_NAMES["last_month"]).lower()
    return period_label(p, anchor)


# ---------------------------------------------------------------------------
# Numbers

def _local_dt(d: date, seller: dict) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=tz_of(seller))


async def _events(conn, seller: dict, start: datetime, end: datetime) -> list[dict]:
    return await fetchall(conn, """
        select e.id, e.occurred_at, e.kind, e.status, e.total_amount, e.on_credit, e.flag, c.name_raw as customer
        from sale_events e left join customers c on c.id = e.customer_id
        where e.seller_id = %s and e.occurred_at >= %s and e.occurred_at < %s
        order by e.occurred_at""", (seller["id"], start, end))


async def _items(conn, seller: dict, start: datetime, end: datetime) -> list[dict]:
    return await fetchall(conn, """
        select i.sale_event_id, i.product_norm, i.product_raw, i.quantity, i.unit, i.line_amount, i.is_return
        from sale_items i join sale_events e on e.id = i.sale_event_id
        where e.seller_id = %s and e.status = 'active' and e.occurred_at >= %s and e.occurred_at < %s
        order by i.id""", (seller["id"], start, end))


async def _payments(conn, seller: dict, start: datetime, end: datetime) -> float:
    v = await fetchone(conn, """
        select coalesce(-sum(amount), 0) as paid from debt_entries
        where seller_id = %s and kind = 'payment' and amount is not null
          and occurred_at >= %s and occurred_at < %s""", (seller["id"], start, end))
    return float(v["paid"])


def _f(v) -> float:
    return 0.0 if v is None else float(v)


async def figures(conn, seller: dict, start: datetime, end: datetime) -> dict:
    """Totals for [start, end). Returns are subtracted; voided sales are only counted."""
    events = await _events(conn, seller, start, end)
    active = [e for e in events if e["status"] == "active"]
    sales = [e for e in active if e["kind"] == "sale"]
    returns = [e for e in active if e["kind"] == "return"]
    gross = sum(_f(e["total_amount"]) for e in sales)
    returned = -sum(_f(e["total_amount"]) for e in returns)
    credit = sum(_f(e["total_amount"]) for e in sales if e["on_credit"])
    net = gross - returned
    return {
        "events": active,
        "n": len(sales),
        "gross": gross,
        "returns_n": len(returns),
        "returns": returned,
        "net": net,
        "credit": credit,
        "cash": net - credit,
        "paid": await _payments(conn, seller, start, end),
        "unpriced": sum(1 for e in sales if e["total_amount"] is None),
        "flagged": sum(1 for e in sales if e["flag"]),
        "voided": sum(1 for e in events if e["status"] == "voided"),
        "biggest": max((_f(e["total_amount"]) for e in sales), default=0.0),
    }


def _product_rows(items: list[dict], events: list[dict]) -> tuple[list[dict], float]:
    """Amount per product. A one-item sale counts its whole total; otherwise the item's own amount."""
    totals = {e["id"]: e["total_amount"] for e in events}
    per_event: dict = {}
    for it in items:
        per_event.setdefault(it["sale_event_id"], []).append(it)
    rows: dict[str, dict] = {}
    for eid, its in per_event.items():
        for it in its:
            sign = -1 if it["is_return"] else 1
            if len(its) == 1 and totals.get(eid) is not None:
                amount = abs(_f(totals[eid])) * sign
            elif it["line_amount"] is not None:
                amount = _f(it["line_amount"]) * sign
            else:
                amount = None
            r = rows.setdefault(it["product_norm"], {"product": it["product_norm"], "qty": 0.0, "amount": 0.0,
                                                      "unit": it["unit"], "unknown": 0})
            r["qty"] += _f(it["quantity"]) * sign
            if amount is None:
                r["unknown"] += 1
            else:
                r["amount"] += amount
    out = [r for r in rows.values() if r["qty"] > 0 or r["amount"] > 0]
    out.sort(key=lambda r: (-r["amount"], -r["qty"], r["product"]))
    known = sum(max(r["amount"], 0) for r in out)
    return out, known


def _buckets(p: str, start_d: date, end_d: date, events: list[dict], seller: dict) -> list[dict]:
    tz = tz_of(seller)
    if p == "day":
        hours = [0.0] * 24
        counts = [0] * 24
        for e in events:
            h = e["occurred_at"].astimezone(tz).hour
            hours[h] += _f(e["total_amount"])
            counts[h] += 1 if e["kind"] == "sale" else 0
        used = [h for h in range(24) if counts[h] or hours[h]]
        lo = min([6] + used)
        hi = max([20] + used)
        return [{"key": h, "label": f"{h}è" if C.lang() == 0 else f"{h}h", "amount": hours[h], "n": counts[h],
                 "title": f"{h:02d}:00 – {h:02d}:59"} for h in range(lo, hi + 1)]
    days = {}
    d = start_d
    while d < end_d:
        days[d] = {"key": d, "amount": 0.0, "n": 0}
        d += timedelta(days=1)
    for e in events:
        ld = e["occurred_at"].astimezone(tz).date()
        if ld in days:
            days[ld]["amount"] += _f(e["total_amount"])
            days[ld]["n"] += 1 if e["kind"] == "sale" else 0
    out = []
    for d, b in days.items():
        b["label"] = C.word(C.WEEKDAY_SHORT[d.weekday()]) if p == "week" else str(d.day)
        b["title"] = day_label(d)
        out.append(b)
    return out


async def build(conn, seller: dict, p: str, anchor: date) -> dict:
    tz = tz_of(seller)
    now = clock.now().astimezone(tz)
    start_d, end_d = period_dates(p, anchor)
    start, end = _local_dt(start_d, seller), _local_dt(end_d, seller)
    in_progress = start <= now < end
    span_end = min(now, end)

    cur = await figures(conn, seller, start, end)
    items = await _items(conn, seller, start, end)
    products, known = _product_rows(items, cur["events"])

    # Compare with the same span of the period before: Dec 1-17 against Nov 1-17, today until now
    # against yesterday until the same hour.
    prev_anchor = shift(p, anchor, -1)
    ps_d, pe_d = period_dates(p, prev_anchor)
    p_start, p_end = _local_dt(ps_d, seller), _local_dt(pe_d, seller)
    if in_progress:
        p_end = min(p_end, p_start + (span_end - start))
    prev = await figures(conn, seller, p_start, p_end)

    buckets = _buckets(p, start_d, end_d, cur["events"], seller)
    closed = await market.closed_between(conn, seller["id"], start_d, end_d)
    for b in buckets:
        if p != "day" and b["key"] in closed:
            b["closed"] = True
            b["reason"] = closed[b["key"]]
    last_day = min(now.date(), end_d - timedelta(days=1))
    closed_elapsed = sum(1 for d in closed if d <= last_day)
    elapsed_days = max(1, (last_day - start_d).days + 1 - closed_elapsed)
    if p != "day":
        if in_progress:
            buckets_shown = [b for b in buckets if b["key"] <= now.date()]
        else:
            buckets_shown = buckets
        days_with_sales = sum(1 for b in buckets_shown if b["n"])
    else:
        days_with_sales = 1 if cur["n"] else 0
    best = max(buckets, key=lambda b: b["amount"]) if buckets and max(b["amount"] for b in buckets) > 0 else None

    debts = await debtors(conn, seller["id"])
    prof = await stock.profit(conn, seller, start, end)
    owe = await suppliers.owed(conn, seller["id"])
    s = await solmod.active(conn, seller["id"])
    sol_st = await solmod.status(conn, seller, s) if s else None
    return {
        "closed": closed, "closed_elapsed": closed_elapsed, "profit": prof, "owe": owe,
        "owe_total": sum(o["balance"] for o in owe), "sol": sol_st,
        "p": p, "anchor": anchor, "start": start_d, "end": end_d, "in_progress": in_progress,
        "is_future": start > now, "now": now,
        "cur": cur, "prev": prev, "prev_anchor": prev_anchor,
        "products": products, "products_known": known,
        "buckets": buckets, "best": best, "elapsed_days": elapsed_days, "days_with_sales": days_with_sales,
        "items": items, "debtors": debts, "debt_total": sum(d["balance"] for d in debts),
    }


# ---------------------------------------------------------------------------
# Page

def _e(s) -> str:
    return html.escape(str(s), quote=True)


def _amt(v: float, seller: dict) -> str:
    return _e(fmt_amount(v, seller))


def _num(v: float) -> str:
    return _e(money(v))


def _unit() -> str:
    return _e(C.word(C.CURRENCY_NAMES["HTG"]))


def L(key: str, **kw) -> str:
    text = C.word(C.REPORT[key])
    return _e(text.format(**kw) if kw else text)


CSS = """
:root{color-scheme:light;--bg:#f5f3ee;--card:#ffffff;--ink:#191919;--ink2:#5c5c5c;--ink3:#8a8a8a;--line:#e6e2d9;
--bar:#257de0;--bar2:#bcd5f4;--up:#0b7a35;--down:#b4232a;--credit:#9a5b00;--creditbg:#fdf1dc;--chip:#eef4fc;
--warnbg:#fff7e6}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#121212;--card:#1d1d1d;--ink:#efefef;--ink2:#b3b3b3;
--ink3:#8c8c8c;--line:#333;--bar:#338ced;--bar2:#2a4a70;--up:#4cc77a;--down:#f27b80;--credit:#f0b24f;
--creditbg:#3a2c12;--chip:#1f2c3d;--warnbg:#2e2614}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
-webkit-text-size-adjust:100%}
main{max-width:640px;margin:0 auto;padding:16px 14px 40px}
header .brand{font-size:13px;letter-spacing:.04em;text-transform:uppercase;color:var(--ink3);margin:0}
header h1{font-size:22px;margin:2px 0 12px}
.seg{display:flex;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:3px;gap:3px}
.seg a{flex:1;text-align:center;padding:9px 0;border-radius:9px;color:var(--ink2);text-decoration:none;font-weight:600;font-size:15px}
.seg a[aria-current=page]{background:var(--bar);color:#fff}
.nav{display:flex;align-items:center;justify-content:space-between;margin:14px 0 4px;gap:8px}
.nav a,.nav span.off{width:44px;height:44px;display:flex;align-items:center;justify-content:center;border-radius:50%;
background:var(--card);border:1px solid var(--line);color:var(--ink);text-decoration:none;font-size:22px;flex:none}
.nav span.off{opacity:.35}
.nav h2{font-size:18px;margin:0;text-align:center}
.note{color:var(--ink3);font-size:13px;text-align:center;margin:0 0 10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px;margin:12px 0}
.card h3{font-size:15px;margin:0 0 10px;color:var(--ink2);font-weight:600}
.hero .lbl{color:var(--ink2);font-size:15px;margin:0}
.hero .big{font-size:40px;font-weight:750;letter-spacing:-.02em;line-height:1.1;margin:4px 0 8px;font-variant-numeric:tabular-nums}
.hero .big small{font-size:18px;font-weight:600;color:var(--ink2);margin-left:6px}
.chip{display:inline-block;padding:4px 10px;border-radius:999px;background:var(--chip);font-size:14px;font-weight:600}
.chip.up{color:var(--up)}.chip.down{color:var(--down)}.chip.same{color:var(--ink2)}
.hero .sub{color:var(--ink2);font-size:14px;margin:10px 0 0}
.tiles{display:flex;flex-direction:column}
.tile{display:flex;justify-content:space-between;align-items:baseline;gap:10px;padding:7px 0}
.tile .k{font-size:15px;color:var(--ink2);margin:0;display:flex;align-items:center;gap:8px}
.tile .k i{width:10px;height:10px;border-radius:3px;display:inline-block}
.tile .v{font-size:16px;font-weight:600;margin:0;font-variant-numeric:tabular-nums;white-space:nowrap}
.inhand{display:flex;justify-content:space-between;align-items:baseline;gap:8px;margin-top:6px;padding-top:12px;border-top:1px solid var(--line)}
.inhand span{font-weight:600;color:var(--ink)!important}
.inhand b{font-size:18px;font-variant-numeric:tabular-nums}
.inhand span{color:var(--ink2);font-size:14px}
.chart svg{width:100%;height:auto;display:block}
.chart text{fill:var(--ink3);font-size:11px;font-family:inherit}
.chart .avg{stroke:var(--ink3);stroke-dasharray:4 4;stroke-width:1}
.chart .bar{fill:var(--bar)}
.chart .base{stroke:var(--line);stroke-width:1}
.facts{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
.facts p{margin:0;font-size:14px;color:var(--ink2)}.facts b{display:block;color:var(--ink);font-size:15px}
.prod{list-style:none;margin:0;padding:0}
.prod li{padding:9px 0;border-top:1px solid var(--line)}
.prod li:first-child{border-top:0;padding-top:0}
.prod .row{display:flex;justify-content:space-between;gap:10px}
.prod .name{font-weight:600}
.prod .amt{font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}
.prod .meta{display:flex;align-items:center;gap:8px;margin-top:5px;color:var(--ink3);font-size:13px}
.prod .track{flex:1;height:6px;background:var(--line);border-radius:4px;overflow:hidden}
.prod .fill{display:block;height:100%;background:var(--bar);border-radius:4px}
.sales{list-style:none;margin:0;padding:0}
.sales li{display:flex;gap:10px;padding:9px 0;border-top:1px solid var(--line);align-items:flex-start}
.sales li:first-child{border-top:0;padding-top:0}
.sales .t{color:var(--ink3);font-size:13px;width:44px;flex:none;padding-top:2px;font-variant-numeric:tabular-nums}
.sales .w{flex:1;min-width:0}
.sales .a{font-weight:700;white-space:nowrap;font-variant-numeric:tabular-nums}
.tag{display:inline-block;font-size:11.5px;font-weight:700;padding:1px 7px;border-radius:999px;margin-left:4px;vertical-align:1px}
.tag.cr{background:var(--creditbg);color:var(--credit)}
.tag.rt{background:var(--chip);color:var(--ink2)}
.tag.fl{background:var(--warnbg);color:var(--credit)}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:6px 4px;border-top:1px solid var(--line)}th{color:var(--ink2);font-weight:600}
td.r,th.r{text-align:right}
details summary{cursor:pointer;color:var(--bar);font-weight:600;font-size:14px;margin-top:12px}
.debt{display:flex;justify-content:space-between;padding:7px 0;border-top:1px solid var(--line)}
.debt:first-of-type{border-top:0}
.checks{margin:0;padding-left:18px;color:var(--ink2);font-size:14px}.checks li{margin:4px 0}
.empty{text-align:center;color:var(--ink2);padding:8px 0}
footer{color:var(--ink3);font-size:13px;margin-top:18px}
footer a{color:var(--bar)}
@media (max-width:380px){.hero .big{font-size:34px}}
@media print{body{background:#fff}.seg,.nav a,.nav span.off,details summary{display:none}.card{break-inside:avoid;border-color:#ccc}}
"""


def _change_chip(cur: float, prev: float, data: dict) -> str:
    p = data["p"]
    if data["in_progress"]:
        ref = L({"day": "vs_day_so_far", "week": "vs_week_so_far", "month": "vs_month_so_far"}[p])
    else:
        ref = L({"day": "vs_day", "week": "vs_week", "month": "vs_month"}[p])
    if prev <= 0:
        if cur <= 0:
            return ""
        return f'<span class="chip same">{L("no_compare", ref=ref)}</span>'
    pct = round((cur - prev) / prev * 100)
    if pct == 0:
        return f'<span class="chip same">= {L("same_as", ref=ref)}</span>'
    cls, arrow = ("up", "▲") if pct > 0 else ("down", "▼")
    return (f'<span class="chip {cls}">{arrow} {abs(pct)}% {L("more_than" if pct > 0 else "less_than", ref=ref)}</span>')


def _chart(data: dict, seller: dict) -> str:
    buckets = data["buckets"]
    if data["p"] != "day" and data["in_progress"]:
        visible_until = data["now"].date()
    else:
        visible_until = None
    W, H, top, bottom, left = 340, 170, 18, 22, 4
    n = len(buckets)
    vmax = max((b["amount"] for b in buckets), default=0)
    if vmax <= 0:
        return ""
    slot = (W - left) / n
    bw = max(3.0, min(28.0, slot * 0.66))
    plot_h = H - top - bottom
    shown = [b for b in buckets if (visible_until is None or b["key"] <= visible_until) and not b.get("closed")]
    avg = (sum(b["amount"] for b in shown) / len(shown)) if shown else 0
    best = data["best"]
    parts = [f'<line class="base" x1="0" y1="{H - bottom}" x2="{W}" y2="{H - bottom}"/>']
    every = 1 if n <= 8 else (2 if n <= 24 else 5)
    for i, b in enumerate(buckets):
        x = left + i * slot + (slot - bw) / 2
        h = 0 if b["amount"] <= 0 else max(2.0, b["amount"] / vmax * plot_h)
        y = H - bottom - h
        tip = f'{b["title"]}: {fmt_amount(b["amount"], seller)} · {b["n"]} {C.word(C.REPORT["sales_word"])}'
        if b.get("closed"):
            tip = f'{b["title"]}: {C.word(C.REPORT["closed_tag"])}' + (f' ({b["reason"]})' if b.get("reason") else "")
            parts.append(f'<text x="{x + bw / 2:.1f}" y="{H - bottom - 4}" text-anchor="middle" '
                         f'style="fill:var(--ink3);font-size:10px">✕</text>')
        if h:
            r = min(4.0, bw / 2, h)
            cls = "bar"
            # Rounded at the top, square at the baseline.
            parts.append(f'<path class="{cls}" d="M{x:.1f},{H - bottom} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} '
                         f'H{x + bw - r:.1f} Q{x + bw:.1f},{y:.1f} {x + bw:.1f},{y + r:.1f} V{H - bottom} Z"/>')
        # A bigger invisible target for the native tooltip.
        parts.append(f'<rect x="{left + i * slot:.1f}" y="{top}" width="{slot:.1f}" height="{plot_h}" fill="transparent">'
                     f'<title>{_e(tip)}</title></rect>')
        if i % every == 0 or (i == n - 1 and (n - 1) % every >= every / 2):
            parts.append(f'<text x="{x + bw / 2:.1f}" y="{H - 6}" text-anchor="middle">{_e(b["label"])}</text>')
    if best is not None:
        i = buckets.index(best)
        x = left + i * slot + slot / 2
        y = H - bottom - best["amount"] / vmax * plot_h - 5
        anchor = "start" if i < n * 0.15 else ("end" if i > n * 0.85 else "middle")
        parts.append(f'<text x="{x:.1f}" y="{max(y, 11):.1f}" text-anchor="{anchor}" font-weight="700" '
                     f'style="fill:var(--ink)">{_num(best["amount"])}</text>')
    show_avg = avg > 0 and len(shown) > 1 and data["p"] != "day"
    if show_avg:
        ay = H - bottom - avg / vmax * plot_h
        parts.append(f'<line class="avg" x1="0" y1="{ay:.1f}" x2="{W}" y2="{ay:.1f}"/>')
    title = L("chart_hour" if data["p"] == "day" else "chart_day")
    aria = L("chart_aria", best=(best["title"] if best else "-"), amount=fmt_amount(best["amount"], seller) if best else "-")
    legend = f'<p class="note" style="text-align:left;margin:6px 0 0">┄ {L("avg_line")}</p>' if show_avg else ""
    if data.get("closed_elapsed") and data["p"] != "day":
        legend += (f'<p class="note" style="text-align:left;margin:4px 0 0">✕ {L("closed_tag")} · '
                   f'{L("closed_note", n=data["closed_elapsed"])}</p>')
    return (f'<section class="card chart"><h3>{title}</h3>'
            f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{aria}">{"".join(parts)}</svg>{legend}')


def _products(data: dict, seller: dict) -> str:
    rows = data["products"]
    if not rows:
        return ""
    known = data["products_known"] or 0
    top = rows[:TOP_PRODUCTS]
    rest = rows[TOP_PRODUCTS:]
    out = [f'<section class="card"><h3>{L("best_sellers")}</h3><ul class="prod">']
    for r in top:
        share = (max(r["amount"], 0) / known * 100) if known else 0
        qty = C.word(C.REPORT["qty_sold"]).format(q=money(r["qty"]) + (f' {r["unit"]}' if r["unit"] and r["unit"] != "unit" else ""))
        amt = _amt(r["amount"], seller) if r["amount"] or not r["unknown"] else "?"
        out.append(f'<li><div class="row"><span class="name">{_e(_cap(r["product"]))}</span><span class="amt">{amt}</span></div>'
                   f'<div class="meta"><span>{_e(qty)}</span><span class="track"><span class="fill" style="width:{share:.0f}%"></span></span>'
                   f'<span>{share:.0f}%</span></div></li>')
    if rest:
        amount = sum(max(r["amount"], 0) for r in rest)
        share = amount / known * 100 if known else 0
        out.append(f'<li><div class="row"><span class="name">{L("others", n=len(rest))}</span><span class="amt">{_amt(amount, seller)}</span></div>'
                   f'<div class="meta"><span class="track"><span class="fill" style="width:{share:.0f}%"></span></span><span>{share:.0f}%</span></div></li>')
    out.append("</ul>")
    if any(r["unknown"] for r in rows):
        out.append(f'<p class="note" style="text-align:left;margin:10px 0 0">{L("product_gap")}</p>')
    out.append("</section>")
    return "".join(out)


def _sales_list(data: dict, seller: dict) -> str:
    events = data["cur"]["events"]
    if not events:
        return ""
    tz = tz_of(seller)
    items: dict = {}
    for it in data["items"]:
        items.setdefault(it["sale_event_id"], []).append(item_text(it))
    out = [f'<section class="card"><h3>{L("all_sales", n=data["cur"]["n"])}</h3><ul class="sales">']
    for e in list(reversed(events))[:SALES_LISTED]:
        t = e["occurred_at"].astimezone(tz).strftime("%H:%M")
        what = _e(", ".join(items.get(e["id"], [])) or "—")
        tags = ""
        if e["kind"] == "return":
            tags += f'<span class="tag rt">{L("tag_return")}</span>'
        if e["on_credit"]:
            who = f' · {_e(e["customer"])}' if e["customer"] else ""
            tags += f'<span class="tag cr">{L("tag_credit")}{who}</span>'
        if e["flag"]:
            tags += f'<span class="tag fl">{L("tag_check")}</span>'
        amt = _amt(_f(e["total_amount"]), seller) if e["total_amount"] is not None else "?"
        out.append(f'<li><span class="t">{t}</span><span class="w">{what}{tags}</span><span class="a">{amt}</span></li>')
    out.append("</ul>")
    if len(events) > SALES_LISTED:
        out.append(f'<p class="note">{L("more_sales", n=len(events) - SALES_LISTED)}</p>')
    out.append("</section>")
    return "".join(out)


def _day_table(data: dict, seller: dict) -> str:
    rows = [b for b in data["buckets"] if not data["in_progress"] or b["key"] <= data["now"].date()]
    if not rows:
        return ""
    def tag(b):
        return f' <span class="tag rt">{L("closed_tag")}</span>' if b.get("closed") else ""
    body = "".join(f'<tr><td>{_e(b["title"])}{tag(b)}</td><td class="r">{b["n"]}</td><td class="r">{_amt(b["amount"], seller)}</td></tr>'
                   for b in rows)
    return (f'<details><summary>{L("day_by_day")}</summary><table><thead><tr><th>{L("col_day")}</th>'
            f'<th class="r">{L("col_sales")}</th><th class="r">{L("col_amount")}</th></tr></thead><tbody>{body}</tbody></table></details>')


def _debts(data: dict, seller: dict) -> str:
    debts = data["debtors"]
    if not debts:
        return ""
    rows = "".join(f'<div class="debt"><span>{_e(d["name_raw"])}</span><b>{_amt(d["balance"], seller)}</b></div>'
                   for d in debts[:DEBTORS_SHOWN])
    more = f'<p class="note" style="text-align:left;margin:8px 0 0">{L("debt_more", n=len(debts) - DEBTORS_SHOWN)}</p>' \
        if len(debts) > DEBTORS_SHOWN else ""
    return (f'<section class="card"><h3>{L("owed_now")}</h3>'
            f'<p style="margin:0 0 8px"><b style="font-size:20px">{_amt(data["debt_total"], seller)}</b> '
            f'<span style="color:var(--ink2)">· {L("debt_people", n=len(debts))}</span></p>{rows}{more}</section>')


def _profit(data: dict, seller: dict) -> str:
    pr = data.get("profit")
    if not pr or not pr["has_costs"] or (pr["covered_n"] == 0 and pr["uncovered_n"] == 0):
        return ""
    out = [f'<section class="card"><h3>{L("profit_title")}</h3>']
    if pr["covered_n"] == 0:
        out.append(f'<p class="empty">{L("profit_none_period")}</p>')
    else:
        loss = pr["profit"] < 0
        color = "var(--down)" if loss else "var(--up)"
        out.append(f'<p class="lbl" style="margin:0;color:var(--ink2)">{L("profit_loss_big" if loss else "profit_big")}</p>'
                   f'<p style="font-size:30px;font-weight:750;margin:2px 0 6px;color:{color};font-variant-numeric:tabular-nums">'
                   f'{_num(abs(pr["profit"]))}<small style="font-size:15px;color:var(--ink2);margin-left:6px">{_unit()}</small></p>')
        if pr["margin"] is not None and not loss:
            out.append(f'<span class="chip same">{L("profit_margin", pct=pr["margin"])}</span>')
        out.append(f'<div class="tiles" style="margin-top:10px">'
                   f'<div class="tile"><p class="k">{L("profit_sales")}</p><p class="v">{_amt(pr["revenue"], seller)}</p></div>'
                   f'<div class="tile"><p class="k">{L("profit_cost")}</p><p class="v">− {_amt(pr["cost"], seller)}</p></div></div>')
        top = [r for r in pr["products"] if r["revenue"] > 0][:4]
        if len(top) > 1:
            rows = "".join(f'<div class="debt"><span>{_e(_cap(r["product"]))}</span><b>{_amt(r["profit"], seller)}</b></div>'
                           for r in top)
            out.append(f'<p class="note" style="text-align:left;margin:12px 0 4px">{L("profit_by_product")}</p>{rows}')
    if pr["uncovered_n"]:
        out.append(f'<p class="note" style="text-align:left;margin:10px 0 0">'
                   f'{L("profit_gap", n=pr["uncovered_n"], amount=fmt_amount(pr["uncovered"], seller), products=", ".join(pr["missing"]) or "?")}</p>')
    out.append("</section>")
    return "".join(out)


def _owe(data: dict, seller: dict) -> str:
    owe = data.get("owe") or []
    if not owe:
        return ""
    rows = "".join(f'<div class="debt"><span>{_e(o["name_raw"])}</span><b>{_amt(o["balance"], seller)}</b></div>'
                   for o in owe[:5])
    return (f'<section class="card"><h3>{L("you_owe")}</h3>'
            f'<p style="margin:0 0 8px"><b style="font-size:20px">{_amt(data["owe_total"], seller)}</b> '
            f'<span style="color:var(--ink2)">· {L("owe_people", n=len(owe))}</span></p>{rows}</section>')


def _sol(data: dict, seller: dict) -> str:
    st = data.get("sol")
    if not st:
        return ""
    dots = []
    for k, d in enumerate(st["rounds"], start=1):
        paid = k <= st["paid_n"]
        mine = k == st["my_turn"]
        due = d <= st["today"]
        color = "var(--bar)" if paid else ("var(--down)" if due else "var(--line)")
        ch = "★" if mine else ("●" if paid else "○")
        dots.append(f'<span title="{_e(day_label(d))}" style="color:{color};font-size:16px;letter-spacing:1px">{ch}</span>')
    status = (L("sol_behind", n=st["behind_n"], amount=fmt_amount(st["behind"], seller)) if st["behind_n"]
              else L("sol_ok"))
    tiles = [(L("sol_paid_of", paid=st["paid_n"], hands=st["hands"]), status)]
    if st["next_pay"] and st["paid_n"] < st["hands"]:
        tiles.append((L("sol_next"), _e(day_label(st["next_pay"]))))
    if st["received"] > 0:
        tiles.append((L("sol_turn"), L("sol_collected", amount=fmt_amount(st["received"], seller))))
    else:
        tiles.append((L("sol_turn"), L("sol_turn_val", date=day_label(st["my_date"]), payout=fmt_amount(st["payout"], seller))))
    tiles_html = "".join(f'<div class="tile"><p class="k">{k}</p><p class="v">{v}</p></div>' for k, v in tiles)
    line = L("sol_line", share=fmt_amount(st["share"], seller), freq=C.word(C.FREQ_NAMES[st["frequency"]]), hands=st["hands"])
    return (f'<section class="card"><h3>{L("sol_title")}</h3><p style="margin:0 0 8px;color:var(--ink2)">{line}</p>'
            f'<p style="margin:0 0 6px;line-height:1.6;word-break:break-all">{"".join(dots)}</p>'
            f'<p class="note" style="text-align:left;margin:0 0 8px">{L("sol_legend")}</p>'
            f'<div class="tiles">{tiles_html}</div></section>')


def _checks(data: dict, seller: dict) -> str:
    c = data["cur"]
    lines = []
    if c["returns_n"]:
        lines.append(L("check_returns", n=c["returns_n"], amount=fmt_amount(c["returns"], seller)))
    if c["voided"]:
        lines.append(L("check_voided", n=c["voided"]))
    if c["unpriced"]:
        lines.append(L("check_unpriced", n=c["unpriced"]))
    if c["flagged"]:
        lines.append(L("check_flagged", n=c["flagged"]))
    if not lines:
        return ""
    return (f'<section class="card"><h3>{L("to_check")}</h3><ul class="checks">'
            + "".join(f"<li>{x}</li>" for x in lines) + "</ul></section>")


def page_html(seller: dict, data: dict, token: str) -> str:
    p, anchor = data["p"], data["anchor"]
    c, prev = data["cur"], data["prev"]
    today = data["now"].date()
    base = f"/r/{quote(token)}/rapo"

    def link(pp: str, d: date) -> str:
        return f"{base}?p={pp}&amp;d={d.isoformat()}"

    tabs = "".join(
        f'<a href="{link(k, anchor)}"{" aria-current=page" if k == p else ""}>{L("tab_" + k)}</a>' for k in PERIODS)
    back = shift(p, anchor, -1)
    fwd = shift(p, anchor, 1)
    fwd_start = period_dates(p, fwd)[0]
    prev_link = f'<a href="{link(p, back)}" aria-label="{L("earlier")}">‹</a>'
    next_link = (f'<a href="{link(p, min(fwd, today))}" aria-label="{L("later")}">›</a>' if fwd_start <= today
                 else '<span class="off" aria-hidden="true">›</span>')
    note = f'<p class="note">{L("in_progress_" + p, time=data["now"].strftime("%H:%M"))}</p>' if data["in_progress"] else ""

    name = seller.get("display_name") or ""
    head = (f'<header><p class="brand">Kanè · {L("title")}</p><h1>{_e(name)}</h1></header>'
            f'<nav class="seg" aria-label="{L("period")}">{tabs}</nav>'
            f'<div class="nav">{prev_link}<h2>{_e(period_label(p, anchor))}</h2>{next_link}</div>{note}')

    if c["n"] == 0 and c["net"] == 0 and c["paid"] == 0:
        empty = (f'<section class="card hero"><p class="lbl">{L("you_sold")}</p>'
                 f'<p class="big">0<small>{_unit()}</small></p>'
                 f'<p class="empty">{L("empty", period=period_label(p, anchor))}</p></section>')
        return _wrap(seller, head + _closed_banner(data) + empty + _debts(data, seller) + _owe(data, seller)
                     + _sol(data, seller) + _footer(data, token))

    n_line = L("n_sales", n=c["n"])
    if p != "day":
        n_line += " · " + L("days_open", n=data["days_with_sales"], total=data["elapsed_days"])
    hero = (f'<section class="card hero"><p class="lbl">{L("you_sold")}</p>'
            f'<p class="big">{_num(c["net"])}<small>{_unit()}</small></p>'
            f'{_change_chip(c["net"], prev["net"], data)}'
            f'<p class="sub">{n_line}</p></section>')

    in_hand = c["cash"] + c["paid"]
    credit_note = (f'<p class="note" style="text-align:left;margin:10px 0 0">{L("credit_note", amount=fmt_amount(c["credit"], seller))}</p>'
                   if c["credit"] else "")
    money_card = (f'<section class="card"><h3>{L("money")}</h3><div class="tiles">'
                  f'<div class="tile"><p class="k">{L("cash")}</p><p class="v">{_amt(c["cash"], seller)}</p></div>'
                  f'<div class="tile"><p class="k">{L("credit_paid")}</p><p class="v">+ {_amt(c["paid"], seller)}</p></div>'
                  f'</div><div class="inhand"><span>{L("in_hand")}</span><b>{_amt(in_hand, seller)}</b></div>'
                  f'{credit_note}</section>')

    chart = _chart(data, seller)
    if chart:
        best = data["best"]
        if p == "day":
            facts = [(L("avg_sale"), fmt_amount(round(c["net"] / c["n"]), seller) if c["n"] else "—"),
                     (L("biggest_sale"), fmt_amount(c["biggest"], seller))]
            best_txt = L("best_hour", hour=best["title"]) if best else ""
        else:
            facts = [(L("avg_day"), fmt_amount(round(c["net"] / data["elapsed_days"]), seller)),
                     (L("best_day"), f'{_cap(_weekday(best["key"]))} {best["key"].day} {_month_name(best["key"])} · {fmt_amount(best["amount"], seller)}' if best else "—")]
            best_txt = ""
        facts_html = "".join(f'<p>{k}<b>{_e(v)}</b></p>' for k, v in facts)
        chart += f'<div class="facts">{facts_html}</div>'
        if best_txt:
            chart += f'<p class="note" style="text-align:left;margin:10px 0 0">{best_txt}</p>'
        if p != "day":
            chart += _day_table(data, seller)
        chart += "</section>"

    body = head + _closed_banner(data) + hero + money_card + chart + _products(data, seller) + _profit(data, seller)
    if p == "day":
        body += _sales_list(data, seller)
    body += _debts(data, seller) + _owe(data, seller) + _sol(data, seller) + _checks(data, seller) + _footer(data, token)
    return _wrap(seller, body)


def _closed_banner(data: dict) -> str:
    if data["p"] != "day" or data["anchor"] not in data.get("closed", {}):
        return ""
    reason = data["closed"][data["anchor"]]
    return (f'<section class="card" style="background:var(--warnbg)"><p style="margin:0">'
            f'{L("closed_day_banner", reason=f" ({reason})" if reason else "")}</p></section>')


def _footer(data: dict, token: str) -> str:
    has_costs = bool(data.get("profit") and data["profit"]["has_costs"])
    return (f'<footer><p>{L("profit_note" if has_costs else "not_profit")}</p>'
            f'<p>{L("made_at", time=data["now"].strftime("%d/%m/%Y %H:%M"))} · '
            f'<a href="/r/{quote(token)}">{L("all_data")}</a></p></footer>')


def _wrap(seller: dict, body: str) -> str:
    lang = C.code()
    title = f'Kanè · {C.word(C.REPORT["title"])}'
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
            f'<title>{_e(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>')


async def render(conn, seller: dict, token: str, p: str | None, d: str | None) -> str:
    C.use(seller["language"])
    period, anchor = parse_query(p, d, seller)
    data = await build(conn, seller, period, anchor)
    return page_html(seller, data, token)
