"""The marks that excuse a function from the complexity limit (design §6 *No function in this repo's code is over a
complexity of ten*, TD-3710, and TD-3735 for the pages' JavaScript). `pdm run lint` holds the limit, and fails a mark
whose function has come down to ten: ruff's `C901` and `RUF100` for the Python, oxlint's `complexity` and its report of
unused directives for the scripts. What is held here is a mark's shape, and that the entry it names is still open.

In Python, comments are read, not strings, so a string that holds a mark's words is none. A script is searched as text:
its linter's directive in a string would be read as one, which fails rather than passes."""

from __future__ import annotations

import io
import re
import tokenize
from collections.abc import Callable
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
# what ruff leaves out of src and tests (`extend-exclude` in pyproject.toml): none of it is this repo's to mark
VENDORED = ("src/sessionorc/ledgerboard/", "src/sessionorc/agent_cadence.py", "tests/judgment/")

_NOQA = re.compile(r"noqa(?!\w)(?:\s*:\s*(?P<codes>[A-Z]+\d+(?:[\s,]+[A-Z]+\d+)*))?", re.IGNORECASE)
_RANGE = re.compile(r"ruff\s*:\s*(?:disable|ignore|file-ignore)\s*\[[^\]]*C901")  # ruff's other ways to excuse
_MARK = re.compile(r"# noqa: C901 — (?:(?P<entry>TD-\d+)|whole: \S.*)")
FORMS = "a mark is `# noqa: C901 — TD-<n>` (an open entry) or `# noqa: C901 — whole: <reason>`"

# every comment that turns a rule of the scripts' linter off, under either name oxlint answers to
_JS_DIRECTIVE = re.compile(
    r"//[ \t]*(?:oxlint|eslint)-disable(?:-next-line|-line)?(?![\w-])(?P<line>[^\n]*)"
    r"|/\*\s*(?:oxlint|eslint)-disable(?:-next-line|-line)?(?![\w-])(?P<block>.*?)\*/",
    re.DOTALL,
)
_JS_MARK = re.compile(r"// oxlint-disable-next-line complexity -- (?:(?P<entry>TD-\d+)|whole: \S.*)")
JS_FORMS = (
    "a mark in a script is `// oxlint-disable-next-line complexity -- TD-<n>` (an open entry) "
    "or `// oxlint-disable-next-line complexity -- whole: <reason>`"
)


def _excuses_complexity(comment: str) -> bool:
    """Whether ruff would take this comment to excuse `C901`: a `noqa` that names it, or names no code at all."""
    if _RANGE.search(comment):
        return True
    return any(m["codes"] is None or "C901" in re.split(r"[\s,]+", m["codes"]) for m in _NOQA.finditer(comment))


def faults(source: str, is_open: Callable[[str], bool]) -> list[tuple[int, str]]:
    """Each bad mark in `source`, as its line and what is wrong with it."""
    found = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.COMMENT or not _excuses_complexity(token.string):
            continue
        mark = _MARK.fullmatch(token.string)
        if mark is None:
            found.append((token.start[0], f"not a mark's shape: {token.string}"))
        elif mark["entry"] and not is_open(mark["entry"]):
            found.append((token.start[0], f"{mark['entry']} is not an open entry, and a function still waits for it"))
    return found


def js_faults(source: str, is_open: Callable[[str], bool]) -> list[tuple[int, str]]:
    """`faults` for a script: each bad mark in `source`, as its line and what is wrong with it."""
    found = []
    for directive in _JS_DIRECTIVE.finditer(source):
        said = directive["line"] if directive["line"] is not None else directive["block"]
        rules = [r for r in re.split(r"[\s,]+", re.split(r"(?:^|\s)--(?:\s|$)", said)[0]) if r]
        if rules and not any("complexity" in r for r in rules):
            continue  # another rule's excuse; one that names no rule excuses every rule
        line = source.count("\n", 0, directive.start()) + 1
        comment = directive[0].rstrip()
        mark = _JS_MARK.fullmatch(comment)
        if mark is None:
            found.append((line, f"not a mark's shape: {comment}"))
        elif mark["entry"] and not is_open(mark["entry"]):
            found.append((line, f"{mark['entry']} is not an open entry, and a function still waits for it"))
    return found


