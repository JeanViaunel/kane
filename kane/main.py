"""HTTP service: the WhatsApp webhook, health checks, the data page, and a once-a-minute scheduler."""
from __future__ import annotations

import asyncio
import hmac
import logging
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse

from . import admin, clock, conversation, export, loanpage, ops, outbound, rates, report, sms, stt, summary, telegram, testpage, tools_flow, whatsapp
from .config import get_settings, startup_problems
from .db import advisory_key, close_pool, fetchone, open_pool, transaction

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)   # its request log would print the Telegram token
log = logging.getLogger("kane")

SCHEDULER_LOCK = advisory_key("kane:scheduler")


async def _drop_expired_prompts() -> None:
    async with transaction() as conn:
        await conn.execute("delete from pending_prompts where expires_at < now()")


def _jobs() -> tuple:
    """The periodic jobs, in order. Looked up at each tick so tests can replace one."""
    return (("summaries", summary.run_due), ("retried", conversation.retry_pending_parses),
            ("resent", outbound.resend_failed_queued), ("sol_reminders", tools_flow.sol_reminders),
            ("ops", ops.tick), ("expired_prompts", _drop_expired_prompts))


async def scheduler_tick() -> dict:
    """One pass of every periodic job. Only one instance runs it at a time (advisory lock).
    Each job runs on its own: one that fails is logged and recorded, and the others still run."""
    pool = await open_pool()
    async with pool.connection() as conn:
        got = (await (await conn.execute("select pg_try_advisory_lock(%s) as ok", (SCHEDULER_LOCK,))).fetchone())["ok"]
        await conn.commit()      # the lock belongs to the session: don't sit in an open transaction while the jobs run
        if not got:
            return {"skipped": True}
        out: dict = {}
        try:
            for name, job in _jobs():
                try:
                    out[name] = await job()
                except Exception as e:
                    log.exception("scheduler job %s failed", name)
                    out[name] = "error"
                    out["error"] = True
                    try:
                        async with transaction() as c2:
                            await c2.execute("insert into job_failures (job, error, created_at) values (%s, %s, %s)",
                                             (f"scheduler_{name}", f"{type(e).__name__}: see logs", clock.now()))
                    except Exception:
                        log.exception("could not record the failure of %s", name)
            return out
        finally:
            await conn.execute("select pg_advisory_unlock(%s)", (SCHEDULER_LOCK,))
            await conn.commit()


async def _scheduler_loop() -> None:
    while True:
        await asyncio.sleep(60)
        try:
            await scheduler_tick()
        except Exception:
            log.exception("scheduler loop error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    problems = startup_problems()
    if problems:
        for p in problems:
            log.critical("refusing to start: %s", p)
        raise RuntimeError("Kanè is not configured safely: " + "; ".join(problems))
    if not get_settings().wa_app_secret:
        log.warning("WHATSAPP_APP_SECRET is empty: the WhatsApp webhook refuses every call until it is set")
    await open_pool()
    loops = [_scheduler_loop, rates.loop] if get_settings().scheduler_enabled else []
    loops += [channel.poll_loop for channel in (telegram, sms) if channel.enabled()]
    tasks = [asyncio.create_task(loop()) for loop in loops]
    yield
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await close_pool()


app = FastAPI(title="Kanè", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(testpage.router)
app.include_router(admin.router)


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/readyz")
async def readyz():
    async with transaction() as conn:
        row = await fetchone(conn, "select count(*) as n from schema_migrations")
    return {"ok": True, "migrations": row["n"]}


@app.get("/webhooks/whatsapp")
async def verify(request: Request):
    q = request.query_params
    token = get_settings().wa_verify_token
    if token and q.get("hub.mode") == "subscribe" and hmac.compare_digest(q.get("hub.verify_token", "").encode(), token.encode()):
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403)


async def _process(received: list[conversation.Received]) -> None:
    for rec in received:
        try:
            await conversation.process(rec)
        except Exception:
            log.exception("failed to handle message %s", rec.inb.provider_message_id)


@app.post("/webhooks/whatsapp")
async def receive(request: Request, background: BackgroundTasks):
    s = get_settings()
    body = await request.body()
    sig = request.headers.get("X-Hub-Signature-256")
    # Every call must carry Meta's signature, in every send mode. With no app secret nothing can be checked,
    # so nothing is accepted: an unsigned webhook would let anyone write into a seller's notebook.
    if not whatsapp.verify_signature(body, sig, s.wa_app_secret):
        raise HTTPException(401, "bad signature")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "bad json")
    msgs, statuses = whatsapp.parse_payload(payload)
    for st in statuses:
        await outbound.update_status(st.provider_message_id, st.status)
    # Store every message before answering. If the database can't take it, Meta gets an error and delivers
    # the call again later; messages already stored are recognised by their id.
    received = []
    for m in msgs:
        try:
            received.append(await conversation.receive(m))
        except Exception:
            log.exception("could not store message %s", m.provider_message_id)
            raise HTTPException(503, "try again")
    if received:
        background.add_task(_process, received)   # answer Meta at once; the work happens after the 200
    return {"ok": True}


def _link_gone() -> HTMLResponse:
    return HTMLResponse(export.NOT_FOUND_HTML, status_code=404, headers={"Cache-Control": "no-store"})


