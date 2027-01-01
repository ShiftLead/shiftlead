"""Each page route's `Server-Timing` (design §4.5 *Page loads*, *Measured on every load*; TD-881): its RPCs by
name, the person inbox, the board and ledger reads, the render and the total; the last twenty per route kept
in memory, and no header on a route that is no page."""

from __future__ import annotations

import json
import re
import time
import types

import pytest
from fastapi.testclient import TestClient

from shiftlead.ui import timing

pytestmark = pytest.mark.unit


def _client(monkeypatch, tmp_path, calls: list[str]) -> TestClient:
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            calls.append(method)
            return {"list": [], "inbox": {"entries": []}, "host": {"name": "kmaster"}}.get(method, {})

    monkeypatch.setattr(ui, "LocalClient", Fake)
    monkeypatch.setattr(timing, "RECENT", {})
    return TestClient(ui.create_app())


def _steps(header: str) -> dict[str, float]:
    out = {}
    for part in header.split(", "):
        name, _, dur = part.partition(";dur=")
        out[name] = float(dur)
    return out


@pytest.mark.parametrize("route", ["/", "/inbox", "/queue", "/settings", "/spend"])
def test_a_page_names_each_rpc_it_made_and_its_total(tmp_path, monkeypatch, route):
    calls: list[str] = []
    r = _client(monkeypatch, tmp_path, calls).get(route)
    assert r.status_code == 200
    steps = _steps(r.headers["server-timing"])
    assert list(steps)[-1] == "total" and "render" in steps
    assert {f"rpc_{m}" for m in calls} == {n for n in steps if n.startswith("rpc_")}
    assert all(steps["total"] >= ms for ms in steps.values())
    if route in ("/inbox", "/queue"):
        assert {"inbox", "board", "ledger"} <= set(steps)  # the person inbox, the board and ledger reads


def test_a_parts_digest_is_timed_within_render(tmp_path, monkeypatch):
    c = _client(monkeypatch, tmp_path, [])
    from shiftlead.ui import app as ui

    def slow(html: bytes) -> str:
        time.sleep(0.2)
        return 'W/"slow"'

    monkeypatch.setattr(ui, "part_etag", slow)
    for route in ("/queue", "/queue?part=1"):
        assert _steps(c.get(route).headers["server-timing"])["render"] >= 200


def test_the_last_twenty_are_kept_per_route_and_a_fragment_apart(tmp_path, monkeypatch):
    c = _client(monkeypatch, tmp_path, [])
    for _ in range(timing.KEPT + 3):
        c.get("/settings")
    c.get("/queue?part=1")
    assert len(timing.RECENT["/settings"]) == 20 and "total" in timing.RECENT["/settings"][-1]
    assert list(timing.RECENT) == ["/settings", "/queue?part=1"]


def test_a_page_that_answers_an_error_still_says_where_its_time_went(tmp_path, monkeypatch):
    calls: list[str] = []
    c = _client(monkeypatch, tmp_path, calls)
    r = c.get("/repo/nowhere")  # a repo this home does not know: refused, and timed
    assert r.status_code == 404 and list(_steps(r.headers["server-timing"]))[-1] == "total"
    assert set(timing.RECENT) == {"/repo/{name}"} and "rpc_repos" in timing.RECENT["/repo/{name}"][-1]


def test_a_page_route_asked_by_anything_but_a_get_is_no_load(tmp_path, monkeypatch):
    c = _client(monkeypatch, tmp_path, [])
    r = c.post("/queue")
    assert "server-timing" not in r.headers and timing.RECENT == {}


def test_a_route_that_is_no_page_carries_none(tmp_path, monkeypatch):
    c = _client(monkeypatch, tmp_path, [])
    assert "server-timing" not in c.get("/api/timing").headers
    assert "server-timing" not in c.get("/static/app.css").headers
    assert timing.route_key("/repo/shiftlead") == "/repo/{name}" and timing.route_key("/repo/x/shot/1") is None
    assert timing.route_key("/transcript/ao-x") == "/transcript/{sid}" and timing.route_key("/focus/ao-x") is None


def test_a_step_outside_a_page_request_adds_to_nothing_and_a_nested_one_counts_once():
    with timing.step("board"):  # the counts keeper's read: no request's figures
        pass
    steps = timing.begin()
    with timing.step("inbox"), timing.step("inbox"):
        pass
    with timing.step("rpc_x", nests=False), timing.step("rpc_x", nests=False):
        pass
    timing._STEPS.set(None)  # this test's own figures end with it
    assert set(steps["ms"]) == {"inbox", "rpc_x"} and not steps["open"]


