"""Pure functions: no database."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from kane import export, whatsapp
from kane.normalize import norm_word, parse_clock, words_to_digits, resolve_currency
from kane.parser import ClaudeParser, ParseContext, post_validate
from kane.rules_parser import RulesParser
from kane.schema import ParseResult
from kane.seed import seed_lexicon

KNOWN = seed_lexicon()


def test_norm_word_strips_accents_and_case():
    assert norm_word("Dènye") == "denye"
    assert norm_word("LWIL") == "lwil"


@pytest.mark.parametrize("text,expected", [
    ("de diri ak yon lwil san goud", "2 diri ak 1 lwil 100 goud"),
    ("twa pen senkant goud", "3 pen 50 goud"),
])
def test_number_words(text, expected):
    assert words_to_digits(text) == expected


@pytest.mark.parametrize("text,h,m", [("7è", 19, 0), ("8è", 20, 0), ("7:30", 19, 30), ("6pm", 18, 0)])
def test_parse_clock_prefers_evening(text, h, m):
    t = parse_clock(text)
    assert t is not None and (t.hour, t.minute) == (h, m)


def test_dola_means_haitian_dollar_by_default():
    cur, ambiguous = resolve_currency("dola", "HTG", None)
    assert cur == "HTD" and ambiguous


def test_rules_parser_basic_sale():
    r = RulesParser(KNOWN).parse("2 diri 1 lwil 100")
    assert r.type == "sale" and r.confidence >= 0.85
    assert r.sales[0].total_amount == 100
    assert {i.product_guess for i in r.sales[0].items} == {"diri", "lwil"}


def test_rules_parser_never_invents_prices():
    r = RulesParser(KNOWN).parse("2 diri")
    assert r.sales[0].total_amount is None
    assert all(i.line_amount is None for i in r.sales[0].items)


def test_post_validate_drops_amount_not_in_message():
    r = ParseResult.model_validate({"type": "sale", "confidence": 0.95,
                                    "sales": [{"items": [{"product_raw": "diri", "quantity": 2}], "total_amount": 120}]})
    out = post_validate(r, "2 diri 60")
    assert out.sales[0].total_amount != 120 or out.confidence < 0.85


def test_webhook_signature():
    body = b'{"a":1}'
    sig = whatsapp.sign(body, "s3cret")
    assert whatsapp.verify_signature(body, sig, "s3cret")
    assert not whatsapp.verify_signature(body, sig, "other")
    assert not whatsapp.verify_signature(body, None, "s3cret")


def test_parse_payload_text_and_status():
    payload = {"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": "50937000001", "profile": {"name": "Mari"}}],
        "messages": [{"from": "50937000001", "id": "wamid.1", "timestamp": "1798128000", "type": "text",
                      "text": {"body": "2 diri 60"}}],
        "statuses": [{"id": "wamid.out1", "status": "delivered"}]}}]}]}
    msgs, statuses = whatsapp.parse_payload(payload)
    assert msgs[0].phone_e164 == "+50937000001" and msgs[0].text == "2 diri 60"
    assert statuses[0].status == "delivered"


def test_export_token_roundtrip_and_tamper():
    import uuid
    sid = uuid.uuid4()
    tok = export.make_token(sid)
    assert export.read_token(tok) == sid
    assert export.read_token(tok[:-2] + ("AA" if not tok.endswith("AA") else "BB")) is None
    assert export.read_token(export.make_token(sid, hours=-1)) is None


# --- Claude parser with a fake client (no network) -------------------------------------------

def _resp(data: dict | None, stop="end_turn"):
    content = [SimpleNamespace(type="text", text=json.dumps(data))] if data is not None else []
    return SimpleNamespace(stop_reason=stop, content=content,
                           usage=SimpleNamespace(input_tokens=900, output_tokens=80, cache_read_input_tokens=800,
                                                 cache_creation_input_tokens=0))


class FakeClient:
    def __init__(self, haiku, sonnet=None, fail=False):
        self.calls = []
        self.haiku, self.sonnet, self.fail = haiku, sonnet, fail
        outer = self

        class _Messages:
            async def create(self, **kw):
                outer.calls.append(("messages", kw))
                if outer.fail:
                    import anthropic, httpx
                    raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))
                return outer.haiku

        class _BetaMessages:
            async def create(self, **kw):
                outer.calls.append(("beta", kw))
                return outer.sonnet

        self.messages = _Messages()
        self.beta = SimpleNamespace(messages=_BetaMessages())


SALE = {"type": "sale", "confidence": 0.95,
        "sales": [{"items": [{"product_raw": "diri", "product_guess": "diri", "quantity": 2}], "total_amount": 60}]}


async def test_claude_parser_happy_path():
    fc = FakeClient(_resp(SALE))
    out = await ClaudeParser(client=fc, model="claude-haiku-5-5", escalation_model="claude-sonnet-5-5",
                             effort="low").parse("2 diri 60", ParseContext(known=KNOWN))
    assert out.result.type == "sale" and out.result.sales[0].total_amount == 60
    kind, kw = fc.calls[0]
    assert kind == "messages" and kw["model"] == "claude-haiku-5-5"
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in kw
    assert out.runs[0].cost_usd and out.runs[0].cost_usd < 0.001


async def test_claude_parser_escalates_on_refusal_with_server_fallbacks():
    fc = FakeClient(_resp(None, stop="refusal"), sonnet=_resp(SALE))
    out = await ClaudeParser(client=fc, model="claude-haiku-5-5", escalation_model="claude-sonnet-5-5",
                             effort="low").parse("2 diri 60", ParseContext(known=KNOWN))
    assert out.result is not None and out.result.sales[0].total_amount == 60
    kind, kw = fc.calls[1]
    assert kind == "beta" and kw["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in kw["betas"]


async def test_claude_parser_falls_back_to_rules_when_api_down():
    fc = FakeClient(None, fail=True)
    out = await ClaudeParser(client=fc, model="claude-haiku-5-5", escalation_model="claude-sonnet-5-5",
                             effort="low").parse("2 diri 1 lwil 100", ParseContext(known=KNOWN))
    assert out.llm_failed and out.result is not None and out.result.type == "sale"
    assert len(fc.calls) == 1      # no escalation call when the API itself is down


# --- rule-based confidence (review finding 17) -------------------------------------------------------

def _sale(items, total=None, confidence=0.95):
    return ParseResult(type="sale", confidence=confidence, sales=[{"items": items, "total_amount": total}])


@pytest.mark.parametrize("text,items,total,unsure", [
    ("2 diri 60", [{"product_raw": "diri", "quantity": 2}], 60, False),
    ("de mamit diri pou san goud", [{"product_raw": "diri", "quantity": 2, "unit": "mamit"}], 100, False),
    ("diri 60", [{"product_raw": "diri", "quantity": 1}], 60, False),                       # one is never "invented"
    ("mwatye mamit pwa 50", [{"product_raw": "pwa", "quantity": 0.5}], 50, False),
    ("yon douzèn ze 120", [{"product_raw": "ze", "quantity": 12}], 120, False),
    ("2 diri 60", [{"product_raw": "diri", "quantity": 20}], 60, True),                     # a quantity she did not write
    ("2 diri 60 1 lwil 40 total 100", [{"product_raw": "diri", "quantity": 2, "line_amount": 60},
                                       {"product_raw": "lwil", "quantity": 1, "line_amount": 40}], 100, False),
    ("2 diri 60 1 lwil 40 total 150", [{"product_raw": "diri", "quantity": 2, "line_amount": 60},
                                       {"product_raw": "lwil", "quantity": 1, "line_amount": 40}], 150, True)])   # does not add up
def test_a_confident_model_is_not_believed_when_the_reading_does_not_hold_together(text, items, total, unsure):
    from kane.parser import RULE_UNSURE, rule_score
    r = _sale(items, total)
    assert (rule_score(r, text) < 1) == unsure
    out = post_validate(r, text)
    assert out.confidence == (RULE_UNSURE if unsure else 0.95)          # the lower of the two scores


def test_the_rule_score_never_raises_a_low_model_score():
    assert post_validate(_sale([{"product_raw": "diri", "quantity": 2}], 60, confidence=0.4), "2 diri 60").confidence == 0.4


@pytest.mark.db
async def test_money_is_rounded_as_decimal_when_it_is_stored(db):
    """Review finding 25 asks for Decimal from parsing to storage. Amounts travel as floats, and what guards the
    stored value is this: Postgres turns a float into numeric(12,2) through its shortest decimal form and rounds
    half away from zero, so the classic float traps come out right. If that ever stops holding, this fails."""
    from kane.db import fetchval, transaction
    async with transaction() as c:
        for value, want in [(0.1 + 0.2, "0.30"), (2.675, "2.68"), (1.005, "1.01"), (60 * 1.15, "69.00"), (1234567.895, "1234567.90"),
                            (sum([0.1] * 10), "1.00"), (19.99 * 3, "59.97")]:
            assert str(await fetchval(c, "select %s::numeric(12,2)", (value,))) == want, value
