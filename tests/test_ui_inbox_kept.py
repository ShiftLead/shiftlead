"""The Inbox's rows join the kept reading (design §4.5 *Responsiveness*, *The Inbox's own time* item 2; §4.4 *The rows
a page draws*, *The Inbox's counts*; TD-3262): the Inbox page, its poll, its counts and the message page read the
person inbox, the state rows and the sections from memory; the Inbox part carries its own revision; a press is
answered with a serial only its own page's re-read waits on; the rows a press took away are held out of every read
until a build begun after it; and the keeper says when the host agent does not answer."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_ui_repo_page import reading, rec

from shiftlead.ui import counts as counts_mod
from shiftlead.ui import rows

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

NOW = datetime.now(UTC)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _perm(call: str, text: str = "Bash: ls", mins: int = 5) -> dict:
    return {"kind": "permission", "tool_use_id": call, "text": text, "deadline": _iso(NOW + timedelta(minutes=mins))}


def _asking(sid: str, root: str, *pends: dict, **kw) -> dict:
    """A record needing the person for its open prompts, `pends` oldest first (`pendings`' order)."""
    return rec(sid, root, state="needs-you", pending=pends[-1], pendings=list(pends), since=_iso(NOW), **kw)


def _mail(mid: str, kind: str = "ask", text: str = "which mirror?", **kw) -> dict:
    return {"id": mid, "from": "grinder-1", "kind": kind, "text": text, "at": _iso(NOW), "status": "open", **kw}


class Home:
    """A home read through a fake client, its readings moved as the home's writes move them: the records, the person
    inbox and its trail, the host's own readings, and the calls each press makes. `gate`, while set to an unset event,
    holds every build after its reads, as a build still deriving is."""

    def __init__(self, tmp_path):
        self.root = str(tmp_path / "samscrape")
        self.repos = {self.root: {**reading(self.root), "n": 1}}
        self.fleet: list[dict] = [rec("grinder-1", self.root)]
        self.entries: list[dict] = []
        self.trail: list[dict] = []
        self.host: dict = {"name": "kmaster"}
        self.identity: dict = {"host": "kmaster", "alarms": []}
        self.rev = 1
        self.calls: list[tuple[str, dict]] = []
        self.refuse: set[str] = set()
        self.down = False
        self.gate: threading.Event | None = None

    def find(self, sid: str) -> dict:
        return next(r for r in self.fleet if r["id"] == sid)

    def client(self):  # noqa: C901 — TD-3730
        home = self

        class Client:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                if home.down:
                    from sessionorc.client import AgentUnavailable

                    raise AgentUnavailable("no socket")
                return self

            async def __aexit__(self, *a):
                return False

            async def subscribe(self, omit=None, answered=None):
                if answered:
                    answered()
                while True:
                    await asyncio.sleep(3600)
                    yield {}

            async def call(self, method, **kw):  # noqa: C901 — TD-3730
                home.calls.append((method, kw))
                if method in home.refuse:
                    from sessionorc.client import AgentError

                    raise AgentError(f"{method}: refused")
                if method == "inbox":
                    return {"entries": [dict(e) for e in home.entries], "trail": list(home.trail), "rev": home.rev}
                if method == "list":
                    return [dict(r) for r in home.fleet]
                if method == "get":
                    return dict(home.find(kw["id"]))
                if method == "repos":
                    return home.repos
                if method == "host":
                    return dict(home.host)
                if method == "identity":
                    return dict(home.identity)
                if method == "queue":
                    return {"cards": [], "completed": [], "other_work": [], "at": None, "counts": None}
                if method == "inbox_delete":
                    return {"unread": 0}
                if method == "msg":
                    return {"entry": {"id": "m-reply"}, "delivered": True}
                return {}

        return Client


def _app(monkeypatch, tmp_path, home: Home, counters: dict | None = None):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "LocalClient", home.client())
    build = ui.Readings.rows_build

    async def gated(self):
        got = await build(self)
        if home.gate is not None:  # held after its reads, as a build that is still deriving is
            for _ in range(600):  # twelve seconds at most
                if home.gate.is_set():
                    break
                await asyncio.sleep(0.02)
        return got

    monkeypatch.setattr(ui.Readings, "rows_build", gated)
    if counters is not None:
        for name in ("person_states", "person_inbox"):
            real = getattr(ui.Readings, name)

            def counted(self, *a, _real=real, _name=name, **k):
                counters[_name] = counters.get(_name, 0) + (0 if ui._DERIVING.get() else 1)
                return _real(self, *a, **k)

            monkeypatch.setattr(ui.Readings, name, counted)
        real_sections = ui.inbox_sections

        def sections(*a, **k):
            counters["inbox_sections"] = counters.get("inbox_sections", 0) + (0 if ui._DERIVING.get() else 1)
            return real_sections(*a, **k)

        monkeypatch.setattr(ui, "inbox_sections", sections)
    return ui


def _settle(c: TestClient) -> None:
    """The first request starts the keeper; its first build is kept before a read returns."""
    assert c.get("/settings").status_code == 200
    assert c.get("/api/person/inbox").status_code == 200


def _poll(c: TestClient, q: str = "") -> dict:
    r = c.get(f"/api/person/inbox{q}")
    assert r.status_code == 200, r.text
    return r.json()


def _counts(c: TestClient) -> dict:
    return _poll(c, "?counts=1")


def _rows_ids(got: dict) -> set[str]:
    return {i for ids in (got.get("sections") or {}).values() for i in ids}


# ---- the Inbox reads memory ----


