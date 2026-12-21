"""Conversations end to end through conversation.handle_inbound against Postgres (rules parser)."""
from __future__ import annotations

import datetime as dt

import pytest

from kane import catalog, clock, summary
from kane.db import fetchall, fetchone, fetchval, transaction
from tests.conftest import Chat

pytestmark = pytest.mark.db


async def q1(sql, *args):
    async with transaction() as c:
        return await fetchone(c, sql, args)


async def qall(sql, *args):
    async with transaction() as c:
        return await fetchall(c, sql, args)


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


# --- sign-up -------------------------------------------------------------------------------

async def test_signup_creates_active_seller(db):
    c = Chat()
    first = await c.say("Bonjou")
    assert "Welcome to Kanè" in first
    await c.send("Mari, m vann diri ak lwil")
    await c.send("goud")
    await c.send("7è")
    done = await c.say("wi")
    assert "All set" in done and "19:00" in done and "DELETE EVERYTHING" in done
    s = await q1("select * from sellers")
    assert s["status"] == "active" and s["display_name"] == "Mari" and s["currency_default"] == "HTG"
    assert s["summary_time"] == dt.time(19, 0) and s["training_consent"] is True and s["messaging_opt_in"]


async def test_replies_are_kreyol_by_default(db):
    catalog.LANG = 0
    c = Chat()
    assert "Byenveni nan Kanè" in await c.say("Bonjou")


async def test_stranger_blocked_when_allow_list_set(db, monkeypatch):
    from kane.config import reset_settings
    monkeypatch.setenv("ALLOWED_NUMBERS", "+50937000009")
    reset_settings()
    out = await Chat("+50937000001").send("Bonjou")
    assert out and await qval("select count(*) from sellers") == 0


# --- sales ---------------------------------------------------------------------------------

async def test_sale_is_confirmed_and_stored(chat):
    r = await chat.say("2 diri 1 lwil 100")
    assert "Got it ✓" in r and "100 gourdes" in r
    ev = await q1("select * from sale_events")
    assert float(ev["total_amount"]) == 100 and ev["total_source"] == "stated" and ev["status"] == "active"
    items = await qall("select p.canonical, si.quantity from sale_items si join products p on p.id = si.product_id order by 1")
    assert [(i["canonical"], float(i["quantity"])) for i in items] == [("diri", 2), ("lwil", 1)]
    raw = await q1("select * from messages where direction='inbound' and body='2 diri 1 lwil 100'")
    assert raw is not None   # the raw log keeps every message as sent


async def test_two_sales_in_one_message(chat):
    r = await chat.send("2 diri 60, 1 lwil 40")
    assert await qval("select count(*) from sale_events where status='active'") == 2


async def test_duplicate_webhook_delivery_is_ignored(chat):
    await chat.send("2 diri 60", mid="wamid.same")
    again = await chat.send("2 diri 60", mid="wamid.same")
    assert again == [] and await qval("select count(*) from sale_events") == 1


async def test_unknown_product_asks_to_confirm(chat):
    r = await chat.say("3 zoranj pou 50")
    assert "Is that right?" in r
    r2 = await chat.say("wi")
    assert await qval("select count(*) from sale_events where status='active'") == 1


async def test_amount_only_sale(chat):
    r = await chat.say("500 goud")
    assert "What did you sell" in r
    await chat.send("pase")
    assert float(await qval("select total_amount from sale_events")) == 500


async def test_price_conflict_is_flagged_not_changed(chat):
    await chat.send("diri se 35 goud")
    r = await chat.say("2 diri 100")
    assert "flagged" in r
    ev = await q1("select * from sale_events")
    assert float(ev["total_amount"]) == 100 and ev["flag"] is not None


async def test_dola_means_haitian_dollars_after_check(chat):
    r = await chat.say("1 lwil 40 dola")
    assert "200 gourdes" in r and "Haitian dollars" in r
    await chat.send("wi")
    assert float(await qval("select total_amount from sale_events")) == 200
    assert await qval("select dola_means from sellers") == "HTD"


async def test_dola_check_no_converts_to_usd(chat):
    await chat.send("1 lwil 40 dola")
    await chat.send("non")
    assert float(await qval("select total_amount from sale_events")) == 40 * 131


# --- corrections ---------------------------------------------------------------------------

async def test_void_last_sale(chat):
    await chat.send("2 diri 60")
    await chat.send("1 lwil 40")
    r = await chat.say("anile dènye a")
    assert "Cancelled" in r and "lwil" in r
    rows = await qall("""select e.status, p.canonical from sale_events e join sale_items i on i.sale_event_id=e.id
                         join products p on p.id=i.product_id order by e.created_at""")
    assert [(r["status"], r["canonical"]) for r in rows] == [("active", "diri"), ("voided", "lwil")]
    assert await qval("select count(*) from sale_event_revisions") >= 1


async def test_edit_product(chat):
    await chat.send("2 diri 60")
    r = await chat.say("se te lwil pa diri")
    assert "lwil" in r
    assert await qval("select p.canonical from sale_items i join products p on p.id=i.product_id") == "lwil"


# --- credit --------------------------------------------------------------------------------

