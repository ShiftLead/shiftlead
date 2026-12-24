"""The home's reading of its own install (design §6 *The live copy is read as installed*, TD-3344, TD-3346): whether
the venv this host agent runs from still holds what `ao service install` put there, the line that puts it back, and
the worktrees whose `.pdm-python` names that venv.

Everything here is read against the install record, `<home>/installed.json` (`sessionbin.record`), never against the
agent's own build record: an editable install has none, and it is the one that must be told."""

from __future__ import annotations

import json
import os
import shlex
import sysconfig
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from sessionorc import gitinfo, promote, sessionbin

AS_BUILT, NOT_AS_BUILT = "as built", "not as built"
PACKAGES = ("shiftlead", "sessionorc")  # what the build installs in `purelib`
DIST = "shiftlead"
BY_HAND = "the pair by hand (docs/promote.md)"
GIT_STEP = 10.0


def named() -> dict[str, Any] | None:
    """The install record where it names this agent's own prefix, else None: a dev run, a scratch home's agent and a
    home no `ao service install` has recorded read nothing."""
    rec = sessionbin.record()
    return rec if rec and rec.get("prefix") == sessionbin._prefix() else None


def purelib() -> Path:
    return Path(sysconfig.get_path("purelib"))


def _where(url: str) -> str:
    """A `file://` url's path, any other as it is."""
    parts = urlsplit(url)
    return unquote(parts.path) if parts.scheme == "file" else url


def reading(lib: Path) -> dict[str, Any]:
    """`{state, why, url}` of the install in `lib`. Raises OSError or ValueError where it cannot be read."""
    try:
        names = set(os.listdir(lib))
    except FileNotFoundError:
        names = set()  # the packages went with it
    for name in sorted(names):
        if not (name.startswith(f"{DIST}-") and name.endswith(".dist-info")):
            continue
        try:
            doc = json.loads((lib / name / "direct_url.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue  # installed from an index, or uninstalled since the listing
        info = doc.get("dir_info") if isinstance(doc, dict) else None
        if isinstance(info, dict) and info.get("editable") is True:
            url = str(doc.get("url") or "")
            return {"state": NOT_AS_BUILT, "why": f"an editable install of {_where(url)}", "url": url}
    for pkg in PACKAGES:
        if pkg not in names or not (lib / pkg).is_dir():
            return {"state": NOT_AS_BUILT, "why": f"{pkg} is gone from the live venv", "url": None}
    return {"state": AS_BUILT, "why": None, "url": None}


def _words(r: dict[str, Any] | None) -> tuple[Any, Any] | None:
    return (r.get("why"), r.get("url")) if r else None


def settle(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    """`host.install` once `new` is read: *as built* stands at once; *not as built* is `pending` until the next reading
    says it in the same words, since a promote's own `pip` passes through it."""
    old = old or {"state": None, "why": None, "url": None, "pending": None}
    if new["state"] == AS_BUILT:
        return {**new, "pending": None}
    if old["state"] == NOT_AS_BUILT and _words(old) == _words(new):
        return {**old, "pending": None}
    if _words(old["pending"]) == _words(new):
        return {**new, "pending": None}
    return {**old, "pending": {"why": new["why"], "url": new["url"]}}


def in_flight(roots: list[str]) -> bool:
    """Whether any registered repo's promote or rollback is in flight, by its intent file."""
    return any(promote.inflight(Path(r).name) for r in roots)


def worktrees(root: str | Path) -> list[str] | None:
    """Every worktree of the checkout, the main one first; None when git cannot say."""
    out = gitinfo._git(root, "worktree", "list", "--porcelain", timeout=GIT_STEP)
    if out is None:
        return None
    return [ln[len("worktree ") :] for ln in out.splitlines() if ln.startswith("worktree ")]


def _root_of(source: Any, roots: list[str]) -> str | None:
    """The registered checkout that is, or holds as a worktree, the record's `source`; a repo's own promote tree is its
    worktree even after git has dropped the entry."""
    if not isinstance(source, str) or not source:
        return None
    want = os.path.realpath(source)
    for root in roots:
        own = (root, str(promote.repo_dir(Path(root).name) / "tree"))
        if want in map(os.path.realpath, own) or want in map(os.path.realpath, worktrees(root) or ()):
            return root
    return None


def _head(tree: Path) -> str | None:
    if not (tree / ".git").exists():  # git would answer for a repo above it
        return None
    return (gitinfo._git(tree, "rev-parse", "HEAD", timeout=GIT_STEP) or "").strip() or None


def restore(rec: dict[str, Any], roots: list[str]) -> str:
    """The line that puts back the commit the record names (§6 *The restore line*), with absolute paths: from the
    repo's promote tree where it stands at that commit, else from the tree remade there."""
    commit, root = str(rec.get("commit") or ""), _root_of(rec.get("source"), roots)
    if root is None or not commit:
        return f"{BY_HAND}, at {commit[:7] or 'the last promoted commit'}"
    tree, q = promote.repo_dir(Path(root).name) / "tree", shlex.quote
    venv = Path(str(rec["prefix"])) / "bin"
    pair = f"{q(str(venv / 'pip'))} install --upgrade {q(f'{tree}[ui]')} && {q(str(venv / 'ao'))} service install"
    if _head(tree) == commit:
        return pair
    git = f"git -C {q(root)} worktree"
    return f"{git} remove --force {q(str(tree))}; {git} add --detach {q(str(tree))} {commit} && {pair}"


def read(old: dict[str, Any] | None, roots: list[str]) -> tuple[dict[str, Any] | None, bool]:
    """One reading, in a thread: `(host.install, taken)`. None where the record does not name this agent. Not taken
    while a promote or rollback is in flight, before it or by its end: `old` stands. Raises as `reading` does."""
    rec = named()
    if rec is None:
        return None, True
    if in_flight(roots):
        return old, False
    got = settle(old, reading(purelib()))
    got.pop("restore", None)
    if got["state"] == NOT_AS_BUILT:
        got["restore"] = restore(rec, roots)  # the tree moves under a state that stands: read each time
    if in_flight(roots):
        return old, False
    return got, True


def broken(install: Any) -> bool:
    return isinstance(install, dict) and install.get("state") == NOT_AS_BUILT


def cure(install: dict[str, Any]) -> str:
    """The restore line as it is printed: a command in backticks, the pair by hand in words."""
    line = str(install.get("restore") or BY_HAND)
    return line if line.startswith(BY_HAND) else f"`{line}`"


def line(install: dict[str, Any]) -> str:
    """What `ao promote status` and the person's note say of an install that is not as built."""
    return f"the live copy is not as built: {install.get('why')} — put it back: {cure(install)}"


def pdm_live(root: str | Path) -> list[str] | None:
    """The checkout's worktrees, the main one included, whose `.pdm-python` names an interpreter in this agent's own
    venv (§4.7 **repos**); None where the install is not read, or git cannot list them. Only the path's directory is
    resolved: a venv's interpreter is itself a link out of the venv."""
    if named() is None or (trees := worktrees(root)) is None:
        return None
    live, out = os.path.realpath(os.path.join(sessionbin._prefix(), "bin")), []
    for wt in trees:
        try:
            said = (Path(wt) / ".pdm-python").read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            continue
        if said and os.path.realpath((Path(wt) / said).parent) == live:
            out.append(wt)
    return out
