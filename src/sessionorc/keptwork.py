"""An ended run's git work, saved as one file before its directory goes (design §4.6 *An ended run's git work is
saved, not kept in place*, TD-3856).

The scratch rule (`scratch.sweep`) queues on a `Saver` each directory whose only hold is git work, and the caller
flushes it: the hourly pass after every root, the pressure pass after its rule 2. A save is
`<home>/kept-work/<date>-<record>-<token>.tar.gz`: `work.json`, and per store that holds work `<n>/commits.bundle`,
`<n>/files/` and `<n>/staged.patch`. The directory is removed only once the file has been read back and nothing in
the directory has changed since the save began. Nothing is written inside the directory being saved, but for a mode
given and put back to read a file (`_open`) or a folder (`scratch.opened`): the bundle is
made in a throwaway repo beside the file, which reads the store's objects through `alternates`.

Only the default-path home has a `Saver` (`cachesweep.default_home()`); any other keeps the directory, *git work*.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import stat
import subprocess
import tarfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from sessionorc import diskbook, scratch, stall

log = logging.getLogger(__name__)

DIR = "kept-work"  # under the host agent's home
SUFFIX = ".tar.gz"
WORK_SAVE_JOBS = 4  # stores worked at once
WORK_SAVE_S = 600.0  # one save at most
WORK_SAVE_MAX = 500_000_000  # bytes a save may hold before packing
WORK_SAVE_PASS_S = 600.0  # the hourly pass starts no save once it has spent this on them
WORK_SAVE_PRESSURE_S = 120.0  # the pressure pass's rule 2 spends this on saves in all
WORK_SAVE_RETRY = 86_400.0  # a save cut at a bound is not tried again for this long
PART_STALE_S = 3600.0  # a `.part` or a throwaway repo this old is a killed save's

CUT = "git work, save cut short"
TOO_LARGE = "git work, too large to save"
IN_USE = "git work, in use"
PROC_UNREAD = "git work, processes unreadable"
WRITTEN = "git work, written during the save"
FAILED = "git work, save failed"
UNREMOVED = scratch.UNREMOVED

_NETWORK = re.compile(r"(?:https?|ssh|git|git\+ssh|ssh\+git|ftps?)://(?:[^/@]*@)?(\[[^\]]*\]|[^/:]*)")
_SCP = re.compile(r"(?:[^/@:]+@)?([^/:]{2,}|\[[^\]]*\]):(?!:)")


class Cut(Exception):
    """A save passed its time bound."""


class TooLarge(Exception):
    """A save passed `WORK_SAVE_MAX`."""


class SaveFailed(Exception):
    """A step of a save failed, or the file read back wrong."""


class _Unreadable(Exception):
    """A store git cannot read: it is saved whole."""


def network_url(url: str) -> bool:
    """Whether a remote's address is another machine's: the only remote whose commits a save leaves out (§4.6). A
    path, a `file:` address, a transport helper's and a loopback host are not."""
    got = _NETWORK.match(url)
    if got is None:
        if "://" in url:
            return False
        got = _SCP.match(url)
    if got is None:
        return False
    host = got.group(1).strip("[]").lower()
    return bool(host) and host != "localhost" and host != "::1" and not host.startswith("127.")


def directory(home: str | Path) -> Path:
    return Path(home) / DIR


def _left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise Cut
    return left


