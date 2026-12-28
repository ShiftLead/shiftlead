"""TD-132 slice 1, design §6 *Promote*: the `promote:` block read by key alone, the three readings, the
three preconditions, the run detached with its intent file written first, its outcome read from
`check` and never from its exit code, and the home's pass that keeps `promotes` on `host` and files the
*promoted …* note."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from conftest import park_ticks

from sessionorc import hosts, promote
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import Session
from sessionorc.store import AttentionStore

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _git(root: Path, *args: str) -> str:
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), **GIT_ENV}
    cp = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=env)
    return cp.stdout.strip()


def _commit(root: Path, name: str) -> str:
    (root / name).write_text(name)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", name)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A bare origin and the home's checkout of it on main, clean; `live` is a file outside the
    checkout that `check` prints and `run` writes — the promote made of two shell lines."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "remote", "add", "origin", str(origin))
    live = tmp_path / "live"
    (root / ".shiftlead.yml").write_text(
        f"promote:\n  run: git rev-parse HEAD > {live}\n  check: cat {live}\n"
    )  # fmt: skip
    first = _commit(root, "a")
    _git(root, "push", "-q", "origin", "main")
    live.write_text(first + "\n")
    monkeypatch.setattr(promote, "read_checks", lambda root, sha, keep=True, rule=False: ("green", "", None, None))
    return root


def _merge(root: Path, name: str) -> str:
    """A merge to main as the home sees it: pushed to origin, and the checkout fast-forwarded (a
    checkout left behind reads as not on main's head, precondition 1)."""
    sha = _commit(root, name)
    _git(root, "push", "-q", "origin", "main")
    return sha


def _finished(pid: int) -> bool:
    """Exited — a zombie or gone — without reaping it: the pass under test is what must reap."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] == "Z"
    except OSError:
        return True


def _wait_gone(pid: int) -> None:
    deadline = time.monotonic() + 10
    while not _finished(pid) and time.monotonic() < deadline:
        time.sleep(0.05)


def test_the_block_is_read_by_key_alone(tmp_path):
    assert promote.block_at(tmp_path) is None  # no file
    (tmp_path / ".shiftlead.yml").write_text("roles: {}\n")
    assert promote.block_at(tmp_path) is None  # no key
    (tmp_path / ".shiftlead.yml").write_text("promote:\n  run: x\n  check: y\nroles: {nonsense: 1}\n")
    assert promote.block_at(tmp_path) == {"run": "x", "check": "y"}
    (tmp_path / ".shiftlead.yml").write_text("promote:\n  run: x\n")
    with pytest.raises(ValueError, match="needs check"):
        promote.block_at(tmp_path)
    (tmp_path / ".shiftlead.yml").write_text("promote: [x]\n")
    with pytest.raises(ValueError, match="mapping"):
        promote.block_at(tmp_path)
    (tmp_path / ".shiftlead.yml").write_text("promote: {run: x\n")
    with pytest.raises(ValueError, match="cannot be read"):
        promote.block_at(tmp_path)


def test_check_is_a_full_commit_or_the_reason(tmp_path):
    assert promote.read_live(tmp_path, "echo " + "a" * 40) == ("a" * 40, "")
    assert promote.read_live(tmp_path, "echo not deployed >&2; exit 1") == (None, "not deployed")
    assert promote.read_live(tmp_path, "echo abc") == (None, "check did not print one full commit")


def test_main_is_read_after_a_fetch_and_the_tree_is_precondition_one(checkout):
    r = promote.read_main(checkout)
    assert r["main"] == _git(checkout, "rev-parse", "HEAD") and r["tree"] is None and "fetch_why" not in r
    (checkout / "a").write_text("changed")
    assert promote.read_main(checkout)["tree"] == "the checkout has 1 uncommitted change"
    _git(checkout, "checkout", "-q", "--", "a")
    _git(checkout, "checkout", "-q", "-b", "td1-x")
    _commit(checkout, "b")
    assert promote.read_main(checkout)["tree"].startswith("the checkout is on td1-x at ")


def _fake_gh(monkeypatch, runs, statuses=(), rc=0, err="", status_rc=0, toml=(None, None)):
    """`gh api`'s check runs and commit statuses, each by its path; the repo's `precheck` is `toml`."""
    calls = []

    def run(argv, **kw):
        calls.append(argv[2])
        if argv[2].split("?")[0].endswith("/status"):
            out = json.dumps({"state": "pending", "statuses": list(statuses)})
            return subprocess.CompletedProcess(argv, status_rc, stdout=out, stderr="HTTP 502" if status_rc else "")
        return subprocess.CompletedProcess(argv, rc, stdout=json.dumps({"check_runs": runs}), stderr=err)

    monkeypatch.setattr(promote.subprocess, "run", run)
    monkeypatch.setattr(promote.cadence, "precheck_command", lambda root, rev: toml)
    from sessionorc import board

    monkeypatch.setattr(board, "default_branch", lambda root: "main")
    return calls


def test_the_checks_verdict(monkeypatch, tmp_path):
    done = {"status": "completed", "conclusion": "success"}
    _fake_gh(monkeypatch, [done, {"status": "completed", "conclusion": "skipped"}])
    assert promote.read_checks(tmp_path, "f" * 40) == ("green", "", None, None)
    _fake_gh(monkeypatch, [done, {"status": "in_progress", "conclusion": None}])
    assert promote.read_checks(tmp_path, "f" * 40) == ("pending", "", None, None)
    _fake_gh(monkeypatch, [{"status": "in_progress"}, {"status": "completed", "conclusion": "failure"}])
    assert promote.read_checks(tmp_path, "f" * 40) == ("failed", "", None, None)
    _fake_gh(monkeypatch, [])
    assert promote.read_checks(tmp_path, "f" * 40) == ("unknown", "no check runs on fffffff", None, None)
    _fake_gh(monkeypatch, [], rc=1, err="HTTP 403: API rate limit exceeded")
    assert promote.read_checks(tmp_path, "f" * 40) == ("unknown", "HTTP 403: API rate limit exceeded", None, None)


# design §6 *Promote*: the check-run conclusions that fail a reading, and those that pass, written out here
# rather than read from `promote.FAILED`, so a conclusion dropped from the set fails this test (TD-2805)
FAILING_CONCLUSIONS = ("failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale")
PASSING_CONCLUSIONS = ("success", "neutral", "skipped")


@pytest.mark.parametrize("conclusion", FAILING_CONCLUSIONS)
def test_each_failing_conclusion_fails_the_reading(monkeypatch, tmp_path, conclusion):
    """TD-2805: a cancelled or timed-out run, and each other failing conclusion, is never a green one."""
    runs = [{"status": "completed", "conclusion": "success"}, {"status": "completed", "conclusion": conclusion}]
    _fake_gh(monkeypatch, runs)
    assert promote.read_checks(tmp_path, "f" * 40) == ("failed", "", None, None)


@pytest.mark.parametrize("conclusion", PASSING_CONCLUSIONS)
def test_each_passing_conclusion_reads_green(monkeypatch, tmp_path, conclusion):
    _fake_gh(monkeypatch, [{"status": "completed", "conclusion": conclusion}])
    assert promote.read_checks(tmp_path, "f" * 40) == ("green", "", None, None)


def _status(state: str, context: str = "cadence/precheck") -> dict:
    return {"context": context, "state": state}


def test_the_commit_statuses_fold_in_beside_the_runs(monkeypatch, tmp_path):
    """TD-1037: a status's `failure` or `error` fails, `pending` keeps it pending, and statuses alone are read."""
    done = {"status": "completed", "conclusion": "success"}
    sha = "f" * 40
    calls = _fake_gh(monkeypatch, [], [_status("success", "ci/x")])  # statuses only
    assert promote.read_checks(tmp_path, sha) == ("green", "", None, None)
    assert calls == [
        "repos/{owner}/{repo}/commits/" + sha + "/check-runs?per_page=100",
        "repos/{owner}/{repo}/commits/" + sha + "/status?per_page=100",
    ]
    _fake_gh(monkeypatch, [done], [_status("success", "ci/x")])  # both
    assert promote.read_checks(tmp_path, sha)[0] == "green"
    for state in ("failure", "error"):
        _fake_gh(monkeypatch, [done], [_status(state, "ci/x")])
        assert promote.read_checks(tmp_path, sha)[0] == "failed"
    _fake_gh(monkeypatch, [done], [_status("pending", "ci/x")])
    assert promote.read_checks(tmp_path, sha)[0] == "pending"
    # the combined `state` (pending for no status at all) is never read
    _fake_gh(monkeypatch, [done], [])
    assert promote.read_checks(tmp_path, sha)[0] == "green"
    _fake_gh(monkeypatch, [done], status_rc=1)
    assert promote.read_checks(tmp_path, sha) == ("unknown", "HTTP 502", None, None)


def test_the_newest_of_two_precheck_statuses_is_the_precheck(monkeypatch, tmp_path):
    """TD-1056: `commits/<sha>/status` lists statuses newest first, so of two `cadence/precheck` statuses the
    first is the precheck — a re-run's success over an earlier failure, and the reverse."""
    done, set_ = {"status": "completed", "conclusion": "success"}, ("pdm run test", None)
    for newest, older in (("success", "failure"), ("failure", "success")):
        _fake_gh(monkeypatch, [done], [_status(newest), _status(older)], toml=set_)
        assert promote.read_checks(tmp_path, "a" * 40)[3] == newest


def test_main_needs_a_green_precheck_where_the_repo_sets_one(monkeypatch, tmp_path):
    """TD-1037: with `precheck` set, main's head is green only beside a successful `cadence/precheck`; the
    reading's `precheck` field says what the status read found."""
    done = {"status": "completed", "conclusion": "success"}
    sha, set_ = "a" * 40, ("pdm run test", None)
    _fake_gh(monkeypatch, [done], toml=set_)
    assert promote.read_checks(tmp_path, sha) == ("unknown", "no cadence/precheck on aaaaaaa", None, "absent")
    _fake_gh(monkeypatch, [], toml=set_)  # nothing at all: still the precheck's absence
    assert promote.read_checks(tmp_path, sha) == ("unknown", "no cadence/precheck on aaaaaaa", None, "absent")
    _fake_gh(monkeypatch, [done], [_status("success")], toml=set_)
    assert promote.read_checks(tmp_path, sha) == ("green", "", None, "success")
    _fake_gh(monkeypatch, [], [_status("success")], toml=set_)
    assert promote.read_checks(tmp_path, sha) == ("green", "", None, "success")
    for state, field in (("failure", "failure"), ("error", "failure")):
        _fake_gh(monkeypatch, [done], [_status(state)], toml=set_)
        assert promote.read_checks(tmp_path, sha) == ("failed", "", None, field)
    _fake_gh(monkeypatch, [done], [_status("pending")], toml=set_)
    assert promote.read_checks(tmp_path, sha) == ("pending", "", None, "pending")
    _fake_gh(monkeypatch, [{"status": "completed", "conclusion": "failure"}], [_status("success")], toml=set_)
    assert promote.read_checks(tmp_path, sha) == ("failed", "", None, "success")  # a failed run beside it
    _fake_gh(monkeypatch, [done], status_rc=1, toml=set_)
    assert promote.read_checks(tmp_path, sha) == ("unknown", "HTTP 502", None, "unread")
    _fake_gh(monkeypatch, [], rc=1, err="HTTP 403: API rate limit exceeded", toml=set_)  # the runs' read failed first
    assert promote.read_checks(tmp_path, sha) == ("unknown", "HTTP 403: API rate limit exceeded", None, "unread")
    # a file that does not parse leaves it unknown with that why, and `precheck` null
    _fake_gh(monkeypatch, [done], [_status("success")], toml=(None, "docs/cadence.toml does not parse"))
    assert promote.read_checks(tmp_path, sha) == ("unknown", "docs/cadence.toml does not parse", None, None)
    # unset: as before, the precheck's status read as any other
    _fake_gh(monkeypatch, [done])
    assert promote.read_checks(tmp_path, sha) == ("green", "", None, None)
    # a rollback's commit (`keep=False`) never reads the rule: `precheck_command` is not asked
    _fake_gh(monkeypatch, [done], toml=set_)
    monkeypatch.setattr(promote.cadence, "precheck_command", lambda root, rev: pytest.fail("asked"))
    assert promote.read_checks(tmp_path, sha, False) == ("green", "", None, None)


def test_the_preconditions_in_order_and_the_press_goes_through_the_checks():
    ok = {"main": "m", "tree": None, "checks": "green"}
    assert promote.unmet(ok) is None
    # the checkout is not asked (TD-2314): a dirty or unread tree is the precheck on main's, never (1)
    assert promote.unmet({**ok, "tree": "dirty"}) is None
    assert promote.unmet({"main": "m", "checks": "green"}) is None
    assert promote.unmet({**ok, "main": None, "main_why": "no origin"}) == ("main", "main cannot be read: no origin")
    assert promote.unmet({**ok, "checks": "pending"}) == ("checks", "checks on main are pending")
    assert promote.unmet({**ok, "checks": "pending"}, press=True) is None
    assert promote.unmet({**ok, "inflight": {"sha": "abcdef12"}}, press=True)[0] == "inflight"
    # a failure blocks only its own commit, and only the policy (TD-1554): never a press
    assert promote.unmet({**ok, "failed": {"sha": "m", "blocks": "m"}}, press=True) is None
    assert promote.unmet({**ok, "failed": {"sha": "m", "blocks": "m"}}) == (
        "failed",
        "a failure blocks m: auto retries once main moves past it",
    )
    assert promote.unmet({**ok, "failed": {"sha": "x", "blocks": "x"}}) is None  # main moved past it
    assert promote.unmet({**ok, "failed": {"sha": "m"}})[0] == "failed"  # one from before `blocks`: its sha


def test_by_hand_the_pass_reads_and_starts_nothing(checkout):
    _merge(checkout, "b")
    readings, notes, bad, _, _ = promote.survey([str(checkout)], {}, True, {}, datetime.now(UTC))
    r = readings["repo"]
    assert (r["ahead"], r["checks"], r["auto"], r["inflight"], r["unmet"], notes, bad) == (
        1,
        "green",
        False,
        None,
        None,
        [],
        {},
    )
    assert r["live"] != r["main"]


@pytest.mark.parametrize("pre", ["absent", "success", "failure", "pending", "unread", None])
def test_the_pass_keeps_the_checks_precheck_on_the_reading(checkout, monkeypatch, pre):
    """TD-1037, TD-1055: `read_checks`'s fourth value reaches the reading as `precheck`, which `ao pr wait`
    and the precheck on main read; nothing is started here, so main's own precheck is stubbed."""
    monkeypatch.setattr(promote, "read_checks", lambda root, sha, keep=True, rule=False: ("green", "", None, pre))
    monkeypatch.setattr(promote, "precheck_on_main", lambda *a, **kw: None)
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {}, datetime.now(UTC))
    assert "precheck" in readings["repo"] and readings["repo"]["precheck"] == pre


def test_the_pass_reads_live_at_and_the_pending_commits_for_the_build_chip(checkout):
    """§6 *Promote* (TD-539, TD-904): beside the three readings, `live_at` — live's committer time — and
    `pending`, every one of main's commits past live, newest first (`pending_more` 0: the chip cuts); empty at main."""
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {}, datetime.now(UTC))
    r = readings["repo"]
    assert r["live_at"] == _git(checkout, "log", "-1", "--format=%cI", r["live"])
    assert (r["pending"], r["pending_more"]) == ([], 0)
    shas = [_merge(checkout, n) for n in ("b", "c", "d")]
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {}, datetime.now(UTC))
    r = readings["repo"]
    assert r["ahead"] == 3 and r["pending"] == [
        {"sha": s, "subject": n} for s, n in zip(shas[::-1], "dcb", strict=True)
    ]
    assert r["pending_more"] == 0
    for i in range(10):
        _merge(checkout, f"m{i}")
    r = promote.survey([str(checkout)], readings, True, {}, datetime.now(UTC))[0]["repo"]
    assert len(r["pending"]) == 13 and r["pending_more"] == 0 and r["pending"][0]["subject"] == "m9"
    # an unknown live or main leaves what it cannot read absent
    assert promote.read_since(checkout, None, r["main"]) == {}
    assert set(promote.read_since(checkout, r["live"], None)) == {"live_at", "promoted"}
    assert promote.read_since(checkout, "0" * 40, r["main"]) == {}


