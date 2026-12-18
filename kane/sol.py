"""Sòl, the rotating savings group (seller tool 2).

Each member pays the same share every round (day, week or month). Each round one member takes the
whole pot: share x members. The seller tells Kanè the share, how often, how many members and her
turn. Kanè then knows which payments are due, whether she is behind, when her turn comes and how
much she will take home. Kanè only keeps her own record: it never contacts the group or its leader.

Round k (1-based) falls on start_date + (k - 1) periods.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import clock
from .db import fetchall, fetchone, fetchval
from .ledger import local_now


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    return date(y, m, 28)


def round_date(sol: dict, k: int) -> date:
    start = sol["start_date"]
    if sol["frequency"] == "day":
        return start + timedelta(days=k - 1)
    if sol["frequency"] == "week":
        return start + timedelta(weeks=k - 1)
    return _add_months(start, k - 1)


def payout(sol: dict) -> float:
    return float(sol["share"]) * int(sol["hands"])


async def active(conn, seller_id) -> dict | None:
    return await fetchone(conn, "select * from sols where seller_id=%s and status='active'", (seller_id,))


async def start(conn, seller_id, share: float, frequency: str, hands: int, my_turn: int, start_date: date) -> tuple[dict, bool]:
    """Returns (sol, replaced_an_old_one)."""
    old = await active(conn, seller_id)
    if old:
        await conn.execute("update sols set status='ended', ended_at=%s where id=%s", (clock.now(), old["id"]))
    row = await fetchone(conn, """insert into sols (seller_id, share, frequency, hands, my_turn, start_date, created_at)
                                  values (%s,%s,%s,%s,%s,%s,%s) returning *""",
                         (seller_id, share, frequency, hands, my_turn, start_date, clock.now()))
    return row, old is not None


async def stop(conn, sol_id) -> None:
    await conn.execute("update sols set status='ended', ended_at=%s where id=%s", (clock.now(), sol_id))


async def add(conn, sol: dict, kind: str, amount: float, msg_id) -> None:
    await conn.execute("""insert into sol_entries (sol_id, seller_id, kind, amount, message_id, occurred_at, created_at)
                          values (%s,%s,%s,%s,%s,%s,%s)""",
                       (sol["id"], sol["seller_id"], kind, amount, msg_id, clock.now(), clock.now()))


async def status(conn, seller: dict, sol: dict) -> dict:
    today = local_now(seller).date()
    share = float(sol["share"])
    hands = int(sol["hands"])
    rounds = [round_date(sol, k) for k in range(1, hands + 1)]
    due_n = sum(1 for d in rounds if d <= today)
    paid = float(await fetchval(conn, "select coalesce(sum(amount),0) from sol_entries where sol_id=%s and kind='pay'",
                                (sol["id"],)) or 0)
    received = float(await fetchval(conn, "select coalesce(sum(amount),0) from sol_entries where sol_id=%s and kind='receive'",
                                    (sol["id"],)) or 0)
    paid_n = int(round(paid / share, 6) // 1) if share else 0
    behind_n = max(0, due_n - paid_n)
    nxt = next((d for d in rounds if d > today), None)
    # The next payment she owes: the first round she hasn't covered yet.
    next_pay = rounds[paid_n] if paid_n < hands else None
    my_date = rounds[int(sol["my_turn"]) - 1]
    return {"share": share, "hands": hands, "frequency": sol["frequency"], "my_turn": int(sol["my_turn"]),
            "rounds": rounds, "due_n": due_n, "paid": paid, "paid_n": paid_n, "behind_n": behind_n,
            "behind": behind_n * share, "next_round": nxt, "next_pay": next_pay, "my_date": my_date,
            "payout": payout(sol), "received": received, "today": today,
            "finished": due_n >= hands and paid_n >= hands}


async def due_reminders(conn, seller: dict, sol: dict) -> str | None:
    """'pay' on a round day she hasn't paid yet, 'turn' on her own round day. None otherwise."""
    st = await status(conn, seller, sol)
    today = st["today"]
    if today not in st["rounds"]:
        return None
    k = st["rounds"].index(today) + 1
    if k == st["my_turn"] and st["received"] <= 0:
        return "turn"
    if st["paid_n"] < k:
        return "pay"
    return None


async def paid_between(conn, seller_id, start, end) -> float:
    v = await fetchval(conn, """select coalesce(sum(amount),0) from sol_entries where seller_id=%s and kind='pay'
                                and occurred_at >= %s and occurred_at < %s""", (seller_id, start, end))
    return float(v or 0)


async def history(conn, sol_id) -> list[dict]:
    return await fetchall(conn, "select * from sol_entries where sol_id=%s order by occurred_at", (sol_id,))
