"""TD-4157, design §4.4 *The find's index is made after the rows are kept, and only while the find is in use*: no
build makes the index; an ask makes it where the kept reading has none, asks of one reading share one making, for two
minutes after an ask it is made again after each reading is kept, in a task apart from the builds, and a making that
raises fails nothing."""

from __future__ import annotations

import asyncio
import copy
import json
import threading

import pytest
from fastapi.testclient import TestClient
from test_queue_card_find_kept import ASK, _built, _followed
from test_ui_page_bytes import WAITING, _app

from shiftlead.ui import app as ui
from shiftlead.ui import cardfind, rows

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]


class _Home:
    """A keeper's build and index, each call noted; `hold` gates the makings, a thread's event."""

    def __init__(self) -> None:
        self.builds = 0
        self.made: list[int] = []
        self.events: list[str] = []
        self.hold: threading.Event | None = None
        self.began = threading.Event()
        self.rows: list[str] = ["a", "b"]

    async def build(self):
        self.builds += 1
        return {
            "board": ([self.builds], ""),
            "counts": {"n": {}, "rev": self.builds, "rank": None},
            "queue": {"n": self.builds, "rows": list(self.rows)},
        }

    def index(self, queue, got, step):
        self.began.set()
        if self.hold is not None:
            assert self.hold.wait(10)
        self.made.append(queue["n"])
        self.events.append(f"index {queue['n']}")
        return (queue["n"], tuple(queue["rows"]))

    def keeper(self) -> rows.RowsKeeper:
        home = self

        class Page:
            async def send_text(self, line):
                if json.loads(line)["event"] == "rows":
                    home.events.append(f"rows {home.builds}")

        keeper = rows.RowsKeeper(
            self.build,
            client=lambda: (_ for _ in ()).throw(ConnectionError()),
            streams=lambda: [Page()],
            index=self.index,
        )
        return keeper


async def _until(say, what="the condition"):
    for _ in range(500):
        if say():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(what)


def _manual(keeper: rows.RowsKeeper) -> rows.RowsKeeper:
    """The keeper's builds made by hand, its own loop never started."""
    keeper.start = lambda: None  # type: ignore[method-assign]
    return keeper


def test_the_first_ask_makes_the_index_once_and_two_at_once_share_it():
    async def run():
        home = _Home()
        keeper = _manual(home.keeper())
        assert await keeper.build_once()
        assert home.made == [], "a build with no ask makes none"
        home.hold = threading.Event()
        both = [asyncio.ensure_future(keeper.found()) for _ in range(2)]
        await asyncio.to_thread(home.began.wait, 10)
        home.hold.set()
        assert await asyncio.gather(*both) == [((1, ("a", "b")), True)] * 2
        assert await keeper.found() == ((1, ("a", "b")), True)
        assert home.made == [1]
        await keeper.stop()

    asyncio.run(run())


def test_in_use_the_index_is_made_after_the_rows_event_and_past_it_a_new_reading_drops_the_old():
    async def run():
        home = _Home()
        keeper = _manual(home.keeper())
        assert await keeper.build_once()
        await keeper.found()
        home.events.clear()
        assert await keeper.build_once()
        await _until(lambda: home.made == [1, 2], "the second reading's index was never made")
        assert home.events == ["rows 2", "index 2"]
        keeper._asked_at -= rows.IN_USE  # two minutes on, nobody asking
        assert await keeper.build_once()
        await asyncio.sleep(0.05)
        assert home.made == [1, 2] and keeper._index is None
        assert await keeper.found() == ((3, ("a", "b")), True), "an ask makes it again"
        await keeper.stop()

    asyncio.run(run())


def test_a_build_never_waits_for_a_making_and_only_the_newest_reading_is_made_next():
    async def run():
        home = _Home()
        keeper = home.keeper()
        keeper.start()
        await _until(lambda: keeper.builds == 1)
        home.hold = threading.Event()
        asked = asyncio.ensure_future(keeper.found())
        await asyncio.to_thread(home.began.wait, 10)
        for n in (2, 3):
            keeper.stir()
            await _until(lambda n=n: keeper.builds == n, f"build {n} waited for the making")
        assert home.made == [] and not asked.done()
        home.hold.set()
        assert await asyncio.wait_for(asked, 5) == ((1, ("a", "b")), True), "answered though its reading was replaced"
        await _until(lambda: home.made == [1, 3])
        await asyncio.sleep(0.05)
        assert home.made == [1, 3], "the reading between is never made"
        await keeper.stop()

    asyncio.run(run())


def test_an_ask_while_a_press_holds_a_row_answers_from_a_build_after_it_without_the_row():
    async def run():
        home = _Home()
        keeper = home.keeper()
        readings = ui.Readings()
        readings.rows = keeper
        keeper.start()
        await _until(lambda: keeper.builds == 1)
        assert (await readings.found())[0] == (1, ("a", "b"))
        home.rows = ["a"]  # the press's write
        keeper.hold([("board", "b")], keeper.press())
        got, loading = await readings.found()
        assert not loading and got[1] == ("a",) and got[0] > 1
        await keeper.stop()

    asyncio.run(run())


