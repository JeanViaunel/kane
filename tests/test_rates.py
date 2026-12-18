"""The day's dollar rate: sources, fallbacks, and what sellers see. No test touches the network."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import pytest

from kane import clock, rates, telegram
from kane.rules_parser import RulesParser
from tests.test_flow import qval

PAGE = (Path(__file__).parent / "data" / "brh_2026-12-17.html").read_text()
NOW = dt.datetime(2026, 12, 18, 12, tzinfo=dt.timezone.utc)
ER = {"time_last_update_unix": 1797465752, "rates": {"HTG": 131.073056}}
CA = {"date": "2026-12-17", "usd": {"htg": 131.33961964}}


@pytest.fixture(autouse=True)
async def fresh():
    rates.set_current(None)
    yield
    rates.set_current(None)
    clock.set_now(None)


def client(brh=PAGE, er=ER, ca=CA):
    """None = that site is down."""
    def handle(req: httpx.Request) -> httpx.Response:
        body = {"www.brh.ht": brh, "open.er-api.com": er, "cdn.jsdelivr.net": ca}[req.url.host]
        if body is None:
            return httpx.Response(503)
        return httpx.Response(200, text=body) if isinstance(body, str) else httpx.Response(200, json=body)
    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


def test_parse_the_real_page():
    assert rates.parse_brh(PAGE) == {"source": "brh", "day": dt.date(2026, 12, 17), "reference": 130.7523, "bank_buy": 130.4872,
                                     "bank_sell": 131.9003, "street_buy": 131.15, "street_sell": 136.0}


@pytest.mark.parametrize("kw,source", [
    ({}, "brh"), ({"brh": None}, "exchangerate-api"), ({"brh": "<html>maintenance</html>"}, "exchangerate-api"),
    ({"brh": PAGE.replace("130.7523", "13.7523")}, "exchangerate-api"),              # a wrong number is refused
    ({"brh": PAGE.replace("17 Décembre", "2 Décembre")}, "exchangerate-api"),         # so is an old page
    ({"brh": None, "er": None}, "currency-api"), ({"brh": None, "er": {"result": "error"}}, "currency-api")])
async def test_sources_in_order(kw, source):
    clock.set_now(NOW)
    assert (await rates.fetch(client(**kw), 131.0))["source"] == source


async def test_nothing_works():
    clock.set_now(NOW)
    assert await rates.fetch(client(None, None, None), 131.0) is None


@pytest.fixture
async def rated(chat):
    from kane.db import transaction
    async with transaction() as c:
        await c.execute("delete from fx_rates")
    clock.set_now(NOW)
    yield chat
    async with transaction() as c:
        await c.execute("delete from fx_rates")


@pytest.mark.db
async def test_saved_rate_survives_an_outage_and_a_restart(rated):
    assert rates.usd_htg() == 131 and "don't have today's rate" in await rated.say("taux du jour")
    assert await rates.refresh(client())
    assert not await rates.refresh(client(None, None, None))
    rates.set_current(None)
    await rates.load()
    assert rates.usd_htg() == 130.75
    await rates.refresh(client(brh=None))                       # BRH down for a moment: its last rate is still recent
    assert rates.current()["source"] == "brh"
    clock.set_now(NOW + dt.timedelta(days=9))
    await rates.load()
    assert "several days old" in await rated.say("taux du jour")


@pytest.mark.db
async def test_what_the_seller_sees(rated):
    await rates.refresh(client())
    r = await rated.say("taux du jour")
    for part in ("BRH", "17/12/2026", "1 US dollar = 130.75", "130.49", "131.90", "131.15", "136.00"):
        assert part in r
    assert "50 US dollars × 130.75 = 6,537.50 gourdes" in await rated.say("taux du jour 50 US dollars")
    assert "× 5 = 250 gourdes" in await rated.say("taux du jour 50 dola ayisyen")
    assert await qval("select count(*) from sale_events") == 0


@pytest.mark.db
async def test_backup_is_named(rated):
    await rates.refresh(client(brh=None))
    r = await rated.say("taux du jour")
    assert "couldn't get the central bank" in r and "exchangerate-api.com" in r and "131.07" in r


@pytest.mark.db
async def test_sales_use_the_rate_and_keep_it(rated):
    await rates.refresh(client())
    assert "7,845 gourdes (60 US dollars × 130.75)" in await rated.say("2 diri 60 dola ameriken")
    rates.set_current({**rates.current(), "reference": 140})
    assert float(await qval("select total_amount from sale_events")) == 7845
    from kane import ledger
    from kane.db import fetchone, transaction
    async with transaction() as c:
        seller, ev = await fetchone(c, "select * from sellers"), await fetchone(c, "select * from sale_events")
        rb, _ = await ledger.edit_sale(c, seller, ev, ev["message_id"], new_total=80)
    assert "10,460 gourdes" in rb                                 # 80 at that day's 130.75, not today's 140


def test_button_and_questions():
    for label in ("To dola a jodi a", "Dollar rate today", "Taux du jour", "/to"):
        inb = telegram.parse_update({"message": {"message_id": 1, "chat": {"id": 5, "type": "private"}, "from": {}, "text": label}})
        assert inb.text == "taux du jour"
    p = RulesParser()
    for text in ["taux du jour", "Taux du jour?", "to dola a", "to a", "ki to a ye jodi a?", "konbyen dola a ye jodi a?", "exchange rate",
                 "what's the rate today?", "a konbyen dola a ye?", "to BRH"]:
        r = p.parse(text, None)
        assert r.question and r.question.intent == "exchange_rate", text
    for text in ["I sold rice to a friend 60", "2 diri 60 dola", "konbyen m fè jodi a?", "konbyen dola m fè jodi a?", "konbyen Jan dwe m?",
                 "Jan peye 50 dola", "1 lwil 40 dola"]:
        r = p.parse(text, None)
        assert not (r.question and r.question.intent == "exchange_rate"), text


@pytest.mark.db
async def test_report_button(chat):
    inb = telegram.parse_update({"message": {"message_id": 1, "chat": {"id": 5, "type": "private"}, "from": {}, "text": "Rapò"}})
    assert "/rapo?" in await chat.say(inb.text)
