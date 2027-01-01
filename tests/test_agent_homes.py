"""The host agent's half of several homes on one repo (design §4.4c, TD-3956, `sessionorc.agent_homes`): the step over a
scratch repo and its bare origin, what it leaves the home to do, the account it goes by, what holds an act back, and the
two RPCs."""

from __future__ import annotations

import asyncio
import copy
import json
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from test_homes import two  # noqa: F401 — the fixture
from test_stagerecord import repo  # noqa: F401 — the fixture `two` takes

from sessionorc import agent_homes, agent_settings, agent_stage, hosts
from sessionorc import settings as settings_mod
from sessionorc import sync as sync_mod
from sessionorc.agent_common import RpcError
from sessionorc.agent_homes import LOGIN_EVERY, HomesMixin
from sessionorc.agent_settings import SettingsMixin
from sessionorc.agent_stage import StageMixin
from sessionorc.agent_tick import TickMixin
from sessionorc.store import HostStore
from shiftlead import cli, homes
from shiftlead.stagerecord import StageStore, StateError, new_record

pytestmark = pytest.mark.unit

ASIDE = homes.aside_words("b")  # the scratch checkout's name


class _Home(HomesMixin):
    """One home's host agent: what `HomesMixin` reads of it, with the `host` record kept by the real store."""

    host = "here"

    def __init__(self, path, *, graph=None) -> None:
        self.host_store = HostStore(path)
        self._host_rec = self.host_store.load()
        self._repos: dict[str, Any] = {}
        self._logins: dict[tuple[str, str], str] = {}
        self.graph = graph or {}
        self.closed: list[str] = []
        self.notes: list[str] = []

    def _graph(self):
        return self.graph

    def _claim_repo(self, s):
        return str(s.repo).rsplit("/", 1)[-1]

    def _live_claims(self, **_kw):
        return iter(())

    async def rpc_close(self, rid):
        self.closed.append(rid)

    def _system_note(self, _to, text, *, fold):
        self.notes.append(fold)

    async def _push_changes(self):
        pass

    async def _retake(self, _root):
        pass

    # what `TickMixin._mark_taken` reads beside the homes' marks: no stage pass, no claim
    _first_shape_off = True
    _claims_refused: dict[str, Any] = {}

    def _switched_repos(self):
        return set()

    def _op_start(self, _kind, _target):
        pass


@pytest.fixture
def host(two, tmp_path, monkeypatch):  # noqa: F811
    """`(a, make)`: home a's `Home` of `test_homes`, and a maker of host agents over its checkout."""
    a, b = two
    root = str(b.root)
    monkeypatch.setattr(agent_homes.hosts, "local_host", lambda: SimpleNamespace(name="beta", repos=lambda: [root]))
    monkeypatch.setattr(hosts, "local_host", lambda: SimpleNamespace(name="beta", repos=lambda: [root]))
    monkeypatch.setattr(sync_mod, "home_login", lambda *_a: "paul")
    monkeypatch.setattr(sync_mod, "login_host", lambda _remote: ("github", "github.com"))
    monkeypatch.setattr(settings_mod, "read", lambda: _settings(root))
    monkeypatch.setattr(settings_mod, "load", lambda: _settings(root))
    return a, lambda name="h.json", **kw: _Home(tmp_path / name, **kw), root


def _settings(root: str) -> dict[str, Any]:
    name = root.rsplit("/", 1)[-1]
    return {"cut_over": "2026-12-01", "teams": {"ao": {"repo": name, "flow": "build", "logins": ["claude:a"]}}}


def _started(h: _Home) -> None:
    h._host_rec.setdefault("teams", {})["ao"] = {"started": {"since": "2026-12-26T12:00:00Z", "by": "person"}}


def _session(team="ao", stage="build", at="", state="idle", created="2026-12-01T00:00:00Z"):
    return SimpleNamespace(team=team, stage=stage, repo=at, state=state, git=None, created=created)


