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
from functools import cached_property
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
    for c in q["cards"]:
        c["start"] = c["id"]  # its items draw a Start session, or a question's **Tell me more**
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
        "row=other%23TD-9", "row=s%23TD-3&item=nope", "item=m1&row=s%23TD-9", "item=m6",
        "item=board%3A%2Fr%2Fs%3Aboard%3Afeed0001", "item=ledger%3As%3ATD-040"]  # fmt: skip
UNITS = ["r:s#TD-21", "r:s#TD-9", "r:s#TD-2", "r:other#TD-9", "r:s#TD-404", "m:m1", "m:m2", "m:m3", "m:m4",
         "m:m6", "m:board:/r/s:board:feed0001", "m:ledger:s:TD-040", "m:nope", "x"]  # fmt: skip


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


TODAY = NOW.date().isoformat()


def ledger() -> dict:
    """Repo `s`'s reading: TD-10, TD-30 and TD-040 ask the person (TD-040's item's button is **Tell me more**), and one
    board line on TD-20's card that covers TD-30's question, on another card, and names that row."""
    asks = {"owner": "grinder", "for_page": "for-you", "blocked_by": ["decision (paul)"], "priority": "medium"}
    entries = [{"id": i, "title": f"entry {i}", **asks} for i in ("TD-10", "TD-30", "TD-040")]
    line = {"at": 3, "text": "decide — **Which way?** Context: TD-20, TD-30. Due: 2026-10-16.",
            "context": "TD-20", "kind": "decide", "decided": None, "due": TODAY, "answers": ["a", "b"],
            "refs": ["TD-20", "TD-30"], "parts": ["TD-30"], "key": "board:feed0001",
            "overdue_days": 0, "due_tag": "due today"}  # fmt: skip
    board = {"root": "/r/s", "board": "/r/s/docs/user_attention.md", "items": [line]}
    return {"/r/s": {"name": "s", "root": "/r/s", "ledger": {"path": "docs/ledger", "entries": entries},
                     "boards": {"today": TODAY, "boards": [board]}}}  # fmt: skip


def outcome() -> dict:
    """A `blocked` outcome of TD-10's answered question: its Lift is on the entry's own row, not on the outcome's."""
    return mail("m6", "could not do it", about="s#TD-10", closed_reason="replied", closed_at=at(2), answer_given="yes",
                outcome={"state": "blocked", "text": "red", "at": at(1)})  # fmt: skip


class Seeded(Home):
    """The pair's home, serving the repo reading too."""

    def client(self):
        base, home_ = super().client(), self

        class Client(base):
            async def call(self, method, **kw):
                if method == "repos":
                    home_.calls.append(method)
                    return copy.deepcopy(home_.repos)
                return await super().call(method, **kw)

        return Client


def home(repo2: bool = False) -> Home:
    h = Seeded()
    h.queue, h.entries, h.repos = seeded(repo2), [*items(), outcome()], ledger()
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
    monkeypatch.setattr(ui.ui, "card_page_ids", lambda *a: None)  # every row attached, every card shaped
    assert narrow == {p: text(p) for p in paths}
    # the seed's rows that decide about one another: a line standing for another card's question and naming its row,
    # a blocked outcome with its Lift on the entry's row, and a question whose button is **Tell me more**
    line, other = narrow[url("s#TD-20")], narrow[url("s#TD-30")]
    assert "Which way?" in line and "entry TD-30" not in other and "mentioned in" in other
    lift = narrow[url("s#TD-10")]
    assert "could not do it" in lift and ">Lift the hold</button>" in lift
    assert "Tell me more" in narrow[url("s#TD-040")]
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
    # the card's own, and each open card a unit names besides, each shaped once
    assert sorted(spy.open) == ["s#TD-040", "s#TD-10", "s#TD-20"] and len(spy.kept) == len(set(spy.kept))


def attached(monkeypatch) -> list[str]:
    """The card of each row made an item, as `attach` makes them."""
    made: list[str] = []
    put = queue_mod._Attaching.put

    def counted(at, e, *a):
        made.append(str(e.get("on_card") or ""))
        return put(at, e, *a)

    monkeypatch.setattr(queue_mod._Attaching, "put", counted)
    return made


