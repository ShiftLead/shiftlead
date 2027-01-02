"""A build's eleven reads are made together (design §4.4 *What a build costs*, *A build's reads are made together*;
TD-4156): each asked once a build, all before any derivation, none written into; a failed one means what it did."""

from __future__ import annotations

import asyncio
import pickle
import time
from collections import Counter

import pytest
from test_rows_indexes import _full_home
from test_ui_rows import _Home, _home_app

from sessionorc import teamstore
from shiftlead.ui import rows, timing, uiconf

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

TOGETHER = ("settings", "list", "queue", "inbox", "repos", "ops", "host", "usage", "gate", "whoami", "intake")


def _calls(ui, watching: bool = False):
    """A `Readings` whose reads go to the fake client, each recorded."""
    calls: list[tuple[str, dict]] = []

    async def call(method, **kw):
        calls.append((method, kw))
        async with ui.LocalClient() as c:
            return await c.call(method, **kw)

    rd = ui.Readings(call=call)
    rd.watching = lambda: watching
    return rd, calls


def test_the_reads_are_all_asked_before_any_answers_and_nothing_derives_until_the_last_has(tmp_path, monkeypatch):
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    derived: list[str] = []
    real = ui.uiconf.set_read

    def set_read(got):
        derived.append("settings")
        real(got)

    monkeypatch.setattr(ui.uiconf, "set_read", set_read)

    async def run():
        gates = {m: asyncio.Event() for m in TOGETHER}
        asked: list[str] = []

        async def call(method, **kw):
            asked.append(method)
            if method in gates:
                await gates[method].wait()
            async with ui.LocalClient() as c:
                return await c.call(method, **kw)

        rd = ui.Readings(call=call)
        build = asyncio.create_task(rd.rows_build())
        for _ in range(200):
            if len(asked) == len(TOGETHER):
                break
            await asyncio.sleep(0.01)
        assert sorted(asked) == sorted(TOGETHER) and not derived
        for i, method in enumerate(TOGETHER):
            assert not derived, f"derivation began with {TOGETHER[i:]} unanswered"
            gates[method].set()
            await asyncio.sleep(0.02)
        await build
        assert derived

    asyncio.run(run())


PARAMS = {
    "settings": [{}],
    "list": [{}],
    "queue": [{}],
    "ops": [{"failed": True}],
    "host": [{}],
    "usage": [{}],
    "gate": [{}],
    "whoami": [{}],
    "intake": [{}],
}


@pytest.mark.parametrize("off", [True, False])
@pytest.mark.parametrize("watching", [True, False])
@pytest.mark.parametrize("long", [True, False])
def test_a_build_asks_each_of_the_reads_made_together_once_and_still_makes_a_call_not_among_them(
    tmp_path, monkeypatch, off, watching, long
):
    """With the first shape off or not, what each session waits on and the pull marks due (a fresh reader), a page
    visible or none, and a build longer than the `repos` memo's two seconds (`long`: the memo's life is nothing)."""
    _home, ui, _ = _full_home(tmp_path, monkeypatch)
    monkeypatch.setattr(teamstore, "first_shape_off", lambda *a, **k: off)
    if long:
        monkeypatch.setattr(ui, "REPOS_MEMO_TTL", -1.0)
    rd, calls = _calls(ui, watching)
    asyncio.run(rd.rows_build())
    seen = Counter(m for m, _ in calls)
    assert {m: seen[m] for m in TOGETHER} == dict.fromkeys(TOGETHER, 1), seen
    got = {m: kw for m, kw in calls}
    for method, want in PARAMS.items():
        assert got[method] == want[0]
    assert got["inbox"] == ({"id": "person", "watching": True} if watching else {"id": "person"})
    assert got["repos"] == {"omit": list(ui.REPOS_OMIT_INBOX)}
    assert seen["identity"] == 1, "a call that is not among them is still made"


def test_a_build_writes_into_none_of_the_answers_and_what_each_session_waits_on_is_as_before(tmp_path, monkeypatch):
    home, ui, _ = _full_home(tmp_path, monkeypatch)
    home.entries.append(
        {"id": "m-3", "from": "worker-1", "kind": "steer", "text": "Go?", "default": "Go", "at": "2026-12-20T00:00:00Z"}
    )
    handed: list[tuple[str, bytes, object]] = []

    async def call(method, **kw):
        async with ui.LocalClient() as c:
            got = await c.call(method, **kw)
        if method == "inbox":
            got = {**got, "trail": [{"id": "t-1", "sid": "worker-0", "last": "2026-12-20T00:00:00Z"}]}
        handed.append((method, pickle.dumps(got), got))
        return got

    rd = ui.Readings(call=call)
    asyncio.run(rd.rows_build())
    wrote = [m for m, before, got in handed if pickle.loads(before) != got]
    assert not wrote, wrote
    raw = next(got for m, _, got in handed if m == "inbox")
    assert rd.waits_cache["waits"] == ui.waits_of(raw["entries"]) and rd.waits_cache["waits"]


