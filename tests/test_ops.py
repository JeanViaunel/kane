"""Sign-up gates, pausing sellers, the switches, usage numbers, the ops chat and the admin page."""
from __future__ import annotations

import datetime as dt

import httpx
import pytest

from kane import access, admin, channels, clock, export, metrics, ops, parser, summary, telegram
from kane.config import reset_settings
from kane.db import fetchone, fetchval, transaction
from kane.main import app
from kane.parser import ParseOutcome, RulesOnlyParser, RunInfo
from tests.conftest import START, Chat
from tests.test_channels import ChannelChat, update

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


@pytest.fixture
def sent(monkeypatch):
    out = []

    async def fake(channel, address, body, buttons=None):
        out.append((channel, address, body))
        return "sent", None
    monkeypatch.setattr(channels, "send", fake)
    return out


@pytest.fixture
def ops_chat(monkeypatch, env):
    """The ops Telegram chat is 99. Returns what Kanè posts there."""
    env(OPS_TELEGRAM_CHAT_ID="99", TELEGRAM_BOT_TOKEN="test-token")
    out = []

    async def fake(chat_id, body, buttons=None):
        out.append((chat_id, body))
        return "sent", None
    monkeypatch.setattr(telegram, "send_text", fake)
    return out


async def setting(key, value):
    async with transaction() as c:
        await access.set_setting(c, key, value, "test")


async def code(source="Mache Kafou", **kw):
    async with transaction() as c:
        return await access.create_code(c, source, "test", **kw)


# --- who can sign up -----------------------------------------------------------------------

async def test_invite_mode_needs_a_valid_code(db, sent, env):
    env(ALLOWED_NUMBERS="")
    await setting("signup_mode", {"mode": "invite"})
    stranger = Chat("+50937000009")
    assert "invite codes" in await stranger.say("Bonjou")
    assert await qval("select count(*) from sellers") == 0          # nothing kept about strangers
    assert (await qval("select n from ops_counters where name='turned_away'")) == 1

    row = await code(max_uses=1)
    r = await Chat("+50937000001").say(f"Bonjou {row['code'].lower()}")
    assert "Welcome" in r
    seller = await qval("select row_to_json(s) from sellers s")
    assert (seller["source"], seller["invite_code"]) == ("Mache Kafou", row["code"])
    assert await qval("select uses from invite_codes") == 1
    assert "doesn't work" in await Chat("+50937000002").say(f"Bonjou {row['code']}")   # used up


async def test_a_stopped_code_and_listed_numbers(db, sent, env):
    env(ALLOWED_NUMBERS="")
    await setting("signup_mode", {"mode": "invite"})
    row = await code()
    async with transaction() as c:
        assert await access.end_code(c, row["code"], "test")
    assert "doesn't work" in await Chat("+50937000003").say(row["code"])
    env(ALLOWED_NUMBERS="+50937000004")
    assert "Welcome" in await Chat("+50937000004").say("Bonjou")      # the list still works in invite mode


async def test_open_mode_has_a_daily_cap(db, sent, env):
    env(ALLOWED_NUMBERS="")
    await setting("signup_mode", {"mode": "open"})
    await setting("signup_daily_cap", {"n": 1})
    assert "Welcome" in await Chat("+50937000001").say("Bonjou")
    assert "tomorrow" in await Chat("+50937000002").say("Bonjou")
    clock.set_now(START + dt.timedelta(days=1))
    assert "Welcome" in await Chat("+50937000002").say("Bonjou")


async def test_telegram_start_link_carries_the_code(db, sent, env):
    env(ALLOWED_TELEGRAM_IDS="")
    assert telegram.parse_update(update("/start MACHE-ABC")).text == "Bonjou MACHE-ABC"
    await setting("signup_mode", {"mode": "invite"})
    row = await code(code="MACHE-ABC")
    assert "Welcome" in await ChannelChat("telegram", "tg:42").say(f"Bonjou {row['code']}")


# --- pausing and blocking one seller ------------------------------------------------------

async def test_paused_seller_is_told_once_and_can_still_leave(chat, sent):
    sid = await qval("select id from sellers")
    async with transaction() as c:
        await access.set_access(c, sid, "paused", "test")
    assert "paused" in await chat.say("2 diri 60")
    assert await chat.say("1 lwil 40") == ""                          # told once a day, not every time
    assert await qval("select count(*) from sale_events") == 0
    assert await qval("select count(*) from messages where status='paused'") == 2
    await chat.send("STOP")                                           # STOP still reaches the normal flow
    assert await qval("select messaging_opt_in from sellers") is False


async def test_blocked_seller_leaves_no_trace(chat, sent):
    sid = await qval("select id from sellers")
    before = await qval("select count(*) from messages")
    async with transaction() as c:
        await access.set_access(c, sid, "blocked", "test")
    assert await chat.send("2 diri 60") == []
    assert await qval("select count(*) from messages") == before


