"""TD-3362 (design TD-3254; §4.5 screen 11 *Waiting on you*, *Page loads*: *Nothing the page does not read*,
*Responsiveness*: *The Repo page's own time* item 2; §4.5a *Repo page, Waiting on you: +n more waiting on you*): the
Repo page's Waiting on you sends its first ten due and coming rows and *+n more waiting on you*, a panel of fifteen or
fewer whole, the *not shown* fold's count and none of its rows, and every count whole; `part=1` with `open=waiting`
sends it whole. A line is placed in a For you row's place over the due and coming lines whatever the cut, never from
the fold. The page's rows carry no `data-find`, its board rows their reference as their id, and a board line's Open
names its row, `/repo/<repo>#board:<key>`."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from test_ui_page_bytes import DECODED, NOW, WIRE, _app, _home, _sizes

from shiftlead.ui.repo import WAIT_ROWS_SHOWN, WAIT_ROWS_WHOLE_AT, waiting_sent

pytestmark = pytest.mark.unit

# two of the seeded ledger's *for-you* entries (`for_page` cycles every four from TD-1000), each a For you row
FOR_YOU, FOR_YOU_FOLD = "TD-1002", "TD-1006"
BOUND = 400 * 1000  # the Done when's: the page under 400 KB decoded


def _item(n: int, days: int, context: str = "") -> dict:
    due = (NOW.date() + timedelta(days=days)).isoformat()
    ctx = context or f"TD-{5000 + n}"  # an entry the ledger does not hold: placed nowhere
    return {
        "at": n,
        "text": f"act 2026-12-01 — **Seeded board line {n}.** Something a person must do. Context: {ctx}. Due: {due}.",
        "context": ctx,
        "kind": "act",
        "due": due,
        "refs": [ctx],
        "key": f"board:{n:08x}",
        **({"overdue_days": -days, "due_tag": f"overdue {-days}d"} if days < 0 else {"due_tag": f"due in {days} d"}),
        **({"due_now": False} if days > 0 else {}),
    }


def _seed(items, doing=True):
    """`test_ui_page_bytes`' seeded home with its board's items `items`, and with no doing log unless `doing`."""

    def home(root):
        repos, fleet, log = _home(root)
        repos[root]["boards"]["boards"][0]["items"] = items
        return repos, fleet, log if doing else {}

    return home


def _waiting(html: str) -> str:
    return html[html.index('<section class="rsec" id="waiting">') : html.index('<section class="rsec" id="doing">')]


def _fold(html: str) -> str:
    w = _waiting(html)
    if "boardfold" not in w:
        return ""
    w = w[w.index('<details class="fold boardfold"') :]
    return w[: w.index('<div class="meta boardline">')]


def _keys(html: str) -> list[str]:
    return re.findall(r'<div class="mailrow boardrow" id="(board:[0-9a-f]{8})"', html)


def _brow(html: str, tid: str) -> str:
    """A For you row's place on the board, up to the next row's."""
    at = html[html.index(f'<div class="brow" id="{tid}"') :]
    return at[: at.find('<div class="brow"', 1)]


def _rows(html: str) -> list[str]:
    """The board rows Waiting on you draws itself, due and coming, in order (the fold's apart)."""
    w = _waiting(html)
    return _keys(w[: w.index('<details class="fold boardfold"')] if "boardfold" in w else w)


def _due80(**kw) -> list[dict]:
    """80 due lines, the 50th covering a For you row, and 10 not due that the default `next:10` puts in the fold, one
    covering another For you row."""
    items = [_item(n, -1 - n % 3, FOR_YOU if n == 49 else "") for n in range(80)]
    return items + [_item(100 + n, 30 + n, FOR_YOU_FOLD if n == 3 else "") for n in range(10)]


def test_eighty_due_draw_ten_the_line_whole_counts_and_an_unsent_fold(tmp_path, monkeypatch):
    c = TestClient(_app(tmp_path, monkeypatch, home=_seed(_due80(), doing=False)))
    html = c.get("/repo/samscrape").text
    w = _waiting(html)
    # the 50th line covers a For you row: placed there, so Waiting's own are the other 79
    assert len(_rows(html)) == WAIT_ROWS_SHOWN and "board:00000031" not in _rows(html)
    assert '<button class="rrow meta mono more" type="button" data-waitmore>+69 more waiting on you</button>' in w
    assert '<span class="meta">79 due</span>' in w
    fold = _fold(html)
    assert "<summary>not shown (10)</summary>" in fold and "data-unsent" in fold and "boardrow" not in fold
    assert "data-find" not in html  # *Nothing the page does not read*
    wire, decoded = _sizes(html)
    assert decoded < BOUND, f"{decoded} B decoded"
    # the line covering a For you row past the tenth is drawn in that row's place; the fold's is not
    assert html.count('id="board:00000031"') == 1 and 'id="board:00000031"' in _brow(html, FOR_YOU)
    assert html.index(f'<div class="brow" id="{FOR_YOU}"') < html.index('id="board:00000031"') < html.index(w[:60])
    assert "boardrow" not in _brow(html, FOR_YOU_FOLD) and 'id="board:00000067"' not in html


def test_open_waiting_sends_the_panel_whole_due_coming_and_the_fold(tmp_path, monkeypatch):
    c = TestClient(_app(tmp_path, monkeypatch, home=_seed(_due80(), doing=False)))
    html = c.get("/repo/samscrape?part=1&open=waiting").text
    assert len(_rows(html)) == 79 and "data-waitmore" not in html
    fold = _fold(html)
    assert "<summary>not shown (10)</summary>" in fold and "data-unsent" not in fold
    assert len(_keys(fold)) == 10  # the fold's rows, the one covering a For you row among them, placed nowhere else
    assert html.count('id="board:00000067"') == 1 and "boardrow" not in _brow(html, FOR_YOU_FOLD)
    assert "data-find" not in html


def test_fifteen_rows_are_sent_whole(tmp_path, monkeypatch):
    items = [_item(n, -1) for n in range(WAIT_ROWS_WHOLE_AT)]
    html = TestClient(_app(tmp_path, monkeypatch, home=_seed(items, doing=False))).get("/repo/samscrape").text
    assert len(_rows(html)) == 15 and "more waiting on you" not in html and "boardfold" not in _waiting(html)


def test_twelve_due_and_six_coming_draw_not_due_yet_under_the_line_with_no_row(tmp_path, monkeypatch):
    from shiftlead.ui import uiconf

    items = [_item(n, -1) for n in range(12)] + [_item(100 + n, 2 + n) for n in range(6)]
    c = TestClient(_app(tmp_path, monkeypatch, home=_seed(items, doing=False)))
    c.get("/inbox")  # the first request reads the settings; the mode is set after it
    try:
        uiconf.set_read({"person": {"inbox": {"board_show": "all"}}})
        w = _waiting(c.get("/repo/samscrape").text)
        assert len(_keys(w)) == 10 and '<span class="meta">12 due</span>' in w
        line = w.index("+8 more waiting on you</button>")
        assert line < w.index('Not due yet</span><span class="meta">(6)</span>')
        assert 'data-section="coming"' not in w
    finally:
        uiconf.set_read({"person": {}, "migrate": []})


def test_waiting_sent_cuts_due_first_then_coming_and_never_a_count():
    due = [{"id": f"d{n}"} for n in range(4)]
    hz = {"ahead": [{"id": f"a{n}"} for n in range(14)], "hidden": [{"id": "h"}], "line": {}}
    sent, got = waiting_sent(due, hz, ())
    assert sent == due and got["ahead"] == hz["ahead"][:6] and got["more"] == 8 and got["hidden"] == []
    assert (got["due_n"], got["ahead_n"], got["hidden_n"], got["unsent"]) == (4, 14, 1, True)
    sent, got = waiting_sent(due, hz, ("waiting",))
    assert sent == due and got["ahead"] == hz["ahead"] and got["hidden"] == hz["hidden"] and not got["more"]
    sent, got = waiting_sent(due[:1], {"ahead": hz["ahead"], "hidden": []}, ())
    assert sent == due[:1] and len(got["ahead"]) == 14 and not got["more"] and not got["unsent"]  # fifteen: whole


def test_a_board_lines_open_names_its_row_and_the_repo_page_draws_it_as_the_rows_id(tmp_path, monkeypatch):
    from test_queue_answer_bar import bar
    from test_queue_board_item import rows as board_world
    from test_queue_item_shape import card

    _, d = board_world(tmp_path, monkeypatch)
    for keyed in (True, False):
        html = bar(card({**d, "key": "board:3f9a1c07" if keyed else ""}, "decide"))
        assert f'href="/repo/samscrape#{"board:3f9a1c07" if keyed else "waiting"}"' in html  # a v2 line keeps #waiting
        assert "board:board:" not in html and 'id="board:' not in html  # the Queue draws no such id
    items = [_item(0x3F9A1C07, -1)]
    c = TestClient(_app(tmp_path, monkeypatch, home=_seed(items, doing=False)))
    assert 'id="board:3f9a1c07"' not in c.get("/inbox").text  # nor the Inbox
    assert c.get("/repo/samscrape").text.count('id="board:3f9a1c07"') == 1


def test_the_seeded_homes_repo_page_with_eighty_due_lines_is_bound(tmp_path, monkeypatch):
    """`test_ui_page_bytes`' seeded home, its board 80 due lines and 10 in the fold (TD-3362 item 7): the Repo page
    within both sizes, and Waiting on you a small part of it."""
    html = TestClient(_app(tmp_path, monkeypatch, home=_seed(_due80()))).get("/repo/samscrape").text
    wire, decoded = _sizes(html)
    assert wire < WIRE and decoded < DECODED, f"{wire} B gzipped, {decoded} B decoded"
    assert len(_waiting(html)) < 60 * 1000 and "data-find" not in html


def _decided_due(root_items):
    """`_seed`'s home with 20 due lines, then one more due line, `board:3f9a1c07`, decided on 2026-01-01 and stale, a
    work order of the repo's lanes (the reading's `work_orders`) under the same key."""

    def home(root):
        repos, fleet, log = _home(root)
        line = {**_item(0x3F9A1C07, -1), "decided": {"text": "go", "date": "2026-01-01"}}
        repos[root]["boards"]["boards"][0]["items"] = [*root_items, line]
        repos[root]["work_orders"] = {
            "orders": [
                {
                    "id": "board:3f9a1c07",
                    "title": "Seeded board line, decided.",
                    "work_order": True,
                    "decided": {"text": "go", "date": "2026-01-01"},
                    "refs": [],
                }
            ]
        }
        return repos, fleet, {}

    return home


def test_a_decided_due_lines_id_is_its_waiting_row_alone_its_work_order_row_another(tmp_path, monkeypatch):
    """A decided line past the tenth that is a work order: `id="board:<key>"` is its Waiting on you row's alone, on
    the load (not sent) and on the whole read; its work-order row in the board's column carries `order-board:<key>`."""
    c = TestClient(_app(tmp_path, monkeypatch, home=_decided_due([_item(n, -1) for n in range(20)])))
    html = c.get("/repo/samscrape").text
    assert html.count('id="board:3f9a1c07"') == 0 and html.count('id="order-board:3f9a1c07"') == 1
    whole = c.get("/repo/samscrape?part=1&open=waiting").text
    assert whole.count('id="board:3f9a1c07"') == 1 and "board:3f9a1c07" in _rows(whole)
    assert whole.count('id="order-board:3f9a1c07"') == 1
