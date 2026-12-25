"""Kanè follows the thread: an open read-back is a draft the seller keeps talking to, and a cancel or a fix said
after a note finds the entry it means (review.py: interrupted, put_back; conversation._correction).

Until she types WI or NON, nothing she sends throws the read-back away."""
from __future__ import annotations

import re

import pytest

from kane import catalog, parser
from kane.parser import ParseOutcome, RunInfo
from kane.schema import Correction, ParseResult
from tests.test_review import NOTE, listen, owes, qval, saved  # noqa: F401  (listen is a fixture)

pytestmark = pytest.mark.db

TWO = "Jan pran 2 diri a kredi pou 60 goud. Mari pran 1 diri a kredi pou 30 goud"


# --- changing a line in her own words ------------------------------------------------------------------

@pytest.mark.parametrize("said", ["retire liy 2", "Retire 2", "2 retire", "liy 2 retire", "retire Jan", "Jan retire"])
async def test_a_line_is_removed_in_one_message(chat, said):
    await chat.say(NOTE)
    r = await chat.say(said)
    assert r.startswith(catalog.t("review_removed", n=2)) and "Jan took" not in r
    assert "2. Mari took on credit: 1 diri = 30 gourdes" in r and await saved() == (0, 0)
    await chat.say("wi")
    assert await saved() == (1, 1) and await owes("Jan") == 0 and await owes("Mari") == 30


@pytest.mark.parametrize("said", ["liy 2 se 90 goud", "2: 90 goud", "Jan se 90", "non, Jan se 90 goud", "Jan 90 goud"])
async def test_a_line_gets_a_new_amount_in_one_message(chat, said):
    await chat.say(NOTE)
    r = await chat.say(said)
    assert r.startswith(catalog.t("review_changed", n=2)) and "2. Jan took on credit: 2 diri = 90 gourdes" in r
    assert "3. Mari took on credit: 1 diri = 30 gourdes" in r and await saved() == (0, 0)
    await chat.say("wi")
    assert await owes("Jan") == 90 and await owes("Mari") == 30


@pytest.mark.parametrize("said", ["liy 2: Jan pran 3 diri a kredi pou 90 goud", "Jan pran 3 diri a kredi pou 90 goud",
                                  "non, Jan pran 3 diri a kredi pou 90 goud"])
async def test_an_entry_said_again_takes_the_place_of_its_line(chat, said):
    await chat.say(NOTE)
    r = await chat.say(said)
    assert r.startswith(catalog.t("review_changed", n=2)) and "2. Jan took on credit: 3 diri = 90 gourdes" in r
    assert "4." not in r and await saved() == (0, 0)
    await chat.say("wi")
    assert await saved() == (2, 1) and await owes("Jan") == 90


async def test_no_and_the_goods_again_corrects_the_line_that_has_them(chat):
    await chat.say(NOTE)
    r = await chat.say("non, 1 galon lwil 1500")
    assert r.startswith(catalog.t("review_changed", n=1))
    assert "1. Purchase: 1 galon lwil = 1,500 gourdes, from Madan Jak" in r and "4." not in r
    r = await chat.say("non, 3 diri 90")                                     # two lines have diri: not a guess, not a new line
    assert "I didn't understand that answer." in r and "4." not in r
    await chat.say("wi")
    assert await saved() == (2, 1) and float(await qval("select total_amount from purchases")) == 1500


# --- what else she says while the read-back is open ------------------------------------------------------

async def test_a_typed_note_with_several_entries_joins_the_open_read_back(chat):
    await chat.say(NOTE)
    r = await chat.say("Pòl pran 1 lwil a kredi pou 40 goud. Mari peye 30 goud")
    assert catalog.t("review_added", n=4) in r and catalog.t("review_added", n=5) in r
    assert "2. Jan took on credit: 2 diri = 60 gourdes" in r                # the first note is still there
    assert "4. Pòl took on credit: 1 lwil = 40 gourdes" in r and "5. Mari paid you 30 gourdes" in r
    assert await saved() == (0, 0)
    await chat.say("wi")
    assert await saved() == (3, 1) and await owes("Pòl") == 40 and await owes("Mari") == 0


