"""What the seller owes her suppliers (seller tool 3). supplier_entries is append-only: + owed, - paid.

A negative balance means she paid ahead (an advance the supplier holds for her).
"""
from __future__ import annotations

from . import clock
from .db import fetchall, fetchone, fetchval
from .ledger import _close
from .normalize import norm_name

SUPPLIER_TRGM_MIN = 0.5


def _clean(raw: str) -> str:
    return " ".join(w.capitalize() if w.islower() else w for w in raw.strip().split())


async def find(conn, seller_id, raw: str) -> dict | None:
    n = norm_name(raw)
    row = await fetchone(conn, "select * from suppliers where seller_id=%s and name_norm=%s", (seller_id, n))
    if row:
        return row
    row = await fetchone(conn, """select *, similarity(name_norm, %s) as sim from suppliers where seller_id=%s
                                  order by sim desc limit 1""", (n, seller_id))
    if row and (row["sim"] >= SUPPLIER_TRGM_MIN or _close(row["name_norm"], n)):
        row.pop("sim", None)
        return row
    return None


async def find_or_create(conn, seller_id, raw: str) -> dict:
    row = await find(conn, seller_id, raw)
    if row:
        return row
    return await fetchone(conn, """insert into suppliers (seller_id, name_raw, name_norm, created_at) values (%s,%s,%s,%s)
                                   on conflict (seller_id, name_norm) do update set name_raw=suppliers.name_raw
                                   returning *""", (seller_id, _clean(raw), norm_name(raw), clock.now()))


async def balance(conn, supplier_id) -> float:
    return float(await fetchval(conn, "select coalesce(sum(amount), 0) from supplier_entries where supplier_id=%s",
                                (supplier_id,)) or 0)


async def add(conn, seller_id, supplier_id, kind: str, amount: float, msg_id, purchase_id=None) -> None:
    await conn.execute("""
        insert into supplier_entries (seller_id, supplier_id, kind, amount, purchase_id, message_id, occurred_at, created_at)
        values (%s,%s,%s,%s,%s,%s,%s,%s)""",
                       (seller_id, supplier_id, kind, round(amount, 2), purchase_id, msg_id, clock.now(), clock.now()))


async def owed(conn, seller_id) -> list[dict]:
    """Suppliers she owes, largest first."""
    rows = await fetchall(conn, """
        select s.id, s.name_raw, sum(e.amount) as balance, max(e.occurred_at) as last_at
        from suppliers s join supplier_entries e on e.supplier_id = s.id
        where s.seller_id=%s group by s.id, s.name_raw having sum(e.amount) > 0.009
        order by balance desc""", (seller_id,))
    return [{**r, "balance": float(r["balance"])} for r in rows]


async def paid_between(conn, seller_id, start, end) -> float:
    v = await fetchval(conn, """select coalesce(-sum(amount), 0) from supplier_entries
                                where seller_id=%s and kind='payment' and occurred_at >= %s and occurred_at < %s""",
                       (seller_id, start, end))
    return float(v or 0)
