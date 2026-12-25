"""What a card's page reads beside the card (design §4.5 screen 12 *The ticket card's page*, TD-3495): each design
question's synopsis, its own words read at the commit the home's reading names — the open pull request's head, else
`origin/<default>`'s — never at the branch, so the page says what the question is about."""

from __future__ import annotations

import functools
import re
import subprocess
from collections.abc import Mapping
from typing import Any

from markupsafe import Markup

from sessionorc.synopsis import DIR
from shiftlead.ui.queue import acted_on
from shiftlead.ui.render import render

SHA = re.compile(r"[0-9a-f]{7,64}")
_PATH = re.compile(re.escape(DIR) + r"/[\w-]+\.md")
_HEADING = re.compile(r"^## +(.*?)\s*$", re.M)
TIMEOUT = 5.0


@functools.lru_cache(maxsize=256)
def _show(root: str, sha: str, path: str) -> str:
    """The file at a commit, which never changes; a failed read raises, so it is not kept."""
    cp = subprocess.run(
        ["git", "show", f"{sha}:{path}"], cwd=root, capture_output=True, text=True, timeout=TIMEOUT, check=True
    )
    return cp.stdout


def sections(src: Mapping[str, Any]) -> list[tuple[str, str]]:
    """An item's `synopsis_src` (`ui.queue.design_link`) read: the file's `## ` sections, each `(heading, markdown)`,
    its title left out. Empty where the commit or the file cannot be read, or holds no section."""
    root, sha, path = str(src.get("root") or ""), str(src.get("sha") or ""), str(src.get("path") or "")
    if not root or not SHA.fullmatch(sha) or not _PATH.fullmatch(path):
        return []
    try:
        text = _show(root, sha, path)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return []
    parts = _HEADING.split(text.replace("\r\n", "\n"))
    return [(h, body.strip()) for h, body in zip(parts[1::2], parts[2::2], strict=False)]


def synopsis(src: Mapping[str, Any]) -> dict[str, Any] | None:
    """`{sections: [(heading, html)], pr, pr_url}` of `sections`, each body through the closed markdown subset, which
    escapes everything it does not draw. None where `sections` reads none."""
    drawn = [(h, Markup(render(body))) for h, body in sections(src)]
    return {"sections": drawn, "pr": src.get("pr"), "pr_url": str(src.get("pr_url") or "")} if drawn else None


def synopses(card: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """`{item id: synopsis}` for each question on `card` about a design, one answered and still landing among them
    (`acted_on`), as the ticket draws it. Run off the event loop: it reads git."""
    wants = (card or {}).get("wants") or {}
    out: dict[str, dict[str, Any]] = {}
    drawn = [m for sec in ("decide", "do", "with_you", "answered") for m in wants.get(sec) or ()]
    for m in [*drawn, *acted_on(wants)]:
        if isinstance(src := m.get("synopsis_src"), Mapping) and (got := synopsis(src)):
            out[str(m.get("id") or "")] = got
    return out