def test_a_team_another_home_lists_is_stopped_its_sessions_closed_and_the_person_told_once(host):
    a, make, root = host
    a.start("ao")
    name = root.rsplit("/", 1)[-1]
    graph = {
        "w1": _session(at=f"/n/{name}"),
        "seat": _session(stage=None, at=f"/n/{name}"),
        "other": _session(team="else", at=f"/n/{name}"),
        "gone": _session(at=f"/n/{name}", state="exited"),
        "away": _session(at="/n/elsewhere"),
    }
    h = make(graph=graph)
    _started(h)
    got = asyncio.run(h._homes_step(root))
    assert got.stop == ["ao"] and h._host_rec["teams"]["ao"]["stopped"]["by"] == "taken"
    assert h.closed == [], "a listed name stops the mark; only a take-over or standing aside ends sessions"
    assert asyncio.run(h._homes_end(name, ["ao"], {})) == set()
    assert h.closed == ["w1"], "a stage's session, closed as any close, so unpushed work is kept"
    listed = [f for f in h.notes if f.startswith("homes-listed")]
    assert len(listed) == 1
    asyncio.run(h._homes_step(root))
    assert [f for f in h.notes if f.startswith("homes-listed")] == listed


def test_the_step_runs_with_no_settings_and_with_no_team_on_the_repo(host, monkeypatch):
    a, make, root = host
    a.start("ao")
    for doc in (None, {"teams": {}}):
        monkeypatch.setattr(settings_mod, "read", lambda doc=doc: doc)
        h = make()
        got = asyncio.run(h._homes_step(root))
        assert got.branch is not None and homes.read(a.store).files[a.me.id]["teams"], "read, and nothing taken off"
        assert not got.stop and h._homes_predicate(root.rsplit("/", 1)[-1])[0] is not None


def test_the_account_is_asked_again_an_hour_after_it_was_last_asked(host, monkeypatch):
    _a, make, _root = host
    answers = ["paul", None, "heather"]
    asked: list[int] = []
    monkeypatch.setattr(sync_mod, "home_login", lambda *_a: asked.append(1) or answers[len(asked) - 1])
    clock = [1000.0]
    monkeypatch.setattr(agent_homes.time, "monotonic", lambda: clock[0])
    h = make()
    assert h._homes_login("x") == "paul" and h._homes_login("x") == "paul" and len(asked) == 1
    clock[0] += LOGIN_EVERY
    assert h._homes_login("x") == "paul" and len(asked) == 2, "an ask that fails keeps the last answer"
    clock[0] += LOGIN_EVERY
    assert h._homes_login("x") == "heather" and len(asked) == 3


def test_a_start_and_the_schedules_start_are_refused_in_the_designs_words(host):
    a, make, root = host
    a.start("ao")
    name = root.rsplit("/", 1)[-1]
    h = make()
    words = f"{name} already has a team ao, on alpha: make this one under another name"
    with pytest.raises(RpcError, match="already has a team ao"):
        asyncio.run(h._homes_start("ao", name))
    assert asyncio.run(h._schedule_homes("ao", name)) == ("left", words)
    asyncio.run(h._homes_step(root))
    assert h._homes_page("ao", name) == (False, words), "a page reads what the step left, and waits for no step"
    assert asyncio.run(h._homes_whose("ao", name)) == {"kind": "other", "name": "alpha"}


def test_the_schedules_start_waits_for_a_branch_it_could_not_write_and_for_the_check(host, monkeypatch):
    a, make, root = host
    name = root.rsplit("/", 1)[-1]
    h = make()
    real = homes.start

    def away(*_a, **_kw):
        raise StateError("origin away")

    monkeypatch.setattr(homes, "start", away)
    how, words = asyncio.run(h._schedule_homes("ao", name))
    assert how == "wait-branch" and "origin away" in words
    monkeypatch.setattr(homes, "start", lambda *_a, **_kw: homes.WAIT_WORDS)
    assert asyncio.run(h._schedule_homes("ao", name)) == ("wait-check", homes.WAIT_WORDS)
    h._host_rec["homes"] = {"repos": {name: {"aside": {"since": "2026-12-26T12:00:00Z"}}}}
    assert asyncio.run(h._schedule_homes("ao", name)) == ("left", homes.WAIT_WORDS), "a person's to settle"
    monkeypatch.setattr(homes, "start", real)


def test_the_schedules_start_waits_for_a_take_over_the_step_has_not_handled(host, monkeypatch):
    _, make, root = host
    h, name = make(), root.rsplit("/", 1)[-1]

    def untold(*_args, **_kw):
        return homes.UNTOLD_WORDS

    monkeypatch.setattr(homes, "start", untold)
    assert asyncio.run(h._schedule_homes("ao", name)) == ("wait-branch", homes.UNTOLD_WORDS)


