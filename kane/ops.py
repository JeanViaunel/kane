"""Running Kanè: alerts, the daily digest, the heartbeat, onboarding nudges and the ops commands.

All of it goes to one Telegram chat, OPS_TELEGRAM_CHAT_ID (the person running Kanè, never a seller).
scheduler_tick() in main.py calls tick() once a minute; each job decides itself whether it is due.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx

from . import access, clock, metrics, telegram
from . import catalog as C
from .config import get_settings
from .db import advisory_key, fetchall, fetchone, fetchval, transaction
from .normalize import money
from .outbound import Outbox, in_quiet_hours, window_open

log = logging.getLogger("kane.ops")
CHECK_MINUTES = 5
LOGIN_MINUTES = 10


# Commands the ops chat understands. Anything else from that chat (the / menu, a sale) goes to Kanè as usual,
# because the owner's chat is often a seller chat too.
COMMANDS = {"/ops", "/stats", "/admin", "/invite", "/codes", "/endcode", "/mode", "/rules", "/hold"}


def is_ops_command(text: str) -> bool:
    parts = text.strip().split()
    return bool(parts) and parts[0].lower().split("@")[0] in COMMANDS


def is_ops_chat(chat_id: str) -> bool:
    ops = get_settings().ops_telegram_chat_id.strip()
    return bool(ops) and str(chat_id) == ops


async def notify(text: str) -> bool:
    """Sends one message to the ops chat. Never raises: a failed alert must not stop the scheduler."""
    chat = get_settings().ops_telegram_chat_id.strip()
    if not chat or not telegram.enabled():
        log.warning("ops message not sent (no OPS_TELEGRAM_CHAT_ID or no bot): %s", text.splitlines()[0])
        return False
    try:
        status, _ = await telegram.send_text(chat, text)
        return status == "sent"
    except Exception:
        log.exception("ops message failed")
        return False


async def _state(conn, key: str, default=None):
    v = await fetchval(conn, "select value from ops_state where key=%s", (key,))
    return default if v is None else v


async def _set_state(conn, key: str, value) -> None:
    await conn.execute("""insert into ops_state (key, value, updated_at) values (%s,%s,%s)
                          on conflict (key) do update set value=excluded.value, updated_at=excluded.updated_at""",
                       (key, json.dumps(value, default=str), clock.now()))


def _ops_now() -> datetime:
    return clock.now().astimezone(ZoneInfo(get_settings().ops_timezone))


def _fmt_usd(v: float) -> str:
    return f"${v:,.2f}"


# ---------------------------------------------------------------------------
# The scheduler entry point

async def tick() -> dict:
    out = {}
    async with transaction() as conn:
        await _set_state(conn, "tick_at", clock.now().isoformat())
    for name, job in (("rollup", _rollup), ("checks", run_checks), ("digest", run_digest),
                      ("heartbeat", heartbeat), ("nudges", run_nudges)):
        try:
            out[name] = await job()
        except Exception:
            log.exception("ops job %s failed", name)
            async with transaction() as conn:
                await conn.execute("insert into job_failures (job, error, created_at) values (%s, %s, %s)",
                                   (f"ops_{name}", "failed: see logs", clock.now()))
            out[name] = "error"
    return out


async def _rollup() -> int:
    async with transaction() as conn:
        return await metrics.rollup(conn)


async def heartbeat(force: bool = False) -> bool:
    """Pings HEARTBEAT_URL every 5 minutes. If the pings stop, the outside service tells you."""
    url = get_settings().heartbeat_url
    if not url:
        return False
    async with transaction() as conn:
        last = await _state(conn, "heartbeat_at")
        if not force and last and clock.now() - datetime.fromisoformat(last) < timedelta(minutes=CHECK_MINUTES):
            return False
        await _set_state(conn, "heartbeat_at", clock.now().isoformat())
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.get(url)
        return True
    except httpx.HTTPError as e:
        log.warning("heartbeat ping failed: %s", type(e).__name__)
        return False


# ---------------------------------------------------------------------------
# Alerts

async def _conditions(conn) -> dict[str, str]:
    """Problems right now: key -> one plain line. An alert opens when a key appears and closes when it goes."""
    s = get_settings()
    now = clock.now()
    hour = (now - timedelta(hours=1), now)
    h = (await metrics.window(conn, *hour))["health"]
    found = {}
    if h["job_failures"]:
        jobs = await fetchall(conn, "select job, count(*) as n from job_failures where created_at >= %s group by 1",
                              (hour[0],))
        found["jobs"] = "Background jobs failed in the last hour: " + ", ".join(f"{r['job']} ({r['n']})" for r in jobs) + "."
    if h["parse_errors"] >= 5:
        found["parser"] = (f"{h['parse_errors']} model errors in the last hour. The rules parser is answering meanwhile; "
                           "check the Anthropic key and status.")
    stuck = await fetchval(conn, """select count(*) from messages where status = 'parse_pending' and created_at < %s""",
                           (now - timedelta(minutes=15),))
    if stuck:
        found["pending"] = f"{stuck} seller messages have waited more than 15 minutes to be read."
    if h["send_failed"] >= 3:
        found["send"] = f"{h['send_failed']} replies to sellers failed to send in the last hour."
    if h["voice_failed"] >= 3:
        found["voice"] = f"{h['voice_failed']} voice notes could not be turned into text in the last hour."
    start, _ = access.day_bounds(access.local_day())
    spent = float(await fetchval(conn, "select coalesce(sum(cost_usd_estimate), 0) from parse_runs where created_at >= %s",
                                 (start,)))
    if spent >= s.daily_spend_cap_usd:
        found["spend"] = (f"Model spend today is {_fmt_usd(spent)}, past the {_fmt_usd(s.daily_spend_cap_usd)} cap. "
                          "Everyone uses the rules parser until midnight in Haiti.")
    elif s.daily_llm_budget_usd and spent >= s.daily_llm_budget_usd:
        # The lower of the two limits. It used to switch everyone to the rules parser with only a log line.
        found["budget"] = (f"Model spend today is {_fmt_usd(spent)}, past the {_fmt_usd(s.daily_llm_budget_usd)} daily budget "
                           "(DAILY_LLM_BUDGET_USD). Everyone uses the rules parser until midnight in Haiti. "
                           "Raise the budget in .env if this is too low for a normal day.")
    local = now.astimezone(access.metrics_tz()).time()
    if time(12, 0) <= local < time(20, 0):
        week = await fetchval(conn, """select count(distinct seller_id) from messages where direction = 'inbound'
                                       and created_at >= %s""", (now - timedelta(days=7),))
        recent = await fetchval(conn, "select count(*) from messages where direction = 'inbound' and created_at >= %s",
                                (now - timedelta(hours=6),))
        if week >= 3 and not recent:
            found["silent"] = (f"No seller message in the last 6 hours of the Haiti day, though {week} sellers wrote this week. "
                               "The WhatsApp webhook or the tunnel may be down.")
    return found


async def run_checks(force: bool = False) -> dict:
    async with transaction() as conn:
        await conn.execute("select pg_advisory_xact_lock(%s)", (advisory_key("kane:ops-checks"),))
        last = await _state(conn, "checks_at")
        if not force and last and clock.now() - datetime.fromisoformat(last) < timedelta(minutes=CHECK_MINUTES):
            return {}
        await _set_state(conn, "checks_at", clock.now().isoformat())
        await _spend_guard(conn)
        found = await _conditions(conn)
        open_ = await _state(conn, "alerts", {})
        opened = {k: v for k, v in found.items() if k not in open_}
        closed = [k for k in open_ if k not in found]
        await _set_state(conn, "alerts", {k: open_.get(k, clock.now().isoformat()) for k in found})
    for k, line in opened.items():
        await notify(f"🔴 Kanè alert\n{line}")
    for k in closed:
        await notify(f"🟢 Kanè: back to normal\n{RESOLVED.get(k, k)}")
    return {"open": sorted(found), "opened": sorted(opened), "closed": sorted(closed)}


RESOLVED = {"jobs": "No more failed background jobs in the last hour.",
            "parser": "The model is answering again.",
            "pending": "No seller message is waiting to be read.",
            "send": "Replies are sending again.",
            "voice": "Voice notes are being understood again.",
            "spend": "Model spend is back under the daily cap.",
            "budget": "A new day: the model budget is available again.",
            "silent": "Seller messages are arriving again."}


async def _spend_guard(conn) -> None:
    """Past DAILY_SPEND_CAP_USD, switch everyone to the rules parser until the next Haiti day."""
    s = get_settings()
    today = access.local_day().isoformat()
    cur = await access.get_setting(conn, "rules_only") or {}
    if cur.get("on") and cur.get("by") == "auto" and cur.get("day") != today:
        await access.set_setting(conn, "rules_only", {"on": False}, "system")
        return
    if cur.get("on"):
        return
    start, _ = access.day_bounds(access.local_day())
    spent = float(await fetchval(conn, "select coalesce(sum(cost_usd_estimate), 0) from parse_runs where created_at >= %s",
                                 (start,)))
    if spent >= s.daily_spend_cap_usd:
        await access.set_setting(conn, "rules_only", {"on": True, "by": "auto", "day": today}, "system")


# ---------------------------------------------------------------------------
# The daily digest

async def digest_text(conn) -> str:
    """Today in Haiti so far, against the same hours the day before, plus where things stand."""
    now = clock.now()
    start, _ = access.day_bounds(access.local_day())
    today = await metrics.window(conn, start, now)
    before = await metrics.window(conn, start - timedelta(days=1), now - timedelta(days=1))
    snap = await metrics.snapshot(conn, now)
    counts = await metrics.counters(conn, access.local_day())
    haiti = now.astimezone(access.metrics_tz())
    r7 = snap["retention_7d"]

    def vs(a, b) -> str:
        return f"({b} the day before)" if a != b else "(same as the day before)"

    lines = [
        "📊 Kanè daily summary",
        f"Haiti, {haiti:%A} {haiti.day} {haiti:%B}, up to {_clock(haiti)} there.",
        "",
        f"👥 Sellers: {snap['sellers']} signed up · {today['new_sellers']} new today · {snap['signing_up']} still signing up",
        f"✅ Active today: {today['active']} {vs(today['active'], before['active'])} · "
        f"last 7 days: {snap['active_7d']} · last 30 days: {snap['active_30d']}",
        f"💬 Messages: {today['msgs_in']} in, {today['msgs_out']} out · {today['msgs_per_active']} per active seller",
        f"🧾 Sales logged: {today['sales']} {vs(today['sales'], before['sales'])} · {today['sales_voice']} by voice · "
        f"{money(today['sales_amount_htg'])} gourdes",
        f"📈 Still active 7 days after joining: {r7['kept']} of {r7['of']} sellers",
        f"📄 Reports opened: {today['report_views']}",
        f"💵 Cost today: {_fmt_usd(today['cost_usd'])} · {_fmt_usd(today['cost_per_active_usd'])} per active seller",
    ]
    away = counts.get("turned_away", 0) + counts.get("signup_full", 0)
    if away:
        lines.append(f"🚪 Turned away today: {away}")
    lines.append(_health_line(today["health"], snap, await _state(conn, "alerts", {})))
    commit = get_settings().commit
    lines.append(f"🔖 Running code: {commit}" if commit != "unknown" else
                 "🔖 Running code: unknown (start Kanè with deploy/common/update.sh to see the commit here)")
    if await access.rules_only(conn):
        lines.append("🔧 Everyone is on the rules parser.")
    if await access.outbound_held(conn):
        lines.append("⏸ Replies to sellers are on hold.")
    return "\n".join(lines)


def _clock(t: datetime) -> str:
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def _health_line(h: dict, snap: dict, alerts: dict) -> str:
    issues = []
    for key, label in (("job_failures", "failed jobs"), ("parse_errors", "model errors"), ("send_failed", "replies not sent"),
                       ("voice_failed", "voice notes not understood")):
        if h.get(key):
            issues.append(f"{h[key]} {label}")
    if snap.get("parse_pending"):
        issues.append(f"{snap['parse_pending']} messages waiting to be read")
    if alerts:
        issues.append(f"{len(alerts)} open alert{'s' if len(alerts) > 1 else ''}")
    return "🩺 Health: " + (", ".join(issues) if issues else "all good")


async def run_digest(force: bool = False) -> bool:
    s = get_settings()
    local = _ops_now()
    hh, mm = (int(x) for x in s.ops_digest_time.split(":"))
    async with transaction() as conn:
        await conn.execute("select pg_advisory_xact_lock(%s)", (advisory_key("kane:ops-digest"),))
        if not force:
            if local.time() < time(hh, mm) or await _state(conn, "digest_day") == local.date().isoformat():
                return False
            await _set_state(conn, "digest_day", local.date().isoformat())
        text = await digest_text(conn)
    return await notify(text)


# ---------------------------------------------------------------------------
# Nudges for new sellers

async def run_nudges() -> int:
    """One reminder to a new seller who hasn't logged a sale 3 hours after signing up (within 2 days)."""
    now = clock.now()
    async with transaction() as conn:
        rows = await fetchall(conn, """select s.* from sellers s where s.status = 'active' and s.access = 'ok'
                                       and s.messaging_opt_in and s.nudged_at is null
                                       and s.activated_at <= %s and s.activated_at >= %s
                                       and not exists (select 1 from sale_events e where e.seller_id = s.id)""",
                              (now - timedelta(hours=3), now - timedelta(hours=48)))
    n = 0
    for seller in rows:
        box = Outbox()
        async with transaction() as conn:
            await conn.execute("select pg_advisory_xact_lock(%s)", (advisory_key(f"seller:{seller['id']}"),))
            local = now.astimezone(ZoneInfo(seller["timezone"]))
            if in_quiet_hours(local) or not await window_open(conn, seller["id"]):
                continue
            await conn.execute("update sellers set nudged_at=%s where id=%s", (now, seller["id"]))
            C.use(seller["language"])
            await box.queue(conn, seller, C.t("nudge_first_sale", name=seller["display_name"] or ""), kind="nudge")
        await box.flush()
        n += 1
    return n