def test_a_nested_step_is_timed_by_the_outer_alone(monkeypatch):
    """Each clock read is a second on: the outer step reads two of them, so its one second is the figure, and
    an inner one counted too would make it four (TD-886)."""
    clock = iter(range(100))
    monkeypatch.setattr(timing, "time", types.SimpleNamespace(perf_counter=lambda: next(clock)))
    steps = timing.begin()
    with timing.step("board"), timing.step("board"):
        pass
    timing._STEPS.set(None)
    assert steps["ms"] == {"board": 1000.0}


def test_settings_reads_each_rpc_once_all_at_once_and_times_its_files(tmp_path, monkeypatch):
    """TD-884: the Settings page's RPCs wait on none of each other, so they are made at once; the top bar's
    chips take the route's own `usage`, `gate` and `host` rather than read them again; and the page's reads
    of this host's files are a step of their own (`files`), on a worker thread beside the RPCs."""
    import asyncio

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    calls: list[str] = []
    live = {"now": 0, "most": 0}

    class Slow:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            calls.append(method)
            live["now"] += 1
            live["most"] = max(live["most"], live["now"])
            await asyncio.sleep(0.02)
            live["now"] -= 1
            return {"list": [], "host": {"name": "kmaster"}}.get(method, {})

    monkeypatch.setattr(ui, "LocalClient", Slow)
    monkeypatch.setattr(timing, "RECENT", {})
    c = TestClient(ui.create_app())
    c.get("/settings")  # the first load also reads the person's settings for every page (TD-174), held after
    calls.clear()
    live["most"] = 0
    r = c.get("/settings")
    assert r.status_code == 200
    # each once (an empty fleet is the one read the usage chip makes again: no session to name an account)
    # and `whoami` beside them, not before the route (§4.5 *The Settings page's own time*, TD-4825)
    assert sorted(m for m in calls if m != "list") == [
        "gate",
        "host",
        "personal_read",
        "repos",
        "settings",
        "tools",
        "usage",
        "whoami",
    ]
    assert live["most"] == 9  # the eight the route makes and `whoami`, all in flight at once
    steps = _steps(r.headers["server-timing"])
    assert "files" in steps and "flows" in steps


