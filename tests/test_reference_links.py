"""TD-2428, design §4.10 *A reference is drawn as a link* and *The text's own repo*, §4.5a **reference** link: `TD-n`,
`#n` and `!n` in a rendered text are links the renderer makes itself; the forms, their edges and exclusions, the
forge table, the stamp of a mail entry's repo, and the rows that draw them."""

from __future__ import annotations

import asyncio
import re
import time

import pytest

from shiftlead.ui import cardfind
from shiftlead.ui import render as r
from shiftlead.ui.app import forge_rows
from shiftlead.ui.common import card_shape, md, shaped, templates, text_repos
from shiftlead.ui.inbox import inbox_sections, row_refs
from shiftlead.ui.queue import director_joins

pytestmark = pytest.mark.unit

ROWS = [
    ("shiftlead", "shiftlead/shiftlead", "github", "https://github.com/ShiftLead/shiftlead"),
    ("tools", "grp/sub/tools", "gitlab", "https://gitlab.com/grp/sub/tools"),
    ("twin", "a/twin", "github", "https://github.com/a/twin"),
    ("twin", "b/twin", "github", "https://github.com/b/twin"),
    ("local", None, "github", ""),
    ("odd", "x/odd", "other", "https://example.org/x/odd"),
]


@pytest.fixture(autouse=True)
def table():
    held = r._forges
    r.set_forges(ROWS)
    yield
    r.set_forges(held)


def links(text: str, repo: str = "shiftlead") -> list[tuple[str, str]]:
    """`(ref, href)` of each reference drawn, which is the set `references` reads."""
    html = r.render(text, repo=repo)
    drawn = re.findall(r'<a class="reflink" href="([^"]*)"[^>]*>(.*?)</a>', html)
    got = r.references(text, repo)
    assert [d[1] for d in drawn] == [g[0] for g in got], html
    return [(g[1], d[0]) for g, d in zip(got, drawn, strict=True)]


def refs(text: str, repo: str = "shiftlead") -> list[str]:
    return [ref for ref, _ in links(text, repo)]


def test_each_form_and_its_target():
    pull = "https://github.com/ShiftLead/shiftlead/pull/5003"
    assert links("TD-2073 and #5003") == [
        ("shiftlead#TD-2073", "/queue#shiftlead%23TD-2073"),
        ("shiftlead#5003", pull),
    ]
    assert links("shiftlead#5003 ShiftLead/shiftlead#5003") == [("shiftlead#5003", pull)] * 2
    assert links("tools#TD-5")[0] == ("tools#TD-005", "/queue#tools%23TD-005")
    gl = "https://gitlab.com/grp/sub/tools/-/"
    assert links("!12 #7", "tools") == [("tools!12", gl + "merge_requests/12"), ("tools#7", gl + "issues/7")]
    assert links("grp/sub/tools!3", "shiftlead") == [("tools!3", gl + "merge_requests/3")]


def test_padding_and_case():
    assert links("td-5 and TD-62") == [
        ("shiftlead#TD-005", "/queue#shiftlead%23TD-005"),
        ("shiftlead#TD-062", "/queue#shiftlead%23TD-062"),
    ]
    assert ">td-5</a>" in r.render("td-5", repo="shiftlead")


@pytest.mark.parametrize(
    "text,want",
    [
        ("TD-2427/TD-2428", ["shiftlead#TD-2427", "shiftlead#TD-2428"]),
        ("#5/#6", ["shiftlead#5", "shiftlead#6"]),
        ("docs/ledger/TD-2418", []),
        ("docs/TD-1/TD-2", []),
        ("TD-2427–TD-2430", ["shiftlead#TD-2427", "shiftlead#TD-2430"]),
        ("“TD-2073”", ["shiftlead#TD-2073"]),
        ("TD-2418.md", []),
        ("#5.2", []),
        ("TD-2418.", ["shiftlead#TD-2418"]),
        ("/repo/shiftlead#TD-5", []),
        ("foo.#5", []),
        ("x-shiftlead#5", []),
        ("TD-12a abc#5 #5x", []),
        ("#TD-5", []),
        ("!4", []),  # no `!n` on GitHub
        ("**#4** *TD-4*", ["shiftlead#4", "shiftlead#TD-004"]),
        ("(TD-4), [TD-5]", ["shiftlead#TD-004", "shiftlead#TD-005"]),
        ("- #1\n- TD-2\n\n1. #3\n   and #4", ["shiftlead#1", "shiftlead#TD-002", "shiftlead#3", "shiftlead#4"]),
        ("m-0123456789ab", []),
    ],
)
def test_edges(text, want):
    assert refs(text) == want


