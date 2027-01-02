"""TD-4314, design §4.4 *What a build costs*, *The pass runs in a process of its own*: the Queue is derived by a
reader outside the home's loop. The child (`queuereader.ProcessReader`) gives what `queue.reading` gives; it is sent
only what moved; one pass at a time; a failure ends it and the last reading stands."""

from __future__ import annotations

import asyncio
import copy
import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import pytest
from conftest import park_ticks
from test_handed_cover import _handed, _seat
from test_queue import NOW, _entry, _rec, _repo, archives
from test_queue_disk_wait import HOST, OPEN

from sessionorc import agent_steps as steps
from sessionorc import build, entryid, hosts, ledger, ledgerreader, queue, queuereader, stall
from sessionorc.agent_tick import TickMixin
from sessionorc.client import LocalClient
from sessionorc.models import MailEntry


def _two_repos(tmp_path) -> dict[str, dict[str, Any]]:
    """Two repos, `sl` with an id prefix of its own."""
    a, ra = _repo(
        tmp_path,
        "r",
        [
            _entry(1, "a design", Priority="High", Kind="design-first", Blocked_by="decision (paul)"),
            _entry(2, "its build", Priority="High", Blocked_by="TD-001"),
            _entry(3, "alone", Priority="Low"),
        ],
        [_entry(9, "closed", Priority="Low", Resolved="2026-10-15 — done (PR #4).")],
    )
    b, rb = _repo(tmp_path, "sl", ["## SL-004: the other\n\n**Priority:** High\n\n", "## SL-005: second\n\n"])
    rb["ledger"]["prefixes"] = ["TD", "SL"]
    return {a: ra, b: rb}


def _job(records: list[Any], **kw: Any) -> dict[str, Any]:
    return {
        "records": records,
        "now": NOW,
        "doing": {},
        "questions": [],
        "handed": [],
        "host": HOST,
        "disk_full": {},
        **kw,
    }


def _plain(repos, archived, job) -> dict[str, Any]:
    return queue.reading(
        repos, job["records"], job["now"], doing=job["doing"], questions=job["questions"], archived=archived,
        host=job["host"], handed=job["handed"], disk_full=job["disk_full"],
    )  # fmt: skip


def _without_at(got: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in got.items() if k != "at"}


@pytest.fixture
async def child():
    reader = queuereader.ProcessReader(build.info())
    yield reader
    await reader.close()


async def test_the_child_gives_what_queue_reading_gives_in_process(tmp_path, child, monkeypatch):
    monkeypatch.setattr(entryid, "_REPO_PREFIXES", {})
    monkeypatch.setattr(entryid, "_REPO_IDS", {})
    repos = _two_repos(tmp_path)
    archived = archives(repos)
    root = next(iter(repos))
    marks = {"ledger:r#TD-003": {"t": {"act": "Go", "answer": "", "at": NOW.isoformat()}}}
    applied = {**repos, root: queue.lay_applying(repos[root], marks, "r")}
    handed = [_handed("r#TD-001")]
    note = MailEntry(id="m-1", from_="w", to=["person"], at=NOW.isoformat(), kind="ask", text="what of SL-005?")
    stuck = _rec("w", root, "TD-003", state="idle")
    stuck.host, stuck.since = HOST, (NOW - timedelta(minutes=20)).isoformat()
    job = _job([stuck, _seat()], handed=handed, questions=[note], disk_full=OPEN)
    got, moved, took = await child.read(applied, archived, job)
    entryid.learn(applied)
    want = _plain(applied, archived, job)
    assert moved and took > 0
    assert _without_at(got) == _without_at(want)
    assert got["cards"] and got["completed"], "the fixture draws something to compare"


async def test_a_record_and_an_inbox_entry_changed_after_the_send_do_not_change_that_pass(tmp_path, child):
    repos = _two_repos(tmp_path)
    root = next(iter(repos))
    rec = _rec("w", root, "TD-003")
    note = MailEntry(id="m-1", from_="w", to=["person"], at=NOW.isoformat(), kind="ask", text="about TD-003?")
    job = _job([rec], questions=[note])
    want = _plain(repos, archives(repos), copy.deepcopy(job))
    task = asyncio.create_task(child.read(repos, archives(repos), job))
    await asyncio.sleep(0)  # the pass's first step: taken, and now waiting on the child
    rec.progress.clear()
    rec.name = "renamed"
    note.text = "about TD-002?"
    got, _moved, _took = await task
    assert _without_at(got) == _without_at(want)