def test_the_schedules_start_writes_nothing_on_a_home_that_stands_aside(host):
    _a, make, root = host
    name = root.rsplit("/", 1)[-1]
    h = make()
    kept = {"aside": {"since": "2026-12-26T12:00:00Z"}}
    h._host_rec["homes"] = {"repos": {name: copy.deepcopy(kept)}}
    assert asyncio.run(h._schedule_homes("ao", name)) == ("left", homes.aside_words(name))
    assert h._host_rec["homes"]["repos"][name] == kept, "no ten minutes begun, so no clock ends it"
    with pytest.raises(RpcError, match=homes.WAIT_WORDS):  # the person's Start begins them
        asyncio.run(h._homes_start("ao", name, person=True))
    assert "wait" in h._host_rec["homes"]["repos"][name]


def test_the_wait_and_standing_aside_survive_a_restart_and_hold_a_failed_step(host, monkeypatch):
    _a, make, root = host
    name = root.rsplit("/", 1)[-1]
    h = make()
    h._host_rec["homes"] = {"repos": {name: {"aside": {"since": "2026-12-26T12:00:00Z"}}}}
    h.host_store.save(h._host_rec)
    again = make()  # the record read from disk, as a host agent restarted
    aside = homes.aside_words(name)
    assert again._homes_held_now(name) == aside

    def fail(**_kw):
        raise OSError("origin away")

    monkeypatch.setattr(homes, "step", lambda *a, **kw: fail())
    got = asyncio.run(again._homes_step(root))
    assert got is not None and got.held == aside, "a step that fails still holds the repo"
    again._host_rec["homes"]["repos"][name] = {"wait": {"since": "2026-12-26T12:00:00Z"}}
    assert asyncio.run(again._homes_step(root)).held == homes.WAIT_WORDS
    again._host_rec["homes"]["repos"].clear()
    again.__dict__.pop("_homes_held")
    assert asyncio.run(again._homes_step(root)).held == agent_homes.UNREAD, "no reading since this start to stand"
    monkeypatch.undo()


def test_a_step_that_has_never_read_the_branch_leaves_the_pass_untaken(host, monkeypatch):
    a, make, root = host
    a.start("ao")
    handed: list[list[str]] = []

    class Passing(_Home, StageMixin):
        async def _retake(self, _root) -> None:
            pass

    h = Passing(make().host_store.path)
    _started(h)
    a.store.write({f"homes/{h._homes_id()}.json": json.dumps({"name": "beta", "teams": {"mine": {}}}) + "\n"}, "t")
    h._repos[root] = {"ledger": {"entries": []}, "prs": {"open": [], "recent": []}}
    calls = SimpleNamespace(call=lambda **kw: handed.append(sorted(kw["teams"])))
    real, away = homes.read, [True]

    def read(store):
        if away[0]:
            raise StateError("origin is away")
        return real(store)

    def run() -> None:
        asyncio.run(h._stage_repo(calls, root, {"root": root, "teams": {"ao": {}, "mine": {}}}))

    monkeypatch.setattr(homes, "read", read)
    run()
    assert handed == [] and h._host_rec["teams"]["ao"]["started"], "nothing says whose `ao` is yet"
    away[0] = False
    run()
    assert handed == [["mine"]] and h._host_rec["teams"]["ao"]["stopped"]["by"] == "taken"
    away[0] = True
    run()
    assert handed == [["mine"], ["mine"]], "the last reading stands"
    asyncio.run(h.rpc_repo_homes_act(new_id=True))
    run()
    assert len(handed) == 2, "a new id has read nothing yet"


