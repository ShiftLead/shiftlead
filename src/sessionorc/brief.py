"""A brief filled again from what it was made from (design §6 *Keeping a team running* rule 7,
TD-217 slice 2).

The client that composes a brief hands `create`, beside the text, `prompt_from = {base, slots,
prefix?}`: `base` a file, each slot in the order it is filled either `{file: <path>}` or `{text: …}`,
and `prefix` put in front. This module knows a file and a slot and nothing of a role, a template or
a team. A replay fills `base` again with the files **as merged** — a file inside a git checkout is
read at `origin/<default>:<path>` as last fetched, so a branch checked out there is never a running
team's brief; any other file (the installed template) from disk. Each file read is named with its
git blob sha, which is what the record's `brief.sources` keeps and what the tick compares later."""

from __future__ import annotations

import hashlib
import logging
import re
import subprocess
from pathlib import Path
from typing import Any

from sessionorc import paths, person_words
from sessionorc.models import now_iso

log = logging.getLogger(__name__)

GIT_TIMEOUT = 10.0
# origin's default branch as last fetched; the two usual names when `origin/HEAD` was never set
DEFAULT_REFS = ("origin/HEAD", "origin/main", "origin/master")
# The package's placeholder shape (design §6 rule 7; the first shape's item 5, §4.9c *What this replaces*): lower-case
# letters between braces.
PLACEHOLDER_RE = re.compile(r"\{[a-z]+\}")
# Only a template fills it, so a record whose slots name it was built on a template.
TEMPLATE_SLOT = "{repo}"
# A repo's layout as a built-in brief names it (design §4.9c, §5 *The seams*, TD-588): `shiftlead.repoconfig`'s
# `LAYOUT_SLOTS`, held equal by a test. A record made before a brief named them cannot be told them from a
# file beside its template — they are one repo's, not the package's — so its replay takes the stored prompt.
LAYOUT_SLOTS = (
    "{gate}",
    "{merge}",
    "{board}",
    "{ledger}",
    "{ledger_check}",
    "{test}",
    "{lint}",
    "{design_dir}",
    "{cadence_rules}",
    "{cadence_guide}",
    *person_words.SLOTS,  # how something is written for the person, per repo (§4.4b, TD-3623)
)


class Unreadable(Exception):
    """A file the brief was made from that cannot be read now; the replay takes the stored prompt."""


def blob_sha(data: bytes) -> str:
    """Git's blob id of `data`, the same for a file read from disk and one read from a ref."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 — git's own id, not a secret


def _text(data: bytes) -> str:
    """As the client reads a file (`Path.read_text`): universal newlines, so a CRLF file fills alike."""
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def _git(directory: Path, *args: str) -> bytes | None:
    try:
        cp = subprocess.run(["git", "-C", str(directory), *args], capture_output=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return cp.stdout if cp.returncode == 0 else None


def read(path: str, merged: bool = True) -> tuple[str, str]:
    """`(text, sha)` of one file. With `merged`, a file inside a git checkout that has an origin is
    read at origin's default branch; a file that is not there (untracked, or only on a branch) is
    `Unreadable`, never the working tree's copy. A file outside any checkout, or in one with no
    origin, is read from disk, and so is one under the home's own work tree (design §4.9)."""
    p = Path(path)
    if merged and p.parent.is_dir():
        top = _git(p.parent, "rev-parse", "--show-toplevel")
        root = Path(top.decode().strip()) if top is not None else None
        # the home is a work tree of its definition files (§4.9), never a checkout a brief is
        # merged into: a file kept under it is read from disk, whatever remote the person adds
        if root is not None and root.resolve() != paths.home().resolve():
            for ref in DEFAULT_REFS:
                if _git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is None:
                    continue
                try:
                    rel = p.resolve().relative_to(root.resolve()).as_posix()
                except ValueError:
                    break
                data = _git(root, "show", f"{ref}:{rel}")
                if data is None:
                    raise Unreadable(f"{rel} is not on {ref} in {root}")
                return _text(data), blob_sha(data)
    try:
        data = p.read_bytes()
    except OSError as e:
        raise Unreadable(f"{path}: {e.strerror or e}") from None
    return _text(data), blob_sha(data)


