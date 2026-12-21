"""Money goes to the person the seller named (review finding 10). The same name is used as it is;
a name that is only close is asked about first; nothing is recorded on a guess."""
from __future__ import annotations

import pytest

from kane import catalog
from kane.db import fetchall, fetchval, transaction

pytestmark = pytest.mark.db


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


async def owed_by() -> dict[str, float]:
    async with transaction() as c:
        rows = await fetchall(c, """select c.name_raw, coalesce(sum(d.amount), 0) as bal from customers c
                                    left join debt_entries d on d.customer_id = c.id group by c.name_raw""")
    return {r["name_raw"]: float(r["bal"]) for r in rows}


async def owed_to() -> dict[str, float]:
    async with transaction() as c:
        rows = await fetchall(c, """select s.name_raw, coalesce(sum(e.amount), 0) as bal from suppliers s
                                    left join supplier_entries e on e.supplier_id = s.id group by s.name_raw""")
    return {r["name_raw"]: float(r["bal"]) for r in rows}


# --- customers ------------------------------------------------------------------------------------------

async def test_a_payment_under_a_close_name_is_asked_about_first(chat):
    """The review's case: only Jan is on record and the seller writes "Jak peye 50"."""
    await chat.send("Jan pran 2 diri 100 a kredi")
    r = await chat.say("Jak peye 50")
    assert r == catalog.t("customer_same", new="Jak", old="Jan")
    assert await owed_by() == {"Jan": 100.0}                           # nothing recorded on a guess
    r = await chat.say("wi")
    assert "Jan paid 50" in r and await owed_by() == {"Jan": 50.0}
    assert await qval("select count(*) from pending_prompts") == 0


async def test_a_no_leaves_the_other_customers_balance_alone(chat):
    await chat.send("Jan pran 2 diri 100 a kredi")
    await chat.say("Jak peye 50")
    assert await chat.say("non") == catalog.t("customer_unknown", customer="Jak")
    assert await owed_by() == {"Jan": 100.0}


async def test_a_new_message_instead_of_an_answer_records_no_payment(chat):
    await chat.send("Jan pran 2 diri 100 a kredi")
    await chat.say("Jak peye 50")
    await chat.say("1 lwil 40")
    assert await owed_by() == {"Jan": 100.0} and await qval("select count(*) from pending_prompts") == 0


@pytest.mark.parametrize("said", ["Jan peye 50", "jan peye 50", "JAN peye 50"])
async def test_the_same_name_needs_no_question(chat, said):
    await chat.send("Jan pran 2 diri 100 a kredi")
    assert "Jan paid 50" in await chat.say(said)
    assert await owed_by() == {"Jan": 50.0}


async def test_a_name_written_with_or_without_a_space_is_the_same_name(chat):
    await chat.send("Tipye pran 2 diri 100 a kredi")
    assert "Tipye paid 50" in await chat.say("Ti Pyè peye 50")
    assert await owed_by() == {"Tipye": 50.0}
    await chat.send("Ti Pye pran 1 lwil 40 a kredi")                   # and a new credit sale lands on the same person
    assert await owed_by() == {"Tipye": 90.0}


async def test_paying_everything_under_a_close_name_is_asked_about_too(chat):
    await chat.send("Jan pran 2 diri 100 a kredi")
    assert "Jak" in await chat.say("Jak peye tout")
    assert await owed_by() == {"Jan": 100.0}
    assert "owes you nothing" in await chat.say("wi") and await owed_by() == {"Jan": 0.0}


async def test_a_question_may_still_use_a_close_name(chat):
    """Looking is harmless, and the answer names who it is about."""
    await chat.send("Jan pran 2 diri 100 a kredi")
    r = await chat.say("konbyen Jann dwe m?")
    assert "Jan" in r and "100" in r


# --- suppliers ------------------------------------------------------------------------------------------

async def test_a_supplier_payment_under_a_close_name_is_asked_about_first(chat):
    await chat.send("m dwe Madan Jan 3000")
    r = await chat.say("m peye Madan Jak 2000")
    assert r == catalog.t("supplier_same", new="Madan Jak", old="Madan Jan")
    assert await owed_to() == {"Madan Jan": 3000.0}
    assert "Madan Jan" in await chat.say("wi")
    assert await owed_to() == {"Madan Jan": 1000.0}


async def test_a_no_records_it_under_the_name_she_gave(chat):
    await chat.send("m dwe Madan Jan 3000")
    await chat.say("m dwe Madan Jak 500")
    r = await chat.say("non")
    assert "Madan Jak" in r
    assert await owed_to() == {"Madan Jan": 3000.0, "Madan Jak": 500.0}


async def test_clearing_a_supplier_under_a_close_name_changes_nothing_on_a_no(chat):
    await chat.send("m dwe Madan Jan 3000")
    assert await chat.say("m fin peye Madan Jak") == catalog.t("supplier_same", new="Madan Jak", old="Madan Jan")
    assert await chat.say("non") == catalog.t("supplier_unknown", supplier="Madan Jak")
    assert await owed_to() == {"Madan Jan": 3000.0}


async def test_the_same_supplier_name_needs_no_question(chat):
    await chat.send("m dwe Madan Jan 3000")
    assert "Madan Jan" in await chat.say("m peye madan jan 2000")
    assert await owed_to() == {"Madan Jan": 1000.0}


async def test_a_purchase_from_a_close_name_makes_a_new_supplier_and_asks_if_they_are_one(chat):
    await chat.send("m dwe Madan Jan 3000")
    replies = await chat.send("m achte 2 sak diri 7000 nan men Madan Jak, m bay 4000")
    assert await owed_to() == {"Madan Jan": 3000.0, "Madan Jak": 3000.0}     # her words, not a guess
    same = catalog.t("supplier_same", new="Madan Jak", old="Madan Jan")
    assert same not in replies                                         # the sack-size question comes first
    assert same in await chat.send("25")                               # and this one right after its answer
    assert "Madan Jan" in await chat.say("wi")
    assert await owed_to() == {"Madan Jan": 6000.0}
    assert await qval("select count(*) from purchases p join suppliers s on s.id = p.supplier_id where s.name_raw = 'Madan Jan'") == 1