def test_auto_waits_for_main_to_settle(checkout, monkeypatch):
    _merge(checkout, "b")
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, datetime.now(UTC))
    assert readings["repo"]["inflight"] is None  # main moved a moment ago
    later = datetime.now(UTC) + timedelta(seconds=promote.PROMOTE_SETTLE + 1)
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, later)
    assert readings["repo"]["inflight"]["by"] == "auto"


def test_auto_waits_for_a_reading_of_live(checkout, monkeypatch, tmp_path):
    """§6 (Paul, 2026-09-28): `auto` never acts on a live it could not read; the press still can."""
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    (tmp_path / "live").unlink()  # `check` fails: live is unknown, with why
    main = _merge(checkout, "b")
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, datetime.now(UTC))
    r = readings["repo"]
    assert r["live"] is None and r["live_why"] and r["inflight"] is None
    assert r["unmet"] is None and promote.unmet(r, press=True) is None  # nothing refuses the person's press
    (tmp_path / "live").write_text(_git(checkout, "rev-parse", "HEAD~1") + "\n")  # a reading lands
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, datetime.now(UTC))
    assert readings["repo"]["inflight"]["sha"] == main


def test_auto_waits_while_check_stops_answering_though_a_last_reading_is_kept(checkout, monkeypatch, tmp_path):
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, datetime.now(UTC))
    first = readings["repo"]["live"]
    assert first and readings["repo"]["inflight"] is None  # live is main: nothing to do
    (tmp_path / "live").unlink()  # `check` stops answering
    _merge(checkout, "b")
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, datetime.now(UTC))
    r = readings["repo"]
    assert r["live"] == first and r["live_why"] and r["inflight"] is None
    # the kept reading is a wait that stands (§6 *A wait that stands is told*, TD-2351): main ahead and checks
    # green, yet `waiting` and `stale_of` read `live_why` and so count it, and tell it once it has stood
    assert r["checks"] == "green" and r["live"] != r["main"] and promote.unmet(r) is None
    assert promote.waiting(r), "a live commit kept beside a live_why is still a wait"
    later = datetime.now(UTC) + timedelta(seconds=promote.PROMOTE_STALE + 60)
    readings, notes, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, later)
    stale = readings["repo"]["stale"]
    assert stale and stale["why"] == f"waiting for a live reading — {readings['repo']['live_why']}"
    assert len(notes) == 1 and notes[0][0].startswith("auto promote of `repo` has waited "), notes
    assert notes[0][1] == "promote-stale:repo", "a wait that stands folds into its own last note (§4.10 rule 2)"
    assert notes[0][0].endswith(f" — {stale['why']}"), "told once it has stood, in its own words"


def test_auto_promotes_once_and_the_outcome_is_read_from_check(checkout, monkeypatch):
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    _merge(checkout, "b")
    main = _merge(checkout, "c")
    readings, notes, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, datetime.now(UTC))
    intent = readings["repo"]["inflight"]
    assert intent["sha"] == main and intent["ahead"] == 2 and notes == []
    assert json.loads((promote.repo_dir("repo") / "inflight.json").read_text())["pid"] == intent["pid"]
    _wait_gone(intent["pid"])
    readings, notes, _, _, _ = promote.survey([str(checkout)], readings, False, {"repo": True}, datetime.now(UTC))
    assert notes == [(f"promoted `repo` `{main[:7]}` — 2 commits", "promote:repo")]
    assert readings["repo"]["inflight"] is None and readings["repo"]["live"] == main
    assert not (promote.repo_dir("repo") / "inflight.json").exists()
    assert (promote.repo_dir("repo") / f"{main}.log").exists()
    with pytest.raises(ChildProcessError):  # reaped: no zombie left behind
        os.waitpid(intent["pid"], os.WNOHANG)
    readings, notes, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, datetime.now(UTC))
    assert readings["repo"]["inflight"] is None and notes == []  # live is main: nothing to do


def test_a_run_that_leaves_live_elsewhere_fails_and_blocks_its_commit(checkout, monkeypatch, tmp_path):
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    (checkout / ".shiftlead.yml").write_text(
        f"promote:\n  run: echo it broke; exit 3\n  check: cat {tmp_path / 'live'}\n"
    )
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "block")
    _git(checkout, "push", "-q", "origin", "main")
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, datetime.now(UTC))
    _wait_gone(readings["repo"]["inflight"]["pid"])
    readings, notes, _, _, _ = promote.survey([str(checkout)], readings, False, {"repo": True}, datetime.now(UTC))
    f = readings["repo"]["failed"]
    sha = readings["repo"]["main"]
    assert f["why"].startswith("the run ended and live is ") and f["tail"] == ["it broke"]
    assert f["exit"] == 3 and f["blocks"] == sha  # a promote blocks its own commit (TD-1554)
    assert notes == [
        (f"promote of `repo` `{sha[:7]}` failed — {f['why']}", "promote:repo")
    ]  # its note, once, beside the fail
    assert readings["repo"]["unmet"]["name"] == "failed"
    readings, notes, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, datetime.now(UTC))
    assert readings["repo"]["inflight"] is None and notes == []  # nothing at the blocked commit, no second note
    assert readings["repo"]["acts"] is None
    # main moves past it: `auto` retries at the new head, and its start clears the failure
    new = _merge(checkout, "fix")
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, datetime.now(UTC))
    assert readings["repo"]["inflight"]["sha"] == new
    assert readings["repo"]["failed"] is None and promote.failed("repo") is None


def test_a_run_past_the_bound_is_killed_and_failed(checkout, monkeypatch, tmp_path):
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    (checkout / ".shiftlead.yml").write_text(f"promote:\n  run: sleep 60\n  check: cat {tmp_path / 'live'}\n")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "block")
    _git(checkout, "push", "-q", "origin", "main")
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, datetime.now(UTC))
    pid = readings["repo"]["inflight"]["pid"]
    assert promote.alive(pid)
    later = datetime.now(UTC) + timedelta(seconds=promote.PROMOTE_BOUND + 1)
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, False, {"repo": True}, later)
    assert readings["repo"]["failed"]["why"] == "still running after 20 minutes: killed"
    _wait_gone(pid)
    assert not promote.alive(pid)


def test_a_malformed_block_is_skipped_never_fatal(checkout, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(tmp_path / "other.git"))
    _git(other, "init", "-q", "-b", "main")
    _git(other, "remote", "add", "origin", str(tmp_path / "other.git"))
    (other / ".shiftlead.yml").write_text("promote: {run: x}\n")
    _commit(other, "x")
    _git(other, "push", "-q", "origin", "main")
    readings, _, bad, _, _ = promote.survey(
        [str(other), str(checkout), str(tmp_path / "gone")], {}, True, {}, datetime.now(UTC)
    )
    assert list(readings) == ["repo"] and list(bad) == [str(other)]


def _register(*roots: Path) -> None:
    reg = hosts.default_repos_registry()
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text("".join(f"{r}\n" for r in roots))


async def test_a_fresh_agent_concludes_a_run_it_did_not_start(agent, checkout, monkeypatch):
    """This repo's own promote restarts the agent mid-run: a fresh agent finding `inflight.json` with
    `check` reading the wanted commit files the note and clears the file."""
    await park_ticks(agent)
    main = _merge(checkout, "b")
    promote.repo_dir("repo").mkdir(parents=True)
    intent = {"sha": main, "at": datetime.now(UTC).isoformat(), "pid": 999999999, "log": "x", "by": "auto", "ahead": 1}
    (promote.repo_dir("repo") / "inflight.json").write_text(json.dumps(intent))
    (checkout.parent / "live").write_text(main)  # the run finished under the old agent
    _register(checkout)
    agent._promote_read_at = float("-inf")  # the fixture's first tick took the read before the registry
    await agent._refresh_promotes()
    assert not (promote.repo_dir("repo") / "inflight.json").exists()
    assert [e.text for e in agent.person_inbox if e.from_ == "system"] == [f"promoted `repo` `{main[:7]}` — 1 commit"]
    async with LocalClient() as person:
        host = await person.call("host")
    got = host["promotes"]["repo"]
    assert (got["live"], got["main"], got["ahead"], got["inflight"], got["unmet"]) == (main, main, 0, None, None)
    assert host["promotes_read"] is True  # TD-1032: a pass has read the repos


async def test_an_unserved_repo_is_promoted_by_no_pass(agent, checkout, monkeypatch):
    """TD-1011, design §5 *The seams*: the promote pass reads an unserved repo but its `auto` is off for it,
    so nothing is started; a served one keeps its setting."""
    await park_ticks(agent)
    _register(checkout)
    monkeypatch.setattr(agent, "_promote_auto", lambda: {"repo": True})
    seen: list[dict] = []

    def survey(roots, prev, full, auto, now, fetched=None, **kw):
        seen.append(dict(auto))
        return {}, [], {}, [], []

    monkeypatch.setattr(promote, "survey", survey)
    lacks = [{"key": "gate", "words": "unserved: no gate (no scripts/check_cadence.py) — cure"}]
    agent._repos[str(checkout)] = {
        "name": "repo",
        "root": str(checkout),
        "seams": {"serve": {"ok": False, "lacks": lacks}},
    }
    agent._promote_read_at = float("-inf")
    await agent._refresh_promotes()
    agent._repos[str(checkout)]["seams"] = {"serve": {"ok": True, "lacks": []}}
    agent._promote_read_at = float("-inf")
    await agent._refresh_promotes()
    assert seen == [{"repo": False}, {"repo": True}]
    # nor the person's press, a promote or a rollback: it is refused naming the lack
    agent._repos[str(checkout)]["seams"] = {"serve": {"ok": False, "lacks": lacks}}
    async with LocalClient() as person:
        for kw in ({}, {"back": True}, {"sha": "abc1234"}):
            with pytest.raises(
                AgentError, match="repo is unserved: no gate .* promotes nothing of it until it is cured"
            ):
                await person.call("promote", repo="repo", **kw)


# ── slice 2: the press and `ao promote` (§4.7, §6) ─────────────────────────────────────────────


async def test_the_press_is_a_persons_and_refused_to_a_session(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    async with LocalClient(caller="ao-some-worker") as worker:
        with pytest.raises(AgentError, match="a person's own act, refused to every session"):
            await worker.call("promote", repo="repo")


async def test_the_persons_own_shell_presses_and_the_press_is_recorded_as_the_shell(agent, checkout, monkeypatch):
    """§4.8 *The person's own shell is the person* (TD-580): a shell the person opened — interactive,
    no role, no team, no controller — runs `promote` as the person does, and `by` names the shell;
    the same shell given a controller is refused on its next call."""
    await park_ticks(agent)
    _register(checkout)
    main = _merge(checkout, "b")
    monkeypatch.setattr(promote, "read_checks", lambda root, sha, keep=True, rule=False: ("pending", "", None, None))
    shell = Session(id="ao-repo-sh", name="sh", kind="interactive", adapter="shell", dir=str(checkout))
    agent.sessions[shell.id] = shell
    async with LocalClient(caller=shell.id) as sh:
        assert (await sh.call("promote", repo="repo"))["sha"] == main
        assert agent._promotes["repo"]["inflight"]["by"] == "ao-repo-sh"
        _wait_gone(agent._promotes["repo"]["inflight"]["pid"])
        shell.controllers = ["ao-repo-lead"]
        with pytest.raises(AgentError, match="refused to every session but the person's own shell"):
            await sh.call("promote", repo="repo")


async def test_the_press_refuses_on_one_and_three_and_goes_through_the_checks(agent, checkout, monkeypatch):
    await park_ticks(agent)
    _register(checkout)
    first = _git(checkout, "rev-parse", "HEAD")
    promote._write(promote.repo_dir("repo") / "last.json", {"sha": first, "from": None, "done": "t"})
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="nothing to promote"):
            await person.call("promote", repo="repo")  # live is main already, and a run finished there
        live = checkout.parent / "live"
        (checkout / ".shiftlead.yml").write_text(
            f"promote:\n  run: sleep 1; git rev-parse HEAD > {live}\n  check: cat {live}\n"
        )
        main = _merge(checkout, "b")
        monkeypatch.setattr(
            promote, "read_checks", lambda root, sha, keep=True, rule=False: ("pending", "", None, None)
        )
        got = await person.call("promote", repo="repo")
        assert got["sha"] == main and got["checks"] == "pending" and got["log"].endswith(f"{main}.log")
        assert agent._promotes["repo"]["inflight"]["by"] == "person"
        with pytest.raises(AgentError, match="in flight.*precondition: inflight"):
            await person.call("promote", repo="repo")
        _wait_gone(agent._promotes["repo"]["inflight"]["pid"])
        await agent._refresh_promotes()
        assert agent._promotes["repo"]["inflight"] is None and agent._promotes["repo"]["live"] == main
        with pytest.raises(AgentError, match="no registered repo"):
            await person.call("promote", repo="elsewhere")
        with pytest.raises(AgentError, match="is live already"):
            await person.call("promote", repo="repo", sha=main)


async def test_a_press_at_the_failed_commit_is_taken_and_clears_the_failure_as_it_starts(agent, checkout):
    """§6 *Promote* (TD-1554): a failure never refuses a press — Promote of main's head, the failed sha
    among them — and the start clears `failed.json`; `clear_promote` is gone, answered as any unknown RPC."""
    await park_ticks(agent)
    _register(checkout)
    main = _merge(checkout, "b")
    promote._write(promote.repo_dir("repo") / "failed.json", {"sha": main, "why": "it broke", "blocks": main})
    async with LocalClient() as person:
        got = await person.call("promote", repo="repo")
        assert got["sha"] == main
        assert promote.failed("repo") is None and agent._promotes["repo"]["failed"] is None
        assert agent._promotes["repo"]["inflight"]["main"] == main
        with pytest.raises(AgentError, match="clear_promote"):
            await person.call("clear_promote", repo="repo")


async def test_a_repo_without_the_block_has_no_press(agent, tmp_path):
    await park_ticks(agent)
    plain = tmp_path / "plain"
    plain.mkdir()
    _register(plain)
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="no promote: block"):
            await person.call("promote", repo="plain")


def test_a_pid_taken_again_is_not_the_run_and_is_never_killed():
    p = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        started = promote.proc_start(p.pid)
        assert isinstance(started, int) and promote.alive(p.pid, started)
        assert not promote.alive(p.pid, started + 1)  # another process under the same number
        promote.kill(p.pid, started + 1)
        assert p.poll() is None  # not killed
    finally:
        p.kill()
        p.wait()


def test_the_press_is_a_home_edit_refused_offline_at_a_node():
    from sessionorc import modes

    why = modes.offline_refusal("promote", None, {}, host="laptop", home="kmaster")
    assert why and "kmaster (home) is unreachable" in why
    assert "clear_promote" not in modes.HOME_EDITS  # gone with Dismiss (TD-1554)


