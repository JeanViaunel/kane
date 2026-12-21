"""Voice notes (§4.3), optional in the pilot.

OPENAI_API_KEY turns on Kreyòl, French and English (tested on real Kreyòl notes, Dec 21, 2026). OpenAI refuses the
language code 'ht', so Kreyòl is asked for in the prompt. It goes before the two services below.

With no key at all, a voice note gets the fixed "please type it" reply. With AssemblyAI, the note is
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
from .normalize import norm_word

log = logging.getLogger("kane.stt")
API = "https://api.assemblyai.com/v2"


DEEPSEEK_API = "https://api.deepseek.com/v1/tools/asr"
DEEPSEEK_MAX_BYTES = 8 * 1024 * 1024
DEEPSEEK_USD_PER_HOUR = 0.116          # list price

OPENAI_API = "https://api.openai.com/v1/audio/transcriptions"
OPENAI_MAX_BYTES = 1024 * 1024         # about 4 minutes of a Telegram voice note
OPENAI_USD_PER_MINUTE = 0.0045         # gpt-transcribe list price
OPENAI_PROMPT = ("A Haitian market seller speaks Haitian Creole (Kreyòl ayisyen), French or English, and records sales, "
                 "purchases, debts and payments. Write Haitian Creole in its own spelling, not as French.")
OPENAI_KEYWORDS = ("diri", "lwil", "pwa", "mayi", "sik", "savon", "mamit", "galon", "sak", "goud", "dola ayisyen",
                   "dola ameriken", "a kredi", "achte", "vann", "dwe", "peye")


def enabled() -> bool:
    return openai() or bool(get_settings().assemblyai_api_key) or english_only()


def openai() -> bool:
    return bool(get_settings().openai_api_key)


def english_only() -> bool:
    s = get_settings()
    return bool(s.deepseek_voice and s.deepseek_api_key and not s.assemblyai_api_key and not s.openai_api_key)


def service() -> str:
    """The company named on the privacy page."""
    return "OpenAI" if openai() else "DeepSeek" if english_only() else "AssemblyAI"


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


def clean_openai(text: str, languages: list[str]) -> str:
    """'$60' is how the recogniser writes both 'sixty dollars' and 'dola': spell it out, keeping any word after it."""
    text = re.sub(r"\$\s*(\d[\d.,]*\d|\d)(?=\s*(?:ayisyen|ayitien|ameriken|meriken))", r"\1 dola", text, flags=re.I)
    text = re.sub(r"\$\s*(\d[\d.,]*\d|\d)", r"\1 dollars" if languages == ["en"] else r"\1 dola", text)
    return clean_english(text) if languages == ["en"] else text.strip()


def known_names(text: str, names: list[str]) -> str:
    """'Ti Pyè' -> 'Tipye' when the seller already has a Tipye: same letters, other spaces or accents."""
    def key(s: str) -> str:
        return re.sub(r"[^a-z]", "", norm_word(s))
    known = {key(n): n for n in names if len(key(n)) >= 4}
    words = list(re.finditer(r"[^\W\d_]+(?:['-][^\W\d_]+)*", text))
    out, pos, i = [], 0, 0
    while i < len(words):
        for n in (3, 2, 1):
            if i + n > len(words):
                continue
            a, b = words[i].start(), words[i + n - 1].end()
            name = known.get(key(text[a:b]))
            if name and not re.search(r"[^\w\s'-]", text[a:b]):
                out += [text[pos:a], name]
                pos, i = b, i + n
                break
        else:
            i += 1
    return "".join(out) + text[pos:]


async def transcribe_openai(audio: bytes) -> tuple[str | None, float]:
    """(text, cost in USD). No text: too long, nothing said, or the service failed."""
    if len(audio) > OPENAI_MAX_BYTES:
        return None, 0.0
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(OPENAI_API, headers={"Authorization": f"Bearer {s.openai_api_key}"},
                                  data={"model": s.openai_transcribe_model, "prompt": OPENAI_PROMPT,
                                        "keywords[]": list(OPENAI_KEYWORDS)},
                                  files={"file": ("voice.ogg", audio, "audio/ogg")})
            r.raise_for_status()
            data = r.json()
        langs = [x.get("code") for x in data.get("languages") or []]
        cost = float((data.get("usage") or {}).get("seconds") or 0) / 60 * OPENAI_USD_PER_MINUTE
        return clean_openai(data.get("text") or "", langs) or None, cost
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
