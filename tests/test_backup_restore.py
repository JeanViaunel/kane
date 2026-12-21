"""DELETE EVERYTHING against backups and restores (review finding 5).

The real deploy/common/backup.sh and restore.sh are run from start to finish: Postgres dumps, a restic repository,
a restore. Only `docker` is replaced (tests/tools/fake-docker points the "db" and "app" containers at the test
database). Skipped when restic or the Postgres tools are not installed (CI installs them).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import pathlib
import shutil
import sys

import pytest
from psycopg.conninfo import conninfo_to_dict

from kane import clock, export, redelete
from kane.db import close_pool, fetchall, fetchone, fetchval, transaction
from tests.conftest import Chat

ROOT = pathlib.Path(__file__).resolve().parent.parent
NEEDED = ("restic", "pg_dump", "pg_restore", "psql")
pytestmark = pytest.mark.db
drill = pytest.mark.skipif(any(shutil.which(t) is None for t in NEEDED), reason="restic or the Postgres tools are not installed")


async def qval(sql, *args):
    async with transaction() as c:
        return await fetchval(c, sql, args)


async def names() -> list[str]:
    async with transaction() as c:
        return [r["display_name"] for r in await fetchall(c, "select display_name from sellers order by display_name")]


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A pretend server: /opt/kane/.env, backup.env, a local backup folder and a restic repository."""
    db = conninfo_to_dict(os.environ["TEST_DATABASE_URL"].replace("postgres://", "postgresql://", 1))
    (tmp_path / "bin").mkdir()
    shutil.copy(ROOT / "tests" / "tools" / "fake-docker", tmp_path / "bin" / "docker")
    (tmp_path / "kane.env").write_text("KANE_DEPLOY=hetzner\nPUBLIC_BASE_URL=http://localhost:8000\n")
    (tmp_path / "restic-password").write_text("test-backup-password\n")
    (tmp_path / "backup.env").write_text(f"RESTIC_REPOSITORY={tmp_path / 'box'}\nRESTIC_PASSWORD_FILE={tmp_path / 'restic-password'}\n")
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "KANE_APP_DIR": str(ROOT),
           "KANE_ENV_FILE": str(tmp_path / "kane.env"), "KANE_BACKUP_ENV": str(tmp_path / "backup.env"),
           "KANE_LOCAL_BACKUPS": str(tmp_path / "local"), "KANE_RESTORE_YES": "yes", "PYTHONPATH": str(ROOT),
           "FAKE_DOCKER_LOG": str(tmp_path / "docker.log"), "FAKE_PYTHON": sys.executable,
           "FAKE_DB_HOST": str(db.get("host") or "localhost"), "FAKE_DB_PORT": str(db.get("port") or 5432),
           "FAKE_DB_USER": str(db.get("user") or "kane"), "FAKE_DB_NAME": str(db.get("dbname") or "kane_test"),
           "RESTIC_REPOSITORY": str(tmp_path / "box"), "RESTIC_PASSWORD_FILE": str(tmp_path / "restic-password")}
    if db.get("password"):
        env["PGPASSWORD"] = str(db["password"])
    return tmp_path, env


async def run(env: dict, *cmd: str, **more) -> str:
    proc = await asyncio.create_subprocess_exec(*cmd, env={**env, **more}, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT)
    out = (await proc.communicate())[0].decode()
    assert proc.returncode == 0, f"{' '.join(cmd)} failed:\n{out}"
    return out


async def backup(env: dict, **more) -> str:
    await asyncio.sleep(1.1)      # dump files are named to the second
    return await run(env, "bash", str(ROOT / "deploy" / "common" / "backup.sh"), **more)


async def restore(env: dict, *args: str) -> str:
    await close_pool()            # as on the server, where the app is stopped during a restore
    return await run(env, "bash", str(ROOT / "deploy" / "common" / "restore.sh"), *args)


async def delete_everything(chat: Chat) -> None:
    for t in ("EFASE TOUT", "EFASE", "WI EFASE"):
        await chat.send(t)


# --- the tag that stays --------------------------------------------------------------------------------

