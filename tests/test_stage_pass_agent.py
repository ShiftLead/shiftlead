"""The host agent's half of the stage pass (design §4.9c *The home acts only where no session will*, TD-2051): the
home starts one detached pass a minute after the cut-over, hands each repo with switched teams to
`shiftlead.stage_tick` in a thread of its own with what only it holds, without waiting for it (TD-2600), and tells the
person once of a failing flow."""

from __future__ import annotations

import asyncio
import gc
import inspect
import threading
import time
import warnings
from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from homes_stub import NoHomes

from sessionorc import agent_stage, hosts, roomwait, stall
from sessionorc.agent_stage import STAGE_EVERY, StageMixin, refused_words, rested_words, stage_teams, told
from sessionorc.client import AgentError, HomeStopping

pytestmark = pytest.mark.unit


def settings_doc() -> dict[str, Any]:
    return {
        "cut_over": "2026-12-01",
        "teams": {
            "build-r": {"repo": "r", "host": "here", "flow": "build"},
            "other-r": {"repo": "r", "host": "here", "flow": "build"},
            "s-team": {"repo": "s", "host": "here", "flow": "build"},
            "old-shape": {"flow": "build", "on_work": "free-pick"},  # no repo: not switched
        },
    }


def test_switched_teams_are_grouped_by_their_repos_name() -> None:
    got = stage_teams(settings_doc())
    assert sorted(got) == ["r", "s"] and sorted(got["r"]) == ["build-r", "other-r"]
    assert "old-shape" not in {t for teams in got.values() for t in teams}
    assert stage_teams({}) == {} and stage_teams({"teams": "nonsense"}) == {}


def test_the_person_is_told_the_flows_problems() -> None:
    text = told("t", ("stage x has no reader",))
    assert text.startswith("Team t's flow stopped passing its check") and "- stage x has no reader" in text


class _Agent(NoHomes, StageMixin):
    """The home: a registry of `/c/r` and `/c/s`, readings for `/c/r` only, a node `n` whose roster is `roster`."""

    host = "here"

    def __init__(self, roster: list[str] | None = None) -> None:
        self.mode = "home"
        self._first_shape_off = True
        self._repos = {"/c/r": {"ledger": {"entries": [{"id": "TD-7"}]}, "prs": {"open": [], "recent": []}}}
        self._intent_sent: dict[str, dict] = {"n": {}}
        self._host_rec: dict[str, Any] = {"teams": {"build-r": {"balance": {"crossed": False}}}}
        self._full_spells: list[dict[str, str]] = []
        self.remote: dict[str, dict] = {"n": {}}
        self.roster = roster if roster is not None else []
        self.notes: list[tuple[str, str, str | None]] = []
        self.folds: list[str | None] = []  # each note's fold key (§4.10 rule 2, TD-2640)
        self.dispatched: list[dict] = []
        self.answer: dict[str, Any] = {"result": {"ok": True}}
        self.sessions: dict[str, Any] = {}
        self._taken: dict[str, dict] = {}
        self._claims_refused: dict[str, dict] = {}
        self._explained: dict[str, dict] = {}
        self.retaken: list[str] = []  # each checkout whose marks a pass had worked out again (TD-3530)

    async def _retake(self, root: str) -> None:
        self.retaken.append(root)

    def _outside(self, _root: str, _pr: Any) -> str | None:
        return None

    def _graph(self) -> dict[str, Any]:
        return {
            "w1": SimpleNamespace(repo="/c/r", outbox=[]),
            "w2@n": SimpleNamespace(repo="/n/r", outbox=[]),
            "w3@n": SimpleNamespace(repo="/n/q", outbox=[]),
        }

    async def _host_roster(self, host: str) -> list[str]:
        return list(self.roster)

    def _system_note(self, to: str, text: str, *, team: str | None = None, fold: str | None) -> None:
        self.notes.append((to, text, team))
        self.folds.append(fold)

    async def _dispatch_inner(self, req: dict[str, Any]) -> dict[str, Any]:
        self.dispatched.append(req)
        return {"id": req["id"], **self.answer}


