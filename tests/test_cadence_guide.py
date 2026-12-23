"""The role's one-page guide in a brief (design §4.8 *A brief carries its role's guide to the cadence*, §5 *What the
cadence's guide slot holds*, §4.9c *Where the flow does a step the cadence gives the session*, TD-3452, TD-3588)."""

from __future__ import annotations

import re
from importlib import resources
from types import SimpleNamespace

import pytest
from test_stage_audit_start import fixing
from test_stage_start import builtin

from sessionorc import brief, cadence
from shiftlead import flow3, repoconfig, stage_audit_start, stage_job, stage_job_start, stage_start, teams

pytestmark = pytest.mark.unit

HEADING = "## The cadence's rules"
ENDS = ("## This stage, and how it ends", "## This job, and how it ends", "## This run, and how it ends")
BOARD = stage_job.new_job("board-answers", "1a2b3c4d", "t", "2026-11-24")


def guide_file(name: str) -> str:
    return (
        "<!-- SYNCED FILE — canonical copy: agent-cadence\n     Edit it there. -->\n\n"
        f"# Guide: {name}\n\nYou are a {name}.\n\n## Before you start\n\n```\n# a comment in a fence\n```\n"
    )


def pin(root, monkeypatch, tree, why="it cannot be fetched"):
    """Make `root` a pinned repo whose tree is `tree` (None: it does not resolve)."""
    (root / "docs").mkdir(exist_ok=True)
    (root / "docs" / "cadence.toml").write_text(f'[agent-cadence]\nsource = "/src"\nref = "{"a" * 40}"\n')
    monkeypatch.setattr(cadence, "tree", lambda _root, *_a: (tree, None if tree else why))


def payload(tmp_path, *names):
    tree = tmp_path / "tree"
    (tree / "docs" / "guides").mkdir(parents=True, exist_ok=True)
    for name in names:
        (tree / "docs" / "guides" / f"{name}.md").write_text(guide_file(name))
    return tree


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".shiftlead.yml").write_text("{}\n")
    org = SimpleNamespace(
        checkout=lambda _repo, _host: str(root), roles={}, project_of=lambda repo: repo, checkouts={"r": str(root)}
    )
    return org, SimpleNamespace(name="t", repo="r", members=[]), root


def stage(world, flow, key, work=None):
    org, team, _ = world
    work = work or stage_start.Work("TD-7")
    return stage_start.launch(org, team, builtin(flow), key, work, host="h", here="h").launch


def block(prompt: str) -> str:
    """What the section holds: from its heading to the next of the brief's own."""
    return prompt.split(f"\n{HEADING}\n\n", 1)[1].split("\n\n## ", 1)[0]


def test_each_session_of_a_flow_composes_with_its_roles_guide_in_its_place(world, tmp_path, monkeypatch):
    org, team, root = world
    pin(root, monkeypatch, payload(tmp_path, *repoconfig.GUIDES))
    job = stage_job_start.launch(org, team, builtin("build-review"), BOARD, "sonnet", host="h", here="h").launch
    audit = stage_audit_start.launch(org, team, builtin("design-wise"), "Docs audit", host="h", here="h").launch
    for x, guide in (
        (stage(world, "build-review", "build"), "builder"),
        (stage(world, "design-wise", "design"), "designer"),
        (stage(world, "build-review", "review"), "reviewer"),
        (audit, "auditor"),
        (job, "builder"),
    ):
        said = block(x.prompt)
        assert said.startswith("These are the rules work here goes by: agent-cadence's one-page guide"), guide
        assert f"### Guide: {guide}\n" in said and "#### Before you start" in said
        assert "<!--" not in said and "\n# a comment in a fence\n" in said
        assert f"`{cadence.typed('rule', '4.8.2')}`" in said
        assert f"`{cadence.typed('path', 'procedures/cadence.md')}`" in said
        at = x.prompt.index(HEADING)
        assert x.prompt.count(HEADING) == 1
        ends = min(x.prompt.index(h) for h in ENDS if h in x.prompt)
        assert at < ends < x.prompt.index("## Your own rules")
        assert "{cadence" not in x.prompt