def read_layer(path: str, ref: str | None, root: str | None = None) -> tuple[str, str]:
    """`(text, sha)` of one file of the person's agent-cadence layer (design §4.8 *The person's own additions*,
    TD-1016): one's own layer (`ref` None) from its working tree, as the person last saved it — never as merged,
    since the layer is theirs and nobody reviews it; a followed layer's at its pinned `ref`, by `git show
    <ref>:<path in its repo>`, from the layer's `root` where given — its checkout may stand at another commit,
    without the file's directory. `Unreadable` when it is not there."""
    if ref is None:
        return read(path, merged=False)
    p = Path(path)
    if root is not None:
        top: Path | None = Path(root)
    else:
        got = _git(p.parent, "rev-parse", "--show-toplevel") if p.parent.is_dir() else None
        top = Path(got.decode().strip()) if got is not None else None
    if top is None or not top.is_dir():
        raise Unreadable(f"{path} is in no checkout to read at {ref}")
    try:
        rel = p.relative_to(top).as_posix()
    except ValueError:
        try:
            rel = p.resolve().relative_to(top.resolve()).as_posix()
        except ValueError:
            raise Unreadable(f"{path} is not under {top}") from None
    data = _git(top, "show", f"{ref}:{rel}")
    if data is None:
        raise Unreadable(f"{rel} is not at {ref} in {top}")
    return _text(data), blob_sha(data)


def layered(parts: Any) -> tuple[str, list[dict[str, str]]]:
    """The `{person}` slot's text and its sources (§4.8 *The person's own additions*): each layer's file in
    the listing's order, its `head` line (the source, as the session reads it) above its text, joined by a
    blank line; `none` when no part reads. A part is `{path, ref, root, head}`, `ref` None for one's own layer;
    a source keeps its `ref` and `root`, so rule 7's comparison reads it the same way. A part whose file is gone
    now is left out, as it would be at a start; one that did not exist then is no source, so writing it later
    applies at the next start, not by rule 7 (§4.8: each file *read* is among the sources)."""
    texts: list[str] = []
    sources: list[dict[str, str]] = []
    for part in parts if isinstance(parts, list) else []:
        path = part.get("path") if isinstance(part, dict) else None
        if not isinstance(path, str):
            raise Unreadable("a layer part names no path")
        ref = part.get("ref") if isinstance(part.get("ref"), str) else None
        root = part.get("root") if isinstance(part.get("root"), str) else None
        try:
            got, sha = read_layer(path, ref, root)
        except Unreadable:
            continue
        if not got.strip():
            continue
        head = part.get("head")
        texts.append(f"{head}\n\n{got.strip()}" if isinstance(head, str) and head else got.strip())
        sources.append(
            {
                "path": path,
                "sha": sha,
                **({"ref": ref, **({"root": root} if root else {})} if ref else {"layer": "own"}),
            }
        )
    return ("\n\n".join(texts) or "none"), sources


def _read_source(src: dict[str, Any]) -> tuple[str, str]:
    """A source as it was read: a layer's file by `read_layer`, any other as merged."""
    path = src["path"]
    if isinstance(src.get("ref"), str):
        return read_layer(path, src["ref"], src["root"] if isinstance(src.get("root"), str) else None)
    if src.get("layer") == "own":
        return read_layer(path, None)
    return read(path, True)


# The director's preferences (design §4.9b *Preferences, in layers*, *Its first read*, TD-662): `{preferences}` is the
# package's file, `{my_preferences}` the person's own layer's `shiftlead/preferences.md`, read from the clone's working
# tree — the one slot that may be missing, filled `NONE_WRITTEN` rather than failing the fill. A slot spec `{own: path}`
# names it: None with no layer set, and `why` beside it where the layers were not read (a listing that failed, or no
# agent-cadence to list them, §4.8 *A listing that fails*), which the fill names in the preferences' place
# (`NOT_READ`), never as none written. A director record written before the slots existed, and a repo's prompts seat,
# fill `{preferences}` from the file beside the brief and `{my_preferences}` as not read (`NO_READING`, `fill`): their
# record names no reading of the person's layers, so the fill never claims the person wrote none.
PREFS_SLOT = "{preferences}"
MY_PREFS_SLOT = "{my_preferences}"
PREFS_FILE = "preferences.md"  # beside the package's director.md
NONE_WRITTEN = "none written"
NOT_READ = (
    "not read — {why}. The person's own preferences are unknown at this fill, not empty: what only they would "
    "decide goes to them."
)
NO_READING = "this seat's record names no reading of the person's layers"


