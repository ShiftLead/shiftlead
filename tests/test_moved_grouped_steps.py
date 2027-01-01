"""TD-4092 (design §4.5 screen 12 *The grouped steps*, §4.4b *The counts*): a moved repo's steps, each an open entry's,
are one box from three up, from Up next and Recently completed alike, with **Done**, **Not yet** and **All done** on the
entries."""

from __future__ import annotations

import re

import pytest
from test_moved_needs import TODAY, _ask, _moved, _q, _view
from test_queue import _cards
from test_ui_inbox_ledger import MANAGER, _start_world

from shiftlead.ui.app import CLOSED_STEP, templates
from shiftlead.ui.ticket import gather_steps, kept_drawn, view

pytestmark = pytest.mark.unit


def _step(n: int, **fields: str) -> str:
    return _q(n, f"step {n}", "step (paul)", f"**Last step:** Do thing {n}.\n\n", **fields)


def _look(n: int) -> str:
    pair = "**Answers:** Works | Not right: <what>\n\n**Lifts:** Works\n\n"
    return _q(n, f"look {n}", "step (paul)", f"**Last step:** Look at thing {n}.\n\n{pair}")


def _ids(cards) -> list[str]:
    return sorted(c["id"] for c in cards)


def test_three_open_step_entries_leave_up_next_for_the_box(tmp_path):
    root, r = _moved(tmp_path, _step(1), _step(2), _step(3), _q(4, "a question", body=_ask()))
    got = gather_steps(_view({root: r}))
    assert _ids(got["up_next"]) == ["m#TD-004"] and got["upnext"] == got["uprank"] == ["m#TD-004"]
    assert got["n"]["up_next"] == 1 and got["n"]["cards"] == 4
    (box,) = kept_drawn(got["kept"])
    s = box["steps"]
    assert s["n"] == 3 and s["open"] and s["ref"] == "TD-001"
    assert s["items"] == [{"card": f"m#TD-00{n}", "item": f"m#TD-00{n}"} for n in (1, 2, 3)]
    module = templates.env.get_template("queue_ticket.html").module
    for x in s["lines"]:  # as `cardkeep.draw_sent` gives each line its markup
        x["markup"] = module.step_line(x)
    html = str(module.steps(s))
    assert "entries each wait" in html and "finished" not in html and "data-done" not in html
    assert html.count('data-words="done"') == 3 and html.count('data-words="not yet"') >= 3


def test_a_step_put_off_leaves_the_box_and_two_left_stay_where_they_are(tmp_path):
    later = {"Asks_again": TODAY.replace(year=TODAY.year + 1).isoformat()}
    root, r = _moved(tmp_path, _step(1), _step(2), _step(3), _step(4, **later))
    (box,) = kept_drawn(gather_steps(_view({root: r}))["kept"])
    assert [x["c"]["id"] for x in box["steps"]["lines"]] == ["m#TD-001", "m#TD-002", "m#TD-003"]
    root, r = _moved(tmp_path / "two", _step(1), _step(2), _step(3, **later))
    before = _view({root: r})
    assert gather_steps(before) == before


def test_a_look_is_no_line_of_the_box_and_counts_toward_none(tmp_path):
    root, r = _moved(tmp_path, _look(1), _look(2), _look(3))
    before = _view({root: r})
    assert gather_steps(before) == before, "three looks: no box, since no line of one could draw Done"
    root, r = _moved(tmp_path / "mixed", _step(1), _step(2), _look(3))
    before = _view({root: r})
    assert gather_steps(before) == before, "two steps and a look are two lines"
    root, r = _moved(tmp_path / "beside", _step(1), _step(2), _step(3), _look(4))
    got = gather_steps(_view({root: r}))
    assert _ids(got["up_next"]) == ["m#TD-004"]
    (box,) = kept_drawn(got["kept"])
    assert [x["c"]["id"] for x in box["steps"]["lines"]] == ["m#TD-001", "m#TD-002", "m#TD-003"]


def test_a_question_beside_a_step_and_a_part_open_keep_their_own_cards(tmp_path):
    root, r = _moved(
        tmp_path,
        _step(1),
        _step(2),
        _q(3, "a question", body=_ask()),
        _step(4),
        _q(5, "its part", "", **{"Part_of": "TD-004"}),
    )
    before = _view({root: r})
    assert gather_steps(before) == before, "only two lone steps: TD-004 has an open part"


def test_an_old_repos_view_is_unchanged():
    old = {"up_next": [], "kept": [], "upnext": [], "uprank": [], "n": {"up_next": 0}}
    assert gather_steps(old) is old


def test_a_refusal_that_says_the_entry_no_longer_asks_counts_as_closed():
    for words in (
        "TD-001 no longer waits on you in m's ledger: reload the Inbox",
        "nothing was written: TD-001 no longer asks in m's ledger — reload, and read its Log",
    ):
        assert re.search(CLOSED_STEP, words), words
    assert not re.search(CLOSED_STEP, "TD-001 is already answered: its session acts on it")


def test_a_box_line_draws_the_card_as_one_open_entry(tmp_path):
    root, r = _moved(tmp_path, _step(1), _step(2), _step(3))
    (c, *_) = gather_steps(_view({root: r}))["kept"]
    assert c["group"] == "kept" and view(c, False)["of"] == 1


def _started(tmp_path, monkeypatch, *entries: str):
    """The `/api/ledger/start` world over a moved `samscrape`'s own reading and Queue."""
    root, r = _moved(tmp_path / "moved", *entries, name="samscrape")
    reading = _cards({root: r}, [])
    repo, c, created = _start_world(tmp_path / "world", monkeypatch, fleet=[MANAGER], queue=reading, inbox=[], facts=r)
    return c, created


def test_start_session_takes_the_listed_open_entries_in_order_and_says_how_to_close_them(tmp_path, monkeypatch):
    c, created = _started(tmp_path, monkeypatch, _step(1), _step(2), _step(3))
    items = [{"card": f"samscrape#TD-00{n}", "item": f"samscrape#TD-00{n}"} for n in (2, 1, 3)]
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-002", "items": items})
    assert r.status_code == 200, r.text
    (kw,) = created
    assert kw["name"] == "td-002" and kw["lane"] == ["TD-002"]
    p = kw["prompt"]
    assert "in this order: samscrape#TD-002, samscrape#TD-001, samscrape#TD-003." in p
    assert "ledger.py found" in p and "archived" not in p


def test_a_start_drops_a_line_whose_step_is_no_longer_asked_and_refuses_with_none_left(tmp_path, monkeypatch):
    c, created = _started(tmp_path, monkeypatch, _step(1), _q(2, "done already", ""))
    items = [{"card": f"samscrape#TD-00{n}", "item": f"samscrape#TD-00{n}"} for n in (2, 1)]
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-002", "items": items})
    assert r.status_code == 200, r.text
    assert "in this order: samscrape#TD-001." in created[0]["prompt"]
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-002", "items": items[:1]})
    assert r.status_code == 409 and "none of the listed steps is still open" in r.json()["detail"]