# ---------------------------------------------------------------------------
# Sign-in links for the admin page

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def login_link(conn) -> str:
    token = secrets.token_urlsafe(24)
    await conn.execute("insert into admin_logins (token_hash, expires_at, created_at) values (%s,%s,%s)",
                       (_hash(token), clock.now() + timedelta(minutes=LOGIN_MINUTES), clock.now()))
    await conn.execute("delete from admin_logins where expires_at < %s", (clock.now() - timedelta(days=1),))
    return f"{get_settings().public_base_url}/admin/login/{token}"


async def use_login(conn, token: str) -> bool:
    row = await fetchone(conn, """update admin_logins set used_at=%s where token_hash=%s and used_at is null
                                  and expires_at > %s returning token_hash""", (clock.now(), _hash(token), clock.now()))
    return row is not None


# ---------------------------------------------------------------------------
# Commands from the ops chat

HELP = """Kanè ops commands (the / menu and sales still work in this chat)
/ops  this list
/stats  today's numbers now
/admin  a sign-in link for the admin page (works once, for 10 minutes)
/invite <where> [uses] [days]  a new invite code, e.g. /invite Mache Kafou 20 14
/codes  invite codes and how many joined with each
/endcode <code>  stop a code
/mode allowlist|invite|open [daily cap]  who can sign up
/rules on|off  everyone on the rules parser (no model calls)
/hold on|off  stop or restart all replies to sellers"""