@pytest.mark.parametrize(
    "text",
    [
        "`TD-5 #6`",
        "```\nTD-5 #6\n```",
        "```\nTD-5 #6",
        "[TD-5 #6](https://example.com/x)",
        "[x](docs/TD-5#6)",
        "see https://github.com/a/b/issues#6 and http://x.io/TD-5.",
        "nowhere#5 nowhere#TD-5 twin#5 twin#TD-5 odd#5 local#5",
    ],
)
def test_what_stays_characters(text):
    assert refs(text) == []


def test_a_repo_with_no_web_and_text_with_no_repo():
    assert refs("#5 TD-5", "local") == ["local#TD-005"]
    assert refs("#5 TD-5", "nowhere") == ["nowhere#TD-005"]
    assert links("#5 TD-5", "") == [("TD-005", "/queue#TD-005")]
    assert refs("after https://x.io/a). TD-5") == ["shiftlead#TD-005"]


def test_the_link_is_a_class_of_its_own_with_a_hover_and_no_host():
    html = r.render("TD-2073, #5003, tools!12, tools#TD-1", repo="shiftlead")
    assert 'title="TD-2073 on the Queue"' in html
    assert 'title="shiftlead #5003 on github.com — pull request or issue"' in html
    assert 'title="tools !12 on gitlab.com — merge request"' in html
    assert 'title="tools#TD-001 on the Queue"' in html
    assert 'rel="noopener noreferrer"' in html and "lhost" not in html and 'class="ref"' not in html


def test_repo_none_reads_nothing_and_links_off_draws_characters():
    assert "<a" not in r.render("TD-1 #2") and "<a" not in r.inline("TD-1 #2")
    assert "<a" not in r.render("TD-1 #2", links=False, repo="shiftlead")
    assert "<a" not in str(md("TD-1 #2")) and "<a" not in str(shaped("TD-1")["lead"])
    assert "reflink" in str(md("TD-1", repo="shiftlead", inline=True))


def test_the_origin_rule_is_unchanged_for_a_typed_link():
    origin = "http://kmaster:8765"
    assert "<a" not in r.render(f"[TD-1]({origin}/queue#TD-1)", origin, repo="shiftlead")


def test_the_cache_is_cleared_only_when_the_rows_differ():
    r.references.cache_clear()
    r.render("#1", repo="shiftlead")
    r.set_forges(ROWS)
    assert r.render.cache_info().currsize >= 1
    r.set_forges(ROWS[:1])
    assert r.render.cache_info().currsize == 0 and r.references.cache_info().currsize == 0


@pytest.mark.parametrize(
    "lead",
    [
        "x" * 296 + " TD-5555",
        "y " * 148 + "shiftlead#1234 and more",
        "z" * 297 + "TD-12ab",
        # a `!` that is the 300th character is no sentence's stop, with a sentence end before it or none
        "x" * 298 + " !34 is the merge request",
        "A stop. " + "x" * 290 + " !34 is the merge request",
        "x" * 293 + " tools!3 is the merge request",
    ],
)
@pytest.mark.parametrize("repo", ["shiftlead", "tools"])
def test_fold_never_changes_what_is_read(lead, repo):
    text = lead + " tail " * 10
    a, b = r.fold(text)
    assert b
    assert refs(a, repo) + refs(b, repo) == refs(text, repo)


@pytest.mark.parametrize(
    "run,want",
    [
        ("#1/#2/TD-3 x", ["#1", "#2", "TD-3"]),
        ("a/tools#1/tools#2", ["a/tools#1", "tools#2"]),
        ("TD-1/ab/TD-2", ["TD-1"]),  # `ab/TD-2` is a path with an entry's name in it, and no reference ends before it
        ("see https://x.io/a/#1/#2 #3", ["#3"]),
    ],
)
def test_a_slash_admits_a_reference_only_where_one_ends(run, want):
    assert [m.group(0) for m in r._matches(run)] == want


