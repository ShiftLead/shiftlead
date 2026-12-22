"""The sessions' bin, `<home>/bin`, and each pane's `PATH` (design §4.1 *The live copy's interpreters are on no pane's
`PATH`, and on no unit's*, TD-3344).

A session reaches ShiftLead through the three console scripts of `SESSION_BIN`, each a link in `<home>/bin`, never
through the `bin` of the venv they live in: that also holds `python3` and `pip`, and a session that found one of them
by name once wrote the live copy. The launch puts `<home>/bin` first on a pane's `PATH` and takes the agent's own
interpreter's directory off it, only where the links answer for every script it takes away.

Who writes the links: `ao service install`, beside the install record `<home>/installed.json`; and the host agent at
its start, only where that record names its own prefix, or on a home with no record that is not the default one."""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import build, cachesweep, paths, start_hooks, store

SESSION_BIN = ("ao", "agent-cadence", "shiftlead-hook")  # what a session finds of ShiftLead, and nothing else
RECORD = "installed.json"


def bin_dir(home: Path | None = None) -> Path:
    """`<home>/bin`."""
    return (home or paths.home()) / "bin"


def _beside() -> Path:
    """This interpreter's own directory, its links not followed: a venv's `bin`, whose `python` links out of it."""
    return Path(sys.executable).parent


def _prefix() -> str:
    return os.path.realpath(sys.prefix)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def write(home: Path | None = None) -> Path:
    """Make `<home>/bin` hold one link per name of `SESSION_BIN` whose script is beside this interpreter, and nothing
    else; returns the directory. A link that already points there is left alone, and a wrong one is replaced by a
    rename, so a running session's `ao` is never missing between the two."""
    root, beside = bin_dir(home), _beside()
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        root.unlink()  # never through a link: the entries of another directory are not ours to remove
    root.mkdir(parents=True, exist_ok=True)
    want = {name: str(beside / name) for name in SESSION_BIN if (beside / name).is_file()}
    for entry in list(root.iterdir()):
        if entry.name not in want or not entry.is_symlink():
            _remove(entry)
    for name, target in want.items():
        link = root / name
        if link.is_symlink() and os.readlink(link) == target:
            continue
        tmp = root / f".{name}.{os.getpid()}.tmp"
        tmp.symlink_to(target)
        os.replace(tmp, link)
    return root


def write_record(home: Path | None = None) -> bool:
    """`<home>/installed.json`, `{prefix, commit, source, at}` (design §6 *The live copy is read as installed*): which
    install the units run. Written only by a build that names its commit; with none (an editable install) the file
    stands as it is. Whether it was written."""
    info = build.info()
    if not info.get("commit"):
        return False
    root = home or paths.home()
    root.mkdir(parents=True, exist_ok=True)
    doc = {
        "prefix": _prefix(),
        "commit": info["commit"],
        "source": info.get("source"),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    store._atomic_write(root / RECORD, json.dumps(doc, indent=1) + "\n")
    return True


def record(home: Path | None = None) -> dict[str, Any] | None:
    """The install record: None where there is none, {} where the file is there and cannot be read as one."""
    try:
        doc = json.loads(((home or paths.home()) / RECORD).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def agent_writes() -> bool:
    """Whether the host agent writes `<home>/bin` at its start (§4.1 *Who writes it*): the record names its own
    prefix, or there is no record and the home is not the default one. A record it cannot read names another."""
    rec = record()
    if rec is None:
        return not cachesweep.default_home()
    return rec.get("prefix") == _prefix()


def _answers(root: Path, beside: Path) -> bool:
    """Whether the links in `root` answer for every script of `SESSION_BIN` that `beside` holds."""
    return all(
        (root / name).is_symlink() and (root / name).is_file() and os.access(root / name, os.X_OK)
        for name in SESSION_BIN
        if os.path.lexists(beside / name)
    )


def path(value: str | None) -> str:
    """`value`, a `PATH`, as a pane gets it: `<home>/bin` first where it exists, and every entry that resolves to this
    interpreter's directory removed, where that interpreter is a venv's and the links answer for what goes."""
    root, beside = bin_dir(), _beside()
    entries = (value or os.defpath).split(os.pathsep)
    drop = set()
    if sys.prefix != sys.base_prefix and _answers(root, beside):
        drop.add(os.path.realpath(beside))
    first = []
    if root.is_dir():
        first = [str(root)]
        drop.add(os.path.realpath(root))
    # an empty entry means the directory a command runs in, which is the pane's and not this process's
    return os.pathsep.join(first + [e for e in entries if not e or os.path.realpath(e) not in drop])


def pane_env(tmux: Any, own: Mapping[str, str], attempt: Mapping[str, str]) -> dict[str, str]:
    """`start_hooks.pane_env`'s environment, its `PATH` the launch's: what a pane, and the repo's start hooks run for
    it, get."""
    env = start_hooks.pane_env(tmux, own, attempt)
    env["PATH"] = path(env.get("PATH"))
    return env
