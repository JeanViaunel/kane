"""A note is confirmed by what it means, and each entry is saved on a typed yes (review.py).

The rules parser reads the notes here, as in every test without a model key. The model's side of it (a reading that
comes back as type "multi") is tested with a stand-in that answers what the prompt asks the model for."""
from __future__ import annotations

import datetime as dt

import pytest

from kane import catalog, channels, parser, stt
from kane.config import reset_settings
from kane.db import fetchall, fetchone, fetchval, transaction
from kane.parser import ParseOutcome, RunInfo, post_validate
from kane.schema import Entry, Item, ParseResult, Purchase, Sale
from tests.test_notes import OWNERS_NOTE

pytestmark = pytest.mark.db


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


async def q1(sql, *args):
    async with transaction() as c:
        return await fetchone(c, sql, args)


async def qall(sql, *args):
    async with transaction() as c:
        return await fetchall(c, sql, args)


async def saved() -> tuple[int, int]:
    return await qval("select count(*) from sale_events"), await qval("select count(*) from purchases")


async def owes(name: str) -> float:
    return float(await qval("""select coalesce(sum(d.amount), 0) from debt_entries d join customers c on c.id = d.customer_id
                               where c.name_raw = %s""", name))


@pytest.fixture
def listen(monkeypatch):
    """A voice note in Kreyòl: the download and the speech service are stand-ins, the rest is the real path."""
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


# --- the owner's voice note of December 22, 2026 ---------------------------------------------------

async def test_the_owners_note_is_said_back_by_its_meaning_and_saved_entry_by_entry(chat, listen):
    r = await listen(chat, OWNERS_NOTE)
    # Not the transcript: four numbered entries, and one question about the one part that is unclear.
    assert "I heard" not in r and "Ya, e m achte" not in r
    assert "1. Purchase: 3 mamit diri = 150 gourdes" in r
    assert "2. Tiandré took on credit: 1 kilo vyann = 200 gourdes" in r
    assert "3. Janèt took on credit: 1 pwa = 450 gourdes, will pay Thursday 31 December 2026" in r
    assert "4. Purchase: 5 sak sandeble = 10,000 gourdes, from Joseph" in r
    assert r.endswith("Line 1: Is 150 gourdes the price of each mamit, or of all of it (3 mamit diri)? Reply EACH or ALL.")
    assert await saved() == (0, 0)                                     # nothing is saved before the typed yes

    r = await chat.say("chak")
    assert "1. Purchase: 3 mamit diri, 150 gourdes each = 450 gourdes" in r
    assert r.endswith("or the number of the line that is wrong.") and await saved() == (0, 0)

    replies = await chat.send("wi")
    assert await saved() == (2, 2)
    ack = replies[0]
    assert "Purchase saved ✓ 3 mamit diri = 450 gourdes" in ack and "5 sak sandeble = 10,000 gourdes, from Joseph" in ack
    assert "Tiandré owes 200 gourdes now." in ack and "Janèt owes 450 gourdes now." in ack
    assert "Janèt said they will pay Thursday 31 December 2026." in ack
    assert await owes("Tiandré") == 200 and await owes("Janèt") == 450
    assert await qval("select due_on from debt_entries where due_on is not null") == dt.date(2026, 12, 31)
    bought = await qall("select total_amount, on_credit, supplier_id from purchases order by total_amount")
    assert [float(b["total_amount"]) for b in bought] == [450, 10000] and not any(b["on_credit"] for b in bought)
    assert await qval("select name_raw from suppliers where id = %s", bought[1]["supplier_id"]) == "Joseph"
    assert float(await qval("select unit_cost from purchase_items where product_norm = 'diri'")) == 150
    # Each entry belongs to the voice note that said it, not to the "wi".
    note = await q1("select id, kind from messages where transcript is not null")
    assert note["kind"] == "audio"
    assert await qval("select count(*) from sale_events where message_id = %s", note["id"]) == 2
    assert await qval("select count(*) from purchases where message_id = %s", note["id"]) == 2


