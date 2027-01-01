"""Suites at once (design §6 *Suites at once*, TD-2511; the setting and its page, TD-2591): the host's own number of
full test suites at a time, read from the sessions' unit's limits, the `limit` file the host agent keeps in
agent-cadence's slot directory for every suite's holder, and the holders and waiters as they stand.

The slots themselves are agent-cadence's (`suite_slot.py`, its TD-305): this module takes no slot and frees none. It
reads the slot files as that script writes them, `{pid, start, sid, repo, what, since}`, a file whose pid and start
time are no live process's being none, and a `wait-<pid>` file while a slot was free but memory refused it carries
`short` too, what is short in words (agent-cadence's TD-308; TD-2892)."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from sessionorc import paths

SUITE_GB = 3.0  # what one full suite is reckoned to take (agent-cadence's `SUITE_GB`)
CORES_PER = 4  # the cores one suite is given
GB = 1 << 30
CGROUP = Path("/sys/fs/cgroup")
UNIT = "system.slice/shiftlead-tmux.service"  # the sessions' unit (§4.1), whose limits the default reads
LIMIT = "limit"


def slot_dir() -> Path:
    """agent-cadence's suite slots: `CADENCE_SUITE_DIR`, else its own default under `~/.cache`."""
    d = os.environ.get("CADENCE_SUITE_DIR")
    return Path(d).expanduser() if d else Path.home() / ".cache" / "agent-cadence" / "suites"


def writes_limit() -> bool:
    """Whether this process may write the slots' `limit`: where `CADENCE_SUITE_DIR` names the directory, or where
    `SHIFTLEAD_HOME` is the default path (a symlink to it is), the machine's live home. A scratch home (look_home, a
    serve by hand, a test's agent with no directory named) shares the machine's real slot directory with the live home
    and so never writes its own number over the live one (§6 *Suites at once*)."""
    if os.environ.get("CADENCE_SUITE_DIR"):
        return True
    try:
        return paths.home().resolve() == paths.DEFAULT_HOME.expanduser().resolve()
    except OSError:
        return False


def proc_start(pid: int) -> int | None:
    """Field 22 of `/proc/<pid>/stat`: with the pid it names one process, never a reused pid."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def _number(path: Path) -> int | None:
    try:
        text = path.read_text(encoding="utf-8").split()[0]
    except (OSError, IndexError):
        return None
    return int(text) if text.isdigit() else None


def _cores(path: Path) -> float | None:
    """`cpu.max`'s quota over its period; None where it is `max` or unreadable."""
    try:
        quota, period = path.read_text(encoding="utf-8").split()[:2]
        return int(quota) / int(period) if quota != "max" else None
    except (OSError, ValueError):
        return None


def _machine_memory() -> int | None:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


