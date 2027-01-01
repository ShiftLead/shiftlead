"""Which open pull request's branch names which entry (design §4.9e *Work in flight*, TD-2051): the one match, read by
the stage pass's offer, the seat for pull requests nobody holds (`shiftlead.stage_work`) and the red pull request's wait
(`workorders.entry_wait`, §4.4 *A pull request whose entry waits is no work order*, TD-3762), so the three never differ.
Pure: it reads a pull request's row as `sessionorc.reports` keeps it.

The match is the **branch name** holding the entry's id as a whole token, whatever its case; the title is not read."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sessionorc import entryid, reports


def branch_ids(branch: object, prefixes: Sequence[str] = entryid.PREFIXES, held: Iterable[str] = ()) -> frozenset[str]:
    """The entry ids a branch name holds as whole tokens: `td2051-acts` and `TD-2051/acts` hold TD-2051, `td-205-1`
    holds TD-205 alone, and `xtd2051` and `td2051b` hold none."""
    if not isinstance(branch, str):
        return frozenset()
    held = tuple(held)
    return frozenset(x for t in entryid.branch_ids(branch, prefixes) if (x := entryid.held_as(t, held)))


def filing_read(row: Mapping[str, Any]) -> bool | None:
    """Whether the row is a filing pull request's, as read at its current head; None where it was not read there."""
    head = row.get("head")
    if not head or row.get("filing_head") != head or not isinstance(row.get("filing"), bool):
        return None
    return row["filing"]


def may_be_work(row: Mapping[str, Any]) -> bool:
    """Whether an open pull request's row may be some entry's work at all: not a fork's, a sync's, the gate sweep's,
    or a filing pull request's as read at its head. Another login's may be: its entry waits for it (§4.9e)."""
    return (
        isinstance(row.get("number"), int)
        and row.get("state") == "open"
        and not row.get("fork")
        and not row.get("sync")
        and not reports.gate_head(row.get("branch"))  # the sweep's own: its files are never read for `filing`
        and filing_read(row) is not True
    )