def test_settings_refused_by_the_agent_still_draws_its_files_with_the_words(tmp_path, monkeypatch):
    """A `settings` the host agent refuses, gathered with the rest, is still its words on the page
    and the page still drawn (TD-884)."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from sessionorc.client import AgentError
    from shiftlead.ui import app as ui

    class Refuses:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "settings":
                raise AgentError("settings.yml: not a mapping")
            return {"list": [], "host": {"name": "kmaster"}}.get(method, {})

    monkeypatch.setattr(ui, "LocalClient", Refuses)
    seen = []

    async def chip(call, info=None):
        seen.append(info)
        return None

    monkeypatch.setattr(ui, "chip_build", chip)
    r = TestClient(ui.create_app()).get("/settings")
    assert r.status_code == 200 and "settings.yml: not a mapping" in r.text
    assert seen == [{"name": "kmaster"}]  # the build chip still has the `host` that answered


def test_the_repo_page_reads_at_once_names_its_steps_and_reads_each_once(tmp_path, monkeypatch):
    """TD-893: the Repo page's reads that wait on none of each other are made at once — no seat's mail among
    them since the standing is the reading's `pr_orders.reads` (TD-704); the top bar's chips take the route's
    own `list`, `usage`, `gate` and `host`;
    the definitions are read once, for the page and its flows; and its own work is in named steps
    (`files`, `flows`, `views`, `groups`, `lists`), so nothing it waits on is in no step."""
    import asyncio

    from test_ui_repo_page import fake, reading, rec

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui
    from shiftlead.ui import common

    root = str(tmp_path / "samscrape")
    fleet = [rec(f"techlead-{n}", root, role="techlead") for n in (1, 2)]
    calls: list[str] = []
    live = {"now": 0, "most": 0, "inbox": 0, "inbox_most": 0}

    class Slow(fake({root: reading(root)}, fleet)):
        async def call(self, method, **kw):
            calls.append(method)
            seat = method == "inbox" and kw.get("id") != "person"
            live["now"] += 1
            live["inbox"] += seat
            live["most"] = max(live["most"], live["now"])
            live["inbox_most"] = max(live["inbox_most"], live["inbox"])
            await asyncio.sleep(0.02)
            live["now"] -= 1
            live["inbox"] -= seat
            return await super().call(method, **kw)

    reads = []
    real = common.org_here
    monkeypatch.setattr(ui, "org_here", lambda: reads.append(1) or real())
    monkeypatch.setattr(ui, "LocalClient", Slow)
    monkeypatch.setattr(timing, "RECENT", {})
    c = TestClient(ui.create_app())
    c.get("/repo/samscrape")  # the first load fills what is held between loads (the person inbox, the spend)
    calls.clear()
    reads.clear()
    live["most"] = 0
    r = c.get("/repo/samscrape")
    assert r.status_code == 200
    assert all(calls.count(m) == 1 for m in ("host", "usage", "gate", "queue")), calls
    assert calls.count("list") == 2, calls  # once over on a switched home: TD-4767
    # no seat's mail is read (the standing is `pr_orders.reads`, TD-704); the person inbox once, for For you's
    # held rows (TD-1331)
    assert calls.count("inbox") == 1 and live["inbox_most"] == 0
    assert live["most"] >= 5  # the fleet, the home, the cards, the chip's two: in flight together
    assert len(reads) == 1  # the definitions, once: the page's and its flows'
    steps = _steps(r.headers["server-timing"])
    assert {"files", "flows", "views", "groups", "lists", "render"} <= set(steps)


# the Repo page's own work, each part a step of its own (§4.5 *Responsiveness*, *The Repo page's own time* item 1)
REPO_STEPS = {"lists", "columns", "foryou", "waiting", "prs", "completed", "notes", "strip", "stages", "people"}


@pytest.mark.parametrize("part", ["", "?part=1"])
def test_the_repo_page_and_its_part_name_each_part_of_their_own_work(tmp_path, monkeypatch, part):
    """TD-3361: the Repo page and its `part=1` (the same route) name each part of the route's own work — the kept
    lists' pass, the board's columns, For you, Waiting on you, the pull requests, Recently completed, the team notes,
    the teams' strip, the flows' stages and the cards' second gather — so no part of it is in no step."""
    from test_ui_repo_page import fake, reading, rec

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    root = str(tmp_path / "samscrape")
    monkeypatch.setattr(ui, "LocalClient", fake({root: reading(root)}, [rec("techlead-1", root, role="techlead")]))
    monkeypatch.setattr(timing, "RECENT", {})
    r = TestClient(ui.create_app()).get(f"/repo/samscrape{part}")
    assert r.status_code == 200
    steps = _steps(r.headers["server-timing"])
    assert REPO_STEPS | {"views", "groups", "render", "total"} <= set(steps), sorted(steps)


@pytest.mark.parametrize(
    ("refused", "status"), [("list", 503), ("host", 200), ("queue", 200), ("usage", 200), ("gate", 200)]
)
def test_the_repo_page_fails_and_stands_on_the_reads_it_did_before(tmp_path, monkeypatch, refused, status):
    """TD-893: gathered, the Repo page's reads keep their old weight — a refused fleet is the page's error,
    the home, the cards and the chip's reads cost only their own part, and none is read a second time."""
    from test_ui_repo_page import fake, reading

    from sessionorc.client import AgentError, AgentUnavailable

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    root = str(tmp_path / "samscrape")
    calls: list[str] = []

    class Refuses(fake({root: reading(root)}, [])):
        async def call(self, method, **kw):
            calls.append(method)
            if method == refused:
                raise AgentUnavailable("down") if refused == "list" else AgentError("no such method")
            return await super().call(method, **kw)

    monkeypatch.setattr(ui, "LocalClient", Refuses)
    c = TestClient(ui.create_app())
    calls.clear()
    r = c.get("/repo/samscrape")
    assert r.status_code == status
    if refused in ("usage", "gate"):
        assert calls.count(refused) == 1  # a refused read is not made again by the chip
    calls.clear()
    assert c.get("/repo/samscrape?part=1").status_code == status
    assert "usage" not in calls and "gate" not in calls  # the part has no top bar


