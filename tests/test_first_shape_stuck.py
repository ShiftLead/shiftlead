"""After the switch-over's marker rule 13 reads no lane and no first-shape member, and reads a decided line nobody
holds against its job (TD-2539); a team's schedule replays nobody and the page draws no *concluded* (design §4.9e *What
decides which shape runs*, TD-2076); before it each runs as it did."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from conftest import park_ticks
from test_stuck import KEY as SKEY
from test_stuck import NOW as SNOW
from test_stuck import board as sboard
from test_stuck import home, put  # noqa: F401 — fixtures
from test_ui_teams import badged, client, org_doc, world, write_org  # noqa: F401 — fixtures

from sessionorc import mail, paths, stuck
from sessionorc.client import LocalClient
from sessionorc.models import Session

NOW = datetime(2026, 12, 2, 12, tzinfo=UTC)


def _mark(text: str = "cut_over: 2026-12-01\n") -> None:
    paths.home().mkdir(parents=True, exist_ok=True)
    (paths.home() / "settings.yml").write_text(text)


def _rec(**kw) -> Session:
    base = {"id": "ao-t-w", "name": "w", "kind": "agent", "adapter": "shell", "dir": "/tmp/x", "state": "idle"}
    fixed = {"created": "2026-11-20T00:00:00Z", "since": "2026-11-20T00:00:00Z"}  # before NOW, never the real clock
    return Session(**{**base, "team": "g", "unattended": True, **fixed, **kw})


@pytest.mark.parametrize(
    ("kw", "cut", "expected"),
    [
        ({}, "2026-12-01", True),
        ({"builtin": "techlead"}, "2026-12-01", False),
        ({"unattended": False}, "2026-12-01", False),
        ({"team": None}, "2026-12-01", False),
        ({"created": "2026-12-01T09:00:00Z"}, "2026-12-01", False),
        ({}, None, False),
    ],
    ids=["member", "built-in", "person's", "no team", "made that day", "no date"],
)
def test_who_is_a_first_shape_record(kw, cut, expected):
    assert stuck.first_shape_record(_rec(**kw), cut) is expected


def test_no_record_is_no_first_shape_record():
    assert stuck.first_shape_record(None, "2026-12-01") is False


@pytest.mark.parametrize("marked", [True, pytest.param(False, marks=pytest.mark.first_shape)], ids=["after", "before"])
def test_a_decided_line_names_no_lane_after_the_marker(agent, monkeypatch, marked):
    if marked:
        _mark()
    agent._read_cut_over()
    monkeypatch.setattr(stuck, "lane_records", lambda *a, **k: [])
    order = {"id": "board:abc", "entry": {}}
    got = agent._stuck_order({}, {}, "/r", order, [], NOW - timedelta(hours=3), NOW)
    if marked:
        assert got is None
    else:
        assert got is not None and got[0]["reason"] == {"state": "no_lane"}


@pytest.mark.parametrize("marked", [True, pytest.param(False, marks=pytest.mark.first_shape)], ids=["after", "before"])
def test_a_line_someone_holds_is_still_read_against_its_holder(agent, marked):
    """§4.9e takes a first-shape record out of the open-ask reading only; of a decided line it stops the lanes'."""
    if marked:
        _mark()
    agent._read_cut_over()
    order = {"id": "board:abc", "entry": {}}
    assert agent._stuck_order({"ao-t-w": _rec()}, {}, "/r", order, ["ao-t-w"], NOW - timedelta(hours=3), NOW)


async def test_a_schedule_replays_nobody_after_the_marker(agent, monkeypatch):
    _mark("cut_over: 2026-12-01\nteams:\n  g:\n    schedule: {start: reset, profile: p, window: week}\n")
    agent._read_cut_over()
    spy = AsyncMock()
    monkeypatch.setattr(agent, "_schedule_team", spy)
    await agent._schedules(NOW)
    assert spy.await_count == 0


