"""Voice notes (§4.3), optional in the pilot.

With no ASSEMBLYAI_API_KEY, a voice note gets the fixed "please type it" reply. With a key, the note is
transcribed and read back to the seller ("I heard: ... Is that right?") before anything is stored,
because Kreyòl speech recognition is the least proven part of the stack. Check Kreyòl support and
accuracy with real voice notes before turning this on (see the setup guide).
"""
from __future__ import annotations

import asyncio
import logging
import os

import httpx

from .config import get_settings

log = logging.getLogger("kane.stt")
API = "https://api.assemblyai.com/v2"


def enabled() -> bool:
    return bool(get_settings().assemblyai_api_key)


async def transcribe(audio: bytes) -> tuple[str, float] | None:
    s = get_settings()
    headers = {"authorization": s.assemblyai_api_key}
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            up = await client.post(f"{API}/upload", headers=headers, content=audio)
            up.raise_for_status()
            body = {"audio_url": up.json()["upload_url"]}
            lang = os.environ.get("ASSEMBLYAI_LANGUAGE_CODE", "")
            if lang:
                body["language_code"] = lang
            else:
                body["language_detection"] = True
            if s.assemblyai_speech_model:
                body["speech_model"] = s.assemblyai_speech_model
            r = await client.post(f"{API}/transcript", headers=headers, json=body)
            r.raise_for_status()
            tid = r.json()["id"]
            for _ in range(40):
                await asyncio.sleep(1.5)
                g = await client.get(f"{API}/transcript/{tid}", headers=headers)
                j = g.json()
                if j.get("status") == "completed":
                    return (j.get("text") or "").strip(), float(j.get("confidence") or 0)
                if j.get("status") == "error":
                    log.error("STT error: %s", j.get("error"))
                    return None
    except (httpx.HTTPError, KeyError, ValueError) as e:
        log.error("STT failed: %s", e)
    return None