def test_ao_promote_status_prints_the_readings(monkeypatch, capsys):
    from shiftlead import cli

    reading = {
        "live": "4" * 40, "main": "9" * 40, "ahead": 3, "checks": "green", "auto": False,
        "failed": {"sha": "9" * 40, "at": "t", "why": "it broke", "log": "/l", "tail": ["boom"]},
    }  # fmt: skip
    monkeypatch.setattr(cli, "call_sync", lambda m, **p: {"home": "kmaster", "promotes": {"shiftlead": reading}})
    assert cli.main(["promote", "status"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("shiftlead · live 4444444 · main 9999999, 3 ahead · checks green · auto off")
    assert "FAILED 9999999 at t: it broke" in out and "    boom" in out


@pytest.mark.parametrize(
    "host, said",
    [
        ({"promotes": {}, "promotes_read": False}, "the home has not read its repos yet since it started"),
        ({"promotes": {}, "promotes_read": True}, "no registered repo carries a promote: block"),
        ({"promotes": {}}, "no registered repo carries a promote: block"),  # an agent before TD-1032
    ],
)
def test_ao_promote_status_tells_an_unread_home_from_one_with_no_block(monkeypatch, capsys, host, said):
    """TD-1032: an agent just restarted has empty `promotes` until its first pass reads the repos;
    `ao promote status` says so rather than that nothing promotes."""
    from shiftlead import cli

    monkeypatch.setattr(cli, "call_sync", lambda m, **p: {"home": "kmaster"} | host)
    assert cli.main(["promote", "status"]) == 0
    assert capsys.readouterr().out.startswith(said)


# ── slice 3: the row's snooze, and the press's notes (§4.5a *Inbox row: promote*) ──────────────


async def test_the_promote_row_snoozes_by_repo_in_the_attention_store(agent):
    await park_ticks(agent)
    async with LocalClient() as person:
        got = await person.call(
            "attention_snooze", id="promote:shiftlead", kind="promote", until="2030-01-01T00:00:00Z"
        )
    assert got["row"] == "promote:shiftlead|promote" and agent.attention_snoozed[got["row"]] == "2030-01-01T00:00:00Z"


async def test_a_press_that_finds_its_run_done_files_the_note(agent, checkout):
    """The techlead's read of #666: a run that reached its commit as the person pressed is concluded
    by the press's own reading — its *promoted …* note must still reach the person inbox."""
    await park_ticks(agent)
    _register(checkout)
    main = _merge(checkout, "b")
    promote.repo_dir("repo").mkdir(parents=True)
    intent = {"sha": main, "at": datetime.now(UTC).isoformat(), "pid": 999999999, "log": "x", "by": "auto", "ahead": 1}
    (promote.repo_dir("repo") / "inflight.json").write_text(json.dumps(intent))
    (checkout.parent / "live").write_text(main)
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="nothing to promote"):
            await person.call("promote", repo="repo")
    assert [e.text for e in agent.person_inbox if e.from_ == "system"] == [f"promoted `repo` `{main[:7]}` — 1 commit"]
    assert agent._promotes["repo"]["inflight"] is None


def test_this_repos_block_is_the_promote_pair_read_from_the_checkout():
    """TD-132 slice 4: shiftlead's own `.shiftlead.yml` carries `promote:` with `run`, `check` and `smoke`
    (TD-812) — `run` is docs/promote.md's pair with the checkout's path taken from where it runs, `check` the live
    venv's build record, `smoke` `scripts/smoke.py` under the live venv. Its `teams:` and `roles:` are
    TD-229 slice 2's (`tests/test_org.py`)."""
    root = Path(__file__).resolve().parent.parent
    doc = yaml.safe_load((root / ".shiftlead.yml").read_text())
    assert "promote" in doc and set(doc["promote"]) == {"each_home", "run", "check", "smoke"}  # `auto`: settings.yml
    b = promote.block(root)
    assert "/shiftlead-venv/bin" in b["run"] and '"$(pwd -P)[ui]"' in b["run"] and b["run"].endswith("service install")
    assert "/home/kmaster" not in b["run"] + b["check"] + b["smoke"]  # never a hard-coded checkout or home
    assert "build.info()" in b["check"] and "sys.exit(" in b["check"]  # no record → exit 1 saying why


# ── TD-226: the rollback — `--sha`, `--back`, the worktree, the hold (§6 *A rollback*) ─────────


def _rollback_block(checkout: Path, run_extra: str = "") -> Path:
    """The fixture's block, its `run` also recording where it ran and what it was handed."""
    live = checkout.parent / "live"
    seen = checkout.parent / "seen"
    handed = "$SHIFTLEAD_PROMOTE_SHA $SHIFTLEAD_PROMOTE_FROM $SHIFTLEAD_PROMOTE_ROOT"
    run = f'{run_extra}git rev-parse HEAD > {live}; echo "$(pwd -P) {handed}" > {seen}'
    (checkout / ".shiftlead.yml").write_text(yaml.safe_dump({"promote": {"run": run, "check": f"cat {live}"}}))
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "block")
    _git(checkout, "push", "-q", "origin", "main")
    live.write_text(_git(checkout, "rev-parse", "HEAD") + "\n")  # live is main's head
    return seen


async def _promote_to_main(agent, person, checkout) -> str:
    """A plain press that concludes, so `last.json` holds what was live before it."""
    got = await person.call("promote", repo="repo")
    _wait_gone(agent._promotes["repo"]["inflight"]["pid"])
    await agent._refresh_promotes()
    assert agent._promotes["repo"]["live"] == got["sha"]
    return got["sha"]


async def _settle(agent) -> None:
    _wait_gone(agent._promotes["repo"]["inflight"]["pid"])
    agent._promote_watch_at = float("-inf")
    await agent._refresh_promotes()


async def test_a_rollback_runs_in_a_worktree_and_leaves_the_checkout_alone(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    seen = _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD")
    (checkout.parent / "live").write_text(old + "\n")
    _merge(checkout, "b")
    async with LocalClient() as person:
        new = await _promote_to_main(agent, person, checkout)
        assert promote.last("repo")["from"] == old
        # the person's checkout on a branch with a change left in it: not what a rollback installs
        _git(checkout, "checkout", "-q", "-b", "td9-wip")
        (checkout / "b").write_text("dirty")
        before = (_git(checkout, "rev-parse", "HEAD"), _git(checkout, "status", "--porcelain"))
        got = await person.call("promote", repo="repo", back=True)
        assert (got["kind"], got["sha"], got["from"], got["checks"]) == ("rollback", old, new, "green")
        tree = promote.repo_dir("repo") / "tree"
        assert agent._promotes["repo"]["inflight"]["tree"] == str(tree)
        await _settle(agent)
    r = agent._promotes["repo"]
    assert r["live"] == old and r["inflight"] is None and r["held"]["from"] == new and r["held"]["sha"] == old
    assert seen.read_text().split() == [str(tree.resolve()), old, new, str(checkout)]
    assert (_git(checkout, "rev-parse", "HEAD"), _git(checkout, "status", "--porcelain")) == before
    assert _git(checkout, "rev-parse", "--abbrev-ref", "HEAD") == "td9-wip"
    assert tree.exists()  # kept: what was installed from it may name it as its source
    notes = [e.text for e in agent.person_inbox if e.from_ == "system"]
    assert notes[-1] == f"rolled back `repo` to `{old[:7]}` from `{new[:7]}` — main is 1 commit ahead"
    assert promote.last("repo")["sha"] == old


async def test_a_rollback_is_refused_while_a_run_is_in_flight(agent, checkout):
    """TD-2801, §6 *A rollback*: a run in flight refuses a press, `--back` and `--sha` among them — a second
    run would remove the first's tree and overwrite its in-flight record."""
    await park_ticks(agent)
    _register(checkout)
    gate = checkout.parent / "gate"  # while it exists, `run` waits: the run stays in flight
    _rollback_block(checkout, run_extra=f"while [ -e {gate} ]; do sleep 0.05; done; ")
    old = _git(checkout, "rev-parse", "HEAD")
    _merge(checkout, "b")
    async with LocalClient() as person:
        await _promote_to_main(agent, person, checkout)
        assert promote.last("repo")["from"] == old  # `--back` would go to `old`
        gate.write_text("")
        main = _merge(checkout, "c")
        started = await person.call("promote", repo="repo")
        assert started["sha"] == main
        flight = dict(agent._promotes["repo"]["inflight"])
        tree = Path(flight["tree"])
        try:
            for how in ({"back": True}, {"sha": old}, {"sha": old[:9]}):
                with pytest.raises(AgentError, match="in flight.*precondition: inflight"):
                    await person.call("promote", repo="repo", **how)
                assert agent._promotes["repo"]["inflight"] == flight, how
                assert tree.is_dir() and _git(tree, "rev-parse", "HEAD") == main, how
        finally:
            gate.unlink()
        await _settle(agent)
    r = agent._promotes["repo"]
    assert r["live"] == main and r["inflight"] is None and not r.get("held")


async def test_the_commit_is_refused_by_name(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    first = _git(checkout, "rev-parse", "HEAD")
    _git(checkout, "tag", "v1")
    _git(checkout, "checkout", "-q", "-b", "td9-side")
    side = _commit(checkout, "side")
    _git(checkout, "push", "-q", "origin", "td9-side")
    _git(checkout, "checkout", "-q", "main")
    _merge(checkout, "b")
    promote._write(promote.repo_dir("repo") / "last.json", {"sha": first, "from": None, "done": "t"})
    async with LocalClient() as person:
        for bad in ("td9-side", "v1", "HEAD~1", "abc12"):
            with pytest.raises(AgentError, match="is not a commit's hex"):
                await person.call("promote", repo="repo", sha=bad)
        with pytest.raises(AgentError, match="is not on main: a branch is never promoted"):
            await person.call("promote", repo="repo", sha=side[:9])
        with pytest.raises(AgentError, match="names no commit"):
            await person.call("promote", repo="repo", sha="0" * 12)
        with pytest.raises(AgentError, match="is live already"):
            await person.call("promote", repo="repo", sha=first)
        with pytest.raises(AgentError, match="is main's head: that is the plain press"):
            await person.call("promote", repo="repo", sha=_git(checkout, "rev-parse", "HEAD"))
        with pytest.raises(AgentError, match="--sha or --back, not both"):
            await person.call("promote", repo="repo", sha=first, back=True)
        with pytest.raises(AgentError, match="was never read"):
            await person.call("promote", repo="repo", back=True)


def test_an_ambiguous_prefix_names_more_than_one_commit(checkout, monkeypatch):
    a, b = "abcdef1" + "0" * 33, "abcdef1" + "1" * 33
    real = promote._git

    def fake(root, *args, **kw):
        if args[0] == "rev-parse" and args[1] == "--verify":
            return None, "git rev-parse: short object ID abcdef1 is ambiguous"
        if args[0] == "rev-parse" and args[1].startswith("--disambiguate="):
            return f"{a}\n{b}", ""
        if args[0] == "cat-file":
            return "commit", ""
        return real(root, *args, **kw)

    monkeypatch.setattr(promote, "_git", fake)
    assert promote.resolve(checkout, "ABCDEF1") == (None, "abcdef1 names 2 commits: give more of it")


async def test_back_is_refused_when_what_was_live_was_never_read(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    main = _merge(checkout, "b")
    promote.repo_dir("repo").mkdir(parents=True)
    (promote.repo_dir("repo") / "last.json").write_text(json.dumps({"sha": main, "from": None}))
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="was never read"):
            await person.call("promote", repo="repo", back=True)


async def test_a_rollback_goes_through_a_failure_and_clears_it(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD~1")
    promote.repo_dir("repo").mkdir(parents=True)
    (promote.repo_dir("repo") / "failed.json").write_text(json.dumps({"sha": "f" * 40, "why": "it broke"}))
    async with LocalClient() as person:
        await person.call("promote", repo="repo", sha=old[:7])
        assert promote.failed("repo") is None  # cleared as it starts (TD-1554)
        assert agent._promotes["repo"]["inflight"]["main"] == agent._promotes["repo"]["main"]  # what it blocks
        await _settle(agent)
    r = agent._promotes["repo"]
    assert r["live"] == old and r["failed"] is None and promote.failed("repo") is None and r["held"]


async def test_the_hold_stops_auto_until_a_press_concludes(agent, checkout, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    monkeypatch.setattr(type(agent), "_promote_auto", staticmethod(lambda: {"repo": True}))
    _register(checkout)
    _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD~1")
    async with LocalClient() as person:
        await person.call("promote", repo="repo", sha=old)
        await _settle(agent)
        first = promote.held("repo")
        assert first["sha"] == old
        with pytest.raises(AgentError, match="a rollback's hold stands"):
            await person.call("promote", repo="repo", back=True)
        _merge(checkout, "c")
        agent._promote_read_at = float("-inf")
        await agent._refresh_promotes()
        r = agent._promotes["repo"]
        assert r["inflight"] is None and r["unmet"]["name"] == "held"  # however far main moves
        # a second rollback under the hold keeps what the person first went back from
        other = _git(checkout, "rev-parse", "HEAD~1")  # the block's commit: neither live nor main
        await person.call("promote", repo="repo", sha=other)
        await _settle(agent)
        assert promote.held("repo")["sha"] == other and promote.held("repo")["from"] == first["from"]
        # a failure beside the hold: the hold wins, and `auto` moving past `blocks` starts nothing (TD-1554)
        f = {"sha": "f" * 40, "why": "x", "blocks": "f" * 40}
        (promote.repo_dir("repo") / "failed.json").write_text(json.dumps(f))
        agent._promote_read_at = float("-inf")
        await agent._refresh_promotes()
        r = agent._promotes["repo"]
        assert r["inflight"] is None and r["unmet"]["name"] == "held" and r["acts"] is None
        # the press clears the failure as it starts and ends the hold when it concludes; auto goes on
        await person.call("promote", repo="repo")
        assert promote.failed("repo") is None
        await _settle(agent)
        assert promote.held("repo") is None and agent._promotes["repo"]["held"] is None
        _merge(checkout, "d")
        agent._promote_read_at = float("-inf")
        await agent._refresh_promotes()
        assert agent._promotes["repo"]["inflight"]["by"] == "auto"  # as if nothing had been held
        await _settle(agent)


async def test_a_plain_press_that_concludes_ends_the_hold(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD~1")
    async with LocalClient() as person:
        await person.call("promote", repo="repo", sha=old)
        await _settle(agent)
        assert promote.held("repo")
        got = await person.call("promote", repo="repo")  # the press is not refused by the hold
        await _settle(agent)
    assert agent._promotes["repo"]["live"] == got["sha"] and promote.held("repo") is None
    assert agent._promotes["repo"]["held"] is None


async def test_a_run_that_refuses_before_changing_anything_is_a_failure(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    live = checkout.parent / "live"
    (checkout / ".shiftlead.yml").write_text(
        yaml.safe_dump({"promote": {"run": "echo too old to go back to; exit 2", "check": f"cat {live}"}})
    )
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "block")
    _git(checkout, "push", "-q", "origin", "main")
    before = live.read_text().strip()
    target = _git(checkout, "rev-parse", "HEAD~1")
    live.write_text(_git(checkout, "rev-parse", "HEAD") + "\n")
    async with LocalClient() as person:
        await person.call("promote", repo="repo", sha=target)
        await _settle(agent)
    f = agent._promotes["repo"]["failed"]
    assert f["tail"] == ["too old to go back to"] and f["exit"] == 2
    assert agent._promotes["repo"]["live"] != before and promote.held("repo") is None


async def test_a_leftover_tree_does_not_stop_the_next_rollback(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD~1")
    tree = promote.repo_dir("repo") / "tree"
    tree.mkdir(parents=True)
    (tree / "stale").write_text("left by a run the agent never saw end")
    async with LocalClient() as person:
        await person.call("promote", repo="repo", sha=old)
        await _settle(agent)
    assert agent._promotes["repo"]["live"] == old and not (tree / "stale").exists()


def test_ao_promote_status_reads_rolled_back_and_held(monkeypatch, capsys):
    from shiftlead import cli

    reading = {
        "live": "4" * 40, "main": "9" * 40, "ahead": 3, "checks": "green", "auto": True,
        "held": {"sha": "4" * 40, "from": "9" * 40, "main": "9" * 40, "at": "t"},
    }  # fmt: skip
    monkeypatch.setattr(cli, "call_sync", lambda m, **p: {"home": "kmaster", "promotes": {"shiftlead": reading}})
    assert cli.main(["promote", "status"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(
        "shiftlead · live 4444444, rolled back from 9999999 · main 9999999, 3 ahead · checks green · auto on · held"
    )
    assert "`ao promote` once main holds the cure ends it" in out and "clear" not in out
    # a failure beside the hold: the held line with the failure's reason, and no *auto retries* (TD-1554)
    reading["failed"] = {"sha": "9" * 40, "at": "t", "why": "it broke", "log": "/l", "blocks": "9" * 40}
    assert cli.main(["promote", "status"]) == 0
    out = capsys.readouterr().out
    assert "FAILED 9999999 at t: it broke" in out and "auto retries" not in out and "· held" in out
    with pytest.raises(SystemExit):  # there is no `ao promote clear`: `clear` is a repo, and a second one is extra
        cli.main(["promote", "clear", "shiftlead"])


def test_ao_promote_status_reads_checking_live_and_rolled_back_by_the_smoke(monkeypatch, capsys):
    """§4.7 `ao promote status` (§6 *The smoke*, TD-811 slice 2): the row's words, and `--json` the
    reading itself, `phase` and `held.by` / `held.why` with it."""
    from shiftlead import cli

    why = "smoke failed on 9999999: boom"
    flight = {"sha": "9" * 40, "at": "t0", "by": "auto", "log": "/l", "phase": "smoke", "smoke_at": "t1"}
    held = {"sha": "4" * 40, "from": "9" * 40, "main": "9" * 40, "at": "t", "by": "smoke", "why": why}
    for r, want in (
        ({"inflight": flight}, "\n  checking 9999999 live · started t1 · log /l"),
        ({"held": held}, f"shiftlead · live 4444444, rolled back by the smoke from 9999999 — {why} · main"),
    ):
        reading = {"live": "4" * 40, "main": "9" * 40, "ahead": 3, "checks": "green", "auto": True, **r}
        monkeypatch.setattr(
            cli, "call_sync", lambda m, rd=reading, **p: {"home": "kmaster", "promotes": {"shiftlead": rd}}
        )
        assert cli.main(["promote", "status"]) == 0
        assert want in capsys.readouterr().out
        assert cli.main(["--json", "promote", "status"]) == 0
        assert json.loads(capsys.readouterr().out)["shiftlead"] == reading


# ── TD-581: the cap on the settle, when the home will act, and the press under `auto` ──────────


def _merge_at(root: Path, name: str, when: datetime) -> str:
    """A merge to main whose committer time is `when`, as a squash merge stamps it."""
    (root / name).write_text(name)
    _git(root, "add", "-A")
    stamp = when.isoformat()
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), **GIT_ENV}
    env |= {"GIT_COMMITTER_DATE": stamp, "GIT_AUTHOR_DATE": stamp}
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", name], check=True, capture_output=True, env=env)
    _git(root, "push", "-q", "origin", "main")
    return _git(root, "rev-parse", "HEAD")


def test_ahead_since_is_when_main_first_moved_past_live_kept_and_cleared(checkout, tmp_path):
    """§6 *Promote* (TD-581): `ahead_since`, the time main first moved past the live commit — the
    oldest of main's commits live does not hold — kept while live stays behind, cleared at main."""
    t0 = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {}, datetime.now(UTC))
    assert readings["repo"]["ahead_since"] is None  # live is main
    _merge_at(checkout, "b", t0)
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {}, datetime.now(UTC))
    assert datetime.fromisoformat(readings["repo"]["ahead_since"]) == t0
    main = _merge_at(checkout, "c", t0 + timedelta(minutes=20))
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {}, datetime.now(UTC))
    r = readings["repo"]
    assert datetime.fromisoformat(r["ahead_since"]) == t0 and r["ahead"] == 2  # kept: still the first
    assert datetime.fromisoformat(r["moved"]) == t0 + timedelta(minutes=20)
    (tmp_path / "live").write_text(main + "\n")  # live catches up
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {}, datetime.now(UTC))
    assert readings["repo"]["ahead_since"] is None
    assert promote.read_ahead_since(checkout, None, main) is None


def test_auto_promotes_a_busy_main_at_the_max_wait_and_the_settle_holds_the_tick_before(checkout):
    """§6 *Promote* (TD-581): under `auto` a main that never stands still for `PROMOTE_SETTLE` is
    promoted once it has been ahead of live for `PROMOTE_MAX_WAIT` — with `moved` four minutes old."""
    now = datetime.now(UTC).replace(microsecond=0)
    _merge_at(checkout, "b", now - timedelta(seconds=promote.PROMOTE_MAX_WAIT - 60))
    _merge_at(checkout, "c", now - timedelta(minutes=4))
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, now)
    r = readings["repo"]
    assert r["inflight"] is None  # neither clock has run out: the settle batches the burst
    assert r["acts"] == {"settles_in": 60}  # the cap's remainder, sooner than the settle's six minutes
    assert promote.acts_words(r["acts"]) == "settles in 1 min"
    later = now + timedelta(seconds=61)
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, later)
    r = readings["repo"]
    assert r["inflight"]["by"] == "auto" and r["inflight"]["sha"] == r["main"]
    assert r["acts"] is None  # a run in flight: the row is the note's now
    _wait_gone(r["inflight"]["pid"])


