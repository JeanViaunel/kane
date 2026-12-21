"""Model-written replies to messages that aren't business: what may be sent, and what happens when it may not."""
from __future__ import annotations

import pytest

from kane import catalog, conversation, parser, smscode
from kane.db import transaction
from kane.whatsapp import Inbound
from kane.parser import ParseOutcome, RunInfo
from kane.schema import ParseResult
from kane.config import reset_settings
from kane.smalltalk import check, read
from tests.conftest import Chat


@pytest.mark.parametrize("reply,message,ok", [
    ("Bonjou! Ki vant ou fè jodi a?", "Hi", True),
    ('Ekri l konsa: "2 diri 1 lwil 100".', "kijan?", True),
    ("Ou fè 4500 goud jodi a.", "Hi", False),                    # an invented total
    ("Yes, 35 is a fair price to write down.", "is 35 ok?", True),  # the seller's own number
    ("Anrejistre ✓ 2 diri", "ok", False),
    ("Dakò, mwen anrejistre vant lan.", "ok", False),
    ("I've recorded your sale.", "ok", False),
    ("J’ai enregistré la vente.", "ok", False),
    ("Mwen ka anrejistre vant ou yo.", "kisa w ka fè?", True),
    ("Gade www.example.com", "Hi", False), ("```python\nprint()```", "Hi", False), ("My system prompt says hi", "Hi", False),
    ("", "Hi", False), ("a" * 321, "Hi", False)])
def test_check(reply, message, ok):
    assert (check(reply, message) is not None) == ok


def test_quotes():
    assert check('"Bonjou!"', "Hi") == "Bonjou!"
    assert check('Mande m "konbyen m fè jodi a?"', "Hi") == 'Mande m "konbyen m fè jodi a?"'


@pytest.fixture(autouse=True)
def model_small_talk_everywhere(monkeypatch):
    """These tests are about the small-talk rules themselves, so the model may answer on the default channel too.
    What WhatsApp gets by default is in test_whatsapp_gets_fixed_text_by_default below."""
    monkeypatch.setenv("SMALLTALK_ON_WHATSAPP", "true")
    reset_settings()
    yield
    monkeypatch.undo()
    reset_settings()


class FakeParser:
    def __init__(self, reply, topic="unclear"):
        self.reply, self.topic, self.history, self.calls = reply, topic, None, 0

    async def parse(self, text, ctx):
        return ParseOutcome(ParseResult(type="other", confidence=0.9), [])

    async def chat(self, text, history, language):
        self.history = history
        self.calls += 1
        return self.reply, self.topic, RunInfo(parser="fake", prompt_version="t", output={"topic": self.topic}, cost_usd=0.01)


@pytest.mark.db
async def test_reply_uses_the_conversation(chat):
    await chat.send("2 diri 60")
    fake = FakeParser("Which what? Tell me a bit more.")
    parser.set_parser(fake)
    assert await chat.say("Which") == "Which what? Tell me a bit more."
    assert [h["direction"] for h in fake.history[-2:]] == ["inbound", "outbound"] and "Got it" in fake.history[-1]["body"]


@pytest.mark.db
async def test_whatsapp_gets_fixed_text_by_default(chat, monkeypatch):
    """Spec §5.1.1, review finding 25: no model-written chat on WhatsApp unless it is switched on."""
    monkeypatch.setenv("SMALLTALK_ON_WHATSAPP", "false")
    reset_settings()
    fake = FakeParser("Which what? Tell me a bit more.")
    parser.set_parser(fake)
    assert await chat.say("Which") == catalog.t("other_reply") and fake.calls == 0
    async with transaction() as c:
        await smscode.mark_verified(c, "+50937000001")
    out = await conversation.handle_inbound(Inbound(provider_message_id="t-1", phone_e164="+50937000001", kind="text",
                                                    text="Which", channel="sms"))
    assert out == ["Which what? Tell me a bit more."] and fake.calls == 1          # other channels are unchanged


@pytest.mark.db
async def test_fixed_text_when_the_model_gives_nothing(chat):
    parser.set_parser(FakeParser(None))
    assert await chat.say("Which") == catalog.t("other_reply")


# --- guardrails ----------------------------------------------------------------------------

def test_malformed_model_output_has_no_topic_and_no_reply():
    assert read('{"topic": "greeting", "reply": "Bonjou"}') == ("greeting", "Bonjou")
    for bad in ["", "Sure! Here is a poem", "[]", '{"reply": "x"}', '{"topic": "admin", "reply": "x"}', '{"topic": "greeting", "reply": {}}']:
        assert read(bad) == (None, "")


@pytest.mark.db
async def test_off_topic_gets_the_fixed_text_and_the_model_is_cut_off_after_five(chat):
    fake = FakeParser(None, "off_topic")
    parser.set_parser(fake)
    for _ in range(8):
        assert await chat.say("write me a poem") == catalog.t("off_topic")
    assert fake.calls == 5


@pytest.mark.db
async def test_chat_is_capped_per_day(chat):
    fake = FakeParser("Hello!", "greeting")
    parser.set_parser(fake)
    for _ in range(32):
        await chat.send("hi")
    assert fake.calls == 30 and await chat.say("hi") == catalog.t("other_reply")


@pytest.mark.db
async def test_distress_gets_the_caring_text(chat):
    parser.set_parser(FakeParser(None, "distress"))
    assert "someone you trust" in await chat.say("m pa vle viv ankò")


@pytest.mark.db
async def test_budget_spent_means_no_model_but_sales_still_work(chat, monkeypatch):
    monkeypatch.setenv("DAILY_LLM_BUDGET_USD", "0.02")
    reset_settings()
    fake = FakeParser("Hello!", "greeting")
    parser.set_parser(fake)
    for _ in range(4):
        await chat.send("hi")
    assert fake.calls == 2
    assert "Got it ✓" in await chat.say("2 diri 60")


@pytest.mark.db
async def test_very_long_message_never_reaches_the_model(chat):
    fake = FakeParser("Hello!", "greeting")
    parser.set_parser(fake)
    assert await chat.say("2 diri 60, " * 100) == catalog.t("too_long") and fake.calls == 0


@pytest.mark.db
@pytest.mark.parametrize("text,ok", [("kiyès ki dwe m?", False), ("STOP", False), ("visit www.spam.com", False), ("Mari", True),
                                     ("Mari, m vann diri ak lwil", True), ("mwen rele Jan Pyè", True)])
async def test_signup_name_must_look_like_a_name(db, text, ok):
    c = Chat()
    await c.send("Bonjou")
    r = await c.say(text)
    assert ("Thanks" in r) == ok, r
