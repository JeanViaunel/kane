"""The ledger: products, sales, returns, corrections, prices, customers and debts.

Every number a seller sees is computed here from rows in Postgres, never by the model (§3, §12).
All functions take an open connection so the caller decides the transaction boundary.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import catalog as C, rates
from . import clock
from .db import fetchall, fetchone, fetchval
from .normalize import UNIT_WORDS, money, norm_name, norm_word, resolve_currency, to_htg
from .schema import Item, Sale

PRODUCT_TRGM_MIN = 0.6      # §9.2 product resolution
CUSTOMER_TRGM_MIN = 0.45    # "Is Jann the same as Jan?" (§4.8)
CONFLICT_PCT = 0.15         # price conflict flag (§10)
CONFLICT_MIN_HTG = 10


# ---------------------------------------------------------------------------
# Small helpers

def tz_of(seller: dict) -> ZoneInfo:
    return ZoneInfo(seller.get("timezone") or "America/Port-au-Prince")


def local_now(seller: dict) -> datetime:
    return clock.now().astimezone(tz_of(seller))


def local_day_bounds(seller: dict, day) -> tuple[datetime, datetime]:
    tz = tz_of(seller)
    start = datetime.combine(day, time(0, 0), tzinfo=tz)
    return start, start + timedelta(days=1)


def fmt_amount(htg: float | None, seller: dict) -> str:
    """'1,200 goud', plus the seller's own unit when they count in dola (§9.6)."""
    if htg is None:
        return "?"
    base = f"{money(htg)} {C.word(C.CURRENCY_NAMES['HTG'])}"
    cur = seller.get("currency_default") or "HTG"
    if cur == "HTD":
        return f"{base} ({money(round(htg / 5, 2))} dola)"
    if cur == "USD":
        rate = rates.usd_htg()
        return f"{base} (US${money(round(htg / rate, 2))})"
    return base


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


WEEKDAYS = {"lendi": 0, "monday": 0, "lundi": 0, "madi": 1, "tuesday": 1, "mardi": 1, "mekredi": 2, "wednesday": 2,
            "mercredi": 2, "jedi": 3, "thursday": 3, "jeudi": 3, "vandredi": 4, "friday": 4, "vendredi": 4,
            "samdi": 5, "saturday": 5, "samedi": 5, "dimanch": 6, "sunday": 6, "dimanche": 6}


def occurred_at_from_hint(hint: str | None, seller: dict) -> datetime:
    now_local = local_now(seller)
    h = norm_word(hint or "")
    if not h:
        return clock.now()
    if h in ("ye", "aye", "yesterday", "hier"):
        return (now_local - timedelta(days=1)).astimezone(ZoneInfo("UTC"))
    if h in ("avanye", "avan ye", "day before yesterday", "avant hier", "avant-hier"):
        return (now_local - timedelta(days=2)).astimezone(ZoneInfo("UTC"))
    words = h.replace("-", " ").split()
    day = next((WEEKDAYS[w] for w in words if w in WEEKDAYS), None)
    if day is not None:
        # The last such day: on a Friday 'samdi' is 6 days back; 'samdi pase' on a Saturday is a week back.
        back = (now_local.weekday() - day) % 7
        if back == 0 and any(w in ("pase", "last", "dernier", "denye") for w in words):
            back = 7
        target = (now_local - timedelta(days=back)).replace(hour=12, minute=0, second=0, microsecond=0)
        return min(target, now_local).astimezone(ZoneInfo("UTC"))
    if "maten" in h or "morning" in h:
        target = now_local.replace(hour=9, minute=0, second=0, microsecond=0)
        return min(target, now_local).astimezone(ZoneInfo("UTC"))
    if "apremidi" in h or "afternoon" in h:
        target = now_local.replace(hour=15, minute=0, second=0, microsecond=0)
        return min(target, now_local).astimezone(ZoneInfo("UTC"))
    return clock.now()


def due_date_from_hint(hint: str | None, seller: dict) -> date | None:
    """The day a customer said they will pay ("jedi", "jedi k ap vini an", "demen", "fen mwa a"), as a date in the
    seller's own time. A weekday is the next such day, never today. None when the words name no day."""
    h = norm_word(hint or "")
    if not h:
        return None
    today = local_now(seller).date()
    if re.search(r"\b(apre demen|apres demain|day after tomorrow)\b", h):
        return today + timedelta(days=2)
    if re.search(r"\b(demen|tomorrow|demain)\b", h):
        return today + timedelta(days=1)
    day = next((WEEKDAYS[w] for w in h.replace("-", " ").split() if w in WEEKDAYS), None)
    if day is not None:
        return today + timedelta(days=(day - today.weekday() - 1) % 7 + 1)
    if re.search(r"\b(semen pwochen|semen k ap vini|next week|semaine prochaine)\b", h):
        return today + timedelta(days=7)
    if re.search(r"\b(fen mwa|end of (the )?month|fin du mois)\b", h):
        first_of_next = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        return first_of_next - timedelta(days=1)
    return None


