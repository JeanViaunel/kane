"""Kanè speaks Haitian Kreyòl by default, everywhere a seller sees it."""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path

import pytest

from kane import catalog, clock, summary
from tests.conftest import Chat

APP = Path(__file__).resolve().parent.parent


def _english_markers() -> set[str]:
    """Distinctive opening words of each English catalog line that differ from its Kreyòl line."""
    marks = set()
    for kreyol, english in catalog.CATALOG.values():
        head = english.split("{")[0].strip()[:18]
        if len(head) >= 8 and head not in kreyol:
            marks.add(head)
    return marks


def _assert_kreyol(text: str) -> None:
    hits = [m for m in _english_markers() if m in text]
    assert not hits, f"English text reached the seller: {hits!r} in {text!r}"


def test_fresh_process_defaults_to_kreyol():
    """A freshly started server picks Kreyòl, with nothing set in the environment."""
    code = "from kane import catalog; print(catalog.LANG, catalog.t('help')[:12])"
    out = subprocess.run([sys.executable, "-c", code], cwd=APP, capture_output=True, text=True, check=True).stdout
    lang, head = out.split(" ", 1)
    assert lang == "0" and head.strip() == catalog.CATALOG["help"][0][:12].strip()


def test_every_message_has_kreyol_text():
    for key, (kreyol, _english) in catalog.CATALOG.items():
        assert kreyol.strip(), f"catalog entry {key} has no Kreyòl text"


def test_parser_asks_clarifications_in_kreyol():
    from kane import parser, schema
    assert "in Haitian Kreyòl" in parser.SYSTEM_RULES
    assert "Haitian Kreyòl" in schema.PARSE_SCHEMA["properties"]["clarification_needed"]["description"]


@pytest.mark.db
async def test_whole_conversation_is_kreyol(db):
    catalog.LANG = 0
    c = Chat()
    replies = []
    for msg in ["Bonjou", "Mari, m vann diri ak lwil", "goud", "7è", "wi",
                "2 diri 60", "Jan pran 1 lwil 40 a kredi", "konbyen m fè jodi a?", "kiyès ki dwe m?",
                "xyzzy plòp", "anile dènye a", "EDE M", "VOYE DONE M"]:
        replies += await c.send(msg)
    assert "Byenveni nan Kanè" in replies[0]
    for r in replies:
        _assert_kreyol(r)

    clock.set_now(dt.datetime(2026, 12, 25, 0, 5, tzinfo=dt.timezone.utc))   # 19:05 in Haiti
    out = await summary.run_due()
    assert out and out[0]["status"] == "sent"
    _assert_kreyol(out[0]["text"])
    assert "goud" in out[0]["text"]

    from httpx import ASGITransport, AsyncClient
    from kane.main import app
    url = next(w for w in replies[-1].split() if "/r/" in w)
    path = url.split("localhost:8000", 1)[1]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as h:
        page = (await h.get(path)).text
        assert 'lang="ht"' in page and "Vant" in page and "Kredi" in page
        csv = (await h.get(path + "/csv")).text
        assert csv.splitlines()[0] == "dat_le,kalite,atik,total_goud,kredi,kliyan,eta,siyal"
        assert "vant" in csv and "wi" in csv
        gone = await h.get("/r/not-a-token")
        assert gone.status_code == 404 and "Lyen sa a pa mache ankò" in gone.text


# --- choosing a language -------------------------------------------------------------------

def test_french_covers_every_message_with_the_same_blanks():
    import re
    from kane.catalog_fr import FRENCH
    assert FRENCH.keys() == catalog.CATALOG.keys()
    for key, (kreyol, _) in catalog.CATALOG.items():
        assert set(re.findall(r"{\w+}", FRENCH[key])) == set(re.findall(r"{\w+}", kreyol)), key


@pytest.mark.parametrize("text,want", [
    ("Eskew pale lot lang ?", "ask"), ("chanje lang", "ask"), ("LANGUE", "ask"), ("Français", "fr"), ("parlez-vous français ?", "ask"),
    ("English", "en"), ("do you speak English?", "ask"), ("pale kreyòl", "ask"), ("Kreyòl", "ht"),
    ("2 diri 100", None), ("Bonjou", None), ("Jan pale ak mwen", None), ("konbyen m fè jodi a?", None)])
