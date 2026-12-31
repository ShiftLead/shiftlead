"""TD-2887, design §4.9 *Room on a host*, *What waits is said*, *A ref's time, and its lapse*, §4.5a *Inbox row:
waiting for room*: what the home keeps of the starts it held for room (`room_waits` on the `host` record), when the
row is raised and when it ends, `ao disk`'s lines, `ao new`'s warning and the New session form's note.

The clock is the test's: `Sim` returns passes and renews running ones at given minutes, through the same functions
the host agent calls (`roomwait.merge` when a repo's pass returns, `roomwait.renew` for each minute its pass is left
out), and reads the row as every reader does (`roomwait.standing`, `roomwait.due`)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homes_stub import NoHomes

from sessionorc import agent_stage, hosts, roomwait
from sessionorc.agent_stage import StageMixin

pytestmark = pytest.mark.unit

T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
FULL = {"host": "kmaster", "why": "full", "live": 30, "cap": 30, "share_free": 0.34}


def at(minute: float) -> datetime:
    return T0 + timedelta(minutes=minute)


def held(ref: str, scope: str, host: str = "kmaster", room: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"ref": ref, "scope": scope, "room": {**(room or FULL), "host": host}}


class Sim:
    """`room_waits` under a clock: `ret` is a repo's pass returning, `run` a minute its next pass is still out."""

    def __init__(self) -> None:
        self.waits: dict[str, Any] = {}
        self.told: list[tuple[str, str]] = []  # (host, since) of each row raised, as the notify pass keys it

    def ret(
        self,
        minute: float,
        repo: str = "shiftlead",
        held: tuple[dict[str, Any], ...] = (),
        unread: tuple[str, ...] = (),
        settled: tuple[str, ...] = (),
        started: tuple[str, ...] | None = ("core",),
    ) -> None:
        self.waits = roomwait.merge(self.waits, repo, held, unread, settled, started, at(minute))
        self.look(minute)

    def run(self, minute: float, repo: str = "shiftlead", covers: frozenset[str] | None = None) -> None:
        got = roomwait.renew(self.waits, repo, covers if covers is not None else _covers(), at(minute))
        if got is not None:
            self.waits = got
        self.look(minute)

    def look(self, minute: float) -> None:
        for host, wait in self.rows(minute).items():
            key = (host, str(wait["since"]))
            if key not in self.told:
                self.told.append(key)

    def rows(self, minute: float) -> dict[str, Any]:
        now = at(minute)
        return {h: w for h, w in roomwait.standing(self.waits, now).items() if roomwait.due(w, now)}

    def refs(self, minute: float, host: str = "kmaster") -> list[str]:
        wait = roomwait.standing(self.waits, at(minute)).get(host) or {}
        return [r for k in (wait.get("repos") or {}).values() for r in k["refs"]]

    def since(self, host: str = "kmaster") -> str | None:
        return (self.waits.get(host) or {}).get("since")


def _covers(*teams: str, jobs: bool = True) -> frozenset[str]:
    names = teams or ("core",)
    return roomwait.covers(names, set(names), jobs)


def test_a_refusal_each_pass_for_15_minutes_raises_the_row_once() -> None:
    sim = Sim()
    for m in range(0, 31):
        sim.ret(m, held=(held("TD-5", "team:core"),), settled=("team:core",))
        assert bool(sim.rows(m)) == (m >= 15), m
    assert sim.told == [("kmaster", roomwait.iso(T0))], "one row, its spell's since unchanged"


def test_six_minute_passes_raise_the_row_once_at_15_minutes() -> None:
    sim = Sim()
    for m in range(0, 37):
        if m % 6 == 0:
            sim.ret(m, held=(held("TD-5", "team:core"),), settled=("team:core",))
        else:
            sim.run(m)
        assert bool(sim.rows(m)) == (m >= 15), m
    assert sim.told == [("kmaster", roomwait.iso(T0))]


def test_a_40_minute_pass_keeps_the_refs_and_their_since_then_they_lapse_30_minutes_after_it_returns() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"),), settled=("team:core",))
    since = sim.since()
    for m in range(1, 40):  # the next pass, out for 40 minutes, renewed each minute it is left out
        sim.run(m)
        assert sim.refs(m) == ["TD-5"] and sim.since() == since, m
    sim.ret(40, held=(), unread=(), settled=())  # it returns holding none of them, settling none (its team unread)
    assert sim.refs(40) == ["TD-5"] and sim.since() == since
    for m in range(41, 80):  # later passes run long too: none renews what the last returned pass did not hold
        sim.run(m)
    assert sim.refs(69) == ["TD-5"], "within 30 minutes of its last renewal"
    assert sim.refs(70) == [] and sim.rows(70) == {}, "lapsed for every reader"
    assert sim.told == [("kmaster", since)]


