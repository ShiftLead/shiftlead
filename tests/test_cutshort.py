"""What a cut-short write leaves (design §4.4 *A press is an operation*, TD-3205): a home stopped between a
write-back's push and its merge leaves a branch and an open pull request; at its start and each hour the home closes
that pull request with a comment and deletes its branch, and deletes such a branch left with no pull request. It
leaves alone one whose tree's lock is held, one younger than a write's bound, and one whose branch or body is not a
write-back's, and skips a repo whose forge cannot be asked; its log says each."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _v3board import ref_of, write_board
from conftest import park_ticks, served

from sessionorc import board, board_moved, cutshort, hosts

ITEM = "2026-09-20 (session `grinder-ao-1` on kmaster) — **Merged, live check pending: the doorbell.** Look."
BOARD_TEXT = f"# User attention\n\nFormat: `- [ ] …`\n\n## Needs the user\n\n- [ ] {ITEM}\n"
LATER = timedelta(minutes=5)  # how long before now a test's write is stamped: nothing reads it


def swept(roots) -> list[dict]:
    """A whole pass, its two looks at once."""
    return cutshort.sweep(roots, cutshort.look(roots))


class _Stopped(BaseException):
    """The home stopping mid-write: no `Refused`, so `_land`'s own cleanup never runs."""


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def gh(root: Path, *args: str) -> str:
    return subprocess.run(["gh", *args], cwd=str(root), capture_output=True, text=True, check=True).stdout.strip()


