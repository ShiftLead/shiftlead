"""`pdm run test-docs` holds every test that reads this checkout's docs/ (TD-1483, TD-2667), README.md or AGENTS.md.

`docs/cadence.toml`'s `[precheck-paths]` runs `test-docs` in place of the suite for a pull request whose every file
matches its docs globs, so a test that reads such a file and is not in `pyproject.toml`'s list lets a docs-only pull
request that breaks it pass its check; only main's own precheck would then find it, and that holds a promote. The list
was built from an audit hook over the whole suite (every open and listdir under docs/); this test keeps it from
drifting, by reading each test file's text (`reads_docs`): one that imports `design_doc` or a conftest helper that reads
the checkout's docs, or that has a way to the checkout (`_ROOTED` says which) and names a docs path a glob could match
(each docs literal read on its own, and joined to the string pieces after it), is either listed or excused below with
its reason. It reads text, so it errs towards flagging: a file whose `__file__` reaches only src/
and whose docs paths are a scratch repo's is flagged and excused. What it cannot see is a test that reaches docs/
through code under src/ alone, or through a path it builds with no docs literal: the audit is how such a test is found,
and it joins the list by hand (`test_ledger_layout.py`, `test_ledgerboard_vendored.py`, `test_repo_adopt.py` and
`test_worktree_reap.py` are listed that way)."""

from __future__ import annotations

import fnmatch
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_SCRATCH = "its own checkout path reaches only {}; every docs path it names is a scratch repo's or a string under test"

# A test file this check flags that reads no file the docs globs match, each with why.
EXCUSED = {
    "tests/test_accounts.py": _SCRATCH.format(".shiftlead.yml"),
    "tests/test_audit_coverage.py": _SCRATCH.format("the pinned agent-cadence tree, through docs/cadence.toml"),
    "tests/test_board_edit.py": _SCRATCH.format("src/shiftlead/briefs/"),
    "tests/test_code_size.py": _SCRATCH.format("docs/cadence.toml, copied for its agent-cadence pin"),
    "tests/test_cadence_pin.py": _SCRATCH.format("pyproject.toml, and a shim's own directory"),
    "tests/test_design_prep.py": _SCRATCH.format("scripts/design_prep.py"),
    "tests/test_design_replay.py": _SCRATCH.format("scripts/design_replay.py"),
    "tests/test_find_references.py": "its docs/ paths are words a find is asked about, and it opens none",
    "tests/test_gate_pair.py": _SCRATCH.format("scripts/"),
    "tests/test_judge.py": "reads docs/judgment/, and docs at each case's pinned commit, never the checkout's",
    "tests/test_judge_review.py": "writes its records and tables under tmp_path; the docs it reads are at each case's "
    "pinned commit, and the checkout's agent-cadence pin",
    "tests/test_judge_fence.py": "reads the checkout's agent-cadence pin alone, for the fence's cadence commands",
    "tests/test_judge_build.py": "writes a table and records under tmp_path, and reads the made project's docs under "
    "tests/judgment/, never the checkout's docs/",
    "tests/test_ledger_lift_press.py": _SCRATCH.format("scripts/"),
    "tests/test_not_clear_reanswer.py": _SCRATCH.format("scripts/"),
    "tests/test_mail_settled_by_work.py": "reads src/ alone; its docs/mockups/reviews/ path is a look's shot, a string",
    "tests/test_link.py": "its conftest constant is FAST_TICK, a tick; each docs path it names is a scratch repo's",
    "tests/test_pinned_cures.py": _SCRATCH.format("tests/fixtures/shims/"),
    "tests/test_queue_covers_once.py": _SCRATCH.format("src/shiftlead/ui/static/"),
    "tests/test_repo_flow.py": _SCRATCH.format(".shiftlead/flows/ and pyproject.toml"),
    "tests/test_seams.py": _SCRATCH.format("tests/, for an import"),
    "tests/test_seat_run.py": _SCRATCH.format("scripts/seat_run.py"),
    "tests/test_stage_end.py": _SCRATCH.format("pyproject.toml"),
    "tests/test_sync_step5.py": _SCRATCH.format("the pinned agent-cadence tree, through docs/cadence.toml"),
    "tests/test_tool_version.py": "reads no doc: it holds a look's screenshot path (docs/mockups/reviews/) as a sample",
    "tests/test_ui_editor_links.py": _SCRATCH.format("src/shiftlead/ui/templates/"),
    "tests/test_ui_form_answers.py": _SCRATCH.format("src/shiftlead/ui/"),
    "tests/test_ui_orphaned.py": _SCRATCH.format("src/shiftlead/ui/static/"),
    "tests/test_ui_settings.py": _SCRATCH.format("src/shiftlead/ui/"),
    "tests/test_ui_teams.py": _SCRATCH.format("src/shiftlead/ui/static/"),
}