def run_pass(agent: _Agent) -> None:
    """One stage pass, and the repos' threads it handed out run to their ends (they are not the pass's, TD-2600)."""

    async def go() -> None:
        await agent._stage_pass()
        await asyncio.gather(*agent.__dict__.get("_stage_repos", {}).values())

    asyncio.run(go())


@pytest.fixture
def body(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """`stage_tick` as a module that records each repo's arguments and tells of team `build-r` once."""
    calls: list[dict[str, Any]] = []

    def call(**kw: Any) -> Any:
        calls.append(kw)
        return SimpleNamespace(tell={"build-r": ("flow build is not found",)})

    module = SimpleNamespace(call=call, Kept=lambda: SimpleNamespace(kept=True))
    monkeypatch.setattr(agent_stage, "home_call", lambda name: module if name == "stage_tick" else pytest.fail(name))
    monkeypatch.setattr(agent_stage.settings_mod, "read", settings_doc)
    monkeypatch.setattr(hosts, "local_host", lambda: SimpleNamespace(repos=lambda: ["/c/r", "/c/s"]))
    monkeypatch.setattr(hosts, "nodes", lambda: {"n": {}})
    return calls


def test_the_pass_and_each_repos_part_are_the_stage_tasks_section(
    monkeypatch: pytest.MonkeyPatch, body: list[dict[str, Any]]
) -> None:
    """TD-4436, design §4.4 *What the calls and the tick's steps spend is named too*: one section between the pass,
    which copies the graph on the loop before any repo's part, and the parts it hands out."""
    spent = stall.Spent()
    monkeypatch.setattr(stall, "spent", spent)
    graph = _Agent()._graph()

    def slow_graph() -> Any:
        end = time.thread_time() + 0.1
        while time.thread_time() < end:
            pass
        return graph

    def one_pass(agent: _Agent) -> None:
        async def go() -> None:
            agent._first_shape_off = True
            agent._stage_due()
            assert agent._stage_task is not None
            await agent._stage_task
            await asyncio.gather(*agent._stage_running().values())

        asyncio.run(go())

    agent = _Agent()
    agent._graph = slow_graph  # type: ignore[method-assign]
    agent._repos = {}
    one_pass(agent)
    got = spent.view()["sections"]["task · stage"]
    assert got["n"] == 1 and got["busy"] >= 0.1 and not body
    one_pass(_Agent())
    assert spent.view()["sections"]["task · stage"]["n"] == 3 and len(body) == 1


def test_a_repo_read_is_passed_with_what_only_the_home_holds(body: list[dict[str, Any]]) -> None:
    agent = _Agent(roster=["/n/r", "/n/q"])
    # a node's full disk spells as the home holds them, and the home's own as it keeps them (§4.9c act 4, TD-3461)
    agent._host_rec["disk_full"] = {"n": [{"since": "x"}], "here": [{"since": "stale"}]}
    agent._full_spells = [{"since": "y"}]
    run_pass(agent)
    assert [c["root"] for c in body] == ["/c/r"], "a repo the home has not read yet waits for its reading"
    got = body[0]
    assert sorted(got["teams"]) == ["build-r", "other-r"]
    assert got["entries"] == [{"id": "TD-7"}] and got["prs"] == {"open": [], "recent": []}
    assert got["entries"] is not agent._repos["/c/r"]["ledger"]["entries"], "the thread gets copies"
    assert got["snapshotted"] == frozenset({"n"}) and got["local"] == "here"
    assert got["checkouts"] == {"here": ["/c/r"], "n": ["/n/r"]}
    assert got["registries"] == {"n": ["/n/r"]}, "the node's registry apart from its sessions' repos (TD-2417)"
    assert got["host_teams"] == agent._host_rec["teams"] and got["host_teams"] is not agent._host_rec["teams"]
    assert set(got["graph"]) == {"w1", "w2@n", "w3@n"}
    assert got["disk_full"] == {"n": [{"since": "x"}], "here": [{"since": "y"}]}
    kept = got["kept"]
    run_pass(agent)
    assert body[1]["kept"] is kept, "one Kept per repo, held between passes"
    assert agent.notes == [("person", told("build-r", ("flow build is not found",)), "build-r")] * 2
    assert agent.folds == ["flow-check:build-r"] * 2  # the second folds into the first (§4.10 rule 2, TD-2640)


def test_a_node_whose_roster_gave_nothing_is_named_with_its_sessions_repos(body: list[dict[str, Any]]) -> None:
    run_pass(_Agent(roster=[]))
    assert body[0]["checkouts"]["n"] == ["/n/r"]
    assert body[0]["registries"] == {}, "no registry answer: the sessions' repos alone name the node's checkout"


def test_a_node_with_no_checkout_of_the_repo_is_left_out(body: list[dict[str, Any]]) -> None:
    agent = _Agent(roster=["/n/q"])
    agent._graph = lambda: {"w3@n": SimpleNamespace(repo="/n/q", outbox=[])}  # type: ignore[method-assign]
    run_pass(agent)
    assert body[0]["checkouts"] == {"here": ["/c/r"]}


def test_one_repos_failure_never_stops_the_pass(monkeypatch: pytest.MonkeyPatch, body: list[dict[str, Any]]) -> None:
    agent = _Agent()
    agent._repos["/c/s"] = agent._repos["/c/r"]
    seen: list[str] = []

    def call(**kw: Any) -> Any:
        seen.append(kw["root"])
        if kw["root"] == "/c/r":
            raise RuntimeError("boom")
        return None

    monkeypatch.setattr(agent_stage, "home_call", lambda _name: SimpleNamespace(call=call, Kept=object))
    run_pass(agent)
    assert sorted(seen) == ["/c/r", "/c/s"] and agent.notes == []


def test_the_pass_starts_only_at_the_home_after_the_cut_over_once_a_minute() -> None:
    async def go() -> None:
        agent = _Agent()
        ran: list[int] = []

        async def stage_pass() -> None:
            ran.append(1)

        agent._stage_pass = stage_pass  # type: ignore[method-assign]
        agent._first_shape_off = False
        agent._stage_due()
        agent.mode, agent._first_shape_off = "node", True
        agent._stage_due()
        assert agent._stage_task is None
        agent.mode = "home"
        agent._stage_due()
        await agent._stage_task
        agent._stage_due()
        assert ran == [1], "not again within the minute"
        agent._stage_at = time.monotonic() - STAGE_EVERY
        agent._stage_due()
        await agent._stage_task
        assert ran == [1, 1]

    asyncio.run(go())


def test_a_pass_still_running_is_never_joined_by_a_second() -> None:
    async def go() -> None:
        agent = _Agent()
        gate = asyncio.Event()
        ran: list[int] = []

        async def stage_pass() -> None:
            ran.append(1)
            await gate.wait()

        agent._stage_pass = stage_pass  # type: ignore[method-assign]
        agent._stage_due()
        await asyncio.sleep(0)
        agent._stage_at = float("-inf")
        agent._stage_due()
        gate.set()
        await agent._stage_task
        assert ran == [1]

    asyncio.run(go())


def test_the_threads_call_is_dispatched_on_the_loop_with_no_session_caller() -> None:
    async def go() -> None:
        agent = _Agent()
        call = agent._stage_call(asyncio.get_running_loop())
        assert await asyncio.to_thread(call, "close", id="x", closer={"by": "tick"}) == {"ok": True}
        assert agent.dispatched[0]["method"] == "close" and "caller" not in agent.dispatched[0]
        agent.answer = {"error": "no session x", "error_data": {"id": "x"}}
        with pytest.raises(AgentError, match="no session x") as e:
            await asyncio.to_thread(call, "close", id="x")
        assert e.value.data == {"id": "x"}

    asyncio.run(go())


def test_the_arguments_handed_over_are_the_ones_stage_tick_run_takes(body: list[dict[str, Any]]) -> None:
    import inspect

    from shiftlead import stage_tick

    run_pass(_Agent(roster=["/n/r"]))
    inspect.signature(stage_tick.run).bind(**body[0])


def test_a_call_that_times_out_is_left_to_finish_and_never_cancelled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_stage, "STAGE_CALL_WAIT", 0.2)

    async def go() -> None:
        agent = _Agent()
        finished: list[str] = []

        async def slow(req: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(1.5)
            finished.append(req["method"])
            return {"id": req["id"], "result": None}

        agent._dispatch_inner = slow  # type: ignore[method-assign]
        call = agent._stage_call(asyncio.get_running_loop())
        with pytest.raises(agent_stage.AgentUnavailable, match="did not answer create"):
            await asyncio.to_thread(call, "create")
        await asyncio.sleep(1.5)
        assert finished == ["create"], "the create ran to its end on the loop"

    asyncio.run(go())


def test_an_entry_whose_refusal_stands_is_told_to_the_person_once_by_its_team(
    monkeypatch: pytest.MonkeyPatch, body: list[dict[str, Any]]
) -> None:
    """TD-2051: each refusal the pass names as newly standing is one system note to the person, under its team."""
    from datetime import UTC, datetime

    r = SimpleNamespace(
        tid="TD-7",
        team="build-r",
        act="reconcile (merged)",
        why="the ledger refused the archive",
        since=datetime(2026, 11, 24, 23, 0, tzinfo=UTC),
    )
    module = SimpleNamespace(call=lambda **kw: SimpleNamespace(tell={}, refused=(r,)), Kept=lambda: None)
    monkeypatch.setattr(agent_stage, "home_call", lambda name: module)
    agent = _Agent()
    run_pass(agent)
    assert agent.notes == [("person", refused_words(r), "build-r")]
    assert agent.folds == ["refused:build-r:TD-7"]  # whatever the act and reason (§4.10 rule 2, TD-2640)
    text = refused_words(r)
    assert text.startswith("The home cannot move TD-7 (team build-r): its reconcile (merged) step was refused")
    assert "since 2026-11-24 23:00 UTC" in text and "- the ledger refused the archive" in text


def test_an_audit_that_rested_is_told_to_the_person_once_by_its_team(monkeypatch: pytest.MonkeyPatch, body) -> None:
    """TD-2053: an audit whose run is lost a second time rests, and the person is told with one note; a step that
    started or offered a run again tells nothing."""
    rested = SimpleNamespace(team="build-r", audit="docs", act=SimpleNamespace(case="silent"), tell=True)
    started = SimpleNamespace(team="build-r", audit="tests", act=SimpleNamespace(case=""), tell=False)
    module = SimpleNamespace(call=lambda **kw: SimpleNamespace(tell={}, audits=(started, rested)), Kept=lambda: None)
    monkeypatch.setattr(agent_stage, "home_call", lambda name: module)
    agent = _Agent()
    run_pass(agent)
    assert agent.notes == [("person", rested_words(rested), "build-r")]
    assert agent.folds == ["audit-rested:build-r:docs"]
    assert rested_words(rested).startswith(
        "The audit docs of team build-r lost its run twice (the second time, its session went silent)"
    )


def test_a_rested_audits_note_says_a_lost_session_was_lost() -> None:
    lost = SimpleNamespace(team="build-r", audit="docs", act=SimpleNamespace(case="lost"), tell=True)
    assert rested_words(lost).startswith(
        "The audit docs of team build-r lost its run twice (the second time, its session was lost)"
    ), "a lost session's wording, never a silent one's"


def _jobs_reading() -> dict[str, Any]:
    return {
        "ledger": {"entries": [{"id": "TD-7"}]},
        "prs": {"open": [], "recent": []},
        "work_orders": {"orders": [{"id": "board:0123abcd", "kind": "decided"}, {"kind": "no id"}]},
        "pr_orders": {"orders": [{"id": "pr:12", "kind": "red"}]},
        "boards": {"boards": [{"items": [{"key": "board:0123abcd"}]}]},
    }


def test_the_jobs_readings_are_handed_over_as_copies(body: list[dict[str, Any]]) -> None:
    agent = _Agent(roster=["/n/r"])
    agent._repos["/c/r"] = _jobs_reading()
    run_pass(agent)
    got = body[0]
    assert got["orders"] == [{"id": "board:0123abcd", "kind": "decided"}], "an order with no id is no job's"
    assert got["pr_orders"] == [{"id": "pr:12", "kind": "red"}]
    assert got["boards"] == agent._repos["/c/r"]["boards"] and got["boards"] is not agent._repos["/c/r"]["boards"]
    assert got["orders"][0] is not agent._repos["/c/r"]["work_orders"]["orders"][0], "the thread gets copies"
    import inspect

    from shiftlead import stage_tick

    inspect.signature(stage_tick.run).bind(**got)


@pytest.mark.parametrize(
    "spoil",
    [
        lambda r: r.pop("work_orders"),
        lambda r: r.update(work_orders=None),
        lambda r: r.pop("boards"),
        lambda r: r.update(boards={"error": "unreadable"}),
        lambda r: r.update(work_orders={"error": "unreadable"}),
        lambda r: r.update(pr_orders={"error": "unreadable"}),
        lambda r: r.update(prs={"error": "gh failed"}),
        lambda r: r.update(seams={"serve": {"ok": False, "lacks": [{"key": "gate", "words": "unserved: no gate"}]}}),
    ],
    ids=[
        "no-orders",
        "orders-none",
        "no-boards",
        "boards-error",
        "orders-error",
        "pr-orders-error",
        "prs-error",
        "unserved",
    ],
)
def test_no_job_reading_is_handed_over_where_one_cannot_be_judged_by(spoil: Any) -> None:
    reading = _jobs_reading()
    spoil(reading)
    assert agent_stage.job_readings(reading) == {}, "the pass then passes over no job, closing none as gone"


def test_a_served_repos_readings_are_its_jobs() -> None:
    reading = {**_jobs_reading(), "seams": {"serve": {"ok": True, "lacks": []}}}
    assert set(agent_stage.job_readings(reading)) == {"orders", "pr_orders", "boards"}


def test_a_repo_never_red_has_no_pr_orders_and_still_its_jobs() -> None:
    reading = _jobs_reading()
    reading.pop("pr_orders")
    got = agent_stage.job_readings(reading)
    assert got["pr_orders"] == [] and got["orders"] == [{"id": "board:0123abcd", "kind": "decided"}]


def test_a_slow_repos_pass_holds_back_no_other_repos(monkeypatch: pytest.MonkeyPatch, body: list) -> None:
    """TD-2600: a repo whose pass takes ten minutes (here, until released) is left out of the passes that come while
    it runs, and every other repo is passed again each time; once it ends, the next pass begins it again."""
    import threading

    release = threading.Event()
    seen: list[str] = []

    def call(**kw: Any) -> Any:
        seen.append(kw["root"])
        if kw["root"] == "/c/r" and seen.count("/c/r") == 1:
            assert release.wait(10), "the slow pass was never released"
        return None

    monkeypatch.setattr(agent_stage, "home_call", lambda _name: SimpleNamespace(call=call, Kept=object))

    async def go() -> None:
        agent = _Agent()
        agent._repos["/c/s"] = agent._repos["/c/r"]

        async def passed(root: str, times: int) -> None:
            for _ in range(500):
                if seen.count(root) >= times:
                    return
                await asyncio.sleep(0.01)
            pytest.fail(f"{root} was not passed {times} times: {seen}")

        await asyncio.wait_for(agent._stage_pass(), 5)
        await passed("/c/s", 1)
        await passed("/c/r", 1)
        for n in (2, 3):  # two more minutes' passes, each ending while /c/r's first still runs
            await asyncio.wait_for(agent._stage_pass(), 5)
            await passed("/c/s", n)
        assert seen.count("/c/r") == 1, "never in two passes at once"
        assert set(agent._stage_running()) == {"r"}
        release.set()
        await agent._stage_running()["r"]
        assert agent._stage_running() == {}
        await agent._stage_pass()
        await asyncio.gather(*agent._stage_running().values())
        assert seen.count("/c/r") == 2 and seen.count("/c/s") == 4, "begun again at the first pass after it ended"

    try:
        asyncio.run(go())
    finally:
        release.set()


def test_an_unserved_repo_hands_over_its_lack_so_its_teams_start_and_gate_nothing(body: list[dict[str, Any]]) -> None:
    """§4.9d *A team whose repo is unserved is not started* (TD-2936): the reading's lack words, a served repo none."""
    import inspect

    from shiftlead import stage_tick

    agent = _Agent(roster=["/n/r"])
    lack = "unserved: no gate (no scripts/check_cadence.py) — cure"
    agent._repos["/c/r"]["seams"] = {"serve": {"ok": False, "lacks": [{"key": "gate", "words": lack}]}}
    run_pass(agent)
    assert body[0]["unserved"] == [lack]
    inspect.signature(stage_tick.run).bind(**body[0])
    agent._repos["/c/r"]["seams"] = {"serve": {"ok": True, "lacks": []}}
    run_pass(agent)
    assert "unserved" not in body[1]


def test_a_call_on_a_closed_loop_stops_the_pass_and_schedules_nothing() -> None:
    """TD-3116: the loop closed before the call began, so nothing is scheduled (no coroutine left unawaited)."""
    agent = _Agent()
    loop = asyncio.new_event_loop()
    loop.close()
    call = agent._stage_call(loop)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(HomeStopping, match="the home is stopping: host was not asked"):
            call("host")
        gc.collect()
    assert agent.dispatched == []


def running_loop() -> tuple[asyncio.AbstractEventLoop, threading.Thread]:
    """A loop running in a thread of its own, as the home's is beside a pass's."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    while not loop.is_running():
        time.sleep(0.01)
    return loop, thread


def once_asked(agent: _Agent, loop: asyncio.AbstractEventLoop, then: Callable[[], Any]) -> None:
    """The agent's dispatch never answers, and `then` runs on the loop once a call is in flight there: from the call
    itself and never on a timer, which a slow machine can let fire before the call is made (TD-3320)."""

    async def slow(req: dict[str, Any]) -> dict[str, Any]:
        loop.call_soon(then)
        await asyncio.sleep(30)
        return {"id": req["id"], "result": None}

    agent._dispatch_inner = slow  # type: ignore[method-assign]


def test_a_call_on_a_loop_stopped_but_not_closed_is_never_scheduled() -> None:
    """TD-3320: a stopped loop still takes a callback, so only the test before the scheduling keeps the call off it."""
    agent = _Agent()
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(asyncio.sleep(0))  # it ran, and has stopped
        with pytest.raises(HomeStopping, match="the home is stopping: host was not asked"):
            agent._stage_call(loop)("host")
        assert asyncio.all_tasks(loop) == set()
        loop.run_until_complete(asyncio.sleep(0))  # a call left scheduled would be dispatched here
        assert agent.dispatched == []
    finally:
        loop.close()


def test_a_loop_that_closes_as_a_call_is_scheduled_stops_the_pass_and_closes_the_call() -> None:
    """TD-3320: the loop runs when the call tests it and is closed before the call is scheduled; the pass stops, and
    the coroutine that was never scheduled is closed, not left unawaited."""
    agent = _Agent()
    loop, thread = running_loop()
    made: list[Any] = []
    answer = agent._dispatch_inner

    def closes(req: dict[str, Any]) -> Any:  # called after the running test, before `run_coroutine_threadsafe`
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
        loop.close()
        made.append(answer(req))
        return made[0]

    agent._dispatch_inner = closes  # type: ignore[method-assign]
    with pytest.raises(HomeStopping, match="the home is stopping: host was not asked"):
        agent._stage_call(loop)("host")
    assert [inspect.getcoroutinestate(c) for c in made] == [inspect.CORO_CLOSED]
    assert agent.dispatched == []


def test_a_pass_the_home_stopped_settles_no_held_room(monkeypatch: pytest.MonkeyPatch, body: list) -> None:
    """TD-3320: nothing of a stopped pass is taken, so a ref held for room stays held, where the same team's returned
    pass, its team handed over stopped, settles it."""

    def waiting() -> _Agent:
        agent = _Agent()
        agent.host_store = SimpleNamespace(save=lambda _rec: None)  # type: ignore[attr-defined]
        held = [{"ref": "team:build-r", "scope": "team:build-r", "room": {"host": "here", "why": "memory"}}]
        agent._host_rec["room_waits"] = roomwait.merge(None, "r", held, (), (), None, datetime.now(UTC))
        return agent

    returned = waiting()
    run_pass(returned)
    assert "room_waits" not in returned._host_rec

    def stopped(**_kw: Any) -> None:
        raise HomeStopping("the home is stopping: host was not asked")

    monkeypatch.setattr(agent_stage, "home_call", lambda _name: SimpleNamespace(call=stopped, Kept=object))
    agent = waiting()
    run_pass(agent)
    assert list(agent._host_rec["room_waits"]["here"]["repos"]["r"]["refs"]) == ["team:build-r"]
    assert agent.notes == []


def test_a_loop_that_stops_while_a_call_waits_stops_the_pass() -> None:
    """TD-3116: the home stops under a call in flight; the call says so as a stop, not as an unanswered call."""
    agent = _Agent()
    loop, thread = running_loop()
    once_asked(agent, loop, loop.stop)
    call = agent._stage_call(loop)
    try:
        with pytest.raises(HomeStopping, match="the home stopped while create was asked"):
            call("create")
    finally:
        thread.join(5)
        for task in asyncio.all_tasks(loop):
            task.cancel()
        loop.run_until_complete(asyncio.sleep(0))
        loop.close()


def test_a_repos_thread_that_the_home_stopped_says_so_once_and_hands_back_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def stopped(**_kw: Any) -> None:
        raise HomeStopping("the home is stopping: host was not asked")

    caplog.set_level("DEBUG")
    assert agent_stage._stage_thread(SimpleNamespace(call=stopped), "/c/r", {}) is agent_stage.STOPPED
    assert [(x.levelname, x.getMessage(), x.exc_info) for x in caplog.records] == [
        ("INFO", "the stage pass of /c/r stopped: the home is stopping: host was not asked", None)
    ]


def test_a_call_the_loops_shutdown_cancels_stops_the_pass() -> None:
    """TD-3116: the shutdown cancels the loop's tasks while it still runs; the call in flight says so as a stop."""
    agent = _Agent()
    loop, thread = running_loop()

    def cancel_all() -> None:
        for task in asyncio.all_tasks(loop):
            task.cancel()

    once_asked(agent, loop, cancel_all)
    try:
        with pytest.raises(HomeStopping, match="the home stopped while create was asked"):
            agent._stage_call(loop)("create")
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
        loop.close()


@pytest.mark.parametrize("unread", [None, RuntimeError("boom")], ids=["gave none", "raised"])
def test_the_pass_keeps_what_has_begun_and_marks_every_checkout_of_the_repo_again(unread: Exception | None) -> None:
    """§4.4 *Work already begun is counted apart* (TD-3530): `_stage_repo` keeps the pass's `taken` by the repo's name
    and marks its checkouts again; a pass that read none, or raised, keeps the last answer and marks them again all the
    same, since a claim is read from the home's own records."""
    agent = _Agent()
    agent._repos = {"/c/r": {}, "/n/r": {}, "/c/s": {}}
    mark = {"TD-7": {"by": "stage", "why": "at Build, merging"}}

    def answering(got: Any) -> Any:
        def call(**_kw: Any) -> Any:
            if isinstance(got, Exception):
                raise got
            return got

        return SimpleNamespace(call=call)

    async def go() -> None:
        await agent._stage_repo(answering(SimpleNamespace(taken=mark)), "/c/r", {})
        assert agent._taken == {"r": mark} and sorted(agent.retaken) == ["/c/r", "/n/r"]
        agent.retaken.clear()
        await agent._stage_repo(answering(unread), "/c/r", {})
        assert agent._taken == {"r": mark} and sorted(agent.retaken) == ["/c/r", "/n/r"]
        await agent._stage_repo(answering(SimpleNamespace(taken={})), "/c/r", {})
        assert agent._taken == {"r": {}}

    asyncio.run(go())


def test_the_stage_pass_drops_the_marks_of_a_repo_no_switched_team_names(body: list[dict[str, Any]]) -> None:
    """TD-3530: a pass over the switched teams drops an unnamed repo's kept answer and marks its reading again."""
    agent = _Agent()
    agent._taken = {"gone": {"TD-1": {}}, "s": {"TD-2": {}}}
    marked = {"ledger": {"entries": [{"id": "TD-1", "taken": {"by": "claim"}}]}}
    agent._repos["/c/gone"] = marked
    run_pass(agent)
    assert "gone" not in agent._taken and agent._taken["s"] == {"TD-2": {}}
    assert "/c/gone" in agent.retaken
