"""A load draws the kept pair and holds no loop (design §4.5 screen 12 *The Queue's own time* item 2, TD-4704): the
Queue and a card's page draw the rows' keeper's `queue` reading with the rows kept beside it, with no `queue` RPC and no
wait, where that pair stands; behind a press, or while builds fail, the cards come from the RPC."""

from __future__ import annotations

import asyncio
import copy
import re
import threading
import time
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from test_ui_queue import mail, queue

from sessionorc.client import AgentUnavailable
from shiftlead.ui import rows
from shiftlead.ui.app import ROWS_LOADING_NOTE, _pack

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

CARD = "/card/" + quote("s#TD-20", safe="")
PAGES = ["/queue", "/queue?part=1", CARD, CARD + "?part=1"]


class Home:
    """A home read through a fake client: its `queue` reading and person inbox, moved by the test."""

    def __init__(self) -> None:
        self.queue: dict | None = queue()
        self.entries = [mail("m20", "TD-20: which way?", answers=["a", "b"])]
        self.q = 1
        self.down = False
        self.calls: list[str] = []
        self.during = None  # run once, while the next `queue` RPC is being answered

    def reading(self) -> dict:
        counts = {"n": {}, "rev": None, "rank": 1, "q": self.q}
        return {**copy.deepcopy(self.queue), "counts": counts}

    def moved(self) -> None:
        """The person's move at the home: Up next's two cards change places."""
        cards = self.queue["cards"]
        cards[1], cards[2] = cards[2], cards[1]
        cards[1]["place"], cards[2]["place"] = 1, 2
        self.q += 1

    def client(self):  # noqa: C901 — TD-3730
        home = self

        class Client:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def subscribe(self, omit=None, answered=None):
                if answered:
                    answered()
                await asyncio.Event().wait()  # no event is pushed: the test asks each build
                yield {}

            async def call(self, method, **kw):
                home.calls.append(method)
                if home.down:
                    raise AgentUnavailable("gone")
                if method == "queue":
                    if home.queue is None:
                        from sessionorc.client import AgentError

                        raise AgentError("unknown method: queue")
                    got = home.reading()
                    if (during := home.during) is not None:
                        home.during = None
                        await during()
                    return got
                if method == "inbox":
                    return {"entries": [dict(e) for e in home.entries]}
                return {"list": [], "usage": {}, "host": {"name": "kmaster"}, "repos": {}}.get(method, {})

        return Client


class Ui:
    """The app over a `Home`, its keeper, its builds held at `gate`, and each wait on the kept rows."""

    def __init__(self, monkeypatch, tmp_path, home: Home) -> None:
        monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
        from shiftlead.ui import app as ui

        self.ui, self.home, self.monkeypatch = ui, home, monkeypatch
        self.gate = threading.Event()
        self.gate.set()
        self.waits: list[tuple] = []  # a request's waits for the kept rows: `(counts, press)`
        monkeypatch.setattr(ui, "LocalClient", home.client())
        build, init, wait = ui.Readings.rows_build, rows.RowsKeeper.__init__, rows.RowsKeeper._wait

        async def gated(rd):
            while not self.gate.is_set():
                await asyncio.sleep(0.01)
            return await build(rd)

        def kept(keeper, *a, **k):
            init(keeper, *a, **k)
            self.keeper = keeper

        async def waited(keeper, at, timeout, press):
            if ui._ROWS_DEADLINE.get() is not None:
                self.waits.append((at, press))
            await wait(keeper, at, timeout, press)

        monkeypatch.setattr(ui.Readings, "rows_build", gated)
        monkeypatch.setattr(rows.RowsKeeper, "__init__", kept)
        monkeypatch.setattr(rows.RowsKeeper, "_wait", waited)

        app = ui.create_app()

        @app.post("/api/person/test_move")
        async def test_move() -> dict:
            home.moved()
            return {"ok": True}

        app.router.routes.insert(0, app.router.routes.pop())  # before the catch-all person route
        self.client = TestClient(app)

    def until(self, ok) -> None:
        for _ in range(1000):
            if ok():
                return
            time.sleep(0.01)
        raise AssertionError("not within ten seconds")

    def started(self) -> None:
        assert self.client.get("/settings").status_code == 200  # the first request starts the keeper
        self.until(lambda: self.keeper.builds > 0 and not self.keeper.busy)

    def build(self) -> None:
        """One more build, and its end."""
        ends = self.keeper._ends
        self.client.portal.call(self.keeper.stir)
        self.until(lambda: self.keeper._ends > ends and not self.keeper.busy)

    def get(self, path: str, **kw):
        self.home.calls.clear()
        self.waits.clear()
        r = self.client.get(path, **kw)
        assert r.status_code in (200, 304), (path, r.status_code)
        return r


