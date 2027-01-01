"""A card that has not changed is not drawn again (design §4.5 screen 12 *The Queue's own time* item 5, TD-4846)."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta

import pytest
from jinja2 import ChoiceLoader, DictLoader
from markupsafe import Markup
from test_moved_grouped_steps import _step
from test_moved_needs import NOW as MOVED_NOW
from test_moved_needs import ONE, _moved, ledger_for_you
from test_queue import _cards
from test_queue_kept_pair import Home, Ui
from test_ui_board import item as board_item
from test_ui_board import report
from test_ui_clock_words import _prs
from test_ui_queue import NOW, mail, queue

from shiftlead.ui import cardkeep, inbox, rows
from shiftlead.ui import queue as queue_mod
from shiftlead.ui.common import part_etag, templates
from shiftlead.ui.ticket import gather_steps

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
    assert _validator(second) == _validator(first)
    # a process that keeps nothing answers with the same validator
    fresh = started(monkeypatch, tmp_path / "fresh", Home()).get(path)
    assert _validator(fresh) == _validator(first)


def _validator(answer) -> str:
    """A part's `ETag` header; a whole page's is on its lists, as `data-etag`."""
    if found := answer.headers.get("etag"):
        return found
    return re.search(r'id="queuelists" data-etag="([^"]+)"', answer.text)[1]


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
    assert "s#TD-20" in drawn and len(drawn) <= 2  # it, and the one piece checked
    assert "and this one?" in after and "and this one?" not in before


def test_a_build_draws_and_digests_nothing(monkeypatch, tmp_path, drawn):
    digested: list[object] = []
    real = cardkeep.digest
    monkeypatch.setattr(cardkeep, "digest", lambda v: (digested.append(v), real(v))[1])
    home = Home()
    ui = started(monkeypatch, tmp_path, home)
    home.queue["cards"][1]["top"]["title"] = "moved"
    ui.build()
    assert drawn == [] and digested == []
    ui.get("/queue?part=1")
    assert drawn and digested  # the load is what draws


def test_a_minute_turning_draws_no_card(monkeypatch, tmp_path, drawn):
    values: list[str] = []
    real = cardkeep.Load.piece

    def piece(self, into, name, value, draw):
        values.append(repr(value))
        real(self, into, name, value, draw)

    monkeypatch.setattr(cardkeep.Load, "piece", piece)
    ui = started(monkeypatch, tmp_path, Home())
    ui.get("/queue?part=1")
    first = list(values)
    age = inbox._age
    monkeypatch.setattr(inbox, "_age", lambda iso, now: age(iso, now + timedelta(minutes=1)))
    ui.build()
    drawn.clear()
    values.clear()
    ui.get("/queue?part=1")
    assert len(values) == len(first) and values != first  # the ages in the cards' values did move
    assert len(drawn) <= 1  # the piece checked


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
    on_done = {"needs": [_on_card(mail("k1", "TD-3: which way?", answers=["a", "b"]), "s#TD-3")]}
    items = queue_mod.attach(on_done, lambda e, sec: Markup(""), ())
    whole = queue_mod.queue_view(queue(), NOW, items)
    day = queue_mod.queue_view(queue(), NOW, items, window="4h")
    assert [c["id"] for c in day["kept"]] == ["s#TD-3"]  # a kept card among the lines
    lines, laid = whole["completed"]["lines"], day["completed"]["lines"]
    assert day["completed"]["counts"] == whole["completed"]["counts"]
    assert [(x["at"], x["wins"], x["repo"], x["find"], x["n"]) for x in laid] == [
        (x["at"], x["wins"], x["repo"], x["find"], x["n"]) for x in lines
    ]
    outside = [x for x in laid if "4h" not in x["wins"]]
    assert outside and all("age" not in x and "later" not in x for x in outside)


@pytest.mark.parametrize("what", ["a settings write", "another address"])
def test_a_load_after_either_draws_every_card_again(monkeypatch, tmp_path, drawn, what):
    ui = started(monkeypatch, tmp_path, Home())
    ui.get("/queue?part=1")
    cards = set(drawn)
    drawn.clear()
    ui.get("/queue?part=1")
    assert len(cards) > 1 and len(drawn) == 1  # the piece checked
    drawn.clear()
    headers = {}
    if what == "a settings write":
        ui.client.portal.call(ui.keeper.settings_changed)
    else:
        headers = {"host": "other.example:8000"}
    assert ui.client.get("/queue?part=1", headers=headers).status_code == 200
    assert set(drawn) >= cards


# every field a clock word is read from, in every kind of row a card draws, each drawn by the card's own renderer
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
_LEDGER = _ROWS[-1]
_VIEW = {"id": "s-a-1", "name": "grinder", "state_label": "x", "state_class": "x", "since": _AT, "age": "1m"}
_LATER = "2099-01-01T00:00:00+00:00"
_PERMISSION = {"kind": "permission", "tool_use_id": "t1", "text": "Bash: git push", "deadline": _LATER}
_ROWS += [
    *inbox.state_rows([{**_VIEW, "state": "needs-you", "pending": _PERMISSION}]),
    {
        **inbox.state_rows([{**_VIEW, "state": "limited"}])[0],
        "parts": ["resets in ", {"until": _LATER, "lead": "", "left": "2h"}, ", since ", {"since": _AT, "age": "1m"}],
    },
    {
        "row": "stuck",
        "kind": "stuck",
        "id": "stuck:1",
        "name": "grinder",
        "at": _AT,
        "age": "1m",
        "text": "stuck",
        "parts": ["for ", {"since": _AT, "age": "1m"}],
    },
    {**_LEDGER, "answered": {**_ASKED, "kind": "handed", "words": "you handed this step on", "age": "1m"}},
    {**_LEDGER, "answered": {**_ASKED, "kind": "board", "days": "1d", "board": {"key": "k", "open": True, "to": []}}},
    {
        **_MAIL,
        "kind": "ask",
        "age": "1m",
        "owes": True,
        "closed_at": _AT,
        "answer_given": "a",
        "owed_age": "1m",
        "replied_at": _AT,
        "owed_replied_age": "1m",
        "asker_state": "exited",
    },
]


_WHEN = datetime(2026, 10, 16, 20, tzinfo=UTC)
_FORK = {"number": 7, "fork": True, "checks": "green", "prechecked": False, "precheck_line": "precheck", "created": _AT}
_NOTICE = {"key": "pr-7", "job": True, "seat": "reader", "object": "pr:7", "since": _AT}
# the rows their own builders make, so an age a builder starts to give one is drawn here too
_ROWS += [
    *inbox.board_rows(report("/r/s", board_item(9, "which account? Due: 2026-09-20.", "2026-09-20", "2d"))),
    *inbox.red_pr_rows(_prs(), [], _WHEN),
    *inbox.login_pr_rows(_prs(), [], "kmaster", _WHEN),
    *inbox.fork_pr_rows({"/r/s": {"name": "s", "prs": {"open": [_FORK]}}}, [], "kmaster", _WHEN),
    *inbox.notice_rows({"/r/s": {"name": "s", "notices": [_NOTICE]}}, _WHEN),
    *inbox.state_rows(
        [
            {**_VIEW, "state": "needs-you", "pending": {"kind": "question", "text": "which?"}},
            {**_VIEW, "state": "needs-you"},
            {**_VIEW, "state": "stalled?"},
            {**_VIEW, "state": "working", "restart_blocked": {"at": _AT, "dirty": 1, "unpushed": 1}},
        ]
    ),
]


# mail: a handed entry and a director's act have macros of their own, and other mail is drawn by the section it is
# in, named here as `sec` (a row with none is under *Needs you*). A digest is about no entry, so no card draws one
_DOING = {"text": "the tests", "at": _AT}
_ASKER = {"id": "g1", "name": "g1", "state": "exited", "doing": _DOING}
_BLOCKED = {"state": "blocked", "text": "no key", "at": _AT, "replied": {"at": _AT}}
_HANDED = {**_MAIL, "kind": "ask", "holder": "g1", "holder_name": "g1"}
_NOTE = {**_MAIL, "kind": "note", "age": "1m"}
_STEER = {**_MAIL, "kind": "steer", "default": "a", "age": "1m"}
_ROWS += [
    *({**r, "sec": "waiting"} for r in inbox.handed_rows([_HANDED], {"g1": _ASKER}, _WHEN)),
    *inbox.handed_rows([{**_HANDED, "outcome": _BLOCKED}], {"g1": _ASKER}, _WHEN),
    {
        **inbox.handed_rows([_HANDED], {"g1": _ASKER}, _WHEN)[0],
        "stuck": {"text": "stuck", "parts": ["for ", {"since": _AT, "age": "1m"}]},
    },
    {**_STEER, "bound": _LATER, "left": "2h 1m", "sec": "steering"},
    {**_STEER, "orphaned": True},
    {**_NOTE, "kind": "ask", "answer_given": "a", "asker_doing": {**_DOING, "age": "1m"}, "sec": "waiting"},
    {**_NOTE, "answered": {"question": "which?", "asker": "a", "answerer": "b", "source": "s"}, "sec": "answered"},
    {
        **_NOTE,
        "outcome": {"state": "done", "text": "built", "at": _AT},
        "outcome_age": "1m",
        "was_blocked": {"text": "no", "replied": True, "replied_at": _AT, "replied_age": "1m"},
        "sec": "fyi",
    },
    {**_NOTE, "shows": "act", "sec": "fyi"},
    {**_NOTE, "shows": "act", "review": "each"},
]


def test_the_rows_below_reach_every_way_a_card_draws_mail():
    source = templates.env.loader.get_source(templates.env, "inbox_row.html")[0]
    mail_branch = source[source.index("{%- if e.handed_row %}") : source.rindex("{%- endcall %}")]
    ways = set(re.findall(r"\{\{ (\w+)\(e, section\) \}\}", mail_branch))
    assert {"handed", "director_act", "ask"} <= ways

    # each of those macros saying its name as it draws
    def says(m: re.Match[str]) -> str:
        return m[0] + (f"<i data-way={m[1]}></i>" if m[1] in ways else "")

    marked = re.sub(r"\{% macro (\w+)\(e, section\) -%\}", says, source)
    env = templates.env.overlay(loader=ChoiceLoader([DictLoader({"inbox_row.html": marked}), templates.env.loader]))
    one = env.get_template("queue_mail.html")
    reached = set()
    for row in _ROWS:
        if not row.get("row"):
            markup = one.render(e={**row, "want": "decide"}, section=row.get("sec", "needs"), own="s")
            reached |= set(re.findall(r"<i data-way=(\w+)>", markup))
    assert reached == ways


def test_the_rows_below_are_every_kind_a_card_draws():
    own = {"board", "ledger", "stuck", *queue_mod._PR_REF_ROWS}
    assert {r.get("row") for r in _ROWS} - {None} == own | set(queue_mod.HOLDER_ROWS)


def _drawn_row(row, want: str) -> bytes:
    one = templates.get_template("queue_mail.html")
    e = {**row, "want": want}
    return one.render(e=e, section=row.get("sec", "needs"), origin="http://x", board_choices=[], own="s").encode()


def _moved_word(x, key: str):
    if isinstance(x, dict):
        return {k: "9d" if k == key and v else _moved_word(v, key) for k, v in x.items()}
    if isinstance(x, list):
        return [_moved_word(v, key) for v in x]
    return x


@pytest.mark.parametrize("row", _ROWS, ids=lambda r: str(r.get("row") or r["kind"]))
@pytest.mark.parametrize("want", ["decide", "read", "answered"])
def test_each_word_left_out_of_a_digest_is_written_by_the_clock_wherever_a_card_draws_it(row, want):
    for key in cardkeep.CLOCKED:
        assert part_etag(_drawn_row(_moved_word(row, key), want)) == part_etag(_drawn_row(row, want)), key


@pytest.mark.parametrize("key", sorted(cardkeep.CLOCKED))
def test_every_word_left_out_is_drawn_by_some_row_so_the_check_above_is_of_something(key):
    assert any(
        _drawn_row(_moved_word(row, key), want) != _drawn_row(row, want)
        for row in _ROWS
        for want in ("decide", "read", "answered")
    )


def test_a_checkout_added_to_the_registry_and_a_new_day_move_the_shared_part(monkeypatch, tmp_path):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setattr(cardkeep.hosts.Host, "repos", lambda self: ["/a"])
    one = cardkeep.shared("o", [], 0)
    monkeypatch.setattr(cardkeep.hosts.Host, "repos", lambda self: ["/a", "/b"])
    assert cardkeep.shared("o", [], 0) != one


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


def _row_html(e, sec) -> Markup:
    one = templates.get_template("queue_mail.html")
    return Markup(one.render(e=e, section=sec, origin="http://x", board_choices=[], own="s", whole_folds=False))


def _on_card(row, card: str = "s#TD-20") -> dict:
    return {**row, "home": "queue", "on_card": card, "on_row": card}


def _attached(store: cardkeep.Store, row) -> str:
    """One load over `queue()` with `row` on TD-20's card: that card's markup as sent."""
    items = queue_mod.attach({"needs": [_on_card(row)]}, _row_html, ())
    view = queue_mod.queue_view(queue(), NOW, items, draw=False)
    view = queue_mod.send_window(view, "day")
    cardkeep.draw_sent(view, cardkeep.Load(store, "shared"))
    cards = [*view["in_progress"], *view["waiting"], *view["up_next"]]
    return str(next(c for c in cards if c["id"] == "s#TD-20")["markup"])


def test_a_board_answer_is_drawn_again_as_the_hosts_day_turns(drawn, caplog):
    today = datetime(2026, 10, 16, 12, tzinfo=UTC)
    # carried to another entry: the form of a board answer that says its age on the card
    line = {"key": "k", "said": "go", "to": ["s#TD-99"]}
    got = {"kind": "board", "asker": "a", "closed_at": today.date().isoformat(), "line": line}
    held = [
        {**_LEDGER, "answered": inbox._held_answered(got, [], {"a": "designer"}, today + timedelta(days=n))}
        for n in (0, 1, 2)
    ]
    # the rows' revision moves with each: `days` is no clock word of theirs
    assert not rows.same_unclocked(held[0], held[1]) and not rows.same_unclocked(held[1], held[2])
    store, markups = cardkeep.Store(), []
    for row in held:
        drawn.clear()
        markups.append(_attached(store, row))
        assert "s#TD-20" in drawn
    assert "1d ago" not in markups[0] and "1d ago" in markups[1] and "2d ago" in markups[2]
    for _ in range(6):  # each kept piece's turn to be checked
        _attached(store, held[2])
    assert "differs" not in caplog.text


def test_a_card_with_an_unseen_sessions_row_is_drawn_again_as_the_marks_age_moves(drawn):
    view = {**_VIEW, "state": "limited", "unseen": True, "unseen_age": "5s"}
    store = cardkeep.Store()
    first = _attached(store, inbox.state_rows([view])[0])
    drawn.clear()
    second = _attached(store, inbox.state_rows([{**view, "unseen_age": "6s"}])[0])
    assert "s#TD-20" in drawn
    # the mark sits on the row's head, which a ticket cuts: its age is on no Queue card, and the markup is the same
    assert "unseenmark" not in first + second and part_etag(first.encode()) == part_etag(second.encode())


def test_the_store_stays_within_its_bound_over_more_cards_than_fit():
    whole = cardkeep.Store()
    _sent(whole)
    store = cardkeep.Store(limit=whole.size // 2)
    _sent(store)
    assert 0 < len(store) < len(whole) and store.size <= store.limit
    last = next(reversed(whole._pieces))
    assert store.get(last) is not None  # the cards used last are still in it


def _priorities(reading, priority: str):
    for c in reading["cards"]:
        c["top"]["priority"] = priority
    return reading


def test_a_field_left_out_of_a_cards_value_is_caught_by_the_piece_checked(monkeypatch, caplog):
    monkeypatch.setattr(cardkeep, "CLOCKED", cardkeep.CLOCKED | {"priority"})
    store = cardkeep.Store()

    def load(priority: str) -> str:
        view = queue_mod.queue_view(_priorities(queue(), priority), NOW, draw=False)
        view = queue_mod.send_window(view, "day")
        cardkeep.draw_sent(view, cardkeep.Load(store, "shared"))
        return "".join(str(c["markup"]) for c in [*view["in_progress"], *view["up_next"]])

    load("High")
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        sent = load("Low")
    assert "differs from a fresh drawing" in caplog.text and "card " in caplog.text
    assert "p-low" in sent and len(store) == 0


def test_a_field_left_out_of_a_grouped_steps_item_is_caught_by_the_piece_checked(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(cardkeep, "CLOCKED", cardkeep.CLOCKED | {"priority", "pri"})
    root, repo = _moved(tmp_path, _step(1), _step(2), _step(3))
    repos = {root: repo}
    store = cardkeep.Store()

    def load(priority: str) -> str:
        for e in repo["ledger"]["entries"]:
            e["priority"] = priority
        reading = _cards(repos, [])
        lf = ledger_for_you(repos, [], {}, now=MOVED_NOW)
        later = queue_mod.split_later(lf, [], queue_mod.card_index(reading), entries=lf.get("entries"))[2]
        render = lambda e, sec: Markup(ONE.render(e=e, section=sec, board_choices={}, own="m", whole_folds=False))  # noqa: E731
        items = queue_mod.attach({}, render, later)
        view = gather_steps(queue_mod.queue_view(reading, MOVED_NOW, items, draw=False))
        view = queue_mod.send_window(view, "day")
        cardkeep.draw_sent(view, cardkeep.Load(store, "shared"))
        (box,) = [d for d in view["kept_drawn"] if "steps" in d]
        return "".join(str(x["markup"]) for x in box["steps"]["lines"])

    load("high")
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        sent = load("low")
    assert "differs from a fresh drawing" in caplog.text and ", item " in caplog.text
    assert "p-low" in sent and len(store) == 0