def number(memory: int | None, cores: float | None) -> int:
    """The smaller of half `memory` over `SUITE_GB` and `cores` over four, rounded down, never below one."""
    caps = []
    if memory:
        caps.append(int(memory / 2 / (SUITE_GB * GB)))
    if cores:
        caps.append(int(cores // CORES_PER))
    return max(1, min(caps)) if caps else 1


def default(cgroup: Path | None = None, memory: int | None = None, cores: float | None = None) -> dict[str, Any]:
    """The host's own number (§6 *Suites at once*): from the sessions' unit's `memory.max` and `cpu.max`, and the
    machine's memory and cores where the unit sets none. `{n, memory, cores, unit_memory, unit_cores, from}`, `from`
    the words the Settings page and `ao doctor` draw beside it (*half of 16 GB over 3 GB, 8 cores over 4*)."""
    unit = (cgroup or CGROUP) / UNIT
    unit_mem, unit_cores = _number(unit / "memory.max"), _cores(unit / "cpu.max")
    mem = unit_mem or (memory if memory is not None else _machine_memory())
    cpu = unit_cores or (cores if cores is not None else float(os.cpu_count() or 1))
    words = f"half of {(mem or 0) / GB:.0f} GB over {SUITE_GB:.0f} GB, {cpu:g} cores over {CORES_PER}"
    if unit_mem or unit_cores:
        words += ", the sessions' unit's"
    return {
        "n": number(mem, cpu),
        "memory": mem,
        "cores": cpu,
        "unit_memory": bool(unit_mem),
        "unit_cores": bool(unit_cores),
        "from": words,
    }


def read_limit(d: Path | None = None) -> int | None:
    """The number in the slot directory's `limit` file, None where it is absent or not a whole number ≥ 1."""
    try:
        text = ((d or slot_dir()) / LIMIT).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(text) if text.isdigit() and int(text) >= 1 else None


def write_limit(n: int, d: Path | None = None) -> Path:
    """Write `n` to the slot directory's `limit` whole, by a rename, so a holder never reads half a number. Raises
    OSError where the directory cannot be made or written."""
    d = d or slot_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / LIMIT
    fd, tmp = tempfile.mkstemp(prefix=f".{LIMIT}.", dir=d)  # its own name: two writers never share a temp file
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"{int(n)}\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return path


def _records(prefix: str, d: Path | None = None) -> list[dict[str, Any]]:
    """The slot files named `prefix`… whose holder lives. A `wait-<pid>` file names its process, and agent-cadence
    leaves those of runs killed while they waited, by the hundred (its TD-536): one whose pid is gone is passed over
    unread, and the names are sorted as text, no path made for a file that is not read (TD-4825: every settings read
    asks this)."""
    d = d or slot_dir()
    try:
        names = os.listdir(d)
    except OSError:
        return []
    out = []
    for name in sorted(n for n in names if n.startswith(prefix)):
        pid = name.removeprefix("wait-")
        if pid != name and pid.isdigit() and not os.path.exists(f"/proc/{pid}"):
            continue
        try:
            rec = json.loads((d / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and isinstance(rec.get("pid"), int) and proc_start(rec["pid"]) == rec.get("start"):
            out.append({**rec, "file": name})
    return out


def holders(d: Path | None = None) -> list[dict[str, Any]]:
    """The live holders, slot by slot: a slot whose holder is gone, or whose text is empty or half-written, is free."""
    return _records("slot-", d)


def waiters(d: Path | None = None) -> list[dict[str, Any]]:
    return _records("wait-", d)


def who(rec: dict[str, Any], now: float | None = None) -> str:
    """A holder or a waiter as the wait line names it: *shiftlead PR 5021, 4m*; a waiter refused a free slot for memory
    with its numbers after, *samscrape main, 1m, short of memory, 2.1 GB free of 4 needed* (TD-2892)."""
    since = rec.get("since")
    mins = f"{int(max(0.0, (now or time.time()) - since) // 60)}m" if isinstance(since, (int, float)) else "?"
    short = rec.get("short")
    why = f", {short}" if isinstance(short, str) and short.strip() else ""
    return f"{rec.get('repo') or '?'} {rec.get('what') or '?'}, {mins}{why}"


def line(reading: dict[str, Any], now: float | None = None) -> str:
    """The one line the Settings page and `ao doctor` share: the number and where it came from, then what runs and
    what waits (*2 at once, the host's own: half of 16 GB over 3 GB, 8 cores over 4 · running 1: shiftlead PR 5021,
    4m · none waiting*)."""
    n, d = reading.get("n"), reading.get("default") or {}
    head = f"{n} at once, set" if reading.get("set") else f"{n} at once, the host's own: {d.get('from', '?')}"
    held, waiting = reading.get("holders") or [], reading.get("waiters") or []
    run = f"running {len(held)}: " + "; ".join(who(h, now) for h in held) if held else "none running"
    wait = f"waiting {len(waiting)}: " + "; ".join(who(w, now) for w in waiting) if waiting else "none waiting"
    return f"{head} · {run} · {wait}"
