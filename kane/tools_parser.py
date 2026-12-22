"""Rules for the seller tools (stock purchases, supplier debts, sòl, market days, loan page).

Called by RulesParser before its own question, payment and sale rules, because "m achte ...",
"m peye Madan Jak ..." and "m dwe ..." would otherwise be read as a customer called "m".
Same contract as the rest of the rules parser: amounts are only numbers the seller wrote.

Every function takes:
  n: norm_word(text)   lowercase, no accents, number words kept as words
  d: _prep(text)       same, with number words turned into digits and commas removed
"""
from __future__ import annotations

import re

from .normalize import norm_word
from .schema import Item, MarketAct, ParseResult, Purchase, Question, Settings, SolAct, SupplierAct

CUR = r"(?: (goud|g|htg|dola(?: ameriken| ayisyen)?|\$|us|usd))?"
# A sign before the number and a word after it: '$ 400 ayisyen', '$ 50 us'. Group 1 = sign, 2 = number, 3 = word.
PRE_NUM = r"(\$ )?(\d+(?:\.\d+)?)(?: (goud|g|htg|htd|ht|dola(?: ameriken| ayisyen| meriken)?|\$|us|usd|ayisyen|ayitien|ameriken|meriken))?"
NUM = r"(\d+(?:\.\d+)?)"
ME = r"(?:m|mwen|mw|i|moi|j'ai|j ai|je|j)"
NAME = r"([a-z][a-z' ]{0,30}?)"
# Supplier names never start with these (they are the start of something else).
NOT_A_NAME = {"m", "mwen", "i", "nan", "sol", "pou", "yon", "1", "li", "l", "w", "ou", "la", "a", "ak", "tout", "all",
              "everything", "kob", "lajan", "money", "anyen", "nothing", "you", "your", "my", "the", "it", "him", "her"}

BOUGHT = r"(?:achte|achete|achtey|bought|buy|purchased|pran machandiz|fe pwovizyon)"
FROM = r"\b(?:nan men|lakay|kay|bo kote|bo|from|chez|nan)\s+([a-z][a-z' ]{0,30}?)\s*$"
# 'from him/her': the supplier is someone named just before ('m dwe Tipye 400' then 'm achte let nan men l').
FROM_PRONOUN = (r"\b(?:nan men ?(?:l|li|li a)|nan menl|nan menli|lakay (?:l|li)|kay (?:l|li)|bo kote (?:l|li)|bo (?:l|li)|"
                r"from (?:him|her|them)|chez (?:lui|elle)|avec (?:lui|elle)|aupres de (?:lui|elle))\s*$")
PRONOUN_SUPPLIER = "li"
# 'samdi pase', 'ye', 'last saturday': when the purchase happened.
DAY_PHRASE = (r"\b(?:(?:samdi|dimanch|lendi|madi|mekredi|jedi|vandredi|saturday|sunday|monday|tuesday|wednesday|thursday|friday)"
              r"(?: pase| ki sot pase| dènye| denye)?|last (?:saturday|sunday|monday|tuesday|wednesday|thursday|friday)|"
              r"avanye|avan ye|ye|aye|yesterday|hier)\b")
PAID_PART = r"\b(?:m|mwen|i)?\s*(?:bay|peye|paid|pay|avanse|avans)\s+" + NUM + CUR + r"\b"
ON_CREDIT = r"\b(a kredi|kredi|on credit|credit|pa peye|poko peye|not paid|ap peye l apre|m ap peye apre)\b"

FREQ_WORDS = [
    (r"\b(chak jou|tout jou|every day|daily|pa jou|chak jou ouvrab|chaque jour|par jour|tous les jours)\b", "day"),
    (r"\b(chak semen|chak semenn|every week|weekly|pa semen|chaque semaine|par semaine|chak (?:lendi|madi|mekredi|jedi|vandredi|samdi|dimanch))\b", "week"),
    (r"\b(chak mwa|every month|monthly|pa mwa|chak fen mwa|chaque mois|par mois|tous les mois)\b", "month"),
]
SOL = r"\b(sol|soll|sabotay)\b"