async def test_the_owners_note_in_kreyol(chat, listen):
    catalog.LANG = 0
    r = await listen(chat, OWNERS_NOTE)
    assert r == ("Men sa m konprann:\n"
                 "1. Acha: 3 mamit diri = 150 goud\n"
                 "2. Tiandré pran a kredi: 1 kilo vyann = 200 goud\n"
                 "3. Janèt pran a kredi: 1 pwa = 450 goud, l ap peye Jedi 31 desanm 2026\n"
                 "4. Acha: 5 sak sandeble = 10,000 goud, nan men Joseph\n\n"
                 "Liy 1: Èske 150 goud se pri chak mamit, oswa pri tout 3 mamit diri yo? Reponn CHAK oswa TOUT.")
    r = await chat.say("TOUT")
    assert "1. Acha: 3 mamit diri = 150 goud\n" in r
    assert r.endswith("Reponn WI pou m anrejistre tout, NON pou m pa anrejistre anyen, oswa nimewo liy ki pa bon an.")
    await chat.say("WI")
    assert float(await qval("select total_amount from purchases order by total_amount limit 1")) == 150


# --- several entries: yes, no, and the number of a line ---------------------------------------------

NOTE = "m achte 1 galon lwil 1200 nan men Madan Jak. Jan pran 2 diri a kredi pou 60 goud. Mari pran 1 diri a kredi pou 30 goud"


async def test_a_typed_note_with_several_entries_is_said_back_before_it_is_saved(chat):
    r = await chat.say(NOTE)
    assert "1. Purchase: 1 galon lwil = 1,200 gourdes, from Madan Jak" in r
    assert "2. Jan took on credit: 2 diri = 60 gourdes" in r and "3. Mari took on credit: 1 diri = 30 gourdes" in r
    assert "Reply YES to save them all" in r and await saved() == (0, 0)
    r = await chat.say("wi")
    assert await saved() == (2, 1) and await owes("Jan") == 60 and await owes("Mari") == 30
    assert "Purchase saved ✓" in r and "Jan owes 60 gourdes now." in r and "Mari owes 30 gourdes now." in r


async def test_no_saves_nothing(chat):
    await chat.say(NOTE)
    assert await chat.send("non") == [catalog.t("review_cancelled")]
    assert await saved() == (0, 0) and await qval("select count(*) from pending_prompts") == 0
    assert "Got it ✓" in await chat.say("2 diri 60")                   # and the next message is read as usual


async def test_the_number_of_a_line_lets_her_remove_it(chat):
    await chat.say(NOTE)
    assert await chat.send("2") == [catalog.t("review_q_fix", n=2)]
    r = await chat.say("RETIRE")
    assert r.startswith(catalog.t("review_removed", n=2)) and "Jan took" not in r
    assert "2. Mari took on credit: 1 diri = 30 gourdes" in r          # the lines are numbered again
    await chat.say("wi")
    assert await saved() == (1, 1) and await owes("Jan") == 0 and await owes("Mari") == 30


async def test_the_number_of_a_line_lets_her_write_it_again(chat):
    await chat.say(NOTE)
    await chat.say("2")
    r = await chat.say("Jan pran 3 diri a kredi pou 90 goud")
    assert "2. Jan took on credit: 3 diri = 90 gourdes" in r and "Reply YES to save them all" in r
    assert await saved() == (0, 0)
    await chat.say("wi")
    assert await owes("Jan") == 90 and await owes("Mari") == 30


async def test_one_clear_typed_entry_is_saved_at_once_and_the_read_back_stays_open(chat):
    await chat.say(NOTE)
    r = await chat.say("2 diri 60")                                    # not yes, not no, not about a line
    assert "Got it ✓" in r and await saved() == (1, 0)                 # saved at once, as a typed entry always is
    assert catalog.t("review_still_open") in r and "Reply YES to save them all" in r
    await chat.say("wi")                                               # the note was not thrown away
    assert await saved() == (3, 1)


# --- one question at a time, about the part that is unclear ------------------------------------------