def test_a_stopped_teams_audit_is_renewed_by_no_pass_and_drops_at_the_first_return_after_the_stop() -> None:
    sim = Sim()
    for start in (0, 30):  # one pass every 30 minutes, each running 6
        for m in range(start + 1, start + 6):
            sim.run(m)
        sim.ret(start + 6, held=(held("audit:core/nightly", "audits:core"),), settled=("audits:core",))
    assert sim.rows(36), "held for 30 minutes: the row stands"
    # the team is stopped (still switched): the next pass is handed it not started, so covers nothing of it
    stopped = roomwait.covers(("core",), set(), jobs=True)
    before = dict(sim.waits["kmaster"]["repos"]["shiftlead"]["refs"]["audit:core/nightly"])
    for m in range(61, 66):
        sim.run(m, covers=stopped)
        assert sim.waits["kmaster"]["repos"]["shiftlead"]["refs"]["audit:core/nightly"] == before, m
    sim.ret(66, held=(), started=())
    assert sim.refs(66) == [] and sim.rows(66) == {}, "the row ends at the first pass after the stop"


def test_a_team_taken_out_of_the_switched_teams_drops_its_refs_at_the_repos_next_pass() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"), held("TD-9", "team:docs")), started=("core", "docs"))
    sim.ret(1, held=(held("TD-9", "team:docs"),), settled=("team:docs",), started=("docs",))
    assert sim.refs(1) == ["TD-9"], "core is handed no more: its refs settle"


def test_a_ref_left_unread_lapses_30_minutes_after_its_time_whatever_runs_after() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"),))
    sim.ret(1, unread=("TD-5",), settled=("team:core",))  # its own step had no reading: kept, its time unchanged
    assert sim.refs(1) == ["TD-5"]
    seen = {}
    for start in range(2, 40, 10):  # later passes each run 10 minutes
        for m in range(start, start + 9):
            sim.run(m)
            seen[m] = sim.refs(m)
        sim.ret(start + 9, unread=("TD-5",))
        seen[start + 9] = sim.refs(start + 9)
    assert seen[30] == ["TD-5"] and seen[31] == [], "30 minutes after it was last held, never renewed"


def test_a_lapsed_ref_is_not_revived_by_a_running_pass() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"),))
    sim.run(31)
    assert "kept" not in sim.waits["kmaster"]["repos"]["shiftlead"]["refs"]["TD-5"]
    assert sim.refs(31) == []


def test_two_repos_td5_on_one_host_print_apart_under_their_names() -> None:
    sim = Sim()
    sim.ret(0, repo="shiftlead", held=(held("TD-5", "team:core"), held("audit:core/nightly", "audits:core")))
    sim.ret(0, repo="samscrape", held=(held("TD-5", "team:scrape"),), started=("scrape",))
    wait = roomwait.standing(sim.waits, at(15))["kmaster"]
    assert roomwait.refs_text(wait) == "samscrape: TD-5; shiftlead: TD-5, audit:core/nightly"
    assert roomwait.row_text("kmaster", wait) == (
        "kmaster: 3 sessions wait for room — full, 30 live of 30 · samscrape: TD-5; shiftlead: TD-5, audit:core/nightly"
    )
    from shiftlead.cli import disk_lines

    lines = disk_lines({"kmaster": {"kinds": {}, "room": FULL, "room_wait": wait}})
    assert "  room: 30 of 30 live, 34% memory free" in lines
    assert any(
        "samscrape: TD-5; shiftlead: TD-5, audit:core/nightly" in ln and "full, 30 live of 30" in ln for ln in lines
    )


def test_the_row_names_three_refs_then_more_and_the_repo_even_alone() -> None:
    sim = Sim()
    refs = tuple(held(f"TD-{n}", "team:core", room={**FULL, "why": "memory", "share_free": 0.14}) for n in range(1, 6))
    sim.ret(0, held=refs)
    wait = sim.rows(15)["kmaster"]
    assert roomwait.row_text("kmaster", wait) == (
        "kmaster: 5 sessions wait for room — memory, 14% free · shiftlead: TD-1, TD-2, TD-3 +2 more"
    )


def test_no_switched_team_or_a_skipped_repo_neither_ends_the_wait_nor_restarts_its_since() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"),), settled=("team:core",))
    since = sim.since()
    sim.ret(5, repo="samscrape", settled=("team:scrape",), started=("scrape",))  # a pass that skipped shiftlead
    # a minute with no switched team calls neither merge nor renew
    sim.ret(10, held=(held("TD-5", "team:core"),), settled=("team:core",))
    assert sim.since() == since and sim.rows(15)


