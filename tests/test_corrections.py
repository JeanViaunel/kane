"""Cancelling or fixing a sale named by its time or by what was sold (review finding 3).
The sale the seller names is the one that changes, or Kanè asks. It never falls back to another sale."""
from __future__ import annotations

import datetime as dt

import pytest

from kane import catalog, clock, ledger, parser
from kane.db import fetchall, fetchval, transaction
from kane.parser import ParseOutcome, RunInfo
from kane.rules_parser import RulesParser, time_hint
from kane.schema import Correction, ParseResult


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


async def sales() -> dict[str, str]:
    """product -> status, for sales with one item."""
    async with transaction() as c:
        rows = await fetchall(c, """select i.product_norm, e.status from sale_events e
                                    join sale_items i on i.sale_event_id = e.id order by e.occurred_at""")
    return {r["product_norm"]: r["status"] for r in rows}


# --- the words ------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,hint", [
    ("anile vant 3:30 la", "3:30"), ("anile vant 3è30 la", "3:30"), ("anile vant 3h30", "3:30"),
    ("anile vant 15:30 la", "15:30"), ("cancel the 10:10 sale", "10:10"), ("efase vant 9:05 la", "9:05"),
    ("anile vant 3è a", "3:00"), ("anile vant 10h la", "10:00"), ("annule la vente de 14h15", "14:15"),
    ("anile vant 3:30 diswa a", "15:30"), ("cancel the 9:15 am sale", "09:15"), ("anile vant 12:05 la", "12:05")])
def test_rules_parser_keeps_the_minutes(text, hint):
    r = RulesParser({}).parse(text)
    assert r.type == "void" and r.correction.target == "by_time" and r.correction.target_hint == hint


@pytest.mark.parametrize("text", ["anile 2 diri", "anile vant diri a", "anile vant 2 diri 60 la", "anile vant 100 goud la",
                                  "anile dènye a", "cancel sale 7.50", "2 diri 60"])
def test_a_quantity_or_an_amount_is_not_a_time(text):
    assert time_hint(text) is None
    r = RulesParser({}).parse(text)
    assert not (r.correction and r.correction.target == "by_time")


@pytest.mark.parametrize("hint,hours,minute", [
    ("15:30", [15], 30), ("3:30", [3, 15], 30), ("03:30", [3], 30), ("10:10", [10, 22], 10), ("12:05", [12, 0], 5),
    ("0:15", [0], 15), ("3:30 pm", [15], 30), ("9è", [9, 21], 0), ("21h05", [21], 5)])
def test_hours_of_hint(hint, hours, minute):
    assert ledger.hours_of_hint(hint) == (hours, minute)


@pytest.mark.parametrize("hint", [None, "", "the big one", "25:00", "3:75"])
def test_hours_of_hint_refuses_what_is_not_a_time(hint):
    assert ledger.hours_of_hint(hint) is None


# --- the ledger -----------------------------------------------------------------------------------

@pytest.mark.db
async def test_cancel_by_time_cancels_that_sale_not_the_latest(chat):
    """The review's case: sales at 10:10 and 10:12, the seller cancels the 10:10 one."""
    await chat.send("2 diri 60")           # 10:10 in Haiti
    await chat.send("1 lwil 40")           # 10:12
    r = await chat.say("anile vant 10:10 la")
    assert "Cancelled ✓" in r and "diri" in r
    assert await sales() == {"diri": "voided", "lwil": "active"}


@pytest.mark.db
async def test_cancel_by_time_with_no_sale_at_that_time_changes_nothing(chat):
    await chat.send("2 diri 60")
    await chat.send("1 lwil 40")
    assert await chat.say("anile vant 8:45 la") == catalog.t("sale_time_none", time="8:45")
    assert await sales() == {"diri": "active", "lwil": "active"}
    assert await qval("select count(*) from pending_prompts") == 0


@pytest.mark.db
async def test_a_sale_a_few_minutes_off_is_found_when_it_is_the_only_one(chat):
    await chat.send("2 diri 60")           # 10:10
    clock.advance(minutes=30)
    await chat.send("1 lwil 40")           # 10:42
    assert "Cancelled ✓" in await chat.say("anile vant 10:45 la")
    assert await sales() == {"diri": "active", "lwil": "voided"}


@pytest.mark.db
async def test_an_afternoon_sale_is_found_from_a_twelve_hour_time(chat):
    clock.set_now(dt.datetime(2026, 12, 24, 20, 30, tzinfo=dt.timezone.utc))     # 15:30 in Haiti
    await chat.send("2 diri 60")
    clock.advance(minutes=20)
    await chat.send("1 lwil 40")           # 15:52
    assert "Cancelled ✓" in await chat.say("anile vant 3:30 la")
    assert await sales() == {"diri": "voided", "lwil": "active"}