class Spy(queuereader.LocalReader):
    """The test's reader, keeping what was sent and the jobs; `gate` holds a pass before it derives."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[tuple[str, str]] = []
        self.jobs: list[dict[str, Any]] = []
        self.gate: asyncio.Event | None = None
        self.entered = asyncio.Event()

    async def _exchange(self, repos, archived, job):
        self.jobs.append(job)
        self.entered.set()
        if self.gate is not None:
            await self.gate.wait()
        return await super()._exchange(repos, archived, job)

    def moved(self, repos, archived):
        out = super().moved(repos, archived)
        self.sent = [(kind, root) for kind, root, _ in out]
        return out


@pytest.fixture
async def home(agent, tmp_path, monkeypatch):
    """The fixture's agent with its ticks parked, two repos read, a `Spy` for a reader and its events kept."""
    await park_ticks(agent)
    agent._repos = _two_repos(tmp_path)
    agent._archived = archives(agent._repos)
    agent._queue = agent._queue_read = agent._queue_ok = None
    agent._queue_reader = Spy()
    agent.roots = list(agent._repos)
    agent.told = []

    async def push(ev: dict[str, Any]) -> None:
        agent.told.append(ev)

    monkeypatch.setattr(agent, "_broadcast", push)
    return agent


def _moved_repo(home, root: str, title: str) -> None:
    """`root`'s reading replaced by one whose first entry has another title."""
    led = copy.deepcopy(home._repos[root]["ledger"])
    led["entries"][0]["title"] = title
    home._repos[root] = {**home._repos[root], "ledger": led}


async def test_only_what_moved_is_sent(home):
    a, b = home.roots
    spy = home._queue_reader
    await home._queue_pass(NOW)
    assert sorted(spy.sent) == sorted([("repo", a), ("archived", a), ("repo", b), ("archived", b)])
    await home._queue_pass(NOW)
    assert spy.sent == []
    _moved_repo(home, b, "renamed")
    await home._queue_pass(NOW)
    assert spy.sent == [("repo", b)]
    home._applying = {a: {"ledger:r#TD-003": {"t": {"act": "Go", "answer": "", "at": NOW.isoformat()}}}}
    for _ in range(2):  # set, then standing: a copy each time
        await home._queue_pass(NOW)
        assert spy.sent == [("repo", a)]
    home._applying = {}
    await home._queue_pass(NOW)
    assert spy.sent == [("repo", a)]  # cleared: the reading itself once more
    await home._queue_pass(NOW)
    assert spy.sent == []
    home._repos.pop(b)
    await home._queue_pass(NOW)
    assert spy.sent == [("drop", b)]
    assert not any(c["id"].startswith("sl#") for c in home._queue["cards"])


async def test_of_the_doing_log_only_the_lines_of_records_with_a_live_claim_are_sent(home):
    a = home.roots[0]
    home.sessions["w"] = _rec("w", a, "TD-003")
    home.sessions["idle"] = _rec("idle", a)
    home.sessions["gone"] = _rec("gone", a, "TD-002", state="closed")
    home.doing_log.rings = {"t": [{"id": i, "text": i, "at": NOW.isoformat()} for i in ("w", "idle", "gone")]}
    await home._queue_pass(NOW)
    assert [e["id"] for e in home._queue_reader.jobs[-1]["doing"]["t"]] == ["w"]


async def test_a_pass_with_no_part_moved_moves_no_q_and_sends_no_event(home):
    await home._queue_pass(NOW)
    q, told, kept = home._queue_q, len(home.told), home._queue
    await home._queue_pass(NOW + timedelta(seconds=10))
    assert home._queue_q == q and len(home.told) == told
    assert home._queue["at"] != kept["at"] and home._queue["cards"] is kept["cards"]


async def test_one_part_moved_replaces_that_part_alone(home):
    await home._queue_pass(NOW)
    before = home._queue
    rec = _rec("w", home.roots[0], "board:x1")  # a live claim on no open entry: `other_work` alone
    home.sessions["w"] = rec
    await home._queue_pass(NOW)
    after = home._queue
    assert after["other_work"] != before["other_work"]
    for part in ("completed", "origins", "pr_refs", "design_prs"):
        assert after[part] is before[part], part


