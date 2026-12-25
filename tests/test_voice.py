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
    assert r == ["I understood: Sale: 2 diri = 60 gourdes. Is that right? Reply YES or NO."] and await sales() == 0    # the meaning, not the words
    assert "Got it ✓" in await chat.say("yes") and await sales() == 1
    await chat.send("", kind="audio", media_id="f")
    assert "type the sale" in await chat.say("no") and await sales() == 1


@pytest.mark.db
async def test_a_spoken_yes_never_confirms_a_read_back(chat, hear):
    hear("2 rice 60 gourdes")
    await chat.send("", kind="audio", media_id="f")
    hear("yes")
    assert await chat.send("", kind="audio", media_id="f") == [catalog.t("voice_type_yes")] and await sales() == 0
    assert "Got it ✓" in await chat.say("yes") and await sales() == 1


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
    assert "I understood: Sale: 2 mamit diri = 100 gourdes" in r and "YES or NO" in r and await sales() == 0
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
async def test_a_spoken_yes_does_not_confirm_and_a_known_name_is_kept(chat, listen):
    """Review finding 27: a noisy clip heard as "wi" must not approve what the seller has not seen."""
    await chat.say("m dwe Tipye 500")
    assert "Tipye" in await listen(chat, "m dwe Ti Pyè 300 goud")
    assert await listen(chat, "wi") == catalog.t("voice_type_yes")
    assert await owed_to_tipye() == 500
    assert "800 gourdes" in await chat.say("wi")                       # typed: now it counts


async def owed_to_tipye():
    async with transaction() as c:
        return float(await fetchval(c, "select coalesce(sum(amount), 0) from supplier_entries"))


async def credit_total():
    async with transaction() as c:
        return float(await fetchval(c, "select coalesce(sum(amount), 0) from debt_entries"))


@pytest.mark.db
async def test_a_spoken_amount_is_read_back_before_it_answers_the_question(chat, listen):
    """The question is "how much?" and the note says an amount: read it back, save on a typed yes."""
    q = await chat.say("Jan pran 2 diri a kredi")
    assert "?" in q and await credit_total() == 0
    r = await listen(chat, "100 goud")
    assert r == catalog.t("voice_readback", transcript="100 goud") and await credit_total() == 0
    assert await listen(chat, "wi") == catalog.t("voice_type_yes") and await credit_total() == 0
    await chat.say("wi")
    assert await credit_total() == 100


@pytest.mark.db
async def test_a_no_to_a_misheard_answer_asks_the_question_again(chat, listen):
    q = await chat.say("Jan pran 2 diri a kredi")
    await listen(chat, "900 goud")                                     # she said 100
    r = await chat.say("non")
    assert catalog.t("voice_retype_answer") in r and q.splitlines()[-1] in r and await credit_total() == 0
    await chat.say("100")                                              # the question is open again
    assert await credit_total() == 100


@pytest.mark.db
async def test_a_second_note_replaces_the_first_read_back_and_keeps_the_question(chat, listen):
    await chat.say("Jan pran 2 diri a kredi")
    await listen(chat, "900 goud")
    assert await listen(chat, "100 goud") == catalog.t("voice_readback", transcript="100 goud")
    await chat.say("wi")
    assert await credit_total() == 100


@pytest.mark.db
async def test_a_spoken_yes_to_a_yes_or_no_question_is_read_back(chat, listen):
    """"Is Jak the same person as Jan?" answered by voice: the payment waits for a typed yes."""
    await chat.say("Jan pran 2 diri 100 a kredi")
    await chat.say("Jak peye 50")
    assert await listen(chat, "wi") == catalog.t("voice_readback", transcript="wi")
    assert await credit_total() == 100
    await chat.say("wi")
    assert await credit_total() == 50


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


# --- the OpenAI request and its answer, through a stand-in for the network (review finding 28) ------------

def ogg(seconds: float, size: int = 4000) -> bytes:
    """Bytes shaped like the end of an Ogg Opus file: a last page stamped with the position `seconds` in."""
    page = b"OggS" + b"\x00\x04" + int(seconds * 48000).to_bytes(8, "little") + b"\x00" * 13
    return b"\x00" * (size - len(page)) + page


def openai_stub(answer, status=200, seen=None):
    import httpx

    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if isinstance(answer, (dict, list)):
            return httpx.Response(status, json=answer)
        return httpx.Response(status, text=answer)
    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


@pytest.fixture
def openai_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    reset_settings()
    yield
    monkeypatch.undo()
    reset_settings()


