"""Shared fixtures. Read tests/README.md before adding a fixture that touches tmux or a socket.

Two agents are on offer:

- `agent`: an in-process `HostAgent` on this test's event loop. For `async def` tests that talk
  to it through `LocalClient`. Cheap, one per test.
- `subprocess_agent`: a separate process (`tests/_agent_child.py`), module-scoped. For plain
  `def` tests that go through `call_sync` / `cli.main` / the sync FastAPI `TestClient`: those
  call `asyncio.run`, which hangs against the in-process fixture because a sync test body never
  pumps that fixture's loop.
- `own_subprocess_agent`: the same child for one test alone, on a home nothing else writes. For a
  test that asserts a number counted over the whole home.

All three use a private tmux server (`-L ao-test-<uuid>`), a temp `SHIFTLEAD_HOME` and a temp
`CLAUDE_CONFIG_DIR` (the default profile's registry; the occupancy check would otherwise see this
machine's live Claude sessions, TD-010 a), never the
user's. `subprocess_agent` sets the env in the test process too: the UI under `TestClient` runs
here and reads `paths.socket_path()` and `SHIFTLEAD_TMUX_SOCKET` from `os.environ` at call time.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import glob
import itertools
import json
import os
import pwd
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import weakref
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NamedTuple

import _install_check
import pytest
from _pytest.faulthandler import fault_handler_stderr_fd_key

# Before either package is imported, so a name only the branch has reads as the wrong install, never as an ImportError
# (TD-3377). An xdist worker runs in its controller's environment, which has passed.
if not os.environ.get("PYTEST_XDIST_WORKER") and (
    _foreign := _install_check.foreign(Path(__file__).resolve().parent.parent, sys.prefix)
):
    print(f"ERROR: {_foreign}", file=sys.__stderr__, flush=True)
    raise SystemExit(int(pytest.ExitCode.USAGE_ERROR))

import _homes  # after the check above: it imports `sessionorc`
from _hang_dump import pytest_runtest_setup  # noqa: F401 — a hook: the dump follows a test's time limit
from _stubs import AgentShellStub, ComposerStub, HookFedStub, refuse_home_binaries

from sessionorc import ledgerreader, paths, person_words, queuereader, scratch
from sessionorc.agent import HostAgent
from sessionorc.tmux import Tmux

HERE = Path(__file__).parent


@pytest.fixture(autouse=True)
def _agentshell(monkeypatch: pytest.MonkeyPatch) -> None:
    """`agentshell` (tests/_stubs.py) beside the built-ins for every test: a shell that counts as an
    agent, for a test that drives an agent's path through a bash pane (design §4.3, TD-665)."""
    from sessionorc import adapters

    adapters.load_all()
    monkeypatch.setitem(adapters._REGISTRY, AgentShellStub.name, AgentShellStub())


@pytest.fixture(autouse=True)
def _no_node_holds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts with the home's memory of a node's refusals empty (`teamstore.NODE_HOLDS`, TD-2582), as a
    restart of the home does: a hold one test leaves never holds back another's launch."""
    from sessionorc import teamstore

    monkeypatch.setattr(teamstore, "NODE_HOLDS", teamstore.NodeHolds())


@pytest.fixture(autouse=True)
def _no_kept_home_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Design §4.4 *A home call's module is found once*: the modules a process keeps would answer past a test's own
    `entry_points`. Every test starts with none kept and leaves none."""
    from sessionorc import agent_stage

    monkeypatch.setattr(agent_stage, "_found", {})


@pytest.fixture(autouse=True)
def _no_kept_real_paths() -> None:
    """Design §4.4 *Where a path really is, is kept for a minute*: what the process keeps of one test's links would
    answer for the next's. Every test starts with no path kept."""
    paths.forget_real()


@pytest.fixture(autouse=True)
def _no_known_prefixes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Design §4.4 *An entry's id carries its repo's short name*: what a process learned of repos (`entryid.learn`)
    says how a page writes an id. Every test starts knowing none, so no test's repos change another's pages."""
    from sessionorc import entryid

    for name, empty in (("_REPO_PREFIXES", {}), ("_REPO_IDS", {}), ("_SPELLED", {}), ("_SEEN", set())):
        monkeypatch.setattr(entryid, name, empty)


@pytest.fixture(autouse=True)
def _no_tmp_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    """Design §4.6 *A lasting record of full spells* (TD-3854): the machine's `/tmp` is watched as a pool where it lies
    on another file system than the scratch roots, which depends on where the run's `TMPDIR` is. A test watches none
    unless it sets `scratch.TMP_ROOT` itself."""
    monkeypatch.setattr(scratch, "TMP_ROOT", "")


@pytest.fixture(autouse=True)
def _identity_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Design §4.8a *Tests*: the suite drives the socket from the pytest process — under no pane —
    and passes `caller=<id>` to stand for a session, which is exactly what the rule table calls a
    forgery. So an agent built here with no mode of its own runs `off`; the classification is
    tested directly (tests/test_identity.py), and `enforce` against real panes there too."""
    from sessionorc import identity

    monkeypatch.setattr(identity, "DEFAULT_MODE", "off")


@pytest.fixture(autouse=True)
def _no_real_repos_registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A host with no `repos_registry:` of its own imports agent-cadence's machine roster in the
    person's home only on the default home (TD-298, TD-590: every home reads its own `repos.txt`, which
    `hosts.default_repos_registry()` names) — and from TD-069 step 3 the Inbox runs the board reader
    over every repo on it. A test never reads the person's roster, even one that points
    `SHIFTLEAD_HOME` at the default: it gets an empty one unless it writes its own."""
    from sessionorc import hosts

    monkeypatch.setattr(hosts, "AGENT_CADENCE_ROSTER", str(tmp_path / "no-roster" / "repos.txt"))


@pytest.fixture(autouse=True)
def _no_real_cutshort_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    """The home's pass over what cut-short writes left at the forge (TD-3205) asks `gh` and origin of every
    registered root at its first tick. A test never runs it: it reads nothing, and a test of the pass itself puts
    back `cutshort.SWEEP` from `cutshort.sweep`, the real function."""
    from sessionorc import cutshort

    monkeypatch.setattr(cutshort, "SWEEP", lambda *a, **k: [])
    monkeypatch.setattr(cutshort, "LOOK", lambda *a, **k: set())


@pytest.fixture(autouse=True)
def _queue_read_in_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """No agent of a test starts the Queue's reader child (design §4.4 *The pass runs in a process of its own*,
    TD-4314): each derives in the test's own process; `tests/test_queue_reader.py` holds the child."""
    monkeypatch.setattr("sessionorc.queuereader.READER", queuereader.LocalReader)


@pytest.fixture(autouse=True)
def _ledgers_read_in_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nor the ledgers' reader child (§4.4 *A ledger is read in a process of its own*, TD-4629);
    `tests/test_ledger_reader.py` holds it."""
    monkeypatch.setattr("sessionorc.ledgerreader.READER", ledgerreader.LocalReader)


@pytest.fixture(autouse=True)
def _no_real_gate_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    """The event runner (TD-1376) sweeps every registered root once a day in process (`gatesweep.sweep`),
    which runs the pinned checks, asks the forge and opens PRs. A test never runs it: every root reads as not
    sweepable, and a test of the sweep itself puts back `gatesweep.ELIGIBLE` / `gatesweep.SWEEP`, the real functions."""
    from sessionorc import gatesweep

    monkeypatch.setattr(gatesweep, "eligible", lambda root: (False, "tests run no gate sweep"))
    monkeypatch.setattr(gatesweep, "sweep", lambda *a, **k: (None, "tests run no gate sweep"))


@pytest.fixture(autouse=True)
def _rows_kept_only_when_marked(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Design §4.4 *The rows a page draws* (TD-3192): the UI keeps the ledger's and the boards' rows, built in the
    background on its own RPCs. A test of something else counts the RPCs a page makes and reads its rows as the
    page derives them — the same functions the build runs — so the keeper runs only in a test marked `keeps_rows`."""
    from shiftlead.ui import rows

    if request.node.get_closest_marker("keeps_rows") is None:
        monkeypatch.setattr(rows, "KEEP", False)