async def test_a_part_that_cannot_be_read_is_quoted_and_can_be_skipped_or_written_again(chat):
    note = "M achte 3 mamit diri 400, chak mamit 150. Jan pran 2 lwil a kredi pou 80 goud"
    r = await chat.say(note)
    assert "1. (a part I did not understand)" in r and "2. Jan took on credit: 2 lwil = 80 gourdes" in r
    assert 'Line 1: I did not understand this part: "M achte 3 mamit diri 400, chak mamit 150".' in r
    assert "Jan pran" not in r.split("Line 1:")[1]                     # only that part is quoted, not the note
    r = await chat.say("m achte 3 mamit diri 450")
    assert "1. Purchase: 3 mamit diri = 450 gourdes" in r and "Reply YES to save them all" in r
    await chat.say("wi")
    assert await saved() == (1, 1)


async def test_skipping_the_unclear_part_leaves_the_rest(chat):
    await chat.say("M achte 3 mamit diri 400, chak mamit 150. Jan pran 2 lwil a kredi pou 80 goud")
    r = await chat.say("PASE")
    assert r.startswith(catalog.t("review_removed", n=1))
    assert "I understood: Jan took on credit: 2 lwil = 80 gourdes. Is that right?" in r     # one entry left: yes or no
    await chat.say("wi")
    assert await saved() == (1, 0) and await owes("Jan") == 80


async def test_a_missing_price_and_a_missing_name_are_asked_one_after_the_other(chat):
    r = await chat.say("m achte 2 sak chabon a kredi. Jan pran 2 lwil a kredi")
    assert r.endswith("Line 1: Who did you buy 2 sak chabon from on credit? (you can reply SKIP)")
    r = await chat.say("Bòs Pyè")
    assert r == "Line 1: How much did you pay for 2 sak chabon? (you can reply SKIP)"
    r = await chat.say("2500")
    assert r == "Line 2: How much for 2 lwil? (you can reply SKIP)"
    r = await chat.say("pase")
    assert "1. Purchase: 2 sak chabon = 2,500 gourdes, from Bòs Pyè, on credit" in r
    assert "2. Jan took on credit: 2 lwil (no price)" in r
    replies = await chat.send("wi")
    assert await saved() == (1, 1)
    assert float(await qval("select sum(amount) from supplier_entries")) == 2500
    # What was asked here is not asked again after the save ("How much is it?").
    assert not any(catalog.t("ask_purchase_amount") in x or "How much is it" in x for x in replies)


async def test_a_number_answers_how_much_even_when_it_reads_as_no(chat, listen):
    """"2" is the old short "no". Asked "how much?", it is an amount."""
    r = await listen(chat, "Jan pran yon diri a kredi")
    assert r == "How much for 1 diri? (you can reply SKIP)"
    r = await chat.say("2")
    assert r.startswith("I understood: Jan took on credit: 1 diri = 2 gourdes.")
    await chat.say("wi")
    assert await owes("Jan") == 2


# --- one voice note, one entry ---------------------------------------------------------------------

async def test_one_spoken_sale_is_said_back_by_its_meaning(chat, listen):
    r = await listen(chat, "Mwen vann de mamit diri pou san goud.")
    assert r == "I understood: Sale: 2 mamit diri = 100 gourdes. Is that right? Reply YES or NO."
    assert await saved() == (0, 0)
    assert "100 gourdes" in await chat.say("wi") and await saved() == (1, 0)


async def test_no_to_one_spoken_entry_asks_her_to_type_it(chat, listen):
    await listen(chat, "Mwen vann de mamit diri pou san goud.")
    assert await chat.send("non") == [catalog.t("voice_retype")] and await saved() == (0, 0)


async def test_a_spoken_yes_or_line_number_never_confirms(chat, listen):
    await listen(chat, NOTE)
    assert await listen(chat, "wi") == catalog.t("voice_type_yes")
    assert await listen(chat, "2") == catalog.t("voice_type_yes")
    assert await saved() == (0, 0)
    await chat.say("wi")
    assert await saved() == (2, 1)


async def test_a_spoken_answer_to_a_question_of_the_read_back_is_read_back_then_used(chat, listen):
    await listen(chat, "Jan pran de diri a kredi")
    assert await listen(chat, "san goud") == catalog.t("voice_readback", transcript="san goud")
    r = await chat.say("wi")                                           # typed: now "san goud" answers "how much?"
    assert r.startswith("I understood: Jan took on credit: 2 diri = 100 gourdes.")
    await chat.say("wi")
    assert await owes("Jan") == 100