def _num(s: str | None) -> float | None:
    return float(s) if s is not None else None


def _clean_name(raw: str) -> str | None:
    words = [w for w in raw.split() if w not in ("a", "la", "an", "yo")]
    while words and words[-1] in ("a", "la", "an", "yo", "tou", "too", "ankò", "anko"):
        words.pop()
    if not words or words[0] in NOT_A_NAME or any(ch.isdigit() for ch in " ".join(words)):
        return None
    return " ".join(words)


# ---------------------------------------------------------------------------
# Settings: the loan page

def loan_settings(n: str) -> ParseResult | None:
    s = n.strip()
    if re.fullmatch(r"(anile|efase|retire|cancel|delete|undo) (denye|dènye|last|the last) (acha|purchase)( a| la| an)?|"
                    r"(anile|cancel) (acha|purchase) (a|la|sa a)", s):
        return ParseResult(type="settings", confidence=0.98, settings=Settings(action="void_purchase"))
    if re.fullmatch(r"(femen|fenmen|stop|anile|close|kanpe|retire) (fey|paj|dosye) (pre|bank|labank)|"
                    r"(close|stop|cancel) (the )?loan page|loan page off|fermer (la )?page (de )?(pret|banque)", s):
        return ParseResult(type="settings", confidence=0.99, settings=Settings(action="loan_page_off"))
    if re.fullmatch(r"(fey|paj|dosye|papye) (pre|pou bank|pou labank|bank|labank|kredi bank)( lan| la)?|"
                    r"(fe|ban m|bay|voye) (yon )?(fey|paj) (pre|pou bank|pou labank)|loan page|loan record|"
                    r"(page|record) for (the )?(bank|lender|loan)|page (de )?pret|page pour (la )?banque", s):
        return ParseResult(type="settings", confidence=0.97, settings=Settings(action="loan_page"))
    return None


# ---------------------------------------------------------------------------
# Market closed days

def market(n: str, d: str) -> ParseResult | None:
    if not re.search(r"\b(mache|market|maket|marche)\b", n):
        return None
    hint = _day_hint(n)
    if re.search(r"\b(mache a te fet|mache te fet|mache a te louvri|mache te louvri|mache a fet|"
                 r"market was open|there was a market|te gen mache|le marche etait ouvert|il y a eu marche)\b", n) and not re.search(r"\b(pa|pat|not|no|pas)\b", n):
        return ParseResult(type="market", confidence=0.95, market=MarketAct(action="open", day_hint=hint))
    closed = re.search(r"\b(pa t fet|pat fet|pa te fet|pa fet|femen|fenmen|ferme|closed|close|pa t gen mache|"
                       r"pat gen mache|pa te gen mache|pa gen mache|no market|pa t louvri|pat louvri|pa louvri|"
                       r"pa t ka vann|m pa t al nan mache|m pa t ale nan mache|didn't go to market|did not go to market|"
                       r"pas de marche|pas eu de marche)\b", n)
    # "pas de marché": the French "de" is not the Kreyòl "de" (two).
    if not closed or re.search(r"\d", re.sub(r"\b\d{1,2}[ /.-]\d{1,2}\b|\bpas 2 marche\b|\bpas eu 2 marche\b", "", d)):
        return None
    reason = None
    m = re.search(r"\b(?:paske|akoz|poutet|because|due to|kòz|parce que|a cause de)\b\s+(.+)$", n)
    if m:
        reason = m.group(1).strip()[:60] or None
    return ParseResult(type="market", confidence=0.95, market=MarketAct(action="closed", day_hint=hint, reason=reason))


WEEKDAY_WORDS = {"lendi": 0, "monday": 0, "madi": 1, "tuesday": 1, "mekredi": 2, "wednesday": 2, "jedi": 3,
                 "thursday": 3, "vandredi": 4, "friday": 4, "samdi": 5, "saturday": 5, "dimanch": 6, "sunday": 6}