@pytest.fixture(autouse=True)
def _person_text_off_unless_marked(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Design §4.10 *Text a person reads is checked at its writer* (TD-1846): the home refuses an `ask` or `steer`
    to the person that fails the check. A test of something else sends the person whatever text it needs to drive
    its road, so the check runs only in a test marked `person_text`, which tests the check itself."""
    from sessionorc import mail

    if request.node.get_closest_marker("person_text") is None:
        monkeypatch.setattr(mail, "PERSON_TEXT_CHECK", False)


@pytest.fixture(autouse=True)
def _no_start_tools_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host agent reads this host's tools when it starts (design §4.2b, TD-1973): every tool's real `--version`,
    a node process each for some. The suite starts hundreds of host agents, so a test makes none of those reads; a
    test of the start's read sets `tools.READ_AT_START` back (a child agent: `AO_TEST_TOOLS_AT_START=1`, TD-2002)."""
    from sessionorc import tools

    monkeypatch.setattr(tools, "READ_AT_START", False)


@pytest.fixture(autouse=True)
def _no_extras_unless_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """A team with no `max` key is on td-max's default ceilings (§4.9 *Scaling with the work*, TD-1545), so
    every Start would write two held extras per line and seat beside the sessions a test counts. A test
    writes none: a test of the extras puts back `teams.EXTRAS`, the real function."""
    from shiftlead import teams

    monkeypatch.setattr(teams, "_extras", lambda *a, **k: [])


CHILD = HERE / "_agent_child.py"


def _old_shape(request: pytest.FixtureRequest) -> bool:
    """Did this test (or, for a module's fixture, its module) ask for a home of the first shape by name?"""
    return request.node.get_closest_marker("first_shape") is not None


@pytest.fixture(autouse=True)
def _switched_by_default(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, _never_this_machines_home: Path
) -> Iterator[None]:
    """A test runs on a switched home unless it is marked `first_shape` (tests/README.md, TD-4747). What it seeds
    in the session's shared unit home is this test's alone."""
    if _old_shape(request):
        yield
        return
    _homes.switched_reading(monkeypatch.setattr)
    _homes.no_sorter_record(monkeypatch.setattr)
    home = _never_this_machines_home
    made = [home / name for name in (*_homes.SEEDED, "host.json") if not (home / name).exists()]
    _homes.seed_switched(home)
    yield
    for p in made:  # `os`, not `Path`: the test's own patch of a `Path` method may still stand
        with contextlib.suppress(FileNotFoundError):
            os.remove(p)


FAST_TICK = 0.3


# Which pytest process owns which private tmux server. The sweep below kills leaked servers, and a
# live server whose owner is still running belongs to a *concurrent* run — a reviewer's suite beside
# a worker's, two `pytest` processes in one loop — which must never be swept (TD-025). It lives beside
# the sockets, never under `$TMPDIR`: a precheck gives each run a `TMPDIR` of its own (TD-1052), and runs
# that could not see each other's owners would sweep each other's servers.
OWNERS = Path("/tmp") / f"ao-test-owners-{os.getuid()}"
# Inside each of a run's scratch roots, its pid: what says whose a root in a seat's directory is (design §4.6 *The
# pressure pass*, rule 1). The `OWNERS` files stay for the roots at the top of `/tmp`.
TEST_RUN_MARK = ".shiftlead-test-run"
# A run's scratch root is `ROOT_PREFIX` and tempfile's 8 characters: two, so it fits from a seat's `TMPDIR` under
# `/var/tmp` (TD-3858). `aoscr-` is the name a run from before that left behind, still swept.
ROOT_PREFIX = "ao"
ROOT_GLOBS = (ROOT_PREFIX + "?" * 8, "aoscr-*")
RUN_LIST = ".shiftlead-test-runs"  # in a seat's scratch: a hand-run suite's `--basetemp`, one file each


def private_socket_name() -> str:
    """A socket name for this process's own tmux server, recorded as owned by it."""
    name = f"ao-test-{uuid.uuid4().hex[:8]}"
    with contextlib.suppress(OSError):
        OWNERS.mkdir(exist_ok=True)
        (OWNERS / name).write_text(str(os.getpid()))
    return name


def _owner_alive(name: str) -> bool:
    """Is the pytest process that created this server still running? An unowned socket (a leak from
    a run that predates this bookkeeping) answers False, so it is still swept. A recycled pid can
    make a leaked server look owned; that costs one skipped sweep, and the next run whose glob finds
    it takes it — the cost of being wrong the other way is killing a live run's server."""
    try:
        pid = int((OWNERS / name).read_text().strip())
    except (OSError, ValueError):
        return False
    return pid != os.getpid() and Path(f"/proc/{pid}").exists()


def _owner_ended(name: str) -> bool:
    """Does this server's owner file name a process that has ended? Unlike `_owner_alive`, this run's own pid counts
    as running (its name may have no server yet), and a file that cannot be read says nothing: a concurrent run may be
    between creating it and writing its pid."""
    try:
        pid = int((OWNERS / name).read_text().strip())
    except (OSError, ValueError):
        return False
    return pid != os.getpid() and not Path(f"/proc/{pid}").exists()


def _forget_owner(name: str) -> None:
    with contextlib.suppress(OSError):
        (OWNERS / name).unlink()


# -- stale servers from a killed run ------------------------------------------------------------


def kill_private_server(tmux: Tmux) -> None:
    """`tmux kill-server` leaves the socket file behind; unlink it so the sweep below stays cheap."""
    tmux.kill_server()
    if tmux.socket_name:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(f"/tmp/tmux-{os.getuid()}/{tmux.socket_name}")
        _forget_owner(tmux.socket_name)


def sweep_stale_test_servers() -> None:
    """A killed pytest run leaves `ao-test-*` tmux servers behind (never the user's). Best effort:
    a live socket accepts a connection and gets kill-server; a dead socket file is unlinked.

    **A server another pytest process is still using is left alone** (TD-025). This sweep used to
    kill every live `ao-test-*` server it found, so a second suite starting six seconds into the
    first one destroyed the first one's tmux server mid-test: its panes vanished from `list-panes`,
    its records froze at `working` with an empty tail, and its next `send-keys` failed with
    `error connecting to /tmp/tmux-…`. That is the whole family of "seen once while a review ran
    the suite beside me" flakes, and it is why the ownership file exists.

    The owner is asked first, before the socket: a refused connect is no proof the server is dead —
    another worker's server between its bind and its listen, or too busy to accept under a loaded run,
    refuses too — and unlinking a live server's socket leaves it running with no way in, which is the
    same `error connecting` (TD-1050)."""
    for sock in glob.glob(f"/tmp/tmux-{os.getuid()}/ao-test-*"):
        name = os.path.basename(sock)
        if _owner_alive(name):
            continue  # a concurrent run is using it
        with socket.socket(socket.AF_UNIX) as s:
            try:
                s.connect(sock)
            except OSError:
                with contextlib.suppress(OSError):
                    os.unlink(sock)
                _forget_owner(name)
                continue
        subprocess.run(["tmux", "-S", sock, "kill-server"], capture_output=True, check=False)
        with contextlib.suppress(OSError):
            os.unlink(sock)
        _forget_owner(name)
    # `private_socket_name` writes the owner file before any server exists, so a test that never started one, or a
    # killed run, leaves a file the walk above never reaches (TD-2101). Only `ao-test-*`: a scratch root's owner is the
    # scratch sweep's.
    with contextlib.suppress(OSError):
        for owner in OWNERS.glob("ao-test-*"):
            if _owner_ended(owner.name) and not os.path.lexists(f"/tmp/tmux-{os.getuid()}/{owner.name}"):
                _forget_owner(owner.name)


def _rmtree_writable(path: str) -> None:
    """Remove a tree even where a test left a read-only directory in it (TD-2015): every directory in it, never
    through a link, is made writable and searchable first; what still cannot be removed is left."""
    if os.path.islink(path) or not os.path.isdir(path):
        return
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    for d, dirs, _files in os.walk(path):
        for n in dirs:
            p = os.path.join(d, n)
            if not os.path.islink(p):
                with contextlib.suppress(OSError):
                    os.chmod(p, 0o700)
    shutil.rmtree(path, ignore_errors=True)


def sweep_stale_scratch_roots(base: str = "/tmp", tmpdir: str | None = None) -> None:
    """A test run whose workers are killed, or whose session restarts mid-run, never reaches its scratch
    root's cleanup, so its directory used to stay in `/tmp` for good: 182 of them held about
    45,000 inodes of the shared tmpfs on 2026-11-19, which then refused every test's setup (TD-2015). The
    sweep removes the roots of runs that have ended — an owner file naming a pid no longer running — and
    leaves a live run's alone, as the tmux sweep does. A root no owner file names (one made before TD-2015)
    is never touched: whose it is cannot be read, so it is left for a person to clear.

    A root in a seat's directory (TD-2084) is read by the pid in its own `TEST_RUN_MARK`, in every seat's under
    `base`'s `shiftlead-<uid>/` and, where `tmpdir` is a seat's in another pool, under that one's too."""
    for root in [r for g in ROOT_GLOBS for r in glob.glob(os.path.join(base, g))]:
        name = os.path.basename(root)
        if not (OWNERS / name).exists() or _owner_alive(name):
            continue
        _rmtree_writable(root)
        _forget_owner(name)
    for holder in _seat_holders(base, tmpdir):
        with contextlib.suppress(OSError):  # one seat's directory going away mid-sweep never stops the others'
            for root in [r for g in ROOT_GLOBS for r in holder.glob("*/" + g)]:
                if _marked_run_ended(root):
                    _rmtree_writable(str(root))


def _seat_holders(base: str, tmpdir: str | None) -> list[Path]:
    """The `shiftlead-<uid>/` directories whose seats' scratch roots this run sweeps."""
    name = f"shiftlead-{os.getuid()}"
    holders = [Path(base) / name]
    if tmpdir and Path(tmpdir).parent.name == name and Path(tmpdir).parent not in holders:
        holders.append(Path(tmpdir).parent)
    return [h for h in holders if h.is_dir() and not h.is_symlink()]


def _marked_run_ended(root: Path) -> bool:
    """Does this root's mark name a pid no longer running? No mark, or one still being written, is a run starting."""
    if root.is_symlink() or root.parent.is_symlink():
        return False
    try:
        pid = int((root / TEST_RUN_MARK).read_text().strip())
    except (OSError, ValueError):
        return False
    return pid != os.getpid() and not _pid_running(pid)


def _scratch_parent(tmpdir: str | None) -> str:
    """Where this run's scratch root goes: `$TMPDIR` where the root made there fits `scratch.MAX_ROOT`, else `/tmp`
    (design §4.6 *Temporary space is a pool of its own*, TD-2084). The fit leaves room for `/s/r`, the root
    `test_scratch.py`'s tests make inside this one, which is held to the same bound."""
    from sessionorc.scratch import MAX_ROOT

    if tmpdir and os.path.isabs(tmpdir) and os.path.isdir(tmpdir) and os.access(tmpdir, os.W_OK | os.X_OK):
        parent = os.path.normpath(tmpdir)
        if len(os.fsencode(os.path.join(parent, ROOT_PREFIX + "x" * 8, "s", "r"))) <= MAX_ROOT:  # tempfile's are 8 long
            return parent
    return "/tmp"


def _pid_running(pid: int) -> bool:
    """Is `pid` running? A signal 0 sends nothing; a process of another user's (`PermissionError`) counts as alive."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OverflowError):
        return True  # another user's, or a lock no pid could write: never swept
    return True


def sweep_dead_pytest_runs(own: Path) -> None:
    """Remove each sibling `pytest-N` of this run's base temp whose `.lock` names a pid no longer running (TD-2028).

    pytest keeps one run (`tmp_path_retention_count = 1`, TD-1890), but a run that dies before its end — a
    precheck's timeout, a killed suite, the workers' deaths of TD-2012 — leaves its `.lock`, and pytest's own
    cleanup skips a locked directory until the lock is three days old, so each dead run held 27k–53k inodes of
    the shared `/tmp` for three days in every seat that ran it. A lock that is empty or unreadable is a run still
    starting (pytest creates the file, then writes its pid), so it counts as live, as does a directory with no
    lock (a finished run, pytest's own to keep or remove); `pytest-current`, a link, and this run's own are
    never touched. A recycled pid makes a dead run look live: that costs one skipped sweep.

    Where this run's base temp lies in a seat's scratch (`<root>/shiftlead-<uid>/<token>/pytest-of-<user>/`,
    design §4.6 *A session's scratch*), every seat's `pytest-of-<user>/` under that root is swept, not only this
    one's (TD-2032): a seat that runs no suite after its run died — an idle designer — otherwise kept 160k inodes
    of the shared `/tmp` for as long as it lived, since the host agent's disk sweep never removes a live record's
    scratch. A run outside a seat sweeps its own base temp's parent alone."""
    parent = own.parent
    if not own.name.startswith("pytest-") or not parent.name.startswith("pytest-of-"):
        return  # a --basetemp of the caller's own: not pytest's numbered runs
    for base in _run_parents(parent):
        with contextlib.suppress(OSError):  # one seat's scratch going away mid-sweep never stops the others'
            _sweep_dead_runs_in(base, own)


def _run_parents(parent: Path) -> list[Path]:
    """The `pytest-of-<user>/` directories to sweep: every seat's under this one's `shiftlead-<uid>/` root, where
    this run's lies in a seat's scratch, else this run's alone."""
    root = parent.parent.parent
    if root.name != f"shiftlead-{os.getuid()}" or root.is_symlink():
        return [parent]
    seats = [
        p for p in root.glob(f"*/{parent.name}") if p.is_dir() and not p.is_symlink() and not p.parent.is_symlink()
    ]
    return seats if parent in seats else [parent, *seats]


def _sweep_dead_runs_in(parent: Path, own: Path) -> None:
    for d in parent.glob("pytest-*"):
        if d == own or d.is_symlink() or not d.is_dir():
            continue
        try:
            pid = int((d / ".lock").read_text().strip())
        except (OSError, ValueError):
            continue  # no lock, or one still being written
        if pid != os.getpid() and not _pid_running(pid):
            _rmtree_writable(str(d))


def make_git_template(base: Path) -> Path:
    """A `git init` template with no sample hooks (TD-2098): an empty `hooks/` and an `info/` with an empty `exclude`,
    which is what a test that writes a hook or an exclude line expects to find."""
    template = base / "git-template"
    (template / "hooks").mkdir(parents=True, exist_ok=True)
    (template / "info").mkdir(exist_ok=True)
    (template / "info" / "exclude").touch()
    return template


def _seat_of(base: Path) -> Path | None:
    """The seat a resolved base temp lies strictly under, found from the path, not the environment (design §4.6 *A live
    seat's rebuildable copies*, part 2, TD-3010): `SHIFTLEAD_SCRATCH`, resolved, where set and holding it; else the base
    temp's nearest ancestor, never the base temp itself, whose parent is named `shiftlead-<uid>` and that holds an
    `owner.json`, the ancestor a real directory and `owner.json` a regular file, each of this uid by `lstat`. Only the
    base temp's own ancestors are read, nothing below them. None where no seat holds it."""
    seat = os.environ.get("SHIFTLEAD_SCRATCH")
    if seat:
        root = Path(seat).resolve()
        if root in base.parents:
            return root
    return _seat_by_path(base)


def _seat_by_path(base: Path) -> Path | None:
    """`_seat_of`'s second half: the base temp's nearest ancestor that is a seat by its path alone."""
    uid = os.getuid()
    for up in base.parents:
        if up.parent.name != f"shiftlead-{uid}":
            continue
        try:
            d, owner = os.lstat(up), os.lstat(up / "owner.json")
        except OSError:
            continue
        if stat.S_ISDIR(d.st_mode) and d.st_uid == uid and stat.S_ISREG(owner.st_mode) and owner.st_uid == uid:
            return up
    return None


def _mark_run(config: pytest.Config, base: Path) -> None:
    """Say whose this base temp is (design §4.6 *A live seat's rebuildable copies*, part 2): its pid in `TEST_RUN_MARK`
    and, for a caller's `--basetemp` strictly under a seat (`_seat_of`), one file in the seat's run list naming it, so
    the sweep finds it at any depth with no walk. Never for a suite run inside a test, and a failed write never fails
    the run. The caller is the controller alone."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    pid = os.getpid()
    try:
        (base / TEST_RUN_MARK).write_text(str(pid))
        if not config.option.basetemp:
            return
        root = _seat_of(base.resolve())
        if root is None:
            return
        runs = root / RUN_LIST
        runs.mkdir(mode=0o700, exist_ok=True)
        if runs.is_symlink():
            return
        listed = runs / f"{pid}-{time.time_ns()}"
        fd = os.open(listed, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w") as f:
                f.write(str(base))
        except (OSError, ValueError):  # a partial file names nothing, and no later run would remove it
            with contextlib.suppress(OSError):
                listed.unlink()
            raise
        config._run_list_file = listed
    except (OSError, ValueError, RuntimeError):  # RuntimeError: `resolve` on a symlink loop, before Python 3.13
        return


@pytest.fixture
def bare() -> Iterator[Path]:
    """A bare `/tmp` directory no seat holds, removed after (TD-3018): a session's `TMPDIR` is its seat, so a base
    temp under `tmp_path` would be found in it by `_seat_of`; a test whose base temp must lie in no seat, or in a fake
    seat of its own, makes it here."""
    with tempfile.TemporaryDirectory(prefix="bare-", dir="/tmp", ignore_cleanup_errors=True) as d:
        try:
            yield Path(d).resolve()
        finally:
            _rmtree_writable(d)


def assert_unlisted_in_real_seat(*bases: Path) -> None:
    """No file in the seat this run's `TMPDIR` lies in (by `_seat_of`'s rule), if any, names one of `bases` (TD-3018).
    Never the list's whole contents: a concurrent hand-run suite may change it."""
    tmpdir = os.environ.get("TMPDIR")
    seat = _seat_by_path(Path(tmpdir).resolve() / "x") if tmpdir else None
    if seat is None or not (seat / RUN_LIST).is_dir():
        return
    named = {str(b) for b in bases} | {str(Path(b).resolve()) for b in bases}
    for f in (seat / RUN_LIST).iterdir():
        with contextlib.suppress(OSError):
            assert f.read_text() not in named, f"{f} lists {f.read_text()} in the real seat"


OOM_SCORE_ADJ = 1000  # the most a process may ask: the OOM killer takes it before any session (design §6, TD-2625)


def raise_oom_score(path: str = "/proc/self/oom_score_adj") -> bool:
    """Ask the kernel's OOM killer to take this process first (design §6 *Suites at once*, *Who the killer takes*,
    TD-2625). Raising needs no privilege, and what the process starts inherits it. A write that fails (no `/proc`, a
    system without it) is ignored. True when the score was written."""
    try:
        with open(path, "w") as f:
            f.write(f"{OOM_SCORE_ADJ}\n")
    except OSError:
        return False
    return True


@pytest.hookimpl(tryfirst=True)  # in the controller before xdist starts its workers, and in each worker
def pytest_configure(config: pytest.Config) -> None:
    """A test run's processes go before a session when the sessions' unit fills (TD-2625): the controller and each
    xdist worker raise their own OOM score, whatever the run's size. Then, in the controller alone, a run whose
    installed `shiftlead` declares other entry points than `pyproject.toml` stops before any test, naming them and
    the cure (TD-3206)."""
    raise_oom_score()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        return
    stale = _install_check.drift(HERE.parent / "pyproject.toml", _install_check.installed_shiftlead(), sys.prefix)
    if stale:
        pytest.exit(stale, returncode=pytest.ExitCode.USAGE_ERROR)


SUITE_WORKERS = 4  # a run of this many workers or more is a suite (design §6 *Suites at once*, TD-2590)


def _workers(config: pytest.Config) -> int:
    n = getattr(config.option, "numprocesses", None)
    if isinstance(n, int):
        return n
    return (os.cpu_count() or 1) if n in ("auto", "logical") else 0


def _suite_slot_module():
    """agent-cadence's `suite_slot.py` from this checkout's pinned tree in the launcher's cache, or None: read from
    the files the launcher already made, never a fetch, so a run with no tree (CI, a fresh machine) goes uncounted."""
    import importlib.util
    import tomllib

    try:
        toml = (Path(__file__).parent.parent / "docs" / "cadence.toml").read_text()
        ref = tomllib.loads(toml)["agent-cadence"]["ref"]
    except (OSError, KeyError, ValueError):
        return None
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    path = Path(cache) / "agent-cadence" / "trees" / ref / "files" / "scripts" / "suite_slot.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_cadence_suite_slot", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _take_suite_slot(config: pytest.Config) -> None:
    """A run by hand of four workers or more takes one of the machine's suite slots before its workers start (design
    §6 *Suites at once*, TD-2590), waiting while all are held, and holds it until the run's process ends. A run inside
    a precheck takes none (its `CADENCE_SUITE_SLOT`). What the run starts gets a slot directory of its own, so a test
    that starts `precheck.py` never waits in the real line."""
    if _workers(config) < SUITE_WORKERS:
        return
    mod = _suite_slot_module()
    rep = config.pluginmanager.get_plugin("terminalreporter")

    def say(line: str) -> None:
        if rep is not None:
            rep.write_line(line)
        else:
            print(line, file=sys.stderr, flush=True)

    if mod is None:
        say("suite slot: agent-cadence's suite_slot.py is not in the pinned tree here — this run is uncounted")
    else:
        slot = mod.take("by hand", repo="shiftlead", say=say)
        if slot is not None:
            config._suite_slot = slot  # held, by its open file, until this process ends
            if slot.waited >= 1:
                say(f"suite slot: took slot {slot.n} after waiting {slot.waited:.0f}s")


# set where the run's interrupt is the keyboard's: pytest's exit status 2 is also a collection error's and, under
# xdist, a `-x` run's (the hook has no config to keep it on)
_keyboard_interrupted = False


def pytest_keyboard_interrupt(excinfo: pytest.ExceptionInfo) -> None:
    """Tell a keyboard's interrupt from pytest's own `Interrupted`, a subclass: this process's own, or a worker's."""
    global _keyboard_interrupted
    if excinfo.type is KeyboardInterrupt or "keyboard-interrupt" in str(excinfo.value):
        _keyboard_interrupted = True


def _end_suite_slot(config: pytest.Config) -> None:
    """Tell the run's suite slot, where it took one, how the run ended, so its usage line says so (design §6
    *Suites at once*): exit 0 *passed*, a keyboard interrupt *stopped*, anything else *failed*. The slot stays held,
    and nothing here changes the run's exit status."""
    slot = getattr(config, "_suite_slot", None)
    if slot is None or not hasattr(slot, "ended"):  # an older pin's slot has none
        return
    how = "passed" if getattr(config, "_suite_exit", None) == 0 else "failed"
    try:
        slot.ended("stopped" if _keyboard_interrupted else how)
    except Exception as e:  # noqa: BLE001 — the record never fails a run
        print(f"suite slot: how this run ended is not recorded ({e})", file=sys.stderr)


RUN_LOCK = ".test-run.lock"  # in the session's scratch (design §6 *A session runs one test run at a time*, TD-2871)
RUN_LOCK_POLL = 5.0  # seconds between looks while another run of the session holds it
RUN_LOCK_SAY_EVERY = 60.0  # a waiting line each minute
RUN_LOCK_ARGV = 200  # the holder's command line, cut to this many characters


def _proc_start(pid: int) -> int | None:
    """Field 22 of `/proc/<pid>/stat`, as the suite slots read it: with the pid it names one process."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def _in_live_holder() -> bool:
    """True when `CADENCE_SUITE_SLOT` names a live holder, read as the suite slot module reads it; without the
    module, its `<n>:<pid>:<start>` naming a live process."""
    v = os.environ.get("CADENCE_SUITE_SLOT", "")
    if not v:
        return False
    mod = _suite_slot_module()
    if mod is not None:
        return bool(mod.nested())
    try:
        _n, pid, start = v.split(":")
        return _proc_start(int(pid)) == int(start)
    except ValueError:
        return False


def _age(start: int) -> str:
    """How long ago a process of this field-22 start began, as `3m`."""
    try:
        up = float(Path("/proc/uptime").read_text().split()[0])
        secs = up - start / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return "?"
    return f"{int(max(0.0, secs) // 60)}m"


def _run_lock_holder(path: Path) -> str:
    """The holder named in the lock file, read without the lock, while its pid and start are a live process's."""
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
        pid, start = rec["pid"], rec["start"]
    except (OSError, ValueError, TypeError, KeyError):
        return "another run"
    if not (isinstance(pid, int) and isinstance(start, int) and _proc_start(pid) == start):
        return "another run"
    return f"pid {pid}, {_age(start)} ({rec.get('argv') or '?'})"


def _take_run_lock(config: pytest.Config, sleep: Callable[[float], None] = time.sleep) -> None:  # noqa: C901 — TD-3730
    """A session's test runs go one at a time, whatever their size (design §6 *Suites at once*, *A session runs one
    test run at a time*, TD-2871): a run as a session's (`SHIFTLEAD_SESSION` and `SHIFTLEAD_SCRATCH` set, not inside a
    test, not inside a live suite slot holder) takes an exclusive `flock` on the scratch's `.test-run.lock`, waiting
    while another run of the session holds it, and holds it by its open file until its process ends."""
    scratch = os.environ.get("SHIFTLEAD_SCRATCH")
    if not (os.environ.get("SHIFTLEAD_SESSION") and scratch) or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    if _in_live_holder():
        return
    rep = config.pluginmanager.get_plugin("terminalreporter")

    def say(line: str) -> None:
        if rep is not None:
            rep.write_line(line)
            rep.flush()  # a waiting line is read while the run waits, its output a file's or a pipe's
        else:
            print(line, file=sys.stderr, flush=True)

    path = Path(scratch) / RUN_LOCK
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as e:
        say(f"test run lock: cannot use {path} ({e}) — this run is uncounted")
        return
    t0 = time.monotonic()
    said = None
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                pass
            now = time.monotonic()
            if said is None or now - said >= RUN_LOCK_SAY_EVERY:
                said = now
                say(
                    f"waiting for this session's other test run: {_run_lock_holder(path)}, "
                    f"{int((now - t0) // 60)}m so far — a session runs one test run at a time"
                )
            sleep(RUN_LOCK_POLL)
        me = os.getpid()
        rec = {"pid": me, "start": _proc_start(me), "argv": " ".join(sys.argv)[:RUN_LOCK_ARGV]}
        os.ftruncate(fd, 0)
        os.pwrite(fd, json.dumps(rec).encode(), 0)
    except OSError as e:
        os.close(fd)
        say(f"test run lock: cannot lock {path} ({e}) — this run is uncounted")
        return
    config._run_lock_fd = fd  # held, by its open file, until this process ends
    if said is not None:
        say(f"test run lock: taken after waiting {time.monotonic() - t0:.0f}s")


@pytest.hookimpl(tryfirst=True)  # before xdist starts its workers, which inherit the template's variable
def pytest_sessionstart(session: pytest.Session) -> None:
    """The dead runs' sweep (TD-2028), in the xdist controller alone (a worker's base temp is inside the
    controller's run), from the controller's own base temp,
    over every seat's scratch where it lies in one (TD-2032). Before it, in the controller, the session's run lock and
    then a suite slot (TD-2871, TD-2590). The run's small `git init` template too (TD-2098), set in
    `os.environ` so subprocess agents, clones and the adopt scripts get it. And in every process, the temp `HOME`
    (TD-2446), here rather than in a fixture because collection imports modules that read `~` once."""
    factory = getattr(session.config, "_tmp_path_factory", None)
    if not os.environ.get("PYTEST_XDIST_WORKER") and factory is not None:
        _take_run_lock(session.config)  # the session's lock first, then the slot (TD-2871)
        _take_suite_slot(session.config)  # with the real HOME, before the temp one hides the real slots
        os.environ["CADENCE_SUITE_DIR"] = str(factory.getbasetemp() / "suites")
    if factory is not None:
        _temp_os_home(factory)
    if os.environ.get("PYTEST_XDIST_WORKER") or factory is None:
        return
    with contextlib.suppress(OSError, ValueError, OverflowError):  # a sweep never stops the run
        sweep_dead_pytest_runs(factory.getbasetemp())
    _mark_run(session.config, factory.getbasetemp())
    with contextlib.suppress(OSError):  # without it git copies its default template, which only costs inodes
        os.environ["GIT_TEMPLATE_DIR"] = str(make_git_template(factory.getbasetemp()))


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Note a run that passed, for `pytest_unconfigure` to release (TD-2098)."""
    session.config._release_base_temp = exitstatus == 0
    session.config._suite_exit = int(exitstatus)


NEAR_FUTURE_S = 366 * 86_400  # the suite's deliberate far dates (2033, 2065) lie past it, and count as no write


def redate_near_future(base: Path) -> list[str]:
    """Set every path under a kept `base` dated between now and a year ahead back to now, and return them, relative
    (TD-3379): such a date reads as a write until it has passed, so one file kept a failed run's whole tree out of the
    sweeps for a day. Never through a link; what cannot be read or set is left."""
    now = time.time()
    redated: list[str] = []
    todo = [str(base)]
    while todo:
        try:
            entries = list(os.scandir(todo.pop()))
        except OSError:
            continue
        for e in entries:
            with contextlib.suppress(OSError):
                if now < e.stat(follow_symlinks=False).st_mtime <= now + NEAR_FUTURE_S:
                    os.utime(e.path, (now, now), follow_symlinks=False)
                    redated.append(os.path.relpath(e.path, base))
                if e.is_dir(follow_symlinks=False):
                    todo.append(e.path)
    with contextlib.suppress(OSError):
        if now < base.lstat().st_mtime <= now + NEAR_FUTURE_S:
            os.utime(base, (now, now))
            redated.append(".")
    return redated


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config: pytest.Config) -> None:
    """Remove the base temp of a run that passed, a caller's `--basetemp` included (TD-2098, design §4.6 *Temporary
    space is a pool of its own*): any other exit keeps its tree for reading. Once, in the xdist controller or a run
    without xdist, here because the workers have ended by now. `pytest-current` goes with it while it still names
    this run; a concurrent run's tree and link are never touched. A tree kept is left with no near-future date
    (`redate_near_future`)."""
    if os.environ.get("PYTEST_XDIST_WORKER"):
        return
    _end_suite_slot(config)  # first: the workers have ended, and the tree's removal below is no part of the run
    factory = getattr(config, "_tmp_path_factory", None)
    base = getattr(factory, "_basetemp", None)
    if base is None:
        return
    if not getattr(config, "_release_base_temp", False):
        if redated := redate_near_future(base):
            more = f" and {len(redated) - 3} more" if len(redated) > 3 else ""
            print(f"\ndated ahead of now, set back to now (TD-3379): {', '.join(redated[:3])}{more}", file=sys.stderr)
        with contextlib.suppress(OSError):  # the run's end, which the sweep reads as the mark's time (`_past_keep`)
            os.utime(base / TEST_RUN_MARK)
        return
    current = base.parent / f"{base.name.rsplit('-', 1)[0]}-current"
    with contextlib.suppress(OSError):
        if current.is_symlink() and current.resolve() == base.resolve():
            current.unlink()
    with contextlib.suppress(OSError):
        _rmtree_writable(str(base))
    listed = getattr(config, "_run_list_file", None)
    if listed is not None and not base.exists():  # a tree that would not go stays listed, for the sweep
        with contextlib.suppress(OSError):
            listed.unlink()


@pytest.fixture(scope="session", autouse=True)
def _scratch_root():
    """Every run's scratch directory (design §4.6, TD-1944) under a short root of the test run's own, never
    the host's `/tmp/shiftlead-<uid>/`: short, since a root past 48 bytes is refused, so not `tmp_path`.
    The subprocess agent reads it from `AO_TEST_SCRATCH_ROOT` (`_agent_child.py`). It lies under `$TMPDIR` where it
    fits (TD-2084), its owner is recorded, and the roots of runs that have ended are swept first (TD-2015)."""
    from sessionorc import hosts

    tmpdir = os.environ.get("TMPDIR")
    sweep_stale_scratch_roots(tmpdir=tmpdir)
    with _short_run_root(tmpdir) as root:
        mp = pytest.MonkeyPatch()
        mp.setattr(hosts, "DEFAULT_SCRATCH_ROOT", root)
        mp.setenv("AO_TEST_SCRATCH_ROOT", root)
        # nor the live former default (§4.6 *Scratch lies on disk*, TD-3857): a test that walks one names its own
        mp.setattr(hosts, "FORMER_SCRATCH_ROOT", os.path.join(root, "former"))
        mp.setenv("AO_TEST_FORMER_ROOT", os.path.join(root, "former"))
        # never the host's /var/tmp (§4.6 *A seat's copies lie on disk*, TD-2626): off unless a test names a root
        mp.setattr(hosts, "DEFAULT_COPIES_ROOT", "")
        mp.setenv("AO_TEST_COPIES_ROOT", "")
        try:
            yield root
        finally:
            mp.undo()


@contextlib.contextmanager
def _short_run_root(tmpdir: str | None) -> Iterator[str]:
    """A short `ROOT_PREFIX` root of this run's own: under `$TMPDIR` where it fits, else `/tmp` (`_scratch_parent`), its
    owner recorded so `sweep_stale_scratch_roots` takes it once the run has ended, and removed at its end."""
    parent = _scratch_parent(tmpdir)
    with tempfile.TemporaryDirectory(prefix=ROOT_PREFIX, dir=parent, ignore_cleanup_errors=True) as root:
        name = os.path.basename(root)
        with contextlib.suppress(OSError):
            (Path(root) / TEST_RUN_MARK).write_text(str(os.getpid()))
        if parent == "/tmp":
            with contextlib.suppress(OSError):
                OWNERS.mkdir(exist_ok=True)
                (OWNERS / name).write_text(str(os.getpid()))
        try:
            yield root
        finally:
            _rmtree_writable(root)
            _forget_owner(name)


@pytest.fixture(scope="session")
def _homes_root(_scratch_root):
    """The run's root for the `agent` fixture's homes (TD-3066): a root of its own, apart from the scratch root, whose
    top-level entries a host agent's pressure pass reads (`scratch.holders`)."""
    with _short_run_root(os.environ.get("TMPDIR")) as root:
        yield root


_LINK_HOMES = itertools.count(1)


def link_home_root(homes_root: str) -> Path:
    """A new directory for a two-host test's home, under the run's short root (TD-3858): its
    `<root>/kmaster/links/<node>/link.sock` under pytest's base temp passed a socket's 107 bytes."""
    root = Path(homes_root) / f"l{next(_LINK_HOMES)}"
    root.mkdir()
    return root


@pytest.fixture
def short(_scratch_root):
    """A root of this test's own under the run's short one: `tmp_path` is past the 48 bytes a root may hold, and the
    run's root may lie in a seat's directory (TD-2084), so its name is one letter. A worker runs one test at a time."""
    d = Path(_scratch_root) / "s"
    d.mkdir()
    try:
        yield d
    finally:
        _rmtree_writable(str(d))


TMP_NAME_MAX = 10  # bytes of a test's name in its `tmp_path`; pytest's own is 30


@pytest.fixture
def tmp_path(request, tmp_path_factory):
    """pytest's `tmp_path` with a shorter directory name, so a home under it can hold its socket (TD-2097).

    A seat's `TMPDIR` is `/tmp/shiftlead-<uid>/<token>`, and under xdist pytest's own name put `<home>/agent.sock` past
    the 108 bytes of a Unix socket path, for some tests and run numbers and not others. The numbered runs, their
    retention and their sweep are pytest's and stay as they are."""
    name = re.sub(r"\W", "_", request.node.name)[:TMP_NAME_MAX]
    return tmp_path_factory.mktemp(name, numbered=True)


@pytest.fixture(scope="session", autouse=True)
def _sweep_stale_test_servers():
    sweep_stale_test_servers()
    yield


@pytest.fixture(scope="session", autouse=True)
def _never_docker():
    """Docker is not in `pdm run test` (TD-057 3c.2): a host agent's container supervisor that
    reaches `containers.Runner` here gets a refusal, never the machine's docker. A test that wants
    the seam builds its own fake on the original class."""
    from sessionorc import containers

    class NoDocker(containers.Runner):
        def run(self, cmd, *, check=True, stream=False):
            raise containers.ContainerError("docker is not in pdm run test: give the agent a fake container_runner")

        def devcontainer(self):
            raise containers.ContainerError("docker is not in pdm run test: give the agent a fake container_runner")

    original = containers.Runner
    containers.Runner = NoDocker
    yield
    containers.Runner = original


# The programs a test never runs as the machine has them: the forge's, the coding tools and the secrets tool, each of
# which answers with the runner's own sign-in (TD-2448).
GUARDED = ("gh", "glab", "claude", "gemini", "grok", "codex", "doppler")


def refusing_bin(bin_dir: Path, names: tuple[str, ...] = GUARDED) -> Path:
    """A directory holding a stand-in for each of `names` that refuses to run and says why."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        script = bin_dir / name
        script.write_text(f'#!/bin/sh\necho "{name} is not in pdm run test: give the test a fake {name}" >&2\nexit 1\n')
        script.chmod(0o755)
    return bin_dir


@pytest.fixture(scope="session", autouse=True)
def _never_the_machines_programs(tmp_path_factory):
    """No test runs the machine's own `GUARDED` programs (TD-2448): whether one is installed and signed in, and
    whether GitHub answers, is never a test's business. A refusing stand-in for each is first on `PATH`, which a
    test's own fake, put before it, still shadows. Session scope, so the module- and function-scoped agents and their
    tmux servers start with it. Grok's and Gemini's adapters also look in the person's home, past `PATH`, so those
    two paths name the stand-ins too, in a child agent through `AO_TEST_REFUSING_BIN` (`_agent_child.py`).
    `AO_LIVE_CLAUDE` (tests/test_resize_repaint_live.py) asks for the real `claude`."""
    names = tuple(n for n in GUARDED if n != "claude" or not os.environ.get("AO_LIVE_CLAUDE"))
    mp = pytest.MonkeyPatch()
    bin_dir = refusing_bin(tmp_path_factory.mktemp("refusing-bin"), names)
    mp.setenv("PATH", str(bin_dir), prepend=os.pathsep)
    mp.setenv("AO_TEST_REFUSING_BIN", str(bin_dir))
    refuse_home_binaries(bin_dir, mp.setattr)
    yield bin_dir
    mp.undo()


@pytest.fixture(autouse=True)
def _no_persons_settings_carried_over():
    """The UI keeps the person's `settings` read in a module global (`uiconf._read`, design §5): a
    test that draws a page leaves it holding its agent's answer, and a later test that renders a
    template directly would draw with it — so a result hung on file order (TD-275). Each test starts
    with nothing read, which is what a fresh UI has."""
    try:
        from shiftlead.ui import uiconf
    except ImportError:  # the `ui` extra is not installed: nothing to reset
        yield
        return
    uiconf.set_read({"person": {}, "migrate": []})
    yield


_SCRATCH: pytest.TempPathFactory | None = None


@pytest.fixture(scope="session", autouse=True)
def _scratch_factory(tmp_path_factory):
    global _SCRATCH
    _SCRATCH = tmp_path_factory
    yield
    _SCRATCH = None


def scratch_dir(name: str = "scratch") -> Path:
    """A new directory under this run's pytest base temp, for a helper that has no `tmp_path` (TD-1053).

    pytest keeps the newest run's base temp alone (`tmp_path_retention_count = 1`, TD-1890) and removes the rest,
    so nothing piles up in `/tmp`
    the way `tempfile.mkdtemp()` did (about 105,000 directories by 2026-10-26, kmaster's whole
    inode table). `tests/test_no_temp_leaks.py` refuses a bare `mkdtemp` in the tests."""
    assert _SCRATCH is not None, "scratch_dir() is for test time, after the session fixtures are set up"
    return _SCRATCH.mktemp(name)


# -- the runner's own home is never written (TD-2446) ---------------------------------------------
#
# `_never_this_machines_home` below gives every test a temp `HOME`, so `~` is a scratch directory; a path a test
# or the code under it built before that, or from the account's entry (`pwd`), still names the real one. This
# audit hook refuses, in each pytest process, every open for writing, rename, removal or mkdir under the
# runner's real home, and `_no_write_under_the_real_home` fails the test it happened in. The checkout under test,
# the interpreter's prefix, the temp directory, bytecode caches and agent-cadence's own cache of its pinned trees
# (`~/.cache/agent-cadence`, the tool's, which the temp `HOME` keeps pointing at) are not the person's settings:
# they stay writable. The hook sees this process alone, not the processes it starts; those get the temp `HOME`.

# an xdist worker starts under the controller's temp HOME, so the real one rides in a variable of its own
os.environ.setdefault("SHIFTLEAD_TEST_REAL_HOME", os.path.expanduser("~"))
_REAL_HOMES = tuple(
    {
        os.path.normpath(f(h))
        for h in (os.environ["SHIFTLEAD_TEST_REAL_HOME"], pwd.getpwuid(os.getuid()).pw_dir)
        for f in (str, os.path.realpath)
    }
    - {"/"}
)
_REAL_CACHE = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
_WRITABLE_ROOTS = (
    str(Path(__file__).parent.parent),
    sys.prefix,
    sys.base_prefix,
    tempfile.gettempdir(),
    os.path.join(_REAL_CACHE, "agent-cadence"),
)
_WRITABLE_UNDER_HOME = tuple(
    {os.path.normpath(p) for p in _WRITABLE_ROOTS} | {os.path.normpath(os.path.realpath(p)) for p in _WRITABLE_ROOTS}
)
HOME_WRITES: list[str] = []  # what the hook refused since the last test's teardown, a fixture's setup among it
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


def _under(path: str, roots: tuple[str, ...]) -> bool:
    return any(path == r or path.startswith(r + os.sep) for r in roots)


def _home_path(p) -> str | None:
    """`p` as an absolute path when it lies under the real home and outside what may be written there."""
    if isinstance(p, bytes):
        p = os.fsdecode(p)
    elif isinstance(p, os.PathLike):
        p = os.fspath(p)
    if not isinstance(p, str):  # a file descriptor
        return None
    try:  # an absolute path needs no working directory, which a test may have removed
        path = os.path.normpath(p if os.path.isabs(p) else os.path.join(os.getcwd(), p))
    except OSError:
        return None
    if not _under(path, _REAL_HOMES) or _under(path, _WRITABLE_UNDER_HOME) or "__pycache__" in path.split(os.sep):
        return None
    return path


def _home_write_hook(event: str, args: tuple) -> None:
    if event == "open":
        path, mode, flags = args
        if not ((isinstance(mode, str) and any(c in mode for c in "wax+")) or (flags or 0) & _WRITE_FLAGS):
            return
        paths = (path,)
    elif event == "os.rename":
        paths = args[:2]
    elif event in ("os.link", "os.symlink"):  # what a link names is not written
        paths = args[1:2]
    elif event in ("os.remove", "os.rmdir", "os.mkdir", "shutil.rmtree", "os.truncate"):
        paths = args[:1]
    else:
        return
    for p in paths:
        hit = _home_path(p)
        if hit is not None:
            HOME_WRITES.append(f"{event} {hit}")
            raise PermissionError(f"a test wrote under the runner's own home: {event} {hit} (TD-2446)")


sys.addaudithook(_home_write_hook)


@pytest.fixture(autouse=True)
def _no_write_under_the_real_home():
    """Fails the test that wrote, or tried to write, under the runner's own home (TD-2446): in its body, or in a
    fixture set up for it."""
    yield
    if HOME_WRITES:
        hits = sorted(set(HOME_WRITES))
        HOME_WRITES.clear()
        pytest.fail(f"wrote under the runner's own home (refused): {'; '.join(hits)} — give the test a tmp_path")


def _own_git_config(gitconfig: Path) -> None:
    """Git reads the run's own settings and none of the runner's (TD-2787): `GIT_CONFIG_GLOBAL` names the temp
    HOME's `.gitconfig`, which a runner's own `GIT_CONFIG_GLOBAL` would otherwise outrank, the system config is off
    (`GIT_CONFIG_NOSYSTEM`, and a runner's `GIT_CONFIG_SYSTEM` dropped), and settings passed in the environment
    (`GIT_CONFIG_COUNT` and its keys, `GIT_CONFIG_PARAMETERS`) are dropped. A runner whose git signs every commit
    would otherwise sign the tests' commits, or fail them where its signer fails."""
    os.environ["GIT_CONFIG_GLOBAL"] = str(gitconfig)
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    for name in list(os.environ):
        if name in ("GIT_CONFIG_SYSTEM", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT") or name.startswith(
            ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
        ):
            del os.environ[name]


def _temp_os_home(factory: pytest.TempPathFactory) -> None:
    """No test sees the runner's `~` (TD-2446): a profile's `~/.claude` is the person's own Claude Code settings,
    which a launch pretrusts a folder in. Set in `os.environ` for the whole process and the ones it starts, and
    never put back: the process ends with the run. The temp HOME carries a git identity, which a test's `git commit`
    took from the runner's own `~/.gitconfig` (TD-2447); agent-cadence keeps reading its trees from the runner's
    cache, the tool's own."""
    if os.environ.get("HOME", "").startswith(str(factory.getbasetemp())):
        return
    os_home = factory.mktemp("os-home")
    (os_home / ".gitconfig").write_text("[user]\n\tname = shiftlead tests\n\temail = tests@shiftlead.invalid\n")
    _own_git_config(os_home / ".gitconfig")
    os.environ["XDG_CACHE_HOME"] = _REAL_CACHE
    # the tests of the machine's agent-cadence checkout look for it under `~` and would skip without a word
    os.environ.setdefault("AGENT_CADENCE_SOURCE", os.path.join(os.environ["SHIFTLEAD_TEST_REAL_HOME"], "agent-cadence"))
    os.environ.pop("XDG_CONFIG_HOME", None)
    os.environ["HOME"] = str(os_home)


def unaged(html: str) -> str:
    """`html` with each ticking age's element taken off its words (design §4.5 *Responsiveness* rule 4), so a test reads
    a tag as the person does."""
    return re.sub(r'<span class="age" data-since="[^"]*">([^<]*)</span>', r"\1", html)


@pytest.fixture
def browser_python(monkeypatch) -> str:
    """The smoke venv's interpreter, where it starts a browser; the test is skipped where there is none. The venv and
    its browser are the machine's, read by their paths, with the test's own `HOME` for what the browser writes."""
    home = Path(os.environ["SHIFTLEAD_TEST_REAL_HOME"])
    py = home / ".local" / "share" / "shiftlead-smoke" / "bin" / "python"
    if not py.exists():
        pytest.skip("no smoke venv: scripts/smoke.py --setup")
    if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(home / ".cache" / "ms-playwright"))
    code = "from playwright.sync_api import sync_playwright as s\nwith s() as p: p.chromium.launch().close()"
    if subprocess.run([str(py), "-c", code], capture_output=True, timeout=60).returncode:
        pytest.skip("the smoke venv starts no browser here")
    return str(py)


@pytest.fixture(scope="session", autouse=True)
def _never_this_machines_home(tmp_path_factory):
    """No test reads this machine's `~/.shiftlead` or `~/.claude` (TD-044).

    The agent fixtures set their own `SHIFTLEAD_HOME`, but a *unit* test that only calls into
    `shiftlead.cli` sets nothing — and since `org.yml` landed (TD-040), `ao roles` reads it from
    `paths.home()`, so on a machine with a real fleet definition those tests saw Paul's roles and
    failed. Session scope on purpose: it is set up before the module- and function-scoped agent
    fixtures, which then override it with their own temp home for the tests that need one."""
    mp = pytest.MonkeyPatch()
    unit_home = tmp_path_factory.mktemp("unit-home")
    mp.setenv("SHIFTLEAD_HOME", str(unit_home))
    mp.setenv("CLAUDE_CONFIG_DIR", str(tmp_path_factory.mktemp("unit-claude")))
    mp.delenv("SHIFTLEAD_SESSION", raising=False)  # a test run inside an ao session is not a caller
    # …nor does it hand its model to the private tmux server, whose shells would inherit it (TD-671):
    # the live server is the host agent's, whose own env never carries a session's model (§4.2)
    mp.delenv("AGENT_MODEL", raising=False)
    mp.delenv("AGENT_MODEL_FILE", raising=False)
    # …nor this machine's agent-cadence layers: a brief a test composes carries no person's rules (TD-1016)
    mp.setenv("AGENT_CADENCE_REG_DIR", str(tmp_path_factory.mktemp("no-cadence-machine")))
    # …and nor is its ancestry: the exit-3 sentence reads the pane's environment above `ao` (TD-089)
    from shiftlead import cli

    mp.setattr(cli, "PROC", tmp_path_factory.mktemp("no-proc"))
    yield unit_home
    mp.undo()


@pytest.fixture(autouse=True)
def _no_flow_left_in_the_unit_home(_never_this_machines_home: Path):
    """No test leaves a flow in the session's shared `unit-home` (TD-2325): an org flow there shadows a repo's of
    the same name for every later test in the process, so a test that writes one sets a `SHIFTLEAD_HOME` of its
    own. A leak is removed and fails the test that left it, so the next one names itself."""
    flows = _never_this_machines_home / "flows"
    yield
    left = sorted(p.name for p in flows.iterdir()) if flows.is_dir() else []
    if left:
        shutil.rmtree(flows)
        pytest.fail(f"left flows in the shared unit-home: {', '.join(left)} — give the test its own SHIFTLEAD_HOME")


# -- waiting --------------------------------------------------------------------------------------


async def wait_for(pred: Callable[[], object], timeout: float = 6.0, step: float = 0.1) -> bool:
    """Poll an async or sync predicate until it is truthy. Bounded: returns False on timeout."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        res = pred()
        if asyncio.iscoroutine(res):
            res = await res
        if res:
            return True
        await asyncio.sleep(step)
    return False


def wait_for_sync(pred: Callable[[], object], timeout: float = 5.0, step: float = 0.05) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return False


def pane_line(sid: str) -> str:
    """What tmux itself says about a session's pane, for a wait that timed out (TD-025): the
    record's state and tail alone cannot tell a slow shell start from a pane that never appeared."""
    sock = os.environ.get("SHIFTLEAD_TMUX_SOCKET")
    if not sock:
        return "(no SHIFTLEAD_TMUX_SOCKET: pane not inspected)"
    try:
        pane = Tmux(socket_name=sock).main_panes().get(sid)
    except Exception as e:  # noqa: BLE001 — a diagnostic must never mask the assertion
        return f"(pane lookup failed: {e})"
    return f"pane={pane}" if pane else "pane=none (not in list-panes)"


def wait_screen(sid: str, produce, ok, timeout: float = 8.0, step: float = 0.1, what: str = "what it asserts on"):
    """Read a live pane until it shows the thing the assertion is about, then return that reading
    (TD-033, TD-025): `produce()` is re-run until `ok(value)`. Several tests read a pane once and
    asserted on it, which passes on an idle box and races a loaded one — a pane that has not
    painted yet is not a wrong pane, it is an early read. This is `wait_state` for a screen: bounded,
    on the real signal, and a timeout says what never appeared plus tmux's own pane line."""
    end = time.monotonic() + timeout
    while True:
        value = produce()
        if ok(value):
            return value
        if time.monotonic() >= end:
            raise AssertionError(f"{sid}: {what} never appeared in {timeout}s: {value!r} {pane_line(sid)}")
        time.sleep(step)


async def wait_state(client, sid: str, state: str, timeout: float = 6.0) -> dict:
    s = await client.call("get", id=sid)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if s["state"] == state:
            return s
        await asyncio.sleep(0.1)
        s = await client.call("get", id=sid)
    raise AssertionError(f"{sid} never reached {state}: {s['state']} {s.get('tail')} {pane_line(sid)}")


async def derived(agent, check, timeout: float = 10.0):
    """Drive derivations until `check()` holds, and return what it returned (TD-063).

    `tick()` starts a derivation only when `self._derive_task` is None or done, and the `agent`
    fixture runs a live tick loop at `FAST_TICK`. So a background tick can already own an in-flight
    derive whose snapshot predates whatever the test just changed — a `git checkout`, a `gh` stub —
    and the test's own `tick()` then starts nothing at all: `await agent._derive_task` awaits that
    stale derive, which legitimately still reports the old answer. Seen on CI 2026-09-17 as
    `test_the_tick_retires_a_branch_claim_the_session_abandoned` asserting `progress == []` one
    derive too early. Waiting on the condition instead of on one task is what makes it deterministic:
    a stale derive costs a retry rather than a failure, and nothing here waits on a duration.

    `check` is called after each round and may be a coroutine function.
    """
    end = time.monotonic() + timeout
    while True:
        if (t := agent._derive_task) is not None and not t.done():
            # A derive this helper did not start: whatever it raises belongs to the round that
            # started it, not to this one, and the round below is the one under test.
            with contextlib.suppress(Exception):
                await t  # let a tick's in-flight derive finish before asking for a fresh one
        agent._git_checked.clear()  # the branch read has its own cadence; the derive follows it
        agent._derived_at.clear()
        await agent.tick()
        if (t := agent._derive_task) is not None:
            await t  # not suppressed: this is the derive the round asked for, and its traceback is
            # worth more than the generic timeout below (review of PR #199)
        got = check()
        if asyncio.iscoroutine(got):
            got = await got
        if got:
            return got
        if time.monotonic() > end:
            raise AssertionError(f"the derive never satisfied {getattr(check, '__doc__', None) or check}")
        await asyncio.sleep(0.05)


# -- the in-process agent -----------------------------------------------------------------------


PASS_DRAIN = 30.0  # seconds `park_ticks` waits for a tick's detached passes to land


def gate_on(gate: dict, prof: str) -> dict | None:
    """The `gate` reply's account the profile `prof` is on (design §6 *The readers*, TD-1610), None if none."""
    return next((a for a in gate["accounts"].values() if prof in a["profiles"]), None)


def old_brief(path: Path) -> str:
    """A packaged brief as a repo that has not moved is told it: its passages filled (design §4.4b, TD-3623)."""
    return person_words.fill(path.read_text(encoding="utf-8"), False)


async def park_ticks(agent) -> None:
    """Stop the fixture's tick loop for the rest of the test, so a test that must own the clock
    **owns** it: every tick after this is one the test takes by hand with `await agent.tick()`.

    Narrowing the window is not the same as closing it — TD-078 and TD-088 are both a wait bounded
    on something other than the thing waited for, and a sleep raced against the loop is exactly
    that. Cancelling the task cannot race: it is awaited here, so an in-flight tick is finished or
    cancelled before this returns. Nothing resumes it; `serve`'s own `finally` cancels a cancelled
    task harmlessly at teardown.
    """
    t = getattr(agent, "_ticker", None)
    if t is None:
        return
    t.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await t
    # a tick's detached passes (`_promote_task`, `_repos_task`, …) outlive it: one still in flight lands
    # after the test has set the state it replaces — a late promote reading put back `_promotes` without
    # the test's live commit, and a lane note went unsent (TD-858; TD-752 and TD-753 awaited them by hand)
    # — so each is finished here, and one that has not finished in PASS_DRAIN is cancelled. A pass can start
    # another as it ends (the promote pass starts `_sync_task`, TD-1101), so the drain runs until none is left
    end = time.monotonic() + PASS_DRAIN
    while passes := [
        t for k, t in vars(agent).items() if k.endswith("_task") and isinstance(t, asyncio.Task) and not t.done()
    ]:
        _, late = await asyncio.wait(passes, timeout=max(0.0, end - time.monotonic()))
        if late and time.monotonic() >= end:
            for task in late:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task


@pytest.fixture(autouse=True)
def _no_scope_of_the_machines(monkeypatch):
    """No test asks this machine's systemd for a scope (TD-2577), whatever an earlier one's `agent.main` left set."""
    monkeypatch.setattr("sessionorc.ownscope._used", False)


_HOMES = itertools.count(1)  # the `agent` fixture's homes in this worker, each named by its number


@contextlib.contextmanager
def _short_home(tmp_path: Path, homes_root: str) -> Iterator[Path]:
    """The `agent` fixture's home (TD-3066): a directory under the run's short root, so its `agent.sock` binds within
    a Unix socket's 108 bytes whatever `$TMPDIR` is (pytest's own path under it takes about 50 more), and
    `tmp_path / "home"` a link to it, where a test reads and writes it. What a fixture before this one wrote to
    `tmp_path / "home"` moves into it first. It stays until the run's end, as `tmp_path` does: a scratch left by an
    earlier test names its home, and one naming a home that no longer exists is this home's to sweep and to size."""
    home = Path(homes_root) / str(next(_HOMES))
    home.mkdir()
    link = tmp_path / "home"
    if link.is_dir() and not link.is_symlink():
        for e in list(link.iterdir()):
            shutil.move(str(e), str(home / e.name))
        link.rmdir()
    link.symlink_to(home, target_is_directory=True)
    yield home


@pytest.fixture
async def agent(request, tmp_path, monkeypatch, _homes_root):
    with _short_home(tmp_path, _homes_root) as home:
        if not _old_shape(request):
            _homes.seed_switched(home)
        async for a in _agent_on(home, tmp_path, monkeypatch):
            yield a


async def _agent_on(home: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))  # never this machine's live registry
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)  # tests run inside an ao session are not a caller
    monkeypatch.setattr("sessionorc.agent_common.TICK_SECONDS", FAST_TICK)
    sock_name = private_socket_name()
    monkeypatch.setenv("SHIFTLEAD_TMUX_SOCKET", sock_name)  # so `pane_line` can look at this server
    tmux = Tmux(socket_name=sock_name)
    a = HostAgent(tmux=tmux)

    async def no_push_child(secrets, mode, stdin=""):
        # never a real Doppler (TD-1304): the pass reads the push key whenever a secrets config is set, Telegram's
        # included; a test that drives the push child sets its own
        return [], "no push child in tests", False

    a._push_run = no_push_child
    task = asyncio.create_task(a.serve(paths.socket_path()))

    # the tick loop too (TD-1087): `serve` binds the socket a loop step before it makes `_ticker`, so a
    # test that parked the ticks in that step found none to park, and the loop started under it
    def up() -> bool:
        return paths.socket_path().exists() and a._ticker is not None

    assert await wait_for(up, timeout=5.0, step=0.05), "agent socket or tick loop never appeared"
    yield a
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task
    kill_private_server(tmux)