def test_a_started_team_a_newer_format_holds_says_so_on_its_page(host, monkeypatch):
    a, make, root = host
    name = root.rsplit("/", 1)[-1]

    class Shown(_Home, SettingsMixin):
        def _team_node(self, _doc, _name):
            return None

        async def _host_logins(self, *_a, **_kw):
            return SimpleNamespace(rows={})

        async def _logins_elsewhere(self, _node):
            return set()

        def _team_head(self, _team, _doc=None):
            return {}

        def _set_marks(self):
            return {}

    monkeypatch.setattr(settings_mod, "team_extra", lambda *_a: 0)
    monkeypatch.setattr(agent_settings, "home_call", lambda _name: SimpleNamespace(call=lambda **kw: {}))
    h = Shown(make().host_store.path)
    h._intent_sent = {}
    a.start("ao")
    h._homes_refused = {"ao": "a Start's refusal from before the team started"}
    _started(h)
    assert asyncio.run(h.rpc_team_show(team="ao")) == {}, "a started team has no Start to refuse"
    a.store.write({f"homes/{a.me.id}.json": json.dumps({**a.file(), "format": 2}) + "\n"}, "newer")
    h.__dict__.pop("_homes_read", None)
    asyncio.run(h._homes_step(root))
    assert asyncio.run(h.rpc_team_show(team="ao")) == {"start_refused": homes.held_words("alpha", name)}


def test_new_id_waits_for_a_step_under_way_and_nothing_of_the_old_id_comes_back(host, monkeypatch):
    _a, make, root = host
    name = root.rsplit("/", 1)[-1]
    h = make()
    had = h._homes_id()
    inside, go_on = threading.Event(), threading.Event()
    went_by: list[str] = []

    def step(_store, me, state, save, **_kw):
        went_by.append(me.id)
        if not inside.is_set():
            state["wait"] = {"since": "2026-12-26T12:00:00Z"}
            inside.set()
            assert go_on.wait(10)
            save()
        return homes.StepResult()

    monkeypatch.setattr(homes, "step", step)

    async def go() -> None:
        first = asyncio.create_task(h._homes_step(root))
        assert await asyncio.to_thread(inside.wait, 10)
        renewing = asyncio.create_task(h.rpc_repo_homes_act(new_id=True))
        behind = asyncio.create_task(h._homes_step(root))
        await asyncio.sleep(0.2)
        assert not renewing.done() and h._homes_id() == had
        go_on.set()
        await asyncio.gather(first, renewing, behind)

    asyncio.run(go())
    assert h._homes_id() != had and name not in (h._host_rec["homes"].get("repos") or {})
    assert went_by == [had, h._homes_id()], "the step queued behind it goes by the new id"


def test_a_held_repo_has_no_pass(host):
    _a, make, root = host
    ran: list[str] = []

    class Passing(_Home, StageMixin):
        async def _homes_step(self, root):
            return homes.StepResult(held=ASIDE)

        async def _stage_end_pool(self, *_a):
            ran.append("pass")

    h = Passing(make().host_store.path)

    def passed(**_kw):
        ran.append("call")

    asyncio.run(h._stage_repo(passed, root, {"teams": {"ao": {}}}))
    assert not ran


def test_a_step_that_waits_behind_a_delete_reads_the_settings_it_left(host, monkeypatch):
    a, make, root = host
    name = root.rsplit("/", 1)[-1]
    h = make()
    doc = _settings(root)
    monkeypatch.setattr(settings_mod, "read", lambda: copy.deepcopy(doc))
    h._host_rec.setdefault("teams", {})["ao"] = {"stopped": {"at": "x"}}

    async def go() -> None:
        await h._homes_step(root)

        async def delete() -> None:
            await h._homes_delete("ao", name)
            doc["teams"] = {}  # as **Delete** writes the settings, before it yields

        deleting = asyncio.create_task(delete())
        while not h._homes_lock(name).locked():
            await asyncio.sleep(0)
        await asyncio.gather(deleting, h._homes_step(root))

    asyncio.run(go())
    assert "ao" not in homes.teams_of(homes.read(a.store).files.get(h._homes_id()))


class _Passing(_Home, StageMixin):
    """A home with one repo's homes read as `branch`, this home's id `me`."""

    branch: homes.Branch
    me = "bbbbbbbb"

    async def _homes_step(self, root):
        return homes.StepResult()

    def _homes_predicate(self, _repo):
        return self.branch, self.me

    async def _retake(self, _root) -> None:
        pass