def made(root: Path, forge) -> Path:
    """A checkout at `root` with a board, its origin a fake forge's."""
    (root / "docs").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    write_board(root, BOARD_TEXT)
    served(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    forge(root)
    return root


@pytest.fixture
def repo(tmp_path, forge) -> Path:
    return made(tmp_path / "repo", forge)


def prs(root: Path) -> dict[str, dict]:
    state = Path(git(root, "remote", "get-url", "origin")) / "fake-gh.json"
    return json.loads(state.read_text())["prs"] if state.exists() else {}


def heads(root: Path) -> set[str]:
    out = git(root, "ls-remote", "--heads", "origin")
    return {line.split("\t", 1)[1].removeprefix("refs/heads/") for line in out.splitlines()}


def stopped_write(root: Path, monkeypatch, at_step: str = "gh pr merge") -> str:
    """A Done pressed on the board, with the home stopped at `at_step`; returns the branch it pushed."""
    real = board._gh

    def stop(t, clock, step, *args):
        if step == at_step:
            raise _Stopped
        return real(t, clock, step, *args)

    monkeypatch.setattr(board, "_gh", stop)
    with pytest.raises(_Stopped):
        board.write_back(root, None, ITEM, "done", key=ref_of(ITEM))
    monkeypatch.setattr(board, "_gh", real)
    left = [b for b in heads(root) if b.startswith(f"board/{root.name}/")]
    assert len(left) == 1, left
    return left[0]


def pushed(root: Path, branch: str, *, body: str | None = None) -> None:
    """Origin gains `branch` at main's head, and an open pull request of it with `body` when one is given."""
    git(root, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    if body is not None:
        gh(root, "pr", "create", "--base", "main", "--head", branch, "--title", "t", "--body", body)


def origin_refuses_deletes(root: Path, refuses: bool = True) -> None:
    bare = Path(git(root, "remote", "get-url", "origin"))
    git(bare, "config", "receive.denyDeletes", "true" if refuses else "false")


def gh_answers(monkeypatch, verb: str, *, rc: int = 0, out: str = "", err: str = "") -> None:
    """The pass's `gh pr <verb>` answers this; every other command it runs is real."""
    real = cutshort._run

    def run(cwd, *argv):
        if argv[1:3] == ("pr", verb):
            return subprocess.CompletedProcess(list(argv), rc, out, err)
        return real(cwd, *argv)

    monkeypatch.setattr(cutshort, "_run", run)


def stamp(at: datetime) -> str:
    return f"{at:%Y%m%d%H%M%S}"


def first_on_path(monkeypatch, bin_dir: Path, name: str, script: str) -> None:
    """`name` becomes `script` for every command run from here on, ahead of the fake forge's or the real one."""
    bin_dir.mkdir()
    (bin_dir / name).write_text(script)
    (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def test_a_stopped_write_s_pull_request_is_closed_and_its_branch_deleted(repo, monkeypatch, caplog):
    branch = stopped_write(repo, monkeypatch)
    assert [p["state"] for p in prs(repo).values()] == ["open"]
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    got = swept([repo])
    assert got == [{"repo": "repo", "branch": branch, "pr": 1, "action": "closed"}]
    assert prs(repo)["1"]["state"] == "closed"
    bare = Path(git(repo, "remote", "get-url", "origin"))
    calls = json.loads((bare / "fake-gh.json").read_text())["calls"]
    close = next(c for c in calls if c[:2] == ["pr", "close"])
    assert close[2] == "1" and close[3] == "--comment" and "What a cut-short write leaves" in close[4]
    assert branch not in heads(repo)
    assert f"closed pull request #1 of repo and deleted its branch {branch}" in caplog.text
    # the next pass finds nothing left
    assert swept([repo]) == []


def test_a_stopped_write_s_branch_with_no_pull_request_is_deleted(repo, monkeypatch, caplog):
    branch = stopped_write(repo, monkeypatch, at_step="gh pr create")  # stopped before its pull request
    assert prs(repo) == {}
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    got = swept([repo])
    assert got == [{"repo": "repo", "branch": branch, "pr": None, "action": "deleted"}]
    assert branch not in heads(repo)
    assert f"deleted branch {branch} of repo, a write-back's left with no pull request" in caplog.text


def test_what_is_not_a_cut_short_write_s_is_left_alone(repo, caplog):
    old = stamp(datetime.now(UTC) - LATER)
    pushed(repo, f"feature/{old}-ccccccc", body=board.PR_BODY)  # a write-back's body on another branch
    pushed(repo, f"board/other/{old}-ddddddd", body=board.PR_BODY)  # another repo's name
    pushed(repo, f"board/repo/{old}-eeeeeee", body="a person's own change")  # a write-back's branch, a person's body
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    before = heads(repo)
    assert swept([repo]) == []
    assert heads(repo) == before
    assert {p["state"] for p in prs(repo).values()} == {"open"}
    assert "cut-short write" not in caplog.text


@pytest.mark.parametrize("skew", [timedelta(minutes=-10), timedelta(minutes=10)])
def test_a_write_begun_between_the_looks_is_left_alone_whatever_its_name_s_time_says(repo, skew):
    """Another home's clock may be ten minutes behind, or ahead: a write under way during a pass is one the first look
    did not find, and one that stood at both looks is closed whatever time its branch's name says."""
    stood = f"board/repo/{stamp(datetime.now(UTC) + skew)}-aaaaaaa"
    pushed(repo, stood, body=board.PR_BODY)
    first = cutshort.look([repo])
    begun = f"board/repo/{stamp(datetime.now(UTC) + skew)}-bbbbbbb"
    pushed(repo, begun, body=board.PR_BODY)
    assert [d["branch"] for d in cutshort.sweep([repo], first)] == [stood]
    assert begun in heads(repo) and stood not in heads(repo)


def test_one_closed_between_the_looks_by_another_home_is_no_failure(repo):
    branch = f"board/repo/{stamp(datetime.now(UTC))}-aaaaaaa"
    pushed(repo, branch, body=board.PR_BODY)
    first = cutshort.look([repo])
    gh(repo, "pr", "close", "1")
    git(repo, "push", "-q", "origin", "--delete", branch)
    assert cutshort.sweep([repo], first) == []


def test_a_tree_whose_lock_is_held_is_left_alone_and_done_once_it_is_free(repo, caplog):
    now = datetime.now(UTC)
    branch = f"queue/repo/{stamp(now - LATER)}-abcdef0"
    pushed(repo, branch, body=board.RANK_BODY)
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    with board.tree_lock(repo):
        got = swept([repo])
    assert got == [{"repo": "repo", "branch": branch, "pr": 1, "action": "busy"}]
    assert prs(repo)["1"]["state"] == "open" and branch in heads(repo)
    assert "pull request #1 of repo left alone, its tree's lock is held" in caplog.text
    assert [d["action"] for d in swept([repo])] == ["closed"]
    assert branch not in heads(repo)


def test_every_write_back_s_body_is_known():
    bodies = {n: b for n, b in vars(board).items() if n.endswith("_BODY")}  # each one, so a new one is asked for here
    assert {"PR_BODY", "ARCHIVE_BODY", "ARCHIVE_GATED_BODY", "CLEAR_BODY"} <= bodies.keys()
    for name, body in bodies.items():
        assert cutshort.write_back_body(body.format(why=board.MOVED_WHY, checks="TD-191, TD-192")), name
    moved = {n: b for n, b in vars(board_moved).items() if n.endswith("_BODY")}  # a moved repo's presses and questions
    assert moved.keys() >= {"ANSWER_BODY", "ASK_BODY"} and all(cutshort.write_back_body(b) for b in moved.values())
    assert not cutshort.write_back_body(board.CLEAR_BODY.format(why=""))
    assert not cutshort.write_back_body(board.ARCHIVE_GATED_BODY.format(checks=""))
    assert not cutshort.write_back_body("Fixes the doorbell.")
    assert cutshort.branch_time("board/repo/20261212101010-abc1234", "repo") == datetime(
        2026, 12, 12, 10, 10, 10, tzinfo=UTC
    )
    assert cutshort.branch_time("board/repo/20261212101010-abc1234", "rep") is None
    assert cutshort.branch_time("sweep/repo/20261212101010-abc1234", "repo") is None


def test_a_branch_whose_digits_are_no_date_is_no_write_back_s(repo):
    branch = "board/repo/20261399000000-abc1234"  # a thirteenth month
    assert cutshort.branch_time(branch, "repo") is None
    old = f"board/repo/{stamp(datetime.now(UTC) - LATER)}-abcdef0"
    pushed(repo, branch)
    pushed(repo, old)
    # it is left alone, and the pass goes on to the one that is a write-back's
    assert swept([repo]) == [{"repo": "repo", "branch": old, "pr": None, "action": "deleted"}]
    assert branch in heads(repo)


def test_a_repo_whose_forge_cannot_be_asked_is_skipped(repo, tmp_path, caplog):
    branch = f"board/repo/{stamp(datetime.now(UTC) - LATER)}-abcdef0"
    pushed(repo, branch)
    origin = git(repo, "remote", "get-url", "origin")
    git(repo, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    got = swept([repo])
    assert [(d["repo"], d["action"]) for d in got] == [("repo", "skipped")]
    assert "repo skipped until the next pass" in caplog.text
    git(repo, "remote", "set-url", "origin", origin)
    assert branch in heads(repo)
    assert [d["action"] for d in swept([repo])] == ["deleted"]


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        ("echo 'HTTP 502: Bad Gateway' >&2; exit 1", "gh pr list: HTTP 502: Bad Gateway"),
        ("echo '<html>Unicorn!</html>'; exit 0", "gh pr list: its answer is not JSON"),
        ('echo \'{"message": "Not Found"}\'; exit 0', "gh pr list: its answer is not a list"),
    ],
    ids=["fails", "not-json", "not-a-list"],
)
def test_open_pull_requests_that_cannot_be_read_are_never_read_as_none(repo, tmp_path, monkeypatch, answer, why):
    """Origin lists its branches and the forge does not say which have an open pull request: read as none, the branch
    of an open one, here a person's on a write-back's branch, would be deleted under it."""
    branch = f"board/repo/{stamp(datetime.now(UTC) - LATER)}-abcdef0"
    pushed(repo, branch, body="a person's own change")
    with monkeypatch.context() as m:
        first_on_path(m, tmp_path / "odd-bin", "gh", f"#!/bin/sh\n{answer}\n")
        assert swept([repo]) == [{"repo": "repo", "action": "skipped", "why": why}]
    assert branch in heads(repo) and prs(repo)["1"]["state"] == "open"
    assert swept([repo]) == []  # the forge answers again: the branch is an open pull request's


def test_a_command_that_does_not_finish_is_stopped_and_its_repo_skipped(repo, tmp_path, monkeypatch, caplog):
    branch = f"board/repo/{stamp(datetime.now(UTC) - LATER)}-abcdef0"
    pushed(repo, branch)
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    with monkeypatch.context() as m:
        first_on_path(m, tmp_path / "hung-bin", "git", "#!/bin/sh\nexec sleep 600\n")
        m.setattr(cutshort, "TIMEOUT", 0.2)
        got = swept([repo])
    why = "git ls-remote did not finish within 0.2 s"
    assert got == [{"repo": "repo", "action": "skipped", "why": why}]
    assert f"repo skipped until the next pass ({why})" in caplog.text
    assert branch in heads(repo)


def test_a_command_that_cannot_start_skips_its_repo(repo, tmp_path, monkeypatch, caplog):
    branch = f"board/repo/{stamp(datetime.now(UTC) - LATER)}-abcdef0"
    pushed(repo, branch)
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    with monkeypatch.context() as m:
        first_on_path(m, tmp_path / "broken-bin", "gh", "#!/no/such/interpreter\n")
        (got,) = swept([repo])
    assert got["action"] == "skipped"
    # named with the system's own words, and no slow forge's
    assert got["why"].startswith("gh pr list could not start: ") and "No such file or directory" in got["why"]
    assert "did not finish" not in got["why"]
    assert f"repo skipped until the next pass ({got['why']})" in caplog.text
    assert branch in heads(repo)


def test_a_pull_request_that_could_not_be_closed_keeps_its_branch(repo, monkeypatch, caplog):
    now = datetime.now(UTC)
    branch = f"board/repo/{stamp(now - LATER)}-abcdef0"
    pushed(repo, branch, body=board.PR_BODY)
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    with monkeypatch.context() as m:
        gh_answers(m, "close", rc=1, err="GraphQL: was submitted too quickly")
        got = swept([repo])
    assert got == [{"repo": "repo", "branch": branch, "pr": 1, "action": "failed"}]
    assert branch in heads(repo) and prs(repo)["1"]["state"] == "open"
    assert "pull request #1 of repo not closed (close: GraphQL: was submitted too quickly)" in caplog.text
    assert "closed pull request" not in caplog.text
    # its tree's lock was let go, and the next pass does it
    assert [d["action"] for d in swept([repo])] == ["closed"]
    assert branch not in heads(repo)


def test_a_branch_with_no_pull_request_that_could_not_be_deleted_is_said(repo, caplog):
    now = datetime.now(UTC)
    branch = f"queue/repo/{stamp(now - LATER)}-abcdef0"
    pushed(repo, branch)
    origin_refuses_deletes(repo)
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    assert swept([repo]) == [{"repo": "repo", "branch": branch, "pr": None, "action": "failed"}]
    assert branch in heads(repo)
    assert f"branch {branch} of repo not deleted (git push --delete: " in caplog.text
    assert "deleted branch" not in caplog.text
    origin_refuses_deletes(repo, False)
    assert [d["action"] for d in swept([repo])] == ["deleted"]


def test_a_closed_pull_request_whose_branch_could_not_be_deleted_is_said(repo, caplog):
    now = datetime.now(UTC)
    branch = f"board/repo/{stamp(now - LATER)}-abcdef0"
    pushed(repo, branch, body=board.PR_BODY)
    origin_refuses_deletes(repo)
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    assert [d["action"] for d in swept([repo])] == ["closed"]
    assert prs(repo)["1"]["state"] == "closed" and branch in heads(repo)
    assert "closed pull request #1 of repo and could not delete (git push --delete: " in caplog.text


def test_a_branch_gone_before_its_delete_counts_as_deleted(repo, monkeypatch, caplog):
    """Another hand deletes the branch between the pass's listing and its own delete: git's refusal of the second
    delete is no failure."""
    now = datetime.now(UTC)
    branch = f"queue/repo/{stamp(now - LATER)}-abcdef0"
    pushed(repo, branch)
    real, refused = cutshort._run, []

    def run(cwd, *argv):
        if argv[:2] != ("git", "push"):
            return real(cwd, *argv)
        git(repo, "push", "-q", "origin", "--delete", branch)
        cp = real(cwd, *argv)
        refused.append(cp.returncode != 0)
        return cp

    monkeypatch.setattr(cutshort, "_run", run)
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    assert swept([repo]) == [{"repo": "repo", "branch": branch, "pr": None, "action": "deleted"}]
    assert refused == [True]
    assert "not deleted" not in caplog.text


def test_each_repo_is_asked_once_by_its_first_checkout_there_is(repo, tmp_path):
    """A missing directory is passed over and does not take its name; a second checkout of a name is not asked (this
    one has no origin, so asking it would say `skipped`)."""
    now = datetime.now(UTC)
    branch = f"board/repo/{stamp(now - LATER)}-abcdef0"
    pushed(repo, branch, body=board.PR_BODY)
    second = tmp_path / "second" / "repo"
    second.mkdir(parents=True)
    git(second, "init", "-q")
    got = swept([tmp_path / "missing" / "repo", repo, second])
    assert got == [{"repo": "repo", "branch": branch, "pr": 1, "action": "closed"}]


def test_a_host_without_gh_skips_each_repo_and_says_why(repo, tmp_path, monkeypatch, caplog):
    branch = f"board/repo/{stamp(datetime.now(UTC) - LATER)}-abcdef0"
    pushed(repo, branch)
    other = tmp_path / "other"
    other.mkdir()
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    why = "gh is not installed"
    with monkeypatch.context() as m:
        m.setattr(cutshort.shutil, "which", lambda name: None)
        got = swept([repo, other])
    assert got == [{"repo": r, "action": "skipped", "why": why} for r in ("repo", "other")]
    for r in ("repo", "other"):
        assert f"{r} skipped until the next pass ({why})" in caplog.text
    assert branch in heads(repo)


def test_one_repo_s_fault_is_logged_and_the_pass_goes_on(repo, tmp_path, forge, monkeypatch, caplog):
    """The forge's answer for the first repo lacks a field the pass reads, a fault it does not expect: the pass
    raises nothing, its log has the traceback, and the next repo's branch is deleted all the same."""
    other = made(tmp_path / "other", forge)
    old = stamp(datetime.now(UTC) - LATER)
    pushed(repo, f"board/repo/{old}-abcdef0")
    pushed(other, f"board/other/{old}-abcdef0")
    rows = json.dumps([{"headRefName": f"board/repo/{old}-abcdef0", "body": board.PR_BODY}])  # no `number`
    (tmp_path / "rows.json").write_text(rows)
    script = (
        f'#!/bin/sh\nif [ "$(pwd -P)" = "{repo.resolve()}" ]; then exec cat "{tmp_path}/rows.json"; fi\n'
        f'exec "{shutil.which("gh")}" "$@"\n'
    )
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    with monkeypatch.context() as m:
        first_on_path(m, tmp_path / "odd-bin", "gh", script)
        got = swept([repo, other])
    assert got == [
        {"repo": "repo", "action": "skipped", "why": "failed"},
        {"repo": "other", "branch": f"board/other/{old}-abcdef0", "pr": None, "action": "deleted"},
    ]
    faults = [r for r in caplog.records if r.levelno == logging.ERROR]
    fault = faults[-1]  # each of the pass's two looks says it
    assert [r.getMessage() for r in faults] == ["cut-short write: repo failed"] * 2
    assert fault.exc_info and fault.exc_info[0] is KeyError
    assert f"board/repo/{old}-abcdef0" in heads(repo) and heads(other) == {"main"}


async def test_the_home_runs_the_pass_at_its_start_and_then_hourly(agent, repo, monkeypatch, caplog):
    """The home stopped between a write's push and its merge, then started: its first tick closes the pull request
    and deletes the branch, in a task of its own; the next tick within the hour runs no pass."""
    branch = stopped_write(repo, monkeypatch)
    await park_ticks(agent)
    reg = hosts.default_repos_registry()
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text(f"{repo}\n")
    ran: list[list] = []

    def later(roots, stood):
        got = cutshort.sweep(roots, stood)
        ran.append(got)
        return got

    monkeypatch.setattr(cutshort, "LOOK", cutshort.look)
    monkeypatch.setattr(cutshort, "SWEEP", later)
    monkeypatch.setattr(cutshort, "APART", 0)
    agent._cutshort_at = float("-inf")  # a home just started
    caplog.set_level(logging.INFO, logger="sessionorc.cutshort")
    await agent.tick()
    await agent._cutshort_task
    assert ran == [[{"repo": "repo", "branch": branch, "pr": 1, "action": "closed"}]]
    assert prs(repo)["1"]["state"] == "closed" and branch not in heads(repo)
    assert "closed pull request #1 of repo" in caplog.text
    await agent.tick()
    assert len(ran) == 1  # not again within the hour
