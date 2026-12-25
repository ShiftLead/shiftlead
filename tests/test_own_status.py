"""The home's own change says so in the status (design §4.4, TD-3825): where the repo sets `precheck`, every
commit the home lands through `board._land` — a board press, a rank flush, a join — carries `cadence/precheck`
before its pull request is opened, and a required set never names it."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import pytest
from test_board import REF, git, make_repo, on_origin
from test_rank import _age_found, _join_and_prune

from sessionorc import board, rank, reports
from sessionorc import ledgerboard as lb

RANK = "docs/technical_debt_rank.yml"


@pytest.fixture
def repo(tmp_path, forge) -> Path:
    return _with_precheck(make_repo(tmp_path, forge))


def _with_precheck(root: Path, toml: str = 'precheck = "true"\n') -> Path:
    (root / "docs" / "cadence.toml").write_text(toml)
    git(root, "add", "docs/cadence.toml")
    git(root, "commit", "-q", "-m", "the precheck")
    git(root, "push", "-q", "origin", "main")
    return root


def _forge_state(root: Path) -> dict:
    origin = git(root, "remote", "get-url", "origin")
    return json.loads((Path(origin) / "fake-gh.json").read_text())


def _assert_written(root: Path, before: int = 0) -> None:
    """One status on each pull request's pushed commit, written before that pull request was opened."""
    state = _forge_state(root)
    statuses, prs = state.get("statuses", []), state["prs"]
    assert len(statuses) == len(prs) > before
    for status, pr in zip(statuses, prs.values(), strict=True):
        assert status["state"] == "success" and status["context"] == reports.PRECHECK_CONTEXT
        assert status["description"] == "written by shiftlead, no tests run"
        assert pr["head"].endswith(f"-{status['sha'][:7]}"), "on the commit pushed, the branch's own"
    order = ["api" if c[0] == "api" else c[1] for c in state["calls"] if c[0] == "api" or c[:2] == ["pr", "create"]]
    assert order == ["api", "create"] * len(prs)


def test_a_board_press_writes_the_status_before_the_pull_request(repo):
    board.write_back(repo, None, "", "snooze", "2026-10-01", key=REF)
    _assert_written(repo)


def test_a_rank_flush_writes_it_too(repo):
    board.land_rank(repo, RANK, {"TD-005": "0|5"}, lb.queue_subject("shiftlead", "rank", ["TD-005"]))
    _assert_written(repo)


async def test_a_join_writes_it_too(agent, tmp_path, forge):
    from conftest import park_ticks
    from test_rank import NOW, archives

    await park_ticks(agent)
    root, r = _join_and_prune(tmp_path)
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.com"), ("config", "user.name", "t")):
        git(Path(root), *args)
    git(Path(root), "add", "-A")
    git(Path(root), "commit", "-q", "-m", "init")
    forge(Path(root))
    _with_precheck(Path(root))
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)
    await agent._queue_pass(NOW)
    await agent._rank_pass(NOW)
    _age_found(agent)
    await agent._rank_pass(NOW)
    await agent._rank_task
    assert on_origin(Path(root), "log", "-1", "--format=%s", "origin/main").startswith(
        lb.queue_subject(rank.TOOL, "join", ["TD-006"])
    )
    _assert_written(Path(root))


@pytest.mark.parametrize("toml", [None, 'precheck = ""\n', "precheck = [\n"])
def test_a_repo_with_no_precheck_or_an_unreadable_file_writes_none(tmp_path, forge, toml):
    root = make_repo(tmp_path, forge)
    if toml is not None:
        _with_precheck(root, toml)
    assert board.write_back(root, None, "", "snooze", "2026-10-01", key=REF)["commit"]
    assert not _forge_state(root).get("statuses")
    assert not [c for c in _forge_state(root)["calls"] if c[0] == "api"]


@pytest.mark.parametrize("mode", ["fail", "hang"])
def test_a_status_that_fails_or_hangs_still_merges(repo, monkeypatch, caplog, mode):
    monkeypatch.setenv("FAKE_GH_STATUS", mode)
    caplog.set_level(logging.WARNING, logger=board.__name__)
    started = time.monotonic()
    got = board.write_back(repo, None, "", "snooze", "2026-10-01", key=REF)
    took = time.monotonic() - started
    assert got["pr"] == 1 and got["commit"] == on_origin(repo, "rev-parse", "--short", "origin/main")
    assert f"no {reports.PRECHECK_CONTEXT} status on" in caplog.text
    if mode == "hang":
        assert board.STATUS_TIMEOUT <= took < 30.0, "stopped after its five seconds, far short of the hang"


@pytest.mark.parametrize(
    ("contexts", "read"), [([reports.PRECHECK_CONTEXT], []), ([reports.PRECHECK_CONTEXT, "lint"], ["lint"])]
)
def test_a_required_set_never_names_the_precheck(tmp_path, monkeypatch, contexts, read):
    rules = [{"type": "required_status_checks", "parameters": {"required_status_checks": [
        {"context": c} for c in contexts
    ]}}]  # fmt: skip
    monkeypatch.setattr(
        reports, "_gh_api", lambda d, path, timeout: (rules if "/rules/" in path else {"contexts": contexts}, None)
    )
    got = reports.required_checks(tmp_path, "main")
    assert got == read
    # so a fork's `done` with a red CI run is refused as before, and with another required check that one alone counts
    view = {"state": "OPEN", "statusCheckRollup": [
        {"name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"},
        {"context": "lint", "state": "SUCCESS"},
    ]}  # fmt: skip
    assert reports.at_done(view, got)["word"] == ("refused" if not read else "green")
