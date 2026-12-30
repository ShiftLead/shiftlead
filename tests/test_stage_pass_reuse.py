# ruff: noqa: F811 — the imported fixtures are named again as arguments
"""What a stage pass uses again (design §4.4 *A stage pass uses again what has not moved*, TD-4631): a pass's rows are
indexed once for every entry asked of them, and the ledger read at the default branch is kept until that branch or the
ledger's path moves."""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Any

import pytest
from test_stage_job_tick import a_run
from test_stage_tick import ENTRY, a_pass, git, quiet, root  # noqa: F401 — the last two are fixtures

from sessionorc import board, ledger, paths, reports
from shiftlead import stage_fetch, stage_job_tick, stage_pass, stage_tick, stage_work
from shiftlead.stage_fetch import entry_on, facts_on, kept_ledger, ledger_read, sessions_read
from shiftlead.stage_read import EntryForge, forge_on
from shiftlead.stage_tick import Kept, flow_now, second_look
from shiftlead.stage_work import RowIndex, entry_work
from shiftlead.stagerecord import StageStore, new_record


def pr(number: int, branch: str, **over: Any) -> dict[str, Any]:
    head = f"sha{number}"
    row = {"number": number, "branch": branch, "state": "open", "head": head, "filing": False, "filing_head": head}
    return {**row, "created": f"2026-11-{number % 28 + 1:02d}T00:00:00Z", "title": "", **over}


ROWS = [
    pr(1, "td-1-and-td-2"),  # a branch naming two entries
    pr(2, "td-3-fork", fork=True),
    pr(3, "td-4-draft", draft=True),
    pr(4, "td-5-filing", filing=True),
    pr(5, "td-6-unread", filing_head="older"),
    pr(6, "td-7-first"),
    pr(7, "td-7-second"),  # two matches, the newest taken
    pr(8, "td-008-padded"),
    pr(9, "td-9-x", state="closed"),
    pr(9, "td-10-same-number"),  # two rows of one number
    pr(10, "other", title=board.archive_subject("TD-11")),
    pr(11, "td12"),
]
ASKED = [f"TD-{n}" for n in range(1, 14)] + ["TD-008", "TD-012", "PR-7"]


@pytest.mark.unit
def test_the_index_answers_as_the_plain_rows_do() -> None:
    index = RowIndex(ROWS)
    for tid in ASKED:
        for held in ((), (7, 11)):
            assert entry_work(tid, index, held=held) == entry_work(tid, ROWS, held=held), tid
        for n in (None, 3, 6, 9, 99):
            assert forge_on(tid, n, index) == forge_on(tid, n, ROWS), (tid, n)
    states = {t: (w.state, w.pr["number"] if w.pr else None) for t in ASKED if (w := entry_work(t, index)).state}
    assert states["TD-1"] == states["TD-2"] == states["TD-3"] == states["TD-5"] == states["TD-9"] == ("none", None)
    assert states["TD-4"] == ("wait", 3) and states["TD-6"] == ("unread", 5) and states["TD-7"] == ("take", 7)
    assert states["TD-008"] == ("take", 8) and states["TD-8"] == ("none", None)  # a branch's id as it is written
    assert states["TD-10"] == ("take", 9) and states["TD-12"] == ("take", 11)
    assert states["PR-7"] == ("take", 7)  # `TD` finds an entry of any prefix
    assert entry_work("TD-7", index, passed={7}).pr == ROWS[5]
    assert forge_on("TD-11", 9, index) == EntryForge("closed", None, True), "the first row of a number, and the archive"


@pytest.mark.unit
def test_an_entrys_row_is_found_by_number_and_a_work_orders_is_no_entrys() -> None:
    entries = [
        {"id": "TD-7", "work_order": True},
        {"id": "board:1a2b"},
        {"id": "TD-007", "title": "padded"},
        {"id": "TD-7", "title": "second"},
    ]
    rows = stage_fetch._by_entry(entries)
    assert stage_fetch._row_of(rows, "TD-7") is entries[2]
    assert stage_fetch._row_of(rows, "TD-8") is None


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Each row asked whether it may be an entry's work: once for each row of an index, however many entries."""
    seen: list[Any] = []
    real = stage_work.may_be_work
    monkeypatch.setattr(stage_work, "may_be_work", lambda row: seen.append(row) or real(row))
    return seen