# --- the switches --------------------------------------------------------------------------

async def test_hold_keeps_replies_from_going_out(chat, sent):
    sent.clear()
    await setting("hold_outbound", {"on": True})
    await chat.send("2 diri 60")
    assert sent == []
    assert await qval("select count(*) from sale_events") == 1        # the sale is still kept
    assert await qval("select count(*) from messages where status='held'") >= 1


class ModelParser:
    """Stands in for Claude: rules answers, but billed like a model call."""

    def __init__(self):
        self.calls = 0

    async def parse(self, text, ctx):
        self.calls += 1
        out = await RulesOnlyParser().parse(text, ctx)
        return ParseOutcome(out.result, [RunInfo(parser="claude-test", prompt_version="t", cost_usd=0.3)])


async def test_rules_only_and_the_seller_spend_cap(chat, sent):
    model = ModelParser()
    parser.set_parser(model)
    await chat.send("2 diri 60")
    await chat.send("1 lwil 40")
    assert model.calls == 2                       # 0.60 spent today, past the 0.50 cap per seller
    await chat.send("1 sik 25")
    assert model.calls == 2 and await qval("select count(*) from sale_events") == 3
    clock.set_now(START + dt.timedelta(days=1))   # a new day in Haiti
    await chat.send("1 sik 25")
    assert model.calls == 3
    await setting("rules_only", {"on": True, "by": "test"})
    await chat.send("1 sik 25")
    assert model.calls == 3


# --- usage numbers -------------------------------------------------------------------------

async def test_day_numbers_and_the_rollup(chat, sent):
    await chat.send("2 diri 60")
    await chat.send("1 lwil 40")
    async with transaction() as c:
        today = await metrics.day_metrics(c, access.local_day())
        assert (today["active"], today["sales"], today["sales_amount_htg"], today["new_sellers"]) == (1, 2, 100, 1)
        assert today["msgs_in"] == 7 and today["complete"] is False
        assert await metrics.rollup(c) == 0       # today isn't finished yet
    clock.set_now(START + dt.timedelta(days=1))
    async with transaction() as c:
        assert await metrics.rollup(c) == 1
        series = await metrics.series(c, 30)
    assert len(series) == 30
    assert series[-2]["sales"] == 2 and series[-1]["sales"] == 0


async def test_report_views_are_counted(chat):
    sid = await qval("select id from sellers")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get(f"/r/{export.make_token(sid)}/rapo?p=week")
    assert r.status_code == 200
    assert await qval("select period from report_views") == "week"


async def test_daily_digest_goes_once_a_day(chat, sent, ops_chat):
    await chat.send("2 diri 60")
    assert await ops.run_digest()                 # 23:00 in Taipei, past 08:00
    assert not await ops.run_digest()
    chat_id, text = ops_chat[0]
    assert chat_id == "99" and text.startswith("📊 Kanè daily summary")
    assert "✅ Active today: 1" in text and "🧾 Sales logged: 1" in text and "🩺 Health: all good" in text
    assert "🔖 Running code: unknown" in text


async def test_the_digest_shows_the_commit_the_server_runs(chat, env, ops_chat):
    """Review finding 14: a server still on old code is visible in the daily summary."""
    env(KANE_COMMIT="abc1234")
    assert await ops.run_digest()
    assert "🔖 Running code: abc1234" in ops_chat[0][1]


def test_two_migrations_may_not_share_a_number(tmp_path):
    """Review finding 24. The two old pairs (006, 007) are on every server and stay."""
    from kane import db
    db.check_migration_numbers()                                       # the repository as it is
    for name in ("001_a.sql", "006_language.sql", "006_ops.sql", "014_new.sql"):
        (tmp_path / name).write_text("select 1;")
    db.check_migration_numbers(tmp_path)
    (tmp_path / "014_other.sql").write_text("select 1;")
    with pytest.raises(RuntimeError, match="share the number 014"):
        db.check_migration_numbers(tmp_path)
    (tmp_path / "014_other.sql").unlink()
    (tmp_path / "006_third.sql").write_text("select 1;")
    with pytest.raises(RuntimeError, match="share the number 006"):
        db.check_migration_numbers(tmp_path)
    (tmp_path / "006_third.sql").unlink()
    (tmp_path / "fix.sql").write_text("select 1;")
    with pytest.raises(RuntimeError, match="three-digit number"):
        db.check_migration_numbers(tmp_path)


