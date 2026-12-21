"""`python -m kane.redelete` keeps DELETE EVERYTHING true across a restore.

    python -m kane.redelete --list          print the deletion list of this database (tag, tab, time), one per line
    python -m kane.redelete < list.tsv      delete again every notebook on the list that a restore brought back

deploy/common/backup.sh saves the list next to each backup; deploy/common/restore.sh feeds it back in right after
a restore, before the app starts. The list holds keyed tags, never phone numbers (export.deletion_tag).
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime

from .db import close_pool, transaction
from .export import deletion_list, replay_deletions


def read_entries(lines) -> list[tuple[str, datetime]]:
    out = []
    for line in lines:
        parts = line.strip().split("\t")
        if len(parts) != 2 or len(parts[0]) != 64:
            continue
        try:
            out.append((parts[0], datetime.fromisoformat(parts[1])))
        except ValueError:
            continue
    return out


async def _main(argv: list[str]) -> int:
    try:
        async with transaction() as conn:
            if "--list" in argv:
                for tag, at in await deletion_list(conn):
                    print(f"{tag}\t{at.isoformat()}")
                return 0
            entries = read_entries(sys.stdin)
            n = await replay_deletions(conn, entries)
        print(f"deletion list: {len(entries)} entries, {n} restored notebook(s) deleted again")
        return 0
    finally:
        await close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
