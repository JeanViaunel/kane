"""The six seller tools, end to end through the chat: profit per sack, sòl, supplier debts,
price memory, the loan record page and market-closed days."""
from __future__ import annotations

import datetime as dt
import html
import re

import pytest
from httpx import ASGITransport, AsyncClient

from kane import catalog, clock, summary, tools_flow
from kane.db import fetchone, fetchval, transaction
from tests.conftest import START, Chat
from tests.test_language import _assert_kreyol

pytestmark = pytest.mark.db


async def _get(path: str):
    from kane.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as h:
        return await h.get(path)


def _text(page: str) -> str:
    page = re.sub(r"<style>.*?</style>", " ", page, flags=re.S)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page)))


def _url(reply: str, part: str) -> str:
    url = next(w for w in reply.split() if part in w)
    return url.split("localhost:8000", 1)[1]


async def _seller(phone: str = "+50937000001") -> dict:
    async with transaction() as conn:
        return await fetchone(conn, "select * from sellers where phone_e164=%s", (phone,))


# ---------------------------------------------------------------------------
# 1. Profit per sack

async def test_purchase_conversion_and_profit(chat):
    assert "2 mamit diri = 100 gourdes" in await chat.say("2 mamit diri 100")
    r = await chat.say("m achte 1 sak diri 1600")
    assert "Purchase saved ✓ 1 sak diri = 1,600 gourdes" in r
    assert "How many mamit of diri are in one sack?" in r
    r = await chat.say("40")
    assert "1 sack of diri = 40 mamit" in r and "40 gourdes" in r
    r = await chat.say("konbyen benefis jodi a")
    assert "20 gourdes profit on 100 gourdes of sales (20%)" in r

    # The factor is remembered: the next sack asks nothing.
    r = await chat.say("m achte 1 sak diri 1600")
    assert "How many mamit" not in r
    r = await chat.say("benefis semen sa")
    assert "20 gourdes profit" in r


async def test_profit_says_which_sales_have_no_cost(chat):
    await chat.say("2 mamit diri 100")
    await chat.say("1 lwil 40")
    await chat.say("m achte 1 sak diri 1600")
    await chat.say("40")
    r = await chat.say("benefis jodi a")
    assert "20 gourdes profit on 100 gourdes" in r
    assert "aren't counted" in r and "lwil" in r


async def test_profit_before_any_purchase(chat):
    await chat.say("2 diri 100")
    r = await chat.say("benefis jodi a")
    assert "send me what you buy" in r


async def test_void_last_purchase(chat):
    assert "haven't logged any purchases" in await chat.say("anile denye acha a")
    await chat.say("m achte 1 sak diri 2000 m bay 1000 nan men Madan Jak")
    r = await chat.say("anile denye acha a")
    assert "cancelled the last purchase" in r and "2,000" in r
    assert "You owe Madan Jak nothing" in r
    assert catalog.CATALOG["who_i_owe_none"][1] in await chat.say("ki moun m dwe")


# ---------------------------------------------------------------------------
# 2. Price memory on restock

async def test_price_memory_and_suggested_price(chat):
    await chat.say("pri diri a se 50")
    await chat.say("m achte 1 sak diri 1600")
    await chat.say("40")
    clock.advance(days=3)
    r = await chat.say("m achte 1 sak diri 2000")
    assert "2,000 gourdes per sack, up 25% since 24 Dec (1,600)" in r
    assert "Each mamit of diri costs you 50 gourdes" in r
    assert "sell the mamit of diri at 65" in r          # 50 × 2000 / 1600 = 62.5, rounded up to 5
    r = await chat.say("konbyen m te achte diri")
    assert "2,000" in r and "1,600" in r


async def test_price_down_is_said_too(chat):
    await chat.say("m achte 1 sak diri 2000")
    await chat.say("40")
    r = await chat.say("m achte 1 sak diri 1800")
    assert "down 10%" in r


# ---------------------------------------------------------------------------
# 3. Supplier debts, part payments both ways

