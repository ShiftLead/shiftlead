"""The **Notes** page's six sections (design §4.5d *Notes*, TD-3903): what needs nobody, made from the Inbox's rows
(`inbox.inbox_sections`), the one source, as Alerts and Also for you are (`needs`). Nothing here is counted, snoozed or
held for Undo."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from sessionorc.models import SYSTEM, entry_open

from .needs import NOTES

# `(name, heading)` in the page's order; the last two are shut until the person opens them
SECTIONS = (
    ("sessions", "From your sessions"),
    ("answered", "Answered for you"),
    ("waiting", "Waiting on a session"),
    ("boards", "From the boards"),
    ("system", "From shiftlead itself"),
    ("settled", "Settled"),
)
SHUT = ("system", "settled")
DISMISS_ALL = ("sessions", "answered", "system", "settled")  # the heads the Inbox had **Dismiss all** on
TOP = 10  # each section sends its newest ten, then *+n more*
# what a session's question closed with that is news from it: an outcome it reported itself
REPORTED = ("done", "dropped", "blocked")


def _outcome(e: Mapping[str, Any]) -> Mapping[str, Any]:
    o = e.get("outcome")
    return o if isinstance(o, Mapping) else {}


def carries_outcome(e: Mapping[str, Any]) -> bool:
    """A closed question under which its asker's outcome is drawn: `done`, `dropped`, or a `blocked` the person has
    replied to (§4.5d *What came of an answer*). An `asker_gone`, `dismissed` or `asked_again` one is Settled's."""
    o = _outcome(e)
    return bool(o.get("state") in REPORTED and (o.get("state") != "blocked" or o.get("replied")))


def section_of(section: str, e: Mapping[str, Any]) -> str:
    """The Notes section of a row of the Inbox's `section`, "" for a row that is none of Notes' (it is on a card, in
    *Alerts* or *Also for you*, or a promote line's)."""
    if e.get("home") != NOTES or e.get("row") == "promote" or section == "snoozed":
        return ""
    if section == "answered":
        return "answered"
    if section == "waiting":
        return "waiting"
    if e.get("row") == "board":
        return "boards"
    if e.get("row") == "trail":
        return "settled"
    if e.get("row"):
        return "waiting"  # a state row that needs nobody: stuck work at *waiting*
    if str(e.get("from") or "") == SYSTEM:
        return "system"
    if e.get("kind") in ("ask", "steer") and not entry_open(dict(e)):
        return "sessions" if carries_outcome(e) else "settled"
    return "sessions"


def when(e: Mapping[str, Any]) -> str:
    """A row's time: a question that carries its outcome is timed by the outcome, not by the question."""
    if carries_outcome(e) and e.get("kind") in ("ask", "steer"):
        return str(_outcome(e).get("at") or e.get("at") or "")
    return str(e.get("at") or e.get("closed_at") or "")


def sections(got: Mapping[str, Any], standing: Collection[str] = ()) -> dict[str, list[dict[str, Any]]]:
    """The six sections' rows from `inbox_sections`' answer, each newest first but *Waiting on a session*, oldest
    first as the Inbox drew it. Each row is a copy with what the page draws by: `isec` (the Inbox section, which its
    find reads by), `when`, `carries` and `dismiss_ids` (`standing`: the ids the person inbox holds)."""
    out: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in SECTIONS}
    for section, rows in got.items():
        if not isinstance(rows, list):
            continue
        for e in rows:
            if isinstance(e, Mapping) and (name := section_of(section, e)):
                carried = carries_outcome(e) and e.get("kind") in ("ask", "steer")
                ids = dismiss_ids(e, standing)
                out[name].append({**e, "isec": section, "when": when(e), "carries": carried, "dismiss_ids": ids})
    for name, rows in out.items():
        if name != "waiting":
            rows.sort(key=when, reverse=True)
    return out


def dismiss_ids(e: Mapping[str, Any], standing: Collection[str]) -> list[str]:
    """The ids one **Dismiss** takes: the row's, and for a question the note that reported its outcome, while that
    note still stands (`standing`, the person inbox's ids) — so it does not come back as a row."""
    ids = [str(e.get("id") or "")]
    if carries_outcome(e) and (by := str(_outcome(e).get("by") or "")) in standing:
        ids.append(by)
    return ids


def new_stamps(got: Mapping[str, list[dict[str, Any]]]) -> list[str]:
    """The times the Queue's link counts as *new* (§4.5d *New*): the first section's, a closed question by its
    outcome's time and never a replied `blocked` one or its note, and in the second a session's answers alone, never
    what the person's own rules allowed. The director's and the home's sections are not counted."""
    first = [
        when(e)
        for e in got.get("sessions") or ()
        if _outcome(e).get("state") != "blocked" and not e.get("report_replied")
    ]
    second = [
        when(e) for e in got.get("answered") or () if str((e.get("answered") or {}).get("answerer") or "") != "rules"
    ]
    return [t for t in (*first, *second) if t]
