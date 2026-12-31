"""On-disk session records and the hook event queue under `~/.shiftlead/`.

The host agent is the only writer of `sessions/*.json`. Hook scripts talk to the agent's socket;
when the agent is down they append to `events/<session>.jsonl`, which the agent drains on its
next tick, so a hook never blocks on the agent and no state transition is lost.
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import paths
from sessionorc import stuck as stuck_mod
from sessionorc.instants import instant, must
from sessionorc.models import MailEntry, Session, now_iso


def _read_umask() -> int:
    old = os.umask(0)
    os.umask(old)
    return old


# read once, at import: `os.umask` is process-wide, so reading it per write would race other threads
_UMASK = _read_umask()


def _fsync_dir(path: Path) -> None:
    """The directory holding a rename synced, so the rename itself survives a crash of the machine."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path: Path, text: str, *, mode: int | None = None, sync: bool = False) -> None:
    """`text` to `path` through a temporary file of its own in the same directory, then one rename.
    Each write's temporary is unique (TD-643): two saves of one path on two threads once shared a
    fixed `<name>.tmp`, and the second rename found it already moved (*No such file or directory*).

    `sync` (design §4.10 *A save is on disk before it is answered*, TD-2597): the temporary is synced
    before the rename and the directory after it, so what the caller answers as landed survives a crash
    of the machine, not only of the process."""
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        # A file whose contents are evidence is created with its mode, never chmod'ed after: a
        # world-readable window, however short, is a window (design §4.8a). mkstemp creates it 0600.
        os.fchmod(fd, mode if mode is not None else 0o666 & ~_UMASK)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            if sync:
                f.flush()
                os.fsync(f.fileno())
        os.replace(name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(name)
        raise
    if sync:
        _fsync_dir(path.parent)


def _mount_of(path: Path) -> tuple[str, set[str]] | None:
    """The file system type and the mount's options (both its own and the super block's) of the mount
    holding `path`, from `/proc/self/mountinfo`; None where that cannot be read."""
    try:
        lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    target = os.path.realpath(path)
    best: tuple[int, str, set[str]] | None = None
    for line in lines:
        head, sep, tail = line.partition(" - ")
        fields, rest = head.split(), tail.split()
        if not sep or len(fields) < 6 or len(rest) < 3:
            continue
        point = fields[4].replace("\\040", " ")
        if target != point and not target.startswith(point.rstrip("/") + "/"):
            continue
        if best is None or len(point) >= best[0]:
            best = (len(point), rest[0], {*fields[5].split(","), *rest[2].split(",")})
    return None if best is None else (best[1], best[2])


@functools.cache
def syncs_every_save(root: Path) -> bool:
    """Whether every save under `root` is synced (design §4.10 *A save is on disk before it is answered*, TD-2597):
    the unsynced saves rely on ext4's default `auto_da_alloc`, which writes a renamed-over file's data before the
    rename, so a crash leaves the old copy or the new one, never a short one. On another file system, on ext4
    mounted `noauto_da_alloc` or `data=writeback`, or where the mount cannot be read, every save syncs. Read once
    per directory, at the store's start."""
    mount = _mount_of(root)
    if mount is None:
        return True
    fstype, opts = mount
    return fstype != "ext4" or "noauto_da_alloc" in opts or "data=writeback" in opts


def _aside_name(path: Path) -> Path:
    """`<file name>.unreadable-<UTC time>` beside `path`, a name of its own if that is taken; none ends `.json`."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    base = path.with_name(f"{path.name}.unreadable-{stamp}")
    n, out = 1, base
    while out.exists():
        n += 1
        out = base.with_name(f"{base.name}-{n}")
    return out


def set_aside(path: Path) -> Path:
    """An unreadable store file renamed out of the way and kept (design §4.10, TD-2597), so no later save
    writes over it and no later start reads it as a store. A hard link then an unlink, so a name taken
    between the look and the move is never written over. Raises where it cannot be moved: a store that
    can neither be read nor set aside must not be written over."""
    while True:
        to = _aside_name(path)
        try:
            os.link(path, to)
        except FileExistsError:
            continue
        except OSError:
            os.rename(path, to)  # a file system with no hard links
            return to
        os.unlink(path)
        with contextlib.suppress(OSError):
            _fsync_dir(path.parent)
        return to


class SessionStore:
    """The session records, one `<id>.json` each. `set_aside` lists the records `load_all` found there and could
    not read, each renamed `<id>.json.unreadable-<UTC time>` and kept (design §4.10, TD-2597). `sync_every` is
    whether every save syncs, read once from the directory's mount (`syncs_every_save`). `on_save` is told each
    record written, after its file: how the host agent marks the records a push builds (design §4.4 *A push builds
    the records that changed*, TD-2588), the home's and each node's copies alike, from whatever thread saved it."""

    def __init__(self, root: Path | None = None):
        self.root = root or paths.sessions_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        self.set_aside: list[Path] = []
        self.sync_every = syncs_every_save(self.root)
        self.on_save: Callable[[Session], None] | None = None

    def path(self, session_id: str) -> Path:
        return self.root / f"{session_id}.json"

    def load(self, session_id: str) -> Session | None:
        p = self.path(session_id)
        if not p.is_file():
            return None
        return self._seeded(json.loads(p.read_text(encoding="utf-8")))

    def load_all(self) -> dict[str, Session]:
        """Every record. One that is there and will not load is set aside, never skipped (TD-2597): skipped, a
        pane still alive under its id would be adopted as a shell and saved over it, mail and all."""
        out: dict[str, Session] = {}
        for p in sorted(self.root.glob("*.json")):
            try:
                s = self._seeded(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                if p.is_file():  # a half-written or foreign file never takes the agent down, and is kept
                    self.set_aside.append(set_aside(p))
                continue
            out[s.id] = s
        return out

    def _seeded(self, raw: dict[str, Any]) -> Session:
        """A stored record, its `last_read_at` seeded once where the file has no such key at all — written before
        the build that writes it on every record (design §4.10 *What survives a restart and a dropped link*,
        TD-2592): the load's time, saved, so the doorbell's run is forgotten once and no seat is held for rings
        from before the build. A key that is there, null included, is kept as it stands."""
        s = Session.from_dict(raw)
        if "last_read_at" not in raw:
            s.last_read_at = now_iso()
            with contextlib.suppress(OSError):  # unsaved, it is seeded again at the next load: never set aside for it
                self.save(s)
        return s

    def save(self, session: Session, *, sync: bool = False) -> None:
        """`sync` where the save lands, moves or marks mail (design §4.10 *A save is on disk before it is answered*)."""
        _atomic_write(self.path(session.id), json.dumps(session.to_dict(), indent=1), sync=sync or self.sync_every)
        if self.on_save is not None:
            self.on_save(session)

    def delete(self, session_id: str) -> None:
        self.path(session_id).unlink(missing_ok=True)


class PersonInboxStore:
    """The person inbox's file (design §4.10): a list of entries, written whole and synced on every change
    and reloaded on restart. A missing file is an empty inbox; one that is there and will not read or parse
    is set aside under `person_inbox.json.unreadable-<UTC time>` and kept (`set_aside`), and the inbox
    starts empty, never written over it (TD-2597).

    `rev` is the inbox's revision (design §4.4 *Each reading has one owner*, TD-616): bumped by every
    save, and `on_save` told it, which is how the host agent pushes `inbox` on every change without
    each writer remembering to. It starts at the clock's milliseconds, so a restart never hands a
    reader a revision it already holds for other contents."""

    def __init__(self, path: Path | None = None):
        self.path = path or paths.person_inbox_file()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.rev = time.time_ns() // 1_000_000
        self.on_save: Callable[[int], None] | None = None
        self.set_aside: Path | None = None

    def load(self) -> list[MailEntry]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return [MailEntry.from_dict(d) for d in raw.get("entries", [])]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.set_aside = set_aside(self.path)
            return []

    def save(self, entries: list[MailEntry]) -> None:
        _atomic_write(self.path, json.dumps({"entries": [e.to_dict() for e in entries]}, indent=1), sync=True)
        self.rev += 1
        if self.on_save is not None:
            self.on_save(self.rev)


def _month_after(year: int, month: int) -> datetime:
    """The first instant of the month after `year`-`month`, UTC."""
    return datetime(year + month // 12, month % 12 + 1, 1, tzinfo=UTC)


class PersonArchive:
    """The person inbox's archive (design §4.10 *The person inbox sheds its own*, rule 3, TD-2593, built by TD-2639):
    `person_archive/<YYYY-MM>.jsonl` beside the person inbox's file, one entry a line as the person inbox stores it,
    with `archived_at` and `why` (`age`, `cap` or `fold`), in the file of the month it left. Appended to, never
    rewritten, and each append synced (its file, then its directory) before the caller saves the person inbox, so a
    crash between the two leaves an entry in both and never in neither (§4.10 *A save is on disk before it is
    answered*, TD-2597). Every read takes each id once, its latest line, and skips a line that does not parse.

    `week` is the count the Inbox's FYI heading draws (*· n moved to the archive this week*): the entries archived by
    age or by the cap in the last 7 days, a fold's left out. It is kept in memory as `append` writes, and rebuilt at
    start from this month's and last month's files."""

    WEEK = timedelta(days=7)

    def __init__(self, path: Path | None = None, now: datetime | None = None):
        self.path = path or paths.person_archive_dir()
        self._recent: dict[str, tuple[datetime, str]] = {}  # id → (archived_at, why), the latest line's
        now = now or datetime.now(UTC)
        last = now.replace(day=1) - timedelta(days=1)
        for name in (f"{last:%Y-%m}.jsonl", f"{now:%Y-%m}.jsonl"):
            for d in self._lines(self.path / name):
                self._recent[str(d["id"])] = (_archived(d), str(d.get("why") or ""))

    @staticmethod
    def _lines(path: Path) -> list[dict[str, Any]]:
        """The archive lines of one month's file, in the order written; a line that does not parse, or names no
        id or no time, skipped; a missing or unreadable file none."""
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return []
        out = []
        for line in text.splitlines():
            try:
                d = json.loads(line)
                if isinstance(d, dict) and d.get("id"):
                    _archived(d)
                    out.append(d)
            except (ValueError, TypeError, AttributeError, KeyError):  # KeyError: a line with no `archived_at`
                continue
        return out

    def append(self, entries: list[MailEntry], why: str, now: datetime) -> None:
        """Each of `entries` as one line of `now`'s month, `archived_at` now and `why`, the file and the directory
        synced before it returns; a file whose last byte is no newline (a torn write) gets one first. An `OSError` is
        raised to the caller, which logs it and never raises it on."""
        if not entries:
            return
        at = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        self.path.mkdir(parents=True, exist_ok=True)
        lines = "".join(json.dumps({**e.to_dict(), "archived_at": at, "why": why}) + "\n" for e in entries)
        with open(self.path / f"{now:%Y-%m}.jsonl", "a+b") as f:
            if f.tell() > 0:  # a torn write's tail ends in no newline: start on a line of our own, never glued to it
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    lines = "\n" + lines
            f.write(lines.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        _fsync_dir(self.path)
        for e in entries:
            self._recent[e.id] = (now, why)

    def read(self, days: int, now: datetime) -> list[dict[str, Any]]:
        """The entries archived within the last `days`, newest first, each id once (its latest line)."""
        since = now - timedelta(days=days)
        latest: dict[str, dict[str, Any]] = {}
        try:
            files = sorted(self.path.glob("*.jsonl"))
        except OSError:
            return []
        for path in files:
            if _month_of(path) is None or _month_after(*_month_of(path)) <= since:
                continue  # a month that ended before the window holds nothing in it
            for d in self._lines(path):
                latest[str(d["id"])] = d
        got = [d for d in latest.values() if _archived(d) >= since]
        return sorted(got, key=_archived, reverse=True)

    def find(self, id: str) -> dict[str, Any] | None:
        """The archived line of `id` (§4.5 screen 6 *An entry no row of the page holds*, TD-2430): every month's file
        still on disk, the newest first, the id's last line in the first file that has it; no window of days, since a
        file is kept up to a month longer than `PERSON_ARCHIVE_DAYS`. None where no file holds it."""
        try:
            files = sorted(self.path.glob("*.jsonl"), reverse=True)
        except OSError:
            return None
        for path in files:
            if _month_of(path) is None:
                continue
            hits = [d for d in self._lines(path) if str(d["id"]) == id]
            if hits:
                return hits[-1]
        return None

    def prune(self, now: datetime) -> list[Path]:
        """Remove each month's file whose month ended more than `PERSON_ARCHIVE_DAYS` ago; the files removed."""
        from sessionorc import mail  # mail imports the adapters, which this module must not

        gone = []
        try:
            files = sorted(self.path.glob("*.jsonl"))
        except OSError:
            return []
        for path in files:
            month = _month_of(path)
            if month is not None and _month_after(*month) + timedelta(days=mail.PERSON_ARCHIVE_DAYS) < now:
                path.unlink(missing_ok=True)
                gone.append(path)
        return gone

    def week(self, now: datetime) -> int:
        """How many entries left the person inbox for the archive by age or by the cap in the last 7 days."""
        since = now - self.WEEK
        self._recent = {k: v for k, v in self._recent.items() if v[0] >= since}  # what is older counts no more
        return sum(1 for _, why in self._recent.values() if why in ("age", "cap"))


def _archived(d: dict[str, Any]) -> datetime:
    """An archive line's `archived_at`, aware; raises on a line with no readable one, which the reads skip."""
    return must(d["archived_at"])


def _month_of(path: Path) -> tuple[int, int] | None:
    """A month file's (year, month) from its `YYYY-MM` name, None for any other name."""
    try:
        year, month = (int(x) for x in path.stem.split("-"))
    except ValueError:
        return None
    return (year, month) if 1 <= month <= 12 else None


class AttentionStore:
    """The attention trail and the state-row snoozes (design §4.10 *The Inbox is a queue*, TD-079).
    One file holding two things that belong to the **home** rather than to any record: `trail`, the
    endings of the state rows the Inbox showed, newest first; and `snoozed`, a person's *not now*
    per record and row kind. Written whole on every change; a missing or unreadable file is an
    empty trail and no snoozes, never a crash — the same rule the person inbox follows.

    A third, `notified` (§4.10 *Told on Telegram when nobody is looking*, TD-319): the rows the home
    told the person about, `{row key: when}`, held on the store itself and written with every save, so
    a restart does not tell a standing row twice. A key leaves when its row ends.

    A fourth, `handed` (§4.4 *The person's row*, TD-3150): the PRs of another login the person handed to the sessions,
    `{"<repo>#<n>": {at, head}}`. A line leaves when its PR is read closed or merged."""

    def __init__(self, path: Path | None = None):
        self.path = path or paths.attention_file()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.notified: dict[str, str] = {}
        self.handed: dict[str, dict[str, Any]] = {}

    def load(self) -> tuple[list[dict[str, Any]], dict[str, str]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            trail = [d for d in raw.get("trail", []) if isinstance(d, dict) and d.get("id")]
            snoozed = {str(k): str(v) for k, v in (raw.get("snoozed") or {}).items() if v}
            told = raw.get("notified") or {}
            self.notified = {str(k): str(v) for k, v in told.items() if v} if isinstance(told, dict) else {}
            handed = raw.get("handed")
            handed = handed if isinstance(handed, dict) else {}
            self.handed = {str(k): dict(v) for k, v in handed.items() if isinstance(v, dict)}
            return trail, snoozed
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return [], {}

    def save(self, trail: list[dict[str, Any]], snoozed: dict[str, str]) -> None:
        doc = {"trail": trail, "snoozed": snoozed}
        doc |= {k: v for k, v in (("notified", self.notified), ("handed", self.handed)) if v}
        _atomic_write(self.path, json.dumps(doc, indent=1))


class UsageStore:
    """The last good usage reading per profile (TD-087), `{profile: {windows, fetched}}`.

    In memory it was forgotten by every promote, and the agent then polled at once — eight
    promotes in one day against an endpoint that answers 429 — and the chip vanished each time
    rather than going stale. The agent seeds its first poll from the kept `fetched`, so a promote
    keeps the allowance as well as the chip. Only a **reading** is kept: why the last poll failed is the running
    agent's business and means nothing after a restart. A missing or unreadable file is no
    readings, never a crash."""

    def __init__(self, path: Path | None = None):
        self.path = path or paths.usage_file()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return {str(k): v for k, v in raw.items() if isinstance(v, dict) and v.get("windows") is not None}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def save(self, readings: dict[str, dict[str, Any]]) -> None:
        keep = {k: {"windows": v.get("windows"), "fetched": v.get("fetched")} for k, v in readings.items()}
        _atomic_write(self.path, json.dumps(keep, indent=1))


class RepoStore:
    """The repo facts per checkout (design §4.4 *Repo facts*, TD-176), `{root: reading}`, written
    whole each time a reading changes. A missing or unreadable file is no readings, never a crash:
    the next read, five minutes on, fills it."""

    def __init__(self, path: Path | None = None):
        self.path = path or paths.repos_file()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            return {}

    def save(self, readings: dict[str, dict[str, Any]]) -> None:
        _atomic_write(self.path, json.dumps(readings, indent=1))


class HostStore:
    """The home's own `host` record (design §6 *Balance*, TD-239), `{teams: {<team>: {...}},
    last_tick?, terminal_days?, first_shape_off?, ci_spells?, disk_low?, memory_low?, left_behind?, ended_runs?,
    seats_told?, stuck?, stuck_open?, builtins?, room_waits?, install_told?, steps_told?}` — `last_tick` the
    agent's newest tick (§4.5 row 5 (b), TD-490), `first_shape_off` the last readable reading of the cut-over's
    marker (§4.9e, TD-2076), `ci_spells` the *CI not starting* rows' spells by owner (§4.4, TD-687), `disk_low`
    the *temporary space low* rows' spells by `<host>:<pool>` (§4.6, TD-2083), `memory_low` the *memory low* rows'
    by `<host>:<half>` (§4.6, TD-2136), `left_behind` the *processes left behind* rows' by host and `ended_runs`
    this host's unattended runs that ended, `{<id>: {"runs": [{"from", "to"}]}}` (§4.6, TD-2137), `seats_told` the
    seat budget's notes sent, by the seat's address (§4.6, TD-2133), `stuck` and `stuck_open` rule 13's stuck work
    and its board lines' and pull requests' clocks (§6 *Stuck work*, TD-1496, TD-3152), `builtins` each built-in
    set's `node_cannot_run` by set
    (§4.9d *Where a seat's session launches*, §5, TD-2276), `room_waits` what waits for room by host (§4.9
    *What waits is said*, TD-2887, `sessionorc.roomwait`), `homes` this home's id where the person gave a new one and
    each repo's marks, standing aside and `owed` stops and ends (§4.4c, TD-3956, TD-4650), `install_told` the
    `{why, url}` the person was last told of
    the live copy's install (§6 *The live copy is read as installed*, TD-3346), `steps_told` the tick's failing steps
    the person was told of, `{<name>: {at}}` (§4.4 *One step's fault is not the tick's*, TD-3443), each
    shape-checked — written whole each
    time it changes. A missing or unreadable file is an empty record, never a crash: the
    next tick writes what stands."""

    def __init__(self, path: Path | None = None):
        self.path = path or paths.host_file()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # the host agent's own store sets it (design §4.4 *A push builds the records that changed*, TD-2588): told
        # after each save that is not `quiet`, from whatever thread saved; a switch-over's stores set none
        self.on_save: Callable[[], None] | None = None

    def load(self) -> dict[str, Any]:  # noqa: C901 — TD-3723
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"teams": {}}
        teams = raw.get("teams") if isinstance(raw, dict) else None
        rec: dict[str, Any] = {
            "teams": {str(k): v for k, v in teams.items() if isinstance(v, dict)} if isinstance(teams, dict) else {}
        }
        if isinstance(raw, dict) and isinstance(raw.get("last_tick"), str):
            rec["last_tick"] = raw["last_tick"]
        if isinstance(raw, dict) and raw.get("first_shape_off") is True:
            rec["first_shape_off"] = True
            if isinstance(raw.get("first_shape_cut"), str):
                rec["first_shape_cut"] = raw["first_shape_cut"]  # the marker's date, which rule 13's ask reading reads
        # `disk_low`: §4.6 *Told before the pool is full*, TD-2083; `memory_low`: *Told when memory runs short*, TD-2136
        # `left_behind`, `ended_runs`: *Told what finished sessions left running*, TD-2137
        # `seats_told`: §4.6 *A seat is told instead*, TD-2133; `builtins`: a set's node marks, §4.9d, TD-2276
        # `room_waits`: what waits for room on each host, §4.9 *What waits is said*, TD-2887
        for name in (
            "ci_spells",
            "disk_low",
            "memory_low",
            "left_behind",
            "ended_runs",
            "seats_told",
            "steps_told",
            "builtins",
            "room_waits",
        ):
            spells = raw.get(name) if isinstance(raw, dict) else None
            if isinstance(spells, dict) and (kept := {str(k): v for k, v in spells.items() if isinstance(v, dict)}):
                rec[name] = kept
        # `homes`: this home's id where `--new-id` gave one; each repo's marks, wait, standing aside and `owed` (§4.4c)
        if isinstance(got := raw.get("homes") if isinstance(raw, dict) else None, dict):
            repos = got.get("repos")
            kept_homes: dict[str, Any] = {"id": got["id"]} if isinstance(got.get("id"), str) else {}
            if isinstance(repos, dict) and (ok := {str(k): v for k, v in repos.items() if isinstance(v, dict)}):
                kept_homes["repos"] = ok
            if kept_homes:
                rec["homes"] = kept_homes
        # `terminal_days`: the days a person looked at or used each machine node's terminals (§4.6, TD-4447)
        if isinstance(days := raw.get("terminal_days") if isinstance(raw, dict) else None, dict):
            kept_days = {
                str(k): [d for d in v if isinstance(d, str)] for k, v in days.items() if isinstance(v, list) and v
            }
            if kept_days:
                rec["terminal_days"] = kept_days
        told = raw.get("install_told") if isinstance(raw, dict) else None
        if isinstance(told, dict) and isinstance(told.get("why"), str):
            rec["install_told"] = {"why": told["why"], "url": told.get("url")}
        # rule 13's stuck work and its board lines' and pull requests' clocks (§6 *Stuck work*, TD-1496, TD-3152): an
        # entry that fails its shape is dropped, never a crash
        for name, ok in (("stuck", stuck_mod.shape_ok), ("stuck_open", stuck_mod.open_shape_ok)):
            got = raw.get(name) if isinstance(raw, dict) else None
            if isinstance(got, dict) and (kept := {str(k): v for k, v in got.items() if ok(str(k), v)}):
                rec[name] = kept
        return rec

    def save(self, record: dict[str, Any], *, quiet: bool = False) -> None:
        """The record written whole; `quiet` tells `on_save` nothing (the tick's save of `last_tick` alone)."""
        _atomic_write(self.path, json.dumps(record, indent=1))
        if not quiet and self.on_save is not None:
            self.on_save()


def kept(
    ring: list[dict[str, Any]], now: datetime, keep: int = 50, per_doer: int = 5, quiet_days: int = 30
) -> list[dict[str, Any]]:
    """What a team's doing log keeps (design §4.8 *the doing log*, TD-702): its last `keep` calls,
    and beside them each doer's newest `per_doer` — a doer is the call's `id`, `""` for none — for
    every doer whose newest call is younger than `quiet_days`, in the ring's order. *Newest* is the
    latest position; `at` is read only to judge quiet, and one that cannot be read is quiet."""
    keep_at = set(range(max(0, len(ring) - keep), len(ring)))
    by: dict[str, list[int]] = {}
    for i, e in enumerate(ring):
        by.setdefault(str(e.get("id") or ""), []).append(i)
    quiet = timedelta(days=quiet_days)
    for at in by.values():
        newest = instant(ring[at[-1]].get("at"))
        if newest is not None and now - newest < quiet:
            keep_at.update(at[-per_doer:])
    return [ring[i] for i in sorted(keep_at)]


class DoingLogStore:
    """The doing log (design §4.8 *the doing log*, TD-176 slice 2): per team, the last `keep` `ao
    doing` calls and each doer's newest `per_doer` (`kept`, TD-702), in memory and in `doing.jsonl`
    — one line appended per call, the file rewritten from the rings once it holds `compact_at`
    lines, so it stays bounded without a rewrite per call. The rule is applied at load and to a
    team's ring at each of its calls, by the home's clock. A missing file is an empty log; an
    unreadable line is skipped, never a crash."""

    def __init__(self, path: Path | None = None, keep: int = 50, compact_at: int = 2000, per_doer: int = 5):
        self.path = path or paths.doing_log_file()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.keep, self.compact_at, self.per_doer = keep, compact_at, per_doer
        self.rings: dict[str, list[dict[str, Any]]] = {}
        self._lines = 0
        try:
            # a line cut short mid-character by a crash decodes as garbage and is skipped below, never a crash
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("team"):
                self._ring(str(e["team"])).append(e)
        now = datetime.now(UTC)
        for team, ring in self.rings.items():
            self.rings[team] = kept(ring, now, self.keep, self.per_doer)
        self._lines = len(lines)

    def _ring(self, team: str) -> list[dict[str, Any]]:
        return self.rings.setdefault(team, [])

    def append(self, entry: dict[str, Any]) -> None:
        team = str(entry["team"])
        self.rings[team] = kept([*self._ring(team), entry], datetime.now(UTC), self.keep, self.per_doer)
        if self._lines + 1 >= self.compact_at:
            _atomic_write(self.path, "".join(json.dumps(e) + "\n" for r in self.rings.values() for e in r))
            self._lines = sum(len(r) for r in self.rings.values())
            return
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        self._lines += 1


class IdentityAlarmStore:
    """The host's **own** identity alarms (design §4.8a, TD-077 step 2): the ones about no record —
    a claim from outside every pane, an unreadable peer — which have nowhere else to live, since a
    record's alarms ride that record's file. One small `0600` file beside `sessions/`, written
    whole. A missing or unreadable file is no alarms, never a crash; the agent's log has every one
    of them either way, so nothing is lost by a file that could not be read.

    `identity_tally` is deliberately *not* here: it counts connections **since the agent started**
    (§4.8a), and a number that outlived the process would say something else."""

    def __init__(self, path: Path | None = None):
        self.path = path or paths.identity_alarms_file()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> list[dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return [a for a in raw.get("alarms", []) if isinstance(a, dict)]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return []

    def save(self, alarms: list[dict[str, Any]]) -> None:
        _atomic_write(self.path, json.dumps({"alarms": alarms}, indent=1), mode=0o600)


class EventQueue:
    """Append-only per-session JSONL, drained by the agent."""

    def __init__(self, root: Path | None = None):
        self.root = root or paths.events_dir()
        self.root.mkdir(parents=True, exist_ok=True)

    def append(self, session_id: str, event: dict[str, Any]) -> None:
        with (self.root / f"{session_id}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")

    def drain(self) -> list[tuple[str, dict[str, Any]]]:
        """Return and remove every queued event, oldest first per session."""
        out: list[tuple[str, dict[str, Any]]] = []
        for p in sorted(self.root.glob("*.jsonl")):
            sid = p.stem
            try:
                lines = p.read_text(encoding="utf-8").splitlines()
                p.unlink()
            except OSError:
                continue
            for line in lines:
                try:
                    out.append((sid, json.loads(line)))
                except ValueError:
                    continue
        return out
