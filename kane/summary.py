"""Daily summary (§4.5, §11). Built from the ledger only; sent at the seller's chosen time.

First-version rules (§23.1): no utility templates, so when the 24-hour window is closed the summary
is skipped and logged (status skipped_window_closed). No summary on a day with no sales. Nothing is
sent to sellers who replied STOP, or during quiet hours (21:30-06:30).
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

from . import catalog as C
from . import clock, market, stock, suppliers
from . import sol as solmod
from .db import fetchall, fetchone, transaction, advisory_key
from .ledger import debtors, fmt_amount, local_day_bounds, local_now
from .outbound import Outbox, in_quiet_hours, window_open
from .questions import top_products, totals
from .normalize import money

log = logging.getLogger("kane.summary")


async def build(conn, seller: dict) -> dict:
    t = await totals(conn, seller, "today")
    y = await totals(conn, seller, "yesterday")
    top = await top_products(conn, seller, "today", 3)
    debts = await debtors(conn, seller["id"])
    today = local_now(seller).date()
    start, end = local_day_bounds(seller, today)
    prof = await stock.profit(conn, seller, start, end)
    owe = await suppliers.owed(conn, seller["id"])
    closed = await market.closed_between(conn, seller["id"], today - timedelta(days=1), today + timedelta(days=1))
    sol = None
    s = await solmod.active(conn, seller["id"])
    if s:
        st = await solmod.status(conn, seller, s)
        tomorrow = today + timedelta(days=1)
        if tomorrow in st["rounds"]:
            k = st["rounds"].index(tomorrow) + 1
            sol = {"turn": k == st["my_turn"] and st["received"] <= 0, "share": st["share"], "payout": st["payout"]}
    return {"today": t, "yesterday": y, "top": [{"product": r["product_norm"], "qty": float(r["qty"])} for r in top],
            "debtors": len(debts), "debt_total": sum(d["balance"] for d in debts),
            "profit": {k: prof[k] for k in ("profit", "margin", "covered_n", "revenue")} if prof["covered_n"] else None,
            "owe_total": sum(o["balance"] for o in owe),
            "closed_today": today in closed, "closed_yesterday": (today - timedelta(days=1)) in closed,
            "sol_tomorrow": sol}


def render(seller: dict, p: dict) -> str:
    t = p["today"]
    lines = [C.t("summary", name=seller.get("display_name") or "", n=t["n"], total=fmt_amount(t["total"], seller))]
    if t["credit"]:
        lines.append(C.t("summary_split", cash=fmt_amount(t["cash"], seller), credit=fmt_amount(t["credit"], seller)))
    if p["top"]:
        lines.append(C.t("summary_top", top=", ".join(f"{x['product']} ({money(x['qty'])})" for x in p["top"])))
    pr = p.get("profit")
    if pr:
        if pr["profit"] >= 0:
            lines.append(C.t("summary_profit", profit=fmt_amount(pr["profit"], seller), margin=pr["margin"] or 0))
        else:
            lines.append(C.t("summary_loss", loss=fmt_amount(-pr["profit"], seller)))
    y = p["yesterday"]["total"]
    if p.get("closed_today"):
        lines.append(C.t("summary_closed"))
    elif y > 0 and t["total"] > 0 and not p.get("closed_yesterday"):
        pct = round(abs(t["total"] - y) / y * 100)
        if pct >= 1:
            lines.append(C.t("summary_trend_up" if t["total"] > y else "summary_trend_down", pct=pct))
    if t["flagged"]:
        lines.append(C.t("summary_flags", n=t["flagged"]))
    if t["unpriced"]:
        lines.append(C.t("summary_unpriced", n=t["unpriced"]))
    if p["debtors"]:
        lines.append(C.t("summary_debts", n=p["debtors"], total=fmt_amount(p["debt_total"], seller)))
    if p.get("owe_total"):
        lines.append(C.t("summary_owe", total=fmt_amount(p["owe_total"], seller)))
    sol = p.get("sol_tomorrow")
    if sol:
        if sol["turn"]:
            lines.append(C.t("summary_sol_turn_tomorrow", payout=fmt_amount(sol["payout"], seller)))
        else:
            lines.append(C.t("summary_sol_tomorrow", share=fmt_amount(sol["share"], seller)))
    return "\n".join(lines)


async def _days_with_sales(conn, seller: dict) -> int:
    row = await fetchone(conn, """select count(distinct (occurred_at at time zone %s)::date) as n from sale_events
                                  where seller_id=%s and status='active'""", (seller["timezone"], seller["id"]))
    return row["n"]


async def run_due(force_seller_id=None) -> list[dict]:
    """Send every summary that is due now. Safe to call every minute: one row per seller per local day.
    A seller whose summary can't be built is recorded in job_failures and skipped: the others still get theirs."""
    done = []
    async with transaction() as conn:
        sellers = await fetchall(conn, "select * from sellers where status = 'active' and access = 'ok'")
    for seller in sellers:
        if force_seller_id is not None and seller["id"] != force_seller_id:
            continue
        try:
            result = await _run_one(seller, forced=force_seller_id is not None)
        except Exception as e:
            log.exception("summary failed for seller %s", str(seller["id"])[:8])
            await _record_failure(seller, e)
            continue
        if result:
            done.append(result)
    return done


