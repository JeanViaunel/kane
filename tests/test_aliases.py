"""A seller's own word for a product is learned from what she confirmed or kept using, never from one reading,
and a correction takes it back (review finding 15)."""
from __future__ import annotations

import pytest

from kane import ledger, parser
from kane.db import fetchall, fetchone, transaction
from kane.parser import ParseOutcome, RunInfo
from kane.rules_parser import RulesParser
from kane.schema import Item, ParseResult, Sale

pytestmark = pytest.mark.db


class Guesser:
    """Stands in for the model: reads "bagay blan" as rice with the confidence it is told, the rest by the rules."""

    def __init__(self, confidence: float = 0.9, guess: str = "diri"):
        self.confidence, self.guess = confidence, guess

    async def parse(self, text, ctx):
        if "bagay blan" in text:
            r = ParseResult(type="sale", confidence=self.confidence, sales=[Sale(
                items=[Item(product_raw="bagay blan", product_guess=self.guess, quantity=2)], total_amount=100)])
        else:
            r = RulesParser(ctx.known).parse(text, ctx.pending_kind)
        return ParseOutcome(r, [RunInfo(parser="fake-model", prompt_version="t", output=r.model_dump(), cost_usd=0.0)])


async def words() -> dict[str, tuple[str, str, int]]:
    """word -> (product, source, uses), the sellers' own words only."""
    async with transaction() as c:
        rows = await fetchall(c, """select a.alias_norm, p.canonical, a.source, a.support_count from product_aliases a
                                    join products p on p.id = a.product_id where a.seller_id is not null""")
    return {r["alias_norm"]: (r["canonical"], r["source"], r["support_count"]) for r in rows}


async def lexicon() -> dict[str, str]:
    async with transaction() as c:
        seller = await fetchone(c, "select id from sellers")
        return await ledger.load_lexicon(c, seller["id"])


async def test_one_reading_does_not_become_a_rule(chat):
    parser.set_parser(Guesser())
    assert "Got it ✓" in await chat.say("2 bagay blan 100")
    assert await words() == {"bagay blan": ("diri", "observed", 1)}
    assert "bagay blan" not in await lexicon()                        # counted, not used


async def test_a_word_used_three_times_without_a_correction_is_learned(chat):
    parser.set_parser(Guesser())
    for _ in range(2):
        await chat.say("2 bagay blan 100")
    assert "bagay blan" not in await lexicon()
    await chat.say("2 bagay blan 100")
    assert await words() == {"bagay blan": ("diri", "learned", ledger.ALIAS_MIN_USES)}
    assert (await lexicon())["bagay blan"] == "diri"


async def test_two_different_guesses_do_not_add_up(chat):
    model = Guesser()
    parser.set_parser(model)
    await chat.say("2 bagay blan 100")
    await chat.say("2 bagay blan 100")
    model.guess = "sik"
    await chat.say("2 bagay blan 100")
    assert "bagay blan" not in await lexicon()


async def test_cancelling_the_sale_takes_the_count_back(chat):
    parser.set_parser(Guesser())
    await chat.say("2 bagay blan 100")
    await chat.say("anile dènye vant lan")
    assert await words() == {}


async def test_cancelling_a_sale_unlearns_a_word_learned_from_use(chat):
    parser.set_parser(Guesser())
    for _ in range(3):
        await chat.say("2 bagay blan 100")
    await chat.say("anile dènye vant lan")
    assert "bagay blan" not in await lexicon()


async def test_a_yes_to_the_read_back_confirms_the_word_at_once(chat):
    parser.set_parser(Guesser(confidence=0.7))                         # unsure: Kanè reads the sale back
    assert "YES or NO" in await chat.say("2 bagay blan 100")
    assert await words() == {}
    await chat.say("wi")
    assert await words() == {"bagay blan": ("diri", "confirmed", 1)}
    assert (await lexicon())["bagay blan"] == "diri"


async def test_a_no_to_the_read_back_learns_nothing(chat):
    parser.set_parser(Guesser(confidence=0.7))
    await chat.say("2 bagay blan 100")
    await chat.say("non")
    assert await words() == {}


async def test_changing_the_product_removes_the_word_however_it_was_learned(chat):
    parser.set_parser(Guesser(confidence=0.7))
    await chat.say("2 bagay blan 100")
    await chat.say("wi")                                               # confirmed
    async with transaction() as c:
        seller = await fetchone(c, "select * from sellers")
        ev = await fetchone(c, "select * from sale_events order by created_at desc limit 1")
        await ledger.edit_sale(c, seller, ev, None, product_from="bagay blan", product_to="sik")
    assert await words() == {}


async def test_shipped_words_are_never_removed(chat):
    before = len(await lexicon())
    await chat.say("2 diri 100")
    await chat.say("anile dènye vant lan")
    assert len(await lexicon()) == before and "diri" in await lexicon()


async def test_the_migration_relabels_words_stored_as_confirmed_after_one_reading(chat):
    """Before this change every word was written as 'confirmed'. None came from a yes."""
    async with transaction() as c:
        seller = await fetchone(c, "select id from sellers")
        product = await fetchone(c, "select id from products where canonical = 'diri'")
        await c.execute("""insert into product_aliases (product_id, seller_id, alias_norm, alias_raw, source)
                           values (%s, %s, 'ti grenn', 'ti grenn', 'confirmed')""", (product["id"], seller["id"]))
        with open("migrations/012_alias_sources.sql") as f:
            await c.execute(f.read())
    assert await words() == {"ti grenn": ("diri", "learned", 1)}
    assert (await lexicon())["ti grenn"] == "diri"                     # still in use
