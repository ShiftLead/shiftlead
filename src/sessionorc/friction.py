"""The lines sessions write of what misled them (design §4.7 *What misled a session, in its own words*,
TD-4123): the word the host's `said` read asks an adapter for, what makes a line, and the reading's bounds.
The host and the command both read a line through here, so what one gives the other takes."""

from __future__ import annotations

import json
from typing import Any

WORD = "FRICTION:"  # the form's opening: the host's own, which no caller sends or changes
LEAD = " \t>-*`"  # what may stand before it
LINE_CHARS = 2000
REPLY_BYTES = 4 * 1024 * 1024  # what the reply's lines may take, as JSON, shared by the hosts asked


def opening(line: str) -> str | None:
    """`line` from its `FRICTION:` on, or None where it does not open with it after the leading marks."""
    rest = line.lstrip(LEAD)
    return rest.rstrip() if rest.startswith(WORD) else None


def bounded(lines: list[dict[str, Any]], budget: int) -> tuple[list[dict[str, Any]], int]:
    """The newest of `lines` (oldest first) that fit `budget` bytes as sent, and how many were left out."""
    used = 0
    for i in range(len(lines) - 1, -1, -1):
        used += len(json.dumps(lines[i])) + 2
        if used > budget:
            return lines[i + 1 :], i + 1
    return lines, 0
