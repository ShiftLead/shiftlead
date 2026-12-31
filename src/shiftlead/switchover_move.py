"""`ao switch-over move`'s window (design §4.9e *The window*, TD-2072): its journal and the steps that write the home's
files. The journal, `~/.shiftlead/switch-over/journal.json`, holds a hash of the answers file, the window's time and
each step finished; a run starts at the first step it does not hold, and a run that finds the answers changed since
the journal began is refused, but for one holding no step past step 2, which begins again. Every step is written
so that running it twice leaves what running it once does.

Built so far: the journal and its runner, step 4 (the backup), step 5 (a host's logins from its profiles, and its
stored records), step 6 (the home's settings and `org.yml`), step 7 (every team's record at the home written stopped)
and step 8 (the marker), and undo's work on the files (*Going back*); `logins_made` is step 5's reading of what to
make, from the backup's copy of a host's profiles once the window removed its file. Steps 1, 3 and 9 are
`check_step`, `stop_step` (the agents stopped, then the check read once more) and `start_step`, each given what
reads the check and what stops and starts the agents; a step that fails once they are stopped says they are left
stopped. `window` puts the nine steps in order for `run`, step 2 refusing on the ssh nodes' reports it is given and
step 6 planning from the backup's files (`reading_at`), each step reading the answers at its own run. `agents_stop` and
`agents_start` are the host agents' own stop and start, the home's unit and each running container node's agent.
`ao switch-over move` and `ao switch-over undo` (`cli.cmd_switch_over_move`, `cli.cmd_switch_over_undo`) run these
on the home, step 2 reading each ssh node's last `switched` report from the home's host agent; `--host` and
`--rehearse` are later slices of the entry."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from sessionorc import defs, logins, paths, yamltext
from sessionorc import settings as settings_mod
from sessionorc.instants import must
from sessionorc.store import HostStore, _atomic_write

if TYPE_CHECKING:
    from shiftlead.switchover import Blocker, DirectorPlan, Login, Reading, SetPlan, TeamPlan

# the home's files the backup copies (§4.9e step 4), beside the stored session records and the home's team record
FILES = ("settings.yml", "org.yml", "hosts.yml", "profiles.yml")
# copied too where a host holds one, so undo tells a `logins.yml` the move wrote from one it found (§4.9e)
LOGINS = "logins.yml"
SESSIONS = "sessions"  # the stored session records, as `paths.sessions_dir` names them
TEAMS = "host.json"  # the home's record of its teams, as `paths.host_file` names it
MARKER = re.compile(r"^cut_over\s*:")


# the window's steps as the journal names them, in order (§4.9e *The window*)
STEPS = ("check", "nodes", "stop", "back-up", "logins", "settings", "teams", "marker", "start")
HOST_STEPS = ("check", "stop", "back-up", "logins", "start")  # an ssh node's own window, `--host` (§4.9e step 2)
TEAMS_STEP = "teams"
STOP_STEP = "stop"
UNCHANGED = STEPS[:2]  # the steps that change nothing: a journal holding these alone may begin again
START_STEP = "start"
UNDOING = "undo"  # written to the journal before undo changes a file, so a run of it killed part way may run again
RECORD_FIELDS = ("profile", "login", "account")  # what undo puts back of a stored record (§4.9e *Going back*)


class MoveError(Exception):
    """A step that failed, or a run refused before any step: the words name the cause and the way on."""


class LeftStopped(MoveError):
    """Step 3 failed or refused and starting the host agents again failed too: they are left stopped, with no `stop`
    in the journal, which `run` marks (`Journal.unstarted`) so a later run's refusal says they may be stopped."""


def switch_over_dir(home: Path | None = None) -> Path:
    return (home or paths.home()) / "switch-over"


def journal_file(home: Path | None = None) -> Path:
    return switch_over_dir(home) / "journal.json"


def backup_dir(home: Path | None = None) -> Path:
    """`~/.shiftlead/switch-over/before/` (§4.9e step 4)."""
    return switch_over_dir(home) / "before"


def wrote_dir(home: Path | None = None) -> Path:
    """`~/.shiftlead/switch-over/wrote/`: a copy of each host's `logins.yml` as step 5 wrote it, by the host's path
    under the home, kept apart from the backup (whose every `logins.yml` undo puts back), so `undo_lost` can name each
    login changed since (§4.9e *Going back*, TD-2355)."""
    return switch_over_dir(home) / "wrote"


NO_ANSWERS = "none"  # the journal's answers on a fresh home's window, moved with no answers file (no hash is this)


def fresh_window(answers: Path, home: Path | None = None) -> bool:
    """Whether a window begun on a fresh home stands here: its journal holds `NO_ANSWERS` and no answers file has been
    written since. A resume takes this as the fresh reading it began with, whatever a reading made now would say."""
    journal = Journal.load(journal_file(home))
    return journal is not None and journal.answers == NO_ANSWERS and not answers.exists()


def answers_hash(path: Path) -> str:
    """The answers file's hash, as the journal holds it: of its bytes, so any edit changes it."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class Journal:
    """What a window has done: the answers' hash it began with, its time (one instant every step writes, so a step
    run twice writes the same), and the steps finished, in order."""

    answers: str
    at: str
    done: list[str]
    # step 3 failed or refused and could not start the host agents again, so they may be stopped with no `stop` here
    unstarted: bool = False

    @classmethod
    def load(cls, path: Path) -> Journal | None:
        """The journal, or None where no window has begun. One that does not read is refused rather than taken as
        none, since a run from step 1 over a window half done would back up the moved files over the old ones."""
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            raise MoveError(f"{path} cannot be read ({e}): put it back as it was, or undo and begin again") from e
        if (
            not isinstance(raw, Mapping)
            or not isinstance(raw.get("answers"), str)
            or not isinstance(raw.get("at"), str)
        ):
            raise MoveError(f"{path} is not a window's journal: put it back as it was, or undo and begin again")
        done = raw.get("done", [])
        if not isinstance(done, list):
            raise MoveError(f"{path} holds no list of steps done: put it back as it was, or undo and begin again")
        return cls(str(raw["answers"]), str(raw["at"]), [str(s) for s in done], raw.get("unstarted") is True)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        got: dict[str, Any] = {"answers": self.answers, "at": self.at, "done": self.done}
        if self.unstarted:
            got["unstarted"] = True
        _atomic_write(path, json.dumps(got, indent=1))


def asked_file(home: Path | None = None) -> Path:
    """`~/.shiftlead/switch-over/asked.json`: each host registry the window asked for a team placed on another host,
    kept for the window's journal, so a run resumed with the host agents stopped lands such a team as the first run
    did (§4.9e *The window* step 6, TD-2395)."""
    return switch_over_dir(home) / "asked.json"


def asked_repos(home: Path | None = None) -> dict[str, list[str]]:
    """The host registries this window asked (`asked_file`), by host: none where no window has begun, or where the file
    was kept for another window's journal (its `at` not the journal's)."""
    try:
        journal = Journal.load(journal_file(home))
    except MoveError:
        return {}
    raw = _read_json(asked_file(home)) if journal is not None else None
    if not raw or raw.get("at") != journal.at or not isinstance(got := raw.get("repos_of"), Mapping):
        return {}
    return {str(h): [str(r) for r in v] for h, v in got.items() if isinstance(v, list)}


def keep_asked(host: str, repos: Sequence[str], home: Path | None = None) -> None:
    """Keep what `host`'s registry answered for this window (`asked_file`); nothing where no window has begun."""
    try:
        journal = Journal.load(journal_file(home))
    except MoveError:
        return
    if journal is None:
        return
    kept = {**asked_repos(home), host: list(repos)}
    _atomic_write(asked_file(home), json.dumps({"at": journal.at, "repos_of": kept}, indent=1))