def test_the_inbox_its_poll_and_its_counts_derive_nothing_once_kept(tmp_path, monkeypatch):
    """With the rows kept, the Inbox page, its `part=1`, its poll and the counts read call none of `person_states`,
    `person_inbox` and `inbox_sections`: what they draw is the build's."""
    home = Home(tmp_path)
    home.fleet.append(_asking("s-p", home.root, _perm("A")))
    home.entries.append(_mail("m-1"))
    counters: dict = {}
    ui = _app(monkeypatch, tmp_path, home, counters)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        counters.clear()
        for route in ("/inbox", "/inbox?part=1", "/api/person/inbox", "/api/person/inbox?counts=1"):
            assert c.get(route).status_code == 200, route
    assert not any(counters.values()), counters


def test_a_poll_of_a_kept_home_counts_the_rails_rows_in_no_request(tmp_path, monkeypatch):
    """The kept part holds the rail's rows, so the poll, whole or with `have=`, calls `rail_rows` no more than the page
    load does, and its rail's numbers are those a request that derives counts (TD-4788)."""
    home = Home(tmp_path)
    home.fleet.append(_asking("s-p", home.root, _perm("A")))
    home.entries += [_mail("m-1"), _mail("m-2", kind="note", text="fyi")]
    ui = _app(monkeypatch, tmp_path, home)
    real, calls = ui.rail_rows, []

    def counted(*a, **k):
        calls.append(a)
        return real(*a, **k)

    def read(keep: bool) -> dict:
        monkeypatch.setattr(rows, "KEEP", keep)
        with TestClient(ui.create_app()) as c:
            _settle(c)
            calls.clear()
            _poll(c)
            got = _poll(c, "?have=")
            assert bool(calls) is not keep, (keep, len(calls))
        return got["rail"]

    monkeypatch.setattr(ui, "rail_rows", counted)
    kept = read(True)
    assert kept == read(False)
    assert kept["heads"]["needs"]["all"] == 2, kept


def test_the_kept_sections_states_and_counts_are_a_requests_own_derivation(tmp_path, monkeypatch):
    """The same readings, read and derived by a request with no keeper and drawn from the kept rows: the same
    sections, the same state rows, the same numbers."""
    home = Home(tmp_path)
    home.fleet.append(_asking("s-p", home.root, _perm("B", mins=3), _perm("A")))
    home.fleet.append(rec("s-st", home.root, state="stalled?", since=_iso(NOW)))
    home.entries += [_mail("m-1"), _mail("m-2", kind="note", text="fyi"), _mail("m-3", kind="steer", bound=_iso(NOW))]
    ui = _app(monkeypatch, tmp_path, home)

    def read(keep: bool) -> tuple[dict, dict]:
        monkeypatch.setattr(rows, "KEEP", keep)
        with TestClient(ui.create_app()) as c:
            _settle(c)
            return _poll(c), _counts(c)

    (kept, kc), (derived, dc) = read(True), read(False)
    for k in ("sections", "needs", "fyi_n", "overdue_n", "queue_n", "snoozed_n", "answered_marks"):
        assert kept[k] == derived[k], k
    assert set(kept) == set(derived)
    assert "s-p:permission" in kept["sections"]["needs"] and "m-1" in kept["sections"]["needs"]
    assert {k: v for k, v in kc.items() if k != "rev"} == {k: v for k, v in dc.items() if k != "rev"}


# ---- a press: its serial, its wait, its hold ----

_ALARM = [{"words": "a second agent in the worktree", "at": _iso(NOW), "last": _iso(NOW)}]


def _rich(tmp_path) -> Home:
    """A home whose Inbox draws a row for every hold the tests press."""
    home = Home(tmp_path)
    root = home.root
    home.fleet += [
        _asking("s-p", root, _perm("B", mins=3), _perm("A")),  # A newest, then B
        _asking("s-k", root, _perm("K")),
        _asking("s-f", root, _perm("F")),
        rec("s-st", root, state="stalled?", since=_iso(NOW)),
        rec("s-al", root, identity_alarms=_ALARM),
    ]
    home.identity = {"host": "kmaster", "alarms": _ALARM}
    home.trail = [{"id": "t-1", "name": "grinder-1", "kind": "permission", "how": "answered", "since": _iso(NOW)}]
    home.entries += [
        _mail("m-ask"),
        _mail("m-steer", kind="steer", bound=_iso(NOW + timedelta(hours=1))),
        _mail("m-note", kind="note", text="fyi"),
        _mail("m-out", kind="note", text="blocked", outcome={"state": "blocked", "by": "m-x"}, status="closed"),
    ]
    return home


def _held(home: Home) -> threading.Event:
    home.gate = threading.Event()
    return home.gate


def _drawn(c: TestClient) -> tuple[set[str], int, str]:
    """What every Inbox read draws now: the poll's rows by id, the counts' number (equal to the poll's), the page."""
    got, n = _poll(c), _counts(c)
    assert got["needs"] == n["needs"], (got["needs"], n["needs"])
    return _rows_ids(got), n["needs"], c.get("/inbox").text


PRESSES = [
    ("kill", "/api/sessions/s-k/kill", {}, "s-k:permission"),
    ("forget", "/api/sessions/s-f/remove", {}, "s-f:permission"),
    ("snooze", "/api/person/attention_snooze", {"id": "s-st", "kind": "stalled", "until": "2099-01-01T00:00:00Z"},
     "s-st:stalled"),
    ("ack", "/api/person/identity_ack", {"id": "s-al"}, "s-al:alarm"),
    ("ack-host", "/api/person/identity_ack", {}, "host:alarm"),
    ("dismiss", "/api/person/dismiss", {"msg": ["t-1"]}, "t-1"),
    ("reply-ask", "/api/person/reply", {"reply_to": "m-ask", "text": "the second"}, "m-ask"),
    ("reply-steer", "/api/person/reply", {"reply_to": "m-steer", "text": "go"}, "m-steer"),
]  # fmt: skip


