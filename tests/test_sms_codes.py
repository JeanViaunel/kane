"""SMS sender numbers can be forged (review finding 8). A number counts only after its owner sends back a code
texted to it, and deleting by SMS needs a fresh code each time."""
from __future__ import annotations

import re
from datetime import timedelta

import pytest

from kane import catalog, channels, clock, conversation, sms, smscode
from kane.config import reset_settings
from kane.db import fetchval, transaction
from tests.conftest import Chat

pytestmark = pytest.mark.db
PHONE = "+50937000001"


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


@pytest.fixture
def texts(monkeypatch):
    """What Kanè sends out, per channel."""
    out = []

    async def fake(channel, address, body, buttons=None):
        out.append((channel, address, body))
        return "sent", None
    monkeypatch.setattr(channels, "send", fake)
    return out


class Sms(Chat):
    async def send(self, text, kind="text", **kw):
        return await super().send(text, kind, channel="sms", **kw)


def code_in(text: str) -> str:
    return re.search(r"\b\d{6}\b", text).group(0)


async def test_sms_is_off_unless_switched_on(monkeypatch):
    for k, v in dict(TWILIO_ACCOUNT_SID="AC1", TWILIO_AUTH_TOKEN="t", TWILIO_FROM_NUMBER="+15550001111").items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SMS_ENABLED", raising=False)
    reset_settings()
    assert not sms.enabled()                                           # the Twilio values alone are not enough
    monkeypatch.setenv("SMS_ENABLED", "true")
    reset_settings()
    assert sms.enabled()
    monkeypatch.undo()
    reset_settings()


async def test_an_sms_from_an_unconfirmed_number_records_nothing_and_gets_a_code(chat, texts):
    """The seller exists (WhatsApp). A forged SMS "from" her number must not reach her notebook."""
    r = await Sms(PHONE).send("2 diri 60")
    assert len(r) == 1 and "code" in r[0] and await qval("select count(*) from sale_events") == 0
    assert texts[-1][:2] == ("sms", PHONE)                             # the code goes to the real phone
    msg = await qval("select status from messages where channel = 'sms' and direction = 'inbound'")
    assert msg == "held"                                               # kept, not processed
    assert await qval("select count(*) from messages where body like %s", f"%{code_in(r[0])}%") == 0    # the code is never logged
    assert await qval("select count(*) from sms_codes where code_hash like %s", f"%{code_in(r[0])}%") == 0


async def test_the_right_code_confirms_the_number_and_what_came_before_is_never_processed(chat, texts):
    """What arrived while the number was unconfirmed may be forged ("Jan peye 5000" sent by someone else), so
    confirming the number must not let it through. She is asked to send her message again."""
    s = Sms(PHONE)
    code = code_in((await s.send("2 diri 60"))[0])
    assert await s.send(code) == [catalog.t("sms_confirmed")]
    assert await qval("select count(*) from sms_numbers where address = %s", PHONE) == 1
    clock.advance(minutes=2)
    assert await conversation.retry_pending_parses() == 0
    assert await qval("select count(*) from sale_events") == 0
    assert await qval("select status from messages where channel = 'sms' and body = '2 diri 60'") == "held"
    assert "Got it" in await s.say("2 diri 60")                        # sent again: from now on SMS just works
    assert await qval("select count(*) from sale_events") == 1
    assert await qval("select verified_at is not null from seller_channels where channel = 'sms'")


async def test_a_wrong_code_confirms_nothing_and_five_wrong_ones_kill_the_code(chat, texts):
    s = Sms(PHONE)
    code = code_in((await s.send("2 diri 60"))[0])
    wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
    for _ in range(smscode.MAX_TRIES):
        await s.send(wrong)
    assert await s.send(code) != [catalog.t("sms_confirmed")]          # too late: guessing is not a way in
    assert await qval("select count(*) from sms_numbers") == 0 and await qval("select count(*) from sale_events") == 0


async def test_a_code_expires(chat, texts):
    s = Sms(PHONE)
    code = code_in((await s.send("2 diri 60"))[0])
    clock.advance(minutes=smscode.CODE_MINUTES + 1)
    await s.send(code)
    assert await qval("select count(*) from sms_numbers") == 0


async def test_codes_to_one_number_are_limited(chat, texts):
    s = Sms(PHONE, step_minutes=0)
    assert len(await s.send("a")) == 1
    assert await s.send("b") == []                                     # no second code right away
    n = 1
    for _ in range(10):
        clock.advance(minutes=smscode.RESEND_MINUTES + 1)
        n += len(await s.send("c"))
    assert n == smscode.MAX_PER_DAY                                    # each code is a paid SMS


async def test_a_new_number_is_confirmed_before_a_notebook_is_opened(db, texts):
    s = Sms("+50937000077")
    r = await s.send("Bonjou")
    assert "code" in r[0] and await qval("select count(*) from sellers") == 0
    assert await s.send(code_in(r[0])) == [catalog.t("sms_confirmed")]
    assert await qval("select count(*) from sellers") == 0
    await s.send("Bonjou")
    assert await qval("select count(*) from sellers") == 1


async def test_someone_kanè_would_turn_away_gets_no_code(db, texts, monkeypatch):
    monkeypatch.setenv("ALLOWED_NUMBERS", "+50937000009")
    reset_settings()
    r = await Sms("+50937000078").send("hi")
    assert len(r) == 1 and not re.search(r"\d{6}", r[0]) and await qval("select count(*) from sms_codes") == 0
    monkeypatch.undo()
    reset_settings()


async def test_deleting_by_sms_needs_a_fresh_code_even_on_a_confirmed_number(chat, texts):
    async with transaction() as c:
        await smscode.mark_verified(c, PHONE)
    s = Sms(PHONE)
    await s.send("2 diri 60")
    await s.send("EFASE TOUT")
    r = await s.send("EFASE")
    assert "code" in r[0]
    assert await s.send("WI EFASE") == [catalog.t("delete_cancelled")]                 # the words alone are not enough by SMS
    assert await qval("select count(*) from sellers") == 1
    await s.send("EFASE TOUT")
    clock.advance(minutes=smscode.RESEND_MINUTES + 1)
    r = await s.send("EFASE")
    assert await s.send(code_in(r[0])) == [catalog.t("delete_done")]
    assert await qval("select count(*) from sellers") == 0
    assert await qval("select count(*) from sms_numbers") == 0 and await qval("select count(*) from sms_codes") == 0   # the number is gone too


async def test_a_forged_sms_cannot_finish_a_delete_started_on_whatsapp(chat, texts):
    async with transaction() as c:
        await smscode.mark_verified(c, PHONE)
    await chat.send("EFASE TOUT")
    await chat.send("EFASE")                                            # WhatsApp now waits for WI EFASE
    await Sms(PHONE).send("WI EFASE")
    assert await qval("select count(*) from sellers") == 1


async def test_delete_on_whatsapp_is_unchanged(chat, texts):
    await chat.send("EFASE TOUT")
    await chat.send("EFASE")
    assert await chat.send("WI EFASE") == [catalog.t("delete_done")]
