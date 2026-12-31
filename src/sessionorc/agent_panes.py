"""What a session started ends with its pane (design §4.1, TD-2871, TD-2932).

Under the installed home's tmux unit each pane runs in a cgroup of its own, `pane-<tmux name>.<pane pid>`
(`identity.pane_cgroup`), which a process keeps through `setsid`, a lost terminal and reparenting. Each directory
has a verdict in `<home>/pane-cgroups.json`, whether what the pane left is ended once it is gone, written by three
writers alone: the create (`_pane_cgroup_write`), the tick (here, for a live pane whose record it saw) and a mode
flip (`_pane_mode_verdict`). Each tick, off the loop, the pass reads every pane and every directory; a directory
gone for `identity.PANE_GONE_GRACE` whose verdict is `ends: true` is ended. The record a name has then is never
read: it may be a later run's.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import threading
import time
from typing import Any

from sessionorc import adapters, identity, naming, paths
from sessionorc.agent_common import log
from sessionorc.tmux import PaneInfo


def pane_ends(kind: str, unattended: bool, adapter: str, sid: str) -> bool:
    """The verdict a run gives its pane's directory (§4.1 *Whose leftovers end*): an unattended agent session's
    alone — `kind: interactive`, `unattended`, an adapter with an agent, and not a tools shell."""
    return kind == "interactive" and bool(unattended) and adapters.has_agent(adapter) and not naming.is_tools(sid)


def record_ends(rec: Any) -> bool:
    return pane_ends(str(rec.kind), bool(rec.unattended), str(rec.adapter), str(rec.id))


class PaneEndMixin:
    _pane_verdicts: dict[str, bool] | None = None  # the file's, read once, then kept beside it
    _pane_verdicts_lock = threading.Lock()  # the create writes from a thread; the tick and a flip on the loop
    _pane_marks: dict[str, float] | None = None  # directory → monotonic time first seen gone
    _pane_ended: set[str] | None = None  # directories this host agent ended, until the sweep takes them
    _pane_dirty = False  # a write that failed: the next pass writes the file again, changes or none
    _pane_pass_owed = False  # a tick began and has not finished its pass: the next one clears the marks

    # -- the verdicts --------------------------------------------------------------------------------------------

    def _pane_verdicts_read(self) -> dict[str, bool]:
        """The verdicts as they stand, a copy. A file that does not read is no verdicts: nothing is ended."""
        with self._pane_verdicts_lock:
            return dict(self._pane_verdicts_held())

    def _pane_verdicts_held(self) -> dict[str, bool]:
        if self._pane_verdicts is None:
            got: dict[str, bool] = {}
            try:
                doc = json.loads(paths.pane_cgroups_file().read_text(encoding="utf-8"))
            except FileNotFoundError:
                doc = {}
            except (OSError, ValueError) as e:
                log.warning("pane cgroups: the verdicts do not read, so no directory has one: %s", e)
                doc = {}
            if isinstance(doc, dict):
                for k, v in doc.items():
                    if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("ends"), bool):
                        got[k] = v["ends"]
            self._pane_verdicts = got
        return self._pane_verdicts

    def _pane_verdicts_set(self, changes: dict[str, bool], drop: list[str] | tuple[str, ...] = ()) -> None:
        """Write verdicts and drop removed directories' entries, the file written whole through a temporary file and
        a rename. A failed write is a warning: the verdicts stand in memory and go with the next write."""
        with self._pane_verdicts_lock:
            held = self._pane_verdicts_held()
            same = all(held.get(k) == v for k, v in changes.items()) and not any(d in held for d in drop)
            if same and not self._pane_dirty:
                return
            held.update(changes)
            for d in drop:
                held.pop(d, None)
            path = paths.pane_cgroups_file()
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(json.dumps({k: {"ends": v} for k, v in sorted(held.items())}, indent=1) + "\n")
                os.replace(tmp, path)
                self._pane_dirty = False
            except OSError as e:
                self._pane_dirty = True  # the file is behind memory: the next pass writes it again
                log.warning("pane cgroups: writing %s failed, written again next pass: %s", path, e)
                with contextlib.suppress(OSError):
                    tmp.unlink()

    # -- the mode flip -------------------------------------------------------------------------------------------

    def _pane_mode_interactive(self, sid: str) -> None:
        """A flip to interactive, on the loop with the flip: false for every not-yet-ended directory of the name
        whose verdict is true, so a kill in the same tick is weighed as flipped (§4.1)."""
        ended = self._pane_ended or set()
        changes = {
            d: False
            for d, ends in self._pane_verdicts_read().items()
            if ends and d not in ended and (p := identity.parse_pane_dir(d)) and p[0] == sid
        }
        if changes:
            self._pane_verdicts_set(changes)

    def _pane_mode_unattended_read(self, sid: str) -> str | None:
        """A flip to unattended, off the loop: the directory of the name's live pane, where it exists. Nothing is
        written here: the flip writes on the loop once the read is back (`_pane_mode_unattended`). The pid is read
        from the pane list, of a pane tmux shows alive: `display-message #{pane_pid}` answers a remain-on-exit dead
        pane's pid too, and true for a dead pane's directory would end an interactive run's leftovers (§9
        invariant 5)."""
        server = self._pane_server()
        if server is None:
            return None
        panes = self.tmux.every_pane()  # type: ignore[attr-defined]
        live = sorted((p.window, p.pane, p.pane_pid) for p in panes or () if p.session == sid and not p.dead)
        pid = live[0][2] if live else None
        if not pid:
            return None
        d = identity.pane_dir_name(sid, pid)
        return d if os.path.isdir(os.path.join(self.cgroup_root, server.strip("/"), d)) else None  # type: ignore[attr-defined]

    async def _pane_mode_unattended(self, rec: Any) -> None:
        """A flip to unattended: the pane read off the loop, then true for its directory, on the loop, only where the
        name still holds that very record and it is still unattended. A flip back, or a kill and a create, while the
        read was out writes nothing: an interactive run's tree is never marked to end (§9 invariant 5)."""
        d = await asyncio.to_thread(self._pane_mode_unattended_read, rec.id)
        if d is None:
            return
        if self.sessions.get(rec.id) is not rec or not record_ends(rec):  # type: ignore[attr-defined]
            return
        self._pane_verdicts_set({d: True})

    # -- the tick ------------------------------------------------------------------------------------------------

    def _pane_server(self) -> str | None:
        """The tmux server's cgroup where it is the installed home's unit, else None: nothing is made or ended."""
        pid = self.tmux.server_pid()  # type: ignore[attr-defined]
        server = self.proc.cgroup(pid) if pid else None  # type: ignore[attr-defined]
        return server if server and identity.server_placement(server) == "system" else None

    def _pane_end_read(self) -> tuple[str, list[PaneInfo], list[identity.PaneDir], set[str]] | None:
        """Off the loop: the server's cgroup, every pane, then every `pane-*` directory and which are gone; None
        where the placement is not `system` or a read failed."""
        server = self._pane_server()
        if server is None:
            return None
        panes = self.tmux.every_pane()  # type: ignore[attr-defined]
        if panes is None:
            return None
        dirs = identity.pane_dirs(self.cgroup_root, server)  # type: ignore[attr-defined]
        if dirs is None:
            return None
        listed = {p.pane_pid for p in panes if p.pane_pid}
        gone = {d.dirname for d in dirs if identity.pane_gone(d, listed, self.proc, server)}  # type: ignore[attr-defined]
        return server, panes, dirs, gone

    def _pane_tick_begun(self) -> None:
        """At the head of every tick: where the last tick never finished its pass (it raised before it, or the pass
        itself raised), every mark is cleared, as a failed read clears them (§4.1 *When it ends*)."""
        if self._pane_pass_owed and self._pane_marks:
            self._pane_marks.clear()
        self._pane_pass_owed = True

    async def _pane_end_pass(self) -> None:
        """Each tick (§4.1 *When it ends*): the verdicts of live panes whose record the read saw, the gone marks, and
        the end of a directory gone for the grace whose verdict is `ends: true`. A pass that raises clears every
        mark before the fault goes on to the tick's log line."""
        if self._pane_marks is None:
            self._pane_marks = {}
        if self._pane_ended is None:
            self._pane_ended = set()
        try:
            await self._pane_end_run()
        except BaseException:
            self._pane_marks.clear()  # a read that raised (a tmux timeout) is a failed read: the grace starts again
            raise
        finally:
            self._pane_pass_owed = False

    async def _pane_end_run(self) -> None:  # noqa: C901 — TD-3723
        assert self._pane_marks is not None and self._pane_ended is not None
        if self._pane_dirty:
            self._pane_verdicts_set({})  # a failed write tried again, though nothing changed since
        noted = dict(self.sessions)  # type: ignore[attr-defined]  # the record object each name holds now
        starting = set(self._starting)  # type: ignore[attr-defined]
        got = await asyncio.to_thread(self._pane_end_read)
        if got is None:
            self._pane_marks.clear()  # a failed read clears every mark: a list failing past the grace ends nothing
            return
        server, panes, dirs, gone = got
        live = {(p.session, p.pane_pid) for p in panes if not p.dead and p.pane_pid}
        changes: dict[str, bool] = {}
        for d in dirs:
            if d.pid is None or (d.name, d.pid) not in live:
                continue  # a killed pane's tool still running its last hooks is never rewritten
            if d.name in starting or d.name in self._starting:  # type: ignore[attr-defined]
                continue
            rec = self.sessions.get(d.name)  # type: ignore[attr-defined]
            if noted.get(d.name) is not rec:
                continue  # created or replaced while the read was out: not the run the read saw
            changes[d.dirname] = record_ends(rec) if rec is not None else False
        if changes:
            self._pane_verdicts_set(changes)
        now = time.monotonic()
        for d in list(self._pane_marks):
            if d not in gone:
                del self._pane_marks[d]
        verdicts = self._pane_verdicts_read()
        due: list[identity.PaneDir] = []
        for d in dirs:
            if d.dirname not in gone:
                continue
            first = self._pane_marks.setdefault(d.dirname, now)
            if now - first >= identity.PANE_GONE_GRACE and verdicts.get(d.dirname) is True:
                due.append(d)
        held = {(p.session, p.pane_pid) for p in panes if p.pane_pid}
        ended, swept = await asyncio.to_thread(self._pane_end_apply, server, due, dirs, held)
        self._pane_ended.update(ended)
        if swept:
            self._pane_ended.difference_update(swept)
            for d in swept:
                self._pane_marks.pop(d, None)
            self._pane_verdicts_set({}, drop=swept)

    def _pane_end_apply(
        self, server: str, due: list[identity.PaneDir], dirs: list[identity.PaneDir], held: set[tuple[str, int]]
    ) -> tuple[list[str], list[str]]:
        """Off the loop: end each due directory, told in one log line, then sweep the empty ones whose pane is
        gone. A failed end is one warning, tried again on the next tick."""
        ended: list[str] = []
        for d in due:
            comms = [c for c in (self.proc.comm(p) for p in d.procs[:3]) if c]  # type: ignore[attr-defined]
            try:
                identity.end_pane_dir(self.cgroup_root, server, d)  # type: ignore[attr-defined]
            except OSError as e:
                log.warning("ending what pane %s (pid %s) left failed, tried again next tick: %s", d.name, d.pid, e)
                continue
            ended.append(d.dirname)
            log.info(
                "ended what pane %s (pid %s) left: %d processes (%s)", d.name, d.pid, len(d.procs), ", ".join(comms)
            )
        swept = identity.sweep_pane_dirs(self.cgroup_root, server, dirs, held)  # type: ignore[attr-defined]
        return ended, swept
