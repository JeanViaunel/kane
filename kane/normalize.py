"""Text normalization for Kreyòl sales messages (spec §9.1, §9.5, §9.6, §14.4).

Pure functions, no database. Used by both parsers and by the conversation layer.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import time

# ---------------------------------------------------------------------------
# Words


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def norm_word(s: str) -> str:
    """Lowercase, no accents, single spaces, no surrounding punctuation. 'Lwil!' -> 'lwil'."""
    s = strip_accents(s.lower().strip())
    s = re.sub(r"[’`´]", "'", s)
    s = re.sub(r"[^\w\s'$-]", " ", s)
    return re.sub(r"\s+", " ", s).strip(" '-")


def norm_name(s: str) -> str:
    """Customer names: 'Madan Pòl' -> 'madan pol'."""
    return norm_word(s)


# Spelling variants seen in Kreyòl writing (§14.4). Applied to whole words after norm_word.
SPELLING = {
    "luile": "lwil", "lwile": "lwil", "lui": "lwil", "lwi": "lwil",
    "dlo a": "dlo",
    "sik la": "sik",
    "kob": "kob",
    "goude": "goud", "gourde": "goud", "gourdes": "goud", "gdes": "goud", "gd": "goud", "gde": "goud",
    "kredit": "kredi", "credit": "kredi", "credi": "kredi",
    "peyi": "peye", "paye": "peye",
}

# ---------------------------------------------------------------------------
# Numbers (§9.5)

UNITS = {
    "en": 1, "youn": 1, "yon": 1, "on": 1, "un": 1, "une": 1, "one": 1,
    "de": 2, "dez": 2, "two": 2, "deux": 2,
    "twa": 3, "three": 3, "trois": 3,
    "kat": 4, "four": 4, "quatre": 4,
    "senk": 5, "five": 5, "cinq": 5,
    "sis": 6, "six": 6,
    "set": 7, "seven": 7, "sept": 7,
    "uit": 8, "wit": 8, "eight": 8, "huit": 8,
    "nef": 9, "nine": 9, "neuf": 9,
}
TEENS = {
    "dis": 10, "ten": 10, "dix": 10,
    "onz": 11, "douz": 12, "trez": 13, "katoz": 14, "kenz": 15, "sez": 16,
    "dizet": 17, "disset": 17, "dizuit": 18, "diznef": 19,
}
TENS = {
    "ven": 20, "venn": 20, "twenty": 20, "vingt": 20,
    "trant": 30, "trann": 30, "thirty": 30, "trente": 30,
    "karant": 40, "karann": 40, "forty": 40, "quarante": 40,
    "senkant": 50, "senkann": 50, "fifty": 50, "cinquante": 50,
    "swasant": 60, "swasann": 60, "sixty": 60, "soixante": 60,
    "swasanndis": 70, "seventy": 70,
    "katreven": 80, "katrevenn": 80, "eighty": 80,
    "katrevendis": 90, "ninety": 90,
}
HUNDRED = {"san": 100, "hundred": 100, "cent": 100, "cents": 100}
THOUSAND = {"mil": 1000, "thousand": 1000, "mille": 1000}
HALF = {"mwatye", "edmi", "demi", "half", "mitan"}

# Fused tens+unit forms: 'vennsenk' = 25, 'trannde' = 32, 'karanntwa' = 43, 'katrevendisset' = 97.
_FUSED_TENS = sorted(
    [("katrevendis", 90), ("katreven", 80), ("swasann", 60), ("swasant", 60), ("senkann", 50), ("senkant", 50),
     ("karann", 40), ("karant", 40), ("trann", 30), ("trant", 30), ("venn", 20), ("ven", 20)],
    key=lambda t: -len(t[0]),
)
_FUSED_UNITS = {**{k: v for k, v in UNITS.items() if k in ("en", "youn", "de", "twa", "kat", "senk", "sis", "set", "uit", "nef")},
                "eyen": 1, "teyen": 1, "dis": 10, "onz": 11, "douz": 12, "trez": 13, "katoz": 14, "kenz": 15, "sez": 16,
                "dizet": 17, "disset": 17, "dizuit": 18, "diznef": 19}

_FUSED_HUNDREDS = {"de": 2, "twa": 3, "kat": 4, "senk": 5, "sis": 6, "set": 7, "uit": 8, "wit": 8, "nef": 9}


def word_value(w: str) -> int | None:
    """Value of one number word, or None. Handles hyphenated and fused forms."""
    w = w.replace("-", "")
    for table in (UNITS, TEENS, TENS, HUNDRED, THOUSAND):
        if w in table:
            return table[w]
    for prefix, tens in _FUSED_TENS:
        if w.startswith(prefix) and w != prefix:
            rest = w[len(prefix):]
            if rest in _FUSED_UNITS:
                return tens + _FUSED_UNITS[rest]
    # Fused hundreds: 'desan' = 200, 'senksan' = 500, 'nefsan' = 900.
    if w.endswith("san") and w[:-3] in _FUSED_HUNDREDS:
        return _FUSED_HUNDREDS[w[:-3]] * 100
    return None


# Words that are numbers only in some contexts.
_NOT_NUMBER_BEFORE = {
    "kat": {"telefon", "telefòn", "kredi"},   # 'kat telefòn' = phone card
    "de": set(),
    "san": set(),
}


def _is_number_word(tokens: list[str], i: int) -> bool:
    w = tokens[i]
    if word_value(w) is None:
        return False
    nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
    if w in _NOT_NUMBER_BEFORE and nxt in _NOT_NUMBER_BEFORE[w]:
        return False
    # French 'de' between a unit and a product ('2 sak de diri') is a preposition.
    if w == "de" and i > 0 and (tokens[i - 1].isdigit() or tokens[i - 1] in UNIT_WORDS):
        return False
    # 'on' and 'un'/'une' are ambiguous in French; only treat them as 1 before a word.
    if w in ("on",) and not nxt:
        return False
    return True


def _run_value(words: list[str]) -> int:
    """Combine a run of number words: ['de', 'san', 'senkant'] -> 250; ['de', 'mil'] -> 2000."""
    total, current = 0, 0
    for w in words:
        v = word_value(w)
        assert v is not None
        if v == 1000:
            total += (current or 1) * 1000
            current = 0
        elif v == 100:
            current = (current or 1) * 100
        else:
            # 'katreven dis' = 90; 'swasant dis' = 70
            current += v
    return total + current


def words_to_digits(text: str) -> str:
    """'de diri karant goud' -> '2 diri 40 goud'. 'yon mamit edmi' -> '1 mamit +0.5'.

    The '+0.5' marker is resolved by the rules parser (half of a quantity, §9.5).
    Text must already be normalized with norm_word.
    """
    tokens = text.split()
    out: list[str] = []
    i = 0
    while i < len(tokens):
        if tokens[i].isdigit() and i + 1 < len(tokens) and tokens[i + 1] in THOUSAND and 0 < int(tokens[i]) < 1000:
            # '10 mil' = 10000, '2 mil senksan' = 2500: digits said or written before the word for a thousand.
            value, j = int(tokens[i]) * 1000, i + 2
            run = []
            while j < len(tokens) and _is_number_word(tokens, j) and word_value(tokens[j]) < 1000:
                run.append(tokens[j])
                j += 1
            if run and 100 <= _run_value(run) < 1000:        # 'senksan' belongs to it; 'de' starts the next thing
                value += _run_value(run)
            else:
                j = i + 2
            out.append(str(value))
            i = j
        elif _is_number_word(tokens, i):
            j = i
            run: list[str] = []
            while j < len(tokens) and _is_number_word(tokens, j):
                # Stop a run at a second small unit ('de twa' is two numbers in a list).
                if run and word_value(tokens[j]) is not None and word_value(tokens[j]) < 10 and word_value(run[-1]) < 10:
                    break
                run.append(tokens[j])
                j += 1
            out.append(str(_run_value(run)))
            i = j
        elif tokens[i] in HALF:
            out.append("+0.5")
            i += 1
        else:
            out.append(tokens[i])
            i += 1
    return " ".join(out)


# ---------------------------------------------------------------------------
# Units (§9.4)

UNIT_WORDS = {
    "mamit": "mamit", "marmit": "mamit", "marmite": "mamit",
    "ti mamit": "ti mamit",
    "liv": "lb", "lb": "lb", "lbs": "lb", "livre": "lb", "pound": "lb", "pounds": "lb",
    "sak": "sak", "sac": "sak", "sack": "sak", "bag": "sak",
    "galon": "galon", "gallon": "galon", "gal": "galon",
    "boutey": "boutey", "boutèy": "boutey", "bouteille": "boutey", "bottle": "boutey",
    "pake": "pake", "paquet": "pake", "pack": "pake", "pakè": "pake",
    "gode": "gode", "godet": "gode", "cup": "gode",
    "kes": "kes", "kès": "kes", "caisse": "kes", "case": "kes", "crate": "kes",
    "bwat": "bwat", "boite": "bwat", "box": "bwat", "douzen": "douzen", "douzèn": "douzen", "douzaine": "douzen", "dozen": "douzen",
    "unit": "unit", "inite": "unit", "pyes": "unit", "pye": "unit", "pièce": "unit",
    "kilo": "kilo", "kilogram": "kilo", "kg": "kilo",
}

# ---------------------------------------------------------------------------
# Currency (§9.6)

HTG_WORDS = {"goud", "g", "htg", "gourde", "gourdes", "gdes", "gde", "gd"}
HTD_WORDS = {"dola", "dola ayisyen", "$", "dol", "dola ayitien", "dola ayiti"}
USD_WORDS = {"us", "usd", "dola ameriken", "dola meriken", "us$", "dola vèt", "dola vet", "dollar", "dollars", "dola us"}


def currency_of(raw: str | None) -> str | None:
    """Map a currency word to HTG / HTD / USD, or None if absent or unknown."""
    if not raw:
        return None
    w = norm_word(raw).replace("  ", " ")
    words = w.replace("$", " $ ").split()
    if (w in USD_WORDS or "ameriken" in w or "meriken" in w or w.startswith("us")
            or any(x in ("us", "usd", "american", "americain", "americains") for x in words)):
        return "USD"
    if any(x in HTG_WORDS or x.startswith("goud") for x in words):
        return "HTG"
    if (w in HTD_WORDS or w.startswith("dola") or raw.strip() == "$" or "$" in words
            or any(x in ("ayisyen", "ayitien", "ayiti", "haitian", "haitien", "haitiens", "ht$", "htd", "ht") for x in words)):
        return "HTD"
    return None


def expand_thousands(text: str) -> str:
    """'100k' / '100K' / '2.5k' / '2,5k' -> thousands in digits. Not '5kg' or '5 k'."""
    def one(m: re.Match) -> str:
        v = float(m.group(1).replace(",", ".")) * 1000
        return str(int(v)) if v == int(v) else str(v)
    return re.sub(r"(?<![\w.,])(\d+(?:[.,]\d+)?)[kK](?![\w])", one, text)


# Currency words written stuck to the number: '$800ayisyen', '500goud', '20us'.
FUSED_CURRENCY = r"goud|gourdes|gourde|gdes|gde|gd|g|htg|htd|ht|dola|dolar|ayisyen|ayitien|ameriken|meriken|usd|us"


def currency_in_text(text: str) -> str | None:
    """The currency words a message itself uses around its amounts ('$400 ayisyen' -> '$ ayisyen'), or None.

    A safety net for when a parser drops the currency word: None when the message mixes goud with dollars.
    """
    n = re.sub(r"(\d)(" + FUSED_CURRENCY + r")\b", r"\1 \2", norm_word(expand_thousands(text)))
    if not re.search(r"\d", n):
        return None
    found = []
    for m in re.finditer(r"\$|\b(?:dola(?: ameriken| meriken| ayisyen| us)?|ayisyen|ameriken|meriken|usd|goud|gourdes?|htg|htd|ht)\b|"
                         r"(?<=\d)\s*us\b|\bus\s*(?=\$?\s*\d)", n):
        w = m.group(0).strip()
        if w and w not in found:
            found.append(w)
    if not found:
        return None
    joined = " ".join(found)
    kinds = {currency_of(w) for w in found} - {None}
    if "HTG" in kinds and len(kinds | {currency_of(joined)}) > 1:
        return None
    return joined if currency_of(joined) else None


_CURRENCY_ANSWER = re.compile(r"(?:(?:non|no|wi|ui|yes|oui|men|se|an|it s|its|in|en|c est|c etait|te|was|it was|i meant|mwen vle di) )*"
                              r"(?:(\d+(?: \d+)?) ?)?((?:us |haitian |american )?[a-z$]+(?: (?:ayisyen|ayitien|ameriken|meriken|us|haitiens?|americains?))?)")


def currency_answer(text: str) -> tuple[float | None, str] | None:
    """(amount or None, currency word) when the whole message only names a currency: "dola", "non, se dola", "60 US dollars"."""
    n = " ".join(re.sub(r"[^\w$ ]+", " ", norm_word(re.sub(r"(?<=\d)[,.](?=\d{3}\b)", "", text))).split())
    m = _CURRENCY_ANSWER.fullmatch(n)
    if not m or currency_of(m.group(2)) is None or (m.group(1) and " " in m.group(1)):
        return None
    return float(m.group(1)) if m.group(1) else None, m.group(2)


def to_htg(amount: float, currency: str, usd_rate: float) -> float:
    if currency == "HTD":
        return round(amount * 5, 2)
    if currency == "USD":
        return round(amount * usd_rate, 2)
    return round(amount, 2)


def resolve_currency(currency_raw: str | None, currency_default: str, dola_means: str | None) -> tuple[str, bool]:
    """Which currency an amount is in, and whether the one-time 'dola' check should be asked.

    Returns (currency, needs_dola_check).
    """
    cur = currency_of(currency_raw)
    if cur is None:
        return currency_default, False
    if cur == "HTD":
        if re.search(r"\b(ayisyen|ayitien|ayiti|haitian|haitien|haitiens|htd|ht)\b|ht\$", norm_word(currency_raw)):
            return "HTD", False                       # 'dola ayisyen', '$ ayisyen': said outright, nothing to guess
        if currency_default == "USD":
            return "USD", False
        if dola_means:
            return dola_means, False
        if currency_default == "HTD":
            return "HTD", False
        return "HTD", True  # assume Haitian dollars, ask once
    return cur, False


# ---------------------------------------------------------------------------
# Times


@dataclass
class ParsedTime:
    hour: int
    minute: int

    def as_time(self) -> time:
        return time(self.hour, self.minute)


def parse_clock(text: str, prefer_evening: bool = True) -> ParsedTime | None:
    """'7pm', '7è diswa', '19h', '19:30', '8 è', 'uit è', '7 PM' -> ParsedTime. None if no time found.

    With no am/pm word, hours 1-9 are read as evening when prefer_evening is set (a daily
    summary at "7è" means 19:00 for a trader); hours 1-6 are read as afternoon otherwise.
    """
    t = words_to_digits(re.sub(r"\s+", " ", re.sub(r"[^\w\s:]", " ", strip_accents(text.lower()))).strip())
    t = re.sub(r"\bmidi\b", "12h", t)
    m = re.search(r"\b(\d{1,2})\s*(?:[:he]\s*(\d{2}))?\s*(am|pm|e|h|ze|diswa|aswe|dimaten|maten|apremidi)?\b", t)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    suffix = (m.group(3) or "").strip()
    rest = t[m.end():]
    evening = suffix in ("pm", "diswa", "aswe", "apremidi") or bool(re.search(r"\b(diswa|aswe|pm|apremidi|soir|evening|night)\b", rest))
    morning = suffix in ("am", "dimaten", "maten") or bool(re.search(r"\b(dimaten|maten|am|matin|morning)\b", rest))
    if evening and hour < 12:
        hour += 12
    elif not morning and not evening and suffix != "h":
        if prefer_evening and 1 <= hour <= 9:
            hour += 12
        elif not prefer_evening and 1 <= hour <= 6:
            hour += 12
    if morning and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return ParsedTime(hour, minute)


def money(n: float | int | None) -> str:
    """Numbers as digits with thousands separators, no decimals for whole numbers (§18 copy rules)."""
    if n is None:
        return "?"
    n = float(n)
    if abs(n - round(n)) < 0.005:
        return f"{int(round(n)):,}"
    return f"{n:,.2f}"
