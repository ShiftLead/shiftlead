"""TD-2849 (§4.4 *Per-session views*, TD-2500): a reading the events run draws from is read again beside the steps,
and a read that changes it redraws what was drawn from it — for the team definitions (every card, as a seat's *on
call* is drawn from them), the lanes of a team with no record and the teams' spend (the headers). Each test lets a
quiet fleet's readings fall past their time, changes what the home answers, pushes one delta that is drawn from the
last reading, and waits for the change to reach the page with no further push. The readings' times and the header
throttle are patched to 0, and the stream changes what the home answers once the page has drawn the run's first
delta — a `session` message, not merely its first message, as `/events` also carries the counts keeper's push — so no
test waits on real time (TD-3146)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_ui_waiting_wiring import member, reading
from test_ui_work_row import lanes

pytestmark = pytest.mark.unit

WAIT = 30.0  # a backstop on each wait that a passing run never reaches


def org_yml(root: str, seat: bool = False) -> str:
    """Two teams on repo `r`: `grind`, which `g1` and `g2` carry the badge of — with `g1` one of its seats when
    `seat` — and `wt`, which no record carries."""
    seats = "    seats: [{name: g1, role: auditor, trigger: asks}]\n" if seat else ""
    return (
        f"projects:\n  p:\n    repos:\n      r: {{kmaster: {root}}}\n"
        "teams:\n"
        "  grind:\n    repo: r\n    manager: {role: manager, name: m}\n"
        "    members: [{role: grinder, name: g2}]\n"
        + seats
        + "  wt:\n    repo: r\n    manager: {role: manager, name: wm}\n    members: [{role: grinder, name: wg}]\n"
    )


def stream(tmp_path, monkeypatch, *, answer: Callable[[str], object], change: Callable[[], None], path: str, seen):
    """A page on `path` over a fake home whose `call` is `answer(method)`: one delta, the page's first drawing,
    `change()`, and a second delta drawn from the last readings. True once an event the page receives satisfies `seen`.
    Every subscriber of the home runs `change()`, so it sets what it changes rather than adding to it."""
    root = str(tmp_path / "samscrape")
    g1, g2 = member("g1", root, state="closed"), member("g2", root)
    page_done = threading.Event()
    # The page drew the run's first delta: the first readings were taken and drawn. Only a `session` message says so:
    # the counts keeper's push comes on the same socket and can arrive before the run has drawn anything.
    drawn = threading.Event()

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            got = answer(method)
            if got is not None:
                return got
            return {"repos": {root: reading(root)}, "list": [g1, g2], "inbox": {"entries": []}}.get(method, {})

        async def subscribe(self, omit=None, answered=None):
            if answered:
                answered()
            yield {"event": "session", "session": {**g2, "tail": ["one"]}}
            # Changed before the first drawing, the first readings already hold the change and nothing is redrawn.
            assert await asyncio.to_thread(drawn.wait, WAIT), "the page never drew the first delta"
            change()
            yield {"event": "session", "session": {**g2, "tail": ["two"]}}  # drawn from the last reading
            await asyncio.to_thread(page_done.wait, WAIT)  # then the stream ends, and the page with it

    from shiftlead.ui import app as ui
    from shiftlead.ui import fanout

    monkeypatch.setattr(ui, "DEFS_TTL", 0)
    monkeypatch.setattr(ui, "SPEND_TTL", 0)
    monkeypatch.setattr(fanout, "HEADS_EVERY", 0)  # `fanout` imports the name: a patch on `org` changes nothing
    monkeypatch.setattr(ui, "LocalClient", Fake)
    got = False
    try:
        with TestClient(ui.create_app()) as c, c.websocket_connect(path) as ws:
            with contextlib.suppress(WebSocketDisconnect):
                while not got:
                    ev = json.loads(ws.receive_text())
                    got = seen(ev)
                    if ev.get("event") == "session":
                        drawn.set()
            page_done.set()
    finally:
        drawn.set()
        page_done.set()
    return got


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(h))
    (h / "hosts.yml").write_text("local:\n  name: kmaster\n  local: true\n")
    (h / "org.yml").write_text(org_yml(str(tmp_path / "samscrape")))
    return h


def test_a_definition_read_beside_the_run_redraws_the_cards(tmp_path, monkeypatch, home):
    """A closed record the definitions come to name as its team's seat reads *on call* (§4.5 *The card's anatomy*,
    TD-097): when the definitions are read again beside a step and land with the seat, its card is drawn again,
    though no delta of its own came — a definition draws cards as well as headers (`Readings.defs`' `moved`)."""

    def change() -> None:
        (home / "org.yml").write_text(org_yml(str(tmp_path / "samscrape"), seat=True))

    def seen(ev: dict) -> bool:
        return ev.get("event") == "session" and ev.get("id") == "g1" and "on call" in json.dumps(ev)

    assert stream(tmp_path, monkeypatch, answer=lambda m: None, change=change, path="/events", seen=seen), (
        "the seat's card never read on call"
    )


def test_the_lanes_read_beside_the_run_redraw_the_headers(tmp_path, monkeypatch, home):
    """What the lanes of a team no record carries hold (§4.5a team card **work waiting** note, TD-781), read again
    beside a step: when the read lands with entries the last did not hold, the headers are drawn again with them
    (`Readings.team_lanes`' `value`)."""
    from shiftlead import teamrun

    held: list[str] = []
    monkeypatch.setattr(teamrun, "lanes", lambda call, org, name, host: lanes(*held))

    def seen(ev: dict) -> bool:
        return ev.get("event") == "groups" and "its lanes hold 2 entries" in json.dumps(ev)

    change = lambda: held.__setitem__(slice(None), ["TD-119", "TD-120"])  # noqa: E731
    assert stream(tmp_path, monkeypatch, answer=lambda m: None, change=change, path="/events", seen=seen), (
        "the lanes' entries never reached the headers"
    )


def test_the_spend_read_beside_the_run_redraws_the_headers(tmp_path, monkeypatch, home):
    """Today's spend of a team (§4.5a *team card: spend*, TD-832), read again beside a step: when the home's `seats`
    reading lands with a figure the last did not have, the headers are drawn again with it (`Readings.team_spend`'s
    `value`)."""
    teams: list[dict] = []

    def answer(method: str) -> object:
        return {"teams": list(teams)} if method == "seats" else None

    def seen(ev: dict) -> bool:
        return ev.get("event") == "groups" and "spendfig" in json.dumps(ev)

    change = lambda: teams.__setitem__(slice(None), [{"team": "grind", "turns": 3, "figure": 1.5, "week": 2.0}])  # noqa: E731
    assert stream(tmp_path, monkeypatch, answer=answer, change=change, path="/events", seen=seen), (
        "the team's spend never reached the headers"
    )
