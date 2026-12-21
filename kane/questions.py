"""Answers to seller questions (§12). The model only picks the intent and the range; every number
comes from SQL here, and every answer is a fixed catalog sentence with those numbers in it.

A documented change from §4.6 step 5: the answer is not rewritten by the model. Fixed sentences are
cheaper, cannot invent numbers, and are easier for a native speaker to check before the pilot.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from . import catalog as C
from .db import fetchall, fetchone
from .ledger import (balance, conversion, debtors, event_items, find_customer, fmt_amount, item_text, local_now, make_readback, reminder_text,
                     resolve_product, tz_of, current_price, payments_received)
from .normalize import money
from .schema import Question

MAX_DEBTORS_LISTED = 8


def range_bounds(seller: dict, rng: str | None) -> tuple[datetime | None, datetime | None]:
    """Local calendar ranges in the seller's time zone (Monday starts the week)."""
    now = local_now(seller)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rng = rng or "today"
    if rng == "today":
        return today, today + timedelta(days=1)
    if rng == "yesterday":
        return today - timedelta(days=1), today
    if rng == "this_week":
        start = today - timedelta(days=today.weekday())
        return start, start + timedelta(days=7)
    if rng == "last_week":
        start = today - timedelta(days=today.weekday() + 7)
        return start, start + timedelta(days=7)
    if rng == "this_month":
        start = today.replace(day=1)
        nxt = (start + timedelta(days=32)).replace(day=1)
        return start, nxt
    if rng == "last_month":
        end = today.replace(day=1)
        start = (end - timedelta(days=1)).replace(day=1)
        return start, end
    if rng == "last_7_days":
        return today - timedelta(days=6), today + timedelta(days=1)
    return None, None  # all_time


def range_name(rng: str | None) -> str:
    return C.word(C.RANGE_NAMES.get(rng or "today", C.RANGE_NAMES["today"]))


async def totals(conn, seller: dict, rng: str | None) -> dict:
    start, end = range_bounds(seller, rng)
    row = await fetchone(conn, """
        select count(*) filter (where kind='sale') as n,
               coalesce(sum(total_amount), 0) as total,
               coalesce(sum(total_amount) filter (where on_credit), 0) as credit,
               count(*) filter (where total_amount is null) as unpriced,
               count(*) filter (where flag is not null) as flagged
        from sale_events
        where seller_id = %s and status = 'active'
          and (%s::timestamptz is null or occurred_at >= %s) and (%s::timestamptz is null or occurred_at < %s)""",
                         (seller["id"], start, start, end, end))
    total = float(row["total"])
    credit = float(row["credit"])
    paid = await payments_received(conn, seller["id"], start, end)
    return {"n": row["n"], "total": total, "credit": credit, "cash": total - credit, "paid": paid,
            "in_hand": total - credit + paid, "unpriced": row["unpriced"], "flagged": row["flagged"]}


async def top_products(conn, seller: dict, rng: str | None, n: int = 3) -> list[dict]:
    start, end = range_bounds(seller, rng)
    return await fetchall(conn, """
        select i.product_norm, sum(case when i.is_return then -i.quantity else i.quantity end) as qty,
               coalesce(sum(i.line_amount), 0) as amount
        from sale_items i join sale_events e on e.id = i.sale_event_id
        where e.seller_id = %s and e.status = 'active'
          and (%s::timestamptz is null or e.occurred_at >= %s) and (%s::timestamptz is null or e.occurred_at < %s)
        group by i.product_norm having sum(case when i.is_return then -i.quantity else i.quantity end) > 0
        order by qty desc, i.product_norm limit %s""", (seller["id"], start, start, end, end, n))


async def product_stats(conn, seller: dict, rng: str | None, product_norm: str) -> dict:
    start, end = range_bounds(seller, rng)
    row = await fetchone(conn, """
        select coalesce(sum(case when i.is_return then -i.quantity else i.quantity end), 0) as qty,
               coalesce(sum(case when (select count(*) from sale_items j where j.sale_event_id = e.id) = 1
                                 then e.total_amount else i.line_amount end), 0) as amount,
               count(*) filter (where i.line_amount is null and not i.is_return
                                and (select count(*) from sale_items j where j.sale_event_id = e.id) > 1) as shared
        from sale_items i join sale_events e on e.id = i.sale_event_id
        where e.seller_id = %s and e.status = 'active' and i.product_norm = %s
          and (%s::timestamptz is null or e.occurred_at >= %s) and (%s::timestamptz is null or e.occurred_at < %s)""",
                         (seller["id"], product_norm, start, start, end, end))
    # shared: sales of this product with other items under one total. Their part of the money is not known, so it is
    # not in `amount` (§12.4: say so rather than show a low figure as if it were whole).
    return {"qty": float(row["qty"]), "amount": float(row["amount"]), "shared": row["shared"]}