def unasked_way_past(host: str, home: Path | None = None) -> str | None:
    """What a refusal adds where a window has begun and kept no answer of `host`'s registry, which cannot be asked now
    (the host agents stopped): before the backup, the checkout's path under the repo's heading in `org.yml`; after it,
    whose `org.yml` step 6 reads, an undo and a new window (§4.9e *The window*, TD-2390). None where no window has
    begun."""
    try:
        journal = Journal.load(journal_file(home))
    except MoveError:
        return None
    if journal is None:
        return None
    if STEPS[3] in journal.done:  # the backup
        return f"this window kept no answer of {host}'s registry: run ao switch-over undo, then begin a new window"
    return (
        f"this window kept no answer of {host}'s registry: write the checkout's path on {host} under the repo's "
        "heading in org.yml (a project's `repos:`, added where the repo has none), then run ao switch-over move again"
    )


@dataclass(frozen=True)
class Step:
    """One step of the window: its name in the journal, and what it does, given the journal (for the window's time)."""

    name: str
    run: Callable[[Journal], None]


def run(  # noqa: C901 — TD-3726
    steps: Sequence[Step],
    answers: Path,
    home: Path | None = None,
    now: datetime | None = None,
    *,
    fresh: bool = False,
) -> Journal:
    """Run the window's steps from the first the journal does not hold, writing each to the journal as it finishes.
    Refused, with nothing run, where the journal holds an undo that stopped part way (`UNDOING`), or where its answers'
    hash is not the file's once it holds step 3; before step 3 nothing has changed, so a run that finds the answers
    changed begins the journal again, from step 1 with a new time (TD-2389); a step that raises stops the run,
    its name and cause in a `MoveError`, and the steps before it stay written. A `fresh` home (`switchover.fresh`) is
    moved with no answers file, the journal holding `NO_ANSWERS` for its hash, so an answers file written under the
    window refuses the resume as a changed one does, or begins the window again where it holds no step past step 2.
    The journal's `unstarted` mark, set where step 3 could not start the host agents again, is dropped once step 3
    starts them again or is written."""
    path = journal_file(home)
    journal = Journal.load(path)
    fresh = fresh or fresh_window(answers, home)
    try:
        digest = NO_ANSWERS if fresh and not answers.exists() else answers_hash(answers)
    except OSError as e:
        said = _left_stopped(journal) if journal is not None else ""
        raise MoveError(
            f"the answers file {answers} cannot be read ({e}): run ao switch-over check --answers{said}"
        ) from e
    if journal is not None and UNDOING in journal.done:
        raise MoveError(
            "an undo of this window stopped part way, so its files are half put back: run ao switch-over undo again "
            "to finish it, then begin a new window (design §4.9e The window)"
        )
    if journal is None or (journal.answers != digest and set(journal.done) <= set(UNCHANGED)):
        # no window yet, or one refused at step 1, 2 or 3 with nothing changed: it begins (again) from step 1
        at = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        journal = Journal(digest, at, [], journal is not None and journal.unstarted)
        journal.save(path)
    elif journal.answers != digest:
        raise MoveError(
            f"{answers} changed since this window began: put it back as it was, or run ao switch-over undo "
            "and begin a new window (design §4.9e The window)"
        )
    for step in steps:
        if step.name in journal.done:
            continue
        try:
            step.run(journal)
        except LeftStopped as e:
            journal.unstarted = True
            journal.save(path)
            raise MoveError(str(e)) from e
        except MoveError as e:
            # step 3 started the agents again and says so: they are not left stopped; where systemd could not be
            # asked, it stopped and started nothing, so an earlier step 3's mark stands and is said (TD-2420)
            if step.name == STOP_STEP and not isinstance(e, SystemdNotAsked):
                if journal.unstarted:
                    journal.unstarted = False
                    journal.save(path)
                raise

            raise MoveError(f"{e}{_left_stopped(journal)}") from e
        except Exception as e:  # noqa: BLE001 — every failure of a step is told the same way, naming it
            raise MoveError(f"step {step.name!r} failed: {e}{_left_stopped(journal)}") from e
        journal.done.append(step.name)
        if step.name == STOP_STEP:
            journal.unstarted = False  # the stop written now says what the mark said
        journal.save(path)
    return journal


LEFT_STOPPED = (
    "; the host agents are left stopped: run ao switch-over move again, or ao switch-over undo, either of which "
    "starts them"
)


# not *move again*, as `LEFT_STOPPED` says: a window begun again (TD-2389) reads steps 1 and 2 with the agents
# stopped, and step 2 asks the home's agent for each ssh node's report, so on a home with an ssh node a move alone
# never reaches step 3 (TD-2402); undo, or a start by hand first, works in every state the mark is set in
MAY_BE_STOPPED = (
    "; the host agents may be left stopped, an earlier step 3 having failed to start them again: run ao switch-over "
    "undo, which starts them, or start them yourself and run ao switch-over move again"
)


def _left_stopped(journal: Journal) -> str:
    """What a failed step adds where the window stopped the host agents and has not started them (§4.9e *The window*:
    a step that fails leaves them stopped and says so, with the two ways on, each of which starts them), or where an
    earlier step 3 could not start them again (`Journal.unstarted`), so they may be stopped with no `stop` written."""
    if START_STEP in journal.done:
        return ""
    if STOP_STEP in journal.done:
        return LEFT_STOPPED
    return MAY_BE_STOPPED if journal.unstarted else ""


def _refusal(blockers: Sequence[Blocker]) -> str:
    return "\n".join(f"  {b.where}: {b.what} — {b.cure}" for b in blockers)


def check_step(read: Callable[[], Sequence[Blocker]]) -> Step:
    """Step 1 (§4.9e *The window*): the check, the blockers of the day among them; `read` gives every blocker it finds.
    It refuses on any, a blocker of the day as well as one to cure beforehand, with nothing changed."""

    def go(_journal: Journal) -> None:
        found = list(read())
        if found:
            raise MoveError("the check refuses the move, and nothing has changed:\n" + _refusal(found))

    return Step(STEPS[0], go)


def stop_step(stop: Callable[[], None], start: Callable[[], None], read: Callable[[], Sequence[Blocker]]) -> Step:
    """Step 3 (§4.9e *The window*): stop the host agents, the home's and each container node's (`stop`), then read the
    check once more, now that the stopped agents can start nothing: a first-shape schedule may have started a team
    since the wind-down. Where it finds a blocker, the stop or the reading fails, the agents are started again
    (`start`) and the move refuses, with nothing changed; the step is not written, so the next run stops them and
    reads it again. Where starting them again fails too, the refusal says they are left stopped,
    with the two ways on."""

    def back(why: str) -> MoveError:
        try:
            start()
        except Exception as e:  # noqa: BLE001 — the refusal keeps its own cause beside this one
            return LeftStopped(
                f"{why}; starting the host agents again failed ({e}): they are left stopped: run ao switch-over move "
                "again, or ao switch-over undo, either of which starts them"
            )
        return MoveError(f"{why}; the host agents are started again and nothing has changed")

    def go(_journal: Journal) -> None:
        try:
            stop()
        except SystemdNotAsked as e:  # asked of the home's unit first, before any agent is stopped: none is started
            raise SystemdNotAsked(f"{e}; nothing has changed") from e
        except Exception as e:  # noqa: BLE001 — some agents may be stopped already
            raise back(f"stopping the host agents failed ({e})") from e
        try:
            found = list(read())
        except Exception as e:  # noqa: BLE001 — told as any refusal here is
            raise back(f"the check, read once more with the host agents stopped, cannot be read ({e})") from e
        if found:
            raise back("the check, read once more with the host agents stopped, refuses the move:\n" + _refusal(found))

    return Step(STOP_STEP, go)


