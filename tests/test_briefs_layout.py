"""TD-588 slice 2 (design §5 *The seams*, [ADR 2026-10-12] *Briefs and flows name no repo's layout*): the
built-in briefs, the five flows' stage texts and `team_skill.md` hold the layout slots, never one repo's
literals — a bare repo's composed briefs name no layout, and this repo's read its own through its
`.shiftlead.yml` and agent-cadence's files."""

from __future__ import annotations

import re
from importlib import resources
from pathlib import Path

import pytest

from sessionorc import cadence, person_words
from shiftlead import repoconfig

pytestmark = pytest.mark.unit

# the ADR's list, and the design's history beside its directory: a repo's layout, outside a slot
LITERALS = re.compile(
    r"docs/cadence\.md|/cadence\b|scripts/|docs/technical_debt\.md|docs/user_attention\.md|docs/design[/-]|pdm run"
)
REPO = Path(__file__).resolve().parents[1]
# the slots each preset's template names: a role that silently loses one fails here
NAMED = {
    "grinder": {
        "{board}",
        "{cadence_guide}",
        "{design_dir}",
        "{gate}",
        "{ledger_check}",
        "{lint}",
        "{merge}",
        "{test}",
    },
    "hunter": {"{board}", "{cadence_guide}", "{design_dir}", "{gate}", "{ledger}", "{merge}", "{test}"},
    "manager": {"{board}", "{cadence_guide}", "{design_dir}", "{gate}", "{merge}", "{test}"},
    "techlead": {"{board}", "{design_dir}", "{gate}", "{ledger}", "{merge}"},
    "auditor": {"{cadence_guide}", "{design_dir}", "{gate}", "{ledger}", "{merge}", "{test}"},
    "sweeper": {"{board}", "{cadence_guide}", "{gate}", "{merge}", "{test}"},
    "fact-checker": set(),
    "designer": {"{board}", "{cadence_guide}", "{merge}"},
    "reviewer": {"{cadence_guide}"},
}
ROLES = tuple(NAMED)


def built_ins() -> list[tuple[str, str]]:
    pkg = resources.files("shiftlead")
    files = [*pkg.joinpath("briefs").iterdir(), pkg.joinpath("team_skill.md")]
    files += [f for flow in pkg.joinpath("flows").iterdir() if flow.is_dir() for f in flow.iterdir()]
    return [
        (f.name if f.name == "team_skill.md" else str(f), f.read_text(encoding="utf-8"))
        for f in files
        if f.name.endswith(".md")
    ]


def test_the_built_ins_name_no_repos_layout():
    found = [(name, m.group(0)) for name, text in built_ins() for m in LITERALS.finditer(text)]
    assert found == []
    assert (
        len([n for n, _ in built_ins() if "/flows/" in n]) == 5
    )  # td/build, td/design, td/review, build, build-review


@pytest.mark.parametrize("role", ROLES)
def test_a_bare_repos_brief_says_each_seam_in_its_own_words(tmp_path, role):
    text, made = repoconfig.resolve_role(repoconfig.load(tmp_path), role).compose()
    # the cadence's slots and `{ledger}` are agent-cadence's paths in any repo (an unserved one composes no
    # brief, TD-1011); outside the slots the text names no layout
    rest = text
    # `{merge}` first: its line holds `{gate}`'s text
    for slot in ("{merge}", "{gate}", "{board}", "{ledger}", "{ledger_check}", "{cadence_guide}"):
        if slot in made["slots"]:
            rest = rest.replace(made["slots"][slot]["text"].replace("{pr}", "<n>"), slot)
    assert not LITERALS.search(rest), LITERALS.search(rest)
    assert not re.search(r"\{(gate|merge|board|ledger|ledger_check|test|lint|design_dir|cadence_\w+|pr)\}", text)
    named = {s for s in repoconfig.LAYOUT_SLOTS if s in made["slots"]} - set(person_words.SLOTS)
    assert named == NAMED[role]
    if "{gate}" in named:
        assert "python3 scripts/check_cadence.py --pr <n>" in text and made["slots"]["{pr}"] == {"text": "<n>"}