def _git(
    args: list[str], deadline: float, store: Path | None = None, ok: tuple[int, ...] = (0,), input: bytes | None = None
) -> tuple[int, bytes]:
    """One git command that writes nothing in `store`: no optional lock, no fsmonitor, no hook, no lazy fetch, and no
    discovery above `store`. An exit outside `ok` is `_Unreadable`, the deadline `Cut`."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_") or k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")
    }
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
    argv = [shutil.which("git") or "git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
    if store is not None:
        env["GIT_CEILING_DIRECTORIES"] = str(store.parent)
        argv += ["-C", str(store)]
    try:
        cp = subprocess.run([*argv, *args], capture_output=True, env=env, input=input, timeout=_left(deadline))
    except subprocess.TimeoutExpired:
        raise Cut from None
    except OSError as e:
        raise SaveFailed(str(e)) from e
    if cp.returncode not in ok:
        raise _Unreadable(cp.stderr.decode("utf-8", "replace").strip()[:200])
    return cp.returncode, cp.stdout


def _line(args: list[str], deadline: float, store: Path, ok: tuple[int, ...] = (0,)) -> str:
    return os.fsdecode(_git(args, deadline, store, ok)[1]).strip()


@dataclass
class _Store:
    """What one store adds to a save: `info` for `work.json`, and the files that go under `<n>/`."""

    n: int
    info: dict[str, Any]
    bundle: Path | None
    heads: bytes  # `git bundle list-heads` of it, read again from the saved file
    patch: Path | None
    files: list[tuple[str, Path]]  # (name under `<n>/files/`, the file)
    at: Path | None = None  # the store itself, where git reads it
    tips: dict[str, str] = field(default_factory=dict)  # the refs its bundle must reach, by name
    excluded: list[str] = field(default_factory=list)  # tips its network remotes hold
    shallow: Path | None = None  # its `shallow` file, where its history is cut: its bundle restores only beside it


def _whole(path: Path, store: Path, deadline: float) -> list[tuple[str, Path]]:
    """Every entry under a store git cannot read, its `.git` with it, a test run's own trees left out."""
    out: list[tuple[str, Path]] = []
    todo = [store]
    while todo:
        _left(deadline)
        d = todo.pop()
        for e in os.scandir(d):
            if d == path and e.is_dir(follow_symlinks=False) and scratch._test_root(e):
                continue
            out.append((os.path.relpath(e.path, store), Path(e.path)))
            if e.is_dir(follow_symlinks=False):
                todo.append(Path(e.path))
    return out


def _has(store: Path, shas: list[str], deadline: float) -> list[str]:
    """Which of `shas` the store holds a commit of."""
    if not shas:
        return []
    asked = "".join(f"{s}^{{commit}}\n" for s in shas).encode()
    got = _git(["cat-file", "--batch-check=%(objectname)"], deadline, store, input=asked)[1].decode().splitlines()
    return [sha for sha, line in zip(shas, got, strict=True) if not line.endswith(" missing")]


def _bundle(store: Path, tips: dict[str, str], excluded: list[str], tmp: Path, deadline: float) -> Path | None:
    """A bundle of what `tips` reach and `excluded` do not, or None where that is no commit. Made in a throwaway repo
    under `tmp` that borrows the store's objects, so a stash entry can have a name without the store being written."""
    if not tips:
        return None
    revs = "".join(f"{s}\n" for s in tips.values()) + "".join(f"^{s}\n" for s in excluded)
    if not _git(["rev-list", "-n", "1", "--stdin"], deadline, store, input=revs.encode())[1].strip():
        return None
    fmt = _line(["rev-parse", "--show-object-format"], deadline, store) or "sha1"
    objects = _line(["rev-parse", "--path-format=absolute", "--git-path", "objects"], deadline, store)
    shallow = Path(_line(["rev-parse", "--path-format=absolute", "--git-path", "shallow"], deadline, store))
    repo = tmp / "repo.git"
    _git(["init", "-q", "--bare", "--template=", f"--object-format={fmt}", str(repo)], deadline)
    (repo / "objects" / "info").mkdir(parents=True, exist_ok=True)
    (repo / "objects" / "info" / "alternates").write_bytes(os.fsencode(objects) + b"\n")
    if shallow.is_file():
        shutil.copyfile(shallow, repo / "shallow")
    updates = b"".join(b"create " + os.fsencode(r) + b" " + s.encode() + b"\n" for r, s in tips.items())
    _git(["--git-dir", str(repo), "update-ref", "--stdin"], deadline, input=updates)
    out = tmp / "commits.bundle"
    nots = "".join(f"^{s}\n" for s in excluded).encode()
    _git(["--git-dir", str(repo), "bundle", "create", "-q", str(out), "--all", "--stdin"], deadline, input=nots)
    return out


def _needs(bundle: Path) -> list[str]:
    """The commits a bundle needs: the `-<sha>` lines of its header."""
    out: list[str] = []
    with open(bundle, "rb") as f:
        for line in f:
            if line == b"\n":
                break
            if line.startswith(b"-"):
                out.append(line[1:].split()[0].decode())
    return out