# ---------------------------------------------------------------------------
# Products (§9.2)

async def load_lexicon(conn, seller_id) -> dict[str, str]:
    rows = await fetchall(conn, """
        select a.alias_norm, p.canonical from product_aliases a join products p on p.id = a.product_id
        where (a.seller_id is null or a.seller_id = %s) and a.source <> 'observed'
        order by a.seller_id nulls first""", (seller_id,))
    return {r["alias_norm"]: r["canonical"] for r in rows}


async def seller_aliases(conn, seller_id) -> list[tuple[str, str]]:
    rows = await fetchall(conn, """
        select a.alias_raw, p.canonical from product_aliases a join products p on p.id = a.product_id
        where a.seller_id = %s and a.source <> 'observed' order by a.created_at desc limit 40""", (seller_id,))
    return [(r["alias_raw"], r["canonical"]) for r in rows]


async def resolve_product(conn, seller_id, raw: str, guess: str | None = None) -> tuple[Any, str]:
    """exact alias -> trigram >= 0.6 -> unresolved. Returns (product_id or None, product_norm)."""
    candidates = [norm_name(raw)]
    if guess:
        candidates.append(norm_name(guess))
    for c in candidates:
        if not c:
            continue
        row = await fetchone(conn, """
            select p.id, p.canonical from product_aliases a join products p on p.id = a.product_id
            where a.alias_norm = %s and (a.seller_id is null or a.seller_id = %s) and a.source <> 'observed'
            order by a.seller_id nulls last limit 1""", (c, seller_id))
        if row:
            return row["id"], row["canonical"]
    c = candidates[0]
    if c:
        row = await fetchone(conn, """
            select p.id, p.canonical, similarity(a.alias_norm, %s) as sim
            from product_aliases a join products p on p.id = a.product_id
            where (a.seller_id is null or a.seller_id = %s) and a.source <> 'observed'
            order by sim desc limit 1""", (c, seller_id))
        if row and row["sim"] >= PRODUCT_TRGM_MIN:
            return row["id"], row["canonical"]
    return None, c or norm_name(guess or raw) or "?"


ALIAS_MIN_USES = 3      # a seller's own word counts as theirs after this many sales that nobody corrected
_NO_SELLER = "00000000-0000-0000-0000-000000000000"


async def learn_alias(conn, seller_id, product_id, raw: str, confirmed: bool = False) -> None:
    """A seller's own word for a product (§9.2, §14), learned only from what she confirmed or kept using.

    One reading is not enough: the product can be the model's guess, and a wrong guess stored as a rule would send
    every later sale to the wrong product without a question. So a word is first only counted ('observed', not used
    for matching). It becomes hers after ALIAS_MIN_USES uncorrected sales ('learned'), or at once when she answers
    yes to the read-back of a sale that used it ('confirmed'). `source` says which."""
    n = norm_name(raw)
    if not n or product_id is None:
        return
    await conn.execute("""
        insert into product_aliases (product_id, seller_id, alias_norm, alias_raw, source, support_count)
        values (%s, %s, %s, %s, %s, 1)
        on conflict (product_id, coalesce(seller_id, %s::uuid), alias_norm) do update set
            support_count = product_aliases.support_count + 1,
            source = case when excluded.source = 'confirmed' and product_aliases.source in ('observed', 'learned') then 'confirmed'
                          when product_aliases.source = 'observed' and product_aliases.support_count + 1 >= %s then 'learned'
                          else product_aliases.source end""",
                       (product_id, seller_id, n, raw, "confirmed" if confirmed else "observed", _NO_SELLER, ALIAS_MIN_USES))


async def unlearn_aliases(conn, seller_id, items: list[dict], wrong_product: bool) -> None:
    """A sale was corrected: what it taught is taken back. `items` are its lines as they stood before.

    - The seller changed the product (wrong_product): her word did not mean that product. The link is removed,
      however it was learned.
    - The sale was cancelled: the reason is unknown (it may be the price), so a word that was only counted or learned
      from use starts over, and one she confirmed herself stays.
    Words that ship with Kanè (seller_id null) are never touched."""
    for it in items:
        n = norm_name(it.get("product_raw") or "")
        if not n or not it.get("product_id"):
            continue
        sources = ["observed", "learned", "confirmed"] if wrong_product else ["observed", "learned"]
        await conn.execute("""delete from product_aliases where seller_id = %s and product_id = %s and alias_norm = %s
                              and source = any(%s)""", (seller_id, it["product_id"], n, sources))


