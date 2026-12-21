"""Names and phone numbers stay out of what is sent to a model provider (spec §13.1, review finding 11).

Before a message, the recent chat and the open question go to the model, every name already in the seller's
notebook (her customers, her suppliers, her own name) is replaced by a stand-in such as Kliyan_A, and anything that
looks like a phone number by [telefon]. The model's answer comes back with the same stand-ins, which are put back
before anything is saved or said.

What this cannot hide: a name written for the first time. Nothing knows yet that it is a name; the model is what
finds that out. The privacy page says so.

MASK_NAMES=false turns the replacement off (the privacy page then says that names are sent as written).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# Stand-ins nobody types and a model copies as they are. The letters after the underscore tell them apart.
PREFIX = {"customer": "Kliyan", "supplier": "Founise", "seller": "Machann"}
_STAND_IN = re.compile(r"\b(Kliyan|Founise|Machann)_([A-Z]{1,3})\b", re.IGNORECASE)
PHONE = re.compile(r"(?<![\w.,])\+?\d{8,15}(?![\w]|[.,]\d)")
PHONE_STAND_IN = "[telefon]"
NOTE = ("Words like Kliyan_A, Founise_B and Machann_A stand for people's names. Treat each as a name and copy it "
        "exactly, underscore and letter included.")

# Names that are also everyday words ("ki jan" is "how"; Jan is also Jean). These are replaced only where they are
# written with a capital letter, as Kanè writes names in its own replies; in lower case they are left alone, because
# putting a stand-in where an ordinary word was would change what the sentence says.
EVERYDAY = frozenset("""jan ti la pa se ki li mwen ou nou yo sa an bon byen bel gwo piti kay moun mesi wi non oui yes no
    the and pou ak nan men tout bay peye dwe vann pran kredi manman papa madanm madan msye fre se pitit zanmi vwazen
    kliyan founise machann jodi denmen mache boss bos mis pe ma me de le les un une des lan nan sou pri lajan kob
    may mari rose roz lili blan nwa jon wouj gran granmoun tonton matant kouzen kouzin""".split())


def _fold(text: str) -> str:
    """Lower case, accents dropped, same length as the text: positions match the original."""
    return "".join((unicodedata.normalize("NFD", ch)[0] or ch).lower() for ch in text)


def _letters(n: int) -> str:
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


class Mask:
    """One seller's names and their stand-ins. The same name always gets the same stand-in within one Mask."""

    def __init__(self, names: list[tuple[str, str]] | None = None, product_words: set[str] | frozenset = frozenset(),
                 enabled: bool = True, strict: bool = False):
        """strict: replace a name that is also an everyday word wherever it stands, capital or not. For text that is
        stored for later use, where a stand-in too many costs nothing and a name left in does."""
        self.enabled = enabled
        self._real: dict[str, str] = {}                    # 'kliyan_a' -> 'Madan Jak'
        self._patterns: list[tuple[re.Pattern, str, bool]] = []   # (pattern over folded text, stand-in, capital needed)
        counts: dict[str, int] = {}
        seen: set[str] = set()
        entries = []
        for kind, name in names or []:
            name = " ".join((name or "").split())
            folded = _fold(name)
            if kind not in PREFIX or len(folded) < 3 or folded in seen or folded in product_words or not re.search(r"[a-z]", folded):
                continue
            seen.add(folded)
            stand_in = f"{PREFIX[kind]}_{_letters(counts.get(kind, 0))}"
            counts[kind] = counts.get(kind, 0) + 1
            self._real[stand_in.lower()] = name
            entries.append((folded, stand_in))
        for folded, stand_in in sorted(entries, key=lambda e: -len(e[0])):      # "madan jak" before "jak"
            words = [re.escape(w) for w in folded.split()]
            self._patterns.append((re.compile(r"(?<![a-z0-9_])" + r"\s*".join(words) + r"(?![a-z0-9_])"), stand_in,
                                   folded in EVERYDAY and not strict))

    def __bool__(self) -> bool:
        return self.enabled and bool(self._patterns)

    def hide(self, text: str | None) -> str | None:
        """The text with every known name and every phone number replaced."""
        if not self.enabled or not text:
            return text
        spans: list[tuple[int, int, str]] = []
        folded = _fold(text)
        if len(folded) == len(text):                        # always, for the scripts Kanè is written in
            taken = [False] * len(text)
            for pattern, stand_in, capital_needed in self._patterns:
                for m in pattern.finditer(folded):
                    a, b = m.span()
                    if any(taken[a:b]) or capital_needed and not text[a].isupper():
                        continue
                    taken[a:b] = [True] * (b - a)
                    spans.append((a, b, stand_in))
        for a, b, stand_in in sorted(spans, reverse=True):
            text = text[:a] + stand_in + text[b:]
        return PHONE.sub(PHONE_STAND_IN, text)

    def hide_all(self, value: Any) -> Any:
        """hide() on every string inside lists and dicts."""
        if isinstance(value, str):
            return self.hide(value)
        if isinstance(value, list):
            return [self.hide_all(v) for v in value]
        if isinstance(value, dict):
            return {k: self.hide_all(v) for k, v in value.items()}
        return value

    def show(self, text: str | None) -> str | None:
        """Stand-ins put back. A phone number that was hidden stays hidden: nothing downstream needs it."""
        if not text or not self._real:
            return text
        return _STAND_IN.sub(lambda m: self._real.get(m.group(0).lower(), m.group(0)), text)

    def show_all(self, value: Any) -> Any:
        """show() on every string inside lists and dicts (a parsed result, as plain data)."""
        if isinstance(value, str):
            return self.show(value)
        if isinstance(value, list):
            return [self.show_all(v) for v in value]
        if isinstance(value, dict):
            return {k: self.show_all(v) for k, v in value.items()}
        return value

    @property
    def note(self) -> str | None:
        return NOTE if self else None
