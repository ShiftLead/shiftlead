"""TD-3314, design §4.2 *Unseen* and §4.9b *The live copy is read, never pressed*: a headless read of a Focus page is
not the person's look. Headless Chromium under Playwright, the way a live check reads the live copy, loads an unseen
interactive session's Focus visible; the page sends no `seen`, so the host agent hears nothing and the record's
unseen mark stands. The same page with `navigator.webdriver` taken away sends its look, which shows the read would
have seen one. Run in a browser against the UI on a port of its own, its host agent a fake that counts the calls."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

import pytest
import uvicorn

pytestmark = pytest.mark.integration

SID = "ao-x-9"
RECORD = {
    "id": SID, "name": "w", "kind": "agent", "adapter": "claude-code", "dir": "/tmp", "unattended": False,
    "state": "idle", "since": "2026-09-23T16:00:00Z", "confidence": "hook", "pane": True, "tail": ["…"],
    "created": "2026-09-23T15:00:00Z", "turn_at": "2026-09-23T16:00:00Z", "seen_at": "2026-09-23T15:30:00Z",
}  # fmt: skip

READ = r"""
import json, re, sys
from playwright.sync_api import sync_playwright
url, as_person = sys.argv[1], sys.argv[2] == "person"
out = {"posts": []}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 900}, service_workers="block")
    if as_person:  # the control: the same page with the automation flag taken away
        ctx.add_init_script("Object.defineProperty(Navigator.prototype, 'webdriver', { get: () => false })")
    # the page's streams answered here and never reaching the server: it reads as connected and hears nothing
    ctx.route_web_socket(re.compile(r"/(events|term/)"), lambda ws: None)
    pg = ctx.new_page()
    pg.on("request", lambda r: out["posts"].append(r.url) if r.method != "GET" else None)
    pg.goto(url, wait_until="load")
    pg.wait_for_function("() => window.AO && AO.unseenLook")
    out["visible"] = pg.evaluate("document.visibilityState")
    out["webdriver"] = pg.evaluate("navigator.webdriver")
    out["title"] = pg.title()
    for _ in range(30):  # the look goes as the page draws its record: a person's within the wait, a read's never
        if any(u.endswith("/seen") for u in out["posts"]):
            break
        pg.wait_for_timeout(100)
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def served(tmp_path, monkeypatch):  # noqa: C901 — TD-3730
    """The UI on a free port of its own, its host agent a fake that answers the Focus page and counts `seen`."""
    seen: list[str] = []

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "seen":
                seen.append(kw.get("id"))
                return {"ok": True}
            if method == "get":
                return dict(RECORD)
            if method == "list":
                return [dict(RECORD)]
            if method == "inbox":
                return {"entries": []}
            return {"host": {"name": "kmaster"}}.get(method, {})

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "LocalClient", Fake)
    app = ui.create_app()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}/focus/{SID}", seen
    server.should_exit = True
    t.join(10)


def _read(browser_python: str, url: str, who: str) -> dict:
    p = subprocess.run([browser_python, "-c", READ, url, who], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_a_headless_read_of_an_unseen_focus_sends_no_seen(served, browser_python):
    url, seen = served
    got = _read(browser_python, url, "read")
    assert got["visible"] == "visible" and got["webdriver"] is True, got
    assert got["title"].endswith(" · unseen"), got  # the page drew the record as unseen, and the mark stands
    assert not [u for u in got["posts"] if "/api/" in u], got["posts"]
    assert seen == []


def test_the_same_page_without_automation_sends_its_look(served, browser_python):
    url, seen = served
    got = _read(browser_python, url, "person")
    assert got["webdriver"] is False, got
    assert [u for u in got["posts"] if u.endswith(f"/api/sessions/{SID}/seen")], got["posts"]
    for _ in range(100):
        if seen:
            break
        time.sleep(0.05)
    assert seen == [SID]
