"""The seeded product lexicon, read straight from migrations/002_seed_products.sql (no database needed)."""
from __future__ import annotations

import re
from pathlib import Path

SQL = Path(__file__).resolve().parent.parent / "migrations" / "002_seed_products.sql"


def seed_lexicon() -> dict[str, str]:
    text = SQL.read_text(encoding="utf-8")
    alias_part = text.split("insert into product_aliases", 1)[1]
    out: dict[str, str] = {}
    for canonical, alias_norm, _raw in re.findall(r"\('([^']*)','([^']*)','([^']*)'\)", alias_part):
        out[alias_norm] = canonical
    return out
