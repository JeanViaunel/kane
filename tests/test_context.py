"""The parser sees the recent chat, and amounts can be explained."""
from __future__ import annotations

import pytest

from kane import parser
from kane.parser import ParseContext, ParseOutcome, seller_context_text
from kane.normalize import currency_answer
from kane.schema import Correction, ParseResult, PromptAnswer, Question, Sale
from tests.conftest import Chat
from tests.test_flow import qval

pytestmark = pytest.mark.db


class Recorder:
    def __init__(self, result):
        self.result, self.ctx = result, None

    async def parse(self, text, ctx):
        self.ctx = ctx
        return ParseOutcome(self.result, [])


ASKS = ParseResult(type="question", confidence=0.95, question=Question(intent="explain_amount"))


async def test_parser_gets_recent_chat_without_links_or_the_new_message(chat):
    await chat.send("2 diri 60")
    await chat.send("VOYE DONE M")
    p = Recorder(ParseResult(type="other", confidence=0.9))
    parser.set_parser(p)
    await chat.send("e yè?")
    assert [who for who, _ in p.ctx.history[-2:]] == ["Seller", "Kanè"]
    text = seller_context_text(p.ctx)
    assert "Seller: 2 diri 60" in text and "[link]" in text and "/r/" not in text and "e yè?" not in text
    assert "Recent chat" not in seller_context_text(ParseContext())


async def test_chat_of_another_seller_is_never_included(chat):
    await chat.send("2 diri 60")
    other = Chat("+50937000002")
    await other.signup("Jan")
    p = Recorder(ParseResult(type="other", confidence=0.9))
    parser.set_parser(p)
    await other.send("e yè?")
    assert "2 diri 60" not in seller_context_text(p.ctx)


async def test_conversion_is_shown_and_explained(chat):
    assert "7,860 gourdes (60 US dollars × 131)" in await chat.say("2 diri 60 dola ameriken")
    await chat.send("1 lwil 40")
    parser.set_parser(Recorder(ASKS))
    r = await chat.say("how did you get 7,860?")
    assert "60 US dollars × 131" in r and "2 diri 60 dola ameriken" in r and "131 gourdes for 1" in r
    assert "40 gourdes" in await chat.say("where does that come from?")      # no number: the last sale
    assert "Your last sales" in await chat.say("how did you get 7900?")      # no such sale: show them all


async def test_no_conversion_shown_for_gourdes(chat):
    assert "×" not in await chat.say("2 diri 60 goud")


async def _unsure_debt(chat):
    """Alis's 60 on credit, recorded but asked about: what happened in the first real chat."""
    real = parser.get_parser()
    parser.set_parser(Recorder(ParseResult(type="debt", confidence=0.7, sales=[
        Sale(items=[], total_amount=60, on_credit=True, customer_raw="Alis")])))
    r = await chat.say("Alis dwe 60 anko")
    assert "Is that right?" in r
    parser.set_parser(real)


@pytest.mark.parametrize("answer,total", [("US dollars", 7860), ("non, se dola ameriken", 7860), ("Dola", 300), ("70 goud", 70)])
async def test_a_currency_answer_changes_the_amount_and_the_debt(chat, answer, total):
    await _unsure_debt(chat)
    r = await chat.say(answer)
    assert f"Fixed ✓ Now: {total:,} gourdes" in r and f"Alis owes {total:,} gourdes" in r and "Thanks ✓" not in r
    assert ("Haitian dollars (5 gourdes)?" in r) == (answer == "Dola")
    assert float(await qval("select total_amount from sale_events where status='active'")) == total
    assert float(await qval("select sum(amount) from debt_entries")) == total
    if answer == "Dola":
        await chat.send("non")
        assert float(await qval("select total_amount from sale_events")) == 7860
        assert float(await qval("select sum(amount) from debt_entries")) == 7860


async def test_an_answer_that_is_not_understood_is_never_thanked(chat):
    await _unsure_debt(chat)
    parser.set_parser(Recorder(ParseResult(type="prompt_answer", confidence=0.75,
                                           prompt_answer=PromptAnswer(answer="value", value_text="hmm"))))
    r = await chat.say("hmm petèt")
    assert "Reply YES" in r and "Thanks" not in r
    assert await qval("select kind from pending_prompts") == "clarify"


async def test_currency_correction_scales_line_amounts(chat):
    await chat.send("2 diri 60 1 lwil 40")
    parser.set_parser(Recorder(ParseResult(type="correction", confidence=0.95, correction=Correction(currency_raw="dola ameriken"))))
    assert "13,100 gourdes (100 US dollars × 131)" in await chat.say("se te dola ameriken")
    assert float(await qval("select sum(line_amount) from sale_items")) == 13100


def test_currency_answer():
    assert currency_answer("Dola") == (None, "dola")
    assert currency_answer("60 US dollars") == (60, "us dollars")
    assert currency_answer("1,250 goud")[0] == 1250
    for other in ["wi", "non", "2 diri 60 dola", "konbyen dola m fè?", "Jan", "60"]:
        assert currency_answer(other) is None, other
