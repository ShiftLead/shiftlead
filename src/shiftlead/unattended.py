"""The words for a tool that needs the person's OK before it runs unattended (design §4.2b *The page*, *what it lacks
for unattended work*; §4.3 *Unattended work needs a usage reading and a limit*; TD-3522): the line `ao tools` and the
Tools page draw under a tool's heading, what `ao tools allow` says, and a card's **needs your OK** line."""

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


def _page(said: Mapping[str, Any], home: str) -> tuple[str, bool, list[str]]:
    """A tool's line's words, whether something it lacks is not allowed, and the hosts it names where the home's own
    adapter lacks none of it; `said` lacks something."""
    lacked = missing(said)
    want = not_allowed(said)
    at = nodes_only(said, want or lacked, home)
    where = f" on {' and '.join(at)}" if at else ""
    if want:
        return f"Not run unattended{where}: {_COSTS[tuple(want)]}", True, at
    ok = said.get("ok") or {}
    without = (
        "a usage reading"
        if lacked == ["usage"]
        else "a limit ShiftLead can read"
        if lacked == ["limited"]
        else "a usage reading or a limit ShiftLead can read"
    )
    when = day(max(str(ok[k]) for k in lacked))
    return f"Runs unattended{where} without {without} · you allowed it {when}", False, at


def line(said: Mapping[str, Any] | None, home: str, tool: str) -> str:
    """`ao tools`' line for a tool, "" for one that lacks nothing."""
    if not said or not missing(said):
        return ""
    words, wanted, _ = _page(said, home)
    return f"{words} · `ao tools {'allow' if wanted else 'disallow'} {tool}`"


def page_line(said: Mapping[str, Any] | None, home: str) -> dict[str, Any] | None:
    """The Tools page's line for a tool (§4.5a **Allow**, **Withdraw**), None for one that lacks nothing: its words,
    `wanted` while something is not allowed (the press is then **Allow**, else **Withdraw**), `lacks` what **Allow**
    sends, all the tool lacks, and `hover` where only a node lacks it."""
    if not said or not (lacked := missing(said)):
        return None
    words, wanted, at = _page(said, home)
    hover = f"updating ShiftLead on {' and '.join(at)} may end the need" if at else ""
    return {"text": words, "wanted": wanted, "lacks": lacked, "hover": hover}


def card_line(rec: Mapping[str, Any]) -> dict[str, str] | None:
    """The card's and the Focus header's **needs your OK** line (§4.5a), None where the record's view says nothing is
    wanted: the same words as `ao status`, without the verb, and what follows on hover."""
    if not rec.get("needs_ok"):
        return None
    label = adapters.tool_label(str(rec.get("adapter") or ""))
    text = f"{label} needs your OK to run unattended"
    after = "a session still running is left alone, and none is started or restarted until you press Allow on Tools"
    return {"text": text, "full": f"{text}: {after} (design §4.3)"}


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


def status_line(rec: Mapping[str, Any]) -> str:
    """`ao status`'s line under a record whose view says its tool needs the person's OK (`needs_ok`, §4.7), "" under
    any other."""
    tool = str(rec.get("adapter") or "")
    if not rec.get("needs_ok"):
        return ""
    return f"{adapters.tool_label(tool)} needs your OK to run unattended: `ao tools allow {tool}`"
