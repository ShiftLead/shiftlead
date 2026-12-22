"""One lock a tree (design §4.4 *A press is an operation*, TD-3194): a board's, a ledger's and the rank's writes take
the lock of the tree they write, so one repo's write never waits on another's, and two on one tree never interleave."""

from __future__ import annotations

import threading

import pytest

from sessionorc import board

HOLD = 2.0  # seconds a test waits on a thread it expects to finish or start
HELD_AT_MOST = 30.0  # a held write's cap, only so a failing test cannot hang; each test sets `go` to release it


def _held(monkeypatch) -> tuple[threading.Event, threading.Event, list[str]]:
    """Every write-back's work (`_write_back`) records its repo and blocks on `go` when the repo is `slow`;
    every rank flush's (`_land_rank`) records and returns at once."""
    entered, go, log = threading.Event(), threading.Event(), []

    def write(root, *_a, **_k):
        log.append(f"in {root.name}")
        if root.name == "slow":
            entered.set()
            go.wait(HELD_AT_MOST)
        log.append(f"out {root.name}")
        return {"commit": root.name}

    def rank(root, *_a, **_k):
        log.append(f"in rank {root.name}")
        log.append(f"out rank {root.name}")
        return {"commit": root.name}

    monkeypatch.setattr(board, "_write_back", write)
    monkeypatch.setattr(board, "_land_rank", rank)
    return entered, go, log


def _press(root: str, out: list) -> threading.Thread:
    t = threading.Thread(target=lambda: out.append(board.write_back(root, None, "x", "done")), daemon=True)
    t.start()
    return t


@pytest.mark.unit
def test_a_write_on_another_repo_s_board_lands_while_one_tree_s_write_is_held(tmp_path, monkeypatch):
    entered, go, log = _held(monkeypatch)
    out: list = []
    slow = _press(str(tmp_path / "slow"), out)
    assert entered.wait(HOLD)
    quick_out: list = []

    def quick():
        quick_out.append(board.write_back(str(tmp_path / "quick"), None, "x", "done"))
        quick_out.append(board.land_rank(str(tmp_path / "other"), "docs/queue.md", {}, "m"))

    try:
        other = threading.Thread(target=quick, daemon=True)
        other.start()
        other.join(HOLD)
        # Both landed while the slow write still held its tree: neither waited on it. No clock is read; a lock for
        # every repo leaves `other` blocked until `go` is set, so it is still alive here.
        assert not other.is_alive() and "out slow" not in log
        assert quick_out == [{"commit": "quick"}, {"commit": "other"}]
        assert log[-4:] == ["in quick", "out quick", "in rank other", "out rank other"]
    finally:
        go.set()
    slow.join(HOLD)
    assert out == [{"commit": "slow"}]


@pytest.mark.unit
def test_two_writes_on_one_tree_run_one_after_the_other(tmp_path, monkeypatch):
    entered, go, log = _held(monkeypatch)
    out: list = []
    first = _press(str(tmp_path / "slow"), out)
    assert entered.wait(HOLD)
    rank = threading.Thread(
        target=lambda: out.append(board.land_rank(str(tmp_path / "slow"), "docs/queue.md", {}, "m")), daemon=True
    )
    rank.start()
    try:
        rank.join(0.3)
        assert rank.is_alive() and "in rank slow" not in log  # waits on the tree's lock
    finally:
        go.set()
    first.join(HOLD)
    rank.join(HOLD)
    assert log == ["in slow", "out slow", "in rank slow", "out rank slow"]


@pytest.mark.unit
def test_a_tree_s_lock_is_one_lock_by_its_repo_name(tmp_path):
    assert board.tree_lock(tmp_path / "a" / "r") is board.tree_lock(tmp_path / "b" / "r") is board.tree_lock_named("r")
    assert board.tree_lock(tmp_path / "r") is not board.tree_lock(tmp_path / "s")
