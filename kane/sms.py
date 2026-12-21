"""SMS through Twilio, by polling: Kanè lists new incoming messages, so no public address is needed.

On when SMS_ENABLED=true and TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER are all set. The switch
is separate because an SMS sender number can be forged: a number counts only after its owner sends back a one-time
code, and deleting by SMS needs a fresh code each time (kane/smscode.py). A forged SMS from a confirmed number can
still add a sale, so leave SMS off where that matters.
Messages that arrived before the first start are skipped, not answered.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import httpx

from . import clock
from .config import get_settings
from .db import fetchall, fetchval, transaction
from .sending import Sent, failed_http
from .whatsapp import Inbound

log = logging.getLogger("kane.sms")
API = "https://api.twilio.com"
FIRST_RUN = "first-run"     # marker row in sms_seen
MAX_PAGES = 10
STORE_TRIES = 3             # polls that may fail to store one message before it is skipped
_failed: dict[str, int] = {}

# One character outside this set makes the whole SMS "unicode": 70 characters a part instead of 160.
GSM7 = set("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§"
           "¿abcdefghijklmnopqrstuvwxyzäöñüà")
GSM7_DOUBLE = set("^{}\\[~]|€")


def enabled() -> bool:
    s = get_settings()
    return bool(s.sms_enabled and s.twilio_account_sid and s.twilio_auth_token and s.twilio_from_number)


def sms_text(body: str) -> str:
    """The check mark alone would more than double the number of parts."""
    return body.replace("✓", "OK").replace("’", "'")


def parts(body: str) -> int:
    """How many SMS parts this text is billed as."""
    if all(c in GSM7 or c in GSM7_DOUBLE for c in body):
        n, one, many = sum(2 if c in GSM7_DOUBLE else 1 for c in body), 160, 153
    else:
        n, one, many = len(body.encode("utf-16-le")) // 2, 70, 67
    return 1 if n <= one else -(-n // many)


def cost(body: str) -> float | None:
    rate = get_settings().sms_part_cost_usd
    return parts(sms_text(body)) * rate if rate else None


def _client() -> httpx.AsyncClient:
    s = get_settings()
    return httpx.AsyncClient(base_url=API, timeout=20, auth=(s.twilio_account_sid, s.twilio_auth_token))


def _path() -> str:
    return f"/2010-04-01/Accounts/{get_settings().twilio_account_sid}/Messages.json"


async def send_text(to_e164: str, body: str) -> tuple[str, str | None]:
    if not enabled():
        return "logged", None
    try:
        async with _client() as client:
            r = await client.post(_path(), data={"To": to_e164, "From": get_settings().twilio_from_number,
                                                 "Body": sms_text(body)[:1600]})
        if r.status_code >= 400:
            try:
                code = r.json().get("code")
            except ValueError:
                code = None
            log.error("SMS send failed: %s, Twilio code %s", r.status_code, code)
            return failed_http(r.status_code)
        return "sent", r.json().get("sid")
    except (httpx.HTTPError, ValueError) as e:
        log.error("SMS send error: %s", type(e).__name__)
        return Sent("failed")


def parse_message(m: dict) -> Inbound | None:
    if m.get("direction") != "inbound" or not str(m.get("from", "")).startswith("+"):
        return None
    kind = "image" if int(m.get("num_media") or 0) > 0 else "text"
    return Inbound(provider_message_id=m["sid"], phone_e164=m["from"], kind=kind, text=m.get("body") or "", channel="sms")


async def _mark_new(sid: str) -> bool:
    async with transaction() as conn:
        return await fetchval(conn, "insert into sms_seen (sid) values (%s) on conflict do nothing returning sid",
                              (sid,)) is not None


async def _seen(sid: str) -> bool:
    async with transaction() as conn:
        return await fetchval(conn, "select 1 from sms_seen where sid = %s", (sid,)) is not None


async def _seen_among(sids: list[str]) -> set[str]:
    """Which of these were handled already: one query for a whole page, not one transaction per message."""
    if not sids:
        return set()
    async with transaction() as conn:
        return {r["sid"] for r in await fetchall(conn, "select sid from sms_seen where sid = any(%s)", (sids,))}


async def poll_once(client: httpx.AsyncClient) -> int:
    """Handle every new incoming SMS, oldest first. Returns how many were handled."""
    from . import conversation             # here, not at the top: it imports this module
    since = (clock.now() - timedelta(days=1)).date().isoformat()
    url, params = _path(), {"To": get_settings().twilio_from_number, "DateSent>": since, "PageSize": 100}
    fresh: list[Inbound] = []
    for _ in range(MAX_PAGES):             # newest first; stop at the first page with nothing new
        r = await client.get(url, params=params)
        r.raise_for_status()
        data = r.json()
        page = [i for i in map(parse_message, data.get("messages", [])) if i]
        seen = await _seen_among([i.provider_message_id for i in page])
        new = [i for i in page if i.provider_message_id not in seen]
        fresh += new
        url, params = data.get("next_page_uri"), None
        if not new or not url:
            break
    if await _mark_new(FIRST_RUN):
        for i in fresh:
            await _mark_new(i.provider_message_id)
        return 0
    n = 0
    for i in reversed(fresh):
        sid = i.provider_message_id
        if await _seen(sid):
            continue
        try:
            await conversation.handle_inbound(i)
        except Exception:
            # Not stored (the database is away): leave it unseen so the next poll brings it back, a few times.
            _failed[sid] = _failed.get(sid, 0) + 1
            if _failed[sid] < STORE_TRIES:
                log.exception("could not take SMS %s: trying again at the next poll", sid)
                continue
            log.exception("giving up on SMS %s after %s tries", sid, STORE_TRIES)
        _failed.pop(sid, None)
        # Seen only now: the message is in the log (or was turned away, or given up on).
        await _mark_new(sid)
        n += 1
    return n


async def poll_loop() -> None:
    log.info("SMS polling started")
    async with _client() as client:
        while True:
            wait = get_settings().sms_poll_seconds
            try:
                await poll_once(client)
            except httpx.HTTPStatusError as e:
                log.error("SMS polling refused: %s", e.response.status_code)
                wait = 30
            except Exception as e:
                log.warning("SMS polling error: %s", type(e).__name__)
                wait = 30
            await asyncio.sleep(wait)