@pytest.mark.parametrize("failed", TOGETHER)
def test_a_failed_read_means_what_it_did_and_none_is_left_running(tmp_path, monkeypatch, failed):
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    monkeypatch.setattr(uiconf, "_read", dict(uiconf._read))
    uiconf.set_read({"person": {"name": "kept"}})
    running: set[str] = set()

    async def call(method, **kw):
        running.add(method)
        try:
            if method == failed:
                raise RuntimeError(f"no {method}")
            await asyncio.sleep(0.05)  # the rest are still under way when one has failed
            async with ui.LocalClient() as c:
                return await c.call(method, **kw)
        finally:
            running.discard(method)

    async def run():
        rd = ui.Readings(call=call)
        if failed in ("list", "inbox", "repos", "host"):
            with pytest.raises(RuntimeError, match=f"no {failed}"):
                await rd.rows_build()
            assert not running
            return
        got = await rd.rows_build()
        assert not running
        mine = got["people"][ui.PERSON]
        if failed == "settings":
            assert uiconf._read["person"] == {"name": "kept"}
        if failed == "queue":
            assert got["queue"] is None
        if failed == "ops":
            assert all(not r.get("op_err") for g in mine["ledger"]["groups"] for r in g["rows"])

    asyncio.run(run())


def test_a_cancelled_build_leaves_no_read_running(tmp_path, monkeypatch):
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    running: set[str] = set()

    async def call(method, **kw):
        running.add(method)
        try:
            await asyncio.sleep(30)
        finally:
            if method != TOGETHER[0]:  # one read ends at once, the rest take a while to close
                await asyncio.sleep(0.2)
            running.discard(method)

    async def run():
        build = asyncio.create_task(ui.Readings(call=call).rows_build())
        await asyncio.sleep(0.05)
        assert len(running) == len(TOGETHER)
        build.cancel()
        with pytest.raises(asyncio.CancelledError):
            await build
        assert not running

    asyncio.run(run())


def test_a_task_a_build_leaves_behind_asks_for_itself(tmp_path, monkeypatch):
    """A task begun during the deriving carries the build's context, and not its answers once the build has ended."""
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    hosts: list[str] = []
    left: list[asyncio.Task] = []

    async def run():
        ended = asyncio.Event()

        async def later():
            await ended.wait()
            await rd.call("host")

        async def call(method, **kw):
            if method == "host":
                hosts.append(method)
            if method == "identity":  # asked in the middle of the deriving
                left.append(asyncio.create_task(later()))
            async with ui.LocalClient() as c:
                return await c.call(method, **kw)

        rd = ui.Readings(call=call)
        await rd.rows_build()
        assert len(hosts) == 1 and left
        ended.set()
        await asyncio.gather(*left)
        assert len(hosts) == 2

    asyncio.run(run())


@pytest.mark.parametrize("behind", [False, True])
def test_the_rows_are_those_of_a_build_that_reads_in_turn(tmp_path, monkeypatch, behind):
    """Over the same answers: `counts` and `whole` too, where the `queue` reading is behind a repo reading."""
    home, ui, _ = _full_home(tmp_path, monkeypatch)
    if behind:
        home.repos[home.roots[0]]["n"] += 1
    together = asyncio.run(ui.Readings().rows_build())

    async def none(self):
        return {}

    monkeypatch.setattr(ui.Readings, "_ask_together", none)
    in_turn = asyncio.run(ui.Readings().rows_build())
    for got in (together, in_turn):
        got.pop("read_ms"), got.pop("work")
        got.pop("answers")  # what a build only hands on, none of it asked where nothing is asked together
    assert together["counts"] == in_turn["counts"] and together["whole"] == in_turn["whole"] == (not behind)
    assert rows.unclocked(together) == rows.unclocked(in_turn)


def test_read_ms_is_the_wait_for_the_reads_made_together_and_each_later_calls_own(tmp_path, monkeypatch):
    """The reads made together overlap (one 500 ms, the rest 300 ms), then `identity` (300 ms) is asked in the middle of
    the deriving, around which a second is spent: `read_ms` holds the 800 and none of the second, `reads` each call's
    own, and `work_ms` is the build less `read_ms`."""
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    real = ui.lists_reading

    def slow_deriving(*a, **k):
        time.sleep(1.0)
        return real(*a, **k)

    monkeypatch.setattr(ui, "lists_reading", slow_deriving)

    async def call(method, **kw):
        await asyncio.sleep(0.5 if method == "list" else 0.3)
        async with ui.LocalClient() as c:
            return await c.call(method, **kw)

    async def run():
        lines: list[dict] = []
        keeper = rows.RowsKeeper(ui.Readings(call=call).rows_build, parts=ui.rows_parts, keep=lines.append)
        assert await keeper.build_once()
        return lines[0]

    line = asyncio.run(run())
    assert "identity" in line["reads"]
    assert 800 <= line["read_ms"] < 1600, line  # not the eleven's sum (3,500), nor the deriving (1,000)
    assert line["reads"]["list"] >= 490 and line["reads"]["host"] >= 290
    assert sum(line["reads"].values()) > 2500
    assert line["work_ms"] == pytest.approx(line["build_ms"] - line["read_ms"]) and line["work_ms"] >= 1000
    assert timing.work_now() is None