async def test_alerts_open_and_close(db, ops_chat):
    async with transaction() as c:
        for _ in range(2):
            await c.execute("insert into job_failures (job, error, created_at) values ('summary', 'x', %s)",
                            (clock.now() - dt.timedelta(minutes=5),))
    r = await ops.run_checks(force=True)
    assert r["opened"] == ["jobs"] and ops_chat[-1][1].startswith("🔴 Kanè alert")
    assert (await ops.run_checks(force=True))["opened"] == []          # no second message for the same problem
    clock.set_now(START + dt.timedelta(minutes=61))
    r = await ops.run_checks(force=True)
    assert r["closed"] == ["jobs"] and ops_chat[-1][1].startswith("🟢 Kanè: back to normal")


async def test_global_spend_cap_switches_to_rules_until_midnight(db, ops_chat):
    async with transaction() as c:
        await c.execute("insert into parse_runs (parser, prompt_version, cost_usd_estimate, created_at) values ('m','t',11,%s)",
                        (clock.now(),))
    await ops.run_checks(force=True)
    async with transaction() as c:
        assert await access.rules_only(c)
    assert "spend" in ops_chat[-1][1]
    clock.set_now(START + dt.timedelta(days=1))
    await ops.run_checks(force=True)
    async with transaction() as c:
        assert not await access.rules_only(c)


async def test_the_lower_daily_budget_alerts_when_it_switches_everyone_to_the_rules_parser(chat, ops_chat):
    """Review finding 19: with the defaults the 1 USD budget always triggers first, and it used to be silent."""
    async with transaction() as c:
        await c.execute("insert into parse_runs (parser, prompt_version, cost_usd_estimate, created_at) values ('m','t',1.5,%s)",
                        (clock.now(),))
    r = await ops.run_checks(force=True)
    assert r["opened"] == ["budget"] and "DAILY_LLM_BUDGET_USD" in ops_chat[-1][1] and "rules parser" in ops_chat[-1][1]
    async with transaction() as c:
        assert not await access.rules_only(c)                          # the 10 USD cap itself is not reached
    assert (await ops.run_checks(force=True))["opened"] == []          # told once
    clock.set_now(START + dt.timedelta(days=1))
    assert (await ops.run_checks(force=True))["closed"] == ["budget"]


async def test_invite_codes_are_long_enough_and_guessing_them_is_cut_off(db, sent, env):
    """Review finding 22: three random characters could be guessed by a script, and nothing slowed it down."""
    code = access.new_code("Mache Kafou")
    assert code.startswith("MACHE-KAFOU-") and len(code.rsplit("-", 1)[1]) == 6 and access.CODE_RE.match(code)
    env(ALLOWED_NUMBERS="")
    await setting("signup_mode", {"mode": "invite"})
    async with transaction() as c:
        real = (await access.create_code(c, "Mache Kafou", "test"))["code"]
    guesser = Chat("+50937000066", step_minutes=0)
    answers = [await guesser.send(f"MACHE-KAFOU-AAAAA{i}") for i in range(8)]
    assert [len(a) for a in answers] == [1] * access.REFUSALS_PER_HOUR + [0] * 3       # then silence
    assert await guesser.send(real) == []                              # even the right code is not looked at now
    assert await qval("select count(*) from sellers") == 0
    clock.advance(hours=1, minutes=1)
    assert "Welcome" in (await guesser.send(real))[0]                  # an honest person who waited gets in


async def test_one_nudge_for_a_new_seller_without_sales(chat, sent):
    clock.set_now(START + dt.timedelta(hours=1))
    assert await ops.run_nudges() == 0            # too soon
    clock.set_now(START + dt.timedelta(hours=4))
    sent.clear()
    assert await ops.run_nudges() == 1
    assert "haven't sent me a sale" in sent[0][2]
    assert await ops.run_nudges() == 0


async def test_report_tip_after_the_third_day_with_sales(chat, sent):
    texts = []
    for d in range(3):
        clock.set_now(START + dt.timedelta(days=d))
        await chat.send("2 diri 60")
        clock.set_now(START + dt.timedelta(days=d, hours=9, minutes=5))      # 19:05 in Haiti
        texts += [x["text"] for x in await summary.run_due()]
    assert [("REPORT WEEK" in (t or "")) for t in texts] == [False, False, True]


# --- the ops chat --------------------------------------------------------------------------

async def test_ops_commands_only_work_in_the_ops_chat(db, ops_chat, env, sent):
    env(TELEGRAM_BOT_USERNAME="@kane_bot")
    ops_update = update("/invite Mache Kafou 20 14")
    ops_update["message"]["chat"]["id"] = 99
    await telegram._handle(ops_update)
    reply = ops_chat[-1][1]
    assert reply.startswith("🎟 New invite code: MACHE-KAFOU-") and "Uses: 20" in reply
    assert "https://t.me/kane_bot?start=MACHE-KAFOU-" in reply
    await telegram._handle({**ops_update, "message": {**ops_update["message"], "text": "/mode invite"}})
    assert ops_chat[-1][1] == "Sign-up mode is now invite."
    # A seller typing the same thing gets the normal flow, not the ops answer
    n = len(ops_chat)
    await telegram._handle(update("/mode open"))
    async with transaction() as c:
        assert await access.signup_mode(c) == "invite"
    assert len(ops_chat) == n
    assert "nothing" not in (await ops.command("/codes")).lower()