def start_step(start: Callable[[], None]) -> Step:
    """Step 9 (§4.9e *The window*): start the host agents again, the home's and each container node's."""
    return Step(START_STEP, lambda _journal: start())


# The host agents' own stop and start (steps 3 and 9): the home's, its user unit, and each container node's, inside
# its container by its pidfile. The home's goes first and comes back last, since its supervision of the container
# nodes (§4.4a) would start a node's agent the window has stopped, or a second one beside the one it starts.

AGENT_UNIT = "shiftlead-agent.service"  # `service.UNITS`' agent, the home's host agent (§4.7 `ao service`)


class SystemdNotAsked(MoveError):
    """The user's systemd could not be asked (no bus), so whether a unit serves the home is not known: never read as
    no unit (design §4.1, §4.9e step 3, TD-2420). Raised before the unit is stopped or started, so nothing changed."""


def _systemctl(*args: str) -> subprocess.CompletedProcess[str]:
    from shiftlead import service

    try:
        return service.systemctl_user(*args, timeout=120)
    except service.UserSystemdUnreachable as e:
        raise SystemdNotAsked(str(e)) from e


def _unit_loaded(systemctl: Callable[..., subprocess.CompletedProcess[str]]) -> bool:
    cp = systemctl("show", "-p", "LoadState", "--value", AGENT_UNIT)
    return cp.returncode == 0 and cp.stdout.strip() == "loaded"


def _unit(systemctl: Callable[..., subprocess.CompletedProcess[str]], verb: str) -> None:
    cp = systemctl(verb, AGENT_UNIT)
    if cp.returncode != 0:
        why = (cp.stderr or cp.stdout or "").strip() or f"exit {cp.returncode}"
        raise MoveError(f"systemctl --user {verb} {AGENT_UNIT} failed: {why}")


def _answers_at(sock: Path) -> bool:
    """Whether a host agent answers on `sock`: one connect, no wait. No socket file, or one nobody listens on, is no
    answer; any other failure to connect (a path too long, no permission) cannot tell, and refuses."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(str(sock))
    except (FileNotFoundError, ConnectionRefusedError):
        return False
    except OSError as e:
        raise MoveError(f"whether a host agent answers on {sock} cannot be read ({e})") from e
    finally:
        s.close()
    return True


def _unit_home(systemctl: Callable[..., subprocess.CompletedProcess[str]]) -> Path:
    """The home the agent's unit serves: the `SHIFTLEAD_HOME` its environment names, else the default home. Read from
    the unit, never from this process's own `SHIFTLEAD_HOME`, which a scratch home sets to itself."""
    cp = systemctl("show", "-p", "Environment", "--value", AGENT_UNIT)
    if cp.returncode != 0:
        why = (cp.stderr or cp.stdout or "").strip() or f"exit {cp.returncode}"
        raise MoveError(f"which home {AGENT_UNIT} serves cannot be read: {why}")
    for word in shlex.split(cp.stdout.strip()):
        if word.startswith("SHIFTLEAD_HOME="):
            return Path(word.split("=", 1)[1]).expanduser()
    return paths.DEFAULT_HOME.expanduser()


def _units_home(root: Path, systemctl: Callable[..., subprocess.CompletedProcess[str]]) -> bool:
    """Whether the window's home is the one the loaded unit serves: a move of another (a scratch home, a test's)
    never stops or starts the unit, which would take down the live agent."""
    return _unit_loaded(systemctl) and root.resolve() == _unit_home(systemctl).resolve()


def _running_nodes(nodes: Mapping[str, Any], r: Any) -> list[tuple[Any, str, str]]:
    """Each container node whose container runs, with its container and user; one with none, or stopped, has no
    agent to stop or start (the home's supervision brings it up once it is back, §4.4a)."""
    from sessionorc import containers

    out = []
    for _name, n in sorted(nodes.items()):
        if got := containers.running(n, r):
            out.append((n, *got))
    return out


def agents_stop(
    nodes: Mapping[str, Any] | None = None,
    *,
    home: Path | None = None,
    runner: Any = None,
    systemctl: Callable[..., subprocess.CompletedProcess[str]] = _systemctl,
    say: Callable[[str], None] = lambda _line: None,
) -> None:
    """Step 3's stop (§4.9e *The window*): the home's host agent, its user unit, then each running container node's.
    A home with no unit (a scratch home whose agent the person runs) stops nothing of its own; either way the move
    refuses while an agent still answers on the home's socket, since a tick of it would write under the move. The
    unit is this host's own home's: a window on any other home (`home` not `paths.home()`) never touches it."""
    from sessionorc import containers

    root = home or paths.home()
    if _units_home(root, systemctl):
        _unit(systemctl, "stop")
    else:
        say(f"no {AGENT_UNIT} serves {root}: its host agent is not stopped by the move")
    sock = root / "agent.sock"
    if _answers_at(sock):
        raise MoveError(f"a host agent still answers on {sock}, run by no unit the move stops: stop it, then run again")
    if nodes is None:
        nodes = containers.container_nodes()
    if not nodes:
        return
    r = runner or containers.Runner()
    for n, cid, user in _running_nodes(nodes, r):
        containers.stop_agent(r, cid, user)
        if containers.agent_pid(r, cid, user) is not None:
            raise MoveError(f"the host agent in container node {n.name} did not stop")


def agents_start(
    nodes: Mapping[str, Any] | None = None,
    *,
    home: Path | None = None,
    runner: Any = None,
    systemctl: Callable[..., subprocess.CompletedProcess[str]] = _systemctl,
    say: Callable[[str], None] = lambda _line: None,
) -> None:
    """Step 9's start (§4.9e *The window*), and the start of a refused or failed step 3: each running container
    node's agent that is not alive, then the home's unit. Starting what runs does nothing, so a second start is the
    first's. A home with no unit is told to start its agent itself."""
    from sessionorc import containers

    if nodes is None:
        nodes = containers.container_nodes()
    if nodes:
        r = runner or containers.Runner()
        for n, cid, user in _running_nodes(nodes, r):
            if containers.agent_pid(r, cid, user) is None:
                containers.start_agent(n, r, cid, user)
    root = home or paths.home()
    if _units_home(root, systemctl):
        _unit(systemctl, "start")
    else:
        say(f"no {AGENT_UNIT} serves {root}: start its host agent yourself")


def back_up(home: Path | None = None, extra: Iterable[Path] = ()) -> Path:
    """Step 4: copy the home's four files, its stored session records and its record of its teams to the backup,
    with `extra`'s directories (a container node's home, by its path under the home) copied the same way. A run that
    finds the copy leaves it as it is; the copy is made beside it and renamed into place, so a run killed half way
    leaves none, and the next run makes it whole."""
    root = home or paths.home()
    dest = backup_dir(root)
    nodes = [Path(w) for w in extra if Path(w) != root]
    if outside := [str(w) for w in nodes if not w.is_relative_to(root)]:
        raise MoveError(f"a container node's home lies under the home's, not at {', '.join(outside)}")
    if dest.is_dir():
        return dest
    part = dest.with_name(dest.name + ".part")
    if part.exists():
        shutil.rmtree(part)
    part.mkdir(parents=True)
    copy_homes(root, nodes, part)
    os.replace(part, dest)
    return dest


