"""Deterministic parser for Kreyòl sales messages.

Claude Haiku is the main parser (§9, §15.1). This one is used:
  * when the LLM is unavailable or fails (§19 "LLM provider down"),
  * in local development and tests without an API key (PARSER_MODE=rules),
  * as a baseline in the eval script, so model accuracy can be compared with something simple.

It returns the same ParseResult as the LLM parser and never invents a price: amounts are only
the numbers the seller wrote.
"""
from __future__ import annotations

import re

from . import tools_parser
from .normalize import (FUSED_CURRENCY, expand_thousands, HALF, SPELLING, UNIT_WORDS, currency_of, norm_word, words_to_digits)
from .schema import (Correction, DebtPayment, Item, ParseResult, PriceStatement, PromptAnswer, Question, Sale,
                     Settings, settle)

YES = {"wi", "ui", "yes", "oui", "yep", "wep", "we", "dako", "ok", "okay", "oke", "sa k bon", "se sa", "1", "y", "korek", "correct", "right", "wi se sa"}
NO = {"non", "no", "pa", "nope", "n", "2", "se pa sa", "pa sa", "non se pa sa"}
SKIP = {"pase", "passer", "skip", "sote", "kite", "kite sa", "pa konnen", "m pa konnen", "pass"}

CURRENCY_TOKENS = {"goud", "g", "htg", "gd", "gde", "gdes", "dola", "$", "us", "usd", "us$", "dollar", "dollars"}
FILLER = {"a", "la", "nan", "an", "yo", "m", "mwen", "mw", "vann", "vand", "sold", "sell", "vendu", "j", "te", "jodi",
          "the", "i", "of", "kob", "lajan", "for", "chak", "each", "pyes", "pou", "ki", "sa", "ou", "w", "li", "l",
          "bay", "kliyan", "moun", "yon", "pran", "took", "take", "swa", "sou"}
SEPARATORS = {"ak", "and", "et", "e", "plus", "+", "epi"}
EACH = {"chak", "each", "chaque", "chakenn"}                  # "150 chak": the price of one, not of all
EACH_TAIL = {"grenn", "pyes", "youn", "a", "la", "an", "yo"}  # "chak grenn mamit la": still just "each"
TIME_HINTS = [
    (r"\b(maten an|maten a|this morning|ce matin|dimaten)\b", "maten an"),
    (r"\b(aye|ye|yesterday|hier)\b", "ye"),
    (r"\b(aswe a|aswe an|this evening|ce soir)\b", "aswe a"),
    (r"\b(apremidi a|this afternoon)\b", "apremidi a"),
]

RANGE_WORDS = [
    (r"\b(jodi a|jodi an|jodia|today|aujourd'hui|aujourdhui|jodi)\b", "today"),
    (r"\b(ye|aye|yesterday|hier)\b", "yesterday"),
    (r"\b(semen pase|semen ki sot pase|last week|semaine derniere)\b", "last_week"),
    (r"\b(semen sa a|semen sa|semen nan|this week|cette semaine|semen an)\b", "this_week"),
    (r"\b(mwa pase|last month|mois dernier)\b", "last_month"),
    (r"\b(mwa sa a|mwa sa|this month|ce mois|mwa a)\b", "this_month"),
    (r"\b(7 denye jou|7 jou|last 7 days|7 days)\b", "last_7_days"),
    (r"\b(depi m komanse|tout tan|all time|since i started)\b", "all_time"),
]


def _prep(text: str) -> str:
    """Normalize, fix spellings, split '100g' / '100goud' / '50$', convert number words."""
    s = text.lower()
    while re.search(r"\d,\d{3}\b", s):
        s = re.sub(r"(\d),(\d{3})\b", r"\1\2", s)  # 1,200 -> 1200 (before commas become separators)
    s = expand_thousands(s)                       # '$100k' -> '$100000', '2.5k' -> '2500'
    s = re.sub(r"[,;\n]+", " zzsep ", s)
    s = re.sub(r"(\d)\s*\$", r"\1 $", s)
    s = re.sub(r"\$\s*(\d)", r"$ \1", s)
    s = norm_word(s)
    s = re.sub(r"(\d)(" + FUSED_CURRENCY + r")\b", r"\1 \2", s)   # '800ayisyen', '500goud' -> '800 ayisyen'

    s = re.sub(r"(\d+),(\d{3})\b", r"\1\2", s)  # 1,200 -> 1200
    words = s.split()
    words = [SPELLING.get(w, w) for w in words]
    s = " ".join(words)
    for k, v in SPELLING.items():
        if " " in k:
            s = s.replace(k, v)
    return words_to_digits(s)


def _range(text: str, default: str = "today") -> str:
    for pat, r in RANGE_WORDS:
        if re.search(pat, text):
            return r
    return default


def _all_ranges(text: str) -> list[str]:
    found = []
    for pat, r in RANGE_WORDS:
        m = re.search(pat, text)
        if m:
            found.append((m.start(), r))
    return [r for _, r in sorted(found)]


def _is_num(tok: str) -> bool:
    return bool(re.fullmatch(r"\d+(\.\d+)?", tok))


LANGUAGES = {"kreyol": "ht", "creole": "ht", "franse": "fr", "francais": "fr", "french": "fr",
             "angle": "en", "anglais": "en", "english": "en"}