# -- the subprocess agent -----------------------------------------------------------------------

# **A hang shows the agent's side too** (TD-2037). A test that waits on a child agent past the hang bound is ended by
# pytest-timeout, and pyproject's `faulthandler_timeout` prints the worker's own stacks just before, but those show
# only the test waiting on a reply. So, ten seconds before them, every live child agent is sent SIGUSR1 (it dumps all
# its threads to its stderr file, `_agent_child.py`) and the file's tail is written to the worker's stderr, which
# xdist prints. A test that takes no child agent arms nothing.
_LIVE_CHILDREN: dict[int, Path] = {}  # pid → its stderr file, while the module's agent runs
HANG_WATCH = 100.0  # seconds: below pyproject's faulthandler_timeout (110) and timeout (120)
HANG_TAIL = 20_000  # bytes of each child's stderr shown


def _show_children_stacks(nodeid: str, fd: int) -> None:
    for pid in list(_LIVE_CHILDREN):
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGUSR1)
    time.sleep(1.0)
    for pid, path in list(_LIVE_CHILDREN.items()):
        try:
            tail = path.read_bytes()[-HANG_TAIL:]
        except OSError as e:
            tail = f"(cannot read {path}: {e})".encode()
        head = f"\n--- TD-2037: {nodeid} still running after {HANG_WATCH:.0f}s; child agent {pid}'s stderr tail ---\n"
        with contextlib.suppress(OSError):
            os.write(fd, head.encode() + tail + b"\n--- end of child agent stderr ---\n")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    timer = None
    if _LIVE_CHILDREN or {"subprocess_agent", "own_subprocess_agent"} & set(getattr(item, "fixturenames", ())):
        # the stderr pytest's faulthandler writes to: fd 2 itself is captured while a test runs
        fd = item.config.stash.get(fault_handler_stderr_fd_key, 2)
        timer = threading.Timer(HANG_WATCH, _show_children_stacks, args=(item.nodeid, fd))
        timer.daemon = True
        timer.start()
    try:
        yield
    finally:
        if timer is not None:
            timer.cancel()