async def test_no_caller_writes_into_a_kept_part(home):
    await home._queue_pass(NOW)
    was = copy.deepcopy(home._queue)
    ups = [c["id"] for c in home._queue["cards"] if c["group"] == "up_next" and c["id"].startswith("sl#")]
    assert len(ups) > 1
    moved = await home.rpc_rank_move(ids=[ups[-1]], next=ups[0], scope="sl", caller=None)
    assert moved["moved"]
    home._applying = {home.roots[0]: {"ledger:r#TD-003": {"t": {"act": "Go", "answer": "", "at": NOW.isoformat()}}}}
    served = await home.rpc_queue()
    assert served["cards"] != home._queue["cards"]
    assert home._queue == was


async def test_the_first_reading_after_a_held_one_counts_as_moved(home):
    await home._queue_pass(NOW)
    archived = home._archived
    home._archived = {}
    await home._queue_pass(NOW)  # held back: the reader is not asked
    q = home._queue_q
    home._archived = archived
    await home._queue_pass(NOW)
    assert home._queue_q == q + 1


async def test_a_mark_laid_over_a_held_reading_is_in_no_part_read_after(home):
    a = home.roots[0]
    await home._queue_pass(NOW)
    archived, home._archived = home._archived, {}
    home._applying = {a: {"ledger:r#TD-003": {"t": {"act": "Go", "answer": "mark-word", "at": NOW.isoformat()}}}}
    await home._queue_pass(NOW)
    assert "'applying': {" in str(home._queue) and "'applying': {" not in str(home._queue_read)
    home._applying, home._archived = {}, archived
    home.sessions["w"] = _rec("w", a, "board:x1")  # only `other_work` comes back
    await home._queue_pass(NOW)
    assert _without_at(home._queue) == _without_at(home._queue_read)
    assert "applying': {" not in str(home._queue)


async def test_the_loop_answers_while_a_pass_runs_and_later_callers_share_one_begun_after(home):
    spy = home._queue_reader
    await home._queue_pass(NOW)
    spy.gate, spy.entered = asyncio.Event(), asyncio.Event()
    first = asyncio.create_task(home._queue_pass(NOW))
    await spy.entered.wait()
    async with LocalClient() as me:
        assert await asyncio.wait_for(me.call("queue"), 5)
    _moved_repo(home, home.roots[1], "renamed")  # lands meanwhile
    second = asyncio.create_task(home._queue_pass(NOW))
    third = asyncio.create_task(home._queue_pass(NOW))
    await asyncio.sleep(0.05)
    assert not first.done() and not second.done() and len(spy.jobs) == 2
    spy.gate.set()
    await asyncio.wait_for(asyncio.gather(first, second, third), 5)
    assert len(spy.jobs) == 3, "one pass for the two who came meanwhile"
    assert "renamed" in str(home._queue)


async def test_the_tick_asks_no_second_pass_for_what_the_one_under_way_was_sent(home):
    spy = home._queue_reader
    await home._queue_pass(NOW)
    soon = NOW + timedelta(seconds=30)  # past the ten seconds: due, but for the pass under way
    _moved_repo(home, home.roots[0], "one")
    spy.gate, spy.entered = asyncio.Event(), asyncio.Event()
    task = asyncio.create_task(home._queue_pass(soon))
    await spy.entered.wait()
    assert not home._queue_due(soon)
    _moved_repo(home, home.roots[0], "two")  # a change landing meanwhile
    assert home._queue_due(soon)
    spy.gate.set()
    await task
    assert home._queue_due(soon), "still a change at the next tick"


async def _held(home):
    spy = home._queue_reader
    await home._queue_pass(NOW)
    spy.gate, spy.entered = asyncio.Event(), asyncio.Event()
    _moved_repo(home, home.roots[1], "renamed")
    task = asyncio.create_task(home._queue_pass(NOW))
    await spy.entered.wait()
    return spy, task


def _mark(home, root: str) -> None:
    home._applying = {root: {"ledger:r#TD-003": {"t": {"act": "Go", "answer": "", "at": NOW.isoformat()}}}}