def _pass_over(host, theirs: list[str], teams: list[str]) -> tuple[list[dict[str, Any]], _Passing]:
    """One `_stage_repo` of `teams` where another home lists `theirs`: what the pass was handed, and the home."""
    _a, make, root = host
    h = _Passing(make().host_store.path)
    h.branch = homes.Branch(
        {
            "aaaaaaaa": {"name": "alpha", "teams": {t: {} for t in theirs}},
            "bbbbbbbb": {"name": "beta", "teams": {t: {} for t in teams if t not in theirs}},
        }
    )
    h._repos[root] = {"ledger": {"entries": []}, "prs": {"open": [], "recent": []}}
    handed: list[dict[str, Any]] = []
    calls = SimpleNamespace(
        call=lambda **kw: handed.append(kw),
        unteamed_waits=lambda *_a, **_kw: {"1234abcd": {"why": "elsewhere"}},
        unteamed_pr_waits=lambda *_a, **_kw: {"7": {"why": "elsewhere"}},
    )
    asyncio.run(h._stage_repo(calls, root, {"root": root, "teams": {t: {} for t in teams}}))
    return handed, h


def test_a_pass_is_handed_this_homes_teams_alone(host):
    handed, _h = _pass_over(host, theirs=["ao"], teams=["ao", "mine"])
    assert [sorted(kw["teams"]) for kw in handed] == [["mine"]]


def test_rule_13_is_still_read_where_every_team_of_the_repo_is_anothers(host, monkeypatch):
    _a, _make, root = host
    name = root.rsplit("/", 1)[-1]
    monkeypatch.setattr(agent_stage, "board_orders", lambda _reading: [])
    monkeypatch.setattr(agent_stage, "pr_readings", lambda _reading: {"prs": {}, "orders": [], "entries": []})
    handed, h = _pass_over(host, theirs=["ao"], teams=["ao"])
    assert handed == []
    assert h._board_waits[name] == {"1234abcd": {"why": "elsewhere"}} and h._pr_waits[name] == {
        "7": {"why": "elsewhere"}
    }


def test_the_acts_are_the_persons_own(host):
    _a, make, _root = host
    h = make(
        graph={
            "s1": SimpleNamespace(name="w", unattended=True, adapter="claude-code", controllers=[], host="", id="s1")
        }
    )
    with pytest.raises(RpcError):
        asyncio.run(h.rpc_repo_homes_act(new_id=True, caller="s1"))


def test_the_repo_homes_read_and_the_new_id(host):
    a, make, root = host
    a.start("ao")
    name = root.rsplit("/", 1)[-1]
    h = make()
    got = asyncio.run(h.rpc_repo_homes(name))
    assert [x["name"] for x in got["repos"][0]["homes"]] == ["beta", "alpha"]
    with pytest.raises(RpcError, match="not a registered checkout"):
        asyncio.run(h.rpc_repo_homes("nope"))
    had = h._homes_id()
    change = asyncio.run(h.rpc_repo_homes_act(new_id=True))["change"]
    assert h._homes_id() != had and h._homes_id() in change and copy.deepcopy(h._host_rec)["homes"]["id"]


def test_a_take_over_through_the_rpc_moves_the_team_and_says_so(host):
    a, make, root = host
    a.start("ao")
    name = root.rsplit("/", 1)[-1]
    h = make()
    got = asyncio.run(h.rpc_repo_homes_act(name, take_over="alpha"))
    assert got["teams"] == ["ao"] and "took 0 entries" in got["change"]
    with pytest.raises(RpcError, match="no one other home named nobody"):
        asyncio.run(h.rpc_repo_homes_act(name, take_over="nobody"))


def test_ao_repo_homes_prints_each_home_and_asks_before_a_take_over(host, monkeypatch, capsys):
    a, make, root = host
    a.start("ao")
    name = root.rsplit("/", 1)[-1]
    h = make()
    calls: list[str] = []

    def call(method, **kw):
        calls.append(method)
        return asyncio.run(getattr(h, f"rpc_{method}")(**kw))

    monkeypatch.setattr(cli, "call_sync", call)
    assert cli.main(["repo", "homes", name]) == 0
    out = capsys.readouterr().out
    assert "alpha: seen" in out and "teams ao" in out and "account paul" in out
    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    assert cli.main(["repo", "homes", name, "--take-over", "alpha"]) == 1
    assert "repo_homes_act" not in calls, "nothing is written without a yes"
    assert cli.main(["repo", "homes", name, "--take-over", "alpha", "--yes"]) == 0
    assert "took 0 entries" in capsys.readouterr().out


