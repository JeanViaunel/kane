"""Say back what a note means, ask about what is unclear, save each entry on a typed yes.

A voice note used to be confirmed by repeating its words ("Mwen tande: ... Se sa?"). The seller then agreed to a
transcript, and only saw what Kanè made of it after it was saved. Here she is shown the meaning instead:

    Men sa m konprann:
    1. Acha: 3 mamit diri, 150 goud chak = 450 goud
    2. Tiandré pran a kredi: 1 kilo vyann = 200 goud
    3. Janèt pran a kredi: 1 pwa = 450 goud, l ap peye Jedi 31 desanm 2026
    4. Acha: 5 sak sandeble = 10,000 goud, nan men Joseph
    Reponn WI pou m anrejistre tout, NON pou m pa anrejistre anyen, oswa nimewo liy ki pa bon an.

What goes through here:
  - every voice note that reads as entries (sales, credit sales, returns, purchases, customer payments, supplier
    debts and payments), whether it holds one entry or several;
  - a typed note with several entries (type "multi"), and a typed entry whose amount may be for each unit or for
    all of them. One typed entry that is clear is saved at once, as before.

One question at a time, and only about the part that is unclear, in this order for each entry:
  unclear   a part that could not be read: it is quoted, she writes it again or skips it
  each      "150 goud la, se pri chak mamit, oswa pri tout 3 mamit diri yo?"
  who       a credit sale without a customer, a purchase on credit without a supplier
  amount    a credit sale or a purchase without a price
"who" and "amount" can be skipped (PASE): the entry is then saved without it. Every question is a sentence from
catalog.py with the entry's own words in it; nothing a model wrote is sent to a seller.

When nothing is unclear the read-back is shown. One entry: WI or NON. Several: WI saves all, NON saves none, and
the number of a line lets her write that line again or remove it. Nothing is saved before the typed yes. On yes
every entry goes through the same handler a message with that one entry would (conversation._sales,
tools_flow.handle_purchase, ...), so balances, price memory and supplier debts behave as they always did. Their
replies come back as one message. A follow-up question a handler opens ("is Jak the same person as Jan?") is
asked after the save; if several open, they are asked one after the other (conversation.set_pending).

The open read-back is the pending prompt "note_review". Its payload holds the entries as plain data, which
question is open ("ask"), what was skipped, and for a voice note the transcript and the note's message id.
"""
from __future__ import annotations

import re

from . import catalog as C
from . import ledger, notes, rates, report, stock, suppliers, tools_flow
from .db import fetchval
from .normalize import norm_word, resolve_currency, to_htg
from .rules_parser import _prep
from .schema import Entry, ParseResult, entries_of, settle
from .tools_parser import is_pronoun_supplier, price_answer

KIND = "note_review"
SKIP_WORDS = {"pase", "passer", "skip", "sote", "kite", "kite l", "kite sa", "pass"}
REMOVE_WORDS = SKIP_WORDS | {"retire", "retire l", "retirer", "remove", "efase", "efase l", "delete", "anile", "anile l", "wete", "wete l"}
EACH_WORDS = re.compile(r"\b(chak|each|chaque|chakenn|youn|pa pyes|pa inite)\b")
ALL_WORDS = re.compile(r"\b(tout|total|all|tous|toutes|ansanm|an tout|en tout)\b")
# Questions the handlers open after saving that the read-back has already put, or let her skip.
ASKED_HERE = {"credit_who", "credit_amount", "purchase_amount", "purchase_supplier", "amount_only", "clarify"}
# Asked first among the rest: until they are answered, the entry they are about is not saved.
SAVE_WAITS = ("payment_match", "supplier_match", "purchase_link_debt")


def _conv():
    from . import conversation
    return conversation


def wanted(r: ParseResult) -> bool:
    """True for a typed message that is said back before it is saved: several entries of different kinds, or an
    amount that may be for each unit or for all."""
    if r.type == "multi":
        return True
    return any((e.sale or e.purchase) is not None and (e.sale or e.purchase).each_or_total for e in entries_of(r))


# ---------------------------------------------------------------------------
# What an entry says, in the seller's language


def _shown(name: str | None) -> str:
    return " ".join(w.capitalize() if w.islower() else w for w in (name or "").strip().split())


def _unit(u: str | None) -> str:
    return C.word(C.UNIT_NAMES.get(u or "unit", (u or "",) * 3))


