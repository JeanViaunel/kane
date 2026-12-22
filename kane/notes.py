"""A note that reports several things at once, read without a model (the rules path).

The rules parser reads one message as one thing. A long note, typed or spoken, is often several:

    "M achte 3 mamit diri, chak mamit 150 goud. Tiandré achte yon kilo vyann a kredi, pou 200 goud.
     Mwen achte 5 sak son pou 10 mil goud nan men Joseph, mwen peye l kach."

This module cuts such a note where a new thing starts and reads each part on its own. A part starts at a "head":

    m achte ...            a purchase
    <name> achte / pran    a customer takes something (a sale, on credit or not)
    m vann ...             a sale
    <name> peye ...        a customer pays
    m dwe / m peye <name>  the seller owes or pays a supplier

Everything said until the next head belongs to that part: its price ("m achte l pou 150 goud", "chak mamit 150"),
who it was bought from ("nan men Joseph"), whether it is on credit or paid ("a kredi", "m peye l kach"), and when
the customer will pay ("l ap peye jedi").

Only a note with two heads or more comes here; every other message stays with the rules it always had. The model
parsers do the same job from the prompt (parser.py, rules 25 to 27). Same contract as the rest of the rules parser:
an amount is only ever a number the seller said. A part that cannot be read becomes an "unclear" entry, which the
conversation asks about by quoting that part, never the whole note.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import tools_parser as T
from .normalize import norm_word
from .schema import Entry, Item, ParseResult, Purchase, Sale

# Said before a thing starts: they connect, they are not part of it.
LEAD = {"ya", "yeah", "bon", "ebyen", "eben", "e", "epi", "et", "and", "donk", "alo", "alos", "answit", "then", "puis",
        "ok", "oke", "wi"}
TENSE = r"(?:te fek |te sot |te |t |fek |fenk |sot )?"
ME = r"(?:m|mwen|mw)"
# "m achte l pou 150": "l" is what she already named, so this continues the part before it.
P_HEAD = re.compile(rf"^{ME} {TENSE}(?:achte|achete|achtey|bought)\b(?! (?:l|li|yo)\b)|^i bought\b(?! (?:it|them)\b)")
V_HEAD = re.compile(rf"^{ME} {TENSE}(?:vann|vand|sold)\b(?! (?:l|li|yo)\b)|^i sold\b(?! (?:it|them)\b)")
S_HEAD = re.compile(rf"^([a-z][a-z' ]{{0,30}}?) {TENSE}(?:achte|achete|pran|prann|bought|took)\b")
Y_HEAD = re.compile(r"^([a-z][a-z' ]{0,30}?) (?:peye|paid|paye|bay|remet)(?: m| mwen| me)? (?:\d|tout\b|all\b)")
NOT_A_PERSON = T.NOT_A_NAME | {"nou", "yo", "i", "we", "they", "he", "she", "moun", "kliyan", "yon moun", "ya"}
# Words no name is made of: "diri ke m achte a" is "the rice that I bought", not someone called "Diri ke m".
NOT_IN_A_NAME = {"ke", "ki", "m", "mwen", "mw", "se", "te", "nan", "pou", "ak", "e", "sa", "li", "l", "w", "ou", "pa",
                 "di", "ap", "that", "which", "is", "the", "of", "que", "qui"}

FROM = re.compile(r"\b(?:nan men|lakay|kay|bo kote|from|chez)\s+(.+)$")
# "nan men m" (from me) says who sold, in a sale. Speech-to-text also writes it "nan menm".
FROM_ME = re.compile(r"\bnan men ?(?:m|mwen)\b|\bnan menm\b|\bfrom me\b")
CREDIT = re.compile(T.ON_CREDIT + r"|\bdwe (?:m|mwen|l|li)\b|\bowes? (?:me|him|her)\b")
CASH = re.compile(r"\b(?:kach|cash|kontan|lajan kontan|comptant)\b")
EACH = r"(?:chak|each|chaque|chakenn)"
EACH_PRICE = re.compile(rf"\b{EACH}\b[a-z' ]*?" + T.PRE_NUM + rf"|" + T.PRE_NUM + rf" {EACH}\b")
_DAY = (r"(?:lendi|madi|mekredi|jedi|vandredi|samdi|dimanch|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
        r"lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)")
# A day to come: "jedi", "jedi k ap vini an", "demen", "semèn pwochèn", "fen mwa a".
DUE_DAY = (rf"(?:{_DAY}(?: k ap vini(?: an)?| pwochen| prochain| next)?|next {_DAY}|apre demen|demen|tomorrow|demain|"
           r"semen pwochen|semen k ap vini(?: an)?|next week|fen mwa(?: a| sa a)?|end of (?:the )?month|fin du mois)")
WILL_PAY = re.compile(rf"\b(?:ap|pral|va|will|gonna)\s+(?:peye|pay|payer)\b.*?\b({DUE_DAY})\b|\bpeye\b.*?\b({DUE_DAY})\b")
_SAID_VERBS = re.compile(r"\b(?:achte|achete|achtey|vann|vand|pran|prann|bought|sold|took|peye|paid|paye|koute|cost|costs)\b")
_BARE_NAME = re.compile(r"^[A-ZÀ-ÝŒ][\w'’-]+(?: [A-ZÀ-ÝŒ][\w'’-]+){0,2}$")


def _d(text: str) -> str:
    from .rules_parser import _prep
    return " ".join(w for w in _prep(text).split() if w != "zzsep")


def _strip_lead(clause: str) -> str:
    words = clause.split()
    while len(words) > 1 and norm_word(words[0]) in LEAD:
        words.pop(0)
    return " ".join(words)


def _person(name: str | None, known: dict) -> str | None:
    name = T._clean_name(name or "")
    words = name.split() if name else []
    if not words or len(words) > 3 or name in NOT_A_PERSON or words[0] in NOT_A_PERSON or words[0] in known \
            or any(w in NOT_IN_A_NAME for w in words):
        return None
    return name


def head(clause: str, known: dict) -> tuple[str, str | None] | None:
    """(kind, name) when this clause starts a new thing: P purchase, S a customer takes, V a sale, Y a customer
    pays, D a supplier debt or payment. None when it carries on with the thing before it."""
    n, d = norm_word(clause), _d(clause)
    if T._he_not_me(d):
        return None
    if P_HEAD.search(d):
        return "P", None
    if V_HEAD.search(d):
        return "V", None
    if T.supplier(n, d):
        return "D", None
    m = Y_HEAD.search(d)
    if m and _person(m.group(1), known):
        return "Y", _person(m.group(1), known)
    m = S_HEAD.search(d)
    if m and _person(m.group(1), known):
        return "S", _person(m.group(1), known)
    return None


def clauses(text: str, known: dict) -> list[str]:
    """The note cut at sentence ends and commas, and at "e" / "epi" when a new thing starts right after it."""
    out: list[str] = []
    for part in re.split(r"[.!?;\n]+|,(?!\d{3}\b)", text):
        part = part.strip()
        if not part:
            continue
        pieces = re.split(r"\s+(?:epi|e|et|and|apre sa|answit|after that|then)\s+(?=\S)", part)
        current = pieces[0]
        for piece in pieces[1:]:
            if head(_strip_lead(piece), known):
                out.append(current)
                current = piece
            else:
                current += " e " + piece
        out.append(current)
    return [c for c in (_strip_lead(c) for c in out) if c]


@dataclass
class _Part:
    """What was heard about one thing, slot by slot, before it becomes an entry."""
    items: list[Item] = field(default_factory=list)
    totals: list[float] = field(default_factory=list)       # amounts said for the whole of it
    each: float | None = None                               # the price said for one unit
    currency: str | None = None
    who: str | None = None                                  # supplier of a purchase
    credit: bool = False
    cash: bool = False
    due: str | None = None
    when: str | None = None
    unread: bool = False                                    # numbers were said that fit nowhere


def _as_said(group: list[str], name: str | None) -> str | None:
    """The name as she said it ("Bòs Pyè"), for the words the rules matched without accents or capitals ("bos pye")."""
    want = (name or "").split()
    if not want or T.is_pronoun_supplier(name):
        return name
    words = [w.strip(",.;:!?\"") for clause in group for w in clause.split()]
    for i in range(len(words) - len(want) + 1):
        if [norm_word(w) for w in words[i:i + len(want)]] == want:
            return " ".join(words[i:i + len(want)])
    return name


def _take_slots(d: str, part: _Part, purchase: bool) -> str:
    """Take out of a clause what says how, from whom and when; return what is left (the goods and the price)."""
    if m := WILL_PAY.search(d):
        part.due = m.group(1) or m.group(2)
        d = d[:m.start()]
    if FROM_ME.search(d):
        d = FROM_ME.sub(" ", d)
    elif purchase and (m := FROM.search(d)):
        raw = m.group(1).strip()
        part.who = T.PRONOUN_SUPPLIER if T.is_pronoun_supplier(raw) else (T._clean_name(raw) or part.who)
        d = d[:m.start()]
    if CASH.search(d):
        part.cash = True
        d = CASH.sub(" ", d)
    if CREDIT.search(d):
        part.credit = True
        d = CREDIT.sub(" ", d)
    if purchase and (m := re.search(T.DAY_PHRASE, d)):
        part.when = m.group(0)
        d = d[:m.start()] + " " + d[m.end():]
    return " ".join(d.split())


def _take_goods(d: str, part: _Part, rules, first: bool) -> None:
    """Goods and amounts from what is left of a clause. After the first clause, goods are only read from a clause
    that starts with a quantity ("2 galon lwil 1200"): "se yon diri peyi" describes, it adds nothing to count."""
    if not re.search(r"\d", d):
        return
    d = re.sub(r"(?:\$ )?(\d+(?:\.\d+)?) (?:ht|htd)\b", r"\1 dola ayisyen", d)      # "$100k ht": Haitian dollars, said outright
    if m := EACH_PRICE.search(d):
        value = float(m.group(2) or m.group(5))
        part.currency = part.currency or T._cur_words(m.group(1) or m.group(4), m.group(3) or m.group(6))
        if part.each is None:
            part.each = value
        elif part.each != value:
            part.unread = True
        d = " ".join((d[:m.start()] + " " + d[m.end():]).split())
        if not re.search(r"\d", d):
            return
    price = T.price_answer(" ".join(_SAID_VERBS.sub(" ", d).split()))       # "m achte l pou 150 goud", "e pou 200 goud"
    if price:
        part.totals.append(price[0])
        part.currency = part.currency or price[1]
        part.credit = part.credit or price[2]
        return
    if not first and not re.match(r"\d", d):
        part.unread = part.unread or bool(re.search(r"\d", re.sub(r"\b1\b", " ", d)))     # "yon" alone is "a", not a number
        return
    sale = rules._sale(d)
    if sale is None:
        part.unread = True
        return
    for s in sale.sales:
        part.items += s.items
        part.currency = part.currency or s.currency_raw
        for it in s.items:
            it.bundle_size = None                           # "5 sak pou 10000" is a price here, not "5 for 10000" each time
        if s.total_amount is None:
            continue
        if len(s.items) == 1 and s.items[0].line_amount is None:
            s.items[0].line_amount = s.total_amount         # "2 sak diri 7000": the amount of this line
        else:
            part.totals.append(s.total_amount)
    if sale.confidence < 0.6:
        part.unread = True


def _amounts(part: _Part) -> tuple[float | None, bool, bool]:
    """(total, each_or_total, readable) from everything that was said about the price."""
    totals = list(dict.fromkeys(part.totals))
    one = part.items[0] if len(part.items) == 1 else None
    if one and one.line_amount is not None and one.unit_price is None:
        totals = list(dict.fromkeys([one.line_amount, *totals]))    # one line: its amount is the total
        one.line_amount = None
    priced = [it for it in part.items if it.line_amount is not None]
    if part.each is not None:
        if one is None:
            return None, False, False                       # "each" of which one? not readable without a model
        if one.quantity <= 1:
            totals = list(dict.fromkeys([*totals, part.each]))
        elif not totals:
            one.unit_price = part.each
            return None, False, True
        elif totals == [round(one.quantity * part.each, 2)]:
            one.unit_price = part.each
            return totals[0], False, True
        elif totals == [part.each]:
            return part.each, True, True                    # "for 150" and "150 each": which one? asked, not guessed
        else:
            return None, False, False
    if priced and totals:
        # Lines with their own amounts and a total: they must be the same money said twice.
        if len(priced) == len(part.items) and totals == [round(sum(it.line_amount for it in priced), 2)]:
            return totals[0], False, True
        return None, False, False
    if len(totals) > 1:
        return None, False, False
    return (totals[0] if totals else None), False, True


def _entry(kind: str, name: str | None, group: list[str], rules) -> Entry | list[Entry]:
    source = ", ".join(group)
    if kind in ("V", "Y", "D"):
        # One clause the rules already read whole; what follows it can only add how it was paid.
        r = rules.parse_one(group[0])
        from .schema import entries_of
        found = entries_of(r)
        rest = " ".join(_d(c) for c in group[1:])
        if len(found) != 1 or re.search(r"\d", rest):
            # "M vann 3 mamit diri, 150 goud chak": what follows carries the price, so the sale is read whole.
            whole = entries_of(rules.parse_one(source)) if kind == "V" and len(group) > 1 else []
            if not whole or any(w.kind not in ("sale", "debt", "return") for w in whole):
                return Entry(kind="unclear", source_text=source)
            if len(whole) > 1:                              # "M vann 2 diri 60, 3 lwil 120": two sales, said in one breath
                for w in whole:
                    w.source_text = source
                return whole
            found, rest = whole, ""
        e = found[0]
        e.source_text = source
        if e.sale and CREDIT.search(rest) and not CASH.search(rest):
            e.sale.on_credit, e.kind = True, "debt"
        if e.sale and e.sale.customer_raw:
            e.sale.customer_raw = _as_said(group, e.sale.customer_raw)
        if e.debt_payment:
            e.debt_payment.customer_raw = _as_said(group, e.debt_payment.customer_raw)
        if e.supplier:
            e.supplier.supplier_raw = _as_said(group, e.supplier.supplier_raw)
        return e
    part = _Part()
    purchase = kind == "P"
    first = _d(group[0])
    first = (P_HEAD if purchase else S_HEAD).sub(" ", first, count=1).strip()
    for i, clause in enumerate([first, *group[1:]]):
        if i and _BARE_NAME.match(group[i]) and purchase and part.who and norm_word(group[i]) not in rules.known:
            part.who = group[i]                             # "nan men vwazen an, Joseph": the name itself
            continue
        d = clause if i == 0 else _d(clause)
        _take_goods(_take_slots(d, part, purchase), part, rules, first=i == 0)
    total, ask, readable = _amounts(part)
    if not readable or part.unread or not (part.items or total is not None):
        return Entry(kind="unclear", source_text=source)
    on_credit = (part.credit or part.due is not None and not purchase) and not part.cash
    if purchase:
        return Entry(kind="purchase", source_text=source, purchase=Purchase(
            items=part.items, total_amount=total, currency_raw=part.currency, supplier_raw=_as_said(group, part.who),
            on_credit=on_credit, time_hint=part.when, each_or_total=ask))
    return Entry(kind="debt" if on_credit else "sale", source_text=source, sale=Sale(
        items=part.items, total_amount=total, currency_raw=part.currency, on_credit=on_credit,
        customer_raw=_as_said(group, name) if on_credit and name else None,
        due_hint=part.due if on_credit else None, each_or_total=ask))


def split(text: str, rules) -> ParseResult | None:
    """The note as several entries, or None when it does not start two things or more."""
    cl = clauses(text, rules.known)
    heads = [head(c, rules.known) for c in cl]
    first = next((i for i, h in enumerate(heads) if h), len(cl))
    # A plain sale said before the first head ("2 diri 60, epi m achte ...") starts a thing too.
    plain = [i for i in range(first) if re.match(r"\d", _d(cl[i]))]
    if sum(1 for h in heads if h) + bool(plain) < 2 or first == len(cl):
        return None
    groups: list[tuple[str, str | None, list[str]]] = []
    for i, (clause, h) in enumerate(zip(cl, heads)):
        if h:
            groups.append((h[0], h[1], [clause]))
        elif i in plain:
            groups.append(("V", None, [clause]))
        elif groups and i > first:
            groups[-1][2].append(clause)
    entries: list[Entry] = []
    for kind, name, group in groups:
        found = _entry(kind, name, group, rules)
        entries.extend(found if isinstance(found, list) else [found])
    return ParseResult(type="multi", confidence=0.9, entries=entries)
