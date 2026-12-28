"""A build ends each finding of an entry with a `Group:`, and may leave the rest (design §4.9c, TD-4406): what
`work-pushed` checks, and what the build and the review are told."""

from __future__ import annotations

from dataclasses import replace

import pytest
from test_stage_end import BASE_SHA, HEAD, Checked, _end, _pr, _store
from test_stage_make import TID, offer_it, store  # noqa: F401 — `store` is a fixture
from test_stage_read import facts as entry_facts
from test_stage_start import builtin, made, world  # noqa: F401 — `world` is a fixture

from sessionorc import ledger
from shiftlead import findings, stage_start
from shiftlead.stage_acts import Reading, choose
from shiftlead.stage_end import Refused
from shiftlead.stage_read import EntryLedger, reading_on

A = "- src/a.py:4 — no test runs the refusal (Cause: #12)"
B = "- src/b.py — no test runs the wait (Cause: src/b.py def wait)"
C = "- docs/c.md:9 — says a → b, which is wrong (Cause: docs/c.md a → b)"
ARCHIVE = "docs/ledger/archive/TD-7.md"


def entry(tid="TD-7", lines=(A, B), *, group="tests — refusals no test runs", kind="build", extra=""):
    head = f"## {tid}: A list\n\n**Priority:** Low\n**Kind:** {kind}\n\n**Why:** It.\n\n"
    if group:
        head += f"**Group:** {group}\n\n"
    body = "\n".join(lines)
    return f"{head}**Findings:** {body}\n\n{extra}"  # as `ledger.py edit` writes a list


def ended(*pairs):
    return tuple(f"{line} → {end}" for line, end in pairs)


BASE = entry()


def forge(head, base=BASE, *, more=None, files=(ARCHIVE,), head_path=ARCHIVE):
    """The pull request's head holds `head` at `head_path`, the default branch `base`; `more` other files."""
    at = {(head_path, HEAD): head}
    if base is not None:
        at[("docs/ledger/TD-7.md", BASE_SHA)] = base
    at.update(more or {})
    return Checked(_pr(files=files, base=BASE_SHA), files=at)


def taken(got):
    store_ = _store()
    assert _end(store_, "work-pushed", facts=got)["went"] == "review"


def refused(got, words):
    store_ = _store()
    with pytest.raises(Refused, match=words):
        _end(store_, "work-pushed", facts=got)
    assert store_.writes == 0


OTHER = {("docs/ledger/TD-8.md", HEAD): "## TD-8: Another\n\n**Priority:** Low\n\n**Why:** It.\n"}
# the entry a build files for what it left: added, so the default branch holds no file of it
TWO = entry("TD-9", (B,))
REST = {("docs/ledger/TD-9.md", HEAD): entry("TD-9", (B,))}


@pytest.mark.parametrize(
    "end",
    [
        "tested — tests/test_a.py::test_refusal",
        "removed — `b.py:3` is the one caller and refuses it first",
        "excused — only the live systemd answers it",
        "fixed",
        "gone — the function went with #13",
        "filed as TD-8",
        "left to TD-9",
    ],
)
def test_an_archived_entry_whose_every_line_has_an_end_is_taken(end):
    lines = ended((A, end), (B, "left to TD-9" if end.startswith("left") else "fixed"))
    if end.startswith("left"):
        lines = ended((A, "fixed"), (B, end))
    taken(forge(entry(lines=lines), more={**OTHER, **REST}))


@pytest.mark.parametrize(
    ("end", "words"),
    [
        (None, "`- src/a.py:4 .*` has no end"),
        ("deleted — why", "none of the ends"),
        ("tested", "`tested` with nothing after it"),
        ("removed —", "`removed` with nothing after it"),
        ("excused because", "`excused` with nothing after it"),
        ("gone", "`gone` with nothing after it"),
        ("fixed later", "`fixed` stands alone"),
        ("fixed — the wording", "`fixed` stands alone"),
        ("filed as", "no entry's id"),
        ("filed as TD-55", "TD-55, which the ledger at your head does not hold"),
        ("left to TD-55", "TD-55, which the ledger at your head does not hold"),
        ("left to TD-8, TD-9", "naming two ids"),
    ],
)
def test_a_line_with_no_end_or_a_wrong_one_is_refused_naming_it(end, words):
    first = A if end is None else f"{A} → {end}"
    refused(forge(entry(lines=(first, f"{B} → fixed")), more={**OTHER, **REST}), words)


@pytest.mark.parametrize(
    "head",
    [
        entry(lines=ended((A, "fixed"))),  # lacks B, as where an audit added it after the branch was made
        entry(lines=ended((A, "fixed"), (B.replace("wait", "pause"), "fixed"))),  # reworded
    ],
)
def test_a_line_of_the_default_branchs_copy_that_the_head_lacks_or_rewords_is_refused(head):
    refused(forge(head), "src/b.py — no test runs the wait.* is not at your head")


def test_a_head_with_the_group_taken_off_is_still_held_to_the_default_branchs_lines():
    refused(forge(entry(lines=(A, B), group="")), "has no end")


