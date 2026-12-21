"""The admin page at /admin: usage numbers, health, sellers, invite codes and the switches.

Sign-in: send /admin to the Kanè bot from the ops Telegram chat (OPS_TELEGRAM_CHAT_ID), or run
`docker compose --env-file /opt/kane/.env exec app python -m kane.admin_link` on the server. Either gives a link
that works once, for 10 minutes. It sets a
signed cookie for ADMIN_SESSION_HOURS. Put Cloudflare Access in front of /admin as a second lock (setup guide).
The page shows names, masked numbers and counts, never message text. Every change is written to audit_log.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import logging
import time as _time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import access, clock, metrics, ops
from .config import get_settings
from .db import fetchall, fetchval, transaction
from .normalize import money

log = logging.getLogger("kane.admin")
router = APIRouter(prefix="/admin")
COOKIE = "kane_admin"
TABS = (("overview", "Overview"), ("sellers", "Sellers"), ("signup", "Sign-up"), ("controls", "Controls"))
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'self'"}


# ---------------------------------------------------------------------------
# Session

def _sign(text: str) -> str:
    key = hashlib.sha256(("admin:" + get_settings().app_secret).encode()).digest()
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def _new_session() -> str:
    exp = int(_time.time()) + get_settings().admin_session_hours * 3600
    return f"{exp}.{_sign(f'session|{exp}')}"


def _valid(cookie: str | None) -> bool:
    if not cookie or "." not in cookie:
        return False
    exp, sig = cookie.split(".", 1)
    return exp.isdigit() and int(exp) > _time.time() and hmac.compare_digest(sig, _sign(f"session|{exp}"))


def _csrf(cookie: str) -> str:
    return _sign(f"csrf|{cookie}")[:32]


def _signed_in(request: Request) -> str | None:
    c = request.cookies.get(COOKIE)
    return c if _valid(c) else None


async def _form(request: Request) -> dict | None:
    """The posted form, if the admin is signed in and the CSRF token matches. Plain url-encoded forms only."""
    c = _signed_in(request)
    if c is None:
        return None
    body = await request.body()
    if len(body) > 4096:
        return None
    form = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True).items()}
    if not hmac.compare_digest(form.get("csrf", ""), _csrf(c)):
        return None
    return form


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>""",
                        status_code=status, headers=NO_STORE)


def _signed_out() -> HTMLResponse:
    return _page("Kanè admin", """<h1>Kanè admin</h1><div class="card"><p>You're not signed in.</p>
<p>Send <b>/admin</b> to the Kanè bot from your ops Telegram chat. It answers with a sign-in link that works once,
for 10 minutes.</p></div>""", 401)


def _back(tab: str, msg: str) -> RedirectResponse:
    return RedirectResponse(f"/admin?tab={tab}&msg={quote(msg)}", status_code=303, headers=NO_STORE)


# ---------------------------------------------------------------------------
# Routes

@router.get("/login/{token}", response_class=HTMLResponse)
async def login_page(token: str):
    # A button, not an automatic sign-in: link previews and scanners open links too.
    t = html.escape(token)
    return _page("Kanè admin: sign in", f"""<h1>Kanè admin</h1><div class="card">
<form method="post" action="/admin/login/{t}"><p>Sign in to the admin page on this device?</p>
<button>Sign in</button></form></div>""")


@router.post("/login/{token}")
async def login(token: str):
    async with transaction() as conn:
        ok = await ops.use_login(conn, token)
        if ok:
            await access.audit(conn, "admin", "admin_sign_in", None, {})
    if not ok:
        return _page("Kanè admin", """<h1>Kanè admin</h1><div class="card"><p>This sign-in link has been used or is
more than 10 minutes old. Send <b>/admin</b> to the bot for a new one.</p></div>""", 403)
    r = RedirectResponse("/admin", status_code=303, headers=NO_STORE)
    r.set_cookie(COOKIE, _new_session(), max_age=get_settings().admin_session_hours * 3600, httponly=True,
                 samesite="strict", secure=get_settings().public_base_url.startswith("https://"), path="/admin")
    return r