@app.get("/r/{token}", response_class=HTMLResponse)
async def data_page(token: str):
    async with transaction() as conn:
        seller = await export.seller_for_token(conn, token)
        if not seller:
            return _link_gone()
        page = await export.page_html(conn, seller, token)
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/r/{token}/rapo", response_class=HTMLResponse)
async def report_page(token: str, p: str | None = None, d: str | None = None):
    async with transaction() as conn:
        seller = await export.seller_for_token(conn, token)
        if not seller:
            return _link_gone()
        page = await report.render(conn, seller, token, p, d)
        await conn.execute("insert into report_views (seller_id, period, created_at) values (%s, %s, %s)",
                           (seller["id"], (p or "day")[:10], clock.now()))
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/p/{token}", response_class=HTMLResponse)
async def loan_page(token: str):
    async with transaction() as conn:
        page = await loanpage.render(conn, token)
    if page is None:
        return HTMLResponse(loanpage.gone_html(), status_code=404, headers={"Cache-Control": "no-store"})
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                       "X-Robots-Tag": "noindex"})


@app.get("/r/{token}/csv")
async def data_csv(token: str):
    async with transaction() as conn:
        seller = await export.seller_for_token(conn, token)
        if not seller:
            return _link_gone()
        text = await export.csv_text(conn, seller)
    return Response(text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="kane-done.csv"', "Cache-Control": "no-store"})


# Which company reads the messages depends on PARSER_MODE: (Kreyòl, English).
READERS = {
    "deepseek": ("DeepSeek (yon konpayi nan peyi Chin)", "DeepSeek, a company in China"),
    "claude": ("Anthropic (Claude)", "Anthropic's Claude"),
}

PRIVACY = """<!doctype html><html lang="ht"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kanè: konfidansyalite / privacy</title><style>body{font-family:system-ui,sans-serif;max-width:640px;margin:2rem auto;padding:0 1rem;line-height:1.5}</style></head><body>
<h1>Kanè</h1>
<h2>Konfidansyalite</h2>
<p>Kanè se yon kaye lavant sou WhatsApp pou ti machann. Nou kenbe mesaj ou voye ba nou, vant ak lis kredi ou, pou nou ka montre w total ou yo. Nou pa janm vann done w, e nou pa janm ekri kliyan w yo.</p>
<p>Ou ka mande yon kopi tout done w nenpòt lè (ekri VOYE DONE M) oswa efase tout (ekri EFASE TOUT). Si w pa vle resevwa mesaj nou ankò, ekri STOP.</p>
<p>{backups_ht}</p>
<p>Pou analize mesaj yo, nou itilize sèvis {reader_ht} ak, pou nòt vokal, {voice}. {names_ht} Done yo estoke sou yon sèvè Kanè jere.</p>
<h2>Privacy</h2>
<p>Kanè is a WhatsApp sales notebook for small traders. We keep the messages you send, your sales and your credit list so we can show you your totals. We never sell your data and never contact your customers.</p>
<p>You can get a copy of all your data at any time (write VOYE DONE M) or delete everything (write EFASE TOUT). To stop our messages, write STOP.</p>
<p>{backups_en}</p>
<p>Messages are read by {reader_en} and, for voice notes, {voice}. {names_en} Data is stored on a server that Kanè manages.</p>
</body></html>"""


# What happens to backups after EFASE TOUT: (Kreyòl, English), with and without backups.
BACKUPS = (("Lè w efase tout, done w yo disparèt nan Kanè menm lè a. Kopi sekirite yo, ki chifre, kenbe yo jiska {days} jou "
            "ankò; apre sa yo disparèt ladan yo tou.",
            "When you delete everything, your data is removed from Kanè at once. The encrypted backup copies keep it "
            "for up to {days} more days; after that it is gone from them too."),
           ("Lè w efase tout, done w yo disparèt nan Kanè menm lè a.",
            "When you delete everything, your data is removed from Kanè at once."))


# What that company sees of names: (Kreyòl, English), with MASK_NAMES on and off. A voice note is sent as recorded.
NAMES = (("Anvan yon mesaj ekri ale, nou ranplase non ki deja nan kaye w (kliyan, founisè, non pa w) ak nimewo telefòn "
          "pa yon mo san sans. Yon non ou ekri pou premye fwa ale jan ou ekri l. Yon nòt vokal ale jan ou anrejistre l.",
          "Before a written message is sent, the names already in your notebook (customers, suppliers, your own) and "
          "phone numbers are replaced by placeholder words. A name you write for the first time is sent as written. "
          "A voice note is sent as recorded."),
         ("Mesaj yo ale jan ou ekri yo, ak non ki ladan yo.",
          "Messages are sent as you write them, including the names in them."))


@app.get("/privacy", response_class=HTMLResponse)
async def privacy():
    s = get_settings()
    ht, en = READERS.get(s.parser_mode, READERS["claude"])
    b_ht, b_en = BACKUPS[0 if s.backup_retention_days > 0 else 1]
    return HTMLResponse(PRIVACY.replace("{reader_ht}", ht).replace("{reader_en}", en)
                        .replace("{voice}", stt.service())
                        .replace("{names_ht}", NAMES[0 if s.mask_names else 1][0])
                        .replace("{names_en}", NAMES[0 if s.mask_names else 1][1])
                        .replace("{backups_ht}", b_ht.format(days=s.backup_retention_days))
                        .replace("{backups_en}", b_en.format(days=s.backup_retention_days)))
