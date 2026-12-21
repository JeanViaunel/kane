"""Shared fixtures. Integration tests need a throwaway Postgres 16 database:

    export TEST_DATABASE_URL=postgresql://kane@localhost:5432/kane_test
    pytest

Every test starts from an empty database (sellers are deleted; all their rows cascade)
and a frozen clock at Thursday 24 December 2026, 10:00 in Port-au-Prince.
"""
from __future__ import annotations

import datetime as dt
import os
import uuid

import pytest

os.environ.setdefault("TEST_DATABASE_URL", "postgresql://kane@/kane_test?host=/tmp&port=5433")
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ["PARSER_MODE"] = "rules"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["WHATSAPP_SEND_MODE"] = "log"
os.environ["WHATSAPP_APP_SECRET"] = "test-app-secret"
os.environ["APP_SECRET"] = "test-only-app-secret-0123456789abcdef"
os.environ["WHATSAPP_VERIFY_TOKEN"] = "test-verify-token"
os.environ["ALLOWED_NUMBERS"] = "*"          # every phone may sign up in the tests; an empty list is nobody

from kane import access, catalog, clock, conversation, parser  # noqa: E402
from kane.config import reset_settings  # noqa: E402
from kane.db import close_pool, run_migrations, transaction  # noqa: E402
from kane.whatsapp import Inbound  # noqa: E402

START = dt.datetime(2026, 12, 24, 15, 0, tzinfo=dt.timezone.utc)   # 10:00 in Haiti


@pytest.fixture(scope="session", autouse=True)
def _migrated():
    reset_settings()
    run_migrations()
    yield


@pytest.fixture(scope="session", autouse=True)
async def _pool_cleanup():
    yield
    await close_pool()


@pytest.fixture
async def db():
    async with transaction() as c:
        await c.execute("delete from sellers")
        await c.execute("delete from audit_log")
        await c.execute("delete from job_failures")
        await c.execute("delete from messages where seller_id is null")
        await c.execute("delete from parse_runs where seller_id is null")
        for table in ("app_settings", "invite_codes", "ops_state", "ops_counters", "daily_metrics",
                      "report_views", "admin_logins", "sms_numbers", "sms_codes"):
            await c.execute(f"delete from {table}")
    clock.set_now(START)
    catalog.LANG = 1           # English replies so assertions are readable; Kreyòl is tested separately
    parser.set_parser(None)    # back to the configured (rules) parser
    access._refusals.clear()
    reset_settings()
    yield
    clock.set_now(None)
    catalog.LANG = 0


class Chat:
    """One seller texting Kanè. send() returns the replies Kanè would send back."""

    def __init__(self, phone: str = "+50937000001", step_minutes: int = 2):
        self.phone = phone
        self.step = step_minutes

    async def send(self, text: str, kind: str = "text", **kw) -> list[str]:
        out = await conversation.handle_inbound(Inbound(provider_message_id=kw.pop("mid", str(uuid.uuid4())),
                                                        phone_e164=self.phone, kind=kind, text=text, **kw))
        if self.step:
            clock.advance(minutes=self.step)
        return out

    async def say(self, text: str) -> str:
        """Send and return all replies joined, for simple `in` checks."""
        return "\n".join(await self.send(text))

    async def signup(self, name: str = "Mari, m vann diri ak lwil", currency: str = "goud", time: str = "7è") -> None:
        for t in ["Bonjou", name, currency, time, "wi"]:
            await self.send(t)


@pytest.fixture
async def chat(db):
    c = Chat()
    await c.signup()
    return c
