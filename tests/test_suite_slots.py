"""TD-2590, design §6 *Suites at once*: the home's precheck runs are bounded from the suite slot they hold, a run
waiting for one is not killed at the 20-minute bound, one that waits an hour is ended as no failure and its file
dropped so it starts again; and a run by hand of four workers or more is a suite."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import (
    _REAL_CACHE,
    SUITE_WORKERS,
    _suite_slot_module,
    _take_suite_slot,
    _workers,
    assert_unlisted_in_real_seat,
)

from sessionorc import promote


@pytest.fixture
def slots(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    d = tmp_path / "suites"
    d.mkdir()
    monkeypatch.setenv("CADENCE_SUITE_DIR", str(d))
    procs: list[subprocess.Popen] = []

    def run() -> dict:
        """A going run of this home's, as `_spawn_precheck` writes its file."""
        p = subprocess.Popen(["sleep", "60"], start_new_session=True)
        procs.append(p)
        promote._procs[p.pid] = p
        f = {"sha": "a" * 40, "pid": p.pid, "started": promote.proc_start(p.pid), "sid": f"home:r:x:{p.pid}"}
        return f

    def record(name: str, f: dict, since: float) -> None:
        """A slot or wait file naming `f`'s sid, written by a live process (this one)."""
        me = {"pid": os.getpid(), "start": promote.proc_start(os.getpid())}
        (d / name).write_text(json.dumps({**me, "sid": f["sid"], "repo": "r", "what": "main", "since": since}))

    yield {"dir": d, "run": run, "record": record}
    for p in procs:
        with suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        with suppress(Exception):
            p.wait(timeout=5)
        promote._procs.pop(p.pid, None)


NOW = datetime.now(UTC)


