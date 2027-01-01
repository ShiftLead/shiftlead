"""A card that has not changed is not drawn again (design §4.5 screen 12 *The Queue's own time* item 5, TD-4846)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
from markupsafe import Markup
from test_queue_kept_pair import Home, Ui
from test_ui_queue import NOW, mail, queue

from shiftlead.ui import cardkeep
from shiftlead.ui import queue as queue_mod

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

PATHS = [
    "/queue?part=1",
    "/queue",
    "/queue?part=1&win=month",
    "/queue?part=1&filter=needs-you",
    "/queue?part=1&team=s",
    "/queue?part=1&find=TD-20",
    "/queue?part=1&open=up_next",
]


@pytest.fixture
def drawn(monkeypatch) -> list[str]:
    """The id of each card drawn from its value."""
    seen: list[str] = []
    real_open, real_side = queue_mod._finish_open, queue_mod._finish_side

    def opened(value):
        seen.append(value["card"]["id"])
        return real_open(value)

    def sided(value):
        seen.append(value["card"]["id"])
        return real_side(value)

    monkeypatch.setattr(queue_mod, "_finish_open", opened)
    monkeypatch.setattr(queue_mod, "_SIDE_DRAWING", queue_mod.CardDrawing(queue_mod._side_value, sided))
    return seen


_OPEN: list[Ui] = []


@pytest.fixture(autouse=True)
def closing():
    yield
    while _OPEN:
        _OPEN.pop().client.__exit__(None, None, None)


def started(monkeypatch, tmp_path, home: Home) -> Ui:
    ui = Ui(monkeypatch, tmp_path, home)
    ui.client.__enter__()
    _OPEN.append(ui)
    ui.started()
    return ui


@pytest.mark.parametrize("path", PATHS)
def test_a_second_load_draws_only_the_piece_checked_and_answers_the_same(monkeypatch, tmp_path, drawn, path):
    ui = started(monkeypatch, tmp_path, Home())
    first = ui.get(path)
    cards = len(drawn)
    drawn.clear()
    second = ui.get(path)
    assert second.status_code == 200 and len(drawn) == min(cards, 1)
    assert second.headers.get("etag") == first.headers.get("etag")
    if "part=1" in path:
        # a process that keeps nothing answers with the same validator
        fresh = started(monkeypatch, tmp_path / "fresh", Home()).get(path)
        assert fresh.headers["etag"] == first.headers["etag"]


def test_after_a_build_that_changes_one_card_that_card_alone_is_drawn(monkeypatch, tmp_path, drawn):
    home = Home()
    ui = started(monkeypatch, tmp_path, home)
    ui.get("/queue?part=1")
    top = home.queue["cards"][1]["top"]
    top["title"] = "A title changed at the home"
    ui.build()
    drawn.clear()
    got = ui.get("/queue?part=1")
    changed = str(home.queue["cards"][1]["id"])
    assert changed in drawn and len(drawn) <= 2  # it, and the one piece checked
    assert "A title changed at the home" in got.text
    fresh = started(monkeypatch, tmp_path / "fresh", home).get("/queue?part=1")
    assert fresh.headers["etag"] == got.headers["etag"]


def test_a_card_a_question_is_asked_on_is_drawn_again(monkeypatch, tmp_path, drawn):
    home = Home()
    ui = started(monkeypatch, tmp_path, home)
    before = ui.get("/queue?part=1").text
    home.entries.append(mail("m21", "TD-20: and this one?", answers=["c", "d"]))
    ui.build()
    drawn.clear()
    after = ui.get("/queue?part=1").text
    assert "s#TD-20" in drawn and "and this one?" in after and "and this one?" not in before


def test_the_shared_part_of_a_digest_moves_with_each_thing_every_card_is_drawn_with(monkeypatch, tmp_path):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    base = cardkeep.shared("http://a", [{"label": "s"}], 1)
    assert cardkeep.shared("http://a", [{"label": "s"}], 1) == base
    assert cardkeep.shared("http://b", [{"label": "s"}], 1) != base
    assert cardkeep.shared("http://a", [{"label": "t"}], 1) != base
    assert cardkeep.shared("http://a", [{"label": "s"}], 2) != base

    class Tomorrow(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2099, 1, 2, 12, tzinfo=UTC)

    monkeypatch.setattr(cardkeep, "datetime", Tomorrow)
    assert cardkeep.shared("http://a", [{"label": "s"}], 1) != base
    monkeypatch.undo()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setattr(cardkeep.entryid, "named_repos", lambda: {"s": {"prefixes": ["SX"]}})
    assert cardkeep.shared("http://a", [{"label": "s"}], 1) != base
    monkeypatch.setattr(cardkeep.entryid, "named_repos", dict)
    monkeypatch.setattr(cardkeep.hosts.Host, "repos", lambda self: ["/somewhere/new"])
    assert cardkeep.shared("http://a", [{"label": "s"}], 1) != base


def test_a_ticking_word_moves_no_digest_and_any_other_moves_it():
    value = {"rows": [{"age": "3m", "left": "2h", "unseen_age": "5s", "days": "1d"}]}
    ticked = {"rows": [{"age": "4m", "left": "1h", "unseen_age": "5s", "days": "1d"}]}
    assert cardkeep.digest(value) == cardkeep.digest(ticked)
    for key, new in (("unseen_age", "6s"), ("days", "2d"), ("age", "")):  # there or not is no ticking word
        assert cardkeep.digest(value) != cardkeep.digest({"rows": [{**value["rows"][0], key: new}]})


def _load(store: cardkeep.Store, value, text: str, into: dict) -> cardkeep.Load:
    load = cardkeep.Load(store, "shared")
    load.piece(into, "card s#TD-1, item m1", value, lambda: Markup(text))
    load.check()
    return load


def test_a_kept_piece_that_differs_is_sent_fresh_and_everything_kept_is_dropped(caplog):
    store = cardkeep.Store()
    _load(store, {"v": 1}, "<p>old</p>", {})
    _load(store, {"v": 2}, "<p>other</p>", {})
    into: dict = {}
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        _load(store, {"v": 1}, "<p>new</p>", into)
    assert into["markup"] == "<p>new</p>" and len(store) == 0 and "card s#TD-1, item m1" in caplog.text


def test_a_difference_in_a_clock_word_alone_keeps_the_piece():
    store = cardkeep.Store()
    word = '<span class="age" data-since="2026-01-01T00:00:00+00:00">{}</span>'
    _load(store, {"v": 1}, word.format("1m"), {})
    into: dict = {}
    _load(store, {"v": 1}, word.format("9m"), into)
    assert into["markup"] == word.format("1m") and len(store) == 1


def test_the_piece_checked_is_the_one_checked_longest_ago():
    store, checked = cardkeep.Store(), []
    for n in (1, 2, 3):
        _load(store, {"v": n}, str(n), {})

    def load() -> None:
        one = cardkeep.Load(store, "shared")
        for n in (1, 2, 3):
            one.piece({}, str(n), {"v": n}, lambda n=n: (checked.append(n), Markup(str(n)))[1])
        one.check()

    for _ in range(4):
        load()
    assert checked == [1, 2, 3, 1]


def test_the_store_stays_within_its_bound_and_keeps_the_last_used():
    store = cardkeep.Store(limit=30)
    for key in "abc":
        store.put(key, Markup(key * 10))
    assert store.get("a")
    store.put("d", Markup("d" * 10))
    assert store.size == 30 and store.get("b") is None and store.get("a") and store.get("d")
    store.put("e", Markup("e" * 31))  # larger than the store: not kept, and nothing is lost for it
    assert store.size == 30 and store.get("e") is None


def test_lines_outside_the_window_are_counted_ordered_and_found_but_not_laid():
    whole = queue_mod.queue_view(queue(), NOW)
    day = queue_mod.queue_view(queue(), NOW, window="4h")
    lines, laid = whole["completed"]["lines"], day["completed"]["lines"]
    assert day["completed"]["counts"] == whole["completed"]["counts"]
    assert [(x["at"], x["wins"], x["repo"], x["find"], x["n"]) for x in laid] == [
        (x["at"], x["wins"], x["repo"], x["find"], x["n"]) for x in lines
    ]
    outside = [x for x in laid if "4h" not in x["wins"]]
    assert outside and all("age" not in x and "later" not in x for x in outside)


# every field a clock word is read from, in the row kinds a card draws, each drawn by the card's own renderer
_AT = "2026-10-16T19:00:00+00:00"
_MAIL = {"id": "m1", "from": "s-a-1", "from_name": "grinder", "at": _AT, "text": "TD-20: which way?", "on_row": ""}
_ASKED = {"mid": "m1", "asker": "a", "name": "designer", "kind": "ask", "words": "you answered", "at": _AT}
_ROWS = [
    {**_MAIL, "kind": "ask", "answers": ["a", "b"], "age": "1m"},
    {**_MAIL, "kind": "steer", "default": "a", "bound": "2099-01-01T00:00:00+00:00", "age": "1m", "left": "2h 1m"},
    {**_MAIL, "kind": "note", "age": "1m"},
    {
        **_MAIL,
        "kind": "ask",
        "age": "1m",
        "closed_at": _AT,
        "answer_given": "a",
        "owed_age": "1m",
        "owed_replied_age": "1m",
        "replied_at": _AT,
        "outcome": {"state": "blocked", "text": "no", "at": _AT, "replied": {"at": _AT}},
        "outcome_age": "1m",
        "replied_age": "1m",
    },
    {
        "row": "ledger",
        "row_id": "ledger:s:TD-20",
        "id": "TD-20",
        "name": "s",
        "kind": "ledger · your decision",
        "on_row": "s#TD-20",
        "text": "which?",
        "answers": ["a"],
        "answered": {**_ASKED, "age": "1m", "outcome": {"state": "blocked", "text": "no", "replied": True}},
    },
]


@pytest.mark.parametrize("row", _ROWS, ids=lambda r: str(r.get("row") or r["kind"]))
@pytest.mark.parametrize("want", ["decide", "read", "answered"])
def test_each_word_left_out_of_a_digest_is_written_by_the_clock_wherever_a_card_draws_it(monkeypatch, row, want):
    from shiftlead.ui import app as ui
    from shiftlead.ui.common import part_etag

    one = ui.templates.get_template("queue_mail.html")

    def draw(e) -> bytes:
        return one.render(e={**e, "want": want}, section="needs", origin="http://x", board_choices=[], own="s").encode()

    def moved(x, key: str):
        if isinstance(x, dict):
            return {k: "9d" if k == key and v else moved(v, key) for k, v in x.items()}
        return x

    for key in cardkeep.CLOCKED:
        assert part_etag(draw(moved(row, key))) == part_etag(draw(row)), key


def test_a_checkout_added_to_the_registry_and_a_new_day_move_the_shared_part(monkeypatch, tmp_path):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setattr(cardkeep.hosts.Host, "repos", lambda self: ["/a"])
    one = cardkeep.shared("o", [], 0)
    monkeypatch.setattr(cardkeep.hosts.Host, "repos", lambda self: ["/a", "/b"])
    assert cardkeep.shared("o", [], 0) != one


def test_the_page_runs_its_tick_as_the_queue_opens_and_as_a_re_reads_lists_are_put_in():
    from pathlib import Path

    js = (Path(cardkeep.__file__).parent / "static" / "app.js").read_text()
    queue_js = js[js.index("AO.queue = function") :]
    assert queue_js.count("tickClock();") == 2
    assert queue_js.index("lists.innerHTML = readingHtml;") < queue_js.index("tickClock();")


def _sent(store: cardkeep.Store, fleet=(), find: str = "", now: datetime = NOW, holder=None) -> None:
    """One load's sent cards over `queue()`, by the page's own steps."""
    reading = queue()
    if holder:
        reading["cards"][1]["top"]["holder"] = holder
    view = queue_mod.queue_view(reading, now, fleet=list(fleet), draw=False)
    picks = queue_mod.queue_picks({"find": find})
    view = queue_mod.send_window(queue_mod.apply_picks(view, picks, {}), "day")
    cardkeep.draw_sent(view, cardkeep.Load(store, "shared"))


def _session(**fields) -> dict:
    claim = [{"ref": "TD-20", "status": "claimed"}]
    return {"id": "s-w-1", "name": "w", "repo": "/x/s", "state": "working", "progress": claim, **fields}


@pytest.mark.parametrize(
    "change",
    [
        {"fleet": [_session(unattended=True)]},  # a session's claim on a card's entry
        {"fleet": [_session(unattended=False)]},  # the person's own session on it
        {"find": "no-card-holds-this"},  # a pick that marks a card off
    ],
    ids=["claim", "own", "pick"],
)
def test_each_of_these_changed_alone_draws_the_card_it_is_on_again(drawn, change):
    store = cardkeep.Store()
    _sent(store)
    drawn.clear()
    _sent(store)
    assert len(drawn) == 1  # the piece checked
    drawn.clear()
    _sent(store, **change)
    assert "s#TD-20" in drawn


def test_a_holders_limit_passing_draws_its_card_again(drawn):
    store, later = cardkeep.Store(), NOW.replace(year=NOW.year + 1)
    reset = NOW.replace(hour=23).isoformat()
    holder = {"id": "s-w-1", "name": "w", "state": "limited", "limited_reset": reset}
    assert queue_mod.limit_words(holder, NOW) != queue_mod.limit_words(holder, later)
    _sent(store, holder=holder)
    _sent(store, holder=holder)
    drawn.clear()
    _sent(store, holder=holder, now=later)
    assert "s#TD-20" in drawn