async def _record_failure(seller: dict, error: Exception) -> None:
    """Once per seller per local day, so a row that keeps failing every minute doesn't fill the table."""
    try:
        key = f"{seller['id']}:{local_now(seller).date()}"
        async with transaction() as conn:
            if not await fetchone(conn, "select 1 from job_failures where job = 'summary' and key = %s", (key,)):
                await conn.execute("insert into job_failures (job, key, error, created_at) values ('summary', %s, %s, %s)",
                                   (key, type(error).__name__, clock.now()))
    except Exception:
        log.exception("could not record the summary failure")


async def _run_one(seller: dict, forced: bool) -> dict | None:
    lnow = local_now(seller)
    if lnow.time() < seller["summary_time"] and not forced:
        return None
    C.use(seller["language"])
    box = Outbox()
    async with transaction() as conn:
        await conn.execute("select pg_advisory_xact_lock(%s)", (advisory_key(f"seller:{seller['id']}"),))
        exists = await fetchone(conn, "select 1 from summaries where seller_id=%s and local_date=%s",
                                (seller["id"], lnow.date()))
        if exists:
            return None
        payload = await build(conn, seller)
        if not seller["messaging_opt_in"]:
            status = "skipped_opt_out"
        elif payload["today"]["n"] == 0 and payload["today"]["total"] == 0:
            status = "skipped_no_sales"
        elif in_quiet_hours(lnow):
            status = "skipped_quiet_hours"
        elif not await window_open(conn, seller["id"]):
            status = "skipped_window_closed"   # templates come after the first version (§23.1)
        else:
            status = "sent"
        text = render(seller, payload) if status == "sent" else None
        if text and seller["report_tip_at"] is None and await _days_with_sales(conn, seller) >= 3:
            text += "\n\n" + C.t("report_tip")      # once, after the third day with sales
            await conn.execute("update sellers set report_tip_at=%s where id=%s", (clock.now(), seller["id"]))
        if text:
            await box.queue(conn, seller, text, kind="summary")
        await conn.execute("""insert into summaries (seller_id, local_date, status, payload, sent_message_id, created_at)
                              values (%s,%s,%s,%s,%s,%s)""",
                           (seller["id"], lnow.date(), status, json.dumps(payload, default=str),
                            box.ids[0] if box.ids else None, clock.now()))
    await box.flush()
    log.info("summary %s for seller %s", status, str(seller["id"])[:8])
    return {"seller_id": str(seller["id"]), "status": status, "text": text}
