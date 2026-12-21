"""Telegram bot, by long polling: Kanè asks Telegram for new messages, so no public address is needed.

On when TELEGRAM_BOT_TOKEN is set. Only one running copy may poll a bot at a time.
The token is part of every request URL, so URLs and exception texts are never logged here
(main.py also silences httpx's own request log).
"""
from __future__ import annotations

import asyncio
import logging

import httpx

from .catalog import CODES, TELEGRAM_MENU
from .config import get_settings
from .sending import Sent, failed_http
from .whatsapp import Inbound

log = logging.getLogger("kane.telegram")
API = "https://api.telegram.org"
POLL_SECONDS = 50
MAX_PARALLEL = 4            # sellers handled at the same time (each seller's own messages stay in order)
STORE_TRIES = 3             # times an update is asked for again when it can't be stored, before it is skipped
BUTTONS = {label: typed for typed, labels in TELEGRAM_MENU.values() for label in labels}


def enabled() -> bool:
    return bool(get_settings().telegram_bot_token)


def _url(method: str) -> str:
    return f"{API}/bot{get_settings().telegram_bot_token}/{method}"


def parse_update(update: dict) -> Inbound | None:
    """One Telegram update to one inbound message. Groups and other bots are ignored."""
    m = update.get("message") or {}
    chat = m.get("chat") or {}
    sender = m.get("from") or {}
    if chat.get("type") != "private" or sender.get("is_bot"):
        return None
    base = dict(provider_message_id=f"{chat['id']}:{m['message_id']}", phone_e164=f"tg:{chat['id']}",
                profile_name=sender.get("first_name"), timestamp=m.get("date"), channel="telegram")
    if "text" in m:
        text = m["text"]
        if text in BUTTONS:
            text = BUTTONS[text]
        elif text.startswith("/"):
            parts = text[1:].split(maxsplit=1)
            command = parts[0].split("@")[0].lower() if parts else ""
            if command == "start":
                # Telegram's Start button. A t.me/<bot>?start=CODE link adds the invite code after it.
                text = "Bonjou" + (f" {parts[1]}" if len(parts) > 1 else "")
            elif command in TELEGRAM_MENU:
                text = TELEGRAM_MENU[command][0]
        return Inbound(kind="text", text=text, **base)
    voice = m.get("voice") or m.get("audio")
    if voice:
        return Inbound(kind="audio", media_id=voice.get("file_id"), **base)
    if any(k in m for k in ("photo", "document", "video", "sticker")):
        return Inbound(kind="image", text=m.get("caption"), **base)
    return Inbound(kind="other", **base)


async def send_text(chat_id: str, body: str, buttons: list[list[str]] | None = None) -> tuple[str, str | None]:
    if not enabled():
        return "logged", None
    data = {"chat_id": int(chat_id), "text": body[:4096], "link_preview_options": {"is_disabled": True}}
    if buttons:
        data["reply_markup"] = {"keyboard": buttons, "resize_keyboard": True, "is_persistent": True}
    elif buttons is not None:
        data["reply_markup"] = {"remove_keyboard": True}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(_url("sendMessage"), json=data)
        if r.status_code >= 400:
            log.error("Telegram send failed: %s", r.status_code)
            return failed_http(r.status_code, _retry_after(r))
        return "sent", f"{chat_id}:{r.json()['result']['message_id']}"
    except (httpx.HTTPError, KeyError, ValueError) as e:
        log.error("Telegram send error: %s", type(e).__name__)
        return Sent("failed")


def _retry_after(r: httpx.Response) -> float | None:
    """Telegram says how long to wait when it answers 429 (too many messages)."""
    try:
        return float(r.json()["parameters"]["retry_after"])
    except (KeyError, TypeError, ValueError):
        return None


async def download_media(file_id: str) -> bytes | None:
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(_url("getFile"), params={"file_id": file_id})
            r.raise_for_status()
            path = r.json()["result"]["file_path"]
            f = await client.get(f"{API}/file/bot{get_settings().telegram_bot_token}/{path}")
            f.raise_for_status()
            return f.content
    except (httpx.HTTPError, KeyError, ValueError) as e:
        log.error("Telegram download error: %s", type(e).__name__)
        return None