def own_file(path: Any, why: Any = None) -> tuple[str, list[dict[str, str]]]:
    """The `{my_preferences}` slot's text and its sources: the file at `path` from the working tree (a layer's own,
    `read_layer(path, None)`), its source marked `layer: own` so rule 7 reads it the same way; with no `path`, the
    layers not read named in `NOT_READ`'s words where `why` gives them, else `NONE_WRITTEN`; `NONE_WRITTEN` too when
    the file is not there or is empty. No sources but the file's."""
    if not isinstance(path, str) or not path:
        if isinstance(why, str) and why.strip():
            return NOT_READ.format(why=why.strip().rstrip(".")), []
        return NONE_WRITTEN, []
    try:
        got, sha = read_layer(path, None)
    except Unreadable:
        return NONE_WRITTEN, []
    if not got.strip():
        return NONE_WRITTEN, []
    return got.strip(), [{"path": path, "sha": sha, "layer": "own"}]


# The director's Org block (design §4.9b *The director seat*, TD-642): read at each fill, so a repo registered since
# the start is in it; `checkouts` is the slot that names it, its `headings` the start's `{repo: project heading}`.
ORG_HEAD = "## The org's checkouts"
ORG_NONE = "none registered on this host"


def org_block(headings: Any, roots: list[str] | None = None, defined: Any = None) -> str:
    """The Org block (§4.9b *The director seat*): every registered checkout on this host, from the repo registry
    (§5 *Repos*) — never from `projects:` — one line each, `<repo>: <path>`, named with its project heading where
    `headings` (`{repo: heading}`, the repo by its checkout's directory name) gives one, and with its description and
    teams from `repo_accounts()` (§4.9f *The accounts*, TD-3634), never its entries' titles; `defined` is `{repo:
    [teams]}` from the definitions the start read. `roots` stands in for the registry where given; one that cannot be
    read is no checkouts, never a failed fill, and accounts that cannot be read leave each line its name and path."""
    from sessionorc import accounts, hosts  # read at the fill, as the registry stands then

    if roots is None:
        try:
            roots = hosts.local_host().repos()
        except (OSError, ValueError):
            roots = []
    named = headings if isinstance(headings, dict) else {}
    try:
        teams_said = defined if isinstance(defined, dict) else {}
        told = {a["root"]: a for a in accounts.repo_accounts(roots, defined=teams_said)}
    except Exception:  # noqa: BLE001 — a brief is filled without the accounts rather than not at all
        log.exception("reading the accounts for the Org block failed")
        told = {}
    lines = []
    for root in roots:
        repo = Path(root).name
        heading = named.get(repo)
        line = f"- {repo}: {root}" + (f" (project {heading})" if isinstance(heading, str) and heading else "")
        account = told.get(root) or {}
        if about := account.get("about"):
            # a repo's words are no placeholder of this brief: a brace would be filled by a later slot
            line += " — " + about.replace("{", "(").replace("}", ")")
        if teams := account.get("teams"):
            line += f" [teams: {', '.join(teams)}]"
        lines.append(line)
    return "\n".join([ORG_HEAD, "", *(lines or [ORG_NONE])])