def copy_homes(root: Path, nodes: Iterable[Path], into: Path) -> None:
    """Copy the four files, `logins.yml`, the teams' record and the stored session records of the home at `root` and
    of each container node's home in `nodes` (each under `root`) into `into`, each at its path under `root`: what the
    backup holds (step 4), and the copy a rehearsal runs on."""
    for where in (root, *nodes):
        to = into / Path(where).relative_to(root)
        to.mkdir(parents=True, exist_ok=True)
        for name in (*FILES, LOGINS, TEAMS):
            if (Path(where) / name).is_file():
                shutil.copy2(Path(where) / name, to / name)
        if (Path(where) / SESSIONS).is_dir():
            shutil.copytree(Path(where) / SESSIONS, to / SESSIONS)


PROFILES = "profiles.yml"


def profiles_read(path: Path, home: Path | None = None) -> Path:
    """The profiles file step 5 reads for a host whose file is `path`: `path` itself while it stands, else the
    backup's copy of it, so a run that resumes at step 5 with `profiles.yml` already removed reads the profiles the
    window found (§4.9e step 5). Where neither is a file (a host that had no profiles), `path`."""
    root = home or paths.home()
    if path.is_file() or not path.is_relative_to(root):
        return path
    kept = backup_dir(root) / path.relative_to(root)
    return kept if kept.is_file() else path


def logins_made(
    host: str,
    answers: Mapping[str, Any] | None,
    home: Path | None = None,
    *,
    nodes: Mapping[str, Any] | None = None,
    salt: bytes | None = None,
    adapter_of: Callable[[str], Any] | None = None,
) -> tuple[list[Login], dict[str, list[Login]], list[Blocker]]:
    """What step 5 makes: the home's logins from its profiles and each container node's from its own, named by the
    answers, with the blockers the check gives them (§4.2b *What the switch-over makes*). Each host's profiles are
    read where `profiles_read` finds them, so a run that resumes after a host's `profiles.yml` went reads the backup's
    copy and makes the logins the first run made. `nodes` is `containers.container_nodes()`'s, by name."""
    from shiftlead import profiles as profiles_mod
    from shiftlead import switchover

    root = home or paths.home()
    profs, _default = profiles_mod.load(profiles_read(root / PROFILES, root), with_logins=False)
    made, blockers = switchover.host_logins(
        host, profs, names=switchover.names_of(answers, host), salt=salt, adapter_of=adapter_of
    )
    blockers += switchover.unnamed(host, made, answers)
    node_made, more = switchover.node_logins(
        answers, nodes=nodes, salt=salt, adapter_of=adapter_of, profiles_at=lambda p: profiles_read(p, root)
    )
    return made, node_made, blockers + more


def models_left(
    host: str,
    answers: Path,
    home: Path | None = None,
    *,
    nodes: Mapping[str, Any] | None = None,
    adapter_of: Callable[[str], Any] | None = None,
) -> list[str]:
    """What a finished window's result says of the models its logins do not carry (§4.2b *What the switch-over makes*):
    per host and login, `switchover.uncarried`'s lines, read from the backup's copy of the profiles, so a run that
    resumed past step 5 says them too. The window is done by now, so a reading that fails is a line, never an error."""
    from shiftlead import switchover

    try:
        doc, _ = switchover.read_answers(answers)
        made, node_made, _ = logins_made(host, doc, home, nodes=nodes, adapter_of=adapter_of)
    except Exception as e:  # noqa: BLE001 — the window is written; what it cannot say must not read as its failure
        return [f"the models the old profiles named cannot be read: {e}"]
    return [
        f"{at}: login {login.key}: {line}"
        for at, got in [(host, made), *node_made.items()]
        for login in got
        for line in switchover.uncarried(login)
    ]


def login_entry(login: Login) -> dict[str, Any]:
    """One login as `logins.yml` holds it (§4.2b *What the switch-over makes*): its folder as the check resolved it
    (a profile's `config_dir`, else the tool's default home, written out), its account the key its profiles'
    launches read today, unchanged (left out where that is the login's own key, which `logins.account_of` reads in
    its absence), and the settings its profiles share. It carries no pin: only the person sets one (TD-2771)."""
    entry: dict[str, Any] = {"folder": str(login.folder)}
    account = login.keys[0] if login.keys else None
    if account and account != login.key:
        entry["account"] = account
    for k, v in login.settings.items():
        if k in logins.SETTINGS and v not in (None, [], {}, ""):
            entry[k] = v
    return entry


def host_logins(made: Iterable[Login], home: Path | None = None, window: Path | None = None) -> dict[str, Any]:
    """Step 5's first half, for one host: `logins.yml` written with a login per folder `made` holds, then
    `profiles.yml` removed — in that order, so a run killed between the two finds the profiles in the backup's copy
    (the caller reads them there once the file is gone, §4.9e step 5). No folder is moved or renamed. A login the file
    holds already is kept as it is, so a run that resumes here writes what the first wrote and a host that held a
    `logins.yml` before the window keeps what the person wrote in it. The two files are committed at the home as one
    change, and a copy of the file as written kept under `wrote_dir` of `window` (the home whose window it is; a
    container node's host passes the home's, `home` being the node's), for `undo_lost`. Returns the file as written,
    which `records_moved` reads."""
    root = home or paths.home()
    window = window or root
    if not root.is_relative_to(window):
        raise MoveError(f"a container node's home lies under the home's, not at {root}")
    data = logins.load(root) or logins.empty()
    added = []
    for login in made:
        if login.key not in data["logins"]:
            data["logins"][login.key] = login_entry(login)
            added.append(login.key)
    p = root / logins.LOGINS_FILE
    out = {part: {k: logins._clean(v) for k, v in sorted(data.get(part, {}).items())} for part in logins.empty()}
    text = yaml.safe_dump(out, sort_keys=False, allow_unicode=True)
    # the copy first and once: a run killed between the two writes leaves no logins.yml without its copy, and a
    # resumed step 5 keeps the first run's copy, so an edit made between the kill and the resume is still named
    kept = wrote_dir(window) / root.relative_to(window) / logins.LOGINS_FILE
    if not kept.is_file():
        kept.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(kept, text)
    _atomic_write(p, text)
    (root / PROFILES).unlink(missing_ok=True)
    words = ", ".join(added) or "none new"
    defs.commit(
        f"switch-over: logins from profiles ({words}); profiles.yml removed"[:200],
        home=root,
        files=(logins.LOGINS_FILE, PROFILES),
    )
    return data