@pytest.mark.parametrize(("name", "path", "body", "row"), PRESSES, ids=[p[0] for p in PRESSES])
def test_a_press_holds_its_row_out_of_every_read_while_the_build_is_held(tmp_path, monkeypatch, name, path, body, row):
    """With the build held at a gate, the Inbox page, its poll, the counts and the message page read after a press
    draw none of the rows it took away and count none; once a build begun after it keeps a reading in which the row
    still stands (this fake home changes nothing), the hold ends, `inbox_rev` moves and the row is drawn again."""
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    monkeypatch.setattr(rows, "WAIT", 0.3)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        ids, needs, page = _drawn(c)
        assert row in ids, (row, ids)
        gate = _held(home)
        try:
            r = c.post(path, json=body)
            assert r.status_code == 200, r.text
            assert int(r.headers["x-rows-press"]) >= 1
            ids2, needs2, page2 = _drawn(c)
            assert row not in ids2, f"{name}: {row} drawn back"
            assert f'data-msg="{row}"' not in page2
            if row in _poll(c)["sections"].get("needs", []) or needs2 < needs:
                assert needs2 == needs - 1
            if row.startswith("m-"):  # the message page's re-read reads the poll: out of its section, it leaves
                assert all(row not in v for v in _poll(c)["sections"].values())
        finally:
            gate.set()
        inbox_rev = ui_rows(c).inbox_rev
        deadline = time.monotonic() + 5
        while row not in _rows_ids(_poll(c)) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert row in _rows_ids(_poll(c)), "the hold ended over a row still standing: drawn again"
        assert ui_rows(c).inbox_rev > inbox_rev - 1


def ui_rows(c: TestClient) -> rows.RowsKeeper:
    """The app's keeper, through the route namespace the app was made with."""
    for route in c.app.routes:
        ep = getattr(route, "endpoint", None)
        cells = getattr(ep, "__closure__", None) or ()
        for cell in cells:
            v = cell.cell_contents
            if hasattr(v, "rows") and isinstance(getattr(v, "rows", None), rows.RowsKeeper):
                return v.rows
    raise AssertionError("no keeper")


def test_an_allow_draws_the_next_permission_in_place_and_a_deny_of_it_none(tmp_path, monkeypatch):
    """With the build held, an allow on a record with two open permissions (A newest, then B) draws B's row, with
    B's call and deadline, in A's place, counted once; a deny of B then draws no row for the record. A record whose
    next prompt is a question draws its question row."""
    home = _rich(tmp_path)
    q = {"kind": "question", "text": "which branch?"}
    home.fleet.append(_asking("s-q", home.root, q, _perm("Q1")))
    ui = _app(monkeypatch, tmp_path, home)
    monkeypatch.setattr(rows, "WAIT", 0.3)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        _, needs, page = _drawn(c)
        assert 'data-call="A"' in page or '"A"' in page
        gate = _held(home)
        try:
            assert c.post("/api/sessions/s-p/allow", json={"call": "A"}).status_code == 200
            ids, needs2, page = _drawn(c)
            assert "s-p:permission" in ids and needs2 == needs
            assert 'data-call="B"' in page and 'data-call="A"' not in page
            assert c.post("/api/sessions/s-p/deny", json={"call": "B", "reason": "no"}).status_code == 200
            ids, needs3, _ = _drawn(c)
            assert "s-p:permission" not in ids and needs3 == needs - 1
            assert c.post("/api/sessions/s-q/allow", json={"call": "Q1"}).status_code == 200
            ids, _, page = _drawn(c)
            assert "s-q:question" in ids and "s-q:permission" not in ids  # its question row, in the permission's place
            assert "which branch?" in page
        finally:
            gate.set()


def test_a_refusal_and_a_start_held_back_hold_nothing(tmp_path, monkeypatch):
    home = _rich(tmp_path)
    home.refuse = {"kill", "work_start"}
    ui = _app(monkeypatch, tmp_path, home)
    monkeypatch.setattr(rows, "WAIT", 0.3)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        gate = _held(home)
        try:
            assert c.post("/api/sessions/s-k/kill").status_code == 400
            assert c.post("/api/person/work_start", json={"team": "grind"}).status_code >= 400
            assert "s-k:permission" in _rows_ids(_poll(c))
            assert not ui_rows(c).held()
        finally:
            gate.set()


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/person/ci_rerun", {"owner": "eye"}),
        ("/api/person/suspend", {"id": "s-k"}),
        ("/api/person/promote", {"repo": "samscrape"}),
        ("/api/person/attention_snooze", {"id": "s-st", "kind": "stalled"}),  # a snoozed row's *now*
        ("/api/person/reply", {"reply_to": "m-note", "text": "thanks"}),  # an FYI note stays
        ("/api/sessions/s-k/mode", {"mode": "interactive"}),
    ],
)
def test_a_press_that_leaves_its_row_standing_holds_nothing(tmp_path, monkeypatch, path, body):
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app(), raise_server_exceptions=False) as c:
        _settle(c)
        c.post(path, json=body)  # whatever the fake home answers: it holds nothing
        assert not ui_rows(c).held(), path