def test_an_entry_filed_in_the_same_pull_request_is_held_by_its_own_lines_alone():
    taken(forge(entry(lines=ended((A, "fixed"), (B, "fixed"))), base=None))
    refused(forge(entry(lines=(A, f"{B} → fixed")), base=None), "has no end")


@pytest.mark.parametrize("base", [entry(lines=(C,)), None])
def test_a_finding_whose_own_words_hold_an_arrow_is_read_right(base):
    taken(forge(entry(lines=ended((C, "fixed"))), base=base))
    refused(forge(entry(lines=(C,)), base=base), "has no end")
    assert findings.split(f"{C} → tested — a → b") == (C, "tested — a → b")
    assert findings.split(f"{C} → tested — a → b", [C]) == (C, "tested — a → b")


# a cause is words verbatim from a file, which may hold `) → ` itself, a word of an end after it too
@pytest.mark.parametrize(
    "line",
    [
        "- d.md:1 — names the wrong next stage (Cause: d.md (takes `any`) → merge)",
        "- d.md:2 — stops short (Cause: d.md (a walk) → fixed point)",
    ],
)
def test_a_finding_whose_own_words_hold_a_bracket_then_an_arrow_is_read_whole(line):
    base = entry(lines=(line, B))
    for end in ("fixed", "tested — a → b"):
        taken(forge(entry(lines=ended((line, end), (B, "fixed"))), base=base))
        taken(forge(entry(lines=ended((line, end), (B, "fixed"))), base=None))
    lines = ended((line, "left to TD-9"), (B, "fixed"))
    rest = {("docs/ledger/TD-9.md", HEAD): entry("TD-9", (line,))}
    taken(forge(entry(lines=lines), base=base, more=rest))
    refused(forge(entry(lines=(line, f"{B} → fixed")), base=base), "has no end|none of the ends|stands alone")


@pytest.mark.parametrize("end", ["filed as TD-7", "filed as TD-007", "left to TD-7"])
def test_an_end_that_names_the_entry_itself_is_refused(end):
    refused(forge(entry(lines=ended((A, "fixed"), (B, end)))), "itself")


@pytest.mark.parametrize("base", [entry(lines=(A, "", B)), BASE, None])
def test_a_line_after_a_blank_line_is_a_line_of_the_list(base):
    refused(forge(entry(lines=(f"{A} → fixed", "", B)), base=base), "src/b.py .* has no end")
    taken(forge(entry(lines=(f"{A} → fixed", "", f"{B} → fixed")), base=base))


def test_a_line_after_a_blank_line_of_the_default_branchs_copy_is_held_to():
    refused(forge(entry(lines=ended((A, "fixed"))), base=entry(lines=(A, "", B))), "is not at your head")


def test_the_entry_left_to_is_read_past_a_blank_line():
    rest = entry("TD-9", (B, "", C))
    lines = ended((A, "fixed"), (B, "left to TD-9"), (C, "left to TD-9"))
    taken(left(lines, rest=rest))


def test_the_list_ends_at_the_next_header_and_a_rule_is_no_line():
    after = "**Log:**\n- 2026-12-27: filed\n"
    assert findings.lines_of(entry(lines=(A, "", B, "", "---", ""), extra=after)) == [A, B]
    assert findings.lines_of(entry(lines=("", A))) == [A]  # the list may start under its header


def left(head_lines, *, rest=TWO, more=None):
    at = {("docs/ledger/TD-9.md", HEAD): rest} if rest else {}
    return forge(entry(lines=head_lines), more={**at, **(more or {})})


def test_left_to_takes_one_new_entry_of_the_same_kind_holding_the_lines():
    taken(left(ended((A, "fixed"), (B, "left to TD-9"))))


def test_the_new_entry_a_list_is_left_to_is_offered_as_any_new_entry_is():
    text = entry("TD-9", (B,))  # as the build files it: no end, no gate, no record
    (row,) = ledger.entries(text)
    ready = entry_facts(text=text, entry=row, may_start=True, within_size=True)
    reading = reading_on(None, ready)
    assert reading is not None and reading.pickable and reading.group == "tests"
    act = choose(None, reading)
    assert act is not None and act.name == "offer"


def test_left_to_is_refused_where_every_line_has_it():
    refused(left(ended((A, "left to TD-9"), (B, "left to TD-9")), rest=entry("TD-9", (A, B))), "every line is")


def test_left_to_is_refused_where_two_entries_are_named():
    other = {("docs/ledger/TD-10.md", HEAD): entry("TD-10", (C,))}
    lines = ended((A, "fixed"), (B, "left to TD-9"), (C, "left to TD-10"))
    refused(left(lines, more=other), "left to TD-10 and TD-9")


@pytest.mark.parametrize(
    ("rest", "more", "words"),
    [
        (entry("TD-9", (B,)), {("docs/ledger/TD-9.md", BASE_SHA): entry("TD-9", (B,))}, "this pull request adds"),
        (entry("TD-9", (B,), group="documents — wording"), None, "the kind `documents`"),
        (entry("TD-9", (B,), group=""), None, "no `Group:`"),
        (entry("TD-9", (A,)), None, "lacks the line `- src/b.py"),
        (entry("TD-9", (B.replace("wait", "pause"),)), None, "lacks the line"),
    ],
)
def test_left_to_is_refused_where_the_entry_named_is_not_the_new_one_for_those_lines(rest, more, words):
    refused(left(ended((A, "fixed"), (B, "left to TD-9")), rest=rest, more=more), words)


