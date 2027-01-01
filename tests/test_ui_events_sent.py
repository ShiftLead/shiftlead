"""TD-4810 (design §4.5 *Responsiveness*, *What an open page is sent*, item 1): a full stream is sent no view and
no repo reading, and the groups are made at once for a delta that reshapes, within `HEADS_EVERY` of the last
making for a reading that moved and a joining stream, within `HEADS_DELTA_EVERY` for anything else, and once a
`HEADS_IDLE_EVERY` with nothing marked. The run is the app's own (its seed, step and regroup), driven by a clock
the test moves."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from test_ui_waiting_wiring import NOW, member, reading

from shiftlead.ui import fanout as fan_mod
from shiftlead.ui.fanout import Fanout, Stream

pytestmark = pytest.mark.unit


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0


def app_parts(monkeypatch, replies: dict[str, Any], events: asyncio.Queue) -> list[Any]:
    """The app's own events run's client, seed, step and regroup, on a home answering `replies`, pushing `events`."""

    class Fake:
        def __init__(self, *a: Any, **k: Any) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a: Any) -> bool:
            return False

        async def call(self, method: str, **kw: Any) -> Any:
            if method == "inbox":
                return {"entries": []}
            return replies.get(method, {})

        async def subscribe(self, omit: Any = None, answered: Any = None):
            if answered:
                answered()
            while True:
                yield await events.get()

    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "LocalClient", Fake)
    parts: list[Any] = []
    real_init = Fanout.__init__

    def init(fan, *a: Any, **k: Any) -> None:
        parts[:] = a
        real_init(fan, *a, **k)

    monkeypatch.setattr(Fanout, "__init__", init)
    ui.create_app()
    monkeypatch.setattr(Fanout, "__init__", real_init)
    return parts


class Home:
    """The app's events run on a fake home: `g1` holds a claim, `g2` works, and `kin` answers to `g2`."""

    def __init__(self, monkeypatch, tmp_path, *extra: dict[str, Any]) -> None:
        monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
        self.root = str(tmp_path / "samscrape")
        claim = [{"ref": "TD-301", "status": "claimed", "at": NOW, "pr": 811}]
        self.g1 = member("g1", self.root, progress=claim, tail=["a"])
        self.g2 = member("g2", self.root, state="working")
        self.kin = member("kin", self.root, controllers=["g2"])
        replies = {
            "repos": {self.root: reading(self.root)},
            "doing_log": {},
            "list": [dict(r) for r in (self.g1, self.g2, self.kin, *extra)],  # the run's own: `delta` moves ours
            "usage": {},
            "host": {},
        }
        self.events: asyncio.Queue = asyncio.Queue()
        open_client, seed, step, regroup = app_parts(monkeypatch, replies, self.events)
        self.makings = 0

        async def counted(state: Any) -> dict[str, Any]:
            got = await regroup(state)
            self.makings += 1
            return got

        self.clock = clock = Clock()

        async def wait(run: Any, woken: asyncio.Event, seconds: float) -> None:
            end = clock.now + seconds
            while not woken.is_set() and clock.now < end:
                await asyncio.sleep(0.001)

        monkeypatch.setattr(fan_mod.Run, "_clock", lambda run: clock.now)
        monkeypatch.setattr(fan_mod.Run, "_wait", wait)
        self.fan = Fanout(open_client, seed, step, counted)
        self.streams: list[Stream] = []

    async def settle(self) -> None:
        """Until the run has stepped what was pushed and no making is under way."""
        run = self.fan.run
        quiet = 0
        for _ in range(2000):
            await asyncio.sleep(0.005)
            busy = run.state is None or self.events.qsize() or len(run.waiting) or run.lock.locked()
            quiet = 0 if busy else quiet + 1
            if quiet >= 10:  # a making under way holds the lock, so ten quiet looks are none due
                return
        raise AssertionError("the run never settled")

    async def join(self, *, light: bool = False, focus: str = "", asked: float | None = None) -> Stream:
        s = Stream(None, light=light, focus=focus, asked=asked)
        self.streams.append(s)
        self.fan.join(s)
        await self.settle()
        return s

    async def push(self, *evs: dict[str, Any]) -> None:
        for ev in evs:
            self.events.put_nowait(ev)
            await self.settle()

    async def delta(self, rec: dict[str, Any], **moved: Any) -> None:
        rec.update(moved)
        await self.push({"event": "session", "session": dict(rec)})

    async def on(self, seconds: float) -> int:
        """Move the clock, and say how many makings that brought."""
        had = self.makings
        self.clock.now += seconds
        await self.settle()
        return self.makings - had

    async def quiet(self) -> None:
        """A full stream with its first groups made, and nothing marked."""
        await self.on(fan_mod.HEADS_EVERY)
        assert self.fan.run.dirty.is_set() is False

    def stop(self) -> None:
        for s in self.streams:
            self.fan.leave(s)


