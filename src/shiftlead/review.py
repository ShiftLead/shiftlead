"""The Repo page's and `ao repo`'s words for a pull request's standing with a reader (design §4.5
screen 11), and the web address of a checkout's `origin` (§4.5a)."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from sessionorc.models import PERSON

# what a reader's reply came to, as the PR standing words it (§4.9c *What this replaces*, the first shape's "What is
# shown")
STANDING_WORDS = {"pass": "passed by", "merged": "merged by", "findings": "findings from"}


def standing(
    reads: dict[str, Any] | None, names: dict[str, str], age: Callable[[str], str]
) -> dict[int, dict[str, str]]:
    """Each open PR's standing with its readers (§4.5 screen 11, §4.9c *What this replaces*, the first shape's "What is
    shown", TD-704), by number,
    for the Repo page and `ao repo`: worded from the repo reading's `pr_orders.reads` (§4.4 *The PR's
    reads*), the value the stage chip reads too. One word per addressee, in the order the asks were sent, a
    seat by `names` (its record's name), else its id: `open`, *waiting on <name> · <age>*; `answered`, *passed
    by*, *findings from* or *merged by <name>* by its verdict, *reviewed by <name>* for none; `closed`,
    nothing. The person's entry reads *waiting on you · <age>* while open and *with you* once answered without
    `again` while no other entry is newer; otherwise nothing. `cls` is `wait` while the turn is the reader's,
    the author's or the person's (an open ask, findings, the person's), else `done`."""
    out: dict[int, dict[str, str]] = {}
    for pr, entries in (reads or {}).items():
        if not str(pr).isdigit() or not isinstance(entries, list):
            continue
        rows = sorted((x for x in entries if isinstance(x, dict)), key=lambda x: str(x.get("at") or ""))
        parts: list[tuple[str, bool]] = []
        for x in rows:
            to, at, state = str(x.get("to") or ""), str(x.get("at") or ""), x.get("state")
            if to == PERSON:
                if state == "open":
                    parts.append((f"waiting on you · {age(at)}", True))
                elif state == "answered" and not x.get("again") and all(str(y.get("at") or "") <= at for y in rows):
                    parts.append(("with you", True))
                continue
            name = names.get(to) or to
            if state == "open":
                parts.append((f"waiting on {name} · {age(at)}", True))
            elif state == "answered":
                v = x.get("verdict")
                word = f"{STANDING_WORDS[v]} {name}" if v in STANDING_WORDS else f"reviewed by {name}"
                parts.append((word, v == "findings"))
        if parts:
            cls = "wait" if any(w for _, w in parts) else "done"
            out[int(pr)] = {"word": " · ".join(w for w, _ in parts), "cls": cls}
    return out


_REMOTE = re.compile(
    r"^(?:https://(?:[^@/\s]+@)?|ssh://git@|git@)github\.com[:/](?P<slug>[^/\s]+/[^/\s]+?)(?:\.git)?/?$"
)


@lru_cache(maxsize=64)
def _github(directory: str) -> str:
    try:
        cp = subprocess.run(
            ["git", "-C", directory, "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    m = _REMOTE.match(cp.stdout.strip()) if cp.returncode == 0 else None
    return f"https://github.com/{m.group('slug')}" if m else ""


def repo_web(directory: str | None) -> str:
    """The web address of the checkout at `directory` — its `origin` on GitHub — or "" when that
    cannot be said; `pr_url`'s base, for a page that links PR numbers it learns later (TD-150)."""
    return _github(str(directory)) if directory else ""


def pr_url(directory: str | None, pr: int) -> str:
    """The web link of PR `pr` in the checkout at `directory` — its `origin` on GitHub — or "" when
    that cannot be said (no directory, no origin, another forge): the Inbox then draws `#<n>` bare
    (design §4.5a, TD-093). The remote is read once per directory."""
    base = _github(str(directory)) if directory else ""
    return f"{base}/pull/{int(pr)}" if base else ""