def test_what_the_home_will_do_under_auto_in_the_rows_words():
    now = datetime(2026, 10, 12, 18, 0, tzinfo=UTC)
    base = {"auto": True, "live": "4" * 40, "main": "9" * 40, "tree": None, "checks": "green"}
    base |= {"moved": "2026-10-12T17:56:00+00:00", "ahead_since": "2026-10-12T17:40:00+00:00"}
    assert promote.acts(base, now) == {"settles_in": 360}  # settle: 6 min left; cap: 10 min left
    assert promote.acts({**base, "ahead_since": "2026-10-12T17:35:00+00:00"}, now) == {"settles_in": 300}
    assert promote.acts({**base, "moved": "2026-10-12T17:50:00+00:00"}, now) == {"at": "next tick"}
    assert promote.acts({**base, "ahead_since": "2026-10-12T17:00:00+00:00"}, now) == {"at": "next tick"}
    assert promote.acts({**base, "checks": "pending"}, now) == {"checks": "pending"}
    assert promote.acts({**base, "live_why": "check exited 1"}, now) == {"waiting": "live"}
    assert promote.acts({**base, "live": None}, now) == {"waiting": "live"}
    for off in ({"auto": False}, {"live": "9" * 40}, {"inflight": {"sha": "9" * 40}}):
        assert promote.acts({**base, **off}, now) is None, off
    assert promote.acts({**base, "failed": {"sha": "9" * 40}}, now) is None
    assert promote.acts({**base, "held": {"sha": "4" * 40}}, now) is None
    # a failure or hold stands whatever the checks read; and no clock read is no promise (review of #1589)
    assert promote.acts({**base, "checks": "pending", "failed": {"sha": "9" * 40}}, now) is None
    assert promote.acts({**base, "checks": "pending", "held": {"sha": "4" * 40}}, now) is None
    assert promote.acts({**base, "moved": None, "ahead_since": None}, now) is None
    words = [promote.acts_words(a) for a in ({"settles_in": 360}, {"at": "next tick"}, {"checks": "failed"})]
    assert words == ["settles in 6 min", "promotes at the next tick", "checks failed — promotes when green"]
    assert promote.acts_words({"waiting": "live"}) == "waiting for a live reading"
    assert promote.acts_words(None) == "" and promote.acts_words({"settles_in": 1}) == "settles in 1 min"


def test_ao_promote_status_says_when_the_home_will_act_under_auto(monkeypatch, capsys):
    from shiftlead import cli

    reading = {"live": "4" * 40, "main": "9" * 40, "ahead": 3, "checks": "green", "auto": True}
    reading |= {"acts": {"settles_in": 360}}
    monkeypatch.setattr(cli, "call_sync", lambda m, **p: {"home": "kmaster", "promotes": {"shiftlead": reading}})
    assert cli.main(["promote", "status"]) == 0
    assert capsys.readouterr().out.startswith(
        "shiftlead · live 4444444 · main 9999999, 3 ahead · checks green · auto on · settles in 6 min"
    )
    reading["acts"] = None
    assert cli.main(["promote", "status"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("checks green · auto on")
    # a wait that stands (§6 *A wait that stands is told*, TD-2314)
    since = (datetime.now(UTC) - timedelta(hours=3, minutes=5)).isoformat()
    reading["stale"] = {"since": since, "why": "checks on main are pending"}
    assert cli.main(["promote", "status"]) == 0
    assert (
        capsys.readouterr()
        .out.rstrip()
        .endswith("auto on · auto has not promoted for 3h 5m — checks on main are pending")
    )


async def test_the_press_under_auto_promotes_at_once_skipping_the_settle(agent, checkout):
    """§6 *Promote*, §4.7 (TD-581): the settle and the wait are the policy's clocks, not
    preconditions — a person's press under `auto: true` promotes main's head a moment after it moved."""
    await park_ticks(agent)
    for task in (agent._promote_task, agent._repos_task):  # TD-768: the first tick's passes, finished before
        if task is not None:  # the test sets `_promotes`, which an in-flight promote pass replaced on CI
            await task
    _register(checkout)
    main = _merge(checkout, "b")
    agent._promotes["repo"] = {"auto": True}
    assert not promote.settled(_git(checkout, "log", "-1", "--format=%cI"), datetime.now(UTC))
    async with LocalClient() as person:
        got = await person.call("promote", repo="repo")
    assert got["sha"] == main and agent._promotes["repo"]["inflight"]["by"] == "person"
    assert agent._promotes["repo"]["auto"] is True
    _wait_gone(agent._promotes["repo"]["inflight"]["pid"])


# ── the smoke (§6 *The smoke*, TD-804, built by TD-811) ────────────────────────────────────────


def _smoke_block(checkout: Path, smoke: str | None = "default") -> tuple[Path, Path]:
    """The fixture's block with a smoke that records where it ran and what it was handed, and exits
    with what `smoke_exit` says (0 until a test says otherwise); live is the block's commit."""
    live, seen, code = (checkout.parent / n for n in ("live", "smoke_seen", "smoke_exit"))
    code.write_text("0")
    handed = "$SHIFTLEAD_PROMOTE_KIND $SHIFTLEAD_PROMOTE_SHA $SHIFTLEAD_PROMOTE_FROM $SHIFTLEAD_PROMOTE_ROOT"
    if smoke == "default":
        smoke = f'echo "$(pwd -P) {handed}" > {seen}; echo smoke says $(cat {code}); exit $(cat {code})'
    b = {"run": f"git rev-parse HEAD > {live}", "check": f"cat {live}"} | ({"smoke": smoke} if smoke else {})
    (checkout / ".shiftlead.yml").write_text(yaml.safe_dump({"promote": b}))
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "smoke block")
    _git(checkout, "push", "-q", "origin", "main")
    live.write_text(_git(checkout, "rev-parse", "HEAD") + "\n")
    return seen, code


def _pass(checkout: Path, readings: dict, now: datetime | None = None) -> tuple[dict, list[tuple[str, str]]]:
    """One watch pass (`check` alone) once the run or the smoke in flight has ended."""
    f = readings["repo"]["inflight"]
    if f:
        _wait_gone(f["smoke_pid"] if f.get("phase") == "smoke" else f["pid"])
    readings, notes, _, _, _ = promote.survey([str(checkout)], readings, False, {}, now or datetime.now(UTC))
    return readings, notes


def _press(checkout: Path, sha: str, kind: str = "promote", frm: str | None = None) -> dict:
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {}, datetime.now(UTC))
    run = promote.block(checkout)["run"]
    readings["repo"]["inflight"] = promote.start(checkout, "repo", sha, run, "person", 1, kind, frm)
    return readings


def test_a_block_with_a_smoke_is_accepted_by_both_readers(tmp_path):
    from shiftlead import repoconfig

    text = "promote:\n  run: x\n  check: y\n  smoke: scripts/smoke.sh\n"
    (tmp_path / ".shiftlead.yml").write_text(text)
    assert promote.block_at(tmp_path) == {"run": "x", "check": "y", "smoke": "scripts/smoke.sh"}
    assert repoconfig.load_text(text, tmp_path).promote["smoke"] == "scripts/smoke.sh"
    with pytest.raises(ValueError, match="must be a command"):
        repoconfig.load_text("promote:\n  run: x\n  check: y\n  smoke: ''\n", tmp_path)


def test_the_smoke_runs_once_check_reads_the_commit_and_the_promote_concludes_on_its_pass(checkout):
    seen, _ = _smoke_block(checkout)
    frm = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    promote.repo_dir("repo").mkdir(parents=True)
    (promote.repo_dir("repo") / "held.json").write_text(json.dumps({"sha": frm, "from": "f" * 40}))
    readings = _press(checkout, main, frm=frm)
    assert readings["repo"]["inflight"]["smoke"].startswith('echo "$(pwd -P)')
    readings, notes = _pass(checkout, readings)  # check reads main: the smoke starts, the promote stays in flight
    f = readings["repo"]["inflight"]
    assert notes == [] and f["phase"] == "smoke" and f["smoke_pid"] and f["smoke_at"]
    assert promote.last("repo")["sha"] == main and promote.held("repo")  # the hold waits for the smoke
    assert promote.unmet(readings["repo"], press=True)[0] == "inflight"  # precondition (3) refuses a press
    readings, notes = _pass(checkout, readings)
    assert len(notes) == 1 and notes[0][0].startswith(f"promoted `repo` `{main[:7]}` — 1 commit · smoke passed in ")
    tree = (promote.repo_dir("repo") / "tree").resolve()  # a promote's smoke runs in its tree too (TD-2314)
    assert seen.read_text().split() == [str(tree), "promote", main, frm, str(checkout)]
    assert readings["repo"]["inflight"] is None and promote.held("repo") is None
    assert not (promote.repo_dir("repo") / "smoke.json").exists()
    log = (promote.repo_dir("repo") / f"{main}.log").read_text().splitlines()
    assert log[-2:] == ["── smoke ──", "smoke says 0"]


def test_a_failed_smoke_rolls_back_to_from_with_the_hold_and_why(checkout):
    _, code = _smoke_block(checkout)
    frm = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    readings = _press(checkout, main, frm=frm)
    code.write_text("4")
    readings, _ = _pass(checkout, readings)
    readings, notes = _pass(checkout, readings)  # the smoke failed: the rollback starts at once
    f = readings["repo"]["inflight"]
    why = f"smoke failed on {main[:7]}: smoke says 4"
    assert notes == [] and readings["repo"]["failed"] is None
    assert (f["kind"], f["by"], f["sha"], f["from"], f["why"]) == ("rollback", "smoke", frm, main, why)
    code.write_text("0")
    readings, _ = _pass(checkout, readings)  # check reads `from`: the hold, before its own smoke
    assert promote.held("repo") | {"at": None} == {"sha": frm, "from": main, "main": main, "at": None} | {
        "by": "smoke",
        "why": why,
    }
    assert readings["repo"]["inflight"]["phase"] == "smoke"
    readings, notes = _pass(checkout, readings)
    assert notes[0][0].startswith(f"rolled back `repo` to `{frm[:7]}`: the smoke failed on `{main[:7]}` — smoke says 4")
    assert "· smoke passed in " in notes[0][0] and readings["repo"]["live"] == frm
    assert readings["repo"]["held"]["by"] == "smoke" and readings["repo"]["unmet"]["name"] == "held"


def test_a_rollbacks_failed_smoke_stands_as_a_failure_beside_its_hold(checkout):
    _, code = _smoke_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD")
    new = _merge(checkout, "b")
    (checkout.parent / "live").write_text(new + "\n")
    readings = _press(checkout, old, "rollback", new)
    code.write_text("1")
    readings, _ = _pass(checkout, readings)
    readings, notes = _pass(checkout, readings)
    f = readings["repo"]["failed"]
    assert notes == [(promote.fail_note("repo", f), "promote:repo")] and readings["repo"]["inflight"] is None
    assert readings["repo"]["live"] == old
    assert f["why"] == f"smoke failed on {old[:7]}: smoke says 1" and f["exit"] == 1
    # a person's rollback whose intent carries no `main` (written before TD-1554) blocks main's head as the
    # failing pass reads it
    assert f["blocks"] == new
    assert promote.held("repo")["sha"] == old  # never rolled back: the failure stands beside the hold
    assert promote.last("repo")["sha"] == old and "done" not in promote.last("repo")  # never finished


def _no_verdict_block(checkout: Path) -> Path:
    """The fixture's smoke block, its smoke saying *smoke could not judge: …* when `smoke_exit` says 75."""
    code = checkout.parent / "smoke_exit"
    said = "the host agent was stopped by hand"
    smoke = (
        f'c=$(cat {code}); if [ "$c" = 75 ]; then echo "smoke could not judge: {said}"; '
        "else echo smoke says $c; fi; exit $c"
    )
    _smoke_block(checkout, smoke)
    return code


def test_a_promotes_smoke_that_cannot_judge_stands_as_a_failure_and_rolls_nothing_back(checkout):
    """§6 *A smoke that cannot judge* (TD-2918): exit 75 is no verdict — a failure standing, *smoke could
    not judge <sha7>: <why>* with the smoke's own opening dropped, live left at the commit, no rollback."""
    code = _no_verdict_block(checkout)
    frm = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    readings = _press(checkout, main, frm=frm)
    code.write_text(str(promote.SMOKE_NO_VERDICT))
    readings, _ = _pass(checkout, readings)
    readings, notes = _pass(checkout, readings)
    f = readings["repo"]["failed"]
    assert f["why"] == f"smoke could not judge {main[:7]}: the host agent was stopped by hand"
    assert f["why"].count("could not judge") == 1 and f["exit"] == 75 and f["blocks"] == main
    assert notes == [(promote.fail_note("repo", f), "promote:repo")] and readings["repo"]["inflight"] is None
    assert readings["repo"]["live"] == main and promote.held("repo") is None  # no rollback started
    assert not (promote.repo_dir("repo") / "smoke.json").exists()


def test_a_promotes_smoke_exiting_1_still_rolls_back(checkout):
    """TD-2918: only 75 is no verdict; any other nonzero exit still puts back what was live."""
    code = _no_verdict_block(checkout)
    frm = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    readings = _press(checkout, main, frm=frm)
    code.write_text("1")
    readings, _ = _pass(checkout, readings)
    readings, notes = _pass(checkout, readings)
    f = readings["repo"]["inflight"]
    assert notes == [] and readings["repo"]["failed"] is None
    assert (f["kind"], f["by"], f["sha"], f["from"]) == ("rollback", "smoke", frm, main)
    assert f["why"] == f"smoke failed on {main[:7]}: smoke says 1"


