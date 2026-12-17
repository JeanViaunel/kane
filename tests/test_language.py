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