def _warned(monkeypatch) -> list[str]:
    """What the keeper warns of, taken at its logger: another test's uvicorn server may have turned `uvicorn.error`
    down or cut it from the root, where `caplog` listens."""
    said: list[str] = []
    monkeypatch.setattr(rows.log, "warning", lambda msg, *a, **k: said.append(msg % a))
    return said


def test_an_index_that_raises_is_logged_and_answers_none(monkeypatch):
    warned = _warned(monkeypatch)

    async def run():
        home = _Home()

        def broken(queue, got):
            raise ValueError("no index")

        keeper = _manual(home.keeper())
        keeper._make_index = broken
        assert await keeper.build_once()
        assert await keeper.found() == (None, True)
        assert await keeper.found() == (None, True)
        assert warned.count("rows: the find's index could not be made") == 1
        assert keeper.error is None and keeper.builds == 1
        await keeper.stop()

    asyncio.run(run())


# ---- on the seeded home ----


def _counted_index(monkeypatch) -> list[int]:
    """`ui.rows_index` counted: set before the app is made, which hands it to its keeper."""
    made: list[int] = []
    real = ui.rows_index

    def run(queue, got, step):
        made.append(1)
        return real(queue, got, step)

    monkeypatch.setattr(ui, "rows_index", run)
    return made


def test_a_build_with_no_ask_makes_no_view_and_no_places_and_its_line_has_no_find_part(tmp_path, monkeypatch):
    views: list[str] = []
    lines: list[dict] = []
    for module, name in ((ui, "queue_view"), (cardfind, "card_places"), (cardfind, "line_places")):
        monkeypatch.setattr(module, name, lambda *a, _n=name, **k: views.append(_n))
    monkeypatch.setattr(ui.timing, "keep_build", lambda home, rec: lines.append(rec))
    made = _counted_index(monkeypatch)
    with TestClient(_followed(monkeypatch, tmp_path), base_url="http://localhost") as c:
        end = 600
        while not any("parts" in x for x in lines) and end:
            c.get("/api/person/inbox")
            end -= 1
    assert made == [] and views == []
    built = [x for x in lines if "parts" in x]
    assert built and all("find" not in x["parts"] and "inbox" in x["parts"] for x in built), built[:1]


def test_the_first_ask_on_the_seeded_home_names_its_making_index(tmp_path, monkeypatch):
    made = _counted_index(monkeypatch)
    with TestClient(_followed(monkeypatch, tmp_path), base_url="http://localhost") as c:
        _built(c)
        assert made == []
        first = c.get(ASK, params={"q": ""})
        assert first.status_code == 200 and first.json() == {"q": "", "cards": {}, "lines": {}}
        assert made == [1] and "index;dur=" in first.headers["server-timing"]
        again = c.get(ASK, params={"q": "long way round"})
        assert made == [1] and "index;dur=" not in again.headers["server-timing"] and again.json()["cards"]


def test_making_the_index_writes_into_neither_the_queue_reading_nor_the_sections(tmp_path, monkeypatch):
    seen: list[tuple] = []
    real = ui.rows_index

    def run(queue, got, step):
        mine = got["people"][ui.PERSON]
        before = copy.deepcopy((queue, mine["sections"], mine["later"]))
        out = real(queue, got, step)
        seen.append((before, (queue, mine["sections"], mine["later"])))
        return out

    monkeypatch.setattr(ui, "rows_index", run)
    with TestClient(_followed(monkeypatch, tmp_path), base_url="http://localhost") as c:
        _built(c)
        assert c.get(ASK, params={"q": "long"}).status_code == 200
    assert seen and seen[0][0] == seen[0][1]
    assert seen[0][0][0]["cards"] and any(seen[0][0][1].values()), "the seeded home's cards and sections are read"


def test_an_ask_with_no_words_derives_nothing_where_there_is_no_index_to_make(tmp_path, monkeypatch):
    monkeypatch.setattr(rows, "KEEP", False)
    with TestClient(_app(tmp_path, monkeypatch, waiting=WAITING), base_url="http://localhost") as c:

        def derived(*a, **k):
            raise AssertionError("derived for an ask with no words")

        monkeypatch.setattr(ui, "find_index", derived)
        got = c.get(ASK, params={"q": " "})
        assert got.status_code == 200 and got.json() == {"q": "", "cards": {}, "lines": {}}


def test_an_index_that_raises_leaves_the_ask_to_derive_the_same(tmp_path, monkeypatch):
    warned = _warned(monkeypatch)

    def broken(queue, got, step):
        raise ValueError("no index")

    monkeypatch.setattr(ui, "rows_index", broken)
    with TestClient(_followed(monkeypatch, tmp_path), base_url="http://localhost") as c:
        _built(c)
        got = c.get(ASK, params={"q": "long way round"})
        assert got.status_code == 200, got.text
    assert "rows: the find's index could not be made" in warned
    monkeypatch.setattr(rows, "KEEP", False)
    with TestClient(_app(tmp_path, monkeypatch, waiting=WAITING), base_url="http://localhost") as c:
        assert c.get(ASK, params={"q": "long way round"}).json() == got.json()
