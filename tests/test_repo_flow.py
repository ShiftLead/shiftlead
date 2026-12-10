"""TD-3041, design §4.9c *Where flows and roles live*, *The built-in flows*: shiftlead's own flow for ao-grind passes
`ao flow check`, narrows its two audits to the paths each reads, fixes the docs wording itself and measures coverage."""

from __future__ import annotations

import tomllib
from pathlib import Path

import yaml

from shiftlead import audit_globs, cli, flow3
from shiftlead import coverage as cov

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / ".shiftlead" / "flows" / "design-wise-shiftlead" / flow3.FILE


def audits() -> dict[str, dict]:
    doc = yaml.safe_load(FILE.read_text(encoding="utf-8"))
    return {a["name"]: a for a in doc["audits"]}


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
    # does not list*), and the report goes where the home reads it
    assert "--cov=src" in tool.run
    assert f'--cov-report=xml:"${cov.REPORT_ENV}"' in tool.run
    assert "pdm sync" in tool.run
    # a failed test is the precheck's to read; the measure fails only where no report is written
    assert tool.run.rstrip().endswith(f'test -s "${cov.REPORT_ENV}"; }}')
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
