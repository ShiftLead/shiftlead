"""The one reader of a timestamp (design §4.4 *One reader of a stamp*, TD-3426). Every instant a file, a record, a
forge, a tool or a person's command gives is read here, so odd input reads the same on every page and in every policy.
It imports nothing of ours, so any module may use it; `tests/test_instants.py` refuses a second parser in `src`.

A caller that needs another answer says so where it calls: `no_offset` for a stamp that names no zone, `must` where an
unreadable stamp is an error, and its own test of the text where a day alone is no time of day."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any, Literal

NoOffset = Literal["utc", "local", "unreadable"]


def instant(value: Any, *, no_offset: NoOffset = "utc") -> datetime | None:
    """`value` as an aware UTC time, or None where it is not one: an empty value, a number, words. Never raises.
    ISO 8601 text, a `datetime`, or a `date` (what YAML makes of an unquoted one), a day alone being its midnight.

    One that names no offset is read as UTC, as every stamp in the store is. `no_offset="local"` reads it in this
    host's clock (what a person typed, or a civil day); `"unreadable"` answers None for it (an instant another
    program must name in full)."""
    if isinstance(value, str):
        try:
            at = datetime.fromisoformat(value)
        except ValueError:
            return None
    elif isinstance(value, datetime):
        at = value
    elif isinstance(value, date):
        at = datetime.combine(value, time())
    else:
        return None
    try:
        if at.utcoffset() is None:
            if no_offset == "unreadable":
                return None
            if no_offset == "utc":
                return at.replace(tzinfo=UTC)
        return at.astimezone(UTC)  # a time with no offset is read in the host's clock
    except (OverflowError, OSError, ValueError):  # a year UTC cannot hold once the offset is taken off
        return None


def must(value: Any) -> datetime:
    """`instant`, where a stamp that cannot be read is an error: raises ValueError naming it."""
    at = instant(value)
    if at is None:
        raise ValueError(f"not an instant: {value!r}")
    return at