@pytest.mark.db
async def test_two_sales_at_the_same_time_are_asked_about_and_the_number_picks_one(chat):
    chat.step = 0
    await chat.send("2 diri 60")           # both at 10:10
    await chat.send("1 lwil 40")
    chat.step = 2
    q = await chat.say("anile vant 10:10 la")
    assert "I found 2 sales" in q and "1. 10:10  2 diri" in q and "2. 10:10  1 lwil" in q
    assert await sales() == {"diri": "active", "lwil": "active"}          # nothing yet
    r = await chat.say("2")                # "2" alone would read as "no": here it is the second sale
    assert "Cancelled ✓" in r and "lwil" in r
    assert await sales() == {"diri": "active", "lwil": "voided"}
    assert await qval("select count(*) from pending_prompts") == 0


@pytest.mark.db
async def test_a_number_that_is_not_a_choice_cancels_nothing(chat):
    chat.step = 0
    await chat.send("2 diri 60")
    await chat.send("1 lwil 40")
    await chat.say("anile vant 10:10 la")
    await chat.say("7")
    assert await sales() == {"diri": "active", "lwil": "active"}


@pytest.mark.db
async def test_yesterdays_sale_is_found_when_today_has_none_at_that_time(chat):
    await chat.send("2 diri 60")           # 10:10 on the 24th
    clock.set_now(dt.datetime(2026, 12, 25, 14, 0, tzinfo=dt.timezone.utc))      # 09:00 on the 25th
    await chat.send("1 lwil 40")
    assert "diri" in await chat.say("anile vant 10:10 la")
    assert await sales() == {"diri": "voided", "lwil": "active"}


class Model:
    def __init__(self, result: ParseResult):
        self.result = result

    async def parse(self, text, ctx):
        return ParseOutcome(self.result, [RunInfo(parser="fake-model", prompt_version="t", output=self.result.model_dump())])


@pytest.mark.db
async def test_the_model_path_uses_the_time_too(chat):
    """Prompt rule 11: "anile vant 3:30 la" comes back as target by_time, hint "15:30"."""
    clock.set_now(dt.datetime(2026, 12, 24, 20, 30, tzinfo=dt.timezone.utc))     # 15:30 in Haiti
    await chat.send("2 diri 60")
    clock.advance(minutes=20)
    await chat.send("1 lwil 40")
    parser.set_parser(Model(ParseResult(type="void", confidence=0.95, correction=Correction(
        action="void", target="by_time", target_hint="15:30"))))
    assert "diri" in await chat.say("retire vant twazè edmi an")
    assert await sales() == {"diri": "voided", "lwil": "active"}


@pytest.mark.db
async def test_an_edit_by_time_changes_that_sale(chat):
    await chat.send("2 diri 60")           # 10:10
    await chat.send("1 lwil 40")           # 10:12
    parser.set_parser(Model(ParseResult(type="correction", confidence=0.95, correction=Correction(
        action="edit", target="by_time", target_hint="10:10", new_total=80))))
    r = await chat.say("vant 10:10 la se te 80")
    assert "Fixed ✓" in r and "80" in r
    async with transaction() as c:
        rows = await fetchall(c, """select i.product_norm, e.total_amount from sale_events e
                                    join sale_items i on i.sale_event_id = e.id""")
    assert {r["product_norm"]: float(r["total_amount"]) for r in rows} == {"diri": 80.0, "lwil": 40.0}


@pytest.mark.db
async def test_find_target_never_takes_a_time(chat):
    await chat.send("2 diri 60")
    async with transaction() as c:
        seller = await fetchval(c, "select id from sellers")
        with pytest.raises(ValueError):
            await ledger.find_target(c, seller, "by_time", "10:10")


@pytest.mark.db
async def test_cancel_by_description_with_no_such_sale_cancels_nothing(chat):
    await chat.send("2 diri 60")
    await chat.send("1 lwil 40")
    assert await chat.say("anile vant pwa a") == catalog.t("nothing_to_fix")
    assert await sales() == {"diri": "active", "lwil": "active"}
    assert "diri" in await chat.say("anile vant diri a")
    assert await sales() == {"diri": "voided", "lwil": "active"}


@pytest.mark.parametrize("said", ["anile dènye vant lan", "anile dènye vant la", "efase dènye vant lan", "cancel the last sale"])
def test_cancel_the_last_sale_is_a_cancel_not_a_question(said):
    """It was read as "show my last sales", so the seller got a list and the sale stayed."""
    r = RulesParser({}).parse(said, None)
    assert r.type == "void" and r.correction.target == "last"


def test_asking_for_the_last_sales_is_still_a_question():
    r = RulesParser({}).parse("denye vant yo", None)
    assert r.type == "question" and r.question.intent == "recent_sales"


@pytest.mark.parametrize("said", ["wi efase", "WI EFASE", "yes delete", "oui effacer"])
def test_the_last_words_of_delete_everything_never_cancel_a_sale(said):
    """Outside the delete flow these were read as "cancel the sale called wi"."""
    assert RulesParser({}).parse(said, None).type not in ("void", "correction")