def test_a_step_queued_behind_new_id_whose_read_fails_leaves_the_pass_untaken(host, monkeypatch):
    _a, make, root = host
    h = make()
    inside, go_on = threading.Event(), threading.Event()

    def step(*_a, **_kw):
        if inside.is_set():
            raise StateError("origin away")
        inside.set()
        assert go_on.wait(10)
        return homes.StepResult()

    monkeypatch.setattr(homes, "step", step)

    async def go() -> Any:
        first = asyncio.create_task(h._homes_step(root))
        assert await asyncio.to_thread(inside.wait, 10)
        renewing = asyncio.create_task(h.rpc_repo_homes_act(new_id=True))
        behind = asyncio.create_task(h._homes_step(root))
        await asyncio.sleep(0.2)
        go_on.set()
        await asyncio.gather(first, renewing)
        return await behind

    got = asyncio.run(go())
    assert got is not None and got.held == agent_homes.UNREAD, "read under no id since `--new-id`"


def test_a_start_that_waits_behind_a_delete_lists_nothing_again(host, monkeypatch):
    a, make, root = host
    name = root.rsplit("/", 1)[-1]
    h = make()
    doc = _settings(root)
    monkeypatch.setattr(settings_mod, "read", lambda: copy.deepcopy(doc))

    async def go() -> None:
        await h._homes_start("ao", name)

        async def delete() -> None:
            await h._homes_delete("ao", name)
            doc["teams"] = {}  # as **Delete** writes the settings, before it yields

        deleting = asyncio.create_task(delete())
        while not h._homes_lock(name).locked():
            await asyncio.sleep(0)
        got = await h._schedule_homes("ao", name)
        await deleting
        assert got == ("left", f"ao was not started: it is no longer a team on {name}")

    asyncio.run(go())
    assert "ao" not in homes.teams_of(homes.read(a.store).files.get(h._homes_id()))


def test_the_repos_homes_read_carries_what_this_homes_log_answered_and_could_not_lift(host):  # noqa: F811
    _a, make, root = host
    h = make()
    stuck = [{"id": "TD-9", "gate": "event (applied)", "why": "w"}]
    h._repos[root] = {"host_log_stuck": stuck}
    [row] = asyncio.run(h.rpc_repo_homes(root.rsplit("/", 1)[-1]))["repos"]
    assert row["stuck"] == stuck


def test_another_homes_entry_reaches_the_pages_and_a_failed_read_keeps_it(host, monkeypatch):
    """§4.4c *On the pages*: the step's marks are laid on the repo's ledger, and a read that fails is not a reading of
    nothing held."""
    a, make, root = host
    a.start("ao")
    a.store.put_entry(new_record("TD-190", "f", "build", team="ao"), "t")
    h = make()
    name = root.rsplit("/", 1)[-1]
    h._repos[root] = {"ledger": {"entries": [{"id": "TD-190"}]}}

    def drawn() -> tuple[Any, Any]:
        reading = copy.deepcopy(h._repos[root])
        TickMixin._mark_taken(h, root, reading)
        got = reading["ledger"]["entries"][0].get("taken") or {}
        return got.get("why"), (h._repos[root]["homes"].get("band") or {}).get("homes")

    asyncio.run(h._homes_step(root))
    why, band = drawn()
    assert why == "at Build on alpha" and [x["name"] for x in band] == ["beta", "alpha"]
    assert name in h._homes_marks

    def fail(*_a, **_kw):
        raise StateError("origin is away")

    for broken in ("held_on", "view"):
        with monkeypatch.context() as m:
            m.setattr(homes, broken, fail)
            asyncio.run(h._homes_step(root))
        assert drawn() == (why, band), f"{broken} failed: the last reading stands"


def test_the_shared_work_and_a_take_over_to_a_team_through_the_rpc(host):
    a, make, root = host
    a.start("ao")
    a.start("night")
    a.store.put_entry(new_record("TD-190", "f", "build", team="night"), "t")
    h = make()
    name = root.rsplit("/", 1)[-1]
    with pytest.raises(RpcError, match=f"start a team on {name} here first"):
        asyncio.run(h.rpc_repo_homes_act(name, shared_here=True))
    state = h._homes_rec().setdefault("repos", {}).setdefault(name, {})
    me = homes.Me(h._homes_id(), "beta", "paul")
    store = StageStore(root)
    assert homes.start(store, me, state, lambda: None, team="day", repo=name, marks={}, person=True) is None
    assert "does the shared work of" in asyncio.run(h.rpc_repo_homes_act(name, shared_here=True))["change"]
    with pytest.raises(RpcError, match="nobody is no team of this home's"):
        asyncio.run(h.rpc_repo_homes_act(name, take_over="alpha", to="nobody"))
    got = asyncio.run(h.rpc_repo_homes_act(name, take_over="alpha", to="day"))
    assert got["to"] == "day" and store.entry("TD-190")["team"] == "day"


