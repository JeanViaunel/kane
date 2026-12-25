"""Conversation handlers for the seller tools: purchases and profit, price memory, supplier debts,
sòl, market-closed days and the loan record page.

conversation.py calls these; they import it lazily (it imports this module) for Turn helpers.
Every sentence comes from catalog.py.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import date, timedelta

from . import catalog as C
from . import clock, market, rates, sol as solmod, stock, suppliers
from .config import get_settings
from .db import fetchall, fetchone, fetchval
from .ledger import fmt_amount, item_text, local_now, occurred_at_from_hint, tz_of
from .normalize import currency_in_text, money, resolve_currency, to_htg
from .questions import range_bounds, range_name
from .report import day_label
from .rules_parser import _prep
from .schema import ParseResult, Question
from .tools_parser import (_CREDIT_ONLY, DAY_PHRASE, FREQ_WORDS, PRONOUN_SUPPLIER, day_answer, is_pronoun_supplier,
                           price_answer, says_from_them)

LOAN_DAYS = 30
INTENTS = {"profit", "who_i_owe", "supplier_balance", "cost_lookup"}


def _conv():
    from . import conversation
    return conversation


def _htg(turn, amount: float, currency_raw: str | None) -> float:
    cur, _ = resolve_currency(currency_raw, turn.seller["currency_default"], turn.seller.get("dola_means"))
    return to_htg(amount, cur, rates.usd_htg())


def _amt(turn, htg: float) -> str:
    return fmt_amount(htg, turn.seller)


def _said_as(turn, amount: float, currency_raw: str | None) -> str:
    """' (400 dola ayisyen)' when she said the amount in another currency than the one she counts in."""
    cur, _ = resolve_currency(currency_raw, turn.seller["currency_default"], turn.seller.get("dola_means"))
    if cur == (turn.seller.get("currency_default") or "HTG"):
        return ""
    return f" ({money(amount)} {C.word(C.CURRENCY_NAMES[cur])})"


def _unit_name(u: str | None) -> str:
    return C.word(C.UNIT_NAMES.get(u or "unit", (u or "",) * 3))


def _short_day(d: date) -> str:
    return f"{d.day} {C.word(C.MONTHS[d.month - 1])[:3]}"


def _day_words(d: date, seller: dict) -> str:
    today = local_now(seller).date()
    if d == today:
        return C.word(C.RANGE_NAMES["today"]).lower()
    if d == today - timedelta(days=1):
        return C.word(C.RANGE_NAMES["yesterday"]).lower()
    if d == today + timedelta(days=1):
        return C.word(C.TOMORROW)
    return day_label(d)


# ---------------------------------------------------------------------------
# Pending answers handled before parsing

PENDING_KINDS = {"purchase_factor": 24, "purchase_supplier": 24, "purchase_amount": 24, "purchase_link_debt": 24,
                 "sol_setup": 24, "loan_consent": 2}
# Questions about one purchase: a day ('samdi pase') answers none of them but dates the purchase.
PURCHASE_KINDS = ("purchase_amount", "purchase_supplier", "purchase_link_debt")
# A supplier debt said this recently may be the price of a purchase said next ('m dwe Tipye 400' / 'm achte let nan men l').
LINK_WINDOW = timedelta(hours=2)
async def _redate_purchase(turn, purchase_id, hint: str) -> None:
    when = occurred_at_from_hint(hint, turn.seller)
    await turn.conn.execute("update purchases set occurred_at=%s where id=%s", (when, purchase_id))
    day = when.astimezone(tz_of(turn.seller)).date()
    await turn.say(C.t("purchase_date_saved", day=_day_words(day, turn.seller)))


async def handle_pending(turn) -> bool:
    """Answers to the questions this module asks. Returns True when the message was used up."""
    p = turn.pending
    if not p or p["kind"] not in PENDING_KINDS:
        return False
    kind, payload = p["kind"], p["payload"] or {}
    d = " ".join(w for w in _prep(turn.text).split() if w != "zzsep")
    nums = re.findall(r"\d+(?:\.\d+)?", d)
    cv = _conv()
    if kind == "purchase_factor":
        if len(nums) == 1 and len(d.split()) <= 4:
            await _save_factor(turn, payload, float(nums[0]), d)
            return True
        return False
    if kind in PURCHASE_KINDS and payload.get("purchase_id") and (hint := day_answer(turn.text)):
        # Not an answer to the question, but part of the same purchase: date it, then ask again.
        await _redate_purchase(turn, payload["purchase_id"], hint)
        await turn.say(payload.get("q") or C.t("ask_purchase_amount"))
        return True
    if kind == "purchase_link_debt":
        return await _link_answer(turn, payload, d)
    if kind == "purchase_amount":
        got = price_answer(re.sub(r"^(?:non|no|nan) (?=(?:se |se te )?\$? ?\d)", "", d))    # "non, se 3500": still the price
        if got:
            amount, cur, credit = got
            hint = re.search(DAY_PHRASE, d)
            if hint:
                await turn.conn.execute("update purchases set occurred_at=%s where id=%s",
                                        (occurred_at_from_hint(hint.group(0), turn.seller), payload["purchase_id"]))
            if credit:
                await turn.conn.execute("update purchases set on_credit=true where id=%s", (payload["purchase_id"],))
            htg = _htg(turn, amount, cur)
            await cv.clear_pending(turn)
            await stock.set_purchase_total(turn.conn, payload["purchase_id"], htg)
            await _after_purchase_total(turn, payload["purchase_id"])
            return True
        if re.fullmatch(r"(?:" + _CREDIT_ONLY[3:-3] + r")", " ".join(d.split())):
            # 'a kredi', 'm dwe l': not paid yet, but the price is still missing.
            await turn.conn.execute("update purchases set on_credit=true where id=%s", (payload["purchase_id"],))
            await cv.ask(turn, "purchase_amount", payload, C.t("ask_purchase_amount_credit"))
            return True
        return False
    if kind == "purchase_supplier":
        if not nums and 0 < len(d.split()) <= 4 and not cv._yes(turn.text) and not cv._no(turn.text):
            sup, similar = await suppliers.find_or_create(turn.conn, turn.seller["id"], turn.text.strip(" .!?"))
            pur = await fetchone(turn.conn, "update purchases set supplier_id=%s where id=%s returning *",
                                 (sup["id"], payload["purchase_id"]))
            await cv.clear_pending(turn)
            if payload.get("owed") is not None:
                await suppliers.add(turn.conn, turn.seller["id"], sup["id"], "purchase", float(payload["owed"]),
                                    turn.msg_id, pur["id"])
            bal = await suppliers.balance(turn.conn, sup["id"])
            await turn.say(C.t("purchase_owed", supplier=sup["name_raw"], balance=_amt(turn, bal)))
            await _ask_if_same_supplier(turn, sup, similar)
            return True
        return False
    if kind == "sol_setup":
        return await _sol_setup_answer(turn, payload, d, nums)
    if kind == "loan_consent":
        if cv._yes(turn.text):
            await cv.clear_pending(turn)
            await _make_loan_page(turn)
            return True
        if cv._no(turn.text):
            await cv.clear_pending(turn)
            await turn.say(C.t("loan_declined"))
            return True
        return False
    return False


# ---------------------------------------------------------------------------
# Purchases (tool 1) and price memory (tool 4)

async def handle_purchase(turn, r: ParseResult) -> None:
    p = r.purchase
    cv = _conv()
    if p is None or r.confidence < cv.LOW or (not p.items and p.total_amount is None):
        await turn.say(C.t("purchase_unclear"))
        return
    seller = turn.seller
    said = currency_in_text(turn.text or "")
    if said and (p.total_amount is not None or any(it.line_amount for it in p.items)):
        p = p.model_copy(update={"currency_raw": said})
    if p.supplier_raw is None and says_from_them(turn.text or ""):
        p = p.model_copy(update={"supplier_raw": PRONOUN_SUPPLIER})   # the model sometimes drops 'nan men l'
    pronoun = is_pronoun_supplier(p.supplier_raw)
    similar = None
    if pronoun:
        # 'nan men l' (from him/her): the supplier named in the messages just before, if any.
        p = p.model_copy(update={"supplier_raw": None})
        sup = await _recent_supplier(turn.conn, seller["id"])
    else:
        sup, similar = await suppliers.find_or_create(turn.conn, seller["id"], p.supplier_raw) if p.supplier_raw else (None, None)
    debt = await _recent_debt(turn.conn, seller["id"], sup["id"]) if sup and p.paid_now is None else None
    rec = await stock.record_purchase(turn.conn, seller, turn.msg_id, p, sup["id"] if sup else None)
    pur, items = rec["purchase"], rec["items"]
    if debt and (rec["total"] is None or abs(rec["total"] - float(debt["amount"])) < 0.01):
        # Split messages: 'm dwe Tipye 400 dola' then 'm achte 1 kès lèt nan men l'. Ask, don't assume.
        rb = stock.purchase_readback(items, None, seller)
        await turn.say(C.t("purchase_ack_from", readback=rb, supplier=sup["name_raw"]))
        await cv.ask(turn, "purchase_link_debt",
                     {"purchase_id": str(pur["id"]), "entry_id": str(debt["id"]), "amount": float(debt["amount"])},
                     C.t("ask_purchase_link_debt", readback=rb, supplier=sup["name_raw"],
                         amount=_amt(turn, float(debt["amount"]))))
        return
    rb = stock.purchase_readback(items, rec["total"], seller)
    lines = [C.t("purchase_ack_from", readback=rb, supplier=sup["name_raw"]) if sup else C.t("purchase_ack", readback=rb)]
    if rec["owed"] is not None and sup:
        await suppliers.add(turn.conn, seller["id"], sup["id"], "purchase", rec["owed"], turn.msg_id, pur["id"])
        lines.append(C.t("purchase_owed", supplier=sup["name_raw"], balance=_amt(turn, await suppliers.balance(turn.conn, sup["id"]))))
    lines += await _memory_lines(turn, pur["id"], items)
    await turn.say("\n".join(lines))
    # One follow-up question at most: total, then who (on credit), then the conversion.
    if rec["total"] is None:
        await cv.ask(turn, "purchase_amount", {"purchase_id": str(pur["id"])}, C.t("ask_purchase_amount"))
        return
    if p.on_credit and sup is None:
        await cv.ask(turn, "purchase_supplier", {"purchase_id": str(pur["id"]), "owed": rec["owed"]},
                     C.t("ask_purchase_supplier"))
        return
    await _maybe_ask_factor(turn, items, {"same_new": str(sup["id"]), "same_old": str(similar["id"])} if sup and similar else None)
    await _ask_if_same_supplier(turn, sup, similar)


async def _ask_if_same_supplier(turn, new: dict | None, similar: dict | None) -> None:
    """A new supplier whose name is close to one on record: ask whether they are one, unless another question is
    already open (one question at a time; the two then stay separate, which loses nothing)."""
    if new is None or similar is None or turn.pending is not None:
        return
    await _conv().ask(turn, "supplier_same", {"new_id": str(new["id"]), "old_id": str(similar["id"])},
                      C.t("supplier_same", new=new["name_raw"], old=similar["name_raw"]))


async def answer_supplier_same(turn, yes: bool) -> None:
    payload = turn.pending["payload"]
    await _conv().clear_pending(turn)
    old = await fetchone(turn.conn, "select * from suppliers where id=%s and seller_id=%s", (payload["old_id"], turn.seller["id"]))
    new = await fetchone(turn.conn, "select * from suppliers where id=%s and seller_id=%s", (payload["new_id"], turn.seller["id"]))
    if yes and old and new:
        await suppliers.merge(turn.conn, turn.seller["id"], new["id"], old["id"])
        bal = await suppliers.balance(turn.conn, old["id"])
        await turn.say(C.t("supplier_merged", old=old["name_raw"], balance=_amt(turn, bal)))
    else:
        await turn.say(C.t("customer_kept"))


async def answer_supplier_match(turn, yes: bool) -> None:
    """The answer to "Is Madan Jak the same as Madan Jan?", asked before recording what she owes or paid."""
    payload = turn.pending["payload"]
    await _conv().clear_pending(turn)
    r = ParseResult.model_validate(payload["result"])
    turn.text = payload.get("text") or turn.text          # her own words carry the currency ('$400 ayisyen')
    near = await fetchone(turn.conn, "select * from suppliers where id=%s and seller_id=%s", (payload["supplier_id"], turn.seller["id"]))
    if yes and near:
        await _apply_supplier(turn, r, near)
    elif r.supplier.action == "clear":
        await turn.say(C.t("supplier_unknown", supplier=r.supplier.supplier_raw.title()))
    else:
        await _apply_supplier(turn, r, await suppliers.create(turn.conn, turn.seller["id"], r.supplier.supplier_raw))


async def _recent_debt(conn, seller_id, supplier_id) -> dict | None:
    """The supplier debt said in the last two hours that no purchase explains yet."""
    return await fetchone(conn, """
        select e.* from supplier_entries e
        where e.seller_id=%s and e.supplier_id=%s and e.kind='debt' and e.purchase_id is null and e.created_at > %s
        order by e.created_at desc limit 1""", (seller_id, supplier_id, clock.now() - LINK_WINDOW))


async def _recent_supplier(conn, seller_id) -> dict | None:
    """Who 'him/her' is: the supplier of the last debt, payment or purchase in the last two hours."""
    return await fetchone(conn, """
        select s.* from suppliers s join (
            select supplier_id, created_at from supplier_entries where seller_id=%s and created_at > %s
            union all
            select supplier_id, created_at from purchases
            where seller_id=%s and supplier_id is not null and status='active' and created_at > %s
        ) x on x.supplier_id = s.id
        order by x.created_at desc limit 1""",
                          (seller_id, clock.now() - LINK_WINDOW, seller_id, clock.now() - LINK_WINDOW))


async def _link_answer(turn, payload: dict, d: str, decision: bool | None = None) -> bool:
    """'Se pou lèt sa a ou dwe Tipye 2,000 goud?' Yes: the debt is this purchase on credit. No: ask the price."""
    cv = _conv()
    pid = payload["purchase_id"]
    if decision is None:
        decision = True if cv._yes(turn.text) else False if cv._no(turn.text) else None
    if decision is True:
        await cv.clear_pending(turn)
        amount = float(payload["amount"])
        await turn.conn.execute("update purchases set on_credit=true, paid_now=null where id=%s", (pid,))
        await stock.set_purchase_total(turn.conn, pid, amount)
        await turn.conn.execute("update supplier_entries set purchase_id=%s where id=%s", (pid, payload["entry_id"]))
        pur = await fetchone(turn.conn, "select * from purchases where id=%s", (pid,))
        items = await stock.purchase_items(turn.conn, pid)
        sup = await fetchone(turn.conn, "select * from suppliers where id=%s", (pur["supplier_id"],))
        lines = [C.t("purchase_linked", readback=stock.purchase_readback(items, amount, turn.seller),
                     supplier=sup["name_raw"], balance=_amt(turn, await suppliers.balance(turn.conn, sup["id"])))]
        lines += await _memory_lines(turn, pid, items)
        await turn.say("\n".join(lines))
        await _maybe_ask_factor(turn, items)
        return True
    if decision is False:
        await cv.ask(turn, "purchase_amount", {"purchase_id": pid}, C.t("ask_purchase_amount_separate"))
        return True
    got = price_answer(d)
    if got:
        # A price instead of yes/no: it is a separate purchase at that price.
        amount, cur, credit = got
        await cv.clear_pending(turn)
        if credit:
            await turn.conn.execute("update purchases set on_credit=true where id=%s", (pid,))
        await stock.set_purchase_total(turn.conn, pid, _htg(turn, amount, cur))
        await _after_purchase_total(turn, pid)
        return True
    return False


async def link_decision(turn, yes: bool) -> None:
    """Yes or no to the link question, when the model read the answer (e.g. 'wi se pou li')."""
    await _link_answer(turn, turn.pending["payload"] or {}, "", yes)


async def reask(turn) -> bool:
    """An answer that fits none of the expected forms: ask again in other words, never just 'thanks'."""
    p = turn.pending
    if not p or p["kind"] not in PENDING_KINDS:
        return False
    kind, payload = p["kind"], p["payload"] or {}
    if kind == "purchase_amount":
        await turn.say(C.t("reask_purchase_amount"))
    elif kind == "purchase_link_debt":
        await turn.say(C.t("reask_yes_no", q=payload.get("q", "")))
    else:
        await turn.say(C.t("reask_generic", q=payload.get("q", "")))
    return True


async def _after_purchase_total(turn, purchase_id) -> None:
    pur = await fetchone(turn.conn, "select * from purchases where id=%s", (purchase_id,))
    items = await stock.purchase_items(turn.conn, purchase_id)
    lines = [C.t("purchase_amount_saved", readback=stock.purchase_readback(items, float(pur["total_amount"]), turn.seller))]
    if pur["on_credit"] and pur["supplier_id"]:
        owed = float(pur["total_amount"]) - float(pur["paid_now"] or 0)
        await suppliers.add(turn.conn, turn.seller["id"], pur["supplier_id"], "purchase", owed, turn.msg_id, pur["id"])
        sup = await fetchone(turn.conn, "select * from suppliers where id=%s", (pur["supplier_id"],))
        lines.append(C.t("purchase_owed", supplier=sup["name_raw"],
                         balance=_amt(turn, await suppliers.balance(turn.conn, sup["id"]))))
    lines += await _memory_lines(turn, purchase_id, items)
    await turn.say("\n".join(lines))
    if pur["on_credit"] and not pur["supplier_id"]:
        await _conv().ask(turn, "purchase_supplier",
                          {"purchase_id": str(purchase_id), "owed": float(pur["total_amount"]) - float(pur["paid_now"] or 0)},
                          C.t("ask_purchase_supplier"))
        return
    await _maybe_ask_factor(turn, items)
    await ask_unpriced(turn)


UNPRICED_DAYS = 7


async def ask_unpriced(turn) -> bool:
    """A purchase still without a price because a newer question took the place of its own ('m achte 1 kès lèt',
    then 'm achte 1 sak diri' before answering): ask about it once more when nothing else is open, then let it be."""
    if turn.pending:
        return False
    pur = await fetchone(turn.conn, """
        select * from purchases where seller_id=%s and status='active' and total_amount is null
        and price_followup_at is null and created_at > %s order by created_at limit 1""",
                         (turn.seller["id"], clock.now() - timedelta(days=UNPRICED_DAYS)))
    if not pur:
        return False
    items = await stock.purchase_items(turn.conn, pur["id"])
    if not items:
        return False
    await turn.conn.execute("update purchases set price_followup_at=%s where id=%s", (clock.now(), pur["id"]))
    day = _day_words(pur["occurred_at"].astimezone(tz_of(turn.seller)).date(), turn.seller)
    await _conv().ask(turn, "purchase_amount", {"purchase_id": str(pur["id"])},
                      C.t("ask_earlier_purchase_amount", readback=stock.purchase_readback(items, None, turn.seller), day=day))
    return True


async def _memory_lines(turn, purchase_id, items: list[dict]) -> list[str]:
    out = []
    for it in items:
        it = dict(it)
        if it.get("unit_cost") is None:
            continue
        mem = await stock.price_memory(turn.conn, turn.seller, it, purchase_id)
        if not mem:
            continue
        unit = _unit_name(mem["unit"])
        if "prev_cost" in mem and mem.get("pct") is not None:
            if mem["pct"] > 0:
                key = "price_up"
            elif mem["pct"] < 0:
                key = "price_down"
            else:
                key = "price_same"
            out.append(C.t(key, product=mem["product"], unit=unit, cost=_amt(turn, mem["cost"]), pct=abs(mem["pct"]),
                           prev=money(mem["prev_cost"]), date=_short_day(mem["prev_date"])))
        if mem.get("unit_cost_sell") is not None and mem.get("sell_unit") != mem["unit"]:
            out.append(C.t("purchase_cost_unit", unit=_unit_name(mem["sell_unit"]), product=mem["product"],
                           cost=_amt(turn, mem["unit_cost_sell"])))
        if mem.get("suggest") and mem["suggest"] != mem["price"]:
            out.append(C.t("price_suggest", unit=_unit_name(mem.get("price_unit")), product=mem["product"],
                           suggest=money(mem["suggest"]), price=money(mem["price"])))
    return out


async def _maybe_ask_factor(turn, items: list[dict], then: dict | None = None) -> None:
    """`then` is a question that waits its turn: it is asked once this one is answered."""
    for it in items:
        it = dict(it)
        su = await stock.needs_conversion(turn.conn, turn.seller["id"], it)
        if su:
            await _conv().ask(turn, "purchase_factor",
                              {"product": it["product_norm"], "bulk": it["unit"], "sell": su, **(then or {})},
                              C.t("ask_factor", bulk=_unit_name(it["unit"]), product=it["product_norm"], sunit=_unit_name(su)))
            return


async def _save_factor(turn, payload: dict, factor: float, d: str) -> None:
    from .normalize import UNIT_WORDS
    sell = payload.get("sell")
    for w in d.split():
        if w in UNIT_WORDS and UNIT_WORDS[w] != payload["bulk"]:
            sell = UNIT_WORDS[w]
    if factor <= 0:
        await turn.say(C.t("rephrase"))
        return
    await stock.save_conversion(turn.conn, turn.seller["id"], payload["product"], payload["bulk"], factor, sell)
    await _conv().clear_pending(turn)
    last = await fetchone(turn.conn, """
        select i.unit_cost from purchase_items i join purchases p on p.id=i.purchase_id
        where p.seller_id=%s and p.status='active' and i.product_norm=%s and i.unit=%s and i.unit_cost is not null
        order by p.occurred_at desc limit 1""", (turn.seller["id"], payload["product"], payload["bulk"]))
    args = dict(bulk=_unit_name(payload["bulk"]), product=payload["product"], factor=money(factor), sunit=_unit_name(sell))
    if last:
        await turn.say(C.t("factor_saved", cost=_amt(turn, float(last["unit_cost"]) / factor), **args))
    else:
        await turn.say(C.t("factor_saved_nocost", **args))
    if payload.get("same_new") and payload.get("same_old"):
        # The purchase came from a supplier whose name is close to one on record; that question waited for this one.
        sid = turn.seller["id"]
        new = await fetchone(turn.conn, "select * from suppliers where id=%s and seller_id=%s", (payload["same_new"], sid))
        old = await fetchone(turn.conn, "select * from suppliers where id=%s and seller_id=%s", (payload["same_old"], sid))
        await _ask_if_same_supplier(turn, new, old)
    await ask_unpriced(turn)


async def void_last_purchase(turn) -> None:
    pur = await stock.last_purchase(turn.conn, turn.seller["id"])
    if pur is None:
        await turn.say(C.t("no_purchase"))
        return
    items = await stock.purchase_items(turn.conn, pur["id"])
    await stock.void_purchase(turn.conn, pur["id"])
    total = float(pur["total_amount"]) if pur["total_amount"] is not None else None
    lines = [C.t("purchase_voided", readback=stock.purchase_readback(items, total, turn.seller))]
    if pur["supplier_id"] and pur["on_credit"]:
        sup = await fetchone(turn.conn, "select * from suppliers where id=%s", (pur["supplier_id"],))
        bal = await suppliers.balance(turn.conn, sup["id"])
        if abs(bal) < 0.01:
            lines.append(C.t("supplier_balance_zero", supplier=sup["name_raw"]))
        elif bal < 0:
            lines.append(C.t("supplier_balance_adv", supplier=sup["name_raw"], credit=_amt(turn, -bal)))
        else:
            lines.append(C.t("supplier_balance", supplier=sup["name_raw"], balance=_amt(turn, bal)))
    await turn.say("\n".join(lines))


# ---------------------------------------------------------------------------
# Supplier debts (tool 3)

async def handle_supplier(turn, r: ParseResult) -> None:
    """What she owes a supplier, or paid one. The money goes to the supplier she named: one with the same name,
    or a new one. When only a close name is on record, she is asked first; nothing is recorded on a guess."""
    a = r.supplier
    conn, sid = turn.conn, turn.seller["id"]
    if a.action != "clear" and a.amount is None:
        await turn.say(C.t("rephrase"))
        return
    sup, sure = await suppliers.match(conn, sid, a.supplier_raw)
    if sup is not None and not sure:
        said = " ".join(w.capitalize() if w.islower() else w for w in a.supplier_raw.strip().split())
        await _conv().ask(turn, "supplier_match", {"supplier_id": str(sup["id"]), "result": r.model_dump(mode="json"),
                                                   "text": turn.text},
                          C.t("supplier_same", new=said, old=sup["name_raw"]))
        return
    if sup is None:
        if a.action == "clear":
            await turn.say(C.t("supplier_unknown", supplier=a.supplier_raw.title()))
            return
        sup = await suppliers.create(conn, sid, a.supplier_raw)
    await _apply_supplier(turn, r, sup)


async def _apply_supplier(turn, r: ParseResult, sup: dict) -> None:
    a = r.supplier
    conn, sid = turn.conn, turn.seller["id"]
    if a.action == "clear":
        bal = await suppliers.balance(conn, sup["id"])
        if bal > 0:
            await suppliers.add(conn, sid, sup["id"], "payment", -bal, turn.msg_id)
        await turn.say(C.t("supplier_cleared", supplier=sup["name_raw"]))
        return
    cur_raw = currency_in_text(turn.text or "") or a.currency_raw     # her own words first: '$400 ayisyen'
    htg = _htg(turn, a.amount, cur_raw)
    name = sup["name_raw"]
    if a.action == "debt":
        await suppliers.add(conn, sid, sup["id"], "debt", htg, turn.msg_id)
        bal = await suppliers.balance(conn, sup["id"])
        await turn.say(C.t("supplier_debt", supplier=name, amount=_amt(turn, htg) + _said_as(turn, a.amount, cur_raw),
                           balance=_amt(turn, bal)))
        return
    # payment, maybe "2000 sou 5000": she paid 2000 of a 5000 bill
    if a.of_total:
        total = _htg(turn, a.of_total, cur_raw)
        bal = await suppliers.balance(conn, sup["id"])
        if bal < total:
            await suppliers.add(conn, sid, sup["id"], "adjustment", total - max(bal, 0), turn.msg_id)
    await suppliers.add(conn, sid, sup["id"], "payment", -htg, turn.msg_id)
    bal = await suppliers.balance(conn, sup["id"])
    if abs(bal) < 0.01:
        await turn.say(C.t("supplier_paid_off", supplier=name, amount=_amt(turn, htg)))
    elif bal < 0:
        await turn.say(C.t("supplier_advance", supplier=name, amount=_amt(turn, htg), credit=_amt(turn, -bal)))
    else:
        await turn.say(C.t("supplier_paid", supplier=name, amount=_amt(turn, htg), balance=_amt(turn, bal)))


# ---------------------------------------------------------------------------
# Questions

async def answer(conn, seller: dict, q: Question) -> tuple[str, dict]:
    if q.intent == "profit":
        start, end = range_bounds(seller, q.range or "this_week")
        pr = await stock.profit(conn, seller, start, end)
        rname = range_name(q.range or "this_week")
        if not pr["has_costs"]:
            return C.t("profit_none"), pr
        if pr["covered_n"] == 0:
            text = C.t("profit_no_sales", range=rname)
        elif pr["profit"] >= 0:
            text = C.t("profit_answer", range=rname, profit=fmt_amount(pr["profit"], seller),
                       revenue=fmt_amount(pr["revenue"], seller), margin=pr["margin"] if pr["margin"] is not None else 0)
        else:
            text = C.t("profit_loss", range=rname, loss=fmt_amount(-pr["profit"], seller),
                       revenue=fmt_amount(pr["revenue"], seller))
        if pr["covered_n"] and len(pr["products"]) > 1:
            top = ", ".join(f"{x['product']} {money(x['profit'])}" for x in pr["products"][:3] if x["profit"] > 0)
            if top:
                text += " " + C.t("profit_top", list=top)
        if pr["uncovered_n"]:
            text += " " + C.t("profit_uncovered", n=pr["uncovered_n"], amount=fmt_amount(pr["uncovered"], seller),
                              products=", ".join(pr["missing"]) or "?")
        return text, pr
    if q.intent == "who_i_owe":
        rows = await suppliers.owed(conn, seller["id"])
        if not rows:
            return C.t("who_i_owe_none"), {"suppliers": []}
        total = sum(r["balance"] for r in rows)
        lst = "\n".join(f"{r['name_raw']}: {fmt_amount(r['balance'], seller)}" for r in rows[:8])
        return C.t("who_i_owe", n=len(rows), total=fmt_amount(total, seller), list=lst), {"suppliers": [dict(r) for r in rows]}
    if q.intent == "supplier_balance":
        sup = await suppliers.find(conn, seller["id"], q.customer_raw or "")
        if sup is None:
            cust = None
            if q.customer_raw:
                from .ledger import find_customer
                cust = await find_customer(conn, seller["id"], q.customer_raw)
            if cust:
                return C.t("not_supplier_but_customer", name=cust["name_raw"]), {}
            return C.t("supplier_unknown", supplier=(q.customer_raw or "?").title()), {}
        bal = await suppliers.balance(conn, sup["id"])
        if abs(bal) < 0.01:
            return C.t("supplier_balance_zero", supplier=sup["name_raw"]), {"balance": 0}
        if bal < 0:
            return C.t("supplier_balance_adv", supplier=sup["name_raw"], credit=fmt_amount(-bal, seller)), {"balance": bal}
        return C.t("supplier_balance", supplier=sup["name_raw"], balance=fmt_amount(bal, seller)), {"balance": bal}
    if q.intent == "cost_lookup":
        rows = await stock.cost_lookup(conn, seller, q.product_raw or "")
        if not rows:
            return C.t("cost_lookup_none", product=q.product_raw or "?"), {}
        tz = tz_of(seller)
        parts = []
        for r in rows:
            amount = r["line_amount"] if r["line_amount"] is not None else r["total_amount"]
            what = item_text(r)
            when = _short_day(r["occurred_at"].astimezone(tz).date())
            parts.append(f"{what} {fmt_amount(float(amount), seller) if amount is not None else '?'} ({when})")
        return C.t("cost_lookup", product=rows[0]["product_norm"], list="; ".join(parts)), {"n": len(rows)}
    return C.t("question_unknown"), {}


# ---------------------------------------------------------------------------
# Sòl (tool 2)

def _freq_word(f: str) -> str:
    return C.word(C.FREQ_NAMES[f])


async def handle_sol(turn, r: ParseResult) -> None:
    a = r.sol
    conn, seller = turn.conn, turn.seller
    if a.action == "setup":
        start = market.resolve_day(a.start_hint, seller) if a.start_hint else None
        payload = {"share": _htg(turn, a.amount, a.currency_raw) if a.amount else None, "frequency": a.frequency,
                   "hands": a.hands, "my_turn": a.my_turn,
                   "start": (start or local_now(seller).date()).isoformat()}
        await _sol_continue(turn, payload)
        return
    s = await solmod.active(conn, seller["id"])
    if s is None:
        await turn.say(C.t("sol_none"))
        return
    if a.action == "stop":
        st = await solmod.status(conn, seller, s)
        await solmod.stop(conn, s["id"])
        await turn.say(C.t("sol_stopped", paid=_amt(turn, st["paid"]), received=_amt(turn, st["received"])))
        return
    if a.action == "pay":
        amount = _htg(turn, a.amount, a.currency_raw) if a.amount else float(s["share"])
        await solmod.add(conn, s, "pay", amount, turn.msg_id)
        st = await solmod.status(conn, seller, s)
        lines = [C.t("sol_paid", amount=_amt(turn, amount), paid_n=st["paid_n"], hands=st["hands"])]
        lines += _sol_lines(turn, st, include_turn=False)
        await turn.say("\n".join(lines))
        return
    if a.action == "receive":
        amount = _htg(turn, a.amount, a.currency_raw) if a.amount else solmod.payout(s)
        await solmod.add(conn, s, "receive", amount, turn.msg_id)
        await turn.say(C.t("sol_received", amount=_amt(turn, amount)))
        return
    st = await solmod.status(conn, seller, s)
    lines = [C.t("sol_status", share=_amt(turn, st["share"]), freq=_freq_word(st["frequency"]), hands=st["hands"],
                 paid_n=st["paid_n"], due_n=st["due_n"])]
    lines += _sol_lines(turn, st, include_turn=True)
    await turn.say("\n".join(lines))


def _sol_lines(turn, st: dict, include_turn: bool) -> list[str]:
    seller = turn.seller
    out = []
    if st["behind_n"]:
        out.append(C.t("sol_behind", n=st["behind_n"], amount=_amt(turn, st["behind"])))
    elif st["due_n"]:
        out.append(C.t("sol_up_to_date"))
    if st["next_pay"] and st["paid_n"] < st["hands"] and not st["behind_n"]:
        out.append(C.t("sol_next", date=_day_words(st["next_pay"], seller)))
    if include_turn:
        if st["received"] > 0:
            out.append(C.t("sol_turn_done", received=_amt(turn, st["received"])))
        elif st["my_date"] >= st["today"]:
            out.append(C.t("sol_turn_future", turn=st["my_turn"], date=_day_words(st["my_date"], seller),
                           payout=_amt(turn, st["payout"])))
        else:
            out.append(C.t("sol_turn_past", date=_day_words(st["my_date"], seller)))
    return out


async def _sol_continue(turn, payload: dict) -> None:
    """Ask for the next missing piece, or start the sòl when nothing is missing."""
    cv = _conv()
    if not payload.get("share"):
        await cv.ask(turn, "sol_setup", {**payload, "want": "share"}, C.t("sol_ask_share"))
        return
    if not payload.get("frequency"):
        await cv.ask(turn, "sol_setup", {**payload, "want": "frequency"}, C.t("sol_ask_freq"))
        return
    if not payload.get("hands"):
        await cv.ask(turn, "sol_setup", {**payload, "want": "hands"}, C.t("sol_ask_hands"))
        return
    if not payload.get("my_turn") or not 1 <= int(payload["my_turn"]) <= int(payload["hands"]):
        await cv.ask(turn, "sol_setup", {**payload, "want": "my_turn"}, C.t("sol_ask_turn", hands=payload["hands"]))
        return
    if turn.pending and turn.pending["kind"] == "sol_setup":
        await cv.clear_pending(turn)
    s, replaced = await solmod.start(turn.conn, turn.seller["id"], float(payload["share"]), payload["frequency"],
                                     int(payload["hands"]), int(payload["my_turn"]), date.fromisoformat(payload["start"]))
    st = await solmod.status(turn.conn, turn.seller, s)
    lines = []
    if replaced:
        lines.append(C.t("sol_replaced"))
    lines.append(C.t("sol_started", share=_amt(turn, st["share"]), freq=_freq_word(st["frequency"]), hands=st["hands"],
                     turn=st["my_turn"], date=_day_words(st["my_date"], turn.seller), payout=_amt(turn, st["payout"])))
    past = sum(1 for d in st["rounds"] if d < st["today"])
    if past > 0:
        lines.append(C.t("sol_backlog", n=past))
    if turn.seller.get("messaging_opt_in"):
        lines.append(C.t("sol_reminders_on"))
    await turn.say("\n".join(lines))


async def _sol_setup_answer(turn, payload: dict, d: str, nums: list[str]) -> bool:
    want = payload.get("want")
    if want == "frequency":
        f = next((f for pat, f in FREQ_WORDS if re.search(pat, d)), None)
        if f is None:
            f = {"jou": "day", "day": "day", "semen": "week", "week": "week", "dimanch": "week", "mwa": "month",
                 "month": "month"}.get(d.strip().split()[-1] if d.strip() else "")
        if f is None:
            return False
        payload["frequency"] = f
    else:
        if len(nums) != 1 or len(d.split()) > 5:
            return False
        v = float(nums[0])
        if want == "share":
            cur = next((w for w in d.split() if w in ("dola", "$", "us", "usd", "goud", "g", "htg")), None)
            payload["share"] = _htg(turn, v, cur)
        elif want == "hands":
            if not 2 <= v <= 100:
                await turn.say(C.t("sol_bad_hands"))
                return True
            payload["hands"] = int(v)
        elif want == "my_turn":
            if not 1 <= v <= int(payload["hands"]):
                await turn.say(C.t("sol_ask_turn", hands=payload["hands"]))
                return True
            payload["my_turn"] = int(v)
        else:
            return False
    payload.pop("q", None)
    payload.pop("want", None)
    await _sol_continue(turn, payload)
    return True


async def sol_reminders() -> list[dict]:
    """Scheduler job: at 07:00 local or later on a round day, one reminder per sòl per day."""
    from .db import advisory_key, transaction
    from .outbound import Outbox, in_quiet_hours, window_open
    from datetime import time as dtime
    done = []
    async with transaction() as conn:
        rows = await fetchall(conn, """select s.*, row_to_json(x.*) as seller from sols s
                                       join sellers x on x.id = s.seller_id
                                       where s.status='active' and x.status='active' and x.access='ok'""")
    for row in rows:
        seller = row.pop("seller")
        seller = await _seller(seller["id"])
        lnow = local_now(seller)
        if lnow.time() < dtime(7, 0):
            continue
        box = Outbox()
        async with transaction() as conn:
            await conn.execute("select pg_advisory_xact_lock(%s)", (advisory_key(f"seller:{seller['id']}"),))
            if await fetchval(conn, "select 1 from sol_reminders where sol_id=%s and local_date=%s", (row["id"], lnow.date())):
                continue
            s = await fetchone(conn, "select * from sols where id=%s and status='active'", (row["id"],))
            if s is None:
                continue
            kind = await solmod.due_reminders(conn, seller, s)
            if kind is None:
                continue
            if s["created_at"].astimezone(lnow.tzinfo).date() == lnow.date():
                status = "skipped_new"           # she set it up today and just heard about it
            elif not seller["messaging_opt_in"]:
                status = "skipped_opt_out"
            elif in_quiet_hours(lnow):
                status = "skipped_quiet_hours"
            elif not await window_open(conn, seller["id"]):
                status = "skipped_window_closed"
            else:
                status = "sent"
            text = None
            if status == "sent":
                if kind == "turn":
                    text = C.t("sol_remind_turn", payout=fmt_amount(solmod.payout(s), seller))
                else:
                    text = C.t("sol_remind_pay", share=fmt_amount(float(s["share"]), seller))
                await box.queue(conn, seller, text, kind="reminder")
            await conn.execute("""insert into sol_reminders (sol_id, local_date, kind, status, created_at)
                                  values (%s,%s,%s,%s,%s)""", (s["id"], lnow.date(), kind, status, clock.now()))
        await box.flush()
        done.append({"seller_id": str(seller["id"]), "kind": kind, "status": status, "text": text})
    return done


async def _seller(seller_id) -> dict:
    from .db import transaction
    async with transaction() as conn:
        return await fetchone(conn, "select * from sellers where id=%s", (seller_id,))


# ---------------------------------------------------------------------------
# Market-closed days (tool 6)

async def handle_market(turn, r: ParseResult) -> None:
    a = r.market
    day = market.resolve_day(a.day_hint, turn.seller)
    if day is None:
        await turn.say(C.t("market_day_unclear"))
        return
    words = _day_words(day, turn.seller)
    if a.action == "open":
        if await market.open_day(turn.conn, turn.seller["id"], day):
            await turn.say(C.t("market_open", day=words))
        else:
            await turn.say(C.t("market_open_none", day=words))
        return
    reason = a.reason.strip() if a.reason else None
    await market.close_day(turn.conn, turn.seller["id"], day, reason, turn.msg_id)
    line = C.t("market_closed_why" if reason else "market_closed", day=words, reason=reason or "")
    start = datetime_local(day, turn.seller)
    n = await fetchval(turn.conn, """select count(*) from sale_events where seller_id=%s and status='active'
                                     and occurred_at >= %s and occurred_at < %s""",
                       (turn.seller["id"], start, start + timedelta(days=1)))
    if n:
        line += "\n" + C.t("market_closed_sales", n=n, day=words)
    await turn.say(line)


def datetime_local(d: date, seller: dict):
    from datetime import datetime, time
    return datetime.combine(d, time(0, 0), tzinfo=tz_of(seller))


# ---------------------------------------------------------------------------
# Loan record page (tool 5)

def loan_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def ref_code(token_hash: str) -> str:
    return token_hash[:8].upper()


async def ask_loan_page(turn) -> None:
    await _conv().ask(turn, "loan_consent", {}, C.t("loan_consent", days=LOAN_DAYS))


async def _make_loan_page(turn) -> None:
    conn, sid = turn.conn, turn.seller["id"]
    await conn.execute("update loan_pages set revoked_at=%s where seller_id=%s and revoked_at is null", (clock.now(), sid))
    token = secrets.token_urlsafe(24)
    await conn.execute("""insert into loan_pages (seller_id, token_hash, created_at, expires_at) values (%s,%s,%s,%s)""",
                       (sid, loan_hash(token), clock.now(), clock.now() + timedelta(days=LOAN_DAYS)))
    url = f"{get_settings().public_base_url.rstrip('/')}/p/{token}"
    await turn.say(C.t("loan_link", url=url, days=LOAN_DAYS))


async def loan_page_off(turn) -> None:
    n = await fetchval(turn.conn, """with r as (update loan_pages set revoked_at=%s where seller_id=%s and revoked_at is null
                                     and expires_at > %s returning 1) select count(*) from r""",
                       (clock.now(), turn.seller["id"], clock.now()))
    await turn.say(C.t("loan_off" if n else "loan_off_none"))
