"""The techlead's primer (design §4.9b, TD-075 step 1b) is an index: a techlead reads it cold and
follows its pointers, so a pointer that leads nowhere misdirects every answer after it. This holds
the section numbers, the paths and the ledger ids it names to ones that exist — it cannot hold the
prose to the truth, which is why the primer is never cited as a source."""

import re
from pathlib import Path

from conftest import repo_ledger
from design_doc import section, whole

REPO = Path(__file__).resolve().parents[1]
PRIMER = REPO / "docs" / "briefs" / "techlead-context.md"


def _text() -> str:
    return PRIMER.read_text(encoding="utf-8")


def test_every_design_section_the_primer_names_exists():
    design = whole()
    headings = set(re.findall(r"^#{2,3} (\d+(?:\.\d+[a-z]?)?)[. ]", design, flags=re.M))
    named = set(re.findall(r"§(\d+(?:\.\d+[a-z]?)?)", _text()))
    assert named, "the primer names no section at all"
    assert not named - headings, f"sections the design does not have: {sorted(named - headings)}"


def test_every_invariant_the_primer_names_exists():
    body = section("9")
    have = set(re.findall(r"^(\d+)\. ", body, flags=re.M))
    named = set(re.findall(r"invariant (\d+)", _text()))
    assert named and not named - have, f"invariants the design does not have: {sorted(named - have)}"


def test_every_path_the_primer_names_exists():
    paths = {
        p
        for p in re.findall(r"`((?:docs|src|scripts|tests|\.claude)/[^`<>* ]+)`", _text())
        if "<" not in p and "NNN" not in p
    }
    assert paths
    missing = sorted(p for p in paths if not (REPO / p).exists())
    assert not missing, f"paths that do not exist: {missing}"


def test_every_ledger_entry_the_primer_names_exists():
    have = set(re.findall(r"^## (TD-\d+)", "\n".join(repo_ledger()), flags=re.M))
    named = set(re.findall(r"\bTD-\d+\b", _text()))
    assert named and not named - have, f"ledger entries that do not exist: {sorted(named - have)}"


def test_the_primer_points_at_where_teams_and_held_paths_are_defined_today():
    """TD-2436: a team is `settings.yml`'s after the cut-over (§4.9d) and the protected files
    are `.shiftlead.yml`'s `held:`, read by a flow's `only-when: protected-files` stage (§4.9c); the primer
    points there and states no `org.yml` review rule, which no install writes any more."""
    text = " ".join(_text().split())
    assert "A team is `settings.yml`'s since the cut-over** (§4.9d" in text
    assert "protected files are listed in `.shiftlead.yml`'s top-level `held:`" in text
    assert "the team's flow's to say** (design §4.9c)" in text
    assert "review: {reader" not in text, "the primer states the first shape's `org.yml` review rule"
    assert not re.search(r"org\.yml`? defines[^.]*teams", text), "the primer says org.yml defines teams"
    assert "every session is" not in text.lower(), "audits, jobs and seats hold no stage"
    assert "`only-when: protected-files`" in text, "`held:` alone decides no read; the flow's stages do"
    assert "What is the repo's: `held:`" in section("4.9c"), "the heading the primer cites has moved"


def test_the_primer_says_what_starts_and_ends_a_stage_session_today():
    """TD-2504: after the cut-over the home's tick starts a stage's session (§4.9c) and nothing
    starts a team on work appearing (§4.9d *When it runs*); a stage's session ends by `ao stage end`,
    with rules 1 to 5 never acting on it (§4.9e). The primer points there and cites no `on_work`."""
    text = " ".join(_text().split())
    assert "on_work" not in text, "the primer cites the first shape's on-work start"
    assert "starts nothing new by itself" not in text
    assert "A stage's session and an audit's run are started by the home's tick" in text
    assert "(§4.9c *The home acts only where no session will*)" in text
    assert "(§4.9d *When it runs*)" in text
    assert "§6 rules 1 to 5 never act on a stage's or an audit's session** (§4.9e)" in text
    assert "**`ao stage end <outcome>`** (§4.9c *An outcome is the session's word, checked*)" in text
    assert "*Lost* or *Silent*" in text
    flows, switch, teams = section("4.9c"), section("4.9e"), section("4.9d")
    assert "**The home acts only where no session will.**" in flows, "the paragraph the primer cites has moved"
    assert "**An outcome is the session's word, checked.**" in flows, "the paragraph the primer cites has moved"
    assert "#### When it runs" in teams, "the heading the primer cites has moved"
    assert "A stage's and an audit's session is ruled by §4.9c alone" in switch
