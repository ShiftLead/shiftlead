"""TD-2429, design §4.5 screen 6 *Find* and screen 12 *A reference finds the cards that name it*: an id word matches
whole, by the visible text or by the refs of what a row or card names, on both pages and in both languages."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from shiftlead.ui import cardfind, findrule, inbox, queue, render

JS = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js"


@pytest.fixture(autouse=True)
def forges():
    held = render._forges
    render.set_forges(
        [
            ("shiftlead", "shiftlead/shiftlead", "github", "https://github.com/ShiftLead/shiftlead"),
            ("lab", "g/lab", "gitlab", "https://gitlab.com/g/lab"),
        ]
    )
    yield
    render.set_forges(held)


# (word as typed, a row's visible text, its refs, whether it matches)
CASES = [
    ("#5003", "see (#5003), then", [], True),
    ("#5003", "pr #5003.", [], True),
    ("#5003", "foo#5003", [], True),
    ("#5003", "#50031", [], False),
    ("#50", "#5003", ["shiftlead#5003"], False),
    ("#5003", "nothing", ["shiftlead#5003"], True),
    ("shiftlead#5003", "nothing", ["shiftlead#5003"], True),
    ("shiftlead#5003", "x-shiftlead#5003", [], False),
    ("shiftlead#5003", "(shiftlead#5003)", [], True),
    ("!12", "merged !12 today", [], True),
    ("!12", "", ["lab!12"], True),
    ("TD-2418", "docs/ledger/td-2418.md", [], True),
    ("td-2418", "branch td-2418-design", [], True),
    ("TD-7", "td-70", ["shiftlead#td-070"], False),
    ("TD-062", "see td-62", [], True),
    ("TD-62", "see td-062", [], True),
    ("TD-2073", "nothing", ["shiftlead#td-2073"], True),
    ("shiftlead#TD-2073", "nothing", ["shiftlead#td-2073"], True),
    ("m-0123456789ab", "answer m-0123456789ab here", [], True),
    ("m-0123456789ab", "nothing", ["m-0123456789ab"], True),
    ("bed", "nothing", ["m-bedbedbedbed"], False),
    ("shiftlead", "nothing", ["shiftlead#5003"], False),
    ("517", "fixes #517", [], True),
    ("(#5003),", "#5003", [], True),
]


@pytest.mark.parametrize(("typed", "text", "refs", "want"), CASES)
def test_an_id_word_matches_whole_in_the_text_or_the_refs(typed, text, refs, want):
    assert inbox.find_matches(text, inbox.find_words(typed), refs) is want


PROBE = """
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const AO = {};
for (const name of ["AO.entryIds = ", "AO.qRefs = ", "AO.qWord = ", "AO.qFinds = "]) {
  const s = src.indexOf(name), e = src.indexOf("\\n  };\\n", s);
  eval(src.slice(s, e + 5));
}
for (const name of ["AO.findWords = ", "AO.findHas = ", "AO.findSplit = "]) {
  const s = src.indexOf(name), e = src.indexOf("\\n  };\\n", s);
  eval(src.slice(s, e + 5));
}
const c = JSON.parse(process.argv[3]);
console.log(JSON.stringify({
  inbox: c.cases.map(([typed, text, refs]) => AO.findWords(typed).every((w) => AO.findHas(w, text, refs))),
  queue: c.tokens.map(([w, text]) => AO.qFinds(w, text)),
  marks: AO.findSplit("#50031 #5003 TD-70 TD-007", ["#5003", "TD-7"]).filter((p) => p[1]).map((p) => p[0]),
}));
"""

TOKENS = [
    ("td-007", "shiftlead#td-007 td-070"),
    ("td-012", "a title about td-12, and more"),
    ("shiftlead#td-012", "a title about td-12,"),
    ("shiftlead#td-012", "shiftlead#td-012"),
    ("#5003", "#5003"),
    ("#5003", "(#5003)."),
    ("#5003", "foo#5003"),
    ("!12", "merge !12."),
    ("td-007", "td-70"),
    ("title", "a title"),
]


def test_the_pages_copy_answers_as_the_server_does(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = tmp_path / "find_probe.js"
    probe.write_text(PROBE)
    cases = json.dumps({"cases": [c[:3] for c in CASES], "tokens": TOKENS})
    out = subprocess.run([node, str(probe), str(JS), cases], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["inbox"] == [c[3] for c in CASES]
    assert got["queue"] == [queue._finds(w, text) for w, text in TOKENS]
    assert got["queue"] == [True, True, False, True, True, True, False, True, False, True]
    assert got["marks"] == ["#5003", "TD-007"]


def _mail(**kw):
    return {"id": "m-0000000000aa", "kind": "ask", "from": "s-1", "text_repo": "shiftlead", "text": "Go?", **kw}


# one field of one row, each naming a number of its own
ROWS = {
    "about": (_mail(about="#9001"), "#9001"),
    "about entry": (_mail(about="TD-9002"), "td-9002"),
    "pr": (_mail(pr=9003), "#9003"),
    "recommend.question": (
        _mail(passed_up=True, recommend={"by": "s-2", "text": "go", "question": "Shall #9004 go?"}),
        "#9004",
    ),
    "answered question": (_mail(answered={"question": "Is #9005 in?", "source": "s"}), "#9005"),
    "subject": (_mail(kind="note", subject="about #9006", text="Two. Sentences."), "#9006"),
    "outcome": (_mail(owes=True, outcome={"state": "blocked", "text": "waits on #9007"}), "#9007"),
    "doing": (_mail(holder_doing={"text": "reading #9008"}), "#9008"),
    "default": (_mail(kind="steer", default="keep #9009"), "#9009"),
    "board detail": (
        {"row": "board", "repo_name": "shiftlead", "text": "Look", "detail": "See #9010."},
        "#9010",
    ),
    "board reply": (
        {"row": "board", "repo_name": "shiftlead", "text": "Look", "replies": [{"by": "p", "text": "#9011 too"}]},
        "#9011",
    ),
    "ledger detail": ({"row": "ledger", "name": "shiftlead", "id": "TD-1", "title": "t", "detail": "#9012"}, "#9012"),
    "ledger outcome": (
        {"row": "ledger", "name": "shiftlead", "id": "TD-1", "title": "t",
         "answered": {"outcome": {"text": "in #9013"}}},
        "#9013",
    ),
    "ledger title": ({"row": "ledger", "name": "shiftlead", "id": "TD-1", "title": "fix TD-9014"}, "shiftlead#td-9014"),
    "red pr": ({"row": "red_pr", "repo": "shiftlead", "pr": 9015, "text": "red"}, "shiftlead#9015"),
    "gitlab pr": (_mail(text_repo="lab", pr=9016), "!9016"),
}  # fmt: skip


@pytest.mark.parametrize("name", ROWS)
def test_a_row_is_found_by_what_it_names(name):
    row, word = ROWS[name]
    assert inbox.find_matches(inbox.row_find(row), inbox.find_words(word), inbox.row_refs(row)), name
    places = cardfind._item_places({"row": row, "section": "needs"}, "shiftlead", False, False)
    assert any(cardfind._in_place(cardfind._find_word(word), p) for p in places), name


@pytest.mark.parametrize("name", ROWS)
def test_every_number_a_row_draws_keeps_it(name):
    row = ROWS[name][0]
    for _, _, searched in inbox.row_places(row):
        for number in re.findall(r"#\d+", searched):
            assert inbox.find_matches(inbox.row_find(row), inbox.find_words(number), inbox.row_refs(row)), number


def test_code_and_a_senders_link_add_no_ref():
    row = _mail(text="`#9101` and [#9102](https://example.org/x)")
    assert not [r for r in inbox.row_refs(row) if "910" in r]


def test_a_pr_with_no_repo_yields_no_ref_and_is_found_as_text():
    row = _mail(text_repo="", pr=9103)
    assert not [r for r in inbox.row_refs(row) if "9103" in r]
    assert inbox.find_matches(inbox.row_find(row), ["#9103"])


def test_the_rows_refs_are_apart_from_its_find_text():
    row = _mail(pr=9104)
    assert inbox.refs_attr(row) == ' data-refs="shiftlead#9104 m-0000000000aa"'
    assert inbox.refs_attr({"row": "trail", "name": "x"}) == ""


def _card(**kw):
    top = {"qid": "shiftlead#TD-001", "show": "TD-1", "repo": "shiftlead", "title": "a title"}
    return {"id": "shiftlead#TD-001", "group": "in_progress", "top": top, "rows": [], **kw}


def _row(n, state="", **kw):
    return {"qid": f"shiftlead#TD-{n:03d}", "show": f"TD-{n}", "repo": "shiftlead", "state": state, "title": "t", **kw}


def _where(card, typed):
    words = [cardfind._find_word(w) for w in typed.split()]
    return cardfind.where(words, "shiftlead#td-001 td-001 a title", cardfind.card_places(card))


@pytest.mark.parametrize(
    ("card", "word"),
    [
        (_card(rows=[_row(2, "in review #9201")]), "#9201"),
        (_card(rows=[_row(2, "#9202 failing · being fixed")]), "#9202"),
        (_card(rows=[_row(2, "#9203 conflicting")]), "#9203"),
        (_card(rows=[_row(2, "done #9204", archived=True)]), "shiftlead#9204"),
        (_card(rows=[_row(2, "stalled", pr=9205)]), "#9205"),
        (_card(group="waiting", wait={"phrase": "waits on #9206 (not live #9207)"}), "#9207"),
        (_card(passed_over=[{"name": "w", "why": "after #9208", "holding": "shiftlead#TD-005"}]), "#9208"),
        (_card(rows=[_row(2, title="as TD-9209 says")]), "shiftlead#TD-9209"),
    ],
)
def test_a_card_is_found_by_its_own_words(card, word):
    assert _where(card, word) is not None


def test_the_matches_line_for_a_ref():
    ask = {"section": "decide", "want": "decide", "row": _mail(about="TD-9301", pr=9302, id="m-0000000000bb")}
    note = {"row": _mail(kind="note", text="x", subject="heads up", id="m-0000000000cc", about="TD-9303")}
    card = _card(wants={"decide": [ask], "read": {"fyi": [note]}})
    assert _where(card, "m-0000000000bb") == {}, "the item is there to see"
    assert _where(card, "m-0000000000cc") == {"label": "in the notes", "text": "heads up", "more": 0}
    assert _where(card, "td-9301")["label"] == "in who asked"
    assert _where(card, "#9302")["label"] == "in who asked"
    assert _where(card, "td-9303")["label"] == "in the notes"
    assert _where(_card(rows=[_row(2, "stalled", pr=9304)]), "#9304") == {"label": "TD-2", "text": "#9304", "more": 0}


def test_a_loose_cards_head_and_a_completed_lines_words():
    loose = {"id": "loose:shiftlead#9401", "group": "loose", "rows": [],
             "top": {"qid": "shiftlead#9401", "show": "#9401", "repo": "shiftlead", "title": "s"}}  # fmt: skip
    assert cardfind.where(["#9401"], "s", cardfind.card_places(loose)) == {}
    line = {"repo": "shiftlead", "title": "t", "entries": [{"title": "e", "resolved": "fixed by #9402", "pr": 9403}]}
    places = cardfind.line_places(line)
    for word in ("#9402", "shiftlead#9403"):
        assert cardfind.where([word], "x", places)["label"] == "in what was done"


def test_a_plain_word_never_reads_the_refs():
    places = cardfind.card_places(_card(wants={"decide": [{"row": _mail(id="m-0000000bedbe")}]}))
    assert cardfind.where(["bed"], "x", places) is None


def test_the_word_forms():
    for word in ("td-1", "a#td-1", "g/a#td-1", "#1", "a#1", "!1", "g/a!1", "m-0123456789ab"):
        assert findrule.is_id_word(findrule.find_word(word)), word
    for word in ("517", "m-012", "bed", "td-", "#", "utf-8"):
        assert not findrule.is_id_word(word), word