def test_a_rollbacks_smoke_that_cannot_judge_stands_beside_its_hold(checkout):
    """TD-2918: a rollback's smoke exiting 75 stands as the same failure beside its hold."""
    code = _no_verdict_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD")
    new = _merge(checkout, "b")
    (checkout.parent / "live").write_text(new + "\n")
    readings = _press(checkout, old, "rollback", new)
    code.write_text("75")
    readings, _ = _pass(checkout, readings)
    readings, notes = _pass(checkout, readings)
    f = readings["repo"]["failed"]
    assert f["why"] == f"smoke could not judge {old[:7]}: the host agent was stopped by hand" and f["exit"] == 75
    assert notes == [(promote.fail_note("repo", f), "promote:repo")] and readings["repo"]["inflight"] is None
    assert readings["repo"]["live"] == old and promote.held("repo")["sha"] == old


def test_a_silent_smoke_that_cannot_judge_says_its_exit_code(tmp_path, monkeypatch):
    """TD-2918: a smoke exiting 75 with nothing said reads *smoke could not judge <sha7>: it exited 75*,
    and never starts a rollback, even with a `from` and a run to start it."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    intent = _smoke_intent(
        tmp_path, phase="smoke", smoke="exit 75", smoke_pid=None, smoke_at=datetime.now(UTC).isoformat()
    )
    intent["from"] = "b" * 40
    Path(intent["log"]).write_text(f"the run says hello\n{promote.SMOKE_MARK}\n")
    res = {"sha": intent["sha"], "exit": 75, "at": intent["smoke_at"], "last": []}
    promote._write(promote.repo_dir("repo") / "smoke.json", res)
    r = {"inflight": intent, "root": str(tmp_path), "main": intent["sha"]}
    failed, note = promote._judge_smoke("repo", r, intent, datetime.now(UTC), "true")
    assert note is None and failed["why"] == f"smoke could not judge {'a' * 7}: it exited 75"
    assert promote.inflight("repo") is None and failed["blocks"] == intent["sha"]


def _smoke_intent(tmp_path: Path, **kw) -> dict:
    """An intent at its smoke, as `_conclude` hands it to `start_smoke`: the run's log already written."""
    log = tmp_path / "run.log"
    log.write_text("the run says hello\n")
    return {"sha": "a" * 40, "from": None, "kind": "promote", "by": "person", "log": str(log)} | kw


def test_a_rollbacks_smoke_runs_in_its_tree_and_is_told_its_kind(tmp_path, monkeypatch):
    """§6 *The smoke* (TD-848): a rollback's smoke runs in the rollback's detached tree, not the
    checkout, and `SHIFTLEAD_PROMOTE_KIND` says `rollback`."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root, tree, seen = tmp_path / "checkout", tmp_path / "tree", tmp_path / "seen"
    root.mkdir()
    tree.mkdir()
    smoke = f'echo "$(pwd -P) $SHIFTLEAD_PROMOTE_KIND $SHIFTLEAD_PROMOTE_SHA $SHIFTLEAD_PROMOTE_ROOT" > {seen}'
    intent = _smoke_intent(tmp_path, kind="rollback", tree=str(tree), smoke=smoke)
    got = promote.start_smoke(root, "repo", intent)
    _wait_gone(got["smoke_pid"])
    promote.alive(got["smoke_pid"])  # reaped
    assert seen.read_text().split() == [str(tree.resolve()), "rollback", "a" * 40, str(root)]


def test_a_smoke_that_cannot_start_fails_the_promote(tmp_path, monkeypatch):
    """TD-848: the smoke's tree is gone, so it cannot be spawned: `_conclude` fails the promote with
    the reason rather than raising out of the pass."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root = tmp_path / "checkout"
    root.mkdir()
    intent = _smoke_intent(tmp_path, tree=str(tmp_path / "removed"), smoke="true")
    r = {"inflight": intent, "live": intent["sha"], "live_why": None, "root": str(root), "main": intent["sha"]}
    failed, note = promote._conclude("repo", r, datetime.now(UTC))
    assert note is None and failed["why"].startswith(f"smoke failed on {'a' * 7}: ")
    assert "removed" in failed["why"] and promote.failed("repo")["why"] == failed["why"]
    assert promote.inflight("repo") is None


def test_a_silent_smoke_says_nothing_of_the_runs_output(tmp_path):
    """TD-849: the smoke's last line is read after `── smoke ──` alone; a smoke that printed nothing
    reads as "", not the run's last line above the mark."""
    intent = _smoke_intent(tmp_path)
    Path(intent["log"]).write_text(f"the run says hello\n{promote.SMOKE_MARK}\n\n")
    assert promote._last_line(intent) == ""
    Path(intent["log"]).write_text(f"the run says hello\n{promote.SMOKE_MARK}\nsmoke says 3\n")
    assert promote._last_line(intent) == "smoke says 3"


def test_a_silent_smoke_that_fails_says_its_exit_code(tmp_path, monkeypatch):
    """TD-849: a smoke that fails with no output reads *smoke failed on <sha7>: it exited <code>*, and
    nothing the run printed before the mark is in it."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    intent = _smoke_intent(
        tmp_path, phase="smoke", smoke="exit 3", smoke_pid=None, smoke_at=datetime.now(UTC).isoformat()
    )
    Path(intent["log"]).write_text(f"the run says hello\n{promote.SMOKE_MARK}\n")
    promote._write(promote.repo_dir("repo") / "smoke.json", {"sha": intent["sha"], "exit": 3, "at": intent["smoke_at"]})
    r = {"inflight": intent, "root": str(tmp_path), "main": intent["sha"]}
    failed, note = promote._judge_smoke("repo", r, intent, datetime.now(UTC), None)
    assert note is None and failed["why"] == f"smoke failed on {'a' * 7}: it exited 3" and failed["exit"] == 3
    assert "hello" not in failed["why"]


def test_a_failed_smokes_why_is_its_own_last_line_whatever_the_log_gains_after(tmp_path, monkeypatch):
    """TD-1032: the wrapper copies the smoke's output to the log and keeps its last lines in
    `smoke.json`, so a line written to the log after the smoke (the run's own closing tip) is not the
    failure's why."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    smoke = "echo 'Repo /repo/shiftlead: refused'; echo; echo 'smoke failed: Connection refused'; exit 3"
    intent = _smoke_intent(tmp_path, smoke=smoke)
    got = promote.start_smoke(tmp_path, "repo", intent)
    _wait_gone(got["smoke_pid"])
    res = json.loads((promote.repo_dir("repo") / "smoke.json").read_text())
    assert res["exit"] == 3 and res["last"] == ["Repo /repo/shiftlead: refused", "smoke failed: Connection refused"]
    with open(intent["log"], "a", encoding="utf-8") as out:
        out.write("units run under your user; `loginctl enable-linger` keeps them alive after logout\n")
    log = Path(intent["log"]).read_text().splitlines()
    assert log[-3:-1] == ["", "smoke failed: Connection refused"]  # the smoke's output still reaches the log
    r = {"inflight": got, "root": str(tmp_path), "main": got["sha"]}
    failed, note = promote._judge_smoke("repo", r, got, datetime.now(UTC), None)
    assert note is None and failed["why"] == f"smoke failed on {'a' * 7}: smoke failed: Connection refused"


def test_a_smoke_that_leaves_a_child_on_its_output_still_writes_its_result(tmp_path, monkeypatch):
    """TD-1032's review: the wrapper reads the smoke's output through a pipe, and a child the smoke
    left behind holds it open; the result is written once the shell exits, not when the pipe closes."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    intent = _smoke_intent(tmp_path, smoke="(sleep 30 &) ; echo 'smoke passed; told'")
    got = promote.start_smoke(tmp_path, "repo", intent)
    res, t0 = None, time.monotonic()
    while res is None and time.monotonic() - t0 < 15:
        res = promote._read(promote.repo_dir("repo") / "smoke.json")
        time.sleep(0.1)
    assert res and res["exit"] == 0 and res["last"] == ["smoke passed; told"]
    with contextlib.suppress(OSError):
        os.killpg(got["smoke_pid"], signal.SIGKILL)  # the child left behind, in the smoke's own group
    promote.alive(got["smoke_pid"])  # reaped


def test_a_silent_failed_smoke_says_its_exit_code_whatever_the_log_gains_after(tmp_path, monkeypatch):
    """TD-1032's review: a wrapper that kept no lines (`last: []`) means the smoke said nothing, so the
    why is its exit code, never a line the run wrote to the log after it."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    intent = _smoke_intent(tmp_path, smoke="exit 3")
    got = promote.start_smoke(tmp_path, "repo", intent)
    _wait_gone(got["smoke_pid"])
    assert json.loads((promote.repo_dir("repo") / "smoke.json").read_text())["last"] == []
    with open(intent["log"], "a", encoding="utf-8") as out:
        out.write("units run under your user; `loginctl enable-linger` keeps them alive after logout\n")
    r = {"inflight": got, "root": str(tmp_path), "main": got["sha"]}
    failed, note = promote._judge_smoke("repo", r, got, datetime.now(UTC), None)
    assert note is None and failed["why"] == f"smoke failed on {'a' * 7}: it exited 3"


@pytest.mark.parametrize("frm", [None, "main"])
def test_no_rollback_for_an_unread_from_or_one_that_is_the_commit(checkout, frm):
    _, code = _smoke_block(checkout)
    main = _merge(checkout, "b")
    readings = _press(checkout, main, frm=main if frm else None)
    code.write_text("2")
    readings, _ = _pass(checkout, readings)
    readings, _ = _pass(checkout, readings)
    assert readings["repo"]["inflight"] is None and readings["repo"]["failed"]["why"].startswith("smoke failed on")


def test_a_smoke_gone_with_no_result_fails(checkout):
    _smoke_block(checkout, smoke="sleep 60")
    main = _merge(checkout, "b")
    readings = _press(checkout, main)
    readings, _ = _pass(checkout, readings)
    pid = readings["repo"]["inflight"]["smoke_pid"]
    os.killpg(pid, 9)
    readings, _ = _pass(checkout, readings)
    f = readings["repo"]["failed"]
    assert f["why"] == f"smoke failed on {main[:7]}: the smoke ended with no result written"


def test_a_smoke_past_its_bound_is_killed(checkout):
    _smoke_block(checkout, smoke="sleep 60")
    main = _merge(checkout, "b")
    readings = _press(checkout, main)
    readings, _ = _pass(checkout, readings)
    pid = readings["repo"]["inflight"]["smoke_pid"]
    past_run = datetime.now(UTC) + timedelta(seconds=promote.SMOKE_BOUND - 5)
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, False, {}, past_run)
    assert readings["repo"]["inflight"]["phase"] == "smoke" and promote.alive(pid)  # past no bound yet
    later = datetime.now(UTC) + timedelta(seconds=promote.SMOKE_BOUND + 1)
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, False, {}, later)
    assert (
        readings["repo"]["failed"]["why"]
        == f"smoke failed on {main[:7]}: the smoke was still running after 10 minutes: killed"
    )
    _wait_gone(pid)
    assert not promote.alive(pid)


def test_a_run_and_its_smoke_past_the_runs_bound_pass(checkout, monkeypatch):
    _smoke_block(checkout)
    main = _merge(checkout, "b")
    readings = _press(checkout, main)
    readings, _ = _pass(checkout, readings)
    monkeypatch.setattr(promote, "PROMOTE_BOUND", 0.0)
    readings, notes = _pass(checkout, readings)
    assert "smoke passed" in notes[0][0] and readings["repo"]["failed"] is None


def test_the_smokes_rollback_that_cannot_start_leaves_the_hold_beside_both_reasons(checkout, monkeypatch):
    _, code = _smoke_block(checkout)
    frm = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    promote.repo_dir("repo").mkdir(parents=True)
    hold = {"sha": frm, "from": "f" * 40, "main": main, "at": "x"}
    (promote.repo_dir("repo") / "held.json").write_text(json.dumps(hold))  # a press under a hold
    readings = _press(checkout, main, frm=frm)
    code.write_text("3")
    readings, _ = _pass(checkout, readings)

    def no_tree(root, repo, sha):
        raise ValueError("the rollback's worktree cannot be made: git worktree: no room")

    monkeypatch.setattr(promote, "make_tree", no_tree)
    readings, _ = _pass(checkout, readings)
    why = f"smoke failed on {main[:7]}: smoke says 3; its rollback could not start: the rollback's worktree"
    assert readings["repo"]["failed"]["why"].startswith(why) and readings["repo"]["live"] == main
    assert readings["repo"]["failed"]["blocks"] == main  # the commit the smoke failed on (TD-1554)
    assert promote.held("repo") == hold  # neither cleared nor rewritten


def test_the_smokes_rollback_whose_run_cannot_be_spawned_is_a_failure_with_both_reasons(
    checkout, monkeypatch, tmp_path
):
    """The techlead's note on #2033: `start`'s Popen raising (an OSError, not the tree's ValueError)
    is a rollback that cannot start too — a failure with both reasons, no intent left in flight."""
    _, code = _smoke_block(checkout)
    frm = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    readings = _press(checkout, main, frm=frm)
    code.write_text("3")
    readings, _ = _pass(checkout, readings)
    monkeypatch.setattr(promote, "make_tree", lambda root, repo, sha: tmp_path / "gone")  # Popen's cwd is missing
    readings, _ = _pass(checkout, readings)
    why = f"smoke failed on {main[:7]}: smoke says 3; its rollback could not start: "
    assert readings["repo"]["failed"]["why"].startswith(why) and readings["repo"]["live"] == main
    assert readings["repo"]["failed"]["blocks"] == main  # the commit the smoke failed on (TD-1554)
    assert promote.inflight("repo") is None and readings["repo"]["inflight"] is None


def test_a_press_under_a_hold_whose_smoke_fails_rewrites_the_hold(checkout):
    _, code = _smoke_block(checkout)
    frm = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    promote.repo_dir("repo").mkdir(parents=True)
    (promote.repo_dir("repo") / "held.json").write_text(json.dumps({"sha": frm, "from": "f" * 40}))
    readings = _press(checkout, main, frm=frm)
    code.write_text("5")
    readings, _ = _pass(checkout, readings)
    readings, _ = _pass(checkout, readings)
    code.write_text("0")
    readings, _ = _pass(checkout, readings)
    readings, _ = _pass(checkout, readings)
    h = promote.held("repo")
    assert (h["sha"], h["from"], h["by"]) == (frm, "f" * 40, "smoke")  # its first `from` kept


def test_a_rollback_to_a_tree_with_no_smoke_concludes_on_check_and_says_so(checkout):
    _smoke_block(checkout, smoke=None)
    old = _git(checkout, "rev-parse", "HEAD")
    _smoke_block(checkout)
    new = _git(checkout, "rev-parse", "HEAD")
    readings = _press(checkout, old, "rollback", new)
    assert readings["repo"]["inflight"]["smoke"] is None
    readings, notes = _pass(checkout, readings)
    assert notes == [
        (
            f"rolled back `repo` to `{old[:7]}` from `{new[:7]}` — main is 1 commit ahead · no smoke in `{old[:7]}`",
            "promote:repo",
        )
    ]
    # a tree whose block cannot be read runs none either, and says why
    (checkout / ".shiftlead.yml").write_text("promote: {run: x\n")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "broken block")
    broken = _git(checkout, "rev-parse", "HEAD")
    _smoke_block(checkout)
    readings = _press(checkout, broken, "rollback", old)
    readings, notes = _pass(checkout, readings)
    assert f"· no smoke read in `{broken[:7]}`: " in notes[0][0] and "cannot be read" in notes[0][0]


def test_the_smoke_is_kept_on_the_intent_when_the_checkout_moves(checkout):
    seen, _ = _smoke_block(checkout)
    main = _merge(checkout, "b")
    readings = _press(checkout, main)
    _wait_gone(readings["repo"]["inflight"]["pid"])  # the run has read the checkout's HEAD
    _smoke_block(checkout, smoke="exit 9")  # a pull moves the checkout before `check` reads main
    (checkout.parent / "live").write_text(main + "\n")
    readings, _ = _pass(checkout, readings)
    readings, notes = _pass(checkout, readings)
    assert "smoke passed" in notes[0][0] and seen.read_text().split()[2] == main