# ---------------------------------------------------------------------------
# Prices (seller-stated only in the first version, §23.1)

async def current_price(conn, seller_id, product_norm: str) -> dict | None:
    return await fetchone(conn, """
        select price, unit, bundle_size from price_points
        where seller_id = %s and product_norm = %s and valid_to is null and status in ('seller_stated','confirmed')
        order by valid_from desc limit 1""", (seller_id, product_norm))


async def price_book(conn, seller_id) -> list[tuple[str, float]]:
    rows = await fetchall(conn, """
        select product_norm, price from price_points
        where seller_id = %s and valid_to is null and status in ('seller_stated','confirmed')
        order by product_norm""", (seller_id,))
    return [(r["product_norm"], float(r["price"])) for r in rows]


async def save_price(conn, seller: dict, msg_id, product_raw: str, price: float, currency_raw: str | None,
                     unit: str | None, bundle_size: float | None) -> tuple[str, float]:
    cur, _ = resolve_currency(currency_raw, seller["currency_default"], seller.get("dola_means"))
    htg = to_htg(price, cur, rates.usd_htg())
    pid, pnorm = await resolve_product(conn, seller["id"], product_raw)
    now = clock.now()
    await conn.execute("""update price_points set valid_to = %s
                          where seller_id = %s and product_norm = %s and valid_to is null""",
                       (now, seller["id"], pnorm))
    await conn.execute("""
        insert into price_points (seller_id, product_id, product_norm, unit, bundle_size, price, status, confidence,
                                  valid_from, message_id, evidence)
        values (%s, %s, %s, %s, %s, %s, 'seller_stated', 1.0, %s, %s, %s)""",
                       (seller["id"], pid, pnorm, UNIT_WORDS.get(norm_word(unit or ""), unit), bundle_size, htg, now,
                        msg_id, json.dumps({"currency_raw": currency_raw, "amount_raw": price})))
    return pnorm, htg


# ---------------------------------------------------------------------------
# Sales

@dataclass
class Recorded:
    event: dict
    items: list[dict]
    readback: str
    conflict: dict | None = None            # {"product":..., "price":...} when flagged and to be told
    needs_dola_check: bool = False
    unpriced: bool = False
    customer: dict | None = None
    similar_customer: dict | None = None
    debt_entry_id: Any = None
    extra: dict = field(default_factory=dict)


def item_text(it: dict) -> str:
    q = float(it["quantity"])
    qty = money(q) if q != 1.5 else "1½"
    unit = f" {it['unit']}" if it.get("unit") and it["unit"] != "unit" else ""
    return f"{qty}{unit} {it['product_norm']}"


def conversion(event: dict, seller: dict) -> str:
    """' (60 US dollars × 131)' when the amount was said in another currency, so the seller sees where it comes from."""
    raw, total = _f(event.get("amount_raw")), _f(event.get("total_amount"))
    if not raw or not total or event.get("total_source") == "computed":
        return ""
    rate = round(abs(total) / raw, 2)
    if rate <= 1 or (seller.get("currency_default") or "HTG") != "HTG":
        return ""                            # fmt_amount already shows both for sellers who count in dollars
    return f" ({money(raw)} {C.word(C.CURRENCY_NAMES['HTD' if rate == 5 else 'USD'])} × {money(rate)})"


def make_readback(event: dict, items: list[dict], seller: dict) -> str:
    parts = ", ".join(item_text(i) for i in items) if items else ""
    total = _f(event.get("total_amount"))
    if total is not None:
        amt = fmt_amount(abs(total), seller)
        amt += conversion(event, seller)
        return f"{parts} = {amt}" if parts else amt
    return f"{parts} ({C.word(('pa gen pri', 'no price', 'sans prix'))})"


async def _expected_total(conn, seller_id, items: list[dict]) -> tuple[float | None, list[tuple[str, float]]]:
    """Sum of quantity x seller-stated price, or None if any item has no price."""
    total = 0.0
    used = []
    for it in items:
        p = await current_price(conn, seller_id, it["product_norm"])
        if p is None:
            return None, []
        price = float(p["price"])
        bundle = _f(p["bundle_size"])
        q = float(it["quantity"])
        total += (q / bundle) * price if bundle else q * price
        used.append((it["product_norm"], price))
    return round(total, 2), used