async def test_a_second_voice_note_adds_to_the_first(chat, listen):
    await listen(chat, NOTE)
    r = await listen(chat, "Pòl pran yon lwil a kredi pou karant goud")
    assert r.startswith(catalog.t("review_added", n=4)) and "4. Pòl took on credit: 1 lwil = 40 gourdes" in r
    assert "1. Purchase: 1 galon lwil" in r and await saved() == (0, 0)
    await chat.say("wi")
    assert await saved() == (3, 1) and await owes("Pòl") == 40


async def test_a_question_is_answered_and_the_read_back_stays_open(chat):
    await chat.say(NOTE)
    r = await chat.say("konbyen m fè jodi a?")
    assert "no sales" in r                                                   # nothing is saved yet, and she is told so
    assert catalog.t("review_still_open") in r and "Reply YES to save them all" in r
    await chat.say("wi")
    assert await saved() == (2, 1)


async def test_words_kanè_cannot_read_get_the_question_again_not_a_new_start(chat):
    await chat.say(NOTE)
    r = await chat.say("xyzzy plòp")
    assert "I didn't understand that answer." in r and "2. Jan took on credit: 2 diri = 60 gourdes" in r
    assert await qval("select kind from pending_prompts") == "note_review"
    await chat.say("wi")
    assert await saved() == (2, 1)


async def test_a_thank_you_leaves_the_read_back_open_without_saying_it_again(chat):
    await chat.say(NOTE)
    r = await chat.say("mèsi")
    assert catalog.t("review_still_open") not in r
    assert await qval("select kind from pending_prompts") == "note_review"
    await chat.say("wi")
    assert await saved() == (2, 1)


async def test_a_question_opened_by_what_she_typed_is_asked_first_then_the_read_back_comes_back(chat):
    await chat.say(TWO)
    r = await chat.say("m achte 1 sak diri 3500")                           # saved at once; it asks about the sack
    assert "How many" in r and catalog.t("review_still_open") not in r
    assert await saved() == (0, 1)
    r = await chat.say("40")
    assert "1. Jan took on credit: 2 diri = 60 gourdes" in r                # the read-back is back, whole
    await chat.say("wi")
    assert await saved() == (2, 1) and await owes("Jan") == 60


async def test_cancel_it_with_several_lines_asks_which_and_keeps_them(chat):
    await chat.say(TWO)
    r = await chat.say("retire l")
    assert "I didn't understand that answer." in r and await qval("select kind from pending_prompts") == "note_review"
    assert await chat.send("non") == [catalog.t("review_cancelled")]


async def test_a_spoken_change_is_read_back_as_heard_and_applied_on_a_typed_yes(chat, listen):
    await chat.say(NOTE)
    assert await listen(chat, "Retire liy de.") == catalog.t("voice_readback", transcript="Retire liy de.")
    assert await qval("select kind from pending_prompts") == "voice_confirm"
    r = await chat.say("wi")
    assert r.startswith(catalog.t("review_removed", n=2)) and "Jan took" not in r
    await chat.say("wi")
    assert await saved() == (1, 1) and await owes("Jan") == 0


# --- a correction read by the model ----------------------------------------------------------------------

class Says:
    """A stand-in model: sees the context it was given and answers with one fixed reading."""

    def __init__(self, result: ParseResult):
        self.result, self.seen = result, []

    async def parse(self, text, ctx):
        self.seen.append(ctx)
        r = self.result.model_copy(deep=True)
        r.parser = "fake-model"
        return ParseOutcome(r, [RunInfo(parser="fake-model", prompt_version="t", output=r.model_dump())])


