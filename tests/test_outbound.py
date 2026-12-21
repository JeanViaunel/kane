"""Replies that could not be sent are sent again, once each, and delivery reports only move forward
(review findings 9, 16 and 25)."""
from __future__ import annotations

import asyncio
import datetime as dt

import httpx
import pytest

from kane import channels, clock, outbound, telegram
from kane.db import fetchone, fetchval, transaction
from kane.sending import Sent, failed_http

pytestmark = pytest.mark.db


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


async def last_reply() -> dict:
    async with transaction() as c:
        return await fetchone(c, """select id, body, status, send_attempts, next_send_at, provider_message_id from messages
                                    where direction = 'outbound' order by seq desc limit 1""")


@pytest.fixture
def line(monkeypatch):
    """The channel. .answers is what it says to each send, in order; when they run out it sends."""
    state = type("Line", (), {"answers": [], "sent": [], "n": 0})()

    async def send(channel, address, body, buttons=None):
        state.sent.append(body)
        state.n += 1
        if state.answers:
            a = state.answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        return "sent", f"id-{state.n}"
    monkeypatch.setattr(channels, "send", send)
    return state


async def test_a_failed_reply_is_sent_again_and_arrives_once(chat, line):
    line.answers = [Sent("failed")]                       # Telegram or Meta had a bad moment
    await chat.send("2 diri 60")
    r = await last_reply()
    assert r["status"] == "failed" and r["send_attempts"] == 1
    assert r["next_send_at"] == clock.now() - dt.timedelta(minutes=2) + dt.timedelta(seconds=30)   # 30 seconds after the try
    assert await outbound.resend_failed_queued() == 1
    r = await last_reply()
    assert r["status"] == "sent" and r["send_attempts"] == 2 and r["provider_message_id"] == "id-2"
    assert line.sent == [r["body"], r["body"]]
    assert await outbound.resend_failed_queued() == 0     # nothing left to send
    assert await qval("select count(*) from sale_events") == 1


async def test_the_wait_grows_and_the_third_failure_is_the_last(chat, line):
    line.answers = [Sent("failed"), Sent("failed"), Sent("failed")]
    chat.step = 0
    await chat.send("2 diri 60")
    assert await outbound.resend_failed_queued() == 0     # not due yet
    clock.advance(seconds=31)
    assert await outbound.resend_failed_queued() == 1
    r = await last_reply()
    assert r["send_attempts"] == 2 and r["next_send_at"] == clock.now() + dt.timedelta(minutes=5)
    clock.advance(minutes=4)
    assert await outbound.resend_failed_queued() == 0
    clock.advance(minutes=2)
    assert await outbound.resend_failed_queued() == 1
    r = await last_reply()
    assert (r["status"], r["send_attempts"], r["next_send_at"]) == ("failed", 3, None)
    clock.advance(hours=1)
    assert await outbound.resend_failed_queued() == 0 and len(line.sent) == 3


async def test_telegrams_wait_is_honoured(chat, line):
    line.answers = [failed_http(429, 90)]
    chat.step = 0
    await chat.send("2 diri 60")
    assert (await last_reply())["next_send_at"] == clock.now() + dt.timedelta(seconds=90)
    clock.advance(seconds=60)
    assert await outbound.resend_failed_queued() == 0
    clock.advance(seconds=31)
    assert await outbound.resend_failed_queued() == 1 and (await last_reply())["status"] == "sent"


async def test_a_send_that_can_never_work_is_not_tried_again(chat, line):
    line.answers = [failed_http(403)]                     # the seller blocked the bot
    await chat.send("2 diri 60")
    r = await last_reply()
    assert (r["status"], r["next_send_at"]) == ("failed", None) and r["send_attempts"] == outbound.MAX_SENDS
    clock.advance(hours=1)
    assert await outbound.resend_failed_queued() == 0 and len(line.sent) == 1


async def test_a_channel_that_raises_does_not_lose_the_reply(chat, line):
    line.answers = [RuntimeError("unexpected")]
    await chat.send("2 diri 60")
    assert (await last_reply())["status"] == "failed"
    assert await outbound.resend_failed_queued() == 1 and (await last_reply())["status"] == "sent"


