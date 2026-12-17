"""Telegram, SMS and the test page. No network: Twilio and Telegram are replaced by fakes."""
from __future__ import annotations

import datetime as dt

import httpx
import pytest

from kane import channels, clock, sms, summary, telegram
from kane.config import reset_settings
from kane.db import fetchval, transaction
from kane.main import app
from tests.conftest import Chat

pytestmark = pytest.mark.db
PHONE = "+50937000001"


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


@pytest.fixture
def env(monkeypatch):
    def set_(**kw):
        for k, v in kw.items():
            monkeypatch.setenv(k, v)
        reset_settings()
    yield set_
    monkeypatch.undo()
    reset_settings()


@pytest.fixture
def sent(monkeypatch):
    out = []

    async def fake(channel, address, body):
        out.append((channel, address, body))
        return "sent", None
    monkeypatch.setattr(channels, "send", fake)
    return out


class ChannelChat(Chat):
    def __init__(self, channel, address):
        super().__init__(address)
        self.channel = channel

    async def send(self, text, kind="text", **kw):
        return await super().send(text, kind, channel=self.channel, **kw)


# --- routing -------------------------------------------------------------------------------

async def test_replies_go_to_the_channel_of_the_message(chat, sent):
    await chat.send("2 diri 60")
    await ChannelChat("sms", PHONE).send("1 lwil 40")
    assert [(c, a) for c, a, _ in sent] == [("whatsapp", PHONE), ("sms", PHONE)]
    assert await qval("select count(*) from sellers") == 1                   # one notebook for one phone
    assert await qval("select count(*) from sale_events") == 2


async def test_summary_follows_the_last_channel_without_whatsapp_window(chat, sent):
    s = ChannelChat("sms", PHONE)
    await s.send("2 diri 60")
    sent.clear()
    clock.set_now(dt.datetime(2026, 12, 25, 0, 5, tzinfo=dt.timezone.utc))
    await summary.run_due()
    assert [c for c, _, _ in sent] == ["sms"]


async def test_delete_is_confirmed_on_the_same_channel(db, env, sent):
    env(ALLOWED_TELEGRAM_IDS="42")
    c = ChannelChat("telegram", "tg:42")
    await c.signup()
    for t in ["EFASE TOUT", "EFASE", "WI EFASE"]:
        await c.send(t)
    assert sent[-1][:2] == ("telegram", "tg:42")
    assert await qval("select count(*) from sellers") == 0


# --- Telegram ------------------------------------------------------------------------------

def update(text="2 diri 60", chat_type="private", **message):
    return {"update_id": 1, "message": {"message_id": 7, "date": 1, "chat": {"id": 42, "type": chat_type},
                                        "from": {"id": 42, "first_name": "Mari"}, "text": text, **message}}


def test_telegram_updates_are_parsed():
    m = telegram.parse_update(update())
    assert (m.channel, m.phone_e164, m.provider_message_id, m.text) == ("telegram", "tg:42", "42:7", "2 diri 60")
    assert telegram.parse_update(update("/start")).text == "Bonjou"
    assert telegram.parse_update(update(chat_type="group")) is None
    assert telegram.parse_update({"update_id": 2}) is None
    voice = update(voice={"file_id": "F"})
    del voice["message"]["text"]
    assert telegram.parse_update(voice).media_id == "F"


async def test_telegram_is_closed_until_ids_are_listed(db, env, sent):
    c = ChannelChat("telegram", "tg:42")
    env(ALLOWED_TELEGRAM_IDS="")
    assert "isn't open" in await c.say("Bonjou") and await qval("select count(*) from sellers") == 0
    env(ALLOWED_TELEGRAM_IDS="42")
    r = await c.say("Bonjou")
    assert "Welcome" in r and "WhatsApp" not in r


# --- SMS -----------------------------------------------------------------------------------

def test_sms_parts():
    assert sms.parts("a" * 160) == 1 and sms.parts("a" * 161) == 2
    assert sms.parts("✓" + "a" * 70) == 2
    assert sms.parts(sms.sms_text("Anrejistre ✓ 2 diri, 1 lwil = 100 goud. Mèsi, kòrèk")) == 1


class FakeTwilio:
    def __init__(self):
        self.messages = []

    def add(self, sid, body, sender=PHONE, direction="inbound"):
        self.messages.insert(0, {"sid": sid, "from": sender, "body": body, "direction": direction, "num_media": "0"})

    async def get(self, url, params=None):
        return httpx.Response(200, json={"messages": self.messages, "next_page_uri": None},
                              request=httpx.Request("GET", "https://api.twilio.com"))


async def test_sms_polling_answers_each_message_once(db, env, sent):
    env(TWILIO_ACCOUNT_SID="AC1", TWILIO_AUTH_TOKEN="t", TWILIO_FROM_NUMBER="+15550001111")
    async with transaction() as c:
        await c.execute("delete from sms_seen")
    tw = FakeTwilio()
    tw.add("SM0", "from before Kanè was turned on")
    assert await sms.poll_once(tw) == 0 and sent == []
    for i, t in enumerate(["Bonjou", "Mari, m vann diri", "goud", "7è", "wi"]):
        tw.add(f"SM{i + 1}", t)
    tw.add("SMout", "a reply", direction="outbound-api")
    assert await sms.poll_once(tw) == 5                       # in the order they were written
    assert await qval("select status from sellers") == "active"
    assert await sms.poll_once(tw) == 0
    for i, t in enumerate(["EFASE TOUT", "EFASE", "WI EFASE"]):
        tw.add(f"SMd{i}", t)
    assert await sms.poll_once(tw) == 3
    n = len(sent)
    assert await sms.poll_once(tw) == 0 and len(sent) == n    # deleting doesn't bring old messages back
    assert await qval("select count(*) from sellers") == 0


async def test_strangers_get_one_sms_not_one_per_poll(db, env, sent):
    env(TWILIO_ACCOUNT_SID="AC1", TWILIO_AUTH_TOKEN="t", TWILIO_FROM_NUMBER="+15550001111", ALLOWED_NUMBERS="+50937000009")
    tw = FakeTwilio()
    await sms.poll_once(tw)
    tw.add("SMstranger", "hi")
    await sms.poll_once(tw)
    await sms.poll_once(tw)
    assert len(sent) == 1


# --- test page -----------------------------------------------------------------------------

def browser(host="kane.local:8000", **headers):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{host}", headers=headers)


async def test_page_is_off_by_default(db):
    async with browser() as b:
        assert (await b.get("/test")).status_code == 404


async def test_page_chats_on_the_home_network_only(db, env):
    env(TEST_PAGE_ENABLED="true")
    async with browser() as b:
        assert (await b.get("/test")).status_code == 200 and (await b.get("/test/web.css")).status_code == 200
        r = await b.post("/test/messages", json={"text": "Bonjou"})
        assert "Welcome" in r.json()["replies"][0]
        assert [m["mine"] for m in (await b.get("/test/messages")).json()] == [True, False]
        assert (await b.post("/test/messages", content='{"text":"x"}', headers={"Content-Type": "text/plain"})).status_code in (415, 422)
    async with browser("192.168.1.10:8000") as b:
        assert (await b.get("/test")).status_code == 200
    async with browser("kane.example.com") as b:
        assert (await b.get("/test")).status_code == 404
    async with browser(**{"CF-Connecting-IP": "203.0.113.5"}) as b:
        assert (await b.get("/test")).status_code == 404