# conftest helpers that read this checkout's docs/ with no docs literal in the test that calls them.
DOCS_HELPERS = {"repo_ledger": "reads docs/ledger/ through ledger.read_pair"}


def _listed() -> list[str]:
    cmd = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pdm"]["scripts"]["test-docs"]
    return [a for a in cmd["cmd"] if a.startswith("tests/")]


def _globs() -> list[str]:
    table = tomllib.loads((ROOT / "docs" / "cadence.toml").read_text(encoding="utf-8"))["precheck-paths"]
    return [g for key in table for g in key.split()]


_STR = r"""[fbr]{0,2}(?:"[^"\n]*"|'[^'\n]*')"""
# a docs path literal, `"docs"` or `"docs/…"`, with the string pieces joined after it by `/` or `,` (a join over
# lines, `joinpath("docs", …)`, `os.path.join(ROOT, "docs", …)`); a piece that is itself a docs literal ends the join,
# and the lookahead reads every docs literal on its own too, so one in a tuple or list after another is never consumed
_NOT_DOCS = r"""(?![fbr]{0,2}["']docs(?:/|["']))"""
_PATH = re.compile(rf"""(?=[fbr]{{0,2}}(["'])(docs(?:/[^"'\n]*)?)\1((?:\s*[/,]\s*{_NOT_DOCS}{_STR})*))""")
# a way to the checkout: its own `__file__` (not a module's); a constant from conftest, imported by name (on one line
# or in parentheses over several) or read as `conftest.X`; or a path from the working directory, which pytest runs
# from the checkout: `Path.cwd()`, `os.getcwd()`, or a docs literal handed straight to `Path`, `PurePath`, `open`,
# `os.listdir`, `os.scandir`, `os.walk`, `glob.glob` or `glob.iglob`
_ROOTED = re.compile(
    r"""(?<![.\w])__file__"""
    r"""|^\s*from\s+\.?conftest\s+import\s+(?:\([^)]*?|[^\n(]*?)\b[A-Z][A-Z_]+\b"""
    r"""|\bconftest\.[A-Z][A-Z_]+\b"""
    r"""|\b(?:Path\.cwd|os\.getcwd)\(\)"""
    r"""|\b(?:Path|PurePath|open|listdir|scandir|walk|glob|iglob)\(\s*[fr]?["']docs""",
    re.M,
)
_CONFTEST = re.compile(r"^\s*from\s+\.?conftest\s+import\s+(\([^)]*\)|[^\n]*)", re.M)


def docs_paths(text: str) -> set[str]:
    """Each docs path a file's text names, its join's pieces added and an f-string's fields read as `*`."""
    out = set()
    for m in _PATH.finditer(text):
        path = m.group(2)
        for piece in re.findall(_STR, m.group(3)):
            path += "/" + re.sub(r"^[fbr]{0,2}.|.$", "", piece)
        out.add(re.sub(r"\{[^}]*\}", "*", path).rstrip("/"))
    return out