def language_request(text: str) -> str | None:
    """'ht', 'fr' or 'en' when the message is just that choice ("Français"), 'ask' for any other message about
    languages. Writing in another language is never a request: the seller's own language stays."""
    n = re.sub(r"[^\w ]+", " ", norm_word(text)).split()
    if not n or len(n) > 8 or any(w.isdigit() for w in n):
        return None
    named = {LANGUAGES[w] for w in n if w in LANGUAGES}
    about = bool(re.search(r"\b(lang|langue|langues|language|languages|pale|parle|parles|parlez|parler|speak)\b", " ".join(n)))
    if len(named) == 1 and len(n) == 1:
        return named.pop()
    if named and about or re.search(r"\b(lang|langue|langues|language|languages)\b", " ".join(n)):
        return "ask"
    return None


_CLOCK = re.compile(r"(?<![\d:.,])(\d{1,2})\s*(?:(?::|h|è|e)\s*(\d{2})|(?:h|è|e))(?![\d\w])", re.I)
_EVENING = re.compile(r"\b(pm|p\.m\.|diswa|aswe|apremidi|apre midi|soir|evening|afternoon|night)\b", re.I)
_MORNING = re.compile(r"\b(am|a\.m\.|maten|dimaten|matin|morning)\b", re.I)


_CANCEL = re.compile(r"\b(anile|anule|cancel|annule|retire|efase|delete|remove)\b")   # "anile dènye vant lan" cancels, it is not a question


def time_hint(text: str) -> str | None:
    """The clock time written in a message, as 'H:MM': '3:30', '3è30', '15h', '10:10'. The minutes are kept.
    A bare number is not a time ('anile 2 diri'). With 'diswa' or 'pm' the hour is turned to 24-hour time;
    without, '3:30' stays as written and the ledger looks at both 3:30 and 15:30."""
    m = _CLOCK.search(text)
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if hour > 23 or minute > 59:
        return None
    if hour < 12 and _EVENING.search(text):
        hour += 12
    elif _MORNING.search(text):
        return f"{0 if hour == 12 else hour:02d}:{minute:02d}"       # two digits: said to be the morning
    return f"{hour}:{minute:02d}"


_RATE = re.compile(r"^(?:ki |konbyen |what is |what'?s |what s |the |le |quel est le )*(?:to|taux|to a|taux a|rate|the rate)(?: (?:a|la) ye)?(?: jodi a| today)? ?[?]?$"
                   r"|\b(?:to|taux)(?: \w+)? (?:du jour|dujou|di jou|jou a|jounen an|jodi a|dola|dolar|chanj|echanj|de change|d echange|brh)\b"
                   r"|\b(?:exchange|dollar|usd) rate\b|\brate (?:of the day|for today)\b"
                   r"|^(?:a )?(?:konbyen|combien|kob|how much)(?: is| vaut| est)?(?: the| le| yon| one| 1)? (?:dola|dollar|us)\w*(?: ameriken| meriken| us)?(?: a| la)?(?: (?:ye|vo|fe|worth))?(?: jodi a| today| kounye a| aujourd hui)? ?[?]?$")


