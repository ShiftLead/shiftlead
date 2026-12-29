"""Room on a host, as `stage_tick.run` wires it (design §4.9 *Room on a host*, *The order a short room is shared in*,
TD-2512, built by TD-2886): the four sweeps in their order, one `room_out` handed to every stage's, job's and audit's
start of the pass, and each team's one `Room` read as the pass begins, whether or not its entries can be read."""

from __future__ import annotations

from typing import Any

import pytest
import test_stage_tick as st
from test_stage_tick import TEAM, a_pass, git, never

from shiftlead import stage_pass, stage_size, stage_tick
from shiftlead.stage_pass import Reach, RepoPass
from shiftlead.stage_tick import Kept
from shiftlead.stagerecord import StageStore

pytestmark = pytest.mark.integration

REPO_PASS = stage_pass.repo_pass
root, quiet = st.root, st.quiet  # its fixtures

STARTED = {"started": {"since": "2026-12-04T10:00:00Z", "by": "person"}}


def wired(at, monkeypatch, teams=("t", "u")) -> tuple[dict[str, Any], dict[str, Any]]:
    """Two started teams, every reach and sweep of the pass recorded rather than run; what the pass is handed."""
    a_pass(at, Kept(), teams={t: TEAM for t in teams})  # the first stores each team's flow
    marks = {t: STARTED for t in teams}
    org = type("Org", (), {"teams": {t: object() for t in teams}})()
    monkeypatch.setattr(stage_tick.orgmod, "with_switched", lambda *_a, **_k: org)
    monkeypatch.setattr(stage_tick.settings_mod, "read", lambda: {"teams": {t: TEAM for t in teams}})
    seen: dict[str, Any] = {"order": [], "outs": [], "carries": [], "rooms": []}
    for name in ("write_techleads", "write_sweepers", "write_prompts", "write_director"):
        monkeypatch.setattr(
            stage_tick.stage_seats,
            name,
            lambda *_a, n=name, **_k: (seen["order"].append("seats") if n == "write_techleads" else None) or [],
        )
    nothing = Reach(gate=None, land=None, start=never, claim=never, end=never)  # type: ignore[arg-type]

    def stage_reach(*_a: Any, room_out: Any = None, **_k: Any) -> Reach:
        seen["outs"].append(("stage", room_out))
        return nothing

    def repo_pass(_store, _state, flows, _facts, _sessions, reach, *, which, carry, **_k) -> RepoPass:
        seen["order"].append(which)
        seen["carries"].append(carry)
        for team in flows:
            reach(team, {})
        return RepoPass()

    def job_reach(*_a: Any, room_out: Any = None, **_k: Any) -> str:
        seen["outs"].append(("job", room_out))
        return "reach"

    def audit_pass(_store, _f, reach, rooms=None):
        seen["order"].append("audits")
        seen["rooms"].append(rooms)
        reach.start("t", "docs", None, None)
        return ()

    def start(_call, _org, _team, _got, room_out=None, freed=False):
        seen["outs"].append(("audit", room_out))
        return None

    monkeypatch.setattr(stage_tick.stage_pass, "reach_for", stage_reach)
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", repo_pass)
    monkeypatch.setattr(stage_tick.stage_job_tick, "reach_for", job_reach)
    monkeypatch.setattr(stage_tick.stage_job_tick, "run", lambda *_a, **_k: seen["order"].append("jobs") or {})
    monkeypatch.setattr(stage_tick.stage_audit_pass, "audit_pass", audit_pass)
    monkeypatch.setattr(stage_tick.stage_audit_start, "launch", lambda *_a, **_k: "launch")
    monkeypatch.setattr(stage_tick.stage_start, "start", start)
    git(at, "fetch", "-q", "origin")
    given = {
        "teams": {t: TEAM for t in teams},
        "call": lambda method, **_k: {"team_marks": marks} if method == "host" else {},
        "host_teams": marks,
        "orders": [],
        "pr_orders": [],
        "boards": {"boards": []},
    }
    return seen, given


