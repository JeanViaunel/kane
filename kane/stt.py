"""Voice notes (§4.3), optional in the pilot.

With no ASSEMBLYAI_API_KEY, a voice note gets the fixed "please type it" reply. With a key, the note is
transcribed and read back to the seller ("I heard: ... Is that right?") before anything is stored,
because Kreyòl speech recognition is the least proven part of the stack. Check Kreyòl support and
accuracy with real voice notes before turning this on (see the setup guide).

DEEPSEEK_VOICE=true uses DeepSeek instead, for ENGLISH voice notes only: Kreyòl isn't one of its languages,
and it turned real Kreyòl notes into Indonesian and French nonsense (tested Dec 18, 2026).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re

import httpx

from .config import get_settings

log = logging.getLogger("kane.stt")
API = "https://api.assemblyai.com/v2"


DEEPSEEK_API = "https://api.deepseek.com/v1/tools/asr"
DEEPSEEK_MAX_BYTES = 8 * 1024 * 1024
DEEPSEEK_USD_PER_HOUR = 0.116          # list price


def enabled() -> bool:
    return bool(get_settings().assemblyai_api_key) or english_only()


def english_only() -> bool:
    s = get_settings()
    return bool(s.deepseek_voice and s.deepseek_api_key and not s.assemblyai_api_key)


_UNITS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                     "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_NUMBER = "|".join([*_UNITS, *_TENS, "hundred", "thousand"])
_NUMBER_RUN = re.compile(rf"\b(?:a (?=hundred|thousand))?(?:{_NUMBER})(?:(?:[ -]| and )(?:{_NUMBER}))*\b", re.I)


def _number(words: str) -> str:
    total = current = 0
    for w in re.findall(r"[a-z]+", words.lower()):
        if w in _UNITS or w in _TENS:
            current += _UNITS.get(w, 0) + _TENS.get(w, 0)
        elif w == "hundred":
            current = (current or 1) * 100
        elif w == "thousand":
            total, current = total + (current or 1) * 1000, 0
    return str(total + current)


def clean_english(text: str) -> str:
    """Spoken numbers to digits (amounts are checked against digits), and 'gourdes' as the recogniser mishears it."""
    text = _NUMBER_RUN.sub(lambda m: _number(m.group()), text)
    return re.sub(r"(\d) (?:goods?|guids?|gourds?|gouds?|goudes|guards?|gords?|goats?)\b", r"\1 gourdes", text, flags=re.I).strip()


async def transcribe_english(audio: bytes) -> tuple[str | None, float]:
    """(text, cost in USD). No text: too long, not audio DeepSeek reads, or the service failed."""
    if len(audio) > DEEPSEEK_MAX_BYTES:
        return None, 0.0
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(DEEPSEEK_API, headers={"Authorization": f"Bearer {get_settings().deepseek_api_key}"},
                                  files={"file": ("voice.ogg", audio, "audio/ogg")})
            r.raise_for_status()
            data = r.json()
        return clean_english(data.get("text") or "") or None, float(data.get("duration_ms") or 0) / 3_600_000 * DEEPSEEK_USD_PER_HOUR
    except httpx.HTTPStatusError as e:
        log.error("STT refused: %s", e.response.status_code)
    except (httpx.HTTPError, ValueError) as e:
        log.error("STT failed: %s", type(e).__name__)
    return None, 0.0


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
