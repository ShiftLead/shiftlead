"""TD-4629, design §4.4 *A ledger is read in a process of its own* and *The look for a moved ledger lists the two
folders by `os.scandir`*: `ledger.read` runs in a child of the host agent, one for each pass and one for a press's
re-read, a child that fails is that ledger's read failed, and `ledger.stamp` gives what it gave."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import types
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import park_ticks

from sessionorc import build, entryid, hosts, ledger, ledgerreader, stall
from sessionorc.agent_tick import TickMixin
from sessionorc.ledgerboard import LEDGER_ARCHIVE

NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)


def _git(root: Path, *args: str) -> str:
    env = {"PATH": os.environ["PATH"], "HOME": str(root)}
    env |= {f"GIT_{who}_{what}": v for who in ("AUTHOR", "COMMITTER") for what, v in (("NAME", "t"), ("EMAIL", "t@t"))}
    cp = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=env)
    return cp.stdout.strip()


def _entry(tid: str, *fields: str) -> str:
    return f"## {tid}: {tid} title\n\n" + "".join(f"{f}\n" for f in ("**Priority:** Low", *fields)) + "\n"


def _checkout(tmp_path: Path, name: str, ledger_text: str) -> Path:
    """A git checkout with a v1 ledger and archive, committed, whose origin's default branch is its head."""
    root = tmp_path / name
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "technical_debt.md").write_text(ledger_text, encoding="utf-8")
    archive = "# Archive\n\n" + _entry("TD-009", "**Resolved:** 2026-12-01 — done (PR #4).")
    (root / "docs" / "technical_debt_archive.md").write_text(archive, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "ledger")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root


def _fixture(tmp_path: Path, moved: bool) -> tuple[Path, Path, str]:
    """Two checkouts, the first naming a blocker in the second and two live checks, and its live commit, which holds
    PR #5 and not PR #6."""
    head = "# Ledger\n\n" + ("Ledgerboard: 4\nPeople: paul\nPrefix: SL, TD\n\n" if moved else "Prefix: SL, TD\n\n")
    live_check = "**Blocked by:** event (live)"
    a = _checkout(
        tmp_path,
        "a",
        head
        + _entry("SL-001", "**Blocked by:** b#TD-009")
        + _entry("SL-002", "**Kind:** live-check #5", live_check)
        + _entry("SL-003", "**Kind:** live-check #6", live_check),
    )
    _git(a, "commit", "-q", "--allow-empty", "-m", "five (#5)")
    live = _git(a, "rev-parse", "HEAD")
    _git(a, "commit", "-q", "--allow-empty", "-m", "six (#6)")
    _git(a, "update-ref", "refs/remotes/origin/main", "HEAD")
    return a, _checkout(tmp_path, "b", "# Ledger\n\n" + _entry("TD-001")), live


@pytest.fixture(autouse=True)
def _prefixes(monkeypatch):
    monkeypatch.setattr(entryid, "_REPO_PREFIXES", {})
    monkeypatch.setattr(entryid, "_REPO_IDS", {})


@pytest.fixture
def begun(monkeypatch) -> list[subprocess.Popen]:
    """Every child a `ProcessReader` begins."""
    procs: list[subprocess.Popen] = []

    def popen(*args: Any, **kw: Any) -> subprocess.Popen:
        procs.append(subprocess.Popen(*args, **kw))
        return procs[-1]

    stand_in = types.SimpleNamespace(Popen=popen, PIPE=subprocess.PIPE, TimeoutExpired=subprocess.TimeoutExpired)
    monkeypatch.setattr(ledgerreader, "subprocess", stand_in)
    yield procs
    for proc in procs:
        proc.kill()


@pytest.mark.parametrize("moved", [False, True])
@pytest.mark.parametrize("with_history", [False, True])
def test_the_child_gives_what_ledger_read_gives_in_process(tmp_path, begun, moved, with_history):
    a, b, live = _fixture(tmp_path, moved)
    roots = [str(a), str(b)]
    entryid.learn({str(a): {"name": "a", "ledger": {"prefixes": ["SL", "TD"], "ids": ["SL-001"]}}})
    want = ledger.read(
        str(a), NOW, with_history=with_history, resolve=ledger.Registry(roots), live=ledger.LiveReader(a, live),
        branch="main",
    )  # fmt: skip
    with ledgerreader.ProcessReader(build.info(), roots) as reader:
        got = reader.read(str(a), NOW, with_history=with_history, live=live, branch="main")
        second = reader.read(str(b), NOW, with_history=with_history, live=None, branch=None)
    assert got == want
    by_id = {e["id"]: e for e in got[0]["entries"]}
    assert (by_id["SL-002"]["live"], by_id["SL-003"]["live"]) == ("yes", "no")
    assert by_id["SL-001"]["pickable"] == "yes"  # its blocker is closed in `b`, read through the registry
    assert ("windows" in got[0]) is with_history and ("needs" in got[0]) is moved
    assert [e["id"] for e in got[1]] == ["TD-009"]
    assert [e["id"] for e in second[0]["entries"]] == ["TD-001"]
    assert len(begun) == 1 and begun[0].poll() == 0  # one child, ended with its reader by its closed input