def _top_list(rows: list[dict]) -> str:
    return ", ".join(f"{r['product_norm']} ({money(r['qty'])})" for r in rows)


def _pct(a: float, b: float) -> int | None:
    if b <= 0:
        return None
    return round(abs(a - b) / b * 100)


async def explain(conn, seller: dict, text: str) -> tuple[str, dict] | None:
    """'How did you get 7,860?': where a sale's amount comes from. The sale with that amount, else the last one."""
    said = {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}
    rows = await fetchall(conn, """select e.*, coalesce(m.transcript, m.body) as said from sale_events e
        join messages m on m.id = e.message_id where e.seller_id = %s and e.status = 'active'
        order by e.created_at desc limit 30""", (seller["id"],))
    event = next((r for r in rows if r["total_amount"] is not None and abs(float(r["total_amount"])) in said), None)
    if event is None:
        if not rows or said:
            return None
        event = rows[0]
    items = await event_items(conn, event["id"])
    lines = [C.t("explain_sale", readback=make_readback(event, items, seller), said=event["said"] or "")]
    if conversion(event, seller):
        rate = round(abs(float(event["total_amount"])) / float(event["amount_raw"]), 2)
        lines.append(C.t("explain_rate", currency=C.word(C.CURRENCY_NAMES["HTD" if rate == 5 else "USD"]), rate=money(rate)))
    elif event["total_source"] == "computed":
        lines.append(C.t("explain_prices"))
    return " ".join(lines), {"sale": str(event["id"])}


