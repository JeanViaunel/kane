"""Message parser: Claude Haiku 5.5 with structured output (spec §9, §15.1), escalation, fallback.

Order for each message:
  1. Claude Haiku 5.5, effort low, JSON schema output (schema.PARSE_SCHEMA).
  2. If the output is invalid or confidence < 0.6: one retry with Claude Sonnet 5.5 (§15 "model routing").
  3. If the API fails: the rules parser (rules_parser.py). If that is not sure either, the caller
     stores the raw message and retries later (§19 "LLM provider down").

Every model call is returned as a RunInfo so the caller can store it in parse_runs (tokens,
latency, cost). The model never computes totals; it only reads what the seller wrote.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from .config import get_settings
from .rules_parser import RulesParser, _prep
from .schema import INTENTS, MESSAGE_TYPES, PARSE_SCHEMA, ParseResult

log = logging.getLogger("kane.parser")

PROMPT_VERSION = "p2-2026-12-18"

# USD per million tokens (Dec 2026 list prices; Haiku prices are for prompts up to 100K tokens).
PRICES = {
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "cache_read": 0.01, "cache_write": 0.125},
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "cache_read": 0.10, "cache_write": 2.50},
}


@dataclass
class ParseContext:
    pending_kind: str | None = None
    pending_question: str | None = None          # the exact question the seller is answering, if any
    seller_aliases: list[tuple[str, str]] = field(default_factory=list)   # (alias, canonical), seller's own
    price_book: list[tuple[str, float]] = field(default_factory=list)      # (product, price HTG)
    known: dict[str, str] = field(default_factory=dict)                    # alias_norm -> canonical (all)
    examples: list[tuple[str, dict]] = field(default_factory=list)         # similar confirmed examples (§9.1 step 2)


@dataclass
class RunInfo:
    parser: str
    prompt_version: str
    output: dict | None = None
    error: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    latency_ms: int | None = None
    cost_usd: float | None = None


@dataclass
class ParseOutcome:
    result: ParseResult | None          # None: nobody could parse it now; store raw and retry later
    runs: list[RunInfo]
    llm_failed: bool = False


# ---------------------------------------------------------------------------
# Prompt (Appendix B). The fixed part is cached; seller context and the message come after it.

SYSTEM_RULES = """You read short messages that small sellers in Haiti send to Kanè, their sales notebook on WhatsApp.
Messages are mostly in Haitian Creole (Kreyòl), sometimes French or English, often with spelling variations,
no accents, abbreviations and voice-note transcripts. Classify the message and extract what the seller said
into the JSON format you are given.

Rules:
1. Never invent a price or an amount the seller did not say. If no amount was said, use null.
2. Quantities: convert number words to digits (en/yon=1, de=2, twa=3, kat=4, senk=5, sis=6, sèt=7, uit=8, nèf=9,
   dis=10, ven=20, trant=30, karant=40, senkant=50, swasant=60, swasanndis=70, katreven=80, katrevendis=90,
   san=100, de san=200, san senkant=150, mil=1000). "edmi" or "mwatye" adds a half: "yon mamit edmi" = 1.5.
   If no quantity is said, quantity is 1.
3. Keep product_raw exactly as written. Put the canonical name in product_guess only if it is in the
   product list below or in the seller's own products; otherwise null.
4. Currency: copy the seller's word into currency_raw ("goud", "dola", "dola ameriken", "$", "US"). Do not convert.
   "dola" alone usually means Haitian dollars; still just copy the word.
5. If a pending question is shown, first decide whether this message answers it (type prompt_answer:
   yes / no / skip / value). A message that is clearly a new sale is a sale even if a question is pending.