def test_a_long_unbroken_path_is_read_in_linear_time():
    run = "a/" * 50_000 + "-"
    start = time.perf_counter()
    assert r._matches(run) == []
    assert time.perf_counter() - start < 1  # quadratic, this took minutes


def test_the_forge_rows_from_a_repos_reading():
    got = forge_rows(
        {
            "/r/a": {"name": "a", "remote": "git@github.com:Own/A.git"},
            "/r/b": {"root": "/r/b", "remote": "ssh://git@gitlab.com/g/b.git"},
            "/r/c": {"name": "c"},
        }
    )
    assert got == [
        ("a", "own/a", "github", "https://github.com/Own/A"),
        ("b", "g/b", "gitlab", ""),
        ("c", None, "github", ""),
    ]


def test_two_checkouts_of_one_name_are_two_and_the_name_is_characters():
    def at(owner, root):
        return {"name": "tools", "root": root, "remote": f"git@github.com:{owner}/tools.git"}

    r.set_forges(forge_rows({"/s/a/tools": at("a", "/s/a/tools"), "/s/b/tools": at("b", "/s/b/tools")}))
    assert links("tools#5 and #5", "tools") == []
    assert [d for _, d in links("b/tools#5", "tools")] == ["https://github.com/b/tools/pull/5"]
    # a second checkout of the same origin is the same repo
    r.set_forges(forge_rows({"/s/a/tools": at("a", "/s/a/tools"), "/t/a/tools": at("a", "/t/a/tools")}))
    assert [d for _, d in links("tools#5", "tools")] == ["https://github.com/a/tools/pull/5"]
    # two with no remote to tell them apart are still two: a qualified form of that name is characters
    r.set_forges(forge_rows({"/s/a/tools": {"name": "tools"}, "/s/b/tools": {"name": "tools"}}))
    assert links("tools#TD-5", "other") == []


def _mail(mid, **kw):
    return {
        "id": mid,
        "kind": "note",
        "from": "s1",
        "to": ["person"],
        "text": "TD-9",
        "at": "2026-12-01T00:00:00Z",
        **kw,
    }


def test_every_mail_entry_is_stamped_with_its_repo():
    fleet = [{"id": "s1", "repo": "/src/shiftlead"}]
    entries = [_mail("m-1"), _mail("m-2", **{"from": "system"}), _mail("m-3", repo="tools")]
    text_repos(entries, fleet, {"shiftlead": "/src/shiftlead"})
    assert [e["text_repo"] for e in entries] == ["shiftlead", "", "tools"]
    # the sections stamp it too, with no Queue cards
    got = inbox_sections([_mail("m-4")], fleet=fleet, roots={"shiftlead": "/src/shiftlead"})
    assert [e["text_repo"] for rows in got.values() if isinstance(rows, list) for e in rows] == ["shiftlead"]


def test_a_system_note_about_a_team_with_a_worktree_shell_links_the_teams_repo():
    fleet = [
        {"id": "s1", "repo": "/src/shiftlead", "team": "t"},
        {"id": "sh", "dir": "/src/shiftlead/.claude/worktrees/td-2073", "team": "t", "state": "exited"},
    ]
    e = _mail("m-1", **{"from": "system"}, team="t")
    text_repos([e], fleet, {"shiftlead": "/src/shiftlead"})
    assert e["text_repo"] == "shiftlead"
    page = templates.get_template("inbox_rows.html").render(rows=[e], section="needs", origin="")
    assert 'href="/queue#shiftlead%23TD-009"' in page


def test_the_rows_draw_their_texts_references_and_keep_their_own_links():
    e = _mail("m-1", text="Merge #12 for TD-9?\n\nSee `#13`.", kind="ask", text_repo="shiftlead", pr=None)
    row = templates.get_template("fold_body.html").render(kind="mail", e={**e, "text": "x\n\nTD-7"}, origin="")
    assert 'href="/queue#shiftlead%23TD-007"' in row
    page = templates.get_template("inbox_rows.html").render(rows=[e], section="needs", origin="")
    assert page.count('class="reflink"') == 2 and 'class="ref"' in page
    assert 'class="ref" title="s1"' in page or "s1" in page
    shaped_card = card_shape(e, "", repo="shiftlead")
    assert "reflink" in str(shaped_card["sentence"])


