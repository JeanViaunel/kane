"""SEND MY DATA and DELETE EVERYTHING (§4.7, §16).

Export: a signed link that works for EXPORT_LINK_HOURS and shows every sale, return, price and debt,
with a CSV download. (Documented change: a link page instead of a WhatsApp document, so it works on
any phone and needs no media upload.) A new link replaces the seller's earlier ones (sellers.link_version).

Delete: after two confirmations, every row of the seller is removed at once (stronger than the 7-day
window in §16.3). What stays in the audit log is a keyed tag of the phone number (deletion_tag): it lets
staff show that the delete happened, and lets a restored backup delete the same notebook again
(replay_deletions), but it can't be turned back into the number without the server's secret.
Backups still hold the rows until they age out: the privacy page and the delete question say for how long.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import html
import io
import json
import uuid
from datetime import datetime
from typing import Iterable

import psycopg

from . import clock
from .config import get_settings
from .db import _conninfo, fetchall, fetchone, fetchval
from .ledger import debtors, fmt_amount, tz_of


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(seller_id, hours: int | None = None, version: int = 0) -> str:
    s = get_settings()
    exp = int(clock.now().timestamp()) + 3600 * (hours or s.export_link_hours)
    body = f"{seller_id}.{exp}.{version}".encode()
    sig = hmac.new(s.app_secret.encode(), body, hashlib.sha256).digest()[:16]
    return _b64(body) + "." + _b64(sig)


def token_claims(token: str) -> tuple[uuid.UUID, int] | None:
    """(seller id, link version) of a link that is signed by us and not expired. Links made before link
    versions existed have none and count as version 0."""
    s = get_settings()
    try:
        b, sig = token.split(".", 1)
        body = _unb64(b)
        good = hmac.new(s.app_secret.encode(), body, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(good, _unb64(sig)):
            return None
        sid, exp, *rest = body.decode().split(".")
        if int(exp) < int(clock.now().timestamp()):
            return None
        return uuid.UUID(sid), int(rest[0]) if rest else 0
    except Exception:
        return None


def read_token(token: str) -> uuid.UUID | None:
    claims = token_claims(token)
    return claims[0] if claims else None


async def seller_for_token(conn, token: str) -> dict | None:
    """The seller a link opens, or None: bad signature, expired, notebook deleted, or replaced by a newer link."""
    claims = token_claims(token)
    if claims is None:
        return None
    seller = await fetchone(conn, "select * from sellers where id = %s", (claims[0],))
    if seller is None or seller["link_version"] != claims[1]:
        return None
    return seller


async def new_token(conn, seller_id) -> str:
    """A fresh link token for this seller. Every link made before it stops working."""
    version = await fetchval(conn, "update sellers set link_version = link_version + 1 where id = %s returning link_version",
                             (seller_id,))
    return make_token(seller_id, version=version or 0)


async def new_export_url(conn, seller_id) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/r/{await new_token(conn, seller_id)}"


async def sales_rows(conn, seller: dict) -> list[dict]:
    rows = await fetchall(conn, """
        select e.id, e.occurred_at, e.kind, e.status, e.total_amount, e.on_credit, e.flag, c.name_raw as customer,
               coalesce(string_agg(trim(to_char(i.quantity, 'FM999990.###')) || ' ' || coalesce(i.unit || ' ', '') || i.product_norm,
                                   ', ' order by i.id), '') as items
        from sale_events e left join sale_items i on i.sale_event_id = e.id
        left join customers c on c.id = e.customer_id
        where e.seller_id = %s group by e.id, c.name_raw order by e.occurred_at""", (seller["id"],))
    tz = tz_of(seller)
    for r in rows:
        r["local_time"] = r["occurred_at"].astimezone(tz).strftime("%Y-%m-%d %H:%M")
    return rows


FLAG_LABELS = {"price_conflict": "pri diferan", "low_confidence": "pa fin sèten"}
KIND_LABELS = {"sale": "vant", "return": "retou"}
STATUS_LABELS = {"active": "anrejistre", "voided": "anile"}


async def csv_text(conn, seller: dict) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["dat_le", "kalite", "atik", "total_goud", "kredi", "kliyan", "eta", "siyal"])
    for r in await sales_rows(conn, seller):
        w.writerow([r["local_time"], KIND_LABELS.get(r["kind"], r["kind"]), r["items"],
                    "" if r["total_amount"] is None else f"{float(r['total_amount']):.2f}",
                    "wi" if r["on_credit"] else "", r["customer"] or "", STATUS_LABELS.get(r["status"], r["status"]),
                    FLAG_LABELS.get(r["flag"], r["flag"] or "")])
    return out.getvalue()


async def page_html(conn, seller: dict, token: str) -> str:
    e = html.escape
    sales = await sales_rows(conn, seller)
    debts = await debtors(conn, seller["id"])
    prices = await fetchall(conn, """select product_norm, price, valid_from from price_points
                                     where seller_id=%s and valid_to is null order by product_norm""", (seller["id"],))
    rows = "".join(
        f"<tr class='{e(r['status'])}'><td>{e(r['local_time'])}</td><td>{'Retou' if r['kind']=='return' else 'Vant'}</td>"
        f"<td>{e(r['items'])}</td><td class='n'>{'' if r['total_amount'] is None else e(fmt_amount(float(r['total_amount']), seller))}</td>"
        f"<td>{e(r['customer'] or '') + (' (kredi)' if r['on_credit'] else '')}</td>"
        f"<td>{'anile' if r['status']=='voided' else ''}{' / ' + e(FLAG_LABELS.get(r['flag'], r['flag'])) if r['flag'] else ''}</td></tr>"
        for r in sales)
    drows = "".join(f"<tr><td>{e(d['name_raw'])}</td><td class='n'>{e(fmt_amount(d['balance'], seller))}</td></tr>" for d in debts)
    prows = "".join(f"<tr><td>{e(p['product_norm'])}</td><td class='n'>{e(fmt_amount(float(p['price']), seller))}</td></tr>" for p in prices)
    name = e(seller.get("display_name") or "")
    return f"""<!doctype html><html lang="ht"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>Kanè - {name}</title>