def test_language_requests(text, want):
    from kane.rules_parser import language_request
    assert language_request(text) == want


@pytest.mark.db
async def test_seller_switches_language_and_others_keep_theirs(db):
    catalog.LANG = 0
    mari, jan = Chat("+50937000001"), Chat("+50937000002")
    await mari.signup()
    await jan.signup()
    assert "franse" in await mari.say("Eskew pale lot lang ?")
    assert "en français" in await mari.say("Français")
    assert "Enregistré ✓" in await mari.say("2 diri 60")
    assert "Anrejistre ✓" in await jan.say("2 diri 60")
    assert "Aujourd'hui : 60 gourdes" in await mari.say("konbyen m fè jodi a?")
    clock.set_now(dt.datetime(2026, 12, 25, 0, 5, tzinfo=dt.timezone.utc))
    texts = [o["text"] for o in await summary.run_due()]
    assert any("Bonsoir" in t for t in texts) and any("Bonswa" in t for t in texts)
    assert "EFFACER" in await mari.say("TOUT EFFACER")
    assert "OUI EFFACER" in await mari.say("EFFACER")
    assert "effacées" in await mari.say("OUI EFFACER")


@pytest.mark.db
async def test_language_can_change_during_signup(db):
    catalog.LANG = 0
    c = Chat()
    await c.send("Bonjou")
    await c.send("Mari, m vann diri")
    r = await c.say("English")
    assert "answer in English" in r and "Thanks Mari!" in r
    for t in ["gourdes", "7pm"]:
        await c.send(t)
    assert "All set" in await c.say("yes")


@pytest.mark.db
async def test_ui_means_yes(db):
    c = Chat()
    for t in ["Bonjou", "Mari, m vann diri", "goud", "7è"]:
        await c.send(t)
    assert "All set" in await c.say("Ui")


@pytest.mark.db
async def test_writing_in_another_language_does_not_change_the_replies(db):
    catalog.LANG = 0
    c = Chat()
    await c.signup()
    for text in ["sold 2 rice 60", "how much did I make today?", "who owes me?", "help"]:
        for r in await c.send(text):
            _assert_kreyol(r)


@pytest.mark.db
async def test_french_seller_tools_report_and_loan_page(db):
    """A seller who picked French gets the seller tools, the report page and the loan page in French."""
    import html
    import re

    from httpx import ASGITransport, AsyncClient

    from kane.main import app

    catalog.LANG = 0
    mari = Chat("+50937000001")
    await mari.signup()
    await mari.say("Français")
    assert "Achat enregistré" in await mari.say("j'ai acheté 1 sac riz 3500")
    await mari.say("40")
    await mari.say("2 diri 200")
    assert "Madan Jak" in await mari.say("je dois Madan Jak 3000")
    assert "Vous devez" in await mari.say("à qui je dois ?")
    assert "Sòl enregistré" in await mari.say("je suis dans un sol 250 chaque jour, 20 personnes, mon tour est 5")
    assert "pas de marché" in await mari.say("pas de marché hier parce que la pluie")
    assert "Aussi :" in await mari.say("aide")

    def text(page: str) -> str:
        page = re.sub(r"<style>.*?</style>", " ", page, flags=re.S)
        return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page)))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as h:
        reply = await mari.say("RAPPORT")
        path = next(w for w in reply.split() if "/r/" in w).split("localhost:8000", 1)[1]
        page = (await h.get(path)).text
        assert 'lang="fr"' in page and "Rapport de ventes" in text(page) and "Vous avez vendu" in text(page)

        assert "OUI/NON" in await mari.say("PAGE PRÊT")
        reply = await mari.say("oui")
        path = next(w for w in reply.split() if "/p/" in w).split("localhost:8000", 1)[1]
        page = (await h.get(path)).text
        assert 'lang="fr"' in page and "Relevé de ventes pour un prêt" in text(page) and "Mois par mois" in text(page)
    assert "fermée" in await mari.say("fermer page prêt")
