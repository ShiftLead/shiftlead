"""What a fold's read and the Focus Inbox panel's wait on (design §4.5 *Page loads*, TD-3917): each RPC a request
waits for is a step of its `Server-Timing`, so what it no longer waits for is missing there."""

import asyncio
import re

import pytest
from fastapi.testclient import TestClient
from test_ui_queue_cards import _fold_world

from shiftlead.ui import timing

SID = "s1"
PANEL = f"/api/sessions/{SID}/inbox"


def _steps(r) -> set[str]:
    return set(re.findall(r"([\w.]+);dur=", r.headers["server-timing"]))


def _client(tmp_path, monkeypatch, seen: list[str], together: int = 0) -> tuple[TestClient, dict]:
    """A client over the fold's world. `together`: the reads of the inbox, the records and the repos each wait until
    that many of them are out, so a route that asks for them in turn never ends."""
    from shiftlead.ui import app as ui

    rs, mail = _fold_world(tmp_path, monkeypatch)
    root = next(iter(rs))
    rs[root].update(name="samscrape", root=root, remote="git@github.com:ShiftLead/samscrape.git")
    mail = {**mail, "from": SID, "text": "Merge #5?"}
    fleet = [{"id": SID, "name": SID, "state": "working", "repo": root}]
    out: dict = {"barrier": None, "keys": {}}

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            seen.append(method)
            if together and method in ("inbox", "list", "repos"):
                if out["barrier"] is None:
                    out["barrier"] = asyncio.Barrier(together)
                await asyncio.wait_for(out["barrier"].wait(), 5)
            if method == "inbox":
                return {"entries": [dict(mail)]}
            return {"repos": rs, "list": fleet, "host": {"name": "kmaster"}}.get(method, {})

    monkeypatch.setattr(ui, "LocalClient", Fake)
    board = ui.board_reading(rs)[0]
    ledger = [r for g in ui.ledger_for_you(rs, [], {})["groups"] for r in g["rows"]]
    out["keys"] = {"mail": mail["id"], "board": board[0]["id"], "ledger": ledger[0]["row_id"]}
    return TestClient(ui.create_app()), out


@pytest.mark.parametrize("url", ["mail", PANEL, f"{PANEL}?sent=1"])
def test_a_mail_fold_and_the_panel_ask_the_home_at_once(tmp_path, monkeypatch, url):
    c, world = _client(tmp_path, monkeypatch, [], together=3)
    r = c.get("/api/fold", params={"key": world["keys"]["mail"]}) if url == "mail" else c.get(url)
    assert r.status_code == 200, r.text


@pytest.mark.keeps_rows
def test_with_the_rows_kept_no_read_waits_for_the_repos_or_the_records(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, [])[0] as c:  # the lifespan's loop, which the keeper builds on
        world = _client(tmp_path, monkeypatch, [])[1]
        c.get("/api/fold", params={"key": world["keys"]["board"]})  # waits for the first build
        for kind, key in world["keys"].items():
            r = c.get("/api/fold", params={"key": key})
            assert r.status_code == 200, (kind, r.text)
            steps = _steps(r)
            assert "rpc_repos" not in steps, (kind, steps)
            assert "rpc_list" not in steps, (kind, steps)  # TD-3962
        for url in (PANEL, f"{PANEL}?sent=1"):
            r = c.get(url)
            assert not {"rpc_repos", "rpc_list"} & _steps(r), (url, _steps(r))
            if url == PANEL:  # the sender is still named, from the kept records
                assert r.json()["entries"][0]["from_name"] == SID, url
            # the kept names still link a reference to its repo's forge
            assert "github.com/ShiftLead/samscrape/pull/5" in r.json()["entries"][0]["lead_html"], url


def test_a_fold_and_the_panel_do_not_wait_for_a_settings_read_that_is_only_due(tmp_path, monkeypatch):
    from shiftlead.ui import app as ui

    seen: list[str] = []
    c, world = _client(tmp_path, monkeypatch, seen)
    monkeypatch.setattr(ui, "DEFS_TTL", -1)  # every request finds the read due
    key = {"key": world["keys"]["mail"]}
    assert "rpc_settings" in _steps(c.get("/api/fold", params=key))  # never read: waited for
    for r in (c.get("/api/fold", params=key), c.get(PANEL)):
        assert r.status_code == 200 and "rpc_settings" not in _steps(r), _steps(r)
    # nor do the Inbox's page (TD-4817), the Queue and a card's page (TD-4833)
    for page in ("/inbox", "/queue", "/card/nope"):
        assert "rpc_settings" not in _steps(c.get(page)), page
    assert "rpc_settings" in _steps(c.get("/spend"))  # another page waits, as before


def test_the_panels_read_keeps_its_server_timing_the_sent_cards_apart(tmp_path, monkeypatch):
    c, _ = _client(tmp_path, monkeypatch, [])
    timing.RECENT.clear()
    assert "total" in _steps(c.get(PANEL)) and "total" in _steps(c.get(f"{PANEL}?sent=1"))
    assert list(timing.RECENT) == ["/api/sessions/{sid}/inbox", "/api/sessions/{sid}/inbox?sent=1"]


def test_the_kept_records_carry_what_a_mail_entry_is_drawn_with():
    from shiftlead.ui import app as ui

    full = {"id": "s1", "name": "w", "repo": "/r", "dir": "/r/w", "team": "t", "tail": ["x" * 100], "read_when": None}
    other = {**full, "read_when": {"note": "at its next turn", "ask": "now"}}
    got = ui.mail_records([full, other])
    drawn = [{k: r[k] for k in ("id", "name", "repo", "dir", "team", "read_when")} for r in got]
    assert drawn == [
        {"id": "s1", "name": "w", "repo": "/r", "dir": "/r/w", "team": "t", "read_when": {"note": None}},
        {"id": "s1", "name": "w", "repo": "/r", "dir": "/r/w", "team": "t", "read_when": {"note": "at its next turn"}},
    ]
    assert "tail" not in got[0]