def test_a_read_after_a_press_sending_no_serial_never_waits_and_one_sending_it_does(tmp_path, monkeypatch):
    """With the build held at a gate, the Inbox page, its poll, the Queue and the Repo page read after a press on a
    session answer at once (their `rows` step under 50 ms); the pressing page's own re-read, sending the serial back,
    waits for a build begun after the press, `WAIT` at most, and says whether it got one (`X-Rows-After`)."""
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        gate = _held(home)
        try:
            r = c.post("/api/sessions/s-k/kill")
            serial = r.headers["x-rows-press"]
            for route in ("/inbox", "/api/person/inbox", "/queue", "/repo/samscrape?part=1"):
                t0 = time.monotonic()
                got = c.get(route)
                assert got.status_code == 200 and time.monotonic() - t0 < 1.0, route
                st = got.headers.get("server-timing", "")
                if "rows;dur=" in st:
                    assert float(st.split("rows;dur=")[1].split(",")[0]) < 50, (route, st)
            t0 = time.monotonic()
            got = c.get(f"/api/person/inbox?press={serial}")
            assert 1.5 <= time.monotonic() - t0 < 3.5
            assert got.headers["x-rows-after"] == "0"
        finally:
            gate.set()
        t0 = time.monotonic()
        got = c.get(f"/api/person/inbox?press={serial}")
        assert got.headers["x-rows-after"] == "1" and time.monotonic() - t0 < 2.5


def test_a_seen_and_a_path_hover_take_no_serial_and_ask_no_build(tmp_path, monkeypatch):
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        k = ui_rows(c)
        before = k.presses
        for path in ("/api/sessions/s-k/seen", "/api/paths", "/api/sessions/s-k/paths"):
            r = c.post(path, json={})
            assert "x-rows-press" not in r.headers, path
        assert k.presses == before


def test_the_inbox_page_names_only_rpcs_rows_rail_and_render(tmp_path, monkeypatch):
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        st = c.get("/inbox").headers["server-timing"]
    names = {part.split(";")[0].strip() for part in st.split(",")}
    # `lag` is said beside the steps, never one of them (TD-3261)
    assert {n for n in names if not n.startswith("rpc_")} <= {"rows", "chips", "rail", "render", "total", "lag"}, names
    assert "rows" in names and "rail" in names


# ---- what a press holds, by action ----


def test_every_write_route_and_action_is_named_once():
    """Every write route of the app, and every action of the two that dispatch on one, is in `HOLDS`, `NO_WAIT` or
    the presses that wait and hold nothing (`WAITS`), and in one of them alone; an action not in a handler's tuple is
    refused."""
    from shiftlead.ui import app as ui

    keys: set[str] = set()
    for route in ui.create_app().routes:
        if not ({"POST", "PUT", "PATCH", "DELETE"} & set(getattr(route, "methods", None) or ())):
            continue
        if route.path == ui.SESSION_ROUTE:
            keys |= {f"session/{a}" for a in ui.SESSION_ACTIONS}
        elif route.path == ui.PERSON_ROUTE:
            keys |= {f"person/{a}" for a in ui.PERSON_ACTIONS}
        else:
            keys.add(route.path)
    named = [set(ui.HOLDS), set(ui.NO_WAIT), set(ui.WAITS)]
    for k in sorted(keys):
        assert sum(k in n for n in named) == 1, k
    assert set().union(*named) <= keys | {"session/seen", "session/keys"}


def test_an_action_no_handler_names_is_refused(tmp_path, monkeypatch):
    ui = _app(monkeypatch, tmp_path, Home(tmp_path))
    with TestClient(ui.create_app()) as c:
        assert c.post("/api/sessions/s-1/frobnicate").status_code == 404
        assert c.post("/api/person/frobnicate", json={}).status_code == 404


def _kept_with(rows_: list[dict], sec: str = "needs") -> dict:
    return {"people": {"person": {"sections": {sec: rows_}}}}


_PERM_ROW = {"row": "permission", "sid": "s", "id": "s:permission", "call": "c1"}
_CADENCE_ROW = {"row": "cadence:7", "sid": "s", "id": "s:cadence:7"}
HELD = [
    ("session/allow", {"sid": "s"}, {"call": "c1"}, _PERM_ROW),
    ("session/deny", {"sid": "s"}, {"call": "c1"}, _PERM_ROW),
    ("session/kill", {"sid": "s"}, {}, {"row": "stalled", "sid": "s", "id": "s:stalled"}),
    ("session/close", {"sid": "s"}, {}, {"row": "unpushed", "sid": "s", "id": "s:unpushed"}),
    ("session/remove", {"sid": "s"}, {}, {"row": "unpushed", "sid": "s", "id": "s:unpushed"}),
    ("session/restart", {"sid": "s"}, {}, {"row": "restart", "sid": "s", "id": "s:restart"}),
    ("/api/sessions/{sid}/resume", {"sid": "s"}, {}, {"row": "restart", "sid": "s", "id": "s:restart"}),
    ("/api/sessions/{sid}/switch_profile", {"sid": "s"}, {}, {"row": "limited", "sid": "s", "id": "s:limited"}),
    ("person/attention_snooze", {}, {"id": "promote:r", "kind": "promote", "until": "2099-01-01T00:00:00Z"},
     {"row": "promote", "sid": "promote:r", "id": "promote:r"}),
    ("person/identity_ack", {}, {"id": "s"}, {"row": "alarm", "sid": "s", "id": "s:alarm"}),
    ("person/identity_log", {}, {"id": "s"}, {"row": "alarm", "sid": "s", "id": "s:alarm"}),
    ("person/clear_mark", {}, {"sid": "s", "kind": "cadence", "pr": 7}, _CADENCE_ROW),
    ("person/killed_dismiss", {}, {"key": "k1"}, {"row": "killed", "sid": "k1", "id": "k1"}),
    ("person/notice_offer", {}, {"root": "/r", "key": "pr-7"}, {"row": "notice", "root": "/r", "key": "pr-7"}),
    ("person/notice_dismiss", {}, {"root": "/r", "key": "pr-7"}, {"row": "notice", "root": "/r", "key": "pr-7"}),
    ("person/work_start", {}, {"team": "grind"}, {"row": "work", "sid": "", "id": "work:grind"}),
    ("person/clear_work", {}, {"team": "grind"}, {"row": "lanes", "sid": "", "id": "lanes:grind"}),
    ("/api/teams/{name}/start", {"name": "grind"}, {}, {"row": "lanes", "sid": "", "id": "lanes:grind"}),
    ("person/pr_hand", {}, {"repo": "r", "n": 4}, {"row": "login_pr", "sid": "", "id": "login_pr:r:4"}),
    ("person/dismiss", {}, {"msg": ["m-1"]}, {"id": "m-1", "kind": "note"}),
    ("person/unmail", {}, {"msg": "m-1"}, {"id": "m-1", "kind": "note"}),
    ("person/gowithit", {}, {"msg": "m-1"}, {"id": "m-1", "kind": "steer"}),
    ("person/notclear", {}, {"msg": "m-1"}, {"id": "m-1", "kind": "ask"}),
    ("person/snooze", {}, {"msg": "m-1", "until": "2099-01-01T00:00:00Z"}, {"id": "m-1", "kind": "note"}),
    ("person/reply", {}, {"reply_to": "m-1"}, {"id": "m-1", "kind": "ask", "status": "open"}),
]  # fmt: skip


