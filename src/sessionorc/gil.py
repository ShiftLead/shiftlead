"""How long one thread may keep the interpreter before another that waits for it is given it (TD-2507).

The host agent and the web UI each run one event loop beside worker threads that read repos, boards and transcripts. The
loop gives up the interpreter at each small read or write, and takes it back only once the switch interval has passed
while a worker computes. At Python's 5 ms a loop of many small calls gets a fraction of its turns: a call beside one
busy thread took 9 ms, and 1.1 ms at this interval (measured 2026-12-01, on kmaster). The cost is more switches while two
threads compute."""

from __future__ import annotations

import sys

SWITCH = 0.0005  # seconds; Python's own is 0.005


def share() -> None:
    """Called once, by a process's own `main`, before its event loop starts."""
    sys.setswitchinterval(SWITCH)
