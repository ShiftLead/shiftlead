"""A session's scratch (design §4.6 *A session's scratch*, TD-1921, TD-1944).

Every run of a record has one scratch directory, `<scratch_root>/shiftlead-<uid>/<token>/`, made `0700` by
the host agent at the run's start, `<token>` eight random hex digits; it holds `owner.json` (the record's id
and the home, nothing more), and the record holds its path as `scratch`. The core puts it in the session's
env as `SHIFTLEAD_SCRATCH`, `TMPDIR` and the adapter's `scratch_env` (§4.2, §4.3). A restart and a Resume
keep it (`kept`); a fresh start and a refill get a new one (`make`).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import secrets
import stat
import subprocess
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import diskbook
from sessionorc.instants import instant

MAX_ROOT = 48  # bytes: a scratch home's `agent.sock` at `$SHIFTLEAD_SCRATCH/home` binds within 107 (§4.6)
OWNER = "owner.json"


class ScratchError(Exception):
    """A `scratch_root` the host agent refuses at start, or a parent it will not use (§4.6)."""


def parent(root: str | Path) -> Path:
    """`<scratch_root>/shiftlead-<uid>/`: every run's directory on this host lies under it."""
    return Path(root) / f"shiftlead-{os.getuid()}"


def check_root(root: str | Path, name: str = "scratch_root") -> None:
    """Refused at the host agent's start (§4.6): a `scratch_root` or `seat_root` longer than `MAX_ROOT` bytes."""
    if len(os.fsencode(str(root))) > MAX_ROOT:
        raise ScratchError(
            f"{name} {str(root)!r} is longer than {MAX_ROOT} bytes: a scratch home's socket under it "
            "would not bind (design §4.6 A session's scratch)"
        )


def check_seat_root(seat: str | Path, root: str | Path, transcript_roots: list[Path]) -> None:
    """Refused at the host agent's start (§4.6 *Temporary space is a pool of its own*, TD-2082): a `seat_root` past
    the length, overlapping `scratch_root` without being equal to it as written, or overlapping a transcript store.
    Its directory is never made here, so a mount missing after a reboot stops no host agent."""
    check_root(seat, "seat_root")
    if str(seat) != str(root) and overlaps(seat, root):
        raise ScratchError(
            f"seat_root {str(seat)!r} overlaps scratch_root {str(root)!r} without being equal to it: refused "
            "(design §4.6 Temporary space is a pool of its own)"
        )
    check_transcripts(seat, transcript_roots, "seat_root")


def copies_unusable(copies: str | Path, roots: list[str | Path]) -> str | None:
    """Why a `copies_root` is read as off (§4.6 *A seat's copies lie on disk*, TD-2626), or None: past `MAX_ROOT`
    bytes, or overlapping `scratch_root` or `seat_root` (equal included, where a twin would be a run's directory, or
    a `/var/tmp` that is a link to `/tmp`). Never a refusal: a default that cannot be used must not stop a start."""
    if len(os.fsencode(str(copies))) > MAX_ROOT:
        return f"copies_root {str(copies)!r} is longer than {MAX_ROOT} bytes"
    for r in roots:
        if r and overlaps(copies, r):
            return f"copies_root {str(copies)!r} overlaps the scratch root {str(r)!r}"
    return None


def run_copies_root(run: str | Path, copies: str, named: bool, former: bool) -> str | None:
    """The `copies_root` a run's twin goes under (§4.6 *Scratch lies on disk*, TD-3857): '' where it has none
    because `copies_root` is off or overlaps the root the run's own directory lies in, and None where a twin would
    move nothing: the host names no `copies_root` (`named`) and the run's scratch is on no `tmpfs`, so `copies/`
    is a real directory there. A run carried under the `former` default keeps the twin it has, whatever
    file system that is on."""
    if not named and not former and diskbook.fs_type(run) != "tmpfs":
        return None
    if not copies or copies_unusable(copies, [Path(run).parent.parent]):
        return ""
    return copies


def former_root(former: str, *roots: str) -> str:
    """`former` where it is walked beside `roots` (§4.6 *Scratch lies on disk*, TD-3857), else '': its
    `shiftlead-<uid>/` is a directory of this uid on another path than each root's, both resolved. Never made."""
    if not former:
        return ""
    p = parent(former)
    try:
        st = p.lstat()
    except OSError:
        return ""
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        return ""
    return "" if any(r and os.path.realpath(p) == os.path.realpath(parent(r)) for r in roots) else former


def root_of(given: str | None, roots: tuple[str, ...]) -> str | None:
    """The root whose `shiftlead-<uid>/` holds `given` straight under it, of `roots`; None for neither (§4.6)."""
    if not given:
        return None
    return next((r for r in roots if r and Path(given).parent == parent(r)), None)


def has_reading(root: str | Path) -> bool:
    """Whether a `seat_root` has a reading (§4.6): a mount point, or its `shiftlead-<uid>/` exists. Otherwise it is
    *not mounted*, and neither the sweep nor `ao disk` reads it or makes anything there."""
    return os.path.ismount(root) or os.path.lexists(parent(root))


def overlaps(a: str | Path, b: str | Path) -> bool:
    """Whether `a` is `b`, lies inside it or holds it, read both as written (made absolute) and with every
    symlink resolved, so a link to either side is caught too (§4.6, §9 invariant 16)."""
    for x, y in ((os.path.abspath(a), os.path.abspath(b)), (os.path.realpath(a), os.path.realpath(b))):
        px, py = Path(x), Path(y)
        if px == py or px.is_relative_to(py) or py.is_relative_to(px):
            return True
    return False


def check_transcripts(root: str | Path, transcript_roots: list[Path], name: str = "scratch_root") -> None:
    """Refused at the host agent's start (§4.6, §9 invariant 16, TD-1945): a `scratch_root` or `seat_root` inside, or
    holding, a tool's transcript store, which the disk sweep would otherwise weigh as scratch."""
    for t in transcript_roots:
        if overlaps(root, t):
            raise ScratchError(
                f"{name} {str(root)!r} is inside or holds {str(t)!r}, where a tool keeps its transcripts: "
                "refused (design §4.6 A session's scratch, §9 invariant 16)"
            )


def ensure_parent(root: str | Path) -> Path:
    """Make `shiftlead-<uid>/` (`0700`) under `root`, or refuse it: a symlink, or not this uid's (§4.6)."""
    check_root(root)
    p = parent(root)
    with contextlib.suppress(FileExistsError):
        p.mkdir(mode=0o700, parents=True)
    st = p.lstat()
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise ScratchError(f"{p} is not a directory of its own (a symlink, or a file): refused (design §4.6)")
    if st.st_uid != os.getuid():
        raise ScratchError(f"{p} is uid {st.st_uid}'s, not this host agent's ({os.getuid()}): refused (design §4.6)")
    if stat.S_IMODE(st.st_mode) != 0o700:
        p.chmod(0o700)
    return p


