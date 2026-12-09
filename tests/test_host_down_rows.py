"""The home's Sessions page draws one banner row per unreachable host (design §4.2 *`unreachable` is a host's*,
TD-2972): the host, *since* in local time, the link's why, how many of its records were live, the volatile note,
and no Retry — at load from the views, and in the page from the cards, the same words both ways."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from shiftlead.ui import cards, common

UI = Path(__file__).parents[1] / "src" / "shiftlead" / "ui"
NOW = datetime.now(UTC).replace(microsecond=0)
TODAY = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
LINK = {"up": False, "since": TODAY, "why": "no frame for 45 s"}
NEVER = {"up": False, "since": None, "why": "not connected since the home started"}


def rec(sid, host, state="unreachable", last="working", link=None):
    r = {"id": sid, "name": sid.split("@")[0], "state": state, "dir": "/tmp", "kind": "agent", "host": host}
    if link is not None:
        r.update(host_link=dict(link), last_state=last)
    return r


def fleet():
    """Two records of a volatile laptop (one live, one ended before the link dropped), one of a vps the home
    has never seen linked, and one of the home's own."""
    return [
        rec("a@laptop", "laptop", link=LINK),
        rec("b@laptop", "laptop", last="exited", link=LINK),
        rec("c@vps", "vps", last="idle", link=NEVER),
        rec("ao-home", "kmaster", state="working"),
    ]


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(h))
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    (h / "hosts.yml").write_text(
        "local:\n  name: kmaster\n  local: true\nnodes:\n  laptop: {volatile: true}\n  vps: {}\n"
    )
    yield h
    monkeypatch.undo()
    time.tzset()


def expected():
    hm = NOW.strftime("%H:%M")
    return [
        ("laptop", f" (a volatile host: asleep?) unreachable since {hm} — no frame for 45 s · 1 session"),
        ("vps", " unreachable — not connected since the home started · 1 session"),
    ]


@pytest.mark.unit
def test_one_row_per_unreachable_host_with_its_live_count_and_none_for_the_home(home):
    rows = common.host_down_rows([cards.view(r) for r in fleet()], NOW)
    assert [(r["host"], r["rest"]) for r in rows] == expected()


@pytest.mark.unit
def test_since_on_another_day_carries_its_date_and_a_host_with_none_live_has_no_count(home):
    old = {**LINK, "since": "2026-11-30T09:05:00Z"}
    rows = common.host_down_rows([cards.view(rec("d@box", "box", last="closed", link=old))], NOW)
    assert rows == [{"host": "box", "rest": " unreachable since 11-30 09:05 — no frame for 45 s", "n": 0}]
    # a record whose state is not `unreachable`, or the home's own with no `host_link`, draws none
    assert common.host_down_rows([cards.view(rec("e@box", "box", state="working", link={**LINK, "up": True}))]) == []


@pytest.mark.unit
def test_the_sessions_page_draws_the_rows_with_no_retry(home, monkeypatch):
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as uiapp

    answers = {
        "list": fleet(),
        "inbox": {"id": "person", "entries": [], "threads": {}, "sends": [], "unread": 0, "handed": []},
        "identity": {
            "host": "kmaster",
            "mode": "off",
            "detached_check": False,
            "tally": {},
            "alarms": [],
            "sessions": {},
        },
        "usage": {},
        "gate": {},
        "host": {"host": "kmaster", "home": "kmaster", "mode": "home", "home_reachable": True, "links": {}},
    }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call(self, method, **params):
            return answers[method]

    monkeypatch.setattr(uiapp, "LocalClient", FakeClient)
    with TestClient(uiapp.create_app()) as c:
        page = c.get("/").text
    box = re.search(r'<div id="hostdown">(.*?)</div>\s*\n', page, re.S)
    assert box, "no #hostdown on the Sessions page"
    rows = re.findall(r'<div class="warn" data-host="([^"]+)">⚠ <b>[^<]+</b>(.*?)</div>', box.group(1))
    assert [(h, r.replace("&#39;", "'")) for h, r in rows] == expected()
    assert "Retry" not in box.group(1) and "kmaster" not in box.group(1)
    # the cards carry what the page redraws the rows from; the ended record is not counted live
    assert 'data-down-host="laptop"' in page and 'data-down-volatile="1"' in page
    card_b = re.search(r'id="card-b@laptop"[^>]*>', page).group(0)
    assert "data-down-live" not in card_b and "data-down-host" in card_b


PROBE = """
const fs = require("fs");
const noop = () => {};
const el = () => ({ dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [] });
const document = { documentElement: el(), body: el(), querySelector: () => null, querySelectorAll: () => [],
  addEventListener: noop, createElement: el };
global.window = {}; global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
const cards = JSON.parse(process.argv[3]), now = new Date(process.argv[4]);
const rows = AO.hostDownRows(cards, now);
console.log(JSON.stringify({ rows, html: AO.hostDownHtml(rows) }));
"""


def dataset(v):
    """What `card.html` writes as the card's `data-down-*`, as the browser's `dataset` reads it."""
    d = v.get("down_host")
    if not d:
        return {"id": v["id"]}
    out = {"id": v["id"], "downHost": v["host"], "downSince": d["since"], "downWhy": d["why"]}
    out.update({"downLive": "1"} if d["live"] else {})
    out.update({"downVolatile": "1"} if d["volatile"] else {})
    return out


@pytest.mark.unit
def test_the_pages_redraw_matches_the_servers_rows(home):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the redraw is JavaScript, and nothing else runs it")
    views = [cards.view(r) for r in fleet()] + [
        cards.view(rec("d@box", "box", last="closed", link={**LINK, "since": "2026-11-30T09:05:00Z"}))
    ]
    probe = home / "hostdown_probe.js"
    probe.write_text(PROBE)
    out = subprocess.run(
        [node, str(probe), str(UI / "static" / "app.js"), json.dumps([dataset(v) for v in views]), NOW.isoformat()],
        capture_output=True,
        text=True,
        timeout=30,
        env={"TZ": "UTC", "PATH": "/usr/bin:/bin"},
    )
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["rows"] == common.host_down_rows(views, NOW)
    assert '<div class="warn" data-host="vps">⚠ <b>vps</b> unreachable — not connected' in got["html"]
    assert "Retry" not in got["html"]