@pytest.mark.first_shape
async def test_a_schedule_is_read_before_the_marker(agent, monkeypatch):
    _mark("teams:\n  g:\n    schedule: {start: reset, profile: p, window: week}\n")
    agent._read_cut_over()
    spy = AsyncMock()
    monkeypatch.setattr(agent, "_schedule_team", spy)
    await agent._schedules(NOW)
    assert spy.await_count == 1


def test_the_marker_date_survives_a_restart_with_an_unreadable_file(agent):
    _mark()
    agent._read_cut_over()
    _mark("cut_over: [unclosed\n")
    again = type(agent)(tmux=agent.tmux)
    assert again._first_shape_off and again._first_shape_cut == "2026-12-01"


def test_the_page_draws_no_concluded_after_the_marker(world, client):  # noqa: F811
    tmp_path, fleet = world
    write_org(tmp_path, org_doc(tmp_path))
    out = {"at": "2026-11-12T08:00:00Z", "why": "nothing pickable"}
    fleet.sessions = [
        {**badged("orc-ao", "ao-grind", state="idle"), "tail": [], "out_of_work": out},
        {**badged("grind-1", "ao-grind", state="idle"), "tail": [], "out_of_work": out},
    ]

    _mark()
    (row,) = [r for r in client.get("/api/teams").json()["teams"] if r["name"] == "ao-grind"]
    assert row["concluded"] is None and row["not_concluded"] == []


@pytest.mark.first_shape
def test_the_page_draws_concluded_before_the_marker(world, client):  # noqa: F811
    tmp_path, fleet = world
    write_org(tmp_path, org_doc(tmp_path))
    out = {"at": "2026-11-12T08:00:00Z", "why": "nothing pickable"}
    fleet.sessions = [
        {**badged("orc-ao", "ao-grind", state="idle"), "tail": [], "out_of_work": out},
        {**badged("grind-1", "ao-grind", state="idle"), "tail": [], "out_of_work": out},
    ]
    (row,) = [r for r in client.get("/api/teams").json()["teams"] if r["name"] == "ao-grind"]
    assert row["concluded"] is not None


@pytest.mark.integration
@pytest.mark.parametrize(
    ("marked", "builtin", "reported"),
    [(True, None, False), (True, "techlead", True), pytest.param(False, None, True, marks=pytest.mark.first_shape)],
    ids=["first-shape seat after", "built-in seat after", "first-shape seat before"],
)
async def test_an_open_ask_to_a_first_shape_seat_is_not_reported_after_the_marker(
    agent, tmp_path, marked, builtin, reported
):
    await park_ticks(agent)
    if marked:
        _mark("cut_over: 2099-01-01\n")  # every record here was made before it
    agent._read_cut_over()
    async with LocalClient() as person:

        async def mk(n: str, **kw) -> str:
            d = tmp_path / n
            d.mkdir(exist_ok=True)
            got = await person.call(
                "create", name=n, dir=str(d), adapter="agentshell", argv=["bash", "--norc"], unattended=True, **kw
            )
            return got["id"]

        rv = await mk("rv", team="beta", seat={"trigger": "asks"})
        w = await mk("w", team="beta")
        async with LocalClient(caller=w) as c:
            got = await c.call("msg", to=rv, text="which test covers this?", kind="ask", about="TD-9")
        mid = got["entry"]["id"]
        agent.sessions[rv].state, agent.sessions[rv].limited_reset = "limited", None
        agent.sessions[rv].builtin = builtin
        await agent._stuck_pass(datetime.now(UTC) + mail.STUCK_ASK_AFTER + timedelta(minutes=1))
        assert (f"ask:{mid}" in (agent._host_rec.get("stuck") or {})) is reported


# after the cut-over a line nobody holds is read against its job (§4.9e *Rule 13*, TD-2539)


def _job(agent, why: dict | None, graph: dict | None = None, opened: timedelta = timedelta(hours=3)):
    _mark()
    agent._read_cut_over()
    if why is not None:
        agent._board_waits = {"r": {"abcdef12": why}}
    order = {"id": "board:abcdef12", "entry": {}}
    return agent._stuck_order(graph or {}, {}, "/r", order, [], NOW - opened, NOW, repo="r")