async def test_supplier_debt_and_part_payments(chat):
    r = await chat.say("m achte 1 sak diri 2000 m bay 1000 nan men Madan Jak")
    assert "You now owe Madan Jak 1,000 gourdes" in r
    r = await chat.say("m dwe Madan Jak 500")
    assert "Total you owe them: 1,500" in r
    r = await chat.say("m bay Madan Jak 500")
    assert "You still owe 1,000" in r
    r = await chat.say("ki moun m dwe")
    assert "Madan Jak: 1,000 gourdes" in r
    assert "1,000" in await chat.say("konbyen m dwe Madan Jak")
    r = await chat.say("m bay Madan Jak 1200")
    assert "200 gourdes paid ahead" in r
    r = await chat.say("m fin peye Madan Jak")
    assert "owe Madan Jak nothing" in r


async def test_supplier_payment_of_total(chat):
    r = await chat.say("m peye Madan Jak 500 sou 1500")
    assert "You still owe 1,000" in r
    assert "1,000" in await chat.say("konbyen m dwe Madan Jak")


async def test_customer_payment_of_total(chat):
    await chat.say("Jan pran 2 diri a kredi 100")
    r = await chat.say("Jan peye 500 sou 1000")
    assert "Jan still owes 500 gourdes" in r
    assert "Jan: 500 gourdes" in await chat.say("kiyes ki dwe m")


async def test_customer_is_not_a_supplier(chat):
    await chat.say("Jan pran 2 diri a kredi 100")
    r = await chat.say("konbyen m dwe Jan")
    assert "Jan owes you" in r or "owes you 100" in r


async def _last_purchase() -> dict:
    async with transaction() as conn:
        return await fetchone(conn, "select * from purchases order by created_at desc limit 1")


async def test_split_messages_link_purchase_to_debt(chat):
    # One purchase told in three messages: the debt, the goods "from him", then the day.
    r = await chat.say("Mw dwe Tipye $400 ayisyen")
    assert "you owe Tipye 2,000 gourdes (400 Haitian dollars)" in r
    r = await chat.say("Mw t achete yon kes let nan menl")
    assert "from Tipye" in r and "Menl" not in r
    assert "Is the 2,000 gourdes you owe Tipye for this purchase" in r
    r = await chat.say("samdi pase")
    assert "I dated the purchase" in r and "Saturday 19 December 2026" in r
    assert "Is the 2,000 gourdes you owe Tipye for this purchase" in r      # asked again, not "Thanks"
    r = await chat.say("wi")
    assert "on credit from Tipye" in r and "Total you owe them: 2,000 gourdes" in r   # no second debt
    pur = await _last_purchase()
    assert float(pur["total_amount"]) == 2000 and pur["on_credit"]
    assert pur["occurred_at"].astimezone(dt.timezone(dt.timedelta(hours=-5))).date() == dt.date(2026, 12, 19)
    assert "Tipye: 2,000 gourdes" in await chat.say("ki moun m dwe")
    # Cancelling the purchase leaves the debt she declared on its own.
    await chat.say("anile denye acha a")
    assert "Tipye: 2,000 gourdes" in await chat.say("ki moun m dwe")


async def test_split_messages_not_linked(chat):
    await chat.say("m dwe Tipye 500")
    r = await chat.say("m achte 1 kes let nan men l")
    assert "Is the 500 gourdes you owe Tipye" in r
    r = await chat.say("non")
    assert "those are separate" in r
    r = await chat.say("m peye 1,500")
    assert "1,500 gourdes" in r
    assert "Tipye: 500 gourdes" in await chat.say("ki moun m dwe")


async def test_real_chat_18_dec(chat):
    # The owner's own messages, word for word.
    r = await chat.say("Mw dwe Tipye $800ayisyen")
    assert "you owe Tipye 4,000 gourdes (800 Haitian dollars)" in r
    r = await chat.say("Mw t achete yon kes let nan menl")
    assert "Is the 4,000 gourdes you owe Tipye for this purchase" in r
    r = await chat.say("Samdi pase an sa pase")
    assert "Thanks" not in r and "I dated the purchase" in r
    assert "Is the 4,000 gourdes you owe Tipye for this purchase" in r