def _read_store(n: int, kind: str, store: Path, path: Path, tmp: Path, deadline: float) -> _Store:  # noqa: C901 — TD-3727
    if kind == "clone" and scratch.unread_git(store):
        raise _Unreadable("git reads it in part")
    top = ["rev-parse", "--path-format=absolute"]
    bare = _line(["rev-parse", "--is-bare-repository"], deadline, store) == "true"
    git_dir = Path(_line([*top, "--git-dir"], deadline, store))
    common = Path(_line([*top, "--git-common-dir"], deadline, store))
    own = store if bare else store / ".git"
    if kind == "clone" and os.path.realpath(git_dir) != os.path.realpath(own):
        raise _Unreadable("its .git is not the repo git finds")
    linked = kind == "worktree" and os.path.realpath(git_dir) != os.path.realpath(common)

    remotes: dict[str, str] = {}
    for name in _line(["remote"], deadline, store).splitlines():
        remotes[name] = _line(["remote", "get-url", "--", name], deadline, store, ok=(0, 2, 128))
    refs = [
        line.split("\0")
        for line in _line(
            ["for-each-ref", "--format=%(refname)%00%(objecttype)%00%(*objecttype)%00%(objectname)%00%(symref)"],
            deadline,
            store,
        ).splitlines()
    ]
    head_ref = _line(["symbolic-ref", "-q", "HEAD"], deadline, store, ok=(0, 1))
    head = _line(["rev-parse", "-q", "--verify", "HEAD^{commit}"], deadline, store, ok=(0, 1, 128))

    excluded: list[str] = []
    tips: dict[str, str] = {}
    for ref, kind_of, peeled, sha, symref in refs:
        if symref or (kind_of != "commit" and peeled != "commit"):
            continue
        if ref.startswith("refs/remotes/"):
            rest = ref.removeprefix("refs/remotes/")
            remote = max((r for r in remotes if rest.startswith(r + "/")), key=len, default=None)
            if remote is not None and network_url(remotes[remote]):
                excluded.append(sha)
            elif not linked:
                tips[ref] = sha
        elif not linked and (ref.startswith("refs/heads/") or ref.startswith("refs/tags/")):
            tips[ref] = sha
    if head and linked:
        tips[head_ref or "refs/kept/HEAD"] = head
    elif head and not head_ref:
        tips["refs/kept/HEAD"] = head
    if not linked and any(r[0] == "refs/stash" for r in refs):
        entries = _line(["rev-list", "--walk-reflogs", "refs/stash", "--"], deadline, store).split()
        if not entries:  # a stash ref with no reflog
            entries = [_line(["rev-parse", "--verify", "refs/stash"], deadline, store)]
        for i, sha in enumerate(entries):
            tips[f"refs/kept/stash/{i}"] = sha

    work = tmp / str(n)
    work.mkdir()
    files: list[tuple[str, Path]] = []
    status: list[str] = []
    patch: Path | None = None
    if not bare:
        raw = _git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], deadline, store)[1]
        fields = iter(raw.split(b"\0"))
        staged = False
        for field in fields:
            if not field:
                continue
            xy, name = os.fsdecode(field[:2]), os.fsdecode(field[3:])
            status.append(f"{xy} {name}")
            if "R" in xy or "C" in xy:
                status[-1] += f" <- {os.fsdecode(next(fields, b''))}"
            staged = staged or xy[0] not in " ?!"
            at = store / name
            # a name ending in `/` is a nested repo, a store of its own; a directory otherwise is a submodule's
            if not name.endswith("/") and os.path.lexists(at) and (at.is_symlink() or not at.is_dir()):
                files.append((name, at))
        if staged:
            patch = work / "staged.patch"
            _git(
                [
                    "diff",
                    "--cached",
                    "--binary",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-color",
                    "--src-prefix=a/",
                    "--dst-prefix=b/",
                    f"--output={patch}",
                ],
                deadline,
                store,
            )
    cut = Path(_line([*top, "--git-path", "shallow"], deadline, store))
    shallow = cut if cut.is_file() else None
    info = {
        "n": n,
        "path": os.path.relpath(store, path),
        "remotes": remotes,
        "branch": head_ref.removeprefix("refs/heads/") or None,
        "head": head or None,
        "refs": tips,
        "needs": [],
        "shallow": shallow is not None,
        "status": "\n".join(status),
    }
    return _Store(n, info, None, b"", patch, files, store, tips, excluded, shallow)