async def test_a_correction_from_the_model_changes_the_line_it_names(chat):
    await chat.say(NOTE)
    model = Says(ParseResult(type="correction", confidence=0.9, correction=Correction(
        action="edit", target="by_description", target_hint="Mari", new_total=50)))
    real = parser.get_parser()
    parser.set_parser(model)
    try:
        r = await chat.say("an reyalite ti Mari a se senkant li ye wi")
    finally:
        parser.set_parser(real)
    assert r.startswith(catalog.t("review_changed", n=3)) and "3. Mari took on credit: 1 diri = 50 gourdes" in r
    shown = model.seen[0].pending_question
    assert "2. Jan took on credit: 2 diri = 60 gourdes" in shown            # the model is shown the lines, not only the question
    await chat.say("wi")
    assert await owes("Mari") == 50 and await owes("Jan") == 60


async def test_the_model_sees_the_lines_behind_a_question_about_one_of_them(chat):
    await chat.say("Jan pran 2 diri a kredi. Mari pran 1 diri a kredi pou 30 goud")     # line 1 has no price: it is asked
    model = Says(ParseResult(type="other", confidence=0.9))
    real = parser.get_parser()
    parser.set_parser(model)
    try:
        await chat.say("m pa konnen sa pou m di w la non")
    finally:
        parser.set_parser(real)
    shown = model.seen[0].pending_question
    assert "2. Mari took on credit: 1 diri = 30 gourdes" in shown and "How much" in shown


# --- after the note is saved ----------------------------------------------------------------------------------

def _number_of(reply: str, name: str) -> str:
    return next(m.group(1) for line in reply.splitlines() if name in line and (m := re.match(r"\s*(\d+)\.", line)))


async def test_cancel_it_after_a_note_with_several_sales_asks_which_one(chat):
    await chat.say(TWO)
    await chat.say("wi")
    r = await chat.say("retire l")
    assert "That note has 2 sales" in r and "Jan" in r and "Mari" in r
    assert await qval("select count(*) from sale_events where status = 'voided'") == 0
    r = await chat.say(_number_of(r, "Jan"))
    assert "Cancelled ✓" in r and await owes("Jan") == 0 and await owes("Mari") == 30


async def test_cancel_the_last_one_still_cancels_without_a_question(chat):
    await chat.say(TWO)
    await chat.say("wi")
    assert "Cancelled ✓" in await chat.say("anile dènye a")
    assert await qval("select count(*) from sale_events where status = 'voided'") == 1


async def test_a_cancel_or_a_fix_that_names_the_customer_finds_her_sale(chat):
    await chat.say(TWO)
    await chat.say("wi")
    r = await chat.say("non, Jan se 90 goud")
    assert "Fixed ✓" in r and await owes("Jan") == 90 and await owes("Mari") == 30
    r = await chat.say("anile vant Mari a")
    assert "Cancelled ✓" in r and await owes("Mari") == 0 and await owes("Jan") == 90


async def test_a_debt_said_without_goods_is_a_debt_for_the_backup_reader_too(chat):
    """It was read as a cash sale of a product called "jan dwe"."""
    r = await chat.say("Jan dwe m 200 goud")
    assert "Jan owes 200 gourdes" in r and await owes("Jan") == 200
    assert await qval("select count(*) from sale_events where on_credit") == 1


async def test_no_it_is_70_fixes_the_last_sale_for_the_backup_reader_too(chat):
    """It was saved as the price of a product called "non"."""
    await chat.say("2 diri 60")
    r = await chat.say("non, se 70 goud")
    assert "Fixed ✓" in r and "70 gourdes" in r
    assert float(await qval("select total_amount from sale_events where status = 'active'")) == 70
    assert await qval("select count(*) from sale_events") == 1


async def test_no_it_is_70_to_a_read_back_of_one_entry_changes_its_amount(chat, listen):
    await listen(chat, "Mwen vann de mamit diri pou san goud.")
    r = await chat.say("non, se 70 goud")
    assert r == "I understood: Sale: 2 mamit diri = 70 gourdes. Is that right? Reply YES or NO."
    await chat.say("wi")
    assert float(await qval("select total_amount from sale_events")) == 70
