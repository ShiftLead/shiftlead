"""Held paths and the read a held PR waits for (design §4.9b *The reader*, TD-093). A record's `review` names a reader
and the path globs it holds; `ao pr held <n>` is the author's own read of a PR's files against them.

`held:` is a list of path globs: a pattern names paths from the repo root, `**` spans any number
of directories, `*` and `?` stay inside one, and a pattern ending in `/` names everything under
that directory. Nothing else is special — `[abc]` is those five characters, not a class.

The reads of a PR's files shell out and are called in a thread by the tick; the rest is pure."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from sessionorc import naming, paths, yamltext
from sessionorc.models import PERSON, Session, is_live, review_links

GH_TIMEOUT = 30.0
REST_FILES_CAP = 3000  # where the forge's REST list of a pull request's files stops, saying nothing
# One line a file name, after one empty line a row: a renamed file is one row and two names, and the cap counts rows.
FILES_JQ = '.[] | "", .filename, (.previous_filename // empty)'
FILES_CUT = f"the forge lists {REST_FILES_CAP} files at most and this list reached that, so it is cut short"
HELD_READS = 5  # the open PRs' files one repo reading reads for `held` (§4.4, TD-789)


@lru_cache(maxsize=256)
def _pattern(glob: str) -> re.Pattern[str]:
    g = glob.strip().lstrip("/")
    if g.endswith("/"):
        g = g.rstrip("/") + "/**"  # `src/` and `src/**/` both mean everything under src
    out, i = [], 0
    while i < len(g):
        if g.startswith("**/", i):
            out.append("(?:.*/)?")  # any number of directories, none included
            i += 3
        elif g.startswith("**", i):
            out.append(".*")
            i += 2
        elif g[i] == "*":
            out.append("[^/]*")
            i += 1
        elif g[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(g[i]))
            i += 1
    return re.compile("".join(out))


def matches(path: str, glob: str) -> bool:
    """Whether a repo-relative path is named by one `held:` glob."""
    return _pattern(glob).fullmatch(path.lstrip("/")) is not None


def match(files: Iterable[str], globs: Iterable[str]) -> list[str]:
    """The files any of `globs` names, in their order."""
    globs = list(globs)
    return [f for f in files if any(matches(f, g) for g in globs)]


def held_paths(files: Iterable[str], review: dict[str, Any] | None) -> list[str]:
    """The PR's changed files that its record's `review` holds — empty when there is no `review`,
    which is the case §4.9b says merges as the cadence does."""
    if not review:
        return []
    return match(files, (g for link in review_links(review) for g in link["held"]))  # a chain holds their union


def repo_key(root: Path | str, records: Iterable[Session]) -> list[str]:
    """The repo's held key (design §4.4 *A held PR nobody asked is marked, never ordered*, TD-789): its
    `held:` from `.shiftlead.yml` — a list, or the union of its named sets — read directly, as
    `ledger.ledger_path` reads `ledger:`; else the union of the `review` globs on the live records
    whose `repo` is the root. Sorted; empty for neither, and then nothing is held."""
    try:
        doc = yamltext.load(paths.repo_file(root).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        doc = None
    got = doc.get("held") if isinstance(doc, dict) else None
    globs: set[str] = set()
    if isinstance(got, dict):
        globs = {str(g) for v in got.values() if isinstance(v, list) for g in v if str(g).strip()}
    elif isinstance(got, list):
        globs = {str(g) for g in got if str(g).strip()}
    if not globs:
        root = str(root)
        globs = {g for s in records if s.repo == root and is_live(s) for x in review_links(s.review) for g in x["held"]}
    return sorted(globs)


def paged_files(directory: Path | str | None, pr: int, timeout: float = GH_TIMEOUT) -> list[str] | str:
    """Every file a PR changes, read whole — the forge's paginated list, never `gh pr view --json files`,
    which stops at 100 (TD-684) — with a renamed file's old name (`previous_filename`) beside its new one, or
    why it could not be read, a list the forge cut short (`FILES_CUT`) among them. The one reader of a PR's
    files: the repo reading's (`reports.pr_files`) and `ao pr held`'s (`pr_files`), so the two never disagree
    (§4.4 *A filing PR nobody holds is a work order*, TD-1810)."""
    try:
        cp = subprocess.run(
            [
                "gh", "api", f"repos/{{owner}}/{{repo}}/pulls/{pr}/files", "--paginate",
                "--jq", FILES_JQ,
            ],
            capture_output=True, text=True, timeout=timeout, cwd=None if directory is None else str(directory),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"gh could not be asked: {type(e).__name__}"
    if cp.returncode != 0:
        return ((cp.stderr or "").strip().splitlines() or ["gh api failed"])[-1][:200]
    return listed(cp.stdout or "")


def listed(out: str) -> list[str] | str:
    """The file names of what `FILES_JQ` printed, or `FILES_CUT`: a cut list is never taken as the whole (§4.9c *A pull
    request's files are read whole*), since a protected file past the cut would read as not touched."""
    lines = [line.strip() for line in out.splitlines()]
    return FILES_CUT if lines.count("") >= REST_FILES_CAP else [line for line in lines if line]


def pr_files(pr: int, cwd: str | None = None) -> list[str]:
    """The PR's changed files alone, as `ao pr held` reads them (`paged_files`: every page, renamed files'
    old names too). A `RuntimeError` saying why when `gh` cannot say: *not held* is never guessed from a
    failed read."""
    files = paged_files(cwd, pr)
    if isinstance(files, str):
        raise RuntimeError(f"gh could not read PR #{pr}'s files: {files}")
    return files


# ── a held PR nobody asked (§4.4 *A held PR nobody asked is marked, never ordered*, TD-789) ─────────


def _remote(root: str, repos: dict[str, dict[str, Any]]) -> str:
    return str((repos.get(root) or {}).get("remote") or "") or root


def _of_remote(roots: Iterable[str], repos: dict[str, dict[str, Any]]) -> set[str]:
    """Every registered checkout of the remotes of `roots`."""
    remotes = {_remote(r, repos) for r in roots if r in repos}
    return {r for r in repos if _remote(r, repos) in remotes}


def _team_roots(team: str | None, graph: dict[str, Session], repos: dict[str, dict[str, Any]]) -> set[str]:
    """The registered repos a team's live records name (§6 *Balance* reads a team's repos so)."""
    if not team:
        return set()
    return _of_remote({s.repo for s in graph.values() if s.team == team and is_live(s) and s.repo}, repos)


def asks(
    graph: dict[str, Session], person_inbox: Iterable[Any], repos: dict[str, dict[str, Any]]
) -> dict[str, dict[str, dict[str, str]]]:
    """The asks the home's mail holds, by root and PR number (as a string, as the reading is saved):
    `{at, to}` of the first `ask` carrying `pr` in the inbox of a seat the standing reads (a techlead
    record, and any record with a `seat`) — `to` the seat's id — or in `person_inbox` (`to` the
    person). An ask counts for every checkout of its sender's record's repo's remote; a sender with no
    record, or whose `repo` is no registered root (a node's session), counts for every repo the seat's
    team's live records name — in `person_inbox`, its `team` stamp's — else every repo."""
    found: list[tuple[Any, str, str | None]] = []
    for sid, s in graph.items():
        if s.seat or s.role == "techlead":
            found += [(e, sid, s.team) for e in s.inbox]
    found += [(e, PERSON, None) for e in person_inbox]
    out: dict[str, dict[str, dict[str, str]]] = {}
    for e, to, team in sorted(found, key=lambda x: str(x[0].at or "")):
        if not _pr_ask(e):
            continue
        for root in _sender_roots(e, to, team, graph, repos):
            out.setdefault(root, {}).setdefault(str(e.pr), {"at": str(e.at), "to": to})
    return out


def _pr_ask(e: Any) -> bool:
    return e.kind == "ask" and isinstance(e.pr, int) and not isinstance(e.pr, bool)


def _sender_roots(
    e: Any, to: str, team: str | None, graph: dict[str, Session], repos: dict[str, dict[str, Any]]
) -> set[str]:
    """The roots an ask counts for by its sender (`asks`): its record's repo's remote's checkouts, else the
    seat's team's repos — in `person_inbox`, its `team` stamp's — else every repo."""
    sender = graph.get(e.from_) or graph.get(_bare(e.from_))
    if sender is not None and sender.repo in repos:
        return _of_remote([sender.repo], repos)
    return _team_roots(e.team if to == PERSON else team, graph, repos) or set(repos)


def has_reader(root: str, graph: dict[str, Session], repos: dict[str, dict[str, Any]]) -> bool:
    """Whether one of the root's remote's live records carries a `review`: a held PR in a repo with
    none has nobody to ask, and is never *unasked*."""
    mine = _of_remote([root], repos) | {root}
    return any(s.repo in mine and is_live(s) and review_links(s.review) for s in graph.values())


def unasked(prs: Iterable[dict[str, Any]], asked: dict[str, Any], reader: bool) -> list[int]:
    """The held PRs nobody asked: `held` non-empty, no `asked`, not a draft, a sync PR or conflicting,
    `checks` *green* or *none* — and none at all where the repo has no reader."""
    if not reader:
        return []
    return sorted(
        int(p["number"])
        for p in prs
        if isinstance(p, dict) and isinstance(p.get("number"), int)
        if p.get("held") and str(p["number"]) not in asked
        if not (p.get("draft") or p.get("sync") or p.get("conflicting"))
        if p.get("checks") in ("green", "none")
    )


# ── the PR's reads (§4.4 *The PR's reads*, TD-704) ────────────────────────────────────────────────


def _named(name: str, repos: dict[str, dict[str, Any]]) -> set[str]:
    """Every checkout of the remote of the registry entry named `name` (an envelope's `repo` stamp,
    TD-1467), named as the readings name it: its `name`, else its root's last component."""

    def named(k: str, r: dict[str, Any] | None) -> str:
        return str((r or {}).get("name") or Path(str((r or {}).get("root") or k)).name)

    return _of_remote({k for k, r in repos.items() if named(k, r) == name}, repos)


def _read_state(e: Any, to: str, extras: dict[str, str] | None = None) -> str:
    """`open`, `answered` or `closed`, for the addressee `to`'s copy `e`: a seat that passed the ask up reads
    `closed` from the pass on, whatever later closes its copy (§4.9b) — each passer by its `passes` entry."""
    if e.passed_up and to != PERSON and any(as_seat(by, extras) == to for by in e.passers()):
        return "closed"
    if e.closed_by:
        return "answered"
    if e.closed_reason or e.expired_at:
        return "closed"
    return "open"


def reads(
    graph: dict[str, Session], person_inbox: Iterable[Any], repos: dict[str, dict[str, Any]]
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """`pr_orders.reads` as the mail the home holds gives it (§4.4 *The PR's reads*, TD-704), by root and PR
    number (a string, as the reading is saved): for each addressee an ask carrying the PR went to — a seat by id,
    an extra's copy as its seat's (`extras_of`), the copy in `person_inbox` as `person` — its **latest** such
    ask by `at`, as `{id, to, at, state, verdict, again}`, in the order the asks were sent. `state` is
    `_read_state`'s; `verdict` the word of the reply `closed_by` names, read from the outbox of whichever
    record sent it, `''` for none; `again` true only on the person's copy of a take-up question (`unanswered`,
    `pr`) answered with its first answer, *Ask the reader again*. An ask counts for the repo its envelope's
    `repo` stamp names, and only where the stamp is empty for the roots `asks` gives it."""
    extras = extras_of(graph.values())
    found: list[tuple[Any, str, str | None]] = []
    for sid, s in graph.items():
        if s.seat or s.role == "techlead":
            seat = as_seat(sid, extras)
            found += [(e, seat, s.team) for e in s.inbox]
    found += [(e, PERSON, None) for e in person_inbox]
    replies = {e.id: e for s in graph.values() for e in s.outbox if e.kind == "reply"}
    latest: dict[str, dict[str, dict[str, Any]]] = {}  # root → pr → to → the entry
    for e, to, team in found:
        if not _pr_ask(e):
            continue
        roots = _named(e.repo, repos) if e.repo else _sender_roots(e, to, team, graph, repos)
        state = _read_state(e, to, extras)
        reply = replies.get(e.closed_by or "")
        entry = {
            "id": e.id,
            "to": to,
            "at": str(e.at),
            "state": state,
            "verdict": str(reply.verdict or "") if reply is not None and state == "answered" else "",
            "again": bool(to == PERSON and state == "answered" and e.unanswered and e.pr is not None and e.answer == 0),
        }
        for root in roots:
            by = latest.setdefault(root, {}).setdefault(str(e.pr), {})
            if to not in by or entry["at"] >= by[to]["at"]:
                by[to] = entry
    return {
        root: {pr: sorted(by.values(), key=lambda x: x["at"]) for pr, by in prs.items()} for root, prs in latest.items()
    }


def ask_ids(graph: dict[str, Session], person_inbox: Iterable[Any]) -> set[str]:
    """The ids of every ask carrying a PR that the mail the home holds keeps, in any mailbox `reads` walks."""
    held_mail = [e for s in graph.values() if s.seat or s.role == "techlead" for e in s.inbox]
    return {e.id for e in [*held_mail, *person_inbox] if _pr_ask(e)}


def merge_reads(
    fresh: dict[str, list[dict[str, Any]]],
    old: dict[str, list[dict[str, Any]]],
    held_ids: set[str],
    open_prs: set[str] | None,
) -> dict[str, list[dict[str, Any]]]:
    """One repo's `pr_orders.reads`, recomputed (§4.4 *The PR's reads*): the mail's reading, and a saved entry
    only where the mail no longer holds its ask by `id` — then as it was last read, an `open` one read
    `closed` (its copy is gone), and kept only while no newer ask to the same addressee stands. A verdict once
    read is never blanked by a pruned reply. `open_prs` (the open PRs' numbers, None when unknown) prunes a
    closed PR's entry."""
    out: dict[str, list[dict[str, Any]]] = {}
    for pr in {*fresh, *old}:
        if open_prs is not None and pr not in open_prs:
            continue
        was = {x["id"]: x for x in old.get(pr) or [] if isinstance(x, dict) and x.get("id")}
        by: dict[str, dict[str, Any]] = {}
        for x in fresh.get(pr) or []:
            prior = was.get(x["id"])
            if prior is not None and prior.get("verdict") and not x.get("verdict") and x["state"] == "answered":
                x = {**x, "verdict": prior["verdict"]}
            by[x["to"]] = x
        for x in was.values():
            if x["id"] in held_ids:
                continue
            kept = {**x, "state": "closed"} if x.get("state") == "open" else dict(x)
            cur = by.get(str(x.get("to")))
            if cur is None or str(kept.get("at") or "") > cur["at"]:
                by[str(x.get("to"))] = kept
        if by:
            out[pr] = sorted(by.values(), key=lambda x: str(x.get("at") or ""))
    return out


# ── who a reader's name matches (§4.9b *The reader*, §4.9c) ─────────────────────────────────────


def _bare(address: str) -> str:
    return naming.split_address(address)[0]


def extras_of(records: Iterable[Session]) -> dict[str, str]:
    """Each extra seat's bare id → its seat's own (§4.9 *A scaled seat holds its review stage*, TD-1547): a
    record carrying `seat` whose `scale.line` names a seat answers for that seat's name wherever a reader is
    matched by name. The seat's id is the extra's with its name swapped for the line's (`ao-<scope>-<name>`)."""
    out: dict[str, str] = {}
    for r in records:
        line = r.scale.get("line") if r.seat is not None and isinstance(r.scale, dict) else None
        if line and r.name and r.name != line and r.id.endswith(r.name):
            out[r.id] = r.id[: -len(r.name)] + str(line)
    return out


def as_seat(address: str, extras: dict[str, str] | None) -> str:
    """A bare address read as the seat it answers for: an extra's its seat's id, any other as it is."""
    base = _bare(address)
    return (extras or {}).get(base, base)


def seat_address(address: str, extras: dict[str, str] | None) -> str:
    """An address read as its seat's, its host kept (an extra runs on its seat's host): `ao-x-tl-2@laptop` →
    `ao-x-tl@laptop`; an address that is no extra's is returned as it is."""
    base, host = naming.split_address(address)
    seat = (extras or {}).get(base)
    if seat is None:
        return address
    return f"{seat}@{host}" if host else seat


def addressed(addr: str, readers: list[str]) -> str | None:
    """Which of a chain's `readers` — each the seat's name as the definition gives it (§4.9c) — a
    mail address names: the session id `ao-<scope>-<name>`, on this host or `@<host>`, or the name
    itself. The longest name that fits wins, so `ui-reader` is never taken for `reader`. None: none.
    `shiftlead.review` re-exports it."""
    base = str(addr).split("@", 1)[0]
    fits = [r for r in readers if base == r or base.endswith(f"-{r}")]
    return max(fits, key=len) if fits else None
