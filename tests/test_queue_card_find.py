"""TD-3760, design §4.5 screen 12 *The find reads the card's page too*: each card's words by place, only what a line
ShiftLead words itself names, where the *Matches* line says a match is, and the read behind the box."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from test_ui_page_bytes import WAITING, _app

from shiftlead.ui import cardfind, cardpage, inbox, render, ticket
from shiftlead.ui.queue import _find_word


@pytest.fixture(autouse=True)
def forge():
    """The repo `r` as a GitHub checkout, so that its `#n` is a reference (§4.10)."""
    held = render._forges
    render.set_forges([("r", "e/r", "github", "https://github.com/e/r")])
    yield
    render.set_forges(held)


def _places(e, section=""):
    return inbox.row_places(e, section)


def _in(places, word):
    return {p for p, _, s in places if word in s.lower()}


ASK = {
    "id": "m-1",
    "kind": "ask",
    "from": "s-1",
    "from_name": "grinder-ao",
    "about": "TD-7",
    "pr": 6433,
    "text": "Should the zebra change?\n\nThe longer okapi reasons.",
    "answers": ["Keep it", "Change it"],
    "consequences": ["the narwhal stays", "the quokka goes"],
    "recommended": 0,
    "want": "decide",
    "outcome": {"state": "blocked", "text": "the ferret stopped"},
    "unanswered": {"by": "s-2", "name": "tapir", "at": "2026-12-19T10:00:00Z", "state": "exited"},
}


def test_a_mail_rows_words_are_in_their_places():
    assert _in(_places(ASK), "narwhal") == set(), "an owed question's answers are drawn alone"
    p = _places({k: v for k, v in ASK.items() if k != "outcome"} | {"outcome": None})
    assert _in(p, "zebra") == {inbox.QUESTION}
    assert _in(p, "okapi") == {inbox.CONTEXT}
    assert _in(p, "grinder-ao") == {inbox.ASKED}
    assert _in(p, "6433") == {inbox.ASKED}
    assert _in(p, "narwhal") == {inbox.QUESTION}, "the recommended answer's consequence is the card's"
    assert _in(p, "quokka") == {inbox.OTHERS}
    assert _in(_places(ASK), "ferret") == {inbox.QUESTION}
    assert _in(p, "tapir") == {inbox.QUESTION}


def test_a_do_item_and_an_ask_with_none_recommended_keep_every_consequence():
    for e in ({**ASK, "want": "do"}, {**ASK, "recommended": None}):
        assert _in(_places({**e, "outcome": None}), "quokka") == {inbox.QUESTION}


# ShiftLead's own words, none of which may keep a card (§4.5 screen 12 *Of a line ShiftLead words itself*)
OWN = ("unless", "recommends", "doing", "bound", "waiting", "handed", "lane", "block each other", "session", "acted",
       "next", "closes", "once", "answer", "red", "precheck", "conflicting", "stalled", "answered", "stuck", "failed",
       "restart", "needs you", "question", "permission", "limited", "cap", "output", "pickable", "stopped", "merge",
       "review", "draft", "exited", "decided", "held", "read it", "added", "releases", "asked", "source", "fork",
       "login", "checks", "because", "wound down")  # fmt: skip
NOW = datetime(2026, 12, 24, tzinfo=UTC)


def _nothing_of_ours(row, section=""):
    text = inbox.row_searched(row, section)
    got = [w for w in OWN if re.search(rf"\b{w}\b", text)]
    assert got == [], (row.get("row") or row.get("kind"), got, text)
    return text


def _repo(**pr):
    pr = {"number": 41, "title": "zz", "url": "https://github.com/e/r/pull/41", "author": "kit", **pr}
    return {"/r": {"name": "r", "root": "/r", "prs": {"open": [pr]}, "pr_orders": {"orders": [{**pr, "id": "r#41",
            "pr": 41}]}}}  # fmt: skip


def test_no_state_rows_fallback_or_kind_words_are_searched():
    views = [
        {"id": "s1", "name": "kit", "state": "needs-you"},
        {"id": "s2", "name": "kit", "state": "stalled?"},
        {"id": "s3", "name": "kit", "state": "limited"},
        {"id": "s4", "name": "kit", "state": "needs-you", "pending": {"kind": "question", "text": "zebra?"}},
        {"id": "s5", "name": "kit", "state": "exited",
         "restart_wanted": {"why": "ran out of yaks", "early": True, "decided": "repeats TD-5: reported done before"}},
        {"id": "s6", "name": "kit", "state": "needs-you", "routed_to": "its questions go to the techlead while it "
         "cannot answer", "pending": {"kind": "question", "text": "okapi?"}},
    ]  # fmt: skip
    rows = inbox.state_rows(views)
    assert {r["row"] for r in rows} >= {"needs", "stalled", "limited", "question", "restart"}
    text = " ".join(_nothing_of_ours(r) for r in rows)
    for word in ("zebra", "okapi", "ran out of yaks", "techlead", "kit"):
        assert word in text


def test_pull_request_rows_search_only_what_they_name():
    red = _repo(checks="red", failing=["lint"], red_since="2026-12-23T00:00:00Z")
    rows = inbox.red_pr_rows(red, [], NOW)
    assert rows
    for r in rows:
        text = _nothing_of_ours(r)
        for word in ("#41", "lint", "kit", "zz"):
            assert word in text
    login = _repo(checks="red", failing=["lint"], outside="login", precheck_line="agent-cadence run precheck.py")
    for r in inbox.login_pr_rows(login, [], "home", NOW):
        text = _nothing_of_ours(r)
        assert "#41" in text and "kit" in text and "precheck" not in text
    fork = {"row": "fork_pr", "pr": 41, "title": "zz", "named": ["#41", "kit"], "text": "r #41 · fork · CI green · kit",
            "line": "agent-cadence run precheck.py --fork-ok"}  # fmt: skip
    assert "#41" in _nothing_of_ours(fork)


def test_a_stuck_rows_sentence_searches_its_names():
    mark = {"since": "2026-12-20T00:00:00Z", "actor": {"id": "a1", "name": "kit"}, "reason": {"state": "idle"},
            "work": {"from_name": "ox", "to_names": ["kit"], "about": "TD-3", "repo": "r"}}  # fmt: skip
    rows = inbox.stuck_rows({"ask:m-1": mark}, NOW, "r")
    assert rows, "the producer draws a row"
    text = _nothing_of_ours(rows[0])
    assert "kit" in text and "ox" in text and "td-3" in text
    under = {"row": "question", "name": "kit", "text": "zebra", "stuck_lines": [rows[0]]}
    assert "td-3" in _nothing_of_ours(under)


def test_a_board_lines_own_lines_search_only_what_they_name():
    line = inbox.board_answered({"decided": {"date": "2026-12-19", "text": "go"}}, "2026-12-23")
    assert line["stale_line"]
    words = [
        inbox.board_waiting_on({"repo": "r"}, [], NOW),
        inbox.queue_mod.applying_words({"act": "decide"}),
        "waiting on kit — holds TD-9",
        "pickable by ao-grind · for ox · ao-grind wound down — starts on `on_work` · the start row is in Needs you",
    ]
    for waiting in words:
        row = {"row": "board", "key": "k1", "card": {"sentence": "zebra"}, "stale_line": line["stale_line"],
               "waiting_on": waiting, "early_line": "once TD-7 closes"}  # fmt: skip
        text = _nothing_of_ours(row, "waiting")
        assert "dec 19" in text and "td-7" in text
    assert inbox._waiting_names(words[2]) == "kit TD-9"
    assert inbox._waiting_names(words[3]).split() == ["ao-grind", "ox", "ao-grind"]
    assert inbox._waiting_names(inbox.queue_mod.applying_words({"act": "decide", "actor": "kit"})) == "kit"
    assert inbox._early_names("once its event lands") == ""
    assert inbox._early_names("once TD-7 and 2 more close") == "TD-7"


def test_a_mail_rows_own_lines_search_only_what_they_name():
    steer = {**ASK, "kind": "steer", "default": "keep the old name", "asker_doing": {"text": "sorting yaks"},
             "unanswered": {"by": "s-2", "name": "tapir", "at": "2026-12-19T10:00:00Z", "state": "exited"},
             "early_line": "once TD-7 closes", "text": "Should the zebra change?", "outcome": None}  # fmt: skip
    text = _nothing_of_ours(steer, "waiting")
    assert "keep the old name" in text and "sorting yaks" in text and "tapir" in text and "did not" not in text
    ledger = {"row": "ledger", "id": "TD-9", "title": "the heron", "held": "build-td-9", "want": "decide"}
    assert "build-td-9" in _nothing_of_ours(ledger)
    asker = "did not owe"
    assert "did not" not in inbox.row_searched({**ASK, "outcome": None}), asker


def test_a_grouped_step_draws_no_consequence_and_no_second_sentence():
    board = {"row": "board", "card": {"sentence": "Do it.", "leads": "Then the walrus follows."},
             "answers": ["Go"], "consequences": ["the narwhal goes"], "want": "do"}  # fmt: skip
    assert _in(_places(board), "walrus") == {inbox.QUESTION}
    step = inbox.row_places(board, step=True)
    assert _in(step, "walrus") == {inbox.OTHERS} and _in(step, "narwhal") == {inbox.OTHERS}
    card = {"top": {"repo": "r"}, "wants": {"do": [{"row": board, "want": "do"}]}}
    got = cardfind.where(["walrus"], "x", cardfind.card_places(card, step=True))
    assert got["label"] == "in the other answers' results"
    assert cardfind.where(["walrus"], "x", cardfind.card_places(card)) == {}


def test_a_rows_holder_is_searched_only_where_its_state_word_names_it():
    def row(n, state, holder):
        return {"qid": f"r#TD-{n}", "show": f"TD-{n}", "repo": "r", "state": state,
                "holder": {"name": holder, "id": holder}}  # fmt: skip

    card = {"id": "r#TD-1", "top": {"qid": "r#TD-1", "repo": "r"},
            "rows": [row(2, "in review #5", "walrus"), row(3, "stalled", "narwhal"),
                     row(4, "held by quokka", "quokka")]}  # fmt: skip
    places = cardfind.card_places(card)
    for name in ("walrus", "narwhal"):
        assert cardfind.where([name], "x", places) is None
    got = cardfind.where(["quokka"], "x", places)
    assert got["label"] == "TD-4" and got["text"] == "held by quokka"


@pytest.mark.parametrize(
    ("state", "found", "lost"),
    [
        ("waits until 2031-01-19", ("jan 19 2031",), ("waits", "until", "2031-01-19")),
        ("waits on TD-40555's question", ("td-40555",), ("waits", "question")),
        ("handed to walrus", ("walrus",), ("handed",)),
        ("answered — waiting on quokka", ("quokka",), ("answered", "waiting")),
        ("deciding — by narwhal", ("narwhal",), ("deciding",)),
        ("lifting the hold — by narwhal", ("narwhal",), ("lifting", "hold")),
        ("restart wanted · repeats TD-9", ("td-9",), ("restart", "repeats")),
        ("in review #5", ("#5",), ("review",)),
        ("#8 failing · being fixed", ("#8",), ("failing", "fixed")),
        ("waits on an event", (), ("waits", "event")),
        ("waiting, then yours", (), ("waiting", "yours")),
        ("answered — applying", (), ("answered", "applying")),
    ],
)
def test_a_rows_state_is_searched_for_what_it_names_and_not_for_its_own_wording(state, found, lost):
    """Each state word `sessionorc.queue` makes, read as the row draws it."""
    row = {"qid": "r#TD-2", "show": "TD-2", "repo": "r", "state": state}
    places = cardfind.card_places({"id": "r#TD-1", "top": {"qid": "r#TD-1", "repo": "r"}, "rows": [row]})
    for word in found:
        got = cardfind.where(word.split(), "x", places)
        assert got is not None, word
        # no label where the card draws it itself, on its *Under way* line
        assert got.get("label") in (None, "TD-2"), (word, got)
    for word in lost:
        assert cardfind.where([word], "x", places) is None, word


@pytest.mark.parametrize(
    ("card", "found", "lost"),
    [
        ({"group": "up_next", "places": [{"n": 7, "repo": "shiftlead"}]}, (), ("next", "shiftlead")),
        ({"group": "up_next", "status": "blocked", "places": [{"n": 1, "repo": "shiftlead"}]}, (), ("blocked", "next")),
        ({"group": "waiting", "status": "blocked", "wait": {"phrase": "waits on the build is live"}},
         ("build is live",), ("waits",)),
        ({"group": "waiting", "wait": {"phrase": "waits until Dec 23", "column": "Dec 23"}}, ("dec 23",), ("waits",)),
        ({"group": "in_progress", "top": {"qid": "r#TD-1", "state": "held by build-td-1",
                                          "holder": {"name": "build-td-1", "state": "working"}}},
         ("build-td-1",), ("working", "held")),
    ],
)  # fmt: skip
def test_the_blocks_own_words_find_what_the_table_says(card, found, lost):
    card = {"id": "r#TD-1", "top": {"qid": "r#TD-1"}, **card}
    text = " ".join(s for _, s, _ in cardfind._own_words(card)).lower()
    for word in found:
        assert word in text, (word, text)
    for word in lost:
        assert not re.search(rf"\b{word}\b", text), (word, text)


def _counted_card():
    """A Waiting card that draws every count, the priority word, *would be …* and *Held up by …*."""
    ask = {"row": "question", "name": "kit", "text": "zebra", "kind": "ask"}
    note = {"row": {"kind": "note", "text": "okapi", "id": "m-9"}}
    part = {"qid": "r#TD-2", "show": "TD-2", "repo": "r", "state": "in review #5"}
    parent = {"qid": "r#TD-3", "show": "TD-3", "repo": "r", "state": "in review #6", "meter": {"d": 2, "n": 5}}
    return {"id": "r#TD-1", "group": "waiting", "status": "needs you", "of": 45, "done": 35,
            "top": {"qid": "r#TD-1", "repo": "r", "priority": "high"}, "rows": [part, parent],
            "wait": {"column": "Dec 22", "phrase": "waits until Dec 22"},
            "would_be": [{"repo": "shiftlead", "n": 4}],
            "wants": {"decide": [{"row": ask, "want": "decide"}], "read": {"note": [note] * 4},
                      "n": {"read": 4}}}  # fmt: skip


@pytest.mark.parametrize(
    "word",
    ["35", "45", "35/45", "done", "notes", "2/5", "parts", "would", "shiftlead", "held", "answer", "reviews", "date",
     "high", "priority", "review"],
)  # fmt: skip
def test_a_count_a_priority_and_why_a_card_waits_keep_no_card(word):
    """§4.5 screen 12 *Not searched*: the card draws each of these, and none of them finds it."""
    card = _counted_card()
    drawn = ticket.view(card, page=True)
    assert (drawn["of"], drawn["done"], drawn["notes"], drawn["priority"]) == (45, 35, 4, "High")
    assert drawn["why"] == "Held up by your answer, 2 reviews and a date, Dec 22"
    assert drawn["under"]["parts"] == [("2 in review", False)]
    assert ticket.block({**card, "status": "", "wants": {}, "rows": []})["title"] == "would be 4 in shiftlead"
    places = cardfind.card_places(card)
    assert cardfind.where(["zebra"], "td-1", places) == {}, "the card is read at all"
    assert cardfind.where([word], "td-1", places) is None


def test_row_find_keeps_what_it_held_and_gains_the_words_a_ledger_row_draws():
    row = {"row": "ledger", "id": "TD-9", "title": "the heron", "name": "ao", "team": "ao-grind", "kind": "ledger",
           "ask": "Should the gibbon swing?", "answers": ["yes ocelot"]}  # fmt: skip
    found = inbox.row_find(row)
    for word in ("td-9", "heron", "ao-grind", "gibbon", "ocelot"):
        assert word in found


def test_the_matches_line_names_the_place_holding_the_most_words():
    places = [
        ("card", "held by build-td-1", "build-td-1", "r"),
        ("question", "keep the alpha", "keep the alpha", "r"),
        (cardfind.CONTEXT, "a bravo context", "a bravo context", "r"),
        (cardfind.NOTES, "a bravo and charlie note", "a bravo and charlie note", "r"),
    ]
    assert cardfind.where(["alpha"], "td-1 title", places) == {}
    assert cardfind.where(["title"], "td-1 title", places) is None, "ids and titles alone pass it"
    got = cardfind.where(["bravo", "charlie"], "td-1 title", places)
    assert got["label"] == "in the notes" and got["more"] == 1
    assert cardfind.where(["bravo", "delta"], "td-1 title", places) is None, "one word nowhere finds nothing"
    assert cardfind.where(["title", "bravo"], "td-1 title", places)["label"] == "in the context"
    entry = [("entry:TD-3413", "held by build-td-3413", "build-td-3413", "r")]
    assert cardfind.where(["build-td-3413"], "x", entry)["label"] == "TD-3413"


def test_an_id_matches_whole_and_a_bare_one_a_qualified_one():
    p = lambda s: [cardfind._place(cardfind.NOTES, s, s, "shiftlead")]  # noqa: E731
    assert cardfind.where([_find_word("TD-7")], "x", p("see td-007,")) is not None
    assert cardfind.where([_find_word("TD-7")], "x", p("see TD-70")) is None
    assert cardfind.where([_find_word("TD-7")], "x", p("see other#TD-7")) is not None
    assert cardfind.where([_find_word("shiftlead#TD-7")], "x", p("see TD-7")) is not None


def test_the_snippet_is_at_most_90_characters_cut_between_words():
    line = " ".join(f"word{i}" for i in range(60)) + " needle " + "tail " * 30
    got = cardfind._snippet(line, "needle")
    assert len(got) <= 90 and "needle" in got and got.startswith("…") and got.endswith("…")


def test_a_cards_own_words_search_only_what_they_name():
    up = {"group": "up_next", "status": "", "places": [{"n": 1, "repo": "shiftlead"}], "top": {"qid": "r#TD-1"}}
    assert cardfind._own_words(up) == [] or all(s == "" for _, s, _ in cardfind._own_words(up))
    held = {
        "group": "in_progress",
        "top": {"qid": "r#TD-1", "state": "held by build-td-1", "holder": {"name": "build-td-1"}},
    }
    assert [s for _, s, _ in cardfind._own_words(held)] == ["build-td-1"]
    waits = {"group": "waiting", "top": {"qid": "r#TD-1"}, "wait": {"phrase": "waits on the build is live"}}
    assert any("the build is live" in s for _, s, _ in cardfind._own_words(waits))
    assert cardfind._wait_names("blocked: TD-7 and TD-9 block each other") == "TD-7 TD-9"
    assert cardfind._wait_names("blocked: no lane takes it") == ""


def _answer(view, q):
    return cardfind.match(cardfind.index(view), q)


def test_a_completed_line_has_one_place():
    line = {
        "kind": "card",
        "show": "TD-1",
        "repo": "r",
        "find": "td-1 title",
        "entries": [{"resolved": "Fixed the mongoose.", "pr": 12, "who": [[{"t": "closed by seal"}]]}],
    }
    got = _answer({"completed": {"lines": [line]}}, "mongoose seal")
    assert got["lines"]["card:TD-1"]["label"] == "in what was done"
    assert _answer({"completed": {"lines": [line]}}, "closed")["lines"] == {}


def test_a_synopsis_match_is_quoted_as_drawn_with_no_html_tag(monkeypatch):
    # TD-3950: the page's rendered HTML was rendered again, and the Matches line showed its tags
    page = "# Title\n\n## What changes\n\nPlain **heron** words.\n\n- an `ocelot` line\n"
    monkeypatch.setattr(cardpage, "_show", lambda *a: page)
    src = {"root": "/x", "sha": "a" * 40, "path": "docs/synopses/TD-1.md"}
    card = {"id": "r#TD-1", "top": {"repo": "r"}, "wants": {"decide": [{"id": "m-1", "synopsis_src": src}]}}
    places = cardfind.card_places(card)
    for word in ("heron", "ocelot"):
        got = cardfind.where([word], "td-1 title", places)
        assert got["label"] == "in the design in plain words"
        assert got["text"] == "What changes Plain heron words. an ocelot line"


def test_the_read_on_the_seeded_home(tmp_path, monkeypatch):
    with TestClient(_app(tmp_path, monkeypatch, waiting=WAITING), base_url="http://localhost") as c:
        got = c.get("/api/queue/find", params={"q": "long way round"})
        assert got.status_code == 200
        assert "find;dur=" in got.headers["server-timing"]
        body = got.json()
        assert body["q"] == "long way round" and body["cards"]
        assert all(w is not None for w in body["cards"].values())
        assert c.get("/api/queue/find", params={"q": "zzzznothing"}).json()["cards"] == {}