async def _goods(turn, part) -> tuple[list[dict], str]:
    """The items as the ledger would name them, without saving anything."""
    items = []
    for it in part.items:
        _, pnorm = await ledger.resolve_product(turn.conn, turn.seller["id"], it.product_raw, it.product_guess)
        items.append({"product_norm": pnorm, "quantity": it.quantity, "unit": stock.norm_unit(it.unit)})
    return items, ", ".join(ledger.item_text(i) for i in items)


async def _amount(turn, part, items: list[dict], purchase: bool) -> float | None:
    """What the entry comes to in gourdes: the amount she said, else her lines added up, else (for a sale) her
    own prices for these products. None when there is no price to show."""
    seller = turn.seller
    cur, _ = resolve_currency(part.currency_raw, seller["currency_default"], seller.get("dola_means"))
    rate = rates.usd_htg()
    if part.total_amount is not None:
        return to_htg(part.total_amount, cur, rate)
    if part.items and all(it.line_amount for it in part.items):
        return round(sum(to_htg(it.line_amount, cur, rate) for it in part.items), 2)
    if items and not purchase:
        return (await ledger._expected_total(turn.conn, seller["id"], items))[0]
    return None


async def _described(turn, e: Entry) -> tuple[str, str, float | None]:
    """(the line of the read-back, the goods alone for use in a question, the amount in gourdes or None)."""
    seller = turn.seller
    if e.kind == "unclear":
        return C.t("review_line_unclear"), "", None
    if e.kind == "debt_payment":
        dp = e.debt_payment
        found, sure = await ledger.match_customer(turn.conn, seller["id"], dp.customer_raw)
        name = found["name_raw"] if found and sure else _shown(dp.customer_raw)
        if dp.clears_all:
            return C.t("review_forgiven" if dp.is_forgiven else "review_payment_all", customer=name), "", None
        htg = tools_flow._htg(turn, dp.amount, dp.currency_raw) if dp.amount is not None else None
        amount = ledger.fmt_amount(htg, seller) if htg is not None else "?"
        return C.t("review_payment", customer=name, amount=amount), "", htg
    if e.kind == "supplier":
        a = e.supplier
        found, sure = await suppliers.match(turn.conn, seller["id"], a.supplier_raw)
        name = found["name_raw"] if found and sure else _shown(a.supplier_raw)
        if a.action == "clear":
            return C.t("review_supplier_clear", supplier=name), "", None
        htg = tools_flow._htg(turn, a.amount, a.currency_raw) if a.amount is not None else None
        amount = ledger.fmt_amount(htg, seller) if htg is not None else "?"
        return C.t("review_supplier_debt" if a.action == "debt" else "review_supplier_paid", supplier=name, amount=amount), "", htg
    purchase = e.kind == "purchase"
    part = e.purchase if purchase else e.sale
    items, goods = await _goods(turn, part)
    htg = await _amount(turn, part, items, purchase)
    text = goods
    one = part.items[0] if len(part.items) == 1 else None
    if one and one.unit_price is not None and one.quantity != 1:
        text += C.t("review_each", price=ledger.fmt_amount(tools_flow._htg(turn, one.unit_price, part.currency_raw), seller))
    if htg is not None:
        text = f"{text} = {ledger.fmt_amount(htg, seller)}" if text else ledger.fmt_amount(htg, seller)
    else:
        text += f" ({C.word(('pa gen pri', 'no price', 'sans prix'))})"
    if purchase:
        line = C.t("review_purchase", goods=text)
        if part.supplier_raw and not is_pronoun_supplier(part.supplier_raw):
            line += C.t("review_from", supplier=_shown(part.supplier_raw))
        if part.on_credit:
            line += C.t("review_on_credit")
            if part.paid_now:
                line += C.t("review_paid_part", amount=ledger.fmt_amount(tools_flow._htg(turn, part.paid_now, part.currency_raw), seller))
        return line, goods, htg
    if e.kind == "return":
        return C.t("review_return", goods=text), goods, htg
    if e.kind == "debt":
        line = (C.t("review_credit", customer=_shown(part.customer_raw), goods=text) if part.customer_raw
                else C.t("review_credit_nobody", goods=text))
        if part.due_hint:
            due = ledger.due_date_from_hint(part.due_hint, seller)
            line += C.t("review_due", day=report.day_label(due) if due else part.due_hint)
        return line, goods, htg
    return C.t("review_sale", goods=text), goods, htg