async def record_sale(conn, seller: dict, msg_id, sale: Sale, kind: str, confidence: float,
                      low_confidence: bool = False) -> Recorded:
    """Store one sale (or return) with its items. Totals: stated > sum of line amounts > price book > unpriced."""
    cur, needs_dola = resolve_currency(sale.currency_raw, seller["currency_default"], seller.get("dola_means"))
    sign = -1 if kind == "return" else 1
    items: list[dict] = []
    for it in sale.items:
        pid, pnorm = await resolve_product(conn, seller["id"], it.product_raw, it.product_guess)
        unit = UNIT_WORDS.get(norm_word(it.unit or ""), it.unit) if it.unit else None
        line = to_htg(it.line_amount, cur, rates.usd_htg()) if it.line_amount else None
        items.append({"product_id": pid, "product_raw": it.product_raw, "product_norm": pnorm,
                      "quantity": it.quantity, "unit": unit, "line_amount": line,
                      "is_return": kind == "return" or it.is_return, "bundle_size": it.bundle_size})
    amount_raw = sale.total_amount
    total = None
    source = None
    if sale.total_amount is not None:
        total, source = to_htg(sale.total_amount, cur, rates.usd_htg()), "stated"
    elif items and all(i["line_amount"] for i in items):
        total, source = round(sum(i["line_amount"] for i in items), 2), "line_items"
        amount_raw = sum(it.line_amount for it in sale.items if it.line_amount)
    elif items:
        exp, _ = await _expected_total(conn, seller["id"], items)
        if exp is not None:
            total, source = exp, "computed"
    # Price conflict (§10): a stated total far from the seller's own stated prices.
    flag = "low_confidence" if low_confidence else None
    conflict = None
    if source in ("stated", "line_items") and items and kind == "sale":
        exp, used = await _expected_total(conn, seller["id"], items)
        if exp and abs(total - exp) > CONFLICT_PCT * exp and abs(total - exp) > CONFLICT_MIN_HTG:
            flag = flag or "price_conflict"
            if flag == "price_conflict":
                prod = used[0][0]
                lnow = local_now(seller)
                start, end = local_day_bounds(seller, lnow.date())
                already = await fetchval(conn, """
                    select count(*) from sale_events e join sale_items i on i.sale_event_id = e.id
                    where e.seller_id = %s and e.flag = 'price_conflict' and e.flag_notified
                      and i.product_norm = %s and e.created_at >= %s and e.created_at < %s""",
                                         (seller["id"], prod, start, end))
                if not already:
                    conflict = {"product": prod, "price": used[0][1]}
    occurred = occurred_at_from_hint(sale.time_hint, seller)
    ev = await fetchone(conn, """
        insert into sale_events (seller_id, message_id, kind, occurred_at, total_amount, total_source, amount_raw,
                                 currency_raw, flag, flag_notified, on_credit, parse_confidence, created_at)
        values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
                        (seller["id"], msg_id, kind, occurred, None if total is None else sign * total, source,
                         amount_raw, sale.currency_raw, flag, conflict is not None, sale.on_credit, confidence,
                         clock.now()))
    for i in items:
        await conn.execute("""
            insert into sale_items (sale_event_id, product_id, product_raw, product_norm, quantity, unit, line_amount,
                                    is_return, bundle_size)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                           (ev["id"], i["product_id"], i["product_raw"], i["product_norm"], i["quantity"], i["unit"],
                            i["line_amount"], i["is_return"], i["bundle_size"]))
    return Recorded(event=ev, items=items, readback=make_readback(ev, items, seller), conflict=conflict,
                    needs_dola_check=needs_dola and sale.currency_raw is not None,
                    unpriced=total is None)


async def event_items(conn, event_id) -> list[dict]:
    return await fetchall(conn, "select * from sale_items where sale_event_id = %s order by id", (event_id,))


async def snapshot(conn, event_id) -> dict:
    ev = await fetchone(conn, "select * from sale_events where id = %s", (event_id,))
    items = await event_items(conn, event_id)
    return json.loads(json.dumps({"event": ev, "items": items}, default=str))