async def command(text: str) -> str:
    parts = text.strip().split()
    cmd = parts[0].lower().split("@")[0] if parts else ""
    args = parts[1:]
    actor = "ops:telegram"
    try:
        async with transaction() as conn:
            if cmd == "/stats":
                return await digest_text(conn)
            if cmd == "/admin":
                url = await login_link(conn)
                await access.audit(conn, actor, "admin_link", None, {})
                return f"🔑 Admin page sign-in (works once, for {LOGIN_MINUTES} minutes):\n{url}"
            if cmd == "/invite":
                nums = []
                while args and args[-1].isdigit() and len(nums) < 2:
                    nums.insert(0, int(args.pop()))
                uses = nums[0] if nums else None
                days = nums[1] if len(nums) > 1 else None
                row = await access.create_code(conn, " ".join(args), actor, uses, days)
                return _code_text(row)
            if cmd == "/codes":
                rows = await access.list_codes(conn)
                if not rows:
                    return "No invite codes yet. Make one with /invite <where>."
                return "🎟 Invite codes\n" + "\n".join(
                    f"{r['code']} · {r['source']} · {r['signed_up']} joined · {r['uses']}"
                    f"{'/' + str(r['max_uses']) if r['max_uses'] else ''} used · {access.code_state(r)}" for r in rows[:30])
            if cmd == "/endcode" and args:
                ok = await access.end_code(conn, args[0], actor)
                return f"Code {access.normalize_code(args[0])} stopped." if ok else "No active code with that name."
            if cmd == "/mode":
                if not args:
                    return (f"Sign-up mode: {await access.signup_mode(conn)}, "
                            f"daily cap {await access.daily_cap(conn)} (used in open mode).")
                mode = args[0].lower()
                if mode not in access.MODES:
                    return "Use /mode allowlist, /mode invite or /mode open [daily cap]."
                await access.set_setting(conn, "signup_mode", {"mode": mode}, actor)
                if len(args) > 1 and args[1].isdigit():
                    await access.set_setting(conn, "signup_daily_cap", {"n": int(args[1])}, actor)
                return f"Sign-up mode is now {mode}."
            if cmd in ("/rules", "/hold") and args and args[0].lower() in ("on", "off"):
                on = args[0].lower() == "on"
                key = "rules_only" if cmd == "/rules" else "hold_outbound"
                value = {"on": on, "by": "ops"} if key == "rules_only" else {"on": on}
                await access.set_setting(conn, key, value, actor)
                if key == "rules_only":
                    return "Everyone is on the rules parser now." if on else "The model parser is back on."
                return "Replies to sellers are on hold." if on else "Replies to sellers are sending again."
    except ValueError as e:
        return str(e)
    return HELP


def _code_text(row: dict) -> str:
    links = access.share_links(row["code"])
    lines = [f"🎟 New invite code: {row['code']}", f"For: {row['source']}"]
    if row["max_uses"]:
        lines.append(f"Uses: {row['max_uses']}")
    if row["expires_at"]:
        lines.append(f"Ends: {row['expires_at'].astimezone(ZoneInfo(get_settings().ops_timezone)):%d %b %Y}")
    if links.get("whatsapp"):
        lines.append(f"WhatsApp link: {links['whatsapp']}")
    if links.get("telegram"):
        lines.append(f"Telegram link: {links['telegram']}")
    if not links:
        lines.append("Sellers type the code in their first message.")
    return "\n".join(lines)