def _store(n: int, kind: str, store: Path, path: Path, tmp: Path, deadline: float) -> _Store:
    try:
        return _read_store(n, kind, store, path, tmp, deadline)
    except _Unreadable as e:
        return _saved_whole(n, store, path, deadline, e)


def _saved_whole(n: int, store: Path, path: Path, deadline: float, why: Exception) -> _Store:
    log.info("saving %s whole: git cannot read it (%s)", store, why)
    info = {"n": n, "path": os.path.relpath(store, path), "whole": True}
    return _Store(n, info, None, b"", None, _whole(path, store, deadline))


def _bundled(s: _Store, earlier: list[str], path: Path, tmp: Path, deadline: float) -> _Store:
    """`s` with its bundle, which leaves out what its network remotes hold and what an earlier store's bundle holds
    (`earlier`, their tips): many clones of one repo would otherwise each carry its whole history. So a store's bundle
    may need a lower-numbered one of the same file, never anything outside it and a network remote. `earlier` holds the
    tips of bundles that were made of an uncut history alone: a shallow store holds a commit without its parents."""
    if s.at is None or not s.tips:
        return s
    try:
        have = _has(s.at, earlier, deadline)
        s.bundle = _bundle(s.at, s.tips, [*s.excluded, *have], tmp / str(s.n), deadline)
        if s.bundle:
            s.heads = _git(["bundle", "list-heads", str(s.bundle)], deadline)[1]
            s.info["needs"] = _needs(s.bundle)
    except _Unreadable as e:
        return _saved_whole(s.n, s.at, path, deadline, e)
    return s


class _Hashing(io.RawIOBase):
    """A file read through, its SHA-256 taken as `tarfile` copies it, the deadline kept."""

    def __init__(self, f: IO[bytes], deadline: float) -> None:
        self.f, self.deadline, self.sha = f, deadline, hashlib.sha256()

    def read(self, n: int = -1) -> bytes:
        _left(self.deadline)
        got = self.f.read(n)
        self.sha.update(got)
        return got