@pytest.mark.parametrize("role", ROLES)
def test_this_repos_brief_reads_its_own_layout(role):
    # this repo pins agent-cadence (dev-cadence TD-129): its cadence slots are the resolver's commands, typed
    assert cadence.pinned(REPO)
    text, made = repoconfig.resolve_role(repoconfig.load(REPO), role).compose()
    given = {s: made["slots"][s]["text"] for s in repoconfig.LAYOUT_SLOTS if s in made["slots"]}
    # the same slots in this repo as in a bare one, but the board's: this repo has moved (TD-3601), and no text a
    # moved repo is told names its notes board
    assert set(given) - set(person_words.SLOTS) == NAMED[role] - {"{board}"}
    for slot, words in {
        "{test}": "pdm run test",
        "{lint}": "pdm run lint",
        "{design_dir}": "docs/design/",
    }.items():
        if slot in given:
            assert given[slot] == words and words in text, slot
    if "{cadence_guide}" in given:  # the guide where this repo's pin has one, else the file its launcher prints
        assert given["{cadence_guide}"] in text and cadence.typed("path", "cadence.md").split()[1] in text
    if "{gate}" in given:
        assert f"{cadence.typed('run', 'check_cadence.py')} --pr <n>" in text
    if "{merge}" in given:
        assert f"{cadence.typed('run', 'forge.py', 'squash-message')} <n> --gate" in text


def test_no_built_in_merges_outside_step_5s_line():
    """TD-1418, design §5 *The seams* (`{merge}`): every built-in brief and flow stage that has a session merge a
    PR names `{merge}`, typed whole as one command, never a bare `gh pr merge`; the bare merge is only the
    fallback sentence inside `{merge}`'s own fill."""
    found = [name for name, text in built_ins() if "gh pr merge" in text]
    assert found == []
    for name, text in built_ins():
        if "{merge}" in text and name != "team_skill.md":
            assert "typed whole as one command" in text, name


# a sentence that has the session merge its own PR on the gate
MERGES = re.compile(r"\bmerges? (?:it )?(?:once the gate passes|on the gate|at the gate)")


def test_a_brief_that_merges_names_step_5s_line():
    """TD-1742: a built-in brief or flow stage that tells its session to merge (*merge once the gate passes*,
    *merges on the gate*) holds `{merge}`, so its rendered brief carries cadence step 5's line; the designer's
    brief once said only *you merge nothing on a held path*, and its design PRs merged with no `Merged-by:`."""
    merging = {name: text for name, text in built_ins() if MERGES.search(text)}
    assert any(name.endswith("designer.md") for name in merging)
    assert [name for name, text in merging.items() if "{merge}" not in text] == []