def test_a_returned_pass_that_read_the_scopes_in_full_and_held_nothing_ends_the_wait_at_once() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"), held("audit:core/n", "audits:core"), held("job:sw/a", "jobs:sw")))
    sim.ret(20, settled=("team:core", "audits:core", "jobs:sw"))
    assert sim.waits == {} and sim.rows(20) == {}


def test_an_unread_team_and_a_raised_job_pass_keep_their_refs_and_since() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"), held("job:sw/a", "jobs:sw")))
    since = sim.since()
    sim.ret(5, settled=())  # the team unread (`TeamPass` read false) and the job pass raised: nothing settled
    assert sim.refs(5) == ["TD-5", "job:sw/a"] and sim.since() == since


def test_unread_steps_inside_scopes_read_in_full_are_kept() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"), held("job:sw/a", "jobs:sw"), held("audit:core/n", "audits:core")))
    since = sim.since()
    sim.ret(5, unread=("TD-5", "job:sw/a", "audit:core/n"), settled=("team:core", "jobs:sw", "audits:core"))
    assert sim.refs(5) == ["TD-5", "job:sw/a", "audit:core/n"] and sim.since() == since


def test_a_wait_whose_passes_fail_every_other_time_is_still_told_at_15_minutes() -> None:
    sim = Sim()
    for m in range(0, 16):
        if m % 2:
            sim.ret(m)  # failed: settled nothing, held nothing
        else:
            sim.ret(m, held=(held("TD-5", "team:core"),), settled=("team:core",))
    assert sim.rows(15) and sim.told == [("kmaster", roomwait.iso(T0))]


def test_a_repo_no_pass_reads_lapses_30_minutes_after_its_last_held_ref() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"),))
    sim.ret(4, held=(held("TD-5", "team:core"),))
    assert sim.rows(34) and sim.rows(35) == {}
    assert roomwait.standing(sim.waits, at(35)) == {}, "for every reader, before any write drops it"


def test_a_ref_not_held_again_leaves_the_list_and_a_start_let_through_keeps_the_spell() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"), held("TD-6", "team:core")))
    since = sim.since()
    sim.ret(5, held=(held("TD-6", "team:core"),), settled=("TD-5", "team:core"))  # TD-5 was let through
    assert sim.refs(5) == ["TD-6"] and sim.since() == since


def test_one_repos_pass_holding_nothing_leaves_the_others_wait() -> None:
    sim = Sim()
    sim.ret(0, repo="shiftlead", held=(held("TD-5", "team:core"),))
    sim.ret(0, repo="samscrape", held=(held("TD-5", "team:scrape"),), started=("scrape",))
    since = sim.since()
    sim.ret(5, repo="samscrape", settled=("team:scrape",), started=("scrape",))
    assert list(sim.waits["kmaster"]["repos"]) == ["shiftlead"] and sim.since() == since


def test_a_host_with_none_that_gains_one_starts_a_new_spell() -> None:
    sim = Sim()
    sim.ret(0, held=(held("TD-5", "team:core"),))
    sim.ret(31, held=(held("TD-6", "team:core"),))  # TD-5 lapsed: the host had no wait
    assert sim.since() == roomwait.iso(at(31))


# -- the host agent's wiring: `_stage_repo` merges, `_stage_pass` renews what a running pass covers -------------------


class _Store:
    def __init__(self) -> None:
        self.saved = 0

    def save(self, rec: dict[str, Any], *, quiet: bool = False) -> None:
        self.saved += 1


class _Agent(NoHomes, StageMixin):
    host = "kmaster"

    def __init__(self) -> None:
        self.mode = "home"
        self._first_shape_off = True
        self._repos = {"/c/shiftlead": {"ledger": {"entries": []}, "prs": {"open": [], "recent": []}}}
        self._intent_sent: dict[str, dict] = {}
        self._host_rec: dict[str, Any] = {"teams": {"core": {"started": {"since": "x", "by": "person"}}}}
        self._full_spells: list[dict[str, str]] = []
        self.remote: dict[str, dict] = {}
        self.host_store = _Store()
        self._taken: dict[str, dict] = {}
        self._claims_refused: dict[str, dict] = {}
        self._explained: dict[str, dict] = {}

    async def _retake(self, root: str) -> None:
        pass

    def _outside(self, _root: str, _pr: Any) -> str | None:
        return None

    def _graph(self) -> dict[str, Any]:
        return {}

    async def _host_roster(self, host: str) -> list[str]:
        return []

    def _system_note(self, to: str, text: str, *, team: str | None = None, fold: str | None = None) -> None:
        pass


