"""Parser output: the JSON schema sent to Claude and the Pydantic models that validate it.

Based on spec Appendix A, adapted to what structured outputs accept: every object has
additionalProperties false and lists all its fields as required (nullable where optional),
and there are no numeric bounds (they are checked here after parsing instead).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

MESSAGE_TYPES = ["sale", "return", "correction", "void", "prompt_answer", "price_statement",
                 "debt", "debt_payment", "question", "settings", "help", "other"]
INTENTS = ["total_revenue", "sales_count", "top_products", "product_summary", "compare_periods", "best_day",
           "price_lookup", "list_flags", "recent_sales", "who_owes", "customer_balance", "credit_total",
           "reminder_draft", "explain_amount", "exchange_rate", "unknown"]
RANGES = ["today", "yesterday", "this_week", "last_week", "this_month", "last_month", "last_7_days", "all_time"]
SETTINGS_ACTIONS = ["summary_time", "currency", "export", "delete_all", "quiet", "keep", "stop", "start",
                    "training_on", "training_off", "language", "report"]


def _nullable(schema: dict) -> dict:
    return {"anyOf": [schema, {"type": "null"}]}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


S_STR_N = {"type": ["string", "null"]}
S_NUM_N = {"type": ["number", "null"]}

ITEM_SCHEMA = _obj({
    "product_raw": {"type": "string", "description": "Product word exactly as the seller wrote it."},
    "product_guess": {**S_STR_N, "description": "Canonical name from the known product list, or null."},
    "quantity": {"type": "number", "description": "Greater than 0. 'yon mamit edmi' = 1.5."},
    "unit": {**S_STR_N, "description": "mamit, ti mamit, lb, sak, galon, boutey, pake, gode, unit, or null."},
    "line_amount": {**S_NUM_N, "description": "Amount the seller said for this item only, or null. Never invent it."},
    "is_return": {"type": "boolean"},
    "bundle_size": {**S_NUM_N, "description": "For '3 pou 50': 3. Otherwise null."},
})

SALE_SCHEMA = _obj({
    "items": {"type": "array", "items": ITEM_SCHEMA},
    "total_amount": {**S_NUM_N, "description": "Total the seller said for this sale, or null. Never compute or invent it."},
    "currency_raw": {**S_STR_N, "description": "Currency word as written (goud, dola, US...), not converted."},
    "time_hint": {**S_STR_N, "description": "When it happened if the seller said so ('maten an', 'yè', 'a 3è'), else null."},
    "on_credit": {"type": "boolean"},
    "customer_raw": {**S_STR_N, "description": "Customer name for a credit sale, as written, else null."},
})

PARSE_SCHEMA = _obj({
    "type": {"type": "string", "enum": MESSAGE_TYPES},
    "confidence": {"type": "number", "description": "0 to 1. Lower it when unsure."},
    "sales": {"type": "array", "items": SALE_SCHEMA, "description": "One entry per separate sale. Empty if none."},
    "correction": _nullable(_obj({
        "action": {"type": "string", "enum": ["edit", "void"]},
        "target": {"type": "string", "enum": ["last", "by_time", "by_description"]},
        "target_hint": S_STR_N,
        "product_from": {**S_STR_N, "description": "Wrong product word, for 'it was oil, not rice' this is 'rice'."},
        "product_to": {**S_STR_N, "description": "Right product word, 'oil' in the example."},
        "new_items": {"type": "array", "items": ITEM_SCHEMA},
        "new_total": S_NUM_N,
        "currency_raw": {**S_STR_N, "description": "Currency word, only when the correction names one."},
    })),
    "prompt_answer": _nullable(_obj({
        "answer": {"type": "string", "enum": ["yes", "no", "skip", "value"]},
        "value_text": S_STR_N,
    })),
    "price_statement": {"type": "array", "items": _obj({
        "product_raw": {"type": "string"},
        "unit": S_STR_N,
        "price": {"type": "number"},
        "currency_raw": S_STR_N,
        "bundle_size": S_NUM_N,
    })},
    "debt_payment": _nullable(_obj({
        "customer_raw": {"type": "string"},
        "amount": S_NUM_N,
        "currency_raw": S_STR_N,
        "clears_all": {"type": "boolean", "description": "True for 'X peye tout' or 'X pa dwe m anyen ankò'."},
        "is_forgiven": {"type": "boolean", "description": "True when the seller cancels the debt without payment."},
    })),
    "question": _nullable(_obj({
        "intent": {"type": "string", "enum": INTENTS},
        "range": {"anyOf": [{"type": "string", "enum": RANGES}, {"type": "null"}]},
        "range_b": {"anyOf": [{"type": "string", "enum": RANGES}, {"type": "null"}]},
        "product_raw": S_STR_N,
        "customer_raw": S_STR_N,
        "metric": {"anyOf": [{"type": "string", "enum": ["qty", "revenue"]}, {"type": "null"}]},
        "n": {"type": ["integer", "null"]},
    })),
    "settings": _nullable(_obj({
        "action": {"type": "string", "enum": SETTINGS_ACTIONS},
        "value_text": S_STR_N,
    })),
    "clarification_needed": {**S_STR_N, "description": "ONE short question in Haitian Kreyòl if unsure, else null."},
})


# ---------------------------------------------------------------------------
# Validation models (post-validate, §9.1 step 4)


class Item(BaseModel):
    product_raw: str
    product_guess: str | None = None
    quantity: float
    unit: str | None = None
    line_amount: float | None = None
    is_return: bool = False
    bundle_size: float | None = None

    @field_validator("quantity")
    @classmethod
    def _qty(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("quantity must be > 0")
        return v

    @field_validator("line_amount", "bundle_size")
    @classmethod
    def _pos(cls, v: float | None) -> float | None:
        if v is not None and v <= 0:
            return None
        return v


class Sale(BaseModel):
    items: list[Item] = Field(default_factory=list)
    total_amount: float | None = None
    currency_raw: str | None = None
    time_hint: str | None = None
    on_credit: bool = False
    customer_raw: str | None = None

    @field_validator("total_amount")
    @classmethod
    def _pos(cls, v: float | None) -> float | None:
        if v is not None and v <= 0:
            return None
        return v


class Correction(BaseModel):
    action: Literal["edit", "void"] = "edit"
    target: Literal["last", "by_time", "by_description"] = "last"
    target_hint: str | None = None
    product_from: str | None = None
    product_to: str | None = None
    new_items: list[Item] = Field(default_factory=list)
    new_total: float | None = None
    currency_raw: str | None = None          # the currency word, when the correction names one


class PromptAnswer(BaseModel):
    answer: Literal["yes", "no", "skip", "value"]
    value_text: str | None = None


class PriceStatement(BaseModel):
    product_raw: str
    unit: str | None = None
    price: float
    currency_raw: str | None = None
    bundle_size: float | None = None


class DebtPayment(BaseModel):
    customer_raw: str
    amount: float | None = None
    currency_raw: str | None = None
    clears_all: bool = False
    is_forgiven: bool = False


class Question(BaseModel):
    intent: str = "unknown"
    range: str | None = None
    range_b: str | None = None
    product_raw: str | None = None
    customer_raw: str | None = None
    metric: str | None = None
    n: int | None = None


class Settings(BaseModel):
    action: str
    value_text: str | None = None


class ParseResult(BaseModel):
    type: str
    confidence: float
    sales: list[Sale] = Field(default_factory=list)
    correction: Correction | None = None
    prompt_answer: PromptAnswer | None = None
    price_statement: list[PriceStatement] = Field(default_factory=list)
    debt_payment: DebtPayment | None = None
    question: Question | None = None
    settings: Settings | None = None
    clarification_needed: str | None = None
    parser: str = "unknown"  # set by the parser that produced it (not part of the model output)

    @field_validator("type")
    @classmethod
    def _type(cls, v: str) -> str:
        if v not in MESSAGE_TYPES:
            raise ValueError(f"unknown type {v}")
        return v

    @field_validator("confidence")
    @classmethod
    def _conf(cls, v: float) -> float:
        return max(0.0, min(1.0, float(v)))
