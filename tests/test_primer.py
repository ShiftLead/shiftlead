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
    """TD-2504: after the cut-over the home's tick starts a stage's, an audit's and a job's session (§4.9c, §4.9d
    *How each one runs*) and nothing starts a team on work appearing (§4.9d *When it runs*); each ends by
    `ao stage end`; rules 1 to 5 act on the three rule-3 seats and the director alone (§4.9e), so nothing restarts
    any other session. The primer points there and cites no `on_work`."""
    text = " ".join(_text().split())
    assert "on_work" not in text, "the primer cites the first shape's on-work start"
    assert "starts nothing new by itself" not in text
    assert "A stage's session, an audit's run and a job's session" in text
    assert "each a job with a record of its own, §4.9d *How each one runs*)" in text
    assert "(§4.9c *The home acts only where no session will*)" in text
    assert "(§4.9d *When it runs*)" in text
    assert "the tech lead (you), the sweeper and the prompts seat — and the director" in text
    assert "§6 rules 1 to 5 act on no session but those four seats'** (§4.9e)" in text
    assert "an audit waits for its next clock and the person is told" in text
    assert "A stage's, an audit's or a job's session ends by **`ao stage end <outcome>`**" in text
    assert "(§4.9c *An outcome is the session's word, checked*" in text
    assert "*Lost* or *Silent*" in text
    assert "restarts such a session's exit" not in text, "rule 1 restarts no session outside a flow after the cut-over"
    assert "is restarted by nothing since the cut-over" in text
    flows, switch, teams = section("4.9c"), section("4.9e"), section("4.9d")
    assert "**The home acts only where no session will.**" in flows, "the paragraph the primer cites has moved"
    assert "**An outcome is the session's word, checked.**" in flows, "the paragraph the primer cites has moved"
    assert "#### When it runs" in teams, "the heading the primer cites has moved"
    assert "**How each one runs: three are seats, two are jobs" in teams, "the paragraph the primer cites has moved"
    assert "A stage's and an audit's session is ruled by §4.9c alone" in switch
    assert "**Rule 3 stays, for three built-in seats and the director.**" in switch
    assert "at its second loss the audit waits for its next clock and the person is told" in " ".join(flows.split())


def test_the_team_recipe_counts_this_files_pointer_checks_and_not_the_whole_file():
    """TD-2684: `ao team --skill` (*A techlead's primer*) names this file's pointer checks as the ones to copy; its
    count is theirs, and it says the file holds other tests besides, so it never reads as the whole file."""
    tests = re.findall(r"^def (test_\w+)\(", Path(__file__).read_text(encoding="utf-8"), re.M)
    pointers = [t for t in tests if t.startswith("test_every_")]
    words = {3: "three", 4: "four", 5: "five", 6: "six"}
    recipe = " ".join((REPO / "src" / "shiftlead" / "team_skill.md").read_text(encoding="utf-8").split())
    assert f"`tests/test_primer.py` holds {words[len(pointers)]} pointer checks" in recipe
    assert len(tests) > len(pointers), "the recipe says the file holds other tests"
    assert "Its other tests hold this repo's primer to its own wording" in recipe
