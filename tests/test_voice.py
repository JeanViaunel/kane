"""Voice notes: English through DeepSeek; Kreyòl, French and English through OpenAI. The speech API and the download are replaced by fakes."""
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


# ---------------------------------------------------------------------------
# OpenAI

@pytest.mark.parametrize("heard,langs,want", [
    ("Yeah, I just sold two rice for $60.", ["en"], "Yeah, I just sold 2 rice for 60 dollars."),
    ("Mwen dwe Tipye $800 ayisyen.", [], "Mwen dwe Tipye 800 dola ayisyen."),
    ("Mwen vann diri pou $1,500.", [], "Mwen vann diri pou 1,500 dola."),
    ("Mwen vann de mamit diri pou san goud.", [], "Mwen vann de mamit diri pou san goud.")])
def test_clean_openai(heard, langs, want):
    assert stt.clean_openai(heard, langs) == want


@pytest.mark.parametrize("heard,want", [
    ("Mwen dwe Ti Pyè uit san dola", "Mwen dwe Tipye uit san dola"), ("ti pye peye m", "Tipye peye m"),
    ("Mwen dwe Ti Jo 50", "Mwen dwe Ti Jo 50"), ("Ti, Pyè", "Ti, Pyè"), ("madan jak peye", "Madan Jak peye")])
def test_known_names(heard, want):
    assert stt.known_names(heard, ["Tipye", "Madan Jak"]) == want


@pytest.fixture
def listen(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    reset_settings()
    said = {}

    async def download(channel, media_id):
        return b"OggS"

    async def transcribe(audio):
        return said["text"], 0.0005
    monkeypatch.setattr(channels, "download_media", download)
    monkeypatch.setattr(stt, "transcribe_openai", transcribe)

    async def play(chat, text):
        said["text"] = text
        return "\n".join(await chat.send("", kind="audio", media_id="f"))
    yield play
    monkeypatch.undo()
    reset_settings()


@pytest.mark.db
async def test_kreyol_sale_is_read_back_then_saved(chat, listen):
    r = await listen(chat, "Mwen vann de mamit diri pou san goud.")
    assert "I heard:" in r and "YES or NO" in r and await sales() == 0
    assert "100 gourdes" in await chat.say("wi") and await sales() == 1
    async with transaction() as c:
        assert await fetchval(c, "select count(*) from parse_runs where parser='openai-asr' and cost_usd_estimate > 0") == 1


@pytest.mark.db
async def test_yes_saves_a_spoken_purchase(chat, listen):
    await listen(chat, "Mwen achte yon sak diri de mil senksan goud.")
    r = await chat.say("wi")
    assert "Purchase saved" in r and "2,500 gourdes" in r


@pytest.mark.db
async def test_a_spoken_question_is_answered_at_once(chat, listen):
    await chat.say("2 diri 100")
    r = await listen(chat, "konbyen m fè jodi a?")
    assert "I heard:" in r and "Today: 100 gourdes" in r and "YES or NO" not in r


@pytest.mark.db
async def test_a_spoken_yes_confirms_and_a_known_name_is_kept(chat, listen):
    await chat.say("m dwe Tipye 500")
    assert "Tipye" in await listen(chat, "m dwe Ti Pyè 300 goud")
    assert "800 gourdes" in await listen(chat, "wi")


@pytest.mark.db
async def test_unclear_note_and_delete_by_voice(chat, listen):
    assert await listen(chat, None) == catalog.t("voice_unclear")
    await chat.say("EFASE TOUT")
    assert await listen(chat, "wi") == catalog.t("voice_type_this")
    async with transaction() as c:
        assert await fetchval(c, "select count(*) from sellers") == 1


def test_the_privacy_page_names_openai(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    reset_settings()
    assert stt.enabled() and not stt.english_only() and stt.service() == "OpenAI"
    monkeypatch.undo()
    reset_settings()
