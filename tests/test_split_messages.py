"""One purchase told in several short messages ('m dwe Tipye $400 ayisyen' / 'm achte 1 kès lèt nan men l' /
'samdi pase'), and the answer forms Kanè must read instead of guessing. Pure functions: no database."""
from __future__ import annotations

import pytest

from kane.normalize import currency_in_text, currency_of, resolve_currency, words_to_digits
from kane.rules_parser import RulesParser, _prep
from kane.tools_parser import day_answer, is_pronoun_supplier, price_answer


def _d(text: str) -> str:
    return " ".join(w for w in _prep(text).split() if w != "zzsep")


@pytest.mark.parametrize("raw,cur", [
    ("$ ayisyen", "HTD"), ("$400 ayisyen", "HTD"), ("ayisyen", "HTD"), ("dola ayisyen", "HTD"), ("$", "HTD"),
    ("goud", "HTG"), ("us$", "USD"), ("$ us", "USD"), ("dola ameriken", "USD"),
])
def test_currency_words(raw, cur):
    assert currency_of(raw) == cur


def test_haitian_dollars_said_outright_are_not_guessed():
    # Said 'ayisyen': Haitian dollars even for a seller who counts in US dollars, and no "which dola?" question.
    assert resolve_currency("$ ayisyen", "HTG", None) == ("HTD", False)
    assert resolve_currency("$ ayisyen", "USD", None) == ("HTD", False)
    assert resolve_currency("$", "HTG", None) == ("HTD", True)


@pytest.mark.parametrize("text,raw", [
    ("Mw dwe Tipye $400 ayisyen", "$ ayisyen"),
    ("Mw dwe Tipye $800ayisyen", "$ ayisyen"),
    ("m dwe Jo 500goud", "goud"),
    ("i owe Jo 50 us", "us"),
    ("m dwe Jo 400", None),
    ("m dwe Jo 400 goud ak 5 dola", None),        # mixed: leave it to the parser
])
def test_currency_in_text(text, raw):
    assert currency_in_text(text) == raw


@pytest.mark.parametrize("text,expected", [
    ("mil senksan", "1500"), ("de mil senksan", "2500"), ("desan senkant", "250"), ("nefsan", "900"),
])
def test_fused_hundreds(text, expected):
    assert words_to_digits(text) == expected


def test_thousands_comma_is_not_a_list():
    assert _prep("1,500") == "1500"
    assert _prep("1,200,000 goud") == "1200000 goud"
    assert _prep("2 diri, 3 lwil") == "2 diri zzsep 3 lwil"


def test_supplier_debt_in_haitian_dollars():
    r = RulesParser().parse("Mw dwe Tipye $400 ayisyen")
    assert r.type == "supplier" and r.supplier.action == "debt"
    assert r.supplier.supplier_raw == "tipye" and r.supplier.amount == 400
    assert currency_of(r.supplier.currency_raw) == "HTD"


def test_purchase_from_him_keeps_the_pronoun():
    r = RulesParser({"let": "let"}).parse("Mw t achete yon kes let nan menl")
    assert r.type == "purchase"
    assert is_pronoun_supplier(r.purchase.supplier_raw)       # not a supplier called "Menl"
    assert [(i.product_raw, i.unit, i.quantity) for i in r.purchase.items] == [("let", "kes", 1)]
    assert r.purchase.total_amount is None


def test_purchase_with_a_day():
    r = RulesParser({"let": "let"}).parse("m achte 1 kes let nan men l samdi pase")
    assert r.type == "purchase" and r.purchase.time_hint == "samdi pase"
    assert is_pronoun_supplier(r.purchase.supplier_raw)
    r = RulesParser().parse("m achte 1 sak diri a kredi nan men Tipye ye")
    assert r.purchase.supplier_raw == "tipye" and r.purchase.on_credit and r.purchase.time_hint == "ye"


@pytest.mark.parametrize("text,expected", [
    ("1500", (1500, None, False)),
    ("1,500", (1500, None, False)),
    ("1 500", (1500, None, False)),
    ("mil senksan", (1500, None, False)),
    ("m peye 1500", (1500, None, False)),
    ("mw peye 1500 goud", (1500, "goud", False)),
    ("li koute 2000", (2000, None, False)),
    ("se 1500 an tout", (1500, None, False)),
    ("$300 ayisyen", (300, "$ ayisyen", False)),
    ("300 dola ayisyen", (300, "dola ayisyen", False)),
    ("1500 a kredi", (1500, None, True)),
    ("samdi pase", None),
    ("2 sak diri 100", None),
    ("0", None),
])
def test_price_answers(text, expected):
    assert price_answer(_d(text)) == expected


@pytest.mark.parametrize("text,hint", [
    ("samdi pase", "samdi pase"), ("Samdi pase a", "samdi pase"), ("ye", "ye"),
    ("last Saturday", "last saturday"), ("it was last Saturday", "last saturday"),
    ("1500", None), ("m achte 2 sak diri", None),
])
def test_day_answers(text, hint):
    assert day_answer(text) == hint


@pytest.mark.parametrize("text,amount", [("Mw dwe Tipye $800ayisyen", 800), ("m dwe Tipye 800ayisyen", 800)])
def test_supplier_debt_with_currency_stuck_to_the_number(text, amount):
    r = RulesParser().parse(text)
    assert r.type == "supplier" and r.supplier.action == "debt"
    assert r.supplier.supplier_raw == "tipye" and r.supplier.amount == amount
    assert currency_of(r.supplier.currency_raw) == "HTD"


@pytest.mark.parametrize("text", ["Samdi pase an sa pase", "samdi pase", "sa pase samdi pase", "last saturday it happened",
                                  "samdi pase m te achte l"])
def test_day_answer_with_extra_words(text):
    assert day_answer(text) is not None


def test_day_answer_is_not_a_sale():
    assert day_answer("samdi pase m vann 2 diri") is None


@pytest.mark.parametrize("text,want", [("$100k", "$100000"), ("2.5k goud", "2500 goud"), ("2,5k", "2500"), ("100K ht", "100000 ht"),
                                       ("5kg diri", "5kg diri"), ("5 k", "5 k"), ("1.25k", "1250")])
def test_expand_thousands(text, want):
    from kane.normalize import expand_thousands
    assert expand_thousands(text) == want


def test_100k_haitian_dollars_owner_message():
    from kane.parser import _numbers_in
    assert 100000 in _numbers_in("Mw fek achte 50 Sak diri pou $100k ht")
    assert currency_in_text("Mw fek achte 50 Sak diri pou $100k ht") == "$ ht"
    assert currency_of("$ ht") == "HTD" and resolve_currency("$ ht", "HTG", None) == ("HTD", False)
    amount, cur, credit = price_answer(_d("$100k ht"))
    assert amount == 100000 and currency_of(cur) == "HTD" and not credit


@pytest.mark.parametrize("text,want", [("Mw t achete yon kes let nan menl", True), ("m achte 1 kès lèt nan men l.", True),
                                       ("I bought rice from him", True), ("m achte 1 sak diri nan men Jo", False),
                                       ("m achte 1 sak diri", False)])
def test_says_from_them(text, want):
    from kane.tools_parser import says_from_them
    assert says_from_them(text) is want