def records_moved(
    made: Iterable[Login], sessions: Path | None = None, data: Mapping[str, Any] | None = None
) -> list[str]:
    """Step 5's second half: each stored record gets the `login` and `account` it ran under and its `profile`
    rewritten to that login's name (§4.9e *A record's `profile`*). A record's login is the one made from its profile
    (`default` where it names none) on a folder of its own adapter's; a record whose profile made no login (a `shell`
    profile's, an unregistered adapter's) is left as it is, and so is one that holds a `login` already, so a run that
    resumes here writes what the first wrote. Each file is edited as JSON, so every other field is kept. `data` is the
    host's `logins.yml` as `host_logins` wrote it: a login it holds gives the record its account and its name as a
    profile (`logins.account_of`, `logins.profile_name`), so a login the file held before the window is read as it
    stands. Returns the ids rewritten."""
    root = sessions or paths.sessions_dir()
    made = list(made)
    names = [lg.name for lg in made]
    by: dict[tuple[str, str], Login] = {}
    for lg in made:
        for prof in lg.profiles:
            by.setdefault((lg.tool, prof), lg)
    out: list[str] = []
    for p in sorted(root.glob("*.json")) if root.is_dir() else ():
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # a half-written or foreign file is passed over, as the store passes it
        if not isinstance(rec, dict) or rec.get("login"):
            continue
        lg = by.get((str(rec.get("adapter") or ""), str(rec.get("profile") or "default")))
        if lg is None:
            continue
        rec["login"] = lg.key
        entry = (data or {}).get("logins", {}).get(lg.key)
        if isinstance(entry, Mapping):
            rec["account"] = logins.account_of(lg.key, entry)
            rec["profile"] = logins.profile_name(data, lg.key)
        else:
            rec["account"] = lg.keys[0] if lg.keys else lg.key
            # the bare name, or the key where another tool's login shares it (`profile_name`'s rule)
            rec["profile"] = lg.name if names.count(lg.name) == 1 else lg.key
        _atomic_write(p, json.dumps(rec, indent=1))
        out.append(str(rec.get("id") or p.stem))
    return out


# a team's running settings, kept as they stand by step 6 (§4.9d *What the cut-over's move must produce*); `on_work`,
# `size`, `max` and the first shape's `flow` go
RUNNING = ("schedule", "until", "reserve", "balance")


def team_settings(plan: TeamPlan, held: Mapping[str, Any] | None, schedule_login: str | None) -> dict[str, Any]:  # noqa: C901 — TD-3726
    """One team's `teams.<team>` after the window, whole (§4.9d *What the cut-over's move must produce*): `repo` and
    `host` as today's definition lands it, the answers' `flow`, `logins`, `at_once`, `most` and `label`, and of `held`
    (its settings today) the running ones as they stand. A schedule's `profile:` becomes the answers' `login:`, or
    goes where they give none (its reader then starts the schedule on the list's first login, as for any switched
    team). A `balance`'s `review` line goes, and the balance with it where it was its only line."""
    if not plan.flow:
        raise MoveError(f"team {plan.name} has no flow in the answers: run ao switch-over check")
    held = held if isinstance(held, Mapping) else {}
    out: dict[str, Any] = {"repo": plan.repo, "host": plan.host, "flow": plan.flow, "logins": list(plan.logins)}
    if plan.label:
        out["label"] = plan.label
    if plan.at_once:
        out["at_once"] = dict(plan.at_once)
    if plan.most is not None:
        out["most"] = plan.most
    for key in RUNNING:
        if held.get(key) is not None:
            out[key] = held[key]
    bal = out.get("balance")
    if isinstance(bal, Mapping):
        # the reader's-queue line has no seat to read after the cut-over and is dropped by it (§4.9d *Holds new
        # work*, TD-2540); a balance left with no line is no balance
        bal = {k: v for k, v in bal.items() if k != "review"}
        if bal:
            out["balance"] = bal
        else:
            out.pop("balance")
    rule = out.get("schedule")
    if isinstance(rule, Mapping):
        rule = {k: v for k, v in rule.items() if k != "profile"}
        if schedule_login:
            rule["login"] = schedule_login
        out["schedule"] = rule
    return out


def schedule_login(answers: Mapping[str, Any] | None, team: str) -> str | None:
    """The answers' `teams.<team>.schedule_login`, where they give one."""
    pick = ((answers or {}).get("teams") or {}).get(team)
    word = pick.get("schedule_login") if isinstance(pick, Mapping) else None
    return word.strip() if isinstance(word, str) and word.strip() else None


def home_settings(  # noqa: C901 — TD-3726
    plans: Iterable[TeamPlan],
    builtins: SetPlan,
    director: DirectorPlan | None,
    answers: Mapping[str, Any] | None,
    *,
    settings_path: Path | None = None,
    org_path: Path | None = None,
) -> None:
    """Step 6: the home's settings. In `settings.yml`, every team's `teams.<team>` whole (`team_settings`), the one
    built-in set `builtins.default` from the answers, and `sweep.profile` dropped; a team the plans do not name is
    left as it is. In `org.yml`, the `teams:` block and each `roles:` entry's `profile:` removed, and where the file
    defines the director, `director.model` and `director.logins` written from the answers and `director.profile`
    removed. The plans are read from the org as it was (on a resume, the backup's copy), so a run that resumes here
    writes what the first wrote. Both files are written whole, as the host agent's own writes write them: the
    backup holds them as the person left them, comments and all."""
    plans = list(plans)
    spath = settings_path or settings_mod.settings_file()
    doc = settings_mod.read(spath)
    if doc is None and spath.exists():
        raise MoveError(f"{spath} does not read: mend it in the old shape, or undo")
    doc = doc or {}
    opath = org_path or paths.home() / "org.yml"
    try:
        text = opath.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = None
    org = (yamltext.load(text) or {}) if text is not None else None
    if org is not None and not isinstance(org, dict):
        raise MoveError(f"{opath} is not a mapping: mend it in the old shape, or undo")
    defined = org is not None and org.get("director") is not None
    if defined and (director is None or not director.model or not director.logins):
        raise MoveError("org.yml defines a director and the answers give it no model and logins")
    for plan in plans:  # every refusal before the first write
        if not plan.flow:
            raise MoveError(f"team {plan.name} has no flow in the answers: run ao switch-over check")
    held = doc.get("teams") if isinstance(doc.get("teams"), dict) else {}
    teams = dict(held)
    for plan in plans:
        teams[plan.name] = team_settings(plan, held.get(plan.name), schedule_login(answers, plan.name))
    if teams:
        doc["teams"] = teams
    sets = doc.get("builtins") if isinstance(doc.get("builtins"), dict) else {}
    held_default = sets.get("default") if isinstance(sets.get("default"), dict) else {}
    default = {"models": dict(builtins.models), "logins": list(builtins.logins)}
    if held_default.get("label"):
        default["label"] = held_default["label"]
    doc["builtins"] = {**sets, "default": default}
    sweep = doc.get("sweep")
    if isinstance(sweep, dict):
        sweep.pop("profile", None)
    settings_mod.save(doc, spath)

    if org is None:
        return
    org.pop("teams", None)
    roles = org.get("roles")
    for role in roles.values() if isinstance(roles, dict) else ():
        if isinstance(role, dict):
            role.pop("profile", None)
    seat = org.get("director")
    if seat is not None and director is not None:
        seat = dict(seat) if isinstance(seat, Mapping) else {}
        seat.pop("profile", None)
        seat["model"] = director.model
        seat["logins"] = list(director.logins)
        org["director"] = seat
    _atomic_write(opath, yaml.safe_dump(org, sort_keys=False, default_flow_style=False))


def teams_stopped(teams: Iterable[str], at: str, store: HostStore | None = None) -> dict[str, Any]:
    """Step 7: every team's record at the home written `stopped: {at, by: person}` with no started mark, so no
    schedule starts a team before the person's Start: the teams `teams` names (the answers') and every team the record
    already holds. `at` is the window's time, so a run that resumes here writes what the first wrote; the rest of a
    team's record is kept."""
    store = store or HostStore()
    rec = store.load()
    host_teams = rec.setdefault("teams", {})
    for team in dict.fromkeys([*teams, *host_teams]):
        entry = host_teams.get(team)
        if not isinstance(entry, dict):
            entry = host_teams[team] = {}
        entry.pop("started", None)
        entry["stopped"] = {"at": at, "by": "person"}
    store.save(rec)
    return rec