@router.post("/logout")
async def logout(request: Request):
    r = RedirectResponse("/admin", status_code=303, headers=NO_STORE)
    if await _form(request) is not None:
        r.delete_cookie(COOKIE, path="/admin")
    return r


@router.get("", response_class=HTMLResponse)
async def home(request: Request, tab: str = "overview", msg: str = ""):
    cookie = _signed_in(request)
    if cookie is None:
        return _signed_out()
    tab = tab if tab in dict(TABS) else "overview"
    async with transaction() as conn:
        body = await {"overview": _overview, "sellers": _sellers, "signup": _signup, "controls": _controls}[tab](conn, _csrf(cookie))
    nav = "".join(f'<a href="/admin?tab={k}"{" class=on" if k == tab else ""}>{v}</a>' for k, v in TABS)
    note = f'<p class="msg">{html.escape(msg)}</p>' if msg else ""
    out = f"""<header><h1>Kanè admin</h1><form method="post" action="/admin/logout">
<input type="hidden" name="csrf" value="{_csrf(cookie)}"><button class="link">Sign out</button></form></header>
<nav>{nav}</nav>{note}{body}"""
    return _page("Kanè admin", out)


@router.post("/settings")
async def settings(request: Request):
    form = await _form(request)
    if form is None:
        return _signed_out()
    key, mode, cap, on = (form.get(k, "") for k in ("key", "mode", "cap", "on"))
    actor = "admin"
    async with transaction() as conn:
        if key == "signup":
            if mode not in access.MODES:
                return _back("signup", "Pick a sign-up mode.")
            await access.set_setting(conn, "signup_mode", {"mode": mode}, actor)
            if cap.strip().isdigit():
                await access.set_setting(conn, "signup_daily_cap", {"n": int(cap)}, actor)
            return _back("signup", f"Sign-up mode is now {mode}.")
        if key in ("rules_only", "hold_outbound"):
            value = {"on": on == "1"}
            if key == "rules_only":
                value["by"] = "admin"
            await access.set_setting(conn, key, value, actor)
            return _back("controls", "Saved.")
    return _back("overview", "Nothing changed.")


@router.post("/codes")
async def make_code(request: Request):
    form = await _form(request)
    if form is None:
        return _signed_out()
    source, uses, days, code = (form.get(k, "") for k in ("source", "uses", "days", "code"))
    try:
        async with transaction() as conn:
            row = await access.create_code(conn, source, "admin", int(uses) if uses.strip().isdigit() else None,
                                           int(days) if days.strip().isdigit() else None, code.strip() or None)
    except ValueError as e:
        return _back("signup", str(e))
    return _back("signup", f"New code: {row['code']}")


@router.post("/codes/{code}/end")
async def stop_code(request: Request, code: str):
    if await _form(request) is None:
        return _signed_out()
    async with transaction() as conn:
        ok = await access.end_code(conn, code, "admin")
    return _back("signup", f"Code {code} stopped." if ok else "That code was already stopped.")


@router.post("/sellers/{seller_id}/access")
async def seller_access(request: Request, seller_id: str):
    form = await _form(request)
    if form is None:
        return _signed_out()
    state = form.get("state", "")
    try:
        async with transaction() as conn:
            row = await access.set_access(conn, seller_id, state, "admin")
    except Exception:
        log.exception("admin: access change failed")
        return _back("sellers", "That didn't work.")
    if not row:
        return _back("sellers", "No such seller.")
    words = {"ok": "can use Kanè again", "paused": "is paused", "blocked": "is blocked"}
    return _back("sellers", f"{row['display_name'] or 'The seller'} {words[state]}.")


# ---------------------------------------------------------------------------
# Tabs

def _e(v) -> str:
    return html.escape(str(v))