<style>body{{font-family:system-ui,sans-serif;margin:16px;color:#222}}table{{border-collapse:collapse;width:100%;margin-bottom:24px}}
td,th{{border-bottom:1px solid #ddd;padding:6px;text-align:left;font-size:14px}}.n{{text-align:right}}
.voided td{{color:#999;text-decoration:line-through}}a.btn{{display:inline-block;padding:10px 14px;background:#0a7;color:#fff;border-radius:6px;text-decoration:none}}</style>
</head><body>
<h1>Kaye Kanè: {name}</h1>
<p>Tout vant ou yo, lis kredi a ak pri ou bay yo. ({len(sales)} liy)</p>
<p><a class="btn" href="/r/{e(token)}/rapo">Rapò lavant</a> <a class="btn" href="/r/{e(token)}/csv">Telechaje CSV</a></p>
<h2>Vant</h2><table><tr><th>Dat</th><th>Kalite</th><th>Atik</th><th class="n">Total</th><th>Kliyan</th><th></th></tr>{rows}</table>
<h2>Kredi</h2><table><tr><th>Kliyan</th><th class="n">Dwe</th></tr>{drows or '<tr><td colspan=2>Pèsonn pa dwe w.</td></tr>'}</table>
<h2>Pri</h2><table><tr><th>Pwodwi</th><th class="n">Pri</th></tr>{prows or '<tr><td colspan=2>-</td></tr>'}</table>
</body></html>"""


TAG_VERSION = "hmac-v1"


def _tag_key() -> bytes:
    return hashlib.sha256(("deleted:" + get_settings().app_secret).encode()).digest()


def _tag_of_digest(sha256_hex: str) -> str:
    return hmac.new(_tag_key(), sha256_hex.encode(), hashlib.sha256).hexdigest()


def deletion_tag(phone: str) -> str:
    """What stays of a phone number after DELETE EVERYTHING: an HMAC with a key made from APP_SECRET.
    Haitian mobile numbers are few enough to try them all against a plain hash; without the key that doesn't work.
    (It is the HMAC of the number's SHA-256, so the plain hashes written before could be converted in place.)
    If APP_SECRET changes, earlier tags can no longer be matched to a number."""
    return _tag_of_digest(hashlib.sha256(phone.encode()).hexdigest())


async def delete_everything(conn, seller: dict) -> None:
    tag = deletion_tag(seller["phone_e164"])
    counts = {}
    for table in ("sale_events", "debt_entries", "customers", "messages", "price_points", "summaries"):
        counts[table] = await conn.execute(f"select count(*) from {table} where seller_id = %s", (seller["id"],))
        counts[table] = (await counts[table].fetchone())["count"]
    await conn.execute("delete from sellers where id = %s", (seller["id"],))   # every table cascades
    for table in ("sms_numbers", "sms_codes"):                                  # keyed by number, not by seller
        await conn.execute(f"delete from {table} where address = %s", (seller["phone_e164"],))
    await conn.execute("insert into audit_log (actor, action, target, detail, created_at) values (%s,%s,%s,%s,%s)",
                       (f"seller:{tag[:16]}", "delete_everything", tag,
                        json.dumps({"rows": counts, "at": clock.now().isoformat(), "tag": TAG_VERSION}), clock.now()))


def rekey_deletions(database_url: str | None = None) -> int:
    """One-off, run with the migrations: delete records written before deletion_tag hold a plain SHA-256 of the
    phone number. Each is replaced by its keyed tag. Returns how many were converted."""
    url = _conninfo(database_url or get_settings().database_url)
    n = 0
    with psycopg.connect(url, autocommit=False) as conn:
        rows = conn.execute("""select id, target from audit_log where action = 'delete_everything'
                               and detail->>'tag' is null and target ~ '^[0-9a-f]{64}$' for update""").fetchall()
        for row_id, target in rows:
            tag = _tag_of_digest(target)
            conn.execute("""update audit_log set target = %s, actor = %s,
                            detail = coalesce(detail, '{}'::jsonb) || %s::jsonb where id = %s""",
                         (tag, f"seller:{tag[:16]}", json.dumps({"tag": TAG_VERSION}), row_id))
            n += 1
        conn.commit()
    return n


async def deletion_list(conn) -> list[tuple[str, datetime]]:
    """(tag, when) for every DELETE EVERYTHING on record."""
    rows = await fetchall(conn, """select target, coalesce(detail->>'at', created_at::text) as at from audit_log
                                   where action = 'delete_everything' and detail->>'tag' = %s order by id""", (TAG_VERSION,))
    return [(r["target"], datetime.fromisoformat(r["at"])) for r in rows]


async def replay_deletions(conn, entries: Iterable[tuple[str, datetime]]) -> int:
    """After a restore: a backup brings back notebooks that were deleted after it was made. Delete them again.

    entries is the deletion list kept outside the database (deploy/common/backup.sh and restore.sh).
    A notebook is deleted when its number's tag is on the list and the notebook is older than that delete, so
    someone who deleted and later signed up again keeps the new notebook. Each replayed delete is put back in
    the audit log, so the restored database knows about it too. Returns how many notebooks were deleted."""
    latest: dict[str, datetime] = {}
    for tag, at in entries:
        if tag not in latest or at > latest[tag]:
            latest[tag] = at
    known = {(t, a.isoformat()) for t, a in await deletion_list(conn)}
    n = 0
    for seller in await fetchall(conn, "select id, phone_e164, created_at from sellers"):
        tag = deletion_tag(seller["phone_e164"])
        at = latest.get(tag)
        if at is None or seller["created_at"] > at:
            continue
        await conn.execute("delete from sellers where id = %s", (seller["id"],))
        n += 1
    for tag, at in latest.items():
        if (tag, at.isoformat()) not in known:
            await conn.execute("insert into audit_log (actor, action, target, detail, created_at) values (%s,%s,%s,%s,%s)",
                               (f"seller:{tag[:16]}", "delete_everything", tag,
                                json.dumps({"at": at.isoformat(), "tag": TAG_VERSION, "replayed": True}), clock.now()))
    if n:
        await conn.execute("insert into audit_log (actor, action, target, detail, created_at) values ('system','deletions_replayed',null,%s,%s)",
                           (json.dumps({"notebooks": n}), clock.now()))
    return n


NOT_FOUND_HTML = """<!doctype html><html lang="ht"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Kanè</title></head>
<body style="font-family:system-ui,sans-serif;margin:16px;color:#222">
<h1>Lyen sa a pa mache ankò</h1>
<p>Li ka fin pase dat li, oswa done yo te efase. Ekri <b>VOYE DONE M</b> bay Kanè pou w jwenn yon nouvo lyen.</p>
</body></html>"""