def test_a_person_started_members_section_stands_before_their_own_rules(tmp_path):
    for name in ("grinder", "hunter", "manager", "auditor", "sweeper", "designer"):
        text = repoconfig.resolve_role(repoconfig.load(tmp_path), name).brief_text()
        assert text.index(HEADING) < text.index("## Your own rules"), name
        assert "§1–§4" in block(text) and "§1–§4" not in text.split(HEADING)[0], name


def test_a_tree_without_the_roles_guide_gives_the_older_words(world, tmp_path, monkeypatch):
    _, _, root = world
    pin(root, monkeypatch, payload(tmp_path, "builder"))
    assert "### Guide: builder" in block(stage(world, "build-review", "build").prompt)
    said = block(stage(world, "design-wise", "design").prompt)
    assert said == (
        f"The rules work here goes by are §1–§4 of the file `{cadence.typed('path', 'cadence.md')}` prints. Read them "
        "in parts: they are longer than one command shows. Where this brief says otherwise, follow the brief."
    )


def cfg_of(root, read=None, venv=None):
    cfg = repoconfig.load_text(None, root)
    cfg.read, cfg.venv = read, venv
    return cfg


def over_the_link(path):
    if path.is_dir():  # as a node's checkout refuses one: it is there
        raise OSError(f"node: {path.name}: not a regular file")
    return path.read_text(encoding="utf-8") if path.is_file() else None


def given(cfg, guide="designer"):
    return repoconfig.layout(cfg, guide=guide)[repoconfig.GUIDE_SLOT]


@pytest.mark.parametrize("read", [None, over_the_link])
def test_synced_copies_are_told_the_file_and_no_launcher(tmp_path, monkeypatch, read):
    monkeypatch.setattr(cadence, "tree", lambda *_a: pytest.fail("synced copies have no tree to ask for"))
    said = given(cfg_of(tmp_path, read))
    assert said.startswith("The rules work here goes by are §1–§4 of `docs/cadence.md`.")
    assert "agent_cadence" not in said and "agent-cadence" not in said
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "cadence.toml").write_text(f'[agent-cadence]\nsource = "/s"\nref = "{"a" * 40}"\n')
    (tmp_path / "docs" / "cadence-sync.lock").write_text("files_commit=x\n")  # a lock beside a pin keeps the copy
    assert given(cfg_of(tmp_path, read)) == said


def test_agent_cadences_own_source_names_its_files(tmp_path, monkeypatch):
    monkeypatch.setattr(cadence, "tree", lambda *_a: pytest.fail("the source's tree is its checkout's files/"))
    (tmp_path / "sync.sh").write_text("x\n")
    (tmp_path / "files" / "docs" / "guides").mkdir(parents=True)
    (tmp_path / "files" / "docs" / "guides" / "designer.md").write_text(guide_file("designer"))
    said = given(cfg_of(tmp_path))
    assert "### Guide: designer" in said and "`python3 files/scripts/cadence_rule.py 4.8.2`" in said
    assert "under `files/docs/`" in said
    assert "§1–§4 of `files/docs/cadence.md`" in given(cfg_of(tmp_path), "reviewer")  # no such guide there
    far = given(cfg_of(tmp_path, over_the_link))
    assert far.startswith("Run `cat files/docs/guides/designer.md`") and "`files/docs/cadence.md`" in far


def test_a_container_node_is_told_its_own_launcher(tmp_path, monkeypatch):
    pin(tmp_path, monkeypatch, payload(tmp_path, "designer"))
    said = given(cfg_of(tmp_path, venv="/shiftlead/venv"))
    assert "`/shiftlead/venv/bin/agent-cadence rule 4.8.2`" in said and "### Guide: designer" in said
    assert str(cadence.LAUNCHER) not in said