def test_a_running_pass_renews_what_its_last_return_held_and_a_return_merges(monkeypatch: pytest.MonkeyPatch) -> None:
    release = None
    answers = [
        SimpleNamespace(held=(held("TD-5", "team:core"),), settled=("team:core",), unread_refs=()),
        None,  # the second pass waits on `release`
    ]

    def call(**kw: Any) -> Any:
        got = answers.pop(0)
        if got is None:
            release.wait(10)
            return SimpleNamespace(held=(), settled=("team:core",), unread_refs=())
        return got

    module = SimpleNamespace(call=call, Kept=lambda: SimpleNamespace())
    doc = {"cut_over": "2026-12-01", "teams": {"core": {"repo": "shiftlead", "host": "kmaster", "flow": "build"}}}
    monkeypatch.setattr(agent_stage, "home_call", lambda name: module)
    monkeypatch.setattr(agent_stage.settings_mod, "read", lambda: doc)
    monkeypatch.setattr(hosts, "local_host", lambda: SimpleNamespace(repos=lambda: ["/c/shiftlead"]))
    monkeypatch.setattr(hosts, "nodes", lambda: {})

    async def go() -> None:
        nonlocal release
        import threading

        release = threading.Event()
        agent = _Agent()
        await agent._stage_pass()
        await asyncio.gather(*agent._stage_running().values())
        refs = agent._host_rec["room_waits"]["kmaster"]["repos"]["shiftlead"]["refs"]
        assert list(refs) == ["TD-5"] and "kept" not in refs["TD-5"]
        assert agent._stage_covers["shiftlead"] == frozenset({"team:core", "audits:core"}), "no orders: no jobs"
        await agent._stage_pass()  # the second pass, which waits
        await asyncio.sleep(0.05)
        saved = agent.host_store.saved
        await agent._stage_pass()  # a minute later: left out, its refs renewed
        refs = agent._host_rec["room_waits"]["kmaster"]["repos"]["shiftlead"]["refs"]
        assert "kept" in refs["TD-5"] and agent.host_store.saved == saved + 1
        release.set()
        await asyncio.gather(*agent._stage_running().values())
        assert "room_waits" not in agent._host_rec, "the returned pass read the team in full and held nothing"

    asyncio.run(go())


def test_a_team_handed_stopped_settles_its_refs_when_its_pass_returns() -> None:
    agent = _Agent()
    agent._host_rec["room_waits"] = roomwait.merge(
        {}, "shiftlead", (held("audit:core/n", "audits:core"),), (), (), None, datetime.now(UTC)
    )
    got = SimpleNamespace(held=(), settled=(), unread_refs=())
    agent._room_taken("/c/shiftlead", got, "shiftlead", {"teams": {"core": {}}, "host_teams": {"core": {}}})
    assert "room_waits" not in agent._host_rec and agent.host_store.saved == 1


# -- the readers: the notify pass's row, the Inbox row, `ao new`, the form's note --------------------------------------


def test_the_inbox_row_and_the_message() -> None:
    from sessionorc import notify
    from shiftlead.ui.inbox import room_wait_rows

    waits = roomwait.merge({}, "shiftlead", (held("TD-5", "team:core"),), (), (), None, at(0))
    assert room_wait_rows(waits, at(14)) == []
    (row,) = room_wait_rows(waits, at(15))
    assert row["sid"] == "room_wait:kmaster" and row["row"] == "room_wait" and row["at"] == roomwait.iso(T0)
    assert row["text"] == "kmaster: 1 session waits for room — full, 30 live of 30 · shiftlead: TD-5"
    assert room_wait_rows(waits, at(31)) == [], "it ends when the wait lapses"
    assert notify.room_wait_line("kmaster", waits["kmaster"]).endswith(row["text"])
    assert room_wait_rows({"kmaster": "odd"}, at(15)) == [] and room_wait_rows(None) == []


