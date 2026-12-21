"""What the seller owes her suppliers (seller tool 3). supplier_entries is append-only: + owed, - paid.

A negative balance means she paid ahead (an advance the supplier holds for her).
"""
from __future__ import annotations

from . import clock
from .db import fetchall, fetchone, fetchval
from .ledger import _close, tight_name
from .normalize import norm_name

SUPPLIER_TRGM_MIN = 0.5


def _clean(raw: str) -> str:
    return " ".join(w.capitalize() if w.islower() else w for w in raw.strip().split())


async def match(conn, seller_id, raw: str) -> tuple[dict | None, bool]:
    """(supplier, sure). sure is True for the same name (accents, capitals and spaces aside: 'Ti Pyè' is 'Tipye').
    A name that is only close ('Madan Jak' with 'Madan Jan' on record) comes back with sure False: fine for
    looking something up, never enough to record money. Then the seller is asked."""
    n = norm_name(raw)
    row = await fetchone(conn, "select * from suppliers where seller_id=%s and name_norm=%s", (seller_id, n))
    if row:
        return row, True
    if tight_name(n):
        rows = await fetchall(conn, "select * from suppliers where seller_id=%s", (seller_id,))
        same = [r for r in rows if tight_name(r["name_norm"]) == tight_name(n)]
        if len(same) == 1:
            return same[0], True
    near = await fetchone(conn, """select *, similarity(name_norm, %s) as sim from suppliers where seller_id=%s
                                   order by sim desc limit 1""", (n, seller_id))
    if near and (near["sim"] >= SUPPLIER_TRGM_MIN or _close(near["name_norm"], n)):
        near.pop("sim", None)
        return near, False
    return None, False


async def find(conn, seller_id, raw: str) -> dict | None:
    """The supplier a question is about: a close name is good enough to look. Never use it to record money."""
    return (await match(conn, seller_id, raw))[0]


async def create(conn, seller_id, raw: str) -> dict:
    return await fetchone(conn, """insert into suppliers (seller_id, name_raw, name_norm, created_at) values (%s,%s,%s,%s)
                                   on conflict (seller_id, name_norm) do update set name_raw=suppliers.name_raw
                                   returning *""", (seller_id, _clean(raw), norm_name(raw), clock.now()))


async def find_or_create(conn, seller_id, raw: str) -> tuple[dict, dict | None]:
    """(supplier, similar_existing). The supplier with this very name, or a new one. A supplier whose name is only
    close is never used in its place: it comes back as similar_existing, so the seller can be asked if they are one."""
    found, sure = await match(conn, seller_id, raw)
    if found and sure:
        return found, None
    return await create(conn, seller_id, raw), found


async def merge(conn, seller_id, from_id, to_id) -> None:
    """The seller said two suppliers are one: everything recorded under the first moves to the second."""
    await conn.execute("update supplier_entries set supplier_id=%s where supplier_id=%s and seller_id=%s", (to_id, from_id, seller_id))
    await conn.execute("update purchases set supplier_id=%s where supplier_id=%s and seller_id=%s", (to_id, from_id, seller_id))
    await conn.execute("delete from suppliers where id=%s and seller_id=%s", (from_id, seller_id))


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