def _day_hint(n: str) -> str | None:
    if m := re.search(r"\b(\d{1,2})[ /.-](\d{1,2})\b", n):
        return f"{m.group(1)}/{m.group(2)}"
    if re.search(r"\b(ye|aye|yesterday|hier)\b", n):
        return "ye"
    if re.search(r"\b(avanye|avan ye|day before yesterday)\b", n):
        return "avanye"
    if re.search(r"\b(demen|tomorrow)\b", n):
        return "demen"
    for w in WEEKDAY_WORDS:
        if re.search(rf"\b{w}\b", n):
            return w
    if re.search(r"\b(jodi a|jodi|today)\b", n):
        return "jodi a"
    return None


# ---------------------------------------------------------------------------
# Sòl

def sol(n: str, d: str) -> ParseResult | None:
    if not re.search(SOL, n):
        return None
    if re.search(r"\b(fini|fin|kite|soti nan|stop|end|ended|over|kanpe|termine|arrete)\b", n) and not re.search(r"\b(peye|touche|paid|paye)\b", n):
        return ParseResult(type="sol", confidence=0.93, sol=SolAct(action="stop"))
    amount, cur = _sol_amount(d)
    if re.search(r"\b(touche|resevwa|pran sol|got my|received|recevoir|toucher|men pa m soti|tou pa m rive|sol la tonbe sou mwen)\b", n):
        return ParseResult(type="sol", confidence=0.93, sol=SolAct(action="receive", amount=amount, currency_raw=cur))
    freq = next((f for pat, f in FREQ_WORDS if re.search(pat, n)), None)
    hands = re.search(r"\b(\d{1,3}) (?:moun|men|manm|people|members|hands|patisipan|personnes|membres)\b", d)
    turn = re.search(r"\b(?:nimewo|numero|number|no|#|men pa m se|tou pa m se|my turn is|mon tour est|mon tour|m se|i am|i'm|mwen se|pozisyon)\s*(\d{1,3})\b", d)
    if freq or hands or turn or re.search(r"\b(antre nan|nan yon|komanse|kòmanse|join|joined|started|m gen yon|mwen gen yon|dans un)\b", n):
        start = _day_hint(n) if re.search(r"\b(komanse|start|depi|since|soti)\b", n) else None
        return ParseResult(type="sol", confidence=0.92, sol=SolAct(
            action="setup", amount=amount, currency_raw=cur, frequency=freq,
            hands=int(hands.group(1)) if hands else None, my_turn=int(turn.group(1)) if turn else None,
            start_hint=start))
    if re.search(r"\b(peye|bay|mete|paid|pay|depoze|kotize|cotise|paye|payer)\b", n):
        return ParseResult(type="sol", confidence=0.93, sol=SolAct(action="pay", amount=amount, currency_raw=cur))
    return ParseResult(type="sol", confidence=0.9, sol=SolAct(action="status"))


def _sol_amount(d: str) -> tuple[float | None, str | None]:
    """The share: the first number that is not a date, a count of people or a turn number."""
    no_dates = re.sub(r"\b\d{1,2}[/.-]\d{1,2}\b", " ", d)
    for m in re.finditer(NUM + CUR + r"\b", no_dates):
        before = no_dates[:m.start()].split()[-3:]
        after = no_dates[m.end():].split()[:1]
        if after and after[0] in ("sol", "soll", "moun", "men", "manm", "people", "members", "hands", "patisipan", "personnes", "membres",
                                 "jou", "semen", "mwa"):
            continue
        if before and (before[-1] in ("nimewo", "numero", "number", "no", "#", "se", "is", "pozisyon")):
            continue
        return _num(m.group(1)), m.group(2)
    return None, None


# ---------------------------------------------------------------------------
# Purchases and supplier debts