@pytest.mark.parametrize(
    ("why", "reason"),
    [
        ({"why": "no_team"}, {"state": "job", "why": "no_team", "repo": "r"}),
        (
            {"why": "cannot_run", "words": "default cannot run board answers: x"},
            {"state": "job", "why": "cannot_run", "words": "default cannot run board answers: x"},
        ),
        ({"why": "merging"}, {"state": "job", "why": "merging"}),
        ({"why": "review"}, {"state": "job", "why": "review"}),
        ({"why": "next"}, {"state": "job", "why": "next"}),
    ],
    ids=["no team started", "set cannot run", "merging", "review", "not started"],
)
def test_a_line_nobody_holds_is_reported_with_its_jobs_reason(agent, why, reason):
    got = _job(agent, why)
    assert got is not None
    assert got[0]["reason"] == reason and "actor" not in got[0]  # the reason is the job's, naming no session


def test_a_line_whose_job_waits_on_the_person_or_no_pass_read_is_not_reported(agent):
    assert _job(agent, {"why": "person"}) is None
    assert _job(agent, None) is None  # no stage pass has read the repo yet


def test_a_line_nobody_holds_is_not_reported_inside_the_wait(agent):
    assert _job(agent, {"why": "no_team"}, opened=timedelta(minutes=30)) is None


@pytest.mark.parametrize("why", ["held", "busy"])
def test_a_line_waiting_on_a_job_session_reads_that_sessions_state(agent, why):
    idle = _rec(id="ao-job", name="job-board-00000001", team=None, builtin=None)
    got = _job(agent, {"why": why, "holder": "ao-job"}, {"ao-job": idle})
    assert got is not None and got[0]["actor"]["id"] == "ao-job"


def test_the_inbox_words_each_job_reason():
    from shiftlead.ui.inbox import _stuck_reason

    at = NOW
    assert _stuck_reason({"state": "job", "why": "no_team", "repo": "r"}, "r", at) == "no team of r is started"
    words = "default cannot run board answers: no login in its list offers sonnet"
    assert _stuck_reason({"state": "job", "why": "cannot_run", "words": words}, "r", at) == words
    assert _stuck_reason({"state": "job", "why": "merging"}, "r", at) == "its pull request waits on the home's merge"
    assert _stuck_reason({"state": "job", "why": "review"}, "r", at) == "its review has not started"
    assert _stuck_reason({"state": "job", "why": "next"}, "r", at) == "board answers has not started on it"


async def test_the_stage_pass_keeps_each_repos_reading_for_rule_13(agent):
    await _own_the_pass(agent)

    class Calls:
        def __init__(self, waits):
            self.waits = waits

        def call(self, **_kw):
            from shiftlead.stage_pass import RepoPass

            return RepoPass(board_waits=self.waits)

    await agent._stage_repo(Calls({"abcdef12": {"why": "no_team"}}), "/x/r", {})
    assert agent._board_waits == {"r": {"abcdef12": {"why": "no_team"}}}
    await agent._stage_repo(Calls(None), "/x/r", {})  # a pass whose jobs were not read keeps the last reading
    assert agent._board_waits == {"r": {"abcdef12": {"why": "no_team"}}}
    await agent._stage_repo(Calls({}), "/x/r", {})  # a pass that read none clears it
    assert agent._board_waits == {"r": {}}


def test_a_job_session_the_reading_does_not_name_still_reports_the_line(agent):
    got = _job(agent, {"why": "held", "holder": ""})
    assert got is not None and got[0]["reason"] == {"state": "job", "why": "next"}


@pytest.mark.integration
async def test_the_stuck_pass_reports_a_line_nobody_holds_from_the_stage_pass_reading(home):  # noqa: F811
    """Through the tick's own pass, not `_stuck_order` alone: the repo's name reaches the job reading."""
    _mark()
    home._read_cut_over()
    put(home)
    since = SNOW - timedelta(hours=2)
    home._host_rec["stuck_open"] = {SKEY: {"at": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "repo": "fx"}}
    await home._stuck_pass(SNOW)
    assert "stuck" not in home._host_rec, "no pass has read the repo yet"
    home._board_waits = {"fx": {SKEY.removeprefix("board:"): {"why": "no_team"}}}
    await home._stuck_pass(SNOW)
    row = home._host_rec["stuck"][SKEY]
    assert row["reason"] == {"state": "job", "why": "no_team", "repo": "fx"} and row["repo"] == "fx"


