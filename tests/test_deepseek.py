"""The DeepSeek parser against a fake API (no network)."""
from __future__ import annotations

import json

import httpx
import pytest

from kane.parser import DeepSeekParser, ParseContext

SALE = {"type": "sale", "confidence": 0.95, "sales": [{"items": [{"product_raw": "diri", "quantity": 2}], "total_amount": 60}]}


def parser(*answers, finish="stop"):
    """Each answer: a dict (JSON output), a string (raw output) or an int (HTTP error)."""
    left, seen = list(answers), []

    def handle(request):
        seen.append(json.loads(request.content))
        a = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(a, int):
            return httpx.Response(a)
        return httpx.Response(200, json={
            "choices": [{"finish_reason": finish, "message": {"content": a if isinstance(a, str) else json.dumps(a)}}],
            "usage": {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 900, "completion_tokens": 100}})
    return DeepSeekParser(httpx.AsyncClient(transport=httpx.MockTransport(handle))), seen


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    async def sleep(_):
        pass
    monkeypatch.setattr("kane.parser.asyncio.sleep", sleep)


async def test_good_answer_uses_one_call():
    p, seen = parser(SALE)
    out = await p.parse("2 diri 60", ParseContext(known={"diri": "diri"}))
    assert out.result.sales[0].total_amount == 60 and out.result.parser == "deepseek-flash"
    assert len(seen) == 1 and seen[0]["response_format"] == {"type": "json_object"}
    assert (out.runs[0].input_tokens, out.runs[0].cache_read_tokens) == (100, 900) and out.runs[0].cost_usd > 0


async def test_invented_amount_is_dropped():
    p, _ = parser(SALE)
    out = await p.parse("2 diri", ParseContext(known={"diri": "diri"}))
    assert out.result.sales[0].total_amount is None


@pytest.mark.parametrize("bad", ["   ", {"type": "nonsense", "confidence": 1}, {**SALE, "confidence": 0.3}])
async def test_bad_or_unsure_answer_goes_to_the_stronger_model(bad):
    p, seen = parser(bad, SALE)
    out = await p.parse("2 diri 60", ParseContext(known={"diri": "diri"}))
    assert [b["model"] for b in seen] == ["deepseek-flash", "deepseek-v4-pro"] and out.result.confidence == 0.95


async def test_busy_api_is_retried_then_rules_take_over():
    p, seen = parser(503, SALE)
    assert not (await p.parse("2 diri 60", ParseContext(known={"diri": "diri"}))).llm_failed and len(seen) == 2
    p, seen = parser(503)
    out = await p.parse("2 diri 60", ParseContext(known={"diri": "diri"}))
    assert out.llm_failed and out.result.parser != "deepseek-flash" and len(seen) == 3


async def test_blank_chat_answer_is_asked_again_and_never_counts_as_off_topic():
    p, seen = parser("     ", {"topic": "greeting", "reply": "Pa gen pwoblèm!"})
    reply, topic, run = await p.chat("mèsi", [], 0)
    assert (reply, topic, len(seen)) == ("Pa gen pwoblèm!", "greeting", 2) and run.error is None
    p, seen = parser("     ")
    reply, topic, run = await p.chat("mèsi", [], 0)
    assert (reply, topic, len(seen)) == (None, None, 3) and run.error and run.output is None