@pytest.fixture
def ui(monkeypatch, tmp_path):
    u = Ui(monkeypatch, tmp_path, Home())
    with u.client:
        yield u
        u.gate.set()


def upnext(html: str) -> list[str]:
    """Up next's cards as drawn."""
    return re.findall(r"s#TD-\d+", re.search(r"data-upnext='([^']*)'", html)[1])


def drawn_rev(html: str) -> int | None:
    got = re.search(r'id="(?:queue|card)lists" data-etag="[^"]*"(?: data-rev="(\d+)")?>', html)
    return None if got[1] is None else int(got[1])


def steps(r) -> set[str]:
    return {p.partition(";dur=")[0] for p in r.headers["server-timing"].split(", ")}


@pytest.mark.parametrize("path", PAGES)
def test_a_load_draws_the_pair_with_no_queue_rpc_and_no_wait(ui, path):
    ui.started()
    ui.home.moved()  # the home past the kept reading, which no event has said
    r = ui.get(path)
    assert "queue" not in ui.home.calls and not ui.waits
    assert {"rows", "view", "render"} <= steps(r) and not {"rpc_queue", "mail", "views"} & steps(r)
    part = "part=1" in path
    assert {"usage", "gate", "intake"} & set(ui.home.calls) == set() if part else "usage" in ui.home.calls
    if not part:
        assert drawn_rev(r.text) == ui.keeper.rev
    else:
        assert "data-rev" not in r.text


@pytest.mark.parametrize("path", PAGES)
def test_a_load_that_names_a_press_or_counts_waits(ui, monkeypatch, path):
    ui.started()
    monkeypatch.setattr(rows, "WAIT", 0.2)
    ui.gate.clear()
    press = ui.client.post("/api/person/test_move").headers["X-Rows-Press"]
    ui.get(f"{path}{'&' if '?' in path else '?'}press={press}")
    assert ui.waits == [(None, int(press))] and "queue" in ui.home.calls
    ui.client.cookies.set(rows.COOKIE, _pack({"n": {}, "rank": 99}))
    ui.get(path)
    assert [a["rank"] for a, _ in ui.waits] == [99] and "queue" in ui.home.calls


def test_a_move_under_a_slow_build_is_never_drawn_back(ui, monkeypatch):
    ui.started()
    monkeypatch.setattr(rows, "WAIT", 0.2)
    before = upnext(ui.get("/queue").text)
    ui.gate.clear()  # the press's build takes as long as the test likes
    press = ui.client.post("/api/person/test_move").headers["X-Rows-Press"]
    moved = before[::-1]
    mine = ui.get(f"/queue?press={press}")
    assert upnext(mine.text) == moved
    for _ in ("another tab", "once the rows_at cookie is gone"):
        ui.client.cookies.clear()
        r = ui.get("/queue")
        assert upnext(r.text) == moved and not ui.waits and "rpc_queue" in steps(r)
        assert "which way?" in r.text  # the mail last kept
    was = drawn_rev(r.text)
    ui.gate.set()
    ui.until(lambda: ui.keeper.rev > was and not ui.keeper.busy)  # the `rows` event has the page re-read
    r = ui.get("/queue")
    assert upnext(r.text) == moved and "queue" not in ui.home.calls


def test_a_card_a_press_marked_is_never_drawn_plain(ui):
    ui.started()
    ui.gate.clear()
    ui.client.post("/api/person/test_move")
    marked = next(c for c in ui.home.queue["cards"] if c["id"] == "s#TD-20")
    marked["top"]["title"] = "marked as running"  # the home lays its mark as it serves
    for path in PAGES:
        assert "marked as running" in ui.get(path).text and "queue" in ui.home.calls


@pytest.mark.parametrize("how", ["board", "unknown"])
def test_while_builds_fail_a_load_draws_the_homes_cards(ui, how):
    ui.started()
    with ui.monkeypatch.context() as broken:

        async def board_all(rd):
            if how == "unknown":
                raise LookupError("of no kind the keeper knows")
            return [], "board items are not shown: the board cannot be read"

        broken.setattr(ui.ui.Readings, "board_all", board_all)
        ui.build()
        assert ui.keeper.error
        order = upnext(ui.get("/queue").text)
        ui.home.moved()
        ui.home.queue["cards"][0]["status"] = "needs you"
        ui.home.entries = []
        r = ui.get("/queue")
        assert upnext(r.text) == order[::-1] and "queue" in ui.home.calls and not ui.waits
        assert "which way?" in r.text  # the mail as last kept
        assert "queue" in ui.home.calls and ui.get(CARD).status_code == 200 and not ui.waits
    ui.build()
    r = ui.get("/queue")
    assert "queue" not in ui.home.calls and upnext(r.text) == order[::-1]