async def test_a_mark_set_during_a_pass_moves_the_counts_of_the_reading_that_lands(home):
    a = home.roots[0]
    spy, task = await _held(home)
    before = home._queue_counts["n"][a]
    _mark(home, a)
    await home._applying_start(a)
    at_press = home._repos.n[a]
    assert home._queue_counts["n"][a] == at_press > before
    spy.gate.set()
    await task
    assert home._queue_counts["n"][a] == at_press, "never back"
    served = await home.rpc_queue()
    assert served["counts"]["n"][a] == at_press and "'applying': {" in str(served)
    jobs = len(spy.jobs)
    assert not home._queue_due(NOW) and len(spy.jobs) == jobs, "a re-read on the press's count needs no further pass"


async def test_a_repo_changed_during_a_pass_and_then_marked_keeps_the_count_the_pass_was_sent_from(home):
    a = home.roots[0]
    spy, task = await _held(home)
    sent = home._repos.n[a]
    _moved_repo(home, a, "changed")
    _mark(home, a)
    await home._applying_start(a)
    spy.gate.set()
    await task
    assert home._queue_counts["n"][a] == sent < home._repos.n[a]


# -- failures -----------------------------------------------------------------------------------------------------


async def test_a_derivation_that_raises_leaves_the_reader_running(tmp_path, child):
    repos = _two_repos(tmp_path)
    good = _job([])
    await child.read(repos, archives(repos), good)
    proc = child.proc
    with pytest.raises(queuereader.DerivationFailed, match="Traceback"):
        await child.read(repos, archives(repos), _job([None]))  # no record: the derivation raises on it
    assert child.proc is proc and proc.returncode is None
    got, _moved, _took = await child.read(repos, archives(repos), good)
    assert got["cards"]


async def _sent_everything_after(child, repos) -> None:
    """The next pass begins a reader, sends it everything and gives `queue.reading`'s reading."""
    archived, job = archives(repos), _job([])
    sent: list[str] = []
    real = child.moved

    def spy(*a):
        out = real(*a)
        sent[:] = [kind for kind, _, _ in out]
        return out

    child.moved = spy
    got, moved, _took = await child.read(repos, archived, job)
    assert moved and sorted(sent) == ["archived", "archived", "repo", "repo"]
    assert _without_at(got) == _without_at(_plain(repos, archived, job))


async def test_a_reader_silent_past_its_bound_is_killed(tmp_path, child):
    repos = _two_repos(tmp_path)
    argv, child.argv = child.argv, [sys.executable, "-c", "import time; time.sleep(60)"]
    child.within = 0.5
    proc: list[Any] = []
    real = child._begin

    async def begin():
        try:
            await real()
        finally:
            proc.append(child.proc)

    child._begin = begin
    with pytest.raises(TimeoutError):
        await child.read(repos, archives(repos), _job([]))
    assert child.proc is None
    assert await asyncio.wait_for(proc[0].wait(), 5) == -9
    child.argv, child.within, child._begin = argv, 20.0, real
    await _sent_everything_after(child, repos)


async def test_a_stall_of_the_homes_own_loop_is_not_the_readers_silence(tmp_path, child):
    # design §4.4 *The home's own stall is never the reader's silence* (TD-4970)
    repos = _two_repos(tmp_path)
    await child.read(repos, archives(repos), _job([]))
    child.within = 2.0
    real, held = child._receive, []

    async def receive():
        if not held:  # the loop is held past the limit once the pass waits, and the reader answers meanwhile
            held.append(True)
            asyncio.get_running_loop().call_soon(time.sleep, 3.0)
        return await real()

    child._receive = receive
    got, _moved, _took = await child.read(repos, archives(repos), _job([]))
    assert held and got["cards"] and child.proc is not None


async def test_a_silent_reader_is_given_twenty_waits_of_a_second(monkeypatch):
    loop = asyncio.get_running_loop()
    real, waits = loop.call_later, []

    def at_once(delay, callback, *args):
        waits.append(delay)
        return real(0, callback, *args)

    monkeypatch.setattr(loop, "call_later", at_once)
    with pytest.raises(TimeoutError):
        async with queuereader.answer_limit(queuereader.ANSWER_WITHIN):
            await loop.create_future()
    assert waits == [1.0] * 20


async def test_an_ended_reader_is_begun_again_and_sent_everything(tmp_path, child):
    repos = _two_repos(tmp_path)
    await child.read(repos, archives(repos), _job([]))
    child.proc.kill()
    await child.proc.wait()
    await _sent_everything_after(child, repos)


