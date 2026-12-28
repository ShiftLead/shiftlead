"""The tick's steps (design §4.4 *One step's fault is not the tick's*, TD-3443): each step of `_tick_pass` run through
`StepsMixin._step`, which logs what it raised and goes on, the table of which steps rely on which, and the one note to
the person about a step that fails on every tick."""

from __future__ import annotations

import inspect
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sessionorc import agent_common, link, stall
from sessionorc.agent_common import log
from sessionorc.models import PERSON, now_iso

# The steps another step relies on, by the name the log and the person read.
PANES = "listing the panes"
READ = "reading the sessions"
GIT = "reading each session's git"
KILLED = "noting the sessions the machine ended"
RED_PRS = "reading the red pull requests"
QUEUE = "reading the Queue"
WORKED = "reading which starts were worked"
MANAGERS = "marking the managers that closed themselves"
KEEP = "keeping the teams running"
FINISHED = "closing the finished teams"
MAIL = "closing the mail past its time"
SEAT_MOVE = "moving a seat's mail"

# What each step relies on having finished **in this tick** (§4.4, the same table in words). A step named here is not
# run on a tick where one it needs failed, or was itself not run. A step that ends, closes, starts, removes or merges,
# or types into a pane, needs the reading it acts on; a step absent from the table relies on none.
NEEDS: dict[str, tuple[str, ...]] = {
    "noting whose pane is whose": (PANES,),
    READ: (PANES,),
    "opening an adopted session's run log": (READ,),
    "ending what a gone pane left": (READ,),
    KILLED: (READ,),
    "stamping the tick": (READ,),
    "reading the background shells": (READ,),
    "polling a tools shell's sign-in": (PANES,),
    "starting the hourly sweep": (READ,),
    "starting the temporary space's reclaim": (READ,),
    "reading which pull requests are ready": (RED_PRS,),
    "placing the Queue's cards": (QUEUE,),
    "starting the stage pass": (READ,),
    "forgetting the ended sessions": (READ, GIT, KILLED),
    "stopping the sessions past their stop time": (READ,),
    "moving a session to its next login": (READ,),
    "the usage gate": (READ,),
    "retiring the anchor seats": (READ, GIT),
    MANAGERS: (READ,),
    KEEP: (READ, GIT, WORKED, MANAGERS),
    FINISHED: (READ, GIT),
    "filling a short line": (READ, FINISHED),
    "starting the scheduled teams": (READ,),
    "starting a team whose work came": (READ, WORKED, KEEP),
    SEAT_MOVE: (READ,),
    "moving a question its seat cannot answer": (MAIL, SEAT_MOVE),
    "reading the stuck work": (KEEP,),
    "typing the first prompts": (READ,),
    "ringing the doorbells": (READ,),
}

RECORD = (
    "reading the session "  # a record's own reading, `reading <id>`: counted as a step is, its fault never the tick's
)
NOTE_RECORDS = 5  # the sessions the note names one by one


@dataclass
class _Said:
    """What the step now running said of itself: the faults it caught and logged (`step_caught`), and whether it only
    found that its own clock has not come round (`step_not_due`)."""

    caught: list[BaseException] = field(default_factory=list)
    not_due: bool = False


_SAID: ContextVar[_Said | None] = ContextVar("shiftlead-tick-step", default=None)  # None outside a step


def waiting_on(failed: set[str]) -> list[str]:
    """Every step not run while `failed` fail, through the steps between, in the table's order."""
    off = set(failed)
    while more := {n for n, needs in NEEDS.items() if n not in off and off & set(needs)}:
        off |= more
    return [n for n in NEEDS if n in off - failed]


def step_caught(e: BaseException) -> None:
    """A pass that catches its own fault and logs it says so here, so that one failing on every tick is told as any
    step's is. Outside a step (a press's own call) it does nothing."""
    if (said := _SAID.get()) is not None:
        said.caught.append(e)


def step_not_due() -> None:
    """A step that looks less often than the tick says so on a tick where it did not look: that tick is neither a
    failure nor a success, so one that fails each time it looks is still counted and told. Outside a step it does
    nothing."""
    if (said := _SAID.get()) is not None:
        said.not_due = True


def fault_note(faults: list[dict[str, Any]], host: str) -> str:
    """The note to the person (§4.4): each step of `faults` (`{name, error, n}`), and what is not run for them."""
    shown = [f for f in faults if not str(f["name"]).startswith(RECORD)]
    records = [f for f in faults if str(f["name"]).startswith(RECORD)]
    lines = [f"- {f['name']}: {f['error']} ({f['n']} times running)" for f in [*shown, *records[:NOTE_RECORDS]]]
    if len(records) > NOTE_RECORDS:  # a full disk fails every record's reading at once
        lines.append(f"- and {len(records) - NOTE_RECORDS} more sessions' reading")
    text = (
        f"Part of what shiftlead does every few seconds on {host} keeps failing, and the rest goes on.\n"
        + "\n".join(lines)
    )
    if off := waiting_on({str(f["name"]) for f in faults}):
        text += f"\nNot done until that works again: {', '.join(off)}."
    return text + "\nThe host agent's log says where: journalctl --user -u shiftlead-agent"