async def test_unanswered_price_is_asked_again_once(chat):
    r = await chat.say("m achte 1 kes let")
    assert "How much did you pay for it?" in r
    r = await chat.say("m achte 1 sak diri")            # a new purchase before answering
    assert "How much did you pay for it?" in r
    r = await chat.say("1500")
    assert "1 sak diri = 1,500 gourdes" in r and "How many mamit" in r   # one question at a time
    r = await chat.say("40")
    assert "You haven't told me the price of the 1 kes" in r and "you bought today" in r
    r = await chat.say("800")
    assert "= 800 gourdes" in r and "haven't told me" not in r
    async with transaction() as conn:
        assert await fetchval(conn, "select count(*) from purchases where total_amount is null") == 0


async def test_unanswered_price_is_not_asked_forever(chat):
    await chat.say("m achte 1 kes let")
    await chat.say("m achte 1 sak diri")
    await chat.say("1500")
    r = await chat.say("40")
    assert "haven't told me the price" in r
    await chat.say("2 diri 100")                         # she moves on: the question is not repeated
    r = await chat.say("m achte 1 galon lwil 300")
    assert "haven't told me the price" not in r


async def test_price_in_thousands_of_haitian_dollars(chat):
    await chat.say("m achte 50 sak diri")
    r = await chat.say("$100k ht")
    assert "500,000 gourdes" in r


async def test_price_answer_forms_and_reask(chat):
    await chat.say("m achte 1 sak diri")
    r = await chat.say("bagay sa a")
    assert "Thanks" not in r and "How much did you pay for this purchase?" in r
    r = await chat.say("mil senksan")
    assert "1,500 gourdes" in r
    await chat.say("m achte 1 galon lwil")
    r = await chat.say("$300 ayisyen")
    assert "1,500 gourdes" in r


# ---------------------------------------------------------------------------
# 4. Sòl tracker

async def test_sol_in_one_message(chat):
    r = await chat.say("M nan yon sòl 250 chak jou 20 moun nimewo 5")
    assert "250 gourdes every day, 20 people" in r
    assert "Monday 28 December 2026, you collect 5,000 gourdes" in r
    r = await chat.say("sol mwen")
    assert "paid 0 of the 1" in r and "behind by 1" in r
    r = await chat.say("m peye sol")
    assert "You've paid 1 of 20" in r and "up to date" in r and "tomorrow" in r
    assert "5,000" in await chat.say("m touche sol")


async def test_sol_step_by_step_and_replace(chat):
    await chat.say("m nan yon sol 250 chak jou 20 moun nimewo 5")
    assert "How much" in await chat.say("m nan yon sol")
    assert "every day, every week or every month" in await chat.say("500")
    assert "How many people" in await chat.say("chak semen")
    assert "2 to 100" in await chat.say("500")
    assert "Which turn" in await chat.say("10")
    r = await chat.say("3")
    assert "old sòl is closed" in r
    assert "500 gourdes every week, 10 people" in r and "Thursday 7 January 2027" in r


async def test_sol_reminders(chat):
    seller = await _seller()
    await chat.say("m nan yon sol 250 chak jou 20 moun nimewo 2")
    # Same day it was set up: no reminder, she has just heard about it.
    out = await tools_flow.sol_reminders()
    assert out[0]["status"] == "skipped_new"
    assert await tools_flow.sol_reminders() == []           # one decision per day

    # Next morning, before 07:00: nothing. At 07:30: her turn.
    clock.set_now(dt.datetime(2026, 12, 25, 11, 0, tzinfo=dt.timezone.utc))   # 06:00 in Haiti
    assert await tools_flow.sol_reminders() == []
    clock.set_now(dt.datetime(2026, 12, 25, 12, 30, tzinfo=dt.timezone.utc))  # 07:30
    await chat.say("2 diri 100")                              # keeps the WhatsApp window open
    out = await tools_flow.sol_reminders()
    assert out[0]["kind"] == "turn" and out[0]["status"] == "sent"
    assert "Today is your turn in the sòl: 5,000 gourdes" in out[0]["text"]
    async with transaction() as conn:
        n = await fetchval(conn, "select count(*) from messages where seller_id=%s and kind='reminder'", (seller["id"],))
    assert n == 1

    # Day after: a pay day she hasn't paid.
    clock.set_now(dt.datetime(2026, 12, 26, 12, 30, tzinfo=dt.timezone.utc))
    await chat.say("2 diri 100")
    out = await tools_flow.sol_reminders()
    assert out[0]["kind"] == "pay" and "250 gourdes" in out[0]["text"]

    # Paid four rounds (24 to 27 December): no reminder on the 27th.
    await chat.say("m peye sol 1000")
    clock.set_now(dt.datetime(2026, 12, 27, 12, 30, tzinfo=dt.timezone.utc))
    await chat.say("2 diri 100")
    assert await tools_flow.sol_reminders() == []


