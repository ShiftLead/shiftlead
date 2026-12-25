"""Design §4.9c *A repo sets a built-in flow's audits without copying it*, *The built-in flows* (TD-3041, TD-3179): what
this repo's `.shiftlead.yml` sets of `design-wise`'s two audits passes `ao flow check`, narrows each to the paths it
reads, lets the docs audit fix the docs wording itself and measures coverage, and is the flow of shiftlead's own copy,
`design-wise-shiftlead`, which stands until TD-3180."""

from __future__ import annotations

import tomllib
from pathlib import Path

import yaml

from shiftlead import audit_globs, cli, flow3
from shiftlead import coverage as cov

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / ".shiftlead" / "flows" / "design-wise-shiftlead" / flow3.FILE
BUILTIN = "design-wise"


def as_set() -> dict:
    """`design-wise` as this repo sets it: the text a team's copy would hold."""
    text = (flow3.PACKAGE_DIR / BUILTIN / flow3.FILE).read_text(encoding="utf-8")
    laid = flow3.lay(BUILTIN, text, flow3.repo_flows_in(ROOT), repo_root=ROOT)
    assert not laid.problems, laid.problems
    return yaml.safe_load(laid.text)


def audits() -> dict[str, dict]:
    return {a["name"]: a for a in as_set()["audits"]}


def test_the_builtin_as_this_repo_sets_it_passes_ao_flow_check(capsys):
    assert cli.main(["flow", "check", BUILTIN, "--repo", str(ROOT)]) == 0
    assert capsys.readouterr().out.rstrip().endswith("OK")


def test_the_builtin_as_this_repo_sets_it_is_the_copy_but_for_its_name():
    got, copy = as_set(), yaml.safe_load(FILE.read_text(encoding="utf-8"))
    assert got.pop(flow3.REPO_SET) == {"docs-audit": ["touching", "fixes"], "tests-audit": ["touching", "coverage"]}
    assert (got.pop("name"), copy.pop("name")) == (BUILTIN, FILE.parent.name)
    # the copy is not edited, being removed (TD-3180): the built-in alone sends a build back to Design (TD-3852)
    build = next(st for st in got["stages"] if st["name"] == "Build")
    assert build.pop("design-needs-changing") == {"to": "design", "limit": 3}
    assert got == copy


def test_the_repo_flow_passes_ao_flow_check(capsys):
    got = flow3.check_file(FILE)
    assert got.usable, got.problems
    assert cli.main(["flow", "check", str(FILE)]) == 0
    assert capsys.readouterr().out.rstrip().endswith("OK")


def test_its_name_is_its_directory_and_no_builtin_s():
    doc = yaml.safe_load(FILE.read_text(encoding="utf-8"))
    assert doc["name"] == FILE.parent.name
    assert doc["name"] not in flow3.BUILTIN


def test_the_docs_audit_counts_code_and_design_and_fixes_the_docs_read_by_fact_check():
    a = audits()["Docs audit"]
    assert (a["every"], a["brief"]) == ("20 merged-pull-requests", "docs")
    assert a["touching"] == ["src/**", "docs/design/**"]
    assert a["batch"] == {"by": "cause", "max": 5}
    assert a["fixes"] == {"paths": ["docs/design/**", "docs/glossary.md", "README.md"], "to": "fact-check"}
    assert "coverage" not in a


def test_the_tests_audit_counts_code_and_tests_and_measures_python_coverage():
    a = audits()["Tests audit"]
    assert (a["every"], a["brief"]) == ("20 merged-pull-requests", "tests")
    assert a["touching"] == ["src/**", "tests/**"]
    assert a["batch"] == {"by": "cause", "max": 5}
    assert "fixes" not in a
    c = cov.config_of(a)
    assert c is not None, cov.problem(a["coverage"])
    (tool,) = c.tools
    assert (tool.name, tool.paths, tool.format) == ("python", ("src/**/*.py",), "cobertura")
    # every module under src/ is listed, a module no test imports at nought (§4.9c *A changed file its tool's report
    # does not list*); the report is written under the command's own temp and copied where the home reads it, since
    # the suite refuses a write under the runner's home (TD-3203)
    assert "--cov=src" in tool.run
    assert '--cov-report=xml:"$T/report.xml"' in tool.run
    assert "pdm sync" in tool.run
    # a failed test is the precheck's to read; the measure fails only where no report is written or copied
    assert tool.run.rstrip().endswith(
        f'test -s "$T/report.xml"; }} && cp "$T/report.xml" "${cov.REPORT_ENV}" && test -s "${cov.REPORT_ENV}"'
    )
    assert c.ignore == ("tests/**", "docs/**", "**/*.md")
    assert c.unlisted == "ignore"
    assert c.waive_max == 20
    assert c.goal["changed"] == 80
    assert 0 < c.goal["whole"] <= 100 and c.goal["whole"] % 5 == 0


def test_the_coverage_tool_takes_the_python_under_src_and_leaves_the_rest_unlisted():
    c = cov.config_of(audits()["Tests audit"])
    files = ["src/shiftlead/coverage.py", "src/shiftlead/ui/static/app.js", "tests/test_x.py", "docs/design.md"]
    got = cov.assign(c, files, files)
    assert got.by_tool == {"python": ("src/shiftlead/coverage.py",)}
    assert (got.ignored, got.unlisted) == (2, 1)
    assert not audit_globs.matches("src/shiftlead/ui/static/app.js", c.tools[0].paths)


def test_pytest_cov_is_in_the_dev_group():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert any(d.startswith("pytest-cov") for d in project["dependency-groups"]["dev"])
