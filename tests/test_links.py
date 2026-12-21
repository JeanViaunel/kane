"""Data and report links can be taken back: a new link replaces the earlier ones (review finding 21)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import uuid

import httpx
import pytest

from kane import clock, export
from kane.config import get_settings
from kane.db import fetchval, transaction
from kane.main import app

pytestmark = pytest.mark.db


def path_of(reply: str) -> str:
    url = next(w for w in reply.split() if "/r/" in w)
    return url.split("localhost:8000", 1)[1]


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_a_new_link_replaces_the_earlier_ones(chat):
    await chat.send("2 diri 60")
    first = path_of(await chat.say("VOYE DONE M"))
    async with client() as h:
        assert (await h.get(first)).status_code == 200
        second = path_of(await chat.say("VOYE DONE M"))
        assert second != first
        assert (await h.get(second)).status_code == 200 and (await h.get(second + "/csv")).status_code == 200
        for gone in (first, first + "/csv", first + "/rapo"):
            assert (await h.get(gone)).status_code == 404            # the link she sent around no longer opens
        report = path_of(await chat.say("RAPÒ"))                     # a report link is a new link too
        assert (await h.get(report)).status_code == 200
        assert (await h.get(second)).status_code == 404
        # the pages behind one link share its token: data page, report, CSV
        token = report.split("/r/")[1].split("/")[0]
        assert (await h.get(f"/r/{token}")).status_code == 200 and (await h.get(f"/r/{token}/csv")).status_code == 200


async def test_links_made_before_this_change_work_until_a_new_one_is_asked_for(chat):
    """Old links have no version in them. They count as version 0, which every seller starts at."""
    sid = await async_seller_id()
    s = get_settings()
    body = f"{sid}.{int(clock.now().timestamp()) + 3600}".encode()
    sig = hmac.new(s.app_secret.encode(), body, hashlib.sha256).digest()[:16]
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")      # noqa: E731
    old = f"/r/{b64(body)}.{b64(sig)}"
    async with client() as h:
        assert (await h.get(old)).status_code == 200
        await chat.say("VOYE DONE M")
        assert (await h.get(old)).status_code == 404


async def async_seller_id():
    async with transaction() as c:
        return await fetchval(c, "select id from sellers")


async def test_a_token_for_another_version_or_a_deleted_notebook_opens_nothing(chat):
    sid = await async_seller_id()
    async with transaction() as c:
        assert (await export.seller_for_token(c, export.make_token(sid, version=0)))["id"] == sid
        assert await export.seller_for_token(c, export.make_token(sid, version=5)) is None
        assert await export.seller_for_token(c, export.make_token(uuid.uuid4())) is None
        assert await export.seller_for_token(c, export.make_token(sid, hours=-1)) is None
        assert await export.seller_for_token(c, "not.a-token") is None
        token = await export.new_token(c, sid)
        assert export.token_claims(token) == (sid, 1)
        assert (await export.seller_for_token(c, token))["id"] == sid
