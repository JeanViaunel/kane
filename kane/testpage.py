"""A chat page at /test that talks to Kanè without WhatsApp. Off unless TEST_PAGE_ENABLED=true.

It has no login, so it answers only on the home network. Three things must all hold, even when it is on:
the request did not come through a proxy or tunnel, the address it was sent FROM is a private or local one,
and the host name it asked for is a local one. The sender's address is the one the connection really came
from (it can't be typed in, unlike the Host header), so publishing the app's port by mistake does not open the page.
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


# This machine and the home networks. Named one by one: Python's is_private also covers ranges that are not homes.
HOME_NETWORKS = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                                                   "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10")]


def _private(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return any(ip.version == n.version and ip in n for n in HOME_NETWORKS)


def is_local(request: Request) -> bool:
    if any(h in request.headers for h in PROXY_HEADERS):
        return False
    if request.client is None or not _private(request.client.host):
        return False
    host = (request.url.hostname or "").lower()
    return host == "localhost" or host.endswith(".local") or _private(host)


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