async def test_the_delete_record_holds_a_keyed_tag_not_a_plain_hash(chat):
    import hashlib
    await chat.send("2 diri 60")
    await delete_everything(chat)
    async with transaction() as c:
        audit = await fetchone(c, "select * from audit_log where action = 'delete_everything'")
    plain = hashlib.sha256(chat.phone.encode()).hexdigest()
    assert audit["target"] == export.deletion_tag(chat.phone) != plain
    assert plain not in str(audit) and chat.phone not in str(audit)
    assert audit["detail"]["tag"] == "hmac-v1"


async def test_the_tag_needs_the_servers_secret(monkeypatch):
    from kane.config import reset_settings
    a = export.deletion_tag("+50937000001")
    monkeypatch.setenv("APP_SECRET", "another-secret-0123456789abcdef-0123456789")
    reset_settings()
    try:
        assert export.deletion_tag("+50937000001") != a
    finally:
        monkeypatch.undo()
        reset_settings()
    assert export.deletion_tag("+50937000001") == a and export.deletion_tag("+50937000002") != a


async def test_old_plain_hashes_are_converted_in_place(db):
    import hashlib
    plain = hashlib.sha256(b"+50937000042").hexdigest()
    async with transaction() as c:
        await c.execute("""insert into audit_log (actor, action, target, detail) values (%s, 'delete_everything', %s, %s)""",
                        (f"seller:{plain[:16]}", plain, '{"rows": {}, "at": "2026-12-20T10:00:00+00:00"}'))
    assert export.rekey_deletions(os.environ["TEST_DATABASE_URL"]) == 1
    assert export.rekey_deletions(os.environ["TEST_DATABASE_URL"]) == 0          # once
    async with transaction() as c:
        row = await fetchone(c, "select * from audit_log where action = 'delete_everything'")
        assert row["target"] == export.deletion_tag("+50937000042") and plain not in str(row)
        assert await export.deletion_list(c) == [(row["target"], dt.datetime(2026, 12, 20, 10, 0, tzinfo=dt.timezone.utc))]


# --- telling the seller --------------------------------------------------------------------------------

async def test_the_delete_question_and_the_privacy_page_say_how_long_backups_keep_the_data(chat, monkeypatch):
    import httpx
    from kane.config import reset_settings
    from kane.main import app
    assert "backup copies keep the data for up to 190 more days" in await chat.say("EFASE TOUT")
    await chat.send("non")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as h:
        page = (await h.get("/privacy")).text
        assert "for up to 190 more days" in page and "jiska 190 jou" in page
        monkeypatch.setenv("BACKUP_RETENTION_DAYS", "7")
        reset_settings()
        try:
            assert "for up to 7 more days" in (await h.get("/privacy")).text
            assert "up to 7 more days" in await chat.say("EFASE TOUT")
        finally:
            monkeypatch.undo()
            reset_settings()


# --- replaying deletes ---------------------------------------------------------------------------------

async def test_replay_deletes_an_old_notebook_but_keeps_one_started_after_the_delete(db):
    old, again, other = Chat("+50937000031"), Chat("+50937000032"), Chat("+50937000033")
    await old.signup("Ana, m vann diri")
    await other.signup("Cici, m vann pwa")
    deleted_at = clock.now()
    clock.advance(minutes=30)
    await again.signup("Bob, m vann lwil")                 # this number deleted before, and came back later
    entries = [(export.deletion_tag(old.phone), deleted_at), (export.deletion_tag(again.phone), deleted_at),
               (export.deletion_tag("+50937009999"), deleted_at)]
    async with transaction() as c:
        assert await export.replay_deletions(c, entries) == 1
    assert await names() == ["Bob", "Cici"]
    async with transaction() as c:
        assert {t for t, _ in await export.deletion_list(c)} == {t for t, _ in entries}   # the restored database knows again
        assert await export.replay_deletions(c, entries) == 0
    assert await qval("select count(*) from audit_log where action = 'delete_everything'") == 3


def test_the_list_reader_skips_what_is_not_an_entry():
    tag = "a" * 64
    lines = [f"{tag}\t2026-12-20T10:00:00+00:00\n", "\n", "garbage\n", f"{tag}\tnot-a-time\n", f"short\t2026-12-20T10:00:00+00:00\n"]
    assert redelete.read_entries(lines) == [(tag, dt.datetime(2026, 12, 20, 10, 0, tzinfo=dt.timezone.utc))]


# --- the drill: backup, delete, restore ----------------------------------------------------------------