def _at(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat()


@pytest.mark.parametrize("file", ["slot-0", "worker-builder1-0"])
def test_a_run_holding_a_slot_is_bounded_from_the_slots_since_not_its_start(slots, file):
    f = {**slots["run"](), "at": _at(30)}
    slots["record"](file, f, (NOW - timedelta(minutes=5)).timestamp())
    kind, age = promote.bound_state(f, NOW)
    assert kind == "held" and 290 <= age <= 310
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    assert promote._past_bound("/nonexistent", "r", "precheck", f, NOW) is f
    assert promote._going(f) and "why" not in f


def test_a_run_waiting_25_minutes_is_not_killed(slots):
    f = {**slots["run"](), "at": _at(25)}
    slots["record"]("wait-1", f, (NOW - timedelta(minutes=25)).timestamp())
    assert promote.bound_state(f, NOW)[0] == "waiting"
    assert promote._past_bound("/nonexistent", "r", "precheck", f, NOW) is f and promote._going(f)


def test_a_run_waiting_an_hour_is_ended_as_no_failure_and_its_file_dropped(slots, monkeypatch):
    monkeypatch.setattr(promote, "PRECHECK_GRACE", 0.2)
    monkeypatch.setattr(promote, "drop_precheck_tree", lambda *a, **k: None)
    f = {**slots["run"](), "at": _at(61)}
    slots["record"]("wait-1", f, (NOW - timedelta(minutes=61)).timestamp())
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    assert promote._past_bound("/nonexistent", "r", "precheck", f, NOW) is None
    assert not promote._going(f) and promote.precheck_run("r") is None


def test_a_run_with_no_slot_or_wait_is_bounded_from_its_start_as_before(slots, monkeypatch):
    monkeypatch.setattr(promote, "PRECHECK_GRACE", 0.2)
    monkeypatch.setattr(promote, "drop_precheck_tree", lambda *a, **k: None)
    f = {**slots["run"](), "at": _at(21)}
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    assert promote.bound_state(f, NOW)[0] == "plain"
    kept = promote._past_bound("/nonexistent", "r", "precheck", f, NOW)
    assert kept["why"] == "killed at the 20-minute bound" and promote.precheck_run("r")["why"] == kept["why"]


def test_a_dead_holders_slot_file_is_not_read_as_the_runs(slots):
    f = {**slots["run"](), "at": _at(30)}
    (slots["dir"] / "slot-0").write_text(json.dumps({"pid": 999999, "start": 1, "sid": f["sid"], "since": 0}))
    assert promote.bound_state(f, NOW)[0] == "plain"


@pytest.mark.parametrize(("n", "suite"), [(8, True), (4, True), (3, False), (None, False), ("auto", True)])
def test_a_run_of_four_workers_or_more_is_a_suite(n, suite, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 8)

    class Opt:
        numprocesses = n

    class Cfg:
        option = Opt

    assert (_workers(Cfg) >= SUITE_WORKERS) is suite


def test_what_a_run_starts_gets_a_slot_directory_of_its_own():
    real = os.path.join(os.environ["SHIFTLEAD_TEST_REAL_HOME"], ".cache", "agent-cadence", "suites")
    d = os.environ["CADENCE_SUITE_DIR"]
    assert d.endswith("suites") and os.path.normpath(d) != os.path.normpath(real)


def test_a_killed_runs_tree_is_dropped_from_the_precheck_dir(tmp_path, monkeypatch):
    """TD-2626: since agent-cadence's TD-306 the precheck makes its tree in `CADENCE_PRECHECK_DIR`, else
    `/var/tmp/agent-cadence-<uid>`; the home's kill cleanup finds it there, and still under the temp root."""
    repo, pre, tmp = tmp_path / "repo", tmp_path / "pre", tmp_path / "tmp"
    pre.mkdir()
    tmp.mkdir()
    monkeypatch.setenv("CADENCE_PRECHECK_DIR", str(pre))
    monkeypatch.setattr(promote.tempfile, "tempdir", str(tmp))
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo)]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*g, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    sha = subprocess.run([*g, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    trees = []
    for base in (pre, tmp):
        head = base / f"precheck-{sha[:7]}-abc" / "head"
        subprocess.run([*g, "worktree", "add", "-q", "--detach", str(head), sha], check=True)
        trees.append(head.parent)
    (pre / f"precheck-{sha[:7]}-empty").mkdir()
    keep = pre / "precheck-5-other" / "head"
    keep.mkdir(parents=True)
    assert promote.precheck_roots() == [pre, tmp]
    promote.drop_precheck_tree(repo, sha)
    assert not any(t.exists() for t in trees) and not (pre / f"precheck-{sha[:7]}-empty").exists() and keep.exists()
    listed = subprocess.run([*g, "worktree", "list"], capture_output=True, text=True).stdout
    assert "precheck-" not in listed


@pytest.mark.parametrize("miss", ["commit", "root", "prefix", "head"])
def test_a_killed_runs_cleanup_leaves_a_worktree_that_misses_on_one_condition(miss, tmp_path, monkeypatch):
    """TD-2806, design §6 *The precheck on main*: only the worktree at the killed run's commit whose path is
    `<precheck root>/<prefix>*/head` is removed. One that misses on exactly one of those (another commit, a root
    that is not a precheck root, another prefix, a last part other than `head`) is another run's, a session's own
    among them, and stays, while the one that matches on all of them beside it goes."""
    repo, pre, tmp, elsewhere = (tmp_path / n for n in ("repo", "pre", "tmp", "elsewhere"))
    for d in (pre, tmp, elsewhere):
        d.mkdir()
    monkeypatch.setenv("CADENCE_PRECHECK_DIR", str(pre))
    monkeypatch.setattr(promote.tempfile, "tempdir", str(tmp))
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo)]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*g, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    other = subprocess.run([*g, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run([*g, "commit", "-q", "--allow-empty", "-m", "y"], check=True)
    sha = subprocess.run([*g, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    prefix = f"precheck-{sha[:7]}-"
    gone = pre / f"{prefix}match" / "head"
    kept, at = {
        "commit": (pre / f"{prefix}miss" / "head", other),
        "root": (elsewhere / f"{prefix}miss" / "head", sha),
        "prefix": (pre / f"precheck-{other[:7]}-miss" / "head", sha),
        "head": (pre / f"{prefix}miss" / "tree", sha),
    }[miss]
    for path, commit in ((gone, sha), (kept, at)):
        subprocess.run([*g, "worktree", "add", "-q", "--detach", str(path), commit], check=True)
    promote.drop_precheck_tree(repo, sha)
    listed = subprocess.run([*g, "worktree", "list", "--porcelain"], capture_output=True, text=True).stdout
    assert not gone.parent.exists() and f"worktree {gone}\n" not in listed
    assert (kept / ".git").exists() and f"worktree {kept}\n" in listed


def _main_reading(**kw) -> dict:
    return {"main": "a" * 40, "live": "b" * 40, "tree": None, "precheck": "absent", "checks": "unknown", **kw}


def test_a_main_run_waiting_for_a_slot_reads_so_in_place_of_prechecking(slots):
    f = {**slots["run"](), "at": _at(5)}
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    r = _main_reading(auto=True)
    promote.precheck_on_main("/nonexistent", "r", r, NOW)
    assert (r["checks"], r["checks_why"], r["suite_wait"]) == ("pending", "prechecking aaaaaaa", False)
    slots["record"]("wait-1", f, NOW.timestamp())
    r = _main_reading(auto=True)
    promote.precheck_on_main("/nonexistent", "r", r, NOW)
    assert (r["checks"], r["checks_why"], r["suite_wait"]) == ("pending", "main waits for a suite slot", True)
    r["acts"] = promote.acts(r, NOW)
    assert promote.acts_words(r["acts"]) == "main waits for a suite slot — promotes when green"


def test_a_main_run_waiting_for_a_slot_past_two_hours_is_a_standing_wait_told(slots, monkeypatch):
    """The run waits, is ended at the hour and started again, waits again: one wait throughout, and once it
    has stood `PROMOTE_STALE` the readings' pass tells it once, naming the slot."""
    monkeypatch.setattr(promote, "PRECHECK_GRACE", 0.2)
    monkeypatch.setattr(promote, "drop_precheck_tree", lambda *a, **k: None)
    t0 = NOW - timedelta(minutes=125)
    clock = {"now": t0}

    def started(at: datetime) -> dict:
        f = {**slots["run"](), "at": at.isoformat()}
        promote._write(promote.repo_dir("r") / "precheck.json", f)
        slots["record"](f"wait-{f['pid']}", f, at.timestamp())  # it waits for a slot at once
        return f

    monkeypatch.setattr(promote, "start_precheck", lambda root, repo, sha: (started(clock["now"]), None))
    started(t0)
    told = []
    for minutes in (0, 30, 61, 90, 122, 123):
        clock["now"] = t0 + timedelta(minutes=minutes)
        r = _main_reading(auto=True)
        promote.precheck_on_main("/nonexistent", "r", r, clock["now"])
        assert (r["checks"], r["checks_why"]) == ("pending", "main waits for a suite slot"), minutes
        if text := promote._tell_stale("r", r, clock["now"]):
            told.append((minutes, text))
    why = "checks on main are pending: main waits for a suite slot"
    assert told == [(122, f"auto promote of `r` has waited 2h 2m — {why}")]
    assert promote.stale_words(r["stale"], clock["now"]).endswith(f"— {why}")


def test_a_main_run_waiting_for_a_slot_while_main_moves_is_told_with_its_reason(slots, monkeypatch):
    """Merges land while main's run waits for a slot, so the run's commit is soon not main's head: the reading still
    says the slot (not *no cadence/precheck*), through the hour's restart on the new head, and the wait is told once,
    naming the slot (review of #5327)."""
    monkeypatch.setattr(promote, "PRECHECK_GRACE", 0.2)
    monkeypatch.setattr(promote, "drop_precheck_tree", lambda *a, **k: None)
    t0 = NOW - timedelta(minutes=125)
    clock = {"now": t0}

    def started(at: datetime, sha: str) -> dict:
        f = {**slots["run"](), "sha": sha, "at": at.isoformat()}
        promote._write(promote.repo_dir("r") / "precheck.json", f)
        slots["record"](f"wait-{f['pid']}", f, at.timestamp())  # it waits for a slot at once
        return f

    monkeypatch.setattr(promote, "start_precheck", lambda root, repo, sha: (started(clock["now"], sha), None))
    started(t0, "a" * 40)
    told = []
    for i, minutes in enumerate((0, 30, 61, 62, 90, 122, 123)):
        clock["now"] = t0 + timedelta(minutes=minutes)
        r = _main_reading(auto=True, main="0123456789abcdef"[i + 1] * 40)  # main moves on every pass
        promote.precheck_on_main("/nonexistent", "r", r, clock["now"])
        assert (r["checks"], r["checks_why"], r["suite_wait"]) == ("pending", "main waits for a suite slot", True), (
            minutes
        )
        r["acts"] = promote.acts(r, clock["now"])
        assert promote.acts_words(r["acts"]) == "main waits for a suite slot — promotes when green", minutes
        if text := promote._tell_stale("r", r, clock["now"]):
            told.append((minutes, text))
    why = "checks on main are pending: main waits for a suite slot"
    assert told == [(122, f"auto promote of `r` has waited 2h 2m — {why}")]


def test_a_main_run_on_an_older_commit_that_runs_keeps_the_one_at_a_time_reading(slots):
    f = {**slots["run"](), "at": _at(5)}
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    slots["record"]("slot-0", f, NOW.timestamp())
    r = _main_reading(auto=True, main="c" * 40, checks_why="no cadence/precheck on ccccccc")
    promote.precheck_on_main("/nonexistent", "r", r, NOW)
    assert (r["checks"], r["checks_why"], r["suite_wait"], r["prechecking"]) == (
        "unknown",
        "no cadence/precheck on ccccccc",
        False,
        None,
    )


# conftest's own take (TD-2590's *Done when*: a run by hand and a precheck share the slots, the suite inside a precheck
# takes no second one), driven against a temp slot directory. `_suite_slot_module` reads the pinned tree through
# `XDG_CACHE_HOME`, which a test keeps pointing at the real cache: the module is copied from there into a temp one.

REPO = Path(__file__).parent.parent


@pytest.fixture
def slot_tree(tmp_path, monkeypatch):
    """A temp cache holding the pinned tree's `suite_slot.py`, a temp slot directory, and no holder around the run."""
    import tomllib

    ref = tomllib.loads((REPO / "docs" / "cadence.toml").read_text())["agent-cadence"]["ref"]
    rel = Path("agent-cadence", "trees", ref, "files", "scripts", "suite_slot.py")
    real = Path(_REAL_CACHE) / rel
    if not real.is_file():
        pytest.skip("agent-cadence's pinned tree is not in this machine's cache")
    cache = tmp_path / "cache"
    (cache / rel).parent.mkdir(parents=True)
    shutil.copy(real, cache / rel)
    d = tmp_path / "suites"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setenv("CADENCE_SUITE_DIR", str(d))
    monkeypatch.delenv("CADENCE_SUITE_SLOT", raising=False)
    monkeypatch.delenv("CADENCE_SUITE_UNATTENDED", raising=False)  # a run by hand, as a person's own shell has it
    (d).mkdir()
    (d / "limit").write_text("2")
    return {"dir": d, "cache": cache, "mod": _suite_slot_module()}


def _config(n):
    class Opt:
        numprocesses = n

    class Plugins:
        @staticmethod
        def get_plugin(name):
            return None

    class Cfg:
        option = Opt
        pluginmanager = Plugins

    return Cfg()


def test_conftest_reads_the_pinned_trees_suite_slot_through_the_cache(slot_tree):
    assert slot_tree["mod"] is not None
    assert Path(slot_tree["mod"].__file__).is_relative_to(slot_tree["cache"])
    assert slot_tree["mod"].slot_dir() == slot_tree["dir"]


def test_a_run_by_hand_of_four_workers_takes_a_slot_where_a_precheck_would(slot_tree):
    cfg = _config(4)
    _take_suite_slot(cfg)
    try:
        assert cfg._suite_slot.n == 0 and cfg._suite_slot.path == slot_tree["dir"] / "slot-0"
        rec = json.loads((slot_tree["dir"] / "slot-0").read_text())
        assert (rec["pid"], rec["what"], rec["repo"]) == (os.getpid(), "by hand", "shiftlead")
        assert [h["pid"] for h in slot_tree["mod"].holders(slot_tree["dir"])] == [os.getpid()]
    finally:
        cfg._suite_slot.release()


# TD-3751 (design §6 *Suites at once*): a real run of four workers, its conftest the repo's own hooks, leaves one line
_RUN_CONFTEST = """
import importlib.util, os, sys
sys.path.insert(0, {tests!r})
spec = importlib.util.spec_from_file_location("_repo_conftest", os.path.join({tests!r}, "conftest.py"))
repo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repo)
pytest_keyboard_interrupt = repo.pytest_keyboard_interrupt
pytest_sessionfinish = repo.pytest_sessionfinish
pytest_unconfigure = repo.pytest_unconfigure

def pytest_sessionstart(session):
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        repo._take_suite_slot(session.config)
        {after}
"""


def _real_run(tmp_path, slot_tree, body, *args, after="pass"):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "conftest.py").write_text(_RUN_CONFTEST.format(tests=str(REPO / "tests"), after=after))
    (proj / "test_it.py").write_text(body)
    (proj / "pytest.ini").write_text("[pytest]\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    cmd = [sys.executable, "-m", "pytest", "-q", "-n", "4", "-p", "no:cacheprovider", "--basetemp", str(proj / "bt")]
    done = subprocess.run([*cmd, *args], cwd=proj, env=env, capture_output=True, text=True, timeout=120)
    use = slot_tree["dir"] / "use.jsonl"
    lines = [json.loads(x) for x in use.read_text().splitlines()] if use.exists() else []
    return done, lines


@pytest.mark.parametrize(
    "body, args, code, how",
    [
        ("def test_it():\n    pass\n", (), 0, "passed"),
        ("def test_it():\n    assert False\n", (), 1, "failed"),
        ("def test_it():\n    assert False\n", ("-x",), 2, "failed"),
        ("def test_it():\n    raise KeyboardInterrupt\n", (), 2, "stopped"),
        ("import no_such_module\n", (), 1, "failed"),
    ],
    ids=["pass", "failure", "failure under -x", "keyboard interrupt", "collection error"],
)
def test_a_real_run_leaves_one_line_saying_how_it_ended(tmp_path, slot_tree, body, args, code, how):
    done, lines = _real_run(tmp_path, slot_tree, body, *args)
    assert done.returncode == code, done.stdout + done.stderr
    assert [(x["what"], x["ended"]) for x in lines] == [("by hand", how)]


def test_a_run_whose_slot_has_no_ended_ends_as_it_did(tmp_path, slot_tree):
    """An older pin's slot has no `ended()`; nothing is said of it and the run's exit status is its own."""
    after = "session.config._suite_slot = object()"
    done, _ = _real_run(tmp_path, slot_tree, "def test_it():\n    pass\n", after=after)
    assert done.returncode == 0 and "not recorded" not in done.stderr, done.stdout + done.stderr


def test_a_run_by_hand_is_a_persons_and_one_in_an_unattended_session_is_marked(slot_tree, monkeypatch):
    """TD-3477 (§6 *Suites at once*): the controller's take is marked by the environment it inherits — unmarked in a
    person's shell, `unattended` under an unattended session's `CADENCE_SUITE_UNATTENDED=1`, so it waits behind a
    person's run for a slot."""
    for value, want in ((None, False), ("0", False), ("1", True)):
        if value is None:
            monkeypatch.delenv("CADENCE_SUITE_UNATTENDED", raising=False)
        else:
            monkeypatch.setenv("CADENCE_SUITE_UNATTENDED", value)
        cfg = _config(4)
        _take_suite_slot(cfg)
        try:
            rec = json.loads((slot_tree["dir"] / "slot-0").read_text())
            assert rec["unattended"] is want, value
        finally:
            cfg._suite_slot.release()


def test_the_homes_precheck_runs_marked_unattended_under_its_own_sid(tmp_path, monkeypatch):
    """TD-3477 (§6 *Suites at once*): nobody waits on the home's precheck (on main, or a sync PR's), so it starts with
    `CADENCE_SUITE_UNATTENDED=1` beside its `CADENCE_SUITE_SID`, whatever the host agent's own environment holds."""
    from sessionorc import cadence

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CADENCE_SUITE_UNATTENDED", "0")
    for start, args, base in (
        (promote.start_precheck, ("a" * 40,), {}),
        (promote.start_precheck_pr, (7, "b" * 40), {"KEPT": "yes"}),
    ):
        out = tmp_path / f"{start.__name__}.txt"
        argv = ["bash", "-c", f'echo "$CADENCE_SUITE_UNATTENDED $CADENCE_SUITE_SID ${{KEPT:-}}" > {out}']
        monkeypatch.setattr(cadence, "precheck_script", lambda root, a=argv, e=base: ((a, e or None), None))
        f, why = start(tmp_path, "repo", *args)
        assert why is None
        promote._procs.pop(f["pid"]).wait(timeout=10)
        unattended, sid, *kept = out.read_text().split()
        assert (unattended, sid) == ("1", f["sid"]) and kept == (["yes"] if base else [])


def test_the_docs_only_precheck_takes_a_slot_as_the_whole_one_does():
    """TD-3477 (§6 *Suites at once*): this repo's `[precheck-paths]` command runs `pdm run test-docs`, so the repo sets
    agent-cadence's `precheck-paths-suite` on (TD-328), a top-level key: unset, that command would take no slot."""
    import tomllib

    cfg = tomllib.loads((REPO / "docs" / "cadence.toml").read_text())
    assert cfg["precheck-paths-suite"] == "on"
    assert all("pdm run test-docs" in cmd for cmd in cfg["precheck-paths"].values())


def test_a_run_of_three_workers_takes_no_slot(slot_tree):
    cfg = _config(3)
    _take_suite_slot(cfg)
    assert not hasattr(cfg, "_suite_slot")
    assert not list(slot_tree["dir"].glob("slot-*"))


def test_a_run_inside_a_live_holders_slot_takes_none(slot_tree, monkeypatch):
    """The precheck holds slot 0 and exports `CADENCE_SUITE_SLOT`; the suite it runs takes no second slot, though one
    is free."""
    holder = slot_tree["mod"].take("PR 1", repo="shiftlead", say=lambda _: None)
    try:
        monkeypatch.setenv(*next(iter(holder.env().items())))
        cfg = _config(8)
        _take_suite_slot(cfg)
        assert not hasattr(cfg, "_suite_slot")
        assert not (slot_tree["dir"] / "slot-1").exists()
        assert [h["what"] for h in slot_tree["mod"].holders(slot_tree["dir"])] == ["PR 1"]
    finally:
        holder.release()


def test_a_run_naming_a_slot_its_holder_no_longer_holds_takes_its_own(slot_tree, monkeypatch):
    holder = slot_tree["mod"].take("PR 1", repo="shiftlead", say=lambda _: None)
    env = holder.env()
    holder.release()
    monkeypatch.setenv(*next(iter(env.items())))
    cfg = _config(4)
    _take_suite_slot(cfg)
    try:
        assert cfg._suite_slot.n == 0
    finally:
        cfg._suite_slot.release()


def test_a_run_by_hand_takes_its_slot_at_session_start_before_its_children_get_their_own(slot_tree, bare):
    """The call in `pytest_sessionstart` itself: a run of four workers, started as a person would, leaves its record in
    the slot directory it was given, and the test it runs sees a slot directory of its own."""
    pytest.importorskip("xdist")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "CADENCE_SUITE_SLOT"))}
    env |= {"CADENCE_SUITE_DIR": str(slot_tree["dir"]), "XDG_CACHE_HOME": str(slot_tree["cache"])}
    node = "tests/test_suite_slots.py::test_what_a_run_starts_gets_a_slot_directory_of_its_own"
    r = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-n",
            "4",
            "-p",
            "no:cacheprovider",
            "--basetemp",
            str(bare / "bt"),
            node,
        ],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    assert_unlisted_in_real_seat(bare / "bt")
    rec = json.loads((slot_tree["dir"] / "slot-0").read_text())  # the holder ended without a release: its record stays
    assert (rec["what"], rec["repo"]) == ("by hand", "shiftlead") and rec["pid"] != os.getpid()
    assert not (slot_tree["dir"] / "slot-1").exists()