async def test_credit_sale_payment_and_reminder(chat):
    r = await chat.say("Jan pran 2 diri 60 a kredi")
    assert "Jan owes 60" in r
    r = await chat.say("kiyès ki dwe m?")
    assert "Jan" in r and "60" in r
    out = await chat.send("voye rapèl pou Jan")
    assert len(out) == 2 and "Jan" in out[1] and "60 gourdes" in out[1]
    r = await chat.say("Jan peye 50")
    assert "still owes 10" in r
    # Kanè never writes to the customer: every outbound message went to the seller's number
    assert await qval("select count(distinct s.phone_e164) from messages m join sellers s on s.id=m.seller_id where m.direction='outbound'") == 1


async def test_similar_name_is_asked_not_guessed(chat):
    await chat.send("Jan pran 2 diri 60 a kredi")
    r = await chat.say("Jann pran 1 lwil 40 a kredi")
    assert "Is Jann the same person as Jan?" in r
    r = await chat.say("wi")
    assert "Jan owes 100" in r
    assert await qval("select count(*) from customers where name_norm <> '?'") == 1


async def test_credit_without_name_or_price(chat):
    assert "Who took it" in await chat.say("2 diri a kredi")
    assert "How much" in await chat.say("Pòl")
    assert "Pòl owes 70" in await chat.say("70")


async def test_credit_counts_in_sales_not_cash(chat):
    await chat.send("2 diri 60")
    await chat.send("Jan pran 1 lwil 40 a kredi")
    r = await chat.say("konbyen m fè jodi a?")
    assert "100 gourdes" in r and "60 gourdes from cash sales" in r and "40 gourdes on credit" in r


# --- questions: totals come from the database ----------------------------------------------

async def test_totals_and_top_products(chat):
    for t in ["2 diri 60", "3 diri 90", "1 lwil 40"]:
        await chat.send(t)
    assert "190 gourdes" in await chat.say("konbyen m fè jodi a?")
    assert "diri (5)" in await chat.say("sa k pi vann semèn sa a")


# --- settings ------------------------------------------------------------------------------

async def test_stop_and_start(chat):
    await chat.send("STOP")
    assert await qval("select messaging_opt_in from sellers") is False
    await chat.send("2 diri 60")                      # logging still works
    await chat.send("START")
    assert await qval("select messaging_opt_in from sellers") is True


async def test_export_link_and_page(chat):
    from httpx import ASGITransport, AsyncClient
    from kane.main import app
    await chat.send("2 diri 60")
    r = await chat.say("VOYE DONE M")
    url = next(w for w in r.split() if "/r/" in w)
    path = url.split("localhost:8000", 1)[1]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as h:
        page = await h.get(path)
        assert page.status_code == 200 and "diri" in page.text
        csv = await h.get(path + "/csv")
        assert csv.status_code == 200 and "diri" in csv.text
        assert (await h.get("/r/not-a-token")).status_code == 404


async def test_delete_everything(chat):
    await chat.send("Jan pran 2 diri 60 a kredi")
    assert "Reply DELETE" in await chat.say("EFASE TOUT")
    assert "YES DELETE" in await chat.say("DELETE")
    done = await chat.say("WI EFASE")
    assert "deleted" in done.lower() or "delete" in done.lower()
    assert await qval("select count(*) from sellers") == 0
    assert await qval("select count(*) from sale_events") == 0
    assert await qval("select count(*) from customers") == 0
    audit = await q1("select * from audit_log where action='delete_everything'")
    assert audit is not None and "+509" not in str(audit)


async def test_delete_can_be_cancelled(chat):
    await chat.send("EFASE TOUT")
    assert "didn't delete" in await chat.say("non")
    assert await qval("select count(*) from sellers") == 1


async def test_rate_limit(chat):
    chat.step = 0
    replies = []
    for i in range(32):
        replies.append(await chat.send(f"{i+1} pen {10*(i+1)}"))
    assert replies[-1] == [] or "slow" in " ".join(replies[-1]).lower() or "many" in " ".join(replies[-1]).lower()
    assert await qval("select count(*) from messages where direction='inbound'") >= 32   # still logged


# --- daily summary -------------------------------------------------------------------------

async def test_daily_summary_sent_once_inside_window(chat):
    await chat.send("2 diri 60")
    await chat.send("Jan pran 1 lwil 40 a kredi")
    clock.set_now(dt.datetime(2026, 12, 25, 0, 5, tzinfo=dt.timezone.utc))   # 19:05 in Haiti
    out = await summary.run_due()
    assert out[0]["status"] == "sent" and "100 gourdes" in out[0]["text"]
    assert (await summary.run_due()) == [] or all(o["status"] != "sent" for o in await summary.run_due())
    assert await qval("select count(*) from summaries") == 1


async def test_no_summary_without_sales(chat):
    clock.set_now(dt.datetime(2026, 12, 25, 0, 5, tzinfo=dt.timezone.utc))
    out = await summary.run_due()
    assert all(o["status"] != "sent" for o in out)


async def test_no_summary_when_24h_window_closed(chat):
    await chat.send("2 diri 60")
    clock.set_now(dt.datetime(2026, 12, 26, 0, 5, tzinfo=dt.timezone.utc))   # next evening, >24h since last message
    out = await summary.run_due()
    assert all(o["status"] != "sent" for o in out)
