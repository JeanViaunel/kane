"""Scores a parser against the labelled sample set (tests/data/kreyol_samples.jsonl).

Used by tests/test_samples.py (rules parser, every test run) and scripts/eval_parser.py
(rules or the real Claude parser, run by hand before the pilot and weekly during it).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .normalize import norm_name, norm_word
from .schema import ParseResult

SAMPLES = Path(__file__).resolve().parent.parent / "tests" / "data" / "kreyol_samples.jsonl"


def load_samples(path: Path = SAMPLES) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _items(r: ParseResult) -> dict[str, float]:
    out: dict[str, float] = {}
    for s in r.sales:
        for it in s.items:
            key = norm_word(it.product_guess or it.product_raw)
            out[key] = out.get(key, 0) + it.quantity
    return out


def _total(r: ParseResult) -> float | None:
    vals = [s.total_amount if s.total_amount is not None else
            (sum(i.line_amount for i in s.items) if s.items and all(i.line_amount is not None for i in s.items) else None)
            for s in r.sales]
    if not vals or any(v is None for v in vals):
        return None
    return float(sum(vals))


def check(r: ParseResult | None, sample: dict) -> list[str]:
    """Returns the list of problems (empty = correct)."""
    if r is None:
        return ["no result"]
    want_type, g = sample["type"], sample["gold"]
    problems: list[str] = []
    if r.type != want_type:
        return [f"type {r.type} != {want_type}"]
    if want_type in ("sale", "debt", "return"):
        if "total" in g and _total(r) != float(g["total"]):
            problems.append(f"total {_total(r)} != {g['total']}")
        if "items" in g:
            got = _items(r)
            want = {norm_word(k): float(v) for k, v in g["items"].items()}
            if got != want:
                problems.append(f"items {got} != {want}")
        if "n_sales" in g and len(r.sales) != g["n_sales"]:
            problems.append(f"{len(r.sales)} sales != {g['n_sales']}")
        if g.get("on_credit") and not any(s.on_credit for s in r.sales):
            problems.append("not marked on credit")
        if g.get("customer"):
            names = {norm_name(s.customer_raw or "") for s in r.sales}
            if norm_name(g["customer"]) not in names:
                problems.append(f"customer {names} != {g['customer']}")
    elif want_type == "debt_payment":
        p = r.debt_payment
        if p is None or norm_name(p.customer_raw) != norm_name(g["customer"]):
            problems.append("wrong customer")
        elif "amount" in g and p.amount != float(g["amount"]):
            problems.append(f"amount {p.amount} != {g['amount']}")
        elif g.get("clears_all") and not p.clears_all:
            problems.append("clears_all missing")
    elif want_type == "question":
        q = r.question
        if q is None or q.intent != g["intent"]:
            problems.append(f"intent {q.intent if q else None} != {g['intent']}")
        elif "range" in g and q.range != g["range"]:
            problems.append(f"range {q.range} != {g['range']}")
    elif want_type == "settings":
        if r.settings is None or r.settings.action != g["action"]:
            problems.append(f"action {r.settings.action if r.settings else None} != {g['action']}")
    elif want_type == "price_statement":
        ps = r.price_statement[0] if r.price_statement else None
        if ps is None or norm_word(ps.product_raw) != norm_word(g["product"]) or ps.price != float(g["price"]):
            problems.append("wrong price statement")
    elif want_type == "correction":
        c = r.correction
        if c is None:
            problems.append("no correction")
        elif "new_total" in g and c.new_total != float(g["new_total"]):
            problems.append(f"new_total {c.new_total} != {g['new_total']}")
        elif "product_to" in g and norm_word(c.product_to or "") != norm_word(g["product_to"]):
            problems.append(f"product_to {c.product_to} != {g['product_to']}")
    return problems


@dataclass
class Report:
    n: int = 0
    type_ok: int = 0
    exact: int = 0
    failures: list[tuple[dict, list[str]]] = field(default_factory=list)

    def add(self, sample: dict, r: ParseResult | None) -> None:
        self.n += 1
        problems = check(r, sample)
        if r is not None and r.type == sample["type"]:
            self.type_ok += 1
        if not problems:
            self.exact += 1
        else:
            self.failures.append((sample, problems))

    def text(self) -> str:
        lines = [f"{self.n} messages: type right {self.type_ok}/{self.n} ({100*self.type_ok/self.n:.0f}%), "
                 f"fully right {self.exact}/{self.n} ({100*self.exact/self.n:.0f}%)"]
        for s, p in self.failures:
            lines.append(f"  #{s['id']:>2} {s['text']!r}: {'; '.join(p)}")
        return "\n".join(lines)