def test_an_agent_restarted_mid_smoke_reads_its_result(checkout):
    _smoke_block(checkout)
    main = _merge(checkout, "b")
    d = promote.repo_dir("repo")
    d.mkdir(parents=True)
    log = d / f"{main}.log"
    log.write_text("── smoke ──\nall well\n")
    at = datetime.now(UTC)
    intent = {"sha": main, "at": at.isoformat(), "pid": 999999999, "log": str(log), "by": "auto", "ahead": 1}
    mine = os.getpid()  # a live process another agent started: signalled, never polled
    intent |= {"smoke": "x", "phase": "smoke", "smoke_pid": mine, "smoke_started": promote.proc_start(mine)}
    intent["smoke_at"] = at.isoformat()
    (d / "inflight.json").write_text(json.dumps(intent))
    (checkout.parent / "live").write_text(main + "\n")
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, False, {}, at)
    assert readings["repo"]["inflight"]["phase"] == "smoke"  # no result yet, the smoke not ours: in the bound
    (d / "smoke.json").write_text(json.dumps({"sha": main, "exit": 0, "at": (at + timedelta(seconds=48)).isoformat()}))
    readings, notes, _, _, _ = promote.survey([str(checkout)], readings, False, {}, at)
    assert notes == [(f"promoted `repo` `{main[:7]}` — 1 commit · smoke passed in 48 s", "promote:repo")]


def test_what_a_passing_smoke_told_rides_the_note(checkout):
    """A passing smoke's last line past *smoke passed* — a page over its budget, a reach refused (§6 *This
    repo's smoke*, TD-881) — is on the note, after the pass; a last line that is no pass adds nothing."""
    _smoke_block(checkout)
    main = _merge(checkout, "b")
    d = promote.repo_dir("repo")
    d.mkdir(parents=True)
    log = d / f"{main}.log"
    told = "Queue over budget: first byte 2.50 s over 0.5 s — longest step inbox 2100 ms; " + "x" * 300
    at = datetime.now(UTC)
    for last, note in ((f"smoke passed; {told}", f"; {told}"), ("all well", "")):
        log.write_text(f"── smoke ──\nQueue /queue · 200\n{last}\n")
        intent = {"sha": main, "at": at.isoformat(), "pid": 999999999, "log": str(log), "by": "auto", "ahead": 1}
        intent |= {"smoke": "x", "phase": "smoke", "smoke_pid": 999999999, "smoke_started": "0"}
        intent["smoke_at"] = at.isoformat()
        (d / "inflight.json").write_text(json.dumps(intent))
        (checkout.parent / "live").write_text(main + "\n")
        result = {"sha": main, "exit": 0, "at": (at + timedelta(seconds=48)).isoformat()}
        (d / "smoke.json").write_text(json.dumps(result))
        _, notes, _, _, _ = promote.survey([str(checkout)], {}, False, {}, at)
        assert notes == [(f"promoted `repo` `{main[:7]}` — 1 commit · smoke passed in 48 s{note}", "promote:repo")]


def test_precheck_is_read_on_the_checkouts_default_branch(monkeypatch, tmp_path):
    """TD-1037 (review): `precheck` is read from `origin/<default>`, so a repo on `trunk` is not read as unset."""
    from sessionorc import board

    _fake_gh(monkeypatch, [{"status": "completed", "conclusion": "success"}])
    revs = []
    monkeypatch.setattr(board, "default_branch", lambda root: "trunk")
    monkeypatch.setattr(promote.cadence, "precheck_command", lambda root, rev: revs.append(rev) or ("x", None))
    assert promote.read_checks(tmp_path, "a" * 40)[3] == "absent" and revs == ["origin/trunk"]


# -- TD-1041: a promote concludes, and its smoke starts, only once its run has ended --------------


def _gated_block(checkout: Path, smoke: bool = False) -> Path:
    """The fixture's block with a `run` that makes live its commit at once and then goes on until the
    test creates `gate` (a run that restarts what serves after writing what `check` reads); the
    smoke, where asked, passes. Returns the gate."""
    live, gate = checkout.parent / "live", checkout.parent / "gate"
    run = f"git rev-parse HEAD > {live}; i=0; while [ ! -e {gate} ] && [ $i -lt 600 ]; do sleep 0.05; i=$((i+1)); done"
    b = {"run": run, "check": f"cat {live}"} | ({"smoke": "echo smoke says 0"} if smoke else {})
    (checkout / ".shiftlead.yml").write_text(yaml.safe_dump({"promote": b}))
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "gated block")
    _git(checkout, "push", "-q", "origin", "main")
    live.write_text(_git(checkout, "rev-parse", "HEAD") + "\n")
    return gate


def _live_reads(checkout: Path, sha: str) -> None:
    """Wait for the gated run to have written its commit, so the next pass's `check` reads it."""
    deadline = time.monotonic() + 10
    while (checkout.parent / "live").read_text().strip() != sha and time.monotonic() < deadline:
        time.sleep(0.05)


def _seen(checkout: Path, readings: dict, now: datetime | None = None) -> tuple[dict, list[str]]:
    """One watch pass with the run still going: `_pass` without the wait."""
    readings, notes, _, _, _ = promote.survey([str(checkout)], readings, False, {}, now or datetime.now(UTC))
    return readings, notes


@pytest.mark.parametrize("smoke", [False, True])
def test_check_reading_the_commit_with_the_run_alive_starts_no_smoke_and_concludes_nothing(checkout, smoke):
    gate = _gated_block(checkout, smoke)
    frm = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    readings = _press(checkout, main, frm=frm)
    _live_reads(checkout, main)
    readings, notes = _seen(checkout, readings)
    r, f = readings["repo"], readings["repo"]["inflight"]
    assert notes == [] and r["failed"] is None and r["live"] == r["main"] == main  # the window: live is main
    assert f is not None and "phase" not in f and f["read_at"] and promote.alive(f["pid"], f["started"])
    assert promote.inflight("repo")["read_at"] == f["read_at"]  # set on the file, beside last.json
    assert promote.last("repo")["sha"] == main and promote.acts(r, datetime.now(UTC)) is None
    assert promote.unmet(r, press=True)[0] == "inflight"
    at = promote.last("repo")["at"]
    readings, notes = _seen(checkout, readings, datetime.now(UTC) + timedelta(seconds=30))
    assert notes == [] and promote.last("repo")["at"] == at  # written once, on the first reading
    gate.write_text("")
    readings, notes = _pass(checkout, readings)
    if smoke:  # the run ended: the smoke starts now, and concludes on its own pass
        assert notes == [] and readings["repo"]["inflight"]["phase"] == "smoke"
        readings, notes = _pass(checkout, readings)
        assert notes[0][0].startswith(f"promoted `repo` `{main[:7]}` — 1 commit · smoke passed in ")
        log = (promote.repo_dir("repo") / f"{main}.log").read_text().splitlines()
        assert log[-2:] == ["── smoke ──", "smoke says 0"]
    else:
        assert notes == [(f"promoted `repo` `{main[:7]}` — 1 commit", "promote:repo")]
    assert readings["repo"]["inflight"] is None and promote.last("repo")["at"] == at


def test_a_rollback_writes_its_hold_on_the_first_reading_and_concludes_on_the_runs_end(checkout):
    gate = _gated_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD")
    new = _merge(checkout, "b")
    (checkout.parent / "live").write_text(new + "\n")
    readings = _press(checkout, old, "rollback", new)
    _live_reads(checkout, old)
    readings, notes = _seen(checkout, readings)
    assert notes == [] and readings["repo"]["inflight"]["read_at"]
    hold = promote.held("repo")
    assert (hold["sha"], hold["from"]) == (old, new) and promote.last("repo")["kind"] == "rollback"
    readings, notes = _seen(checkout, readings, datetime.now(UTC) + timedelta(seconds=30))
    assert notes == [] and promote.held("repo") == hold  # not rewritten
    gate.write_text("")
    readings, notes = _pass(checkout, readings)
    assert notes[0][0].startswith(f"rolled back `repo` to `{old[:7]}` from `{new[:7]}`")
    assert readings["repo"]["inflight"] is None and promote.held("repo") == hold


def test_a_home_restarted_between_the_reading_and_the_runs_end_rewrites_nothing(checkout):
    gate = _gated_block(checkout)
    main = _merge(checkout, "b")
    readings = _press(checkout, main, frm=_git(checkout, "rev-parse", "HEAD~1"))
    _live_reads(checkout, main)
    readings, _ = _seen(checkout, readings)
    at = promote.last("repo")["at"]
    later = datetime.now(UTC) + timedelta(seconds=30)
    readings, notes = _seen(checkout, {}, later)  # a fresh home: no readings kept, the intent from its file
    assert notes == [] and readings["repo"]["inflight"]["read_at"] and promote.last("repo")["at"] == at
    gate.write_text("")
    readings, notes = _pass(checkout, readings, later)
    assert notes == [(f"promoted `repo` `{main[:7]}` — 1 commit", "promote:repo")] and promote.last("repo")["at"] == at


@pytest.mark.parametrize("kind", ["promote", "rollback"])
def test_a_run_killed_at_the_bound_after_the_reading_says_so_and_rolls_nothing_back(checkout, kind):
    _gated_block(checkout, smoke=True)
    old = _git(checkout, "rev-parse", "HEAD")
    new = _merge(checkout, "b")
    if kind == "rollback":
        (checkout.parent / "live").write_text(new + "\n")
    sha, frm = (new, old) if kind == "promote" else (old, new)
    readings = _press(checkout, sha, kind, frm)
    _live_reads(checkout, sha)
    readings, _ = _seen(checkout, readings)
    pid = readings["repo"]["inflight"]["pid"]
    (checkout.parent / "live").unlink()  # this pass's live is unknown: the why keys on read_at, not on it
    later = datetime.now(UTC) + timedelta(seconds=promote.PROMOTE_BOUND + 1)
    readings, notes = _seen(checkout, readings, later)
    f = readings["repo"]["failed"]
    assert (
        notes == [(promote.fail_note("repo", f), "promote:repo")]
        and f["why"] == f"still running after 20 minutes: killed (live read `{sha[:7]}`)"
    )
    assert readings["repo"]["inflight"] is None  # a plain failure: no smoke rollback started
    assert (promote.held("repo") or {}).get("sha") == (old if kind == "rollback" else None)  # beside its hold
    assert promote.last("repo")["sha"] == sha and "done" not in promote.last("repo")  # read, never finished
    _wait_gone(pid)
    assert not promote.alive(pid)


def test_live_unknown_after_the_reading_waits_and_fails_past_the_bound(checkout):
    gate = _gated_block(checkout)
    main = _merge(checkout, "b")
    readings = _press(checkout, main, frm=_git(checkout, "rev-parse", "HEAD~1"))
    _live_reads(checkout, main)
    readings, _ = _seen(checkout, readings)
    (checkout.parent / "live").unlink()  # as while pip replaces the package
    gate.write_text("")
    readings, notes = _pass(checkout, readings)
    r = readings["repo"]
    assert notes == [] and r["failed"] is None and r["inflight"]["read_at"] and r["live_why"]  # waits, not *run ended*
    later = datetime.now(UTC) + timedelta(seconds=promote.PROMOTE_BOUND + 1)
    readings, notes = _pass(checkout, readings, later)
    f = readings["repo"]["failed"]
    assert (
        notes == [(promote.fail_note("repo", f), "promote:repo")]
        and f["why"] == f"live still unknown after 20 minutes — {r['live_why']}"
    )
    assert readings["repo"]["inflight"] is None


