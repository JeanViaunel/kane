"""Messages the backup rules reader used to misread (found on December 25, 2026). No database needed."""
from __future__ import annotations

import pytest

from kane.rules_parser import RulesParser

KNOWN = {"diri": "diri", "rice": "diri", "lwil": "lwil", "oil": "lwil", "sik": "sik", "pwa": "pwa", "espageti": "espageti"}


def read(text: str, pending: str | None = None):
    return RulesParser(KNOWN).parse(text, pending)


@pytest.mark.parametrize("text,name,amount,currency", [
    ("Pòl dwe m 200", "pol", 200, None), ("Jan dwe m 100 goud", "jan", 100, "goud"), ("Mari dwe mwen 2 mil", "mari", 2000, None),
    ("Anna dwe m $500 ht", "anna", 500, "$ ht"), ("Alis dwe 60 ankò", "alis", 60, None)])
def test_someone_owes_me_is_a_debt_not_a_sale_of_a_product_called_dwe(text, name, amount, currency):
    r = read(text)
    (s,) = r.sales
    assert r.type == "debt" and r.confidence >= 0.85
    assert (s.customer_raw, s.total_amount, s.currency_raw, s.on_credit, s.items) == (name, amount, currency, True, [])


def test_what_she_owes_a_supplier_and_a_question_about_a_debt_are_read_as_before():
    assert read("Mw dwe Tipye $800ayisyen").type == "supplier"
    assert read("konbyen Jan dwe m?").type == "question"


def test_a_debt_with_what_it_is_for():
    r = read("Pòl dwe m 200 pou 4 sik")
    (s,) = r.sales
    assert r.type == "debt" and (s.customer_raw, s.total_amount, s.on_credit) == ("pol", 200, True)
    assert [(i.product_guess, i.quantity) for i in s.items] == [("sik", 4)]


def test_one_amount_after_a_list_is_the_total_of_the_list():
    for text in ("sold 2 rice and 1 oil for 100", "2 diri ak 1 lwil pou 100"):
        (s,) = read(text).sales
        assert s.total_amount == 100 and [(i.product_guess, i.quantity, i.line_amount) for i in s.items] == [("diri", 2, None), ("lwil", 1, None)]
    (s,) = read("2 diri 60 1 lwil pou 40").sales                # the first line has its own amount: 40 is the oil's
    assert [(i.product_guess, i.line_amount) for i in s.items] == [("diri", 60), ("lwil", 40)]


def test_the_product_named_before_the_bundle():
    (s,) = read("espageti 2 pou 70").sales
    assert [(i.product_guess, i.quantity, i.line_amount) for i in s.items] == [("espageti", 2, 70)]


def test_no_it_is_80_not_60_corrects_the_amount():
    r = read("non se 80 pa 60")
    assert r.type == "correction" and (r.correction.target, r.correction.new_total) == ("last", 80)
    assert read("diri a se 35 goud kounye a").type == "price_statement"      # a price is still a price


def test_no_and_a_name_with_an_amount_corrects_the_sale_that_names_her():
    r = read("non, Janèt se 500 goud")
    c = r.correction
    assert r.type == "correction" and (c.target, c.target_hint, c.new_total, c.currency_raw) == ("by_description", "janet", 500, "goud")
    assert read("non").type == "prompt_answer"


def test_no_and_an_entry_said_again_to_a_read_back_is_that_entry():
    r = read("non, Jan pran 3 diri a kredi pou 90 goud", "note_review")
    assert r.type == "debt" and r.sales[0].customer_raw == "jan"          # not a customer called "non jan"
    assert read("non", "note_review").type == "prompt_answer"
    assert read("non, Jan se 90 goud", "note_review").type == "correction"


@pytest.mark.parametrize("text,total,currency", [("non, se 70 goud", 70, "goud"), ("non se 70", 70, None), ("se te 70", 70, None),
                                                 ("non 70", 70, None), ("non, 70 goud", 70, "goud"), ("non li se 70", 70, None)])
def test_no_it_was_70_corrects_the_last_sale_and_is_not_a_price_for_a_product_called_non(text, total, currency):
    r = read(text)
    c = r.correction
    assert r.type == "correction" and (c.action, c.target, c.new_total, c.currency_raw) == ("edit", "last", total, currency)


def test_no_it_was_3_rice_corrects_the_goods():
    c = read("non, se te 3 diri 90").correction
    assert [(i.product_guess, i.quantity) for i in c.new_items] == [("diri", 3)] and c.new_total == 90
    assert read("non, se te lwil pa diri").correction.product_to == "lwil"     # the older form still reads the same


def test_a_bare_amount_and_a_yes_are_not_corrections():
    assert read("70 goud").type == "sale" and read("wi se sa").type == "prompt_answer" and read("non mèsi").type == "prompt_answer"