async def answer(conn, seller: dict, q: Question) -> tuple[str, dict]:
    """Returns (reply text, result json for the questions table)."""
    intent = q.intent
    rng = q.range
    if intent == "total_revenue":
        t = await totals(conn, seller, rng)
        if t["n"] == 0 and t["total"] == 0 and not t["paid"]:
            return C.t("answer_total_none", range=range_name(rng)), t
        lines = [C.t("answer_total", range=range_name(rng), total=fmt_amount(t["total"], seller), n=t["n"])]
        if t["credit"]:
            lines.append(C.t("answer_split", cash=fmt_amount(t["cash"], seller), credit=fmt_amount(t["credit"], seller)))
        if t["paid"]:       # the report page counts repaid credit as money in hand: the chat says the same
            lines.append(C.t("answer_in_hand", paid=fmt_amount(t["paid"], seller), in_hand=fmt_amount(t["in_hand"], seller)))
        if t["unpriced"]:
            lines.append(C.t("answer_gap", n=t["unpriced"]))
        return " ".join(lines), t
    if intent == "sales_count":
        t = await totals(conn, seller, rng)
        return C.t("answer_count", range=range_name(rng), n=t["n"]), t
    if intent == "top_products":
        rows = await top_products(conn, seller, rng, q.n or 3)
        if not rows:
            return C.t("answer_total_none", range=range_name(rng)), {"top": []}
        return C.t("answer_top", range=range_name(rng), list=_top_list(rows)), {"top": [dict(r) for r in rows]}
    if intent == "product_summary":
        if not q.product_raw:
            return C.t("question_unknown"), {}
        _, pnorm = await resolve_product(conn, seller["id"], q.product_raw)
        st = await product_stats(conn, seller, rng, pnorm)
        if st["qty"] <= 0:
            return C.t("answer_product_none", range=range_name(rng), product=pnorm), st
        text = C.t("answer_product", range=range_name(rng), qty=money(st["qty"]), product=pnorm,
                   total=fmt_amount(st["amount"], seller))
        if st["shared"]:
            text += " " + C.t("answer_product_gap", n=st["shared"], product=pnorm)
        return text, st
    if intent == "compare_periods":
        a_rng = rng or "today"
        b_rng = q.range_b or {"today": "yesterday", "this_week": "last_week", "this_month": "last_month"}.get(a_rng, "yesterday")
        a = await totals(conn, seller, a_rng)
        b = await totals(conn, seller, b_rng)
        pct = _pct(a["total"], b["total"])
        kw = dict(range_a=range_name(a_rng), a=fmt_amount(a["total"], seller), range_b=range_name(b_rng),
                  b=fmt_amount(b["total"], seller))
        if pct is None or pct == 0:
            return C.t("answer_compare_same", **kw), {"a": a, "b": b}
        key = "answer_compare_up" if a["total"] > b["total"] else "answer_compare_down"
        return C.t(key, pct=pct, **kw), {"a": a, "b": b, "pct": pct}
    if intent == "best_day":
        rng = rng or "this_week"
        start, end = range_bounds(seller, rng)
        tz = tz_of(seller).key
        row = await fetchone(conn, """
            select (occurred_at at time zone %s)::date as day, sum(total_amount) as total
            from sale_events where seller_id = %s and status = 'active'
              and (%s::timestamptz is null or occurred_at >= %s) and (%s::timestamptz is null or occurred_at < %s)
            group by 1 having sum(total_amount) is not null order by 2 desc limit 1""",
                             (tz, seller["id"], start, start, end, end))
        if not row:
            return C.t("answer_total_none", range=range_name(rng)), {}
        day = f"{C.word(C.WEEKDAYS[row['day'].weekday()])} {row['day'].day}"
        return C.t("answer_best_day", range=range_name(rng), day=day, total=fmt_amount(float(row["total"]), seller)), \
            {"day": str(row["day"]), "total": float(row["total"])}
    if intent == "price_lookup":
        if not q.product_raw:
            return C.t("question_unknown"), {}
        _, pnorm = await resolve_product(conn, seller["id"], q.product_raw)
        p = await current_price(conn, seller["id"], pnorm)
        if not p:
            return C.t("answer_price_none", product=pnorm), {}
        return C.t("answer_price", product=pnorm, price=money(p["price"])), {"price": float(p["price"])}
    if intent == "list_flags":
        rows = await fetchall(conn, """select * from sale_events where seller_id=%s and status='active' and flag is not null
                                       order by occurred_at desc limit 5""", (seller["id"],))
        if not rows:
            return C.t("answer_flags_none"), {}
        lines = []
        for r in rows:
            items = await fetchall(conn, "select * from sale_items where sale_event_id=%s", (r["id"],))
            lines.append("- " + make_readback(r, items, seller))
        return C.t("answer_flags", list="\n".join(lines)), {"n": len(rows)}
    if intent == "recent_sales":
        rows = await fetchall(conn, """select * from sale_events where seller_id=%s and status='active'
                                       order by occurred_at desc limit %s""", (seller["id"], min(q.n or 5, 10)))
        if not rows:
            return C.t("answer_total_none", range=range_name("all_time")), {}
        lines = []
        for r in rows:
            items = await fetchall(conn, "select * from sale_items where sale_event_id=%s", (r["id"],))
            hhmm = r["occurred_at"].astimezone(tz_of(seller)).strftime("%H:%M")
            lines.append(f"- {hhmm} {make_readback(r, items, seller)}")
        return C.t("answer_recent", list="\n".join(lines)), {"n": len(rows)}
    if intent == "credit_total":
        t = await totals(conn, seller, rng)
        return C.t("answer_credit_total", range=range_name(rng), total=fmt_amount(t["credit"], seller)), t
    if intent == "who_owes":
        rows = await debtors(conn, seller["id"])
        if not rows:
            return C.t("nobody_owes"), {"n": 0}
        total = sum(r["balance"] for r in rows)
        shown = rows[:MAX_DEBTORS_LISTED]
        lines = [f"- {r['name_raw']}: {fmt_amount(r['balance'], seller)}" for r in shown]
        text = C.t("who_owes", n=len(rows), total=fmt_amount(total, seller), list="\n".join(lines))
        if len(rows) > len(shown):
            text += "\n" + C.t("who_owes_more", more=len(rows) - len(shown))
        return text, {"n": len(rows), "total": total}
    if intent in ("customer_balance", "reminder_draft"):
        if not q.customer_raw:
            return C.t("question_unknown"), {}
        cust = await find_customer(conn, seller["id"], q.customer_raw)
        if not cust:
            return C.t("customer_unknown", customer=q.customer_raw.strip().title()), {}
        bal = await balance(conn, cust["id"])
        if intent == "customer_balance":
            if bal <= 0:
                return C.t("reminder_none", customer=cust["name_raw"]), {"balance": bal}
            return C.t("customer_balance", customer=cust["name_raw"], balance=fmt_amount(bal, seller)), {"balance": bal}
        text = await reminder_text(conn, seller, cust)
        if text is None:
            return C.t("reminder_none", customer=cust["name_raw"]), {"balance": bal}
        # Two parts: the intro, then the message on its own so it is easy to forward (§4.8).
        return C.t("reminder_draft", customer=cust["name_raw"]) + "\n\n" + text, {"balance": bal, "reminder": text}
    return C.t("question_unknown"), {}