def test_a_raise_inside_ledger_read_comes_home_with_its_traceback_and_the_child_goes_on(tmp_path, begun):
    a, b, _ = _fixture(tmp_path, False)
    with ledgerreader.ProcessReader(build.info(), [str(a), str(b)]) as reader:
        with pytest.raises(ledgerreader.ReadRaised) as caught:
            reader.read(str(a), "no time", with_history=False, live=None, branch=None)  # type: ignore[arg-type]
        assert caught.value.kind == "AttributeError"
        assert "Traceback" in str(caught.value) and "ledger.py" in str(caught.value)
        got = reader.read(str(b), NOW, with_history=False, live=None, branch=None)
    assert got[0]["entries"] and len(begun) == 1


def test_a_pass_names_the_raise_and_not_the_readers_wrapper(tmp_path, monkeypatch):
    a, _, _ = _fixture(tmp_path, False)

    def raises(*args: Any, **kw: Any) -> None:
        raise KeyError("gone")

    class Raised(ledgerreader.LocalReader):
        def _read(self, job):
            raise ledgerreader.ReadRaised("KeyError", "Traceback …")

    for reader, root in ((Raised, str(a)), (ledgerreader.LocalReader, str(a))):
        if reader is ledgerreader.LocalReader:
            monkeypatch.setattr(ledger, "read", raises)
        got = TickMixin._read_repos([root], {}, set(), side={"ledgers": reader({}, [root])})[root]
        assert got["ledger"]["error"] == "the read failed: KeyError"


def _pass(roots: list[str], prev: dict[str, Any], reader: ledgerreader.Reader, **kw: Any) -> dict[str, Any]:
    return TickMixin._read_repos(roots, prev, set(), side={"ledgers": reader}, **kw)


def test_a_pass_over_two_ledgers_begins_one_child_and_a_pass_for_the_boards_alone_none(tmp_path, begun):
    a, b, _ = _fixture(tmp_path, False)
    roots = [str(a), str(b)]
    got = _pass(roots, {}, ledgerreader.ProcessReader(build.info(), roots))
    assert all(got[r]["ledger"]["entries"] and "error" not in got[r]["ledger"] for r in roots)
    assert len(begun) == 1 and begun[0].poll() is not None
    _pass(roots, got, ledgerreader.ProcessReader(build.info(), roots), ledgers=set(), boards=True)
    assert len(begun) == 1


_HELLO = """import sys, time
from sessionorc import build, queuereader
sys.stdout.buffer.write(queuereader.frame(("hello", build.info())))
sys.stdout.buffer.flush()
"""
_ENDS = _HELLO + "queuereader.read_message(sys.stdin.buffer)\nqueuereader.read_message(sys.stdin.buffer)\n"
_SILENT = _HELLO + "time.sleep(60)\n"


@pytest.mark.parametrize(
    ("how", "words"),
    [
        ("no start", "could not be started"),
        ("an end part way", "ended with no answer"),
        ("another build", "of another build"),
        ("no answer in time", "gave no answer in"),
    ],
)
def test_a_child_that_fails_is_that_ledgers_read_failed_and_the_next_gets_a_new_one(tmp_path, begun, how, words):
    a, b, _ = _fixture(tmp_path, False)
    roots = [str(a), str(b)]
    prev = _pass(roots, {}, ledgerreader.LocalReader({}, roots))
    built = build.info()
    good = [sys.executable, "-P", "-m", "sessionorc.ledgerreader"]
    script = tmp_path / "child.py"
    script.write_text(_ENDS if how == "an end part way" else _SILENT, encoding="utf-8")
    bad = {
        "no start": [str(tmp_path / "no-such-program")],
        "an end part way": [sys.executable, "-P", str(script)],
        "another build": good,
        "no answer in time": [sys.executable, "-P", str(script)],
    }[how]

    class FailsOnce(ledgerreader.ProcessReader):
        reads = 0

        def _read(self, job):
            self.reads += 1
            first = self.reads == 1
            self.argv = bad if first else good
            self.build = {"commit": "another"} if first and how == "another build" else built
            self.within = 1.0 if first and how == "no answer in time" else 60.0
            return super()._read(job)

    got = _pass(roots, prev, FailsOnce(built, roots))
    led = got[str(a)]["ledger"]
    assert words in led["error"] and led["failed_at"]
    assert led["entries"] == prev[str(a)]["ledger"]["entries"]  # the last reading stands
    assert "error" not in got[str(b)]["ledger"] and got[str(b)]["ledger"]["entries"]
    assert len(begun) == (1 if how == "no start" else 2)
    assert all(proc.poll() is not None for proc in begun)