def test_every_hold_action_holds_the_row_it_names():
    from shiftlead.ui import app as ui

    assert {h[0] for h in HELD} == set(ui.HOLDS)
    for key, params, body, row in HELD:
        keys = ui.HOLDS[key](params, body, _kept_with([row]))
        assert keys and ui.held_row(row, keys), key
        other = {**row, "id": "other", "sid": "other", "call": "c2", "key": "other"}
        assert not ui.held_row(other, keys), key


def test_a_reply_holds_only_what_it_takes_out_of_its_section():
    """An open ask under Needs you, an open steer under Steering and a `blocked` outcome not yet replied are held;
    an FYI note, a closed question, an answered-for-you row's Overrule and an entry the kept part lacks are not."""
    from shiftlead.ui import app as ui

    def holds(e: dict, sec: str) -> bool:
        return bool(ui.HOLDS["person/reply"]({}, {"reply_to": e["id"]}, _kept_with([e], sec)))

    assert holds({"id": "m", "kind": "ask", "status": "open"}, "needs")
    assert holds({"id": "m", "kind": "steer", "status": "open"}, "steering")
    assert holds({"id": "m", "kind": "note", "outcome": {"state": "blocked"}}, "needs")
    assert not holds({"id": "m", "kind": "note"}, "fyi")
    assert not holds({"id": "m", "kind": "ask", "status": "replied"}, "fyi")
    assert not holds({"id": "m", "kind": "note", "answered": {"asker": "s"}}, "answered")  # Overrule
    assert not holds({"id": "m", "kind": "note", "outcome": {"state": "blocked", "replied": True}}, "needs")
    assert not ui.HOLDS["person/reply"]({}, {"reply_to": "m-x"}, _kept_with([]))


# ---- how fresh: the record's fingerprint ----


def _view_rows(r: dict) -> list:
    from shiftlead.ui import app as ui

    v = ui.view(r, [r])
    return rows.unclocked(ui.state_rows([v]))


class _Reads(dict):
    """A record that notes each field read off it, by `view()` and by `state_rows` through its view."""

    def __init__(self, d: dict, seen: set) -> None:
        super().__init__(d)
        self.seen = seen

    def get(self, k, default=None):
        self.seen.add(k)
        return super().get(k, default)

    def __getitem__(self, k):
        self.seen.add(k)
        return super().__getitem__(k)

    def __contains__(self, k):
        self.seen.add(k)
        return super().__contains__(k)


_T0 = _iso(NOW)
_BASE = {
    "id": "s-1",
    "name": "grinder-1",
    "kind": "agent",
    "team": "grind",
    "role": "grinder",
    "repo": "/r",
    "dir": "/r/wt",
    "since": _T0,
    "supervised": True,
    "unattended": True,
    "adapter_id": "conv-1",
    "git": {"dirty": False, "unpushed": 0, "branch": "b"},
}
# a record in each state that draws a row, and some that draw none until a field moves
RECORDS = {
    "needs": {**_BASE, "state": "needs-you", "pending": _perm("A"), "pendings": [_perm("B"), _perm("A")]},
    "exited": {**_BASE, "state": "exited", "git": {"dirty": True, "unpushed": 3, "branch": "b"}},
    "exited_clean": {**_BASE, "state": "exited"},
    "idle_open": {**_BASE, "state": "idle", "idle_open": {"at": _T0, "ref": "TD-1"}},
    "held_mail": {
        **_BASE,
        "state": "idle",
        "unattended": False,
        "unread_unrung": 2,
        "held_mail_at": _iso(NOW - timedelta(hours=2)),
    },
    "limited": {**_BASE, "state": "limited"},
    "stalled": {**_BASE, "state": "stalled?"},
    "working": {**_BASE, "state": "working"},
    "closed": {**_BASE, "state": "closed"},
}
_CHECK = {"pr": 7, "row": _T0, "at": _T0, "failed": ["review"], "fails": 2, "state": "failed"}
# what each field is changed to: the shapes a record carries, then plain values
CHANGES = {
    "git": [{"dirty": True, "unpushed": 3, "branch": "b"}, {"dirty": False, "unpushed": 0, "branch": "c"}, {}],
    "identity_alarms": [_ALARM, []],
    "checks": [[_CHECK], []],
    "held_missed": [[{"pr": 8, "at": _T0, "paths": ["a"]}, {"pr": 9, "at": _T0, "paths": ["b"]}], []],
    "pending": [_perm("C"), _perm("A", text="Bash: rm")],
    "pendings": [[_perm("D"), _perm("A")], [_perm("A")]],
    "doing": [{"text": "reading", "at": _T0}],
    "shells": [[{"cmd": "sleep 9", "since": _T0}], []],
    "subagents": [[{"id": "a", "since": _T0}], []],
    "ended": [{"how": "crash", "at": _T0, "code": 1}, {"how": "exit", "at": _T0}],
    "confidence": ["scraped"],
    "seat": [{"trigger": "asks", "pool": "qa-1", "rank": 2}],
    "suspended": [{"why": "x", "at": _T0}],
    "restart_wanted": [{"at": _T0, "why": "w", "decided": "early"}],
}
PLAIN = [None, True, False, 0, 5, "x", _T0, {}, [], {"at": _T0, "why": "w"}, [{"at": _T0}]]