async def test_a_note_with_entries_is_not_taken_for_the_answer_to_an_open_question(chat, listen):
    """After a purchase Kanè asks how many mamit a sack gives. A long note sent next is a note, not that answer."""
    assert "How many" in await chat.say("m achte 1 sak diri 3500")
    r = await listen(chat, NOTE)
    assert "Here is what I understood:" in r and "I heard" not in r
    await chat.say("wi")
    assert await saved() == (2, 2)


async def test_a_reading_too_unsure_to_state_is_not_dressed_up_as_one(chat, listen):
    class Unsure:
        async def parse(self, text, ctx):
            r = ParseResult(type="sale", confidence=0.4, sales=[Sale(items=[Item(product_raw="diri", quantity=2)])])
            return ParseOutcome(r, [RunInfo(parser="fake-model", prompt_version="t")])
    parser.set_parser(Unsure())
    r = await listen(chat, "krrr diri shhh")
    assert r == catalog.t("voice_heard", transcript="krrr diri shhh") + "\n" + catalog.t("rephrase")
    assert await qval("select count(*) from pending_prompts") == 0


# --- questions the save opens are asked one after the other -----------------------------------------

async def test_follow_up_questions_wait_their_turn_and_none_is_lost(chat):
    await chat.say("Jan pran 1 diri a kredi pou 30 goud")
    await chat.say("Mari pran 1 diri a kredi pou 30 goud")
    await chat.say("Jann pran 1 lwil a kredi pou 40 goud. Marie pran 1 lwil a kredi pou 40 goud")
    replies = await chat.send("wi")
    assert replies[-1] == catalog.t("customer_same", new="Jann", old="Jan")        # one question, not two
    assert not any("Marie" in x and "same person" in x for x in replies)
    replies = await chat.send("wi")                                     # yes: Jann is Jan
    assert replies[-1] == catalog.t("customer_same", new="Marie", old="Mari")       # then the one that waited
    assert await owes("Jan") == 70
    await chat.say("non")                                              # no: Marie is someone else
    assert await owes("Mari") == 30 and await owes("Marie") == 40
    assert await qval("select count(*) from pending_prompts") == 0


async def test_a_payment_that_needs_a_question_is_asked_first_and_then_recorded(chat):
    """"Jak peye 20" with only a Jan on record: nothing is put on Jan before she says so. That question comes
    before the others, because until it is answered the payment is not saved."""
    await chat.say("Jan pran 2 diri a kredi pou 60 goud")
    await chat.say("m achte 2 sak chabon 2500. Jak peye 20")
    replies = await chat.send("wi")
    assert replies[-1] == catalog.t("customer_same", new="Jak", old="Jan") and await owes("Jan") == 60
    replies = await chat.send("wi")
    assert await owes("Jan") == 40
    assert "How many" in replies[-1]                                   # the sack question waited behind it


# --- a reading from the model ------------------------------------------------------------------------

class Model:
    """Answers what the prompt (rules 25 to 27) asks the model for; the checks every model answer goes through run."""

    def __init__(self, result: ParseResult):
        self.result = result

    async def parse(self, text, ctx):
        r = post_validate(self.result.model_copy(deep=True), text)
        r.parser = "fake-model"
        return ParseOutcome(r, [RunInfo(parser="fake-model", prompt_version="t", output=r.model_dump())])


