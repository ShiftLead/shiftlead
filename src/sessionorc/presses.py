"""The presses the home has taken (design §4.4 *A press sent twice is carried out once*, TD-3492, TD-3496).

One file of the home's own, a line each, for a day: the press's `id`, kind, target and time, written **before** the
press's body runs; its end and the call's answer added when it lands, or the failure's words where it failed with
something written; the line taken out where it failed with nothing written. A line with no end that no run of this
process holds is a press a stopped home left: refused, *look before you press again*. So an `id` the home does not
know never reached it, and sending it again is safe. It says that a press came, how it ended and the answer it was
given, and is no record of what the press changed (§4.4 *Nothing is written down*)."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger(__name__)

FILE = "presses.jsonl"
KEPT = 86400.0  # seconds a press is kept: as long as an unsent answer's record in a browser
CUT_SHORT = "the home restarted while this was under way — look before you press again"


class Presses:
    """The file, read once and rewritten whole on each change (a press is a person's: a few a minute at most)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.home() / FILE
        self.lines: dict[str, dict[str, Any]] = self._read()

    def _read(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        try:
            text = self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return out
        for raw in text.splitlines():
            try:
                line = json.loads(raw)
                out[str(line["id"])] = line
            except (ValueError, KeyError, TypeError):
                log.warning("%s: a line that does not parse is dropped", self.path)
        return out

    def _write(self) -> None:
        old = time.time() - KEPT
        for k in [k for k, v in self.lines.items() if float(v.get("t") or 0) < old]:
            del self.lines[k]
        tmp = self.path.with_name(f"{self.path.name}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text("".join(json.dumps(v, default=str) + "\n" for v in self.lines.values()), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            log.exception("%s could not be written", self.path)

    def get(self, oid: str) -> dict[str, Any] | None:
        line = self.lines.get(oid)
        if line is not None and float(line.get("t") or 0) < time.time() - KEPT:
            return None
        return line

    def begin(self, oid: str, kind: str, target: str, at: str) -> None:
        self.lines[oid] = {"id": oid, "kind": kind, "target": target, "at": at, "t": time.time()}
        self._write()

    def done(self, oid: str, result: Any) -> None:
        self._end(oid, state="done", result=result if isinstance(result, dict) else {})

    def failed(self, oid: str, words: str, data: dict[str, Any] | None = None) -> None:
        self._end(oid, state="failed", error=words, **({"error_data": data} if data else {}))

    def _end(self, oid: str, **more: Any) -> None:
        if (line := self.lines.get(oid)) is None:
            return
        line.update(more)
        self._write()

    def drop(self, oid: str) -> None:
        if self.lines.pop(oid, None) is not None:
            self._write()


def target_of(kind: str, params: dict[str, Any]) -> str:  # noqa: C901 — TD-3723
    """What a press is on, from its own parameters, before anything runs: the key a mark has, else the mail entry."""
    if kind in ("board_edit", "board_reply"):
        if entry := str(params.get("entry") or ""):
            return f"mail:{entry}"
        key = str(params.get("key") or "")
        if key:
            return key if key.startswith("board:") else f"board:{key}"
        return f"board:{params.get('board') or ''}"
    if kind in ("ledger_decide", "ledger_lift_reply"):
        return f"ledger:{Path(str(params.get('repo') or '')).name}#{params.get('id') or ''}"
    if kind == "msg":
        return f"mail:{params.get('reply_to') or ''}"
    if kind in ("inbox_go_with_it", "inbox_not_clear"):
        return f"mail:{params.get('msg') or ''}"
    if kind in ("notice_offer", "notice_dismiss"):
        return f"notice:{params.get('key') or ''}"
    if kind == "prefs_accept":
        return "mail:prefs"  # the preferences proposed row: an operation with no mark, as a mail row's is
    if kind == "intake_add":
        return "intake:new"
    if kind == "intake_act":
        return f"intake:{params.get('part') or ''}"
    if kind == "intake_approve":
        return "intake:all"
    if kind in ("team_mark", "team_delete"):
        return f"team:{params.get('team') or ''}"
    return f"session:{params.get('id') or params.get('name') or 'new'}"
