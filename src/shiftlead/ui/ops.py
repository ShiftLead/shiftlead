"""A press's operation on the rows a page draws (design §4.4 *A press is an operation*, §4.5 screen 12 *A press is
never left stranded*; TD-3193).

The home holds a failed operation of a page's press; the rows build reads them (the `ops` RPC, `failed`) and lays each
over its item's row as `op_err`, so the row's error line is the home's, there after a load and in every tab. Each
row carries its **signature** (`sig`), made here from its data in the part that is the same for every reader — never
by the page — which the page sends back with a press as `was`; the home keeps it unread. A row whose signature is no
longer `was` keeps the line, which then says *It now reads as above* (and *press again to answer it* where the row
still draws an answer): the comparison is made at each build, with no latch."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sessionorc import queue as queue_mod
from sessionorc import reading as reading_mod
from sessionorc.models import entry_open

from .queue import started_on

# what a board row's and a ledger row's signature reads: its question, its state, its answers — for an entry, the
# board line that covers it (`answered`) too
BOARD_SIG = ("text", "kind", "answers", "decided", "default")
LEDGER_SIG = ("title", "ask", "answers", "default", "held", "answered", "lift_item", "open_work", "then_yours")
# …and a mail row's, the person's view of the entry (TD-3242): what it says, whether it is still open, its answers
MAIL_SIG = ("kind", "text", "closed_reason", "answers", "default", "orphaned")


def _timeless(v: Any) -> Any:
    """`v` without what is derived from the time of the build (an `age`, a `replied_age`: *30 s*, then *1 min*), so a
    row unchanged signs the same at every build."""
    if isinstance(v, Mapping):
        return {k: _timeless(x) for k, x in v.items() if not (k == "age" or str(k).endswith("_age"))}
    if isinstance(v, list | tuple):
        return [_timeless(x) for x in v]
    return v


def sig(row: Mapping[str, Any]) -> str:
    """A row's signature: 40 hex characters, under the home's 64. What a build derives from its time (an age) is left
    out, so the signature moves only when the row does."""
    kind = row.get("row")
    keys = BOARD_SIG if kind == "board" else LEDGER_SIG if kind == "ledger" else MAIL_SIG
    blob = json.dumps({k: _timeless(row.get(k)) for k in keys}, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode(), usedforsecurity=False).hexdigest()


def board_target(row: Mapping[str, Any]) -> tuple[str, str] | None:
    """`(root, target)` of a board row as an operation names it (`board:<key>` on the repo's root)."""
    key = str(row.get("key") or "")  # the row's id, `board:<8 hex>` (§4.4 *A board line's id*), the press's key
    return (_root(row.get("root")), key if key.startswith("board:") else f"board:{key}") if key else None


def ledger_target(row: Mapping[str, Any]) -> tuple[str, str] | None:
    name, tid = str(row.get("name") or ""), str(row.get("id") or "")
    return (_root(row.get("root")), f"ledger:{queue_mod.qid(name, tid)}") if name and tid else None


def _root(r: Any) -> str:
    """`r` as a resolved path, once per reading (TD-3372): a build lays every row, and its rows name a few roots."""
    if not r:
        return ""
    return reading_mod.once(("ops.root", str(r)), lambda: _resolved(r))


def _resolved(r: Any) -> str:
    try:
        return str(Path(str(r)).expanduser().resolve())
    except OSError:
        return str(r)


def answers_drawn(row: Mapping[str, Any]) -> bool:
    """Whether the row draws an answer for its reader now: its answers, a Go with it, a Lift the hold."""
    if row.get("applying") or row.get("then_yours"):
        return False
    if row.get("row") == "board":
        return not row.get("decided")
    if row.get("row") not in ("ledger",):  # a mail row: an open question draws its answers
        return entry_open(row)
    return bool(row.get("answers") or row.get("lift_item")) or not row.get("answered")


def line(err: Mapping[str, Any]) -> str:
    """The error line's words, as the page's `AO.pressErrLine` writes them: the home's words with a capital and a
    stop, *Nothing was sent.* where nothing may have been written, and the *It now reads as above* close."""
    w = str(err.get("words") or "").strip()
    s = (w[:1].upper() + w[1:]) if w else ""
    parts = [s if s.endswith((".", "?", "!")) else f"{s}."]
    if not err.get("sent"):
        parts.append("Nothing was sent.")
    if err.get("changed"):
        parts.append(
            "It now reads as above; press again to answer it." if err.get("answers") else "It now reads as above."
        )
    return " ".join(p for p in parts if p)


NOT = {
    "decide": "not decided",
    "reply": "not replied",
    "done": "not checked off",
    "snooze": "not snoozed",
    "due": "not moved",
    "lift": "hold not lifted",
    "back to design": "not sent back to design",
    "add": "not put on the board",  # Put on the board, on its mail row (TD-3242)
}


def op_err(op: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    """The row's error line from a failed operation: the words a refusal on the page has (*not decided: …*), whether
    anything may have been sent, who pressed, and whether the row reads otherwise than when it was pressed."""
    words = str(op.get("words") or "")
    if row.get("row") == "ledger" and words == "done":
        words = "done-road"
    head = {"done-road": "not done"}.get(words) or NOT.get(words) or f"not {words}"
    if words == "add" and row.get("board_moved"):  # **Make it an entry** (§4.4b)
        head = "not made an entry"
    was = str(op.get("was") or "")
    s = sig(row)
    out = {
        "op": str(op.get("id") or ""),
        "words": f"{head}: {op.get('error') or 'it failed'}",
        "sent": bool(op.get("sent")),
        "actor": str(op.get("actor") or ""),
        "changed": bool(was) and was != s,
        "answers": answers_drawn(row),
    }
    out["line"] = line(out)
    return out


def told(op: Mapping[str, Any]) -> dict[str, Any]:
    """An operation as a page is told it: a start's carries `starting`, `{name, team, repo, entry}`, by which the
    page draws its line in the team's group and on the entry's Queue card (§4.4 *A start under way is drawn on every
    page*, TD-3523)."""
    about = op.get("about")
    if op.get("kind") != "create" or not isinstance(about, Mapping):
        return dict(op)
    name = str(about.get("name") or "")
    repo = Path(str(about.get("repo") or "")).name
    ref = started_on(name, about.get("lane") or ())
    entry = queue_mod.qid(repo, ref) if repo and ref else ""
    starting = {"name": name or "a session", "team": str(about.get("team") or ""), "repo": repo, "entry": entry}
    return {**op, "starting": starting}


def lay(rows: Iterable[dict[str, Any]], ops: Iterable[Mapping[str, Any]]) -> None:
    """Each row's `sig`, and each failed operation's line over its item's row (`op_err`), in place; the newest
    failure on a target is the one drawn. A row with no failure has `op_err` None."""
    failed: dict[tuple[str, str], Mapping[str, Any]] = {}
    for op in sorted((o for o in ops if isinstance(o, Mapping)), key=lambda o: str(o.get("ended") or "")):
        if op.get("state") != "failed":
            continue
        for t in [op.get("target"), *(op.get("also") or ())]:
            failed[(_root(op.get("root")), str(t or ""))] = op
    for row in rows:
        if not isinstance(row, dict) or row.get("row") not in ("board", "ledger"):
            continue
        row["sig"] = sig(row)
        at = board_target(row) if row["row"] == "board" else ledger_target(row)
        op = failed.get(at) if at else None
        row["op_err"] = op_err(op, row) if op is not None else None


def lay_mail(rows: Iterable[dict[str, Any]], ops: Iterable[Mapping[str, Any]]) -> None:
    """A mail row's `sig`, and the line of a failed operation on its entry (`mail:<entry id>`: Put on the board, an
    orphaned question's answer — §4.4 *A press is an operation*, TD-3242) laid over it as `op_err`, in place, the
    newest on the entry drawn; an entry id is the person inbox's own, so the operation's repo is not compared. A mail
    entry or a trail row: a row of a reading of its own (`row` set) is never one."""
    failed: dict[str, Mapping[str, Any]] = {}
    for op in sorted((o for o in ops if isinstance(o, Mapping)), key=lambda o: str(o.get("ended") or "")):
        t = str(op.get("target") or "")
        if op.get("state") == "failed" and t.startswith("mail:"):
            failed[t[len("mail:") :]] = op
    for row in rows:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        row["sig"] = sig({**row, "row": None})
        op = failed.get(str(row["id"]))
        row["op_err"] = op_err(op, {**row, "row": None}) if op is not None else None


def ledger_rows(lf: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every row of a `ledger_for_you` reading, in its groups."""
    return [r for g in lf.get("groups") or () if isinstance(g, Mapping) for r in g.get("rows") or ()]
