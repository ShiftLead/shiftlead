"""`ended.json` under the home (design §4.6 *Told what finished sessions left running*, §4.7 *Transcript*,
TD-2599, built by TD-2680): the way to an ended unattended run's transcript, kept ninety days after its record is
forgotten or replaced, so `ao transcript` and the Transcript page can still read it.

`{<id>: [{from, to, adapter, conversation, dir, profile, login}]}`, oldest first, each field left out where the
record had none, at most `LEFT_ENDED_RUNS` runs an id, each kept `LEFT_ENDED_KEEP` after its `to`. The host agent
holds the book in memory: loaded once as it starts, changed on the loop, and written whole by the tick once at its
end where marked, and on the agent's stop. Everything here is pure but `load` and `write`.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from . import paths
from .scratch import LEFT_ENDED_KEEP, LEFT_ENDED_RUNS

log = logging.getLogger(__name__)

FIELDS = ("adapter", "conversation", "dir", "profile", "login")


def path() -> Path:
    return paths.home() / "ended.json"


def _epoch(stamp: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _clean(doc: Any) -> dict[str, list[dict[str, Any]]]:
    """The book from what a file held, odd entries left out."""
    out: dict[str, list[dict[str, Any]]] = {}
    if not isinstance(doc, dict):
        raise ValueError("ended.json is not an object")
    for sid, runs in doc.items():
        got = [
            {k: str(r[k]) for k in ("from", "to", *FIELDS) if isinstance(r.get(k), str) and r.get(k)}
            for r in (runs if isinstance(runs, list) else [])
            if isinstance(r, dict) and isinstance(r.get("from"), str) and isinstance(r.get("to"), str)
        ]
        if got:
            out[str(sid)] = got[-LEFT_ENDED_RUNS:]
    return out


def load(where: Path | None = None) -> dict[str, list[dict[str, Any]]]:
    """The book as the agent starts: a missing file reads as empty; an unreadable one is renamed `ended.json.bad`,
    logged, and read as empty, so the next write never overwrites what could not be read."""
    p = where or path()
    try:
        text = p.read_text()
    except FileNotFoundError:
        return {}
    except OSError:
        log.exception("ended.json could not be read: it reads as empty")
        return {}
    try:
        return _clean(json.loads(text))
    except (ValueError, TypeError):
        bad = p.with_name(p.name + ".bad")
        try:
            p.replace(bad)
            log.warning("ended.json does not parse: renamed %s, and read as empty", bad.name)
        except OSError:
            log.exception("ended.json does not parse and could not be renamed: it reads as empty")
        return {}


def write(book: dict[str, list[dict[str, Any]]], where: Path | None = None) -> None:
    """The whole book, to a temporary file then a rename (a copy taken on the loop)."""
    from .store import _atomic_write

    p = where or path()
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, json.dumps(book, indent=1))


def run_to(rec: Any, now: str) -> str:
    """When the record's run ended: the `at` of its `ended` where it was exited before its close, else its
    `closed_at`, else the `at` of its `ended`, else `now` (the forget's time)."""
    ended = getattr(rec, "ended", None)
    at = str(ended.get("at") or "") if isinstance(ended, dict) else ""
    closed = str(getattr(rec, "closed_at", None) or "")
    exited_at, closed_at = _epoch(at) if at else None, _epoch(closed) if closed else None
    if exited_at is not None and (closed_at is None or exited_at <= closed_at):
        return at
    if closed_at is not None:
        return closed
    return now


def run_of(rec: Any, now: str) -> dict[str, str] | None:
    """The run a record held, for the book, or None: only an unattended record with a `created`, an `adapter` and
    an `adapter_id` (not a Cancel's, not a run whose hook never reported one)."""
    if not getattr(rec, "unattended", False):
        return None
    created, adapter, conversation = (getattr(rec, k, None) for k in ("created", "adapter", "adapter_id"))
    if not (created and adapter and conversation):
        return None
    run = {"from": str(created), "to": run_to(rec, now), "adapter": str(adapter), "conversation": str(conversation)}
    for k in ("dir", "profile", "login"):
        if v := getattr(rec, k, None):
            run[k] = str(v)
    return run


def keep(book: dict[str, list[dict[str, Any]]], sid: str, run: dict[str, str]) -> dict[str, list[dict[str, Any]]]:
    """The book with `run` kept under `sid`: one whose `conversation` is the newest kept run's extends that run's
    `to` (a Resume that carries the conversation on) in place of a second entry; at most `LEFT_ENDED_RUNS`."""
    out = {k: list(v) for k, v in book.items()}
    runs = out.setdefault(sid, [])
    if runs and runs[-1].get("conversation") == run.get("conversation"):
        runs[-1] = {**runs[-1], **{k: v for k, v in run.items() if k != "from"}}
    else:
        runs.append(dict(run))
    out[sid] = runs[-LEFT_ENDED_RUNS:]
    return out


def trim(book: dict[str, list[dict[str, Any]]], now: float) -> dict[str, list[dict[str, Any]]]:
    """The book without a run whose `to` is past `LEFT_ENDED_KEEP`, or an odd one, and without an id left with none;
    at most `LEFT_ENDED_RUNS` runs an id."""
    out: dict[str, list[dict[str, Any]]] = {}
    for sid, runs in book.items():
        kept = [
            r
            for r in runs
            if _epoch(r.get("from")) is not None
            and (to := _epoch(r.get("to"))) is not None
            and now - to <= LEFT_ENDED_KEEP
        ]
        if kept:
            out[sid] = kept[-LEFT_ENDED_RUNS:]
    return out


def find(book: dict[str, list[dict[str, Any]]], sid: str, ended: int | None = None, run: str | None = None):
    """The kept run of `sid` that `ended` (the N-th newest, from 1) or `run` (its `from`) names, or None."""
    runs = book.get(sid) or []
    if run is not None:
        return next((r for r in reversed(runs) if r.get("from") == run), None)
    n = ended if ended is not None else 1
    return runs[-n] if 1 <= n <= len(runs) else None


def listed(book: dict[str, list[dict[str, Any]]], sid: str) -> list[dict[str, str]]:
    """The id's ended runs newest first, as the reply's `runs` carries them."""
    return [
        {"from": r.get("from", ""), "to": r.get("to", ""), "conversation": r.get("conversation", "")}
        for r in reversed(book.get(sid) or [])
    ]