def _tile(label: str, value, note: str = "") -> str:
    return f'<div class="tile"><span>{_e(label)}</span><b>{_e(value)}</b>{f"<small>{_e(note)}</small>" if note else ""}</div>'


def _ago(t: datetime | None) -> str:
    if t is None:
        return "never"
    secs = (clock.now() - t).total_seconds()
    if secs < 90:
        return "just now"
    if secs < 5400:
        return f"{int(secs // 60)} min ago"
    if secs < 172800:
        return f"{int(secs // 3600)} h ago"
    return f"{int(secs // 86400)} days ago"


async def _overview(conn, csrf: str) -> str:
    now = clock.now()
    day = access.local_day()
    today = await metrics.day_metrics(conn, day)
    alerts = await fetchval(conn, "select value from ops_state where key='alerts'") or {}
    tick = await fetchval(conn, "select updated_at from ops_state where key='tick_at'")
    lines = []
    if alerts:
        lines += [f'<li class="bad">{_e(ops.RESOLVED.get(k, k).replace("again", "").strip())}: open since '
                  f'{_ago(datetime.fromisoformat(v))}</li>' for k, v in alerts.items()]
    h = today["health"]
    for key, label in (("job_failures", "failed jobs"), ("parse_errors", "model errors"), ("send_failed", "replies not sent"),
                       ("voice_failed", "voice notes not understood"), ("held", "replies held"), ("rate_limited", "messages over the rate limit")):
        if h.get(key):
            lines.append(f'<li class="warn">{h[key]} {label} today</li>')
    if not lines:
        lines.append('<li class="good">All good today</li>')
    sched = f"Scheduler last ran {_ago(tick)}." if tick else "The scheduler hasn't run yet."
    r7, r30 = today["retention_7d"], today["retention_30d"]
    tiles = "".join([
        _tile("Active today", today["active"]), _tile("Active, last 7 days", today["active_7d"]),
        _tile("Active, last 30 days", today["active_30d"]), _tile("Signed up", today["sellers"],
                                                                   f"{today['new_sellers']} new today"),
        _tile("Messages in today", today["msgs_in"], f"{today['msgs_per_active']} per active seller"),
        _tile("Sales logged today", today["sales"], f"{money(today['sales_amount_htg'])} gourdes"),
        _tile("Kept after 7 days", f"{r7['kept']} of {r7['of']}"), _tile("Kept after 30 days", f"{r30['kept']} of {r30['of']}"),
        _tile("Cost today", f"${today['cost_usd']:.2f}", f"${today['cost_per_active_usd']:.3f} per active seller"),
        _tile("Reply time", f"{today['reply_seconds_p50']} s", f"9 in 10 under {today['reply_seconds_p90']} s"),
    ])
    series = await metrics.series(conn, 30)
    charts = "".join(_chart(series, key, title) for key, title in (
        ("active", "Active sellers per day"), ("msgs_in", "Messages from sellers per day"),
        ("sales", "Sales logged per day"), ("new_sellers", "New sellers per day")))
    haiti = now.astimezone(access.metrics_tz())
    return f"""<div class="card"><h2>Health</h2><ul class="health">{''.join(lines)}</ul><p class="muted">{sched}</p></div>
<p class="muted">Today means Haiti time: {haiti:%A %d %B}, {haiti:%H:%M} there.</p>
<div class="tiles">{tiles}</div>{charts}"""


