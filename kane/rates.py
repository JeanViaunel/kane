"""The day's exchange rate ("taux du jour"): gourdes for 1 US dollar.

The central bank (BRH) comes first. It publishes a web page, not a feed, so the page is read strictly: anything
unexpected counts as a failure. Backups, in order: ExchangeRate-API (its free terms ask to be named, with a link) and
the open currency-api data set. With none of them, the last saved rate stays; before any was saved, USD_HTG_RATE.

usd_htg() is what sales in US dollars are counted with. A sale stores its gourdes, so later rates never change it.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
from datetime import date, datetime, timedelta, timezone

import httpx

from . import catalog as C
from . import clock
from .config import get_settings
from .db import fetchall, transaction
from .normalize import currency_of, money, norm_word

log = logging.getLogger("kane.rates")

BRH_URL = "https://www.brh.ht/taux-du-jour/"
EXCHANGERATE_API_URL = "https://open.er-api.com/v6/latest/USD"
CURRENCY_API_URL = "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.min.json"
NAMES = {"brh": "BRH", "exchangerate-api": "ExchangeRate-API (exchangerate-api.com)", "currency-api": "currency-api"}

REFRESH_SECONDS, RETRY_SECONDS = 3 * 3600, 20 * 60
MAX_AGE_DAYS = 5            # BRH skips weekends and holidays; an older BRH rate gives way to a fresher backup
MAX_CHANGE = 0.15           # a bigger jump from the last saved rate is treated as a reading mistake
MONTHS = {m: n for n, m in enumerate(("janvier fevrier mars avril mai juin juillet aout septembre octobre novembre "
                                      "decembre").split(), 1)}

_current: dict | None = None


def current() -> dict | None:
    return _current


def set_current(row: dict | None) -> None:
    global _current
    _current = row


def usd_htg() -> float:
    """Two decimals, so a seller can redo the sum from what Kanè shows."""
    return round(float(_current["reference"]), 2) if _current else get_settings().usd_htg_rate


# ---------------------------------------------------------------------------
# Sources

def parse_brh(page: str) -> dict:
    """Raises ValueError when the page isn't what we know."""
    m = re.search(r"Taux du Jour\s*:\s*(\d{1,2})(?:er)?\s+(\w+)\s+(\d{4})", html.unescape(page))
    if not m or norm_word(m.group(2)) not in MONTHS:
        raise ValueError("no date")
    rows: dict[str, list[float | None]] = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page[page.index("<table", page.find("Taux du Jour :")):], re.S):
        cells = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", td)).split()) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if cells and cells[0] and cells[0] not in rows:
            rows[cells[0]] = [float(c) if re.fullmatch(r"\d+\.\d+", c) else None for c in cells[1:3]]
    reference = rows.get("TAUX DE REFERENCE", [None])[0]
    if reference is None:
        raise ValueError("no reference rate")
    bank, street = rows.get("MARCHE BANCAIRE", [None, None]), rows.get("MARCHE INFORMEL", [None, None])
    return {"source": "brh", "day": date(int(m.group(3)), MONTHS[norm_word(m.group(2))], int(m.group(1))), "reference": reference,
            "bank_buy": bank[0], "bank_sell": bank[1], "street_buy": street[0], "street_sell": street[1]}


def parse_exchangerate_api(data: dict) -> dict:
    day = datetime.fromtimestamp(data["time_last_update_unix"], timezone.utc).date()
    return {"source": "exchangerate-api", "day": day, "reference": float(data["rates"]["HTG"])}


def parse_currency_api(data: dict) -> dict:
    return {"source": "currency-api", "day": date.fromisoformat(data["date"]), "reference": float(data["usd"]["htg"])}


SOURCES = [("brh", BRH_URL, lambda r: parse_brh(r.text)),
           ("exchangerate-api", EXCHANGERATE_API_URL, lambda r: parse_exchangerate_api(r.json())),
           ("currency-api", CURRENCY_API_URL, lambda r: parse_currency_api(r.json()))]


def _today() -> date:
    return clock.now().date()


def believable(row: dict, last: float | None) -> bool:
    if row["day"] > _today() + timedelta(days=1):
        return False
    ref = row["reference"]
    base = last or get_settings().usd_htg_rate
    return abs(ref - base) <= MAX_CHANGE * base and all(
        v is None or abs(v - ref) <= MAX_CHANGE * ref for v in (row.get(k) for k in ("bank_buy", "bank_sell", "street_buy", "street_sell")))


