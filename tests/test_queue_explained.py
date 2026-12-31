"""TD-4168, design §4.9i *The card*: a question with an explanation of its present words is drawn with it, on the
Queue, the card's page and `ao card`; one without draws as before; and the home marks an entry only where the record's
digest is the entry's present question."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_moved_needs import _ask, _cards, _moved, _q, _view
from test_queue import NOW
from test_queue_covers_once import drawn, ledger_row

from sessionorc import board, ledger
from sessionorc.agent_tick import TickMixin
from shiftlead import cardtext, stage_explain
from shiftlead.ui import app as _app  # noqa: F401 — the templates' globals, as the UI loads them
from shiftlead.ui.app import ledger_for_you
from shiftlead.ui.common import templates
from shiftlead.ui.queue import attach, card_index, split_later

pytestmark = pytest.mark.unit

TICKET = templates.env.get_template("queue_ticket.html").module.ticket

WORDS = {
    "about": "Sessions write notes nobody reads, so you have to remember them.",
    "matters": "The audit cannot keep its promise <b>.",
    "weigh": ["Its check would reject your name."],
    "recommend": "Hold",
    "because": "The reviews kept finding faults there.",
    "wait": "Little is lost until January.",
}
# the asking session recommends **Go**; **Hold** is the second written
ANSWERS = (
    "**Ask:** Do it?\n\n**Answers:** Go — I do it (default) | Hold — nothing is done | Something else: <what>\n\n"
    "**Lifts:** Go\n\n**Context:** The quokka rounds.\n\n"
)


def _explained(tmp_path: Path, words: dict | None = None, body: str = ANSWERS, pr: int | None = 7023, mark=True):
    root, r = _moved(tmp_path, _q(1, "nothing reads the notes", body=body))
    if mark:
        r["ledger"]["entries"][0]["explained"] = {"words": words, "pr": pr}
    return root, r


def _card(tmp_path: Path, words: dict | None = WORDS, page: bool = False, **kw):
    root, r = _explained(tmp_path, words, **kw)
    v = _view({root: r}, whole=page)
    c = next(c for g in ("waiting", "up_next", "in_progress") for c in v[g])
    return c, str(TICKET(c, page=page))


def _buttons(html: str) -> list[tuple[str, bool]]:
    """Each answer button drawn, `(label, filled)`, hidden ones left out."""
    got = re.findall(r'<button class="(btn sm answer[^"]*)"[^>]*>\s*<span class="alabel">(.*?)</span>', html, re.S)
    return [(label, " rec" in cls) for cls, label in got if "qhid" not in cls]


def test_the_parts_are_drawn_in_the_designs_order(tmp_path):
    _c, html = _card(tmp_path)
    order = [
        "Do it?",
        "Sessions write notes",
        "cannot keep its promise &lt;b&gt;.",  # a session's words, escaped
        "<li>Its check would reject your name.</li>",
        "<b>Recommended: Hold.</b> The reviews kept finding faults there. The session that asked recommends Go.",
        "If you wait: Little is lost until January.",
        '<span class="alabel">Hold</span>',
        ">nothing is done</span>",
        '<span class="alabel">Go</span>',
        ">I do it</span>",
        "In your own words.",
        "How it got here</a>",
        "#7023",
    ]
    at = [html.index(x) for x in order]
    assert at == sorted(at), list(zip(order, at, strict=True))
    assert 'href="/card/m%23TD-001#how-ledger:m:TD-001"' in html
    assert ">Details</a>" not in html
    assert 'class="qlead"' not in html  # every answer says what it leads to


def test_the_filled_button_is_the_explainers_and_none_where_it_has_none(tmp_path):
    _c, html = _card(tmp_path)
    got = _buttons(html)
    assert got[0] == ("Hold", True) and [f for _l, f in got] == [True, False, False]
    _c, html = _card(tmp_path / "n", {**WORDS, "recommend": None})
    assert not any(f for _l, f in _buttons(html))
    assert "<b>No answer is recommended.</b>" in html and "The session that asked recommends Go." in html


def test_no_line_names_the_asker_where_they_agree(tmp_path):
    _c, html = _card(tmp_path, {**WORDS, "recommend": "Go", "weigh": []})
    assert "The session that asked" not in html and "<ul>" not in html.split('class="qxp"')[1].split("</div>")[0]


def test_a_question_with_no_explanation_draws_as_before(tmp_path):
    _c, html = _card(tmp_path, mark=False)
    assert "qxp" not in html and "qxwait" not in html and "How it got here" not in html
    assert ">Details</a>" in html and 'class="qlead"' in html
    assert _buttons(html)[0] == ("Go", True)


def test_while_a_session_has_it_the_card_is_as_before_with_one_quiet_line(tmp_path):
    _c, plain = _card(tmp_path / "a", mark=False)
    _c, html = _card(tmp_path / "b", None)
    line = '<div class="qxwait">A session is putting this in plainer words.</div>'
    assert line in html and ">Details</a>" in html and _buttons(html) == _buttons(plain)
    assert html.index("Do it?") < html.index(line) < html.index('class="alabel"')


def test_the_cards_page_keeps_what_it_held_closed_under_how_it_got_here(tmp_path):
    _c, html = _card(tmp_path, page=True)
    how = re.search(r'<details class="fold qhow"[^>]*id="how-ledger:m:TD-001"[^>]*>(.*?)</details>', html, re.S)
    assert how and "<summary>How it got here</summary>" in how[1] and "quokka" in how[1]
    assert "quokka" not in html.replace(how[0], "") and "About the question" not in html
    assert 'href="#how-ledger:m:TD-001"' in html
    _c, plain = _card(tmp_path / "p", page=True, mark=False)
    assert "About the question" in plain and "qhow" not in plain


def test_ao_card_prints_the_explanation_under_the_question(tmp_path):
    for words, said in ((WORDS, "Recommended: Hold. The reviews kept finding faults there."), (None, "plainer words")):
        c, _html = _card(tmp_path / said[:3], words)
        row = {"row": "ledger", "explained": {"words": words}, "ask": "Do it?"}
        text = "\n".join(cardtext._card_item_lines({"item": c["id"], "row": row}, False))
        assert said in text and text.index("Do it?") < text.index(said)
    assert "If you wait" not in "\n".join(cardtext._card_item_lines({"row": {"row": "ledger"}}, False))


def test_published_is_the_open_records_with_words_or_a_session():
    def r(**kw):
        return {"seat": stage_explain.SEAT, "object": "TD-1", "question": "abc", "asked": {"pr": 5}, **kw}

    assert stage_explain.published({"k": r(words={"about": "x"})}) == {
        "TD-1": {"question": "abc", "words": {"about": "x"}, "pr": 5}
    }
    assert stage_explain.published({"k": r(holder="h")})["TD-1"]["words"] is None
    for quiet in (r(), r(holder="h", given_up="abc"), r(words={"a": 1}, closed_at="t"), {**r(holder="h"), "seat": "x"}):
        assert stage_explain.published({"k": quiet}) == {}


def _mark(answer: dict | None, digest: str | None, stored: dict | None = None) -> dict:
    home = SimpleNamespace(_explained={} if answer is None else {"m": answer}, _repos=stored or {})
    reading = {"ledger": {"entries": [{"id": "TD-1", "question_digest": digest}]}}
    TickMixin._mark_explained(home, "/x/m", reading)
    return reading["ledger"]["entries"][0]


def test_the_home_marks_an_entry_only_for_its_present_question():
    said = {"TD-1": {"question": "new", "words": {"about": "x"}, "pr": 5}}
    assert _mark(said, "new")["explained"] == {"words": {"about": "x"}, "pr": 5}
    assert "explained" not in _mark(said, "old") and "explained" not in _mark(said, None)
    assert "explained" not in _mark({}, "new")
    # until the pass has answered since the home's start, the stored reading's mark stands, on the same test
    was = {"id": "TD-1", "question_digest": "new", "explained": {"words": None, "pr": None}}
    stored = {"/x/m": {"ledger": {"entries": [was]}}}
    assert "explained" in _mark(None, "new", stored) and "explained" not in _mark(None, "other", stored)


def test_a_ledger_reading_carries_the_digest_a_record_is_of(tmp_path):
    _root, r = _moved(tmp_path, _q(1, "asked", body=_ask()))
    digest = r["ledger"]["entries"][0]["question_digest"]
    text = "## TD-001: asked\n\n**Owner:** grinder\n**Blocked by:** decision (paul)\n\n" + _ask()
    assert digest == board.entry_digest(text) and digest
    assert ledger.classify(r["ledger"]["entries"][0])["why"] == "waits on your decision"


def test_a_question_that_draws_no_explanation_hands_ao_card_none(tmp_path):
    root, r = _moved(tmp_path, _q(1, "asked", body=ANSWERS, **{"Asks_again": "2027-01-20"}))
    (entry,) = r["ledger"]["entries"]
    entry["explained"] = {"words": WORDS, "pr": None}
    lf = ledger_for_you({root: r}, [], {}, now=NOW)
    later = split_later(lf, [], card_index(_cards({root: r}, [])), entries=lf.get("entries"))[2]
    mail = attach({}, lambda e, sec: "", later, raw=True)
    rows = [x["row"] for c in mail["cards"].values() for items in c.values() for x in items if "row" in x]
    assert rows and not any("explained" in row for row in rows)


def test_two_questions_on_one_cards_page_each_say_whose_how_it_got_here_is(tmp_path):
    root, r = _moved(tmp_path, _q(1, "nothing reads the notes", body=ANSWERS), _q(2, "a part", Part_of="TD-001",
                     body=ANSWERS))  # fmt: skip
    for e in r["ledger"]["entries"]:
        e["explained"] = {"words": WORDS, "pr": None}
    v = _view({root: r}, whole=True)
    (c,) = [c for g in ("waiting", "up_next", "in_progress") for c in v[g]]
    panels = re.findall(r'<section class="qpsec qaboutp".*?</section>', str(TICKET(c, page=True)), re.S)
    assert len(panels) == 2
    for panel in panels:
        head = re.search(r'<div class="qph">(.*?)</div>', panel, re.S)
        assert head and "About the question" not in head[1] and re.search(r"TD-00[12]", head[1])


def _line_draws(context: str, *explained: int) -> list[str]:
    """What an unmoved repo's board line draws where TD-050 and its part TD-048 ask, the entries in `explained` each
    with words of their own: each drawn item's `about`."""
    line = {"row": "board", "kind": "decide", "repo_name": "r", "id": "board:/r:3", "key": "board:k1", "text": "Pick.",
            "context": context, "parts": ["TD-048"], "decided": None, "home": "queue", "on_card": "r#TD-050",
            "on_row": "r#TD-050"}  # fmt: skip
    rows = [ledger_row(n, "r#TD-050") for n in (48, 50)]
    for row, n in zip(rows, (48, 50), strict=True):
        if n in explained:
            row["explained"] = {"words": {"about": str(n)}, "pr": None}
    got = attach({"needs": [line]}, drawn, rows)["cards"]["r#TD-050"]
    return [m["explain"]["words"]["about"] for items in got.values() for m in items if "explain" in m]


def test_a_board_line_draws_its_own_entrys_words_never_those_of_one_it_only_names():
    asks = "TD-050 decision (paul)."
    assert _line_draws(asks, 48, 50) == ["50"] and _line_draws(asks, 50) == ["50"]
    assert _line_draws(asks, 48) == []  # its part's question is another's
    assert _line_draws("TD-050 · the design.", 48, 50) == []  # no gate: the explainer counts it under none


def test_a_form_the_asker_recommends_is_named_beside_the_explainers_answer(tmp_path):
    body = (
        "**Ask:** Do it?\n\n**Answers:** Go — I do it | Hold: <note> — nothing is done\n\n**Lifts:** Go\n\n"
        "**Recommended:** Hold — the reviews are still open.\n\n"
    )
    _c, html = _card(tmp_path, {**WORDS, "recommend": "Go"}, body=body)
    assert "Recommended: Go.</b>" in html and "The session that asked recommends Hold." in html
    assert _buttons(html)[0] == ("Go", True)
    other = body.replace("Hold — the", "Holding off: the")  # a word that only starts like the form names none
    _c, html = _card(tmp_path / "o", {**WORDS, "recommend": "Go"}, body=other)
    assert "The session that asked" not in html