def _chart(series: list[dict], key: str, title: str) -> str:
    vals = [(d["day"], d.get(key)) for d in series]
    top = max([v for _, v in vals if v] or [0])
    total = sum(v for _, v in vals if v)
    w, h, pad = 340, 120, 18
    bw = w / len(vals)
    bars = []
    for i, (day, v) in enumerate(vals):
        if v is None:
            continue
        bh = 0 if not top else max(1.5, (h - pad) * v / top) if v else 0
        x = i * bw + 1
        label = datetime.fromisoformat(day).strftime("%a %d %b")
        bars.append(f'<g><title>{label}: {v}</title><rect x="{x:.1f}" y="0" width="{bw - 2:.1f}" height="{h}" fill="transparent"/>'
                    f'<rect class="bar" x="{x:.1f}" y="{h - bh:.1f}" width="{bw - 2:.1f}" height="{bh:.1f}" rx="2"/></g>')
    first = datetime.fromisoformat(vals[0][0]).strftime("%d %b")
    last = datetime.fromisoformat(vals[-1][0]).strftime("%d %b")
    return f"""<div class="card chart"><h2>{_e(title)}</h2><p class="muted">Last 30 days: {total} in all, highest {top} in a day.</p>
<svg viewBox="0 0 {w} {h + 16}" role="img" aria-label="{_e(title)}">{''.join(bars)}
<line x1="0" y1="{h}" x2="{w}" y2="{h}" class="axis"/><text x="0" y="{h + 13}">{first}</text>
<text x="{w}" y="{h + 13}" text-anchor="end">{last} (today)</text></svg></div>"""


def _mask(addr: str) -> str:
    if addr.startswith("tg:"):
        return "Telegram " + addr[3:][-4:].rjust(4, "*")
    if addr.startswith("test:"):
        return "test page"
    return addr[:4] + "*" * max(len(addr) - 8, 0) + addr[-4:] if len(addr) > 8 else "****"


async def _sellers(conn, csrf: str) -> str:
    week = clock.now() - timedelta(days=7)
    rows = await fetchall(conn, """
        select s.id, s.display_name, s.phone_e164, s.status, s.access, s.source, s.messaging_opt_in,
               s.created_at, s.activated_at,
               (select max(m.created_at) from messages m where m.seller_id = s.id and m.direction = 'inbound') as last_in,
               (select count(*) from sale_events e where e.seller_id = s.id and e.status = 'active' and e.created_at >= %s) as sales_7d,
               (select string_agg(distinct c.channel, ', ') from seller_channels c where c.seller_id = s.id) as channels
        from sellers s order by last_in desc nulls last, s.created_at desc limit 500""", (week,))
    if not rows:
        return '<div class="card"><p>No sellers yet.</p></div>'
    tz = access.metrics_tz()
    trs = []
    for r in rows:
        state = ("signing up" if r["status"] == "pending" else "opted out" if not r["messaging_opt_in"] else "active")
        if r["access"] != "ok":
            state = r["access"]
        buttons = "".join(
            f'<form method="post" action="/admin/sellers/{r["id"]}/access"><input type="hidden" name="csrf" value="{csrf}">'
            f'<input type="hidden" name="state" value="{s}"><button class="small{" danger" if s == "blocked" else ""}">{label}</button></form>'
            for s, label in (("ok", "Restore"), ("paused", "Pause"), ("blocked", "Block")) if s != r["access"])
        joined = (r["activated_at"] or r["created_at"]).astimezone(tz)
        trs.append(f"""<tr><td><b>{_e(r['display_name'] or '(no name yet)')}</b><br><small>{_e(_mask(r['phone_e164']))}
· {_e(r['channels'] or '')}</small></td><td>{joined:%d %b %Y}<br><small>{_e(r['source'] or '')}</small></td>
<td>{_ago(r['last_in'])}</td><td class="num">{r['sales_7d']}</td><td>{_e(state)}</td><td class="actions">{buttons}</td></tr>""")
    return f"""<div class="card"><h2>Sellers ({len(rows)})</h2><p class="muted">Pause keeps a seller's messages but stops
Kanè from answering, except STOP, data and delete requests. Block ignores the seller's messages completely.</p>
<div class="scroll"><table><thead><tr><th>Seller</th><th>Joined, from</th><th>Last message</th><th>Sales, 7 days</th>
<th>State</th><th></th></tr></thead><tbody>{''.join(trs)}</tbody></table></div></div>"""