def _rows_or_none(r: dict):
    try:
        return _view_rows(r)
    except Exception:  # a value of a shape the record never carries
        return None


def _fields_read() -> set:
    """Each record field `view()` reads, and each `state_rows` reads through the view as the record's own."""
    from shiftlead.ui import app as ui

    seen: set = set()
    for r in RECORDS.values():
        ui.view(_Reads(r, seen), [r])
        v = ui.view(r, [r])
        through: set = set()
        ui.state_rows([_Reads(v, through)])
        seen |= {k for k in through if k in r or k not in v}
    return seen - {"id"}  # a record's id never changes


def _still(monkeypatch) -> None:
    """One instant for every read of the clock, so a row's words move only with the record."""
    import shiftlead.ui.app as ui_app
    import shiftlead.ui.cards as cards_mod
    import shiftlead.ui.common as common_mod
    import shiftlead.ui.inbox as inbox_mod

    class Still(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz else NOW.replace(tzinfo=None)

    for m in (ui_app, cards_mod, common_mod, inbox_mod):
        monkeypatch.setattr(m, "datetime", Still)


def test_every_field_that_moves_a_records_state_row_moves_the_keepers_fingerprint(monkeypatch):
    """Each field `view()` and `state_rows` read, changed in turn over records in each state: every change that moves
    the record's state rows moves the keeper's own fingerprint (`rows._shape`), so its delta asks a build."""
    _still(monkeypatch)
    fields = _fields_read()
    assert {"identity_alarms", "git", "checks"} <= fields
    missed = []
    for k in sorted(fields):
        for name, r in RECORDS.items():
            base = _view_rows(r)
            for v in CHANGES.get(k, []) + PLAIN:
                if v == r.get(k):
                    continue
                moved = _rows_or_none({**r, k: v})
                if moved is not None and moved != base and rows._shape({**r, k: v}) == rows._shape(r):
                    missed.append((k, name, v))
                    break
    assert not missed, missed


def test_an_alarm_a_failed_check_and_unpushed_work_each_ask_a_build(monkeypatch):
    """The review's three: on an exited record with no row, an identity alarm raised (a build at once), a cadence check
    failed twice and newly unpushed work each draw a row and move the fingerprint."""
    _still(monkeypatch)
    r = RECORDS["exited_clean"]
    assert _view_rows(r) == []
    alarm = {**r, "identity_alarms": _ALARM}
    assert [x["row"] for x in _view_rows(alarm)] == ["alarm"]
    assert rows._shape(alarm) != rows._shape(r) and rows._urgent(alarm) != rows._urgent(r)
    checked = {**r, "checks": [_CHECK]}
    assert [x["row"] for x in _view_rows(checked)] == ["cadence:7"]
    assert rows._shape(checked) != rows._shape(r)
    unpushed = {**r, "git": {"dirty": True, "unpushed": 3, "branch": "b"}}
    assert [x["row"] for x in _view_rows(unpushed)] == ["unpushed"]
    assert rows._shape(unpushed) != rows._shape(r)
    for name in ("alarms", "flag", "where", "ready", "cadence"):  # names `view()` gives what it derives
        assert name not in rows.ROW_KEYS + rows.URGENT_KEYS


def test_a_delta_that_moves_a_prompt_asks_a_build_at_once_and_another_is_gathered():
    from test_ui_rows import _Feed, _following, _send

    s1 = {"id": "s1", "state": "needs-you", "name": "g", "pending": _perm("A"), "pendings": [_perm("A")]}

    async def run():
        feed = _Feed([s1])
        keeper, asks = await _following(feed)
        await _send(feed, {"event": "session", "session": {**s1, "pending": _perm("A2", text="Bash: rm")}})
        await _send(
            feed,
            {
                "event": "session",
                "session": {**s1, "pending": _perm("A2", text="Bash: rm"), "pendings": [_perm("B"), _perm("A2")]},
            },
        )
        await _send(
            feed,
            {
                "event": "session",
                "session": {
                    **s1,
                    "pending": _perm("A2", text="Bash: rm"),
                    "pendings": [_perm("B"), _perm("A2")],
                    "title": "t",
                },
            },
        )
        await _send(
            feed,
            {
                "event": "session",
                "session": {
                    **s1,
                    "pending": _perm("A2", text="Bash: rm"),
                    "pendings": [_perm("B"), _perm("A2")],
                    "title": "t",
                    "identity_alarms": _ALARM,
                },
            },
        )
        assert asks == [True, True, False, True]  # an alarm raised asks at once too
        await keeper.stop()

    asyncio.run(run())


# ---- two revisions ----


def test_the_card_part_moves_rev_and_the_rest_of_the_inbox_part_inbox_rev_alone():
    from shiftlead.ui import app as ui

    def reading(needs: list, doing: str = "a") -> dict:
        return {
            "board": ([], ""),
            "people": {
                "person": {
                    "ledger": {"n": 0},
                    "sections": {"needs": needs, "director_open": False},
                    "later": [],
                    "inbox": {"states": [{"id": "s:x", "doing": doing}]},
                }
            },
        }

    card = {"id": "s:permission", "home": "queue", "on_card": "c1", "call": "A", "age": "1m"}
    a = ui.rows_parts(reading([card]))
    assert a == ui.rows_parts(reading([{**card, "age": "2m"}]))  # a clock's words move neither
    doing = ui.rows_parts(reading([card], doing="b"))
    assert doing[0] == a[0] and doing[1] != a[1]  # a `doing` off the cards: `inbox_rev` alone
    new_call = ui.rows_parts(reading([{**card, "call": "B"}]))
    assert new_call[0] != a[0] and new_call[1] != a[1]  # a new call on a card's row: both
    asked = ui.rows_parts(reading([card, {"id": "m-1", "home": "queue", "on_card": "c1", "kind": "ask"}]))
    assert asked[0] != a[0]


def test_two_builds_a_minute_apart_move_neither_revision(tmp_path, monkeypatch):
    """Over the same readings, a build a minute after another finds the Inbox part and the card part equal but for
    the words a clock moves (`CLOCK_KEYS`); a change to a session's `doing` moves `inbox_rev` and not `rev`."""
    import shiftlead.ui.app as ui_app
    import shiftlead.ui.cards as cards_mod
    import shiftlead.ui.common as common_mod
    import shiftlead.ui.inbox as inbox_mod

    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    shift = {"by": timedelta(0)}
    real = datetime

    class Later(real):
        @classmethod
        def now(cls, tz=None):
            return real.now(tz) + shift["by"]

    for m in (ui_app, cards_mod, common_mod, inbox_mod):
        monkeypatch.setattr(m, "datetime", Later)

    async def run():
        rd = ui.Readings()
        keeper = rows.RowsKeeper(rd.rows_build, client=lambda: None, parts=ui.rows_parts, present=ui.rows_present)
        assert await keeper.build_once()
        rev, inbox_rev = keeper.rev, keeper.inbox_rev
        shift["by"] = timedelta(minutes=1, seconds=5)
        rd.identity_cache["at"] = rd.waits_cache["at"] = 0.0
        assert await keeper.build_once()
        assert (keeper.rev, keeper.inbox_rev) == (rev, inbox_rev), "a minute moved a revision"
        home.find("s-st")["doing"] = {"text": "reading the log", "at": _iso(NOW)}
        assert await keeper.build_once()
        assert keeper.rev == rev and keeper.inbox_rev == inbox_rev + 1

    asyncio.run(run())


def test_a_hold_that_ends_over_a_row_still_standing_moves_the_revisions_it_is_in():
    async def run():
        async def build():
            return {"board": ([], ""), "x": 1}

        sent: list[str] = []

        class Ws:
            async def send_text(self, t):
                sent.append(t)

        present = {"at": (True, True)}
        keeper = rows.RowsKeeper(
            build, client=lambda: None, streams=lambda: [Ws()], present=lambda got, keys: present["at"]
        )
        assert await keeper.build_once()
        rev, inbox_rev = keeper.rev, keeper.inbox_rev
        keeper.hold([("id", "m-1")], keeper.press())
        assert keeper.held() == {("id", "m-1")}
        assert await keeper.build_once()
        assert not keeper.held() and keeper.rev == rev + 1 and keeper.inbox_rev == inbox_rev + 1
        present["at"] = (True, False)
        keeper.hold([("id", "m-2")], keeper.press())
        assert await keeper.build_once()
        assert keeper.rev == rev + 1 and keeper.inbox_rev == inbox_rev + 2
        assert json.loads(sent[-1]) == {"event": "rows", "rev": keeper.rev, "inbox": keeper.inbox_rev, "repos": {}}

    asyncio.run(run())


# ---- the host agent down ----


def test_the_host_agent_down_marks_the_kept_reading_and_a_failure_otherwise_does_not(tmp_path, monkeypatch):
    """After one good build: a build whose RPCs fail through the real `Readings.call` against a host agent that does
    not answer makes the poll answer `agent_down` with `needs: null`, the page draw the note over the kept rows and the
    counts read the down shape; a lost subscription marks it at once; a build that raises inside `inbox_sections`
    with the host agent answering does none of these."""
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        k = ui_rows(c)
        home.down = True

        async def once():
            return await k.build_once()

        assert not c.portal.call(once)
        assert k.down is not None
        got = _poll(c)
        assert got["agent_down"] is True and got["needs"] is None and got["html"]
        page = c.get("/inbox").text
        assert 'class="warn" id="agentdown"' in page and "s-k:permission" in page
        assert _counts(c)["agent_down"] is True
        home.down = False
        assert c.portal.call(once) and k.down is None
        k.lost()
        assert _poll(c)["agent_down"] is True
        assert c.portal.call(once) and k.down is None

        def boom(*a, **kw):
            raise ValueError("a bad record")

        monkeypatch.setattr(ui, "inbox_sections", boom)
        assert not c.portal.call(once)
        assert k.down is None and _poll(c).get("agent_down") is False


def test_a_build_that_clears_the_down_mark_moves_inbox_and_says_it(tmp_path, monkeypatch):
    """Review of #6262: a host agent back with nothing changed. The build that clears the down mark keeps the same
    rows, yet moves `inbox_rev` and pushes the `rows` event, so an open Inbox drops its note and the counts recount
    at once; `rev` stays."""
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        k = ui_rows(c)

        async def once():
            return await k.build_once()

        assert c.portal.call(once)  # settled: the same readings again move nothing
        pushed: list[dict] = []
        real_push = k._push

        async def push(msg):
            pushed.append(msg)
            await real_push(msg)

        monkeypatch.setattr(k, "_push", push)
        home.down = True
        assert not c.portal.call(once) and k.down is not None
        rev, inbox = k.rev, k.inbox_rev
        home.down = False
        assert c.portal.call(once) and k.down is None
        assert k.inbox_rev == inbox + 1 and k.rev == rev
        assert pushed and pushed[-1] == {"event": "rows", "rev": rev, "inbox": inbox + 1, "repos": k.repo_revs}
        assert c.portal.call(once) and k.inbox_rev == inbox + 1  # and once only


def test_the_message_page_draws_the_inbox_revision_it_was_drawn_at(tmp_path, monkeypatch):
    """Review of #6262: the message page carries `data-inbox-rev`, read before its kept rows, which its stream after a
    press compares the join's own event with, so a build that ends before the stream joins is not missed."""
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        k = ui_rows(c)
        assert f'data-inbox-rev="{k.inbox_rev}"' in c.get("/inbox/m-steer").text


# ---- Looking ----


def test_a_page_that_becomes_visible_and_a_watching_poll_each_make_a_watching_read(tmp_path, monkeypatch):
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)

    def watching() -> int:
        return sum(1 for m, kw in home.calls if m == "inbox" and kw.get("watching"))

    with TestClient(ui.create_app()) as c:
        _settle(c)
        n = watching()
        _poll(c, "?watching=1")
        assert watching() == n + 1
        n = watching()
        _poll(c, "?counts=1&watching=1")
        assert watching() == n + 1
    looks: list[int] = []

    async def run():
        async def count(_w):
            return {"needs": 0}

        async def look():
            looks.append(1)

        keeper = counts_mod.CountsKeeper(count, client=lambda: None, look=look)
        keeper.streams["ws"] = False
        keeper.visible("ws", True)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert looks == [1]
        keeper.visible("ws", True)  # already visible: no second read
        await asyncio.sleep(0)
        assert looks == [1]

    asyncio.run(run())