def _issue(e: Entry, amount: float | None, skipped: list[str]) -> str | None:
    """The one thing to ask about this entry now, or None."""
    if e.kind == "unclear":
        return "unclear"
    if e.kind == "debt_payment" and e.debt_payment.amount is None and not e.debt_payment.clears_all \
            or e.kind == "supplier" and e.supplier.amount is None and e.supplier.action != "clear":
        return "unclear"                     # a payment with no amount cannot be recorded: she writes that part again
    part = e.sale if e.kind in ("sale", "return", "debt") else e.purchase if e.kind == "purchase" else None
    if part is None:
        return None
    if part.each_or_total:
        return "each"
    if "who" not in skipped and (e.kind == "debt" and not part.customer_raw
                                or e.kind == "purchase" and part.on_credit and not part.supplier_raw):
        return "who"
    if "amount" not in skipped and e.kind in ("debt", "purchase") and amount is None:
        return "amount"
    return None


async def _question(turn, e: Entry, what: str, n: int | None) -> str:
    """The sentence for this question. n is the line number in a note with several entries."""
    seller = turn.seller
    _, goods, _ = await _described(turn, e)
    if what == "unclear":
        q = C.t("review_q_unclear", part=" ".join((e.source_text or "").split())[:160])
    elif what == "fix":
        return C.t("review_q_fix", n=n)
    elif what == "each":
        part = e.sale or e.purchase
        items, _ = await _goods(turn, part)
        unit = _unit(items[0]["unit"]) if items[0]["unit"] and items[0]["unit"] != "unit" else items[0]["product_norm"]
        q = C.t("review_q_each", amount=ledger.fmt_amount(tools_flow._htg(turn, part.total_amount, part.currency_raw), seller),
                unit=unit, goods=goods)
    elif what == "who":
        q = C.t("review_q_who_supplier" if e.kind == "purchase" else "review_q_who_credit", goods=goods)
    else:
        q = C.t("review_q_amount_purchase" if e.kind == "purchase" else "review_q_amount", goods=goods)
    return (C.t("review_about_line", n=n) + q) if n else q


# ---------------------------------------------------------------------------
# The open read-back


def _load(payload: dict) -> list[Entry]:
    return [Entry.model_validate(d) for d in payload.get("entries", [])]


async def start(turn, r: ParseResult, heard: str | None = None) -> None:
    """Begin: say what was understood, or ask the first question. `heard` is the transcript of a voice note."""
    cv = _conv()
    state = {"msg_id": str(turn.msg_id), "voice": heard is not None, "transcript": heard,
             "entries": [e.model_dump(mode="json") for e in entries_of(r)],
             "parser": r.parser, "confidence": r.confidence, "skipped": {}, "ask": None}
    resume = cv._resume(turn) if heard is not None else None
    if resume:
        state["resume"] = resume
    await _show(turn, state, whole=True)


async def _show(turn, state: dict, whole: bool = False, note: str | None = None) -> None:
    """Ask the next question, or show the read-back when nothing is left to ask. `whole` puts the list of what was
    understood before a question; `note` is a line said first ("OK, I removed line 2")."""
    cv = _conv()
    entries = _load(state)
    if not entries:
        await _close(turn, state, note or C.t("review_empty"))
        return
    many = len(entries) > 1
    told = [await _described(turn, e) for e in entries]
    lines = "\n".join(f"{i}. {t[0]}" for i, t in enumerate(told, 1)) if many else told[0][0]
    ask = None
    for i, (e, t) in enumerate(zip(entries, told)):
        what = _issue(e, t[2], state["skipped"].get(str(i), []))
        if what:
            ask = {"i": i, "what": what}
            break
    state = {**state, "ask": ask}
    head = [note] if note else []
    if ask:
        q = await _question(turn, entries[ask["i"]], ask["what"], ask["i"] + 1 if many else None)
        if whole and many:
            head.append(C.t("review_so_far", lines=lines))
        text = "\n\n".join([*head, q])
    else:
        q = text = "\n\n".join([*head, C.t("review_many", lines=lines) if many else C.t("clarify_readback", readback=lines)])
    await cv.set_pending(turn, KIND, {k: v for k, v in state.items() if k != "q"}, q)
    await turn.say(text)


async def _close(turn, state: dict, text: str) -> None:
    """End without saving. A question that was open before a voice note came in is put back and asked again."""
    cv = _conv()
    resume = state.get("resume")
    if resume:
        await cv.set_pending(turn, resume["kind"], resume["payload"])
        q = resume["payload"].get("q")
        await turn.say(text + (f"\n{q}" if q else ""))
    else:
        await cv.clear_pending(turn)
        await turn.say(text)


