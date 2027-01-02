"""TD-3942, design §4.5 screen 12 *The find reads the card's page too*, *The read*: the rows' build makes the find's
index, and an ask after it only matches, the first one included. Since TD-4157 the build keeps its `queue`
reading and the index is made from it after the rows are kept, at an ask and while the find is in use
(`test_queue_find_after_rows.py`)."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from test_ui_page_bytes import WAITING, _app

from shiftlead.ui import app as ui
from shiftlead.ui import cardfind, rows, timing

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

ASK = "/api/queue/find"


def _followed(monkeypatch, tmp_path, calls: list[str] | None = None, queue_down: bool = False):
    """The seeded home's app, its fake host agent answering a subscription (so the keeper finds it up), each request's
    RPCs noted in `calls`."""
    app = _app(tmp_path, monkeypatch, waiting=WAITING)
    fake = ui.LocalClient

    class Followed(fake):
        async def call(self, method, **kw):
            if calls is not None and timing._STEPS.get() is not None:  # a request's, never the build's
                calls.append(method)
            if queue_down and method == "queue":
                raise ui.HTTPException(502, "no queue here")
            return await super().call(method, **kw)

        async def subscribe(self, omit=None, answered=None):
            if answered:
                answered()
            await asyncio.Event().wait()
            yield {}

    monkeypatch.setattr(ui, "LocalClient", Followed)
    return app


def _built(c: TestClient) -> None:
    end = time.monotonic() + 60
    while "still loading" in c.get("/queue").text:
        assert time.monotonic() < end, "the rows were never built"


def _counted(monkeypatch, made: list[str]) -> None:
    for module, name in ((ui, "queue_view"), (cardfind, "card_places"), (cardfind, "line_places")):
        real = getattr(module, name)

        def run(*a, _real=real, _name=name, **k):
            if timing._STEPS.get() is not None:  # a request's: the build's own tasks have no figures
                made.append(_name)
            return _real(*a, **k)

        monkeypatch.setattr(module, name, run)


@pytest.mark.parametrize("word", ["long way round", "TD-1000"])
def test_an_ask_of_a_reading_whose_index_is_made_builds_no_view_and_makes_no_places(tmp_path, monkeypatch, word):
    calls: list[str] = []
    made: list[str] = []
    with TestClient(_followed(monkeypatch, tmp_path, calls), base_url="http://localhost") as c:
        _built(c)
        assert c.get(ASK).status_code == 200  # makes the index, its calls no request's
        _counted(monkeypatch, made)
        calls.clear()
        got = c.get(ASK, params={"q": word})
        assert got.status_code == 200, got.text
        assert not made, sorted(set(made))
        assert "queue" not in calls and "inbox" not in calls, calls
        assert "views;dur=" not in got.headers["server-timing"] and "find;dur=" in got.headers["server-timing"]
        kept = got.json()
    monkeypatch.setattr(rows, "KEEP", False)  # the same home, derived on the ask
    with TestClient(_app(tmp_path, monkeypatch, waiting=WAITING), base_url="http://localhost") as c:
        assert c.get(ASK, params={"q": word}).json() == kept
    assert kept["cards"] or word == "TD-1000"


def test_an_ask_before_the_rows_are_read_says_so_and_never_nothing_matched(tmp_path, monkeypatch):
    monkeypatch.setattr(rows, "WAIT", 0.0)
    with TestClient(_followed(monkeypatch, tmp_path), base_url="http://localhost") as c:

        async def never(self):
            await asyncio.Event().wait()

        monkeypatch.setattr(ui.Readings, "rows_build", never)
        got = c.get(ASK, params={"q": "long"})
        assert got.status_code == 503 and "cards" not in got.json()


def test_an_ask_with_no_queue_in_the_build_says_the_home_served_none(tmp_path, monkeypatch):
    # the ask itself waits for the first build, however slow: with no `queue` the page answers without waiting for
    # one, so no page says when the rows are read, and an ask past `rows.WAIT` is answered 503, still loading
    monkeypatch.setattr(rows, "WAIT", 60.0)
    with TestClient(_followed(monkeypatch, tmp_path, queue_down=True), base_url="http://localhost") as c:
        assert c.get(ASK, params={"q": "long"}).status_code == 502


def test_an_ask_while_a_press_holds_a_row_waits_for_a_build_begun_after_it():
    """A row a press took away is not found again: the index asked for is one of a build begun after the press."""

    async def run():
        n = {"builds": 0}
        gate = asyncio.Event()

        async def build():
            n["builds"] += 1
            if n["builds"] > 1:
                await gate.wait()
            return {"board": ([], ""), "counts": {"n": {}, "rev": 1, "rank": None}, "queue": n["builds"]}

        keeper = rows.RowsKeeper(build, client=lambda: (_ for _ in ()).throw(ConnectionError()), index=lambda q, *_: q)
        assert await keeper.found() == (1, True)
        press = keeper.press()
        asked = asyncio.ensure_future(keeper.found(press=press))
        await asyncio.sleep(0.1)
        assert not asked.done()
        gate.set()
        assert await asyncio.wait_for(asked, 1) == (2, True)
        assert "queue" not in (await keeper.get())  # never in the reading, which every read copies
        await keeper.stop()

    asyncio.run(run())


def test_an_ask_that_sends_no_press_still_waits_past_a_press_that_holds_a_row():
    """The find box's ask carries no press serial: while a row is held out, the request waits on the last press."""

    async def run():
        n = {"builds": 0}
        gate = asyncio.Event()

        async def build():
            n["builds"] += 1
            if n["builds"] > 1:
                await gate.wait()
            return {"board": ([], ""), "counts": {"n": {}, "rev": 1, "rank": None}, "queue": n["builds"]}

        keeper = rows.RowsKeeper(build, client=lambda: (_ for _ in ()).throw(ConnectionError()), index=lambda q, *_: q)
        readings = ui.Readings()
        readings.rows = keeper
        assert await readings.found() == (1, False)
        keeper.hold([("board", "x")], keeper.press())
        asked = asyncio.ensure_future(readings.found())
        await asyncio.sleep(0.1)
        assert not asked.done()
        gate.set()
        assert await asyncio.wait_for(asked, 1) == (2, False)
        await keeper.stop()

    asyncio.run(run())