def test_settings_with_the_agent_down_draws_the_banner_and_reads_no_chip(tmp_path, monkeypatch):
    """A `settings` read the host agent cannot answer (a 503) is the page's *host agent unreachable* banner,
    and the top bar's chips are not read, gathered as the reads are (TD-884, TD-895)."""
    from sessionorc.client import AgentUnavailable

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    class Down:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "settings":
                raise AgentUnavailable("no socket")
            return {"list": [], "host": {"name": "kmaster"}}.get(method, {})

    chips: list[str] = []

    async def build(call, info=None):
        chips.append("build")

    async def usage(call, *a, **k):
        chips.append("usage")
        return {}

    monkeypatch.setattr(ui, "LocalClient", Down)
    monkeypatch.setattr(ui, "chip_build", build)
    monkeypatch.setattr(ui, "chip_usage", usage)
    r = TestClient(ui.create_app()).get("/settings")
    assert r.status_code == 200
    assert '<div class="warn" id="agentdown">' in r.text  # drawn, not hidden
    assert chips == []


def test_settings_reads_its_files_off_the_loops_thread(tmp_path, monkeypatch):
    """The Settings page's file reads (`settings_files`: the profiles, the org, `hosts.yml`) run on a worker
    thread, so a YAML load does not hold the loop the page's RPCs answer on (TD-884, TD-895)."""
    import threading

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    where: dict[str, int] = {}

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            where["loop"] = threading.get_ident()
            return {"list": [], "host": {"name": "kmaster"}}.get(method, {})

    load = ui.profiles_mod.load

    def recorded(**kw):
        where["files"] = threading.get_ident()
        return load(**kw)

    monkeypatch.setattr(ui, "LocalClient", Fake)
    monkeypatch.setattr(ui.profiles_mod, "load", recorded)
    assert TestClient(ui.create_app()).get("/settings").status_code == 200
    assert {"loop", "files"} <= set(where) and where["files"] != where["loop"]


# ---- presses (§4.5 *Responsiveness*, *How it is known*; TD-3191) ----


def _press_routes(app) -> list[tuple[str, str, object]]:
    """Every route a press can send: any method but GET, the figures' own beacon aside."""
    out = []
    for route in app.routes:
        for method in sorted(getattr(route, "methods", None) or ()):
            if method not in ("GET", "HEAD") and route.path not in timing.UNTIMED:
                out.append((method, route.path, route))
    return out


def test_every_press_route_answers_where_its_time_went(tmp_path, monkeypatch):
    """Each route a page's press sends answers `Server-Timing`, kept under its method and route: every one of the
    app's, its handler stood in for by a stub so no press has an effect (the middleware is what is held)."""
    c = _client(monkeypatch, tmp_path, [])
    routes = _press_routes(c.app)
    assert len(routes) > 40 and ("POST", "/api/sessions/{sid}/{action}") in [(m, p) for m, p, _ in routes]

    async def stub(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    for _, _, route in routes:
        monkeypatch.setattr(route, "app", stub)
    for method, path, _ in routes:
        url = re.sub(r"\{(\w+)(:\w+)?\}", lambda m: "kill" if m[1] in ("action", "verb") else "x", path)
        r = c.request(method, url)
        steps = _steps(r.headers["server-timing"])
        assert list(steps)[-1] == "total", (method, path)
        key = f"{method} {path.replace('{action}', 'kill').replace('{verb}', 'kill')}"
        assert key in timing.RECENT, key
    assert "POST /api/sessions/{sid}/kill" in timing.RECENT and "POST /api/person/kill" in timing.RECENT


def test_a_press_names_its_rpcs_and_a_refused_one_is_timed_too(tmp_path, monkeypatch):
    calls: list[str] = []
    c = _client(monkeypatch, tmp_path, calls)
    r = c.post("/api/sessions/ao-x/kill", json={})
    steps = _steps(r.headers["server-timing"])
    assert list(steps)[-1] == "total" and {f"rpc_{m}" for m in calls} <= set(steps) | {"rpc_settings", "rpc_whoami"}
    assert any(n.startswith("rpc_") for n in steps)
    assert "POST /api/sessions/{sid}/kill" in timing.RECENT
    r = c.post("/api/rank/move", content=b"not json")  # refused: timed all the same
    assert r.status_code >= 400 and "total" in _steps(r.headers["server-timing"])
    assert "server-timing" not in c.post("/api/no-such-route").headers  # no route: no press


def _beacon(c, **kw):
    body = {"control": "kill", "page": "/queue", "ok": True, "mark_ms": 12.3, "answer_ms": 340.0, "end_ms": None, **kw}
    return c.post("/api/timing", json=body)


def test_a_press_is_kept_in_memory_and_the_home_and_a_restart_keeps_it(tmp_path, monkeypatch):
    monkeypatch.setattr(timing, "PRESSES", {})
    monkeypatch.setattr(timing, "_LOADED", {})
    c = _client(monkeypatch, tmp_path, [])
    assert _beacon(c).json() == {"kept": True}
    assert _beacon(c, control="board_decide", mark_ms=None, ok=False).status_code == 200
    got = c.get("/api/timing").json()
    assert got["presses"]["kill"][0] | {"at": ""} == {
        "at": "", "control": "kill", "page": "/queue", "ok": True, "mark_ms": 12.3, "answer_ms": 340.0, "end_ms": None,
    }  # fmt: skip
    assert got["presses"]["board_decide"][0]["ok"] is False and got["presses"]["board_decide"][0]["mark_ms"] is None
    assert "POST /api/timing" not in got["routes"]  # the figures' own beacon is no press
    lines = (tmp_path / "home" / timing.FILE).read_text().splitlines()
    assert [json.loads(ln)["control"] for ln in lines] == ["kill", "board_decide"]
    # a restart: memory gone, the file read back on the first read
    monkeypatch.setattr(timing, "PRESSES", {})
    monkeypatch.setattr(timing, "_LOADED", {})
    c2 = _client(monkeypatch, tmp_path, [])
    again = c2.get("/api/timing").json()["presses"]
    assert [p["answer_ms"] for p in again["kill"]] == [340.0] and len(again["board_decide"]) == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"page": "/q", "answer_ms": 1},  # no control
        {"control": "kill everything", "answer_ms": 1},  # no wire name
        {"control": "kill"},  # no answer
        {"control": "kill", "answer_ms": -1},
        {"control": "kill", "answer_ms": "fast"},
        {"control": "kill", "answer_ms": 1, "mark_ms": float("inf")},
        {"control": "kill", "answer_ms": 1, "page": 5},  # a page that is no path
        {"control": "kill", "answer_ms": 1, "page": "/" + "q" * 200},  # a page past its length
        ["kill"],
    ],
)
def test_figures_that_do_not_read_are_refused_and_kept_nowhere(tmp_path, monkeypatch, bad):
    monkeypatch.setattr(timing, "PRESSES", {})
    monkeypatch.setattr(timing, "_LOADED", {})
    c = _client(monkeypatch, tmp_path, [])
    r = c.post("/api/timing", content=json.dumps(bad, allow_nan=True), headers={"content-type": "application/json"})
    assert r.status_code == 422 and timing.PRESSES == {}
    assert not (tmp_path / "home" / timing.FILE).exists()