async def test_sol_reminder_respects_stop(chat):
    await chat.say("m nan yon sol 250 chak jou 20 moun nimewo 9")
    await chat.say("STOP")
    clock.set_now(dt.datetime(2026, 12, 25, 12, 30, tzinfo=dt.timezone.utc))
    out = await tools_flow.sol_reminders()
    assert out[0]["status"] == "skipped_opt_out" and out[0]["text"] is None


async def test_sol_reminder_runs_in_scheduler(chat):
    from kane.main import scheduler_tick
    await chat.say("m nan yon sol 250 chak jou 20 moun nimewo 2")
    out = await scheduler_tick()
    assert "sol_reminders" in out


# ---------------------------------------------------------------------------
# 6. Market-closed days

async def test_market_closed_days(chat):
    r = await chat.say("Mache pa t fèt yè paske lapli")
    assert "no market yesterday (lapli)" in r
    r = await chat.say("mache a te fet ye")
    assert "market was open yesterday" in r
    await chat.say("2 diri 100")
    r = await chat.say("pa gen mache jodi a")
    assert "1 sales today" in r and "stay in your totals" in r


async def test_closed_days_left_out_of_report_average(chat):
    await chat.say("2 diri 100")
    await chat.say("pa gen mache ye")
    page = (await _get(_url(await chat.say("RAPO SEMEN"), "/r/"))).text
    text = _text(page)
    assert "No market" in text
    assert "✕" in page


# ---------------------------------------------------------------------------
# 5. Loan record page

async def test_loan_page_consent_view_and_close(chat):
    await chat.say("2 mamit diri 100")
    await chat.say("m achte 1 sak diri 1600")
    await chat.say("40")
    await chat.say("Jan pran 2 diri a kredi 100")
    await chat.say("m nan yon sol 250 chak jou 20 moun nimewo 5")
    await chat.say("m peye sol")

    r = await chat.say("FÈY PRÈ")
    assert "No customer names" in r and "30 days" in r
    assert "won't make the page" in await chat.say("non")
    async with transaction() as conn:
        assert await fetchval(conn, "select count(*) from loan_pages") == 0

    await chat.say("fey pre")
    r = await chat.say("wi")
    path = _url(r, "/p/")
    token = path.rsplit("/", 1)[1]
    resp = await _get(path)
    assert resp.status_code == 200 and resp.headers["cache-control"] == "no-store"
    text = _text(resp.text)
    assert "Sales record for a loan" in text and "Month by month" in text
    assert "Average per market day" in text and "Profit (estimate)" in text
    assert "Paid into sòl" in text and "250 gourdes" in text
    assert "only 1 days of records" in text                # warns about a short record
    assert "Nobody has audited them" in text
    assert not re.search(r"\bJan\b", text) and "+509" not in text          # no customer names, no phone
    async with transaction() as conn:
        row = await fetchone(conn, "select * from loan_pages")
    assert row["views"] == 1 and token not in row["token_hash"]
    assert tools_flow.ref_code(row["token_hash"]) in text

    # A new page closes the old link.
    await chat.say("fey pre")
    path2 = _url(await chat.say("wi"), "/p/")
    assert (await _get(path)).status_code == 404
    assert (await _get(path2)).status_code == 200

    assert "page is closed" in await chat.say("FÈMEN FÈY PRÈ")
    gone = await _get(path2)
    assert gone.status_code == 404 and "This page is closed" in gone.text
    assert "no open page" in await chat.say("femen fey pre")


async def test_loan_page_expires(chat):
    await chat.say("2 diri 100")
    await chat.say("fey pre")
    path = _url(await chat.say("wi"), "/p/")
    clock.advance(days=29)
    assert (await _get(path)).status_code == 200
    clock.advance(days=2)
    assert (await _get(path)).status_code == 404
    assert (await _get("/p/not-a-token")).status_code == 404