async def _accept(update: dict):
    """Take one update in. Commands for the bot itself are answered here. A seller's message is stored and
    committed, and the work still to do on it is returned (None when there is none). Raises only when the
    message could not be stored: the caller then leaves the update with Telegram."""
    from . import channels, conversation, ops   # here, not at the top: they import this module
    inb = parse_update(update)
    if inb is None:
        return None
    chat_id = inb.phone_e164.removeprefix(channels.TELEGRAM_PREFIX)
    if (inb.text or "").strip() == "/id":
        await send_text(chat_id, chat_id)  # so a new seller can tell staff which id to allow
        return None
    if ops.is_ops_chat(chat_id) and ops.is_ops_command(inb.text or ""):
        await send_text(chat_id, await ops.command(inb.text or ""))
        return None
    return conversation.process(await conversation.receive(inb))


async def _handle(update: dict) -> None:
    """One update from start to finish (tests, and anything that wants it done before going on)."""
    job = await _accept(update)
    if job is not None:
        await job


async def _set_menu(client: httpx.AsyncClient) -> None:
    """The / menu. Telegram picks it by the phone's language; Kreyòl is the default."""
    try:
        for code, n in CODES.items():
            body = {"commands": [{"command": c, "description": labels[n]} for c, (_, labels) in TELEGRAM_MENU.items()]}
            if code != "ht":
                body["language_code"] = code
            r = await client.post(_url("setMyCommands"), json=body)
            if r.status_code >= 400:
                log.error("Telegram menu not set: %s", r.status_code)
    except httpx.HTTPError as e:
        log.warning("Telegram menu not set: %s", type(e).__name__)


async def _run(job, slots: asyncio.Semaphore, update_id) -> None:
    async with slots:
        try:
            await job
        except Exception:
            log.exception("failed to handle Telegram update %s", update_id)


async def take_updates(updates: list[dict], offset: int | None, slots: asyncio.Semaphore, tasks: set,
                       failed: dict[int, int]) -> int | None:
    """Store each update in order, then let its work run beside the others (conversation keeps one seller's
    messages in order). Returns the new offset. The offset passes an update only once it is stored, answered
    or unreadable, so a crash or a database outage can't lose a message: Telegram gives it again."""
    for u in updates:
        uid = u["update_id"]
        try:
            job = await _accept(u)
        except Exception:
            failed[uid] = failed.get(uid, 0) + 1
            if failed[uid] < STORE_TRIES:
                log.exception("could not take Telegram update %s: asking for it again", uid)
                break
            log.exception("giving up on Telegram update %s after %s tries", uid, STORE_TRIES)
            job = None
        failed.pop(uid, None)
        offset = uid + 1
        if job is not None:
            task = asyncio.create_task(_run(job, slots, uid))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
    return offset


async def poll_loop() -> None:
    offset = None
    slots, tasks, failed = asyncio.Semaphore(MAX_PARALLEL), set(), {}
    log.info("Telegram polling started")
    try:
        async with httpx.AsyncClient(timeout=POLL_SECONDS + 15) as client:
            await _set_menu(client)
            while True:
                try:
                    body = {"timeout": POLL_SECONDS, "allowed_updates": ["message"]}
                    if offset is not None:
                        body["offset"] = offset       # also tells Telegram the earlier ones are done
                    r = await client.post(_url("getUpdates"), json=body)
                    if r.status_code >= 400:
                        # 401: wrong token. 409: another copy is polling, or a webhook is set on this bot.
                        log.error("Telegram polling refused: %s", r.status_code)
                        await asyncio.sleep(30)
                        continue
                    updates = r.json().get("result", [])
                    offset = await take_updates(updates, offset, slots, tasks, failed)
                    if failed:
                        await asyncio.sleep(5)        # the database is probably away: don't spin
                except (httpx.HTTPError, ValueError) as e:
                    log.warning("Telegram polling error: %s", type(e).__name__)
                    await asyncio.sleep(5)
    finally:
        for task in list(tasks):      # stopping: what was cut off stays 'received' and is picked up after the restart
            task.cancel()