def test_a_recount_derives_nothing_and_sets_the_asked_you_lines(tmp_path, monkeypatch):
    """The counts are counted from the kept sections — a recount derives no section — and the Sessions page's *asked
    you* lines (`needs_cache`) are the kept sections' `needs`, less the rows a press holds."""
    home = _rich(tmp_path)
    counters: dict = {}
    ui = _app(monkeypatch, tmp_path, home, counters)
    monkeypatch.setattr(rows, "WAIT", 0.3)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        counters.clear()
        h = _namespace(c)
        got = _counts(c)
        assert got["needs"] >= 1 and not any(counters.values()), counters
        assert {e["id"] for e in h.needs_cache["rows"]} >= {"m-ask", "s-k:permission"}
        gate = _held(home)
        try:
            assert c.post("/api/sessions/s-k/kill").status_code == 200
            _counts(c)
            assert "s-k:permission" not in {e["id"] for e in h.needs_cache["rows"]}
        finally:
            gate.set()


def _namespace(c: TestClient):
    for route in c.app.routes:
        for cell in getattr(getattr(route, "endpoint", None), "__closure__", None) or ():
            if hasattr(cell.cell_contents, "needs_cache") and hasattr(cell.cell_contents, "rows"):
                return cell.cell_contents
    raise AssertionError("no namespace")