def test_a_board_and_a_ledger_rows_words_link_and_titles_do_not():
    body = templates.get_template("fold_body.html")
    board = {"id": "board:x:1", "repo_name": "shiftlead", "rest": "see #5", "detail": "TD-5", "replies": []}
    got = body.render(kind="board", e=board, origin="")
    assert got.count('class="reflink"') == 2
    ledger = {"name": "shiftlead", "detail": "after #5"}
    assert 'class="reflink"' in body.render(kind="ledger", e=ledger, origin="")


# -- the routes: the home's reading fills the forge table, and each surface stamps the repo its mail is read by ----


def test_the_routes_draw_forge_links_from_the_homes_reading(tmp_path, monkeypatch):
    from test_ui_queue import client

    r.set_forges(())  # the autouse fixture restores it: what is drawn below came from the reading alone
    root = str(tmp_path / "shiftlead")
    repos = {root: {"name": "shiftlead", "root": root, "remote": "git@github.com:ShiftLead/shiftlead.git"}}
    fleet = [{"id": "s1", "name": "s1", "state": "working", "repo": root}]
    entry = _mail("m-1", text="Merge #5?\n\nIt closes #6.")
    reply = _mail("m-2", text="Yes, #7.", root="m-1", **{"from": "person", "to": ["s1"]})
    home = {"repos_down": False}

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "repos":
                if home["repos_down"]:
                    raise RuntimeError("the node's link is down")
                return repos
            if method == "inbox":
                return {"entries": [dict(entry)]}
            if method == "thread":
                return {"entries": [dict(entry), dict(reply)], "pruned": False}
            return {"list": fleet, "host": {"name": "kmaster"}}.get(method, {})

    c = client(monkeypatch, tmp_path, Fake)
    pull = "https://github.com/ShiftLead/shiftlead/pull/"
    for url in ("/api/sessions/s1/inbox", "/api/sessions/s1/inbox?sent=1"):
        got = c.get(url).json()["entries"][0]
        assert f'href="{pull}5"' in got["lead_html"] and f'href="{pull}6"' in got["rest_html"], url
    assert f'href="{pull}6"' in c.get("/api/fold", params={"key": "m-1"}).text
    page = c.get("/inbox/m-1").text
    assert f'href="{pull}5"' in page and f'href="{pull}7"' in page  # its row, and its thread

    home["repos_down"] = True  # a reading that fails leaves the table as it was
    assert f'href="{pull}5"' in c.get("/api/sessions/s1/inbox").json()["entries"][0]["lead_html"]


def test_a_read_of_the_roots_that_fails_keeps_the_forge_table():
    from shiftlead.ui.app import Readings

    held = r._forges

    class Down:
        rows = None  # no rows kept: the roots are read

        async def repos(self):
            raise RuntimeError("down")

    assert asyncio.run(Readings.repo_roots(Down())) == {}  # type: ignore[arg-type]
    assert r._forges == held


def test_a_passers_question_links_by_the_passers_repo():
    """TD-3998 (design §4.10 *The text's own repo*): a passed-up question's lead and context are the passer's
    words, read by `recommend.repo`, else the passer's record's; the asker's words under them by the asker's."""
    fleet = [{"id": "s1", "repo": "/src/tools"}, {"id": "tl", "repo": "/src/shiftlead"}]
    roots = {"shiftlead": "/src/shiftlead", "tools": "/src/tools"}
    rec = {"by": "tl", "text": "keep it", "question": "Drop TD-1?\n\nSee TD-2."}
    for stamped, asker in (({}, "s1"), ({"repo": "shiftlead"}, "gone")):
        e = _mail(
            "m-1",
            kind="ask",
            text="About TD-3.",
            passed_up="2026-12-01T00:00:00Z",
            recommend={**rec, **stamped, "by": "tl" if not stamped else "gone-too"},
            **{"from": asker},
        )
        e["repo"] = "tools"  # the asker's stamp
        text_repos([e], fleet, roots)
        assert (e["text_repo"], e["passer_repo"]) == ("tools", "shiftlead")
        got = card_shape(e, "", repo=e["text_repo"])
        sentence, context = str(got["sentence"]), str(got["context"])
        assert "/queue#shiftlead%23TD-001" in sentence and "tools%23" not in sentence
        assert "/queue#shiftlead%23TD-002" in context and "/queue#tools%23TD-003" in context
        refs_ = row_refs(e)
        assert {"shiftlead#td-001", "shiftlead#td-002", "tools#td-003"} <= set(refs_)
        assert "tools#td-001" not in refs_
    page = templates.get_template("inbox_rows.html").render(rows=[e], section="needs", origin="")
    assert "/queue#shiftlead%23TD-001" in page and "tools%23TD-001" not in page