async def _signup(conn, csrf: str) -> str:
    mode = await access.signup_mode(conn)
    cap = await access.daily_cap(conn)
    names = {"allowlist": "Only the numbers in ALLOWED_NUMBERS and ALLOWED_TELEGRAM_IDS (and anyone with a code)",
             "invite": "People with a valid invite code, plus the listed numbers",
             "open": "Anyone, up to the daily cap of new sellers"}
    radios = "".join(f'<label><input type="radio" name="mode" value="{m}"{" checked" if m == mode else ""}> <b>{m}</b>: {names[m]}</label>'
                     for m in access.MODES)
    codes = await access.list_codes(conn)
    rows = []
    for r in codes:
        st = access.code_state(r)
        links = access.share_links(r["code"])
        link_html = " ".join(f'<a href="{_e(u)}" rel="noreferrer">{k}</a>' for k, u in links.items()) or "type the code"
        end = "" if st != "active" else (f'<form method="post" action="/admin/codes/{_e(r["code"])}/end">'
                                        f'<input type="hidden" name="csrf" value="{csrf}"><button class="small">Stop</button></form>')
        limit = f"{r['uses']} of {r['max_uses']}" if r["max_uses"] else f"{r['uses']}"
        ends = r["expires_at"].astimezone(access.metrics_tz()).strftime("%d %b %Y") if r["expires_at"] else "no end date"
        rows.append(f"""<tr><td><code>{_e(r['code'])}</code><br><small>{link_html}</small></td><td>{_e(r['source'])}</td>
<td class="num">{limit}</td><td class="num">{r['signed_up']}</td><td>{_e(st)}<br><small>{ends}</small></td><td>{end}</td></tr>""")
    table = (f"""<div class="scroll"><table><thead><tr><th>Code</th><th>Handed out at</th><th>Used</th><th>Signed up</th>
<th>State</th><th></th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>""" if rows else "<p>No codes yet.</p>")
    return f"""<div class="card"><h2>Who can sign up</h2><form method="post" action="/admin/settings" class="stack">
<input type="hidden" name="csrf" value="{csrf}"><input type="hidden" name="key" value="signup">{radios}
<label>Daily cap of new sellers in open mode <input name="cap" inputmode="numeric" value="{cap}" size="4"></label>
<button>Save</button></form></div>
<div class="card"><h2>New invite code</h2><form method="post" action="/admin/codes" class="stack">
<input type="hidden" name="csrf" value="{csrf}">
<label>Where you'll hand it out <input name="source" required maxlength="60" placeholder="Mache Kafou flyer"></label>
<label>Code, if you want to choose it <input name="code" maxlength="24" placeholder="made from the place if empty"></label>
<label>How many people can use it <input name="uses" inputmode="numeric" size="4" placeholder="no limit"></label>
<label>Days it stays valid <input name="days" inputmode="numeric" size="4" placeholder="no end"></label>
<button>Make the code</button></form>
<p class="muted">Sellers type the code in their first message, or open its link: the WhatsApp link fills in
"Bonjou Kanè CODE", the Telegram link starts the bot with it. Any QR code maker can turn a link into a QR code for a flyer.</p></div>
<div class="card"><h2>Invite codes</h2>{table}</div>"""


