"""One-time codes for SMS (review finding 8).

The sender number of an SMS can be forged. What a forger cannot do is read an SMS sent *to* that number. So:

- An SMS number counts only after its owner sends back a code Kanè texted to it. Until then nothing from that
  number is processed, and what arrived before the code is never processed afterwards either: it could be forged.
  The seller is asked to send her message again.
- Deleting everything by SMS needs a fresh code each time, whatever was confirmed before.

What this does not stop: once a number is confirmed, a forged SMS from it is still taken as the seller's (a sale
added, a question asked; answers go to the real phone). That is why SMS is off unless SMS_ENABLED is set.

Only a keyed hash of a code is stored. Codes are sent without being written to the message log.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from . import clock
from .config import get_settings
from .db import fetchone, fetchval

CODE_MINUTES = 10       # a code works this long
MAX_TRIES = 5           # wrong answers before a code is dropped
RESEND_MINUTES = 2      # a new code to one number no sooner than this after the last
MAX_PER_DAY = 5         # codes to one number in a day (each one is a paid SMS)
MAX_PER_HOUR = 60       # codes to all numbers in an hour: a flood of forged senders stops costing here


def _hash(address: str, purpose: str, code: str) -> str:
    key = hashlib.sha256(b"kane-sms-code:" + get_settings().app_secret.encode()).digest()
    return hmac.new(key, f"{address}|{purpose}|{code}".encode(), hashlib.sha256).hexdigest()


def looks_like_code(text: str) -> str | None:
    """The six digits, when the message is nothing but a code ("493 827" and "493827." count)."""
    t = "".join(ch for ch in (text or "") if not ch.isspace()).strip(".!")
    return t if len(t) == 6 and t.isdigit() else None


async def verified(conn, address: str) -> bool:
    return await fetchval(conn, "select 1 from sms_numbers where address = %s", (address,)) is not None


async def mark_verified(conn, address: str) -> None:
    await conn.execute("insert into sms_numbers (address, verified_at) values (%s, %s) on conflict do nothing",
                       (address, clock.now()))
    await conn.execute("update seller_channels set verified_at = %s where channel = 'sms' and address = %s",
                       (clock.now(), address))
    await conn.execute("delete from sms_codes where address = %s and purpose = 'link'", (address,))


async def issue(conn, address: str, purpose: str) -> str | None:
    """A new code for this number, or None when one was sent too recently or too many were sent today."""
    now = clock.now()
    today = now.date()
    row = await fetchone(conn, "select * from sms_codes where address = %s and purpose = %s for update", (address, purpose))
    sends = row["sends"] if row and row["day"] == today else 0
    if row and (now - row["sent_at"] < timedelta(minutes=RESEND_MINUTES) or sends >= MAX_PER_DAY):
        return None
    if await fetchval(conn, "select count(*) from sms_codes where sent_at > %s", (now - timedelta(hours=1),)) >= MAX_PER_HOUR:
        return None
    code = f"{secrets.randbelow(10 ** 6):06d}"
    await conn.execute("""
        insert into sms_codes (address, purpose, code_hash, expires_at, sent_at, tries, day, sends)
        values (%s, %s, %s, %s, %s, 0, %s, 1)
        on conflict (address, purpose) do update set code_hash = excluded.code_hash, expires_at = excluded.expires_at,
            sent_at = excluded.sent_at, tries = 0, day = excluded.day, sends = %s""",
                       (address, purpose, _hash(address, purpose, code), now + timedelta(minutes=CODE_MINUTES), now,
                        today, sends + 1))
    return code


async def check(conn, address: str, purpose: str, text: str) -> bool:
    """True once, for the right code in time. A wrong answer counts; after MAX_TRIES the code is dead."""
    code = looks_like_code(text)
    row = await fetchone(conn, "select * from sms_codes where address = %s and purpose = %s for update", (address, purpose))
    if not row or not row["code_hash"] or row["expires_at"] < clock.now() or row["tries"] >= MAX_TRIES:
        return False
    if code and hmac.compare_digest(row["code_hash"], _hash(address, purpose, code)):
        # Used: it cannot be replayed. The row stays for the day's count of sends.
        await conn.execute("update sms_codes set code_hash = '', expires_at = %s where address = %s and purpose = %s",
                           (clock.now(), address, purpose))
        return True
    await conn.execute("update sms_codes set tries = tries + 1 where address = %s and purpose = %s", (address, purpose))
    return False
