"""TD-4489, design §4.4 *Which of the other threads' jobs computed it is told too*: `threaded` adds a job's own
processor time under its name from any thread, over the last hour; the view tells the five names and `the rest`; and
each name's real call site is wrapped, `keptwork.save`'s pool among them."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import park_ticks
from test_kept_work import commit, made, repo
from test_stage_pass_agent import _Agent, body, run_pass  # noqa: F401 — `body` is a fixture

from sessionorc import adapters, hosts, keptwork, scratch, stall

BURN = 0.05


def busy(seconds: float = BURN) -> None:
    """Hold the thread, computing."""
    end = time.thread_time() + seconds
    while time.thread_time() < end:
        pass


class Told(stall.Spent):
    """A `Spent` that keeps each job as it was counted."""

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.counted: list[tuple[str, float]] = []

    def job(self, name: str, busy: float) -> None:
        self.counted.append((name, busy))
        super().job(name, busy)

    def names(self) -> list[str]:
        assert all(took >= BURN for _name, took in self.counted), self.counted
        return [name for name, _took in self.counted]


@pytest.fixture
def spent(monkeypatch):
    s = Told()
    monkeypatch.setattr(stall, "spent", s)
    return s


def threads(spent: stall.Spent) -> dict[str, dict[str, float]]:
    spent.computed(0.0, 0.0)  # the figure the jobs are told beside
    return spent.view()["threads"]


def in_a_thread(fn, *args):
    got: list = []
    t = threading.Thread(target=lambda: got.append(fn(*args)))
    t.start()
    t.join()
    return got[0]


# -- the wrapper and the account --------------------------------------------------------------------------------------


@pytest.mark.unit
def test_a_job_that_computes_adds_its_processor_time_and_its_result_comes_back(spent):
    result = object()

    def job(a, *, b):
        busy(0.2)
        return result, a, b

    assert in_a_thread(lambda: stall.threaded("stage", job)(1, b=2)) == (result, 1, 2)
    assert 0.2 <= threads(spent)["stage"]["busy"] < 0.3


@pytest.mark.unit
def test_a_job_that_sleeps_adds_next_to_nothing(spent):
    in_a_thread(stall.threaded("repos", time.sleep), 0.3)
    assert threads(spent)["repos"]["busy"] < 0.05


@pytest.mark.unit
def test_a_job_that_raises_is_counted_and_raises(spent):
    def job():
        busy()
        raise KeyError("as it was")

    with pytest.raises(KeyError, match="as it was"):
        stall.threaded("sweep", job)()
    assert spent.names() == ["sweep"]


@pytest.mark.unit
def test_jobs_of_one_name_ending_at_once_are_all_counted_and_leave_after_the_hour():
    now = [0.0]
    spent = stall.Spent(clock=lambda: now[0])
    now[0] = 100.0
    together = threading.Barrier(8)

    def job():
        together.wait()
        for _ in range(500):
            spent.job("transcripts", 0.001)

    jobs = [threading.Thread(target=job) for _ in range(8)]
    for t in jobs:
        t.start()
    for t in jobs:
        t.join()
    spent.computed(0.0, 10.0)
    assert spent.view()["threads"]["transcripts"] == pytest.approx({"busy": 4.0, "share": 0.04})
    now[0] = 100.0 + stall.WINDOW + stall.BUCKET
    spent.computed(0.0, 10.0)
    assert spent.view()["threads"]["transcripts"]["busy"] == 0.0


@pytest.mark.unit
def test_the_rest_is_the_other_threads_figure_less_the_five_and_never_under_zero():
    now = [0.0]
    spent = stall.Spent(clock=lambda: now[0])
    now[0] = 100.0
    for i, name in enumerate(stall.JOBS, start=1):
        spent.job(name, float(i))
    spent.computed(5.0, 40.0)
    told = spent.view()["threads"]
    assert list(told) == ["stage", "repos", "transcripts", "seat file", "sweep", "the rest"]
    assert told["the rest"] == {"busy": 25.0, "share": 0.25}
    spent.job("sweep", 100.0)
    assert spent.view()["threads"]["the rest"] == {"busy": 0.0, "share": 0.0}


@pytest.mark.unit
def test_the_words_print_the_six_after_computed_and_read_a_view_without_them():
    now = [0.0]
    spent = stall.Spent(clock=lambda: now[0])
    now[0] = 100.0
    for name, took in zip(stall.JOBS, (21.0, 12.0, 3.0, 2.0, 1.0), strict=True):
        spent.job(name, took)
    spent.computed(30.0, 57.0)
    view = spent.view()
    computed = "last 2 min: 0 late beats · computed: loop 30.0%, other threads 57.0%"
    assert stall.words(view) == (
        f"{computed} · threads: stage 21.0%, repos 12.0%, transcripts 3.0%, seat file 2.0%, sweep 1.0%, the rest 18.0%"
    )
    assert stall.words(stall.pick(view)) == stall.words(view)
    older = {k: v for k, v in view.items() if k != "threads"}
    assert stall.words(older) == computed


# -- each name's real call site ---------------------------------------------------------------------------------------


@pytest.mark.unit
def test_a_repos_stage_pass_is_counted_as_stage(spent, body, monkeypatch):  # noqa: F811
    from sessionorc import agent_stage

    real = agent_stage._stage_thread
    monkeypatch.setattr(agent_stage, "_stage_thread", lambda *a: (busy(), real(*a))[1])
    run_pass(_Agent())
    assert spent.names() == ["stage"]


@pytest.mark.integration
async def test_the_repos_reading_and_its_look_at_the_stamps_are_counted_as_repos(agent, spent, monkeypatch, tmp_path):
    await park_ticks(agent)
    monkeypatch.setattr(hosts, "local_host", lambda: SimpleNamespace(repos=lambda: [str(tmp_path)]))
    monkeypatch.setattr(agent, "_ledger_mtimes", lambda *a: (busy(), ({}, {}))[1])
    monkeypatch.setattr(agent, "_read_repos", lambda *a: (busy(), {})[1])
    spent.counted.clear()
    await agent._refresh_repos()
    assert spent.names() == ["repos", "repos"]


@pytest.mark.integration
async def test_a_presss_re_read_is_counted_as_repos(agent, spent, monkeypatch, tmp_path):
    await park_ticks(agent)
    agent._repos[str(tmp_path)] = {"remote": ""}

    def reread(*args):
        busy()
        raise OSError("not read")

    monkeypatch.setattr(agent, "_reread_repo", reread)
    spent.counted.clear()
    assert await agent._reread_board(tmp_path) is False
    assert spent.names() == ["repos"]


@pytest.mark.integration
async def test_an_adapters_spend_is_counted_as_transcripts_in_both_passes(agent, spent, monkeypatch):
    await park_ticks(agent)
    ad = SimpleNamespace(spend=lambda prof, cursors: (busy(), {"reason": "ok"})[1])
    monkeypatch.setattr(adapters, "find", lambda name: ad)
    spent.counted.clear()
    assert await agent._read_spend(ad, "p", {}) == {"reason": "ok"}
    assert await agent._read_seats("tool", "p", {}) == {"reason": "ok"}
    assert spent.names() == ["transcripts", "transcripts"]


@pytest.mark.integration
async def test_the_seat_ledgers_write_is_counted_as_seat_file(agent, spent, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(agent.seat_store, "save_changed", lambda *a: busy())
    spent.counted.clear()
    await agent._save_seats()
    assert spent.names() == ["seat file"]


@pytest.mark.integration
async def test_the_hourly_sweep_and_the_pressure_pass_are_counted_as_sweep(agent, spent, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(agent, "_prune_runs", lambda *a: busy())
    monkeypatch.setattr(agent, "_pressure_read", lambda: (busy(), ("/x", SimpleNamespace(share=0.0)))[1])
    monkeypatch.setattr(agent._pressure_backoff, "due", lambda *a: True)
    monkeypatch.setattr(agent, "_reclaim", lambda *a: (busy(), True)[1])
    monkeypatch.setattr(agent, "_low_step", lambda ran: busy())
    spent.counted.clear()
    await agent._sweep(datetime.now(UTC), set(), None, None)
    assert spent.names() == ["sweep"]
    spent.counted.clear()
    await agent._pressure_pass(datetime.now(UTC))
    assert spent.names() == ["sweep", "sweep", "sweep"]


@pytest.mark.integration
def test_the_save_pools_time_is_counted_once_beside_the_calling_threads(spent, tmp_path, monkeypatch):
    home, root = tmp_path / "home", tmp_path / "scr"
    home.mkdir()
    root.mkdir()
    d = made(root, home)
    for name in ("a", "b"):
        commit(repo(d / name), "f", name)

    def burning(fn):
        return lambda *a, **k: (busy(0.2), fn(*a, **k))[1]

    monkeypatch.setattr(scratch, "_store_holds", burning(scratch._store_holds))  # the pool's
    monkeypatch.setattr(keptwork, "_store", burning(keptwork._store))  # the pool's
    monkeypatch.setattr(keptwork, "_write", burning(keptwork._write))  # the calling thread's
    save = stall.threaded("sweep", keptwork.save)
    in_a_thread(save, Path(d), "ao-x-1", None, home, time.monotonic() + 60)
    assert {name for name, _took in spent.counted} == {"sweep"}
    # two stores held and saved in the pool, and one write on the caller: five burns of 0.2 s, none counted twice
    assert 1.0 <= sum(took for _name, took in spent.counted) < 1.4