@pytest.mark.parametrize(
    ("cid", "cards"),
    [
        ("s#TD-20", {"s#TD-20"}),
        ("s#TD-10", {"s#TD-10"}),
        ("s#TD-007", set()),  # a completed card with no item: nothing is made
        ("loose:other#TD-9", {"loose:other#TD-009"}),
        ("s#TD-999", set()),
    ],
)
def test_a_cards_page_makes_the_items_of_the_cards_its_id_can_name_alone(ui, monkeypatch, cid, cards):
    made = attached(monkeypatch)
    ui.get(url(cid))
    assert set(made) == cards


@pytest.mark.parametrize(
    ("q", "cards"),
    [
        ("item=m1", {"s#TD-20"}),
        ("item=m2", {"s#TD-3"}),
        (units(["m:m3", "r:s#TD-9"]), {"s#TD-6"}),  # the row's card is read from the reading: no item of it is made
        (units(["r:other#TD-9"]), {"loose:other#TD-009"}),
    ],
)
def test_another_card_is_attached_only_for_the_items_asked_about(ui, monkeypatch, q, cards):
    made = attached(monkeypatch)
    ui.get(url("s#TD-999", True, q))
    assert set(made) == cards


def test_a_re_read_whose_units_the_card_holds_makes_no_index_of_the_rows(ui, monkeypatch):
    spy = Spy(monkeypatch)
    made, indexed = attached(monkeypatch), []
    real = queue_mod.CardPageElsewhere._items.func
    monkeypatch.setattr(queue_mod.CardPageElsewhere, "_items", property(lambda e: indexed.append(1) or real(e)))
    ui.get(url("s#TD-20", True, units(["r:s#TD-20", "r:s#TD-21", "m:m1", "m:board:/r/s:board:feed0001"])))
    assert set(made) == {"s#TD-20"} and not indexed and spy.index == 0
    ui.get(url("s#TD-20", True, units(["m:m2"])))
    assert indexed and set(made) == {"s#TD-20", "s#TD-3"}


@pytest.mark.parametrize(
    ("cid", "listed"),
    [("s#TD-040", 1), ("s#TD-20", 1), ("s#TD-10", 0), ("s#TD-30", 0), ("s#TD-6", 0), ("s#TD-999", 0)],
)
def test_the_open_entries_are_listed_once_and_only_where_an_item_asks(ui, monkeypatch, cid, listed):
    """TD-040 holds a ledger question and TD-20 a board line's; the others' cards hold mail and outcomes alone."""
    got: list[int] = []
    real = ui.ui.OpenEntries._ids.func

    def ids(self):
        got.append(1)
        return real(self)

    prop = cached_property(ids)
    prop.__set_name__(ui.ui.OpenEntries, "_ids")
    monkeypatch.setattr(ui.ui.OpenEntries, "_ids", prop)
    ui.get(url(cid))
    assert len(got) == listed


def test_an_id_is_spelled_only_where_its_number_is_the_asked_ones(monkeypatch):
    spelled: list[str] = []
    real = queue_mod._spelled
    monkeypatch.setattr(queue_mod, "_spelled", lambda c: spelled.append(c) or real(c))
    q = {"cards": [{"id": i, "top": {"qid": i}} for i in ("s#TD-7", "s#TD-17", "s#TD-70", "s#TD-007")], "completed": []}
    assert queue_mod.card_page_ids(q, (), "s#TD-007") == {"s#TD-7", "s#TD-007"}
    assert "s#TD-17" not in spelled and "s#TD-70" not in spelled
    loose = ["loose:o#TD-9", "loose:o#TD-19", "loose:o#TD-009", "s#TD-9"]
    assert queue_mod.card_page_ids(q, loose, "loose:o#TD-9") == {"loose:o#TD-9", "loose:o#TD-009"}
    assert queue_mod.card_page_ids(q, (), "nothing") == set()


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
        # with the host agent down the kept rows stand, and the boards their build offers with them: no read at all
        # (§4.5d *Drawn whatever else fails*, TD-3902)
        assert boards.on_loop == ([] if road == "home down" else [False])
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
    none = '<span class="mono reading hidden" id="buildchip">'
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