def write_owner(path: str | Path, record: str, home: str | Path) -> None:
    """`owner.json` in a run's directory: the record's id and the home, nothing more (§4.6)."""
    f = Path(path) / OWNER
    tmp = f.with_name(OWNER + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump({"id": record, "home": str(home)}, out)
    tmp.replace(f)


def owner(path: str | Path) -> dict[str, str] | None:
    """A run's `owner.json`, or None where it has none or cannot be read."""
    try:
        got = json.loads((Path(path) / OWNER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def make(root: str | Path, record: str, home: str | Path) -> str:
    """A new run's directory: `<token>/` under the parent, `0700`, with `owner.json` (§4.6)."""
    p = ensure_parent(root)
    for _ in range(8):
        d = p / secrets.token_hex(4)
        try:
            d.mkdir(mode=0o700)
        except FileExistsError:
            continue
        write_owner(d, record, home)
        return str(d)
    raise ScratchError(f"no free scratch directory under {p}")


def _under(path: Path, p: Path) -> bool:
    """`path` is one directory straight under `p`, its name a token, and no symlink on the way."""
    return path.parent == p and len(path.name) == 8 and all(c in "0123456789abcdef" for c in path.name)


def kept(root: str | Path, given: str | None, record: str, home: str | Path) -> str | None:
    """The old run's `scratch` a restart or a Resume hands the create (§4.6), when it may be kept: a path
    straight under this host's `shiftlead-<uid>/` whose `owner.json` names `record` and `home`, or that is
    gone, when it is made again — `0700`, `owner.json`, empty. None: the create makes a new one."""
    if not given:
        return None
    p = ensure_parent(root)
    path = Path(given)
    if not path.is_absolute() or not _under(path, p):
        return None
    try:
        st = path.lstat()
    except FileNotFoundError:
        try:
            path.mkdir(mode=0o700)
        except OSError:
            return None
        write_owner(path, record, home)
        return str(path)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        return None
    got = owner(path)
    if not got or got.get("id") != record or got.get("home") != str(home):
        return None
    return str(path)


def env(path: str, scratch_env: str | None) -> dict[str, str]:
    """The run's env for its scratch (§4.2, §4.3): set after the adapter's launch env, so ours win."""
    out = {"SHIFTLEAD_SCRATCH": path, "TMPDIR": path}
    if scratch_env:
        out[scratch_env] = path
    return out


SWEEP_TOUCH_FILES = 200_000  # files a record a pass the sweep touches at most; past it, *large scratch* (§4.6)
TOUCH_AFTER_S = 86_400  # a file not accessed for a day is touched (§4.6)


def _touch(  # noqa: C901 — TD-3727
    path: Path, now_ns: int, cap: int, size: list[int] | None = None, inodes: dict[str, int] | None = None
) -> bool:
    """Move the access time of every file under `path` not accessed for a day to `now_ns`, its modification time left
    true (§4.6): `systemd-tmpfiles` ages a file by its own times, so a seat that runs past its age keeps what it
    wrote. A symlink is skipped, never touched through; a `.git` is descended into as any directory. Nothing under
    `path`'s `copies/` is touched, though it is counted and sized: a copy can be made again, and in a scratch on disk
    it is left to age (§4.6 *A seat's copies lie on disk*, TD-3857). True where more than `cap` files wanted touching:
    the rest wait for the next pass. A walk that reaches the end appends the bytes it saw to `size` (each entry's own
    size, the sweep's reading). `inodes` gains, per entry directly under `path`, the entries the walk saw under it,
    itself included (§4.6 *A seat is told instead*, TD-2133): a walk cut at `cap` leaves a lower bound."""
    stale = now_ns - TOUCH_AFTER_S * 1_000_000_000
    touched = 0
    total = 0
    todo: list[tuple[Path, str | None]] = [(path, None)]
    while todo:
        where, top = todo.pop()
        try:
            entries = list(os.scandir(where))
        except OSError:  # gone meanwhile, or unreadable
            continue
        for e in entries:
            under = top if top is not None else e.name
            if inodes is not None:
                inodes[under] = inodes.get(under, 0) + 1
            try:
                st = e.stat(follow_symlinks=False)
                total += st.st_size
                if e.is_symlink():
                    continue
                if e.is_dir(follow_symlinks=False):
                    todo.append((Path(e.path), under))
                    continue
                if not e.is_file(follow_symlinks=False):
                    continue
                if under == COPIES_DIR or st.st_atime_ns >= stale:  # a copy ages: it can be made again
                    continue
                if touched >= cap:
                    return True
                os.utime(e.path, ns=(now_ns, st.st_mtime_ns), follow_symlinks=False)
                touched += 1
            except OSError:
                continue
    if size is not None:
        size.append(total)
    return False


def keep_alive(  # noqa: C901 — TD-3727
    root: str | Path, records: dict[str, str], home: str | Path, now_ns: int, tally: Any = None
) -> list[str]:
    """The hourly sweep's part for live records (§4.6): `records` maps each live record of this host to its
    `scratch`. A directory straight under this host's `shiftlead-<uid>/` that is gone is made again (`0700`,
    `owner.json`, empty), one missing its `owner.json` gains it, and its stale files are touched (`_touch`).
    One elsewhere, not this uid's, or whose `owner.json` names another record or home is left alone. Returns
    the ids past `SWEEP_TOUCH_FILES`, each logged *large scratch* by the caller. `tally` (a `diskbook.Tally`)
    lists each directory touched and takes its size where the walk reached the end, and, where its `seat` is a
    dict, each record's count of inodes (`seat_count`), which the seat budget reads (TD-2133), with the pool's
    inode count (`f_files`, read once a call; 0 where `statvfs` fails) as its `pool` (`SEAT_SHARE`, TD-3010)."""
    try:
        p = ensure_parent(root)
    except (ScratchError, OSError):
        if tally is not None:
            tally.seat = None  # no seat walked under this root: the pass moves no spell (TD-2133)
        return []
    pool = pool_files(p)
    large: list[str] = []
    for record, given in records.items():
        path = Path(given)
        if not path.is_absolute() or not _under(path, p):
            continue
        try:
            try:
                st = path.lstat()
            except FileNotFoundError:
                path.mkdir(mode=0o700)
                write_owner(path, record, home)
                if tally is not None and tally.seat is not None:
                    tally.seat[record] = {"inodes": 0, "largest": [], "cut": False, "pool": pool}
                continue
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
                _skipped(tally, record)
                continue
            got = owner(path)
            if got is None and not (path / OWNER).exists():
                write_owner(path, record, home)
            elif not got or got.get("id") != record or got.get("home") != str(home):
                _skipped(tally, record)
                continue
        except OSError:
            _skipped(tally, record)
            continue
        size: list[int] = []
        inodes: dict[str, int] = {}
        cut = _touch(path, now_ns, SWEEP_TOUCH_FILES, size, inodes)
        if cut:
            large.append(record)
        if tally is not None and tally.seat is not None:  # §4.6 *A seat is told instead* (TD-2133)
            tally.seat[record] = seat_count(inodes, cut, pool)
        if tally is not None:
            if size:
                tally.measure(path, size[0] + st.st_size)  # the directory's own entry too, as `size_of` counts
            else:  # a large scratch's touch walk stopped short: sized by a bounded walk of its own, else as last
                tally.measure(path, deadline=diskbook.deadline())
    return large


def _skipped(tally: Any, record: str) -> None:
    """A live record whose scratch this pass left unwalked: marked in `tally.seat` so its spell stands, since only
    a record missing from it has ended (`seat_step`, TD-2133)."""
    if tally is not None and tally.seat is not None:
        tally.seat.setdefault(record, {"skipped": True})


# -- the seat budget (design §4.6 *A live seat's rebuildable copies*, *A seat is told instead*, TD-2133) -----------

SEAT_BUDGET = 250_000  # inodes a live seat's scratch may hold; over it on two hourly passes running, a spell starts
SEAT_BUDGET_CLEAR = 200_000  # under it (a walk not cut short) the spell ends
SEAT_LARGEST = 3  # the largest entries a spell, and its note, names
SEAT_SHARE = 3  # a count over the budget and over 1/SEAT_SHARE of the pool's inodes opens a spell at once (TD-3010)


def pool_files(path: str | Path) -> int:
    """The inodes the file system under `path` holds (`f_files`), 0 where `statvfs` fails or knows no count."""
    try:
        return max(0, int(os.statvfs(path).f_files))
    except (OSError, ValueError, OverflowError):
        return 0


def over_share(count: int, pool: int) -> bool:
    """More than a third of a known pool (§4.6 *A seat is told instead*, TD-3010); never where `pool` is 0."""
    return pool > 0 and count * SEAT_SHARE > pool


def _count(v: Any) -> int:
    """A count read from `disk.json` or a node's answer: 0 for anything that is not a whole number."""
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def seat_count(inodes: dict[str, int], cut: bool, pool: int = 0) -> dict[str, Any]:
    """One seat's reading for `tally.seat`: its total inodes, its `SEAT_LARGEST` largest entries directly under the
    scratch (`{"name", "inodes"}`, largest first, then by name), whether the walk was cut short, and the inodes its
    pool holds (`pool`, 0 where unknown; TD-3010)."""
    top = sorted(inodes.items(), key=lambda kv: (-kv[1], kv[0]))[:SEAT_LARGEST]
    return {
        "inodes": sum(inodes.values()),
        "largest": [{"name": n, "inodes": c} for n, c in top],
        "cut": bool(cut),
        "pool": _count(pool),
    }


def seat_step(old: dict[str, Any], seats: dict[str, dict[str, Any]], now: str) -> dict[str, dict[str, Any]]:  # noqa: C901 — TD-3727
    """The seats' spells after one hourly pass (§4.6 *A seat is told instead*), keyed by record. `seats` is the
    pass's `tally.seat`, every live seat; a record not in it has ended, and its spell with it, while one marked
    `skipped` (live, its scratch not walked this pass) keeps what it had, run and spell alike. A count over
    `SEAT_BUDGET` adds one to the record's run of passes over, and the second running opens the spell (`since`); an
    open spell ends under `SEAT_BUDGET_CLEAR` from a walk that reached the end. A cut walk counts what it saw, a
    lower bound: over the budget it counts, and otherwise it changes nothing, so it can start a spell and never end
    one. A reading under the budget with no spell open ends the run. A count over the budget that is also over a third
    of its reading's `pool` (`SEAT_SHARE`, TD-3010) opens the spell on this pass, marked `share` with that `pool`,
    which the spell keeps while it is open; a spell opened by two readings never gains them."""
    out: dict[str, dict[str, Any]] = {}
    for record, got in seats.items():
        was = old.get(record) if isinstance(old.get(record), dict) else {}
        if not isinstance(got, dict):
            continue
        if got.get("skipped"):
            if was:
                out[record] = dict(was)
            continue
        count = _count(got.get("inodes"))
        cut = bool(got.get("cut"))
        since = was.get("since") if isinstance(was.get("since"), str) else None
        share = bool(was.get("share")) if since else False
        pool = _count(was.get("pool")) if share else 0
        if count > SEAT_BUDGET:
            passes = _count(was.get("passes")) + 1
            if not since:
                if over_share(count, _count(got.get("pool"))):
                    since, share, pool = now, True, _count(got.get("pool"))
                elif passes >= 2:
                    since = now
        elif since:
            if count < SEAT_BUDGET_CLEAR and not cut:
                continue
            passes = _count(was.get("passes"))
        elif cut and was:
            out[record] = dict(was)  # a lower bound under the line neither counts nor breaks the run
            continue
        else:
            continue
        one: dict[str, Any] = {"passes": passes, "inodes": count, "largest": list(got.get("largest") or [])}
        if since:
            one["since"] = since
        if share:
            one["share"], one["pool"] = True, pool
        out[record] = one
    return out


def seats_over(spells: dict[str, Any]) -> list[dict[str, Any]]:
    """Every open spell for the `disk` reading's `seats_over` (§4.6 *A seat is told instead*): record, `since`,
    its count and largest entries, by record. Reading it changes nothing."""
    out = []
    for record, one in sorted(spells.items()):
        if isinstance(one, dict) and isinstance(one.get("since"), str):
            out.append(
                {
                    "record": record,
                    "since": one["since"],
                    "inodes": _count(one.get("inodes")),
                    "largest": [x for x in one.get("largest") or [] if isinstance(x, dict)],
                }
            )
            if one.get("share"):
                out[-1].update(share=True, pool=_count(one.get("pool")))
    return out


def seat_note(spell: dict[str, Any]) -> str:
    """The one `system` note a seat over its budget gets (§4.6 *A seat is told instead*): what it holds, its
    largest entries, and what to do."""
    largest = ", ".join(
        f"{x.get('name')} ({_count(x.get('inodes')):,})" for x in spell.get("largest") or [] if isinstance(x, dict)
    )
    return (
        f"Your scratch holds {_count(spell.get('inodes')):,} files, over the {SEAT_BUDGET:,} a seat may keep "
        "(design §4.6 *A live seat's rebuildable copies*)."
        + (
            f" That is more than a third of the {_count(spell.get('pool')):,} files the shared temporary space holds,"
            " so it is told at once."
            if spell.get("share")
            else ""
        )
        + (f" The largest entries in it: {largest}." if largest else "")
        + " Move a copy you still need under $SHIFTLEAD_SCRATCH/copies/, release a finished one by renaming it to"
        " $SHIFTLEAD_SCRATCH/copies/.gone-<name> (the next hourly pass removes it), and remove what you no longer"
        " need; test runs go by themselves within two hours."
    )


# -- the disk sweep's scratch rule (design §4.6 *The disk sweep*, TD-1945) ----------------------------------------

UNNAMED_AFTER_S = 3600  # a directory no record names (or naming a gone home) goes an hour after its newest write
FUTURE_AFTER_S = 86_400  # a modification time further than this past now says nothing of a write (§4.6, TD-2126)
GIT_WORK = "git work"
UNREMOVED = "could not be removed"
GIT_STEP = 20.0  # each git read's own timeout


def _git_dirs(path: Path, weigh_tests: bool = True, limit: float | None = None) -> list[tuple[str, Path]]:
    """Every git store under `path`, not following a symlink: (`clone`, its directory) for a `.git` directory or a
    bare repo (a directory holding `HEAD`, `objects` and `refs`), (`worktree`, its directory) for a `.git` file. A
    store's own insides are not walked. Raises OSError where a directory cannot be read: kept as *git work*. With
    `weigh_tests` false, a `pytest-of-*/` or a marked test root directly under `path` is not walked (§4.6 *The
    pressure pass*, rule 2): its fixture repos are no one's work. Past `limit` (monotonic) it raises `TimeoutError`,
    an OSError, so a walk cut short reads as held."""
    found: list[tuple[str, Path]] = []
    todo = [path]
    while todo:
        if limit is not None and time.monotonic() > limit:
            raise TimeoutError(f"git walk of {path} cut short")
        d = todo.pop()
        names = {e.name: e for e in os.scandir(d)}
        if "HEAD" in names and "objects" in names and "refs" in names:
            found.append(("clone", d))  # a bare repo
            continue
        for name, e in names.items():
            if e.is_symlink():
                continue
            if name == ".git":
                found.append(("clone" if e.is_dir(follow_symlinks=False) else "worktree", d))
            elif e.is_dir(follow_symlinks=False):
                if not weigh_tests and d == path and _test_root(e):
                    continue
                todo.append(Path(e.path))
    return found


def _test_root(e: os.DirEntry[str]) -> bool:
    """A directory entry that is a test run's own: `pytest-of-*`, or one holding the suite's mark, whatever its pid."""
    return e.name.startswith("pytest-of-") or os.path.lexists(os.path.join(e.path, TEST_RUN_MARK))


def _repo_root(d: Path) -> Path | None:
    """The checkout of the repo a store names, whose `docs/cadence.toml` the *landed* test reads; None for a
    bare repo."""
    from sessionorc import gitinfo

    common = gitinfo._git(d, "rev-parse", "--path-format=absolute", "--git-common-dir", timeout=GIT_STEP)
    if not common:
        return None
    c = Path(common.strip())
    return c.parent if c.name == ".git" else None


def _branch_holds(d: Path, ref: str, branch: str, upstream: str | None, root: Path | None, merges: bool = True) -> bool:
    """Whether one branch (or a detached `HEAD`, `branch` empty) holds work: not *landed* and commits only on this
    machine by §4.2's one measure, its `ahead` read against its upstream."""
    from sessionorc import gitinfo

    if branch and gitinfo.landed_of(d, ref, root=root, need_pin=True, timeout=GIT_STEP) in gitinfo.LANDED:
        return False
    ahead = 0
    if upstream:
        out = gitinfo._git(d, "rev-list", "--count", f"{upstream}..{ref}", timeout=GIT_STEP)
        if out is None or not out.strip().isdigit():
            return True
        ahead = int(out.strip())
    n, against = gitinfo._unpushed(d, branch or "(detached)", upstream, ahead, GIT_STEP, ref=ref, merges=merges)
    return n > 0 or not against


def unread_git(d: Path) -> bool:
    """Whether git could not read part of a clone's or a bare repo's own git directory (§4.6 *A repo git reads in
    part*): an entry this process may not read, or a ref git skips as broken. Git skips such a ref, or a stash's
    reflog, and exits 0, so no exit code tells."""
    from sessionorc import gitinfo

    git_dir = d / ".git" if os.path.isdir(d / ".git") else d
    todo = [git_dir]
    try:
        while todo:
            with os.scandir(todo.pop()) as it:
                for e in it:
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        todo.append(Path(e.path))  # one that cannot be listed raises as it is walked
                    elif not os.access(e.path, os.R_OK):
                        return True
        cp = subprocess.run(
            [*gitinfo.GIT, "-C", str(d), "for-each-ref", "--format=%(refname)"],
            capture_output=True,
            timeout=GIT_STEP,
            env={**gitinfo.read_only_env(), "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return True
    return cp.returncode != 0 or b"ignoring broken ref" in cp.stderr


def _store_holds(kind: str, d: Path, merges: bool = True) -> bool:  # noqa: C901 — TD-3727
    """Whether one store under scratch holds git work (§4.6): a clone over every local branch and its stash, a
    worktree over its own checked-out branch or detached `HEAD`; a work tree with modified or untracked files; or
    a read that failed, or a clone git reads in part (`unread_git`). `merges` false writes nothing in the store
    (`gitinfo._not_in_upstream`)."""
    from sessionorc import gitinfo

    if kind == "clone" and unread_git(d):
        return True
    root = _repo_root(d)
    bare = gitinfo._git(d, "rev-parse", "--is-bare-repository", timeout=GIT_STEP)
    if bare is None:
        return True
    if bare.strip() != "true":
        status = gitinfo._git(d, "status", "--porcelain", "--untracked-files=all", timeout=GIT_STEP)
        if status is None or status.strip():
            return True
    if kind == "worktree":
        branch = (gitinfo._git(d, "symbolic-ref", "-q", "--short", "HEAD", timeout=GIT_STEP) or "").strip()
        if not branch:
            return _branch_holds(d, "HEAD", "", None, root, merges)
        refs = [(branch, f"refs/heads/{branch}")]
    else:
        out = gitinfo._git(d, "for-each-ref", "--format=%(refname:short)", "refs/heads", timeout=GIT_STEP)
        if out is None:
            return True
        refs = [(b, f"refs/heads/{b}") for b in out.split()]
        head = (gitinfo._git(d, "symbolic-ref", "-q", "--short", "HEAD", timeout=GIT_STEP) or "").strip()
        has_head = gitinfo._git(d, "rev-parse", "--verify", "-q", "HEAD^{commit}", timeout=GIT_STEP) is not None
        if not head and has_head and _branch_holds(d, "HEAD", "", None, root, merges):
            return True
        stash = gitinfo._git(d, "rev-parse", "--verify", "-q", "refs/stash", timeout=GIT_STEP)
        if stash is not None:
            n = gitinfo._git(d, "rev-list", "--count", "refs/stash", "--not", "--remotes", timeout=GIT_STEP)
            if n is None or not n.strip().isdigit() or int(n.strip()):
                return True
    for branch, ref in refs:
        up = gitinfo._git(
            d, "rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{branch}@{{upstream}}", timeout=GIT_STEP
        )
        upstream = (up or "").strip() or None
        if upstream and gitinfo._git(d, "rev-parse", "--verify", "-q", upstream, timeout=GIT_STEP) is None:
            upstream = None  # an upstream gone: passed as none, so `<ref> --not --remotes` answers
        if _branch_holds(d, ref, branch, upstream, root, merges):
            return True
    return False


OPEN_BITS = stat.S_IRUSR | stat.S_IXUSR  # what listing a folder and reading in it takes


def _shut(st: os.stat_result) -> bool:
    """A folder of this uid lacking the owner's read or search bit."""
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and st.st_mode & OPEN_BITS != OPEN_BITS


def _give(d: str | Path, st: os.stat_result, given: list[tuple[str, int]]) -> None:
    """Give a shut folder its read and search bits, noting in `given` the mode `_put_back` returns it to."""
    if _shut(st):
        mode = stat.S_IMODE(st.st_mode)
        os.chmod(d, mode | OPEN_BITS)
        given.append((str(d), mode))


def _put_back(given: list[tuple[str, int]]) -> None:
    for d, mode in reversed(given):  # a folder's own before its parent's
        try:
            os.chmod(d, mode)
        except FileNotFoundError:  # removed
            pass
        except OSError as err:
            logging.getLogger(__name__).warning("could not put back the mode of %s: %s", d, err)


@contextlib.contextmanager
def opened(path: str | Path) -> Iterator[None]:
    """Give every folder of this uid under `path`, itself included, the owner's read and search bits where it lacks
    them, and put each mode back on the way out (§4.6 *A folder that cannot be listed*, TD-3985). A folder that stays
    unreadable, another uid's say, is left to the reader that needs it, which raises."""
    given: list[tuple[str, int]] = []
    todo = [str(path)]
    try:
        while todo:
            d = todo.pop()
            try:
                st = os.lstat(d)
                if not stat.S_ISDIR(st.st_mode):
                    continue
                _give(d, st, given)
                with os.scandir(d) as it:
                    todo += [e.path for e in it if e.is_dir(follow_symlinks=False)]
            except OSError:
                continue
        yield
    finally:
        _put_back(given)


def git_work(path: str | Path, weigh_tests: bool = True, limit: float | None = None, merges: bool = True) -> bool:
    """Whether a scratch directory holds git work and is kept (*git work*, §4.6): any store under it that holds
    some, or a tree or store that cannot be read. `weigh_tests` false is the pressure pass's rule 2 alone. Past
    `limit` (monotonic), read in the walk and between stores, it is held (§4.6 *tool temp*). `merges` false writes
    nothing in a store."""
    try:
        stores = _git_dirs(Path(path), weigh_tests, limit)
    except OSError:
        return True
    for kind, d in stores:
        if limit is not None and time.monotonic() > limit:
            return True
        if _store_holds(kind, d, merges):
            return True
    return False


def _worktree_mains(path: Path) -> list[Path]:
    """The repos whose worktrees lie under `path` (by each `.git` file's `gitdir:`), for `git worktree prune` once
    it is gone."""
    mains: list[Path] = []
    try:
        stores = _git_dirs(path)
    except OSError:
        return mains
    for kind, d in stores:
        if kind != "worktree":
            continue
        try:
            line = (d / ".git").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if line.startswith("gitdir:"):
            g = Path(line.removeprefix("gitdir:").strip())
            if g.parent.name == "worktrees":
                common = g.parent.parent
                mains.append(common.parent if common.name == ".git" else common)
    return mains


def _written_at(mtime: float, now: float) -> float:
    """A modification time as a write's time: 0 where it lies more than `FUTURE_AFTER_S` past `now`, which says
    nothing about when the entry was written (§4.6 *A live seat's rebuildable copies*, part 1)."""
    return mtime if mtime <= now + FUTURE_AFTER_S else 0.0


def _newest_write(path: Path, now: float) -> float:
    """The newest write under `path`, itself included, by `_written_at` against `now`, not following a symlink and
    still walking a directory dated far ahead; an entry that cannot be read counts as written now, so it never ages
    a directory past its hour."""
    newest = _written_at(path.lstat().st_mtime, now)
    todo = [path]
    while todo:
        try:
            entries = list(os.scandir(todo.pop()))
        except OSError:
            return time.time()
        for e in entries:
            try:
                newest = max(newest, _written_at(e.stat(follow_symlinks=False).st_mtime, now))
                if e.is_dir(follow_symlinks=False):
                    todo.append(Path(e.path))
            except FileNotFoundError:
                continue
            except OSError:
                return time.time()
    return newest


def prune_worktrees(mains: list[Path]) -> None:
    """`git worktree prune` in each repo a removed directory held a worktree of (`_worktree_mains`)."""
    import shutil

    for m in mains:
        git = shutil.which("git") or "git"
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run([git, "-C", str(m), "worktree", "prune"], capture_output=True, timeout=GIT_STEP)


def _remove(path: Path, floor: Path | None = None) -> None:  # noqa: C901 — TD-3727
    """Remove a scratch directory whole, a symlink inside it as a link, read-only directories made writable. With
    `floor`, the retry never makes `floor`'s parent writable, which for *tool temp* is `/tmp` or the tool's root.
    Its `owner.json` goes last: a removal that fails part way leaves a directory the next pass still knows (§4.6)."""
    import shutil

    def again(fn, p, exc):
        if isinstance(exc, FileNotFoundError):  # the other remover took it (§4.6 *The pressure pass*)
            return
        lists = fn in (os.open, os.scandir)  # calling either again would remove nothing
        shut = lists and not os.access(p, os.R_OK | os.X_OK)  # read before the bits are given
        with contextlib.suppress(OSError):
            if floor is None or os.path.abspath(p) != os.path.abspath(floor):
                os.chmod(os.path.dirname(p), 0o700)
            if not os.path.islink(p) and os.path.isdir(p):
                os.chmod(p, 0o700)
        if not lists:
            fn(p)
            return
        if not shut or not os.access(p, os.R_OK | os.X_OK):
            raise exc
        shutil.rmtree(p, onexc=again)  # a folder that could not be listed, now it can

    if not os.path.islink(path) and os.path.lexists(path / OWNER):
        try:
            entries = list(os.scandir(path))
        except PermissionError:
            os.chmod(path, 0o700)
            entries = list(os.scandir(path))
        for e in entries:
            if e.name == OWNER:
                continue
            if e.is_dir(follow_symlinks=False):
                shutil.rmtree(e.path, onexc=again)
                continue
            try:
                os.unlink(e.path)
            except OSError as err:
                again(os.unlink, e.path, err)
    shutil.rmtree(path, onexc=again)


def _keep(kept: list[tuple[str, str]], tally: Any, path: Path, why: str) -> None:
    """A directory a rule would otherwise take, kept: with why, and measured for the sweep's reading."""
    kept.append((str(path), why))
    if tally is not None:
        tally.measure(path, deadline=diskbook.deadline())
        tally.keep(path, why)


def _measure_once(tally: Any, path: Path, live: bool) -> None:
    """A directory no rule takes this pass is measured only where nothing has sized it yet; a live record's is
    sized by `keep_alive`'s touch walk."""
    if tally is not None and not live and not tally.known(path):
        tally.measure(path, deadline=diskbook.deadline())


def sweep(  # noqa: C901 — TD-3727
    root: str | Path,
    home: str | Path,
    named: dict[str, tuple[str, float | None]],
    keep_hours: float,
    now_s: float,
    live_now,
    transcript_roots: list[Path],
    tally: Any = None,
    dry: bool = False,
    deadline: float | None = None,
    stop: Callable[[], bool] | None = None,
    saver: Any = None,
) -> list[tuple[str, str]]:
    """The hourly sweep's scratch rule for directories no live record holds (§4.6 *The disk sweep*). `named` maps
    a record's `scratch` to the record naming it in the snapshot and when that record ended (None: live); it names
    the directory of that token under `root` too, the run's twin (`twin_named`, TD-3857). A directory
    straight under this host's `shiftlead-<uid>/` whose `owner.json` names this home goes once its record has
    been ended `keep_hours`, or, named by no record or naming a home that no longer exists, an hour after its
    newest write — unless `live_now(path)` (the records read again just before the removal) says a live record
    holds it, or it holds git work or a transcript store. A test run's own trees are not weighed as git work. With
    `saver` (a `keptwork.Saver`, the default-path home's alone), a directory whose only hold is git work is queued on
    it instead, and the caller's `flush` saves the work and removes it (*An ended run's git work is saved*). Never
    one naming another home that exists, nor one with
    no readable `owner.json`. After a removal, `git worktree prune` runs in each repo a worktree under it named.
    Returns the kept directories with why, and logs each removal. `tally` (a `diskbook.Tally`) lists each directory
    this home holds, measures each one the pass removes or keeps and each it has no size for, and counts what goes;
    one naming another home that exists is kept *another home*, its bytes that home's. `dry` removes nothing, each
    directory it would remove counted as gone in `tally`; past `deadline` (monotonic) it stops, the tally *partial*
    (a dry run's, §4.6 *The sweep's reading*, TD-1946). `stop` is the pressure pass's rule 2 (§4.6 *The pressure
    pass*): directories go longest-ended first, and its answer is read before each. A live run's twin is measured
    each pass, since `keep_alive` walks a record's scratch alone."""
    import logging

    log = logging.getLogger(__name__)
    p = parent(root)
    scratches = set(named)
    named = twin_named(named, root)
    kept: list[tuple[str, str]] = []
    weigh = None if stop is not None else tally  # under pressure only what goes is measured
    try:
        st = p.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            return kept
        entries = sorted(os.scandir(p), key=lambda e: e.name)
    except FileNotFoundError:
        return kept  # no scratch yet: none held
    except OSError:
        if tally is not None:
            tally.unlisted = True  # the last reading stands, *partial*
        return kept
    if stop is not None:  # a directory no record names has no end to wait for: first
        entries.sort(key=lambda e: named.get(e.path, (None, None))[1] or 0.0)
    for e in entries:
        if deadline is not None and time.monotonic() > deadline:
            if tally is not None:
                tally.unlisted = True
            break
        if stop is not None and stop():
            break
        path = Path(e.path)
        if not _under(path, p) or e.is_symlink() or not e.is_dir(follow_symlinks=False):
            continue
        try:
            if e.stat(follow_symlinks=False).st_uid != os.getuid():
                continue
            got = owner(path)
            if not got or not isinstance(got.get("home"), str):
                _keep(kept, weigh, path, "no owner")
                continue
            rid, ended = named.get(str(path), (None, None))
            if got["home"] != str(home):
                if Path(got["home"]).exists():
                    # another home's own agent sweeps it, never this one: reported kept, its bytes that home's
                    kept.append((str(path), "another home"))
                    if tally is not None:
                        tally.keep(path, "another home")
                    continue
                rid = None
            if tally is not None:
                tally.list(path)
            if rid is not None and (ended is None or now_s - ended < keep_hours * 3600):
                if ended is None and str(path) not in scratches:  # a twin: no `keep_alive` walk sizes it
                    if weigh is not None:
                        weigh.measure(path, deadline=diskbook.deadline())
                else:
                    _measure_once(weigh, path, ended is None)
                continue
            with contextlib.nullcontext() if dry else opened(path):
                if rid is None and now_s - _newest_write(path, now_s) < UNNAMED_AFTER_S:
                    _measure_once(weigh, path, False)
                    continue
                if live_now(str(path)):
                    _keep(kept, weigh, path, "live record")
                    continue
                if any(overlaps(path, t) for t in transcript_roots):
                    _keep(kept, weigh, path, "transcripts")
                    continue
                # one saved and not removed is weighed writing nothing, so it still reads as it was left (TD-3856)
                merges = saver is None or not saver.owes_removal(path)
                if git_work(path, weigh_tests=False, merges=merges):
                    if saver is None:
                        _keep(kept, weigh, path, GIT_WORK)
                    else:
                        saver.add(path, rid or got.get("id") or "", ended, live_now, transcript_roots, tally)
                    continue
                mains = _worktree_mains(path)
                if live_now(str(path)):  # read again just before the removal: the weigh can take a while
                    _keep(kept, weigh, path, "live record")
                    continue
                size = None
                if tally is not None:
                    size = tally.measure(path, deadline=diskbook.deadline())  # None past it: removed as last measured
                if dry:
                    if tally is not None:
                        tally.gone(path, size)
                    continue
                try:
                    _remove(path)
                except OSError as err:  # tried again at the next pass
                    log.warning("could not remove scratch %s: %s", path, err)
                    _keep(kept, weigh, path, UNREMOVED)
                    continue
                if tally is not None:
                    tally.gone(path, size)
                log.info("removed scratch %s (%s)", path, f"ended {rid}" if rid else "named by no live record")
                prune_worktrees(mains)
        except OSError as err:
            log.warning("could not weigh or remove scratch %s: %s", path, err)
    return kept


# -- the pressure pass (design §4.6 *The pressure pass*, TD-2081) --------------------------------------------------

PRESSURE_EVERY = 60  # seconds between readings of the pool's share free
PRESSURE_LOW = 0.25  # under this share free a reclaim starts
PRESSURE_CLEAR = 0.35  # a reclaim stops once back over this
PRESSURE_BACKOFF = 1800  # seconds no reclaim follows one that raised the share under `PRESSURE_RISE`
PRESSURE_RISE = 0.01  # one point of share free
PRESSURE_FALL = 0.05  # five more points down ends a backoff early
PRESSURE_KEEP_HOURS = 1.0  # rule 2's keep in place of `scratch_keep_hours`
PRESSURE_TELL = 0.15  # under this share free, once reclaimed from, a pool is *low* (TD-2083)
PRESSURE_WALK_S = 30.0  # the one walk that names a low pool's largest holders
PRESSURE_HOLDERS = 3
PRESSURE_FULL = 0.05  # under this share free a full spell begins (§4.6, TD-3460)
PRESSURE_USABLE = 0.10  # at or over this it ends
FULL_KEEP = 86_400  # seconds an ended spell is kept
FULL_LOG_KEEP = 90 * 86_400  # seconds `full_log` keeps an ended spell (§4.6 *A lasting record of full spells*)
TMP_ROOT = "/tmp"  # watched as the pool `tmp` where it lies on a file system no named pool is on
FULL_LEAD = 120  # seconds before a spell's start that still count as in it (both edges in)
# told when memory runs short (§4.6, TD-2127, built by TD-2136): read every `PRESSURE_EVERY` too (`sessionorc.memory`)
MEMORY_LOW = 0.10  # two readings running under this share free make a half *turning*
MEMORY_CLEAR = 0.20  # the first reading over this ends it
# a host's room for the home's own starts (§4.9 *Room on a host*, TD-2512, built by TD-2886)
SESSION_MEMORY = 512 * 1024**2  # bytes each session not yet holding its memory is counted at (the cap's own figure)
SESSION_WARM = 120  # seconds after its `created` a live record is still counted at `SESSION_MEMORY`
LEFT_EVERY = 600  # seconds between walks of `/proc` (§4.6 *The process reading*)
LEFT_WALK_S = 10.0  # one walk's bound; twice this and it is cut with no holders
LEFT_SLACK = 60  # seconds a process may start before its record's `created` and still be that run's
# told what finished sessions left running (§4.6, TD-2127, built by TD-2137)
LEFT_AGE = 3600  # a process younger than this is never named
LEFT_RAISE = (512 * 1024**2, 25)  # bytes or processes, trees included: two `LEFT_EVERY` walks at or over start a spell
LEFT_CLEAR = (256 * 1024**2, 10)  # the first complete `LEFT_EVERY` walk under both ends it
LEFT_ENDED_KEEP = 90 * 86_400  # an `ended_runs` span is kept this long after its `to`
LEFT_ENDED_RUNS = 20  # and at most this many runs an id
TEST_RUN_MARK = ".shiftlead-test-run"  # a suite's scratch root, holding its pid (TD-2084)
RUN_QUIET_S = 600  # rule 1: nothing under a run written for ten minutes
BUILD_QUIET_S = 86_400  # rule 3: nothing under a build leftover written for a day
BUILD_LEFTOVERS = ("pdm-build-", "pdm-wheel-cache-")
_PYTEST_RUN = re.compile(r"pytest-\d+")
TEST_KEEP_S = 7200  # a live seat's ended test run stays readable this long (§4.6 *A live seat's rebuildable copies*)
RELEASE_WALK_S = 60.0  # the bound on one candidate's walk: the hourly release's, and rule 1's on a test run (TD-3379)
WALK_CUT = "walk cut short"
UNREADABLE = "unreadable: "
TEST_RUNS_DIR = ".shiftlead-test-runs"  # in a seat: one file per hand-run suite with its own `--basetemp`
RUN_LIST_MAX = 4096  # bytes read of a list file or a mark; a longer one is not ours
_RUN_FILE = re.compile(r"(\d+)-\d+")


class Backoff:
    """Whether a low reading starts a reclaim: none for `PRESSURE_BACKOFF` after one that raised the share free under
    a point, unless the share falls `PRESSURE_FALL` below that reclaim's last reading."""

    def __init__(self) -> None:
        self.until = 0.0
        self.floor: float | None = None

    def due(self, share: float | None, now: float) -> bool:
        if share is None or share >= PRESSURE_LOW:
            return False
        return now >= self.until or self.floor is None or share <= self.floor - PRESSURE_FALL

    def after(self, start: float, end: float | None, skipped: bool, now: float) -> bool:
        """Record a finished reclaim; True where it was weak (it raised the share under a point). One that skipped
        rule 2 starts no backoff and leaves any standing one, so the next reading tries again."""
        weak = end is None or end - start < PRESSURE_RISE
        if not weak:
            self.until, self.floor = 0.0, None
        elif not skipped:
            self.until, self.floor = now + PRESSURE_BACKOFF, start if end is None else end
        return weak


def _pid_gone(text: str) -> bool:
    """Whether a lock's text names a pid not running. Empty or unreadable, or another uid's pid, counts as live."""
    try:
        pid = int(text.strip())
        if pid <= 0:
            return False
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (ValueError, OSError, OverflowError):
        return False
    return False


def _run_over(run: Path) -> bool:
    """A pytest run's `.lock` is absent (it finished) or names a pid not running."""
    try:
        return _pid_gone((run / ".lock").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False


def _quiet_reading(
    path: Path,
    now: float,
    quiet_s: float,
    changed: bool = False,
    walk_s: float | None = None,
    dirs_changed: bool = False,
    give: bool = False,
) -> str:
    """`_quiet_walk`'s reading alone."""
    return _quiet_walk(path, now, quiet_s, changed, walk_s, dirs_changed, give)[0]


def _quiet_walk(  # noqa: C901 — TD-3727
    path: Path,
    now: float,
    quiet_s: float,
    changed: bool = False,
    walk_s: float | None = None,
    dirs_changed: bool = False,
    give: bool = False,
) -> tuple[str, str]:
    """A reading of `path`, and for `written` the entry that decided it, in words (`_decided`): `quiet` where nothing
    under `path` was written for `quiet_s`, each time read by `_written_at`; `cut` where the walk passed its bound
    (`walk_s`, else `diskbook.WALK_S`); `written` otherwise, an entry that cannot be read included. `changed` also
    reads each entry's change time, which a copy or a move into the tree cannot set back (§4.6 *tool temp*);
    `dirs_changed` reads only each directory's (part 4 of *A live seat's rebuildable copies*), since a file's change
    time moves with its link count, which each `git clone` that hardlinks the same objects bumps in every earlier
    clone (TD-2626). `give` opens each shut folder of this uid for the walk and puts its mode back after (§4.6 *A
    folder that cannot be listed*, TD-3989); a shut folder's change time is never read, since that putting back moves
    it."""
    cut = now - quiet_s
    limit = diskbook.deadline() if walk_s is None else time.monotonic() + walk_s

    def at(st: os.stat_result) -> float:
        written = _written_at(st.st_mtime, now)
        if (changed or (dirs_changed and stat.S_ISDIR(st.st_mode))) and not _shut(st):
            return max(written, st.st_ctime)
        return written

    here = path  # the entry being read, named where it decides the reading
    given: list[tuple[str, int]] = []
    try:
        top = path.lstat()
        if (t := at(top)) > cut:
            return "written", _decided(path, here, t)
        if give:
            _give(path, top, given)
        todo = [path]
        while todo:
            if time.monotonic() > limit:
                return "cut", ""
            here = todo.pop()
            for e in list(os.scandir(here)):
                try:
                    st = e.stat(follow_symlinks=False)
                    if (t := at(st)) > cut:
                        return "written", _decided(path, Path(e.path), t)
                    if e.is_dir(follow_symlinks=False):
                        if give:
                            _give(e.path, st, given)
                        todo.append(Path(e.path))
                except FileNotFoundError:
                    continue
    except OSError:
        return "written", _decided(path, here, None)
    finally:
        _put_back(given)
    return "quiet", ""


def _decided(root: Path, path: Path, at: float | None) -> str:
    """`written: '<path under root>' dated <UTC>`, or `unreadable: '<path>'` with no time; the name by `repr`, since a
    test may name a file with bytes no terminal or JSON reader takes."""
    name = repr(os.path.relpath(path, root))
    if at is None:
        return f"{UNREADABLE}{name}"
    return f"written: {name} dated {datetime.fromtimestamp(at, UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}"


def _past_keep(run: Path, now: float, keep_s: float) -> bool:
    """Whether a finished test run still there is past its keep (§4.6 *A live seat's rebuildable copies*, part 3). Its
    end is read as the newest of its own directory's modification time, which pytest moves as it removes its `.lock`,
    and its `.lock`'s and mark's, a time past `now` left out. For a killed run that is its start, so it is named early
    by at most the run's length. Nothing readable is past it; a run gone meanwhile is not."""
    if not os.path.lexists(run):
        return False
    end = 0.0
    for p in (run, run / ".lock", run / TEST_RUN_MARK):
        with contextlib.suppress(OSError):
            t = p.lstat().st_mtime
            end = max(end, t if t <= now else 0.0)
    return now - end > keep_s


def _quiet(
    path: Path,
    now: float,
    quiet_s: float,
    changed: bool = False,
    walk_s: float | None = None,
    give: bool = False,
) -> bool:
    """Whether `_quiet_reading` reads `path` as quiet; a walk cut short is not."""
    return _quiet_reading(path, now, quiet_s, changed, walk_s, give=give) == "quiet"


def _size_opened(path: Path, dry: bool = False) -> int | None:
    """`diskbook.size_of` with shut folders opened, unless a dry run; None past its bound."""
    with contextlib.nullcontext() if dry else opened(path):
        return diskbook.size_of(path, diskbook.deadline())


def _seats(root: str | Path, home: str | Path) -> list[Path]:
    """The run directories under the pool's `shiftlead-<uid>/` a reclaim reads: this uid's, not a symlink, with an
    `owner.json` naming this home or one that no longer exists. Another home's are that home's to reclaim. A parent
    that is a symlink, not a directory or another uid's is refused, as `sweep` and `ensure_parent` refuse it."""
    p = parent(root)
    out: list[Path] = []
    try:
        st = p.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            return out
        entries = sorted(os.scandir(p), key=lambda e: e.name)
    except OSError:
        return out
    for e in entries:
        path = Path(e.path)
        try:
            if not _under(path, p) or e.is_symlink() or not e.is_dir(follow_symlinks=False):
                continue
            if e.stat(follow_symlinks=False).st_uid != os.getuid():
                continue
        except OSError:
            continue
        got = owner(path)
        if not got or not isinstance(got.get("home"), str):
            continue
        if got["home"] == str(home) or not Path(got["home"]).exists():
            out.append(path)
    return out


def _dirs(path: Path) -> list[os.DirEntry[str]]:
    """The real directories straight under `path`, never a symlink; none where it cannot be read."""
    try:
        return [e for e in os.scandir(path) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def _test_runs(seat: Path, current: bool = False) -> list[Path]:
    """Rule 1's candidates directly under a seat: each `pytest-of-*/pytest-<N>/` that is over and not `pytest-current`'s
    target (`current`, the hourly release's: its target too, by the same test), and each directory whose
    `.shiftlead-test-run` names a pid not running."""
    out: list[Path] = []
    for e in _dirs(seat):
        if e.name.startswith("pytest-of-"):
            target = None if current else os.path.realpath(os.path.join(e.path, "pytest-current"))
            out += [
                Path(r.path)
                for r in _dirs(Path(e.path))
                if _PYTEST_RUN.fullmatch(r.name) and os.path.realpath(r.path) != target and _run_over(Path(r.path))
            ]
            continue
        try:
            if _pid_gone(Path(e.path, TEST_RUN_MARK).read_text(encoding="utf-8")):
                out.append(Path(e.path))
        except (OSError, ValueError):
            continue
    return out


def _read_small(path: Path) -> str | None:
    """A regular file of this uid, up to `RUN_LIST_MAX` bytes, never through a symlink; None for anything else."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            return None
        data = os.read(fd, RUN_LIST_MAX + 1)
        return None if len(data) > RUN_LIST_MAX else data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(fd)


def _listed_base(seat: Path, text: str) -> tuple[Path | None, bool]:
    """The base temp a list file names, with whether it is gone. None, not gone, where it is not a real directory of
    this uid strictly under the seat with no symlink on the way (§4.6 *A hand-run suite is marked*)."""
    real = Path(os.path.realpath(seat))
    if not os.path.isabs(text) or os.path.normpath(text) != text:
        return None, False
    try:
        parts = Path(text).relative_to(real).parts
    except ValueError:
        return None, False
    if not parts:
        return None, False
    at = real
    try:
        for part in parts:
            at = at / part
            st = at.lstat()
            if stat.S_ISLNK(st.st_mode):
                return None, False
    except FileNotFoundError:
        return None, True
    except OSError:
        return None, False
    return (at, False) if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() else (None, False)


def _listed_runs(seat: Path, dry: bool = False) -> list[Path]:
    """The hand-run suites a seat's run list names whose process has ended. A file whose path is gone, or whose mark
    names another pid (a later run reused the `--basetemp`), is removed, except by a dry run."""
    d = seat / TEST_RUNS_DIR
    try:
        st = d.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            return []
        entries = list(os.scandir(d))
    except OSError:
        return []
    out: list[Path] = []
    for e in entries:
        got = _RUN_FILE.fullmatch(e.name)
        text = _read_small(Path(e.path)) if got else None
        if text is None:
            continue
        base, gone = _listed_base(seat, text.rstrip("\n"))
        mark = None if base is None else _read_small(base / TEST_RUN_MARK)
        pid = None if mark is None else mark.strip()
        if gone or (pid is not None and pid.isdecimal() and pid != got[1]):
            if not dry:
                with contextlib.suppress(OSError):
                    os.unlink(e.path)
        elif pid is not None and _pid_gone(pid):
            out.append(base)
    return out


def _candidates(seat: Path, current: bool = False, dry: bool = False) -> list[Path]:
    """A seat's ended test runs, each once: rule 1's and the listed ones."""
    runs: dict[str, Path] = {}
    for run in [*_test_runs(seat, current), *_listed_runs(seat, dry)]:
        runs.setdefault(os.path.realpath(run), run)
    return list(runs.values())


def release(  # noqa: C901 — TD-3727
    root: str | Path,
    home: str | Path,
    transcript_roots: list[Path],
    now_s: float,
    tally: Any = None,
    dry: bool = False,
    deadline: float | None = None,
) -> list[tuple[str, str]]:
    """The hourly release of ended test runs from every directory `_seats` returns (§4.6 *A live seat's rebuildable
    copies*, part 3): each goes once nothing under it was written for `TEST_KEEP_S`, `pytest-current` unlinked while it
    still names it. One a write or a cut walk keeps past that is kept with why and logged (`_past_keep`, TD-3379). A
    path overlapping a transcript store is skipped, and past `deadline` (monotonic) the pass stops,
    its tally *partial*. A dry run counts what would go and removes nothing. Returns the runs kept, with why."""
    import logging

    log = logging.getLogger(__name__)
    kept: list[tuple[str, str]] = []
    for seat in _seats(root, home):
        for run in _candidates(seat, current=True, dry=dry):
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                if tally is not None:
                    tally.unlisted = True
                return kept
            if any(overlaps(run, t) for t in transcript_roots):
                continue
            walk_s = RELEASE_WALK_S if left is None else min(RELEASE_WALK_S, left)
            reading, why = _quiet_walk(run, now_s, TEST_KEEP_S, walk_s=walk_s, give=not dry)
            if reading == "cut":
                why = WALK_CUT
            if reading == "cut" or (reading == "written" and _past_keep(run, now_s, TEST_KEEP_S)):
                kept.append((str(run), why))  # the sweep logs each kept path with its why
                if tally is not None:
                    tally.keep(run, why)
            if reading != "quiet":
                continue
            size = _size_opened(run, dry) if tally is not None else None
            if dry:
                if tally is not None:
                    tally.gone(run, size)
                continue
            link = run.parent / "pytest-current"
            target = os.path.realpath(run)
            try:
                _remove(run)
            except OSError as err:
                log.warning("could not release %s: %s", run, err)
                continue
            if tally is not None:
                tally.gone(run, size)
            log.info("released test run %s", run)
            with contextlib.suppress(OSError):
                if link.is_symlink() and os.path.realpath(link) == target:
                    link.unlink()
    return kept


COPIES_DIR = "copies"  # in a seat: the one place for a review copy or an exported tree (TD-2132)
COPY_KEEP_S = 86_400  # the hourly pass takes a copy after a quiet day
COPY_PRESSURE_S = 7200  # the pressure pass's rule 4 after two quiet hours
GONE = ".gone-"  # a copy renamed on its way out, so a reader gets *no such file* rather than a partial tree
IN_USE = "in use"
PROC_UNREAD = "processes unreadable"


def _copies(seat: Path, real_only: bool = False) -> Path | None:
    """A seat's `copies/`: a real directory of this uid, or the host agent's link to its twin's `copies/` on disk
    (§4.6 *A seat's copies lie on disk*, TD-2626), returned as the twin's directory; None for anything else, and for
    the link where `real_only` (the pressure pass's rule 4, which frees only the pool)."""
    d = seat / COPIES_DIR
    try:
        st = d.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return None if real_only else _linked_twin(seat, d)
    return d if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() else None


def _linked_twin(seat: Path, link: Path) -> Path | None:
    """The twin's `copies/` a seat's `copies` link names, where it is the host agent's own: an absolute target
    `<root>/shiftlead-<uid>/<the seat's token>/copies`, no symlink on the way from `shiftlead-<uid>/` down, each part
    a real directory of this uid, and the twin's `owner.json` the seat's own."""
    try:
        target = Path(os.readlink(link))
    except OSError:
        return None
    if not target.is_absolute() or os.path.normpath(target) != str(target) or target.name != COPIES_DIR:
        return None
    twin = target.parent
    if twin.name != seat.name or twin.parent.name != f"shiftlead-{os.getuid()}":
        return None
    for d in (twin.parent, twin, target):
        try:
            st = d.lstat()
        except OSError:
            return None
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            return None
    mine = owner(seat)
    return target if mine and owner(twin) == mine else None


def twin_of(scratch_path: str | Path, copies_root: str | Path) -> Path:
    """A run's twin on disk (§4.6 *A seat's copies lie on disk*, TD-2626): `<copies_root>/shiftlead-<uid>/<token>/`,
    the token the run's scratch directory's."""
    return parent(copies_root) / Path(scratch_path).name


def _own_link(seat: Path, link: Path) -> str | None:
    """The target of a seat's `copies` where it is a link of the host agent's own shape, whatever root it names:
    absolute, normalised, `<root>/shiftlead-<uid>/<the seat's token>/copies`; None for a directory, nothing, or any
    other link (§4.6 *A seat's copies lie on disk*, TD-2626)."""
    try:
        if not stat.S_ISLNK(link.lstat().st_mode):
            return None
        target = os.readlink(link)
    except OSError:
        return None
    t = Path(target)
    if not t.is_absolute() or os.path.normpath(target) != target or t.name != COPIES_DIR:
        return None
    if t.parent.name != seat.name or t.parent.parent.name != f"shiftlead-{os.getuid()}":
        return None
    return target


def link_copies(scratch_path: str | Path, copies_root: str | Path, record: str, home: str | Path) -> str | None:  # noqa: C901 — TD-3727
    """Give a run's scratch its `copies` link to a twin on disk (§4.6 *A seat's copies lie on disk*, TD-2626): the
    twin `0700` with the scratch's `owner.json` and an empty `copies/`, then `$SHIFTLEAD_SCRATCH/copies` a symlink
    to it. A real `copies/`, or a link of any shape but the host agent's own, is left as it is. The host agent's own
    link is kept where it names this `copies_root`'s twin, which is made again where it is gone (the hourly pass
    weighs a twin and its scratch apart, so a kept scratch can outlive its twin); one naming another root, or any
    while `copies_root` is off, is dropped first, so new copies land by the current rule. A twin there whose
    `owner.json` names another record or home is never used. Returns the twin's `copies/`, or None where nothing is
    linked (no `copies_root`, or one that cannot be used): a failure never fails the run, and drops the host agent's
    own link, so its seat can make a real `copies/` itself."""
    seat = Path(scratch_path)
    link = seat / COPIES_DIR
    own = _own_link(seat, link)
    if own is None and os.path.lexists(link):
        return None
    if own is not None and (not copies_root or own != str(twin_of(seat, copies_root) / COPIES_DIR)):
        with contextlib.suppress(OSError):
            os.unlink(link)
        own = None
    if not copies_root:
        return None
    try:
        p = ensure_parent(copies_root)
        twin = p / seat.name
        try:
            twin.mkdir(mode=0o700)
            write_owner(twin, record, home)
        except FileExistsError:
            st = twin.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
                raise ScratchError(f"{twin} is not a directory of this uid") from None
            if owner(twin) != {"id": record, "home": str(home)}:
                raise ScratchError(f"{twin} is another record's") from None
        target = twin / COPIES_DIR
        with contextlib.suppress(FileExistsError):
            target.mkdir(mode=0o700)
        if not stat.S_ISDIR(target.lstat().st_mode):
            raise ScratchError(f"{target} is not a directory")
        if own is None:
            os.symlink(target, link)
    except (ScratchError, OSError):
        if own is not None:
            with contextlib.suppress(OSError):
                os.unlink(link)
        return None
    return str(target)


def real_copies(scratch_path: str | Path) -> None:
    """Make a run's `copies/` a real directory in its scratch, dropping the host agent's own link (§4.6 *Scratch
    lies on disk*, TD-3857). A directory or another's link already there is left, and a failure never fails the
    run: the session makes its own."""
    link = Path(scratch_path) / COPIES_DIR
    with contextlib.suppress(OSError):
        if _own_link(Path(scratch_path), link) is not None:
            os.unlink(link)
        link.mkdir(mode=0o700, exist_ok=False)


def write_run_owner(scratch_path: str | Path, record: str, home: str | Path) -> None:
    """Write whose a run's scratch is, once its id is known, and the same into its twin's `owner.json` where its
    `copies` is the host agent's link (§4.6 *A seat's copies lie on disk*, TD-2626): the link is read before the
    scratch's owner changes, while the twin's still equals it, so part 4 and the twin sweep go on following it."""
    path = Path(scratch_path)
    target = _linked_twin(path, path / COPIES_DIR)
    write_owner(path, record, home)
    if target is not None:
        write_owner(target.parent, record, home)


def twin_named(named: dict[str, tuple[str, float | None]], root: str | Path) -> dict[str, tuple[str, float | None]]:
    """The scratch rule's `named` as it reads `root`: each record's directory there, the one with its scratch's
    token, so a run's twin is weighed by its run's record (§4.6 *A twin among a root's own directories*,
    TD-3857). A directory two records name is live while either is, else has the later end."""
    out: dict[str, tuple[str, float | None]] = {}
    for path, (rid, ended) in named.items():
        key = str(twin_of(path, root))
        prev = out.get(key)
        if prev is None or (prev[1] is not None and (ended is None or ended > prev[1])):
            out[key] = (rid, ended)
    return out


def _copy_dirs(copies: Path, gone: bool) -> list[Path]:
    """The real directories straight under `copies` that resolved lie under it: the `.gone-*` ones (`gone`), or the
    candidates. A plain file there is never aged."""
    real = os.path.realpath(copies)
    out: list[Path] = []
    for e in sorted(_dirs(copies), key=lambda e: e.name):
        if e.name.startswith(GONE) != gone:
            continue
        if os.path.dirname(os.path.realpath(e.path)) != real:
            continue
        out.append(Path(e.path))
    return out


def _proc_paths(base: str) -> set[str]:
    """The paths the process at `base` (`/proc/<pid>`) holds: its working directory, root, executable, mapped files
    and open files."""
    got: set[str] = set()

    def link(p: str) -> None:
        with contextlib.suppress(FileNotFoundError):  # a zombie's, or an fd closed while it was read
            got.add(os.readlink(p).removesuffix(" (deleted)"))

    for name in ("cwd", "root", "exe"):
        link(f"{base}/{name}")
    with open(f"{base}/maps", encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.rstrip("\n").split(None, 5)
            if len(parts) == 6 and parts[5].startswith("/"):
                got.add(parts[5].removesuffix(" (deleted)"))
    for fd in os.listdir(f"{base}/fd"):
        link(f"{base}/fd/{fd}")
    return got


def held_paths(proc: str = "/proc") -> set[str] | None:
    """Every path a process of this uid holds (§4.6 *A live seat's rebuildable copies*, part 4), read once a pass. A
    process that has gone is skipped, and so is one the kernel refuses to show (it holds capabilities this process
    lacks, or is marked not dumpable: `systemd --user`, `gpg-agent`, a container's), which is not seen, as one in
    another pid namespace is not; None where `proc` cannot be listed or a process of this uid cannot be read for any
    other reason, so every copy is kept."""
    uid = os.getuid()
    try:
        pids = [e.name for e in os.scandir(proc) if e.name.isdecimal()]
    except OSError:
        return None
    held: set[str] = set()
    for pid in pids:
        try:
            if os.stat(f"{proc}/{pid}").st_uid != uid:
                continue
            held |= _proc_paths(f"{proc}/{pid}")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        except OSError:
            return None
    return held


def _copy_reading(
    path: Path,
    now_s: float,
    quiet_s: float,
    walk_s: float | None,
    held: Callable[[], set[str] | None],
    give: bool = True,
) -> str:
    """`take` where a copy may go; `written` where something under it was written within `quiet_s`, by modification
    and directory change times; else why it is kept: the walk cut short, an entry that cannot be read (named), a
    process in it, `/proc` unreadable, git work. `give`, false in a dry run, opens shut folders for what it reads."""
    reading, why = _quiet_walk(path, now_s, quiet_s, walk_s=walk_s, dirs_changed=True, give=give)
    if reading == "cut":
        return WALK_CUT
    if reading != "quiet":
        return why if why.startswith(UNREADABLE) else "written"
    got = held()
    if got is None:
        return PROC_UNREAD
    real = os.path.realpath(path)
    if any(p == real or p.startswith(real + os.sep) for p in got):
        return IN_USE
    with opened(path) if give else contextlib.nullcontext():
        if git_work(path, limit=time.monotonic() + (RELEASE_WALK_S if walk_s is None else walk_s)):
            return GIT_WORK  # past its bound too: a read cut short holds the copy
    return "take"


def _gone_to(copies: Path, name: str) -> Path:
    """A free `.gone-<name>`, with a suffix `-<n>` where that name exists, the name cut to fit a file name's bound."""
    name = name.encode()[:200].decode(errors="ignore")
    at, n = copies / f"{GONE}{name}", 0
    while os.path.lexists(at):
        n += 1
        at = copies / f"{GONE}{name}-{n}"
    return at


def _drop_copy(path: Path, copies: Path) -> None:
    """Rename a copy to a free `.gone-*`, remove it, then `git worktree prune` where it carried a worktree."""
    with opened(path):
        mains = _worktree_mains(path)
    gone = _gone_to(copies, path.name)
    os.rename(path, gone)
    try:
        _remove(gone)
    finally:  # a removal that failed leaves a .gone-* the next pass finishes, and the worktrees pruned now
        prune_worktrees(mains)


def _finish_gone(copies: Path, transcript_roots: list[Path], log: Any) -> None:
    """Remove the `.gone-*` a pass left behind, with no age test."""
    for g in _copy_dirs(copies, gone=True):
        if any(overlaps(g, t) for t in transcript_roots):
            continue
        try:
            _remove(g)
        except OSError as err:
            log.warning("could not finish %s: %s", g, err)


def held_once() -> Callable[[], set[str] | None]:
    """`held_paths`, read at the first call and kept for the pass."""
    got: list[set[str] | None] = []

    def held() -> set[str] | None:
        if not got:
            got.append(held_paths())
        return got[0]

    return held


def release_copies(  # noqa: C901 — TD-3727
    root: str | Path,
    home: str | Path,
    transcript_roots: list[Path],
    now_s: float,
    tally: Any = None,
    dry: bool = False,
    deadline: float | None = None,
    held: Callable[[], set[str] | None] | None = None,
    seen: set[str] | None = None,
) -> list[tuple[str, str]]:
    """The hourly release of a seat's `copies/` (§4.6 *A live seat's rebuildable copies*, part 4), over the directories
    `_seats` returns: the `.gone-*` left behind are finished first, then each copy goes once nothing under it was
    written for `COPY_KEEP_S`, unless a process of this uid holds a path under it, it holds git work, or `/proc` cannot
    be read. A path overlapping a transcript store is skipped; past `deadline` the pass stops, its tally *partial*. A
    dry run counts what would go and removes nothing. `held` is the pass's one `/proc` reading (`held_once`), shared
    by every root, and `seen` the `copies/` the pass has read, by resolved path: a twin under a root walked is
    come to twice, by its run's link and as a directory there. Returns the copies kept, with why."""
    import logging

    log = logging.getLogger(__name__)
    kept: list[tuple[str, str]] = []
    held = held or held_once()
    seen = set() if seen is None else seen
    for seat in _seats(root, home):
        copies = _copies(seat)
        if copies is None or os.path.realpath(copies) in seen:
            continue
        seen.add(os.path.realpath(copies))
        if deadline is not None and time.monotonic() >= deadline:
            if tally is not None:
                tally.unlisted = True
            return kept
        if not dry:
            _finish_gone(copies, transcript_roots, log)
        for copy in _copy_dirs(copies, gone=False):
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                if tally is not None:
                    tally.unlisted = True
                return kept
            if any(overlaps(copy, t) for t in transcript_roots):
                continue
            walk_s = RELEASE_WALK_S if left is None else min(RELEASE_WALK_S, left)
            reading = _copy_reading(copy, now_s, COPY_KEEP_S, walk_s, held, give=not dry)
            if reading == "written":
                continue
            if reading != "take":
                kept.append((str(copy), reading))
                if tally is not None:
                    tally.keep(copy, reading)
                continue
            size = _size_opened(copy, dry) if tally is not None else None
            if not dry:
                try:
                    _drop_copy(copy, copies)
                except OSError as err:
                    log.warning("could not release %s: %s", copy, err)
                    continue
                log.info("released copy %s", copy)
            if tally is not None:
                tally.gone(copy, size)
    return kept


def reclaim(  # noqa: C901 — TD-3727
    root: str | Path,
    home: str | Path,
    named: dict[str, tuple[str, float | None]],
    live_now: Callable[[str], bool],
    transcript_roots: list[Path] | None,
    share: Callable[[], float | None],
    now_s: float,
    sweep_lock: Any,
    saver: Any = None,
) -> dict[str, Any]:
    """One reclaim of the pool at `root` (§4.6 *The pressure pass*): test runs, then ended runs' directories under
    `PRESSURE_KEEP_HOURS`, then build leftovers, then copies after `COPY_PRESSURE_S`, stopping once `share()` is back
    over `PRESSURE_CLEAR`. Rule 2 takes
    `sweep_lock` without waiting and is `skipped` if it is held; with `saver` (a `keptwork.Saver` of the pressure
    pass's budget) it saves an ended run's git work and removes the directory, after the others. No rule removes a
    path that overlaps a transcript
    store (§9 invariant 16), and with `transcript_roots` None (an adapter that cannot name its stores, so one could
    lie inside any candidate) nothing is removed. A test run kept past its ten minutes is logged with why.
    Returns the bytes `removed` and `skipped`."""
    import logging

    log = logging.getLogger(__name__)
    if transcript_roots is None:
        return {"removed": 0, "skipped": False}
    removed = 0
    skipped = False

    def done() -> bool:
        got = share()
        return got is None or got >= PRESSURE_CLEAR

    def take(path: Path, quiet_s: float, run: bool = False) -> None:
        nonlocal removed
        if any(overlaps(path, t) for t in transcript_roots):
            return
        # a whole suite's tree is about 220,000 entries, past `diskbook.WALK_S` on a busy machine (TD-3379)
        reading, why = _quiet_walk(path, now_s, quiet_s, walk_s=RELEASE_WALK_S if run else None, give=True)
        if reading == "cut":
            log.warning("reclaim kept %s: %s", path, WALK_CUT)
        elif reading == "written" and run and _past_keep(path, now_s, quiet_s):
            log.warning("reclaim kept %s: %s", path, why)
        if reading != "quiet":
            return
        try:
            size = _size_opened(path) or 0
            _remove(path)
        except OSError as err:
            log.warning("could not reclaim %s: %s", path, err)
            return
        removed += size
        log.info("reclaimed %s", path)

    for seat in _seats(root, home):
        for run in _candidates(seat):
            if done():
                return {"removed": removed, "skipped": False}
            take(run, RUN_QUIET_S, run=True)
    if done():
        return {"removed": removed, "skipped": False}
    if sweep_lock.acquire(blocking=False):
        try:
            tally = diskbook.Tally()
            sweep(
                root, home, named, PRESSURE_KEEP_HOURS, now_s, live_now, transcript_roots, tally, stop=done, saver=saver
            )
            if saver is not None:
                saver.flush(stop=done)
            removed += tally.removed
        finally:
            sweep_lock.release()
    else:
        skipped = True
    for seat in _seats(root, home):
        for e in _dirs(seat):
            if e.name.startswith(BUILD_LEFTOVERS):
                if done():
                    return {"removed": removed, "skipped": skipped}
                take(Path(e.path), BUILD_QUIET_S)
    held = held_once()
    for seat in _seats(root, home):  # rule 4: copies in the pool, after two quiet hours (a twin is on disk)
        copies = _copies(seat, real_only=True)
        if copies is None:
            continue
        _finish_gone(copies, transcript_roots, log)
        for copy in _copy_dirs(copies, gone=False):
            if done():
                return {"removed": removed, "skipped": skipped}
            if any(overlaps(copy, t) for t in transcript_roots):
                continue
            reading = _copy_reading(copy, now_s, COPY_PRESSURE_S, None, held)
            if reading == WALK_CUT or reading.startswith(UNREADABLE):
                log.warning("reclaim kept %s: %s", copy, reading)
            if reading != "take":
                continue
            try:
                size = _size_opened(copy) or 0
                _drop_copy(copy, copies)
            except OSError as err:
                log.warning("could not reclaim %s: %s", copy, err)
                continue
            removed += size
            log.info("reclaimed copy %s", copy)
    return {"removed": removed, "skipped": skipped}


# -- told before the pool is full (design §4.6, TD-2083) ------------------------------------------------------------


def _inodes(path: str, limit: float) -> tuple[int, bool]:
    """How many inodes lie at and under `path`, never through a symlink, and whether the walk was cut at `limit`."""
    n, todo = 1, [path]
    try:
        if not stat.S_ISDIR(os.lstat(path).st_mode):
            return n, False
    except OSError:
        return n, False
    while todo:
        if time.monotonic() > limit:
            return n, True
        try:
            with os.scandir(todo.pop()) as it:
                for e in it:
                    n += 1
                    if not n % 4096 and time.monotonic() > limit:  # one huge flat directory is bounded too
                        return n, True
                    with contextlib.suppress(OSError):
                        if e.is_dir(follow_symlinks=False):
                            todo.append(e.path)
        except OSError:
            continue
    return n, False


def _allocated(path: str, limit: float) -> tuple[int, bool]:  # noqa: C901 — TD-3727
    """The bytes allocated at and under `path` (`st_blocks`, a file with several links counted once), never through a
    symlink, and whether the walk was cut at `limit`."""
    seen: set[tuple[int, int]] = set()

    def size(st: os.stat_result) -> int:
        if st.st_nlink > 1 and not stat.S_ISDIR(st.st_mode):
            if (st.st_dev, st.st_ino) in seen:
                return 0
            seen.add((st.st_dev, st.st_ino))
        return st.st_blocks * 512

    try:
        top = os.lstat(path)
    except OSError:
        return 0, False
    total, todo, n = size(top), [path] if stat.S_ISDIR(top.st_mode) else [], 0
    while todo:
        if time.monotonic() > limit:
            return total, True
        try:
            with os.scandir(todo.pop()) as it:
                for e in it:
                    n += 1
                    if not n % 4096 and time.monotonic() > limit:  # one huge flat directory is bounded too
                        return total, True
                    with contextlib.suppress(OSError):
                        total += size(e.stat(follow_symlinks=False))
                        if e.is_dir(follow_symlinks=False):
                            todo.append(e.path)
        except OSError:
            continue
    return total, False


def holders(root: str | Path, by_bytes: bool = False, walk_s: float = PRESSURE_WALK_S) -> list[dict[str, Any]]:
    """A low pool's three largest holders (§4.6 *Told before the pool is full*), by inodes, or by allocated bytes where
    bytes are what is short (*A pool on a disk is read in bytes too*): each directory under `shiftlead-<uid>/`, named by
    the record in its `owner.json`, and each other top-level entry, each `{name, inodes | bytes, cut}`. One walk bounded
    by `walk_s`; a count it cut short has `cut`, read as *at least*."""
    limit = time.monotonic() + walk_s
    ours = parent(root)
    found: list[dict[str, Any]] = []

    key, measure = ("bytes", _allocated) if by_bytes else ("inodes", _inodes)

    def count(path: str, name: str) -> None:
        n, cut = measure(path, limit)
        found.append({"name": name, key: n, "cut": cut})

    try:
        with os.scandir(root) as it:
            top = sorted(it, key=lambda e: e.name)
    except OSError:
        return []
    for e in top:
        if Path(e.path) != ours or e.is_symlink():
            count(e.path, e.name)
            continue
        try:
            with os.scandir(e.path) as it:
                seats = sorted(it, key=lambda s: s.name)
        except OSError:
            count(e.path, e.name)
            continue
        for s in seats:
            got = owner(s.path) if s.is_dir(follow_symlinks=False) else None
            count(s.path, str((got or {}).get("id") or s.name))
    found.sort(key=lambda h: -h[key])
    return found[:PRESSURE_HOLDERS]


def same_fs(a: str | Path, b: str | Path) -> bool:
    """Whether two paths lie on one file system (`st_dev`), each read at its nearest existing parent. Unreadable, no."""

    def dev(path: str | Path) -> int:
        at = Path(path)
        while not at.exists() and at.parent != at:
            at = at.parent
        return at.stat().st_dev

    try:
        return dev(a) == dev(b)
    except OSError:
        return False


def step_full(spells: list[dict[str, Any]], share: float | None, now: str, disk: bool = False) -> list[dict[str, Any]]:
    """The pool's full spells after one reading (§4.6 *A full pool stops every command*, TD-3460), each
    `{since, until}` with `until` absent while open, and `disk: true` where it began on a pool that is not a `tmpfs`,
    where commands still start (*A pool on a disk is read in bytes too*). One begins at the first reading under
    `PRESSURE_FULL` and ends at the first at or over `PRESSURE_USABLE`; one ended `FULL_KEEP` ago is dropped. No
    reading changes nothing."""
    if share is None:
        return spells
    at = instant(now)
    out = []
    for one in spells:
        until = instant(one.get("until"))
        if until is None or at is None or (at - until).total_seconds() < FULL_KEEP:
            out.append(dict(one))
    if out and "until" not in out[-1]:
        if share >= PRESSURE_USABLE:
            out[-1]["until"] = now
    elif share < PRESSURE_FULL:
        out.append({"since": now, **({"disk": True} if disk else {})})
    return out


def step_log(
    log: dict[str, Any] | None, readings: list[tuple[str, str, float | None, str | None]], now: str
) -> dict[str, Any]:
    """The lasting record after one full reading (§4.6 *A lasting record of full spells*, TD-3854): `{since, watched:
    {pool: since}, spells: [{pool, path, since, until, lowest}]}`, `until` absent while open. `readings` is every pool
    watched now, `(pool, path, share, opened)`, `opened` the start of the spell `full` holds open for it, else None,
    not taken where the log has that spell open under another pool's name (the reclaimed pool's has changed). A
    spell begins and ends on `step_full`'s lines; one ended `FULL_LOG_KEEP` ago is dropped, one still open on a pool no
    longer watched ends now, and a pool with no reading changes nothing."""
    got = log if isinstance(log, dict) else {}
    at = instant(now)
    names = {pool for pool, _path, _share, _opened in readings}
    watched = {str(k): v for k, v in (got.get("watched") or {}).items() if k in names}
    spells: list[dict[str, Any]] = []
    for one in got.get("spells") or []:
        until = instant(one.get("until"))
        if until is not None and at is not None and (at - until).total_seconds() >= FULL_LOG_KEEP:
            continue
        spells.append(dict(one))
        if "until" not in one and one.get("pool") not in names:
            spells[-1]["until"] = now
    for pool, path, share, opened in readings:
        if share is None:
            continue
        watched.setdefault(pool, now)
        spell = next((s for s in spells if s.get("pool") == pool and "until" not in s), None)
        if spell is None:
            if any(s.get("since") == opened and "until" not in s for s in got.get("spells") or []):
                opened = None  # `full`'s spell, already logged as another pool's
            if opened is None and share >= PRESSURE_FULL:
                continue
            spell = {"pool": pool, "path": path, "since": opened or now, "lowest": round(share, 4)}
            spells.append(spell)
        spell["lowest"] = min(spell.get("lowest", 1.0), round(share, 4))
        if share >= PRESSURE_USABLE:
            spell["until"] = now
    return {"since": got.get("since") or now, "watched": watched, "spells": spells}


def open_spell(spells: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The spell still open, else None."""
    return spells[-1] if spells and "until" not in spells[-1] else None


def full_spell_at(spells: list[dict[str, Any]], when: datetime) -> dict[str, Any] | None:
    """The spell an instant falls in (§4.6, §4.9c act 4), from `FULL_LEAD` before its start to its end, both edges
    in; an open one has no end. None where it falls in none."""
    lead = timedelta(seconds=FULL_LEAD)
    for one in spells:
        since = instant(one.get("since"))
        if since is None or when < since - lead:
            continue
        until = instant(one.get("until"))
        if "until" not in one or (until is not None and when <= until):
            return one
    return None


def step_low(
    state: dict[str, dict[str, Any]],
    readings: list[tuple[str, str, bool, diskbook.Pool | None]],
    keep: set[str],
    reclaimed: str | None,
    walk: Callable[[str, bool], list[dict[str, Any]]],
    now: str,
) -> dict[str, dict[str, Any]]:
    """The pools' *low* state after one reading (§4.6 *Told before the pool is full*). `readings` is `(pool, path,
    reclaims, reading)`. A pool reclaimed from turns low under `PRESSURE_TELL` once a reclaim has run since it was last
    over `PRESSURE_CLEAR`; one that is not (`shared` beside `seats`) on the reading alone. It stays low until back over
    `PRESSURE_CLEAR`; no reading changes nothing, and a pool not in `keep` is forgotten. `walk(path, by_bytes)` names
    the holders, by bytes where those are short."""
    out = {k: dict(v) for k, v in state.items() if k in keep}
    for name, path, reclaims, reading in readings:
        if name == reclaimed:  # kept even where this reading failed: the reclaim did run
            out.setdefault(name, {})["reclaimed"] = True
        if reading is None:
            continue
        share, short = reading.share, reading.free_bytes
        if share >= PRESSURE_CLEAR:
            out.pop(name, None)
            continue
        one = out.get(name) or {}
        if not one.get("low") and share < PRESSURE_TELL and (one.get("reclaimed") or not reclaims):
            one.update(low=True, since=now, share_free=share, holders=walk(path, short is not None))
            if short is not None:
                one["free_bytes"] = short
        if one:
            out[name] = one
    return out