async def test_a_reader_of_another_build_is_ended(tmp_path, child):
    repos = _two_repos(tmp_path)
    mine, child.build = child.build, {"commit": "another"}
    with pytest.raises(queuereader.ReaderFailed, match="another build"):
        await child.read(repos, archives(repos), _job([]))
    assert child.proc is None
    child.build = mine
    await _sent_everything_after(child, repos)


@pytest.mark.parametrize("where", ["taking in what it is sent", "the home takes in", "cancelled"])
async def test_a_failure_on_either_side_ends_the_reader(tmp_path, child, monkeypatch, where):
    repos = _two_repos(tmp_path)
    await child.read(repos, archives(repos), _job([]))
    proc = child.proc
    repos = {k: dict(v) for k, v in repos.items()}  # moved, so something is sent
    real_moved, real_receive = child.moved, child._receive

    if where == "taking in what it is sent":
        monkeypatch.setattr(child, "moved", lambda *a: [*real_moved(*a), ("bogus", "x", None)])
    elif where == "the home takes in":

        async def receive():
            raise ValueError("no such pickle")

        monkeypatch.setattr(child, "_receive", receive)
    else:

        async def receive():
            await asyncio.sleep(60)

        monkeypatch.setattr(child, "_receive", receive)

    task = asyncio.create_task(child.read(repos, archives(repos), _job([])))
    if where == "cancelled":
        await asyncio.sleep(0.2)
        task.cancel()
    with pytest.raises(BaseException):  # noqa: B017, PT011 — a cancel among them
        await task
    assert child.proc is None
    assert await asyncio.wait_for(proc.wait(), 5) is not None
    child.moved, child._receive = real_moved, real_receive
    await _sent_everything_after(child, repos)


FAILURES = ("raises", "silent", "ended", "another build", "taking in what it is sent", "the home takes in")


@pytest.mark.parametrize("how", FAILURES)
async def test_a_failed_pass_leaves_the_last_reading_and_counts_a_failed_step(home, monkeypatch, how):
    """Each of the reader's failures, through the home's own pass; a cancel, the agent's stop, is below."""
    reader = home._queue_reader = queuereader.ProcessReader(build.info())
    caught: list[BaseException] = []
    try:
        await home._queue_pass(NOW)
        kept = home._queue
        _moved_repo(home, home.roots[0], "renamed")  # something is sent
        with monkeypatch.context() as broken:
            broken.setattr(steps, "step_caught", caught.append)
            _break(reader, broken, how)
            await home._queue_pass(NOW)
        assert home._queue is kept and len(caught) == 1
        assert home._queue_due(NOW)
        await home._queue_pass(NOW)  # tried again, and it lands
        assert "renamed" in str(home._queue)
    finally:
        await reader.close()


def _break(reader: queuereader.ProcessReader, broken: pytest.MonkeyPatch, how: str) -> None:
    """The next pass of `reader` fails as `how` says."""
    exchange, moved, send = reader._exchange, reader.moved, reader._send
    if how == "raises":

        async def raising(repos, archived, job):
            return await exchange(repos, archived, {**job, "records": [None]})

        broken.setattr(reader, "_exchange", raising)
    elif how == "another build":
        reader.end()  # the next is begun, and says another build than the home's
        broken.setattr(reader, "build", {"commit": "another"})
    elif how == "taking in what it is sent":
        broken.setattr(reader, "moved", lambda *a: [*moved(*a), ("bogus", "x", None)])
    elif how == "the home takes in":

        async def receive():
            raise ValueError("no such pickle")

        broken.setattr(reader, "_receive", receive)
    else:  # silent past its bound, or ended with the pass under way
        os.kill(reader.proc.pid, signal.SIGSTOP)  # the child held: it answers nothing
        if how == "silent":
            broken.setattr(reader, "within", 0.5)
        else:

            async def killed_then_sent(data):
                reader.proc.kill()
                await send(data)

            broken.setattr(reader, "_send", killed_then_sent)


async def test_a_stop_cancels_the_pass_under_way_and_the_one_waiting_on_it(home, caplog):
    spy = home._queue_reader
    await home._queue_pass(NOW)
    spy.gate, spy.entered = asyncio.Event(), asyncio.Event()
    first = asyncio.create_task(home._queue_pass(NOW))
    await spy.entered.wait()
    second = asyncio.create_task(home._queue_pass(NOW))
    await asyncio.sleep(0)
    passes, kept = list(home._queue_tasks), home._queue
    assert len(passes) == 2
    await asyncio.wait_for(home._queue_stop(), 5)
    assert all(t.cancelled() for t in passes) and len(spy.jobs) == 2
    assert home._queue is kept and "reading the queue failed" not in caplog.text
    await asyncio.gather(first, second, return_exceptions=True)