# --- the admin page ------------------------------------------------------------------------

async def admin_client():
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    async with transaction() as c:
        link = await ops.login_link(c)
    token = link.rsplit("/", 1)[1]
    r = await client.post(f"/admin/login/{token}")
    assert r.status_code == 303
    return client, token


async def test_admin_sign_in_is_one_time(db):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.get("/admin")).status_code == 401
    client, token = await admin_client()
    try:
        assert (await client.post(f"/admin/login/{token}")).status_code == 403      # used already
        r = await client.get("/admin")
        assert r.status_code == 200 and "Active today" in r.text and "All good today" in r.text
        for tab in ("sellers", "signup", "controls"):
            assert (await client.get(f"/admin?tab={tab}")).status_code == 200
    finally:
        await client.aclose()


async def test_admin_actions_need_the_form_token(chat, sent):
    client, _ = await admin_client()
    try:
        cookie = client.cookies.get(admin.COOKIE)
        csrf = admin._csrf(cookie)
        r = await client.post("/admin/codes", data={"source": "Mache Kafou"})
        assert r.status_code == 401 and await qval("select count(*) from invite_codes") == 0
        r = await client.post("/admin/codes", data={"csrf": csrf, "source": "Mache Kafou", "uses": "5"})
        assert r.status_code == 303 and await qval("select max_uses from invite_codes") == 5
        r = await client.post("/admin/settings", data={"csrf": csrf, "key": "signup", "mode": "invite", "cap": "7"})
        async with transaction() as c:
            assert (await access.signup_mode(c), await access.daily_cap(c)) == ("invite", 7)
        sid = await qval("select id from sellers")
        r = await client.post(f"/admin/sellers/{sid}/access", data={"csrf": csrf, "state": "paused"})
        assert r.status_code == 303 and await qval("select access from sellers") == "paused"
        page = (await client.get("/admin?tab=sellers")).text
        assert "Mari" in page and "+50937000001" not in page                         # numbers are masked
        assert await qval("select count(*) from audit_log where actor='admin'") >= 4   # sign-in, code, 2 settings, pause
    finally:
        await client.aclose()



async def test_the_ops_chat_can_still_use_the_seller_menu(db, monkeypatch):
    """The owner's Telegram chat is the ops chat and a seller chat at once."""
    from kane import conversation
    monkeypatch.setenv("OPS_TELEGRAM_CHAT_ID", "77")
    reset_settings()
    to_ops, to_kane = [], []

    async def fake_command(text):
        to_ops.append(text)
        return "ok"

    async def fake_send(chat_id, body, buttons=None):
        return "sent", None

    async def fake_receive(inb):
        to_kane.append(inb.text)
        return inb

    async def fake_process(rec):
        return []
    monkeypatch.setattr(ops, "command", fake_command)
    monkeypatch.setattr(telegram, "send_text", fake_send)
    monkeypatch.setattr(conversation, "receive", fake_receive)
    monkeypatch.setattr(conversation, "process", fake_process)
    for text in ("/admin", "/stats", "/rules on", "/total", "/rapo", "/to", "2 diri 60"):
        await telegram._handle({"message": {"message_id": 1, "chat": {"id": 77, "type": "private"}, "from": {}, "text": text}})
    assert to_ops == ["/admin", "/stats", "/rules on"]
    assert to_kane == ["konbyen m fè jodi a?", "rapò", "taux du jour", "2 diri 60"]


async def test_the_admin_link_command_named_in_the_docs_exists_and_its_link_signs_in(db, monkeypatch):
    """Review finding 24: kane/admin.py pointed at `python -m kane.admin_link`, which did not exist."""
    from kane import admin_link
    from kane.config import get_settings

    async def keep_pool_open():                                        # the command closes the pool; the tests share it
        return None
    monkeypatch.setattr(admin_link, "close_pool", keep_pool_open)
    url = await admin_link.main()
    token = url.rsplit("/admin/login/", 1)[1]
    assert url.startswith(get_settings().public_base_url) and len(token) >= 24
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(f"/admin/login/{token}")).status_code == 200          # asks before signing in
        r = await client.post(f"/admin/login/{token}")
        assert r.status_code == 303 and "set-cookie" in r.headers
        assert (await client.post(f"/admin/login/{token}")).status_code == 403         # once