MANY = [{"id": f"TD-{n}", "kind": "build", "owner": "grinder", "pickable": "yes", "team": "t"} for n in range(1, 30)]
DRAFTS = [pr(n, f"td-{n}-work", draft=True) for n in (3, 5, 8)]


@pytest.mark.integration
def test_what_has_begun_goes_through_the_rows_once(root: Path, asked: list[Any]) -> None:
    got = stage_tick._taken(
        StageStore(root), root, MANY, {"open": DRAFTS, "recent": []}, sessions_read({}, ()), {}, "h"
    )
    assert got is not None and {tid: m["pr"] for tid, m in got.items()} == {"TD-3": 3, "TD-5": 5, "TD-8": 8}
    assert len(asked) == len(DRAFTS)


@pytest.mark.unit
def test_whose_work_a_pull_request_is_goes_through_the_rows_once(asked: list[Any]) -> None:
    got = stage_job_tick.pr_teams(MANY, {}, DRAFTS, "r")
    assert got == {3: ("t", True), 5: ("t", True), 8: ("t", True)}
    assert len(asked) == len(DRAFTS)


@pytest.mark.integration
def test_the_jobs_pass_goes_through_the_rows_once(
    tmp_path: Path,
    root: Path,
    asked: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stage_job_tick, "pickable_on", lambda _e, _team: True)
    offered: list[str] = []
    orders = [{"id": f"pr:{r['number']}", "pr": r["number"], "pr_order": True, "red_since": "x"} for r in DRAFTS]
    other = pr(40, "nobodys")
    orders.append({"id": "pr:40", "pr": 40, "pr_order": True, "red_since": "y"})
    a_run(
        StageStore(root),
        offered,
        orders=[],
        pr_orders=orders,
        rows=[*DRAFTS, other],
        entries=MANY,
        begins=lambda **_k: True,
    )
    assert offered == ["pr-40"], "the entries' pull requests are the entries', the other is the seat's"
    assert len(asked) == len(DRAFTS) + 1


def push_from_elsewhere(root: Path, tmp_path: Path, files: dict[str, str | None]) -> None:
    """A commit on origin's main that `root` has not fetched."""
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(tmp_path / "o.git"), str(other))
    git(other, "config", "user.email", "t@example.com")
    git(other, "config", "user.name", "t")
    for rel, text in files.items():
        if text is None:
            (other / rel).unlink()
            continue
        (other / rel).parent.mkdir(parents=True, exist_ok=True)
        (other / rel).write_text(text, encoding="utf-8")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "moved")
    git(other, "push", "-q", "origin", "main")


