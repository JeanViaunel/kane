"""A note that reports several things, read by the rules (notes.py): where it is cut, and what each part says.
Pure functions: no database."""
from __future__ import annotations

import pytest

from kane.normalize import words_to_digits
from kane.rules_parser import RulesParser
from kane.schema import Entry, Item, ParseResult, Purchase, Sale, entries_of, settle

KNOWN = {"diri": "diri", "pwa": "pwa", "lwil": "lwil", "savon": "savon", "chabon": "chabon"}

# The voice note the owner tested on December 22, 2026, as speech-to-text wrote it ("nan menm" is "nan men m",
# "diri peye" is probably "diri peyi", "sandeblé" is unclear). Kanè answered with these same words and "Se sa?".
OWNERS_NOTE = ("Ya, e m achte twa mamit diri, e diri ke m achte a se yon diri peye. M achte l pou 150 goud. "
               "Chak grenn mamit la pou 150 goud. Epi Tiandré te achte yon kilo vyann nan menm kredi, e pou 200 goud, "
               "donk Tiandré dwe m. E Janèt achte 450 goud pwa nan menm, e a kredi, li di l ap peye mwen jedi, "
               "jedi k ap vini an. Mwen achte senk sak sandeblé pou 10 mil goud, e nan men vwazen bò lakay la, Joseph, "
               "e donk mwen peye li kach.")


def read(text: str) -> ParseResult:
    return RulesParser(KNOWN).parse(text)


def goods(part) -> list[tuple]:
    return [(i.product_raw, i.quantity, i.unit) for i in part.items]


def test_the_owners_note_is_four_entries_not_one_wrong_sale():
    r = read(OWNERS_NOTE)
    assert r.type == "multi" and [e.kind for e in r.entries] == ["purchase", "debt", "debt", "purchase"]
    rice, meat, beans, bran = r.entries
    # 1. Three mamit of rice. "For 150" and "each mamit for 150" were both said: asked, not guessed.
    assert goods(rice.purchase) == [("diri", 3, "mamit")]
    assert rice.purchase.total_amount == 150 and rice.purchase.each_or_total and not rice.purchase.on_credit
    # 2. Tiandré, one kilo of meat, 200 gourdes, on credit ("nan menm" is not a supplier).
    assert goods(meat.sale) == [("vyann", 1, "kilo")] and meat.sale.total_amount == 200
    assert meat.sale.on_credit and meat.sale.customer_raw == "Tiandré"
    # 3. Janèt, beans for 450 gourdes, on credit, pays Thursday.
    assert goods(beans.sale) == [("pwa", 1, None)] and beans.sale.total_amount == 450
    assert beans.sale.on_credit and beans.sale.customer_raw == "Janèt" and beans.sale.due_hint == "jedi"
    # 4. Five sacks for 10,000 gourdes from Joseph (the name, not "the neighbour next door"), paid cash.
    assert goods(bran.purchase) == [("sandeble", 5, "sak")] and bran.purchase.total_amount == 10000
    assert bran.purchase.supplier_raw == "Joseph" and not bran.purchase.on_credit
    # Each entry knows the words it came from, so a question can quote that part and not the whole note.
    assert meat.source_text.startswith("Tiandré te achte yon kilo vyann") and "Janèt" not in meat.source_text


@pytest.mark.parametrize("text,kinds", [
    ("Jan pran 2 diri a kredi, Mari pran 1 lwil a kredi", ["debt", "debt"]),
    ("m achte 1 sak diri 3500 nan men Madan Jak. Jan pran 2 diri a kredi pou 60 goud. Mari peye 100",
     ["purchase", "debt", "debt_payment"]),
    ("2 diri 60, epi m achte 1 galon lwil 1200", ["sale", "purchase"]),
    ("2 diri 60, 1 lwil 40, Jan pran 1 savon a kredi", ["sale", "sale", "debt"]),
    ("M vann 2 diri 60. Jan peye m 100 goud. M achte 5 sak chabon, 2500 goud, a kredi nan men Bòs Pyè",
     ["sale", "debt_payment", "purchase"]),
    ("m dwe Tipye 400 dola, m achte 1 kes let nan men l", ["supplier", "purchase"]),
    ("Bonjou Kanè, kijan ou ye? M achte 2 sak diri 7000. Jan pran 1 lwil a kredi 40 goud", ["purchase", "debt"]),
])
def test_a_note_is_cut_where_a_new_thing_starts(text, kinds):
    r = read(text)
    assert r.type == "multi" and [e.kind for e in r.entries] == kinds


