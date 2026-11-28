"""`ao switch-over move`'s window (design §4.9e *The window*, TD-2072): its journal and the steps that write the home's
files. The journal, `~/.shiftlead/switch-over/journal.json`, holds a hash of the answers file, the window's time and
each step finished; a run starts at the first step it does not hold, and a run that finds the answers changed since
the journal began is refused. Every step is written so that running it twice leaves what running it once does.

Built so far: the journal and its runner, step 4 (the backup), step 7 (every team's record at the home written
stopped) and step 8 (the marker). The check, the host agents' stop and start, the logins, the settings and the
command itself are later slices of the entry, so nothing here is reachable from `ao` yet."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import paths
from sessionorc.store import HostStore, _atomic_write

# the home's files the backup copies (§4.9e step 4), beside the stored session records and the home's team record
FILES = ("settings.yml", "org.yml", "hosts.yml", "profiles.yml")
# copied too where a host holds one, so undo tells a `logins.yml` the move wrote from one it found (§4.9e)
LOGINS = "logins.yml"
SESSIONS = "sessions"  # the stored session records, as `paths.sessions_dir` names them
TEAMS = "host.json"  # the home's record of its teams, as `paths.host_file` names it
MARKER = re.compile(r"^cut_over\s*:")


class MoveError(Exception):
    """A step that failed, or a run refused before any step: the words name the cause and the way on."""


def switch_over_dir(home: Path | None = None) -> Path:
    return (home or paths.home()) / "switch-over"


def journal_file(home: Path | None = None) -> Path:
    return switch_over_dir(home) / "journal.json"


def backup_dir(home: Path | None = None) -> Path:
    """`~/.shiftlead/switch-over/before/` (§4.9e step 4)."""
    return switch_over_dir(home) / "before"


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
        return cls(str(raw["answers"]), str(raw["at"]), [str(s) for s in done])

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(path, json.dumps({"answers": self.answers, "at": self.at, "done": self.done}, indent=1))


@dataclass(frozen=True)
class Step:
    """One step of the window: its name in the journal, and what it does, given the journal (for the window's time)."""

    name: str
    run: Callable[[Journal], None]


def run(steps: Sequence[Step], answers: Path, home: Path | None = None, now: datetime | None = None) -> Journal:
    """Run the window's steps from the first the journal does not hold, writing each to the journal as it finishes.
    Refused, with nothing run, where the journal's answers' hash is not the file's; a step that raises stops the run,
    its name and cause in a `MoveError`, and the steps before it stay written."""
    path = journal_file(home)
    try:
        digest = answers_hash(answers)
    except OSError as e:
        raise MoveError(f"the answers file {answers} cannot be read ({e}): run ao switch-over check --answers") from e
    journal = Journal.load(path)
    if journal is None:
        at = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        journal = Journal(digest, at, [])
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
        except MoveError:
            raise
        except Exception as e:  # noqa: BLE001 — every failure of a step is told the same way, naming it
            raise MoveError(f"step {step.name!r} failed: {e}") from e
        journal.done.append(step.name)
        journal.save(path)
    return journal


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
    for where in (root, *nodes):
        rel = where.relative_to(root)
        into = part / rel
        into.mkdir(parents=True, exist_ok=True)
        for name in (*FILES, LOGINS, TEAMS):
            if (Path(where) / name).is_file():
                shutil.copy2(Path(where) / name, into / name)
        if (Path(where) / SESSIONS).is_dir():
            shutil.copytree(Path(where) / SESSIONS, into / SESSIONS)
    os.replace(part, dest)
    return dest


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
    line = f"cut_over: '{datetime.fromisoformat(at.replace('Z', '+00:00')).date().isoformat()}'\n"
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, line + "".join(kept))


def answer_teams(answers: Mapping[str, Any] | None) -> list[str]:
    """The teams the answers name, in their order: the ones step 7 writes stopped."""
    teams = (answers or {}).get("teams")
    return [str(t) for t in teams] if isinstance(teams, Mapping) else []