def test_a_torn_line_in_the_press_file_is_passed_over_and_the_rest_read(tmp_path, monkeypatch):
    monkeypatch.setattr(timing, "PRESSES", {})
    monkeypatch.setattr(timing, "_LOADED", {})
    home = tmp_path / "home"
    path = timing.press_file(home)
    path.parent.mkdir(parents=True)
    good = [timing.press_record({"control": "kill", "answer_ms": n}) for n in (1, 2)]
    torn = json.dumps(good[0])[:20]
    path.write_text(f"{json.dumps(good[0])}\n{torn}\n{json.dumps(good[1])}\n", encoding="utf-8")
    timing.keep_press(home, timing.press_record({"control": "kill", "answer_ms": 3}))
    assert [p["answer_ms"] for p in timing.PRESSES["kill"]] == [1, 2, 3]
    assert timing._LOADED[str(path)] == 4  # the torn line still counts toward the file's cut


def test_memory_keeps_twenty_a_control_and_the_file_its_last_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(timing, "PRESSES", {})
    monkeypatch.setattr(timing, "_LOADED", {})
    monkeypatch.setattr(timing, "FILE_KEPT", 30)
    monkeypatch.setattr(timing, "FILE_SLACK", 5)
    home = tmp_path / "home"
    for n in range(36):
        timing.keep_press(home, timing.press_record({"control": "kill", "answer_ms": n}))
    assert [p["answer_ms"] for p in timing.PRESSES["kill"]] == list(range(16, 36))
    lines = timing.press_file(home).read_text().splitlines()
    assert [json.loads(ln)["answer_ms"] for ln in lines] == list(range(6, 36))  # cut back past 35, to its last 30
    timing.keep_press(home, timing.press_record({"control": "kill", "answer_ms": 36}))
    assert len(timing.press_file(home).read_text().splitlines()) == 31  # appended, not cut again until past 35


