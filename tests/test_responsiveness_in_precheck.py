"""The rules a test can hold run in the precheck (design §4.5 *Responsiveness*, *How it is known*; TD-3199).

What does not vary with the machine is a test's, each build's own and the slow home's across them, and a test only
holds a rule where it runs: the precheck (`docs/cadence.toml`'s `precheck`) runs the whole suite through
`pdm run test`, which narrows nothing, and each test named here is in it as written, carrying no skip of its own. A
test renamed or moved is named here again, so no rule drops out of the precheck unseen. What this does not hold: a
browser's test still skips through its fixture (`browser_python`) on a machine with no smoke venv or none whose
Chromium starts (`scripts/smoke.py --setup`), and the precheck there is green without it, as the design says."""

from __future__ import annotations

import ast
import shlex
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]

# file → the tests in it that hold a rule of §4.5 *Responsiveness*, by the build that wrote them
HELD = {
    # TD-3192: the counter on the rows' derivations — a page's read runs none, a build reads the repos once
    "tests/test_ui_rows.py": (
        "test_a_page_request_derives_nothing_once_the_rows_are_kept",
        "test_a_build_reads_the_repos_reading_once",
    ),
    # TD-3197: the seeded home's pages within both sizes
    "tests/test_ui_page_bytes.py": ("test_each_page_on_the_seeded_home_is_within_both_sizes",),
    # TD-3196: no save's handler loads the page again
    "tests/test_ui_save_no_reload.py": ("test_no_save_handler_loads_the_page_again",),
    # TD-3193: a press answered running under the gate
    "tests/test_press_ops.py": ("test_a_pages_press_answers_running_and_ends_by_its_event",),
    # TD-3199: every operation kind under the slow home, and two browsers on one row
    "tests/test_slow_home.py": (
        "test_every_operation_kind_has_a_case",
        "test_a_press_answers_before_its_write_and_the_home_reads_meanwhile",
    ),
    "tests/test_slow_home_browsers.py": ("test_two_browsers_on_one_row_draw_each_others_press_and_end_the_same",),
    "tests/test_gone_keeps_own_refusal_browser.py": (
        "test_a_gone_row_keeps_the_pages_own_refusal_and_the_rows_next_operation_ends_the_homes_line",
    ),
}
NARROWING = ("-m", "-k", "--deselect", "--ignore", "--ignore-glob", "-p", "--lf", "--last-failed", "--co", "-x")
SKIPS = ("skip", "skipif", "xfail")


def _narrows(tokens: list[str]) -> list[str]:
    """The arguments among `tokens` that would leave a test of the suite out: a marker or keyword pick, a deselect,
    an ignore, a plugin off, a path."""
    out = []
    for t in tokens:
        flag = t.split("=", 1)[0]
        if flag in NARROWING or not t.startswith("-"):
            out.append(t)
    return out


def test_the_precheck_runs_the_whole_suite():
    precheck = tomllib.loads((ROOT / "docs" / "cadence.toml").read_text(encoding="utf-8"))["precheck"]
    last = precheck.split("&&")[-1]
    assert "pdm run test " in last + " ", "the precheck's last step is the suite"
    after = shlex.split(last.split("pdm run test", 1)[1])
    assert _narrows(after) == [], after
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    test = shlex.split(pyproject["tool"]["pdm"]["scripts"]["test"])
    assert test[0] == "pytest" and _narrows([t for t in test[1:] if t not in ("8",)]) == [], test
    ini = pyproject["tool"]["pytest"]["ini_options"]
    assert _narrows(shlex.split(str(ini.get("addopts", "")))) == [], ini.get("addopts")
    assert ini["testpaths"] == ["tests"]
    assert "collect_ignore" not in (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")


def _marks(decorators: list[ast.expr]) -> list[str]:
    """The `pytest.mark.<name>` names among decorators or a `pytestmark`'s value."""
    names = []
    for node in decorators:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Attribute) and sub.value.attr == "mark":
                names.append(sub.attr)
    return names


@pytest.mark.parametrize("path", sorted(HELD))
def test_each_rules_test_is_in_the_suite_with_no_skip_of_its_own(path):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    module_marks = [
        m
        for node in tree.body
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "pytestmark" for t in node.targets)
        for m in _marks([node.value])
    ]
    assert not set(module_marks) & set(SKIPS), (path, module_marks)
    found = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}
    for name in HELD[path]:
        assert name in found, f"{path}::{name} is gone: name the test that holds its rule now"
        assert not set(_marks(found[name].decorator_list)) & set(SKIPS), f"{path}::{name} skips itself"
