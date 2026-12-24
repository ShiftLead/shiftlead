"""The words for a tool that needs the person's OK before it runs unattended (design §4.2b *The page*, *what it lacks
for unattended work*; §4.3 *Unattended work needs a usage reading and a limit*; TD-3522): the line `ao tools` prints
under a tool's heading, and what `ao tools allow` says."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from sessionorc import adapters

# what going without each set of lacks costs
_COSTS = {
    ("usage",): "ShiftLead cannot read its usage, so nothing pauses it before its limit",
    ("usage", "limited"): (
        "ShiftLead cannot read its usage or tell when it has met its limit, so nothing pauses it and a session "
        "that has run out looks idle"
    ),
    ("limited",): "ShiftLead cannot tell when it has met its limit, so a session that has run out looks idle",
}


def _lacked(said: Mapping[str, Any], keys: Any) -> list[str]:
    return [k for k in adapters.UNATTENDED_NEEDS if k in keys]


def missing(said: Mapping[str, Any]) -> list[str]:
    """Everything a tool lacks on any host, of its `unattended: {lacks, ok}`."""
    return _lacked(said, [k for k, at in (said.get("lacks") or {}).items() if at])


def not_allowed(said: Mapping[str, Any]) -> list[str]:
    ok = said.get("ok") or {}
    return [k for k in missing(said) if k not in ok]


def nodes_only(said: Mapping[str, Any], keys: list[str], home: str) -> list[str]:
    """The hosts that lack what `keys` names, where the home's own adapter lacks none of it; else empty."""
    lacks = said.get("lacks") or {}
    at = [h for k in keys for h in lacks.get(k) or ()]
    return [] if home in at else list(dict.fromkeys(at))


def day(word: str) -> str:
    try:
        d = date.fromisoformat(word)
    except ValueError:
        return word
    return f"{d.day} {d:%b}"


def line(said: Mapping[str, Any] | None, home: str, tool: str) -> str:
    """The Tools page's line for a tool, "" for one that lacks nothing."""
    if not said or not (lacked := missing(said)):
        return ""
    want = not_allowed(said)
    keys = want or lacked
    at = nodes_only(said, keys, home)
    where = f" on {' and '.join(at)}" if at else ""
    if want:
        return f"Not run unattended{where}: {_COSTS[tuple(keys)]} · `ao tools allow {tool}`"
    ok = said.get("ok") or {}
    without = (
        "a usage reading"
        if lacked == ["usage"]
        else "a limit ShiftLead can read"
        if lacked == ["limited"]
        else "a usage reading or a limit ShiftLead can read"
    )
    when = day(max(str(ok[k]) for k in lacked))
    return f"Runs unattended{where} without {without} · you allowed it {when} · `ao tools disallow {tool}`"


def allowed_words(said: Mapping[str, Any], home: str, tool: str) -> str:
    """What `ao tools allow` prints: what is missing, on which hosts where the home's own adapter does not lack it,
    and what that costs."""
    lacked = missing(said)
    at = nodes_only(said, lacked, home)
    where = f" on {' and '.join(at)}" if at else ""
    return (
        f"{adapters.tool_label(tool)} may now run unattended{where}. Missing: {' and '.join(lacked)}. "
        f"{_COSTS[tuple(lacked)]}."
    )


def status_line(rec: Mapping[str, Any], ok: Mapping[str, Mapping[str, Any]]) -> str:
    """`ao status`'s line under an unattended record that is not closed and whose tool needs the person's OK (§4.7),
    "" under any other."""
    tool = str(rec.get("adapter") or "")
    if not rec.get("unattended") or rec.get("state") == "closed":
        return ""
    if not adapters.unallowed(tool, rec.get("tool_lacks") or (), {"unattended_ok": ok}):
        return ""
    return f"{adapters.tool_label(tool)} needs your OK to run unattended: `ao tools allow {tool}`"
