"""TD-3497 (design §4.5 screen 12 *The grouped steps*, §4.5a *Queue page, Recently completed*): a repo's finished
entries that each wait for one `act` board line are one box, from three up, each line still a card of its own; its
**Start session** opens one session with every listed line."""

from __future__ import annotations

from typing import Any

import pytest
from test_queue import TODAY
from test_ui_inbox_ledger import MANAGER, _start_world

from sessionorc import board, workorders
from shiftlead.ui.app import _no_line
from shiftlead.ui.ticket import kept_drawn, step_of

pytestmark = pytest.mark.unit


def _card(n: int, *, kind: str = "act", priority: str = "medium", closed: str = "", extra: int = 0, **wants: Any):
    cid = f"s#TD-{n}"
    item = {"item": f"board:{n:08x}", "board_kind": kind, "html": ""}
    do = [item, *({"item": f"m-{k}", "board_kind": "", "html": ""} for k in range(extra))]
    w = {"decide": [], "do": do, "read": {}, "with_you": [], "answered": [], **wants}
    top = {"qid": cid, "repo": "s", "id": f"TD-{n}", "priority": priority}
    return {"id": cid, "group": "kept", "closed": closed or f"{TODAY}T{n:02d}:00", "top": top, "wants": w}


def test_two_such_cards_stay_apart_and_three_are_one():
    two = [_card(1), _card(2)]
    assert kept_drawn(two) == [{"card": two[0]}, {"card": two[1]}]
    (one,) = kept_drawn([*two, _card(3)])
    assert one["steps"]["n"] == 3 and one["steps"]["repo"] == "s" and one["steps"]["ref"] == "TD-1"


def test_a_card_that_gains_an_item_leaves_and_one_whose_step_is_not_an_act_line_never_joins():
    cards = [_card(1), _card(2), _card(3, extra=1), _card(4)]
    steps, *rest = kept_drawn(cards)
    assert [x["c"]["id"] for x in steps["steps"]["lines"]] == ["s#TD-1", "s#TD-2", "s#TD-4"]
    assert rest == [{"card": cards[2]}]
    assert step_of(_card(5, kind="decide")) is None
    assert step_of(_card(5, with_you=[{"item": "s#TD-5"}])) is None
    assert step_of(_card(5, answered=[{"item": "m-1"}])) is None
    assert step_of(_card(5, read={"fyi": [{"item": "m-1"}]})) is not None, "a note asks nothing"


def test_the_lines_run_highest_priority_first_then_oldest_and_the_press_lists_them_all():
    cards = [_card(1, priority="low"), _card(2, closed=f"{TODAY}T20:00"), _card(3, closed=f"{TODAY}T01:00")]
    cards += [_card(4, priority="high"), _card(5, priority="")]
    (s,) = kept_drawn(cards)
    s = s["steps"]
    assert [x["c"]["id"] for x in s["lines"]] == ["s#TD-4", "s#TD-3", "s#TD-2", "s#TD-1", "s#TD-5"]
    assert s["items"][0] == {"card": "s#TD-4", "item": "board:00000004"} and len(s["items"]) == 5
    assert s["ref"] == "TD-4"


def test_another_repos_cards_are_counted_apart():
    other = _card(9)
    other["top"]["repo"] = "t"
    cards = [_card(1), _card(2), _card(3), other]
    got = kept_drawn(cards)
    assert got[0]["steps"]["n"] == 3 and got[1] == {"card": other}


def test_the_refusals_that_say_a_line_is_closed_are_the_homes_own_words():
    """`_no_line`'s pattern, which the page's **All done** reads too (`data-closed`)."""
    assert _no_line(workorders.NO_LINE.format(ref="board:0000000a"))
    assert _no_line(f"board:0000000a was closed 2026-12-23: {board.MOVED}")
    assert not _no_line(board.MOVED) and not _no_line("the tree is locked")


# -- the page ------------------------------------------------------------------------------------------------------

KEPT = [f"samscrape#TD-{n:03d}" for n in (30, 31, 32, 33)]


def _completed(n: int, cid: str) -> dict:
    ent = {"qid": cid, "id": cid.rpartition("#")[2], "title": f"entry {n}", "priority": "medium",
           "closed": f"{TODAY}T0{n}:00:00+00:00", "pr": n, "sha": None, "resolved": "built."}  # fmt: skip
    return {"id": cid, "ids": [cid], "titles": {}, "types": {cid: "debt"}, "closed": TODAY, "pr": n,
            "at": f"{TODAY}T0{n}:00:00+00:00", "entries": [ent]}  # fmt: skip


def _reading() -> dict:
    return {"cards": [], "completed": [_completed(n, c) for n, c in enumerate(KEPT)]}


def _asks(cards: list[str] = KEPT) -> list[dict]:
    from test_ui_inbox import entry

    return [entry(f"m-{n}", "ask", from_="ao-samscrape-manager-sam", about=c, text=f"step {n}?")
            for n, c in enumerate(cards)]  # fmt: skip


def _press(c, items: list[dict], id: str = "TD-030"):
    return c.post("/api/ledger/start", json={"repo": "samscrape", "id": id, "items": items})


ITEMS = [{"card": c, "item": f"m-{n}"} for n, c in enumerate(KEPT)]


def test_a_start_with_several_lines_starts_one_session_on_the_first_and_names_them_in_order(tmp_path, monkeypatch):
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_reading(), inbox=_asks())
    r = _press(c, ITEMS)
    assert r.status_code == 200, r.text
    (kw,) = created
    assert kw["name"] == "td-030" and kw["lane"] == ["TD-030"] and kw["role"] == "techlead"
    p = kw["prompt"]
    assert "in this order: m-0, m-1, m-2, m-3." in p and "one at a time" in p
    assert "Its entries are: waits on me — m-0, m-1, m-2, m-3; the rest — none." in p


def test_a_line_closed_meanwhile_is_dropped_and_the_session_starts_on_the_first_left(tmp_path, monkeypatch):
    inbox = _asks()[1:]  # the first line's item is gone
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_reading(), inbox=inbox)
    r = _press(c, ITEMS)
    assert r.status_code == 200, r.text
    (kw,) = created
    assert kw["name"] == "td-031" and "in this order: m-1, m-2, m-3." in kw["prompt"]
    assert "m-0" not in kw["prompt"]


def test_a_start_with_none_left_is_refused_and_starts_nothing(tmp_path, monkeypatch):
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_reading(), inbox=[])
    r = _press(c, ITEMS)
    assert r.status_code == 409 and "none of the listed steps is still open" in r.json()["detail"]
    assert _press(c, []).status_code == 409
    assert created == []


def test_each_pair_is_checked_on_its_own(tmp_path, monkeypatch):
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_reading(), inbox=_asks())
    wrong = [{"card": KEPT[0], "item": "m-3"}, {"card": "samscrape#TD-099", "item": "m-0"}, ITEMS[2]]
    r = _press(c, wrong)
    assert r.status_code == 200, r.text
    assert "in this order: m-2." in created[0]["prompt"]


def test_the_persons_own_session_on_a_later_line_is_opened_instead(tmp_path, monkeypatch):
    mine = {"id": "p", "name": "p", "repo": None, "state": "working", "unattended": False, "lane": ["TD-032"],
            "progress": []}  # fmt: skip
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER, mine], queue=_reading(), inbox=_asks())
    mine["repo"] = str(repo)
    r = _press(c, ITEMS)
    assert r.json() == {"ok": True, "focus": "p"} and created == []
