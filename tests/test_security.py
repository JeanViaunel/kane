"""The front door: webhook signatures, secrets at start-up, and who may sign up (review findings 1 and 6)."""
from __future__ import annotations

import json

import httpx
import pytest

from kane import whatsapp
from kane.config import Settings, reset_settings, startup_problems
from kane.db import fetchval, transaction
from kane.main import app, lifespan
from tests.conftest import Chat

pytestmark = pytest.mark.db


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


@pytest.fixture
def env(monkeypatch):
    def set_(**kw):
        for k, v in kw.items():
            monkeypatch.setenv(k, v)
        reset_settings()
    yield set_
    monkeypatch.undo()
    reset_settings()


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def body(text: str = "2 diri 60", phone: str = "50937000077") -> bytes:
    return json.dumps({"entry": [{"changes": [{"value": {"messages": [
        {"id": "wamid.forged-1", "from": phone, "timestamp": "1798124400", "type": "text", "text": {"body": text}}]}}]}]}).encode()


# --- finding 1: the WhatsApp webhook ----------------------------------------------------------

async def test_unsigned_webhook_is_refused_when_the_app_secret_is_empty(db, env):
    """The shipped configuration: send mode "log" and no app secret. Nothing unsigned may get in."""
    env(WHATSAPP_APP_SECRET="", WHATSAPP_SEND_MODE="log")
    async with client() as h:
        r = await h.post("/webhooks/whatsapp", content=body(), headers={"Content-Type": "application/json"})
        assert r.status_code == 401
        # a signature made with an empty key is not a signature
        forged = await h.post("/webhooks/whatsapp", content=body(), headers={
            "Content-Type": "application/json", "X-Hub-Signature-256": whatsapp.sign(body(), "")})
        assert forged.status_code == 401
    assert await qval("select count(*) from sellers") == 0
    assert await qval("select count(*) from messages") == 0


@pytest.mark.parametrize("mode", ["log", "live"])
async def test_webhook_needs_a_valid_signature_in_every_send_mode(db, env, mode):
    env(WHATSAPP_APP_SECRET="s3cret-from-meta", WHATSAPP_SEND_MODE=mode)
    async with client() as h:
        assert (await h.post("/webhooks/whatsapp", content=body())).status_code == 401
        wrong = await h.post("/webhooks/whatsapp", content=body(), headers={
            "X-Hub-Signature-256": whatsapp.sign(body(), "another-secret")})
        assert wrong.status_code == 401
        # signed, but for a different body
        moved = await h.post("/webhooks/whatsapp", content=body("EFASE TOUT"), headers={
            "X-Hub-Signature-256": whatsapp.sign(body(), "s3cret-from-meta")})
        assert moved.status_code == 401
    assert await qval("select count(*) from sellers") == 0


async def test_signed_webhook_is_accepted(db, env):
    env(WHATSAPP_APP_SECRET="s3cret-from-meta")
    async with client() as h:
        r = await h.post("/webhooks/whatsapp", content=body("Bonjou"), headers={
            "Content-Type": "application/json", "X-Hub-Signature-256": whatsapp.sign(body("Bonjou"), "s3cret-from-meta")})
    assert r.status_code == 200
    assert await qval("select count(*) from sellers where phone_e164 = '+50937000077'") == 1


async def test_webhook_handshake_needs_the_configured_token(db, env):
    env(WHATSAPP_VERIFY_TOKEN="a-long-random-verify-token")
    q = {"hub.mode": "subscribe", "hub.challenge": "777"}
    async with client() as h:
        assert (await h.get("/webhooks/whatsapp", params={**q, "hub.verify_token": "a-long-random-verify-token"})).text == "777"
        assert (await h.get("/webhooks/whatsapp", params={**q, "hub.verify_token": "dev-verify-token"})).status_code == 403
        env(WHATSAPP_VERIFY_TOKEN="")
        assert (await h.get("/webhooks/whatsapp", params={**q, "hub.verify_token": ""})).status_code == 403
        assert (await h.get("/webhooks/whatsapp", params=q)).status_code == 403


# --- finding 1: an empty allowlist is nobody ---------------------------------------------------

async def test_empty_allowlist_admits_nobody(db, env):
    env(ALLOWED_NUMBERS="", SIGNUP_MODE="allowlist")
    out = await Chat("+50937000055").send("Bonjou")
    assert out and "Welcome" not in out[0]
    assert await qval("select count(*) from sellers") == 0


async def test_star_allowlist_admits_everyone_and_a_list_only_its_numbers(db, env):
    env(ALLOWED_NUMBERS="*", SIGNUP_MODE="allowlist")
    assert "Welcome" in await Chat("+50937000055").say("Bonjou")
    env(ALLOWED_NUMBERS="+50937000056")
    assert "Welcome" in await Chat("+50937000056").say("Bonjou")
    assert "Welcome" not in await Chat("+50937000057").say("Bonjou")
    assert await qval("select count(*) from sellers") == 2


# --- finding 6: no known default secrets -------------------------------------------------------

def _settings(monkeypatch, **kw) -> Settings:
    for k in ("APP_SECRET", "KANE_DEV", "WHATSAPP_VERIFY_TOKEN", "WHATSAPP_SEND_MODE", "WHATSAPP_APP_SECRET"):
        monkeypatch.delenv(k, raising=False)
    for k, v in kw.items():
        monkeypatch.setenv(k, v)
    return Settings()


@pytest.mark.parametrize("secret", ["", "short", "dev-only-secret-change-me", "change-me-to-a-long-random-string"])
def test_start_is_refused_without_a_real_app_secret(monkeypatch, secret):
    s = _settings(monkeypatch, APP_SECRET=secret)
    assert any("APP_SECRET" in p for p in startup_problems(s))


def test_a_missing_app_secret_is_replaced_by_a_random_one(monkeypatch):
    s = _settings(monkeypatch)
    assert len(s.app_secret) >= 32 and s.app_secret != "dev-only-secret-change-me"


def test_start_is_allowed_with_a_real_secret_or_the_development_flag(monkeypatch):
    assert startup_problems(_settings(monkeypatch, APP_SECRET="f" * 64)) == []
    assert startup_problems(_settings(monkeypatch, KANE_DEV="true")) == []


def test_start_is_refused_with_placeholder_verify_token_or_live_mode_without_app_secret(monkeypatch):
    s = _settings(monkeypatch, APP_SECRET="f" * 64, WHATSAPP_VERIFY_TOKEN="dev-verify-token")
    assert any("WHATSAPP_VERIFY_TOKEN" in p for p in startup_problems(s))
    s = _settings(monkeypatch, APP_SECRET="f" * 64, WHATSAPP_SEND_MODE="live")
    assert any("WHATSAPP_APP_SECRET" in p for p in startup_problems(s))


async def test_the_server_does_not_start_with_a_weak_secret(monkeypatch):
    monkeypatch.setenv("APP_SECRET", "dev-only-secret-change-me")
    monkeypatch.delenv("KANE_DEV", raising=False)
    reset_settings()
    try:
        with pytest.raises(RuntimeError, match="APP_SECRET"):
            async with lifespan(app):
                pass
    finally:
        monkeypatch.undo()
        reset_settings()
