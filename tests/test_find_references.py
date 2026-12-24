"""TD-2429, design §4.5 screen 6 *Find* and screen 12 *A reference finds the cards that name it*: an id word matches
whole, by the visible text or by the refs of what a row or card names, on both pages and in both languages."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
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
for (const name of ["AO.findWords = ", "AO.findHas = ", "AO.findSource = ", "AO.findSplit = "]) {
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


def test_a_bare_number_in_a_text_of_no_repo_is_found_as_typed_on_both_pages():
    row = _mail(text_repo="", pr=9103, text="see #9105")
    assert sorted(r for r in inbox.row_refs(row) if "910" in r) == ["#9103", "#9105"]
    assert inbox.find_matches(inbox.row_find(row), ["#9103"])
    places = cardfind._item_places({"row": row, "section": "needs", "repo": ""}, "", False, False)
    for word in ("#9103", "#9105"):
        assert any(cardfind._in_place(word, p) for p in places), word
    assert not any(cardfind._in_place("shiftlead#9105", p) for p in places), "no repo is made up for it"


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
    assert _where(card, "m-0000000000cc") == {"place": "notes", "label": "in the notes", "text": "heads up", "more": 0}
    assert _where(card, "td-9301")["label"] == "in who asked"
    assert _where(card, "#9302")["label"] == "in who asked"
    assert _where(card, "td-9303")["label"] == "in the notes"
    got = _where(_card(rows=[_row(2, "stalled", pr=9304)]), "#9304")
    assert got == {"place": "entry:TD-2", "label": "TD-2", "text": "#9304", "more": 0}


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


# -- a row of each kind, a number in every field, drawn (§4.5 screen 6 *A row's refs*) -------------------------


class _Drawn(HTMLParser):
    """A drawn row: its root's attributes and the text the browser shows of it, every fold filled."""

    VOID = frozenset({"input", "br", "img", "hr", "meta", "link", "wbr"})

    def __init__(self, markup):
        super().__init__()
        self.attrs, self.text, self.open = None, [], []
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.attrs is None and "mailrow" in (a.get("class") or "").split():
            self.attrs = a
        if tag not in self.VOID:
            self.open.append((tag, "hidden" in a or tag in ("script", "template", "select", "svg")))

    def handle_endtag(self, tag):
        while self.open and self.open.pop()[0] != tag:
            pass

    def handle_data(self, data):
        if not any(hidden for _, hidden in self.open):
            self.text.append(data)