def spawn_agent_child(sock_name: str, env: dict[str, str], **popen_kw) -> subprocess.Popen:
    """Start `_agent_child.py` so it ends with this process, however this process ends (TD-2067).

    This process alone holds the pipe's write end (non-inheritable, so no other child gets it); when it dies the child
    reads EOF and stops. A pipe of its own rather than stdin, which the agent's own subprocesses would inherit.
    """
    read_end, write_end = os.pipe()
    try:
        proc = subprocess.Popen(
            [sys.executable, str(CHILD), sock_name],
            env={**env, "AO_TEST_OWNER_FD": str(read_end)},
            pass_fds=(read_end,),
            **popen_kw,
        )
    except BaseException:
        os.close(write_end)
        raise
    finally:
        os.close(read_end)
    weakref.finalize(proc, os.close, write_end)
    return proc


class ChildAgent(NamedTuple):
    home: Path
    sock_name: str
    proc: subprocess.Popen


@pytest.fixture(scope="module")
def _switched_child(tmp_path_factory):
    with _child_agent(tmp_path_factory.mktemp("home")) as child:
        yield child


@pytest.fixture(scope="module")
def _first_shape_child(tmp_path_factory):
    with _child_agent(tmp_path_factory.mktemp("first-home"), old_shape=True) as child:
        yield child