@drill
async def test_a_seller_who_deleted_stays_deleted_after_a_restore_of_an_older_backup(db, server):
    tmp, env = server
    ana, bob = Chat("+50937000041"), Chat("+50937000042")
    await ana.signup("Ana, m vann diri")
    await bob.signup("Bob, m vann lwil")
    await ana.send("2 diri 60")
    await bob.send("1 lwil 40")
    await run(env, "restic", "init")
    assert "Backup" in await backup(env)                                   # backup 1: Ana and Bob
    first = sorted((tmp / "local").glob("kane-*.dump"))[0]

    await delete_everything(bob)                                          # after it: Bob deletes everything,
    await Chat("+50937000043").signup("Cici, m vann pwa")                 # Cici joins, Ana sells again
    await ana.send("3 diri 90")
    assert await names() == ["Ana", "Cici"]
    await backup(env)                                                     # backup 2
    listed = (tmp / "local" / "deletions.tsv").read_text()
    assert listed.split("\t")[0] == export.deletion_tag(bob.phone) and listed.count("\n") == 1
    assert "5093700" not in listed                                        # a tag, never a number

    # Restore the backup from before Bob's delete: it holds Bob's notebook.
    out = await restore(env, str(first))
    assert "1 restored notebook(s) deleted again" in out and "Restored." in out
    assert await names() == ["Ana"]                                       # Bob is not back; Cici joined after that backup
    assert await qval("select count(*) from sale_events") == 1            # Ana's notebook as it was at backup 1
    assert await qval("select count(*) from audit_log where action = 'delete_everything' and target = %s",
                      export.deletion_tag(bob.phone)) == 1
    assert await qval("select detail->>'notebooks' from audit_log where action = 'deletions_replayed'") == "1"
    steps = (tmp / "docker.log").read_text().splitlines()
    assert steps[-3:] == ["stop app", "run app python -m kane.redelete", "start app"]   # deleted again before the app is back

    # Losing the machine: the local folder is gone, only the Storage Box is left.
    shutil.rmtree(tmp / "local")
    out = await restore(env, "latest")
    assert "0 restored notebook(s) deleted again" in out                  # backup 2 was made after the delete
    assert await names() == ["Ana", "Cici"] and await qval("select count(*) from sale_events") == 2
    assert export.deletion_tag(bob.phone) in (tmp / "local" / "deletions.tsv").read_text()   # the list came back with it


@drill
async def test_the_deletion_list_on_the_storage_box_is_used_when_the_database_and_the_folder_are_gone(db, server):
    tmp, env = server
    ana, bob = Chat("+50937000051"), Chat("+50937000052")
    await ana.signup("Ana, m vann diri")
    await bob.signup("Bob, m vann lwil")
    await run(env, "restic", "init")
    await backup(env)                                                     # backup 1: Ana and Bob
    await delete_everything(bob)
    await backup(env)                                                     # backup 2 carries the deletion list
    # An old backup is all that is left of the data: put it up as the newest on the box, lose everything local.
    first = sorted((tmp / "local").glob("kane-*.dump"))[0]
    kept = tmp / "kept.dump"
    shutil.copy(first, kept)
    shutil.rmtree(tmp / "local")
    async with transaction() as c:
        await c.execute("delete from audit_log")                          # the live database has forgotten the delete
    await run(env, "restic", "backup", "--tag", "kane", "--host", "kane", str(kept))
    out = await restore(env, "latest")
    assert "1 restored notebook(s) deleted again" in out
    assert await names() == ["Ana"]


@drill
async def test_old_backups_are_really_removed(db, server):
    """restic groups backups by path unless told otherwise, and every dump has its own name: nothing was ever removed."""
    tmp, env = server
    await Chat("+50937000061").signup("Ana, m vann diri")
    await run(env, "restic", "init")
    for _ in range(3):
        await backup(env, KEEP_DAILY="1", KEEP_WEEKLY="0", KEEP_MONTHLY="0")
    listed = await run(env, "restic", "snapshots", "--tag", "kane", "--json")
    assert len(json.loads(listed[listed.index("["):])) == 1               # three backups on one day, one kept
    assert len(list((tmp / "local").glob("kane-*.dump"))) == 3            # the three local copies are a separate rule
