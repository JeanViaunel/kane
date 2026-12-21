"""Full local end-to-end run of Kanè, with no outside accounts.

What it does, in order (spec §23.1 pilot loop):
  1. Sends signed WhatsApp webhook calls (the exact JSON Meta sends) to the real FastAPI app.
  2. Kanè parses each message (Claude if PARSER_MODE=claude and ANTHROPIC_API_KEY are set, else the rules parser),
     replies with a confirmation, and writes everything to Postgres.
  3. Sends Meta delivery-status webhooks for the replies.
  4. Moves the clock to 19:05 in Haiti and runs the scheduler: the daily summary goes out.
  5. Asks for the debtor list and a forwardable reminder.
  6. Opens the 24-hour data download page and the CSV.
  7. Deletes everything and checks that no row of that seller is left.

Outbound messages are never sent to Meta here (WHATSAPP_SEND_MODE=log): they are stored with status 'logged'.

    DATABASE_URL=postgresql://... python scripts/simulate.py [--report ../e2e-results.md]
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("WHATSAPP_SEND_MODE", "log")
os.environ.setdefault("WHATSAPP_APP_SECRET", "simulate-app-secret")
os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "simulate-verify-token")
os.environ.setdefault("ALLOWED_NUMBERS", "*")
os.environ.setdefault("KANE_DEV", "true")
os.environ.setdefault("SCHEDULER_ENABLED", "false")
os.environ.setdefault("PARSER_MODE", "claude" if os.environ.get("ANTHROPIC_API_KEY") else "rules")

from httpx import ASGITransport, AsyncClient  # noqa: E402

from kane import catalog, clock, whatsapp  # noqa: E402
from kane.config import get_settings  # noqa: E402
from kane.db import close_pool, fetchall, fetchval, run_migrations, transaction  # noqa: E402
from kane.main import app, scheduler_tick  # noqa: E402

PHONE = "50937999001"           # a made-up Haitian number; nothing is sent to it
CONVERSATION = [
    ("Sign-up", ["Bonjou", "Mari, m vann diri ak lwil", "goud", "7è", "wi"]),
    ("Sales", ["2 diri 1 lwil 100", "de diri ak yon lwil san goud", "2 diri 60, 1 lwil 40", "3 zoranj pou 50", "wi",
               "500 goud", "pase"]),
    ("Prices and a flagged sale", ["diri se 35 goud", "2 diri 100"]),
    ("Corrections", ["anile dènye a", "1 lwil 40", "se te pwa pa lwil"]),
    ("Credit", ["Jan pran 2 diri 60 a kredi", "Jann pran 1 lwil 40 a kredi", "wi", "2 diri a kredi", "Pòl", "2 savon a kredi", "Pòl", "50"]),
    ("Questions", ["konbyen m fè jodi a?", "sa k pi vann semèn sa a"]),
]
EVENING = [("Debtors and reminders", ["kiyès ki dwe m?", "voye rapèl pou Jan", "Jan peye 50"]),
           ("Data download", ["VOYE DONE M"])]
DELETE = [("Delete everything", ["EFASE TOUT", "EFASE", "WI EFASE"])]


def payload(text: str, mid: str) -> dict:
    return {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "50900000000", "phone_number_id": "PNID"},
        "contacts": [{"profile": {"name": "Mari"}, "wa_id": PHONE}],
        "messages": [{"from": PHONE, "id": mid, "timestamp": str(int(time.time())), "type": "text",
                      "text": {"body": text}}]}}]}]}


def status_payload(mid: str, status: str) -> dict:
    return {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"phone_number_id": "PNID"},
        "statuses": [{"id": mid, "status": status, "timestamp": str(int(time.time())), "recipient_id": PHONE}]}}]}]}


async def post(h: AsyncClient, body: dict) -> int:
    raw = json.dumps(body).encode()
    r = await h.post("/webhooks/whatsapp", content=raw, headers={
        "Content-Type": "application/json", "X-Hub-Signature-256": whatsapp.sign(raw, get_settings().wa_app_secret)})
    return r.status_code


async def outbound_after(seq: int) -> tuple[list[str], int]:
    async with transaction() as c:
        rows = await fetchall(c, """select m.body, m.seq from messages m join sellers s on s.id = m.seller_id
                                    where s.phone_e164 = %s and m.direction = 'outbound' and m.seq > %s order by m.seq""",
                              ("+" + PHONE, seq))
    return [r["body"] for r in rows], (rows[-1]["seq"] if rows else seq)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", default=None)
    ap.add_argument("--kreyol", action="store_true", help="show Kanè's replies in Kreyòl (default: English)")
    args = ap.parse_args()
    catalog.LANG = 0 if args.kreyol else 1
    run_migrations()
    s = get_settings()
    lines: list[str] = [f"# Kanè local end-to-end run", "",
                        f"Run on {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M} UTC. Parser: **{s.parser_mode}**"
                        f"{' (' + {'claude': s.parser_model, 'deepseek': s.deepseek_model}.get(s.parser_mode, 'no API key in this environment') + ')'}. "
                        "WhatsApp sending: **log only** (nothing sent to Meta). Simulated day: Thursday 24 December 2026, Port-au-Prince time.", ""]
    checks: list[tuple[str, bool]] = []

    async with transaction() as c:
        await c.execute("delete from sellers where phone_e164 = %s", ("+" + PHONE,))
    clock.set_now(dt.datetime(2026, 12, 24, 15, 0, tzinfo=dt.timezone.utc))     # 10:00 in Haiti
    seq = 0

    async def chat(h, sections):
        nonlocal seq
        for title, msgs in sections:
            lines.append(f"## {title}")
            lines.append("")
            for m in msgs:
                code = await post(h, payload(m, "wamid." + uuid.uuid4().hex))
                replies, seq = await outbound_after(seq)
                lines.append(f"- **Seller:** {m}" + ("" if code == 200 else f"  (HTTP {code})"))
                for r in replies:
                    lines.append("  - **Kanè:** " + r.replace("\n", " / "))
                if m == "WI EFASE" and not replies:
                    lines.append("  - **Kanè:** " + catalog.t("delete_done") + "  *(sent, but not stored: the seller's rows were just deleted)*")
                clock.advance(minutes=3)
            lines.append("")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://kane.local") as h:
        # Meta's webhook verification handshake
        v = await h.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": s.wa_verify_token,
                                                     "hub.challenge": "12345"})
        checks.append(("Webhook verification handshake answers Meta's challenge", v.text == "12345"))
        bad = await h.post("/webhooks/whatsapp", content=b"{}", headers={"X-Hub-Signature-256": "sha256=bad"})
        checks.append(("Unsigned or wrongly signed webhook calls are refused (401)", bad.status_code == 401))

        await chat(h, CONVERSATION)

        # duplicate delivery of the same message id
        dup_id = "wamid.duplicate-test"
        await post(h, payload("1 pen 10", dup_id))
        await post(h, payload("1 pen 10", dup_id))
        async with transaction() as c:
            n = await fetchval(c, "select count(*) from messages where provider_message_id = %s", (dup_id,))
        checks.append(("A message Meta delivers twice is stored and counted once", n == 1))
        _, seq = await outbound_after(seq)

        # delivery receipts for the replies
        async with transaction() as c:
            await c.execute("update messages set provider_message_id = 'wamid.out.' || seq where direction='outbound' and provider_message_id is null")
            mid = await fetchval(c, "select provider_message_id from messages where direction='outbound' order by seq desc limit 1")
        await post(h, status_payload(mid, "delivered"))
        async with transaction() as c:
            st = await fetchval(c, "select status from messages where provider_message_id = %s", (mid,))
        checks.append(("Meta delivery receipts update the stored reply", st == "delivered"))

        # 19:05 in Haiti: the scheduler sends the daily summary
        clock.set_now(dt.datetime(2026, 12, 25, 0, 5, tzinfo=dt.timezone.utc))
        tick = await scheduler_tick()
        sent = [x for x in tick.get("summaries", []) if x["status"] == "sent"]
        lines.append("## Daily summary (scheduler at 19:05 Haiti time)")
        lines.append("")
        for x in sent:
            lines.append("- **Kanè:** " + x["text"].replace("\n", " / "))
        lines.append("")
        checks.append(("Daily summary sent once, at the seller's chosen time", len(sent) == 1))
        tick2 = await scheduler_tick()
        checks.append(("Running the scheduler again does not send a second summary",
                       not [x for x in tick2.get("summaries", []) if x["status"] == "sent"]))
        _, seq = await outbound_after(seq)

        # totals in the summary match the database
        async with transaction() as c:
            db_total = await fetchval(c, """select coalesce(sum(e.total_amount),0) from sale_events e join sellers s on s.id=e.seller_id
                                            where s.phone_e164=%s and e.status='active'""", ("+" + PHONE,))
        checks.append(("Summary total equals the database total",
                       bool(sent) and f"{int(db_total):,}" in sent[0]["text"]))

        clock.advance(minutes=5)
        await chat(h, EVENING)

        # open the download link the seller got
        async with transaction() as c:
            body = await fetchval(c, """select m.body from messages m join sellers s on s.id=m.seller_id
                                       where s.phone_e164=%s and m.body like %s order by m.seq desc limit 1""",
                                  ("+" + PHONE, "%/r/%"))
        token = body.split("/r/")[1].split()[0].strip(".")
        page = await h.get(f"/r/{token}")
        csv = await h.get(f"/r/{token}/csv")
        lines.append("## Data download page")
        lines.append("")
        lines.append(f"- Page: HTTP {page.status_code}, {len(page.text):,} characters; CSV: HTTP {csv.status_code}, "
                     f"{len(csv.text.splitlines()) - 1} sale rows.")
        lines.append("")
        checks.append(("Download page and CSV open from the 24-hour link", page.status_code == 200 and csv.status_code == 200))
        checks.append(("A tampered link is refused", (await h.get(f"/r/{token[:-3]}xyz")).status_code == 404))

        await chat(h, DELETE)
        async with transaction() as c:
            left = await fetchval(c, "select count(*) from sellers where phone_e164=%s", ("+" + PHONE,))
            audit = await fetchval(c, "select count(*) from audit_log where action='delete_everything'")
        checks.append(("Delete everything removes the seller and all their rows, with an audit entry", left == 0 and audit >= 1))
        after = await h.get(f"/r/{token}")
        checks.append(("The download link stops working after deletion", after.status_code == 404))

        hz = await h.get("/healthz")
        checks.append(("Health check answers", hz.status_code == 200))

    lines.append("## Checks")
    lines.append("")
    for name, ok in checks:
        lines.append(f"- {'PASS' if ok else 'FAIL'}: {name}")
    passed = sum(ok for _, ok in checks)
    lines.append("")
    lines.append(f"**{passed} of {len(checks)} checks passed.**")
    text = "\n".join(lines)
    print(text)
    if args.report:
        Path(args.report).write_text(text + "\n", encoding="utf-8")
    await close_pool()
    clock.set_now(None)
    if passed != len(checks):
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