def marker(at: str, path: Path | None = None) -> None:
    """Step 8: `cut_over: <date>` at the top of `settings.yml`, the date the window's. The file's other lines are kept
    as written, comments with them; a marker already there is replaced in place by the one line at the top, so a run
    that resumes here writes what the first wrote."""
    p = path or paths.home() / "settings.yml"
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    kept = [line for line in text.splitlines(keepends=True) if not MARKER.match(line)]
    if kept and not kept[-1].endswith("\n"):
        kept[-1] += "\n"
    line = f"cut_over: '{must(at).date().isoformat()}'\n"
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, line + "".join(kept))


def answer_teams(answers: Mapping[str, Any] | None) -> list[str]:
    """The teams the answers name, in their order: the ones step 7 writes stopped."""
    teams = (answers or {}).get("teams")
    return [str(t) for t in teams] if isinstance(teams, Mapping) else []


def reading_at(
    root: Path,
    answers: Path,
    *,
    host: str,
    repos: Iterable[str | Path],
    aggregate: Callable[[Any], Any] | None = None,
    home: Path | None = None,
    nodes: Mapping[str, Any] | None = None,
    salt: bytes | None = None,
    adapter_of: Callable[[str], Any] | None = None,
) -> Reading:
    """The check read of the home as it was: `org.yml`, `settings.yml` and `profiles.yml` from `root` (the backup,
    so a run that resumes at step 6 plans from the files the window found, not the ones it wrote), each container
    node's profiles where `profiles_read` finds them, and no record or team record, so no blocker of the day.
    `aggregate` adds the repos' teams to the org file's (`ao org`'s aggregate), as the check's org has them. `home`
    is the window's home, the one `window` was given: a node's profiles are found in its backup by their path under
    it."""
    from shiftlead import org as orgmod
    from shiftlead import profiles as profiles_mod
    from shiftlead import switchover

    org = orgmod.load(root / "org.yml")
    if aggregate is not None:
        org = aggregate(org)
    org = orgmod.with_settings(org, settings_mod.teams(settings_mod.read(root / "settings.yml") or {}))
    profs, default = profiles_mod.load(root / PROFILES, with_logins=False)
    return switchover.reading(
        org,
        profs,
        default,
        host=host,
        repos=repos,
        answers_path=answers,
        records={},
        nodes=nodes,
        profiles_at=lambda p: profiles_read(p, home),
        salt=salt,
        adapter_of=adapter_of,
        profiles_path=root / PROFILES,
    )


def _beforehand(blockers: Iterable[Blocker], step: str) -> None:
    """Refuse a step on a blocker to cure beforehand, which step 1 passed with these answers: one now is a file
    changed under the window, told as the check tells it."""
    if bad := [b for b in blockers if not b.day]:
        raise MoveError(f"step {step!r}: the check now refuses the move:\n" + _refusal(bad))


def window(  # noqa: C901 — TD-3726
    answers: Path,
    read: Callable[[], Reading],
    as_it_was: Callable[[Path], Reading],
    stop: Callable[[], None],
    start: Callable[[], None],
    *,
    host: str,
    home: Path | None = None,
    nodes: Mapping[str, Any] | None = None,
    ssh: Callable[[], Sequence[Blocker]] = tuple,
    salt: bytes | None = None,
    adapter_of: Callable[[str], Any] | None = None,
    fresh: bool = False,
) -> list[Step]:
    """The window's nine steps, in order, for `run` (§4.9e *The window*). `read` is the check on the home as it stands
    (steps 1 and 3), `as_it_was` the check of the backup's files at the path it is given (`reading_at`, step 6),
    `stop` and `start` the home's and each container node's host agents, `ssh` the blockers of each ssh node not
    reporting `switched` (step 2), `nodes` the container nodes by name (`containers.container_nodes()`'s), whose homes
    the backup, the logins and the records steps move beside the home's. Every step reads the answers file at its own
    run, the journal's hash holding it unchanged. A `fresh` home (`switchover.fresh`) has no answers file to read:
    step 5 writes an empty `logins.yml` (the placeholder profile's folder becomes no login), step 6 the package's
    models for the set with no login, and step 7 no team (§4.9e *A fresh home is switched by the same move*)."""
    from sessionorc import containers
    from shiftlead import switchover

    root = home or paths.home()
    if nodes is None:
        nodes = containers.container_nodes()
    node_homes = {name: Path(n.node_dir) / "home" for name, n in sorted(nodes.items())}

    def doc() -> dict[str, Any] | None:
        if fresh and not answers.exists():
            return None
        got, blockers = switchover.read_answers(answers)
        _beforehand(blockers, "answers")
        return got

    def nodes_step(_journal: Journal) -> None:
        if found := list(ssh()):
            raise MoveError("an ssh node is not switched, and nothing has changed:\n" + _refusal(found))

    def logins_step(_journal: Journal) -> None:
        if (got := doc()) is None and fresh:
            # the home was fresh when the window began, so no profiles file stood on it or on a container node
            written = [str(w / PROFILES) for w in (root, *node_homes.values()) if (w / PROFILES).is_file()]
            if written:
                one = len(written) == 1
                raise MoveError(
                    f"{', '.join(written)} {'was' if one else 'were'} written during this window, begun on a fresh "
                    f"home, and {'is left as it is' if one else 'are left as they are'}: run ao switch-over undo and "
                    f"begin a new window, or remove {'it' if one else 'them'} and run ao switch-over move again"
                )
            host_logins([], root)
            return
        made, node_made, blockers = logins_made(host, got, root, nodes=nodes, salt=salt, adapter_of=adapter_of)
        _beforehand(blockers, "logins")
        records_moved(made, root / SESSIONS, host_logins(made, root))
        for name, where in node_homes.items():
            if not where.is_dir() or not profiles_read(where / PROFILES, root).is_file():
                continue  # a node with no profiles, live or backed up, has no login to make and no file to write
            got = node_made.get(name, [])
            records_moved(got, where / SESSIONS, host_logins(got, where, window=root))

    def settings_step(_journal: Journal) -> None:
        was = as_it_was(backup_dir(root))
        _beforehand(was.blockers, "settings")
        if was.plans is None or was.builtins is None:
            raise MoveError("step 'settings': the org as it was cannot be read")
        home_settings(
            was.plans,
            was.builtins,
            was.director,
            was.answers,
            settings_path=root / "settings.yml",
            org_path=root / "org.yml",
        )

    return [
        check_step(lambda: read().blockers),
        Step("nodes", nodes_step),
        stop_step(stop, start, lambda: read().blockers),
        Step("back-up", lambda _journal: back_up(root, node_homes.values())),
        Step("logins", logins_step),
        Step("settings", settings_step),
        Step(TEAMS_STEP, lambda journal: teams_stopped(answer_teams(doc()), journal.at, HostStore(root / TEAMS))),
        Step("marker", lambda journal: marker(journal.at, root / "settings.yml")),
        start_step(start),
    ]


