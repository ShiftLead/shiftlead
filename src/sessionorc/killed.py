"""A session the machine ended (design §4.2 *A session the machine ended*, TD-2641, built by TD-2818): which
endings nobody in shiftlead asked for, and the kernel's own word that a pane's process was killed for memory.

`machine_ended` is the one predicate the incident row (TD-2820) and §4.9c's act 4 (TD-2819) read; `oom_read` and
`oom_matches` are the tick's read of the kernel log, before `_reconcile` hands a match to `_observe`."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from sessionorc.agent_common import OOM_MATCH, OOM_READ_S

# the person's own quits, never the machine's: a hangup and an interrupt, and the tool's own end for one
PERSON_SIGNALS = (1, 2)  # SIGHUP, SIGINT
PERSON_REASONS = ("prompt_input_exit", "logout")
OOM_AFTER = 2  # seconds a kernel line may follow the pane's dead time (tmux stamps the death a little early)
_KILLED = re.compile(r"^(\d+(?:\.\d+)?)\s.*?\bKilled process (\d+) \(")


def machine_ended(ended: Any) -> bool:
    """True where a record's `ended` is the machine's: `how` `gone` (its tmux session vanished), or `signal` with a
    signal other than 1 and 2 and no `reason` of `prompt_input_exit` or `logout` (a hook that landed as the process
    was signalled, the person's own quit). Never raises: anything malformed is False."""
    if not isinstance(ended, Mapping):
        return False
    how = ended.get("how")
    if how == "gone":
        return True
    if how != "signal":
        return False
    sig = ended.get("signal")
    if isinstance(sig, int) and not isinstance(sig, bool) and sig in PERSON_SIGNALS:
        return False
    return ended.get("reason") not in PERSON_REASONS


def iso(epoch: float) -> str:
    """Epoch seconds as the records' UTC instant, *2026-12-02T22:14:03Z*."""
    return datetime.fromtimestamp(int(epoch), UTC).isoformat().replace("+00:00", "Z")


def oom_window(dead_times: list[int]) -> tuple[int, int]:
    """The journal's window for these dead times: `OOM_MATCH` before the earliest, `OOM_AFTER` past the latest."""
    return min(dead_times) - OOM_MATCH, max(dead_times) + OOM_AFTER


def oom_read(since: int, until: int, run: Callable[..., Any] = subprocess.run) -> str | None:
    """The kernel's `Killed process` lines in `[since, until]` (epoch seconds), `short-unix`, or None where
    `journalctl` is missing, refused, exits non-zero (as it does on no match) or runs past `OOM_READ_S`."""
    argv = ["journalctl", "-k", "-q", "-o", "short-unix", "--no-pager", "--grep", "Killed process"]
    argv += ["--since", f"@{since}", "--until", f"@{until}"]
    try:
        cp = run(argv, capture_output=True, text=True, timeout=OOM_READ_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return cp.stdout if cp.returncode == 0 else None


def oom_matches(text: str, panes: Mapping[str, tuple[int, int]]) -> dict[str, str]:
    """Each pane (id → its `pane_pid` and dead time) a `Killed process <pid> (` line names, with the line's time no
    more than `OOM_MATCH` before the dead time and no more than `OOM_AFTER` after it: id → the line's time (ISO)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _KILLED.match(line)
        if m is None:
            continue
        at, pid = float(m.group(1)), int(m.group(2))
        for sid, (pane_pid, died) in panes.items():
            if pid == pane_pid and died - OOM_MATCH <= at <= died + OOM_AFTER:
                out[sid] = iso(at)
    return out