def sent(s: Stream) -> list[dict[str, Any]]:
    """What was put for the page since the last look."""
    got = []
    while not s._queue.empty():
        what, text = s._queue.get_nowait()
        if what == "send":
            got.append(json.loads(text))
    return got


@pytest.fixture
async def home(monkeypatch, tmp_path):
    h = Home(monkeypatch, tmp_path)
    try:
        yield h
    finally:
        h.stop()


async def test_a_full_stream_is_sent_no_view_and_no_repo_reading_and_focus_its_view(home):
    full = await home.join()
    focus = await home.join(light=True, focus="g1")
    await home.quiet()
    sent(full), sent(focus)
    await home.delta(home.g1, tail=["b"])
    await home.push({"event": "repos", "root": home.root, "repo": reading(home.root)})
    home.fan.run.reading_moved({"g1"})
    await home.settle()
    await home.push({"event": "gone", "id": "g2"})  # `kin`'s card is redrawn: its controller went
    got = sent(full)
    assert all("session" not in e and "repo" not in e for e in got)
    cards = [e for e in got if e["event"] == "session"]
    assert [e["id"] for e in cards] == ["g1", "g1", "kin"]  # the delta, the redraw, the card after the gone
    assert all({"id", "state", "rank"} <= set(e) for e in cards)
    assert ["html" in e for e in cards] == [True, False, True]  # the redraw drew nothing new (TD-4811)
    (marks,) = [e for e in got if e["event"] == "repos"]
    assert set(marks) == {"event", "root", "pr_marks"} and marks["pr_marks"] is not None
    mine = sent(focus)
    assert mine[0]["session"]["id"] == "g1" and "html" not in mine[0]
    assert [e["pr_marks"] for e in mine if e["event"] == "repos"] == [marks["pr_marks"]]


def claim(h: Home):
    return h.delta(h.g1, progress=[])


def looked(h: Home):
    return h.delta(h.g1, seen_at=NOW)


def line(h: Home):
    return h.delta(h.g1, tail=["b"])


def said(h: Home):
    return h.push({"event": "doing", "team": "grind", "entry": {"id": "g1", "at": NOW, "text": "reading"}})


def facts(h: Home):
    return h.push({"event": "repos", "root": h.root, "repo": reading(h.root)})


@pytest.mark.parametrize("move", [claim, looked, line, said, facts], ids=lambda f: f.__name__)
async def test_what_reshapes_nothing_has_the_groups_made_within_five_seconds_and_not_before(home, move):
    await home.join()
    await home.quiet()
    had = home.makings
    await move(home)
    assert home.makings == had and await home.on(fan_mod.HEADS_DELTA_EVERY - 0.1) == 0
    assert await home.on(0.1) == 1


async def test_a_states_move_makes_the_groups_at_once(home):
    await home.join()
    await home.quiet()
    had = home.makings
    await home.delta(home.g2, state="idle")
    assert home.makings == had + 1
    assert await home.on(fan_mod.HEADS_DELTA_EVERY) == 0  # the making cleared the marks


async def test_a_reading_that_moves_two_seconds_into_the_wait_has_them_made_within_one_more(home):
    await home.join()
    await home.quiet()
    await line(home)
    assert await home.on(2.0) == 0
    had = home.makings
    home.fan.run.reading_moved(set())
    await home.settle()
    assert home.makings + await home.on(fan_mod.HEADS_EVERY) == had + 1


async def test_ten_deltas_in_one_wait_make_the_groups_once(home):
    await home.join()
    await home.quiet()
    had = home.makings
    for i in range(10):
        await home.delta(home.g1, tail=[str(i)])
    assert home.makings == had and await home.on(fan_mod.HEADS_DELTA_EVERY) == 1


async def test_with_no_event_the_groups_are_made_once_a_minute_and_carry_what_nobody_marked(home):
    page = await home.join()
    await home.quiet()
    sent(page)
    home.fan.run.state.known["g2"]["state"] = "idle"  # moved where no event and no reading says so
    assert await home.on(fan_mod.HEADS_IDLE_EVERY - 0.1) == 0 and not sent(page)
    assert await home.on(0.1) == 1
    (made,) = sent(page)
    assert made["event"] == "groups" and "working (1)" not in made["rollup"]
    assert await home.on(fan_mod.HEADS_IDLE_EVERY) == 1  # and again, a minute on


async def test_with_light_streams_alone_nothing_is_made(home):
    await home.join(light=True)
    await line(home)
    await home.delta(home.g2, state="idle")
    home.fan.run.reading_moved(set())
    await home.settle()
    assert await home.on(fan_mod.HEADS_IDLE_EVERY * 10) == 0 and home.makings == 0


async def test_a_stream_joining_a_live_run_is_sent_the_groups_within_a_second(home):
    await home.join()
    await home.quiet()
    late = await home.join(asked=time.monotonic())  # its page is of now: nothing has moved since (TD-4774)
    assert await home.on(fan_mod.HEADS_EVERY) == 1
    assert [e["event"] for e in sent(late)] == ["groups"]