async def find_target(conn, seller_id, target: str = "last", hint: str | None = None,
                      product: str | None = None) -> dict | None:
    """Which sale a correction or void points at (§4.4). Default: the seller's last active sale.
    A sale named by its time is found by find_by_time, never here: a time must not fall back to "the last one"."""
    if target == "by_time":
        raise ValueError("a sale named by its time is looked up with find_by_time")
    rows = await fetchall(conn, """
        select * from sale_events where seller_id = %s and status = 'active'
        order by created_at desc limit 20""", (seller_id,))
    if not rows:
        return None
    want = norm_name(product or hint or "") if (target == "by_description" or product) else ""
    if want:
        for r in rows:
            items = await event_items(conn, r["id"])
            if any(want in (i["product_norm"], norm_name(i["product_raw"])) for i in items):
                return r
        # "anile vant Janèt la", "non, Janèt se 500": the sale that names this customer
        for r in rows:
            if r["customer_id"] and want == await fetchval(conn, "select name_norm from customers where id = %s", (r["customer_id"],)):
                return r
        # the canonical name may differ from what the seller wrote
        pid, pnorm = await resolve_product(conn, seller_id, want)
        for r in rows:
            items = await event_items(conn, r["id"])
            if any(i["product_norm"] == pnorm for i in items):
                return r
        if target == "by_description" and not product:
            return None          # "cancel the oil sale" with no oil sale: say so, don't cancel another one
    return rows[0]


TIME_WINDOW_MINUTES = 5       # "the 3:30 sale" may have been written down at 3:27 or 3:34


def hours_of_hint(hint: str | None) -> tuple[list[int], int] | None:
    """'15:30' -> ([15], 30). '3:30' -> ([3, 15], 30): no am or pm was said, so both are looked at.
    '03:30' (two digits) and anything from 13 up are taken as written."""
    m = re.search(r"(\d{1,2})\s*(?:[:hèe]\s*(\d{2}))?", hint or "")
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if hour > 23 or minute > 59:
        return None
    low = (hint or "").lower()
    if re.search(r"\b(pm|diswa|aswe|apremidi|soir|evening|afternoon)\b", low) and hour < 12:
        return [hour + 12], minute
    if re.search(r"\b(am|maten|dimaten|matin|morning)\b", low):
        return [0 if hour == 12 else hour], minute
    if hour >= 13 or hour == 0 or len(m.group(1)) == 2 and hour < 10:
        return [hour], minute
    return ([12, 0] if hour == 12 else [hour, hour + 12]), minute


async def find_by_time(conn, seller: dict, hint: str | None) -> tuple[dict | None, list[dict]]:
    """The active sale made at this time of day (§4.4). Returns (the sale, the sales it could be).

    One sale in the very minute wins. Otherwise one sale within TIME_WINDOW_MINUTES wins. When several fit,
    or none does, no sale is returned: the caller asks which one, or says there is none. It never falls back
    to "the last sale". Today is looked at first, then yesterday."""
    want = hours_of_hint(hint)
    if want is None:
        return None, []
    hours, minute = want
    tz = tz_of(seller)
    today = local_now(seller).date()
    start, _ = local_day_bounds(seller, today - timedelta(days=1))
    # Same minute: in the order the seller sent them, so "1" and "2" always name the same sales.
    rows = await fetchall(conn, """select e.* from sale_events e join messages m on m.id = e.message_id
                                   where e.seller_id = %s and e.status = 'active' and e.occurred_at >= %s
                                   order by e.occurred_at, m.seq, e.created_at, e.id""", (seller["id"], start))

    def gap(row: dict) -> int:
        at = row["occurred_at"].astimezone(tz)
        mins = at.hour * 60 + at.minute
        return min(min(abs(mins - (h * 60 + minute)), 1440 - abs(mins - (h * 60 + minute))) for h in hours)

    for day in (today, today - timedelta(days=1)):
        that_day = [r for r in rows if r["occurred_at"].astimezone(tz).date() == day]
        for limit in (0, TIME_WINDOW_MINUTES):
            fit = [r for r in that_day if gap(r) <= limit]
            if len(fit) == 1:
                return fit[0], fit
            if fit:
                return None, fit
    return None, []


async def _revise(conn, event_id, before: dict, cause_msg) -> dict:
    after = await snapshot(conn, event_id)
    rev = await fetchval(conn, "update sale_events set revision = revision + 1 where id = %s returning revision",
                         (event_id,))
    await conn.execute("""insert into sale_event_revisions (sale_event_id, revision, cause_message_id, before_json, after_json)
                          values (%s,%s,%s,%s,%s)""", (event_id, rev, cause_msg, json.dumps(before), json.dumps(after)))
    return after


async def void_sale(conn, seller: dict, event: dict, cause_msg) -> str:
    before = await snapshot(conn, event["id"])
    await conn.execute("update sale_events set status = 'voided' where id = %s", (event["id"],))
    await _sync_credit(conn, seller, event["id"], cause_msg)
    await _revise(conn, event["id"], before, cause_msg)
    items = await event_items(conn, event["id"])
    await unlearn_aliases(conn, seller["id"], items, wrong_product=False)
    return make_readback(event, items, seller)


