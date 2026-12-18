"""English voice notes through DeepSeek. The speech API and the download are replaced by fakes."""
from __future__ import annotations

import pytest

from kane import catalog, channels, stt
from kane.config import reset_settings
from kane.db import fetchval, transaction
from tests.conftest import Chat


@pytest.mark.parametrize("heard,want", [
    ("I sold two rice and one oil for 100 goods.", "I sold 2 rice and 1 oil for 100 gourdes."),
    ("Jean took two rice for 60 guids on credit.", "Jean took 2 rice for 60 gourdes on credit."),
    ("Jean paid fifty.", "Jean paid 50."), ("rice and beans, five hundred.", "rice and beans, 500."),
    ("one thousand two hundred and fifty gourdes", "1250 gourdes"), ("a hundred gourds", "100 gourdes"),
    ("twenty-five oil", "25 oil"), ("a good day", "a good day"), ("someone often wants it", "someone often wants it")])
def test_clean_english(heard, want):
    assert stt.clean_english(heard) == want


@pytest.fixture
def hear(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_VOICE", "true")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    reset_settings()
    said = {}

    async def download(channel, media_id):
        return b"OggS"

    async def transcribe(audio):
        return said["text"], 0.001
    monkeypatch.setattr(channels, "download_media", download)
    monkeypatch.setattr(stt, "transcribe_english", transcribe)
    yield lambda text: said.update(text=text)
    monkeypatch.undo()
    reset_settings()


async def sales():
    async with transaction() as c:
        return await fetchval(c, "select count(*) from sale_events")


@pytest.mark.db
async def test_nothing_is_saved_until_confirmed(chat, hear):
    hear("2 rice 60 gourdes")
    r = await chat.send("", kind="audio", media_id="f")
    assert 'I heard: "2 rice 60 gourdes"' in r[0] and await sales() == 0
    assert "Got it ✓" in await chat.say("yes") and await sales() == 1
    await chat.send("", kind="audio", media_id="f")
    assert "type the sale" in await chat.say("no") and await sales() == 1


@pytest.mark.db
@pytest.mark.parametrize("text", ["Esko kumpulan sambil dilakukannya.", None])
async def test_kreyol_or_noise_asks_for_english(chat, hear, text):
    hear(text)
    assert await chat.send("", kind="audio", media_id="f") == [catalog.t("voice_english")]


@pytest.mark.db
async def test_voice_during_signup_keeps_the_open_question(db, hear):
    hear("2 rice 60")
    c = Chat()
    await c.send("Bonjou")
    assert await c.send("", kind="audio", media_id="f") == [catalog.t("voice_signup")]
    assert "Thanks Mari" in await c.say("Mari, m vann diri")
