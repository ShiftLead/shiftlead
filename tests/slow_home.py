"""The slow home (design §4.5 *Responsiveness*, *How it is known*; TD-3199, taken over from TD-3193's gate).

A host agent in the test's own process (the `agent` fixture) whose operations' writes are held at a gate the test
opens, never a sleep: every write a press's operation lands through (`WRITES`, the board module's) waits on the gate
in its worker thread, so a test reads what the home answers while the work is under way, then opens it. Made to fail,
the write raises at the opening instead of writing.

A test of a press that is an operation holds it here (`tests/test_slow_home.py`, which lists every kind)."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from sessionorc import agent_inbox

# the writes an operation lands through: a board line's (Done, Snooze, Due, Decide, Reply), a ledger entry's decide and
# its roads, a gated decide's pair, a lift, and a new board item's (Put on the board, an orphaned question's answer)
WRITES = ("write_back", "add_decided", "add_gate_decided", "lift_on_press", "add")
HELD_MAX = 30.0  # a gate the test never opens fails the write, and so the test, rather than hanging the run


class SlowHome:
    """Every write in `WRITES` held until `open()`, and every `(object, name)` in `also` (a session press's work, which
    lands through no board write). `started` is set as the first reaches the gate; `fail`, set before the opening, is
    raised there in place of the write. `hold_again()` shuts the gate for the next press."""

    def __init__(self, monkeypatch: Any, fail: Exception | None = None, also: tuple[tuple[Any, str], ...] = ()) -> None:
        self.started, self.release, self.fail = threading.Event(), threading.Event(), fail
        self.held: list[str] = []
        for name in WRITES:
            monkeypatch.setattr(agent_inbox.board_mod, name, self._held(name, getattr(agent_inbox.board_mod, name)))
        for obj, name in also:
            monkeypatch.setattr(obj, name, self._held(name, getattr(obj, name)))

    def _held(self, name: str, real: Any) -> Any:
        def held(*a: Any, **kw: Any) -> Any:
            self.held.append(name)
            self.started.set()
            assert self.release.wait(HELD_MAX), "the test never opened the gate"
            if self.fail is not None:
                raise self.fail
            return real(*a, **kw)

        return held

    async def reached(self) -> None:
        """Returns once a write waits at the gate; fails if none comes within `HELD_MAX`."""
        for _ in range(int(HELD_MAX * 100)):
            if self.started.is_set():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("the write never reached the gate")

    def open(self) -> None:
        self.release.set()

    def hold_again(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.started.clear()
        self.release.clear()