6. If unsure, lower confidence and put ONE short question in Haitian Kreyòl in clarification_needed.
7. "a kredi", "pran ... a kredi" or "on credit" is a credit sale: type "debt", on_credit true, customer name in
   customer_raw. "X peye N" (X paid N) is debt_payment. "X peye tout" sets clears_all. "X pa dwe m anyen ankò"
   (X doesn't owe me anything any more) sets clears_all and is_forgiven.
8. "3 pou 50" is a bundle: quantity 3, line_amount 50, bundle_size 3.
9. A single amount after several items is the total of the sale ("2 diri 1 lwil 100": total 100, no line amounts).
   An amount right after one item belongs to that item ("2 diri 60 1 lwil 40": line amounts 60 and 40).
   Separate sales split by commas or new lines, each with its own amount, are separate entries in "sales".
10. Returns ("moun nan remèt yon diri", "customer brought back 1 rice") are type "return" with is_return true.
11. Corrections: "dènye a se te lwil, pa diri" (the last one was oil, not rice) is type "correction" with
    action "edit", target "last", product_from "diri", product_to "lwil". "anile dènye a" / "cancel the last
    sale" is type "void" with correction.action "void". "anile vant 3:30 la" uses target "by_time", target_hint "15:30".
12. A price the seller states for the future ("diri a 35 goud kounye a", "rice is 35 now") is price_statement.
13. Questions about the seller's own sales or credit are type "question" with an intent:
    total_revenue (how much did I make), sales_count, top_products (best sellers), product_summary (how much
    of one product), compare_periods, best_day, price_lookup, list_flags, recent_sales, who_owes ("kiyès ki dwe m",
    "KREDI"), customer_balance (how much does X owe), credit_total, reminder_draft ("voye rapèl pou Jan": a
    reminder message the seller can forward). range: today, yesterday, this_week, last_week, this_month,
    last_month, last_7_days, all_time. Use intent "unknown" for other questions about their business.
14. Settings: summary time ("chanje lè rezime a 8è" -> action summary_time, value_text "8è"), currency,
    export ("voye done m"), report ("RAPÒ", "rapò semèn", "rapò mwa pase", "rapò 15/12": a link to the sales
    report page; value_text is the seller's words after "rapò"), delete_all ("efase tout"), quiet / keep (reply policy), stop / start (messages),
    training_on / training_off.
15. "ede m" / "help" is type help. Anything that is not about the seller's sales, prices, credit or settings
    (greetings, chit-chat, news, general questions, requests for advice) is type "other". Do not answer it.
16. Confidence: 0.95 when everything is clear; 0.7 when one part is a guess; below 0.6 when you cannot tell
    what was sold or which number is the amount.
17. Stock the seller BOUGHT to resell ("m achte 1 sak diri 3500", "bought 2 gallons of oil 1200") is type
    "purchase": items, total_amount (what she paid for it), supplier_raw ("nan men Madan Jak", "kay Jo", "from X"),
    on_credit true when she did not pay it all, paid_now for the part she paid ("m bay 4000"). "X achte" with
    another person as subject is that customer buying from the seller (a sale), not a purchase.
18. Money the seller herself owes a supplier is type "supplier": "m dwe Madan Jak 3000" -> action debt;
    "m peye Madan Jak 2000" / "m bay Madan Jak 2000 sou 5000" -> action payment (of_total 5000);
    "m fin peye Madan Jak" -> action clear. "Jan bay 100 sou 300" (a customer paid 100 of a 300 debt) is
    debt_payment with amount 100 and of_total 300.
19. Sòl (sol, rotating savings group) is type "sol": joining or describing one ("m nan yon sòl 500 goud chak
    semèn, 10 moun, m se nimewo 4") -> setup with amount 500, frequency week, hands 10, my_turn 4; "m peye sòl"
    -> pay; "m touche sòl mwen" -> receive; "sòl mwen" / "konbyen m peye nan sòl" -> status; "sòl la fini" -> stop.
20. A day the market did not take place ("mache pa t fèt jodi a", "mache a fèmen yè paske lapli", "pa t gen
    mache") is type "market" action closed; "mache a te fèt" undoes it (action open).
21. Questions: profit ("konbyen benefis m fè", "pwofi semèn sa a"), who_i_owe ("ki moun m dwe", "who do I owe"),
    supplier_balance ("konbyen m dwe Madan Jak": supplier in customer_raw), cost_lookup ("konbyen m te achte
    diri", "what did I pay for rice": product_raw). Settings: loan_page ("FÈY PRÈ", "paj pou bank lan": a page of
    her records she can show a lender), loan_page_off ("FÈMEN FÈY PRÈ"), void_purchase ("anile dènye acha a").

Seeded products (canonical: aliases):
{lexicon}

Examples (message -> key fields):
"2 diri 1 lwil 100" -> sale, items diri x2 and lwil x1, total_amount 100
"de diri karant goud" -> sale, diri x2, total_amount 40, currency_raw "goud"
"2 diri 60, 1 lwil 40" -> two sales: diri x2 total 60; lwil x1 total 40
"3 pou 50 savon" -> sale, savon quantity 3, line_amount 50, bundle_size 3
"yon mamit edmi pwa 150" -> sale, pwa quantity 1.5 unit mamit, total_amount 150
"Jan pran 2 diri a kredi" -> debt, diri x2, on_credit true, customer_raw "Jan", total_amount null
"Madan Pòl peye 100 goud" -> debt_payment, customer_raw "Madan Pòl", amount 100
"kiyès ki dwe m?" -> question who_owes
"konbyen m fè semèn sa a?" -> question total_revenue, range this_week
"konbyen diri m vann jodi a" -> question product_summary, product_raw "diri", range today
"dènye a se te lwil, pa diri" -> correction edit last, product_from "diri", product_to "lwil"
"anile dènye a" -> void last
"moun nan remèt yon diri" -> return, diri x1 is_return true
"lwil la 250 goud kounye a" -> price_statement lwil 250
"bonjou, kijan ou ye?" -> other
"500 goud" -> sale with no items, total_amount 500
"2 100 diri" -> sale, confidence 0.5 (which number is the quantity?), clarification_needed set
"m achte 1 sak diri 3500" -> purchase, diri x1 unit sak, total_amount 3500
"m achte 2 sak diri 7000 nan men Madan Jak, m bay 4000" -> purchase, diri x2 sak, total 7000, supplier "Madan Jak", on_credit true, paid_now 4000
"m dwe Madan Jak 3000" -> supplier debt, supplier_raw "Madan Jak", amount 3000
"m peye Madan Jak 2000" -> supplier payment, amount 2000
"Jan bay 100 sou 300" -> debt_payment, customer_raw "Jan", amount 100, of_total 300
"m nan yon sol 500 chak semen, 10 moun, m se nimewo 4" -> sol setup, amount 500, frequency week, hands 10, my_turn 4
"m peye sol" -> sol pay, amount null
"mache pa t fet jodi a paske lapli" -> market closed, day_hint "jodi a", reason "lapli"
"konbyen benefis m fe semen sa a" -> question profit, range this_week
"ki moun m dwe" -> question who_i_owe
"FEY PRE" -> settings loan_page
"""


def build_lexicon(known: dict[str, str]) -> str:
    by_canon: dict[str, list[str]] = {}
    for alias, canon in known.items():
        by_canon.setdefault(canon, []).append(alias)
    lines = [f"- {c}: {', '.join(sorted(a for a in aliases if a != c))}" for c, aliases in sorted(by_canon.items())]
    return "\n".join(lines)


def seller_context_text(ctx: ParseContext) -> str:
    parts = []
    if ctx.seller_aliases:
        parts.append("Seller's own product words: " + "; ".join(f"{a} = {c}" for a, c in ctx.seller_aliases[:40]))
    if ctx.price_book:
        parts.append("Seller's current prices (gourdes): " + "; ".join(f"{p} {v:g}" for p, v in ctx.price_book[:40]))
    if ctx.examples:
        parts.append("Similar messages this seller confirmed:\n" + "\n".join(
            f'"{m}" -> {json.dumps(o, ensure_ascii=False)}' for m, o in ctx.examples[:5]))
    parts.append(f"Pending question: {ctx.pending_question or 'none'}")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Post-validation (§9.1 step 4)


def _numbers_in(text: str) -> set[float]:
    d = _prep(text)
    nums = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", d)}
    nums |= {n + 0.5 for n in list(nums)}
    return nums


def post_validate(result: ParseResult, text: str) -> ParseResult:
    """Drop any amount the seller did not write; lower confidence when that happens."""
    said = _numbers_in(text)

    def ok(v: float | None) -> bool:
        return v is None or any(abs(v - n) < 0.01 for n in said)

    dropped = False
    for s in result.sales:
        if not ok(s.total_amount):
            s.total_amount, dropped = None, True
        for it in s.items:
            if not ok(it.line_amount):
                it.line_amount, dropped = None, True
    for p in result.price_statement:
        if not ok(p.price):
            dropped = True
    result.price_statement = [p for p in result.price_statement if ok(p.price)]
    if result.debt_payment and not ok(result.debt_payment.amount):
        result.debt_payment.amount, dropped = None, True
    if result.debt_payment and not ok(result.debt_payment.of_total):
        result.debt_payment.of_total = None
    if result.purchase:
        pu = result.purchase
        if not ok(pu.total_amount):
            pu.total_amount, dropped = None, True
        if not ok(pu.paid_now):
            pu.paid_now, dropped = None, True
        for it in pu.items:
            if not ok(it.line_amount):
                it.line_amount, dropped = None, True
    if result.supplier:
        if not ok(result.supplier.amount):
            result.supplier.amount, dropped = None, True
        if not ok(result.supplier.of_total):
            result.supplier.of_total = None
    if result.sol:
        so = result.sol
        if not ok(so.amount):
            so.amount, dropped = None, True
        if so.hands is not None and (not ok(float(so.hands)) or not 2 <= so.hands <= 100):
            so.hands = None
        if so.my_turn is not None and (not ok(float(so.my_turn)) or so.my_turn < 1):
            so.my_turn = None
    if result.type == "purchase" and (result.purchase is None or not (result.purchase.items or result.purchase.total_amount)):
        result.confidence = min(result.confidence, 0.5)
    if result.correction and not ok(result.correction.new_total):
        result.correction.new_total, dropped = None, True
    if result.type in ("sale", "return", "debt") and not any(s.items or s.total_amount for s in result.sales):
        result.confidence = min(result.confidence, 0.5)
    if result.question and result.question.intent not in INTENTS:
        result.question.intent = "unknown"
    if dropped:
        result.confidence = min(result.confidence, 0.7)
    return result


# ---------------------------------------------------------------------------


class ClaudeParser:
    def __init__(self, client: Any | None = None, model: str | None = None, escalation_model: str | None = None,
                 effort: str | None = None):
        s = get_settings()
        self.model = model or s.parser_model
        self.escalation_model = escalation_model or s.parser_escalation_model
        self.effort = effort or s.parser_effort
        if client is None:
            import anthropic
            client = anthropic.AsyncAnthropic(api_key=s.anthropic_api_key or None, max_retries=2, timeout=25.0)
        self.client = client
        self._system_cache: dict[int, str] = {}

    def _system(self, known: dict[str, str]) -> str:
        key = hash(frozenset(known.items()))
        if key not in self._system_cache:
            self._system_cache = {key: SYSTEM_RULES.replace("{lexicon}", build_lexicon(known))}
        return self._system_cache[key]

    async def _call(self, model: str, text: str, ctx: ParseContext) -> tuple[ParseResult | None, RunInfo]:
        import anthropic
        run = RunInfo(parser=model, prompt_version=PROMPT_VERSION)
        kwargs: dict[str, Any] = dict(
            model=model,
            max_tokens=2048,
            system=[{"type": "text", "text": self._system(ctx.known), "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": f"{seller_context_text(ctx)}\n\nMessage: {text}"}],
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": PARSE_SCHEMA}},
        )
        t0 = time.monotonic()
        try:
            if model.startswith("claude-sonnet-5-5"):
                # Server-side fallback if the request is declined (refusal) on Sonnet 5.5.
                resp = await self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                                              fallbacks="default", **kwargs)
            else:
                resp = await self.client.messages.create(**kwargs)
        except anthropic.APIError as e:  # connection, rate limit, 5xx, 4xx: all handled the same here
            run.error = f"{type(e).__name__}: {str(e)[:300]}"
            run.latency_ms = int((time.monotonic() - t0) * 1000)
            log.warning("parser call failed: %s", run.error)
            return None, run
        run.latency_ms = int((time.monotonic() - t0) * 1000)
        u = resp.usage
        run.input_tokens = u.input_tokens
        run.output_tokens = u.output_tokens
        run.cache_read_tokens = getattr(u, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
        price = PRICES.get(model, PRICES["claude-sonnet-5-5"])
        run.cost_usd = round((u.input_tokens * price["in"] + u.output_tokens * price["out"]
                              + run.cache_read_tokens * price["cache_read"] + cache_write * price["cache_write"]) / 1e6, 6)
        if resp.stop_reason in ("refusal", "max_tokens"):
            run.error = f"stop_reason={resp.stop_reason}"
            return None, run
        text_block = next((b for b in resp.content if getattr(b, "type", None) == "text"), None)
        if text_block is None:
            run.error = "no text block"
            return None, run
        try:
            data = json.loads(text_block.text)
            run.output = data
            result = ParseResult.model_validate(data)
        except (json.JSONDecodeError, ValidationError) as e:
            run.error = f"invalid output: {str(e)[:300]}"
            return None, run
        result.parser = model
        return post_validate(result, text), run

    async def parse(self, text: str, ctx: ParseContext) -> ParseOutcome:
        runs: list[RunInfo] = []
        result, run = await self._call(self.model, text, ctx)
        runs.append(run)
        api_down = result is None and run.output is None and run.error is not None and not run.error.startswith(("stop_reason", "invalid"))
        if (result is None or result.confidence < 0.6) and not api_down and self.escalation_model:
            better, run2 = await self._call(self.escalation_model, text, ctx)
            runs.append(run2)
            if better is not None and (result is None or better.confidence >= result.confidence):
                result = better
        if result is not None:
            return ParseOutcome(result, runs)
        # Both models failed: rules parser (§19)
        rules = RulesParser(ctx.known).parse(text, ctx.pending_kind)
        runs.append(RunInfo(parser="rules", prompt_version=PROMPT_VERSION, output=rules.model_dump()))
        if rules.confidence >= 0.85 or rules.type in ("settings", "help", "prompt_answer"):
            return ParseOutcome(rules, runs, llm_failed=True)
        return ParseOutcome(None, runs, llm_failed=True)


class RulesOnlyParser:
    """PARSER_MODE=rules: local development and tests without an API key."""

    async def parse(self, text: str, ctx: ParseContext) -> ParseOutcome:
        r = RulesParser(ctx.known).parse(text, ctx.pending_kind)
        return ParseOutcome(r, [RunInfo(parser="rules", prompt_version=PROMPT_VERSION, output=r.model_dump())])


_parser: Any = None


def get_parser():
    global _parser
    if _parser is None:
        s = get_settings()
        if s.parser_mode == "claude" and s.anthropic_api_key:
            _parser = ClaudeParser()
        else:
            if s.parser_mode == "claude":
                log.warning("PARSER_MODE=claude but ANTHROPIC_API_KEY is empty: using the rules parser")
            _parser = RulesOnlyParser()
    return _parser


def set_parser(p) -> None:
    """Tests inject a fake parser here."""
    global _parser
    _parser = p


assert set(MESSAGE_TYPES) == set(PARSE_SCHEMA["properties"]["type"]["enum"])
