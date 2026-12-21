"""Which service carries a message: whatsapp, sms, telegram, or test (the local test page).

A seller is keyed by sellers.phone_e164. WhatsApp and SMS share the phone number, so a seller keeps one
notebook across both. Telegram doesn't reveal phone numbers: its sellers are keyed 'tg:<chat id>'.
"""
from __future__ import annotations

from . import sms, telegram, whatsapp
from .config import get_settings

TELEGRAM_PREFIX = "tg:"
TEST_ADDRESS = "test:page"


def is_allowed(channel: str, address: str) -> bool:
    s = get_settings()
    if channel == "test":
        return s.test_page_enabled
    if channel == "telegram":
        # Anyone can find a bot, so an empty list means nobody. "*" opens it to everyone.
        ids = s.allowed_telegram
        return "*" in ids or address.removeprefix(TELEGRAM_PREFIX) in ids
    return "*" in s.allowed or address in s.allowed     # an empty list means nobody here too


async def send(channel: str, address: str, body: str, buttons: list[list[str]] | None = None) -> tuple[str, str | None]:
    """Returns (status, provider_message_id). Only Telegram shows buttons; an empty list removes them."""
    if channel == "telegram":
        return await telegram.send_text(address.removeprefix(TELEGRAM_PREFIX), body, buttons)
    if channel == "sms":
        return await sms.send_text(address, body)
    if channel == "test":
        return "logged", None      # the page shows the replies itself
    return await whatsapp.send_text(address, body)


async def download_media(channel: str, media_id: str) -> bytes | None:
    if channel == "telegram":
        return await telegram.download_media(media_id)
    if channel == "whatsapp":
        return await whatsapp.download_media(media_id)
    return None