CLOCK_PRELUDE = """
const fs = require("fs");
const noop = () => {};
const el = () => ({ dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [], contains: () => false });
const docOn = {}, winOn = {};
const document = { documentElement: el(), body: el(), querySelector: () => null, querySelectorAll: () => [],
  visibilityState: "visible", createElement: () => el(),
  addEventListener: (k, f) => { (docOn[k] = docOn[k] || []).push(f); },
  removeEventListener: (k, f) => { docOn[k] = (docOn[k] || []).filter((g) => g !== f); } };
global.window = { addEventListener: (k, f) => { (winOn[k] = winOn[k] || []).push(f); } };
global.document = document;
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/queue", protocol: "http:", host: "x" };
// the page's clock and frames, the test's: a frame runs only when the test draws one
let T = 0; const frames = [], beacons = [];
Object.defineProperty(globalThis, "performance", { value: { now: () => T }, configurable: true });
global.requestAnimationFrame = (f) => frames.push(f);
const draw = (at) => { T = at; frames.splice(0).forEach((f) => f()); };
global.Blob = class { constructor(parts) { this.text = parts.join(""); } };
Object.defineProperty(globalThis, "navigator", { configurable: true,
  value: { sendBeacon: (url, b) => { beacons.push({ url, ...JSON.parse(b.text) }); return true; } } });
let answer = null;  // the request a press sends, answered by the test
global.fetch = () => new Promise((ok, no) => { answer = { ok, no }; });
const tick = () => new Promise((r) => setImmediate(r));
const hide = (state) => { document.visibilityState = state; (docOn.visibilitychange || []).forEach((f) => f()); };
eval(fs.readFileSync(process.argv[2], "utf8"));
const AO = window.AO;
"""

CLOCK_PROBE = (
    CLOCK_PRELUDE
    + """
(async () => {
  const out = {};
  const sent = () => beacons.splice(0).map(({ url, control, page, ok, mark_ms, answer_ms, end_ms }) =>
    ({ url, control, page, ok, mark_ms, answer_ms, end_ms }));
  // an answered press: sent at 100, marked in the frame at 116, answered at 400 and drawn in the frame at 420
  T = 100;
  let p = AO.timePress("team_start", async (clock) => (await clock.fetch("/api/teams/t/start", {})).ok);
  draw(116); T = 400; answer.ok({ ok: true }); await tick(); await p; draw(420);
  out.answered = sent();
  // a refused one: the request answered with an error
  T = 1000; p = AO.timePress("rank_move", (clock) => clock.fetch("/api/rank/move", {}));
  draw(1010); T = 1200; answer.ok({ ok: false }); await tick(); await p; draw(1230);
  out.refused = sent();
  // one whose request throws: refused, and the throw goes on to its caller
  T = 2000; p = AO.timePress("send", (clock) => clock.sent(() => fetch("/x"))).then(() => "resolved", (e) => e.message);
  draw(2016); answer.no(new Error("gone")); await tick(); draw(2100);
  out.threw = await p;
  out.threw_sent = sent();
  // a dismissed ask sends nothing, however long the person took at it
  T = 3000; await AO.timePress("dismiss_all", async () => { T = 9000; return null; }); draw(9016);
  out.dismissed = sent();
  // a tab hidden at any point of the press: no figure, though it was visible again by the answer
  T = 10000; p = AO.timePress("send", (clock) => clock.fetch("/x", {}));
  hide("hidden"); T = 60000; hide("visible"); draw(60016); answer.ok({ ok: true }); await tick(); await p; draw(60030);
  out.hidden_between = sent();
  // a frame that only runs when the tab comes back: no figure either
  T = 61000; p = AO.timePress("send", (clock) => clock.fetch("/x", {}));
  draw(61016); answer.ok({ ok: true }); await tick(); await p; document.visibilityState = "hidden"; draw(99000);
  document.visibilityState = "visible";
  out.hidden_at_answer = sent();
  out.listeners_left = (docOn.visibilitychange || []).length;
  // a dialog left open on a refusal: the refusal is that send's answer; a send again is a press of its own, its
  // figure counted from its own send, and the dialog's close after a refusal sends nothing more
  let clock = AO.pressClock();
  T = 0; AO.pressSent(clock, "board_add"); draw(16); T = 300; AO.pressDrawn(clock, { refused: true }); draw(310);
  T = 20000; AO.pressSent(clock, "board_add"); draw(20016); T = 20500; AO.pressTimed(clock); draw(20510);
  out.resend = sent();
  clock = AO.pressClock();
  T = 0; AO.pressSent(clock, "board_add"); draw(16); T = 300; AO.pressDrawn(clock, { refused: true }); draw(310);
  T = 50000; AO.pressTimed(clock); draw(50010);
  out.refused_then_cancelled = sent();
  // the decided line drawn is the answer: the second write after it (a hand-on) is no part of the figure
  clock = AO.pressClock();
  T = 0; AO.pressSent(clock, "board_notright"); draw(16); T = 200; AO.pressSent(clock, "board_notright");
  AO.pressDrawn(clock); draw(210); T = 5000; clock.refused = false; AO.pressTimed(clock); draw(5010);
  out.second_write = sent();
  // an answer that moves the page is sent at once; one the page leaves before its frame, as the page goes
  clock = AO.pressClock(); T = 0; AO.pressSent(clock, "resume"); draw(16);
  T = 700; clock.moving = true; AO.pressTimed(clock);
  out.moving = sent();
  clock = AO.pressClock(); T = 0; AO.pressSent(clock, "entry_session"); draw(16); T = 800; AO.pressTimed(clock);
  T = 820; (winOn.pagehide || []).forEach((f) => f()); draw(900);
  out.pagehide = sent();
  out.of_path = AO.pressOfPath("/api/tools/login/shell");
  console.log(JSON.stringify(out));
})();
"""
)