async def test_the_openai_request_carries_the_key_the_model_the_prompt_and_the_audio(openai_key):
    seen = []
    async with openai_stub({"text": "Mwen vann de mamit diri pou san goud.", "languages": [{"code": "ht"}],
                            "usage": {"type": "duration", "seconds": 6}}, seen=seen) as client:
        text, cost = await stt.transcribe_openai(ogg(6), client)
    assert text == "Mwen vann de mamit diri pou san goud." and cost == pytest.approx(6 / 60 * stt.OPENAI_USD_PER_MINUTE)
    request = seen[0]
    assert str(request.url) == stt.OPENAI_API and request.headers["authorization"] == "Bearer sk-test"
    body = request.read()
    assert b'name="model"' in body and b"gpt-transcribe" in body and b'name="prompt"' in body and b"OggS" in body
    assert b'filename="voice.ogg"' in body


async def test_a_note_priced_in_tokens_is_still_counted_by_its_length(openai_key):
    """With usage in tokens the cost was recorded as 0, so voice notes never counted toward the spend limits."""
    async with openai_stub({"text": "2 diri 60", "usage": {"type": "tokens", "input_tokens": 80, "output_tokens": 12}}) as client:
        text, cost = await stt.transcribe_openai(ogg(30), client)
    assert text == "2 diri 60" and cost == pytest.approx(30 / 60 * stt.OPENAI_USD_PER_MINUTE)
    async with openai_stub({"text": "2 diri 60"}) as client:                           # no usage at all
        assert (await stt.transcribe_openai(ogg(30), client))[1] == pytest.approx(30 / 60 * stt.OPENAI_USD_PER_MINUTE)


def test_length_comes_from_the_file_or_from_its_size_when_the_file_cannot_be_read():
    assert stt.ogg_seconds(ogg(12.5)) == pytest.approx(12.5)
    assert stt.ogg_seconds(b"not an ogg file") is None
    assert stt.audio_seconds(b"x" * 20000) == pytest.approx(10)       # counted high rather than as nothing


@pytest.mark.parametrize("answer", [[1, 2, 3], "not json at all", {"text": {"oops": 1}}, {"text": None},
                                    {"text": "ok", "languages": "ht", "usage": "none"}, {"usage": {"seconds": "soon"}}])
async def test_an_unexpected_answer_never_raises_and_is_still_paid_for(openai_key, answer):
    async with openai_stub(answer) as client:
        text, cost = await stt.transcribe_openai(ogg(10), client)
    assert (text is None or text == "ok") and cost == pytest.approx(10 / 60 * stt.OPENAI_USD_PER_MINUTE)


@pytest.mark.parametrize("status", [401, 429, 500])
async def test_a_refusal_costs_nothing_and_gives_no_text(openai_key, status):
    async with openai_stub({"error": {"message": "no"}}, status=status) as client:
        assert await stt.transcribe_openai(ogg(10), client) == (None, 0.0)


async def test_a_note_that_is_too_long_is_not_sent(openai_key):
    seen = []
    async with openai_stub({"text": "x"}, seen=seen) as client:
        assert await stt.transcribe_openai(b"x" * (stt.OPENAI_MAX_BYTES + 1), client) == (None, 0.0)
    assert seen == []


@pytest.mark.db
async def test_a_long_note_gets_the_too_long_sentence_not_could_not_make_out(chat, listen, monkeypatch):
    """She was told "I couldn't make out that voice note" and sent the same long note again."""
    async def long_note(channel, media_id):
        return b"x" * (stt.OPENAI_MAX_BYTES + 1)
    monkeypatch.setattr(channels, "download_media", long_note)
    assert await listen(chat, "whatever was said") == catalog.t("voice_too_long")


@pytest.mark.db
async def test_a_long_note_the_ai_could_not_read_is_not_guessed(chat, listen, monkeypatch):
    """The AI timed out and the backup reader answered: a long story is not turned into a guessed sale."""
    from kane import conversation
    from kane.parser import RulesOnlyParser

    class Fallback:                       # like the AI parser after its fallback: not RulesOnlyParser, rules run last
        async def parse(self, text, ctx):
            return await RulesOnlyParser().parse(text, ctx)

    async def parser(turn):
        return Fallback()
    monkeypatch.setenv("PARSER_MODE", "deepseek")
    reset_settings()
    monkeypatch.setattr(conversation, "_parser", parser)
    long = ("m achte twa mamit diri pou 150 goud epi Tiandre te achte yon kilo vyann a kredi pou 300 goud "
            "epi m vann de mamit pwa pou 200 goud apre sa m peye Tipye 500 goud")
    r = await listen(chat, long)
    assert "too many things" in r and await sales() == 0
    r = await listen(chat, "2 diri 100")                     # short: read back, then read again on yes
    assert "YES or NO" in r