def fill(prompt_from: dict[str, Any], merged: bool = True) -> tuple[str, list[dict[str, str]]]:  # noqa: C901 — TD-3728
    """The prompt `prompt_from` makes now, and `[{path, sha}]` for every file read: `base`, then
    each slot in order by plain replacement of its name — a file's text stripped, `none` when
    empty — then `prefix` in front. `Unreadable` when a file cannot be read or the shape is not
    one a client hands. A slot `{layers: [{path, ref, head}]}` is the person's layer additions, read by
    `layered` (§4.8 *The person's own additions*, TD-1016); a slot `{checkouts: {headings}}` is the director's
    Org block, read from the repo registry as it stands (`org_block`, §4.9b *The director seat*, TD-642); a slot
    `{own: path, why}` is the person's preferences (`own_file`, §4.9b *Its first read*, TD-662), `none written` when
    the path is None or the file is not there, and the layers not read named by `why` where it is given.

    A record built on a template (its slots name `{repo}`) whose template has since gained a slot
    its `slots` do not name — every record written before `{flow}` and `{stage}` existed — is told
    what it was told before (§6 rule 7, §4.9c): before any slot is filled, each such placeholder in
    `base`'s own text is filled from the file beside `base` named `<base's stem>.<slot>.md` when
    there is one (read as merged, a source like any other), else with `none`. Only `base`'s text is
    read for it, so a brace word that arrives in a slot's text is never touched. A layout slot
    (`LAYOUT_SLOTS`) left in the filled text that `slots` does not name — in `base` or in a file slot's
    text — is `Unreadable`: such a record replays the prompt it was started with (TD-588)."""
    base = prompt_from.get("base") if isinstance(prompt_from, dict) else None
    slots = prompt_from.get("slots") if isinstance(prompt_from, dict) else None
    if not isinstance(base, str) or not base or not isinstance(slots, dict):
        raise Unreadable("prompt_from has no base or no slots")
    text, sha = read(base, merged)
    sources = [{"path": base, "sha": sha}]
    if TEMPLATE_SLOT in slots:
        for name in dict.fromkeys(PLACEHOLDER_RE.findall(text)):
            if name in slots or name in LAYOUT_SLOTS:
                continue
            beside = Path(base).with_name(f"{Path(base).stem}.{name[1:-1]}.md")
            # read as every source is — as merged inside a checkout — and one that is not there, there,
            # is no file beside: `none`, never a guess from the working tree
            try:
                got, sha = read(str(beside), merged)
            except Unreadable:
                value = "none"
            else:
                sources.append({"path": str(beside), "sha": sha})
                value = got.strip() or "none"
            text = text.replace(name, value)
    if "{org}" in slots and MY_PREFS_SLOT not in slots:
        # a director record written before its preferences slots (TD-662), or a repo's prompts seat on `director.md`:
        # the package's file beside its brief, and the person's as not read (`NO_READING`), never as none written —
        # an ended director record is written again with both slots by the stage pass (`stage_seats.write_director`,
        # §4.9b *Its first read*), where the pass runs (a switched team) and no person holds the record
        beside = Path(base).with_name(PREFS_FILE)
        try:
            got, sha = read(str(beside), merged)
        except Unreadable:
            got = ""
        else:
            sources.append({"path": str(beside), "sha": sha})
        text = text.replace(PREFS_SLOT, got.strip() or "none").replace(MY_PREFS_SLOT, NOT_READ.format(why=NO_READING))
    for slot, spec in slots.items():
        if isinstance(spec, dict) and isinstance(spec.get("file"), str):
            got, sha = read(spec["file"], merged)
            sources.append({"path": spec["file"], "sha": sha})
            value = got.strip() or "none"
        elif isinstance(spec, dict) and isinstance(spec.get("text"), str):
            value = spec["text"]
        elif isinstance(spec, dict) and isinstance(spec.get("layers"), list):
            value, read_ = layered(spec["layers"])
            sources.extend(read_)
        elif isinstance(spec, dict) and isinstance(spec.get("checkouts"), dict):
            value = org_block(spec["checkouts"].get("headings"), defined=spec["checkouts"].get("teams"))
        elif isinstance(spec, dict) and "own" in spec:
            value, read_ = own_file(spec["own"], spec.get("why"))
            sources.extend(read_)
        else:
            raise Unreadable(f"slot {slot} is neither a file, a text, a layer's, one's own nor the org's checkouts")
        text = text.replace(str(slot), value)
    if "{org}" in slots:  # the director serves every repo: what its slots do not name is told both roads (§4.4b)
        text = person_words.fill(text, None)
    if TEMPLATE_SLOT in slots and (unnamed := [n for n in LAYOUT_SLOTS if n in text and n not in slots]):
        raise Unreadable(f"made before the brief named {', '.join(unnamed)}: told what it was told, the stored prompt")
    prefix = prompt_from.get("prefix")
    return (prefix if isinstance(prefix, str) else "") + text, sources


def record(prompt_from: dict[str, Any], merged: bool = True) -> dict[str, Any] | None:
    """The record's `brief` (design §6 rule 7): `{at, sources}` from a `fill`, or None when a file
    cannot be read — nothing is compared then, and nothing is claimed about it."""
    try:
        return {"at": now_iso(), "sources": fill(prompt_from, merged)[1]}
    except Unreadable:
        return None


def changed(brief: dict[str, Any] | None) -> tuple[list[str], tuple[str, ...], bool]:
    """Rule 7's comparison (design §6, TD-217 slice 3): the paths of `brief`'s sources whose text as
    merged differs from what the record's create read, the blob ids read now — what a settle keys
    on, so a run of merges restarts it — and whether every source was read. A source that cannot
    be read now is no change: nothing is claimed about what could not be read."""
    sources = brief.get("sources") if isinstance(brief, dict) else None
    paths: list[str] = []
    now: list[str] = []
    whole = True
    for src in sources if isinstance(sources, list) else []:
        path = src.get("path") if isinstance(src, dict) else None
        if not isinstance(path, str):
            continue
        try:
            sha = _read_source(src)[1]
        except Unreadable:
            whole = False
            continue
        now.append(sha)
        if sha != src.get("sha"):
            paths.append(path)
    return paths, tuple(now), whole
