"""WhatsApp Cloud API: webhook signature check, payload parsing, and sending text (§5, §6).

WHATSAPP_SEND_MODE=log (the default) never calls Meta: messages are written to the messages table
with status 'logged'. Only WHATSAPP_SEND_MODE=live sends, and that needs Python's Meta account.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass

import httpx

from .config import get_settings
from .sending import Sent, failed_http

log = logging.getLogger("kane.whatsapp")

GRAPH = "https://graph.facebook.com"


def verify_signature(body: bytes, header: str | None, app_secret: str) -> bool:
    """X-Hub-Signature-256: sha256=<hex HMAC of the raw body with the app secret>."""
    if not header or not header.startswith("sha256=") or not app_secret:
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


def sign(body: bytes, app_secret: str) -> str:
    """Used by tests and scripts/simulate.py to build signed webhook calls."""
    return "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()


def to_e164(wa_id: str) -> str:
    digits = "".join(ch for ch in wa_id if ch.isdigit())
    return "+" + digits


@dataclass
class Inbound:
    provider_message_id: str
    phone_e164: str
    kind: str                 # text | audio | button | image | other
    text: str | None = None
    media_id: str | None = None
    profile_name: str | None = None
    timestamp: int | None = None
    channel: str = "whatsapp"   # whatsapp | sms | telegram | test (see channels.py)


@dataclass
class StatusUpdate:
    provider_message_id: str
    status: str               # sent | delivered | read | failed


def parse_payload(payload: dict) -> tuple[list[Inbound], list[StatusUpdate]]:
    msgs: list[Inbound] = []
    statuses: list[StatusUpdate] = []
    for entry in payload.get("entry", []) or []:
        for change in entry.get("changes", []) or []:
            value = change.get("value", {}) or {}
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts", []) or []}
            for m in value.get("messages", []) or []:
                mtype = m.get("type")
                wa = m.get("from", "")
                base = dict(provider_message_id=m.get("id", ""), phone_e164=to_e164(wa), profile_name=names.get(wa),
                            timestamp=int(m["timestamp"]) if str(m.get("timestamp", "")).isdigit() else None)
                if mtype == "text":
                    msgs.append(Inbound(kind="text", text=(m.get("text") or {}).get("body", ""), **base))
                elif mtype in ("audio", "voice"):
                    msgs.append(Inbound(kind="audio", media_id=(m.get(mtype) or {}).get("id"), **base))
                elif mtype == "button":
                    msgs.append(Inbound(kind="button", text=(m.get("button") or {}).get("text", ""), **base))
                elif mtype == "interactive":
                    inter = m.get("interactive") or {}
                    reply = inter.get("button_reply") or inter.get("list_reply") or {}
                    msgs.append(Inbound(kind="button", text=reply.get("title", ""), **base))
                elif mtype in ("image", "document", "video", "sticker"):
                    msgs.append(Inbound(kind="image", media_id=(m.get(mtype) or {}).get("id"),
                                        text=(m.get(mtype) or {}).get("caption"), **base))
                else:
                    msgs.append(Inbound(kind="other", **base))
            for s in value.get("statuses", []) or []:
                statuses.append(StatusUpdate(provider_message_id=s.get("id", ""), status=s.get("status", "")))
    return msgs, statuses


async def send_text(to_e164_number: str, body: str) -> tuple[str, str | None]:
    """Returns (status, provider_message_id). In log mode nothing leaves the server."""
    s = get_settings()
    if s.wa_send_mode != "live":
        log.info("WA[log] to %s: %s", to_e164_number[:-4] + "****", body.replace("\n", " | "))
        return "logged", None
    url = f"{GRAPH}/{s.wa_graph_version}/{s.wa_phone_number_id}/messages"
    data = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to_e164_number.lstrip("+"),
            "type": "text", "text": {"preview_url": False, "body": body[:4096]}}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(url, json=data, headers={"Authorization": f"Bearer {s.wa_access_token}"})
        if r.status_code >= 400:
            log.error("WA send failed %s: %s", r.status_code, r.text[:300])
            return failed_http(r.status_code)
        mid = ((r.json().get("messages") or [{}])[0]).get("id")
        return "sent", mid
    except (httpx.HTTPError, ValueError) as e:
        log.error("WA send error: %s", type(e).__name__)
        return Sent("failed")


async def download_media(media_id: str) -> bytes | None:
    """Fetch a voice note from Meta (two calls: media URL, then the file)."""
    s = get_settings()
    if s.wa_send_mode != "live" or not s.wa_access_token:
        return None
    headers = {"Authorization": f"Bearer {s.wa_access_token}"}
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.get(f"{GRAPH}/{s.wa_graph_version}/{media_id}", headers=headers)
        if r.status_code >= 400:
            return None
        url = r.json().get("url")
        if not url:
            return None
        f = await client.get(url, headers=headers)
        return f.content if f.status_code < 400 else None
