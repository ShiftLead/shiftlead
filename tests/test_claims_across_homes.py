"""A claim no team made (design §4.4c, TD-3959): what a home's live sessions hold and no record says, told to the other
homes on its file, and what they do with it. Two homes, each with its own checkout, on one bare origin."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from conftest import park_ticks
from test_homes import NOW, Home, two  # noqa: F401 — the fixture
from test_stage_read import facts
from test_stagerecord import git, repo  # noqa: F401 — the fixture `two` takes
from test_stuck import (  # noqa: F401 — the fixture
    KEY,
    ORDER_WAIT,
    OWAIT,
    PR_WAIT,
    ROOT,
    board,
    claimed,
    home,
    member,
    pr,
    prs,
    put,
    read,
)
from test_stuck import NOW as STUCK_NOW

from sessionorc import agent_homes, hosts, workorders
from sessionorc import models as sessions
from sessionorc import sync as sync_mod
from sessionorc.client import AgentError, LocalClient
from shiftlead import homes, homes_claims, stage_job, stage_job_tick, stage_tick, stagerecord, statebranch
from shiftlead.stage_fetch import SessionsRead, held_read
from shiftlead.stage_read import reading_on
from shiftlead.stagerecord import StageStore, new_record
from shiftlead.statebranch import NOWHERE, Claim, Elsewhere

pytestmark = pytest.mark.unit

LINE = "1a2b3c4d"


@pytest.fixture(autouse=True)
def apart(monkeypatch):
    """Two homes are two machines: each checkout has its own store memory, which one process shares by origin."""
    memory: dict[str, stagerecord._Shared] = {}
    monkeypatch.setattr(stagerecord, "_shared", lambda root: memory.setdefault(str(root), stagerecord._Shared()))


def z(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def live(sid: str, branch: str | None = "main", *refs: str, at: datetime = NOW, forced: bool = False) -> dict:
    return {"id": sid, "branch": branch, "claims": [{"ref": r, "at": z(at), "forced": forced} for r in refs]}


def step(h: Home, sessions_: list[dict], at: datetime = NOW, **kw) -> homes.StepResult:
    return homes.step(
        h.store, h.me, h.state, h.save, repo="repo", marks=h.marks, set_up=h.set_up, now=at, live=sessions_, **kw
    )


def claim(h: Home, ref: str, sessions_: list[dict], at: datetime = NOW, **kw) -> dict:
    return homes_claims.claim(h.store, h.me, h.state, h.save, repo="repo", ref=ref, live=sessions_, now=at, **kw)


def pushed(h: Home, branch: str) -> None:
    git(h.root, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")


def there(h: Home, at: datetime = NOW) -> Elsewhere:
    h.store.ask()
    return homes.elsewhere(h.me.id, homes.read(h.store), at)


def commits(h: Home) -> int:
    store = h.store
    return int(store._ok("rev-list", "--count", store.ask()))


# -- the one pure function -------------------------------------------------------------------------------------------


def test_what_a_record_says_already_is_left_out():
    records = {"TD-1": {"team": "ao", "branch": "td1", "pr": 4}, "TD-2": {"team": "ao", "branch": "td2"}}
    jobs = {"pr-7": {"team": "ao", "seat": "unheld-pull-requests", "object": "7", "branch": "j", "pr": 7}}
    audits = {("ao", "docs"): {}}
    refs = ("TD-1", "TD-3", "pr:7", "pr:8", f"board:{LINE}", "audit:ao/docs")
    got = homes_claims.live_holds(
        [live("s1", "td1", *refs), live("s2", "td2"), live("s3", "j"), live("s4", "main"), live("s5", "gone")],
        repo="repo",
        records=records,
        jobs=jobs,
        audits=audits,
        default="main",
        pushed={"td1", "td2", "j", "main"},
    )
    claims, branches = got
    assert sorted(claims) == ["TD-3", f"board:{LINE}", "pr:8"]
    assert claims["TD-3"] == {"by": "s1", "at": z(NOW)}
    assert branches == {"td2": {"by": "s2"}}, "td1 and j are named with their pull requests; gone is not on origin"


def test_with_origins_branches_unread_a_listed_branch_stays_and_none_is_added():
    got = homes_claims.live_holds(
        [live("a", "had"), live("b", "new")],
        repo="repo",
        records={},
        jobs={},
        audits={},
        default="main",
        pushed=None,
        had={"had"},
    )
    assert got[1] == {"had": {"by": "a"}}


def test_a_claim_and_a_branch_count_for_nothing_past_twelve_hours():
    doc = {"name": "alpha", "claims": {"TD-3": {"by": "s", "at": z(NOW)}}, "branches": {"b": {"by": "s"}}}
    at = NOW + timedelta(hours=11)
    got = statebranch.elsewhere({"a": {**doc, "seen": z(at)}}, None, "me", at)
    assert got.claimed("TD-3", "repo") and got.branches == {"b": "alpha"}
    at = NOW + timedelta(hours=13)
    got = statebranch.elsewhere({"a": {**doc, "seen": z(at)}}, None, "me", at)
    assert not got.claimed("TD-3", "repo") and got.branches == {"b": "alpha"}, "the claim goes by its own instant"
    assert statebranch.elsewhere({"a": {**doc, "seen": z(NOW)}}, None, "me", at) == NOWHERE


def test_a_pull_request_is_held_by_its_claim_or_its_branch_and_a_forks_branch_is_no_branch_here():
    got = Elsewhere((Claim("#4", "alpha", z(NOW)),), {"b": "alpha"})
    assert got.holds_pr({"number": 4}, "repo") and got.claimed("pr:4", "repo")
    assert got.holds_pr({"number": 5, "branch": "b"}, "repo")
    assert not got.holds_pr({"number": 5, "branch": "b", "fork": True}, "repo")


# -- the homes' step -------------------------------------------------------------------------------------------------


def test_a_home_with_no_team_lists_its_claim_and_branch_and_takes_both_off_once_they_end(two):  # noqa: F811
    a, b = two
    pushed(a, "work")
    step(a, [live("s", "work", "TD-190")])
    assert a.file()["teams"] == {} and set(a.file()["claims"]) == {"TD-190"} and set(a.file()["branches"]) == {"work"}
    got = there(b)
    assert got.claimed("TD-190", "repo") and got.branches == {"work": "alpha"}
    assert b.start("bo") is None, "a home that lists claims and branches alone refuses no Start"
    a.store.ask()  # b has written since: a's step reads the new tip
    step(a, [])
    assert a.file() is None


def test_a_session_whose_record_says_all_it_holds_makes_no_write_and_a_branch_leaves_once_named(two):  # noqa: F811
    a, b = two
    a.start("ao")
    step(a, [], first=True)
    pushed(a, "td190")
    record = {**new_record("TD-190", "f", "build", team="ao"), "branch": "td190"}
    a.store.put_entry(record, "a first build")
    step(a, [live("w", "td190", "TD-190")])
    assert set(a.file()["branches"]) == {"td190"} and a.file()["claims"] == {}
    a.store.put_entry({**record, "pr": 7}, "its pull request")
    step(a, [live("w", "td190", "TD-190")])
    assert a.file()["branches"] == {}
    had = commits(a)
    step(a, [live("w", "td190", "TD-190")])
    assert commits(a) == had
    b.store.ask()
    assert b.store.entry("TD-190")["pr"] == 7, "the record that names it is on the tip that no longer lists it"


def test_one_claim_on_each_home_is_ended_on_the_second_to_write_and_stops_no_team(two):  # noqa: F811
    a, b = two
    assert step(a, [live("s", "main", "TD-190")]).lost == ()
    b.store.ask()
    got = step(b, [live("t", "main", "TD-190", "TD-191")])
    assert [(sid, ref) for sid, ref, _ in got.lost] == [("t", "TD-190")]
    assert got.lost[0][2].startswith("TD-190 is claimed on alpha since ")
    assert set(b.file()["claims"]) == {"TD-191"} and not got.stop
    a.store.ask()
    assert step(a, [live("s", "main", "TD-190")]).lost == (), "the first keeps its claim"
    assert b.start("bo") is None


def test_a_start_keeps_the_claims_and_branches_its_home_lists(two):  # noqa: F811
    a, _b = two
    pushed(a, "work")
    step(a, [live("s", "work", "TD-190")])
    a.start("ao")
    assert set(a.file()["claims"]) == {"TD-190"} and set(a.file()["branches"]) == {"work"}


def test_a_forced_claim_is_not_ended_by_the_step(two):  # noqa: F811
    a, b = two
    step(a, [live("s", "main", "TD-190")])
    b.store.ask()
    assert step(b, [live("t", "main", "TD-190", forced=True)]).lost == ()
    assert set(b.file()["claims"]) == {"TD-190"}


def test_a_released_claim_is_gone_at_the_next_pass(two):  # noqa: F811
    a, _b = two
    step(a, [live("s", "main", "TD-190", "TD-191")])
    step(a, [live("s", "main", "TD-191")])
    assert set(a.file()["claims"]) == {"TD-191"}


# -- `ao progress claim` ---------------------------------------------------------------------------------------------


@pytest.fixture
def both(two):  # noqa: F811
    """Both homes listed, each with a team."""
    a, b = two
    a.start("ao")
    step(a, [], first=True)
    b.store.ask()
    b.marks["bo"] = {"stopped": {}}
    b.set_up.append("bo")
    data = json.dumps({"format": 1, "name": "beta", "teams": {"bo": {"stopped": z(NOW)}}, "seen": z(NOW)})
    b.store.write({f"homes/{b.me.id}.json": data}, "b is listed")
    a.store.ask()
    return a, b


def test_two_claims_at_one_moment_give_one_grant(both, monkeypatch):
    a, b = both
    real = StageStore.write
    raced: list[str] = []

    def write(self, changes, message, **kw):
        if "claims" in message and not raced and self.root == b.root:
            raced.append("b")
            assert claim(a, "TD-190", [live("s", "main", "TD-190")]) == {}
        return real(self, changes, message, **kw)

    monkeypatch.setattr(StageStore, "write", write)
    got = claim(b, "TD-190", [live("t", "main", "TD-190")])
    assert got["refused"].startswith("TD-190 is claimed on alpha since ")
    assert got["refused"].endswith("; that home cannot be asked from here")
    a.store.ask()
    assert b.me.id in homes.read(a.store).files and not homes.read(a.store).files[b.me.id].get("claims")


def test_force_passes_a_claim_and_never_a_record(both):
    a, b = both
    claim(a, "TD-190", [live("s", "main", "TD-190")])
    got = claim(b, "TD-190", [live("t", "main", "TD-190", forced=True)], force=True)
    assert got["overridden"].startswith("TD-190 is claimed on alpha")
    a.store.put_entry({**new_record("TD-191", "f", "build", team="ao"), "entered_at": z(NOW)}, "a record")
    for force in (False, True):
        refused = claim(b, "TD-191", [live("t", "main", "TD-191")], force=force)["refused"]
        assert refused.startswith("TD-191 is with ao on alpha, in Build since ")


def test_a_push_that_fails_leaves_the_claim_untold_and_the_step_then_ends_it(both, monkeypatch):
    a, b = both
    real = StageStore.write

    def down(self, changes, message, **kw):
        if "claims" in message:
            from shiftlead.stagerecord import StateError

            raise StateError("origin could not be reached")
        return real(self, changes, message, **kw)

    monkeypatch.setattr(StageStore, "write", down)
    assert claim(b, "TD-190", [live("t", "main", "TD-190")]) == {"untold": "origin could not be reached"}
    monkeypatch.setattr(StageStore, "write", real)
    claim(a, "TD-190", [live("s", "main", "TD-190")])
    b.store.ask()
    assert [ref for _, ref, _ in step(b, [live("t", "main", "TD-190")]).lost] == ["TD-190"]


def test_a_claim_refused_at_every_push_is_untold_after_six(both, monkeypatch):
    _a, b = both
    tries: list[int] = []

    def moved(self, changes, message, **kw):
        from shiftlead.stagerecord import StateMoved

        tries.append(1)
        raise StateMoved()

    monkeypatch.setattr(StageStore, "write", moved)
    assert (
        claim(b, "TD-190", [live("t", "main", "TD-190")]) == {"untold": homes_claims.UNTOLD_MOVED} and len(tries) == 6
    )


def test_a_claim_its_record_says_already_is_pushed_nowhere(both):
    _a, b = both
    b.store.put_entry(new_record("TD-190", "f", "build", team="bo"), "its own record")
    had = commits(b)
    assert claim(b, "TD-190", [live("t", "main", "TD-190")]) == {} and commits(b) == had


def test_a_claim_made_before_the_step_has_seen_a_take_over_leaves_the_mark_for_it(two):  # noqa: F811
    a, b = two
    a.start("ao")
    b.set_up, b.marks = ["ao"], {"ao": {"stopped": {"at": "x"}}}
    got = homes.take_over(b.store, b.me, b.state, b.save, name="alpha", repo="repo", set_up=b.set_up, now=NOW)
    assert got["teams"] == ["ao"]
    a.set_up = ["ao"]
    a.store.ask()
    at = NOW + timedelta(minutes=1)
    got = claim(a, "TD-500", [live("s", "main", "TD-500", at=at)], at=at)
    assert "was taken over by beta" in got["untold"]
    assert a.file()["taken"]["by"] == b.me.id
    out = step(a, [live("s", "main", "TD-500", at=at)], at=at)
    assert out.end == ["ao"] and out.stop == ["ao"] and "taken over by beta" in out.notes[0][1]
    assert set(a.file()["claims"]) == {"TD-500"} and "taken" not in a.file(), "the step writes it"


# -- what the other home does with them ------------------------------------------------------------------------------


def test_a_red_pull_request_held_elsewhere_is_no_order_and_no_note():
    row = {"number": 4, "branch": "b", "checks": "failed", "red_since": z(NOW - timedelta(hours=5)), "state": "open"}
    got = Elsewhere(branches={"b": "alpha"})
    orders, _, notes = workorders.red_prs([row], [], NOW, {}, timedelta(hours=1), elsewhere=lambda p: False)
    assert [o["pr"] for o in orders] == [4]
    orders, _, notes = workorders.red_prs(
        [row], [], NOW, {}, timedelta(hours=1), elsewhere=lambda p: got.holds_pr(p, "repo")
    )
    assert orders == [] and notes == []


def test_a_pull_request_of_an_entry_claimed_elsewhere_is_no_order_and_no_job():
    """An entry no session can take now leaves its pull request to the orders and the seat, which hold it too."""
    got = Elsewhere((Claim("TD-3959", "alpha", z(NOW)),))
    red = {"checks": "failed", "red_since": z(NOW - timedelta(hours=5)), "state": "open"}
    rows = [
        {"number": 4, "branch": "build-td-3959", **red},
        {"number": 5, "branch": "a-fix", "title": "TD-3959: the rest", **red},
        {"number": 7, "branch": "td-3959-more", **red},
        {"number": 6, "branch": "build-td-3960", **red},
    ]
    orders, _, _ = workorders.red_prs(
        rows, [], NOW, {}, timedelta(hours=1), elsewhere=lambda p: got.holds_pr(p, "repo")
    )
    assert [o["pr"] for o in orders] == [6]
    objects = {"unheld-pull-requests": {f"pr-{r['number']}": "x" for r in rows}}
    stage_job_tick._drop_held_elsewhere(objects, {}, rows, got, "repo")
    assert list(objects["unheld-pull-requests"]) == ["pr-6"]


def test_a_pull_request_held_elsewhere_is_held_on_the_offers_reading():
    rows = [{"number": 4, "state": "open", "branch": "b"}, {"number": 5, "state": "open", "branch": "c"}]
    none = SessionsRead({}, frozenset(), frozenset())
    assert held_read(rows, none, {}, local="here", there=Elsewhere(branches={"b": "alpha"}), repo="repo") == {4}
    assert held_read(rows, none, {}, local="here") == frozenset()


def test_a_line_and_a_pull_request_held_elsewhere_are_no_new_job_and_an_open_job_goes_on():
    held = Elsewhere((Claim(f"board:{LINE}", "alpha", z(NOW)), Claim("TD-9", "alpha", z(NOW))), {"b": "alpha"})
    objects = {
        "board-answers": {f"board-{LINE}": "x", "answer-TD-9": "x", "board-ffffffff": "x"},
        "unheld-pull-requests": {"pr-4": "x", "pr-5": "x", "pr-6": "x"},
    }
    rows = [{"number": 4, "branch": "b"}, {"number": 5, "branch": "c"}, {"number": 6, "branch": "b"}]
    stage_job_tick._drop_held_elsewhere(objects, {"pr-6": {}}, rows, held, "repo")
    assert list(objects["board-answers"]) == ["board-ffffffff"]
    assert list(objects["unheld-pull-requests"]) == ["pr-5", "pr-6"]


def test_rule_13_reads_a_line_claimed_elsewhere_as_elsewhere():
    orders = [{"id": f"board:{LINE}"}]
    f = SimpleNamespace(started=(), docs={})
    held = Elsewhere((Claim(f"board:{LINE}", "alpha", z(NOW)),))
    got = stage_job_tick.board_waits({}, orders, f, local="here", cannot=lambda: None, there=held, repo="repo")
    assert got == {LINE: {"why": "elsewhere", "unheld": True}}
    job = {f"board-{LINE}": {"seat": "board-answers", "team": "t"}}
    theirs = stage_job_tick.board_waits(job, orders, f, local="here", cannot=lambda: None, elsewhere=lambda _t: True)
    assert theirs == {LINE: {"why": "elsewhere"}}, "a job record of another home is read before a holder here"
    mine = stage_job_tick.board_waits(
        {}, orders, f, local="here", cannot=lambda: None, there=held, repo="repo", begins=lambda **_kw: True
    )
    assert mine == {LINE: {"why": "elsewhere", "unheld": True}}, "a claim comes before the home that would begin it"
    teamless = {f"board-{LINE}": {"seat": "board-answers"}}
    got = stage_job_tick.board_waits(teamless, orders, f, local="here", cannot=lambda: None, there=held, repo="repo")
    assert got == {LINE: {"why": "elsewhere", "unheld": True}}, "a job naming no team leaves the line to the claim"
    ours = stage_job_tick.board_waits(job, orders, f, local="here", cannot=lambda: None, there=held, repo="repo")
    assert ours[LINE]["why"] != "elsewhere", "a record of a team this home lists is read before another's claim"
    assert stage_job.order_key(orders[0]) == f"board-{LINE}"


def test_a_line_claimed_elsewhere_is_elsewhere_in_a_repo_no_team_names(two):  # noqa: F811
    a, b = two
    step(a, [live("s", "main", f"board:{LINE}")])
    b.store.ask()
    got = stage_tick.unteamed_waits(
        b.root, [{"id": f"board:{LINE}"}], local="h", now=NOW, branch_of_homes=homes.read(b.store), home=b.me.id
    )
    assert got == {LINE: {"why": "elsewhere", "unheld": True}}


async def test_a_pull_request_or_its_entry_claimed_elsewhere_has_no_stuck_entry_until_that_lapses(home, monkeypatch):  # noqa: F811
    at = z(NOW)
    held = [Elsewhere((Claim("TD-7", "alpha", at), Claim("pr:6", "alpha", at)), {"b-8": "alpha"})]
    monkeypatch.setattr(home, "_homes_elsewhere", lambda _repo: held[0], raising=False)
    put(home)
    waits = {5: {"why": "next", "offer": "TD-7"}}
    prs(home, pr(5), pr(6), pr(8), pr(9), waits=waits)
    assert await read(home) == {"pr:fx#9": (await read(home))["pr:fx#9"]}, "only the one nobody there holds"
    held[0] = NOWHERE
    later = NOW + PR_WAIT - timedelta(hours=1)
    assert set(await read(home, later)) == {"pr:fx#9"}, "a whole wait from when the claim lapsed"
    got = await read(home, NOW + PR_WAIT + PR_WAIT + ORDER_WAIT)
    assert set(got) == {"pr:fx#5", "pr:fx#6", "pr:fx#8", "pr:fx#9"}


async def test_one_a_session_here_holds_too_is_read_as_today(home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(home, "_homes_elsewhere", lambda _repo: Elsewhere(branches={"b-5": "alpha"}), raising=False)
    put(home, member("w", git={"branch": "b-5"}))
    prs(home, pr(5))
    assert (await read(home))["pr:fx#5"]["actor"]["id"] == "ao-w"


# -- the host agent --------------------------------------------------------------------------------------------------


async def test_the_claim_command_refuses_warns_and_loses_as_the_design_says(agent, both, monkeypatch):
    a, b = both
    root = str(b.root)
    await park_ticks(agent)
    local = SimpleNamespace(name="beta", repos=lambda: [root])
    monkeypatch.setattr(agent_homes.hosts, "local_host", lambda: local)
    monkeypatch.setattr(hosts, "local_host", lambda: local)
    monkeypatch.setattr(sync_mod, "home_login", lambda *_a: "paul")
    monkeypatch.setattr(sync_mod, "login_host", lambda _remote: ("github", "github.com"))
    monkeypatch.setattr(agent, "_homes_id", lambda: b.me.id)
    claim(a, "TD-190", [live("s", "main", "TD-190", at=datetime.now(UTC))], at=datetime.now(UTC))
    await agent._homes_step(root)
    for sid in ("ao-w", "ao-v"):
        agent.sessions[sid] = sessions.Session(
            id=sid, name=sid, kind="interactive", adapter="shell", dir=root, repo=root, state="idle", host=agent.host
        )

    async def ask(sid: str, ref: str, **kw):
        async with LocalClient() as person:
            return await person.call("progress", id=sid, ref=ref, **kw)

    with pytest.raises(AgentError, match="TD-190 is claimed on alpha since"):
        await ask("ao-w", "TD-190")
    assert not agent.sessions["ao-w"].progress
    assert "claimed on alpha" in (await ask("ao-w", "TD-190", force=True))["lease_overridden"]["session"]
    assert "homes_untold" not in await ask("ao-w", "TD-191")
    assert set(homes.read(StageStore(b.root)).files[b.me.id]["claims"]) == {"TD-190", "TD-191"}
    with pytest.raises(AgentError, match="TD-191 is claimed by ao-w since"):
        await ask("ao-v", "TD-191")

    subprocess.run(["git", "-C", root, "remote", "set-url", "--push", "origin", "/nonexistent"], check=True)
    assert "have not been told" in (await ask("ao-v", "TD-192"))["homes_untold"]
    subprocess.run(
        ["git", "-C", root, "remote", "set-url", "--push", "origin", git(b.root, "remote", "get-url", "origin")],
        check=True,
    )
    claim(a, "TD-192", [live("s", "main", "TD-190", "TD-192", at=datetime.now(UTC))], at=datetime.now(UTC))
    await agent._homes_step(root)
    v = agent.sessions["ao-v"]
    assert [e.status for e in v.progress] == ["dropped"] and "claimed on alpha" in v.progress[0].why
    assert any("your claim on TD-192 is ended" in e.text for e in v.inbox)


async def test_with_no_other_home_listed_the_command_makes_no_push(agent, two, monkeypatch):  # noqa: F811
    a, _b = two
    root = str(a.root)
    await park_ticks(agent)
    local = SimpleNamespace(name="alpha", repos=lambda: [root])
    monkeypatch.setattr(agent_homes.hosts, "local_host", lambda: local)
    monkeypatch.setattr(hosts, "local_host", lambda: local)
    monkeypatch.setattr(agent, "_homes_id", lambda: a.me.id)
    a.start("ao")
    await agent._homes_step(root)
    calls: list[str] = []
    monkeypatch.setattr(homes_claims, "claim", lambda *_a, **_kw: calls.append("claim") or {})
    agent.sessions["ao-w"] = sessions.Session(
        id="ao-w", name="w", kind="interactive", adapter="shell", dir=root, repo=root, state="idle", host=agent.host
    )
    async with LocalClient() as person:
        await person.call("progress", id="ao-w", ref="TD-190")
    assert calls == []


def test_a_holder_here_is_told_of_a_pull_request_held_elsewhere_too_and_it_is_no_order():
    row = {"number": 4, "branch": "b", "checks": "red", "red_since": z(NOW - timedelta(hours=5)), "state": "open"}
    holder = sessions.Session(id="ao-w", name="w", kind="interactive", adapter="shell", dir="/w", state="idle")
    holder.git = {"branch": "b"}
    here = {"elsewhere": lambda _pr: True}
    orders, told, notes = workorders.red_prs([row], [holder], NOW, {}, timedelta(hours=1), **here)
    assert orders == [] and [sid for sid, _ in notes] == ["ao-w"]
    later = NOW + timedelta(hours=2)
    orders, _, notes = workorders.red_prs([row], [holder], later, told, timedelta(hours=1), **here)
    assert orders == [] and notes == [], "told once, and no order while the other home holds it"


@pytest.mark.parametrize("waits", [{"why": "elsewhere", "unheld": True}, {"why": "elsewhere"}])
async def test_a_line_held_here_is_read_here_whatever_another_home_claims(home, monkeypatch, waits):  # noqa: F811
    """A claim of another home comes after a session here that holds the line; its job record comes before."""
    held = Elsewhere((Claim(KEY, "alpha", z(NOW)),))
    monkeypatch.setattr(home, "_homes_elsewhere", lambda _repo: held, raising=False)
    home._first_shape_off = True
    put(home, member("w", progress=[claimed(KEY, STUCK_NOW)]))
    home._board_waits = {"fx": {KEY.removeprefix("board:"): waits}}
    await read(home)
    got = await read(home, STUCK_NOW + OWAIT + timedelta(hours=1))
    assert (got.get(KEY, {}).get("actor", {}).get("id") == "ao-w") is bool(waits.get("unheld"))


def test_a_session_of_another_repo_adds_its_claim_and_no_branch(agent, tmp_path):
    root = str(tmp_path / "b")
    agent.sessions["ao-o"] = sessions.Session(
        id="ao-o", name="o", kind="interactive", adapter="shell", dir="/x/other", repo="/x/other",
        state="idle", host=agent.host, git={"branch": "work"},
        progress=[sessions.ProgressEntry(ref="b#TD-190", status="claimed", at=z(datetime.now(UTC)))],
    )  # fmt: skip
    (row,) = agent._homes_live(root)
    assert row["branch"] is None and [c["ref"] for c in row["claims"]] == ["TD-190"]


@pytest.mark.parametrize(
    "repo_of, written, kept",
    [("other", "b#TD-190", ["TD-190"]), ("b", "B#TD-190", []), ("b", "TD-190", [])],
)
async def test_a_lost_claim_is_ended_by_repo_and_reference_together(agent, both, monkeypatch, repo_of, written, kept):
    a, b = both
    root = str(b.root)
    await park_ticks(agent)
    local = SimpleNamespace(name="beta", repos=lambda: [root])
    monkeypatch.setattr(agent_homes.hosts, "local_host", lambda: local)
    monkeypatch.setattr(hosts, "local_host", lambda: local)
    monkeypatch.setattr(sync_mod, "home_login", lambda *_a: "paul")
    monkeypatch.setattr(sync_mod, "login_host", lambda _remote: ("github", "github.com"))
    monkeypatch.setattr(agent, "_homes_id", lambda: b.me.id)
    await agent._homes_step(root)
    claim(a, "TD-190", [live("s", "main", "TD-190", at=datetime.now(UTC))], at=datetime.now(UTC))
    where = root if repo_of == "b" else "/x/other"
    own = ["TD-190"] if repo_of == "other" else []
    at = z(datetime.now(UTC))
    agent.sessions["ao-w"] = sessions.Session(
        id="ao-w", name="w", kind="interactive", adapter="shell", dir=where, repo=where, state="idle", host=agent.host,
        progress=[sessions.ProgressEntry(ref=r, status="claimed", at=at) for r in [written, *own]],
    )  # fmt: skip
    await agent._homes_step(root)
    w = agent.sessions["ao-w"]
    assert [e.ref for e in w.progress if e.status == "claimed"] == kept
    assert [e.ref for e in w.progress if e.status == "dropped"] == [written]
    assert sum("is ended" in e.text for e in w.inbox) == 1


# A first build's record names no pull request: a branch naming no entry, one naming two, one of ledger files alone.
# A second branch beside the record's own pull request. A board answer's job, open, its pull request not yet named.
FIRST_BUILD = [("entry", "a-fix"), ("entry", "td190-td191"), ("entry", "ledger-notes"), ("second", "another")]
BOARD_JOB = [("job", "board-answer")]


@pytest.mark.parametrize("state", ["working", "limited"])
@pytest.mark.parametrize("record, branch", [*FIRST_BUILD, *BOARD_JOB])
async def test_a_pull_request_its_record_does_not_name_is_held_on_the_other_home(
    home,  # noqa: F811
    two,  # noqa: F811
    monkeypatch,
    record,
    branch,
    state,
):
    a, b = two
    root = str(a.root)
    pushed(a, branch)
    if record == "job":
        job = {"id": f"board-{LINE}", "team": "ao", "seat": "board-answers", "object": LINE, "offers": 1}
        a.store.put_job(job, "a board answer's job")
    else:
        named = {"branch": "td190", "pr": 7} if record == "second" else {}
        a.store.put_entry({**new_record("TD-190", "f", "build", team="ao"), **named}, "a stage's record")
    with monkeypatch.context() as alpha:
        local = SimpleNamespace(name="alpha", repos=lambda: [root])
        alpha.setattr(agent_homes.hosts, "local_host", lambda: local)
        alpha.setattr(hosts, "local_host", lambda: local)
        alpha.setattr(sync_mod, "home_login", lambda *_a: "paul")
        alpha.setattr(sync_mod, "login_host", lambda _remote: ("github", "github.com"))
        alpha.setattr(home, "_homes_id", lambda: a.me.id)
        at = z(datetime.now(UTC))
        refs = [] if record == "job" else ["TD-190", "TD-192"]
        put(home, member("s", state, git={"branch": branch}, stage="build"))
        home.sessions["ao-s"].repo = home.sessions["ao-s"].dir = root
        home.sessions["ao-s"].progress = [sessions.ProgressEntry(ref=r, status="claimed", at=at) for r in refs]
        await home._homes_step(root)
    got = there(b, datetime.now(UTC))
    if record != "job":
        assert got.claimed("TD-192", "repo") and not got.claimed("TD-190", "repo"), "the second claim alone"

    ago = z(NOW - timedelta(days=2))
    if branch == "ledger-notes":
        row = pr(5, branch=branch, checks="passed", filing=True, head="h", filing_head="h", created=ago)
    else:
        row = pr(5, branch=branch, checks="red", red_since=z(NOW - timedelta(hours=2)))
    kw = {"filing_after": timedelta(hours=1), "key": []}
    assert workorders.red_prs([row], [], NOW, {}, timedelta(hours=1), **kw)[0], "an order where nobody holds it"
    orders, _, notes = workorders.red_prs(
        [row], [], NOW, {}, timedelta(hours=1), elsewhere=lambda p: got.holds_pr(p, "repo"), **kw
    )
    assert orders == [] and notes == []
    jobs = {"unheld-pull-requests": {"pr-5": "x"}}
    stage_job_tick._drop_held_elsewhere(jobs, {}, [row], got, "repo")
    assert jobs == {"unheld-pull-requests": {}}, "no job offered"

    put(home)
    home._repos = {ROOT: board()}
    seen = [got]
    monkeypatch.setattr(home, "_homes_elsewhere", lambda _repo: seen[0], raising=False)
    prs(home, {**row, "updated": z(STUCK_NOW - timedelta(days=3))}, waits={5: {"why": "next"}})
    later = STUCK_NOW + PR_WAIT + PR_WAIT + ORDER_WAIT
    await read(home)
    assert "pr:fx#5" not in await read(home, later), "no stuck entry"
    seen[0] = NOWHERE
    await read(home, later)
    assert "pr:fx#5" in await read(home, later + PR_WAIT + ORDER_WAIT), "one where nobody holds it"


def test_an_entry_claimed_elsewhere_is_offered_to_nobody_here():
    row = {"id": "TD-9", "kind": "build", "owner": "grinder", "pickable": "yes", "team": ""}
    assert reading_on(None, facts(entry=row, teams=("t",))).pickable
    assert not reading_on(None, facts(entry=row, teams=("t",), claimed_elsewhere=True)).pickable