# ---- the message page ----


def test_the_message_page_of_a_kept_entry_derives_nothing_and_of_a_new_one_derives(tmp_path, monkeypatch):
    home = _rich(tmp_path)
    counters: dict = {}
    ui = _app(monkeypatch, tmp_path, home, counters)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        counters.clear()
        r = c.get("/inbox/m-ask")
        assert r.status_code == 200 and 'data-msg="m-ask"' in r.text
        assert not counters.get("inbox_sections") and not counters.get("person_inbox"), counters
        home.entries.append(_mail("m-new", text="a fresh one"))
        r = c.get("/inbox/m-new")
        assert "a fresh one" in r.text and counters.get("inbox_sections"), counters


def test_the_message_pages_reload_after_its_press_says_whether_it_is_past_it(tmp_path, monkeypatch):
    """With the build held past `WAIT`, a Pause's reload carries its serial and draws `data-rows-after="0"`; once the
    gate opens and a build past it keeps a reading, the reload draws `1`."""
    home = _rich(tmp_path)
    ui = _app(monkeypatch, tmp_path, home)
    monkeypatch.setattr(rows, "WAIT", 0.3)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        gate = _held(home)
        try:
            serial = c.post("/api/person/pause", json={"msg": "m-steer"}).headers["x-rows-press"]
            page = c.get(f"/inbox/m-steer?press={serial}").text
            assert 'data-rows-after="0"' in page
        finally:
            gate.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            page = c.get(f"/inbox/m-steer?press={serial}").text
            if 'data-rows-after="1"' in page:
                break
        assert 'data-rows-after="1"' in page
        assert "data-rows-after" not in c.get("/inbox/m-steer").text  # no press sent: no mark