@pytest.mark.parametrize(
    ("why", "holders", "muted"),
    [
        ({"why": "elsewhere", "unheld": True}, ["s"], False),  # a session here holds it, and no record says whose
        ({"why": "elsewhere", "unheld": True}, [], True),
        ({"why": "elsewhere"}, ["s"], True),  # another home's record carries it, which comes first
    ],
)
async def test_a_line_read_elsewhere_is_read_here_where_a_session_here_holds_it(home, monkeypatch, why, holders, muted):  # noqa: F811
    """§4.4c *Stuck work another home has*, 1, 2 and 4, through the tick's own pass."""
    _mark()
    home._read_cut_over()
    (root,) = home._repos
    put(home, Session(id="s", name="s", kind="claude", adapter="claude-code", dir=root, state="idle", repo=root))
    monkeypatch.setattr(stuck, "holders", lambda *_a: holders)
    monkeypatch.setattr(stuck, "claim_at", lambda *_a: None)
    monkeypatch.setattr(home, "_stuck_order", lambda *_a, **_kw: None)
    home._board_waits = {"fx": {SKEY.removeprefix("board:"): why}}
    await home._stuck_pass(SNOW)
    assert bool(home._host_rec["stuck_open"][SKEY].get("asked")) is muted


async def test_an_answered_entry_nobody_holds_is_reported_as_a_line_is(home):  # noqa: F811
    """§4.4b: in a moved repo the order is the entry, keyed `board:<repo>#TD-n`, its job's wait read by the `TD-n`."""
    _mark()
    home._read_cut_over()
    put(home)
    entry = {"id": "TD-190", "moved": True, "title": "t", "blocked_by": ["decision (paul)"]}
    entry["need"] = {"answered": {"words": "Hold: later", "date": "2026-11-09"}}
    reading = {**sboard(lines=()), "ledger": {"entries": [entry]}}
    (name,) = home._repos
    home._repos[name] = reading
    key = "board:fx#TD-190"
    since = SNOW - timedelta(hours=2)
    home._host_rec["stuck_open"] = {key: {"at": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "repo": "fx"}}
    home._board_waits = {"fx": {"TD-190": {"why": "no_team"}}}
    await home._stuck_pass(SNOW)
    row = home._host_rec["stuck"][key]
    assert row["reason"] == {"state": "job", "why": "no_team", "repo": "fx"} and row["repo"] == "fx"
    home._repos[name] = {**reading, "ledger": {"error": "unreadable"}}
    await home._stuck_pass(SNOW)
    assert key in home._host_rec["stuck"], "a ledger nobody read keeps the row"


async def _own_the_pass(agent) -> None:
    """Park the fixture's ticks and let a stage pass one of them started finish, so this test's reading is the only
    one written to `_board_waits` (a tick's own pass reads the real home and races it)."""
    await park_ticks(agent)
    task = getattr(agent, "_stage_task", None)
    if task is not None:
        with contextlib.suppress(Exception):
            await task
    for t in list(agent.__dict__.get("_stage_repos", {}).values()):  # and the repos' threads it began (TD-2600)
        with contextlib.suppress(Exception):
            await t


class _Unteamed:
    """The stage tick's module as the home calls it: `unteamed_waits` recorded, every line read as no team."""

    def __init__(self) -> None:
        self.read: list[str] = []

    def unteamed_waits(self, root, orders, *, local):
        self.read.append(root)
        return {o["id"].removeprefix("board:"): {"why": "no_team"} for o in orders}


def _reading() -> dict:
    return {**sboard(), "prs": {"open": [], "recent": []}}