@pytest.mark.parametrize("text,kind", [
    ("2 diri 60, 1 lwil 40", "sale"),                                  # plain sales: a list, as before
    ("m achte 2 sak diri 7000 nan men Madan Jak, m bay 4000", "purchase"),   # one purchase, part paid
    ("Jan pran 2 diri a kredi", "debt"),
    ("m achte 1 sak diri 3500", "purchase"),
    ("Jan peye 50", "debt_payment"),
    ("konbyen m fè jodi a?", "question"),
    ("wi", "prompt_answer"),
])
def test_a_message_that_starts_one_thing_is_read_as_before(text, kind):
    r = read(text)
    assert r.type == kind and r.entries == []


def test_what_is_said_after_a_thing_belongs_to_it():
    r = read("M vann 2 diri 60. Jan peye m 100 goud. M achte 5 sak chabon, 2500 goud, a kredi nan men Bòs Pyè")
    coal = r.entries[2].purchase
    assert goods(coal) == [("chabon", 5, "sak")] and coal.total_amount == 2500 and coal.on_credit
    assert coal.supplier_raw == "Bòs Pyè"                              # as she said it, accents and capitals kept
    assert r.entries[1].debt_payment.customer_raw == "Jan" and r.entries[1].debt_payment.amount == 100


def test_lines_with_their_own_amounts_and_a_promise_to_pay():
    r = read("Mwen achte 2 sak diri pou 7000, 3 galon lwil pou 3600. Mari achte 2 diri, 1 lwil, 150 goud, l ap peye demen")
    bought, sold = r.entries
    assert [(i.product_raw, i.line_amount) for i in bought.purchase.items] == [("diri", 7000), ("lwil", 3600)]
    assert bought.purchase.total_amount is None                        # the ledger adds the two lines up
    assert sold.kind == "debt" and sold.sale.total_amount == 150 and sold.sale.due_hint == "demen"
    assert sold.sale.customer_raw == "Mari"                            # "she'll pay tomorrow" is a credit sale


@pytest.mark.parametrize("text,total,line,ask", [
    ("M achte 3 mamit diri 150, chak mamit 150. Jan pran 2 lwil", 150, None, True),     # said both ways: asked
    ("M achte 3 mamit diri 450, chak mamit 150. Jan pran 2 lwil", 450, 450, False),     # the two agree
    ("M achte 3 mamit diri, 150 goud chak. Jan pran 2 lwil", None, 450, False),         # each: 3 x 150, worked out here
])
def test_each_or_all(text, total, line, ask):
    rice = read(text).entries[0].purchase
    assert (rice.total_amount, rice.items[0].line_amount, rice.each_or_total) == (total, line, ask)


def test_a_part_that_cannot_be_read_is_kept_as_unclear_with_its_own_words():
    r = read("M achte 3 mamit diri 400, chak mamit 150. Jan pran 2 lwil")      # 400 is neither 150 nor 3 x 150
    assert [e.kind for e in r.entries] == ["unclear", "sale"]
    assert r.entries[0].source_text == "M achte 3 mamit diri 400, chak mamit 150"


def test_a_relative_clause_is_not_a_customer():
    # "diri ke m achte a" is "the rice that I bought", not someone called "Diri ke m" who bought something.
    r = read("M achte 3 mamit diri, diri ke m achte a se diri peyi. Jan pran 2 lwil a kredi")
    assert [e.kind for e in r.entries] == ["purchase", "debt"]


@pytest.mark.parametrize("text,want", [
    ("10 mil goud", "10000 goud"), ("2 mil senksan goud", "2500 goud"), ("3 mil de diri", "3000 2 diri"),
    ("dis mil", "10000"), ("2 diri 1000", "2 diri 1000")])
def test_digits_before_the_word_for_a_thousand(text, want):
    assert words_to_digits(text) == want


@pytest.mark.parametrize("text,qty,each,line", [
    ("2 diri 30 chak", 2, 30, 60), ("3 mamit diri 150 goud chak", 3, 150, 450),
    ("3 mamit diri chak grenn mamit la pou 150 goud", 3, 150, 450)])
def test_a_price_for_each_is_not_the_total(text, qty, each, line):
    r = read(text)
    it = r.sales[0].items[0]
    assert r.type == "sale" and (it.quantity, it.unit_price, it.line_amount) == (qty, each, line)
    assert r.sales[0].total_amount is None


def test_a_price_statement_with_each_is_still_a_price():
    assert read("lwil 40 goud chak").type == "price_statement"


