"""A session started for one run of an audit, and what it is told (design §4.9c *Audits start on a clock*, TD-2053)."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
import yaml
from test_repo_flow import as_set
from test_stage_start import assert_told_which_wins, with_person

from shiftlead import flow3, stage_audit_start, stage_start, teams

pytestmark = pytest.mark.unit


def wise() -> dict:
    return yaml.safe_load((flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).read_text(encoding="utf-8"))


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    (tmp_path / ".shiftlead.yml").write_text("{}\n")
    org = SimpleNamespace(
        checkout=lambda _repo, _host: str(tmp_path),
        roles={},
        project_of=lambda repo: repo,
        checkouts={"r": str(tmp_path)},
    )
    line = SimpleNamespace(role="auditor", brief="rules.md", profile=None)
    (tmp_path / "rules.md").write_text("THE REPO RULES\n")
    return org, SimpleNamespace(name="core", repo="r", members=[line]), tmp_path


def made(world, name="Docs audit", doc=None, **kw):
    org, team, _ = world
    return stage_audit_start.launch(org, team, doc or wise(), name, host="h", here="h", **kw)


def test_a_run_starts_in_the_auditor_role_on_the_audits_model_its_lane_its_lease(world):
    got = made(world)
    x = got.launch
    assert (x.role, x.lane, x.name, x.team, got.model) == (
        "auditor",
        ["audit:core/docs-audit"],
        "audit-core-docs-audit",
        "core",
        "sonnet",
    )
    assert x.create_params([])["controllers"] == []
    brief = stage_start._body((flow3.STANDARD_DIR / "docs.md").read_text(encoding="utf-8"))
    marks = ["one run of an audit", "## Mechanics", "ao stage end <outcome>", "## This repo's rules", brief]
    at = [x.prompt.index(m) for m in marks]
    assert at == sorted(at)
    assert "THE REPO RULES" in x.prompt and "**audit:core/docs-audit**" in x.prompt
    for slot in ("{lane}", "{flow}", "{stage}"):
        assert slot not in x.prompt


def test_the_outcomes_are_an_audits_and_it_fixes_nothing(world):
    p = made(world, "Tests audit", base="c" * 40).launch.prompt
    for o in ("- `findings-filed --filing <n>`:", "- `nothing-found`:", "- `other`:"):
        assert o in p
    assert "`work-pushed`" not in p and "`ship`" not in p
    assert "fix nothing" in p and "every 20 merged-pull-requests" in p and "c" * 12 in p
    assert "ao msg --kind ask --team core" in p


def test_an_audits_also_is_appended_to_its_brief(world):
    doc = wise()
    doc["audits"][0]["also"] = "Look at the README first."
    assert "Look at the README first." in made(world, doc=doc).launch.prompt


def test_an_audit_the_flow_does_not_have_is_refused(world):
    with pytest.raises(teams.TeamError, match="no audit"):
        made(world, "No such audit")


def test_an_audit_is_told_once_which_of_the_persons_and_the_repos_rules_wins(world, monkeypatch):
    """§4.9c *The person's own rules under a flow* (TD-2220)."""
    person = with_person(monkeypatch, world[2])
    assert_told_which_wins(made(world).launch.prompt, person)


@pytest.mark.parametrize("name", ["Docs audit", "Tests audit", "Code audit"])
def test_each_of_the_three_audits_is_told_its_flows_numbers(world, name):
    p = made(world, name=name, base="c" * 40).launch.prompt
    assert "at most 15 findings in 3 different files" in p


def test_a_batched_audit_groups_by_file_and_kind_and_ends_with_its_filing_pull_request(world):
    """§4.9c *Findings worked together share an entry* (TD-4407): `design-wise` at 15 findings in 3 files."""
    p = made(world, base="c" * 40).launch.prompt
    assert "group the findings by file and kind" in p and "- `findings-filed --filing <n>`:" in p
    assert "file each problem you find as an entry of its own (its id" not in p
    doc = wise()
    del doc["audits"][0]["batch"]
    plain = made(world, doc=doc, base="c" * 40).launch.prompt
    assert "file each problem you find as an entry of its own (its id" in plain and "--filing" not in plain


def test_told_under_coverage_names_the_figures_the_result_and_waive():
    tool = {"name": "pytest", "paths": ["src/**"], "run": "make cov", "format": "cobertura"}
    audit = {"name": "Tests", "every": "1 days", "batch": {"findings": 15, "files": 3}}
    audit["coverage"] = {"tools": [tool], "waive-max": 3}
    measured = {
        "figures": {"changed": 50.0, "whole": 80.0},
        "uncovered_lines": 4,
        "result": "/home/x/.shiftlead/audits/core/tests/coverage.json",
        "below": [{"where": "coverage", "figure": "changed", "got": 50.0, "goal": 70.0}],
    }
    text = stage_audit_start.told(audit, team="core", base="b" * 40, read_from="a" * 40, measured=measured)
    assert "changed lines 50.0%" in text and "whole 80.0%" in text
    assert "/home/x/.shiftlead/audits/core/tests/coverage.json" in text
    assert "--waive <file>" in text and "at most 3 lines" in text and "refused with `--waive`" in text
    assert "coverage goal" in text
    assert "one of three ways, never *add tests*" in text
    assert "--waive" not in stage_audit_start.told({**audit, "coverage": None}, team="core", base="b" * 40)
    # `other` writes no board line (§4.4b): the session is told what the person sees
    assert "the person is shown a notice naming the audit, with your reason" in text
    assert "on the board naming" not in text


