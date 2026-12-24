"""TD-3760, design §4.5 screen 12 *The find reads the card's page too*: each card's words by place, only what a line
ShiftLead words itself names, where the *Matches* line says a match is, and the read behind the box."""

from __future__ import annotations

from fastapi.testclient import TestClient
from test_ui_page_bytes import WAITING, _app

from shiftlead.ui import cardfind, inbox
from shiftlead.ui.queue import _find_word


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


def test_shiftleads_own_wording_is_in_no_searched_part():
    steer = {**ASK, "kind": "steer", "default": "keep the old name", "asker_doing": {"text": "sorting yaks"}}
    board = {"row": "board", "key": "k1", "due": "2026-12-19", "card": {"sentence": "Do the walrus step."},
             "want": "do", "decided": {"text": "go", "date": "2026-12-18"}}  # fmt: skip
    ledger = {"row": "ledger", "id": "TD-9", "title": "the heron", "held": "build-td-9", "want": "decide"}
    for e in (steer, board, ledger):
        text = inbox.row_searched(e)
        for word in ("unless", "recommends", "doing", "bound", "waiting", "handed", "lane", "decided:", "held by"):
            assert word not in text, (word, text)
    assert "keep the old name" in inbox.row_searched(steer)
    assert "sorting yaks" in inbox.row_searched(steer)
    assert "build-td-9" in inbox.row_searched(ledger)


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
    p = lambda s: [(cardfind.NOTES, s, s, "shiftlead")]  # noqa: E731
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
    assert cardfind._own_words(up) == [] or all(s == "" for _, s in cardfind._own_words(up))
    held = {
        "group": "in_progress",
        "top": {"qid": "r#TD-1", "state": "held by build-td-1", "holder": {"name": "build-td-1"}},
    }
    assert [s for _, s in cardfind._own_words(held)] == ["build-td-1"]
    waits = {"group": "waiting", "top": {"qid": "r#TD-1"}, "wait": {"phrase": "waits on the build is live"}}
    assert any("the build is live" in s for _, s in cardfind._own_words(waits))
    assert cardfind._wait_names("blocked: TD-7 and TD-9 block each other") == "TD-7 TD-9"
    assert cardfind._wait_names("blocked: no lane takes it") == ""


def test_a_completed_line_has_one_place():
    line = {
        "kind": "card",
        "show": "TD-1",
        "repo": "r",
        "find": "td-1 title",
        "entries": [{"resolved": "Fixed the mongoose.", "pr": 12, "who": [[{"t": "closed by seal"}]]}],
    }
    got = cardfind.find({"completed": {"lines": [line]}}, "mongoose seal")
    assert got["lines"]["card:TD-1"]["label"] == "in what was done"
    assert cardfind.find({"completed": {"lines": [line]}}, "closed")["lines"] == {}


def test_the_read_on_the_seeded_home(tmp_path, monkeypatch):
    with TestClient(_app(tmp_path, monkeypatch, waiting=WAITING), base_url="http://localhost") as c:
        got = c.get("/api/queue/find", params={"q": "long way round"})
        assert got.status_code == 200
        assert "find;dur=" in got.headers["server-timing"]
        body = got.json()
        assert body["q"] == "long way round" and body["cards"]
        assert all(w is not None for w in body["cards"].values())
        assert c.get("/api/queue/find", params={"q": "zzzznothing"}).json()["cards"] == {}