def test_two_teams_open_records_then_the_seats_jobs_then_both_teams_new_entries_then_the_audits(
    root,
    quiet,
    monkeypatch,
):
    """§4.9 *The order a short room is shared in*: within a repo, a job takes a place before either team's new entry,
    and the audits come after both."""
    seen, given = wired(root, monkeypatch)
    a_pass(root, Kept(), **given)
    assert seen["order"] == ["open", "seats", "jobs", "new", "audits"]
    first, second = seen["carries"]
    assert first is second, "the open sweep's carry, each team's `Room` in it, is the new sweep's"
    assert seen["rooms"] == [first.rooms], "and the audits'"


def test_one_room_out_is_handed_to_every_stages_jobs_and_audits_start_of_the_pass(root, quiet, monkeypatch):
    seen, given = wired(root, monkeypatch)
    a_pass(root, Kept(), **given)
    kinds = {kind for kind, _out in seen["outs"]}
    assert kinds == {"stage", "job", "audit"}
    outs = [out for _kind, out in seen["outs"]]
    assert isinstance(outs[0], dict) and all(out is outs[0] for out in outs)
    a_pass(root, Kept(), **given)  # a later pass has its own, empty
    assert seen["outs"][-1][1] is not outs[0] and seen["outs"][-1][1] == {}


def test_each_teams_room_is_read_as_the_pass_begins_though_its_entries_are_not_read(root, quiet, monkeypatch):
    """A team whose facts read none (its pull requests, or origin's branches, unread) still has its `Room`, so its
    audits are counted and may start."""
    seen, given = wired(root, monkeypatch)
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", REPO_PASS)
    monkeypatch.setattr(stage_tick.stage_pass, "repo_facts", lambda *_a, **_k: None)
    got = a_pass(root, Kept(), **given)
    assert set(got.unread) == {"t", "u"}, "neither team's entries were read"
    (rooms,) = seen["rooms"]
    assert set(rooms) == {"t", "u"} and all(isinstance(r, stage_size.Room) for r in rooms.values())
    assert {"audits:t", "audits:u"} <= set(got.settled)


def test_a_team_whose_room_cannot_be_read_settles_no_wait_of_its_audits(root, quiet, monkeypatch):
    seen, given = wired(root, monkeypatch)
    assert "audits:t" in a_pass(root, Kept(), **given).settled
    monkeypatch.setattr(stage_tick.stage_pass, "read_rooms", lambda *_a: {})
    got = a_pass(root, Kept(), **given)
    assert not any(s.startswith("audits:") for s in got.settled)


def test_read_rooms_counts_each_teams_open_records_and_reads_none_where_the_records_fail(root, monkeypatch):
    store = StageStore(root)
    store.put_entry({"id": "TD-1", "team": "t", "stage": "build", "holder": "h-1"}, "test")
    limits = {"t": stage_size.Limits({}, 2), "u": stage_size.Limits()}
    flows = {"t": (None, ()), "u": (None, ())}
    rooms = stage_pass.read_rooms(store, flows, limits)
    assert rooms["t"].total() == 1 and rooms["u"].total() == 0

    def boom():
        raise ValueError("bad json")

    monkeypatch.setattr(store, "entries", boom)
    assert stage_pass.read_rooms(store, flows, limits) == {}


def test_the_jobs_and_audits_of_a_pass_are_handed_the_filing_merge_check(root, quiet, monkeypatch):
    """§4.9c *A later run adds to an open entry in place of filing another*: both merges make the test again."""
    seen, given = wired(root, monkeypatch)

    def check(_number: int) -> None:
        return None

    handed: list[object] = []
    monkeypatch.setattr(stage_tick, "_begun", lambda *_a: check)
    monkeypatch.setattr(stage_tick.stage_job_tick, "run", lambda *_a, begun, **_k: handed.append(begun) or {})
    monkeypatch.setattr(
        stage_tick.stage_audit_pass, "audit_pass", lambda _s, _f, reach, _r: handed.append(reach.begun) or ()
    )
    a_pass(root, Kept(), **given)
    assert handed == [check, check]