# -- what a take-over leaves to do outlives a step that fails, a restart and a refused close (TD-4650) ----------


def _taken_over(host, **kw) -> tuple[_Home, str, str]:
    """Home b's host agent with team `ao` started and a stage's session of it, then taken over by home a."""
    a, make, root = host
    name = root.rsplit("/", 1)[-1]
    h = make(graph={"w1": _session(at=f"/n/{name}")}, **kw)
    asyncio.run(h._homes_start("ao", name, person=True))
    _started(h)
    h.host_store.save(h._host_rec)
    a.set_up, a.marks = ["ao"], {"ao": {"stopped": {"at": "x"}}}
    got = homes.take_over(a.store, a.me, a.state, a.save, name="beta", repo="repo", set_up=a.set_up)
    assert got["teams"] == ["ao"]
    return h, root, name


def _owed(h: _Home, name: str) -> Any:
    return h.host_store.load()["homes"]["repos"][name].get("owed")


def _told(h: _Home) -> list[str]:
    return [f for f in h.notes if f.startswith("homes-taken")]


def test_a_step_that_fails_after_it_marked_the_take_over_handled_still_ends_the_sessions(host, monkeypatch):
    h, root, name = _taken_over(host)

    def fail(*_a, **_kw):
        raise StateError("the store could not be read")

    with monkeypatch.context() as m:
        m.setattr(homes.homes_claims, "holds_now", fail)
        asyncio.run(h._homes_step(root))
    asyncio.run(h._homes_step(root))
    assert h.closed == ["w1"] and len(_told(h)) == 1
    assert h._host_rec["teams"]["ao"]["stopped"]["by"] == "taken" and _owed(h, name) is None


def test_a_restart_before_the_steps_result_is_carried_out_loses_none_of_it(host):
    h, root, name = _taken_over(host)

    async def dropped():
        kw = {"marks": h._host_rec["teams"], "set_up": ["ao"], "live": []}
        return await h._homes(root, "step", repo=name, **kw)

    assert asyncio.run(dropped()).end == ["ao"] and not h.closed and not h.notes
    again = host[1](graph=h.graph)
    asyncio.run(again._homes_step(root))
    asyncio.run(again._homes_step(root))
    assert again.closed == ["w1"] and len(_told(again)) == 1
    assert again._host_rec["teams"]["ao"]["stopped"]["by"] == "taken" and _owed(again, name) is None


def test_a_refused_close_is_tried_again_and_leaves_what_was_started_since(host):
    class Refusing(_Home):
        down = True

        async def rpc_close(self, rid):
            if self.down:
                raise RpcError("the node's link is down")
            await super().rpc_close(rid)

    a, make, root = host
    name = root.rsplit("/", 1)[-1]
    h = Refusing(make().host_store.path, graph={"w1": _session(at=f"/n/{name}")})
    asyncio.run(h._homes_start("ao", name, person=True))
    _started(h)
    a.set_up = []  # no team of that name there, so this home's may be started again
    homes.take_over(a.store, a.me, a.state, a.save, name="beta", repo="repo", set_up=a.set_up)
    asyncio.run(h._homes_step(root))
    assert not h.closed and _owed(h, name)["end"] == ["ao"] and len(_told(h)) == 1
    # the person starts the team again before the node is back: its mark and its new session are this home's
    h._host_rec["teams"]["ao"] = {"started": {"since": "2099-01-01T00:00:00Z", "by": "person"}}
    h.graph["w2"] = _session(at=f"/n/{name}", created="2099-01-01T00:00:00Z")
    h.down = False
    asyncio.run(h._homes_step(root))
    assert h.closed == ["w1"] and len(_told(h)) == 1 and _owed(h, name) is None
    assert "started" in h._host_rec["teams"]["ao"]
