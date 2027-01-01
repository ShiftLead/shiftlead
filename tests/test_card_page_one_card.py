"""A card's page works out only the card it shows (design §4.5 *The card page's own time*, TD-4786): one card of the
reading is shaped, another is looked for only where one is asked about, the boards are read once and off the UI's
loop, and the top bar's chips are made beside the view. Where the rows are kept the boards are theirs, and no load
reads them (TD-4819)."""

from __future__ import annotations

import asyncio
import copy
import re
import time
from datetime import datetime
from urllib.parse import quote

import pytest
from test_queue_kept_pair import Home, Ui, steps
from test_ui_queue import NOW, at, card, done_entry, mail, queue, row

from shiftlead.ui import queue as queue_mod
from shiftlead.ui import rows

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]


def seeded(repo2: bool = False) -> dict:
    """The page's fixture plus an open card in each group, one in no group, and a padded id."""
    q = queue(repo2)
    q["cards"] += [
        card(row("s", "TD-040", "waits on a thing", state="waiting"), group="waiting", place=1),
        card(row("s", "TD-50", "in no group"), group=""),
    ]
    q["completed"].append(
        {"id": "s#TD-007", "ids": ["s#TD-007"], "titles": {}, "closed": "2026-10-16", "pr": 16, "at": at(2),
         "entries": [done_entry("TD-007", "padded", at(2), 16, "done.")]}
    )  # fmt: skip
    return q


def items() -> list[dict]:
    """A need on an open card, on a completed one (a kept card), on a completed one past the month, on a loose ref."""
    return [
        mail("m1", "which one?", about="TD-21"),
        mail("m2", "merge #13?", about="TD-3"),
        mail("m3", "still wanted?", about="TD-6"),
        mail("m4", "is other#TD-9 done?"),
        mail("m5", "and db?", about="other#TD-8"),
    ]


CARD_IDS = [
    "s#TD-10", "s#TD-20", "s#TD-30", "s#TD-040", "s#TD-40", "s#TD-50", "s#TD-1", "s#TD-001", "s#TD-3", "s#TD-4",
    "s#TD-6", "s#TD-007", "s#TD-7", "loose:other#TD-009", "loose:other#TD-9", "loose:other#TD-8", "db#TD-5",
]  # fmt: skip
NO_CARD = ["s#TD-21", "s#TD-9", "s#TD-2", "s#TD-999", "loose:other#TD-77"]
ASKS = ["", "row=s%23TD-21", "item=m1", "item=m2", "item=m3", "item=m4", "row=s%23TD-9", "row=s%23TD-2",
        "row=other%23TD-9", "row=s%23TD-3&item=nope", "item=m1&row=s%23TD-9"]  # fmt: skip
UNITS = ["r:s#TD-21", "r:s#TD-9", "r:s#TD-2", "r:other#TD-9", "r:s#TD-404", "m:m1", "m:m2", "m:m3", "m:m4",
         "m:nope", "x"]  # fmt: skip


def url(cid: str, part: bool = True, q: str = "") -> str:
    tail = "&".join(x for x in ("part=1" if part else "", q) if x)
    return f"/card/{quote(cid, safe='')}" + (f"?{tail}" if tail else "")


def units(keys: list[str]) -> str:
    return "&".join("u=" + quote(k, safe="") for k in keys)


def frozen(u: Ui) -> Ui:
    """The page's clock at the fixture's, so the month's window holds whenever the suite runs."""

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz else NOW.replace(tzinfo=None)

    u.monkeypatch.setattr(u.ui, "datetime", Frozen)
    return u


def home(repo2: bool = False) -> Home:
    h = Home()
    h.queue, h.entries = seeded(repo2), items()
    return h


@pytest.fixture
def ui(monkeypatch, tmp_path, request):
    u = frozen(Ui(monkeypatch, tmp_path, home(getattr(request, "param", False))))
    with u.client:
        u.started()
        yield u
        u.gate.set()


