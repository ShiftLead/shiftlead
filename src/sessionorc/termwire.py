"""What the two ends of a terminal over a node's link agree on (design §4.6 *The terminal to a machine node travels
over the node's link*): the bounds, and how each end reads what the other sent. Nothing here holds state."""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

WINDOW = 16 * 1024  # bytes of `b` on their way per terminal and direction, before the far end says `ack`
CUT = 4 * 1024  # bytes in one `b`, before base64
TEXT_MAX = 64 * 1024  # characters in one `t`
MOST = 8  # terminals a node keeps open at once
OPEN_WITHIN = 10.0  # seconds the home waits for a node's answer to `term_open`
QUEUED_T = 32  # messages a terminal may have queued before whoever feeds it waits
GRID_MOST = 1000  # the most a `grid` or a `size` may say
KINDS = ("page", "tty")
ENDINGS = ("left", "dead", "lost")


def pieces(data: bytes) -> list[str]:
    """`data` as the `b` values that carry it: cut at `CUT` bytes, each in base64."""
    return [base64.b64encode(data[i : i + CUT]).decode() for i in range(0, len(data), CUT)]


def piece(value: object) -> bytes | None:
    """A `b` value's bytes, or None for one that is not base64 of 1 to `CUT` bytes."""
    if not isinstance(value, str) or len(value) > 4 * ((CUT + 2) // 3):
        return None
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None
    return data if 0 < len(data) <= CUT else None


def count(value: object) -> int:
    """An `ack`'s count, 0 for anything that is not a whole number from 1."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def size(value: object) -> list[int] | None:
    """`[cols, rows]`, two whole numbers from 1 to `GRID_MOST`, or None."""
    if not isinstance(value, list) or len(value) != 2:
        return None
    if any(isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= GRID_MOST for n in value):
        return None
    return value


def bridge_text(value: object) -> str | None:
    """A node's `t` as the home passes it on (design §4.6 *What the home believes of a node*): one of the bridge's
    three messages, written anew from the fields read, or None to drop it."""
    if not isinstance(value, str) or len(value) > TEXT_MAX:
        return None
    try:
        got = json.loads(value)
    except ValueError:
        return None
    if not isinstance(got, dict):
        return None
    out: dict[str, Any]
    if isinstance(got.get("read_only"), bool):
        out = {"read_only": got["read_only"]}
    elif (grid := size(got.get("grid"))) is not None:
        out = {"grid": grid}
    elif isinstance(got.get("jumped"), bool):
        out = {"jumped": got["jumped"]}
        for key in ("row", "cursor"):
            if isinstance(n := got.get(key), int) and not isinstance(n, bool):
                out[key] = n
    else:
        return None
    return json.dumps(out)


def close_reason(why: str) -> str:
    """`why` cut to the 123 bytes a websocket's close carries, never through a character."""
    return why.encode()[:123].decode(errors="ignore")
