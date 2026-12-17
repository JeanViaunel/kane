"""Loan record page (tool 5): a page the seller chooses to share with a microlender or a bank.

She asks for it in the chat (FÈY PRÈ), says yes to what it shows, and gets a link that works for
LOAN_DAYS days. Only the token's sha256 is stored; FÈMEN FÈY PRÈ (or a new page) closes the old link.

The page shows month by month, for the last three full months and the month so far:
sales, market days, average per market day, purchases, estimated profit, credit given and repaid,
suppliers paid and sòl paid. It never shows customer names, supplier names or her phone number.
Every figure comes from what she recorded in Kanè; the footer says it is not audited.
"""
from __future__ import annotations

import html
from datetime import date, datetime, time, timedelta

from . import catalog as C
from . import clock, market, report, stock, suppliers
from . import sol as solmod
from .db import fetchall, fetchone, fetchval
from .ledger import fmt_amount, local_now, tz_of

MONTHS_BACK = 3
MIN_DAYS = 14


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def L(key: str, **kw) -> str:
    text = C.word(C.LOAN[key])
    return _e(text.format(**kw) if kw else text)


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def _local(d: date, seller: dict) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=tz_of(seller))


async def find(conn, token: str) -> dict | None:
    """The open page for this token, or None when unknown, closed or past its date."""
    from .tools_flow import loan_hash
    if not token or len(token) > 100:
        return None
    return await fetchone(conn, """select * from loan_pages where token_hash=%s and revoked_at is null
                                   and expires_at > %s""", (loan_hash(token), clock.now()))


async def _market_days(conn, seller: dict, start: date, end: date, closed: dict) -> int:
    """Days in [start, end) with at least one sale, not counting days she marked closed."""
    rows = await fetchall(conn, """
        select distinct (occurred_at at time zone %s)::date as d from sale_events
        where seller_id=%s and status='active' and kind='sale' and occurred_at >= %s and occurred_at < %s""",
                          (seller["timezone"], seller["id"], _local(start, seller), _local(end, seller)))
    return sum(1 for r in rows if r["d"] not in closed)


async def month_figures(conn, seller: dict, start: date, end: date) -> dict:
    s, e = _local(start, seller), _local(end, seller)
    f = await report.figures(conn, seller, s, e)
    closed = await market.closed_between(conn, seller["id"], start, end)
    days = await _market_days(conn, seller, start, end, closed)
    pr = await stock.profit(conn, seller, s, e)
    return {
        "start": start, "end": end,
        "sales": f["net"], "n": f["n"], "days": days, "closed": len(closed),
        "avg": f["net"] / days if days else None,
        "purchases": await stock.purchases_total(conn, seller["id"], s, e),
        "profit": pr["profit"] if pr["covered_n"] else None,
        "profit_share": (round(pr["revenue"] / f["net"] * 100) if pr["covered_n"] and f["net"] > 0 else None),
        "credit": f["credit"], "repaid": f["paid"],
        "suppliers": await suppliers.paid_between(conn, seller["id"], s, e),
        "sol": await solmod.paid_between(conn, seller["id"], s, e),
    }


async def build(conn, seller: dict, page: dict) -> dict:
    today = local_now(seller).date()
    first = today.replace(day=1)
    months = []
    for k in range(MONTHS_BACK, -1, -1):
        start = _add_months(first, -k)
        end = min(_add_months(start, 1), today + timedelta(days=1))
        months.append(await month_figures(conn, seller, start, end))
    since = await fetchval(conn, """select min(occurred_at) from sale_events where seller_id=%s and status='active'""",
                           (seller["id"],))
    since_d = since.astimezone(tz_of(seller)).date() if since else None
    for m in months:
        m["before"] = since_d is None or m["end"] <= since_d          # no records yet that month
        m["partial"] = since_d is not None and m["start"] < since_d < m["end"]
    sol = await solmod.active(conn, seller["id"])
    return {
        "today": today, "months": months, "since": since_d,
        "record_days": (today - since_d).days + 1 if since_d else 0,
        "sol": await solmod.status(conn, seller, sol) if sol else None,
        "ref": page["token_hash"][:8].upper(),
        "expires": page["expires_at"].astimezone(tz_of(seller)).date(),
        "now": local_now(seller),
    }


CSS = report.CSS + """
.lt{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
.lt th,.lt td{padding:7px 4px;border-top:1px solid var(--line);text-align:right;white-space:nowrap}
.lt th:first-child,.lt td:first-child{text-align:left;white-space:normal}
.lt thead th{color:var(--ink2);font-weight:600;border-top:0}
.lt tr.key td{font-weight:700}
.lt td.na{color:var(--ink3)}
.scroll{overflow-x:auto;margin:0 -4px;padding:0 4px}
.ref{font-family:ui-monospace,Menlo,monospace;letter-spacing:.06em}
"""


NA = '<td class="na">—</td>'


def _money(v, seller) -> str:
    return NA if v is None else f"<td>{_e(fmt_amount(round(v), seller))}</td>"