def _open(at: Path, st: os.stat_result) -> int:
    """`at` open for reading. A file of this uid with no read permission is given it for the open alone and its mode put
    back at once, the descriptor reading on (§4.6 *A file with no read permission*): the only write a save makes in the
    directory beside `scratch.opened`'s, and none that `_state` sees. Any other file that cannot be opened raises."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        return os.open(at, flags)
    except PermissionError:
        mode = stat.S_IMODE(st.st_mode)
        if st.st_uid != os.getuid() or mode & stat.S_IRUSR:
            raise
    os.chmod(at, mode | stat.S_IRUSR)
    try:
        return os.open(at, flags)
    finally:
        os.chmod(at, mode)


class _Writer:
    """The tar being written, with what each member must read back as, and the size bound."""

    def __init__(self, tar: tarfile.TarFile, deadline: float) -> None:
        self.tar, self.deadline = tar, deadline
        self.want: dict[str, tuple[str, str]] = {}  # name -> (kind, sha256 | link target)
        self.size = 0

    def _count(self, n: int) -> None:
        self.size += n
        if self.size > WORK_SAVE_MAX:
            raise TooLarge

    def data(self, name: str, data: bytes) -> None:
        info = tarfile.TarInfo(name)
        info.size, info.mode, info.mtime = len(data), 0o600, int(time.time())
        self._count(len(data))
        self.tar.addfile(info, io.BytesIO(data))
        self.want[name] = ("file", hashlib.sha256(data).hexdigest())

    def path(self, name: str, at: Path) -> None:
        """One entry as it stands, a symlink as a link, a hard link as a file of its own; a socket or a pipe is
        left out."""
        _left(self.deadline)
        st = at.lstat()
        info = tarfile.TarInfo(name)
        info.mode, info.mtime = stat.S_IMODE(st.st_mode), int(st.st_mtime)
        if stat.S_ISLNK(st.st_mode):
            info.type, info.linkname = tarfile.SYMTYPE, os.readlink(at)
            self.tar.addfile(info)
            self.want[name] = ("link", info.linkname)
        elif stat.S_ISDIR(st.st_mode):
            info.type, info.mode = tarfile.DIRTYPE, info.mode | 0o700
            self.tar.addfile(info)
            self.want[name] = ("dir", "")
        elif stat.S_ISREG(st.st_mode):
            with os.fdopen(_open(at, st), "rb") as f:
                info.size = os.fstat(f.fileno()).st_size
                self._count(info.size)
                through = _Hashing(f, self.deadline)
                self.tar.addfile(info, through)
            self.want[name] = ("file", through.sha.hexdigest())


def _write(part: Path, meta: dict[str, Any], stores: list[_Store], deadline: float) -> dict[str, tuple[str, str]]:
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out:
        with tarfile.open(fileobj=out, mode="w:gz", compresslevel=6, format=tarfile.PAX_FORMAT) as tar:
            w = _Writer(tar, deadline)
            meta = {**meta, "stores": [s.info for s in stores]}
            w.data("work.json", (json.dumps(meta, indent=1) + "\n").encode())
            for s in stores:
                if s.bundle:
                    w.path(f"{s.n}/commits.bundle", s.bundle)
                if s.patch:
                    w.path(f"{s.n}/staged.patch", s.patch)
                if s.bundle and s.shallow:
                    w.path(f"{s.n}/shallow", s.shallow)
                for name, at in s.files:
                    w.path(f"{s.n}/files/{name}", at)
        out.flush()
        os.fsync(out.fileno())
    return w.want


def _read_back(
    part: Path, want: dict[str, tuple[str, str]], heads: dict[str, bytes], tmp: Path, deadline: float
) -> None:
    """Read the whole file back: every member as written, every bundle's heads as they were, the gzip's check sum."""
    seen: set[str] = set()
    with gzip.open(part, "rb") as gz:
        with tarfile.open(fileobj=gz, mode="r|") as tar:
            for m in tar:
                _left(deadline)
                kind, value = want.get(m.name, ("", ""))
                if m.isfile() and kind == "file":
                    f = tar.extractfile(m)
                    sha = hashlib.sha256()
                    copy = tmp / "back.bundle" if m.name in heads else None
                    with open(copy or os.devnull, "wb") as to:
                        while f is not None and (got := f.read(1 << 20)):
                            _left(deadline)
                            sha.update(got)
                            to.write(got)
                    if sha.hexdigest() != value:
                        raise SaveFailed(f"{m.name} reads back wrong")
                    if copy and _git(["bundle", "list-heads", str(copy)], deadline)[1] != heads[m.name]:
                        raise SaveFailed(f"{m.name} reads back with other heads")
                elif not (m.issym() and kind == "link" and m.linkname == value) and not (m.isdir() and kind == "dir"):
                    raise SaveFailed(f"{m.name} reads back as something else")
                seen.add(m.name)
        while gz.read(1 << 20):  # to the end, where gzip checks what it read
            pass
    if seen != set(want):
        raise SaveFailed("a member is missing as read back")


def _digest(entry: tuple[str, int, int, int, int]) -> int:
    """One entry's part of a directory's state, the same in every process."""
    return int.from_bytes(hashlib.blake2b(repr(entry).encode(), digest_size=8).digest())


def _state(path: Path, deadline: float) -> tuple[int, int]:
    """A directory's state, to tell whether anything was written, made or removed under it between two readings."""
    n, total = 0, 0
    todo = [str(path)]
    while todo:
        _left(deadline)
        with os.scandir(todo.pop()) as it:
            for e in it:
                st = e.stat(follow_symlinks=False)
                n += 1
                # a folder's owner bits are left out: a save and a removal give them and put them back (§4.6)
                mode = st.st_mode | 0o700 if stat.S_ISDIR(st.st_mode) else st.st_mode
                total = (total + _digest((e.path, st.st_mtime_ns, st.st_size, mode, st.st_ino))) % (1 << 64)
                if stat.S_ISDIR(st.st_mode):
                    todo.append(e.path)
    st = path.lstat()
    return n, (total + st.st_mtime_ns) % (1 << 64)


