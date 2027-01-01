"""One repo's stage pass as the tick calls it (design §4.9c *The home acts only where no session will*, TD-2051): a
switched team's flow found and checked, its records read against it, and no session started for a team not started."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from sessionorc import paths
from shiftlead import flow3, stage_end, stage_merge, stage_pass, stage_size, stage_tick, stagerecord
from shiftlead.stage_fetch import flow_doc_of
from shiftlead.stage_pass import RepoPass
from shiftlead.stage_tick import Kept, flow_now, run
from shiftlead.stagerecord import StageStore, flow_version, new_record

README = "# Ledger\n\nLedgerboard: 2\n"
ENTRY = "## TD-7: Entry 7\n\n**Priority:** Low\n**Owner:** grinder\n**Kind:** build\n**Status:** Open\n\n**Why:** x.\n"
TEAM = {"repo": "r", "host": "h", "flow": "build"}


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def root(tmp_path: Path) -> Path:
    origin, root = tmp_path / "o.git", tmp_path / "r"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "remote", "add", "origin", str(origin))
    for rel, text in {"docs/ledger/README.md": README, "docs/ledger/TD-7.md": ENTRY}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "ledger")
    git(root, "push", "-q", "origin", "main")
    StageStore(root).ensure_branch()
    return root


@pytest.fixture
def quiet(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The person read as given, and a gate and land that record that they were made rather than run the cadence."""
    made: list[str] = []

    def gate_and_land(where: Any) -> tuple[Any, Any]:
        made.append(str(where))
        return (lambda _pr, _head: None), (lambda _pr, _head: None)

    monkeypatch.setattr(stage_end, "_person_of", lambda _root: "paul")
    monkeypatch.setattr(stage_merge, "gate_and_land", gate_and_land)
    return made


def never(*_a: Any, **_k: Any) -> Any:
    raise AssertionError("the pass reached the host agent")


def a_pass(root: Path, kept: Kept, **over: Any) -> Any:
    args: dict[str, Any] = {
        "root": root,
        "teams": {"t": TEAM},
        "entries": [{"id": "TD-7", "kind": "build", "owner": "grinder", "pickable": "yes"}],
        "prs": {"open": [], "recent": []},
        "graph": {},
        "snapshotted": (),
        "checkouts": {},
        "host_teams": None,
        "local": "h",
        "call": never,
        "kept": kept,
    }
    return run(**{**args, **over})


@pytest.mark.unit
def test_a_builtin_flow_is_found_in_the_package_and_passes_its_check(root: Path) -> None:
    text, problems = flow_now(root, "build")
    assert flow3.is_format3(text) and problems == ()


@pytest.mark.unit
def test_a_repo_flow_runs_only_where_it_is_format_3(root: Path) -> None:
    d = root / flow3.REPO_DIR / "mine"
    d.mkdir(parents=True)
    (d / flow3.FILE).write_text("stages: []\n", encoding="utf-8")
    assert flow_now(root, "mine") == (None, (f"flow mine ({d}) is not a format-3 flow",))
    built = (flow3.PACKAGE_DIR / "build" / flow3.FILE).read_text(encoding="utf-8")
    (d / flow3.FILE).write_text(built, encoding="utf-8")
    assert flow_now(root, "mine")[0] == built
    assert flow_now(root, "") == (None, ("the team names no flow",))
    assert flow_now(root, "nowhere") == (None, ("flow nowhere is not found",))


@pytest.mark.unit
def test_the_orgs_flow_shadows_the_repos_and_a_name_never_leaves_the_flows(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))  # its org flow stays out of the shared home
    built = (flow3.PACKAGE_DIR / "build" / flow3.FILE).read_text(encoding="utf-8")
    mine, org = root / flow3.REPO_DIR / "mine", paths.home() / "flows" / "mine"
    for d in (mine, org):
        d.mkdir(parents=True)
        (d / flow3.FILE).write_text(built, encoding="utf-8")
    assert stage_tick.flow_file(root, "mine") == (org / flow3.FILE, "org", None)
    (root / "x").mkdir()
    (root / "x" / flow3.FILE).write_text(built, encoding="utf-8")
    for name in ("../../x", "/abs", ".hidden"):
        assert stage_tick.flow_file(root, name) is None


@pytest.mark.integration
def test_a_pass_reads_a_switched_team_stores_its_flow_and_starts_nothing(root: Path, quiet: list[str]) -> None:
    kept = Kept()
    got = a_pass(root, kept)
    assert got is not None and got.unread == () and list(got.teams) == ["t"]
    store = StageStore(root)
    assert store.flow("t") == (flow3.PACKAGE_DIR / "build" / flow3.FILE).read_text(encoding="utf-8")
    assert store.entry("TD-7") is None, "no team is started, so nothing is offered"
    assert got.tell == {}
    a_pass(root, kept)
    assert len(quiet) == 1, "one gate and land per repo, kept between passes"


