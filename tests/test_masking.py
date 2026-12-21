"""Names and phone numbers stay out of what goes to a model provider (review finding 11)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from kane import catalog, parser
from kane.config import reset_settings
from kane.masking import Mask
from kane.parser import ClaudeParser, ParseContext, ParseOutcome, RunInfo
from kane.schema import ParseResult

NAMES = [("seller", "Mari"), ("customer", "Jan"), ("customer", "Madan Jak"), ("customer", "Jak"), ("customer", "Élise"),
         ("supplier", "Tipye")]


@pytest.mark.parametrize("text,sent", [
    ("Madan Jak pran 2 diri a kredi", "Kliyan_B pran 2 diri a kredi"),             # the long name first, not "Jak" inside it
    ("jak peye 50", "Kliyan_C peye 50"), ("m dwe tipye 300", "m dwe Founise_A 300"),
    ("elise peye 100", "Kliyan_D peye 100"),                                       # accents and capitals aside
    ("Thanks Mari! OK ✓ Jan owes 100 gourdes.", "Thanks Machann_A! OK ✓ Kliyan_A owes 100 gourdes."),
    ("ki jan ou ye", "ki jan ou ye"),                                              # "jan" the everyday word is left alone
    ("rele m nan 37001234 oswa +50937001234", "rele m nan [telefon] oswa [telefon]"),
    ("2 diri 1500000", "2 diri 1500000"), ("jakmel", "jakmel"), ("2 diri 60", "2 diri 60")])
def test_hide(text, sent):
    assert Mask(NAMES).hide(text) == sent


def test_names_come_back_as_they_are_in_the_notebook():
    m = Mask(NAMES)
    assert m.show(m.hide("madan jak pran 2 diri, tipye tou")) == "Madan Jak pran 2 diri, Tipye tou"
    assert m.show("kliyan_b peye") == "Madan Jak peye"                  # whatever capitals the model answers with
    assert m.show("Kliyan_ZZ") == "Kliyan_ZZ"                           # not one of ours: left as it is


def test_a_product_word_is_never_treated_as_a_name():
    assert Mask([("customer", "Diri")], product_words={"diri"}).hide("2 diri 60") == "2 diri 60"


def test_switched_off_changes_nothing():
    assert Mask(NAMES, enabled=False).hide("Jan peye 50, rele 37001234") == "Jan peye 50, rele 37001234"


def _resp(data: dict):
    return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(data))],
                           usage=SimpleNamespace(input_tokens=900, output_tokens=80, cache_read_input_tokens=0,
                                                 cache_creation_input_tokens=0))


class Recorder:
    """Stands in for the provider: keeps what it was sent and answers with the stand-in it was given."""

    def __init__(self, answer: dict):
        self.sent: list[str] = []
        outer = self

        class _Messages:
            async def create(self, **kw):
                outer.sent.append(kw["messages"][0]["content"])
                return _resp(answer)
        self.messages = _Messages()


CTX = dict(names=NAMES, pending_question="Is Jak the same person as Jan? Reply YES or NO.",
           history=[("Seller", "Madan Jak pran 2 diri 100 a kredi"), ("Kanè", "Thanks Mari. OK ✓ Madan Jak owes you 100 gourdes. Call 37001234.")],
           examples=[("Jan peye 50", {"type": "debt_payment", "debt_payment": {"customer_raw": "Jan", "amount": 50}})])
PAYMENT = {"type": "debt_payment", "confidence": 0.95, "debt_payment": {"customer_raw": "Kliyan_B", "amount": 50}}


async def test_no_known_name_or_phone_number_reaches_the_provider_and_the_answer_has_the_real_name():
    client = Recorder(PAYMENT)
    out = await ClaudeParser(client=client, model="claude-haiku-5-5", escalation_model=None, effort="low").parse(
        "madan jak peye 50", ParseContext(**CTX))
    sent = client.sent[0]
    for secret in ("Jak", "jak", "Jan", "Mari", "Tipye", "37001234"):
        assert secret not in sent, secret
    assert "Message: Kliyan_B peye 50" in sent and "Kliyan_B owes you 100" in sent and "Is Kliyan_C the same person as Kliyan_A?" in sent
    assert "stand for people's names" in sent                           # the model is told how to read them
    assert out.result.debt_payment.customer_raw == "Madan Jak"          # back before anything is saved
    assert "Jak" not in json.dumps(out.runs[0].output)                  # and the stored model output has no name either


async def test_with_masking_off_the_message_goes_as_written(monkeypatch):
    monkeypatch.setenv("MASK_NAMES", "false")
    reset_settings()
    client = Recorder({**PAYMENT, "debt_payment": {"customer_raw": "madan jak", "amount": 50}})
    await ClaudeParser(client=client, model="claude-haiku-5-5", escalation_model=None, effort="low").parse(
        "madan jak peye 50", ParseContext(**CTX))
    assert "Message: madan jak peye 50" in client.sent[0] and "stand for" not in client.sent[0]
    monkeypatch.undo()
    reset_settings()


class Echo:
    """A model stand-in for the whole chat: records the context it gets and pays the customer it was shown."""

    def __init__(self):
        self.ctx, self.texts, self.history = None, [], None

    async def parse(self, text, ctx):
        self.ctx = ctx
        sent, sent_ctx, mask = parser.masked(text, ctx)
        self.texts.append(sent)
        r = ParseResult(type="debt_payment", confidence=0.95,
                        debt_payment={"customer_raw": sent.split()[0], "amount": 50}) if "peye" in sent else \
            ParseResult(type="other", confidence=0.9)
        return ParseOutcome(parser.unmasked(r, mask), [RunInfo(parser="fake-model", prompt_version="t", cost_usd=0.0)])

    async def chat(self, text, history, language):
        self.texts.append(text)
        self.history = history
        return "Kliyan_A is doing fine!", "greeting", RunInfo(parser="fake", prompt_version="t", output={"topic": "greeting"}, cost_usd=0.0)


@pytest.mark.db
async def test_in_a_chat_the_context_carries_the_names_to_hide_and_the_payment_lands_on_the_real_customer(chat):
    await chat.say("Jak pran 2 diri 100 a kredi")
    model = Echo()
    parser.set_parser(model)
    r = await chat.say("Jak te peye 50 maten an wi")                    # not a line the rules settle alone
    assert ("customer", "Jak") in model.ctx.names and ("seller", "Mari") in model.ctx.names
    assert model.texts[-1].startswith("Kliyan_A ") and "Jak paid 50" in r


@pytest.mark.db
async def test_small_talk_is_masked_too(chat, monkeypatch):
    monkeypatch.setenv("SMALLTALK_ON_WHATSAPP", "true")
    reset_settings()
    await chat.say("Jak pran 2 diri 100 a kredi")
    model = Echo()
    parser.set_parser(model)
    r = await chat.say("how is Jak doing these days my friend")
    assert model.texts[-1] == "how is Kliyan_A doing these days my friend"
    assert all("Jak" not in h["body"] for h in model.history)
    assert r in ("Jak is doing fine!", catalog.t("other_reply"))        # the reply names the real person, or is the fixed text
    monkeypatch.undo()
    reset_settings()


@pytest.mark.db
async def test_the_privacy_page_says_what_is_sent(db, monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from kane.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as h:
        assert "replaced by placeholder words" in (await h.get("/privacy")).text
        monkeypatch.setenv("MASK_NAMES", "false")
        reset_settings()
        page = (await h.get("/privacy")).text
        assert "including the names in them" in page and "placeholder" not in page
    monkeypatch.undo()
    reset_settings()


def test_strict_replaces_an_everyday_name_in_lower_case_too():
    assert Mask([("customer", "Jan")], strict=True).hide("jan peye 50") == "Kliyan_A peye 50"
    assert Mask([("customer", "Jan")]).hide("jan peye 50") == "jan peye 50"


@pytest.mark.db
async def test_a_labelled_example_is_stored_without_names_or_phone_numbers(chat):
    """Review finding 23. The example comes from a correction of a credit sale to a named customer."""
    from kane.db import fetchone, transaction
    await chat.say("Jan pran 2 diri 60 a kredi")
    await chat.say("non, se te lwil pa diri")
    async with transaction() as c:
        row = await fetchone(c, "select * from labeled_examples")
        ids = [str(v) for v in (await fetchone(c, "select s.id as a, c.id as b from sellers s, customers c")).values()]
    assert row is not None and row["anonymized"]
    stored = json.dumps([row["input_text"], row["model_output"], row["gold_output"]])
    assert "jan" not in stored.lower()
    assert row["input_text"] == "Kliyan_A pran 2 diri 60 a kredi" and row["model_output"]["sales"][0]["customer_raw"] == "Kliyan_A"
    assert not any(i in stored for i in ids) and "seller_id" not in stored      # nothing that points back at her rows


@pytest.mark.db
async def test_examples_written_before_are_marked_and_not_shareable(chat):
    from kane.db import fetchone, transaction
    async with transaction() as c:
        seller = await fetchone(c, "select id from sellers")
        await c.execute("""insert into labeled_examples (seller_id, input_text, input_kind, model_output, gold_output,
                           label_source, model_version, shareable, anonymized)
                           values (%s, 'Jan peye 50', 'text', '{}', '{}', 'staff', 'm', true, false)""", (seller["id"],))
        with open("migrations/014_examples_anonymized.sql") as f:
            await c.execute(f.read())
        row = await fetchone(c, "select shareable, anonymized from labeled_examples")
    assert row == {"shareable": False, "anonymized": False}
