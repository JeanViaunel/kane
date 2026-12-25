"""Requests through the real proxy (review findings 4, 16, 20 and 21).

The other tests call the app directly, so they can't see a link that the proxy refuses. These start the app
and Caddy with the repository's own Caddyfiles, laid out as the compose files mount them, and ask for every
kind of link Kanè sends. Skipped when Caddy is not installed (CI installs it).
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import shutil
import socket
import subprocess
import sys

import httpx
import pytest

from kane import clock, export, ops
from kane.db import fetchval, transaction

ROOT = pathlib.Path(__file__).resolve().parent.parent
pytestmark = [pytest.mark.db, pytest.mark.skipif(shutil.which("caddy") is None, reason="Caddy is not installed")]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def wait_for(url: str, tries: int = 100) -> None:
    async with httpx.AsyncClient() as h:
        for _ in range(tries):
            try:
                if (await h.get(url, timeout=1)).status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.1)
    raise AssertionError(f"{url} did not come up")


@pytest.fixture(scope="module")
async def app_port():
    port = free_port()
    env = {**os.environ, "SCHEDULER_ENABLED": "false", "TELEGRAM_BOT_TOKEN": "", "PUBLIC_BASE_URL": "http://localhost:8000"}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "kane.main:app", "--host", "127.0.0.1", "--port", str(port),
                             "--proxy-headers", "--log-level", "warning"], cwd=ROOT, env=env)
    try:
        await wait_for(f"http://127.0.0.1:{port}/healthz")
        yield port
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def start_caddy(tmp: pathlib.Path, setup: str, app_port: int, **extra) -> tuple[subprocess.Popen, int, pathlib.Path]:
    """Caddy with deploy/<setup>/Caddyfile, files placed as compose mounts them into /etc/caddy."""
    conf = tmp / setup
    conf.mkdir()
    shutil.copy(ROOT / "deploy" / setup / "Caddyfile", conf / "Caddyfile")
    shutil.copy(ROOT / "deploy" / "common" / "kane-routes.caddy", conf / "kane-routes.caddy")
    port = free_port()
    env = {**os.environ, "KANE_UPSTREAM": f"127.0.0.1:{app_port}", "KANE_HTTP_PORT": str(port),
           "KANE_DOMAIN": f"http://127.0.0.1:{port}", "XDG_DATA_HOME": str(tmp / "data"), "XDG_CONFIG_HOME": str(tmp / "cfg"), **extra}
    log = conf / "access.log"
    proc = subprocess.Popen(["caddy", "run", "--config", "Caddyfile", "--adapter", "caddyfile"], cwd=conf, env=env,
                            stdout=log.open("w"), stderr=subprocess.DEVNULL)
    return proc, port, log


@pytest.fixture(params=["hetzner", "raspberry-pi"])
async def proxy(request, tmp_path, app_port):
    proc, port, log = start_caddy(tmp_path, request.param, app_port)
    try:
        await wait_for(f"http://127.0.0.1:{port}/healthz")
        yield f"http://127.0.0.1:{port}", log
    finally:
        proc.terminate()
        proc.wait(timeout=10)


async def test_every_kind_of_link_kane_sends_gets_through_the_proxy(chat, proxy):
    base, log = proxy
    clock.set_now(None)        # the app under test runs in its own process on the real clock, so the links must too
    await chat.send("2 diri 60")
    async with transaction() as c:
        sid = await fetchval(c, "select id from sellers")
        admin_link = await ops.login_link(c)
    data = "/r/" + export.make_token(sid)
    async with httpx.AsyncClient(base_url=base) as h:
        assert (await h.get("/healthz")).json() == {"ok": True}
        assert "Kanè" in (await h.get("/privacy")).text
        page = await h.get(data)                                         # the seller's data link
        assert page.status_code == 200 and "diri" in page.text
        assert (await h.get(data + "/rapo")).status_code == 200            # the report page
        assert "diri" in (await h.get(data + "/csv")).text
        gone = await h.get("/p/no-such-loan-page")                       # a loan page link: the app's own answer
        assert gone.status_code == 404 and "<html" in gone.text and gone.text.strip() != "Not found"
        signed_out = await h.get("/admin")                               # the admin page: the app's own answer
        assert signed_out.status_code == 401 and "Kanè admin" in signed_out.text
        login = await h.get(admin_link.split("localhost:8000", 1)[1])    # the sign-in link from the ops chat
        assert login.status_code == 200 and "Sign in" in login.text
        assert (await h.post("/webhooks/whatsapp", content=b"{}")).status_code == 401
        for private in ("/test", "/test/messages", "/readyz", "/docs", "/openapi.json", "/"):
            r = await h.get(private)
            assert (r.status_code, r.text) == (404, "Not found"), private  # stopped by the proxy itself
    await asyncio.sleep(0.5)
    logged = log.read_text()
    token, admin_token = data.split("/r/")[1], admin_link.rsplit("/", 1)[1]
    assert "/r/[token]" in logged and "/r/[token]/csv" in logged and "/admin/login/[token]" in logged
    assert token not in logged and admin_token not in logged and "no-such-loan-page" not in logged


async def test_the_smoke_check_passes_against_the_proxy(db, proxy):
    base, _ = proxy
    run = await asyncio.create_subprocess_exec("bash", str(ROOT / "deploy" / "common" / "smoke.sh"), base,
                                               stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                               env={**os.environ, "KANE_ENV_FILE": "/nonexistent"})
    out = (await run.communicate())[0].decode()
    assert run.returncode == 0, out
    assert "All checks passed" in out and "FAIL" not in out


async def test_the_smoke_check_fails_when_the_proxy_hides_a_link(db, tmp_path, app_port):
    """The shipped bug: loan pages and the admin page were not on the proxy's list."""
    conf = tmp_path / "old"
    conf.mkdir()
    port = free_port()
    (conf / "Caddyfile").write_text(f"""{{
\tauto_https off
\tadmin off
}}
:{port} {{
\t@public path /webhooks/whatsapp /r/* /privacy /healthz
\thandle @public {{
\t\treverse_proxy 127.0.0.1:{app_port}
\t}}
\thandle {{
\t\trespond "Not found" 404
\t}}
}}
""")
    proc = subprocess.Popen(["caddy", "run", "--config", "Caddyfile", "--adapter", "caddyfile"], cwd=conf,
                            env={**os.environ, "XDG_DATA_HOME": str(tmp_path / "d"), "XDG_CONFIG_HOME": str(tmp_path / "c")},
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        await wait_for(f"http://127.0.0.1:{port}/healthz")
        run = await asyncio.create_subprocess_exec("bash", str(ROOT / "deploy" / "common" / "smoke.sh"), f"http://127.0.0.1:{port}",
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                   env={**os.environ, "KANE_ENV_FILE": "/nonexistent"})
        out = (await run.communicate())[0].decode()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert run.returncode == 1
    assert "FAIL  loan page links reach the app" in out and "ok    data and report links reach the app" in out


async def test_admin_can_be_limited_to_listed_addresses(db, tmp_path, app_port):
    proc, port, _ = start_caddy(tmp_path, "hetzner", app_port, KANE_ADMIN_IPS="203.0.113.7 198.51.100.0/24")
    try:
        await wait_for(f"http://127.0.0.1:{port}/healthz")
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as h:
            r = await h.get("/admin")
            assert (r.status_code, r.text) == (404, "Not found")        # this machine is not on the list
            assert (await h.get("/admin/login/x")).status_code == 404
            assert (await h.get("/privacy")).status_code == 200          # sellers' pages are not affected
    finally:
        proc.terminate()
        proc.wait(timeout=10)