async def _controls(conn, csrf: str) -> str:
    rules = await access.get_setting(conn, "rules_only") or {}
    hold = await access.outbound_held(conn)

    def switch(key: str, on: bool, title: str, text: str) -> str:
        return f"""<div class="card"><h2>{title}: {'on' if on else 'off'}</h2><p>{text}</p>
<form method="post" action="/admin/settings"><input type="hidden" name="csrf" value="{csrf}">
<input type="hidden" name="key" value="{key}"><input type="hidden" name="on" value="{'0' if on else '1'}">
<button class="{'' if on else 'danger'}">{'Switch off' if on else 'Switch on'}</button></form></div>"""

    note = " It was switched on by the spend cap and goes off at midnight in Haiti." if rules.get("by") == "auto" and rules.get("on") else ""
    audit = await fetchall(conn, """select actor, action, target, created_at from audit_log
                                    where actor not like 'seller:%%' order by created_at desc limit 30""")
    tz = access.metrics_tz()
    log_rows = "".join(f"<tr><td>{a['created_at'].astimezone(tz):%d %b %H:%M}</td><td>{_e(a['actor'])}</td>"
                       f"<td>{_e(a['action'])}</td><td>{_e(a['target'] or '')}</td></tr>" for a in audit)
    return (switch("rules_only", bool(rules.get("on")), "Rules parser only",
                   "Kanè reads every message with its built-in rules and makes no model calls. Use it if the model is "
                   "down or spending runs high. Answers get less clever, nothing breaks." + note)
            + switch("hold_outbound", hold, "Hold all replies",
                     "Kanè keeps reading and storing messages but sends nothing to sellers. Held replies are never sent "
                     "later. Use it only if Kanè is sending something wrong.")
            + f"""<div class="card"><h2>Recent changes</h2><div class="scroll"><table><thead><tr><th>When (Haiti)</th>
<th>Who</th><th>What</th><th>On</th></tr></thead><tbody>{log_rows or '<tr><td colspan=4>Nothing yet.</td></tr>'}</tbody></table></div></div>""")


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--text:#1d2430;--muted:#5d6878;--line:#e3e7ee;--accent:#257de0;--good:#1a7f45;--warn:#9a6200;--bad:#c0362c}
@media (prefers-color-scheme:dark){:root{--bg:#11151b;--card:#1a2029;--text:#e7ebf1;--muted:#9aa5b5;--line:#2b3340;--accent:#338ced;--good:#46c07a;--warn:#e0a640;--bad:#f0675c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 system-ui,-apple-system,sans-serif}
main{max-width:980px;margin:0 auto;padding:16px}header{display:flex;justify-content:space-between;align-items:center}
h1{font-size:20px;margin:4px 0 12px}h2{font-size:16px;margin:0 0 8px}
nav{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px}nav a{padding:6px 12px;border-radius:999px;color:var(--text);text-decoration:none;border:1px solid var(--line);background:var(--card)}
nav a.on{background:var(--accent);border-color:var(--accent);color:#fff}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-bottom:12px}
.muted,small{color:var(--muted)}.msg{background:var(--card);border-left:4px solid var(--accent);padding:8px 12px;border-radius:6px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:10px;margin-bottom:12px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px;display:flex;flex-direction:column}
.tile span{color:var(--muted);font-size:13px}.tile b{font-size:24px;font-variant-numeric:tabular-nums}
.health{margin:0;padding-left:18px}.good{color:var(--good)}.warn{color:var(--warn)}.bad{color:var(--bad)}
svg{width:100%;height:auto;display:block}.bar{fill:var(--accent)}.axis{stroke:var(--line)}svg text{fill:var(--muted);font-size:10px}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:13px;color:var(--muted);font-weight:600}.num{text-align:right;font-variant-numeric:tabular-nums}.scroll{overflow-x:auto}
.actions{display:flex;gap:4px;flex-wrap:wrap}form{margin:0}.stack{display:flex;flex-direction:column;gap:10px}
.stack label{display:flex;flex-direction:column;gap:4px}.stack label:has(input[type=radio]){flex-direction:row;gap:8px;align-items:baseline}
input{font:inherit;padding:7px 9px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--text)}
button{font:inherit;padding:7px 14px;border-radius:8px;border:1px solid var(--accent);background:var(--accent);color:#fff;cursor:pointer;align-self:flex-start}
button.small{padding:3px 9px;font-size:13px;background:transparent;color:var(--accent)}
button.danger{border-color:var(--bad);background:var(--bad);color:#fff}button.small.danger{background:transparent;color:var(--bad)}
button.link{background:none;border:none;color:var(--accent);padding:0}a{color:var(--accent)}code{font-size:14px}
"""