@pytest.mark.integration
async def test_the_home_tells_one_row_per_host_once_due_and_serves_and_prints_its_waits(agent) -> None:
    now = datetime.now(UTC)
    old = roomwait.merge(
        {}, "r", (held("TD-5", "team:core", host=agent.host),), (), (), None, now - timedelta(minutes=16)
    )
    new = roomwait.merge({}, "r", (held("TD-6", "team:core", host="n1"),), (), (), None, now - timedelta(minutes=2))
    stale = roomwait.merge({}, "r", (held("TD-7", "team:core", host="n2"),), (), (), None, now - timedelta(minutes=31))
    agent._host_rec["room_waits"] = {**old, **new, **stale}
    rows = agent._notify_rows()
    row = rows[f"room_wait:{agent.host}"]
    assert row.snooze == f"room_wait:{agent.host}|room_wait" and row.began == old[agent.host]["since"]
    assert "1 session waits for room" in row.line and "r: TD-5" in row.line
    assert "room_wait:n1" not in rows and "room_wait:n2" not in rows, "under 15 minutes, and lapsed"
    served = (await agent.rpc_host())["room_waits"]
    assert sorted(served) == [agent.host, "n1"], "a lapsed ref is read by no reader"
    disk = await agent.rpc_disk(host=agent.host)
    assert disk["room_wait"]["repos"]["r"]["refs"].keys() == {"TD-5"} and "live" in disk["room"]
    await agent.rpc_attention_snooze(f"room_wait:{agent.host}", "room_wait", "2099-01-01T00:00:00Z")
    assert agent._notify_snoozed(agent._notify_rows()[f"room_wait:{agent.host}"], now), "never told while snoozed"


def test_ao_new_prints_the_room_as_a_warning_and_the_form_says_it_under_start() -> None:
    assert (
        roomwait.room_words({"host": "kmaster", "why": "full", "live": 31, "cap": 30})
        == "kmaster is full: 31 live of 30"
    )
    assert roomwait.room_words({"host": "kmaster", "why": "memory", "share_free": 0.14}) == (
        "kmaster is short of memory: 14% free"
    )
    assert roomwait.room_words(None) == "" and roomwait.room_words({"room": True, "why": None}) == ""
    assert roomwait.room_line({"live": 28, "cap": 30, "share_free": 0.34}) == "room: 28 of 30 live, 34% memory free"
    assert roomwait.room_line({"live": 3, "cap": 30, "share_free": None}) == "room: 3 of 30 live, no memory reading"


def test_ao_new_starts_over_the_limit_and_warns(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    from sessionorc import teamstore
    from shiftlead import cli

    room = {"host": "kmaster", "why": "full", "live": 31, "cap": 30, "share_free": 0.4, "room": False}

    def call(method: str, **kw: Any) -> Any:
        if method == "create":
            return {"id": "w", "name": "w", "adapter": "claude-code", "dir": kw["dir"], "state": "idle", "room": room}
        return {"claude-code": "claude-code:main"} if method == "last_login" else {}

    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    monkeypatch.setattr(cli.hosts, "local_host", lambda: SimpleNamespace(name="kmaster", repos=lambda: {}))
    monkeypatch.setattr(cli, "call_sync", call)
    assert cli.cmd_new(cli.build_parser().parse_args(["new", "w", "-d", "/tmp"])) == 0
    out = capsys.readouterr()
    assert "warning: kmaster is full: 31 live of 30" in out.err and "w  (claude-code, /tmp)" in out.out


def test_the_forms_room_note_reads_the_picked_host(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from sessionorc.client import AgentError
    from shiftlead.ui import app as uiapp

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    (home / "hosts.yml").write_text("local:\n  name: kmaster\n  local: true\n")
    rooms = {
        "": {"host": "kmaster", "room": False, "why": "full", "live": 30, "cap": 30, "share_free": 0.5},
        "node1": {"host": "node1", "room": False, "why": "memory", "live": 2, "cap": 30, "share_free": 0.14},
        "node2": {"host": "node2", "room": True, "why": None, "live": 2, "cap": 30, "share_free": 0.6},
    }
    asked: list[str] = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call(self, method, **params):
            if method != "host_room":
                return {}
            asked.append(params["host"])
            if params["host"] == "silent":
                raise AgentError("silent did not answer")
            return rooms[params["host"]]

    monkeypatch.setattr(uiapp, "LocalClient", FakeClient)
    with TestClient(uiapp.create_app()) as c:
        assert c.get("/api/room").json()["note"] == "kmaster is full: 30 live of 30 — this session starts over it"
        assert c.get("/api/room", params={"host": "kmaster"}).json()["note"].startswith("kmaster is full")
        assert c.get("/api/room", params={"host": "node1"}).json()["note"] == (
            "node1 is short of memory: 14% free — this session starts anyway"
        )
        assert c.get("/api/room", params={"host": "node2"}).json()["note"] == ""
        assert c.get("/api/room", params={"host": "silent"}).json()["note"] == ""
        page = c.get("/new").text
        assert 'id="roomnote"' in page
    assert asked[:3] == ["", "", "node1"]