KREYOL_VERBS = {"achte", "achete", "peye", "bay", "dwe", "remet", "fin", "fini", "pa", "regle", "te", "fek", "fenk", "sot",
                "voye"}


def _he_not_me(d: str) -> bool:
    """In Kreyòl 'i' is short for 'li' (he/she). 'i achte' is someone else buying; 'i bought' is the seller."""
    w = d.split()
    return len(w) > 1 and w[0] == "i" and w[1] in KREYOL_VERBS

def _cur_words(sign: str | None, word: str | None) -> str | None:
    """'$' + 'ayisyen' -> '$ ayisyen' (Haitian dollars); '$' alone -> '$'; neither -> None."""
    parts = [x.strip() for x in (sign, word) if x and x.strip()]
    return " ".join(parts) or None


def says_from_them(text: str) -> bool:
    """'m achte 1 kès lèt nan men l', '... nan menl.': bought from him/her, named only by the pronoun."""
    from .rules_parser import _prep
    d = " ".join(w for w in _prep(text).split() if w != "zzsep")
    return bool(re.search(FROM_PRONOUN, d.strip(" .!?")))


def is_pronoun_supplier(raw: str | None) -> bool:
    """'li', 'l', 'him', 'menl': the purchase names its supplier only as 'him/her'."""
    return bool(raw) and raw.strip().lower() in {"li", "l", "menl", "men l", "men li", "him", "her", "them", "lui", "elle"}


# Words around a price answer: 'm peye 1500', 'li koute 1500', 'se 1500 an tout'.
_PRICE_FILLER = (r"\b(?:m|mwen|mw|i|li|l|j ai|je|j|it|sa|se|pou|for|total|an tout|in total|en tout|tout|te|t|"
                 r"peye|paid|pay|paye|payer|koute|cost|costs|coute|kob|lajan|pri a|pri|price|prix|was|c etait)\b")
_CREDIT_ONLY = ON_CREDIT[:-3] + r"|m dwe l|m dwe li|mwen dwe l|mwen dwe li|i owe (?:him|her)|je (?:lui )?dois)\b"


def price_answer(d: str) -> tuple[float, str | None, bool] | None:
    """(amount, currency words, on credit) from an answer to 'How much did you pay?'.

    '1500', '1,500', '1 500', 'mil senksan', 'm peye 1500', '$ 300 ayisyen', '1500 a kredi'. d is _prep(text) without zzsep.
    """
    s = re.sub(DAY_PHRASE, " ", d)
    credit = bool(re.search(_CREDIT_ONLY, s))
    s = re.sub(_CREDIT_ONLY, " ", s)
    s = " ".join(re.sub(_PRICE_FILLER, " ", s).split())
    s = re.sub(r"^(\$ )?(\d{1,3}) (\d{3})\b", r"\1\2\3", s)       # '1 500' -> '1500'
    m = re.fullmatch(PRE_NUM, s)
    if not m or float(m.group(2)) <= 0:
        return None
    return float(m.group(2)), _cur_words(m.group(1), m.group(3)), credit


def day_answer(text: str) -> str | None:
    """'samdi pase', 'se samdi', 'it was last saturday': the day a purchase happened, when that is all the message says."""
    n = " ".join(re.sub(r"[^\w$ ]+", " ", norm_word(text)).split())
    lead = r"(?:(?:se|sa te pase|sa pase|sa te|li te|m te achte l|m achte l|it was|it happened|i bought it|c etait|le) )?"
    # 'samdi pase an sa pase' (that was last Saturday), 'last saturday that's when', 'samdi m te achte l'
    tail = (r"(?: a| la| an)?(?: (?:sa (?:te )?pase|sa te ye|li te pase|m te achte l|m achte l|that happened|it happened|"
            r"that s when|thats when|c etait ce jour la))?")
    m = re.fullmatch(lead + r"(" + DAY_PHRASE + r")" + tail, n)
    return m.group(1) if m else None