@pytest.mark.parametrize("path", ["/queue", CARD])
def test_a_build_kept_while_the_rpc_is_answered_is_read_again(ui, path):
    ui.started()
    ui.keeper.presses += 1  # a press no build has begun after: the RPC is asked

    async def during() -> None:
        ends = ui.keeper._ends
        ui.home.moved()
        ui.keeper.stir()
        while ui.keeper._ends == ends:
            await asyncio.sleep(0.01)

    ui.home.during = during
    r = ui.get(path)
    assert drawn_rev(r.text) < ui.keeper.rev


@pytest.mark.parametrize("path", ["/queue", CARD])
def test_a_build_kept_after_the_answer_leaves_the_pages_rev_behind(ui, path):
    """…and the stream's first event says the newer one (`AO.rowsMoved`'s `from`, `test_queue_light_stream`)."""
    ui.started()
    was = drawn_rev(ui.get(path).text)
    ui.home.moved()
    ui.build()

    class Socket:
        said: list[str] = []

        async def send_text(self, line: str) -> None:
            self.said.append(line)

    ui.client.portal.call(ui.keeper.join, Socket())
    assert f'"rev": {was + 1}' in Socket.said[-1]


def test_a_rev_moved_by_another_pages_rows_still_answers_304(ui):
    ui.started()
    pages = {p: ui.get(p).text for p in ("/queue", CARD)}
    tags = {p: ui.get(p + "?part=1").headers["ETag"] for p in pages}
    for p, html in pages.items():
        assert tags[p].replace('"', "&#34;") in html  # the digest the page was drawn with
    real, seen = ui.ui.lists_reading, []

    def lists(*a):
        seen.append(1)
        return {**real(*a), "a Repo page's row": len(seen)}

    ui.monkeypatch.setattr(ui.ui, "lists_reading", lists)
    was = ui.keeper.rev
    ui.build()
    assert ui.keeper.rev > was
    for p, tag in tags.items():
        assert ui.get(p + "?part=1", headers={"If-None-Match": tag}).status_code == 304


@pytest.mark.parametrize("held", [False, True])
def test_no_page_writes_to_the_kept_reading(ui, held):
    ui.started()
    ui.home.entries.append(mail("m10", "TD-10: and this?"))
    ui.build()
    if held:
        ui.keeper.presses += 1
        ui.keeper.hold({("id", "m20")}, ui.keeper.presses)
    was = copy.deepcopy((ui.keeper._kept, ui.keeper._queue))
    for path in PAGES:
        r = ui.get(path)
        if path == "/queue":
            assert ("which way?" in r.text) is not held and "and this?" in r.text
    assert (ui.keeper._kept, ui.keeper._queue) == was


@pytest.mark.parametrize("path", ["/queue", CARD])
def test_the_view_and_the_part_are_made_off_the_loop(ui, path):
    ui.started()
    on_loop: dict[str, bool] = {}

    def spied(name):
        real = getattr(ui.ui, name)

        def run(*a, **k):
            try:
                asyncio.get_running_loop()
                on_loop[name] = True
            except RuntimeError:
                on_loop[name] = False
            return real(*a, **k)

        ui.monkeypatch.setattr(ui.ui, name, run)

    for name in ("queue_view", "attach_cards", "part_etag"):
        spied(name)
    ui.get(path)
    assert on_loop == {"queue_view": False, "attach_cards": False, "part_etag": False}


def test_before_the_first_build_the_load_takes_the_whole_road(ui, monkeypatch):
    monkeypatch.setattr(rows, "WAIT", 0.2)
    ui.gate.clear()
    r = ui.get("/queue")
    assert "queue" in ui.home.calls and drawn_rev(r.text) is None
    assert ROWS_LOADING_NOTE.split()[0] in r.text and 'data-card="s#TD-20"' not in r.text  # still loading, as before


def test_with_builds_failing_and_none_kept_the_load_takes_the_whole_road(ui, monkeypatch):
    async def board_all(rd):
        return [], "board items are not shown: the board cannot be read"

    monkeypatch.setattr(ui.ui.Readings, "board_all", board_all)
    r = ui.get("/queue")
    assert "queue" in ui.home.calls and 'data-card="s#TD-20"' in r.text and drawn_rev(r.text) is None


def test_with_no_keeper_the_load_takes_the_whole_road(ui, monkeypatch):
    monkeypatch.setattr(rows, "KEEP", False)
    r = ui.get("/queue")
    assert "queue" in ui.home.calls and 'data-card="s#TD-20"' in r.text and drawn_rev(r.text) is None
    assert "which way?" in r.text


def test_a_home_that_serves_no_queue_says_so(ui):
    ui.home.queue = None
    ui.started()
    assert "did not serve the Queue" in ui.get("/queue").text


def test_the_host_agent_down_draws_no_kept_card(ui):
    ui.started()
    ui.home.down = True
    ui.build()
    r = ui.get("/queue")
    assert "queue" in ui.home.calls and 'data-card="s#TD-20"' not in r.text
