"""The Inbox's boxes are kept drawn beside the kept rows (design §4.5 *Responsiveness*, *The Inbox's own time*, *The
second build keeps the boxes drawn*; TD-4813, built by TD-4820): a load and a re-read take the kept set where it
stands, and draw their own where it cannot; a set is made after a build, off the loop, while a page is open."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from test_ui_inbox_kept import Home, _app, _mail, _settle, ui_rows

from shiftlead.ui import rows, uiconf

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

OTHER = {"host": "other.example"}


class Ws:
    """A page's open stream."""

    async def send_text(self, line: str) -> None:
        pass


class Draws:
    """`inbox_boxes.draw`, counted; `block`, while set to an unset event, holds each drawing begun; `fail` raises in
    that many; `loop` records a drawing made on the UI's loop."""

    def __init__(self, monkeypatch, ui) -> None:
        self.n, self.fail, self.on_loop = 0, 0, False
        self.block: threading.Event | None = None
        self.started = threading.Event()
        real = ui.inbox_boxes.draw

        def draw(*a, **k):
            self.n += 1
            try:
                asyncio.get_running_loop()
                self.on_loop = True
            except RuntimeError:
                pass
            self.started.set()
            if self.block is not None:
                assert self.block.wait(10)
            if self.fail:
                self.fail -= 1
                raise RuntimeError("no drawing")
            return real(*a, **k)

        monkeypatch.setattr(ui.inbox_boxes, "draw", draw)

    def reset(self) -> None:
        """Forget the drawings so far (`_settle`'s poll, which holds no box, draws its own)."""
        self.n = 0
        self.started.clear()


def _made(monkeypatch, tmp_path, off: dict | None = None):
    """A home with one note, its app, and its drawings; `off["own"]` makes every ask draw its own. The mail is a
    note, in *FYI*: a question is the Queue's now, and no box of this page draws it (§4.5d, TD-3902)."""
    home = Home(tmp_path)
    home.entries.append(_mail("m-1", "note"))
    ui = _app(monkeypatch, tmp_path, home)
    real = ui.Readings.boxes

    async def boxes(self, *a):
        if off and off.get("own"):
            return None
        if off and (before := off.pop("before", None)) is not None:
            await before(self)
        return await real(self, *a)

    monkeypatch.setattr(ui.Readings, "boxes", boxes)
    return home, ui, Draws(monkeypatch, ui)


def _open(keeper: rows.RowsKeeper, on: bool = True) -> None:
    keeper._streams = (lambda: [Ws()]) if on else tuple


def _until(pred, bound: float = 5.0) -> None:
    end = time.monotonic() + bound
    while not pred():
        assert time.monotonic() < end, "never came"
        time.sleep(0.01)


def _build(c: TestClient) -> None:
    """One build asked for, waited for until its reading is in place."""
    keeper = ui_rows(c)
    _until(lambda: not keeper.busy)
    n = keeper.builds
    keeper.stir()
    _until(lambda: keeper.builds > n and not keeper.busy)


def _idle(keeper: rows.RowsKeeper) -> None:
    _until(lambda: keeper._boxer_task is None or keeper._boxer_task.done())


def _move(c: TestClient, home: Home, mid: str, text: str) -> None:
    home.entries.append(_mail(mid, "note", text=text))
    home.rev += 1
    rev = ui_rows(c).inbox_rev
    _build(c)
    assert ui_rows(c).inbox_rev > rev


def _poll(c: TestClient, q: str = "", **kw) -> dict:
    r = c.get(f"/api/person/inbox?have={q}", **kw)
    assert r.status_code == 200, r.text
    return r.json()


def _page(c: TestClient, q: str = "", **kw) -> str:
    r = c.get(f"/inbox{q}", **kw)
    assert r.status_code == 200, r.text
    return re.sub(r"[0-9a-f]+:[0-9]+[.][0-9]+", "AT", r.text)  # the page's own moment


def test_two_loads_draw_once_and_are_what_a_load_of_its_own_draws(tmp_path, monkeypatch):
    off: dict = {}
    home, ui, draws = _made(monkeypatch, tmp_path, off)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        first, second = _page(c), _page(c)
        read = _poll(c)
        assert draws.n == 1 and "which mirror?" in first
        off["own"] = True
        own, own_read = _page(c), _poll(c)
    assert first == second == own
    assert draws.n == 3
    for key in ("html", "have", "more", "rail"):
        assert read[key] == own_read[key], key