async def test_a_window_ended_on_a_board_pass_reaches_the_reader(home, monkeypatch):
    """A board-only pass marks its carried entries again: copies, so the compare sees the mark move and the reader is
    sent the reading (the review of #7156)."""
    a = home.roots[0]
    reader = home._queue_reader = queuereader.ProcessReader(build.info())
    monkeypatch.setattr(type(hosts.local_host()), "repos", lambda _: list(home.roots))
    mtimes = lambda roots, _: ({r: home._ledger_mtime.get(r) for r in roots}, {})  # noqa: E731
    monkeypatch.setattr(home, "_ledger_mtimes", mtimes)

    async def board_pass() -> None:
        home._repos_read_at, home._boards_read_at, home._repos_fresh = time.monotonic(), 0.0, False
        await home._refresh_repos()

    def row() -> str:
        rows = [x for c in home._queue["cards"] for x in [c["top"], *c["rows"]]]
        return next(x["state"] for x in rows if x["id"] == "TD-002")

    try:
        home._repos[a] = {**home._repos[a], "seams": {"serve": {"ok": True}}}
        await board_pass()  # the boards are read once, so the next board pass has nothing but the mark to move
        led = copy.deepcopy(home._repos[a]["ledger"])
        past = (NOW - timedelta(minutes=1)).isoformat()
        next(e for e in led["entries"] if e["id"] == "TD-002")["settling"] = {"until": past}
        stored = home._repos[a] = {**home._repos[a], "ledger": led}
        was = copy.deepcopy(stored)
        await home._queue_pass(NOW)
        assert row() == "settling"
        await board_pass()
        await home._queue_pass(NOW)
        assert row() == "waiting"
        assert stored == was, "a stored reading is never changed"
    finally:
        await reader.close()


def test_a_failed_ledger_read_marks_copies_of_the_stored_entries(tmp_path, monkeypatch):
    repos = _two_repos(tmp_path)
    root, old = next(iter(repos.items()))
    old["ledger"]["entries"][0]["settling"] = {"until": NOW.isoformat()}
    old["seams"] = {"serve": {"ok": True}}
    was = copy.deepcopy(old)
    monkeypatch.setattr(ledger, "read", lambda *a, **kw: ({"error": "no"}, None))
    got, _arch, _fetched = TickMixin._read_repo(root, old, False, NOW, {}, ledgerreader.LocalReader({}, [root]))
    assert old == was
    assert "settling" not in got["ledger"]["entries"][0] and got["ledger"]["error"] == "no"


def test_the_child_ends_when_its_stdin_closes():
    proc = subprocess.Popen(
        [sys.executable, "-P", "-m", "sessionorc.queuereader"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None
        assert proc.stdout.read(8)  # its hello has begun
        proc.stdin.close()
        assert proc.wait(timeout=20) == 0
    finally:
        proc.kill()
        proc.wait()


# -- the account --------------------------------------------------------------------------------------------------


async def test_each_pass_is_counted_as_queue_and_not_in_the_ticks_section(home, monkeypatch):
    spent = stall.Spent()
    monkeypatch.setattr(stall, "spent", spent)
    await stall.timed("tick", home._queue_pass(NOW))
    await home._queue_pass(NOW)
    view = spent.view()
    assert view["sections"]["queue"]["n"] == 2 and view["reader"]["n"] == 2
    assert view["sections"]["tick"]["busy"] < view["sections"]["queue"]["busy"]


def test_the_hourly_line_gives_the_readers_passes():
    spent = stall.Spent()
    for took in (0.5, 1.0, 3.0):
        spent.passed(took)
    view = spent.view()
    assert view["reader"] == {"n": 3, "median": 1.0, "longest": 3.0}
    assert "queue reader ×3, median 1.00 s, longest 3.00 s" in stall.words(view)
    assert "queue reader" not in stall.words(stall.Spent().view())


async def test_a_node_runs_no_reader(home):
    home.mode = "node"
    try:
        await home._queue_pass(NOW)
    finally:
        home.mode = "home"
    assert home._queue_reader.jobs == []