@pytest.fixture
def subprocess_agent(request, monkeypatch):
    """One child agent for the whole module, one more for its `first_shape` tests: each home holds what every test
    of its shape before this one left."""
    child = request.getfixturevalue("_first_shape_child" if _old_shape(request) else "_switched_child")
    for name, value in _child_env(child.home, child.sock_name).items():  # the other shape's child may have set its own
        monkeypatch.setenv(name, value)
    return child


@pytest.fixture
def own_subprocess_agent(request, tmp_path_factory):
    """A child agent and a home for this test alone (TD-3093): for a test that reads a count of the whole home.
    In the module's home another test's leaving moves such a count at any tick (a pane found gone becomes a
    *sessions killed* row seconds later), so no baseline read there holds until the next read."""
    with _child_agent(tmp_path_factory.mktemp("own-home"), _old_shape(request)) as child:
        yield child


def _child_env(home: Path, sock_name: str) -> dict[str, str]:
    """What a child agent and the test process that talks to it both read."""
    path = os.environ.get("PATH", "").split(os.pathsep)
    fake = str(home / "fake-bin")
    return {
        "SHIFTLEAD_HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(home / "claude"),  # never this machine's live registry
        "SHIFTLEAD_TMUX_SOCKET": sock_name,
        "SHIFTLEAD_TICK": str(FAST_TICK),
        "PATH": os.pathsep.join([fake, *(p for p in path if p != fake)]),
    }


