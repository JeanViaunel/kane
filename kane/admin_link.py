"""`python -m kane.admin_link` prints a sign-in link for the admin page: works once, for 10 minutes.

For when the ops Telegram chat is not set up or not at hand. On the server:

    docker compose --env-file /opt/kane/.env exec app python -m kane.admin_link
"""
from __future__ import annotations

import asyncio

from . import ops
from .db import close_pool, transaction


async def main() -> str:
    try:
        async with transaction() as conn:
            return await ops.login_link(conn)
    finally:
        await close_pool()


if __name__ == "__main__":
    print(asyncio.run(main()))