def test_entries_of_a_single_message():
    assert [e.kind for e in entries_of(read("2 diri 60, 1 lwil 40"))] == ["sale", "sale"]
    assert [e.kind for e in entries_of(read("Jan pran 2 diri a kredi"))] == ["debt"]
    assert [e.kind for e in entries_of(read("m achte 1 sak diri 3500"))] == ["purchase"]
    assert entries_of(read("konbyen m fè jodi a?")) == []


def test_an_entry_without_its_part_is_unclear_and_one_entry_is_not_a_list():
    assert Entry(kind="purchase").kind == "unclear" and Entry(kind="sale", sale=Sale()).kind == "unclear"
    one = settle(ParseResult(type="multi", confidence=0.9, entries=[
        Entry(kind="purchase", purchase=Purchase(items=[Item(product_raw="diri", quantity=3, unit_price=150)]))]))
    assert one.type == "purchase" and one.entries == [] and one.purchase.items[0].line_amount == 450


def test_each_or_all_is_only_kept_where_it_can_be_asked():
    s = Sale(items=[Item(product_raw="diri", quantity=1)], total_amount=150, each_or_total=True)     # one unit: no question
    two = Sale(items=[Item(product_raw="diri", quantity=2), Item(product_raw="lwil", quantity=1)], total_amount=150, each_or_total=True)
    ok = Sale(items=[Item(product_raw="diri", quantity=3)], total_amount=150, each_or_total=True)
    settle(ParseResult(type="sale", confidence=0.9, sales=[s, two, ok]))
    assert (s.each_or_total, two.each_or_total, ok.each_or_total) == (False, False, True)


@pytest.mark.parametrize("text", [
    "M vann 3 mamit diri, 150 goud chak",                  # the price comes after a comma
    "m vann 3 mamit diri pou 150 goud chak",               # 'pou' here is not a bundle of three for 150
    "mwen vann 3 mamit diri, chak mamit 150 goud",
])
def test_a_sale_said_with_its_verb_and_a_price_for_each(text):
    r = read(text)
    assert r.type == "sale" and len(r.sales) == 1
    (it,) = r.sales[0].items
    assert (it.quantity, it.unit, it.unit_price, it.line_amount, it.bundle_size) == (3, "mamit", 150, 450, None)


def test_one_price_for_each_said_after_a_list_prices_every_line():
    for text in ("2 diri, 3 lwil, 50 goud chak", "2 diri 3 lwil 50 chak"):
        items = read(text).sales[0].items
        assert [(it.quantity, it.line_amount) for it in items] == [(2, 100), (3, 150)], text
    items = read("2 diri 60 3 lwil 50 chak").sales[0].items     # the first line has its own amount: it keeps it
    assert [(it.quantity, it.line_amount) for it in items] == [(2, 60), (3, 150)]


def test_a_plain_sale_inside_a_note_keeps_its_price_for_each():
    r = read("M vann 3 mamit diri, 150 goud chak. Tiandre pran yon kilo vyann a kredi pou 200 goud.")
    assert [e.kind for e in r.entries] == ["sale", "debt"]
    assert r.entries[0].sale.items[0].line_amount == 450 and r.entries[1].sale.customer_raw == "Tiandre"


def test_two_plain_sales_said_in_one_breath_inside_a_note():
    r = read("M vann 2 diri 60, 3 lwil 120. Jan pran 2 lwil a kredi 80")
    assert [e.kind for e in r.entries] == ["sale", "sale", "debt"]
    assert [e.sale.total_amount for e in r.entries] == [60, 120, 80]
    assert all(e.source_text for e in r.entries)


def test_after_that_starts_a_new_thing_and_a_supplier_payment_is_its_own_entry():
    r = read("m achte twa mamit diri pou 150 goud epi Tiandre te achte yon kilo vyann a kredi pou 300 goud "
             "epi m vann de mamit pwa pou 200 goud apre sa m peye Tipye 500 goud")
    assert [e.kind for e in r.entries] == ["purchase", "debt", "sale", "supplier"]
    assert [it.product_raw for it in r.entries[2].sale.items] == ["pwa"]
    assert (r.entries[3].supplier.action, r.entries[3].supplier.supplier_raw, r.entries[3].supplier.amount) == ("payment", "Tipye", 500)


def test_thousands_written_with_k_and_haitian_dollars_inside_a_note():
    r = read("Mw fek achte 50 Sak diri pou $100k ht. Jan pran 2 lwil a kredi 80")
    p = r.entries[0].purchase
    assert [e.kind for e in r.entries] == ["purchase", "debt"]
    assert (goods(p), p.total_amount, p.currency_raw) == ([("diri", 50, "sak")], 100000, "dola ayisyen")