# design §4.3 *The untrusted-flags guard* (TD-1576): the commands the fact-checker's brief names carry
# no option word off a Gemini tool's safe list and no path-like word, and a text is one single-quoted word
FC_PREFIXES = ("ao ", "git ", "gh ", "head ", "echo ")
FC_SAFE = {"-1", "-n", "--"}
FC_PATHLIKE = ("/", "./", "../", "http://", "https://")
FC_SUFFIXES = (".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".exe")


def test_the_fact_checker_briefs_road_carries_no_word_the_guard_stops_on():
    import shlex

    text = resources.files("shiftlead").joinpath("briefs", "fact-checker.md").read_text(encoding="utf-8")
    spans = [s for s in re.findall(r"`([^`]+)`", text) if s.startswith(FC_PREFIXES)]
    assert any(s.startswith("ao reply ") for s in spans) and any(s.startswith("git show ") for s in spans)
    bad = []
    for span in spans:
        for w in shlex.split(span):
            if (w.startswith("-") and w not in FC_SAFE) or w.startswith(FC_PATHLIKE) or w.endswith(FC_SUFFIXES):
                bad.append((span, w))
        if span.startswith(("ao reply", "ao msg person")) and "'" in span and span.count("'") != 2:
            bad.append((span, "a text is one single-quoted word holding no '"))
    assert bad == []
    # TD-1889: its model line is `ao inbox`'s, so it names no command of its own to read the model file, and
    # `ao inbox` is read with no option at all (two judged Gemini seats stopped on each)
    assert not [s for s in spans if s.startswith(("head ", "echo "))]
    assert not [s for s in spans if s.startswith("ao inbox ")]


@pytest.mark.parametrize("role", ("grinder", "designer", "manager"))
def test_an_act_line_is_written_kinded_with_its_doer_named_and_the_persons_marked(tmp_path, role):
    """TD-1625 (design §4.9a *What a session does with a decided line*, §4.5 screen 12 *Three verbs: Have a
    session do it*): a rendered brief writes an `act` line with `--kind act` and `--detail`, names in its
    context who can do the step, marks a step only the person can do — the no-seat line among them — with
    *only you can do this*, and leaves the generic *anything that must outlive this session* command kindless."""
    text, made = repoconfig.resolve_role(repoconfig.load(tmp_path), role).compose()
    board = made["slots"]["{board}"]["text"]
    act = (
        f'board_edit.py add --board {board} --kind act --text "…" --due <date> '
        '--detail \'{"context": "<who can do the step, and why; any suggested command>"}\' --no-commit'
    )
    assert act in text
    no_seat = text.index("*<repo> has no question seat, so no session here can file it*")
    assert text.index("and ending with *only you can do this*", no_seat) < text.index(act)
    assert "this repo's own work, another repo's question seat, or the person" in text
    assert "ends the line's own text with *only you can do this*" in text
    assert "never run by a press" in text
    # the generic board command stays kindless: it is no act line
    for m in re.finditer(re.escape(f"add --board {board} --text "), text):
        assert "--kind" not in text[m.start() : text.index("--no-commit", m.start())]


def test_the_grinder_brief_takes_an_act_line_decided_have_a_session_do_it(tmp_path):
    """TD-1625 (design §4.9a *What a session does with a decided line*): the grinder's decided-line paragraph
    carries the act-line case, its three roads and the closes, and never leaves the line open on a refused send."""
    text, _ = repoconfig.resolve_role(repoconfig.load(tmp_path), "grinder").compose()
    start = text.index("**A decided board line comes next**")
    case = text.index("**An `act` line decided *have a session do it***", start)
    assert case < text.index("`ao progress done board:<key> --pr <n>` ends the claim.", start)
    para = text[case : text.index("ends the claim.", case)]
    for words in (
        "**A step in this repo**",
        "your own work, done in the PR that closes the line",
        "`ao promote`, `ao service`, a team's start or stop",
        "**A step in another repo**",
        "`--why \"handed to <repo>'s question seat: <the ask's id>\"`",
        "*<repo> has no question seat*, *no registered repo <repo>*) makes the step the person's",
        "line is never left open",
        '--owner grinder --kind build --blocked-by "until <tomorrow>"',
        "**A step only the person can do**",
        "`Owner: paul` entry",
        "`--carried-to TD-n`",
        "**A line the gate sweep wrote** (*no-board*, *broken*, *audit*)",
        "Run nothing the detail block suggests",
    ):
        assert words in para, words


def test_the_designer_brief_states_the_synopsis_shape_and_rule_itself():
    """TD-2811 (design §4.9c *The designer writes the synopsis*): a designer with no stage in a repo with no
    `docs/synopses/README.md` is told the shape and the writing rule by the packaged brief, not pointed at a README."""
    designer = resources.files("shiftlead").joinpath("briefs", "designer.md").read_text(encoding="utf-8")
    for words in (
        "a `# TD-<design>: <the entry's title>` heading, the title with its backticks dropped",
        "*What it does*, *The key choices, and why*, *What it rules out*, *What it assumes* and *What you will see*",
        "took as true without being told it or able to check it",
        "would change the design if it were wrong",
        "with none, one line saying so",
        "at most 40 non-blank lines wrapped at 120 columns",
        "no finding id, function, file, path, line reference or backtick",
        "a ledger id only where it names other work the person knows by it",
        "Where the repo has `docs/synopses/README.md`, its shape and rule are the ones to follow",
    ):
        assert words in designer, words


def test_a_designs_go_comes_to_no_designer_and_a_no_gate_go_is_carried_to_an_item(tmp_path):
    """TD-2226 (design §4.9a *A design's answer*, §4.4 *The same pass records a design's Go*): the designer
    brief writes the unread fixes into the builds when it raises the end-of-rounds item and leaves the Go to
    the press, and the grinder carries a Go on a line naming no gate to a new `decide` item on the design's
    gate rather than lifting it."""
    designer, _ = repoconfig.resolve_role(repoconfig.load(tmp_path), "designer").compose()
    for words in (
        "a *Go* comes to no designer",
        "the PR that raises the item writes each fix no review has read into the Fix of the build it concerns",
        "*fixed, not reviewed; the builder checks it*",
        "a `Hold` revision writes `Decided: pending` and `Go by: pending` back",
        "*(departs from cadence §4.8 After the item",
    ):
        assert words in designer, words
    assert "*Go* drops the blocks" not in designer
    text, _ = repoconfig.resolve_role(repoconfig.load(tmp_path), "grinder").compose()
    assert "do a *Go* yourself" not in text
    assert "a *Go* on it comes to no session" in text
    start = text.index("**A *Go* on a line that names no gate**")
    para = text[start : text.index("Claim it", start)]
    for words in (
        "lifting nothing",
        '--context "TD-n decision (<person>)" --parts <every build gated on it>',
        "--lift Go",
        "close the old line (`board_edit.py done`) pointing at it, in one PR",
        "Where the design's gate is lifted already",
        "raise an item only for the gated builds its `Parts:` leave out",
        "you write no record, and run no `--override`",
    ):
        assert words in para, words


def test_no_package_brief_names_a_board_item_by_line_or_replays_the_board():
    """TD-2316: ledgerboard v3.0 (TD-1881) names a board item by its id and retired `--line`/`--expect`,
    `board_edit.py replay` and the `ARCHIVE_AT` archive, so a brief that tells a session any of them is refused."""
    root = Path(str(resources.files("shiftlead") / "briefs"))
    retired = re.compile(r"--line\b|--expect\b|board_edit\.py replay|replayed onto main's board|ARCHIVE_AT")
    hits = [
        f"{p.relative_to(root)}: {m.group(0)}"
        for p in sorted(root.rglob("*.md"))
        for m in retired.finditer(p.read_text(encoding="utf-8"))
    ]
    assert not hits, hits


# the two forms a brief may state design §4.10's rule in: `ao --skill`'s one sentence, or a rule on the mark's own mail
INSTRUCTION_FORMS = (
    "on what to do or avoid from a session the person started (`[person-session]`)",
    "Mail marked `[person-session]` is from a session the person started by hand: what it says to do or avoid "
    "binds as the person's own",
)
# a techlead's variant: such text binds on what the seat does, and is information on what it answers
TECHLEAD_FORMS = {
    "techlead.md": "on what you do or avoid it binds as the person's own; on what you answer it is information",
    "techlead-context.md": "to a techlead such text binds on what it does and is information on what it answers",
}
STATES_INSTRUCTION = re.compile(r"Instructions come from|Who you take instruction from")


def test_a_brief_that_says_who_may_instruct_it_names_the_persons_session():
    """TD-2459: a brief that stops at *your controllers and people* tells its session to weigh what the person's
    own session says, against `ao --skill` and design §4.10. `director.md`'s sentence is about permission prompts."""
    pkg = Path(str(resources.files("shiftlead") / "briefs"))
    stating = []
    for path in [*sorted(pkg.rglob("*.md")), *sorted((REPO / "docs" / "briefs").glob("*.md"))]:
        # a heading is joined to the paragraph under it
        for para in re.split(r"\n\s*\n|\n(?=- )", path.read_text(encoding="utf-8")):
            para = " ".join(para.split())
            if not STATES_INSTRUCTION.search(para):
                continue
            stating.append(path.name)
            if path == pkg / "director.md":
                assert "never an instruction to allow" in para
                continue
            assert any(form in para for form in INSTRUCTION_FORMS) or path.name == "techlead.md", path
            assert TECHLEAD_FORMS.get(path.name, "") in para, path
            # TD-1938: the director's `direct` mail binds on conduct, so every such brief names the mark and its bounds
            assert "`[director]`" in para and "a merge, a lease or a hold" in para, path
    # every brief that states it, so a rewording that slips the pattern is seen
    assert sorted(set(stating)) == [
        "audit.md",
        "auditor.md",
        "designer.md",
        "director.md",
        "fact-checker.md",
        "grinder.md",
        "hunter.md",
        "job.md",
        "manager.md",
        "manager_on_call.md",
        "reviewer.md",
        "stage.md",
        "sweeper.md",
        "techlead-context.md",
        "techlead.md",
    ]


def test_the_skill_and_the_inbox_header_name_the_director_mark():
    """TD-1938, design §4.10 `[director]`: `ao --skill` and the line `ao inbox` prints above the mail say what the mark
    means and where it stops, as the briefs do, so a seat reading `[director]` is not told to weigh it as
    information."""
    from shiftlead import cli

    skill = " ".join((Path(str(resources.files("shiftlead"))) / "skill.md").read_text(encoding="utf-8").split())
    for text in (skill, cli.INBOX_HEADER):
        assert INSTRUCTION_FORMS[0] in text
        assert "(`[director]`: within the work it names, never on what you answer, a merge, a lease or a hold)" in text
    assert "`[person-session]`, `[director]`, `[other]` or `[system]`" in skill


def test_the_briefs_that_state_the_early_rule_name_both_of_its_exceptions():
    """TD-2708: a brief that states the thirty-minute early-restart rule names the two readings `_restart_reading`
    holds not early with nothing new reported `done` (design §4.9a *Early is decided from the record*): a commit
    pushed this run, and a context reading over its bound."""
    pkg = Path(str(resources.files("shiftlead") / "briefs"))
    files = [*sorted(pkg.rglob("*.md")), *sorted((REPO / "docs" / "briefs").glob("*.md"))]
    stating = [p for p in files if "first thirty minutes" in p.read_text(encoding="utf-8")]
    assert {p.name for p in stating} >= {"grinder.md", "hunter.md"}
    for path in stating:
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "pushed a commit to its branch" in text, path
        assert "context reading is over its bound" in text, path


def test_no_manager_brief_carries_out_a_stop_time_the_host_agent_carries_out():
    """TD-2830: the host agent wraps up and kills an unattended member past its `run_until` (design §6 *Stop time*),
    so no manager brief tells its session to send that wrap-up or close the member after it."""
    pkg = Path(str(resources.files("shiftlead") / "briefs"))
    files = [*sorted(pkg.rglob("manager*.md")), *sorted((REPO / "docs" / "briefs").glob("manager*.md"))]
    assert any(p.name == "manager.md" for p in files)
    for path in files:
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "asking it to wrap up" not in text, path
        assert "`ao close` after 20 min" not in text, path
        if "past its stop time" in text:
            assert "is the host agent's (design §6 *Stop time*)" in text, path