async def test_two_senders_send_a_reply_once(chat, monkeypatch):
    """flush() after the commit and the scheduler's resend can meet on the same row."""
    sent = []

    async def slow_send(channel, address, body, buttons=None):
        sent.append(body)
        await asyncio.sleep(0.1)
        return "sent", "id-1"
    await chat.send("2 diri 60")
    async with transaction() as c:
        mid = await fetchval(c, """update messages set status = 'queued', send_attempts = 0 where id =
                                   (select id from messages where direction = 'outbound' order by seq desc limit 1) returning id""")
    monkeypatch.setattr(channels, "send", slow_send)
    await asyncio.gather(outbound.send_queued(mid), outbound.send_queued(mid), outbound.send_queued(mid))
    assert len(sent) == 1 and (await last_reply())["status"] == "sent"


async def test_a_send_cut_off_by_a_restart_is_tried_again(chat, line):
    await chat.send("2 diri 60")
    async with transaction() as c:
        await c.execute("""update messages set status = 'sending', send_attempts = 1, next_send_at = %s where id =
                           (select id from messages where direction = 'outbound' order by seq desc limit 1)""", (clock.now(),))
    line.sent.clear()
    assert await outbound.resend_failed_queued() == 0     # it may still be on its way
    clock.advance(minutes=6)
    assert await outbound.resend_failed_queued() == 1
    r = await last_reply()
    assert r["status"] == "sent" and r["send_attempts"] == 2 and len(line.sent) == 1


async def test_a_reply_left_queued_is_sent_but_a_very_old_one_is_left_alone(chat, line):
    await chat.send("2 diri 60")
    async with transaction() as c:
        await c.execute("update messages set status = 'queued', send_attempts = 0 where direction = 'outbound'")
    line.sent.clear()
    clock.advance(hours=7)
    assert await outbound.resend_failed_queued() == 0 and line.sent == []      # hours late: it would only confuse
    async with transaction() as c:
        await c.execute("update messages set created_at = %s where direction = 'outbound'", (clock.now() - dt.timedelta(minutes=3),))
    assert await outbound.resend_failed_queued() >= 1 and line.sent != []


async def test_delivery_reports_only_move_forward(chat, line):
    await chat.send("2 diri 60")
    pid = (await last_reply())["provider_message_id"]
    for report, want in (("read", "read"), ("delivered", "read"), ("sent", "read"), ("failed", "read"), ("deleted", "read")):
        await outbound.update_status(pid, report)
        assert (await last_reply())["status"] == want, report
    await chat.send("1 lwil 40")
    pid = (await last_reply())["provider_message_id"]
    for report, want in (("delivered", "delivered"), ("sent", "delivered"), ("failed", "delivered"), ("read", "read")):
        await outbound.update_status(pid, report)
        assert (await last_reply())["status"] == want, report


async def test_a_reply_the_provider_reports_as_failed_is_final(chat, line):
    await chat.send("2 diri 60")
    r = await last_reply()
    await outbound.update_status(r["provider_message_id"], "failed")
    r = await last_reply()
    assert (r["status"], r["next_send_at"], r["send_attempts"]) == ("failed", None, outbound.MAX_SENDS)
    clock.advance(minutes=30)
    assert await outbound.resend_failed_queued() == 0


def test_what_a_refused_send_means():
    assert failed_http(429, 12).retry == 12 and failed_http(429).retry is None
    assert failed_http(500).retry is None and failed_http(503).retry is None      # try again after the usual wait
    assert failed_http(400).retry is False and failed_http(403).retry is False    # trying again can't help
    status, pid = failed_http(500)
    assert (status, pid) == ("failed", None)                                      # still a (status, id) pair


def test_telegram_retry_after_is_read_from_the_answer():
    req = httpx.Request("POST", "https://api.telegram.org")
    assert telegram._retry_after(httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 17}}, request=req)) == 17
    assert telegram._retry_after(httpx.Response(429, json={"ok": False}, request=req)) is None
    assert telegram._retry_after(httpx.Response(429, text="not json", request=req)) is None