def _is_open(entry: str) -> bool:
    return (ROOT / "docs" / "ledger" / f"{entry}.md").is_file()


def test_every_mark_is_well_formed_and_names_an_open_entry():
    wrong = []
    for path in sorted([*ROOT.glob("src/**/*.py"), *ROOT.glob("tests/**/*.py")]):
        name = path.relative_to(ROOT).as_posix()
        if not name.startswith(VENDORED):
            wrong += [f"{name}:{line}: {why}" for line, why in faults(path.read_text("utf-8"), _is_open)]
    assert not wrong, "\n".join([*wrong, FORMS])


def test_every_mark_in_the_scripts_is_well_formed_and_names_an_open_entry():
    static = ROOT / "src" / "shiftlead" / "ui" / "static"
    # what scripts/lint_js.py reads of the tree
    scripts = sorted(p for p in static.rglob("*.js") if "vendor" not in p.relative_to(static).parts)
    assert scripts
    wrong = []
    for path in scripts:
        name = path.relative_to(ROOT).as_posix()
        wrong += [f"{name}:{line}: {why}" for line, why in js_faults(path.read_text("utf-8"), _is_open)]
    assert not wrong, "\n".join([*wrong, JS_FORMS])


# the comments are joined here so that this file holds none of the bad marks as a comment
def _def(comment: str) -> str:
    return f"def f():  {comment}\n    pass\n"


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa: C901",
        "# noqa: C901 — whole:",
        "# noqa: C901 — whole:   ",
        "# noqa: C901 — some day",
        "# noqa: C901 - TD-1",
        "# noqa: C901, PLR0913 — TD-1",
        "# noqa",
        "# ruff: noqa",
        "# ruff: noqa: C901",
        "# ruff: disable[C901]",
    ],
)
def test_a_mark_of_another_shape_fails(comment):
    assert [line for line, _ in faults(_def(comment), lambda _: True)] == [1]


def test_a_mark_naming_an_archived_entry_fails():
    ((line, why),) = faults(_def("# noqa: C901 — TD-001"), _is_open)
    assert line == 1 and "TD-001" in why
    assert (ROOT / "docs" / "ledger" / "archive" / "TD-001.md").is_file()


def test_a_good_mark_and_what_is_no_mark_pass():
    good = _def("# noqa: C901 — TD-7") + _def("# noqa: C901 — whole: a list of refusals") + _def("# noqa: E501")
    assert faults(good + 'x = "# noqa: C901"\n# C901 is the rule\n', lambda entry: entry == "TD-7") == []


def _fn(comment: str) -> str:
    return f"  {comment}\n  function f() {{}}\n"


@pytest.mark.parametrize(
    "comment",
    [
        "// oxlint-disable-next-line complexity",
        "// oxlint-disable-next-line complexity -- whole:",
        "// oxlint-disable-next-line complexity -- some day",
        "// oxlint-disable-next-line complexity, no-shadow -- TD-1",
        "// oxlint-disable-next-line",
        "// oxlint-disable-next-line -- TD-1",
        "// eslint-disable-next-line complexity -- TD-1",
        "// oxlint-disable-line complexity -- TD-1",
        "//oxlint-disable-next-line complexity -- TD-1",
        "/* oxlint-disable complexity */",
        "/* oxlint-disable */",
        "/* eslint-disable\n     complexity */",
        "// oxlint-disable-next-line eslint/complexity -- TD-1",
    ],
)
def test_a_mark_of_another_shape_in_a_script_fails(comment):
    assert [line for line, _ in js_faults(_fn(comment), lambda _: True)] == [1]


def test_a_mark_in_a_script_naming_an_archived_entry_fails():
    ((line, why),) = js_faults(_fn("// oxlint-disable-next-line complexity -- TD-001"), _is_open)
    assert line == 1 and "TD-001" in why


def test_a_good_mark_in_a_script_and_another_rules_excuse_pass():
    good = _fn("// oxlint-disable-next-line complexity -- TD-7") + _fn(
        "// oxlint-disable-next-line complexity -- whole: a list of refusals"
    )
    other = "// oxlint-disable-next-line no-shadow -- the complexity of it\n// the complexity rule\n"
    assert js_faults(good + other, lambda entry: entry == "TD-7") == []