@contextlib.contextmanager
def _child_agent(home: Path, old_shape: bool = False) -> Iterator[ChildAgent]:
    """The child agent on `home`, its env set in the test process AND the child by a manual MonkeyPatch, undone at
    the end: `subprocess_agent` is module-scoped, so it cannot take the function-scoped `monkeypatch`."""
    mp = pytest.MonkeyPatch()
    sock_name = private_socket_name()
    if not old_shape:
        _homes.seed_switched(home)
    mp.setenv("AO_TEST_SWITCHED", "0" if old_shape else "1")  # the other shape's child may still be open
    proc: subprocess.Popen | None = None
    try:
        for name, value in _child_env(home, sock_name).items():
            mp.setenv(name, value)
        # `ao` sends SHIFTLEAD_SESSION as the caller (design §4.8); a test run from inside an ao
        # session would otherwise be gated as a session acting on another one
        mp.delenv("SHIFTLEAD_SESSION", raising=False)
        # the board write-back lands an edit through `gh` (§4.4, TD-264): the child gets the fake
        fake_gh_bin(home / "fake-bin")
        # its stderr goes to a file, never an unread pipe (TD-2037): the agent lives for the whole module and logs
        # as it goes, and a pipe nobody drains blocks its next write once full, which freezes every request to it
        err_path = home / "agent.stderr"
        with open(err_path, "w") as err_file:
            proc = spawn_agent_child(sock_name, dict(os.environ), stdout=subprocess.DEVNULL, stderr=err_file, text=True)

        def err() -> str:
            return err_path.read_text(errors="replace")

        _LIVE_CHILDREN[proc.pid] = err_path
        sock = home / "agent.sock"
        if not wait_for_sync(lambda: sock.exists() or proc.poll() is not None, timeout=10.0):
            proc.kill()
            proc.wait(timeout=5)
            raise RuntimeError(f"child agent never opened {sock}:\n{err()}")
        if proc.poll() is not None:
            raise RuntimeError(f"child agent exited {proc.returncode}:\n{err()}")
        yield ChildAgent(home=home, sock_name=sock_name, proc=proc)
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            raise RuntimeError(f"child agent ignored SIGTERM:\n{err()}") from None
    finally:
        if proc is not None:
            _LIVE_CHILDREN.pop(proc.pid, None)
        # runs on setup failure too, so the env never leaks into later modules
        if proc is not None and proc.poll() is None:
            proc.kill()
        kill_private_server(Tmux(socket_name=sock_name))
        mp.undo()
    if proc.returncode not in (0, -signal.SIGTERM):
        raise RuntimeError(f"child agent exited {proc.returncode}:\n{err()}")