def under_a_glob(path: str, globs: list[str]) -> bool:
    """Whether a docs glob could match the path or a file under it (`docs` and `docs/briefs` are such directories)."""
    return any(
        fnmatch.fnmatchcase(path, g) or fnmatch.fnmatchcase(g, path) or fnmatch.fnmatchcase(g, path + "/*")
        for g in globs
    )


# the checkout's own README.md or AGENTS.md: joined to `ROOT` or `REPO`, to a module's `.parents[n]`, or to a name the
# file gave a path of `__file__`; a scratch repo's is joined to none of these, nor is a directory's own README
_TOP = r"""\s*/\s*["'](README\.md|AGENTS\.md)["']"""
_TOP_FILE = re.compile(rf"(?:\b(?:ROOT|REPO|REPO_ROOT)|\.parents\[\d\]\)?|\.parent\.parent\)?){_TOP}")
_NAMED_ROOT = re.compile(r"^\s*(\w+)\s*(?::[^=\n]+)?=\s*[^\n]*__file__", re.M)


def top_files(text: str) -> set[str]:
    """Which of the checkout's README.md and AGENTS.md a file's text joins to the checkout's path."""
    out = set(_TOP_FILE.findall(text))
    for name in set(_NAMED_ROOT.findall(text)):
        out |= set(re.findall(rf"(?<![\w.]){name}{_TOP}", text))
    return out


def reads_docs(text: str, globs: list[str] | None = None) -> bool:
    """Whether a test file's text may read the checkout's docs/ under a docs glob: it imports `design_doc`, or a
    conftest helper of DOCS_HELPERS, or it joins README.md or AGENTS.md to the checkout's path
    (`top_files`), or it has a way to the checkout and names a docs path a glob could match."""
    globs = _globs() if globs is None else globs
    if re.search(r"^\s*(from|import)\s+design_doc\b", text, re.M):
        return True
    if any(set(DOCS_HELPERS) & set(re.findall(r"\w+", m.group(1))) for m in _CONFTEST.finditer(text)):
        return True
    if any(under_a_glob(name, globs) for name in top_files(text)):
        return True
    return bool(_ROOTED.search(text)) and any(under_a_glob(p, globs) for p in docs_paths(text))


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


def test_the_help_text_note_runs_the_list_that_holds_test_help():
    """TD-2762: the memory note on §4.5a's help list sends a session to `pdm run test-docs`, which runs
    `tests/test_help.py`; the grep it named before matched no file that reads the design through `design_doc`."""
    note = (ROOT / "docs/claude-memory/design-help-text-is-bound-to-help-py.md").read_text(encoding="utf-8")
    assert "`pdm run test-docs`" in note
    assert "grep -l -E" not in note
    assert "tests/test_help.py" in _listed()


def test_the_helpers_are_conftests():
    text = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert all(re.search(rf"^def {h}\(", text, re.M) for h in DOCS_HELPERS)


def test_the_files_the_review_named_are_flagged():
    """TD-2667's review: the first check missed these four, each of which reads a file a docs glob matches."""
    for name in ("test_filing_orders.py", "test_permit_wording.py", "test_ledger_derived.py", "test_repo_facts.py"):
        assert reads_docs((ROOT / "tests" / name).read_text(encoding="utf-8")), name