def test_the_child_ends_when_its_stdin_closes():
    proc = subprocess.Popen(
        [sys.executable, "-P", "-m", "sessionorc.ledgerreader"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None
        assert proc.stdout.read(8)  # its hello has begun
        proc.stdin.close()
        assert proc.wait(timeout=20) == 0
    finally:
        proc.kill()
        proc.wait()


async def test_a_press_re_read_made_during_a_pass_does_not_wait_for_it(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    a, _, _ = _fixture(tmp_path, False)
    root = str(a)
    monkeypatch.setattr(hosts.Host, "repos", lambda self: [root])
    agent._repos = {root: _pass([root], {}, ledgerreader.LocalReader({}, [root]))[root]}
    inside, release = threading.Event(), threading.Event()
    made: list[ledgerreader.Reader] = []

    class Held(ledgerreader.LocalReader):
        def __init__(self, built, roots):
            super().__init__(built, roots)
            made.append(self)

        def _read(self, job):
            if self is made[0]:
                inside.set()
                assert release.wait(30)
            return super()._read(job)

    monkeypatch.setattr(ledgerreader, "READER", Held)
    agent._repos_read_at = float("-inf")
    pass_ = asyncio.create_task(agent._refresh_repos())
    try:
        assert await asyncio.to_thread(inside.wait, 30)
        await asyncio.wait_for(agent._reread_board(root), 20)
        assert len(made) == 2 and not pass_.done()
    finally:
        release.set()
        await pass_


# -- `stamp` ------------------------------------------------------------------------------------------------------


def _touch(path: Path, at: float) -> None:
    os.utime(path, (at, at))


def _settle(base: Path, at: float = 1000.0) -> None:
    for path in (*base.rglob("*"), base):
        _touch(path, at)


def test_stamp_of_a_one_file_ledger_is_its_mtime(tmp_path):
    a = _checkout(tmp_path, "a", "# Ledger\n\n" + _entry("TD-001"))
    _touch(a / "docs" / "technical_debt.md", 1234.0)
    assert ledger.stamp(a, "main") == ("docs/technical_debt.md", 1234.0, _git(a, "rev-parse", "HEAD"))


@pytest.mark.parametrize("archive", [False, True])
def test_stamp_of_a_ledger_directory_is_the_newest_of_its_entries_readme_and_folders(tmp_path, archive):
    base = tmp_path / "docs" / "ledger"
    base.mkdir(parents=True)
    (base / "README.md").write_text("# Ledger\n")
    (base / "TD-001.md").write_text(_entry("TD-001"))
    (base / "rank.yml").write_text("lines: []\n")
    (base / "notes.txt").write_text("no entry\n")
    if archive:
        (base / LEDGER_ARCHIVE).mkdir()
        (base / LEDGER_ARCHIVE / "TD-002.md").write_text(_entry("TD-002"))
        (base / LEDGER_ARCHIVE / "README.md").write_text("not the ledger's own\n")
    _settle(base)

    def newest() -> float:
        got = ledger.stamp(tmp_path, "main")
        assert got is not None and got[0] == "docs/ledger" and got[2] is None
        return got[1]

    assert newest() == 1000.0
    counted = [base / "TD-001.md", base / "README.md", base]
    if archive:
        counted += [base / LEDGER_ARCHIVE / "TD-002.md", base / LEDGER_ARCHIVE]
    for at, path in enumerate(counted, start=2000):
        _touch(path, float(at))
        assert newest() == float(at), path
    ignored = [base / "rank.yml", base / "notes.txt"]
    if archive:
        ignored.append(base / LEDGER_ARCHIVE / "README.md")
    before = newest()
    for path in ignored:
        _touch(path, 9000.0)
        assert newest() == before, path


# -- the account --------------------------------------------------------------------------------------------------


def test_the_account_counts_the_readings_and_words_prints_them(tmp_path, monkeypatch):
    spent = stall.Spent()
    monkeypatch.setattr(stall, "spent", spent)
    assert "ledgers" not in spent.view() and "ledger reader" not in stall.words(spent.view())
    a, _, _ = _fixture(tmp_path, False)
    reader = ledgerreader.LocalReader({}, [str(a)])
    for _ in range(2):
        reader.read(str(a), NOW, with_history=False, live=None, branch=None)
    assert spent.view()["ledgers"]["n"] == 2
    view = {**spent.view(), "ledgers": {"n": 3, "median": 1.2, "longest": 9.1}}
    assert "ledger reader ×3, median 1.20 s, longest 9.10 s" in stall.words(view)
    assert stall.words({k: v for k, v in view.items() if k != "ledgers"}) != "unreadable"