@pytest.mark.parametrize("marked", [True, pytest.param(False, marks=pytest.mark.first_shape)], ids=["after", "before"])
async def test_a_repo_no_team_names_is_read_and_stale_readings_drop(agent, monkeypatch, marked):
    await _own_the_pass(agent)
    if marked:
        _mark()
    agent._read_cut_over()
    calls = _Unteamed()
    agent._repos = {"/x/free": _reading(), "/x/named": _reading(), "/x/switching": _reading()}
    agent._board_waits = {"gone": {"1": {}}, "named": {"2": {}}, "switching": {"3": {}}, "free": {"4": {}}}
    doc = {"teams": {"a": {"repo": "named"}, "b": {"repo": "switching"}}}
    by_repo = {"named": {"a": {}}}  # `switching`'s one team is mid-switch, so the pass leaves it out
    # no step has read `free`'s branch: its records are not read, and the last reading stands (§4.4c)
    await agent._unteamed_waits(calls, doc, by_repo, ["/x/free", "/x/named", "/x/switching"])
    assert calls.read == [] and agent._board_waits["free"] == {"4": {}}
    agent._homes_ran = {"/x/free"}
    await agent._unteamed_waits(calls, doc, by_repo, ["/x/free", "/x/named", "/x/switching"])
    assert set(agent._board_waits) == {"named", "free"}, "a repo off the roster, or not read this pass, drops"
    if marked:
        assert calls.read == ["/x/free"]
        assert agent._board_waits["free"] == {SKEY.removeprefix("board:"): {"why": "no_team"}}
    else:
        assert calls.read == [] and agent._board_waits["free"] == {"4": {}}, "read only after the cut-over"


async def test_the_stage_pass_reads_a_repo_when_no_team_is_switched_at_all(agent, monkeypatch):
    """The plainest *no team of <repo> is started*: `settings.yml` has no team, so no repo has a switched team."""
    await _own_the_pass(agent)
    from sessionorc import agent_stage, hosts

    _mark()
    agent._read_cut_over()
    calls = _Unteamed()
    monkeypatch.setattr(agent_stage, "home_call", lambda _name: calls)
    monkeypatch.setattr(hosts.Host, "repos", lambda self: ["/x/free"])
    agent._repos = {"/x/free": _reading()}
    agent._homes_ran = {"/x/free"}  # a step has read its branch (§4.4c)
    await agent._stage_pass()
    assert calls.read == ["/x/free"] and agent._board_waits == {
        "free": {SKEY.removeprefix("board:"): {"why": "no_team"}}
    }