def host_window(
    answers: Path,
    read: Callable[[], Sequence[Blocker]],
    stop: Callable[[], None],
    start: Callable[[], None],
    *,
    host: str,
    home: Path | None = None,
    salt: bytes | None = None,
    adapter_of: Callable[[str], Any] | None = None,
) -> list[Step]:
    """An ssh node's own window, `ao switch-over move --host` on it (§4.9e *The window* step 2): its own check
    (`read`, the blockers `ao switch-over check --host` gives), then steps 3 to 5 for this host alone — its host
    agent stopped and the check read once more, its files and records backed up, its `logins.yml` written from its
    profiles named by its own answers file (its `hosts:` part alone), `profiles.yml` removed and its records given a
    login — and its agent started again, with its own journal and backup under its own home. Its agent then reports
    `switched` to the home, whose move waits for it. No team, set or director is written: those are the home's."""
    root = home or paths.home()

    def logins_step(_journal: Journal) -> None:
        from shiftlead import switchover

        got, blockers = switchover.read_answers(answers)
        _beforehand(blockers, "answers")
        made, _node_made, blockers = logins_made(host, got, root, nodes={}, salt=salt, adapter_of=adapter_of)
        _beforehand(blockers, "logins")
        records_moved(made, root / SESSIONS, host_logins(made, root))

    return [
        check_step(read),
        stop_step(stop, start, read),
        Step("back-up", lambda _journal: back_up(root)),
        Step("logins", logins_step),
        start_step(start),
    ]


# The rehearsal (§4.9e *The three commands*): the window run on a copy of the home's files in a scratch directory,
# stopping and starting nothing, refusing on a blocker to cure beforehand but not on one of the day, and printing what
# the home would hold afterwards.


@dataclass(frozen=True)
class _NodeAt:
    """A container node of the copy: its directory there, where the window reads and writes its home, and its
    directory on the home, where its login folders are read (`switchover.node_logins`)."""

    node_dir: Path
    folders: Path


def rehearse(
    answers: Path,
    into: Path,
    *,
    host: str,
    repos: Iterable[str | Path],
    aggregate: Callable[[Any], Any] | None = None,
    home: Path | None = None,
    nodes: Mapping[str, Any] | None = None,
    salt: bytes | None = None,
    adapter_of: Callable[[str], Any] | None = None,
) -> Journal:
    """Run the window's nine steps on a copy of the home made at `into` (an empty or missing directory): the home's
    files and records and each container node's home, copied as the backup copies them, and the answers file. The
    check at steps 1 and 3 is the copy's files read with no record and no team record, so no blocker of the day
    refuses; the host agents are neither stopped nor started, and no ssh node is asked. Nothing outside `into` is
    written. A refusal or a failed step is a `MoveError` that names no host agent left stopped."""
    from sessionorc import containers

    root = home or paths.home()
    if nodes is None:
        nodes = containers.container_nodes()
    if outside := [n for n, v in sorted(nodes.items()) if not Path(v.node_dir).is_relative_to(root)]:
        raise MoveError(f"a container node's home lies under the home's, not {', '.join(outside)}'s")
    homes = [Path(v.node_dir) / "home" for _n, v in sorted(nodes.items()) if (Path(v.node_dir) / "home").is_dir()]
    into.mkdir(parents=True, exist_ok=True)
    copy_homes(root, homes, into)
    copied = journal_file(into).parent / "answers.yml"
    if answers.is_file():
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(answers, copied)
    at_copy = {n: _NodeAt(into / Path(v.node_dir).relative_to(root), Path(v.node_dir)) for n, v in nodes.items()}

    def at(where: Path) -> Reading:
        return reading_at(
            where, copied, host=host, repos=repos, aggregate=aggregate, home=into, nodes=at_copy, salt=salt,
            adapter_of=adapter_of,
        )  # fmt: skip

    def nothing() -> None:
        return None

    fresh = not copied.exists() and at(into).fresh  # a copy's window is begun afresh, never resumed
    steps = window(
        copied, lambda: at(into), at, nothing, nothing, host=host, home=into, nodes=at_copy, salt=salt,
        adapter_of=adapter_of, fresh=fresh,
    )  # fmt: skip
    try:
        return run(steps, copied, into, fresh=fresh)
    except MoveError as e:
        raise MoveError(str(e).replace(LEFT_STOPPED, "")) from e


def rehearsal_lines(into: Path, home: Path | None = None) -> list[str]:  # noqa: C901 — TD-3726
    """What a rehearsal at `into` leaves the home holding, beside the home at `home` as it stands: each file the
    window wrote or removed there and on each container node's home, in full, its paths read as the home's; the
    teams written stopped; and how many stored records took a login."""
    root = home or paths.home()
    out: list[str] = []
    for where in [into, *sorted(d for d in into.glob("nodes/*/home") if d.is_dir())]:
        rel = where.relative_to(into)

        def name_of(f: str, rel: Path = rel) -> str:
            return f if rel == Path(".") else f"{rel}/{f}"

        for f in ("settings.yml", "org.yml", LOGINS):
            now, was = where / f, root / rel / f
            if now.is_file() and (not was.is_file() or now.read_text() != was.read_text()):
                text = now.read_text().replace(str(into), str(root))
                out += [f"--- {name_of(f)} ---", *text.rstrip("\n").splitlines()]
        if (root / rel / PROFILES).is_file() and not (where / PROFILES).exists():
            out.append(f"--- {name_of(PROFILES)}: removed ---")
        moved = 0
        for rec in sorted((where / SESSIONS).glob("*.json")):
            before = _read_json(root / rel / SESSIONS / rec.name)
            after = _read_json(rec)
            if after and after.get("login") and (before or {}).get("login") != after.get("login"):
                moved += 1
        if moved:
            out.append(f"{name_of(SESSIONS)}: {moved} stored record{'s' if moved != 1 else ''} given a login")
    teams = (_read_json(into / TEAMS) or {}).get("teams") or {}
    for team in sorted(teams):
        if isinstance(teams[team], Mapping) and isinstance(stopped := teams[team].get("stopped"), Mapping):
            out.append(f"team {team}: stopped at {stopped.get('at')} by {stopped.get('by')}")
    return out


# Going back (§4.9e *Going back*): what `ao switch-over undo` does to the files, with the host agents stopped


def _homes(backup: Path) -> list[Path]:
    """The backup's homes, by their path under it: the home's (`.`) and each container node's."""
    names = {*FILES, LOGINS, TEAMS, SESSIONS}
    found = {Path(".")}
    for p in backup.rglob("*"):
        rel = p.relative_to(backup)
        if SESSIONS in rel.parts[:-1]:
            continue
        if p.name in names:
            found.add(rel.parent)
    return sorted(found)


def _node_of(where: Path) -> str | None:
    """The container node whose home is `where` (a path under the home, `nodes/<name>/home`), or None for the home's."""
    parts = where.parts
    return parts[1] if len(parts) == 3 and parts[0] == "nodes" and parts[2] == "home" else None


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def undo_refusal(
    journal: Journal | None,
    teams: Iterable[str] = (),
    alive: Callable[[dict[str, Any]], bool] = lambda rec: False,
    home: Path | None = None,
) -> str | None:
    """Why undo is refused, or None (§4.9e *Going back*): no window to undo; a team started since the cut-over,
    read only where the journal holds step 7 — a team the move wrote (`teams`, the answers', and every team the
    backup's record holds) whose record is not the one it wrote, `by` and `at` alike, or carries a started mark; a
    session launched since the window began (a record the backup does not hold, or holds with another `created`, a
    session made again under that id) that `alive` says is alive. A team
    made since the window does not refuse it."""
    root = home or paths.home()
    if journal is None:
        return "no switch-over window to undo: there is no journal"
    if UNDOING in journal.done:
        return None  # an undo killed part way: its files are half put back, and only running it again mends them
    backup = backup_dir(root)
    if not backup.is_dir():
        return None  # a window stopped before its backup has changed nothing
    if TEAMS_STEP in journal.done:
        was = _read_json(backup / TEAMS) or {}
        moved = dict.fromkeys([*teams, *(was.get("teams") or {})])
        now = (_read_json(root / TEAMS) or {}).get("teams") or {}
        wrote = {"at": journal.at, "by": "person"}
        for team in moved:
            entry = now.get(team)
            if not isinstance(entry, Mapping) or entry.get("stopped") != wrote or entry.get("started"):
                return (
                    f"team {team} has been started since the cut-over: after the first Start the only way is "
                    "forward, by fixing what is wrong (design §4.9e Going back)"
                )
    for where in _homes(backup):
        # a record replaced or resumed under an id the backup holds is a new one: its `created` is not the copy's
        held = {p.stem: (_read_json(p) or {}).get("created") for p in (backup / where / SESSIONS).glob("*.json")}
        for p in sorted((root / where / SESSIONS).glob("*.json")):
            rec = _read_json(p)
            if rec is not None and (p.stem not in held or rec.get("created") != held[p.stem]) and alive(rec):
                return f"session {rec.get('name') or p.stem} was launched since the cut-over and is alive: end it first"
    return None