def purchase(n: str, d: str, sale_parser) -> ParseResult | None:
    """'m achte 1 sak diri 3500', 'achte 2 galon lwil 1200 nan men Jo', 'bought 1 sack rice 3500 on credit'."""
    if _he_not_me(d):
        return None
    m = re.match(r"^(?:(?:" + ME + r") (?:te |t |te fek |t fek |fek |fenk |sot |te sot )?)?" + BOUGHT + r"\b\s*(.*)$", d) or \
        re.match(r"^(?:acha|stock|restock|pwovizyon)\s*:?\s+(.*)$", d)
    if not m:
        return None
    body = m.group(1)
    time_hint = None
    dm = re.search(DAY_PHRASE, body)
    if dm:
        time_hint = dm.group(0)
        body = " ".join((body[:dm.start()] + " " + body[dm.end():]).split())
    on_credit = False
    if re.search(ON_CREDIT, body):
        on_credit = True
        body = " ".join(re.sub(ON_CREDIT, " ", body).split())
    supplier = None
    pm0 = re.search(FROM_PRONOUN, body)
    if pm0:
        supplier = PRONOUN_SUPPLIER
        body = body[:pm0.start()].strip()
    sm = re.search(FROM, body) if supplier is None else None
    if sm and _clean_name(sm.group(1)):
        supplier = _clean_name(sm.group(1))
        body = body[:sm.start()]
    paid_now = None
    pm = re.search(PAID_PART, body)
    if pm and re.search(r"\b\d", body[:pm.start()]):
        paid_now = _num(pm.group(1))
        body = body[:pm.start()] + body[pm.end():]
    if supplier is None:
        sm = re.search(FROM, body.strip())
        if sm and _clean_name(sm.group(1)):
            supplier = _clean_name(sm.group(1))
            body = body.strip()[:sm.start()]
    parsed = sale_parser(body)
    if parsed is None or not parsed.sales:
        if re.search(r"\d", body):
            return None
        return ParseResult(type="purchase", confidence=0.6,
                           purchase=Purchase(supplier_raw=supplier, on_credit=on_credit, time_hint=time_hint),
                           clarification_needed=None)
    sales = parsed.sales
    items: list[Item] = [it for s in sales for it in s.items]
    totals = [s.total_amount for s in sales if s.total_amount]
    line_sum = sum(it.line_amount for it in items if it.line_amount) if items and all(it.line_amount for it in items) else None
    total = sum(totals) if totals else line_sum
    if paid_now is not None and total is not None and paid_now < total:
        on_credit = True
    if paid_now is not None and total is not None and paid_now >= total:
        paid_now = None
    conf = min(parsed.confidence, 0.95)
    return ParseResult(type="purchase", confidence=conf, purchase=Purchase(
        items=items, total_amount=total, currency_raw=next((s.currency_raw for s in sales if s.currency_raw), None),
        supplier_raw=supplier, on_credit=on_credit, paid_now=paid_now if on_credit else None,
        time_hint=time_hint or next((s.time_hint for s in sales if s.time_hint), None)))