SEES = {
    "a module's parents": 'x = (Path(cli.__file__).parents[2] / "README.md").read_text()\n',
    "a lower-case root": 'root = Path(__file__).parents[1]\n(root / "AGENTS.md").read_text()\n',
    "the readme": 'ROOT = Path(__file__).parents[1]\n(ROOT / "README.md").read_text()\n',
    "the agents file": 'REPO = Path(__file__).parents[1]\n(REPO / "AGENTS.md").read_text()\n',
    "design_doc": "from design_doc import section\n",
    "inline": 'x = (Path(__file__).parents[1] / "docs/design/4.8.md").read_text()\n',
    "segments": 'ROOT = Path(__file__).resolve().parents[1]\nTEXTS = (ROOT / "docs" / "briefs").glob("*.md")\n',
    "f-string": 'top = Path(__file__).parents[1]\np = top / f"docs/briefs/{b}.md"\n',
    # test_filing_orders.py: the paths gathered in a list, joined later
    "a list": 'root = Path(__file__).parents[1]\nbriefs += [f"docs/briefs/{b}.md" for b in names]\n'
    "for b in briefs:\n    (root / b).read_text()\n",
    # test_permit_wording.py: a loop over relative paths
    "a loop": 'ROOT = Path(__file__).parents[1]\nfor rel in ("src/x.md", "docs/briefs/techlead-context.md"):\n'
    "    (ROOT / rel).read_text()\n",
    "joinpath": 'REPO = Path(__file__).parents[1]\nREPO.joinpath("docs", "design.md").read_text()\n',
    "annotated": 'ROOT: Path = Path(__file__).parents[1]\n(ROOT / "docs/glossary.md").read_text()\n',
    "os.path": "ROOT = os.path.dirname(os.path.dirname(__file__))\n"
    'open(os.path.join(ROOT, "docs", "ledger", "TD-1.md"))\n',
    "over lines": 'ROOT = Path(__file__).parents[1]\nx = (\n    ROOT\n    / "docs"\n'
    '    / "decisions"\n).glob("*.md")\n',
    "the cwd": 'text = Path("docs/briefs/x.md").read_text()\n',
    "conftest's root": 'from conftest import ROOT, wait_for\n(ROOT / "docs" / "history").iterdir()\n',
    "conftest's root over lines": "from conftest import (\n    ROOT,\n    wait_for,\n)\n"
    '(ROOT / "docs/briefs/x.md").read_text()\n',
    "conftest's module": 'import conftest\n(conftest.ROOT / "docs/briefs/x.md").read_text()\n',
    "Path.cwd": 'text = (Path.cwd() / "docs/briefs/x.md").read_text()\n',
    "os.listdir": 'names = os.listdir("docs/briefs")\n',
    "glob.glob": 'names = glob.glob("docs/briefs/*.md")\n',
    # a tuple of two docs paths, each read on its own, not joined into one
    "two docs paths": 'ROOT = Path(__file__).parents[1]\nfor rel in ("docs/glossary.md", "docs/design.md"):\n'
    "    (ROOT / rel).read_text()\n",
    "two over lines": 'ROOT = Path(__file__).parents[1]\nFILES = [\n    "docs/glossary.md",\n    "docs/design.md",\n]\n'
    "for rel in FILES:\n    (ROOT / rel).read_text()\n",
    # the first names a file no glob matches, the second one a glob does
    "unmatched first": 'ROOT = Path(__file__).parents[1]\nfor rel in ("docs/cadence.toml", "docs/briefs/x.md"):\n'
    "    (ROOT / rel).read_text()\n",
    "conftest's helper": "from conftest import (\n    park_ticks,\n    repo_ledger,\n)\nledger, _ = repo_ledger()\n",
}

MISSES = {
    "a directory's readme": 'BRIEFS = ROOT / "x"\n(BRIEFS / "README.md").read_text()\n',
    "a scratch readme": '(tmp_path / "README.md").write_text("x")\n',
    "a scratch repo": '(tmp_path / "docs" / "ledger").mkdir(parents=True)\n',
    "no docs read": 'ROOT = Path(__file__).parent\nsrc = ROOT / "src"\nrel = "docs/cadence.toml"\n',
    "a module's file": '(Path(ui.__file__).parent / "static").glob("*")\n(tmp / "docs/ledger").mkdir()\n',
    "no glob": 'ROOT = Path(__file__).parents[1]\n(ROOT / "docs" / "judgment" / "x.md").read_text()\n',
}


def test_the_check_sees_each_way_a_test_reads_docs():
    globs = _globs()
    assert not [k for k, text in SEES.items() if not reads_docs(text, globs)]
    assert not [k for k, text in MISSES.items() if reads_docs(text, globs)]