async def fetch(client: httpx.AsyncClient, last: float | None) -> dict | None:
    """The first source that answers with a believable, recent rate."""
    for name, url, parse in SOURCES:
        try:
            r = await client.get(url)
            r.raise_for_status()
            row = parse(r)
            if not believable(row, last):
                log.error("Rate from %s refused: %s on %s", name, row["reference"], row["day"])
            elif (_today() - row["day"]).days > MAX_AGE_DAYS:
                log.warning("Rate from %s is old: %s", name, row["day"])
            else:
                return row
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            log.warning("Rate from %s failed: %s", name, type(e).__name__)
    return None


# ---------------------------------------------------------------------------
# Saved rates

def choose(rows: list[dict]) -> dict | None:
    """A recent BRH rate, else the newest rate of any source."""
    rows = sorted(rows, key=lambda r: r["day"], reverse=True)
    return next((r for r in rows if r["source"] == "brh" and (_today() - r["day"]).days <= MAX_AGE_DAYS), rows[0] if rows else None)


async def load() -> None:
    async with transaction() as conn:
        set_current(choose(await fetchall(conn, "select * from fx_rates order by day desc limit 30")))


async def refresh(client: httpx.AsyncClient | None = None) -> bool:
    """Fetch, save, and start using it. False when no source worked: the last saved rate stays in use."""
    last = float(_current["reference"]) if _current else None
    own = client or httpx.AsyncClient(timeout=25, follow_redirects=True)
    try:
        row = await fetch(own, last)
    finally:
        if client is None:
            await own.aclose()
    if row is not None:
        cols = ("day", "source", "reference", "bank_buy", "bank_sell", "street_buy", "street_sell")
        async with transaction() as conn:
            await conn.execute("""insert into fx_rates (day, source, reference, bank_buy, bank_sell, street_buy, street_sell)
                values (%s,%s,%s,%s,%s,%s,%s) on conflict (source, day) do update set reference=excluded.reference,
                bank_buy=excluded.bank_buy, bank_sell=excluded.bank_sell, street_buy=excluded.street_buy,
                street_sell=excluded.street_sell, fetched_at=now()""", tuple(row.get(c) for c in cols))
        await load()
        log.info("Rate in use: %s from %s, %s", usd_htg(), _current["source"], _current["day"])
    return row is not None and row["source"] == "brh"


async def loop() -> None:
    while True:
        ok = False
        try:
            if _current is None:
                await load()
            ok = await refresh()
        except Exception:
            log.exception("rate refresh failed")
        await asyncio.sleep(REFRESH_SECONDS if ok else RETRY_SECONDS)


# ---------------------------------------------------------------------------
# The answer to "taux du jour"

def _r(v) -> str:
    return f"{float(v):,.2f}"


def _convert(text: str) -> str | None:
    """'konbyen 50 dola ameriken fè an goud?' -> the sum, when the message names one amount and its currency."""
    n = norm_word(re.sub(r"(?<=\d),(?=\d{3}\b)", "", text))
    m = re.findall(r"(us ?\$|\$)? ?(\d+(?:\.\d+)?) ?((?:us |haitian |american )?[a-z$]+(?: (?:ayisyen|ayitien|ameriken|meriken|us|haitiens?|americains?)\b)?)?", n)
    if len(m) != 1:
        return None
    before, number, after = m[0]
    cur = currency_of(after) or currency_of(after.split()[0] if after else None) or currency_of(before.replace(" ", ""))
    amount, rate = float(number), usd_htg()
    if cur is None or amount <= 0:
        return None
    name = C.word(C.CURRENCY_NAMES[cur])
    gourdes = C.word(C.CURRENCY_NAMES["HTG"])
    if cur == "HTG":
        return f"{money(amount)} {name} = {money(round(amount / rate, 2))} {C.word(C.CURRENCY_NAMES['USD'])}"
    factor = 5 if cur == "HTD" else rate
    return f"{money(amount)} {name} × {money(factor)} = {money(round(amount * factor, 2))} {gourdes}"


def answer(text: str) -> tuple[str, dict]:
    row = _current
    if row is None:
        lines = [C.t("rate_none", rate=_r(usd_htg()))]
    else:
        day = f"{row['day']:%d/%m/%Y}"
        key = "rate_brh" if row["source"] == "brh" else "rate_backup"
        lines = [C.t(key, rate=_r(row["reference"]), day=day, source=NAMES[row["source"]])]
        for place in ("bank", "street"):
            if row.get(f"{place}_buy") and row.get(f"{place}_sell"):
                lines.append(C.t(f"rate_{place}", buy=_r(row[f"{place}_buy"]), sell=_r(row[f"{place}_sell"])))
        if (_today() - row["day"]).days > MAX_AGE_DAYS:
            lines.append(C.t("rate_old"))
    if c := _convert(text):
        lines.append(c)
    return "\n".join(lines), {"rate": usd_htg(), "source": row["source"] if row else "default"}
