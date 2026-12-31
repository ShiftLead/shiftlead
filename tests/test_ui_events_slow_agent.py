"""TD-2500 (§4.4 *Per-session views*): the events stream keeps up with a slow host agent. The readings a step
draws from (the person inbox's waits, the home's `host` reading, the spend, the definitions) are read again
beside the step once due, never under it, and a burst of pushes is folded to each record's newest — so a
record's delta reaches a Focus page, a Sessions or Repo page's card and the Inbox's held row within moments
of the agent's push, however slowly the agent answers and however fast it pushes."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from test_ui_events_light import drawn, tracked_runs
from test_ui_waiting_wiring import member, reading

pytestmark = pytest.mark.unit

SLOW = 2.0  # each of the agent's readings the step draws from takes this long
TTL = 1.5  # and each is kept this long: shorter than a read
BOUND = 1.0  # the most a delta may trail its push by: well under one slow read
BURST, GAP = 40, 0.03  # pushes, and the time between them: faster than one slow read by far


@pytest.mark.parametrize(
    "path",
    [
        "/events?light=1&focus=g1",  # a Focus page on the record
        "/events",  # a Sessions or Repo page: the card, with the groups a mode switch moves
        "/events?light=1",  # the Inbox, whose held row re-reads when the record moves
    ],
)
def test_a_delta_reaches_every_page_promptly_while_the_agent_answers_slowly(tmp_path, monkeypatch, path):  # noqa: C901 — TD-3730
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root = str(tmp_path / "samscrape")
    g1, g2 = member("g1", root, unattended=True), member("g2", root, state="working")
    replies = {"repos": {root: reading(root)}, "doing_log": {}, "list": [g1, g2], "usage": {}}
    slow = {"inbox": {"entries": []}, "host": {}, "settings": {}, "seats": {}, "gate": {}}
    pushed_at: dict[str, float] = {}
    page_done = threading.Event()

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method in slow:
                await asyncio.sleep(SLOW)
                return slow[method]
            return replies.get(method, {})

        async def subscribe(self, omit=None, answered=None):
            if answered:
                answered()
            # the first delta reads every reading once, cold: that one is waited on
            yield {"event": "session", "session": {**g1, "tail": ["warm"]}}
            await drawn(runs, timeout=8 * SLOW)
            for i in range(BURST):
                last = i == BURST - 1
                if i % 2:
                    yield {"event": "session", "session": {**g2, "tail": [str(i)]}}
                else:  # g1 works through the burst; its last push is the Take over, which leaves it waiting
                    s = {**g1, "tail": [str(i)], "state": "working"}
                    if i == BURST - 2:
                        s = {**s, "unattended": False, "state": "needs-you"}
                        pushed_at["take"] = time.monotonic()
                    yield {"event": "session", "session": s}
                if not last:
                    await asyncio.sleep(GAP)
            await asyncio.to_thread(page_done.wait, 20)

    from shiftlead.ui import app as ui

    # kmaster's ratio on 2026-11-29, a reading kept 5 s and read in 6.9 s: each is due again by the time it is had
    monkeypatch.setattr(ui, "DEFS_TTL", TTL)
    monkeypatch.setattr(ui, "SPEND_TTL", TTL)
    runs = tracked_runs(monkeypatch)
    monkeypatch.setattr(ui, "LocalClient", Fake)
    arrived = None
    try:
        # a Sessions page open in another tab, as on the person's desk: its step is the one the agent's reads slowed;
        # the client entered, so both pages are served on one loop
        with TestClient(ui.create_app()) as c, c.websocket_connect("/events"), c.websocket_connect(path) as ws:
            end = time.monotonic() + 15 * SLOW
            while time.monotonic() < end:
                ev = json.loads(ws.receive_text())
                if ev.get("event") == "session" and ev.get("id") == "g1" and ev.get("state") == "needs-you":
                    arrived = time.monotonic()
                    if "session" in ev:
                        assert ev["session"]["unattended"] is False, "the Take over's mode"
                    break
            page_done.set()  # the subscription ends, before the sockets close: its thread waits on nothing
    finally:
        page_done.set()
    assert arrived is not None, "the Take over never reached the page"
    assert arrived - pushed_at["take"] < BOUND, f"the delta trailed its push by {arrived - pushed_at['take']:.1f}s"


def test_a_usage_push_is_redrawn_beside_the_steps_and_holds_no_delta_behind_it(tmp_path, monkeypatch):
    """A profile's usage is two reads of the agent (`usage`, `gate`): its account's chip is redrawn beside the
    steps, so a delta pushed after it reaches the page before those reads come back, and the chip follows."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root = str(tmp_path / "samscrape")
    g1 = member("g1", root, profile="grind")
    usage = {"grind": {"tool": "Claude", "account": "paul", "windows": []}}
    replies = {"repos": {root: reading(root)}, "doing_log": {}, "list": [g1], "inbox": {"entries": []}}
    pushed_at: dict[str, float] = {}
    page_done = threading.Event()

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method in ("usage", "gate"):
                await asyncio.sleep(SLOW)
                return usage if method == "usage" else {}
            return replies.get(method, {})

        async def subscribe(self, omit=None, answered=None):
            (answered or (lambda: None))()
            yield {"event": "session", "session": {**g1, "tail": ["warm"]}}
            await drawn(runs, timeout=8 * SLOW)
            yield {"event": "usage", "profile": "grind"}
            await asyncio.sleep(GAP)
            pushed_at["take"] = time.monotonic()
            yield {"event": "session", "session": {**g1, "unattended": False, "state": "needs-you"}}
            await asyncio.to_thread(page_done.wait, 20)

    from shiftlead.ui import app as ui

    runs = tracked_runs(monkeypatch)
    monkeypatch.setattr(ui, "LocalClient", Fake)
    c = TestClient(ui.create_app())
    took = chip = None
    try:
        with c.websocket_connect("/events?light=1&focus=g1") as ws:
            end = time.monotonic() + 15 * SLOW
            while time.monotonic() < end and chip is None:
                ev = json.loads(ws.receive_text())
                if ev.get("event") == "session" and ev.get("state") == "needs-you" and took is None:
                    took = time.monotonic()
                elif ev.get("event") == "usage":
                    chip = ev
            page_done.set()
    finally:
        page_done.set()
    assert took is not None and took - pushed_at["take"] < BOUND, "the delta waited on the usage reads"
    assert chip["account"] == "Claude · paul" and chip["usage"]["profiles"] == [{"name": "grind", "sessions": ["g1"]}]