def as_the_model_would_read_it() -> ParseResult:
    return ParseResult(type="multi", confidence=0.95, entries=[
        Entry(kind="purchase", source_text="m achte twa mamit diri ... Chak grenn mamit la pou 150 goud",
              purchase=Purchase(items=[Item(product_raw="diri peyi", product_guess="diri", quantity=3, unit="mamit", unit_price=150)],
                                currency_raw="goud")),
        Entry(kind="debt", source_text="Tiandré te achte yon kilo vyann nan menm kredi, e pou 200 goud",
              sale=Sale(items=[Item(product_raw="vyann", quantity=1, unit="kilo")], total_amount=200, currency_raw="goud",
                        on_credit=True, customer_raw="Tiandré")),
        Entry(kind="debt", source_text="Janèt achte 450 goud pwa nan menm, e a kredi, l ap peye mwen jedi",
              sale=Sale(items=[Item(product_raw="pwa", product_guess="pwa", quantity=1)], total_amount=450, currency_raw="goud",
                        on_credit=True, customer_raw="Janèt", due_hint="jedi k ap vini an")),
        Entry(kind="purchase", source_text="Mwen achte senk sak sandeblé pou 10 mil goud, nan men Joseph, mwen peye li kach",
              purchase=Purchase(items=[Item(product_raw="sandeblé", quantity=5, unit="sak")], total_amount=10000,
                                currency_raw="goud", supplier_raw="Joseph")),
    ])


async def test_a_model_reading_with_several_entries_goes_through_the_same_read_back(chat, listen):
    parser.set_parser(Model(as_the_model_would_read_it()))
    r = await listen(chat, OWNERS_NOTE)
    assert "1. Purchase: 3 mamit diri, 150 gourdes each = 450 gourdes" in r        # 3 x 150 is worked out by Kanè
    assert "3. Janèt took on credit: 1 pwa = 450 gourdes, will pay Thursday 31 December 2026" in r
    assert r.endswith("or the number of the line that is wrong.")                  # the model settled "each": no question
    await chat.say("wi")
    assert await saved() == (2, 2) and await owes("Tiandré") == 200 and await owes("Janèt") == 450
    assert await qval("select count(*) from parse_runs where parser = 'fake-model'") == 1


async def test_an_amount_the_seller_did_not_say_never_reaches_the_read_back(chat):
    invented = as_the_model_would_read_it()
    invented.entries[1].sale.total_amount = 250                        # she said 200
    parser.set_parser(Model(invented))
    r = await chat.say(OWNERS_NOTE)
    assert "250" not in r and "2. Tiandré took on credit: 1 kilo vyann (no price)" in r
    assert r.endswith("Line 2: How much for 1 kilo vyann? (you can reply SKIP)")   # asked, not guessed


async def test_a_typed_entry_whose_amount_may_be_for_each_or_for_all_is_asked_first(chat):
    parser.set_parser(Model(ParseResult(type="purchase", confidence=0.95, purchase=Purchase(
        items=[Item(product_raw="diri", product_guess="diri", quantity=3, unit="mamit")], total_amount=150, each_or_total=True))))
    r = await chat.say("m achte 3 mamit diri, m achte l pou 150, chak mamit 150")
    assert r == "Is 150 gourdes the price of each mamit, or of all of it (3 mamit diri)? Reply EACH or ALL."
    assert await saved() == (0, 0)
    assert (await chat.say("chak")).startswith("I understood: Purchase: 3 mamit diri, 150 gourdes each = 450 gourdes.")
    await chat.say("wi")
    assert float(await qval("select total_amount from purchases")) == 450


def test_model_answers_are_checked_entry_by_entry():
    r = post_validate(as_the_model_would_read_it(), OWNERS_NOTE)
    rice = r.entries[0].purchase.items[0]
    assert r.type == "multi" and rice.unit_price == 150 and rice.line_amount == 450 and r.confidence == 0.95
    # An entry that loses its only amount and has no goods cannot be saved: it becomes a question.
    bad = ParseResult(type="multi", confidence=0.95, entries=[
        Entry(kind="sale", sale=Sale(total_amount=999)), Entry(kind="sale", sale=Sale(total_amount=200))])
    out = post_validate(bad, OWNERS_NOTE)
    assert [e.kind for e in out.entries] == ["unclear", "sale"] and out.confidence <= 0.7
    # One entry is not a list.
    one = post_validate(ParseResult(type="multi", confidence=0.9, entries=[Entry(kind="sale", sale=Sale(total_amount=200))]),
                        OWNERS_NOTE)
    assert one.type == "sale" and one.sales[0].total_amount == 200 and one.entries == []
