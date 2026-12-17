"""A chat page at /test that talks to Kanè without WhatsApp. Off unless TEST_PAGE_ENABLED=true.

It has no login, so it answers only on the home network: requests that came through a proxy or tunnel,
or that used a public host name, get 404 even when it is on.
"""
from __future__ import annotations

import ipaddress
import pathlib
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import channels, conversation
from .config import get_settings
from .db import fetchall, transaction
from .whatsapp import Inbound

STATIC = pathlib.Path(__file__).resolve().parent / "static"
PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "cf-connecting-ip", "cf-ray")


def is_local(request: Request) -> bool:
    if any(h in request.headers for h in PROXY_HEADERS):
        return False
    host = (request.url.hostname or "").lower()
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def guard(request: Request) -> None:
    if not get_settings().test_page_enabled or not is_local(request):
        raise HTTPException(404)


router = APIRouter(prefix="/test", dependencies=[Depends(guard)])


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.get("")
async def page():
    return FileResponse(STATIC / "test.html", headers={"Cache-Control": "no-store"})


@router.get("/web.css")
async def css():
    return FileResponse(STATIC / "web.css")


@router.get("/messages")
async def history():
    async with transaction() as conn:
        rows = await fetchall(conn, """select m.direction, m.body from messages m join sellers s on s.id = m.seller_id
                                       where s.phone_e164 = %s order by m.seq desc limit 100""", (channels.TEST_ADDRESS,))
    return [{"mine": r["direction"] == "inbound", "text": r["body"] or ""} for r in reversed(rows)]


@router.post("/messages")
async def send(message: Message, request: Request):
    # A JSON content type forces browsers to ask first, so another website can't post here.
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415)
    replies = await conversation.handle_inbound(Inbound(
        provider_message_id=str(uuid.uuid4()), phone_e164=channels.TEST_ADDRESS, kind="text",
        text=message.text, channel="test"))
    return {"replies": replies}