@pytest.mark.integration
def test_a_pass_with_nothing_to_do_asks_origin_for_the_state_branch_once(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """§4.9c *The records are read once* (TD-2586): the pass's start asks origin, and every read after it, the teams',
    the jobs' and the audits', is answered from the held tip."""
    from shiftlead import stagerecord

    orders = {"orders": [], "pr_orders": [], "boards": {"boards": []}}
    a_pass(root, Kept(), **orders)  # the first stores the team's flow
    asked: list[list[str]] = []
    real = stagerecord.subprocess.run

    def counted(argv: Any, *a: Any, **k: Any) -> Any:
        if "ls-remote" in argv and stagerecord.REF in argv:
            asked.append(list(argv))
        return real(argv, *a, **k)

    monkeypatch.setattr(stagerecord.subprocess, "run", counted)
    got = a_pass(root, Kept(), **orders)
    assert got is not None and got.unread == ()
    assert len(asked) == 1


@pytest.mark.integration
def test_a_pass_returns_what_has_begun_from_the_records_as_its_sweeps_left_them(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """§4.4 *Work already begun is counted apart* (TD-3530): `taken` is read once every sweep is done, so a record a
    sweep of this pass opens is marked on it and one it closes is not, and a pull request the offer waits on is."""
    kept = Kept()
    a_pass(root, kept)  # stores the team's flow
    store = StageStore(root)

    def put(tid: str, **over: Any) -> None:
        record = {**new_record(tid, "build", "build", team="t"), **over}
        store.put_entry(record, "test")

    put("TD-2", holder="s1")

    def repo_pass(*_a: Any, which: str, **_k: Any) -> RepoPass:
        if which == "new":  # the last of the teams' sweeps: one record opens and one closes
            put("TD-1", waits="merging")
            put("TD-2", closed_at="2026-12-01T00:00:00Z")
        return RepoPass()

    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", repo_pass)
    head = {"head": "a" * 40, "filing": False, "filing_head": "a" * 40}
    draft = {"number": 7, "branch": "td-7-work", "state": "open", "draft": True, **head}
    got = a_pass(root, kept, prs={"open": [draft], "recent": []})
    assert got is not None and got.taken is not None
    assert {tid: (m["by"], m["why"]) for tid, m in got.taken.items()} == {
        "TD-1": ("stage", "at Build, merging"),
        "TD-7": ("pr", "#7 is a draft"),
    }


@pytest.mark.integration
def test_a_flow_not_found_is_told_once_and_its_team_has_no_reading(root: Path, quiet: list[str]) -> None:
    kept = Kept()
    gone = {"t": {**TEAM, "flow": "nowhere"}}
    first = a_pass(root, kept, teams=gone)
    assert first.unread == ("t",) and first.tell == {"t": ("flow nowhere is not found",)}
    assert a_pass(root, kept, teams=gone).tell == {}, "told once until it passes again"


@pytest.mark.unit
def test_an_unreadable_ledger_or_person_reads_no_record(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stage_tick, "kept_ledger", lambda *_a: None)
    assert a_pass(root, Kept()) is None
    monkeypatch.undo()

    def refuse(_root: Any) -> str:
        raise stage_end.Refused("the repo's board names no person to ask")

    monkeypatch.setattr(stage_end, "_person_of", refuse)
    assert a_pass(root, Kept()) is None


@pytest.mark.integration
def test_origins_branches_are_read_once_a_pass_and_only_for_a_carried_branch(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A moved entry's carried branch counts as still pushed only by origin's reading (TD-2051): read once a pass,
    only where a closed record carries a branch, and a pass that cannot read it has no reading of the team."""
    reads: list[Path] = []
    given: list[Any] = []

    def pushed(at: Path) -> frozenset[str] | None:
        reads.append(at)
        return answer

    def facts(*_a: Any, **kw: Any) -> None:
        given.append(kw["branches"])
        return None

    monkeypatch.setattr(stage_tick, "pushed_branches", pushed)
    monkeypatch.setattr(stage_tick.stage_pass, "repo_facts", facts)
    two = {"t": TEAM, "u": {**TEAM, "flow": "build"}}
    answer: frozenset[str] | None = frozenset({"td7-x"})
    a_pass(root, Kept(), teams=two)
    assert reads == [] and given == [frozenset(), frozenset()], "no record carries a branch: origin is not asked"
    monkeypatch.setattr(stage_tick, "carries_branch", lambda _records: True)
    given.clear()
    a_pass(root, Kept(), teams=two)
    assert reads == [root] and given == [answer, answer], "asked once for the two teams"
    answer, given[:] = None, []
    got = a_pass(root, Kept(), teams=two)
    assert given == [] and got is not None and set(got.unread) == {"t", "u"}


@pytest.mark.unit
def test_each_teams_facts_read_its_own_started_mark(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A team's facts may start a session only by the home's started mark in its `host` record (§4.9d *Started is a
    mark the home keeps*, TD-2065): a started team's yes, a team the person stopped and one with no record no."""
    given: dict[str, bool] = {}

    def facts(*_a: Any, **kw: Any) -> None:
        given[kw["team"]] = kw["started"]
        return None

    monkeypatch.setattr(stage_tick.stage_pass, "repo_facts", facts)
    three = {"t": TEAM, "u": TEAM, "v": TEAM}
    marks = {"t": {"started": {"since": "x", "by": "person"}}, "u": {"stopped": {"at": "x", "by": "person"}}}
    a_pass(root, Kept(), teams=three, host_teams=marks)
    assert given == {"t": True, "u": False, "v": False}


@pytest.mark.unit
def test_the_hosts_full_disk_spells_reach_each_teams_facts(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """§4.9c act 4 (TD-3461): the home's spells by host are handed to the facts an entry's holder is read with."""
    given: list[Any] = []

    def facts(*_a: Any, **kw: Any) -> None:
        given.append(kw["disk_full"])
        return None

    monkeypatch.setattr(stage_tick.stage_pass, "repo_facts", facts)
    a_pass(root, Kept(), disk_full={"h": [{"since": "x"}]})
    assert given == [{"h": [{"since": "x"}]}]


@pytest.mark.unit
def test_each_teams_facts_carry_its_own_numbers(root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """A team's numbers reach its facts, so the pass counts each offer against them (§4.9d *Sessions at once*,
    TD-2065): one stage's number and the team limit, and a team that sets neither."""
    given: dict[str, Any] = {}

    def facts(*_a: Any, **kw: Any) -> None:
        given[kw["team"]] = kw["limits"]
        return None

    monkeypatch.setattr(stage_tick.stage_pass, "repo_facts", facts)
    a_pass(root, Kept(), teams={"t": {**TEAM, "at_once": {"build": 3}, "most": 4}, "u": TEAM})
    assert given == {"t": stage_size.Limits({"build": 3}, 4), "u": stage_size.Limits()}


@pytest.mark.unit
def test_a_team_launches_from_the_flow_the_pass_runs(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """TD-2051: the reach launches from the doc it is given (the last good copy while the flow fails its check), its
    briefs from the flow's directory as found now, and only from the standard briefs where no flow file is found."""
    given: list[Any] = []
    monkeypatch.setattr(stage_tick.stage_pass, "reach_for", lambda *a, **k: given.append((a[3], k)) or "reach")
    org = type("Org", (), {"teams": {"t": object()}})()
    copy = {"format": 3, "name": "kept", "stages": []}
    got = stage_tick._reach(never, root, {**TEAM, "flow": "nowhere"}, "h", Kept(), "t", lambda: org, copy)
    assert got == "reach" and given[0][0] == copy and given[0][1]["place"] == "package"
    assert given[0][1]["flow_dir"] is None
    d = root / flow3.REPO_DIR / "failing"
    d.mkdir(parents=True)
    (d / flow3.FILE).write_text("not: a flow\n", encoding="utf-8")
    stage_tick._reach(never, root, {**TEAM, "flow": "failing"}, "h", Kept(), "t", lambda: org, copy)
    assert given[1][0] == copy and given[1][1]["place"] == "repo" and given[1][1]["flow_dir"] == d
    assert callable(given[0][1]["head"]), "an entry's merge reads a lagging head again by its number (TD-2772)"
    alone = stage_tick._reach(never, root, TEAM, "h", Kept(), "u", lambda: org, copy)
    assert callable(alone.head)
    assert len(given) == 2 and alone.start("build", object()) is None, "a team the org lacks starts nothing"
    assert alone.briefs is None and alone.spent is None, "nor reads a brief to hash (TD-2158)"


@pytest.mark.unit
def test_a_team_the_org_lacks_still_closes_its_finished_sessions(root: Path) -> None:
    """TD-2627: the reach for a team the org does not define carries `finish`, so a finished holder is read and
    closed (§4.9c act 5 *A finished session is closed too*)."""
    seen: list[tuple[str, dict[str, Any]]] = []

    def call(method: str, **kw: Any) -> dict[str, Any]:
        seen.append((method, kw))
        return {"state": "idle", "unattended": True, "since": "2026-11-30T10:00:00Z"} if method == "get" else {}

    org = type("Org", (), {"teams": {}})()
    alone = stage_tick._reach(call, root, TEAM, "h", Kept(), "u", lambda: org, {})
    assert alone.finish is not None and alone.finish("s1", "2026-11-30T10:00:00Z||")
    assert [(m, kw["id"]) for m, kw in seen] == [("get", "s1"), ("close", "s1")]


# -- the built-in seats' jobs (TD-2053) -------------------------------------------------------------------------------


@pytest.mark.integration
def test_without_the_reading_of_orders_no_job_is_passed_over(root: Path, quiet: list[str]) -> None:
    assert a_pass(root, Kept()).jobs == {}


@pytest.mark.integration
def test_with_the_orders_both_seats_are_passed_over_and_nothing_starts(root: Path, quiet: list[str]) -> None:
    orders = [{"id": "board:1a2b3c4d", "decided": {"date": "2026-11-24"}}]
    prs = [{"id": "pr:4", "pr": 4, "pr_order": True, "red_since": "2026-11-24"}]
    got = a_pass(
        root,
        Kept(),
        orders=orders,
        pr_orders=prs,
        boards={"boards": []},
        prs={"open": [{"number": 4, "state": "open"}], "recent": []},
    )
    assert set(got.jobs) == {"board-answers", "unheld-pull-requests", "explainer"}
    assert [s.key for s in got.jobs["board-answers"]] == ["board-1a2b3c4d"]
    assert all(s.act is None for steps in got.jobs.values() for s in steps), "no team is started"
    assert StageStore(root).jobs() == {}
    assert got.board_waits == {"1a2b3c4d": {"why": "no_team"}}, "rule 13's reading of the line's job (TD-2539)"


def test_without_the_reading_of_orders_rule_13_gets_no_reading(root: Path, quiet: list[str]) -> None:
    assert a_pass(root, Kept()).board_waits is None


@pytest.mark.integration
def test_a_repo_no_team_names_reads_its_lines_jobs_with_no_team_started(root: Path) -> None:
    from shiftlead import stage_job

    store = StageStore(root)
    store.put_job({**stage_job.new_job("board-answers", "00000001", "t", "2026-11-24"), "waits": "merging"}, "test")
    orders = [{"id": "board:1a2b3c4d"}, {"id": "board:00000001"}, {"id": "TD-9"}]
    got = stage_tick.unteamed_waits(root, orders, local="h")
    assert got == {"1a2b3c4d": {"why": "no_team"}, "00000001": {"why": "merging"}}
    assert stage_tick.unteamed_waits(root.parent / "gone", orders, local="h") is None  # unread: the last stands


@pytest.mark.integration
def test_a_job_whose_object_is_gone_is_closed_by_the_tick(root: Path, quiet: list[str]) -> None:
    from shiftlead import stage_job

    StageStore(root).put_job(stage_job.new_job("board-answers", "1a2b3c4d", "t", "2026-11-24"), "test")
    got = a_pass(root, Kept(), orders=[], pr_orders=[], boards={"boards": []})
    assert got.jobs["board-answers"][0].act.case == "object-gone"
    assert StageStore(root).job("board-1a2b3c4d")["closed_at"]


@pytest.mark.integration
def test_a_merging_job_is_landed_through_the_repos_gate_and_land(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from shiftlead import stage_job

    made: list[str] = []
    gated: list[tuple[int, str]] = []
    landed: list[tuple[int, str]] = []

    def gate(pr: int, head: str) -> dict[str, Any]:
        gated.append((pr, head))
        return {"verdict": "pass", "failed": []}

    def gate_and_land(where: Any) -> tuple[Any, Any]:
        made.append(str(where))
        return gate, lambda pr, head: landed.append((pr, head))

    monkeypatch.setattr(stage_end, "_person_of", lambda _root: "paul")
    monkeypatch.setattr(stage_merge, "gate_and_land", gate_and_land)
    record = {
        **stage_job.new_job("unheld-pull-requests", 4, "t", "2026-11-20T00:00:00Z"),
        "pr": 4,
        "stage": "build",
        "waits": "merging",
        "merging": {"head": "f" * 40, "stage": "build", "outcome": "work-pushed"},
    }
    StageStore(root).put_job(record, "test: merging")
    # read open by its number (TD-2579): a merging pull request that cannot be read so has no head, and no gate
    open_row = {"number": 4, "title": "x", "state": "open", "head": "f" * 40}
    monkeypatch.setattr(stage_tick.reports, "pr_state_row", lambda _r, _n: open_row)
    real = stage_tick.stage_pass.repo_pass  # the teams' pass over no team, so it makes no gate and land of its own
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", lambda s, st, _flows, *a, **k: real(s, st, {}, *a, **k))
    kept = Kept()
    a_pass(
        root,
        kept,
        orders=[],
        pr_orders=[],
        boards={"boards": []},
        prs={"open": [{"number": 4, "state": "open", "head": "f" * 40}], "recent": []},
    )
    assert made == [str(root)] and kept.gate_land is not None, "the pass makes the repo's gate and land once"
    assert gated == [(4, "f" * 40)] and landed == [(4, "f" * 40)], "the job is landed through that gate and land"


PUSHED, LAGGING = "f" * 40, "d" * 40


def _lagging(monkeypatch: pytest.MonkeyPatch) -> tuple[list[int], list[tuple[int, str]], list[tuple[int, str]]]:
    """The pass's reading of the pull request shows a head older than the record's push, its number read again shows
    the pushed one, and the gate passes: the pull requests read again, the gate's runs and the landings."""
    asked: list[int] = []
    gated: list[tuple[int, str]] = []
    landed: list[tuple[int, str]] = []

    def gate(pr: int, head: str) -> dict[str, Any]:
        gated.append((pr, head))
        return {"verdict": "pass", "failed": []}

    monkeypatch.setattr(stage_end, "_person_of", lambda _root: "paul")
    monkeypatch.setattr(stage_merge, "gate_and_land", lambda _where: (gate, lambda pr, h: landed.append((pr, h))))
    monkeypatch.setattr(
        stage_tick.reports, "pr_state_row", lambda _r, n: {"number": n, "title": "x", "state": "open", "head": LAGGING}
    )
    monkeypatch.setattr(stage_merge, "head_of", lambda _root: lambda n: asked.append(n) or PUSHED)
    return asked, gated, landed


@pytest.mark.integration
def test_an_entrys_merge_reads_a_lagging_head_again_through_the_ticks_wiring(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TD-3058: the head reader the tick makes reaches an entry's merge (`_reach` → `reach_for` → `Reach.head` →
    `_make` → `stage_merge.run`), so a reading that lags the push is read again by its number and the merge lands at
    the pushed head rather than being refused (TD-2772)."""
    from shiftlead.stagerecord import new_record

    asked, gated, landed = _lagging(monkeypatch)
    org = type("Org", (), {"teams": {"t": object()}})()  # the team defined, so its reach is `reach_for`'s
    monkeypatch.setattr(stage_tick.orgmod, "with_switched", lambda *_a, **_k: org)
    for name in ("write_techleads", "write_sweepers", "write_prompts", "write_director"):
        monkeypatch.setattr(stage_tick.stage_seats, name, lambda *_a, **_k: [])
    record = {
        **new_record("TD-7", "build", "build", team="t"),
        "pr": 5,
        "waits": "merging",
        "merging": {"head": PUSHED, "stage": "build", "outcome": "work-pushed"},
    }
    StageStore(root).put_entry(record, "test: merging")
    a_pass(root, Kept(), prs={"open": [{"number": 5, "state": "open", "head": LAGGING}], "recent": []})
    got = StageStore(root).entry("TD-7")
    assert 5 in asked, "the merge read its pull request again by its number"
    assert gated == [(5, PUSHED)] and landed == [(5, PUSHED)], "and landed at the pushed head"
    assert all(h.get("outcome") != "refused" for h in got.get("history") or []) and not got.get("counts")


@pytest.mark.integration
def test_a_jobs_merge_reads_a_lagging_head_again_through_the_ticks_wiring(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TD-3058, for a job: the tick hands `stage_job_tick.run` its head reader and `run` hands it on to `merges`, so a
    reading that lags the push is read again by its number and the merge lands at the pushed head (TD-2772)."""
    from shiftlead import stage_job

    asked, gated, landed = _lagging(monkeypatch)
    record = {
        **stage_job.new_job("unheld-pull-requests", 4, "t", "2026-11-20T00:00:00Z"),
        "pr": 4,
        "stage": "build",
        "waits": "merging",
        "merging": {"head": PUSHED, "stage": "build", "outcome": "work-pushed"},
    }
    StageStore(root).put_job(record, "test: merging")
    real = stage_tick.stage_pass.repo_pass  # the teams' pass over no team, as the job test above
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", lambda s, st, _flows, *a, **k: real(s, st, {}, *a, **k))
    reading = {"open": [{"number": 4, "state": "open", "head": LAGGING}], "recent": []}
    a_pass(root, Kept(), orders=[], pr_orders=[], boards={"boards": []}, prs=reading)
    got = StageStore(root).job("pr-4")
    assert 4 in asked, "the merge read its pull request again by its number"
    assert gated == [(4, PUSHED)] and landed == [(4, PUSHED)], "and landed at the pushed head"
    assert all(h.get("outcome") != "refused" for h in got.get("history") or []) and not got.get("counts")


@pytest.mark.integration
def test_the_jobs_reach_is_given_each_teams_flow_place_and_directory(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A review stage on a job reads its brief from its team's own flow (TD-2192): the jobs' reach is handed, by
    team, the place and directory its flow file is found in, and the package's where none is found."""
    mine = root / flow3.REPO_DIR / "jobs-own"  # a name no other test writes in the shared home's org flows
    mine.mkdir(parents=True)
    (mine / flow3.FILE).write_text((flow3.PACKAGE_DIR / "build" / flow3.FILE).read_text(encoding="utf-8"))
    given: list[dict[str, Any]] = []
    monkeypatch.setattr(stage_tick.stage_job_tick, "reach_for", lambda *a, **k: given.append(k) or "reach")
    ran: list[dict[str, Any]] = []
    monkeypatch.setattr(stage_tick.stage_job_tick, "run", lambda *a, **k: ran.append(k) or {})
    teams = {"t": TEAM, "m": {**TEAM, "flow": "jobs-own"}, "n": {**TEAM, "flow": "nowhere"}}
    a_pass(root, Kept(), teams=teams, orders=[], pr_orders=[], boards={"boards": []})
    assert callable(ran[0]["reread"]), "a job's merge reads a lagging head again by its number (TD-2772)"
    assert ran[0]["root"] == root and ran[0]["protected"] == stage_tick.protected_at(root, "origin/main") is not None
    assert given[0]["flows_at"] == {
        "t": ("package", flow3.PACKAGE_DIR / "build"),
        "m": ("repo", mine),
        "n": ("package", None),
    }


@pytest.mark.unit
def test_the_pass_writes_a_started_teams_tech_lead_and_its_repos_sweeper_through_the_homes_call(
    root: Path, tmp_path: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the audits, the pass writes the built-in tech lead of a started team and, while the sweep switch is on,
    its repo's sweeper, and, the org having no director, its repo's prompts seat, each through the `call` the home
    gives it; the switch is read only while a team is started (§4.9d *How each one runs*, TD-2065)."""
    from shiftlead import org as orgmod
    from shiftlead import teams

    seat = tmp_path / "seat"
    seat.mkdir()
    (seat / "rules.md").write_text("THE REPO RULES\n")
    (seat / ".shiftlead.yml").write_text("roles: {techlead: {brief: rules.md}, sweeper: {brief: rules.md}}\n")
    # the org file defines the team and names its checkout here (TD-2417: the setting's repo and host win, the path
    # the org file names stands)
    org = orgmod.Org(teams={"t": orgmod.TeamDef(name="t", repo="r")}, checkouts={"r": {"h": seat}})
    monkeypatch.setattr(orgmod, "load", lambda: org)
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    real = stage_tick.stage_pass.repo_pass  # the teams' pass over no flow, so it starts no stage
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", lambda s, st, _flows, *a, **k: real(s, st, {}, *a, **k))
    monkeypatch.setattr(stage_tick, "_audits", lambda *_a: ())
    calls: list[tuple[str, dict[str, Any]]] = []

    def call(method: str, **params: Any) -> Any:
        calls.append((method, params))
        if method == "sweep_switch":
            return {"on": True, "every": "7d", "off": []}
        if method == "name_check":
            return {"verdict": "free"}
        assert method == "create", method
        return {"id": f"ao-r-{params['name']}"}

    started = {"t": {"started": {"since": "2026-11-25T00:00:00Z", "by": "person"}}}
    a_pass(root, Kept(), host_teams=started, call=call)
    made = [(p["builtin"], p["name"], p["dir"]) for m, p in calls if m == "create"]
    assert made == [
        ("techlead", "techlead-t", str(seat)),
        ("sweeper", "sweeper-r", str(seat)),
        ("prompts", "prompts-r", str(seat)),
    ]
    assert [m for m, _ in calls].count("sweep_switch") == 1
    calls.clear()
    a_pass(root, Kept(), host_teams=None, call=call)
    assert calls == [], "a team not started writes no seat and reads no sweep switch"


@pytest.mark.unit
def test_a_switched_team_no_definition_names_gets_its_seats_and_its_stages(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the cut-over the org file defines no team: a switched team is read from its settings, so the pass writes
    its built-in seats on the repo's own checkout and its stages reach a launch (§4.9d *Before and after the
    cut-over*, TD-2403). Before the fix the pass read `org.yml` alone, wrote no seat and started no stage."""
    from shiftlead import org as orgmod
    from shiftlead import teams

    (root / "rules.md").write_text("THE REPO RULES\n")
    (root / ".shiftlead.yml").write_text("roles: {techlead: {brief: rules.md}, sweeper: {brief: rules.md}}\n")
    monkeypatch.setattr(orgmod, "load", lambda: orgmod.Org(path=root / "org.yml"))
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    real = stage_tick.stage_pass.repo_pass
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", lambda s, st, _flows, *a, **k: real(s, st, {}, *a, **k))
    monkeypatch.setattr(stage_tick, "_audits", lambda *_a: ())
    calls: list[tuple[str, dict[str, Any]]] = []

    def call(method: str, **params: Any) -> Any:
        calls.append((method, params))
        if method == "sweep_switch":
            return {"on": True, "every": "7d", "off": []}
        if method == "name_check":
            return {"verdict": "free"}
        assert method == "create", method
        return {"id": f"ao-r-{params['name']}"}

    started = {"t": {"started": {"since": "2026-11-28T00:00:00Z", "by": "person"}}}
    a_pass(root, Kept(), host_teams=started, call=call)
    made = [(p["builtin"], p["name"], p["dir"]) for m, p in calls if m == "create"]
    assert made == [
        ("techlead", "techlead-t", str(root)),
        ("sweeper", "sweeper-r", str(root)),
        ("prompts", "prompts-r", str(root)),
    ]

    reached: list[str] = []
    monkeypatch.setattr(stage_tick.stage_pass, "reach_for", lambda _c, _o, team, *_a, **_k: reached.append(team.name))
    org = orgmod.with_switched(orgmod.load(), {"t": TEAM}, root, "h")
    stage_tick._reach(call, root, TEAM, "h", Kept(), "t", lambda: org, {})
    assert reached == ["t"], "the team's stages reach a launch, not the no-op of a team no definition names"


@pytest.mark.unit
def test_a_switched_team_on_a_node_gets_its_seats_on_the_nodes_registered_checkout(
    root: Path, tmp_path: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A switched team placed on a node whose checkout `org.yml` does not name has its built-in seats written on the
    node's one registered checkout of the repo, which the pass's `checkouts` holds (§4.9d *A switched team is its
    setting*, TD-2417). Before, the repo's checkout was filled on the home alone, so every seat failed *no checkout*."""
    from shiftlead import org as orgmod
    from shiftlead import teams

    node = tmp_path / "node" / "r"
    node.mkdir(parents=True)
    (node / "rules.md").write_text("THE REPO RULES\n")
    (node / ".shiftlead.yml").write_text("roles: {techlead: {brief: rules.md}, sweeper: {brief: rules.md}}\n")
    monkeypatch.setattr(orgmod, "load", lambda: orgmod.Org(path=root / "org.yml"))
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    real = stage_tick.stage_pass.repo_pass
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", lambda s, st, _flows, *a, **k: real(s, st, {}, *a, **k))
    monkeypatch.setattr(stage_tick, "_audits", lambda *_a: ())
    calls: list[tuple[str, dict[str, Any]]] = []

    def call(method: str, **params: Any) -> Any:
        calls.append((method, params))
        if method == "sweep_switch":
            return {"on": True, "every": "7d", "off": []}
        if method == "name_check":
            return {"verdict": "free"}
        assert method == "create", method
        return {"id": f"ao-r-{params['name']}"}

    started = {"t": {"started": {"since": "2026-11-29T00:00:00Z", "by": "person"}}}
    on_node = {"t": {**TEAM, "host": "n"}}
    held = {"h": [str(root)], "n": [str(node)]}
    a_pass(root, Kept(), teams=on_node, host_teams=started, call=call, checkouts=held)
    made = [(p["name"], p["dir"], p.get("host")) for m, p in calls if m == "create"]
    assert made == [("techlead-t", str(node), "n"), ("sweeper-r", str(node), "n"), ("prompts-r", str(node), "n")]
    calls.clear()
    two = {"h": [str(root)], "n": [str(node), str(tmp_path / "again" / "r")]}
    a_pass(root, Kept(), teams=on_node, host_teams=started, call=call, checkouts=two)
    assert [m for m, _ in calls if m == "create"] == [], "a node holding two checkouts names none: no seat is written"
    calls.clear()
    a_pass(root, Kept(), teams=on_node, host_teams=started, call=call, checkouts=two, registries={"n": [str(node)]})
    made = [(p["name"], p["dir"]) for m, p in calls if m == "create"]
    assert made[0] == ("techlead-t", str(node)), "the node's registry's one checkout is read before its sessions' repos"


def _director_pass(root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An org whose `org.yml` has `director:`, its create read as given, and a teams' pass over no flow."""
    from types import SimpleNamespace

    from shiftlead import org as orgmod
    from shiftlead import teams

    org = SimpleNamespace(teams={}, checkouts={}, director=SimpleNamespace(name="director"))
    params = {"name": "director", "dir": str(tmp_path / "director"), "seat": {"trigger": "prompt"}, "held": True}
    monkeypatch.setattr(orgmod, "load", lambda: org)
    monkeypatch.setattr(teams, "director_create", lambda _org: params)
    real = stage_tick.stage_pass.repo_pass
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", lambda s, st, _flows, *a, **k: real(s, st, {}, *a, **k))
    monkeypatch.setattr(stage_tick, "_audits", lambda *_a: ())


@pytest.mark.unit
def test_the_pass_writes_the_orgs_director_record_through_the_homes_call(
    root: Path, tmp_path: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With `director:` in `org.yml` and no record holding the seat, the pass writes the director's record through the
    `call` the home gives it, whether or not a team is started (§4.9d *How each one runs*, TD-2065)."""
    _director_pass(root, tmp_path, monkeypatch)
    calls: list[tuple[str, dict[str, Any]]] = []

    def call(method: str, **params: Any) -> Any:
        calls.append((method, params))
        if method == "list":
            return []
        assert method == "create", method
        return {"id": f"ao-{params['name']}"}

    a_pass(root, Kept(), call=call)
    assert [(m, p.get("name")) for m, p in calls] == [("list", None), ("create", "director")]
    from sessionorc.models import Session

    held = Session(id="ao-director", name="director", dir="/d", kind="agent", adapter="claude-code", state="closed")
    held.seat = {"trigger": "prompt", "prefs": {"own": None}}  # as written with no layer set
    calls.clear()
    a_pass(root, Kept(), call=call, graph={held.id: held})
    assert calls == [], "the pass's own snapshot holds the director, so nothing is asked of the home"


@pytest.mark.unit
def test_a_director_record_that_cannot_be_written_never_fails_the_pass(
    root: Path, tmp_path: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The director's write raising is a log line: the pass still passes over the seats' jobs and returns."""
    _director_pass(root, tmp_path, monkeypatch)

    def boom(*_a: Any, **_k: Any) -> list[str]:
        raise RuntimeError("the home refused")

    monkeypatch.setattr(stage_tick.stage_seats, "write_director", boom)
    got = a_pass(root, Kept(), orders=[], pr_orders=[], boards={"boards": []})
    assert got is not None and got.jobs is not None


def _merged_on_origin(root: Path, tmp: Path) -> None:
    """The home's merge as origin has it: the entry archived by its pull request, not yet fetched into `root`."""
    other = tmp / "other"
    subprocess.run(["git", "clone", "-q", git(root, "remote", "get-url", "origin").strip(), str(other)], check=True)
    git(other, "config", "user.email", "t@example.com")
    git(other, "config", "user.name", "t")
    (other / "docs/ledger/archive").mkdir()
    git(other, "mv", "docs/ledger/TD-7.md", "docs/ledger/archive/TD-7.md")
    git(other, "commit", "-qm", "TD-7: the build (#5)")
    git(other, "push", "-q", "origin", "main")


def _gate_kept(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, str]]:
    gated: list[tuple[int, str]] = []

    def gate(pr: int, head: str) -> dict[str, Any]:
        gated.append((pr, head))
        return {"verdict": "fail", "failed": ["worktree"]}

    def land(_pr: int, _head: str) -> None:
        raise AssertionError("a merged pull request is never merged again")

    monkeypatch.setattr(stage_end, "_person_of", lambda _root: "paul")
    monkeypatch.setattr(stage_merge, "gate_and_land", lambda _where: (gate, land))
    return gated


@pytest.mark.integration
def test_an_entry_the_home_merged_is_closed_and_never_gated_again(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TD-2579: the kept reading still shows the merged pull request open; the pass reads it by its number, fetches
    the archive, and Reconcile closes the record, with no gate run and no refusal counted."""
    from shiftlead.stagerecord import new_record

    gated = _gate_kept(monkeypatch)
    head = "f" * 40
    store = StageStore(root)
    record = {
        **new_record("TD-7", "build", "build", team="t"),
        "pr": 5,
        "waits": "merging",
        "merging": {"head": head, "stage": "build", "outcome": "work-pushed"},
    }
    store.put_entry(record, "test: merging")
    _merged_on_origin(root, tmp_path)
    monkeypatch.setattr(
        stage_tick.reports, "pr_state_row", lambda _r, n: {"number": n, "title": "x", "state": "merged"}
    )
    stale = {"open": [{"number": 5, "state": "open", "head": head, "branch": "build-td-7"}], "recent": []}
    kept = Kept()
    a_pass(root, kept, prs=stale)
    got = StageStore(root).entry("TD-7")
    assert gated == [], "a merge the home made is never gated again"
    assert got["closed_at"] and not got.get("counts"), "closed as merged, no refusal counted"
    assert all(h.get("outcome") != "refused" for h in got.get("history") or [])

    # the next pass, on the same stale reading and with the team started: the record is closed, so nothing is read
    # by its number, and the kept merged row still stands ahead of the reading, so nothing is offered again
    def unread(_r: Any, n: int) -> None:
        raise AssertionError(f"#{n} is read again by its number")

    monkeypatch.setattr(stage_tick.reports, "pr_state_row", unread)
    seen: list[Any] = []
    real = stage_tick.stage_pass.repo_facts

    def facts(*a: Any, **k: Any) -> Any:
        seen.append(k["prs"])
        return real(*a, **{**k, "started": True, "within_size": True, "limits": None})

    monkeypatch.setattr(stage_tick.stage_pass, "repo_facts", facts)
    again = a_pass(root, kept, prs=stale)
    assert [(r["number"], r["state"]) for r in stage_tick.rows_of(seen[0], [5], unread)] == [(5, "merged")]
    assert all(st.act is None for t in again.teams.values() for st in t.steps), "nothing is offered on the merge"
    assert StageStore(root).entry("TD-7") == got, "the closed record is left as it was"


@pytest.mark.integration
def test_a_job_the_home_merged_is_never_gated_again(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """TD-2579, for a job: a pull request's job is closed as its object gone, and a board answer's, whose line still
    reads open, waits `merging` with no gate run; a second pass on the same stale reading, with the team started,
    offers the merged pull request no new job."""
    from shiftlead import stage_job, stage_job_make

    FLOW = {"stages": [{"name": "build", "takes": "other"}, {"name": "review", "takes": "none"}]}

    gated = _gate_kept(monkeypatch)
    head = "f" * 40
    store = StageStore(root)
    merging = {
        "waits": "merging",
        "stage": "build",
        "merging": {"head": head, "stage": "build", "outcome": "work-pushed"},
    }
    store.put_job(
        {**stage_job.new_job("unheld-pull-requests", 4, "t", "2026-11-20T00:00:00Z"), "pr": 4, **merging}, "t"
    )
    store.put_job({**stage_job.new_job("board-answers", "1a2b3c4d", "t", "2026-11-20"), "pr": 6, **merging}, "t")
    monkeypatch.setattr(
        stage_tick.reports, "pr_state_row", lambda _r, n: {"number": n, "title": "x", "state": "merged"}
    )
    real = stage_tick.stage_pass.repo_pass  # the teams' pass over no team, as the job test above
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", lambda s, st, _flows, *a, **k: real(s, st, {}, *a, **k))
    stale = [{"number": n, "state": "open", "head": head} for n in (4, 6)]
    orders = [{"id": "board:1a2b3c4d", "decided": {"date": "2026-11-20"}}]
    pr_orders = [{"id": "pr:4", "pr": 4, "pr_order": True, "red_since": "2026-11-20"}]
    started: list[str] = []
    real_run = stage_tick.stage_job_tick.run

    def job_run(store: StageStore, _reach: Any, **k: Any) -> Any:  # the team started, its sessions recorded
        def start(record: Any, _came: Any) -> str:
            started.append(record["id"])
            return f"s-{len(started)}"

        made = stage_job_make.JobReach(
            start, lambda h, r: None, lambda r, why: "aaaa0001", lambda i: None, lambda h: None
        )
        return real_run(store, made, **{**k, "started": ["t"], "docs": {"t": FLOW}, "may_start": True})

    monkeypatch.setattr(stage_tick.stage_job_tick, "run", job_run)
    kept = Kept()
    reading = {"open": stale, "recent": []}
    a_pass(root, kept, orders=orders, pr_orders=pr_orders, boards={"boards": []}, prs=reading)
    assert gated == [], "a merge the home made is never gated again"
    pr_job, line_job = StageStore(root).job("pr-4"), StageStore(root).job("board-1a2b3c4d")
    assert pr_job["closed_at"] and not pr_job.get("counts")
    assert line_job["waits"] == "merging" and not line_job.get("counts") and not line_job["closed_at"]
    assert started == []

    # the next pass, on the same stale reading and the same orders: the pull request's record is closed, so it is not
    # read by its number; the kept merged row and the dropped order keep it from being offered as a new job
    a_pass(root, kept, orders=orders, pr_orders=pr_orders, boards={"boards": []}, prs=reading)
    assert started == [], "a merged pull request is never a new job"
    assert gated == []
    assert StageStore(root).job("pr-4") == pr_job
    assert StageStore(root).job("board-1a2b3c4d")["waits"] == "merging"

    # once the reading has caught up, the kept row goes
    caught_up = {"open": [], "recent": [{"number": n, "state": "merged"} for n in (4, 6)]}
    a_pass(root, kept, orders=orders, pr_orders=[], boards={"boards": []}, prs=caught_up)
    assert kept.shut == {} and started == []


@pytest.mark.integration
def test_a_failed_fetch_after_a_merge_is_logged_with_its_why(
    root: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """TD-2579: a fetch that fails leaves the pass with no reading of the repo's pull requests, and says why."""
    from sessionorc import workorders
    from shiftlead.stagerecord import new_record

    store = StageStore(root)
    store.put_entry({**new_record("TD-7", "build", "build", team="t"), "pr": 5, "waits": "merging"}, "test: merging")
    monkeypatch.setattr(stage_tick.reports, "pr_state_row", lambda _r, n: {"number": n, "state": "merged"})
    monkeypatch.setattr(workorders, "fetch_origin", lambda _r, b: workorders.Fetched(False, b, why="origin is away"))
    with caplog.at_level("WARNING", logger=stage_tick.log.name):
        got = stage_tick._merging_read(root, "main", {"open": [{"number": 5, "state": "open"}], "recent": []}, {})
    assert got == (None, {})
    assert "origin is away" in caplog.text


# -- an offer's second look (§4.9c act 5, TD-2587) -------------------------------------------------------------------


def _look(root: Path, *, settings: Any = None, marks: Any = None, copy: Any = None, store: Any = None) -> Any:
    from shiftlead.stagerecord import ANY

    teams = {"teams": {"t": TEAM}} if settings is None else settings
    started = {"t": {"started": {"since": "2026-12-04T10:00:00Z", "by": "person"}}} if marks is None else marks
    return stage_tick.second_look(
        root,
        "t",
        "build",
        flow_now(root, "build"),
        lambda method, **_k: {"team_marks": started} if method == "host" else never(),
        "origin/main",
        store=store,
        copy=ANY if copy is None else copy,
        settings=lambda: teams,
    )


@pytest.mark.unit
def test_the_second_look_finds_nothing_moved_where_every_reading_stands(root: Path) -> None:
    git(root, "fetch", "-q", "origin")
    look = _look(root)
    assert look() is None and look("TD-7") is None


@pytest.mark.unit
def test_the_second_look_reads_a_switch_of_the_flow_pick(root: Path) -> None:
    look = _look(root, settings={"teams": {"t": {**TEAM, "flow": "build-review"}}})
    assert look() == "team t's flow pick moved"
    assert _look(root, settings={"teams": {}})() == "team t's flow pick moved"


@pytest.mark.unit
def test_the_second_look_reads_the_flow_as_read_now(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    look = _look(root)
    monkeypatch.setattr(stage_tick, "flow_now", lambda _root, _name, **_k: ("format: 3\nname: build\n", ()))
    assert look() == "team t's flow build moved"


@pytest.mark.unit
def test_the_second_look_reads_the_teams_copy_where_it_is_given(root: Path) -> None:
    store = StageStore(root)
    store.put_flow("t", "name: build\n")
    assert _look(root, store=store, copy="name: build\n")() is None
    store.put_flow("t", "name: build  # its stage renamed\n")
    assert _look(root, store=store, copy="name: build\n")() == "team t's copy of its flow moved"


@pytest.mark.unit
def test_the_second_look_reads_a_stop_for_an_entry_a_job_and_an_audit(root: Path) -> None:
    git(root, "fetch", "-q", "origin")
    look = _look(root, marks={"t": {"stopped": "2026-12-04T11:00:00Z"}})
    assert look() == "team t is not started"  # a job's and an audit's
    assert look("TD-7") == "team t is not started"


@pytest.mark.unit
def test_the_second_look_of_an_entry_reads_it_in_the_ledger_as_the_checkout_holds_it(root: Path) -> None:
    git(root, "fetch", "-q", "origin")
    assert _look(root)("TD-9") == "TD-9 does not stand open under that id in the ledger at origin/main"
    (root / "docs/ledger/archive").mkdir()
    git(root, "mv", "docs/ledger/TD-7.md", "docs/ledger/archive/TD-7.md")
    git(root, "commit", "-qm", "archive TD-7")
    git(root, "push", "-q", "origin", "main")  # the checkout's origin/main moves with its push
    assert _look(root)("TD-7") == "TD-7 does not stand open under that id in the ledger at origin/main"


@pytest.mark.integration
@pytest.mark.parametrize("moves", ["pick", "stop", "copy"])
def test_a_pass_hands_its_second_look_to_an_entrys_a_jobs_and_an_audits_offer(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch, moves: str
) -> None:
    """§4.9c act 5 (TD-2587) as the pass wires it: the look an entry's, a job's and an audit's reach carry finds nothing
    moved where every reading stands, and reads a flow pick switched, a Stop or the team's copy of its flow moved
    during the create. A job's and an audit's copy is the one their flow was read from this pass."""
    from shiftlead.stage_pass import Reach, RepoPass

    a_pass(root, Kept())  # the first stores the team's flow
    marks: dict[str, Any] = {"t": {"started": {"since": "2026-12-04T10:00:00Z", "by": "person"}}}
    teams: dict[str, Any] = {"teams": {"t": TEAM}}
    org = type("Org", (), {"teams": {"t": object()}})()
    monkeypatch.setattr(stage_tick.orgmod, "with_switched", lambda *_a, **_k: org)
    monkeypatch.setattr(stage_tick.settings_mod, "read", lambda: teams)
    for name in ("write_techleads", "write_sweepers", "write_prompts", "write_director"):
        monkeypatch.setattr(stage_tick.stage_seats, name, lambda *_a, **_k: [])
    nothing = Reach(gate=None, land=None, start=never, claim=never, end=never)  # type: ignore[arg-type]
    monkeypatch.setattr(stage_tick.stage_pass, "reach_for", lambda *_a, **_k: nothing)
    reaches: dict[str, Any] = {}

    def repo_pass(*a: Any, **_k: Any) -> RepoPass:
        reaches["entry"] = a[5]("t", {})
        return RepoPass()

    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", repo_pass)
    monkeypatch.setattr(stage_tick.stage_job_tick, "run", lambda _s, reach, **_k: reaches.update(job=reach) or {})
    monkeypatch.setattr(
        stage_tick.stage_audit_pass, "audit_pass", lambda _s, _f, reach, _rooms=None: reaches.update(audit=reach) or ()
    )
    git(root, "fetch", "-q", "origin")
    a_pass(
        root,
        Kept(),
        call=lambda method, **_k: {"team_marks": marks} if method == "host" else {},
        host_teams=marks,
        orders=[],
        pr_orders=[],
        boards={"boards": []},
    )
    entry, job, audit = (
        lambda: reaches["entry"].look("TD-7"),
        lambda: reaches["job"].look({"team": "t"}),
        lambda: reaches["audit"].look("t"),
    )
    assert entry() is None and job() is None and audit() is None
    if moves == "pick":
        teams["teams"] = {"t": {**TEAM, "flow": "build-review"}}
        why = "team t's flow pick moved"
    elif moves == "stop":
        marks["t"] = {"stopped": {"at": "2026-12-04T11:00:00Z", "by": "person"}}
        why = "team t is not started"
    else:
        StageStore(root).put_flow("t", "name: build  # its stage renamed\n")
        why = "team t's copy of its flow moved"
    assert job() == why and audit() == why
    if moves != "copy":  # an entry's copy is the one its team's turn left, held by `stage_pass` (test_stage_pass.py)
        assert entry() == why


@pytest.mark.integration
def test_a_jobs_and_an_audits_look_compares_the_copy_read_where_the_teams_turn_gave_no_reading(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """§4.9c act 5 (TD-2587): a team whose turn gave no reading (its records unread, its copy not stored) still has
    its job's and audit's offer compare the copy their flow was read from, never nothing."""
    from shiftlead.stage_pass import RepoPass

    a_pass(root, Kept())
    marks: dict[str, Any] = {"t": {"started": {"since": "2026-12-04T10:00:00Z", "by": "person"}}}
    org = type("Org", (), {"teams": {"t": object()}})()
    monkeypatch.setattr(stage_tick.orgmod, "with_switched", lambda *_a, **_k: org)
    monkeypatch.setattr(stage_tick.settings_mod, "read", lambda: {"teams": {"t": TEAM}})
    for name in ("write_techleads", "write_sweepers", "write_prompts", "write_director"):
        monkeypatch.setattr(stage_tick.stage_seats, name, lambda *_a, **_k: [])
    monkeypatch.setattr(stage_tick.stage_pass, "repo_pass", lambda *_a, **_k: RepoPass(unread=("t",)))
    reaches: dict[str, Any] = {}
    monkeypatch.setattr(stage_tick.stage_job_tick, "run", lambda _s, reach, **_k: reaches.update(job=reach) or {})
    monkeypatch.setattr(
        stage_tick.stage_audit_pass, "audit_pass", lambda _s, _f, reach, _rooms=None: reaches.update(audit=reach) or ()
    )
    a_pass(
        root,
        Kept(),
        call=lambda method, **_k: {"team_marks": marks} if method == "host" else {},
        host_teams=marks,
        orders=[],
        pr_orders=[],
        boards={"boards": []},
    )
    assert reaches["job"].look({"team": "t"}) is None and reaches["audit"].look("t") is None
    StageStore(root).put_flow("t", "name: build  # its stage renamed\n")
    assert reaches["job"].look({"team": "t"}) == "team t's copy of its flow moved"
    assert reaches["audit"].look("t") == "team t's copy of its flow moved"


# -- a started team whose repo reads unserved (§4.9d *A team whose repo is unserved is not started*, TD-2936) --------

LACK = ["unserved: no gate (no scripts/check_cadence.py) — `ao repo add /r --adopt`"]
STARTED = {"t": {"started": {"since": "x", "by": "person"}}}


@pytest.mark.unit
def test_an_unserved_repo_s_started_team_reads_as_not_started_and_gates_nothing(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No entry or next stage is offered (`may_start` false) and no `merging` record's gate is run; no audit starts."""
    given: dict[str, Any] = {}
    audited: list[Any] = []

    def facts(*_a: Any, **kw: Any) -> None:
        given[kw["team"]] = (kw["started"], kw["gates"])
        return None

    def audits(*a: Any, **_k: Any) -> tuple[()]:
        audited.append(a[10])  # the host teams the audits read a started team from
        return ()

    monkeypatch.setattr(stage_tick.stage_pass, "repo_facts", facts)
    monkeypatch.setattr(stage_tick, "_audits", audits)
    a_pass(root, Kept(), host_teams=STARTED, unserved=LACK)
    assert given == {"t": (False, False)} and audited == [{}]
    a_pass(root, Kept(), host_teams=STARTED)
    assert given == {"t": (True, True)} and audited == [{}, STARTED], "served again: started and gated as before"


@pytest.mark.integration
def test_a_merging_record_of_an_unserved_repo_is_not_gated_and_stays_merging_until_it_reads_served(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shiftlead.stagerecord import new_record

    _gate_kept(monkeypatch)
    gated: list[str] = []

    def merge(_store: Any, tid: str, *_a: Any, **_k: Any) -> Any:
        gated.append(tid)
        return stage_tick.stage_pass.Made(False, "gated here")

    monkeypatch.setattr(stage_merge, "run", merge)
    head = "f" * 40
    store = StageStore(root)
    record = {
        **new_record("TD-7", "build", "build", team="t"),
        "pr": 5,
        "waits": "merging",
        "merging": {"head": head, "stage": "build", "outcome": "work-pushed"},
    }
    store.put_entry(record, "test: merging")
    open_ = {"open": [{"number": 5, "state": "open", "head": head, "branch": "build-td-7"}], "recent": []}
    got = a_pass(root, Kept(), prs=open_, host_teams=STARTED, unserved=LACK)
    assert gated == [], "no gate is run while the repo reads unserved"
    assert StageStore(root).entry("TD-7")["waits"] == "merging"
    assert all(st.act is None for t in got.teams.values() for st in t.steps), "no refusal counted, nothing offered"
    a_pass(root, Kept(), prs=open_, host_teams=STARTED)
    assert gated == ["TD-7"], "the next pass that reads it served gates it"


# -- a repo's settings for a built-in flow's audits (§4.9c *A repo sets a built-in flow's audits without copying it*,
# TD-3177) ------------------------------------------------------------------------------------------------------------

WISE = {"repo": "r", "host": "h", "flow": "design-wise"}
REF = "origin/main"
SETS = "flows: {{design-wise: {{audits: {{docs-audit: {{{keys}}}}}}}}}\n"
TOUCHING = SETS.format(keys="touching: [src/**]")
COVERS = SETS.format(keys="coverage: {tools: [{name: py, paths: ['src/**'], run: make cov, format: lcov}]}")


def package(name: str) -> str:
    return (flow3.PACKAGE_DIR / name / flow3.FILE).read_text(encoding="utf-8")


def merged(root: Path, text: str) -> None:
    """The repo's `.shiftlead.yml` as its default branch holds it once a pull request of it has merged."""
    (root / ".shiftlead.yml").write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "settings")
    git(root, "push", "-q", "origin", "main")


def blind(monkeypatch: pytest.MonkeyPatch, verb: str = "ls-tree") -> None:
    """git fails to read `.shiftlead.yml`, and reads everything else."""
    from sessionorc import ledger

    real = ledger._git

    def failing(where: Any, *args: str, **kw: Any) -> str | None:
        return None if args[0] == verb and ".shiftlead.yml" in args[-1] else real(where, *args, **kw)

    monkeypatch.setattr(ledger, "_git", failing)


@pytest.mark.integration
def test_a_builtin_is_read_as_the_repo_sets_it_at_origin_and_as_it_is_with_no_settings(root: Path) -> None:
    assert flow_now(root, "design-wise", ref=REF) == (package("design-wise"), ())
    merged(root, "board: docs/b.md\n")
    assert flow_now(root, "design-wise", ref=REF) == (package("design-wise"), ())
    merged(root, TOUCHING)
    text, problems = flow_now(root, "design-wise", ref=REF)
    assert problems == () and "repo-set:" in str(text)
    assert flow_now(root, "design-wise", ref=REF) == (text, ())
    assert flow_now(root, "design-wise") == (package("design-wise"), ()), "a reader of stages alone takes the package's"
    assert flow_now(root, "build", ref=REF) == (package("build"), ())
    assert flow_version(str(text), [])[1] != flow_version(package("design-wise"), [])[1]


@pytest.mark.integration
def test_a_setting_reaches_a_running_team_once_it_merges_and_never_from_the_checkout(
    root: Path, quiet: list[str]
) -> None:
    kept, teams, store = Kept(), {"t": WISE}, StageStore(root)
    a_pass(root, kept, teams=teams)
    assert store.flow("t") == package("design-wise")
    (root / ".shiftlead.yml").write_text(TOUCHING, encoding="utf-8")
    a_pass(root, kept, teams=teams)
    assert store.flow("t") == package("design-wise"), "the checkout's file is not read"
    merged(root, TOUCHING)
    got = a_pass(root, kept, teams=teams)
    doc = flow_doc_of(store.flow("t")) or {}
    assert doc["audits"][0]["touching"] == ["src/**"] and doc["repo-set"] == {"docs-audit": ["touching"]}
    assert doc["stages"] == (flow_doc_of(package("design-wise")) or {})["stages"] and got.tell == {}


@pytest.mark.integration
@pytest.mark.parametrize(
    "text, both", [(SETS.format(keys="fixes: null"), False), ("flows: {mine: {audits: {}}}\n", True), ("- x\n", True)]
)
def test_a_wrong_setting_leaves_the_team_its_copy_and_is_told_once(
    root: Path, quiet: list[str], text: str, both: bool
) -> None:
    kept, store = Kept(), StageStore(root)
    teams = {"t": WISE, "u": {**WISE, "flow": "build-review"}}
    merged(root, TOUCHING)
    a_pass(root, kept, teams=teams)
    good = store.flow("t")
    merged(root, text)
    flows = {t: flow_now(root, e["flow"], ref=REF) for t, e in teams.items()}
    assert flows["t"][1][0].startswith(".shiftlead.yml: ") and bool(flows["u"][1]) is both
    got = a_pass(root, kept, teams=teams)
    assert set(got.tell) == ({"t", "u"} if both else {"t"}) and got.tell["t"] == flows["t"][1]
    assert got.unread == () and a_pass(root, kept, teams=teams).tell == {}
    assert store.flow("t") == good


@pytest.mark.integration
@pytest.mark.parametrize("verb", ["ls-tree", "show"])
def test_settings_git_cannot_read_run_the_copy_and_tell_nobody_nor_again(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch, verb: str, caplog: pytest.LogCaptureFixture
) -> None:
    kept, teams, store = Kept(), {"t": WISE}, StageStore(root)
    merged(root, TOUCHING)
    a_pass(root, kept, teams=teams)
    good = store.flow("t")
    merged(root, SETS.format(keys="fixes: null"))
    assert set(a_pass(root, kept, teams=teams).tell) == {"t"}
    with monkeypatch.context() as m:
        blind(m, verb)
        assert flow_now(root, "design-wise", ref=REF) == stage_pass.UNREAD
        got = a_pass(root, kept, teams=teams)
        assert got.tell == {} and got.unread == () and store.flow("t") == good
        assert "could not be read this pass, so it runs its copy" in caplog.text
        fresh = a_pass(root, kept, teams={"t": WISE, "new": WISE})
        assert fresh.tell == {} and fresh.unread == ("new",), "a team with no copy waits for the next pass"
    assert a_pass(root, kept, teams=teams).tell == {}, "a problem already told is not told again"


@pytest.mark.integration
def test_a_second_look_whose_reading_turned_unread_takes_the_offer_back(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(root, "fetch", "-q", "origin")
    look = _look(root)
    assert look() is None
    blind(monkeypatch)
    assert look() == "team t's flow build moved"


@pytest.mark.integration
def test_a_node_teams_flow_with_coverage_is_a_problem_and_the_homes_is_not(root: Path, quiet: list[str]) -> None:
    kept, store = Kept(), StageStore(root)
    teams = {"t": WISE, "n": {**WISE, "host": "box"}}
    a_pass(root, kept, teams=teams)
    merged(root, COVERS)
    got = a_pass(root, kept, teams=teams)
    assert got.tell == {"n": ("Docs audit measures coverage on the home's host, and n runs on box",)}
    assert store.flow("n") == package("design-wise") and "coverage:" in str(store.flow("t"))
    mine = root / flow3.REPO_DIR / "mine"
    mine.mkdir(parents=True)
    own = flow_now(root, "design-wise", ref=REF)[0] or ""
    (mine / flow3.FILE).write_text(own[: own.index("repo-set:")].replace("name: design-wise", "name: mine"))
    assert any("measures coverage" in p for p in flow_now(root, "mine", ref=REF, team="n", node="box")[1])


@pytest.mark.unit
@pytest.mark.parametrize("error", [stage_tick.StateError("unreadable"), ValueError("bad record")])
def test_job_records_that_cannot_be_read_hold_the_teams_facts(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    """An entry whose pull request a job may hold is not told from one that waits (TD-3234): job records that cannot be
    read give no team its facts this pass, so nothing is offered on them."""
    given: list[str] = []

    def facts(*_a: Any, **kw: Any) -> None:
        given.append(kw["team"])
        return None

    def jobs(_self: Any) -> Any:
        raise error

    monkeypatch.setattr(stage_tick.stage_pass, "repo_facts", facts)
    a_pass(root, Kept())
    assert given == ["t"], "read, the job records give the team its facts"
    monkeypatch.setattr(StageStore, "seen_jobs", jobs)
    given.clear()
    got = a_pass(root, Kept())
    assert given == [] and got is not None and set(got.unread) == {"t"}


@pytest.mark.integration
def test_the_pass_reads_what_each_pull_request_waits_on_once_its_sweeps_are_done(root: Path, quiet: list[str]) -> None:
    """§6 rule 13 *An open pull request, after the cut-over* (TD-3152): read where the orders were, else not at all."""
    prs = {"open": [{"number": 4, "state": "open"}, {"number": 5, "state": "open"}], "recent": []}
    orders = [{"id": "pr:4", "pr": 4, "pr_order": True, "red_since": "2026-11-24"}]
    got = a_pass(root, Kept(), orders=[], pr_orders=orders, boards={"boards": []}, prs=prs)
    assert got.pr_waits == {"4": {"why": "no_team"}}, "the one nobody carries has no reading"
    assert a_pass(root, Kept(), prs=prs).pr_waits is None, "a pass without the orders keeps the last reading"


@pytest.mark.integration
def test_a_reading_that_fails_is_never_the_passes(root: Path, quiet: list[str], monkeypatch) -> None:
    def broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("x")

    monkeypatch.setattr(stage_tick.stage_job_tick, "pr_waits", broken)
    prs = {"open": [{"number": 4, "state": "open"}], "recent": []}
    got = a_pass(root, Kept(), orders=[], pr_orders=[], boards={"boards": []}, prs=prs)
    assert got.pr_waits is None and got.jobs is not None


@pytest.mark.unit
def test_a_repo_no_team_names_reads_its_pull_requests_work_with_no_team_started(root: Path) -> None:
    from shiftlead import stage_job

    store = StageStore(root)
    store.put_job({**stage_job.new_job("unheld-pull-requests", 5, "t", "2026-11-24"), "waits": "merging"}, "test")
    prs = {"open": [{"number": n, "state": "open"} for n in (4, 5, 6)], "recent": []}
    orders = [{"id": "pr:4", "pr": 4, "pr_order": True, "red_since": "2026-11-24"}]
    got = stage_tick.unteamed_pr_waits(root, prs, orders, local="h")
    assert got is not None and {n: w["why"] for n, w in got.items()} == {"4": "no_team", "5": "merging"}
    assert stage_tick.unteamed_pr_waits(root.parent / "gone", prs, orders, local="h") is None
    assert stage_tick.unteamed_pr_waits(root, {"error": "x"}, orders, local="h") is None


@pytest.mark.unit
def test_a_repo_no_team_names_reads_a_waiting_entrys_record_as_gate(root: Path) -> None:
    """§4.9c *An entry that waits is offered no session* (TD-3763): the reading's ledger entries hold it there too."""
    store = StageStore(root)
    store.put_entry({**new_record("TD-7", "build-review", "build", team="t"), "pr": 5}, "test")
    prs = {"open": [{"number": 5, "state": "open"}], "recent": []}
    entries = [{"id": "TD-7", "blocked_by": ["event (live)"], "gates": {"events": [{"name": "live"}]}}]
    got = stage_tick.unteamed_pr_waits(root, prs, [], entries, local="h")
    assert got is not None and (got["5"]["why"], got["5"]["on"]) == ("gate", "event")


@pytest.mark.unit
def test_a_team_that_cannot_run_is_worded_as_its_page_words_it() -> None:
    asked: list[Any] = []

    def call(op: str, **kw: Any) -> Any:
        asked.append((op, kw["team"]))
        return {"cannot_run": "t cannot run build"} if kw["team"] == "t" else {}

    assert stage_tick.team_cannot_run(call, "t") == "t cannot run build"
    assert stage_tick.team_cannot_run(call, "u") is None and asked == [("team_show", "t"), ("team_show", "u")]
    assert stage_tick.team_cannot_run(never, "t") is None, "a reading that fails names no reason"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("readme", "board", "asked"),
    [
        ("# Ledger\n\nLedgerboard: 4\nPeople: paul\n", "# User Attention Board\n\nLedgerboard: 3\n", "paul"),
        ("# Ledger\n\nLedgerboard: 4\nPeople: paul\n", None, "paul"),  # a moved repo may keep no board
        (
            README,
            "# User Attention Board\n\nLedgerboard: 3\nPeople: sam\n",
            "sam",
        ),  # a repo that has not moved: the board's
    ],
)
def test_the_pass_asks_the_person_the_repos_layout_names(
    root: Path, monkeypatch: pytest.MonkeyPatch, readme: str, board: str | None, asked: str
) -> None:
    (root / "docs/ledger/README.md").write_text(readme, encoding="utf-8")
    if board is not None:
        (root / "docs/user_attention").mkdir(parents=True)
        (root / "docs/user_attention/README.md").write_text(board, encoding="utf-8")
    given: list[str] = []

    def facts(*_a: Any, **kw: Any) -> None:
        given.append(kw["person"])
        return None

    monkeypatch.setattr(stage_tick.stage_pass, "repo_facts", facts)
    assert a_pass(root, Kept()) is not None
    assert given == [asked]


def _records_of_every_kind(root: Path) -> StageStore:
    """An open entry, one waiting on the person, a closed one, and an open and a closed job."""
    from shiftlead import stage_job

    store = StageStore(root)
    closed = stagerecord._now()
    for tid, over in (("TD-7", {}), ("TD-8", {"waits": "person"}), ("TD-9", {"closed_at": closed})):
        store.put_entry({**new_record(tid, "build", "build", team="t"), **over}, "test")
    for name, over in (("00000001", {"waits": "person"}), ("00000002", {"closed_at": closed})):
        store.put_job({**stage_job.new_job("board-answers", name, "t", "2026-11-24"), **over}, "test")
    return store


def _orders_pass(root: Path, kept: Kept) -> None:
    orders = [{"id": "board:00000001"}, {"id": "board:00000002"}]
    a_pass(root, kept, orders=orders, pr_orders=[], boards={"boards": []})


@pytest.mark.integration
def test_two_passes_with_nothing_moved_parse_each_record_once_between_them(
    root: Path, quiet: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """TD-4630: besides the copies the steps take from `entry` and `job`; one record written is parsed again alone."""
    store = _records_of_every_kind(root)
    kept = Kept()
    _orders_pass(root, kept)  # the pass's own first writes, the team's copy of its flow among them
    store._shared.parsed.clear()
    parsed: list[str] = []
    copying: list[bool] = []
    real = json.loads

    def loads(text: str) -> Any:
        got = real(text)
        if not copying and isinstance(got, dict) and "waits" in got:
            parsed.append(got["id"])
        return got

    def copies(method: Any) -> Any:
        def call(*args: Any) -> Any:
            copying.append(True)
            try:
                return method(*args)
            finally:
                copying.pop()

        return call

    monkeypatch.setattr(stagerecord, "json", SimpleNamespace(loads=loads, dumps=json.dumps))
    monkeypatch.setattr(StageStore, "entry", copies(StageStore.entry))
    monkeypatch.setattr(StageStore, "job", copies(StageStore.job))
    tip = store.tip()
    _orders_pass(root, kept)
    _orders_pass(root, kept)
    assert store.tip() == tip, "nothing moved"
    every = sorted([*store.seen(), *store.seen_jobs()])
    assert len(every) == 5 and sorted(parsed) == every
    store.put_entry({**store.entry("TD-8"), "moves": 1}, "test")
    parsed.clear()
    _orders_pass(root, kept)
    assert parsed == ["TD-8"]


@pytest.mark.integration
def test_a_whole_pass_leaves_every_kept_record_as_its_text_reads(root: Path, quiet: list[str]) -> None:
    """TD-4630: nothing in a pass changes a record `seen` gave it."""
    store = _records_of_every_kind(root)
    kept = Kept()
    for _ in range(2):
        _orders_pass(root, kept)
    shared = store._shared
    assert shared.parsed, "the pass read through what is kept"
    assert all(record == json.loads(shared.blobs[blob]) for blob, record in shared.parsed.items())