def fixing(batch: bool = False) -> dict:
    doc = wise()
    doc["audits"][0]["fixes"] = {"paths": ["docs/**"], "to": "Fact-check"}
    if not batch:
        del doc["audits"][0]["batch"]
    return doc


def test_an_audit_with_fixes_is_told_its_runs_fix_branch_and_paths_and_fix_pr(world):
    p = made(world, doc=fixing(), base="c" * 40, started_at="2026-12-09T10:00:00Z").launch.prompt
    assert "fix nothing" not in p
    assert "change nothing but the wording `fixes:` allows, on that branch alone" in p
    assert "`audit-fix/core/docs-audit/20261209T100000Z`" in p and "`docs/**`" in p and "Fact-check" in p
    assert "- `findings-filed [--fix-pr <n>]`:" in p and "no pull request is open from your fix branch" in p
    assert "a pull request open from your fix branch is closed" in p


def test_a_batched_audit_with_fixes_is_told_both_pull_requests_and_that_wording_alone_needs_no_entry(world):
    """TD-3038 and TD-3039 together: under `batch:` a wording-only run ends with its fix pull request alone."""
    p = made(world, doc=fixing(batch=True), base="c" * 40, started_at="2026-12-09T10:00:00Z").launch.prompt
    assert "group the findings by file and kind, and change nothing but the wording" in p
    assert "- `findings-filed [--filing <n>] [--fix-pr <n>]`:" in p
    assert "names its fix pull request alone, with no entry and no filing pull request" in p


def test_an_audit_without_fixes_is_told_no_branch_whatever_its_start(world):
    p = made(world, base="c" * 40, started_at="2026-12-09T10:00:00Z").launch.prompt
    assert "fix nothing" in p and "audit-fix/" not in p and "--fix-pr" not in p


def test_the_audit_template_and_the_docs_brief_say_what_fixes_allows():
    from shiftlead import stage_audit_start as s

    template = s.AUDIT_TEMPLATE.read_text(encoding="utf-8")
    assert "fix nothing" not in template and "`fixes:`" in template
    docs = (flow3.STANDARD_DIR / "docs.md").read_text(encoding="utf-8")
    assert "`fixes:`" in docs and "never in that pull request" in docs


# -- the brief `code` (TD-3703) ---------------------------------------------------------------------------------------


def code_brief() -> str:
    return stage_start._body((flow3.STANDARD_DIR / "code.md").read_text(encoding="utf-8"))


def test_the_code_brief_names_each_kind_with_what_a_finding_names():
    brief = code_brief()
    for defect in ("a failure path nothing handles", "two paths write differently", "a race", "passed around"):
        assert defect in brief
    for kind, names in (
        ("A rule or a fact decided in more than one place", "names every copy, by path and line"),
        ("Code nothing calls", "names the search over the whole repo that finds no use"),
        ("A function or a file that holds several jobs", "names the jobs, which one leaves first and into what"),
    ):
        said = next(x for x in brief.splitlines() if kind in x)
        assert names in said
    assert "**What is no finding:** style, naming or length alone" in brief
    met = next(x for x in brief.splitlines() if x.startswith("**What you meet of another kind.**"))
    for words in ("a wrong document", "a weak test", "disagrees with the project's design", "unless an open entry"):
        assert words in met
    assert "one an open filing pull request adds" in met
    assert "never filed from here" in met and "name it in the reason you end with" in met


def test_the_code_brief_names_no_repo_and_no_language():
    brief = code_brief().lower().replace("ledger.py", "")  # the ledger's helper is every cadence repo's
    words = r"shiftlead|sessionorc|agent-cadence|ledgerboard|python|javascript|typescript|ruff|pytest|pdm|\.py\b"
    assert re.findall(words, brief) == []


@pytest.mark.parametrize("batch", [{"by": "cause", "max": 5}, None])
def test_a_run_of_an_audit_with_the_code_brief_carries_it(world, batch):
    doc = wise()
    audit = next(a for a in doc["audits"] if a["name"] == "Code audit")
    if not batch:
        del audit["batch"]
    assert code_brief() in made(world, "Code audit", doc=doc, base="c" * 40).launch.prompt


def test_the_code_audits_run_in_this_repo_has_the_brief_and_a_range_narrowed_to_its_source(world):
    """TD-3704: the built-in's *Code audit* as this repo's `.shiftlead.yml` sets it."""
    p = made(world, "Code audit", doc=as_set(), base="c" * 40, read_from="b" * 40).launch.prompt
    assert code_brief() in p and "every 40 merged-pull-requests" in p
    assert f"`git log --first-parent --oneline {'b' * 40}..{'c' * 40} -- ':(glob)src/**'`" in p


def test_the_code_audits_prompt_has_the_figures_part_in_the_builtin_and_in_this_repo(world):
    """TD-3677: `size:` is on the *Code audit*, so its run is told the figures and what to do with them; an audit
    without it is told nothing of size."""
    size = {"unread": "the read passed its bound of 60 s"}
    for doc in (wise(), as_set()):
        p = made(world, "Code audit", doc=doc, base="c" * 40, size=size).launch.prompt
        assert "The size figures could not be read: the read passed its bound of 60 s" in p
        assert "What to do with the size figures" in p
        assert "What to do with the size figures" not in made(world, "Docs audit", doc=doc, base="c" * 40).launch.prompt