async def test_loan_page_month_columns(chat):
    clock.set_now(START - dt.timedelta(days=40))              # 14 November
    await chat.say("2 diri 100")
    await chat.say("3 diri 150")
    clock.set_now(START)
    await chat.say("2 diri 100")
    await chat.say("fey pre")
    page = _text((await _get(_url(await chat.say("wi"), "/p/"))).text)
    assert "September October November* December" in page
    assert "days of records" not in page                     # 41 days of records is enough
    sales = page.split("Month by month", 1)[1].split(" Sales ", 1)[1].split(" Number of sales", 1)[0]
    assert sales.startswith("— — 250 gourdes 100 gourdes")
    assert "November*" in page and "Records start 14 November 2026" in page
    assert "Average sales per full month" not in page        # no full month yet


# ---------------------------------------------------------------------------
# Report page and evening summary

async def test_report_page_shows_profit_owe_and_sol(chat):
    await chat.say("2 mamit diri 100")
    await chat.say("m achte 1 sak diri 1600 m bay 600 nan men Madan Jak")
    await chat.say("40")
    await chat.say("m nan yon sol 250 chak jou 20 moun nimewo 5")
    text = _text((await _get(_url(await chat.say("RAPO"), "/r/"))).text)
    assert "Profit" in text and "20 gourdes" in text.split("Profit", 1)[1]
    assert "You owe your suppliers" in text and "Madan Jak" in text and "1,000" in text
    assert "Your sòl" in text and "250 gourdes every day · 20 people" in text


async def test_summary_lines(chat):
    await chat.say("2 mamit diri 100")
    await chat.say("m achte 1 sak diri 1600")
    await chat.say("40")
    await chat.say("m dwe Madan Jak 700")
    await chat.say("m nan yon sol 250 chak jou 20 moun nimewo 2")
    clock.set_now(dt.datetime(2026, 12, 25, 0, 5, tzinfo=dt.timezone.utc))   # 19:05 in Haiti
    out = await summary.run_due()
    text = out[0]["text"]
    assert "Today's profit: 20 gourdes (20%)" in text
    assert "You owe your suppliers 700 gourdes" in text
    assert "Tomorrow is your turn in the sòl: 5,000 gourdes" in text


async def test_summary_on_a_closed_day(chat):
    clock.set_now(START - dt.timedelta(days=1))
    await chat.say("10 diri 500")
    clock.set_now(START)
    await chat.say("2 diri 100")
    await chat.say("pa gen mache jodi a")
    clock.set_now(dt.datetime(2026, 12, 25, 0, 5, tzinfo=dt.timezone.utc))
    text = (await summary.run_due())[0]["text"]
    assert "no market today" in text and "down" not in text


# ---------------------------------------------------------------------------
# Kreyòl

async def test_tools_reply_in_kreyol(db):
    catalog.LANG = 0
    c = Chat(phone="+50937000002")
    await c.signup()
    replies = []
    for msg in ["2 mamit diri 100", "pri diri a se 50", "m achte 1 sak diri 1600", "40", "benefis jodi a",
                "m achte 1 sak diri 2000 m bay 1000 nan men Madan Jak", "ki moun m dwe", "m bay Madan Jak 500",
                "konbyen m dwe Madan Jak", "m fin peye Madan Jak", "Jan pran 2 diri a kredi 100",
                "Jan peye 50 sou 100", "m nan yon sol", "250", "chak jou", "20", "5", "sol mwen", "m peye sol",
                "mache pa t fet ye paske lapli", "mache a te fet ye", "konbyen m te achte diri",
                "fey pre", "wi", "femen fey pre", "anile denye acha a", "EDE M"]:
        replies += await c.send(msg)
    for r in replies:
        _assert_kreyol(r)
    assert any("Acha" in r or "acha" in r for r in replies)

    clock.set_now(dt.datetime(2026, 12, 25, 0, 5, tzinfo=dt.timezone.utc))
    out = await summary.run_due()
    _assert_kreyol(out[0]["text"])

    await c.send("fey pre")
    path = _url((await c.send("wi"))[0], "/p/")
    page = (await _get(path)).text
    assert 'lang="ht"' in page and "Fèy lavant pou prè" in page and "Pèsonn pa verifye yo" in html.unescape(page)