def _usd_rate_of(event: dict, seller: dict) -> float:
    """The rate a sale in US dollars was saved with, so correcting it later doesn't move it to another day's rate."""
    raw, total = _f(event.get("amount_raw")), _f(event.get("total_amount"))
    cur, _ = resolve_currency(event.get("currency_raw"), seller["currency_default"], seller.get("dola_means"))
    return round(abs(total) / raw, 2) if cur == "USD" and raw and total else rates.usd_htg()


async def edit_sale(conn, seller: dict, event: dict, cause_msg, *, product_from: str | None = None,
                    product_to: str | None = None, new_items: list[Item] | None = None,
                    new_total: float | None = None, currency_raw: str | None = None) -> tuple[str, dict]:
    """Apply a correction and keep the old version in sale_event_revisions."""
    before = await snapshot(conn, event["id"])
    rate = _usd_rate_of(event, seller)
    if product_to:
        items = await event_items(conn, event["id"])
        target = None
        if product_from:
            want = norm_name(product_from)
            _, want_norm = await resolve_product(conn, seller["id"], product_from)
            target = next((i for i in items if i["product_norm"] in (want, want_norm)
                           or norm_name(i["product_raw"]) == want), None)
        if target is None and len(items) == 1:
            target = items[0]
        if target is not None:
            await unlearn_aliases(conn, seller["id"], [target], wrong_product=True)
            pid, pnorm = await resolve_product(conn, seller["id"], product_to)
            await conn.execute("update sale_items set product_id=%s, product_norm=%s, product_raw=%s where id=%s",
                               (pid, pnorm, product_to, target["id"]))
    if new_items:
        old_items = await event_items(conn, event["id"])
        kept = {(norm_name(i.product_raw), (await resolve_product(conn, seller["id"], i.product_raw, i.product_guess))[0])
                for i in new_items}
        await unlearn_aliases(conn, seller["id"], [i for i in old_items
                                                   if (norm_name(i["product_raw"] or ""), i["product_id"]) not in kept],
                              wrong_product=True)
        await conn.execute("delete from sale_items where sale_event_id = %s", (event["id"],))
        cur, _ = resolve_currency(currency_raw or event.get("currency_raw"), seller["currency_default"],
                                  seller.get("dola_means"))
        for it in new_items:
            pid, pnorm = await resolve_product(conn, seller["id"], it.product_raw, it.product_guess)
            line = to_htg(it.line_amount, cur, rate) if it.line_amount else None
            await conn.execute("""
                insert into sale_items (sale_event_id, product_id, product_raw, product_norm, quantity, unit, line_amount,
                                        is_return, bundle_size) values (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                               (event["id"], pid, it.product_raw, pnorm, it.quantity, it.unit, line,
                                event["kind"] == "return", it.bundle_size))
    if new_total is None and currency_raw and not new_items and event.get("amount_raw") is not None:
        new_total = float(event["amount_raw"])          # same amount, another currency
    if new_total is not None:
        if currency_raw and not new_items:              # keep the line amounts in step with the total
            old_cur, _ = resolve_currency(event.get("currency_raw"), seller["currency_default"], seller.get("dola_means"))
            new_cur, _ = resolve_currency(currency_raw, seller["currency_default"], seller.get("dola_means"))
            ratio = to_htg(1, new_cur, rate) / to_htg(1, old_cur, rate)
            await conn.execute("""update sale_items set line_amount = round(line_amount * %s::numeric, 2)
                                  where sale_event_id=%s and line_amount is not null""", (ratio, event["id"]))
        cur, _ = resolve_currency(currency_raw or event.get("currency_raw"), seller["currency_default"],
                                  seller.get("dola_means"))
        htg = to_htg(new_total, cur, rate)
        sign = -1 if event["kind"] == "return" else 1
        await conn.execute("""update sale_events set total_amount=%s, total_source='stated', amount_raw=%s,
                              currency_raw = coalesce(%s, currency_raw),
                              flag = case when flag = 'price_conflict' then null else flag end where id=%s""",
                           (sign * htg, new_total, currency_raw, event["id"]))
    elif new_items and all(i.line_amount for i in new_items):
        total = sum(i.line_amount for i in new_items)
        sign = -1 if event["kind"] == "return" else 1
        await conn.execute("""update sale_events set total_amount=%s, total_source='line_items', amount_raw=%s,
                              currency_raw = coalesce(%s, currency_raw) where id=%s""",
                           (sign * to_htg(total, cur, rate), total, currency_raw, event["id"]))
    await conn.execute("update sale_events set flag = null where id = %s and flag = 'low_confidence'", (event["id"],))
    await _sync_credit(conn, seller, event["id"], cause_msg)
    after = await _revise(conn, event["id"], before, cause_msg)
    ev = await fetchone(conn, "select * from sale_events where id = %s", (event["id"],))
    return make_readback(ev, await event_items(conn, event["id"]), seller), after


async def payments_received(conn, seller_id, start, end) -> float:
    """Credit that customers paid back in [start, end): money that came in without a sale that day. Together with
    cash sales it is "money that came into your hands", the one definition the chat and the report page share."""
    v = await fetchone(conn, """
        select coalesce(-sum(amount), 0) as paid from debt_entries
        where seller_id = %s and kind = 'payment' and amount is not null
          and (%s::timestamptz is null or occurred_at >= %s) and (%s::timestamptz is null or occurred_at < %s)""",
                       (seller_id, start, start, end, end))
    return float(v["paid"])


# ---------------------------------------------------------------------------
# Customers and debts (§4.8). debt_entries is append-only: changes are adjustments.

def tight_name(name_norm: str) -> str:
    """'ti pye' and 'tipye' are one name: the same letters, written with or without a space."""
    return re.sub(r"[^a-z0-9]", "", name_norm)


async def match_customer(conn, seller_id, raw: str) -> tuple[dict | None, bool]:
    """(customer, sure). sure is True for the same name (accents, capitals and spaces aside). A name that is
    only close ('Jak' with 'Jan' on record) comes back with sure False: fine for looking something up, never
    enough to move money. Then the seller is asked."""
    n = norm_name(raw)
    row = await fetchone(conn, "select * from customers where seller_id = %s and name_norm = %s", (seller_id, n))
    if row:
        return row, True
    unknown = norm_name(C.CREDIT_UNKNOWN_NAME[0])
    if tight_name(n):
        rows = await fetchall(conn, "select * from customers where seller_id = %s and name_norm <> %s", (seller_id, unknown))
        same = [r for r in rows if tight_name(r["name_norm"]) == tight_name(n)]
        if len(same) == 1:
            return same[0], True
    near = await fetchone(conn, """select *, similarity(name_norm, %s) as sim from customers
                                   where seller_id = %s and name_norm <> %s order by sim desc limit 1""", (n, seller_id, unknown))
    if near and (near["sim"] >= CUSTOMER_TRGM_MIN or _close(near["name_norm"], n)):
        near.pop("sim", None)
        return near, False
    return None, False


async def find_or_create_customer(conn, seller_id, raw: str) -> tuple[dict, dict | None]:
    """Returns (customer, similar_existing). similar_existing is set when a new name is close to an old one."""
    n = norm_name(raw)
    found, sure = await match_customer(conn, seller_id, raw)
    if found and sure:
        return found, None
    raw_clean = " ".join(w.capitalize() if w.islower() else w for w in raw.strip().split())
    row = await fetchone(conn, """insert into customers (seller_id, name_raw, name_norm, created_at)
                                  values (%s,%s,%s,%s) returning *""", (seller_id, raw_clean, n, clock.now()))
    return row, found


def _close(a: str, b: str) -> bool:
    """One edit apart (Jan / Jann, Mari / Marie) for short names trigrams miss."""
    if abs(len(a) - len(b)) > 1 or min(len(a), len(b)) < 3:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return any(l[:i] + l[i + 1:] == s for i in range(len(l)))


async def unknown_customer(conn, seller_id) -> dict:
    name = C.CREDIT_UNKNOWN_NAME[0]
    n = norm_name(name)
    row = await fetchone(conn, "select * from customers where seller_id=%s and name_norm=%s", (seller_id, n))
    if row:
        return row
    return await fetchone(conn, "insert into customers (seller_id, name_raw, name_norm) values (%s,%s,%s) returning *",
                          (seller_id, name, n))


async def find_customer(conn, seller_id, raw: str) -> dict | None:
    """The customer a question is about ("how much does Jak owe me?"): a close name is good enough to look.
    To record money, use match_customer and ask when it is not sure."""
    return (await match_customer(conn, seller_id, raw))[0]


async def balance(conn, customer_id) -> float:
    v = await fetchval(conn, "select coalesce(sum(amount), 0) from debt_entries where customer_id = %s", (customer_id,))
    return float(v or 0)


async def add_debt(conn, seller_id, customer_id, kind: str, amount: float | None, msg_id, sale_event_id=None) -> Any:
    return await fetchval(conn, """
        insert into debt_entries (seller_id, customer_id, kind, amount, sale_event_id, message_id, occurred_at, created_at)
        values (%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                          (seller_id, customer_id, kind, amount, sale_event_id, msg_id, clock.now(), clock.now()))


async def _sync_credit(conn, seller: dict, event_id, cause_msg) -> None:
    """After an edit or void of a credit sale, add an adjustment so the customer's balance matches the sale."""
    ev = await fetchone(conn, "select * from sale_events where id = %s", (event_id,))
    if not ev or not ev["on_credit"] or ev["customer_id"] is None:
        return
    current = float(await fetchval(conn, "select coalesce(sum(amount),0) from debt_entries where sale_event_id=%s",
                                   (event_id,)) or 0)
    target = 0.0 if ev["status"] == "voided" else float(ev["total_amount"] or 0)
    delta = round(target - current, 2)
    if abs(delta) >= 0.01:
        await add_debt(conn, seller["id"], ev["customer_id"], "adjustment", delta, cause_msg, event_id)


async def record_credit(conn, seller: dict, rec: Recorded, customer: dict, msg_id) -> None:
    await conn.execute("update sale_events set on_credit = true, customer_id = %s where id = %s",
                       (customer["id"], rec.event["id"]))
    amt = _f(rec.event["total_amount"])
    rec.debt_entry_id = await add_debt(conn, seller["id"], customer["id"], "credit_sale", amt, msg_id, rec.event["id"])
    rec.customer = customer


async def set_due(conn, debt_entry_id, due: date) -> None:
    """The day the customer said they will pay this credit sale."""
    await conn.execute("update debt_entries set due_on = %s where id = %s", (due, debt_entry_id))


async def set_credit_amount(conn, seller: dict, event_id, amount_htg: float, cause_msg) -> None:
    before = await snapshot(conn, event_id)
    await conn.execute("update sale_events set total_amount=%s, total_source='stated' where id=%s", (amount_htg, event_id))
    await conn.execute("update debt_entries set amount=%s where sale_event_id=%s and kind='credit_sale' and amount is null",
                       (amount_htg, event_id))
    await _revise(conn, event_id, before, cause_msg)


async def move_customer(conn, seller_id, from_id, to_id) -> None:
    """Merge two customer rows (the seller said they are the same person)."""
    await conn.execute("update debt_entries set customer_id=%s where customer_id=%s and seller_id=%s", (to_id, from_id, seller_id))
    await conn.execute("update sale_events set customer_id=%s where customer_id=%s and seller_id=%s", (to_id, from_id, seller_id))
    await conn.execute("delete from customers where id=%s and seller_id=%s", (from_id, seller_id))


async def assign_credit_customer(conn, seller_id, event_id, customer_id) -> None:
    """A credit sale stored under the unknown customer gets its real name."""
    await conn.execute("update sale_events set customer_id=%s where id=%s and seller_id=%s", (customer_id, event_id, seller_id))
    await conn.execute("update debt_entries set customer_id=%s where sale_event_id=%s and seller_id=%s",
                       (customer_id, event_id, seller_id))
    unk = norm_name(C.CREDIT_UNKNOWN_NAME[0])
    await conn.execute("""delete from customers c where seller_id=%s and name_norm=%s
                          and not exists (select 1 from debt_entries d where d.customer_id = c.id)""", (seller_id, unk))


async def debtors(conn, seller_id) -> list[dict]:
    rows = await fetchall(conn, """
        select c.id, c.name_raw, sum(d.amount) as balance, max(d.occurred_at) as last_at
        from customers c join debt_entries d on d.customer_id = c.id
        where c.seller_id = %s group by c.id, c.name_raw
        having coalesce(sum(d.amount), 0) > 0.009
        order by balance desc""", (seller_id,))
    for r in rows:
        r["balance"] = float(r["balance"])
    return rows


async def credit_items(conn, customer_id, limit: int = 3) -> list[str]:
    rows = await fetchall(conn, """
        select i.quantity, i.unit, i.product_norm, i.product_raw from debt_entries d
        join sale_events e on e.id = d.sale_event_id and e.status = 'active'
        join sale_items i on i.sale_event_id = e.id
        where d.customer_id = %s and d.kind = 'credit_sale'
        order by e.occurred_at desc limit %s""", (customer_id, limit))
    return [item_text(r) for r in rows]


async def reminder_text(conn, seller: dict, customer: dict) -> str | None:
    """A message the seller can forward. Kanè never contacts customers (§4.8)."""
    bal = await balance(conn, customer["id"])
    if bal <= 0:
        return None
    items = await credit_items(conn, customer["id"])
    items_txt = f" ({', '.join(items)})" if items else ""
    return C.t("reminder_text", customer=customer["name_raw"], seller=seller.get("display_name") or "",
               balance=fmt_amount(bal, seller), items=items_txt)