def supplier(n: str, d: str) -> ParseResult | None:
    """Money the seller owes a supplier, and payments she makes to one."""
    if _he_not_me(d):
        return None
    # 'm fin peye Madan Jak', 'm peye Madan Jak tout', 'm pa dwe Madan Jak anyen anko'
    m = re.match(r"^" + ME + r" (?:fin peye|fini peye|peye tout|regle|paid off|paid all|cleared) " + NAME + r"(?: tout| net| all)?$", d) or \
        re.match(r"^" + ME + r" (?:peye|paid) " + NAME + r" (?:tout|net|all|everything)$", d) or \
        re.match(r"^" + ME + r" pa dwe " + NAME + r" (?:anyen|nothing)(?: anko)?$", d) or \
        re.match(r"^i (?:don't|do not|dont) owe " + NAME + r" (?:anything|nothing)(?: anymore)?$", d)
    if m and _clean_name(m.group(1)):
        return ParseResult(type="supplier", confidence=0.93,
                           supplier=SupplierAct(action="clear", supplier_raw=_clean_name(m.group(1))))
    # 'm dwe Madan Jak 3000', 'i owe Jo 500'
    m = re.match(r"^" + ME + r" (?:dwe|owe|doit|dois|dois a|dwe ankò) " + NAME + r" " + PRE_NUM + r"(?: (?:pou|for) .*)?$", d)
    if m and _clean_name(m.group(1)):
        return ParseResult(type="supplier", confidence=0.93, supplier=SupplierAct(
            action="debt", supplier_raw=_clean_name(m.group(1)), amount=_num(m.group(3)),
            currency_raw=_cur_words(m.group(2), m.group(4))))
    # 'm peye Madan Jak 2000', 'm bay Madan Jak 2000 sou 5000', 'i paid Jo 500'
    m = re.match(r"^" + ME + r" (?:peye|bay|remet|paid|pay|gave|give|voye bay) " + NAME + r" " + NUM + CUR +
                 r"(?: (?:sou|of|on|from) " + NUM + CUR + r")?$", d)
    if m and _clean_name(m.group(1)):
        return ParseResult(type="supplier", confidence=0.92, supplier=SupplierAct(
            action="payment", supplier_raw=_clean_name(m.group(1)), amount=_num(m.group(2)),
            currency_raw=m.group(3) or m.group(5), of_total=_num(m.group(4))))
    return None


# ---------------------------------------------------------------------------
# Questions

def question(n: str, d: str) -> ParseResult | None:
    s = n.strip(" ?")
    q = None
    if re.search(r"\b(benefis|benefit|pwofi|profit|profits|benefice|marge|margin)\b", s) or \
            re.search(r"\b(konbyen|how much)\b.*\b(m genyen|mwen genyen|m fe sou|did i earn|i earned)\b", s):
        from .rules_parser import _range
        q = Question(intent="profit", range=_range(s, "this_week"))
    elif re.fullmatch(r"(ki moun|kimoun|kiyes|kiles|who|kilès) (m|mwen|i) (dwe|owe|doit)( yo| kob| lajan)?|"
                      r"(sa|kob|lajan) (m|mwen) dwe( yo)?|det (m|mwen|pa m) yo|(m|mwen) dwe ki moun|"
                      r"who do i owe( money)?|my debts|a qui (je|j') ?dois( de l'argent)?|mes dettes|konbyen (m|mwen) dwe( an tout| total| moun)?|how much do i owe( in total)?", s):
        q = Question(intent="who_i_owe")
    elif m := re.fullmatch(r"(?:konbyen|combien|how much) (?:m|mwen|do i|je) (?:dwe|owe|doit|dois)(?: a)? ([a-z][a-z' ]{0,30})", s):
        q = Question(intent="supplier_balance", customer_raw=m.group(1).strip())
    elif m := re.search(r"\b(?:konbyen|ki pri|how much|what)\b (?:m|mwen|did i|i) (?:te )?(?:achte|buy|bought|peye pou|pay for|paid for) "
                        r"(?:(?:yon|1|the|a|for|pou) )?(?:(?:sak|galon|mamit|pake|bag|sack|gallon) )?(?:(?:of|de) )?([a-z][a-z ]{1,30})$", s):
        prod = m.group(1).strip()
        if prod not in ("li", "yo", "l", "it", "them"):
            q = Question(intent="cost_lookup", product_raw=prod)
    if q is None:
        return None
    return ParseResult(type="question", confidence=0.92, question=q)


def detect(n: str, d: str, sale_parser) -> ParseResult | None:
    """Seller-tool messages, in an order that keeps them apart from sales and customer credit."""
    return (loan_settings(n)
            or market(n, d)
            or sol(n, d)
            or question(n, d)
            or purchase(n, d, sale_parser)
            or supplier(n, d))