def _rows():
    """`(name, section, row)`, a number of its own in every field each row carries. A team's name is org.yml's and no
    session's, so it takes none."""
    numbers = iter(range(70000, 80000))

    def n():
        return f"#{next(numbers)}"

    def i():
        return next(numbers)

    def said(word="x"):
        return f"{word} {n()}"

    def mail(**kw):
        row = {"id": "m-0000000000aa", "from": "s-1", "from_name": said("w"), "kind": "ask", "text": said("Go")}
        return {**row, "at": "2026-12-24T10:00:00Z", "age": "1h", "text_repo": "shiftlead", "to": ["person"], **kw}

    def all_of():
        return {
            "about": n(), "pr": i(), "reply_to": n(), "design_pr": i(), "holder_name": said("h"),
            "default": said("keep"), "recommend": {"by": "s-2", "text": said("go")}, "passer_name": said("p"),
            "holder_waits": said("waits:"), "looked_by": {"name": said("l"), "text": said("ok")},
            "director_recommends": [{"text": said("do")}], "early_line": f"when {n()} lands", "then_yours": [n()],
            "holder_doing": {"text": said()}, "asker_doing": {"text": said()}, "subject": said("subject"),
            "answers": [said("Yes"), said("No")], "consequences": [said("I"), said("you")], "recommended": 0,
        }  # fmt: skip

    yield "ask", "needs", mail(**all_of())
    yield "steer", "needs", mail(kind="steer", **all_of())
    yield "note", "fyi", mail(kind="note", **all_of())
    yield (
        "passed up",
        "needs",
        mail(passed_up=True, recommend={"by": "s-2", "text": said("go"), "question": f"Shall {n()} go?"}),
    )
    yield "handed", "waiting", mail(handed_row=True, holder_name=said("h"), holder_doing={"text": said()}, about=n())
    yield "waiting", "waiting", mail(asker_doing={"text": said()}, about=n(), holder_waits=said("waits:"))
    answered = {"question": f"Is {n()} in?", "source": said("s"), "asker": "s-3"}
    yield "answered", "answered", mail(answered=answered, asker_name=said("a"), want="answered")
    outcome = {"state": "blocked", "text": said("on")}
    yield "owed", "needs", mail(owes=True, answer_given=said("Yes"), outcome=outcome, was_blocked={"text": said("on")})
    yield "board", "needs", {
        "row": "board", "id": "b1", "repo_name": "shiftlead", "repo": "shiftlead", "text": said("Look"),
        "due": "2026-12-24", "detail": f"See {n()}.", "replies": [{"by": "p", "date": "Dec 24", "text": said("also")}],
        "answers": [said("Go")], "board": "docs/user_attention.md", "line": 3,
    }  # fmt: skip
    yield "ledger", "needs", {
        "row": "ledger", "id": "TD-1", "row_id": "ledger:shiftlead:TD-1", "name": "shiftlead", "title": said("fix"),
        "detail": said("d"), "ask": f"Shall {n()}?", "answers": [said("Go")], "held": said("h"),
        "kind": "ledger · yours", "added": "2026-12-24",
    }  # fmt: skip
    for kind in ("red_pr", "fork_pr", "login_pr"):
        yield kind, "needs", {
            "row": kind, "id": kind, "repo": "shiftlead", "pr": i(), "text": said("red"), "title": said("t"),
            "named": [], "whose": said("w"), "state": said("s"),
        }  # fmt: skip
    yield "trail", "trail", {
        "row": "trail", "id": "tr", "name": said("n"), "how": said("h"), "text": said(), "kind": "ask",
    }  # fmt: skip
    for kind in ("permission", "stalled", "question"):
        yield kind, "needs", {
            "row": kind, "id": kind, "name": said("n"), "title": said("t"), "subject": f"{kind} · {n()}",
            "text": said(), "doing": {"text": said()},
        }  # fmt: skip
    named = n()
    yield "stuck", "needs", {"row": "stuck", "id": "st", "name": said("n"), "text": f"x {named}", "named": [named]}


@pytest.mark.parametrize(("name", "section", "row"), [pytest.param(*r, id=r[0]) for r in _rows()])
def test_every_number_a_drawn_row_shows_keeps_it_and_is_in_its_refs(name, section, row):
    from shiftlead.ui.app import templates

    drawn = _Drawn(templates.get_template("inbox_rows.html").render(rows=[row], section=section))
    shown = sorted(set(re.findall(r"#7\d{4}", " ".join(drawn.text))))
    assert len(shown) >= 2, (name, shown)
    refs = (drawn.attrs.get("data-refs") or "").split()
    for number in shown:
        assert inbox.find_matches(drawn.attrs["data-find"], inbox.find_words(number), refs), (name, number)
        if inbox.row_repo(row):
            assert findrule.in_refs(number, refs), (name, number)


def test_one_asks_texts_stay_cached_and_a_text_naming_nothing_takes_no_slot():
    """§4.5 screen 12 *The find reads the card's page too*: each ask reads every text in one order, so a cache smaller
    than one ask keeps none of them. One repo's ledger alone made 5,166."""
    render._named_refs.cache_clear()
    texts = [f"row {n} names #{n}" for n in range(20000)]
    for text in texts:
        render.named_refs(text, "shiftlead")
    before = render._named_refs.cache_info()
    for text in texts:
        assert render.named_refs(text, "shiftlead")
    assert render._named_refs.cache_info().misses == before.misses
    assert render.named_refs("a title with a hyphen-ed word and no number", "shiftlead") == ()
    assert render._named_refs.cache_info().currsize == before.currsize