class RulesParser:
    """known_products maps alias_norm -> canonical name (global and the seller's own aliases)."""

    name = "rules"

    def __init__(self, known_products: dict[str, str] | None = None):
        self.known = known_products or {}
        self._multi = sorted([a for a in self.known if " " in a], key=len, reverse=True)

    # ------------------------------------------------------------------ public

    def parse(self, text: str, pending_kind: str | None = None) -> ParseResult:
        """One message. A note that starts two things or more ("m achte ... Jan pran ... a kredi") is read part by
        part (notes.py) and comes back as type "multi"; everything else is read as one thing."""
        from . import notes
        from .schema import entries_of
        if pending_kind == "note_review":
            # "non, Jan pran 3 diri a kredi 90" to a read-back: the entry said again, not a customer called "Non Jan".
            m = re.match(r"(?i)\s*(?:non|no|nan)\b[\s,.:;!-]+(?=\S)", text)
            again = self.parse(text[m.end():], None) if m else None
            if again is not None and again.type != "price_statement" and entries_of(again):
                return again
        raw_norm = norm_word(text)
        r = None
        if not self._prompt_answer(raw_norm, "", None):
            r = notes.split(text, self)
        r = settle(r) if r else self.parse_one(text, pending_kind)
        r.parser = self.name
        return r

    def parse_one(self, text: str, pending_kind: str | None = None) -> ParseResult:
        """The message read as one thing: one sale (or a list of plain sales), one purchase, one question."""
        raw_norm = norm_word(text)
        segmented = _prep(text)
        d = " ".join(w for w in segmented.split() if w != "zzsep")
        r = (self._prompt_answer(raw_norm, d, pending_kind)
             or self._help(raw_norm)
             or self._settings(raw_norm, d)
             or tools_parser.detect(raw_norm, d, self._sale)
             or self._question(raw_norm, d)
             or self._void(raw_norm, d, text)
             or self._correction(raw_norm, d)
             or self._payment(raw_norm, d)
             or self._credit_sale(raw_norm, d)
             or self._return(raw_norm, d)
             or self._price_statement(raw_norm, d)
             or self._sale(segmented)
             or ParseResult(type="other", confidence=0.9))
        r.parser = self.name
        return r

    # ------------------------------------------------------------------ pieces

    def _prompt_answer(self, n: str, d: str, pending: str | None) -> ParseResult | None:
        short = n.strip(" .!?")
        if short in YES or re.fullmatch(r"(wi|ui|yes|oui|dako|ok)( \w+){0,2}", short) and not re.search(r"\d", short):
            if short.startswith(("wi efase", "ui efase", "yes delete", "oui efase", "oui effacer")):
                return None
            return ParseResult(type="prompt_answer", confidence=0.95, prompt_answer=PromptAnswer(answer="yes"))
        if short in NO or re.fullmatch(r"(non|no)( \w+){0,2}", short) and not re.search(r"\d", short):
            return ParseResult(type="prompt_answer", confidence=0.95, prompt_answer=PromptAnswer(answer="no"))
        if short in SKIP:
            return ParseResult(type="prompt_answer", confidence=0.95, prompt_answer=PromptAnswer(answer="skip"))
        if pending in ("credit_who", "signup_profile", "amount_only") and not re.search(r"\d", d) and len(short.split()) <= 4:
            return ParseResult(type="prompt_answer", confidence=0.9,
                               prompt_answer=PromptAnswer(answer="value", value_text=text_original_case(short)))
        return None

    def _help(self, n: str) -> ParseResult | None:
        if re.fullmatch(r"(ede|ede m|ede mwen|help|aide|aide moi|komand|komand yo|menu|\?|kisa w ye\??|kisa ou ye\??|kisa w ka fe\??|kisa ou ka fe\??|what can you do\??|what are you\??)", n.strip()):
            return ParseResult(type="help", confidence=0.95)
        return None

    def _settings(self, n: str, d: str) -> ParseResult | None:
        s = n.strip()
        if re.fullmatch(r"(stop|arete|sispann|stop mesaj|unsubscribe)", s):
            return ParseResult(type="settings", confidence=0.99, settings=Settings(action="stop"))
        if re.fullmatch(r"(start|komanse|rekomanse|demare)", s):
            return ParseResult(type="settings", confidence=0.99, settings=Settings(action="start"))
        if re.fullmatch(r"stop (trening|training|fomasyon)", s):
            return ParseResult(type="settings", confidence=0.99, settings=Settings(action="training_off"))
        if re.fullmatch(r"(trening|training) (wi|yes|on)", s):
            return ParseResult(type="settings", confidence=0.99, settings=Settings(action="training_on"))
        if re.fullmatch(r"(trankil|quiet)", s):
            return ParseResult(type="settings", confidence=0.99, settings=Settings(action="quiet"))
        if re.fullmatch(r"(kenbe|keep)", s):
            return ParseResult(type="settings", confidence=0.99, settings=Settings(action="keep"))
        if re.match(r"(rapo|rapport|report|rapo lavant|sales report)\b", s):
            return ParseResult(type="settings", confidence=0.95, settings=Settings(action="report", value_text=s))
        if re.search(r"\b(voye done m|voye done mwen|send me my data|send my data|export|ekspote|telechaje done|done m yo|envoy(?:er|ez|e) (?:moi )?mes donnees)\b", s):
            return ParseResult(type="settings", confidence=0.95, settings=Settings(action="export"))
        if re.search(r"\b(efase tout|delete everything|delete all|delete my data|efase done m|efase tout bagay|tout effacer|effacer tout|efface tout)\b", s):
            return ParseResult(type="settings", confidence=0.95, settings=Settings(action="delete_all"))
        if re.search(r"\b(rezime|summary|resume)\b", s) and re.search(r"\d|\b(le|time|heure|a)\b", d):
            return ParseResult(type="settings", confidence=0.9, settings=Settings(action="summary_time", value_text=s))
        m = re.search(r"\b(m konte|mwen konte|i count|count in|konte an)\b.*\b(goud|dola|usd|us|gourdes|dollars)\b", s)
        if m:
            return ParseResult(type="settings", confidence=0.9, settings=Settings(action="currency", value_text=m.group(2)))
        return None

    def _question(self, n: str, d: str) -> ParseResult | None:
        s = n
        q = None
        if _RATE.search(s.strip()) and not re.search(r"\b(vann|sold|vendu|kredi|credit|peye|paid|dwe|owes?)\b", s):
            return ParseResult(type="question", confidence=0.95, question=Question(intent="exchange_rate"))
        if re.fullmatch(r"kredi|credit|det|det yo", s.strip()) or re.search(
                r"\b(kiyes|kiles|ki moun|kimoun|who|qui)\b.*\b(dwe|owe|owes|doit)\b", s):
            q = Question(intent="who_owes", n=5)
        elif m := re.search(r"\b(rapel|remind|reminder|rappel)\b(?: (?:pou|for|a|to|bay))? ([a-z][a-z' ]{0,30})$", s):
            q = Question(intent="reminder_draft", customer_raw=m.group(2).strip())
        elif m := re.search(r"\b(?:konbyen|combien) ([a-z][a-z' ]{0,30}?) (?:dwe|doit)(?: m| mwen| moi)?\b", s):
            q = Question(intent="customer_balance", customer_raw=m.group(1).strip())
        elif m := re.search(r"\bhow much (?:does|do) ([a-z][a-z' ]{0,30}?) owe", s):
            q = Question(intent="customer_balance", customer_raw=m.group(1).strip())
        elif re.search(r"\b(mak|flags|flagged|vant ki make)\b", s) and len(s.split()) <= 4:
            q = Question(intent="list_flags", range=_range(s, "last_7_days"))
        elif re.search(r"\b(konpare|compare|better than|pi byen pase|plis pase|mwens pase)\b", s):
            rs = _all_ranges(s)
            a = rs[0] if rs else "this_week"
            b = rs[1] if len(rs) > 1 else {"today": "yesterday", "this_week": "last_week", "this_month": "last_month"}.get(a, "last_week")
            q = Question(intent="compare_periods", range=a, range_b=b, metric="revenue")
        elif re.search(r"\b(pi bon jou|ki jou ki pi bon|best day|meilleur jour)\b", s):
            q = Question(intent="best_day", range=_range(s, "this_week"))
        elif re.search(r"\b(pi vann|plis vann|best seller|best sellers|sells best|sell best|top|plus vendu)\b", s):
            q = Question(intent="top_products", range=_range(s, "this_week"), metric="qty", n=3)
        elif re.search(r"\b(denye vant|last sales|last \d+ sales|dernieres ventes)\b", s) and not _CANCEL.search(s):
            m = re.search(r"\b(\d+)\b", d)
            q = Question(intent="recent_sales", n=int(m.group(1)) if m else 5)
        elif re.search(r"\b(ki pri|what price|kel pri|pri)\b", s) and "?" in s or re.search(r"\b(ki pri|what price|kel pri)\b", s):
            prod = re.sub(r"\b(ki pri|what price|kel pri|pri|do i sell|i sell|m vann|mwen vann|at|a|la|for|is|the|\?)\b", " ", s)
            q = Question(intent="price_lookup", product_raw=" ".join(prod.split()) or None)
        elif re.search(r"\b(kredi|credit)\b", s) and re.search(r"\b(konbyen|how much|combien)\b", s):
            q = Question(intent="credit_total", range=_range(s, "this_week"))
        elif re.search(r"\b(konbyen vant|how many sales|konbyen fwa|combien de ventes)\b", s):
            q = Question(intent="sales_count", range=_range(s))
        elif m := re.search(r"\b(?:konbyen|how much|how many|combien)\b(?: de)? ([a-z][a-z ]*?) (?:m|mwen|i|j'ai|j ai) (?:vann|sold|vendu)", s):
            word = m.group(1).strip()
            if word not in ("kob", "lajan", "money", "argent", "m", "mwen"):
                q = Question(intent="product_summary", product_raw=word, range=_range(s, "this_week"))
        if q is None and re.search(
                r"\b(konbyen|how much|combien|total|kob m fe|lajan m fe|mwen fe|m fe|did i make|i made|recette)\b", s) and \
                not re.search(r"\d", d.replace("7 denye", "")):
            q = Question(intent="total_revenue", range=_range(s))
        if q is None and s.endswith("?") or q is None and re.match(r"^(kisa|ki sa|what|kijan|how|ki le|when)\b", s):
            if not re.search(r"\d", d):
                q = Question(intent="unknown")
        if q is None:
            return None
        return ParseResult(type="question", confidence=0.9 if q.intent != "unknown" else 0.6, question=q)

    def _void(self, n: str, d: str, raw: str = "") -> ParseResult | None:
        if not _CANCEL.search(n):
            return None
        if re.fullmatch(r"(wi|ui|oui|yes|non|no) (efase|effacer|delete)", n.strip(" .!")):
            return None     # the last words of DELETE EVERYTHING, sent late or by mistake: never "cancel a sale"
        if re.search(r"\b(tout|everything|all)\b", n):
            return None
        hint = time_hint(raw)
        if hint and re.search(r"\b(vant|sale|vente)\b", n):
            return ParseResult(type="void", confidence=0.85, correction=Correction(action="void", target="by_time", target_hint=hint))
        words = [w for w in d.split() if w not in FILLER and w not in ("anile", "anule", "cancel", "annule", "retire", "efase",
                                                                      "delete", "remove", "denye", "last", "one", "vant", "sale", "an", "lan", "dernier")]
        if words and not re.search(r"\b(denye|last|dernier)\b", n):
            return ParseResult(type="void", confidence=0.8,
                               correction=Correction(action="void", target="by_description", target_hint=" ".join(words)))
        return ParseResult(type="void", confidence=0.92, correction=Correction(action="void", target="last"))

    def _correction(self, n: str, d: str) -> ParseResult | None:
        m = (re.search(r"\b(?:se te|se|sete|c'etait|it was|was) ([a-z][a-z ]*?),? (?:pa|not|pas) ([a-z][a-z ]*?)$", n)
             or re.search(r"\b(?:pa|not) ([a-z][a-z ]*?),? (?:se|men|but|it was|se te) ([a-z][a-z ]*?)$", n))
        if m and re.search(r"\b(denye|last|dernier|vant|sale|se te|it was|was)\b", n):
            if m.re.pattern.startswith(r"\b(?:pa|not)"):
                frm, to = m.group(1), m.group(2)
            else:
                to, frm = m.group(1), m.group(2)
            return ParseResult(type="correction", confidence=0.88,
                               correction=Correction(action="edit", target="last", product_from=frm.strip(), product_to=to.strip()))
        m = re.search(r"\b(?:denye a|denye vant lan|the last one|last one|last sale)\b.*?\b(?:se te|se|was|te)\b (\d+(?:\.\d+)?)\b", d)
        if m:
            return ParseResult(type="correction", confidence=0.85,
                               correction=Correction(action="edit", target="last", new_total=float(m.group(1))))
        cur = r"(?: (goud|g|htg|dola(?: ameriken| ayisyen)?|\$|us|usd))?"
        # 'non se 80 pa 60': the amount was wrong
        m = re.fullmatch(rf"(?:non|no|nan) (?:(?:se te|sete|se|it was|was|c'etait) )?(\d+(?:\.\d+)?){cur} (?:pa|not|pas) \d+(?:\.\d+)?(?: [a-z$]+)?", d)
        if m:
            return ParseResult(type="correction", confidence=0.88,
                               correction=Correction(action="edit", target="last", new_total=float(m.group(1)), currency_raw=m.group(2)))
        # 'non, se 70 goud', 'se te 70', 'non 70': it was 70 (not a price for a product called "non")
        no, was = r"(?:non|no|nan)", r"(?:se te|sete|se|it was|was|c'etait)"
        m = re.fullmatch(rf"(?:{no} (?:(?:li|l|sa|it) )?{was} |{no} |{was} )(\d+(?:\.\d+)?){cur}", d)
        if m:
            return ParseResult(type="correction", confidence=0.88,
                               correction=Correction(action="edit", target="last", new_total=float(m.group(1)), currency_raw=m.group(2)))
        # 'non, se te 3 diri': it was 3 rice
        m = re.fullmatch(rf"(?:{no} )?(?:se te|sete|it was|was|c'etait) (\d.*[a-z].*)", d) or re.fullmatch(rf"{no} se (\d.*[a-z].*)", d)
        if m and not re.search(r"\b(pa|not|pas)\b", m.group(1)):
            again = self._sale(m.group(1))
            if again is not None and len(again.sales) == 1 and again.sales[0].items and again.confidence >= 0.85:
                one = again.sales[0]
                total = one.total_amount if one.total_amount is not None else \
                    (sum(it.line_amount for it in one.items) if all(it.line_amount for it in one.items) else None)
                return ParseResult(type="correction", confidence=0.85, correction=Correction(
                    action="edit", target="last", new_total=total, currency_raw=one.currency_raw,
                    new_items=[Item(product_raw=it.product_raw, product_guess=it.product_guess, quantity=it.quantity, unit=it.unit)
                               for it in one.items]))
        # 'non, Janèt se 500': the amount of the sale that names her (or that product)
        m = re.fullmatch(rf"{no} ([a-z][a-z' ]{{0,30}}?) (?:se te|sete|se|te|was|is) (\d+(?:\.\d+)?){cur}", d)
        if m and m.group(1) not in ("pri", "price"):
            return ParseResult(type="correction", confidence=0.85,
                               correction=Correction(action="edit", target="by_description", target_hint=m.group(1).strip(),
                                                     new_total=float(m.group(2)), currency_raw=m.group(3)))
        return None

    def _payment(self, n: str, d: str) -> ParseResult | None:
        m = re.search(r"^([a-z][a-z' ]{0,30}?) (?:peye|paid|paye|pay|bay|remet)(?: m| mwen| me)? (\d+(?:\.\d+)?|tout|all|everything)(?: (goud|g|dola|\$|us|usd|htg))?"
                      r"(?: (?:sou|of|on) (\d+(?:\.\d+)?)(?: (?:goud|g|dola|\$|us|usd|htg))?)?\b", d)
        if m and m.group(1).strip() not in ("m", "mwen", "i", "j", "nou"):
            amt = m.group(2)
            if amt in ("tout", "all", "everything"):
                return ParseResult(type="debt_payment", confidence=0.9,
                                   debt_payment=DebtPayment(customer_raw=m.group(1).strip(), clears_all=True))
            return ParseResult(type="debt_payment", confidence=0.92,
                               debt_payment=DebtPayment(customer_raw=m.group(1).strip(), amount=float(amt), currency_raw=m.group(3),
                                                        of_total=float(m.group(4)) if m.group(4) else None))
        m = re.search(r"^([a-z][a-z' ]{0,30}?) (?:pa dwe m anyen anko|pa dwe m anyen|pa dwe anyen|doesn't owe me anything|owes me nothing|owes nothing)", n)
        if m:
            return ParseResult(type="debt_payment", confidence=0.9,
                               debt_payment=DebtPayment(customer_raw=m.group(1).strip(), clears_all=True, is_forgiven=True))
        return None

    def _credit_sale(self, n: str, d: str) -> ParseResult | None:
        # 'Pòl dwe m 200 pou 4 sik': what he owes, and what for
        m = re.match(r"^([a-z][a-z' ]{0,30}?) (?:dwe|owes) (?:m|mwen|me) (\d+(?:\.\d+)?)(?: (goud|g|htg|dola(?: ameriken| ayisyen)?|\$|us|usd))? "
                     r"(?:pou|for) (\d.*)$", d)
        if m and m.group(1) not in ("m", "mwen", "i", "nou"):
            sale = self._sale(m.group(4))
            if sale is not None and len(sale.sales) == 1 and sale.sales[0].items and sale.sales[0].total_amount is None \
                    and not any(it.line_amount for it in sale.sales[0].items):
                s = sale.sales[0]
                s.on_credit, s.customer_raw, s.total_amount, s.currency_raw = True, m.group(1).strip(), float(m.group(2)), m.group(3)
                return ParseResult(type="debt", confidence=min(sale.confidence, 0.9), sales=[s])
        # 'Pòl dwe m 200', 'Anna dwe m $500 ht', 'Alis dwe 60 ankò': a debt with no goods named
        m = re.fullmatch(r"([a-z][a-z' ]{0,30}?) (?:dwe|owes)(?: (?:m|mwen|me))? " + tools_parser.PRE_NUM
                         + r"(?: (?:anko|encore|more|again))?", d)
        if m and m.group(1) not in ("m", "mwen", "mw", "i", "nou", "li", "l", "yo"):
            return ParseResult(type="debt", confidence=0.88, sales=[Sale(
                total_amount=float(m.group(3)), currency_raw=tools_parser._cur_words(m.group(2), m.group(4)),
                on_credit=True, customer_raw=m.group(1).strip())])
        if not re.search(r"\b(kredi|credit|a kredi|on credit|kont)\b", d):
            return None
        customer = None
        body = d
        m = re.match(r"^([a-z][a-z' ]{0,30}?) (?:pran|took|take|achte|bought|prann)\b (.*)$", d)
        if m:
            customer, body = m.group(1).strip(), m.group(2)
        else:
            m = re.search(r"\b(?:pou|for|bay|to) ([a-z][a-z' ]{0,30})$", d)
            if m:
                customer = m.group(1).strip()
                body = d[:m.start()]
        body = re.sub(r"\b(a kredi|on credit|kredi|credit|kont)\b", " ", body)
        sale = self._sale(body)
        if sale is None or not sale.sales:
            return None
        s = sale.sales[0]
        s.on_credit = True
        s.customer_raw = customer
        return ParseResult(type="debt", confidence=min(sale.confidence, 0.9), sales=[s])

    def _return(self, n: str, d: str) -> ParseResult | None:
        if not re.search(r"\b(remet|retounen|retoune|brought back|returned|return|retour|rapote)\b", d):
            return None
        body = re.sub(r"\b(moun nan|kliyan an|customer|remet|retounen|retoune|brought back|returned|return|retour|rapote|li|m|ban m|bay)\b", " ", d)
        sale = self._sale(body)
        if sale is None or not sale.sales:
            return None
        for s in sale.sales:
            for it in s.items:
                it.is_return = True
        return ParseResult(type="return", confidence=min(sale.confidence, 0.88), sales=sale.sales)

    def _price_statement(self, n: str, d: str) -> ParseResult | None:
        # 'diri a 35 goud kounye a', 'pri diri a se 35', 'rice is 35', 'lwil 40 goud chak', '3 zoranj pou 50 kounye a'
        has_marker = re.search(r"\b(kounye a|kounya|now|pri|price|prix|chak|each|is|se)\b", d)
        toks = d.split()
        if not has_marker or not toks or _is_num(toks[0]) and "pri" not in toks:
            return None
        if re.match(r"(?:m|mwen|i|nou|we) (?:te |fin |fek |sot )?(?:vann|vand|sold)\b", d):
            return None                                     # 'm vann 3 mamit diri 150 goud chak' is a sale, not a new price
        m = re.search(r"(?:pri |price of |prix )?([a-z][a-z ]*?) (?:a |la |an |is |se |koute |costs? )*(\d+(?:\.\d+)?)(?: (goud|g|dola|\$|us|usd|htg))?", d)
        if not m:
            return None
        prod = " ".join(w for w in m.group(1).split() if w not in ("pri", "price", "prix", "the", "a", "la", "se"))
        if not prod or prod in ("rezime", "summary"):
            return None
        return ParseResult(type="price_statement", confidence=0.88,
                           price_statement=[PriceStatement(product_raw=prod, price=float(m.group(2)), currency_raw=m.group(3))])

    # ------------------------------------------------------------------ sales

    def _match_product(self, words: list[str], i: int) -> tuple[str, str | None, int]:
        """Longest known product starting at words[i]: (raw, canonical or None, words used)."""
        for alias in self._multi:
            parts = alias.split()
            if words[i:i + len(parts)] == parts:
                return alias, self.known[alias], len(parts)
        w = words[i]
        return w, self.known.get(w), 1

    def _sale(self, d: str) -> ParseResult | None:
        segments: list[str] = []
        for seg in (seg.strip() for seg in re.split(r"\bzzsep\b| epi ", d)):
            if seg and segments and _only_each_price(seg):
                segments[-1] += " " + seg               # '3 mamit diri, 150 goud chak': the price belongs to the line before
            elif seg:
                segments.append(seg)
        parsed = [self._segment(seg) for seg in segments]
        parsed = [p for p in parsed if p]
        if not parsed:
            return None
        # Several segments each with an amount -> separate sales (§19). Otherwise one sale.
        if len(parsed) > 1 and all(s.total_amount or all(it.line_amount for it in s.items) for s, _ in parsed):
            sales = [s for s, _ in parsed]
        else:
            merged = Sale(items=[it for s, _ in parsed for it in s.items])
            amounts = [s.total_amount for s, _ in parsed if s.total_amount]
            merged.total_amount = amounts[-1] if len(amounts) == 1 else (sum(amounts) if amounts else None)
            merged.currency_raw = next((s.currency_raw for s, _ in parsed if s.currency_raw), None)
            merged.time_hint = next((s.time_hint for s, _ in parsed if s.time_hint), None)
            its = merged.items
            if len(its) > 1 and its[-1].unit_price is not None and merged.total_amount is None and total_before_each(its, []):
                for it in its[:-1]:                         # '2 diri, 3 lwil, 50 goud chak': 50 for each of them all
                    it.unit_price = its[-1].unit_price
                    it.line_amount = round(it.quantity * it.unit_price, 2)
            sales = [merged]
        conf = min(c for _, c in parsed)
        if not any(s.items or s.total_amount for s in sales):
            return None
        return ParseResult(type="sale", confidence=conf, sales=sales)

    def _segment(self, seg: str) -> tuple[Sale, float] | None:
        time_hint = None
        for pat, hint in TIME_HINTS:
            if re.search(pat, seg):
                time_hint = hint
                seg = re.sub(pat, " ", seg)
        if not re.search(r"\d", seg):
            return None
        words = [w for w in seg.split() if w]
        # Pass 1: tokens -> ('num', v) | ('cur', w) | ('pou',) | ('unit', u) | ('prod', raw, canon)
        toks: list[tuple] = []
        i = 0
        conf = 0.9
        while i < len(words):
            w = words[i]
            if w == "+0.5" or w in HALF:
                toks.append(("half",))
                i += 1
            elif _is_num(w):
                toks.append(("num", float(w)))
                i += 1
            elif w in CURRENCY_TOKENS:
                cur = w
                if w == "dola" and i + 1 < len(words) and words[i + 1] in ("ameriken", "meriken", "us", "vet"):
                    cur = "dola ameriken"
                    i += 1
                elif w == "dola" and i + 1 < len(words) and words[i + 1] in ("ayisyen", "ayiti"):
                    cur = "dola ayisyen"
                    i += 1
                toks.append(("cur", cur))
                i += 1
            elif w == "pou" or w == "for":
                toks.append(("pou",))
                i += 1
            elif w in EACH:
                i += 1
                while i < len(words) and (words[i] in EACH_TAIL or words[i] in UNIT_WORDS):
                    i += 1
                toks.append(("each",))
            elif " ".join(words[i:i + 2]) in UNIT_WORDS:
                toks.append(("unit", UNIT_WORDS[" ".join(words[i:i + 2])]))
                i += 2
            elif w in UNIT_WORDS and i + 1 < len(words) and not _is_num(words[i + 1]) and words[i + 1] not in CURRENCY_TOKENS:
                toks.append(("unit", UNIT_WORDS[w]))
                i += 1
            elif w in SEPARATORS or w in FILLER:
                i += 1
            else:
                raw, canon, used = self._match_product(words, i)
                j = i + used
                if canon is None:
                    while j < len(words) and not _is_num(words[j]) and words[j] not in CURRENCY_TOKENS \
                            and words[j] not in SEPARATORS and words[j] not in FILLER and words[j] not in HALF \
                            and words[j] not in ("pou", "for") and self.known.get(words[j]) is None and j - i < 3:
                        j += 1
                    raw = " ".join(words[i:j])
                    if self.known:
                        conf = min(conf, 0.7)
                toks.append(("prod", raw, canon))
                i = j
        # Pass 2: build items. A number directly before a unit or product is a quantity.
        items: list[Item] = []
        trailing: list[float] = []
        currency = None
        qty: float | None = None
        unit: str | None = None
        each_next = False               # "chak" was said: the next amount is the price of one unit
        no_qty: set[int] = set()        # items named without a quantity (counted as 1 until one is said)
        k = 0
        while k < len(toks):
            tk = toks[k]
            kind = tk[0]
            nxt = toks[k + 1] if k + 1 < len(toks) else None
            if kind == "num":
                v = tk[1]
                if nxt and nxt[0] == "half":
                    v += 0.5
                    k += 1
                    nxt = toks[k + 1] if k + 1 < len(toks) else None
                after_cur = next((t for t in toks[k + 1:] if t[0] != "cur"), None)
                if (each_next or after_cur and after_cur[0] == "each") and not (nxt and nxt[0] in ("prod", "unit")) \
                        and items and items[-1].unit_price is None and items[-1].line_amount is None:
                    items[-1].unit_price = v            # '3 mamit diri 150 chak', 'chak mamit 150'
                    each_next = False
                    k += 1
                    continue
                if nxt and nxt[0] in ("prod", "unit"):
                    if qty is not None:
                        conf = min(conf, 0.55)  # '2 100 diri' is ambiguous
                        trailing.append(qty)
                    qty = v
                elif nxt and nxt[0] == "pou" and k + 2 < len(toks) and toks[k + 2][0] == "num":
                    # 'N pou M': a bundle. Product before ('3 zoranj pou 50' handled below) or after ('3 pou 50 savon').
                    price = toks[k + 2][1]
                    after = toks[k + 3] if k + 3 < len(toks) else None
                    if after and after[0] == "prod":
                        items.append(Item(product_raw=after[1], product_guess=after[2], quantity=v, unit=unit,
                                          line_amount=price, bundle_size=v if v > 1 else None))
                        k += 4
                    elif items and id(items[-1]) in no_qty and items[-1].line_amount is None:
                        # 'espageti 2 pou 70': the product was named first
                        items[-1].quantity, items[-1].line_amount = v, price
                        items[-1].bundle_size = v if v > 1 else None
                        no_qty.discard(id(items[-1]))
                        k += 3
                    else:
                        items.append(Item(product_raw="?", quantity=v, line_amount=price, bundle_size=v if v > 1 else None))
                        conf = min(conf, 0.7)
                        k += 3
                    qty, unit = None, None
                    continue
                else:
                    if qty is not None:
                        conf = min(conf, 0.6)
                        trailing.append(qty)
                        qty = None
                    later_item = any(t[0] == "prod" for t in toks[k + 1:])
                    if nxt and nxt[0] == "num" and not items:
                        conf = min(conf, 0.55)  # '2 100 diri': which number is the quantity?
                    if items and items[-1].line_amount is None and later_item:
                        items[-1].line_amount = v
                    else:
                        trailing.append(v)
                k += 1
            elif kind == "half":
                if qty is not None:
                    qty += 0.5
                elif items:
                    items[-1].quantity += 0.5
                k += 1
            elif kind == "unit":
                unit = tk[1]
                k += 1
            elif kind == "cur":
                currency = currency or tk[1]
                k += 1
            elif kind == "each":
                each_next = True
                k += 1
            elif kind == "pou":
                # 'X diri pou 60': line amount; a bundle when the quantity is more than 1
                after_amount = next((t for t in toks[k + 2:] if t[0] != "cur"), None)
                if (each_next or after_amount and after_amount[0] == "each") and items and nxt and nxt[0] == "num" \
                        and items[-1].unit_price is None and items[-1].line_amount is None:
                    items[-1].unit_price = nxt[1]       # 'chak mamit pou 150', '3 mamit diri pou 150 goud chak'
                    each_next = False
                    k += 2
                elif len(items) > 1 and nxt and nxt[0] == "num" and not any(it.line_amount or it.unit_price for it in items) \
                        and not any(t[0] in ("prod", "num") for t in toks[k + 2:]):
                    trailing.append(nxt[1])             # '2 rice and 1 oil for 100': one amount for all of it
                    k += 2
                elif items and nxt and nxt[0] == "num" and items[-1].line_amount is None:
                    items[-1].line_amount = nxt[1]
                    if items[-1].quantity > 1:
                        items[-1].bundle_size = items[-1].quantity
                    k += 2
                else:
                    k += 1
            elif kind == "prod":
                if items and items[-1].product_raw == "?":
                    items[-1].product_raw, items[-1].product_guess = tk[1], tk[2]
                else:
                    items.append(Item(product_raw=tk[1], product_guess=tk[2], quantity=qty if qty is not None else 1, unit=unit))
                    if qty is None:
                        no_qty.add(id(items[-1]))
                qty, unit = None, None
                k += 1
        if qty is not None:
            trailing.append(qty)
        if len(items) > 1 and items[-1].unit_price is not None and total_before_each(items, trailing):
            for it in items[:-1]:                           # '2 diri, 3 lwil, 50 goud chak': 50 for each of them all
                it.unit_price = items[-1].unit_price
        for it in items:                                # quantity x the price of one: worked out here, once
            if it.unit_price is not None and it.line_amount is None:
                it.line_amount = round(it.quantity * it.unit_price, 2)
        total = None
        if trailing:
            if len(trailing) > 1:
                conf = min(conf, 0.65)
            last = trailing[-1]
            if len(items) > 1 and all(it.line_amount for it in items[:-1]) and items[-1].line_amount is None:
                items[-1].line_amount = last  # '2 diri 60 1 lwil 40'
            else:
                total = last
        if not items and total is None:
            return None
        if not items:
            conf = min(conf, 0.86)
        elif total is None and not all(it.line_amount for it in items):
            conf = min(conf, 0.85)
        return Sale(items=items, total_amount=total, currency_raw=currency, time_hint=time_hint), conf


def total_before_each(items: list[Item], trailing: list[float]) -> bool:
    """True when the one "each" price said last is the only amount in the line, so it prices every item before it."""
    return not trailing and all(it.unit_price is None and it.line_amount is None for it in items[:-1])


def _only_each_price(seg: str) -> bool:
    """'150 goud chak', 'chak mamit pou 150 goud': one amount said as the price of one unit, and nothing else."""
    words = seg.split()
    if not any(w in EACH for w in words) or sum(_is_num(w) for w in words) != 1:
        return False
    return all(_is_num(w) or w in EACH or w in EACH_TAIL or w in CURRENCY_TOKENS or w in UNIT_WORDS
               or w in ("pou", "for", "se", "is", "ayisyen", "ameriken") for w in words)


def text_original_case(s: str) -> str:
    return " ".join(w.capitalize() for w in s.split())