def _node_probe(tmp_path, probe):
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the page's clock is JavaScript, and nothing else runs it")
    script = tmp_path / "clock_probe.js"
    script.write_text(probe)
    app_js = Path(timing.__file__).parent / "static" / "app.js"
    out = subprocess.run([node, str(script), str(app_js)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_page_times_a_press_from_its_send_to_its_answer_drawn(tmp_path):
    """§4.5 *Responsiveness*, *How it is known* (TD-3191), the page's clock run as itself under node: the figures
    sent for an answered press, a refused one, one that throws and a dismissed ask; a hidden tab sends none; each send
    is a press; the answer is the frame that draws the press's own result, never a second write after it."""
    got = _node_probe(tmp_path, CLOCK_PROBE)
    fig = {"url": "/api/timing", "page": "/queue", "end_ms": None}
    assert got["answered"] == [{**fig, "control": "team_start", "ok": True, "mark_ms": 16, "answer_ms": 320}]
    assert got["refused"] == [{**fig, "control": "rank_move", "ok": False, "mark_ms": 10, "answer_ms": 230}]
    assert got["threw"] == "gone" and got["threw_sent"] == [
        {**fig, "control": "send", "ok": False, "mark_ms": 16, "answer_ms": 100}
    ]
    assert got["dismissed"] == []
    assert got["hidden_between"] == [] and got["hidden_at_answer"] == [] and got["listeners_left"] == 0
    assert got["resend"] == [
        {**fig, "control": "board_add", "ok": False, "mark_ms": 16, "answer_ms": 310},
        {**fig, "control": "board_add", "ok": True, "mark_ms": 16, "answer_ms": 510},
    ]
    assert got["refused_then_cancelled"] == [
        {**fig, "control": "board_add", "ok": False, "mark_ms": 16, "answer_ms": 310}
    ]
    assert got["second_write"] == [{**fig, "control": "board_notright", "ok": True, "mark_ms": 16, "answer_ms": 210}]
    assert got["moving"] == [{**fig, "control": "resume", "ok": True, "mark_ms": 16, "answer_ms": 700}]
    assert got["pagehide"] == [{**fig, "control": "entry_session", "ok": True, "mark_ms": 16, "answer_ms": 820}]
    assert got["of_path"] == "tools_login_shell"


# What the page sends with no clock (§4.5 *Responsiveness*): the press handler's own channel and its presses' sends,
# each after its `pressed`; an upload's pieces; a press's second write; the reads sent as a POST; the Fit's kept
# grid; the service worker's resubscribe. A new raw write is either timed or added here, saying why.
UNTIMED_SENDS = {
    ("app.js", 'fetch(id === "person" ? `/api/person/${action}`'): "act: the handler's channel and `clock.sent`'s",
    ("app.js", 'fetch(url, { method: "POST", body: fd })'): "an Attach's upload: timed at the server alone",
    ("app.js", "fetch(`/api/teams/${encodeURIComponent(team)}/start`"): "the handler's work_start, after `pressed`",
    ("app.js", 'fetch("/api/ledger/start"'): "the handler's ledger_start, after `pressed`",
    ("app.js", "fetch(`/api/sessions/${encodeURIComponent(id)}/paths`"): "a read: the paths a screen names",
    ("app.js", 'fetch("/api/paths"'): "a read: the paths a screen names",
    ("app.js", 'fetch("/api/settings/person"'): "the Fit's kept grid, sent on the bridge's answer",
    ("sw.js", 'fetch("/api/settings/push_subscribe"'): "the service worker's resubscribe: no page, no press",
}


def test_every_write_the_page_sends_is_timed_or_named_as_no_press():
    """A press the page sends a request for is timed (§4.5 *Responsiveness*, TD-3191): every raw `fetch` that writes
    — any method but GET — in the page's scripts is one `UNTIMED_SENDS` names, each with its reason; every other goes
    through `clock.fetch`, `clock.sent` or the press handler."""
    from pathlib import Path

    static = Path(timing.__file__).parent / "static"
    found = []
    for name in ("app.js", "team.js", "flows.js", "builtins.js", "sw.js"):
        js = (static / name).read_text()
        for m in re.finditer(r"(?<![\w.])fetch\(", js):
            call = js[m.start() : m.start() + 400]
            stmt = call[: call.find(";") + 1] if ";" in call else call
            if re.search(r'method:\s*"(POST|PUT|PATCH|DELETE)"', stmt):
                found.append((name, call))
    named = []
    for name, call in found:
        hits = [k for k in UNTIMED_SENDS if k[0] == name and call.startswith(k[1])]
        assert len(hits) == 1, f"{name}: an untimed write — time it, or name it in UNTIMED_SENDS: {call[:120]!r}"
        named.append(hits[0])
    assert sorted(set(named)) == sorted(UNTIMED_SENDS)  # nothing named that no longer sends
    js = (static / "app.js").read_text()
    tail = js[js.index("clock.refused = refusedOn; clock.moving = moving;") :]
    assert tail.index("AO.pressTimed(clock);") < tail.index("\n  });")  # in the handler's own `finally`


def test_a_send_leaves_its_server_figures_in_the_press_file_and_no_other_route_does(tmp_path, monkeypatch):
    """§4.5 *A send's own time* (TD-4790): the session route's `send` alone leaves a line `{at, route, ms}` with the
    steps of its `Server-Timing`, a refused one too; no `control`, so the presses `GET /api/timing` answers and the
    smoke's medians are the same with it there."""
    monkeypatch.setattr(timing, "PRESSES", {})
    monkeypatch.setattr(timing, "_LOADED", {})
    c = _client(monkeypatch, tmp_path, [])
    assert _beacon(c, control="send", answer_ms=1500.0).status_code == 200
    press = tmp_path / "home" / timing.FILE
    from test_smoke import sm

    before = c.get("/api/timing").json()["presses"], sm.slow_presses(press)
    c.post("/api/sessions/ao-x/kill", json={})
    c.post("/api/rank/move", content=b"not json")
    assert len(press.read_text().splitlines()) == 1, "only the beacon's line"
    r = c.post("/api/sessions/ao-x/send", json={"text": "go"})
    header = _steps(r.headers["server-timing"])
    assert {"rpc_send", "lag", "total"} <= set(header)
    lines = [json.loads(ln) for ln in press.read_text().splitlines()]
    assert len(lines) == 2
    assert set(lines[1]) == {"at", "route", "ms"} and lines[1]["route"] == "POST /api/sessions/{sid}/send"
    assert set(lines[1]["ms"]) == set(header) and "control" not in lines[1]
    assert (c.get("/api/timing").json()["presses"], sm.slow_presses(press)) == before
    # a restart's read passes over it too
    timing.PRESSES.clear()
    timing._LOADED.clear()
    assert (c.get("/api/timing").json()["presses"], sm.slow_presses(press)) == before

    async def refused(scope, receive, send):
        await send({"type": "http.response.start", "status": 409, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    route = next(r for m, p, r in _press_routes(c.app) if p == "/api/sessions/{sid}/{action}")
    monkeypatch.setattr(route, "app", refused)
    assert c.post("/api/sessions/ao-x/send", json={}).status_code == 409, "a refused send is timed and kept too"
    assert len(press.read_text().splitlines()) == 3


def test_a_press_file_that_cannot_be_written_is_logged(tmp_path, monkeypatch):
    said: list[str] = []  # uvicorn's logger may not propagate to `caplog` once a server has configured it
    monkeypatch.setattr(timing.log, "warning", lambda msg, *a, **k: said.append(msg % a))
    monkeypatch.setattr(timing, "_LOADED", {})
    (tmp_path / "home").write_text("a file where the home should be")
    timing.keep_route(tmp_path / "home", "POST /api/sessions/{sid}/send", {"total": 1.0})
    assert len(said) == 1 and "were not kept" in said[0]