def _pick(state: dict, text: str) -> int | None:
    """The line number typed in answer to a read-back of several entries."""
    m = re.fullmatch(r"\s*#?\s*(\d{1,2})\s*[.)]?\s*", text)
    n = int(m.group(1)) if m else 0
    return n if len(state.get("entries", [])) > 1 and 1 <= n <= len(state["entries"]) else None


def settles(turn, text: str) -> bool:
    """True when answer() reads this text itself, without a model: used to skip a model call made ahead of time."""
    cv = _conv()
    state = (turn.pending or {}).get("payload") or {}
    ask = state.get("ask")
    short = cv._short(text)
    if cv._no(text) and not short.isdigit():
        return True
    if not ask:
        return bool(_pick(state, text)) or cv._yes(text) or cv._no(text)
    if ask["what"] == "each":
        return bool(EACH_WORDS.search(norm_word(text)) or ALL_WORDS.search(norm_word(text)))
    if short in REMOVE_WORDS:
        return True
    if ask["what"] == "amount":
        return price_answer(_prep(text).replace(" zzsep ", " ")) is not None
    if ask["what"] == "who":
        return _name_answer(turn, text) is not None
    return False


def _name_answer(turn, text: str) -> str | None:
    cv = _conv()
    name = text.strip(" .!?")
    if not name or re.search(r"\d", name) or len(name.split()) > 4 or cv._yes(text) or cv._no(text):
        return None
    return name


async def answer(turn) -> bool:
    """A typed message while a read-back is open. True when it was an answer; False lets the message be read as a
    new one, which then takes the read-back's place."""
    cv = _conv()
    state = dict(turn.pending["payload"] or {})
    state.pop("_next", None)
    text, short = turn.text, cv._short(turn.text)
    ask = state.get("ask")
    entries = _load(state)
    many = len(entries) > 1
    # "2" is a line number in a list and an amount in answer to "how much?"; elsewhere it is the old short "no".
    if cv._no(text) and not short.isdigit() or cv._no(text) and not many and not ask:
        voice_one = state.get("voice") and not many and not state.get("resume")
        await _close(turn, state, C.t("voice_retype") if voice_one else
                     C.t("voice_retype_answer") if state.get("resume") else C.t("review_cancelled"))
        return True
    if not ask:
        n = _pick(state, text)
        if n:
            state["ask"] = {"i": n - 1, "what": "fix"}
            q = C.t("review_q_fix", n=n)
            await cv.set_pending(turn, KIND, state, q)
            await turn.say(q)
            return True
        if cv._yes(text):
            await _save(turn, state, entries)
            return True
        return False
    i, what = ask["i"], ask["what"]
    e = entries[i]
    part = e.sale or e.purchase
    skipped = state["skipped"].setdefault(str(i), [])
    if what == "each":
        n = norm_word(text)
        if EACH_WORDS.search(n) and not ALL_WORDS.search(n):
            part.items[0].unit_price, part.total_amount = part.total_amount, None
        elif not ALL_WORDS.search(n):
            return await _again(turn, state)
        part.each_or_total = False
        settle(e.as_result())
    elif what in ("unclear", "fix"):
        if short in REMOVE_WORDS:
            return await _replace(turn, state, entries, i, [], C.t("review_removed", n=i + 1) if many else None)
        new = await _reread(turn, text)
        if not new:
            await turn.say(C.t("review_not_understood"))
            return True
        return await _replace(turn, state, entries, i, new, None)
    elif short in SKIP_WORDS:
        skipped.append(what)
    elif what == "amount":
        got = price_answer(_prep(text).replace(" zzsep ", " "))
        if not got:
            return await _again(turn, state)
        part.total_amount = got[0]
        part.currency_raw = got[1] or part.currency_raw
        if got[2] and e.kind == "purchase":
            part.on_credit = True            # "1500 a kredi"
        for it in part.items:
            it.line_amount = None if it.unit_price is None else it.line_amount
    elif what == "who":
        name = _name_answer(turn, text)
        if not name:
            return await _again(turn, state)
        if e.kind == "purchase":
            part.supplier_raw = name
        else:
            part.customer_raw = name
    state["entries"] = [x.model_dump(mode="json") for x in entries]
    await _show(turn, state)
    return True


