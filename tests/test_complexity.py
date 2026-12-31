"""The marks that excuse a function from the complexity limit (design §6 *No function in this repo's code is over a
complexity of ten*, TD-3710). Ruff's `C901` holds the limit and `RUF100` a mark whose function has come down to ten
(`pdm run lint`); what is held here is a mark's shape, and that the entry it names is still open.

Comments are read, not strings, so a string that holds a mark's words is none."""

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


def _is_open(entry: str) -> bool:
    return (ROOT / "docs" / "ledger" / f"{entry}.md").is_file()


def test_every_mark_is_well_formed_and_names_an_open_entry():
    wrong = []
    for path in sorted([*ROOT.glob("src/**/*.py"), *ROOT.glob("tests/**/*.py")]):
        name = path.relative_to(ROOT).as_posix()
        if not name.startswith(VENDORED):
            wrong += [f"{name}:{line}: {why}" for line, why in faults(path.read_text("utf-8"), _is_open)]
    assert not wrong, "\n".join([*wrong, FORMS])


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