@pytest.mark.parametrize("lead", ["Drop TD-1 and " + "every other such thing " * 5 + "now?", "Drop\nTD-1?"])
@pytest.mark.parametrize("subject", [None, "the asker's subject"])
def test_neither_find_reads_a_passers_words_by_the_askers_repo(lead, subject):
    """TD-3998: the Inbox's refs and the Queue card's places, where the heading clipped or folded from the lead is no
    string equal to it, and the *recommends* line."""
    e = _mail(
        "m-1",
        kind="note" if subject else "ask",
        text="About TD-3.",
        passed_up="2026-12-01T00:00:00Z",
        recommend={"by": "tl", "repo": "shiftlead", "text": "close TD-4", "question": f"{lead}\n\nSee TD-2."},
        # as a pass stores them: the recommendation first
        answers=["Close TD-4 — I'll archive TD-5", "Keep TD-6 — you say why in TD-7"],
    )
    e.update(repo="tools", **({"subject": subject} if subject else {}))
    text_repos([e], [], {"shiftlead": "/src/shiftlead", "tools": "/src/tools"})
    theirs = {f"shiftlead#td-00{n}" for n in (1, 2, 4, 5, 6, 7)}
    wrong = {f"tools#td-00{n}" for n in (1, 2, 4, 5, 6, 7)}
    places = cardfind._item_places({"row": e}, "tools", False, False)
    for refs_ in (set(row_refs(e)), {ref for p in places for ref in p[3]}):
        assert theirs | {"tools#td-003"} <= refs_
        assert not wrong & refs_
    # found with a line to quote, not only as a leftover
    assert any("shiftlead#td-001" in p[3] and p[1] for p in places)


def test_each_passers_line_reads_by_its_own_passes_repo():
    """TD-3998: a question the techlead passed to the director and the director to the person."""
    first = {"by": "tl", "repo": "shiftlead", "text": "close TD-4"}
    last = {"by": "dir", "repo": "org", "text": "keep TD-5", "question": "Drop TD-1?"}
    e = _mail(
        "m-1",
        kind="ask",
        text="About TD-3.",
        passed_up="2026-12-01T00:00:00Z",
        recommend=last,
        passes=[{"by": "tl", "recommend": first}, {"by": "dir", "recommend": last}],
    )
    e["repo"] = "tools"
    text_repos([e], [], {n: f"/src/{n}" for n in ("shiftlead", "tools", "org")})
    got = set(row_refs(e))
    assert {"shiftlead#td-004", "org#td-005", "org#td-001", "tools#td-003"} <= got
    assert not {"org#td-004", "tools#td-004", "tools#td-005"} & got


@pytest.mark.parametrize("row", ["mail", "board"])
def test_a_directors_recommendation_is_found_by_the_directors_repo(row):
    """TD-4036 (design §4.10 *A director's recommendation is read by the director's repo*): joined under a question
    or a `decide` line, both Finds read its bare refs by the director note's repo, never the row's."""
    note = _mail("m-2", kind="note", text="Close TD-4.", shows="recommend", joins="m-1", repo="org")
    bare = _mail("m-3", kind="note", text="Keep TD-5.", shows="recommend", joins="m-1", **{"from": "gone"})
    if row == "mail":
        asked = _mail("m-1", kind="ask", text="Drop the flag?", repo="tools")
    else:
        asked = {"row": "board", "key": "board:k1", "repo_name": "tools", "text": "Drop the flag?"}
        note["joins"] = bare["joins"] = "board:k1"
    text_repos([note, bare] + ([asked] if row == "mail" else []), [], {n: f"/src/{n}" for n in ("tools", "org")})
    sections = {"needs": [asked, note, bare]}
    director_joins(sections)
    assert sections["needs"] == [asked]
    places = cardfind._item_places({"row": asked}, "tools", False, False)
    for refs_ in (set(row_refs(asked)), {ref for p in places for ref in p[3]}):
        assert {"org#td-004", "td-005"} <= refs_  # a note of no repo names its number as typed
        assert not {"tools#td-004", "tools#td-005", "org#td-005"} & refs_