def test_an_entry_left_behind_the_persons_last_step_is_held_to_the_same():
    readme = {("docs/ledger/README.md", BASE_SHA): "# Ledger\n\nLedgerboard: 4\nPeople: paul\n"}
    step = "**Last step:** Deploy it.\n"

    def behind(lines):
        head = entry(lines=lines, extra=step).replace("**Why:**", "**Blocked by:** step (paul)\n\n**Why:**")
        head = head.replace("\n\n**Blocked by:**", "\n**Blocked by:**")
        return forge(head, more=readme, files=("docs/ledger/TD-7.md",), head_path="docs/ledger/TD-7.md")

    refused(behind((A, B)), "has no end")
    taken(behind(ended((A, "fixed"), (B, "fixed"))))


def test_an_entry_with_no_group_and_a_live_check_are_checked_as_before():
    plain = entry(group="")
    taken(forge(plain, base=plain))
    check = entry(kind="live-check #40")
    taken(forge(check, base=check))


def test_a_build_whose_next_is_a_build_is_checked_as_before():
    doc = {"name": "t", "stages": [{"name": "Build", "does": "build", "work-pushed": "more"},
                                   {"name": "More", "does": "build"}]}  # fmt: skip
    assert _end(_store(), "work-pushed", facts=forge(entry()), doc=doc)["went"] == "more"


def test_a_ledger_kept_as_one_file_is_read_entry_by_entry():
    live = entry("TD-6", (C,)) + entry("TD-7", (A, B))
    archive = entry("TD-7", ended((A, "fixed"), (B, "fixed"))) + entry("TD-5", (C,))
    files = {"docs/technical_debt.md": live, "docs/technical_debt_archive.md": archive}
    got = findings.entry_text(files.get, "docs/technical_debt.md", "TD-7")
    assert findings.lines_of(got) == [A, B]  # the open copy, and no other entry's lines
    del files["docs/technical_debt.md"]
    got = findings.entry_text(files.get, "docs/technical_debt.md", "TD-7")
    assert findings.lines_of(got) == list(ended((A, "fixed"), (B, "fixed")))
    assert findings.entry_text(files.get, "docs/technical_debt.md", "TD-7", archived=False) is None


# -- what the sessions are told --------------------------------------------------------------------------------

STOP = "This entry is a list of findings that are worked together."
REVIEWER = "Read each line's end against the change."
THREE = "A line no test runs ends in one of three ways"


def text(world_, key, **work):
    return made(world_, builtin("build-review"), key, stage_start.Work("TD-7", **work)).launch.prompt


def test_the_build_of_a_group_is_told_when_to_stop_the_ends_and_how_the_rest_is_filed(world):  # noqa: F811
    got = text(world, "build", group="documents")
    assert STOP in got and "about 500 lines" in got and REVIEWER not in got and THREE not in got
    for end in findings.ENDS:
        assert f"` → {end}" in got
    assert "ledger.py edit TD-7 --section Findings" in got and "closes the entry to edits" in got
    assert "`ao td reserve`" in got and "ledger.py new --id TD-n" in got and "--section Group" in got
    assert "made to wait for the new one" in got
    assert got.index(STOP) < got.index("## Your brief")


def test_the_review_of_a_group_is_told_the_reviewers_words(world):  # noqa: F811
    got = text(world, "review", group="documents")
    assert REVIEWER in got and STOP not in got and THREE not in got


@pytest.mark.parametrize("key", ["build", "review"])
def test_a_group_of_the_kind_tests_is_told_the_three_ways(world, key):  # noqa: F811
    got = text(world, key, group="tests")
    assert THREE in got and "A check on what comes from outside is never removed as unreachable" in got


@pytest.mark.parametrize("work", [{}, {"group": "tests", "job": True}, {"group": "tests", "live_check": True}])
@pytest.mark.parametrize("key", ["build", "review"])
def test_no_other_session_is_told_any_of_it(world, key, work):  # noqa: F811
    got = text(world, key, **work)
    assert STOP not in got and REVIEWER not in got and THREE not in got


def test_a_design_stage_is_told_none_of_it(world):  # noqa: F811
    got = made(world, builtin("design-wise"), "design", stage_start.Work("TD-7", group="tests")).launch.prompt
    assert STOP not in got and THREE not in got


def test_the_group_is_read_from_the_entry_and_reaches_the_stages_session(store):  # noqa: F811
    reading = reading_on(None, entry_facts(text=entry(), ledger=EntryLedger("open")))
    assert reading is not None and reading.group == "tests"
    ready = replace(Reading(pickable=True, may_start=True, within_size=True), group=reading.group)
    got, started, _ = offer_it(store, ready)
    assert got.made and started[0][1].group == "tests" and started[0][1].entry == TID