def unread(said: str) -> bool:
    command = f'cat "$({cadence.typed("path", "guides/designer.md")})"'
    return (
        said.startswith(f"Run `{command}` and work by the guide it prints.")
        and "If the first command is refused, this repo's agent-cadence has no such guide: The rules" in said
        and f"`{cadence.typed('path', 'cadence.md')}` prints" in said
    )


def test_a_tree_that_cannot_be_read_here_has_the_session_print_its_guide(tmp_path, monkeypatch):
    pin(tmp_path, monkeypatch, None)  # the pin does not resolve
    assert unread(given(cfg_of(tmp_path)))
    pin(tmp_path, monkeypatch, payload(tmp_path, "designer"))
    assert unread(given(cfg_of(tmp_path, over_the_link)))  # a checkout read across the link
    (tmp_path / "tree" / "docs" / "guides" / "designer.md").write_bytes(b"\xff\xfe")  # a guide that cannot be read
    assert unread(given(cfg_of(tmp_path)))


def test_none_of_those_fails_a_start(world, monkeypatch):
    _, _, root = world
    pin(root, monkeypatch, None)
    assert "Run `cat " in block(stage(world, "build-review", "build").prompt)


def test_a_guide_outside_the_five_is_refused_by_name(tmp_path):
    (tmp_path / ".shiftlead.yml").write_text("roles:\n  grinder: {guide: lead}\n")
    with pytest.raises(ValueError, match="grinder.guide: unknown guide 'lead' .known: builder, reviewer"):
        repoconfig.load(tmp_path)


def test_the_guide_is_layered_as_the_brief_is_and_a_role_directory_with_none_takes_session(tmp_path):
    guides = {n: repoconfig.resolve_role(repoconfig.RepoConfig(), n).guide for n in repoconfig.PRESETS}
    assert guides == {
        "grinder": "builder",
        "hunter": "auditor",
        "manager": "session",
        "techlead": "session",
        "auditor": "auditor",
        "sweeper": "session",
        "fact-checker": "session",
        "designer": "designer",
        "reviewer": "reviewer",
        "plain": "session",
    }
    org = {"grinder": {"guide": "reviewer"}}
    cfg = repoconfig.load(tmp_path)
    assert repoconfig.resolve_role(cfg, "grinder", org).guide == "reviewer"
    (tmp_path / ".shiftlead.yml").write_text("roles:\n  grinder: {guide: designer}\n")
    assert repoconfig.resolve_role(repoconfig.load(tmp_path), "grinder", org).guide == "designer"
    d = tmp_path / ".shiftlead" / "roles" / "scout"
    d.mkdir(parents=True)
    (d / "role.yml").write_text("lane: [free]\n")
    (d / "template.md").write_text("{repo}\n\n## Rules\n\n{cadence_guide}\n\nThen {cadence_rules}.\n")
    (tmp_path / ".shiftlead.yml").write_text("{}\n")
    role = repoconfig.resolve_role(repoconfig.load(tmp_path), "scout")
    assert role.guide == "session"
    text = role.compose()[0]  # its template's own slots: the block on its line, the phrase in its sentence
    assert "## Rules\n\nThe rules work here goes by" in text and "Then read docs/cadence.md §1–§4." in text
    (d / "role.yml").write_text("guide: auditor\n")
    assert repoconfig.resolve_role(repoconfig.load(tmp_path), "scout").guide == "auditor"


def test_a_supplement_that_names_the_phrase_still_gets_it_and_no_built_in_template_does(world):
    templates = [f for f in resources.files("shiftlead").joinpath("briefs").iterdir() if f.name.endswith(".md")]
    assert not [f.name for f in templates if "{cadence_rules}" in f.read_text(encoding="utf-8")]
    assert len([f for f in templates if "{cadence_guide}" in f.read_text(encoding="utf-8")]) == 10
    _, _, root = world
    (root / "rules.md").write_text("Rules: {cadence_rules}.\n")
    (root / ".shiftlead.yml").write_text("roles: {grinder: {brief: rules.md}}\n")
    assert "Rules: read docs/cadence.md §1–§4." in stage(world, "build-review", "build").prompt