def _logins_doc(path: Path) -> dict[str, Any] | None:
    """A `logins.yml` read for `undo_lost`: its parts by name, None where there is no file; one that does not parse
    raises `ValueError`."""
    if not path.is_file():
        return None
    try:
        raw = yamltext.load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise ValueError(str(e)) from e
    if not isinstance(raw, Mapping):
        raise ValueError("it is not a mapping")
    return {part: dict(raw.get(part) or {}) if isinstance(raw.get(part), Mapping) else {} for part in logins.empty()}


def _logins_lost(where: Path, now: Path, base: Path) -> list[str]:
    """Each login of a host's `logins.yml` (`now`) added, changed, removed or forgotten since `base`, the file as
    step 5 wrote it or, before step 5, as the backup holds it; each account added, changed or removed the same way."""
    shown_at = where / LOGINS
    try:
        got, was = _logins_doc(now), _logins_doc(base)
    except ValueError as e:
        return [f"{shown_at}: cannot be read ({e}), and undo puts it back as it was"]
    if got is None and was is None:
        return []
    got, was = got or logins.empty(), was or logins.empty()
    out: list[str] = []
    for part, word in (("logins", "login"), ("accounts", "account")):
        for key in sorted({*was[part], *got[part]}):
            if part == "logins" and key in got["forgotten"] and key not in was["forgotten"]:
                out.append(f"{shown_at}: {word} {key} forgotten since the window began")
            elif key not in was[part]:
                out.append(f"{shown_at}: {word} {key} added since the window began")
            elif key not in got[part]:
                out.append(f"{shown_at}: {word} {key} removed since the window began")
            elif was[part][key] != got[part][key]:
                out.append(f"{shown_at}: {word} {key} changed since the window began")
    return out


def undo_lost(home: Path | None = None) -> list[str]:
    """What undo loses, for it to print before it asks (§4.9e *Going back*): each of a home's files that changed
    since the backup was made, each login and account of a host's `logins.yml` changed since the move wrote it
    (`_logins_lost`, against `wrote_dir`'s copy, else the backup's), and each team the home's record holds that the
    backup's does not."""
    root = home or paths.home()
    backup = backup_dir(root)
    if not backup.is_dir():
        return []
    out: list[str] = []
    for where in _homes(backup):
        wrote = wrote_dir(root) / where / LOGINS
        out += _logins_lost(where, root / where / LOGINS, wrote if wrote.is_file() else backup / where / LOGINS)
        for name in FILES:
            now, was = root / where / name, backup / where / name
            now_b = now.read_bytes() if now.is_file() else None
            was_b = was.read_bytes() if was.is_file() else None
            if now_b != was_b and not (name == "profiles.yml" and now_b is None):
                out.append(f"{where / name}: changed since the window began")
        now_t = (_read_json(root / where / TEAMS) or {}).get("teams") or {}
        was_t = (_read_json(backup / where / TEAMS) or {}).get("teams") or {}
        out += [f"team {t}: made since the window began" for t in now_t if t not in was_t]
    return out


def _seat_record(rec: Mapping[str, Any]) -> bool:
    """A seat record the home wrote since the cut-over (§4.9d *How each one runs*): one that carries `builtin`, or a
    director's, the record whose seat's trigger is `prompt` with no `builtin`."""
    seat = rec.get("seat")
    return bool(rec.get("builtin")) or (isinstance(seat, Mapping) and seat.get("trigger") == "prompt")


def undo(home: Path | None = None, today: str | None = None) -> Path:  # noqa: C901 — TD-3726
    """Put the home back from the backup (§4.9e *Going back*), on a window that finished or one that stopped part way:
    every file of the backup but the session records, for the home and each container node; `logins.yml` removed
    where the backup held none, and a file the backup lacks removed; the marker removed; of each stored record the
    backup holds with the same `created`, `profile`, `login` and `account` alone put back, so what a session wrote to
    its record since is kept; one made since (the backup lacks it, or holds it with another `created`) left as it is,
    but a seat record (`_seat_record`) removed with its launch record (a container node's with the home's
    `launch/<id>@<node>.json` too). The journal first holds `undo`, so a run killed part
    way runs again past the refusals. Then the backup and the journal are moved aside to `undone-<date>/`, so a later
    window starts from its first step. Returns where they went. The caller has read `undo_refusal`, printed
    `undo_lost`, asked, and stopped the host agents."""
    root = home or paths.home()
    backup = backup_dir(root)
    journal = Journal.load(journal_file(root))
    if journal is not None and UNDOING not in journal.done:
        journal.done.append(UNDOING)
        journal.save(journal_file(root))
    if backup.is_dir():
        for where in _homes(backup):
            into, was = root / where, backup / where
            for name in (*FILES, LOGINS, TEAMS):
                if (was / name).is_file():
                    into.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(was / name, into / name)
                else:
                    (into / name).unlink(missing_ok=True)
            for p in sorted((into / SESSIONS).glob("*.json")):
                rec = _read_json(p)
                if rec is None:
                    continue
                old = _read_json(was / SESSIONS / p.name)
                # a record made again under an id the backup holds is a new one, as `undo_refusal` reads it (TD-2382)
                if old is not None and rec.get("created") == old.get("created"):
                    for k in RECORD_FIELDS:
                        if k in old:
                            rec[k] = old[k]
                        else:
                            rec.pop(k, None)
                    _atomic_write(p, json.dumps(rec, indent=1))
                elif _seat_record(rec):
                    p.unlink(missing_ok=True)
                    (into / "launch" / p.name).unlink(missing_ok=True)
                    if node := _node_of(where):  # the home keeps a node's launch record as its own (TD-2394)
                        (root / "launch" / f"{p.stem}@{node}.json").unlink(missing_ok=True)
        settings = root / "settings.yml"
        if settings.is_file():
            text = settings.read_text(encoding="utf-8")
            kept = "".join(line for line in text.splitlines(keepends=True) if not MARKER.match(line))
            if kept != text:
                _atomic_write(settings, kept)
        defs.commit("switch-over: undone, the home put back from its backup", home=root)
    day = today or datetime.now(UTC).date().isoformat()
    aside = switch_over_dir(root) / f"undone-{day}"
    n = 2
    while aside.exists():
        aside = switch_over_dir(root) / f"undone-{day}-{n}"
        n += 1
    aside.mkdir(parents=True)
    # the backup first: a journal left alone is undone again, a backup never; the move's copies of what it wrote with it
    for p in (backup, wrote_dir(root), asked_file(root), journal_file(root)):
        if p.exists():
            os.replace(p, aside / p.name)
    return aside
