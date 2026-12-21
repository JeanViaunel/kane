"""Chat answers say the same thing as the report page, and say when a figure is incomplete (review finding 18)."""
from __future__ import annotations

import pytest

from kane import catalog, questions, report
from kane.db import fetchone, transaction

pytestmark = pytest.mark.db


async def test_money_in_hand_counts_repaid_credit_in_chat_as_on_the_report_page(chat):
    await chat.say("2 diri 60")                                        # cash
    await chat.say("Jan pran 1 lwil 40 a kredi")                       # credit
    r = await chat.say("konbyen m fè jodi a?")
    assert "60 gourdes from cash sales" in r and "40 gourdes on credit" in r and "came into your hands" not in r
    await chat.say("Jan peye 30")
    r = await chat.say("konbyen m fè jodi a?")
    assert "Customers paid back 30 gourdes of credit" in r and "Money that came into your hands: 90 gourdes" in r
    # the report page works from the same figures
    async with transaction() as c:
        seller = await fetchone(c, "select * from sellers")
        start, end = questions.range_bounds(seller, "today")
        page = await report.figures(c, seller, start, end)
        said = await questions.totals(c, seller, "today")
    assert page["cash"] + page["paid"] == said["in_hand"] == 90 and page["paid"] == said["paid"] == 30


async def test_a_repayment_alone_is_not_answered_with_no_sales(chat):
    await chat.say("Jan pran 1 lwil 40 a kredi")
    from kane import clock
    clock.advance(days=1)
    await chat.say("Jan peye 40")
    r = await chat.say("konbyen m fè jodi a?")
    assert "Money that came into your hands: 40 gourdes" in r


async def test_a_product_sold_under_a_shared_total_gets_a_note_instead_of_a_low_figure(chat):
    await chat.say("2 diri 60")                                        # alone: its amount is known
    await chat.say("1 diri 1 lwil 100")                                # one total for two products
    r = await chat.say("konbyen diri m vann jodi a?")
    assert "3 diri" in r and "60 gourdes" in r
    assert catalog.t("answer_product_gap", n=1, product="diri") in r


async def test_no_note_when_every_amount_is_known(chat):
    await chat.say("2 diri 60")
    r = await chat.say("konbyen diri m vann jodi a?")
    assert "60 gourdes" in r and "alone is higher" not in r