async def _again(turn, state: dict) -> bool:
    """Not an answer to the open question. Yes is not one either: say the question again. Anything else is left
    to be read as a new message."""
    cv = _conv()
    if cv._yes(turn.text) and state.get("q"):
        await turn.say(C.t("reask_generic", q=state["q"]))
        return True
    return False


async def _replace(turn, state: dict, entries: list[Entry], i: int, new: list[Entry], note: str | None) -> bool:
    entries[i:i + 1] = new
    kept = {}
    for k, v in state.get("skipped", {}).items():          # what was skipped stays with its entry
        k = int(k)
        if k != i:
            kept[str(k if k < i else k + len(new) - 1)] = v
    state["entries"] = [x.model_dump(mode="json") for x in entries]
    state["skipped"] = kept
    await _show(turn, state, whole=True, note=note)
    return True


async def _reread(turn, text: str) -> list[Entry]:
    """One part of a note, written again: read as a message of its own. The rules first; the model only when they
    are not sure and it may be asked."""
    cv = _conv()
    from dataclasses import replace
    quick = cv.RulesParser(turn.lex).parse(text)
    found = entries_of(quick)
    readable = bool(found) and not any(e.kind == "unclear" for e in found)
    parser = await cv._parser(turn)
    if not (readable and quick.confidence >= cv.HIGH) and not isinstance(parser, cv.RulesOnlyParser):
        ctx = replace(await cv._context(turn), pending_kind=None, pending_question=None)
        outcome = await parser.parse(text, ctx)
        await cv._log_runs(turn, outcome)
        r = outcome.result
        found = entries_of(r) if r is not None and r.confidence >= cv.LOW else []
        return [] if any(e.kind == "unclear" for e in found) else found
    if not readable or quick.confidence < cv.LOW:
        return []
    for e in found:                          # the rules match names without accents: put back what she wrote
        e.source_text = e.source_text or text
        if e.sale and e.sale.customer_raw:
            e.sale.customer_raw = notes._as_said([text], e.sale.customer_raw)
        if e.debt_payment:
            e.debt_payment.customer_raw = notes._as_said([text], e.debt_payment.customer_raw)
        if e.supplier:
            e.supplier.supplier_raw = notes._as_said([text], e.supplier.supplier_raw)
        if e.purchase and e.purchase.supplier_raw:
            e.purchase.supplier_raw = notes._as_said([text], e.purchase.supplier_raw)
    return found


# ---------------------------------------------------------------------------
# Saving


async def _save(turn, state: dict, entries: list[Entry]) -> None:
    """She typed yes: save every entry through the handler for its kind, and answer once."""
    cv = _conv()
    await cv.clear_pending(turn)             # the question a voice note interrupted is replaced, as by any new entry
    confidence = max(float(state.get("confidence") or 0), cv.HIGH)     # read back and confirmed: not "unsure" any more
    said_in = await _note_id(turn, state)
    yes_id, yes_text = turn.msg_id, turn.text
    batch = turn.batch = cv.Batch()
    try:
        turn.msg_id = said_in or yes_id      # the entries belong to the note that said them, not to the "wi"
        for e in entries:
            r = e.as_result(confidence, state.get("parser") or "unknown")
            turn.pending = None
            turn.text = e.source_text or (state.get("transcript") if len(entries) == 1 else "") or ""
            if e.kind in ("sale", "return", "debt"):
                await cv._sales(turn, r)
            elif e.kind == "purchase":
                await tools_flow.handle_purchase(turn, r)
            elif e.kind == "debt_payment":
                await cv._payment(turn, r)
            elif e.kind == "supplier":
                await tools_flow.handle_supplier(turn, r)
    finally:
        turn.batch, turn.pending, turn.msg_id, turn.text = None, None, yes_id, yes_text
    if batch.lines:
        await turn.say("\n".join(batch.lines))
    waiting = [q for q in batch.questions if q["kind"] not in ASKED_HERE and q["payload"].get("q")]
    waiting.sort(key=lambda q: q["kind"] not in SAVE_WAITS)
    turn.queue = waiting                     # conversation._ask_next asks the first one after this turn's replies


async def _note_id(turn, state: dict):
    """The message that said these entries, if it is still in the log (it is, unless she deleted her data)."""
    mid = state.get("msg_id")
    if not mid:
        return None
    return await fetchval(turn.conn, "select id from messages where id = %s and seller_id = %s", (mid, turn.seller["id"]))
