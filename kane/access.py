"""Who may start using Kanè, and the switches the admin page and the ops commands change.

Sign-up modes (app setting "signup_mode", default SIGNUP_MODE):
  allowlist  only ALLOWED_NUMBERS / ALLOWED_TELEGRAM_IDS (an empty list lets nobody in; * lets everyone in)
  invite     the listed people, plus anyone whose first message carries a valid invite code
  open       anyone, up to signup_daily_cap new sellers a day (Haiti time); past it, "come back tomorrow"
A valid invite code always lets someone in, whatever the mode, and records where they came from.
Strangers who are turned away leave no row about them: only a count in ops_counters.
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

from . import clock
from .config import get_settings
from .db import fetchall, fetchone, fetchval

MODES = ("allowlist", "invite", "open")
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,23}$")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,23}")


# ---------------------------------------------------------------------------
# App settings

async def get_setting(conn, key: str, default=None):
    v = await fetchval(conn, "select value from app_settings where key=%s", (key,))
    return default if v is None else v


async def set_setting(conn, key: str, value, actor: str) -> None:
    await conn.execute("""insert into app_settings (key, value, updated_at, updated_by) values (%s,%s,%s,%s)
                          on conflict (key) do update set value=excluded.value, updated_at=excluded.updated_at,
                          updated_by=excluded.updated_by""", (key, json.dumps(value), clock.now(), actor))
    await audit(conn, actor, f"set_{key}", key, value)


async def audit(conn, actor: str, action: str, target: str | None, detail) -> None:
    await conn.execute("insert into audit_log (actor, action, target, detail, created_at) values (%s,%s,%s,%s,%s)",
                       (actor, action, target, json.dumps(detail, default=str), clock.now()))


async def signup_mode(conn) -> str:
    v = await get_setting(conn, "signup_mode")
    mode = (v or {}).get("mode") or get_settings().signup_mode
    return mode if mode in MODES else "allowlist"


async def daily_cap(conn) -> int:
    v = await get_setting(conn, "signup_daily_cap")
    return int((v or {}).get("n", get_settings().signup_daily_cap))


async def rules_only(conn) -> bool:
    return bool((await get_setting(conn, "rules_only") or {}).get("on"))


async def outbound_held(conn) -> bool:
    return bool((await get_setting(conn, "hold_outbound") or {}).get("on"))


# ---------------------------------------------------------------------------
# Days and counters (Haiti time by default: that is where the sellers' days are)

def metrics_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().metrics_timezone)


def local_day(at: datetime | None = None):
    return (at or clock.now()).astimezone(metrics_tz()).date()


def day_bounds(day) -> tuple[datetime, datetime]:
    tz = metrics_tz()
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    nxt = day + timedelta(days=1)
    return start, datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz)


async def bump(conn, name: str, n: int = 1) -> None:
    await conn.execute("""insert into ops_counters (day, name, n) values (%s,%s,%s)
                          on conflict (day, name) do update set n = ops_counters.n + excluded.n""",
                       (local_day(), name, n))


# ---------------------------------------------------------------------------
# Invite codes

def normalize_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9-]", "", code.strip().upper().replace("_", "-"))


CODE_RANDOM_CHARS = 6       # 32^6, about a billion: not something a script guesses. It was 3 (about 33,000).


def new_code(source: str) -> str:
    """A code built from the source, easy to read aloud: MACHE-KAY-7Q4X2M."""
    base = normalize_code(re.sub(r"\s+", "-", source))[:12].strip("-") or "KANE"
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O, 1/I
    return f"{base}-{''.join(secrets.choice(alphabet) for _ in range(CODE_RANDOM_CHARS))}"


# Someone who keeps being turned away (no code, a wrong code, not on the list) gets a few polite answers and then
# silence: no more replies to pay for, and no more tries at guessing a code. Kept in memory: there is one server
# process, and forgetting the counts at a restart costs nothing.
REFUSALS_PER_HOUR = 5
_refusals: dict[str, list] = {}


def refused_too_often(address: str) -> bool:
    cutoff = clock.now() - timedelta(hours=1)
    recent = [t for t in _refusals.get(address, []) if t > cutoff]
    if recent:
        _refusals[address] = recent
    else:
        _refusals.pop(address, None)
    return len(recent) >= REFUSALS_PER_HOUR


def note_refusal(address: str) -> None:
    if len(_refusals) > 20000:                         # a flood of made-up senders: start over rather than grow
        _refusals.clear()
    _refusals.setdefault(address, []).append(clock.now())


def share_links(code: str) -> dict:
    s = get_settings()
    out = {}
    if s.whatsapp_display_number:
        digits = re.sub(r"\D", "", s.whatsapp_display_number)
        out["whatsapp"] = f"https://wa.me/{digits}?text={quote('Bonjou Kanè ' + code)}"
    if s.telegram_bot_username:
        out["telegram"] = f"https://t.me/{s.telegram_bot_username}?start={code}"
    return out


async def create_code(conn, source: str, actor: str, max_uses: int | None = None, days: int | None = None,
                      code: str | None = None) -> dict:
    source = " ".join(source.split())[:60]
    if not source:
        raise ValueError("Say where the code is handed out, for example a market or a person.")
    code = normalize_code(code) if code else new_code(source)
    if not CODE_RE.match(code):
        raise ValueError("A code is 3 to 24 letters, digits or dashes.")
    if max_uses is not None and max_uses < 1:
        raise ValueError("Uses must be 1 or more.")
    expires = clock.now() + timedelta(days=days) if days else None
    row = await fetchone(conn, """insert into invite_codes (code, source, max_uses, expires_at, created_by, created_at)
                                  values (%s,%s,%s,%s,%s,%s) on conflict (code) do nothing returning *""",
                         (code, source, max_uses, expires, actor, clock.now()))
    if row is None:
        raise ValueError(f"The code {code} already exists.")
    await audit(conn, actor, "create_invite_code", code, {"source": source, "max_uses": max_uses, "expires_at": expires})
    return row


async def end_code(conn, code: str, actor: str) -> bool:
    row = await fetchone(conn, "update invite_codes set ended_at=%s where code=%s and ended_at is null returning code",
                         (clock.now(), normalize_code(code)))
    if row:
        await audit(conn, actor, "end_invite_code", row["code"], {})
    return row is not None


async def list_codes(conn) -> list[dict]:
    return await fetchall(conn, """select c.*, (select count(*) from sellers s where s.invite_code = c.code
                                                and s.activated_at is not null) as signed_up
                                   from invite_codes c order by c.ended_at nulls first, c.created_at desc""")


def code_state(row: dict) -> str:
    if row["ended_at"]:
        return "ended"
    if row["expires_at"] and row["expires_at"] <= clock.now():
        return "expired"
    if row["max_uses"] is not None and row["uses"] >= row["max_uses"]:
        return "used up"
    return "active"


async def _find_code(conn, text: str | None) -> dict | None:
    tokens = {normalize_code(t) for t in _TOKEN.findall(text or "")}
    tokens = [t for t in tokens if CODE_RE.match(t)]
    if not tokens:
        return None
    rows = await fetchall(conn, "select * from invite_codes where code = any(%s)", (tokens,))
    live = [r for r in rows if code_state(r) == "active"]
    return live[0] if live else (rows[0] if rows else None)


# ---------------------------------------------------------------------------
# The gate for someone Kanè doesn't know yet

def _listed(channel: str, address: str) -> bool:
    s = get_settings()
    if channel == "telegram":
        ids = s.allowed_telegram
        return "*" in ids or address.removeprefix("tg:") in ids
    return "*" in s.allowed or address in s.allowed


async def admit(conn, channel: str, address: str, text: str | None) -> tuple[bool, str, dict | None]:
    """Returns (let in, reason or source, invite code row to use). Reasons when refused:
    'need_code', 'code_not_valid', 'signup_full', 'not_enrolled'."""
    s = get_settings()
    if channel == "test":
        return s.test_page_enabled, "test", None
    code = await _find_code(conn, text)
    if code is not None and code_state(code) == "active":
        return True, code["source"], code
    if _listed(channel, address):
        return True, "list", None
    mode = await signup_mode(conn)
    if mode == "allowlist":
        return False, "not_enrolled", None     # an empty list is nobody, on every channel
    if mode == "invite":
        return False, ("code_not_valid" if code is not None else "need_code"), None
    start, end = day_bounds(local_day())
    today = await fetchval(conn, """select count(*) from sellers where created_at >= %s and created_at < %s
                                    and source = 'open'""", (start, end))
    if today >= await daily_cap(conn):
        return False, "signup_full", None
    return True, "open", None


async def use_code(conn, code: str) -> bool:
    """Counts one use, unless the code was used up in the meantime."""
    row = await fetchone(conn, """update invite_codes set uses = uses + 1 where code=%s and ended_at is null
                                  and (expires_at is null or expires_at > %s) and (max_uses is null or uses < max_uses)
                                  returning code""", (code, clock.now()))
    return row is not None


# ---------------------------------------------------------------------------
# Pausing or blocking one seller

ACCESS = ("ok", "paused", "blocked")


async def set_access(conn, seller_id, state: str, actor: str) -> dict | None:
    if state not in ACCESS:
        raise ValueError("unknown state")
    row = await fetchone(conn, "update sellers set access=%s, paused_notice_at=null where id=%s returning id, display_name",
                         (state, seller_id))
    if row:
        await audit(conn, actor, f"seller_{state}", str(seller_id), {})
    return row
