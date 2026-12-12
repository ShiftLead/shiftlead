"""TD-3102, design §4.4 *A loop that is late says what it spends*: a beat `SLOW` late has the loop thread's stack
alone written, at most once every `SAMPLE_EVERY`; `timed` counts a section's own loop time, never its awaits and never
a section inside it; the account is kept over the last hour, told once an hour, served as the `host` reading's `loop`
and printed by `ao status -v`; and the host agent counts its tick, the tick's pushes and a hook's apart."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

import pytest
from conftest import wait_for

from sessionorc import stall
from sessionorc.client import LocalClient

pytestmark = pytest.mark.unit


@pytest.fixture
def out(tmp_path, monkeypatch):
    """The stacks go to a file in place of stderr; a beat is slow at 0.15 s, a stall at 5 s."""
    f = (tmp_path / "err").open("w+")
    monkeypatch.setattr(stall, "BEAT", 0.05)
    monkeypatch.setattr(stall, "SLOW", 0.15)
    monkeypatch.setattr(stall, "LATE", 5.0)
    monkeypatch.setattr(stall.sys, "__stderr__", f)
    yield lambda: (f.flush(), (tmp_path / "err").read_text())[1]
    f.close()


@pytest.fixture
def spent(monkeypatch):
    s = stall.Spent()
    monkeypatch.setattr(stall, "spent", s)
    return s


def holds_the_loop_a_while():
    time.sleep(0.5)


def test_a_slow_beat_has_the_loop_threads_stack_alone_written(out):
    async def serving():
        await asyncio.sleep(0.1)
        holds_the_loop_a_while()
        await asyncio.sleep(0.1)

    asyncio.run(stall.watched(serving()))
    text = out()
    assert text.count("Slow: the event loop is") == 1, "one slow beat, one write"
    assert "holds_the_loop_a_while" in text
    assert "Stall:" not in text and "Thread " not in text, "the loop's thread alone, never every thread's"


def test_slow_beats_are_written_at_most_once_every_sample_every(out, monkeypatch):
    monkeypatch.setattr(stall, "SAMPLE_EVERY", 60.0)

    async def serving():
        for _ in range(3):
            await asyncio.sleep(0.1)  # the loop beats between them
            holds_the_loop_a_while()
        await asyncio.sleep(0.1)

    asyncio.run(stall.watched(serving()))
    assert out().count("Slow: the event loop is") == 1


def test_each_slow_beat_is_written_once_the_interval_allows(out, monkeypatch):
    monkeypatch.setattr(stall, "SAMPLE_EVERY", 0.0)

    async def serving():
        for _ in range(2):
            await asyncio.sleep(0.1)
            holds_the_loop_a_while()
        await asyncio.sleep(0.1)

    asyncio.run(stall.watched(serving()))
    assert out().count("Slow: the event loop is") == 2, "once per slow beat, however long it lasts"


def test_a_stall_may_follow_its_slow_sample_and_none_follows_it(out, monkeypatch):
    monkeypatch.setattr(stall, "LATE", 0.5)  # as in production, LATE > SLOW + BEAT: a stall is slow first

    async def serving():
        await asyncio.sleep(0.1)
        time.sleep(1.2)

    asyncio.run(stall.watched(serving()))
    text = out()
    assert text.count("Stall: the event loop has not beaten") == 1
    assert text.count("Slow: the event loop is") == 1, "the stall's own slow beat, once"
    assert text.index("Slow:") < text.index("Stall:"), "the sample precedes the stall, never follows it"


def test_a_slow_beat_is_counted_in_the_account(out, spent):
    async def serving():
        await asyncio.sleep(0.1)
        holds_the_loop_a_while()
        await asyncio.sleep(0.1)

    asyncio.run(stall.watched(serving()))
    late = spent.view()["late"]
    assert late["n"] == 1 and late["longest"] >= 0.3


async def test_timed_counts_its_own_steps_never_its_awaits(spent):
    async def section():
        time.sleep(0.05)  # the loop's
        await asyncio.sleep(0.2)  # not the loop's: other work runs
        time.sleep(0.05)
        return 7

    assert await stall.timed("s", section()) == 7
    r = spent.view()["sections"]["s"]
    assert r["n"] == 1
    assert 0.09 <= r["busy"] < 0.18
    assert 0 < r["share"] <= 1


async def test_a_section_inside_another_is_counted_as_its_own(spent):
    async def inner():
        time.sleep(0.1)
        await asyncio.sleep(0)

    async def outer():
        time.sleep(0.05)
        await stall.timed("inner", inner())

    await stall.timed("outer", outer())
    s = spent.view()["sections"]
    assert 0.09 <= s["inner"]["busy"] < 0.14
    assert 0.04 <= s["outer"]["busy"] < 0.09, "the inner section's time is not the outer's"


async def test_timed_passes_errors_and_cancels_through(spent):
    async def fails():
        await asyncio.sleep(0)
        raise ValueError("no")

    with pytest.raises(ValueError):
        await stall.timed("f", fails())

    caught: list[str] = []

    async def waits():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            caught.append("cancelled")
            raise

    task = asyncio.create_task(stall.timed("w", waits()))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert caught == ["cancelled"]
    s = spent.view()["sections"]
    assert s["f"]["n"] == 1 and s["w"]["n"] == 1, "a section that failed or was cancelled is counted too"


async def test_a_coroutine_that_catches_a_thrown_error_goes_on(spent):
    async def recovers():
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(10)
        await asyncio.sleep(0)
        return "on"

    task = asyncio.create_task(stall.timed("r", recovers()))
    await asyncio.sleep(0.01)
    task.cancel()
    assert await task == "on"


def test_the_account_keeps_the_last_hour_alone():
    now = [1000.0]
    s = stall.Spent(clock=lambda: now[0])
    s.add("tick", 2.0)
    now[0] += 1800
    s.add("tick", 1.0)
    s.late(1.5)
    v = s.view()
    assert v["window"] == 1800 and v["sections"]["tick"]["n"] == 2
    now[0] += 1900  # the first bucket is past the hour
    v = s.view()
    assert v["window"] == 3600
    assert v["sections"]["tick"] == {"n": 1, "busy": 1.0, "longest": 1.0, "share": 1.0 / 3600}
    assert v["late"] == {"n": 1, "total": 1.5, "longest": 1.5}


def test_a_sections_longest_is_its_longest_never_its_latest():
    now = [0.0]
    s = stall.Spent(clock=lambda: now[0])
    s.add("tick", 3.0)
    s.add("tick", 1.0)  # in the same bucket, the longer first
    assert len(s._buckets) == 1
    assert s.view()["sections"]["tick"]["longest"] == 3.0
    now[0] += stall.BUCKET
    s.add("tick", 2.0)  # in the next bucket, shorter again
    assert len(s._buckets) == 2
    tick = s.view()["sections"]["tick"]
    assert (tick["n"], tick["busy"], tick["longest"]) == (3, 6.0, 3.0)


def test_the_words():
    view = {
        "window": 3600,
        "late": {"n": 37, "total": 50.0, "longest": 3.4},
        "sections": {"tick": {"n": 1800, "busy": 41.2, "longest": 0.8, "share": 41.2 / 3600}},
    }
    assert stall.words(view) == (
        "last 60 min: 37 late beats, longest 3.4 s · tick 41.2 s (1.1%, longest 0.80 s, ×1800)"
    )
    assert stall.words({"window": 60, "late": {"n": 0}, "sections": {}}) == "last 1 min: 0 late beats"
    assert stall.words({"window": "x"}) == "unreadable"


def test_the_account_is_told_once_an_hour(monkeypatch, caplog, spent):
    monkeypatch.setattr(stall, "BEAT", 0.02)
    monkeypatch.setattr(stall, "TELL_EVERY", 0.1)
    caplog.set_level(logging.INFO, logger="shiftlead.stall")

    async def serving():
        await asyncio.sleep(0.3)

    asyncio.run(stall.watched(serving()))
    assert any(r.getMessage().startswith("the event loop over the last 1 min: ") for r in caplog.records)


def test_ao_status_v_prints_the_loop_line(monkeypatch):
    from shiftlead import cli

    view = {"window": 600, "late": {"n": 2, "total": 2.5, "longest": 1.4}, "sections": {}}
    monkeypatch.setattr(cli, "call_sync", lambda m, *a, **k: {"built_from": {}, "started_at": "", "loop": view})
    assert cli._running_build()["loop"] == "loop, last 10 min: 2 late beats, longest 1.4 s"
    monkeypatch.setattr(cli, "call_sync", lambda m, *a, **k: {"built_from": {}, "started_at": ""})
    assert "loop" not in cli._running_build(), "an agent too old to carry it prints no line"


@pytest.mark.integration
async def test_the_agent_counts_its_tick_the_ticks_push_and_a_hooks_push(agent, composerstubs, spent, tmp_path):
    (tmp_path / "w").mkdir()
    async with LocalClient() as c:
        sid = (await c.call("create", name="w", dir=str(tmp_path / "w"), adapter="composer0", unattended=True))["id"]
        assert await wait_for(lambda: {"tick", "push · tick"} <= set(spent.view()["sections"]), timeout=5)
        await c.call("hook", session=sid, state="working")
        assert "push · hook" in spent.view()["sections"]
        loop = (await c.call("host"))["loop"]
    assert {"tick", "push · tick", "push · hook"} <= set(loop["sections"])


def test_ao_service_status_json_carries_no_loop(monkeypatch, capsys):
    import argparse
    import json

    from shiftlead import cli

    view = {"window": 600, "late": {"n": 0}, "sections": {}}
    monkeypatch.setattr(cli, "call_sync", lambda m, *a, **k: {"built_from": {}, "started_at": "", "loop": view})
    monkeypatch.setattr(cli.service, "status", lambda: "active")
    assert cli.cmd_service(argparse.Namespace(action="status", system=False, json=True)) == 0
    assert "loop" not in json.loads(capsys.readouterr().out)["build"]
