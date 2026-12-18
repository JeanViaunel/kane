"""Sales report: periods, figures and the page (kane/report.py)."""
from __future__ import annotations

import datetime as dt
import html
import re

from httpx import ASGITransport, AsyncClient

from kane import catalog, clock, report
from kane.db import fetchone, transaction
from tests.conftest import START

SELLER = {"timezone": "America/Port-au-Prince"}


def test_period_words(db):
    today = dt.date(2026, 12, 24)
    assert report.period_from_text("rapo", SELLER) == ("day", today)
    assert report.period_from_text("RAPÒ YÈ", SELLER) == ("day", dt.date(2026, 12, 23))
    assert report.period_from_text("rapò semèn", SELLER) == ("week", today)
    assert report.period_from_text("rapo semen pase", SELLER) == ("week", dt.date(2026, 12, 17))
    assert report.period_from_text("rapo mwa pase", SELLER) == ("month", dt.date(2026, 11, 1))
    assert report.period_from_text("report month", SELLER) == ("month", today)
    assert report.period_from_text("rapo 15/12", SELLER) == ("day", dt.date(2026, 12, 15))
    assert report.period_from_text("rapo 30/12", SELLER) == ("day", dt.date(2025, 12, 30))   # not in the future


def test_period_bounds_and_labels(db):
    d = dt.date(2026, 12, 24)
    assert report.period_dates("week", d) == (dt.date(2026, 12, 21), dt.date(2026, 12, 28))
    assert report.period_dates("month", d) == (dt.date(2026, 12, 1), dt.date(2027, 1, 1))
    assert report.shift("month", dt.date(2026, 1, 31), -1) == dt.date(2025, 12, 1)
    assert report.period_label("day", d) == "Thursday 24 December 2026"
    assert report.period_label("week", d) == "21 – 27 December 2026"
    assert report.period_label("week", dt.date(2026, 12, 31)) == "28 December 2026 – 3 January 2027"
    assert report.period_label("month", d) == "December 2026"
    catalog.LANG = 0
    assert report.period_label("day", d) == "Jedi 24 desanm 2026"
    assert report.period_label("month", d) == "Desanm 2026"


def _path(reply: str) -> str:
    url = next(w for w in reply.split() if "/r/" in w)
    return url.split("localhost:8000", 1)[1]


async def _get(path: str):
    from kane.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as h:
        return await h.get(path)


def _text(page: str) -> str:
    """Visible text with tags and the CSS removed, spaces squeezed."""
    page = re.sub(r"<style>.*?</style>", " ", page, flags=re.S)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page)))


async def _week_of_sales(chat):
    clock.set_now(START - dt.timedelta(days=1))          # Wednesday 23 December, 10:00
    await chat.send("2 diri 60")
    await chat.send("1 lwil 40")
    clock.set_now(START)                                  # Thursday 24 December, 10:00
    await chat.send("2 diri 60, 1 lwil 40")
    await chat.send("Jan pran 3 diri 90 a kredi")
    await chat.send("Jan peye 50")
    await chat.send("1 savon 25")
    await chat.send("anile dènye a")


async def test_report_command_and_day_page(chat):
    await _week_of_sales(chat)
    reply = await chat.say("RAPÒ")
    assert "today" in reply and "/rapo?p=day&d=2026-12-24" in reply
    page = await _get(_path(reply))
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    t = _text(page.text)
    assert "You sold 190 gourdes" in t                     # 60 + 40 + 90 on credit; the voided soap is not counted
    assert "3 sales" in t
    assert "more than yesterday at this time" in t          # 190 today against 100 yesterday
    assert "Cash sales 100 gourdes" in t and "Credit paid back + 50 gourdes" in t
    assert "You also gave 90 gourdes on credit" in t
    assert "Money that came into your hands 150 gourdes" in t
    assert "Best sellers" in t and "Diri" in t
    assert "All sales (3)" in t and "Credit · Jan" in t
    assert "1 cancelled sales are not counted" in t
    assert "Owed to you now 40 gourdes" in t
    assert "sales, not profit" in t
    assert '<span class="off"' in page.text                 # no "later" arrow on today


async def test_week_and_month_pages(chat):
    await _week_of_sales(chat)
    reply = await chat.say("rapò semèn")
    assert "this week" in reply
    t = _text((await _get(_path(reply))).text)
    assert "21 – 27 December 2026" in t
    assert "You sold 290 gourdes" in t
    assert "sales on 2 of 4 days" in t
    assert "Sales each day" in t and "See each day's figures" in t
    assert "Best day Thursday 24 December · 190 gourdes" in t

    path = _path(await chat.say("rapo mwa pase"))
    assert "p=month&d=2026-11-01" in path
    t = _text((await _get(path)).text)
    assert "November 2026" in t and "No sales recorded for November 2026" in t


async def test_any_day_and_bad_links(chat):
    await _week_of_sales(chat)
    path = _path(await chat.say("RAPÒ YÈ"))
    t = _text((await _get(path)).text)
    assert "Wednesday 23 December 2026" in t and "You sold 100 gourdes" in t
    assert "No sales the day before" not in t
    base = path.split("?", 1)[0]
    # A future date shows today; a broken date shows today too.
    assert "Thursday 24 December 2026" in _text((await _get(base + "?p=day&d=2027-03-01")).text)
    assert "Thursday 24 December 2026" in _text((await _get(base + "?p=nope&d=junk")).text)
    assert (await _get("/r/not-a-token/rapo")).status_code == 404


async def test_report_page_in_kreyol(chat):
    await _week_of_sales(chat)
    path = _path(await chat.say("RAPÒ SEMÈN"))
    catalog.LANG = 0
    t = _text((await _get(path)).text)
    assert "Ou vann 290 goud" in t and "Vant chak jou" in t and "Sa k pi vann" in t
    assert "lavant, pa benefis" in t


async def test_report_is_seller_only(chat):
    """Another seller's link never shows this seller's sales."""
    from tests.conftest import Chat
    await _week_of_sales(chat)
    other = Chat(phone="+50937000002")
    await other.signup(name="Pòl, m vann chabon")
    t = _text((await _get(_path(await other.say("RAPÒ SEMÈN")))).text)
    assert "No sales recorded" in t
    async with transaction() as c:
        assert (await fetchone(c, "select count(*) as n from sellers"))["n"] == 2


async def test_report_page_in_french(chat):
    await _week_of_sales(chat)
    await chat.send("Français")          # a lone language name switches
    reply = await chat.say("rapport semaine")
    page = await _get(_path(reply))
    assert page.status_code == 200 and 'lang="fr"' in page.text and "Rapport des ventes" in page.text