def test_a_record_launched_before_the_slot_replays_its_stored_prompt(tmp_path):
    base = tmp_path / "grinder.md"
    base.write_text("{repo}\n\n{cadence_guide}\n")
    made = {"base": str(base), "slots": {"{repo}": {"text": "none"}}}
    with pytest.raises(brief.Unreadable, match=r"\{cadence_guide\}"):
        brief.fill(made)
    made["slots"]["{cadence_guide}"] = {"text": "the block of its launch"}
    assert brief.fill(made)[0] == "none\n\nthe block of its launch\n"


OWN = "run none of your own"
RUN_IT = "Before `work-pushed`, run the cadence's independent review"
ROUNDS = "This design's rounds are the flow's"
POSTS = "The home posts the cadence's `cadence-review:` line, from your outcome: post none."


def test_a_stage_is_told_which_of_the_cadences_steps_the_flow_does(world):
    read = stage(world, "build-review", "build").prompt
    assert OWN in read and "The home merges." in read and RUN_IT not in read and ROUNDS not in read
    alone = stage(world, "build", "build").prompt
    assert RUN_IT in alone and OWN not in alone and "The home merges." in alone
    review = stage(world, "build-review", "review").prompt
    assert POSTS in review and "`build-changing` is one that `--blocking` counts" in review
    assert OWN not in review and RUN_IT not in review and ROUNDS not in review
    for words in (stage_start.READ_BY_REVIEW, stage_start.REVIEW_LINE, stage_start.DESIGN_ROUNDS):
        assert "guide" not in words


@pytest.mark.parametrize("reviewed", [True, False])
def test_a_design_stage_is_told_the_rounds_verdict_and_go_are_not_its_steps(world, reviewed):
    org, team, _ = world
    doc = builtin("design-wise")
    text = stage_start.told(stage_start.stage_of(doc, "design"), "design", stage_start.Work("TD-7"),
                            adds_review=not reviewed)  # fmt: skip
    assert ROUNDS in text and "no verdict from `review_stats.py`" in text and "no Go asked for" in text
    assert (OWN in text.split(ROUNDS)[0]) is reviewed and (RUN_IT in text) is not reviewed


def test_a_live_check_a_review_stage_reads_runs_only_the_fact_check_of_check_waits(world):
    text = stage(world, "design-wise", "design", stage_start.Work("TD-7", live_check=True)).prompt
    assert ROUNDS not in text
    build = stage(world, "build-review", "build", stage_start.Work("TD-7", live_check=True)).prompt
    assert f"{OWN}, but for the fact-check a `check-waits` end asks for. The home merges." in build
    assert "check-waits`, but for" not in stage(world, "build-review", "build").prompt


def test_an_audit_with_fixes_is_told_the_review_stages_read_is_its_fix_prs_review(world):
    audit = fixing()["audits"][0]
    words = "the review stage's read is the independent review the cadence asks for"
    with_fixes = stage_audit_start.told(audit, team="core", base="b" * 40, branch="audit-fix/core/x/1")
    assert words in with_fixes and "Of that fix pull request" in with_fixes
    assert words not in stage_audit_start.told({**audit, "fixes": None}, team="core", base="b" * 40)


def test_the_words_that_repeat_a_guide_stay():
    build = (flow3.STANDARD_DIR / "build.md").read_text(encoding="utf-8")
    grinder = resources.files("shiftlead").joinpath("briefs", "grinder.md").read_text(encoding="utf-8")
    assert "an entry can lag it" in " ".join(build.split())
    assert re.search(r"entries lag reality", grinder)