# -- hook-fed stub adapter ----------------------------------------------------------------------


@pytest.fixture
def hookstub(monkeypatch):
    """Register `HookFedStub` for this test only (the registry keeps its built-ins)."""
    from sessionorc import adapters

    adapters.load_all()
    stub = HookFedStub()
    monkeypatch.setitem(adapters._REGISTRY, stub.name, stub)
    return stub


@pytest.fixture
def composerstubs(monkeypatch):
    """Register `composer0`, `composer1`, `composer2` (a pane that swallows that many Enters per
    paste) for this test only (TD-027)."""
    from sessionorc import adapters

    adapters.load_all()
    for n in (0, 1, 2):
        stub = ComposerStub(n)
        monkeypatch.setitem(adapters._REGISTRY, stub.name, stub)


# -- the real hook script -----------------------------------------------------------------------


def run_hook(session: str, payload: dict, wait: str = "5", env: dict[str, str] | None = None):
    """Run `shiftlead-hook` as Claude Code would: payload on stdin, session in the env."""
    env = {**(env or os.environ), "SHIFTLEAD_SESSION": session, "SHIFTLEAD_PERMISSION_WAIT": wait}
    return subprocess.run(
        [sys.executable, "-m", "shiftlead.adapters.claude_code.hook"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


@pytest.fixture
def forge(tmp_path, monkeypatch):
    """A fake `gh` first on `PATH` (`tests/_fake_gh.py`), for the board write-back, which lands an edit
    on origin by a pull request it opens and squash-merges (design §4.4, TD-264). Returns
    `with_origin`, which gives a checkout a bare origin holding its `main`."""
    monkeypatch.setenv("PATH", f"{fake_gh_bin(tmp_path / 'fake-bin')}{os.pathsep}{os.environ.get('PATH', '')}")
    return with_origin


def fake_gh_bin(bin_dir: Path) -> Path:
    """A directory holding `gh`, the fake forge `tests/_fake_gh.py`, to put first on `PATH`."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(f'#!/bin/sh\nexec {sys.executable} {Path(__file__).parent / "_fake_gh.py"} "$@"\n')
    gh.chmod(0o755)
    return bin_dir


def with_origin(root: Path) -> Path:
    """Give the checkout `root` a bare origin beside it holding its `main`, and return the origin."""
    bare = root.parent / f"{root.name}-origin.git"

    def run(*a: str) -> None:
        subprocess.run(["git", *a], capture_output=True, text=True, check=True)

    run("init", "-q", "--bare", "-b", "main", str(bare))
    run("-C", str(root), "remote", "add", "origin", str(bare))
    run("-C", str(root), "push", "-q", "origin", "main")
    run("-C", str(root), "fetch", "-q", "origin")
    run("-C", str(root), "remote", "set-head", "origin", "main")
    return bare


def served(root) -> None:
    """agent-cadence's tree, its gate and a ledger in `root`, so the home reads it served (§5 *The seams*,
    TD-1011): a registered test repo without them is unserved, and the home writes nothing there."""
    root = Path(root)
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "scripts").mkdir(exist_ok=True)
    (root / "docs" / "cadence-sync.lock").write_text("source: agent-cadence\ncommit: abc1234\nfiles_commit: abc1234\n")
    (root / "scripts" / "check_cadence.py").write_text("x = 1\n")
    if not (root / "docs" / "technical_debt.md").exists():
        (root / "docs" / "technical_debt.md").write_text("# Technical debt\n")


# What the resolver says when the pinned tree cannot be reached — no network, no token for a private
# source (CI), a slow fetch: a test skips on these. Anything else — a malformed pin, a commit the source
# does not have, an interface this build is too old for — is a broken pin, and fails.
_UNREACHABLE = ("git ", "the launcher gave no answer", "the launcher could not run", "another launcher has held")


def repo_ledger() -> tuple[str, str]:
    """(ledger text, archive text) of this checkout's own ledger, through the reader the home uses
    (`ledger.read_pair`, §4.4 *Either layout*): a v2 `docs/ledger/` reads as the text a v1 file would
    hold, without its summary table, so a test of the repo's own entries never names a layout (TD-1195)."""
    from sessionorc import ledger

    root = Path(__file__).resolve().parents[1]
    _, text, archive, faults = ledger.read_pair(ledger.ledger_path(root), ledger.fs_io(root))
    assert text is not None and not faults, faults or "this checkout's ledger cannot be read"
    return text, archive or ""


def pinned_script(name: str) -> Path:
    """agent-cadence's `scripts/<name>` in the tree this checkout pins (`docs/cadence.toml`'s `[agent-cadence]`,
    dev-cadence TD-129): ShiftLead carries no synced copies, so a test that runs or loads one of
    agent-cadence's scripts — a parity test of the home's reader, a reader as a fixture — takes it from the
    pinned tree, through the same resolver the home uses (`cadence.tree`). Where the tree cannot be
    reached (no network, or no token for a private source, as on CI) the test skips, naming why; a pin
    the resolver refuses fails it, so a broken pin never turns these checks into silent skips."""
    from sessionorc import cadence

    root = Path(__file__).resolve().parents[1]
    try:
        assert cadence.pin(root) is not None, "this checkout has no [agent-cadence] pin in docs/cadence.toml"
    except cadence.PinError as e:
        pytest.fail(f"this checkout's agent-cadence pin is malformed: {e}")
    payload, why = cadence.tree(root)
    if payload is None:
        if why and why.startswith(_UNREACHABLE):
            pytest.skip(f"agent-cadence's pinned tree could not be reached: {why}")
        pytest.fail(f"agent-cadence's pin does not resolve: {why}")
    script = payload / "scripts" / name
    assert script.is_file(), f"the pinned agent-cadence tree has no scripts/{name}"
    return script


def copy_pinned_ledgerboard(scripts: Path) -> Path:
    """The pinned tree's `scripts/ledgerboard/` package (v2.3, TD-1330) copied into `scripts`, beside a
    reader copied there that imports it, and `entry_id.py` beside it; returns the package's copy."""
    pkg = pinned_script("ledgerboard/__init__.py").parent
    dest = Path(scripts) / "ledgerboard"
    dest.mkdir(parents=True, exist_ok=True)
    for f in pkg.glob("*.py"):  # file by file: the pinned tree is read-only, and a copied mode would keep it
        (dest / f.name).write_bytes(f.read_bytes())
    # the id's form, a sibling the pinned scripts import from beside themselves (agent-cadence TD-358)
    (Path(scripts) / "entry_id.py").write_bytes(pinned_script("entry_id.py").read_bytes())
    return dest


@pytest.fixture(params=["plain", "colour-always"])
def git_colour(request, tmp_path_factory, monkeypatch):
    """Runs the test twice: once on the temp HOME's git config, once on a copy of it set to colour output always,
    even into a pipe (`color.ui` and a command's own key, which outranks it; `color.remote` colours the forge's
    `remote:` lines a refused push is read by, TD-3022). The home's readings of git parse that
    output, so each holds only while every git command it runs turns colour off (TD-2788)."""
    if request.param == "colour-always":
        cfg = tmp_path_factory.mktemp("git-colour") / "gitconfig"
        own = Path.home() / ".gitconfig"
        base = own.read_text() if own.is_file() else ""
        cfg.write_text(
            base
            + "[color]\n\tui = always\n\tdiff = always\n\tpush = always\n\tremote = always\n\ttransport = always\n"
            + "\tadvice = always\n"
        )
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    return request.param


@pytest.fixture(params=["plain", "renames-off"])
def git_renames(request, tmp_path_factory, monkeypatch):
    """Runs the test twice: once on the temp HOME's git config, once on a copy of it that turns rename detection off
    (`diff.renames`, `status.renames`) and drops diff's `a/` `b/` prefixes. The home's readings name a rename by its new
    path alone, so each holds only while every git command it runs asks for renames (TD-2789)."""
    if request.param == "renames-off":
        cfg = tmp_path_factory.mktemp("git-renames") / "gitconfig"
        own = Path.home() / ".gitconfig"
        base = own.read_text() if own.is_file() else ""
        cfg.write_text(base + "[diff]\n\trenames = false\n\tnoprefix = true\n[status]\n\trenames = false\n")
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    return request.param


def plain_ages(html: str) -> str:
    """A page's words with each clock word out of its element (`clock_words.html`), to read a sentence whole."""
    return re.sub(r'<span class="age"[^>]*>(.*?)</span>', r"\1", html)


def queue_needs(client, q: str = "") -> str:
    """The Queue page's **Alerts** and **Also for you** as `/queue` draws them (§4.5d, TD-3902): what needs the person
    and is on no card, which the Inbox page drew before."""
    got = client.get(f"/queue{q}")
    assert got.status_code == 200, got.text
    return got.text.split('<div id="qneeds">', 1)[1].split('<div id="qreview"', 1)[0]


def tab_numbers(html: str) -> tuple[int, int]:
    """The Queue tab's two numbers as a page's top bar draws them (§4.5d *The tab's two numbers*, TD-3902): the alerts,
    then everything else that needs the person; 0 where a badge is empty."""
    got = [re.search(rf'id="{name}">(\d*)</span>', html) for name in ("queuealerts", "queueneeds")]
    assert all(got), "the top bar draws both badges"
    return int(got[0][1] or 0), int(got[1][1] or 0)
