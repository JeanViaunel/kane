"""Database access: one async connection pool, small helpers, and the migration runner."""
from __future__ import annotations

import hashlib
import pathlib
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .config import get_settings

MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parent.parent / "migrations"

# Connections are held only for short transactions (model and speech calls run with none), so this is enough
# for telegram.MAX_PARALLEL sellers at once plus the scheduler, which keeps one for its lock.
POOL_MAX = 10

_pool: AsyncConnectionPool | None = None


def _conninfo(url: str) -> str:
    # Some hosts give URLs that start with postgres://
    return url.replace("postgres://", "postgresql://", 1)


async def open_pool() -> AsyncConnectionPool:
    global _pool
    if _pool is None:
        _pool = AsyncConnectionPool(
            _conninfo(get_settings().database_url),
            min_size=1,
            max_size=POOL_MAX,
            kwargs={"row_factory": dict_row, "autocommit": False},
            open=False,
        )
        await _pool.open()
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


@asynccontextmanager
async def transaction() -> AsyncIterator[psycopg.AsyncConnection]:
    """One transaction: commits on success, rolls back on error."""
    pool = await open_pool()
    async with pool.connection() as conn:
        async with conn.transaction():
            yield conn


async def fetchone(conn: psycopg.AsyncConnection, sql: str, params: Any = None) -> dict | None:
    cur = await conn.execute(sql, params)
    return await cur.fetchone()


async def fetchall(conn: psycopg.AsyncConnection, sql: str, params: Any = None) -> list[dict]:
    cur = await conn.execute(sql, params)
    return await cur.fetchall()


async def fetchval(conn: psycopg.AsyncConnection, sql: str, params: Any = None) -> Any:
    row = await fetchone(conn, sql, params)
    if row is None:
        return None
    return next(iter(row.values()))


def advisory_key(text: str) -> int:
    """Stable signed 64-bit key for pg_advisory locks."""
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big", signed=True)


# Two files share the numbers 006 and 007. Both pairs are applied on every server, so they stay as they are.
# No new pair may appear: the order of two files with one number depends on their names alone.
SHARED_NUMBERS = {"006": {"006_language", "006_ops"}, "007": {"007_fx_rates", "007_seller_tools"}}


def check_migration_numbers(directory: pathlib.Path | None = None) -> None:
    """Raises when two migration files share a number (the two old pairs aside) or a file has no number."""
    by_number: dict[str, set[str]] = {}
    for path in sorted((directory or MIGRATIONS_DIR).glob("*.sql")):
        number = path.stem.split("_", 1)[0]
        if not (number.isdigit() and len(number) == 3):
            raise RuntimeError(f"migration {path.name} must start with a three-digit number, like 014_name.sql")
        by_number.setdefault(number, set()).add(path.stem)
    for number, stems in by_number.items():
        if len(stems) > 1 and stems != SHARED_NUMBERS.get(number):
            raise RuntimeError(f"migrations share the number {number}: {', '.join(sorted(stems))}. Give the new one the next free number.")


def run_migrations(database_url: str | None = None) -> list[str]:
    """Apply migrations/*.sql in order, each once. Synchronous so it can run before the server starts."""
    check_migration_numbers()
    url = _conninfo(database_url or get_settings().database_url)
    applied: list[str] = []
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("create table if not exists schema_migrations (version text primary key, applied_at timestamptz not null default now())")
        # Serialize concurrent deploys.
        conn.execute("select pg_advisory_lock(%s)", (advisory_key("kane-migrations"),))
        try:
            done = {r[0] for r in conn.execute("select version from schema_migrations").fetchall()}
            for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
                if path.stem in done:
                    continue
                with conn.transaction():
                    conn.execute(path.read_text())
                    conn.execute("insert into schema_migrations (version) values (%s) on conflict do nothing", (path.stem,))
                applied.append(path.stem)
        finally:
            conn.execute("select pg_advisory_unlock(%s)", (advisory_key("kane-migrations"),))
    return applied