def test_a_reading_that_lands_after_a_delta_redraws_the_record_it_moved(tmp_path, monkeypatch):
    """A delta on a quiet fleet draws from a reading past its time and reads it again beside the step: once that
    read lands with what moved (the record's question to the person), the record is drawn again, so a session
    that asks and then sits idle reads *waiting* on its Focus page without another push (review of PR #5230)."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root = str(tmp_path / "samscrape")
    g1 = member("g1", root)
    ask = {"id": "m-q", "from": "g1", "to": ["person"], "kind": "ask", "about": "TD-9", "text": "Shall I go on?"}
    inbox: dict = {"entries": []}
    replies = {"repos": {root: reading(root)}, "doing_log": {}, "list": [g1], "usage": {}}
    page_done = threading.Event()

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "inbox":
                return inbox
            return replies.get(method, {})

        async def subscribe(self, omit=None, answered=None):
            if answered:
                answered()
            yield {"event": "session", "session": {**g1, "tail": ["one"]}}
            await asyncio.sleep(1.5)  # quiet: every reading is past its time
            inbox["entries"] = [{**ask, "at": datetime.now(UTC).isoformat().replace("+00:00", "Z")}]
            yield {"event": "session", "session": {**g1, "tail": ["two"]}}  # drawn from the last reading
            await asyncio.to_thread(page_done.wait, 20)

    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "DEFS_TTL", 0.5)
    monkeypatch.setattr(ui, "LocalClient", Fake)
    seen = False
    try:
        with TestClient(ui.create_app()) as c, c.websocket_connect("/events?light=1&focus=g1") as ws:
            end = time.monotonic() + 6.5
            while time.monotonic() < end and not seen:
                seen = "Shall I go on?" in ws.receive_text()
            page_done.set()
    finally:
        page_done.set()
    assert seen, "the record's question never reached its Focus page"


def test_a_stop_time_stamp_reads_the_settings_beside_the_steps(tmp_path, monkeypatch):
    """A member stamped with a stop time the UI has not read yet (TD-337) has the settings read again beside the
    steps: a delta pushed after it reaches the page before that read comes back (review of PR #5230)."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root = str(tmp_path / "samscrape")
    g1, g2 = member("g1", root), member("g2", root)
    replies = {"repos": {root: reading(root)}, "doing_log": {}, "list": [g1, g2], "usage": {}, "inbox": {"entries": []}}
    pushed_at: dict[str, float] = {}
    settings_read: list[float] = []
    page_done = threading.Event()

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "settings":
                settings_read.append(time.monotonic())
                await asyncio.sleep(SLOW)
                return {}
            return replies.get(method, {})

        async def subscribe(self, omit=None, answered=None):
            if answered:
                answered()
            yield {"event": "session", "session": {**g1, "tail": ["warm"]}}
            await drawn(runs, timeout=8 * SLOW)
            yield {"event": "session", "session": {**g2, "run_until": "2099-01-01T00:00:00Z"}}
            await asyncio.sleep(GAP)
            pushed_at["take"] = time.monotonic()
            yield {"event": "session", "session": {**g1, "unattended": False, "state": "needs-you"}}
            await asyncio.to_thread(page_done.wait, 20)

    from shiftlead.ui import app as ui

    runs = tracked_runs(monkeypatch)
    monkeypatch.setattr(ui, "LocalClient", Fake)
    took = None
    try:
        with TestClient(ui.create_app()) as c, c.websocket_connect("/events?light=1&focus=g1") as ws:
            end = time.monotonic() + 15 * SLOW
            while time.monotonic() < end and took is None:
                ev = json.loads(ws.receive_text())
                if ev.get("event") == "session" and ev.get("id") == "g1" and ev.get("state") == "needs-you":
                    took = time.monotonic()
            page_done.set()
    finally:
        page_done.set()
    assert took is not None and took - pushed_at["take"] < BOUND, "the delta waited on the settings read"


def test_a_usage_push_during_the_redraws_read_is_read_again(tmp_path, monkeypatch):
    """A profile pushed again while its redraw reads `usage` and `gate`, and one first pushed then, are each read
    again by another pass: the chips draw what was pushed, never the reading taken before it (review of PR #5230)."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root = str(tmp_path / "samscrape")
    g1, g2 = member("g1", root, profile="grind"), member("g2", root, profile="seat")
    usage = {"grind": {"tool": "Claude", "account": "paul", "windows": []}}
    replies = {"repos": {root: reading(root)}, "doing_log": {}, "list": [g1, g2], "inbox": {"entries": []}}
    page_done = threading.Event()
    slow = 1.0

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method in ("usage", "gate"):
                got = dict(usage)  # what the agent holds when the read begins
                await asyncio.sleep(slow)
                return got if method == "usage" else {}
            return replies.get(method, {})

        async def subscribe(self, omit=None, answered=None):
            if answered:
                answered()
            nonlocal usage
            yield {"event": "session", "session": {**g1, "tail": ["warm"]}}
            await drawn(runs, timeout=8 * SLOW)
            yield {"event": "usage", "profile": "grind"}
            await asyncio.sleep(slow + 0.3)  # `usage` answered, `gate` still out
            usage = {
                "grind": {"tool": "Claude", "account": "heather", "windows": []},
                "seat": {"tool": "Claude", "account": "seats", "windows": []},
            }
            yield {"event": "usage", "profile": "grind"}
            yield {"event": "usage", "profile": "seat"}
            await asyncio.to_thread(page_done.wait, 20)

    from shiftlead.ui import app as ui

    runs = tracked_runs(monkeypatch)
    monkeypatch.setattr(ui, "LocalClient", Fake)
    chips: dict[str, object] = {}
    try:
        with TestClient(ui.create_app()) as c, c.websocket_connect("/events?light=1&focus=g1") as ws:
            end = time.monotonic() + 8 * slow
            while time.monotonic() < end and not ({"Claude · heather", "Claude · seats"} <= chips.keys()):
                ev = json.loads(ws.receive_text())
                if ev.get("event") == "usage":
                    chips[ev["account"]] = ev["usage"]
            page_done.set()
    finally:
        page_done.set()
    assert chips.get("Claude · heather"), f"the second push's reading never reached the page: {chips}"
    assert chips.get("Claude · seats"), f"a profile first pushed during the read was never drawn: {chips}"


def test_a_settings_only_change_read_beside_the_run_redraws_the_headers(tmp_path, monkeypatch):
    """A team's stop time set in the settings, with no member stamped and the home's marks unchanged, is read beside
    a step once the reading is due: when it lands the headers are drawn again with it, without another push (review
    of PR #5230)."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root = str(tmp_path / "samscrape")
    g1 = member("g1", root)
    settings: dict = {}
    replies = {"repos": {root: reading(root)}, "doing_log": {}, "list": [g1], "usage": {}, "inbox": {"entries": []}}
    page_done = threading.Event()

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "settings":
                got = dict(settings)
                await asyncio.sleep(0.3)
                return got
            return replies.get(method, {})

        async def subscribe(self, omit=None, answered=None):
            if answered:
                answered()
            yield {"event": "session", "session": {**g1, "tail": ["one"]}}
            await asyncio.sleep(1.5)  # quiet: every reading is past its time
            settings["teams"] = {"grind": {"until": "2099-01-01T00:00:00Z"}}
            yield {"event": "session", "session": {**g1, "tail": ["two"]}}  # drawn from the last reading
            await asyncio.to_thread(page_done.wait, 20)

    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "DEFS_TTL", 0.5)
    monkeypatch.setattr(ui, "LocalClient", Fake)
    seen = False
    try:
        with TestClient(ui.create_app()) as c, c.websocket_connect("/events") as ws:
            end = time.monotonic() + 6.5
            while time.monotonic() < end and not seen:
                ev = json.loads(ws.receive_text())
                seen = ev.get("event") == "groups" and "stops" in json.dumps(ev)
            page_done.set()
    finally:
        page_done.set()
    assert seen, "the team's stop time never reached the headers"