def test_a_build_that_moves_the_inbox_makes_one_set_which_ten_re_reads_share(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    with TestClient(ui.create_app()) as c, ThreadPoolExecutor(10) as pool:
        _settle(c)
        draws.reset()
        _open(ui_rows(c))
        _page(c)
        draws.block, draws.started = threading.Event(), threading.Event()
        _move(c, home, "m-2", "which branch?")  # the build ends while the drawing is held: no build waits for it
        assert draws.started.wait(5)
        asks = [pool.submit(_poll, c) for _ in range(10)]
        time.sleep(0.5)
        assert not any(a.done() for a in asks)
        draws.block.set()
        got = [a.result(10) for a in asks]
        assert draws.n == 2 and not draws.on_loop
        assert all(g["have"] == got[0]["have"] and g["html"] == got[0]["html"] for g in got)
        assert "which branch?" in got[0]["html"]["fyi"]


def test_a_build_that_moves_nothing_makes_none_under_a_minute_and_one_after(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        keeper = ui_rows(c)
        _open(keeper)
        _page(c)
        _build(c), _idle(keeper)
        assert draws.n == 1
        drawn, made = keeper._boxes
        keeper._boxes = (drawn._replace(at=drawn.at - rows.STANDS), made)  # a minute old
        _build(c), _idle(keeper)
        assert draws.n == 2


def test_with_no_stream_open_a_build_makes_none_and_the_next_load_makes_and_keeps(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        _page(c)
        _move(c, home, "m-2", "which branch?"), _idle(ui_rows(c))
        assert draws.n == 1
        assert "which branch?" in _page(c) and "which branch?" in _page(c)
        assert draws.n == 2


@pytest.mark.parametrize("meanwhile", ["no stream", "the making raised", "a second build while it is made"])
def test_boxes_from_before_a_move_are_never_served_after_it(tmp_path, monkeypatch, meanwhile):
    home, ui, draws = _made(monkeypatch, tmp_path)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        keeper = ui_rows(c)
        _page(c)
        if meanwhile == "the making raised":
            _open(keeper)
            draws.fail = 1
        elif meanwhile == "a second build while it is made":
            _open(keeper)
            draws.block = threading.Event()
        _move(c, home, "m-2", "which branch?")
        if meanwhile != "a second build while it is made":
            _idle(keeper)
        _open(keeper)
        _build(c)  # moves nothing, well under a minute after the first set
        if draws.block is not None:
            draws.block.set()
        _idle(keeper)
        assert "which branch?" in _page(c)
        assert "which branch?" in _poll(c)["html"]["fyi"]
        assert draws.n == (3 if meanwhile == "the making raised" else 2)


@pytest.mark.parametrize("moved", [True, False])
def test_a_load_whose_rows_were_replaced_takes_the_kept_set_only_where_nothing_moved(tmp_path, monkeypatch, moved):
    off: dict = {}
    home, ui, draws = _made(monkeypatch, tmp_path, off)

    async def replaced(rd):
        if moved:
            home.entries.append(_mail("m-2", "note", text="which branch?"))
            home.rev += 1
            _open(rd.rows)  # its set is made as it is put in place
        assert await rd.rows.build_once()

    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        _page(c)
        assert draws.n == 1
        off["before"] = replaced
        if moved:
            ui_rows(c)._boxes = None  # none made yet for the rows the load takes
        page = _page(c)
        _idle(ui_rows(c))
    # after a move the new rows' set does not stand for the rows taken, and the load draws its own of them
    assert draws.n == (3 if moved else 1)
    assert "which branch?" not in page


def test_a_row_held_out_by_a_press_is_not_drawn_back(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    monkeypatch.setattr(rows, "WAIT", 0.3)
    home.entries.append(_mail("m-2", "note", text="which branch?"))
    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        assert "which branch?" in _page(c)
        home.gate = threading.Event()
        ui_rows(c).hold([("id", "m-2")], ui_rows(c).press())
        page, read = _page(c), _poll(c)
        home.gate.set()
    assert "which branch?" not in page and "which branch?" not in read["html"]["fyi"]
    assert "which mirror?" in page


@pytest.mark.parametrize("case", ["a pick", "all=", "another address", "a making that raises"])
def test_an_ask_the_kept_set_cannot_answer_draws_its_own(tmp_path, monkeypatch, case):
    off: dict = {}
    home, ui, draws = _made(monkeypatch, tmp_path, off)
    q = {"a pick": "?sec=needs", "all=": "?all=fyi"}.get(case, "")
    kw = {"headers": OTHER} if case == "another address" else {}
    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        if case == "a making that raises":
            draws.fail = 1
        else:
            _page(c)
        draws.reset()
        page = _page(c, q, **kw)
        assert draws.n == (2 if case == "a making that raises" else 1)
        off["own"] = True
        assert page == _page(c, q, **kw)


def test_a_settings_change_moves_the_count_and_a_press_does_not(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        keeper = ui_rows(c)
        _page(c)
        count = keeper.settings
        keeper.press(), _build(c)
        assert keeper.settings == count
        _page(c)
        assert draws.n == 1
        monkeypatch.setattr(uiconf, "_listeners", [keeper.settings_changed])
        changed = {"person": {"terminal": {"copy_on_select": True}}}

        def write() -> int:
            uiconf.set_read(changed)
            return keeper.settings  # read on the loop, before the build this asks for reads the fake home's own

        assert c.portal.call(write) == count + 1
        _until(lambda: not keeper.busy)
        _page(c)
        assert draws.n == 2


def test_a_settings_change_while_a_set_is_drawn_leaves_it_standing_for_no_load(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    with TestClient(ui.create_app()) as c, ThreadPoolExecutor(1) as pool:
        _settle(c)
        draws.reset()
        keeper = ui_rows(c)
        draws.block = threading.Event()
        first = pool.submit(_page, c)
        assert draws.started.wait(5)
        home.gate = threading.Event()  # no build ends, so no revision moves
        rev = keeper.inbox_rev
        c.portal.call(keeper.settings_changed)
        draws.block.set()
        first.result(10)
        n, draws.block = draws.n, None
        assert keeper._boxes[0].settings == keeper.settings - 1
        _page(c), _page(c)
        assert keeper.inbox_rev == rev and draws.n == n + 1
        home.gate.set()


def test_rows_marked_down_are_drawn_by_the_load_itself(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        keeper = ui_rows(c)
        _page(c)
        home.gate = threading.Event()
        c.portal.call(keeper.lost)
        page = _page(c)
        _page(c)
        home.gate.set()
    assert draws.n == 3 and "which mirror?" in page


def test_the_keepers_stop_leaves_no_task(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    with TestClient(ui.create_app()) as c, ThreadPoolExecutor(1) as pool:
        _settle(c)
        draws.reset()
        keeper = ui_rows(c)
        draws.block = threading.Event()
        ask = pool.submit(c.get, "/inbox")
        assert draws.started.wait(5)
        boxer = keeper._boxer_task
        draws.block.set()
        c.portal.call(keeper.stop)
        assert boxer is not None and boxer.done() and keeper._boxer_task is None
        assert keeper._boxing is None and keeper._next_boxing is None
        ask.cancel()


def test_under_two_addresses_each_pages_links_are_its_own_and_a_build_draws_for_the_last(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    home.entries.append(
        _mail("m-2", "note", text="which one?\n\n[a](http://testserver/x) and [b](http://other.example/x)")
    )
    with TestClient(ui.create_app()) as c:
        _settle(c)
        draws.reset()
        keeper = ui_rows(c)
        _open(keeper)
        here, there = _page(c), _page(c, headers=OTHER)
        assert here != there
        assert _page(c) == here and _page(c, headers=OTHER) == there
        n = draws.n
        _move(c, home, "m-3", "which branch?"), _idle(keeper)
        assert draws.n == n + 1 and keeper._boxes[0].origin == "http://other.example"
        assert "which branch?" in _page(c, headers=OTHER) and draws.n == n + 1


def test_a_set_waiting_for_another_address_is_not_made_over_one_that_stands(tmp_path, monkeypatch):
    home, ui, draws = _made(monkeypatch, tmp_path)
    here, there = "http://testserver", "http://other.example"
    with TestClient(ui.create_app()) as c:
        _settle(c)
        keeper = ui_rows(c)
        _open(keeper)
        _page(c)
        draws.reset()
        draws.block = threading.Event()
        _move(c, home, "m-3", "which branch?")
        assert draws.started.wait(5)  # the set for `here` is being drawn
        of = rows.Stamp(keeper.inbox_rev, keeper._put_at)
        assert c.portal.call(lambda: keeper.boxes(of, there, own=False)) is None  # another address: its own
        waiting = c.portal.start_task_soon(lambda: keeper.boxes(of, there, own=False))
        _until(lambda: keeper._next_boxing is not None)
        assert c.portal.call(lambda: keeper.boxes(of, here, own=False)) is None  # back: `here` is the last asked
        _build(c)
        draws.block.set()
        assert waiting.result(5) is None
        _idle(keeper)
        assert draws.n == 1 and keeper._boxes[0].origin == here
