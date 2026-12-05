"""`pdm run test-docs` holds every test that reads this checkout's docs/ (TD-1483, TD-2667).

`docs/cadence.toml`'s `[precheck-paths]` runs `test-docs` in place of the suite for a pull request whose every file
matches its docs globs, so a test that reads such a file and is not in `pyproject.toml`'s list lets a docs-only pull
request that breaks it pass its check; only main's own precheck would then find it, and that holds a promote. The list
was built from an audit hook over the whole suite (every open and listdir under docs/); this test keeps it from
drifting, by reading each test file's text: one that imports `design_doc`, or joins `docs` to a path built from a
`__file__`, is either listed or excused below with its reason. It reads text, so a test that reaches docs/ through
code under src/ is not seen here: the audit is how such a test is found, and it joins the list by hand."""

from __future__ import annotations

import fnmatch
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# A test file this check flags that reads no file the docs globs match, each with why.
EXCUSED = {
    "tests/test_docs_list.py": "reads docs/cadence.toml, which no docs glob matches, and holds docs paths as samples",
    "tests/test_feedback.py": "asks only that docs/feedback.md does not exist, a path no docs glob matches",
    "tests/test_judge.py": "reads docs/judgment/, and docs at each case's pinned commit, never the checkout's",
    "tests/test_precheck_dir_age.py": "reads docs/cadence.toml, which no docs glob matches",
    "tests/test_precheck_sync_tmpdir.py": "reads docs/cadence.toml, which no docs glob matches",
    "tests/test_suite_slots.py": "reads docs/cadence.toml, which no docs glob matches",
}


def _listed() -> list[str]:
    cmd = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pdm"]["scripts"]["test-docs"]
    return [a for a in cmd["cmd"] if a.startswith("tests/")]


def _globs() -> list[str]:
    table = tomllib.loads((ROOT / "docs" / "cadence.toml").read_text(encoding="utf-8"))["precheck-paths"]
    return [g for key in table for g in key.split()]


_DOCS = re.compile(r"""[fr]?["']docs(/|["'])""")


def reads_docs(text: str) -> bool:
    """Whether a test file's text reads the checkout's docs/: it imports `design_doc`, or a line joins a `docs` string
    to `__file__`, or to a name assigned from an expression holding `__file__` (`ROOT = Path(__file__).parents[1]`)."""
    if re.search(r"^\s*(from|import)\s+design_doc\b", text, re.M):
        return True
    names = set(re.findall(r"\b(\w+)\s*=\s*[^\n]*__file__", text))
    for line in text.splitlines():
        if not _DOCS.search(line):
            continue
        if "__file__" in line or any(re.search(rf"\b{re.escape(n)}\s*/\s*[fr]?[\"']docs", line) for n in names):
            return True
    return False


def test_every_docs_reader_is_listed_or_excused():
    listed = set(_listed())
    flagged = {
        p.relative_to(ROOT).as_posix()
        for p in sorted((ROOT / "tests").glob("test_*.py"))
        if reads_docs(p.read_text(encoding="utf-8"))
    }
    missing = sorted(flagged - listed - set(EXCUSED))
    assert not missing, f"read docs/ but are not in pyproject.toml's test-docs nor excused here: {missing}"


def test_the_list_and_the_excuses_name_real_files_once():
    listed = _listed()
    assert len(listed) == len(set(listed)), "test-docs names a file twice"
    assert listed == sorted(listed), "test-docs is kept in order"
    gone = [p for p in [*listed, *EXCUSED] if not (ROOT / p).is_file()]
    assert not gone, f"named but not there: {gone}"
    assert not set(listed) & set(EXCUSED), "a file is both listed and excused"


def test_an_excused_file_is_still_flagged():
    """An excuse whose file no longer reads docs/ goes, so the excuses stay the flagged files that read no doc."""
    stale = [p for p in EXCUSED if not reads_docs((ROOT / p).read_text(encoding="utf-8"))]
    assert not stale, f"excused but no longer flagged: {stale}"


def test_the_synopses_are_a_docs_glob_and_their_test_is_listed():
    """TD-2667: a design pull request writes its synopsis, so `docs/synopses/*` is a docs glob, and the test that reads
    the synopses runs on it."""
    assert any(fnmatch.fnmatchcase("docs/synopses/TD-1.md", g) for g in _globs())
    assert "tests/test_synopses.py" in _listed()


def test_the_check_sees_each_way_a_test_reads_docs():
    assert reads_docs("from design_doc import section\n")
    assert reads_docs('x = (Path(__file__).parents[1] / "docs/design/4.8.md").read_text()\n')
    assert reads_docs('ROOT = Path(__file__).resolve().parents[1]\nTEXTS = (ROOT / "docs" / "briefs").glob("*.md")\n')
    assert reads_docs('top = Path(__file__).parents[1]\np = top / f"docs/briefs/{b}.md"\n')
    assert not reads_docs('(tmp_path / "docs" / "ledger").mkdir(parents=True)\n')
    assert not reads_docs('ROOT = Path(__file__).parent\nsrc = ROOT / "src"\nrel = "docs/ledger"\n')