ARCHIVE_7 = {"docs/ledger/TD-7.md": None, "docs/ledger/archive/TD-7.md": ENTRY}


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Each read of the ledger: its path and ref."""
    made: list[tuple[str, str]] = []
    real = stage_fetch._read_listed

    def counted(at: Any, rel: str, ref: str) -> Any:
        made.append((rel, ref))
        return real(at, rel, ref)

    monkeypatch.setattr(stage_fetch, "_read_listed", counted)
    return made


@pytest.mark.integration
def test_the_ledger_is_read_again_only_where_the_branch_or_its_path_moved(
    root: Path,
    tmp_path: Path,
    quiet: list[str],
    reads: list[tuple[str, str]],
) -> None:
    for name in ("README.md", "TD-7.md"):
        copy = root / "docs" / "other" / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_text((root / "docs" / "ledger" / name).read_text(encoding="utf-8"), encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "another ledger")
    git(root, "push", "-q", "origin", "main")
    kept = Kept()
    assert a_pass(root, kept) is not None and a_pass(root, kept) is not None
    assert [rel for rel, _ in reads] == ["docs/ledger"]
    assert reads[0][1] == git(root, "rev-parse", "origin/main").strip(), "read at the commit, not the branch's name"
    git(root, "commit", "-qm", "moved", "--allow-empty")
    git(root, "push", "-q", "origin", "main")
    a_pass(root, kept)
    assert len(reads) == 2
    paths.repo_file(root).write_text("ledger: docs/other\n", encoding="utf-8")
    a_pass(root, kept)
    a_pass(root, kept)
    assert [rel for rel, _ in reads[2:]] == ["docs/other"]


@pytest.mark.integration
def test_a_read_that_failed_is_tried_again(
    root: Path,
    quiet: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real, made = stage_fetch._read_listed, []
    monkeypatch.setattr(stage_fetch, "_read_listed", lambda *a: made.append(a) or None)
    kept = Kept()
    assert a_pass(root, kept) is None and kept.ledger is None
    monkeypatch.setattr(stage_fetch, "_read_listed", lambda *a: made.append(a) or real(*a))
    assert a_pass(root, kept) is not None and kept.ledger is not None
    assert len(made) == 2


@pytest.mark.integration
@pytest.mark.parametrize("rel", ["docs/technical_debt.md", "debt.md"])  # in a directory, and at the top level
def test_a_single_files_archive_that_could_not_be_read_is_no_read(
    root: Path, monkeypatch: pytest.MonkeyPatch, rel: str
) -> None:
    ledger_file, archive = root / rel, root / ledger.archive_path(rel)
    ledger_file.parent.mkdir(parents=True, exist_ok=True)
    ledger_file.write_text("# Debt\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "no archive")
    alone = ledger_read(root, rel, "HEAD")
    assert alone is not None and alone.archive is None, "a ledger with no archive reads"
    archive.write_text(ENTRY, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "an archive")
    real, lost = ledger.git_io, ledger.archive_path(rel)

    def failing(*a: Any, **k: Any) -> Any:
        io = real(*a, **k)
        return io and (io[0], lambda path: None if path == lost else io[1](path))

    monkeypatch.setattr(ledger, "git_io", failing)
    assert kept_ledger(root, rel, "HEAD", None) is None
    monkeypatch.setattr(ledger, "git_io", real)
    got = kept_ledger(root, rel, "HEAD", None)
    assert got is not None and facts_on_index(got, "TD-7") == "archived"


def facts_on_index(at: stage_fetch.KeptLedger, tid: str) -> str | None:
    standing = entry_on(".", at.commit, at.read, tid, at.index).ledger
    return standing and standing.entry


@pytest.mark.integration
def test_an_entrys_file_is_the_one_of_the_commit_the_ledger_was_read_at(root: Path, tmp_path: Path) -> None:
    at = kept_ledger(root, "docs/ledger", "origin/main", None)
    assert at is not None
    push_from_elsewhere(root, tmp_path, {"docs/ledger/TD-7.md": ENTRY.replace("**Why:** x.", "**Why:** y.")})
    git(root, "fetch", "-q", "origin")
    got = entry_on(root, at.commit, at.read, "TD-7", at.index)
    assert got.text is not None and "**Why:** x." in got.text


def _texts(of: Any) -> str:
    """Every string `of` holds, however deep, code and types aside."""
    seen: set[int] = set()
    todo, out = [of], []
    while todo:
        got = todo.pop()
        if id(got) in seen or isinstance(got, type) or type(got).__name__ in ("module", "function"):
            continue
        seen.add(id(got))
        out.append(got if isinstance(got, str) else "")
        todo.extend(gc.get_referents(got))
    return "\n".join(out)


@pytest.mark.integration
def test_what_is_kept_has_no_archived_text_and_reads_as_a_fresh_read_does(root: Path) -> None:
    def entry(n: int, words: str) -> str:
        return ENTRY.replace("TD-7: Entry 7", f"TD-{n}: Entry {n}").replace("x.", words)

    files = {
        "docs/ledger/archive/TD-5.md": entry(5, "ARCHIVED-WORDS"),
        "docs/ledger/TD-8.md": entry(8, "the renumbered one, long enough for git to follow the move"),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "more")
    git(root, "mv", "docs/ledger/TD-8.md", "docs/ledger/TD-9.md")
    moved = root / "docs/ledger/TD-9.md"
    moved.write_text(moved.read_text(encoding="utf-8").replace("TD-8", "TD-9").replace("Entry 8", "Entry 9"))
    git(root, "commit", "-qam", "renumber")
    at = kept_ledger(root, "docs/ledger", "HEAD", None)
    fresh = ledger_read(root, "docs/ledger", "HEAD")
    assert at is not None and fresh is not None
    held = _texts(at)
    assert "ARCHIVED-WORDS" not in held and "**Why:** x." in held
    assert "ARCHIVED-WORDS" in _texts(fresh.archive)
    for tid in ("TD-5", "TD-7", "TD-007", "TD-8", "TD-9", "TD-70"):
        assert entry_on(root, at.commit, at.read, tid, at.index) == entry_on(root, at.commit, fresh, tid), tid
    assert entry_on(root, at.commit, at.read, "TD-8", at.index).renumbered_to == "TD-9"


@pytest.mark.integration
def test_the_pass_that_reads_a_merge_reads_the_ledger_with_it_in(
    root: Path,
    tmp_path: Path,
    quiet: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept, made = Kept(), []
    row = pr(5, "td-7-work")
    monkeypatch.setattr(reports, "pr_state_row", lambda _root, _n: dict(row))
    real = stage_pass.repo_facts
    monkeypatch.setattr(stage_pass, "repo_facts", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    prs = {"open": [row], "recent": []}
    a_pass(root, kept, prs=prs)
    before = kept.ledger
    assert before is not None and facts_on(made[-1], "TD-7", None).ledger.entry == "open"
    record = {**new_record("TD-7", "build", "build", team="t"), "pr": 5, "waits": "merging"}
    StageStore(root).put_entry(record, "test")
    push_from_elsewhere(root, tmp_path, ARCHIVE_7)  # the merge: origin moves, and `root` has not fetched it
    row["state"] = "merged"
    made.clear()
    started = lambda *a, **k: real(*a, **{**k, "started": True, "within_size": True, "limits": None})  # noqa: E731
    monkeypatch.setattr(stage_pass, "repo_facts", lambda *a, **k: made.append(started(*a, **k)) or made[-1])
    got = a_pass(root, kept, prs=prs)

    def acts(of: Any) -> list[tuple[str, str]]:
        return [(st.act.name, st.act.case) for t in of.teams.values() for st in t.steps if st.act]

    assert acts(got) == [("reconcile", "close")], "read archived: closed, not held as merged with its entry open"
    assert kept.ledger.commit != before.commit
    assert facts_on(made[0], "TD-7", None).ledger.entry == "archived"
    assert acts(a_pass(root, kept, prs=prs)) == [], "not offered"


@pytest.mark.integration
def test_an_offers_second_look_sees_an_entry_archived_since_the_pass_began(
    root: Path,
    tmp_path: Path,
) -> None:
    flow = flow_now(root, "build", ref="origin/main", team="t")
    look = second_look(
        root,
        "t",
        "build",
        flow,
        lambda _method: {"team_marks": {"t": {"started": {"since": "x", "by": "person"}}}},
        "origin/main",
        settings=lambda: {"teams": {"t": {"flow": "build"}}},
    )
    assert kept_ledger(root, "docs/ledger", "origin/main", None) is not None
    assert look("TD-7") is None
    push_from_elsewhere(root, tmp_path, ARCHIVE_7)
    git(root, "fetch", "-q", "origin")
    assert look("TD-7") == "TD-7 does not stand open under that id in the ledger at origin/main"
