"""SEND MY DATA and DELETE EVERYTHING (§4.7, §16).

Export: a signed link that works for EXPORT_LINK_HOURS and shows every sale, return, price and debt,
with a CSV download. (Documented change: a link page instead of a WhatsApp document, so it works on
any phone and needs no media upload.)

Delete: after two confirmations, every row of the seller is removed at once (stronger than the 7-day
window in §16.3). Only a hash of the phone number stays in the audit log, so staff can show the
delete happened without keeping the number.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import html
import io
import json
import time as _time
import uuid

from . import clock
from .config import get_settings
from .db import fetchall, fetchone
from .ledger import debtors, fmt_amount, tz_of


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(seller_id, hours: int | None = None) -> str:
    s = get_settings()
    exp = int(clock.now().timestamp()) + 3600 * (hours or s.export_link_hours)
    body = f"{seller_id}.{exp}".encode()
    sig = hmac.new(s.app_secret.encode(), body, hashlib.sha256).digest()[:16]
    return _b64(body) + "." + _b64(sig)


def read_token(token: str) -> uuid.UUID | None:
    s = get_settings()
    try:
        b, sig = token.split(".", 1)
        body = _unb64(b)
        good = hmac.new(s.app_secret.encode(), body, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(good, _unb64(sig)):
            return None
        sid, exp = body.decode().split(".")
        if int(exp) < int(clock.now().timestamp()):
            return None
        return uuid.UUID(sid)
    except Exception:
        return None


def export_url(seller_id) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/r/{make_token(seller_id)}"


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


async def delete_everything(conn, seller: dict) -> None:
    phone_hash = hashlib.sha256(seller["phone_e164"].encode()).hexdigest()
    counts = {}
    for table in ("sale_events", "debt_entries", "customers", "messages", "price_points", "summaries"):
        counts[table] = await conn.execute(f"select count(*) from {table} where seller_id = %s", (seller["id"],))
        counts[table] = (await counts[table].fetchone())["count"]
    await conn.execute("delete from sellers where id = %s", (seller["id"],))   # every table cascades
    await conn.execute("insert into audit_log (actor, action, target, detail) values (%s,%s,%s,%s)",
                       (f"seller:{phone_hash[:16]}", "delete_everything", phone_hash,
                        json.dumps({"rows": counts, "at": clock.now().isoformat()})))


NOT_FOUND_HTML = """<!doctype html><html lang="ht"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Kanè</title></head>
<body style="font-family:system-ui,sans-serif;margin:16px;color:#222">
<h1>Lyen sa a pa mache ankò</h1>
<p>Li ka fin pase dat li, oswa done yo te efase. Ekri <b>VOYE DONE M</b> bay Kanè pou w jwenn yon nouvo lyen.</p>
</body></html>"""