def _conclude_intent(tmp_path: Path, monkeypatch, **kw) -> tuple[dict, dict]:
    """An intent whose commit `check` reads, handed to `_conclude` as a pass would."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    tmp_path.mkdir(exist_ok=True)
    log = tmp_path / "run.log"
    log.write_text("the run\n")
    intent = {"sha": "a" * 40, "from": None, "kind": "promote", "by": "person", "log": str(log), "ahead": 1}
    intent |= {"at": datetime.now(UTC).isoformat()} | kw
    promote.repo_dir("repo").mkdir(parents=True)
    (promote.repo_dir("repo") / "inflight.json").write_text(json.dumps(intent))
    r = {"inflight": intent, "live": intent["sha"], "live_why": None, "root": str(tmp_path), "main": intent["sha"]}
    return intent, r


def test_a_null_pid_is_ended_and_a_pid_taken_again_is_not_the_run(tmp_path, monkeypatch):
    _, r = _conclude_intent(tmp_path, monkeypatch, pid=None)  # a home that died between the intent's writes
    assert promote._conclude("repo", r, datetime.now(UTC)) == (None, f"promoted `repo` `{'a' * 7}` — 1 commit")
    me = os.getpid()  # alive, but started at another time: another process holds the number now
    _, r = _conclude_intent(tmp_path / "b", monkeypatch, pid=me, started=promote.proc_start(me) + 1)
    assert promote._conclude("repo", r, datetime.now(UTC))[1] == f"promoted `repo` `{'a' * 7}` — 1 commit"


def test_an_intent_with_no_start_time_is_judged_by_its_pid_alone(tmp_path, monkeypatch):
    p = subprocess.Popen(["sleep", "60"], start_new_session=True)  # not this module's child: signalled
    try:
        _, r = _conclude_intent(tmp_path, monkeypatch, pid=p.pid)
        assert promote._conclude("repo", r, datetime.now(UTC)) == (None, None)
        assert r["inflight"]["read_at"] and promote.last("repo")["sha"] == "a" * 40
    finally:
        p.kill()
        p.wait()
    assert promote._conclude("repo", r, datetime.now(UTC))[1] == f"promoted `repo` `{'a' * 7}` — 1 commit"


# ── TD-1559 (TD-1437's design after its Hold revision, TD-1554): a failure blocks only its commit ──────


def _dated(root: Path, name: str, when: str) -> str:
    """A merge to main committed at `when`, so `ahead_since` can tell commits apart."""
    (root / name).write_text(name)
    _git(root, "add", "-A")
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), **GIT_ENV}
    env |= {"GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when}
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", name], check=True, env=env)
    _git(root, "push", "-q", "origin", "main")
    return _git(root, "rev-parse", "HEAD")


def test_fail_picks_the_commit_it_blocks_by_the_intent():
    m, f, s = "m" * 40, "f" * 40, "s" * 40
    blocks = {
        "promote": promote.fail("r", {"sha": s, "kind": "promote", "by": "auto"}, "x", main=m)["blocks"],
        "smoke's rollback": promote.fail("r", {"sha": s, "kind": "rollback", "by": "smoke", "from": f}, "x")["blocks"],
        "person's rollback": promote.fail("r", {"sha": s, "kind": "rollback", "by": "person", "main": m}, "x")[
            "blocks"
        ],
        "one from before `main`": promote.fail("r", {"sha": s, "kind": "rollback", "by": "person"}, "x", main=f)[
            "blocks"
        ],
        "with main unread too": promote.fail("r", {"sha": s, "kind": "rollback", "by": "person"}, "x")["blocks"],
    }
    assert blocks == {
        "promote": s,
        "smoke's rollback": f,
        "person's rollback": m,
        "one from before `main`": f,
        "with main unread too": s,
    }
    assert promote.blocks_of({"sha": s}) == s  # a failed.json written before `blocks`
    assert promote.fail_note("r", {"sha": s, "why": "it broke"}) == "promote of `r` `sssssss` failed — it broke"


def test_a_start_that_raises_leaves_the_failure_and_no_intent(checkout, monkeypatch, tmp_path):
    main = _merge(checkout, "b")
    f = {"sha": "f" * 40, "why": "x", "blocks": "f" * 40}
    promote._write(promote.repo_dir("repo") / "failed.json", f)
    monkeypatch.setattr(promote, "make_tree", lambda root, repo, sha: tmp_path / "gone")  # Popen's cwd is missing
    with pytest.raises(OSError):
        promote.start(checkout, "repo", main, "true", "person", None, "rollback", None)
    assert promote.failed("repo") == f and promote.inflight("repo") is None

    def no_tree(root, repo, sha):
        raise ValueError("no room")

    monkeypatch.setattr(promote, "make_tree", no_tree)
    with pytest.raises(ValueError):
        promote.start(checkout, "repo", main, "true", "person", None, "rollback", None)
    assert promote.failed("repo") == f and promote.inflight("repo") is None


def test_a_failure_beside_an_intent_is_cleared_by_the_pass(checkout):
    """A home that died between a start's intent and its clear restarts with both files: the pass that
    finds them clears the failure, the intent being the newer fact."""
    main = _merge(checkout, "b")
    readings = _press(checkout, main)
    promote._write(promote.repo_dir("repo") / "failed.json", {"sha": "f" * 40, "why": "x"})
    readings, notes = _pass(checkout, readings)
    assert promote.failed("repo") is None and readings["repo"]["failed"] is None
    assert notes == [(f"promoted `repo` `{main[:7]}` — 1 commit", "promote:repo")]
    assert promote.last("repo")["done"] and promote.finished("repo", main)  # a run finished at it


def test_a_failed_commit_past_the_cap_does_not_spend_the_next_merges(checkout, monkeypatch):
    """`ahead_since` is read from main's move past `blocks`: a failed commit that sat ahead of live past
    `PROMOTE_MAX_WAIT` does not let the next merge skip its settle."""
    hour_ago = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    x = _dated(checkout, "x", hour_ago)
    promote._write(promote.repo_dir("repo") / "failed.json", {"sha": x, "why": "it broke", "blocks": x})
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, datetime.now(UTC))
    r = readings["repo"]
    assert r["inflight"] is None and r["unmet"]["name"] == "failed" and r["acts"] is None  # main is x
    y = _merge(checkout, "y")
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, datetime.now(UTC))
    r = readings["repo"]
    assert r["inflight"] is None and r["failed"]["blocks"] == x  # the settle runs from y, not x
    assert r["ahead_since"] == _git(checkout, "log", "-1", "--format=%cI", y)
    assert r["acts"]["settles_in"] > 0  # the policy's clock, read with a failure at an older commit
    later = datetime.now(UTC) + timedelta(seconds=promote.PROMOTE_SETTLE + 1)
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, later)
    assert readings["repo"]["inflight"]["sha"] == y and promote.failed("repo") is None


def test_ahead_since_reads_live_when_a_hand_install_passed_the_failed_commit(checkout):
    """Review of #3265: a failure at x, a hand install of z past it, main past z — the cap runs from main's move
    past live, not past x."""
    old = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    x = _dated(checkout, "x", old)
    z = _dated(checkout, "z", (datetime.now(UTC) - timedelta(hours=1)).isoformat())
    m = _merge(checkout, "m")
    assert promote.read_ahead_since(checkout, z, m, x) == _git(checkout, "log", "-1", "--format=%cI", m)
    assert promote.read_ahead_since(checkout, x, m, x) == _git(checkout, "log", "-1", "--format=%cI", z)


def test_a_hand_install_past_the_failed_commit_clears_it_and_draws_the_by_hand_row(checkout):
    from shiftlead.ui.inbox import promote_rows

    x = _merge(checkout, "x")
    promote._write(promote.repo_dir("repo") / "failed.json", {"sha": x, "why": "it broke", "blocks": x})
    (checkout.parent / "live").write_text(x + "\n")  # live at the failed commit: the failure stands there
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, datetime.now(UTC))
    assert readings["repo"]["failed"] and readings["repo"]["by_hand"] is False
    z = _merge(checkout, "z")
    (checkout.parent / "live").write_text(z + "\n")  # docs/promote.md's pair, by hand, at main's head
    readings, _, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, datetime.now(UTC))
    r = readings["repo"]
    assert r["failed"] is None and promote.failed("repo") is None and r["by_hand"] is True
    assert r["inflight"] is None  # `auto` never starts it: live = main is nothing for the policy
    (row,) = promote_rows({"repo": r})
    assert row["text"] == f"repo · live {z[:7]} = main · installed by hand — promote to tag it" and row["fyi"]


def test_concluded_from_on_a_run_of_its_own_commit_and_no_hold_for_a_rollback_to_live():
    now = datetime.now(UTC)
    a, b = "a" * 40, "b" * 40
    promote._write(promote.repo_dir("r") / "last.json", {"sha": a, "from": None, "done": "t"})
    promote._concluded("r", {"sha": b, "from": b, "kind": "promote", "by": "person"}, b, now)
    assert promote.last("r")["from"] == a and "done" not in promote.last("r")  # `--back` keeps a target
    promote._concluded("r", {"sha": b, "from": b, "kind": "promote", "by": "person"}, b, now)
    assert promote.last("r")["from"] == a  # the standing file names it already: its own `from`
    promote._concluded("r", {"sha": a, "from": a, "kind": "rollback", "by": "person"}, b, now)
    assert promote.held("r") is None  # a rollback to the live commit writes no hold
    hold = {"sha": "c" * 40, "from": b, "main": b, "at": "t"}
    promote._write(promote.repo_dir("r") / "held.json", hold)
    promote._concluded("r", {"sha": a, "from": a, "kind": "rollback", "by": "person"}, b, now)
    assert promote.held("r") == hold  # and keeps one standing as it is
    assert (
        promote.note_text("r", {"sha": a, "from": a, "kind": "rollback"})
        == "rolled back `r` to `aaaaaaa` again — tagged"
    )
    assert promote.note_text("r", {"sha": a, "from": a, "ahead": 0}) == "promoted `r` `aaaaaaa` again — tagged"


async def test_a_hand_install_is_taken_by_the_press_tagged_and_back_still_goes_somewhere(agent, checkout):
    """§6 *A copy installed by hand*: a press at main's head no run finished at is taken and runs again; the
    run that concludes writes `done`, and `--back` then goes to the last commit a run put live. Live at main's
    head where a run finished is refused — unless a failure blocks it, when it is taken."""
    await park_ticks(agent)
    _register(checkout)
    _rollback_block(checkout)
    async with LocalClient() as person:
        b = _merge(checkout, "b")
        await _promote_to_main(agent, person, checkout)
        assert promote.finished("repo", b)
        c = _merge(checkout, "c")
        (checkout.parent / "live").write_text(c + "\n")  # installed by hand
        promote._write(promote.repo_dir("repo") / "last.json", {**promote.last("repo")})  # still names b
        got = await person.call("promote", repo="repo")
        assert got["sha"] == c and got["from"] == c
        await _settle(agent)
        assert promote.finished("repo", c) and promote.last("repo")["from"] == b
        notes = [e.text for e in agent.person_inbox if e.from_ == "system"]
        assert notes[-1] == f"promoted `repo` `{c[:7]}` again — tagged"
        with pytest.raises(AgentError, match="nothing to promote"):
            await person.call("promote", repo="repo")  # a run finished there, and no failure blocks it
        promote._write(promote.repo_dir("repo") / "failed.json", {"sha": c, "why": "smoke", "blocks": c})
        assert (await person.call("promote", repo="repo"))["sha"] == c  # a failure at main's head: a retry
        await _settle(agent)
        assert (await person.call("promote", repo="repo", back=True))["sha"] == b
        await _settle(agent)
    assert agent._promotes["repo"]["live"] == b


async def test_a_legacy_last_json_reads_as_not_finished_and_a_rollback_to_the_live_commit_is_taken(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD")
    _merge(checkout, "b")
    (checkout.parent / "live").write_text(old + "\n")  # an older commit, installed by hand
    promote._write(promote.repo_dir("repo") / "last.json", {"sha": old, "from": None, "by": "auto"})  # no `done`
    assert not promote.finished("repo", old)
    async with LocalClient() as person:
        got = await person.call("promote", repo="repo", sha=old)  # live already, but no run finished there
        assert got["kind"] == "rollback" and got["from"] == old
        await _settle(agent)
        assert promote.finished("repo", old) and promote.held("repo") is None  # tagged, and no hold
        with pytest.raises(AgentError, match="is live already"):
            await person.call("promote", repo="repo", sha=old)


# ── TD-2314: every promote runs in its own tree at main's head; the block is main's head's ─────────


def test_the_block_is_read_from_mains_head_never_the_checkouts_file(checkout, tmp_path):
    """§6 precondition (1), *The block is main's too*: `block` reads `origin/main:.shiftlead.yml`, so an
    edit in the checkout changes nothing; no repository, or no file at main's head, is no block."""
    want = promote.block(checkout)
    assert want and want["run"].startswith("git rev-parse HEAD")
    (checkout / ".shiftlead.yml").write_text("promote: {run: x\n")  # broken, and not committed
    assert promote.block(checkout) == want
    assert promote.block(checkout, _git(checkout, "rev-parse", "origin/main")) == want
    assert promote.block(tmp_path / "nowhere") is None
    _git(checkout, "checkout", "-q", "--", ".shiftlead.yml")
    _git(checkout, "rm", "-q", ".shiftlead.yml")
    _git(checkout, "commit", "-q", "-m", "no block")
    _git(checkout, "push", "-q", "origin", "main")
    assert promote.block(checkout) is None


def _branch_without_block(checkout: Path, run: str | None = None) -> None:
    """A branch checked out in the checkout whose `.shiftlead.yml` has no block (or `run`'s own), a tracked
    file changed and an untracked one left: what the person's checkout may hold (TD-2314)."""
    _git(checkout, "checkout", "-q", "-b", "td1-topic")
    text = f"promote:\n  run: {run}\n  check: 'true'\n" if run else "roles: {}\n"
    (checkout / ".shiftlead.yml").write_text(text)
    _commit(checkout, "topic")
    (checkout / "a").write_text("changed, not committed")
    (checkout / "tmp.6vlGTywsTX").write_text("")


def test_a_branch_without_the_block_keeps_the_row_and_mains_run(checkout):
    main = _merge(checkout, "b")
    _branch_without_block(checkout)
    readings, _, bad, _, _ = promote.survey([str(checkout)], {}, True, {}, datetime.now(UTC))
    r = readings["repo"]
    assert not bad and r["main"] == main and r["unmet"] is None
    assert r["tree"].startswith("the checkout is on td1-topic at ")  # the precheck on main's, never (1)


async def test_a_press_goes_through_whatever_the_checkout_holds_and_runs_mains_run_in_the_tree(agent, checkout):
    await park_ticks(agent)
    _register(checkout)
    live = checkout.parent / "live"
    main = _merge(checkout, "b")
    _branch_without_block(checkout, run=f"echo branch > {live}")
    async with LocalClient() as person:
        got = await person.call("promote", repo="repo")
    tree = promote.repo_dir("repo") / "tree"
    assert got["sha"] == main and agent._promotes["repo"]["inflight"]["tree"] == str(tree)
    _wait_gone(agent._promotes["repo"]["inflight"]["pid"])
    assert live.read_text().strip() == main  # main's head's `run`, in the tree: not the branch's
    assert _git(checkout, "rev-parse", "--abbrev-ref", "HEAD") == "td1-topic"  # the checkout left alone
    assert (checkout / "a").read_text() == "changed, not committed" and (checkout / "tmp.6vlGTywsTX").exists()


async def test_a_rollback_runs_mains_run_whatever_branch_the_checkout_is_on(agent, checkout):
    """TD-2349: a rollback reads `run` from main's head (§6 *How it reaches `run`*, *The block is main's
    too*), never from the checkout's file: the branch's own `run` is never what replaces the live install."""
    await park_ticks(agent)
    _register(checkout)
    seen = _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    live = checkout.parent / "live"
    live.write_text(main + "\n")
    _branch_without_block(checkout, run=f"echo branch > {live}")
    async with LocalClient() as person:
        got = await person.call("promote", repo="repo", sha=old)
    tree = promote.repo_dir("repo") / "tree"
    assert (got["kind"], got["sha"]) == ("rollback", old)
    assert agent._promotes["repo"]["inflight"]["tree"] == str(tree)
    _wait_gone(agent._promotes["repo"]["inflight"]["pid"])
    assert live.read_text().strip() == old  # main's head's `run`, in the tree at the commit: not the branch's
    assert seen.read_text().split()[:2] == [str(tree.resolve()), old]
    assert _git(checkout, "rev-parse", "--abbrev-ref", "HEAD") == "td1-topic"  # the checkout left alone


async def test_a_rollback_whose_mains_head_has_no_block_is_refused_with_no_intent(agent, checkout, monkeypatch):
    """TD-2349: the survey read a block, but main's head's own read for `run` finds none — refused in
    words, and nothing started."""
    await park_ticks(agent)
    _register(checkout)
    _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD")
    main = _merge(checkout, "b")
    (checkout.parent / "live").write_text(main + "\n")
    surveyed = []
    real_survey, real_block = promote.survey, promote.block

    def survey(*a, **kw):
        got = real_survey(*a, **kw)
        surveyed.append(True)
        return got

    monkeypatch.setattr(promote, "survey", survey)
    monkeypatch.setattr(promote, "block", lambda root, at=None: None if surveyed else real_block(root, at))
    async with LocalClient() as person:
        with pytest.raises(AgentError, match=r"repo: main's head has no promote: block \(design §5\): nothing to run"):
            await person.call("promote", repo="repo", sha=old)
    assert surveyed and promote.inflight("repo") is None and agent._promotes["repo"]["inflight"] is None


async def test_a_press_whose_tree_cannot_be_made_is_refused_in_words_with_no_intent(agent, checkout, monkeypatch):
    await park_ticks(agent)
    _register(checkout)
    _merge(checkout, "b")

    def no_tree(root, repo, sha):
        raise ValueError("the run's worktree cannot be made: git worktree: no room")

    monkeypatch.setattr(promote, "make_tree", no_tree)
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="promote repo failed to start — the run's worktree cannot be made"):
            await person.call("promote", repo="repo")
    assert promote.inflight("repo") is None and promote.failed("repo") is None


def _no_spawn(monkeypatch, *repos: str) -> None:
    """TD-2350: the run's own spawn raises OSError in each named repo's tree (`start`'s Popen), the tree itself made
    and every other process (git's, a smoke's) started as before: the half of *A tree that cannot be made* a
    `make_tree` that raises ValueError does not reach."""
    real = subprocess.Popen

    def popen(*a, **kw):
        if kw.get("shell") and any(str(kw.get("cwd")) == str(promote.repo_dir(r) / "tree") for r in repos):
            raise OSError("the run cannot be spawned: no shell")
        return real(*a, **kw)

    monkeypatch.setattr(subprocess, "Popen", popen)


async def test_a_press_whose_run_cannot_be_spawned_is_refused_in_words_with_no_intent(agent, checkout, monkeypatch):
    await park_ticks(agent)
    _register(checkout)
    _merge(checkout, "b")
    _no_spawn(monkeypatch, "repo")
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="promote repo failed to start — the run cannot be spawned"):
            await person.call("promote", repo="repo")
    assert promote.inflight("repo") is None and promote.failed("repo") is None


async def test_a_rollback_press_whose_run_cannot_be_spawned_is_refused_in_words_with_no_intent(
    agent, checkout, monkeypatch
):
    await park_ticks(agent)
    _register(checkout)
    _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD~1")
    _no_spawn(monkeypatch, "repo")
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="promote repo --sha failed to start — the run cannot be spawned"):
            await person.call("promote", repo="repo", sha=old)
    assert promote.inflight("repo") is None and promote.failed("repo") is None and promote.held("repo") is None


def test_under_auto_an_untracked_file_stops_nothing(checkout, monkeypatch):
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    main = _merge(checkout, "b")
    (checkout / "tmp.6vlGTywsTX").write_text("")  # 2026-11-24: this stopped `auto` for two days
    readings, _, _, _, _ = promote.survey([str(checkout)], {}, True, {"repo": True}, datetime.now(UTC))
    r = readings["repo"]
    assert r["tree"] is None and r["inflight"]["sha"] == main
    assert r["inflight"]["tree"] == str(promote.repo_dir("repo") / "tree")


def test_a_tree_that_cannot_be_made_under_auto_fails_at_mains_head_and_the_pass_goes_on(checkout, monkeypatch):
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    main = _merge(checkout, "b")
    real = promote.make_tree

    def no_tree(root, repo, sha):
        if repo == "repo":
            raise ValueError("the run's worktree cannot be made: git worktree: no room")
        return real(root, repo, sha)

    monkeypatch.setattr(promote, "make_tree", no_tree)
    second = checkout.parent / "second"
    _git(checkout.parent, "clone", "-q", str(checkout.parent / "origin.git"), str(second))
    _commit(second, "s")
    _git(second, "push", "-q", "origin", "HEAD:main")  # both read one origin: `second`'s run makes it live
    _git(checkout, "pull", "-q", "--ff-only", "origin", "main")
    main = _git(checkout, "rev-parse", "HEAD")
    auto = {"repo": True, "second": True}
    readings, notes, bad, _, _ = promote.survey([str(checkout), str(second)], {}, True, auto, datetime.now(UTC))
    f = promote.failed("repo")
    assert not bad and readings["repo"]["inflight"] is None and readings["repo"]["failed"]["blocks"] == main
    assert f["by"] == "auto" and f["why"].startswith("the run's worktree cannot be made")
    assert notes == [(f"promote of `repo` `{main[:7]}` failed — {f['why']}", "promote:repo")]
    assert readings["second"]["inflight"]["sha"] == main  # the pass went on to the next repo
    readings, notes, _, _, _ = promote.survey([str(checkout)], readings, True, {"repo": True}, datetime.now(UTC))
    assert readings["repo"]["inflight"] is None and notes == []  # retried only when main moves


