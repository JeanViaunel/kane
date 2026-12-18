"""Stock purchases, cost per unit, profit and price memory (seller tools 1 and 4).

A purchase is what the seller paid for goods ("m achte 1 sak diri 3500"). From it Kanè knows the cost
of one bulk unit (a sack). A conversion ("1 sak = 40 mamit") turns that into the cost of the unit she
sells in, so each sale can carry a cost and the report can show profit next to revenue.

Rules, so a profit figure is never invented:
  * cost comes only from purchases the seller typed; no purchase, no cost;
  * the cost of a sale item is the latest purchase of that product at or before the sale (or, for
    sales logged before her first purchase, that first purchase);
  * units must match, directly or through a conversion the seller gave; otherwise the item has no cost;
  * a sale counts toward profit only when every item in it has a cost. Other sales are listed as
    "not covered" so the seller sees how much of her revenue the profit figure is about.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime
from typing import Any

from . import clock, rates
from .db import fetchall, fetchone, fetchval
from .ledger import _f, fmt_amount, item_text, local_now, occurred_at_from_hint, resolve_product, tz_of
from .normalize import UNIT_WORDS, money, norm_name, norm_word, resolve_currency, to_htg
from .schema import Purchase

BULK_UNITS = {"sak", "galon", "pake", "kes", "bwat", "bal", "douzen"}
DEFAULT_SELL_UNIT = {"sak": "mamit", "galon": "boutey", "pake": "unit", "kes": "unit", "bwat": "unit",
                     "bal": "unit", "douzen": "unit"}


def norm_unit(u: str | None) -> str | None:
    if not u:
        return None
    n = norm_word(u)
    return UNIT_WORDS.get(n, n)


# ---------------------------------------------------------------------------
# Recording

async def record_purchase(conn, seller: dict, msg_id, p: Purchase, supplier_id=None) -> dict:
    """Store one purchase with its items. Returns {"purchase": row, "items": [...], "owed": float|None}."""
    cur, _ = resolve_currency(p.currency_raw, seller["currency_default"], seller.get("dola_means"))
    items = []
    for it in p.items:
        pid, pnorm = await resolve_product(conn, seller["id"], it.product_raw, it.product_guess)
        line = to_htg(it.line_amount, cur, rates.usd_htg()) if it.line_amount else None
        items.append({"product_id": pid, "product_raw": it.product_raw, "product_norm": pnorm,
                      "quantity": float(it.quantity), "unit": norm_unit(it.unit), "line_amount": line})
    total = to_htg(p.total_amount, cur, rates.usd_htg()) if p.total_amount is not None else None
    if total is None and items and all(i["line_amount"] for i in items):
        total = round(sum(i["line_amount"] for i in items), 2)
    for i in items:
        if i["line_amount"]:
            i["unit_cost"] = round(i["line_amount"] / i["quantity"], 4)
        elif total is not None and len(items) == 1:
            i["unit_cost"] = round(total / i["quantity"], 4)
        else:
            i["unit_cost"] = None
    paid_now = to_htg(p.paid_now, cur, rates.usd_htg()) if p.paid_now is not None else None
    occurred = occurred_at_from_hint(p.time_hint, seller)
    row = await fetchone(conn, """
        insert into purchases (seller_id, message_id, occurred_at, total_amount, amount_raw, currency_raw, supplier_id,
                               on_credit, paid_now, created_at)
        values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
                         (seller["id"], msg_id, occurred, total, p.total_amount, p.currency_raw, supplier_id,
                          p.on_credit, paid_now, clock.now()))
    for i in items:
        i["id"] = await fetchval(conn, """
            insert into purchase_items (purchase_id, product_id, product_raw, product_norm, quantity, unit, line_amount,
                                        unit_cost)
            values (%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                                 (row["id"], i["product_id"], i["product_raw"], i["product_norm"], i["quantity"],
                                  i["unit"], i["line_amount"], i["unit_cost"]))
    owed = None
    if p.on_credit and total is not None:
        owed = round(total - (paid_now or 0), 2)
    return {"purchase": row, "items": items, "owed": owed, "total": total}


async def set_purchase_total(conn, purchase_id, total: float) -> dict:
    row = await fetchone(conn, "update purchases set total_amount=%s where id=%s returning *", (total, purchase_id))
    items = await fetchall(conn, "select * from purchase_items where purchase_id=%s order by id", (purchase_id,))
    if len(items) == 1 and items[0]["unit_cost"] is None:
        await conn.execute("update purchase_items set unit_cost=%s where id=%s",
                           (round(total / float(items[0]["quantity"]), 4), items[0]["id"]))
    return row


async def last_purchase(conn, seller_id) -> dict | None:
    return await fetchone(conn, """select * from purchases where seller_id=%s and status='active'
                                   order by created_at desc limit 1""", (seller_id,))


async def void_purchase(conn, purchase_id) -> None:
    await conn.execute("update purchases set status='voided' where id=%s", (purchase_id,))
    await conn.execute("delete from supplier_entries where purchase_id=%s and kind='purchase'", (purchase_id,))
    # A debt said on its own and later linked to this purchase stays: she still owes it.
    await conn.execute("update supplier_entries set purchase_id=null where purchase_id=%s", (purchase_id,))


async def purchase_items(conn, purchase_id) -> list[dict]:
    return await fetchall(conn, "select * from purchase_items where purchase_id=%s order by id", (purchase_id,))


def purchase_readback(items: list[dict], total: float | None, seller: dict) -> str:
    parts = ", ".join(item_text(i) for i in items)
    if total is None:
        return parts
    return f"{parts} = {fmt_amount(total, seller)}" if parts else fmt_amount(total, seller)


# ---------------------------------------------------------------------------
# Conversions ("1 sak = 40 mamit")

async def conversion(conn, seller_id, product_norm: str, bulk_unit: str | None) -> dict | None:
    if not bulk_unit:
        return None
    return await fetchone(conn, """select * from unit_conversions where seller_id=%s and product_norm=%s and bulk_unit=%s""",
                          (seller_id, product_norm, bulk_unit))


async def save_conversion(conn, seller_id, product_norm: str, bulk_unit: str, factor: float, sell_unit: str | None) -> None:
    await conn.execute("""
        insert into unit_conversions (seller_id, product_norm, bulk_unit, sell_unit, factor, updated_at)
        values (%s,%s,%s,%s,%s,%s)
        on conflict (seller_id, product_norm, bulk_unit)
        do update set sell_unit=excluded.sell_unit, factor=excluded.factor, updated_at=excluded.updated_at""",
                       (seller_id, product_norm, bulk_unit, sell_unit, factor, clock.now()))


async def sell_unit_guess(conn, seller_id, product_norm: str, bulk_unit: str) -> str | None:
    """The unit she usually sells this product in, if it differs from the bulk unit."""
    row = await fetchone(conn, """
        select i.unit, count(*) n from sale_items i join sale_events e on e.id = i.sale_event_id
        where e.seller_id=%s and e.status='active' and i.product_norm=%s and i.unit is not null and i.unit <> %s
        group by i.unit order by n desc limit 1""", (seller_id, product_norm, bulk_unit))
    if row:
        return row["unit"]
    return DEFAULT_SELL_UNIT.get(bulk_unit)


async def needs_conversion(conn, seller_id, item: dict) -> str | None:
    """A sell unit to ask about when the item came in a bulk unit and she sells it in another one."""
    bu = item.get("unit")
    if bu not in BULK_UNITS or await conversion(conn, seller_id, item["product_norm"], bu):
        return None
    sold_same = await fetchval(conn, """
        select count(*) from sale_items i join sale_events e on e.id = i.sale_event_id
        where e.seller_id=%s and i.product_norm=%s and i.unit=%s""", (seller_id, item["product_norm"], bu))
    if sold_same:
        return None     # she sells whole sacks too: the sack cost is enough
    return await sell_unit_guess(conn, seller_id, item["product_norm"], bu)


# ---------------------------------------------------------------------------
# Cost of a sale item

async def _cost_book(conn, seller_id) -> tuple[dict[str, list[dict]], dict[tuple[str, str], dict]]:
    rows = await fetchall(conn, """
        select i.product_norm, i.unit, i.unit_cost, p.occurred_at from purchase_items i
        join purchases p on p.id = i.purchase_id
        where p.seller_id=%s and p.status='active' and i.unit_cost is not null
        order by p.occurred_at, p.created_at""", (seller_id,))
    book: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        book[r["product_norm"]].append(r)
    conv = {(c["product_norm"], c["bulk_unit"]): c
            for c in await fetchall(conn, "select * from unit_conversions where seller_id=%s", (seller_id,))}
    return book, conv


def _item_cost(book, conv, product_norm: str, qty: float, unit: str | None, at: datetime) -> float | None:
    buys = book.get(product_norm)
    if not buys:
        return None
    before = [b for b in buys if b["occurred_at"] <= at]
    b = before[-1] if before else buys[0]
    c = float(b["unit_cost"])
    bu = b["unit"]
    if (unit or None) == (bu or None):
        return qty * c
    cv = conv.get((product_norm, bu)) if bu else None
    if cv and (unit is None or cv["sell_unit"] is None or unit == cv["sell_unit"]):
        return qty * c / float(cv["factor"])
    return None


async def profit(conn, seller: dict, start: datetime | None, end: datetime | None) -> dict:
    """Profit on the sales whose items all have a cost. Amounts in HTG."""
    book, conv = await _cost_book(conn, seller["id"])
    events = await fetchall(conn, """
        select id, kind, total_amount, occurred_at from sale_events
        where seller_id=%s and status='active' and total_amount is not null
          and (%s::timestamptz is null or occurred_at >= %s) and (%s::timestamptz is null or occurred_at < %s)""",
                            (seller["id"], start, start, end, end))
    items = defaultdict(list)
    if events:
        for it in await fetchall(conn, "select * from sale_items where sale_event_id = any(%s)", ([e["id"] for e in events],)):
            items[it["sale_event_id"]].append(it)
    revenue = cost = 0.0
    uncovered = 0.0
    n_cov = n_unc = 0
    missing: dict[str, float] = defaultdict(float)
    per_product: dict[str, dict] = defaultdict(lambda: {"revenue": 0.0, "cost": 0.0})
    for e in events:
        its = items.get(e["id"], [])
        total = float(e["total_amount"])
        costs = [_item_cost(book, conv, i["product_norm"], float(i["quantity"]), i["unit"], e["occurred_at"]) for i in its]
        if its and all(c is not None for c in costs):
            sign = -1 if e["kind"] == "return" else 1
            ec = sign * sum(costs)
            revenue += total
            cost += ec
            n_cov += 1
            line_sum = sum(float(i["line_amount"]) for i in its if i["line_amount"])
            for i, c in zip(its, costs):
                share = (float(i["line_amount"]) / line_sum if line_sum and i["line_amount"] else 1 / len(its))
                pp = per_product[i["product_norm"]]
                pp["revenue"] += total * share
                pp["cost"] += sign * c
        else:
            uncovered += total
            n_unc += 1
            for i, c in zip(its, costs):
                if c is None:
                    missing[i["product_norm"]] += total / max(1, len(its))
    prof = revenue - cost
    products = sorted(({"product": k, "revenue": round(v["revenue"], 2), "cost": round(v["cost"], 2),
                        "profit": round(v["revenue"] - v["cost"], 2)} for k, v in per_product.items()),
                      key=lambda r: -r["profit"])
    return {"revenue": round(revenue, 2), "cost": round(cost, 2), "profit": round(prof, 2),
            "margin": round(prof / revenue * 100) if revenue > 0 else None,
            "covered_n": n_cov, "uncovered": round(uncovered, 2), "uncovered_n": n_unc,
            "missing": [k for k, _ in sorted(missing.items(), key=lambda kv: -kv[1])][:3],
            "products": products, "has_costs": bool(book)}


async def purchases_total(conn, seller_id, start, end) -> float:
    v = await fetchval(conn, """select coalesce(sum(total_amount), 0) from purchases where seller_id=%s and status='active'
                                and occurred_at >= %s and occurred_at < %s""", (seller_id, start, end))
    return float(v or 0)


# ---------------------------------------------------------------------------
# Price memory (tool 4)

def round_up_5(x: float) -> float:
    return float(math.ceil(x / 5) * 5) if x >= 20 else float(math.ceil(x))


async def price_memory(conn, seller: dict, item: dict, purchase_id) -> dict | None:
    """Compares this item's cost with the last purchase of the same product in the same unit, and
    suggests the sale price that keeps the same margin. None when there is nothing to compare."""
    if item.get("unit_cost") is None:
        return None
    prev = await fetchone(conn, """
        select i.unit_cost, p.occurred_at from purchase_items i join purchases p on p.id = i.purchase_id
        where p.seller_id=%s and p.status='active' and p.id <> %s and i.product_norm=%s
          and i.unit is not distinct from %s and i.unit_cost is not null
        order by p.occurred_at desc, p.created_at desc limit 1""",
                           (seller["id"], purchase_id, item["product_norm"], item["unit"]))
    out: dict[str, Any] = {"product": item["product_norm"], "unit": item["unit"], "cost": float(item["unit_cost"])}
    if prev:
        c0 = float(prev["unit_cost"])
        out["prev_cost"] = c0
        out["prev_date"] = prev["occurred_at"].astimezone(tz_of(seller)).date()
        out["pct"] = round((out["cost"] - c0) / c0 * 100) if c0 else None
    price = await fetchone(conn, """
        select price, unit, bundle_size from price_points where seller_id=%s and product_norm=%s and valid_to is null
          and status in ('seller_stated','confirmed') order by valid_from desc limit 1""", (seller["id"], item["product_norm"]))
    conv = await conversion(conn, seller["id"], item["product_norm"], item["unit"])
    if conv:
        out["sell_unit"] = conv["sell_unit"]
        out["unit_cost_sell"] = round(out["cost"] / float(conv["factor"]), 2)
    if price and prev and out.get("pct"):
        p0 = float(price["price"])
        out["price"] = p0
        out["price_unit"] = price["unit"] or out.get("sell_unit")
        out["suggest"] = round_up_5(p0 * out["cost"] / out["prev_cost"])
    return out


async def cost_lookup(conn, seller: dict, product_raw: str) -> list[dict]:
    _, pnorm = await resolve_product(conn, seller["id"], product_raw)
    return await fetchall(conn, """
        select i.product_norm, i.quantity, i.unit, i.unit_cost, i.line_amount, p.total_amount, p.occurred_at
        from purchase_items i join purchases p on p.id = i.purchase_id
        where p.seller_id=%s and p.status='active' and i.product_norm=%s
        order by p.occurred_at desc limit 3""", (seller["id"], pnorm))