class StepsMixin:
    def _steps_init(self) -> None:
        self._steps_off: set[str] = set()  # the steps of this tick that failed, or were not run for one that did
        self._step_fails: dict[str, dict[str, Any]] = {}  # `{name: {n, error}}`: the ticks in a row it has failed
        self._steps_clean: set[str] = set()  # the steps of this tick that finished
        self._steps_held: set[str] = set()  # the steps the last tick did not run, so each is logged once per spell
        self._steps_told_at = float("-inf")
        # the records whose reading raised on the last tick that read them: the tick ends, closes and types into none
        self._unread: frozenset[str] = frozenset()

    async def _step(self, name: str, fn: Callable[..., Any], *args: Any) -> bool:
        """One step of the tick: `fn(*args)`, awaited where it is to be. True where it finished. What it raises is
        logged and counted and the tick goes on; where a step it needs (`NEEDS`) failed in this tick it is not run,
        and neither is what needs it in turn."""
        if off := [n for n in NEEDS.get(name, ()) if n in self._steps_off]:
            self._steps_off.add(name)
            if name not in self._steps_held:
                self._steps_held.add(name)
                log.warning("the tick: %s is not run, since %s failed", name, ", ".join(off))
            return False
        self._steps_held.discard(name)
        said = _Said()
        token = _SAID.set(said)

        async def run() -> None:
            got = fn(*args)
            if inspect.isawaitable(got):
                await got

        try:
            await stall.timed(f"tick · {name}", run())  # what `fn` does before it first waits too (TD-4436)
        except Exception as e:  # noqa: BLE001 — one step's fault is never the tick's
            self._step_failed(name, e)
            self._steps_off.add(name)
            return False
        finally:
            _SAID.reset(token)
        if said.caught:
            self._step_failed(name, said.caught[-1], logged=True)
            self._steps_off.add(name)
            return False
        if not said.not_due:
            self._step_clean(name)
        return True

    def _steps_begin(self) -> None:
        self._steps_off.clear()
        self._steps_clean.clear()

    def _step_clean(self, name: str) -> None:
        self._steps_clean.add(name)
        if was := self._step_fails.pop(name, None):
            log.info("the tick: %s works again, after %d failures", name, was["n"])

    def _step_failed(self, name: str, e: BaseException, *, logged: bool = False) -> None:
        """Count one failure of `name` and log it: whole the first time of a run, one line after."""
        was = self._step_fails.get(name)
        n = (was["n"] if was else 0) + 1
        self._step_fails[name] = {"n": n, "error": f"{type(e).__name__}: {e}"[:200]}
        if logged:
            return
        if was is None:
            log.error("the tick: %s failed", name, exc_info=e)
        else:
            log.error("the tick: %s failed again (%d times running): %s: %s", name, n, type(e).__name__, e)

    def _record_failed(self, sid: str, e: BaseException) -> None:
        self._step_failed(RECORD + sid, e)

    def _record_read(self, sid: str) -> None:
        self._step_clean(RECORD + sid)

    async def _steps_tell(self) -> None:
        """At the tick's end: a step that has failed `STEP_TOLD_AFTER` ticks running is told to the person once, in one
        note that names every such step. The steps told are kept in the host record (`steps_told`), so a restart
        does not tell them again, and a step that works again leaves it. A node holds no mail: its home files the note
        (`tick_fault`). A note that could not be filed is tried again a minute later."""
        sessions: dict[str, Any] = self.sessions  # type: ignore[attr-defined]
        for name in [n for n in self._step_fails if n.startswith(RECORD) and n.removeprefix(RECORD) not in sessions]:
            del self._step_fails[name]  # its record is gone
            self._steps_clean.add(name)
        rec: dict[str, Any] = self._host_rec  # type: ignore[attr-defined]
        held = rec.get("steps_told")
        told: dict[str, Any] = dict(held) if isinstance(held, dict) else {}
        kept = {n: at for n, at in told.items() if n not in self._steps_clean}
        due = {n: f for n, f in self._step_fails.items() if f["n"] >= agent_common.STEP_TOLD_AFTER}
        new = [n for n in due if n not in kept]
        if new and time.monotonic() - self._steps_told_at >= agent_common.STEP_TELL_EVERY:
            self._steps_told_at = time.monotonic()
            try:
                await self._steps_note([{"name": n, **f} for n, f in due.items()])
                kept.update({n: {"at": now_iso()} for n in new})
            except Exception as e:  # noqa: BLE001 — the telling fails on a full disk as the steps do
                log.warning("the tick: the person could not be told of %s: %s", ", ".join(new), e)
        if kept == told:
            return
        if kept:
            rec["steps_told"] = kept
        else:
            rec.pop("steps_told", None)
        try:
            self.host_store.save(rec)  # type: ignore[attr-defined]
        except OSError as e:
            log.warning("the tick: the steps told could not be written: %s", e)

    async def _steps_note(self, faults: list[dict[str, Any]]) -> None:
        if self.mode == "node":  # type: ignore[attr-defined]
            mux = self._home_mux  # type: ignore[attr-defined]
            if mux is None:
                raise link.LinkError("no link to the home")
            await mux.request("tick_fault", timeout=agent_common.REPORT_WRITE, steps=faults)
            return
        self._steps_note_file(faults, self.host)  # type: ignore[attr-defined]

    def _steps_note_file(self, faults: list[dict[str, Any]], host: str) -> None:
        self._system_note(PERSON, fault_note(faults, host), fold=f"tick-steps:{host}")  # type: ignore[attr-defined]

    async def _take_tick_fault(self, host: str, params: dict[str, Any]) -> dict[str, Any]:
        """A node's `tick_fault {steps}`, each `{name, error, n}`: the note filed here, mail's one writer (§9
        invariant 15)."""
        steps = params.get("steps")
        if not isinstance(steps, list) or not steps:
            raise link.LinkError("tick_fault carries no steps")
        faults = []
        for f in steps[:40]:
            if not isinstance(f, dict) or not isinstance(f.get("n"), int):
                raise link.LinkError(f"a step from {host} is not a name, an error and a count")
            faults.append({"name": str(f.get("name"))[:120], "error": str(f.get("error"))[:200], "n": f["n"]})
        self._steps_note_file(faults, host)
        await self._push_changes()  # type: ignore[attr-defined]
        return {"filed": True}