def test_a_run_that_cannot_be_spawned_under_auto_fails_at_mains_head_and_the_pass_goes_on(checkout, monkeypatch):
    """TD-2350: the spawn's OSError is caught as the tree's ValueError is — a failure at main's head, never a raise
    out of the pass, and the next repo still starts."""
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    _merge(checkout, "b")
    second = checkout.parent / "second"
    _git(checkout.parent, "clone", "-q", str(checkout.parent / "origin.git"), str(second))
    _commit(second, "s")
    _git(second, "push", "-q", "origin", "HEAD:main")
    _git(checkout, "pull", "-q", "--ff-only", "origin", "main")
    main = _git(checkout, "rev-parse", "HEAD")
    _no_spawn(monkeypatch, "repo")
    auto = {"repo": True, "second": True}
    readings, notes, bad, _, _ = promote.survey([str(checkout), str(second)], {}, True, auto, datetime.now(UTC))
    f = promote.failed("repo")
    assert not bad and readings["repo"]["inflight"] is None and promote.inflight("repo") is None
    assert readings["repo"]["failed"]["blocks"] == main
    assert f["by"] == "auto" and f["why"] == "the run cannot be spawned: no shell"
    assert notes == [(f"promote of `repo` `{main[:7]}` failed — {f['why']}", "promote:repo")]
    assert readings["second"]["inflight"]["sha"] == main  # the pass went on to the next repo


def test_a_promote_whose_tree_has_no_block_is_refused_with_no_intent(checkout):
    """`start` reads a promote's `run` from the tree it makes: a commit with no block there starts nothing."""
    _git(checkout, "rm", "-q", ".shiftlead.yml")
    sha = _commit(checkout, "no block")
    with pytest.raises(ValueError, match=f"{sha[:7]} has no promote: block"):
        promote.start(checkout, "repo", sha, None, "person", 1)
    assert promote.inflight("repo") is None


# ── a wait that stands is told (§6 *A wait that stands is told*, TD-2314, built by TD-2335) ─────────


def _waiting_reading(**kw):
    """A reading under `auto` whose policy waits on (2): main ahead, checks pending."""
    return {
        "auto": True,
        "live": "4" * 40,
        "main": "9" * 40,
        "ahead": 3,
        "checks": "pending",
        "checks_why": "no cadence/precheck on 9999999",
        "tree": None,
        "ahead_since": (datetime.now(UTC) - timedelta(hours=5)).isoformat(),
        **kw,
    }


@pytest.mark.unit
def test_a_wait_past_the_bound_is_stale_from_the_later_of_its_two_clocks():
    now = datetime.now(UTC)
    three = (now - timedelta(hours=3)).isoformat()
    r = _waiting_reading()
    assert promote.waiting(r)
    s = promote.stale_of(r, three, now)
    assert s == {"since": three, "why": "checks on main are pending: no cadence/precheck on 9999999"}
    assert promote.stale_words(s, now) == (
        "auto has not promoted for 3h — checks on main are pending: no cadence/precheck on 9999999"
    )
    # `ahead_since` later than `waiting` counts from it: main was ahead only an hour
    assert promote.stale_of(_waiting_reading(ahead_since=(now - timedelta(hours=1)).isoformat()), three, now) is None
    assert promote.stale_of(r, (now - timedelta(minutes=110)).isoformat(), now) is None  # under two hours
    assert promote.stale_of(r, None, now) is None  # no `auto` pass has waited yet
    assert promote.stale_of({**r, "auto": False}, three, now) is None


@pytest.mark.unit
def test_an_exclusion_is_no_standing_wait_but_a_failure_at_an_older_commit_is():
    now = datetime.now(UTC)
    three = (now - timedelta(hours=3)).isoformat()
    main = "9" * 40
    for kw in (
        {"inflight": {"sha": main}},
        {"held": {"sha": "4" * 40, "from": "7" * 40}},
        {"failed": {"sha": main, "blocks": main}},
        {"checks": "failure", "precheck_failed": {"sha": main, "log": None, "tail": []}},
        {"live": main, "ahead": 0},  # live caught up
    ):
        assert promote.stale_of(_waiting_reading(**kw), three, now) is None, kw
    older = {"sha": "8" * 40, "blocks": "8" * 40, "why": "it broke"}
    assert promote.stale_of(_waiting_reading(failed=older), three, now)["since"] == three
    # checks on main failed by a status other than the precheck stand: nothing else tells it (F61, F68)
    s = promote.stale_of(_waiting_reading(checks="failed", checks_why="ci: failure"), three, now)
    assert s["why"].startswith("checks on main are failed")
    # a checkout in the way is named through main's `checks_why`, as `precheck_on_main` sets it (TD-2314):
    # the reading's `tree` is the precheck's alone and no precondition of its own, so the wait still stands
    tree = "the checkout is on td9-x, not main's head"
    r = _waiting_reading(checks="unknown", checks_why=f"precheck waits: {tree}", tree=tree)
    assert promote.waiting(r) and promote.unmet(r)[0] == "checks"
    assert promote.stale_of(r, three, now)["why"] == f"checks on main are unknown: precheck waits: {tree}"
    # live unread: its own words; main unread: `unmet`'s
    s = promote.stale_of(_waiting_reading(checks="green", live=None, live_why="build unknown"), three, now)
    assert s["why"] == "waiting for a live reading — build unknown"
    s = promote.stale_of(_waiting_reading(main=None, main_why="no origin", ahead_since=None), three, now)
    assert s["why"] == "main cannot be read: no origin"


@pytest.mark.unit
def test_the_wait_is_told_once_per_since_and_not_again_after_a_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    f = promote.repo_dir("repo") / "stale.json"
    now = datetime.now(UTC)
    r = _waiting_reading()
    assert promote._tell_stale("repo", r, now) is None and r["stale"] is None
    assert json.loads(f.read_text())["waiting"] == now.isoformat()
    later = now + timedelta(seconds=promote.PROMOTE_STALE + 60)
    r = _waiting_reading()
    note = promote._tell_stale("repo", r, later)
    assert note == (
        "auto promote of `repo` has waited 2h 1m — checks on main are pending: no cadence/precheck on 9999999"
    )
    got = json.loads(f.read_text())
    assert got["since"] == now.isoformat() and got["told_at"] == later.isoformat() and got["woken"]
    assert got["waiting"] == now.isoformat()
    # the next pass, and a restarted home's, read the file: no second note
    assert promote._tell_stale("repo", _waiting_reading(), later + timedelta(minutes=5)) is None
    # the wait ends (a run starts): `waiting` cleared, so the count starts again
    promote._tell_stale("repo", _waiting_reading(inflight={"sha": "9" * 40}), later)
    assert json.loads(f.read_text())["waiting"] is None
    again = later + timedelta(minutes=1)
    assert promote._tell_stale("repo", _waiting_reading(), again) is None
    assert promote._tell_stale("repo", _waiting_reading(), again + timedelta(hours=1)) is None
    assert promote._tell_stale("repo", _waiting_reading(), again + timedelta(hours=2, seconds=1))  # a new since
    # `auto` off clears `waiting`, so three hours off then on stands only two hours later
    promote._tell_stale("repo", _waiting_reading(auto=False), again + timedelta(hours=3))
    assert json.loads(f.read_text())["waiting"] is None
    on = again + timedelta(hours=6)
    assert promote._tell_stale("repo", _waiting_reading(), on) is None
    assert promote._tell_stale("repo", _waiting_reading(), on + timedelta(hours=1, minutes=59)) is None
    # with `auto` off and no file, nothing is written
    promote.clear("repo", "stale")
    promote._tell_stale("repo", _waiting_reading(auto=False), on)
    assert not f.exists()


@pytest.mark.unit
def test_a_hold_or_a_failure_at_main_that_ends_stands_only_two_hours_later(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    now = datetime.now(UTC)
    main = "9" * 40
    for kw in ({"held": {"sha": "4" * 40}}, {"failed": {"sha": main, "blocks": main}}):
        promote.clear("repo", "stale")
        for h in range(4):  # three hours of the exclusion, main days ahead
            promote._tell_stale("repo", _waiting_reading(**kw), now + timedelta(hours=h))
        end = now + timedelta(hours=3)
        assert promote._tell_stale("repo", _waiting_reading(), end) is None
        assert promote._tell_stale("repo", _waiting_reading(), end + timedelta(minutes=119)) is None
        assert promote._tell_stale("repo", _waiting_reading(), end + timedelta(minutes=121))


def test_survey_tells_a_standing_wait_and_a_start_clears_it(checkout, monkeypatch):
    """`survey` under `auto` with the checks pending: the first pass writes `waiting`, one past the bound
    carries `stale`, its note and `stale_told`; a press's survey writes nothing; a run starting clears it."""
    checks = {"verdict": "pending"}
    monkeypatch.setattr(
        promote, "read_checks", lambda root, sha, keep=True, rule=False: (checks["verdict"], "", None, None)
    )
    _merge(checkout, "b")
    f = promote.repo_dir("repo") / "stale.json"
    now = datetime.now(UTC)
    readings, notes, _, _, told = promote.survey([str(checkout)], {}, True, {"repo": True}, now)
    assert readings["repo"]["stale"] is None and notes == [] and told == []
    assert json.loads(f.read_text())["waiting"] == now.isoformat()
    later = now + timedelta(hours=3)
    readings, notes, _, _, told = promote.survey([str(checkout)], readings, True, {"repo": True}, later)
    assert readings["repo"]["stale"]["why"] == "checks on main are pending"
    assert told == ["repo"] and notes == [
        ("auto promote of `repo` has waited 3h — checks on main are pending", "promote-stale:repo")
    ]
    readings, notes, _, _, told = promote.survey([str(checkout)], readings, True, {"repo": True}, later)
    assert notes == [] and told == [] and readings["repo"]["stale"]  # once per since
    kept = f.read_text()
    _, notes, _, _, told = promote.survey([str(checkout)], {}, True, {}, later, press=True)
    assert f.read_text() == kept and notes == [] and told == []  # a press's survey writes nothing
    checks["verdict"] = "green"  # the checks go green: `auto` starts a run, and the wait ends
    readings, *_ = promote.survey([str(checkout)], readings, True, {"repo": True}, later + timedelta(hours=1))
    assert readings["repo"]["inflight"]["by"] == "auto" and readings["repo"]["stale"] is None
    assert json.loads(f.read_text())["waiting"] is None
    _wait_gone(readings["repo"]["inflight"]["pid"])


async def test_a_told_wait_wakes_a_snooze_taken_before_it_once(agent, checkout, monkeypatch):
    await park_ticks(agent)
    _register(checkout)
    until = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    agent.attention_snoozed["promote:repo|promote"] = until
    agent.attention_snoozed["promote:other|promote"] = until
    agent.attention_store.save(agent.trail, agent.attention_snoozed)  # both snoozes on disk, as a press saves them
    told = [["repo"], []]

    def survey(roots, prev, full, auto, now, fetched=None, **kw):
        return {}, [], {}, [], told.pop(0)

    monkeypatch.setattr(promote, "survey", survey)
    agent._promote_read_at = float("-inf")
    await agent._refresh_promotes()
    assert "promote:repo|promote" not in agent.attention_snoozed
    assert agent.attention_snoozed["promote:other|promote"] == until
    _, on_disk = AttentionStore(agent.attention_store.path).load()  # read afresh, as a starting home reads it
    assert "promote:repo|promote" not in on_disk, "the woken snooze is saved, so a restart does not read it back"
    assert on_disk["promote:other|promote"] == until
    agent.attention_snoozed["promote:repo|promote"] = until  # one taken after holds
    agent._promote_read_at = float("-inf")
    await agent._refresh_promotes()
    assert agent.attention_snoozed["promote:repo|promote"] == until


async def test_a_refused_press_keeps_the_standing_wait(agent, checkout, monkeypatch):
    """A press's survey runs with `auto` off; the reading it leaves computes `stale` once its `auto` is set,
    from `stale.json`'s `waiting`, and writes nothing (§6 *A wait that stands is told*). Main unread no longer
    reaches a press (no block at main's head, TD-2314), so the press is refused at its start."""
    await park_ticks(agent)
    _register(checkout)
    # main ahead of live since five hours ago, its checks pending: the policy waits on (2), the press goes on
    five = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    monkeypatch.setattr(promote, "read_ahead_since", lambda *a, **k: five)
    _commit(checkout, "ahead")
    _git(checkout, "push", "-q", "origin", "main")

    def refuse(*a, **k):
        raise ValueError("the tree cannot be made")

    monkeypatch.setattr(promote, "start", refuse)
    monkeypatch.setattr(promote, "read_checks", lambda root, sha, keep=True, rule=False: ("pending", "", None, None))
    f = promote.repo_dir("repo") / "stale.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    three = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
    f.write_text(json.dumps({"waiting": three}))
    agent._promotes["repo"] = {"auto": True}
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="the tree cannot be made"):
            await person.call("promote", repo="repo")
    s = agent._promotes["repo"]["stale"]
    assert s == {"since": three, "why": "checks on main are pending"}  # `waiting`, the later of the two clocks
    assert json.loads(f.read_text()) == {"waiting": three}


def _standing_wait(agent, checkout: Path, monkeypatch) -> tuple[Path, str]:
    """TD-2352: main ahead of live since five hours ago, its checks pending (the policy waits on (2), a press goes
    on), `auto` set, and `stale.json`'s `waiting` three hours old: the file and its `waiting`."""
    five = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    monkeypatch.setattr(promote, "read_ahead_since", lambda *a, **k: five)
    _commit(checkout, "ahead")
    _git(checkout, "push", "-q", "origin", "main")
    monkeypatch.setattr(promote, "read_checks", lambda root, sha, keep=True, rule=False: ("pending", "", None, None))
    f = promote.repo_dir("repo") / "stale.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    three = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
    f.write_text(json.dumps({"waiting": three}))
    agent._promotes["repo"] = {"auto": True}
    return f, three


def _record_stale(agent, monkeypatch) -> list:
    """Each `stale` a press computes for its reading, in order."""
    computed: list = []
    real = type(agent)._promote_stale

    def stale(name, r):
        computed.append(got := real(name, r))
        return got

    monkeypatch.setattr(type(agent), "_promote_stale", staticmethod(stale))
    return computed


async def test_a_refused_rollback_keeps_the_standing_wait_and_writes_nothing(agent, checkout, monkeypatch):
    """TD-2352: a rollback's survey is a press's (`press=True`): it leaves `stale.json` as it was, byte for byte, and
    the reading it leaves carries the standing wait though the rollback is refused after it."""
    await park_ticks(agent)
    _register(checkout)
    f, three = _standing_wait(agent, checkout, monkeypatch)
    before = f.read_bytes()
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="no promote of repo has concluded here yet"):
            await person.call("promote", repo="repo", back=True)
    assert f.read_bytes() == before, "a press's survey writes nothing to stale.json"
    assert agent._promotes["repo"]["stale"] == {"since": three, "why": "checks on main are pending"}


async def test_a_press_that_starts_a_run_ends_the_standing_wait(agent, checkout, monkeypatch):
    """TD-2352: a run that starts ends the wait (§6 *A wait that stands is told*): the reading the press leaves
    carries no `stale`, though it carried one until the start."""
    await park_ticks(agent)
    _register(checkout)
    _standing_wait(agent, checkout, monkeypatch)
    computed = _record_stale(agent, monkeypatch)
    async with LocalClient() as person:
        await person.call("promote", repo="repo")
    assert computed and computed[-1] is not None, "the reading carried the standing wait before the start"
    assert agent._promotes["repo"]["inflight"] and agent._promotes["repo"]["stale"] is None
    await _settle(agent)


async def test_a_rollback_that_starts_a_run_ends_the_standing_wait(agent, checkout, monkeypatch):
    """TD-2352: the same for a rollback's start."""
    await park_ticks(agent)
    _register(checkout)
    _rollback_block(checkout)
    old = _git(checkout, "rev-parse", "HEAD")
    _standing_wait(agent, checkout, monkeypatch)
    computed = _record_stale(agent, monkeypatch)
    async with LocalClient() as person:
        got = await person.call("promote", repo="repo", sha=old)
    assert got["kind"] == "rollback"
    assert computed and computed[-1] is not None, "the reading carried the standing wait before the start"
    assert agent._promotes["repo"]["inflight"] and agent._promotes["repo"]["stale"] is None
    await _settle(agent)