@pytest.mark.parametrize("ui", [False, True], indirect=True, ids=["one repo", "two repos"])
def test_the_one_card_draws_as_it_does_among_them_all(ui, monkeypatch):
    """Every address answers the same bytes with only its card shaped as with every card shaped."""
    paths = [url(c, part) for c in CARD_IDS for part in (False, True)]
    paths += [url(c, True, a) for c in NO_CARD + ["s#TD-20"] for a in ASKS]
    paths += [url(c, True, units(UNITS)) for c in CARD_IDS + NO_CARD]

    def text(path: str) -> str:  # less the instant each page was asked for (TD-4774)
        return re.sub(r' data-asked="[^"]*"', "", ui.get(path).text)

    narrow = {p: text(p) for p in paths}
    monkeypatch.setattr(ui.ui, "card_page_ids", lambda *a: None)  # every card shaped
    assert narrow == {p: text(p) for p in paths}
    for group in ("in_progress", "waiting", "up_next", "kept", "loose", "completed"):
        assert any(f'data-group="{group}"' in t for t in narrow.values()), group
    assert any('data-goto="/card/' in t for t in narrow.values())


def test_where_another_card_draws_what_is_asked(ui):
    def goto(cid: str, q: str) -> str:
        return ui.get(url(cid, True, q)).text.partition('data-goto="')[2].partition('"')[0]

    assert goto("s#TD-999", "item=m1") == "/card/s%23TD-20?item=m1"
    assert goto("s#TD-999", "item=m2") == "/card/s%23TD-3?item=m2"  # on a kept card
    assert goto("s#TD-999", "item=m3") == "/card/s%23TD-6?item=m3"  # kept past the window
    assert goto("s#TD-999", "row=other%23TD-9") == "/card/loose%3Aother%23TD-009?row=other%23TD-9"
    assert goto("s#TD-999", "row=s%23TD-9") == "/card/s%23TD-10?row=s%23TD-9"
    part = ui.get(url("s#TD-20", True, units(UNITS))).text
    assert "&#34;m:m2&#34;: &#34;s#TD-3&#34;" in part and "&#34;r:s#TD-9&#34;: &#34;s#TD-10&#34;" in part
    assert "m:m1" not in part and "r:s#TD-21" not in part  # its own card holds them


class Spy:
    """The calls of `names` on `shiftlead.ui.queue`, each by the id it was made for."""

    def __init__(self, monkeypatch) -> None:
        self.open, self.kept, self.loose, self.lines, self.index, self.views = [], [], [], 0, 0, 0
        real = {n: getattr(queue_mod, n) for n in ("_open_card", "_kept_card", "_loose_card", "_line_find")}
        index = queue_mod.card_index

        def opened(k, *a):
            self.open.append(k.card["id"])
            return real["_open_card"](k, *a)

        def kept(c, *a):
            got = real["_kept_card"](c, *a)
            if got:
                self.kept.append(c["id"])
            return got

        def loose(cid, *a):
            self.loose.append(cid)
            return real["_loose_card"](cid, *a)

        def line(rows_):
            self.lines += 1
            return real["_line_find"](rows_)

        def indexed(q):
            self.index += 1
            return index(q)

        for name, fn in (("_open_card", opened), ("_kept_card", kept), ("_loose_card", loose), ("_line_find", line)):
            monkeypatch.setattr(queue_mod, name, fn)
        monkeypatch.setattr(queue_mod, "card_index", indexed)

    def shaped(self) -> tuple[list, list, list, int]:
        return self.open, self.kept, self.loose, self.lines


@pytest.mark.parametrize(
    ("cid", "shaped"),
    [
        ("s#TD-20", (["s#TD-20"], [], [], 0)),
        ("s#TD-1", ([], [], [], 1)),
        # a kept card's completed line is made with the reading's half, which knows no mail (TD-4824), and not drawn
        ("s#TD-3", ([], ["s#TD-3"], [], 1)),
        ("loose:other#TD-9", ([], [], ["loose:other#TD-009"], 0)),
    ],
)
def test_only_the_card_asked_for_is_shaped(ui, monkeypatch, cid, shaped):
    spy = Spy(monkeypatch)
    ui.get(url(cid))
    assert spy.shaped() == shaped and spy.index == 0


def test_a_re_read_whose_units_the_card_holds_looks_for_nothing(ui, monkeypatch):
    spy = Spy(monkeypatch)
    ui.get(url("s#TD-20", True, units(["r:s#TD-20", "r:s#TD-21", "m:m1"])))
    assert spy.shaped() == (["s#TD-20"], [], [], 0) and spy.index == 0