def _left_as(path: Path, deadline: float) -> list[int] | None:
    """`_state` as `disk.json` holds it, None where it cannot be read."""
    try:
        return list(_state(path, deadline))
    except (OSError, Cut):
        return None


def _publish(part: Path, out: Path, stem: str) -> Path:
    """Give a finished `.part` its name, never over another save's: `-2` and on where it is taken."""
    i = 1
    while True:
        final = out / f"{stem}{'' if i == 1 else f'-{i}'}{SUFFIX}"
        try:
            os.link(part, final)
        except FileExistsError:
            i += 1
            continue
        os.unlink(part)
        fd = os.open(out, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return final


def save(
    path: Path, record: str, ended: float | None, home: str | Path, deadline: float
) -> tuple[Path, tuple[int, int]]:
    """Save `path`'s git work to a file under `home`, read it back and name it. Returns the file and the directory's
    state from before the first read, which `unchanged` compares. Raises `Cut`, `TooLarge` or `SaveFailed`, the
    file and the throwaway repos removed."""
    out = directory(home)
    out.mkdir(mode=0o700, exist_ok=True)
    out.chmod(0o700)
    token = secrets.token_hex(4)
    tmp = out / f".tmp-{token}"
    part = out / f".{token}.part"
    try:
        tmp.mkdir(mode=0o700)
        before = _state(path, deadline)
        found = scratch._git_dirs(path, weigh_tests=False, limit=deadline)

        def holding(store: tuple[str, Path]) -> bool:
            _left(deadline)
            return scratch._store_holds(*store, merges=False)

        with ThreadPoolExecutor(WORK_SAVE_JOBS) as pool:
            # their time is not on this thread's clock: each is counted on its own (§4.4, TD-4489)
            holds_of = pool.map(stall.threaded("sweep", holding), found)
            held = [s for s, holds in zip(found, holds_of, strict=True) if holds]
            held.sort(key=lambda s: str(s[1]))
            stores = list(
                pool.map(
                    stall.threaded("sweep", lambda got: _store(got[0], *got[1], path, tmp, deadline)),
                    list(enumerate(held, start=1)),
                )
            )
        # one after another: a store leaves out only what a bundle already made holds
        seen: dict[str, None] = {}
        for i, s in enumerate(stores):
            stores[i] = s = _bundled(s, list(seen), path, tmp, deadline)
            if s.bundle and not s.shallow:
                seen.update(dict.fromkeys(s.tips.values()))
        meta = {
            "record": record,
            "directory": str(path),
            "ended": None if ended is None else datetime.fromtimestamp(ended, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        want = _write(part, meta, stores, deadline)
        heads = {f"{s.n}/commits.bundle": s.heads for s in stores if s.bundle}
        _read_back(part, want, heads, tmp, deadline)
        name = re.sub(r"[^A-Za-z0-9._-]", "_", record)[:150] or "unknown"
        return _publish(part, out, f"{datetime.now(UTC):%Y-%m-%d}-{name}-{path.name}"), before
    except TimeoutError:  # the store walk's own bound
        raise Cut from None
    except (OSError, ValueError, tarfile.TarError, gzip.BadGzipFile, EOFError, _Unreadable) as e:
        raise SaveFailed(f"{type(e).__name__}: {e}"[:300]) from e
    finally:
        with contextlib.suppress(OSError):
            part.unlink()
        shutil.rmtree(tmp, ignore_errors=True)


def unchanged(path: Path, before: tuple[int, int], deadline: float) -> bool:
    """Whether nothing under `path` was written, made or removed since `save` read it. No reading is a change."""
    try:
        return _state(path, deadline) == before
    except (OSError, Cut):
        return False


@dataclass
class _Candidate:
    path: Path
    record: str
    ended: float | None
    live_now: Callable[[str], bool]
    transcripts: list[Path]
    tally: Any


class Saver:
    """One pass's saves: the scratch rule queues each directory whose only hold is git work (`add`), and `flush`
    saves and removes them, those not tried yet first, within the pass's budget. The hourly pass marks a save that did
    not fit in `disk.json`; the pressure pass (`pressure`) has less time and marks only what it saved and could not
    remove, as the hourly pass does. `dry` saves and removes
    nothing."""

    def __init__(self, home: str | Path, host: str, pressure: bool = False, dry: bool = False) -> None:
        self.home, self.host, self.pressure, self.dry = str(home), host, pressure, dry
        self.budget = WORK_SAVE_PRESSURE_S if pressure else WORK_SAVE_PASS_S
        self.spent = 0.0
        self.queue: list[_Candidate] = []

    def add(
        self,
        path: Path,
        record: str,
        ended: float | None,
        live_now: Callable[[str], bool],
        transcripts: list[Path],
        tally: Any,
    ) -> None:
        self.queue.append(_Candidate(path, record, ended, live_now, transcripts, tally))

    def owes_removal(self, path: Path) -> bool:
        """Whether an earlier pass saved `path` and could not remove it."""
        mark = diskbook.unfit_state(self.home).get(str(path))
        return bool(mark) and mark.get("why") == UNREMOVED

    def flush(self, stop: Callable[[], bool] | None = None, deadline: float | None = None) -> list[tuple[str, str]]:  # noqa: C901 — TD-3727
        """Save and remove what was queued. Returns each directory kept, with why."""
        queue, self.queue = self.queue, []
        before = diskbook.unfit_state(self.home)
        marks = {p: m for p, m in before.items() if os.path.lexists(p)}  # one goes with its directory
        queue.sort(key=lambda c: (1, marks[str(c.path)]["at"]) if str(c.path) in marks else (0, c.ended or 0.0))
        kept: list[tuple[str, str]] = []

        def keep(c: _Candidate, why: str) -> None:
            kept.append((str(c.path), why))
            if c.tally is not None:
                c.tally.measure(c.path, deadline=diskbook.deadline())
                c.tally.keep(c.path, why)

        for c in queue:
            if stop is not None and stop():
                break
            if deadline is not None and time.monotonic() > deadline:
                if c.tally is not None:
                    c.tally.unlisted = True
                break
            mark = marks.get(str(c.path))
            if mark and mark.get("cut") and time.time() - mark["at"] < WORK_SAVE_RETRY:
                keep(c, str(mark.get("why") or CUT))
                continue
            if self.dry:
                if c.tally is not None:
                    c.tally.gone(c.path, c.tally.measure(c.path, deadline=diskbook.deadline()))
                continue
            if self.spent >= self.budget:
                keep(c, scratch.GIT_WORK)
                continue
            started = time.monotonic()
            limit = min(WORK_SAVE_S, self.budget - self.spent) if self.pressure else WORK_SAVE_S
            why, cut, left = self._one(c, started + limit, mark)
            self.spent += time.monotonic() - started
            if why is None:
                marks.pop(str(c.path), None)
                continue
            keep(c, why)
            # one saved and not removed is marked by either pass: unmarked, each would save it again
            if left or (not self.pressure and why.startswith((CUT, TOO_LARGE, FAILED))):
                marks[str(c.path)] = {"why": why, "at": time.time(), "cut": cut, **left}
        if not self.dry and marks != before:
            diskbook.set_unfit(self.home, self.host, marks)
        return kept

    def _one(
        self, c: _Candidate, deadline: float, mark: dict[str, Any] | None
    ) -> tuple[str | None, bool, dict[str, Any]]:
        """One directory's save and removal, in §4.6's order: (None, False, {}) once it is gone, else why it stays,
        whether a bound cut it, and, where it is saved and could not be removed, the file and the state it was left in.
        One marked so, its file there and nothing changed since, is only removed again."""
        held = scratch.held_paths()
        if held is None:
            return PROC_UNREAD, False, {}
        real = os.path.realpath(c.path)
        if any(p == real or p.startswith(real + os.sep) for p in held):
            return IN_USE, False, {}
        with scratch.opened(c.path):
            return self._save_and_remove(c, deadline, mark)

    def _save_and_remove(  # noqa: C901 — TD-3727
        self, c: _Candidate, deadline: float, mark: dict[str, Any] | None
    ) -> tuple[str | None, bool, dict[str, Any]]:
        """`_one` past its holds, the directory's folders opened."""
        saved: Path | None = None
        if mark and mark.get("why") == UNREMOVED and os.path.isfile(str(mark.get("file"))):
            saved = Path(str(mark["file"])) if _left_as(c.path, deadline) == mark.get("state") else None
        before: tuple[int, int] | None = None
        if saved is None:
            try:
                file, before = save(c.path, c.record, c.ended, self.home, deadline)
            except Cut:
                return CUT, True, {}
            except TooLarge:
                return TOO_LARGE, True, {}
            except SaveFailed as e:
                log.warning("could not save the git work of %s: %s", c.path, e)
                return FAILED, False, {}
            except Exception:  # noqa: BLE001 — one directory's save never stops the others'
                log.exception("could not save the git work of %s", c.path)
                return FAILED, False, {}
        else:
            file = saved
        why = None
        if c.live_now(str(c.path)):
            why = "live record"
        elif any(scratch.overlaps(c.path, t) for t in c.transcripts):
            why = "transcripts"
        elif before is not None and not unchanged(c.path, before, deadline):
            why = WRITTEN
        if why is not None:
            if saved is None:  # an earlier pass's file holds what that pass may already have removed
                with contextlib.suppress(OSError):
                    file.unlink()
            return why, False, {}
        mains = scratch._worktree_mains(c.path)
        size = c.tally.measure(c.path, deadline=diskbook.deadline()) if c.tally is not None else None
        try:
            scratch._remove(c.path)
        except OSError as e:  # part of it may be gone: the file stands
            log.warning("saved %s to %s but could not remove it: %s", c.path, file, e)
            return UNREMOVED, False, {"file": str(file), "state": _left_as(c.path, deadline)}
        if c.tally is not None:
            c.tally.gone(c.path, size)
        log.info("removed scratch %s, its git work saved to %s", c.path, file)
        scratch.prune_worktrees(mains)
        return None, False, {}


def reading(home: str | Path) -> dict[str, Any] | None:
    """The saved work for `ao disk` (§4.6 *Reading it back*): the directory, how many files, their bytes; None with
    no file."""
    count, total = 0, 0
    try:
        with os.scandir(directory(home)) as it:
            for e in it:
                if e.name.endswith(SUFFIX) and e.is_file(follow_symlinks=False):
                    count += 1
                    total += e.stat(follow_symlinks=False).st_size
    except OSError:
        return None
    return {"dir": str(directory(home)), "count": count, "bytes": total} if count else None


def expire(home: str | Path, keep_days: int, now: float, tally: Any, dry: bool = False) -> None:  # noqa: C901 — TD-3727
    """The hourly pass's rule for `kept-work/` (§4.6 *How long*): a saved file goes `keep_days` after its own date,
    never at 0, and a killed save's `.part` or throwaway repo after `PART_STALE_S`. Its files are *home files*."""
    try:
        with os.scandir(directory(home)) as it:
            entries = sorted(it, key=lambda e: e.name)
    except FileNotFoundError:
        return
    except OSError as e:
        log.warning("could not list %s: %s", directory(home), e)
        tally.unlisted = True
        return
    for e in entries:
        try:
            st = e.stat(follow_symlinks=False)
            if e.name.startswith("."):
                if not dry and now - st.st_mtime > PART_STALE_S and (e.name.endswith(".part") or ".tmp-" in e.name):
                    if stat.S_ISDIR(st.st_mode):
                        shutil.rmtree(e.path)
                    else:
                        os.unlink(e.path)
                continue
            if not e.name.endswith(SUFFIX) or not stat.S_ISREG(st.st_mode):
                continue
            tally.measure(e.path, st.st_size)
            if keep_days > 0 and now - st.st_mtime > keep_days * 86_400:
                if not dry:
                    os.unlink(e.path)
                tally.gone(e.path, st.st_size)
        except OSError as err:
            log.warning("could not expire %s: %s", e.path, err)