def page_html(seller: dict, data: dict) -> str:
    months = data["months"]
    def mname(d: date) -> str:
        name = report._cap(report._month_name(d))
        return name if d.year == data["today"].year else f"{name} {d.year}"
    head = "".join(f"<th>{_e(mname(m['start']))}{'*' if m['partial'] else ''}</th>" for m in months)
    rows = [
        ("row_sales", "key", [_money(m["sales"], seller) for m in months]),
        ("row_n", "", [f"<td>{m['n']}</td>" for m in months]),
        ("row_days", "", [f"<td>{m['days']}</td>" for m in months]),
        ("row_avg", "key", [_money(m["avg"], seller) for m in months]),
        ("row_purchases", "", [_money(m["purchases"] or None, seller) for m in months]),
        ("row_profit", "key", [_money(m["profit"], seller) for m in months]),
        ("row_credit", "", [_money(m["credit"], seller) for m in months]),
        ("row_repaid", "", [_money(m["repaid"], seller) for m in months]),
        ("row_suppliers", "", [_money(m["suppliers"] or None, seller) for m in months]),
        ("row_sol", "", [_money(m["sol"] or None, seller) for m in months]),
    ]
    for _, _, cells in rows:
        for i, m in enumerate(months):
            if m["before"]:
                cells[i] = NA
    body = "".join(f'<tr class="{cls}"><td>{L(key)}</td>{"".join(cells)}</tr>' for key, cls, cells in rows)
    table = (f'<div class="scroll"><table class="lt"><thead><tr><th></th>{head}</tr></thead>'
             f'<tbody>{body}</tbody></table></div>')

    full = [m for m in months[:-1] if not m["before"] and not m["partial"]]
    out = [f'<header><p class="brand">Kanè</p><h1>{L("title")}</h1></header>']
    name = (seller.get("display_name") or "").strip()
    who = f'<p style="margin:0 0 4px"><b>{_e(name)}</b></p>' if name else ""
    since = (L("since", date=report.day_label(data["since"], weekday=False)) if data["since"] else L("no_records"))
    out.append(f'<section class="card">{who}<p style="margin:0;color:var(--ink2)">{since}</p>'
               f'<p style="margin:6px 0 0;color:var(--ink2)">{L("ref")} <span class="ref">{_e(data["ref"])}</span></p></section>')
    if data["record_days"] < MIN_DAYS:
        out.append(f'<section class="card" style="background:var(--warnbg)"><p style="margin:0">'
                   f'{L("short_record", n=data["record_days"])}</p></section>')
    if full:
        avg_sales = sum(m["sales"] for m in full) / len(full)
        avg_days = sum(m["days"] for m in full) / len(full)
        out.append(f'<section class="card hero"><p class="lbl">{L("avg_month", n=len(full))}</p>'
                   f'<p class="big">{_e(report.money(avg_sales))}<small>{report._unit()}</small></p>'
                   f'<p class="sub">{L("avg_days", n=round(avg_days))}</p></section>')
    out.append(f'<section class="card"><h3>{L("by_month")}</h3>{table}'
               f'<p class="note" style="text-align:left;margin:10px 0 0">'
               f'{L("current_month", date=report.day_label(data["today"], weekday=False))}'
               + ("".join(f' {L("partial_month", date=report.day_label(data["since"], weekday=False))}'
                          for m in months[:-1] if m["partial"]))
               + '</p></section>')
    notes = [L("note_avg"), L("note_profit")]
    if any(m["closed"] for m in months):
        notes.append(L("note_closed"))
    if data["sol"]:
        st = data["sol"]
        notes.append(L("note_sol", share=fmt_amount(st["share"], seller), freq=C.word(C.FREQ_NAMES[st["frequency"]]),
                       paid=st["paid_n"], due=st["due_n"]))
    out.append('<section class="card"><h3>' + L("how_title") + '</h3><ul class="checks">'
               + "".join(f"<li>{n}</li>" for n in notes) + "</ul></section>")
    out.append(f'<footer><p>{L("not_audited")}</p><p>{L("privacy")}</p>'
               f'<p>{L("made_at", time=data["now"].strftime("%d/%m/%Y %H:%M"), until=report.day_label(data["expires"], weekday=False))}</p>'
               f'</footer>')
    lang = "ht" if C.LANG == 0 else "en"
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
            f'<title>Kanè · {L("title")}</title><style>{CSS}</style></head><body><main>{"".join(out)}</main></body></html>')


def gone_html() -> str:
    lang = "ht" if C.LANG == 0 else "en"
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
            f'<title>Kanè</title></head><body style="font-family:system-ui,sans-serif;margin:16px;color:#222">'
            f'<h1>{L("gone_title")}</h1><p>{L("gone_body")}</p></body></html>')


async def render(conn, token: str) -> str | None:
    """The page HTML, counting the view; None when the link is unknown, closed or expired."""
    page = await find(conn, token)
    if page is None:
        return None
    seller = await fetchone(conn, "select * from sellers where id=%s", (page["seller_id"],))
    if seller is None:
        return None
    await conn.execute("update loan_pages set views = views + 1, last_viewed_at=%s where id=%s", (clock.now(), page["id"]))
    return page_html(seller, await build(conn, seller, page))