def test_however_many_units_left_one_index_and_one_more_view(ui, monkeypatch):
    spy = Spy(monkeypatch)
    ui.get(url("s#TD-20", True, units(UNITS)))
    assert spy.index == 1
    assert sorted(spy.open) == ["s#TD-20"] and len(spy.kept) == len(set(spy.kept))


class Boards:
    """Each read of the boards a page made, and whether it was made on the UI's loop."""

    def __init__(self, ui: Ui) -> None:
        self.on_loop: list[bool] = []
        real = ui.ui.board_choices

        def read(*a, **k):
            try:
                asyncio.get_running_loop()
                self.on_loop.append(True)
            except RuntimeError:
                self.on_loop.append(False)
            return real(*a, **k)

        ui.monkeypatch.setattr(ui.ui, "board_choices", read)


@pytest.mark.parametrize("path", [url("s#TD-20", False), url("s#TD-20"), "/queue", "/queue?part=1"])
def test_a_load_with_the_rows_kept_reads_no_board(ui, path):
    ui.gate.clear()  # a build reads them: none during the load
    boards = Boards(ui)
    assert ui.get(path).status_code == 200
    assert boards.on_loop == []


def test_the_dialog_offers_the_kept_rows_boards(monkeypatch, tmp_path):
    offered = [{"label": "one", "root": "/r/one", "board": "/r/one/board.md"}]
    monkeypatch.setattr("shiftlead.ui.inbox._board_choices", lambda roots: list(offered))
    u = frozen(Ui(monkeypatch, tmp_path, home()))
    with u.client:
        u.started()
        offered.append({"label": "two", "root": "/r/two", "board": "/r/two/board.md"})
        assert "/r/two/board.md" not in u.get(url("s#TD-20", False)).text  # registered since the build
        u.build()
        page = u.get(url("s#TD-20", False)).text
        assert "/r/one/board.md" in page and "/r/two/board.md" in page


@pytest.mark.parametrize("road", ["no keeper", "home down"])
def test_the_boards_are_read_once_and_off_the_loop(monkeypatch, tmp_path, road):
    if road == "no keeper":
        monkeypatch.setattr(rows, "KEEP", False)
    u = frozen(Ui(monkeypatch, tmp_path, home()))
    with u.client:
        if road == "home down":
            u.started()
        if road == "home down":
            u.home.down = True
            u.build()
        boards = Boards(u)
        assert 'id="boardadd"' in u.get(url("s#TD-20", False)).text
        assert boards.on_loop == [False]
        boards.on_loop.clear()
        u.get(url("s#TD-20"))
        assert boards.on_loop in ([], [False])


@pytest.mark.parametrize("path", [url("s#TD-20", False), "/queue"])
def test_the_chips_are_made_beside_the_view(ui, path):
    spans: dict[str, tuple[float, float]] = {}
    view = ui.ui.queue_view

    def slow_view(*a, **k):
        t = time.monotonic()
        time.sleep(0.2)
        got = view(*a, **k)
        spans.setdefault("view", (t, time.monotonic()))
        return got

    async def slow_chip(*a, **k):
        t = time.monotonic()
        await asyncio.sleep(0.2)
        spans["chip"] = (t, time.monotonic())
        return None

    ui.monkeypatch.setattr(ui.ui, "queue_view", slow_view)
    ui.monkeypatch.setattr(ui.ui, "chip_build", slow_chip)
    r = ui.get(path)
    assert "chips" in steps(r) and "view" in steps(r)
    assert max(spans["view"][0], spans["chip"][0]) < min(spans["view"][1], spans["chip"][1])


@pytest.mark.parametrize("path", [url("s#TD-20", False), "/queue"])
def test_a_chip_that_fails_leaves_the_page_without_it(ui, path):
    none = '<span class="mono hidden" id="buildchip">'
    assert none not in ui.get(path).text

    def boom(*a, **k):
        raise RuntimeError("no git")

    ui.monkeypatch.setattr(ui.ui, "build_chip", boom)
    r = ui.get(path)
    assert none in r.text and "chips" in steps(r)


def test_no_load_writes_to_the_kept_reading(ui):
    was = copy.deepcopy((ui.keeper._kept, ui.keeper._queue))
    for cid in CARD_IDS + NO_CARD:
        ui.get(url(cid, False))
        ui.get(url(cid, True, "item=m1&" + units(UNITS)))
    assert (ui.keeper._kept, ui.keeper._queue) == was