def _job_stuck(lines: list[tuple[str, str, dict]]) -> dict:
    """A `stuck` reading of decided lines nobody holds, as `_stuck_pass` writes it: no actor, the job's reason."""
    out = {}
    for i, (key, repo, reason) in enumerate(lines):
        since = (NOW - timedelta(hours=3, minutes=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        out[f"board:{key}"] = {"reason": reason, "since": since, "repo": repo}
    return out


@pytest.mark.parametrize(
    "lines",
    [
        [
            ("aaaaaaa1", "beta", {"state": "job", "why": "no_team", "repo": "beta"}),
            ("aaaaaaa2", "beta", {"state": "job", "why": "no_team", "repo": "beta"}),
        ],
        [
            ("aaaaaaa1", "alpha", {"state": "job", "why": "next"}),
            ("aaaaaaa2", "beta", {"state": "job", "why": "next"}),
        ],
    ],
    ids=["one repo", "two repos"],
)
def test_job_rows_with_no_actor_are_never_cut_on_one_surface(lines):
    """Review of 147903b, finding 1: a job reason names no actor, so two rows on one surface kept the first's
    reason alone and drew *— , as on <the other repo's line>*. Each is drawn whole."""
    from shiftlead.ui.inbox import _stuck_reason, stuck_cut, stuck_rows

    rows = stuck_rows(_job_stuck(lines), NOW)
    assert len(rows) == 2
    stuck_cut(rows)
    for r, (_key, repo, reason) in zip(sorted(rows, key=lambda r: r["board_repo"] + r["id"]), lines, strict=True):
        assert r["text"].endswith(f"the decided line on {repo}'s board — {_stuck_reason(reason, '', NOW)}")
        assert " as on " not in r["text"]


def test_rows_of_one_job_session_still_cut():
    """A job session named as the actor (`busy`, `held`) is one actor: its second row is cut as before."""
    from shiftlead.ui.inbox import stuck_cut, stuck_rows

    stuck = _job_stuck([("aaaaaaa1", "alpha", {"state": "idle"}), ("aaaaaaa2", "alpha", {"state": "idle"})])
    for v in stuck.values():
        v["actor"] = {"id": "ao-job", "name": "job-board-1"}
    rows = stuck_rows(stuck, NOW)
    stuck_cut(rows)
    assert sum(" — job-board-1, as on " in r["text"] for r in rows) == 1


def test_board_orders_needs_no_pull_request_reading():
    """Review of 147903b, finding 2: rule 13's reading of a repo no team names takes its work orders alone, so a
    repo whose pull request reading fails is still read; an unserved one, or failed work orders, is not."""
    from sessionorc import agent_stage

    reading = {**_reading(), "prs": {"error": "gh failed"}}
    assert agent_stage.job_readings(reading) == {}
    got = agent_stage.board_orders(reading)
    assert got is not None and [o["id"] for o in got] == [SKEY]
    assert agent_stage.board_orders({**reading, "work_orders": {"error": "x"}}) is None
    assert agent_stage.board_orders({**reading, "boards": {"error": "x"}}) is None
    unserved = {**reading, "seams": {"serve": {"ok": False, "lacks": [{"key": "x", "words": "x"}]}}}
    assert agent_stage.board_orders(unserved) is None


async def test_a_repo_whose_pull_requests_cannot_be_read_is_still_read_for_rule_13(agent):
    await _own_the_pass(agent)
    _mark()
    agent._read_cut_over()
    calls = _Unteamed()
    agent._repos = {"/x/free": {**_reading(), "prs": {"error": "gh failed"}}}
    agent._homes_ran = {"/x/free"}
    await agent._unteamed_waits(calls, {"teams": {}}, {}, ["/x/free"])
    assert calls.read == ["/x/free"]
    assert agent._board_waits == {"free": {SKEY.removeprefix("board:"): {"why": "no_team"}}}


async def test_the_stage_pass_keeps_each_repos_pull_request_reading(agent):
    from shiftlead.stage_pass import RepoPass

    await _own_the_pass(agent)

    class Calls:
        def __init__(self, waits):
            self.waits = waits

        def call(self, **_kw):
            return RepoPass(pr_waits=self.waits)

    await agent._stage_repo(Calls({"5": {"why": "no_team"}}), "/x/r", {})
    await agent._stage_repo(Calls(None), "/x/r", {})
    assert agent._pr_waits == {"r": {"5": {"why": "no_team"}}}, "a pass that read none keeps the last"
    await agent._stage_repo(Calls({}), "/x/r", {})
    assert agent._pr_waits == {"r": {}}


async def test_a_repo_no_team_names_has_its_pull_requests_read_and_stale_ones_drop(agent):
    await _own_the_pass(agent)
    _mark()
    agent._read_cut_over()
    calls = _Unteamed()
    read = []

    def unteamed_pr_waits(root, prs, orders, entries, *, local):
        read.append((root, [p["number"] for p in prs["open"]], [o["id"] for o in orders]))
        return {"5": {"why": "no_team"}}

    calls.unteamed_pr_waits = unteamed_pr_waits
    good = {**_reading(), "prs": {"open": [{"number": 5}], "recent": []}, "pr_orders": {"orders": [{"id": "pr:5"}]}}
    agent._repos = {"/x/free": good, "/x/unread": {**good, "prs": {"error": "gh failed"}}}
    agent._pr_waits = {"gone": {"1": {}}, "unread": {"2": {}}}
    agent._homes_ran = {"/x/free", "/x/unread"}
    await agent._unteamed_waits(calls, {"teams": {}}, {}, ["/x/free", "/x/unread"])
    assert read == [("/x/free", [5], ["pr:5"])]
    assert agent._pr_waits == {"free": {"5": {"why": "no_team"}}, "unread": {"2": {}}}
