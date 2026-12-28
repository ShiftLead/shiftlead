"""An audit a repo adds of its own to a built-in flow (design §4.9c *A repo adds an audit of its own to a built-in
flow*, TD-4124): what its block may hold, and its brief, a Markdown file of the repo. `flow3.lay` lays it beside the
flow's own audits; the readers of a repo's `flows:` fetch its brief with the settings, and a launch reads it from the
team's checkout."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from sessionorc import briefs


def paths_problem(name: str) -> str | None:
    """Why `brief: name`, no standard brief, cannot be a file of the repo, or None."""
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts:
        return f"`brief: {name}` is absolute or leaves the repo"
    if path.suffix != ".md" or str(path) != name or "\0" in name:
        return f"`brief: {name}` is no standard brief and no path of a Markdown file in the repo"
    return None


def brief_problem(name: str, texts: Mapping[str, str | None]) -> str | None:
    """Why an added audit's `brief:`, a path, cannot serve it, `texts` the files read with the settings, or None."""
    if why := paths_problem(name):
        return why
    text = texts.get(name)
    if text is None:
        return f"`brief: {name}` is not a file of the repo that reads as text"
    return None if briefs.body_of(text).strip() else f"`brief: {name}` has no text to tell a session"


def wanted(flows: Any) -> list[str]:
    """The brief files a repo's `flows:` names for the audits it adds, each once, for its reader to fetch."""
    out: list[str] = []
    for block in flows.values() if isinstance(flows, Mapping) else ():
        audits = block.get("audits") if isinstance(block, Mapping) else None
        for keys in audits.values() if isinstance(audits, Mapping) else ():
            name = keys.get("brief") if isinstance(keys, Mapping) and "name" in keys else None
            if isinstance(name, str) and name not in briefs.STANDARD and paths_problem(name) is None:
                out.append(name)
    return list(dict.fromkeys(out))


def read_checkout(root: Path | str, name: str) -> str | None:
    """The file `name` of the checkout at `root` as it stands, or None: not there, a link, or not text. A link is
    refused because git, which reads the same path at origin's default branch, holds its target's name and no text."""
    try:
        base = Path(root).expanduser().resolve()
        path = base / name
        if path.resolve() != path or not path.is_file():
            return None
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def audit(
    keys: Mapping[str, Any],
    key: str,
    name_key: str,
    taken: Collection[str],
    audit_keys: tuple[str, ...],
    here: str,
    bad: list[str],
) -> dict[str, Any] | None:
    """The audit a block that writes `name:` adds, its keys in `audit_keys`' order (`name` first), or None where its
    name cannot stand. `key` is the block's own key, `name_key` the key of its `name:`, `taken` the keys of the flow's
    stages and audits, `here` the path to the block; each problem goes to `bad`. The flow's check judges the rest."""
    name = keys["name"]
    if not isinstance(name, str) or not name.strip():
        bad.append(f"{here}.name: is no name")
        return None
    if name_key != key:
        bad.append(f"{here}.name: `{name}` is the key `{name_key}`, not the block's `{key}`")
        return None
    if key in taken:
        bad.append(f"{here}.name: the flow has `{key}` already; to set a key of it, leave `name:` out")
        return None
    may = tuple(k for k in audit_keys if k != "also")
    for k in keys:
        if k not in may:
            bad.append(f"{here}.{k}: may not be set; an audit a repo adds has {', '.join(may)}")
        elif keys[k] is None:
            bad.append(f"{here}.{k}: has nothing under it")
    return {k: keys[k] for k in may if keys.get(k) is not None}
