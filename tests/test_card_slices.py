"""TD-3714, design §6 *How a slice lands*: the branches of the card-drawing functions that no test ran before they
were cut into parts. Each passes on the code as it was."""

from __future__ import annotations

import pytest
from test_queue import NOW

from shiftlead import cardtext
from shiftlead.ui import queue, ticket

pytestmark = pytest.mark.unit


def test_a_handed_entrys_item_is_its_entrys_title():
    x = {"item": "stuck:r#TD-001", "row": {"handed_row": True, "kind": "note", "entry": {"title": "The entry"}}}
    assert cardtext._card_item_lines(x, False) == ["  stuck:r#TD-001 · note", "    The entry"]


def test_a_waiting_card_with_no_phrase_and_no_place_says_waiting_alone():
    got = {"card": {"id": "r#TD-001", "group": "waiting", "top": {"title": "T"}}}
    assert cardtext.card_text(got)[1] == "waiting · 0/0 done"


def test_an_id_written_among_other_words_that_two_repos_hold_is_ambiguous():
    cards = [{"id": f"{repo}#TD-004", "top": {"qid": f"{repo}#TD-004"}, "rows": []} for repo in ("north", "south")]
    got = queue.card_view({"cards": cards}, None, "see TD-004", NOW, None, words=True)
    assert got == {"ambiguous": ["north#TD-004", "south#TD-004"]}


def test_a_tree_draws_a_row_with_no_id_and_a_row_listed_twice_once():
    nameless = {"title": "no id", "archived": False}
    twice = {"qid": "r#TD-002", "archived": False}
    lines = queue._tree([nameless, twice, twice], {"qid": "r#TD-001"})
    assert [ln["row"] for ln in lines] == [nameless, twice]


def test_other_work_that_is_no_mapping_is_passed_over():
    view = queue.queue_view({"other_work": [None, {"ref": "r#TD-001", "pr": 4}]}, NOW)
    assert view["other"] == [{"ref": "r#TD-001", "pr": 4, "holder": None}]


@pytest.mark.parametrize(("state", "word"), [("stalled?", "no output"), ("idle", "idle")])
def test_a_stalled_cards_block_says_since_when_its_holder_is_quiet(state, word):
    holder = {"id": "s1", "name": "w-1", "state": state, "quiet_since": "2026-01-02T03:04:00+00:00"}
    got = ticket.block({"status": "stalled", "rows": [], "top": {}, "stalled_holder": holder})
    at = ticket._clock(holder["quiet_since"])
    assert got["lines"] == [ticket._line(f"{word} since {at}", "/focus/s1", "open w-1")]


def test_a_menu_beside_an_items_answers_gets_no_sentence():
    menu = '<details class="more qdots"><summary>⋯</summary><div class="menu"></div></details>'
    bar = f'<div class="row gap wrap sugg qanswers"><button class="btn answer">Yes</button>{menu}</div>'
    got = ticket.item(bar, page=True)
    assert "qbwhat" not in str(got["html"]).split("<details")[1]
