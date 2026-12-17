"""A session the machine ended (design §4.2 *A session the machine ended*, TD-2641, built by TD-2818): which
endings nobody in shiftlead asked for, and the kernel's own word that a pane's process was killed for memory.

`machine_ended` is the one predicate the incident row (TD-2820) and §4.9c's act 4 (TD-2819) read; `oom_read` and
`oom_matches` are the tick's read of the kernel log, before `_reconcile` hands a match to `_observe`.

The incident store (TD-2820): `killed.json` under the home, `{since, incidents: [{key, host, from, to, told, dismissed,
sessions: [{id, name, seen, ended, attended, team, holds, settled?}]}]}`, held in memory by the home's host agent and
written whole where the tick or a Dismiss changed it. Everything for it here is pure but `load` and `write`: `take`
(with the join), `tell`, `settle`, `drop`, the readers `standing` and `rows_of`, `dismiss`, and the words."""

from __future__ import annotations

import json
import logging
import re
import subprocess
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import naming, paths
from sessionorc.agent_common import OOM_MATCH, OOM_READ_S
from sessionorc.models import is_ended

log = logging.getLogger(__name__)

# the person's own quits, never the machine's: a hangup and an interrupt, and the tool's own end for one
PERSON_SIGNALS = (1, 2)  # SIGHUP, SIGINT
PERSON_REASONS = ("prompt_input_exit", "logout")
OOM_AFTER = 2  # seconds a kernel line may follow the pane's dead time (tmux stamps the death a little early)
_KILLED = re.compile(r"^(\d+(?:\.\d+)?)\s.*?\bKilled process (\d+) \(")


def machine_ended(ended: Any) -> bool:
    """True where a record's `ended` is the machine's: `how` `gone` (its tmux session vanished), or `signal` with a
    signal other than 1 and 2 and no `reason` of `prompt_input_exit` or `logout` (a hook that landed as the process
    was signalled, the person's own quit). Never raises: anything malformed is False."""
    if not isinstance(ended, Mapping):
        return False
    how = ended.get("how")
    if how == "gone":
        return True
    if how != "signal":
        return False
    sig = ended.get("signal")
    if isinstance(sig, int) and not isinstance(sig, bool) and sig in PERSON_SIGNALS:
        return False
    return ended.get("reason") not in PERSON_REASONS


def iso(epoch: float) -> str:
    """Epoch seconds as the records' UTC instant, *2026-12-02T22:14:03Z*."""
    return datetime.fromtimestamp(int(epoch), UTC).isoformat().replace("+00:00", "Z")


def oom_window(dead_times: list[int]) -> tuple[int, int]:
    """The journal's window for these dead times: `OOM_MATCH` before the earliest, `OOM_AFTER` past the latest."""
    return min(dead_times) - OOM_MATCH, max(dead_times) + OOM_AFTER


def oom_read(since: int, until: int, run: Callable[..., Any] = subprocess.run) -> str | None:
    """The kernel's `Killed process` lines in `[since, until]` (epoch seconds), `short-unix`, or None where
    `journalctl` is missing, refused, exits non-zero (as it does on no match) or runs past `OOM_READ_S`."""
    argv = ["journalctl", "-k", "-q", "-o", "short-unix", "--no-pager", "--grep", "Killed process"]
    argv += ["--since", f"@{since}", "--until", f"@{until}"]
    try:
        cp = run(argv, capture_output=True, text=True, timeout=OOM_READ_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return cp.stdout if cp.returncode == 0 else None


def oom_matches(text: str, panes: Mapping[str, tuple[int, int]]) -> dict[str, str]:
    """Each pane (id → its `pane_pid` and dead time) a `Killed process <pid> (` line names, with the line's time no
    more than `OOM_MATCH` before the dead time and no more than `OOM_AFTER` after it: id → the line's time (ISO)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _KILLED.match(line)
        if m is None:
            continue
        at, pid = float(m.group(1)), int(m.group(2))
        for sid, (pane_pid, died) in panes.items():
            if pid == pane_pid and died - OOM_MATCH <= at <= died + OOM_AFTER:
                out[sid] = iso(at)
    return out


# ── the incident store (§4.2 *A session the machine ended*, *The incident store* to *What the clients read*) ──

KILLED_QUIET = timedelta(minutes=2)  # an incident is ready once no session has joined it for this long
KILLED_GAP = timedelta(minutes=15)  # …or once this long has passed since its first `seen`, whichever comes first
KILLED_SHOWN_SETTLED = timedelta(days=1)  # the row leaves a day after its last line settled
KILLED_SHOWN_TO = timedelta(days=7)  # …or a week after its last kill
HOLDS_FILES = 3  # the paths of the `git` reading a line keeps
SETTLED_WORDS = ("resumed", "restarted", "closed", "forgotten")


def path() -> Path:
    return paths.home() / "killed.json"


def empty() -> dict[str, Any]:
    return {"since": None, "incidents": []}


def _instant(stamp: Any) -> datetime | None:
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        got = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return got if got.tzinfo is not None else got.replace(tzinfo=UTC)


def stamp(at: datetime) -> str:
    return at.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clean(doc: Any) -> dict[str, Any]:
    """The book from what a file held, odd incidents and lines left out; a file that is not the book's shape raises."""
    if not isinstance(doc, dict) or not isinstance(doc.get("incidents"), list):
        raise ValueError("killed.json is not the incidents' book")
    out = {"since": doc.get("since") if isinstance(doc.get("since"), str) else None, "incidents": []}
    for inc in doc["incidents"]:
        if not isinstance(inc, dict) or not isinstance(inc.get("key"), str) or not isinstance(inc.get("host"), str):
            continue
        lines = [
            ln
            for ln in (inc.get("sessions") if isinstance(inc.get("sessions"), list) else [])
            if isinstance(ln, dict) and isinstance(ln.get("id"), str) and isinstance(ln.get("ended"), dict)
        ]
        if lines:
            out["incidents"].append({**inc, "sessions": lines})
    return out


def load(where: Path | None = None) -> dict[str, Any]:
    """The book as the agent starts: a missing file reads as empty; an unreadable one is renamed `killed.json.bad`,
    logged, and read as empty, so the next write never overwrites what could not be read."""
    p = where or path()
    try:
        text = p.read_text()
    except FileNotFoundError:
        return empty()
    except OSError:
        log.exception("killed.json could not be read: it reads as empty")
        return empty()
    try:
        return _clean(json.loads(text))
    except (ValueError, TypeError):
        bad = p.with_name(p.name + ".bad")
        try:
            p.replace(bad)
            log.warning("killed.json does not parse: renamed %s, and read as empty", bad.name)
        except OSError:
            log.exception("killed.json does not parse and could not be renamed: it reads as empty")
        return empty()


def write(book: dict[str, Any], where: Path | None = None) -> None:
    """The whole book, to a temporary file then a rename (a copy taken on the loop)."""
    from .store import _atomic_write

    p = where or path()
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, json.dumps(book, indent=1))


def _held(book: dict[str, Any]) -> set[tuple[str, str]]:
    return {(ln["id"], str(ln["ended"].get("at") or "")) for inc in book["incidents"] for ln in inc["sessions"]}


def _pr_of(branch: str | None, opened: Any) -> int | None:
    """The open PR whose head is `branch`, from the repo facts' `open` list; none on a detached `HEAD`."""
    if not branch or branch == "(detached)" or not isinstance(opened, list):
        return None
    for p in opened:
        if isinstance(p, dict) and p.get("branch") == branch and isinstance(p.get("number"), int):
            return int(p["number"])
    return None


def _count(git: Mapping[str, Any], k: str) -> int | None:
    v = git.get(k)
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def holds_of(rec: Any, opened: Any = None) -> dict[str, Any]:
    """What a session held as it was taken (§4.2 *The pass*): `claims` (its `progress` refs held `claimed`), `branch`,
    `dirty`, `unpushed` and up to `HOLDS_FILES` of `files` from its last `git` reading, each path with its porcelain
    status code stripped, and `pr`, the open PR of its repo whose head is that branch; each None where none."""
    claims = [str(e.ref) for e in getattr(rec, "progress", None) or () if getattr(e, "status", None) == "claimed"]
    git = getattr(rec, "git", None)
    git = git if isinstance(git, Mapping) else {}
    branch = git.get("branch") if isinstance(git.get("branch"), str) and git.get("branch") else None
    files = [
        f.strip().split(" ", 1)[-1].strip()  # the porcelain's line, its status code stripped
        for f in (git.get("files") if isinstance(git.get("files"), list) else [])
        if isinstance(f, str) and f.strip()
    ][:HOLDS_FILES]
    return {
        "claims": claims or None,
        "branch": None if branch == "(detached)" else branch,
        "pr": _pr_of(branch, opened),
        "dirty": _count(git, "dirty"),
        "unpushed": _count(git, "unpushed"),
        "files": files or None,
    }


def takeable(addr: str, rec: Any, since: datetime | None) -> bool:
    """A record the pass takes (§4.2 *The pass*): `exited` or `closed`, its ending the machine's (`machine_ended`),
    `ended.at` after `since`; never a tools shell."""
    if naming.is_tools(addr.split("@", 1)[0]) or not is_ended(rec):
        return False
    ended = getattr(rec, "ended", None)
    if not machine_ended(ended):
        return False
    at = _instant(ended.get("at"))
    return at is not None and (since is None or at > since)


def _open_of(book: dict[str, Any], host: str) -> dict[str, Any] | None:
    for inc in book["incidents"]:
        if inc["host"] == host and not inc.get("told") and not inc.get("dismissed"):
            return inc
    return None


def take(
    book: dict[str, Any],
    graph: Mapping[str, Any],
    now: datetime,
    *,
    home: str,
    opened: Callable[[Any], Any] = lambda rec: None,
) -> bool:
    """The pass's take and join (§4.2 *The pass*): every record of the graph `takeable` whose `(address, ended.at)` no
    incident holds, in `ended.at` order, joins its host's incident that is neither told nor dismissed — moving `from`
    or `to` where its `ended.at` lies outside them, the key fixed at the opening — else opens a new one. `since` is
    stamped by the first pass. `opened(rec)` is the open PRs of the record's repo. True where the book changed."""
    changed = False
    if book.get("since") is None:
        book["since"] = stamp(now)
        changed = True
    since = _instant(book["since"])
    held = _held(book)
    found = []
    for addr, rec in graph.items():
        if not takeable(addr, rec, since):
            continue
        at = str(rec.ended.get("at"))
        if (addr, at) in held:
            continue
        found.append((_instant(at), addr, rec))
    for at_, addr, rec in sorted(found, key=lambda t: (t[0], t[1])):
        at = str(rec.ended.get("at"))
        host = str(getattr(rec, "host", "") or home)
        inc = _open_of(book, host)
        if inc is None:
            inc = {
                "key": f"killed:{host}:{at}",
                "host": host,
                "from": at,
                "to": at,
                "told": None,
                "dismissed": None,
                "sessions": [],
            }
            book["incidents"].append(inc)
        if at_ < (_instant(inc["from"]) or at_):
            inc["from"] = at
        if at_ > (_instant(inc["to"]) or at_):
            inc["to"] = at
        inc["sessions"].append(
            {
                "id": addr,
                "name": str(getattr(rec, "name", "") or addr),
                "seen": stamp(now),
                "ended": dict(rec.ended),
                "attended": not bool(getattr(rec, "unattended", False)),
                "team": str(getattr(rec, "team", "") or "") or None,
                "holds": holds_of(rec, opened(rec)),
            }
        )
        held.add((addr, at))
        changed = True
    return changed


def ready(inc: Mapping[str, Any], now: datetime) -> bool:
    """An incident is ready once no session has joined it for `KILLED_QUIET` (its newest `seen`), or `KILLED_GAP` has
    passed since its first `seen`, whichever comes first."""
    seen = [s for ln in inc.get("sessions") or () if (s := _instant(ln.get("seen"))) is not None]
    if not seen:
        return False
    return now - max(seen) >= KILLED_QUIET or now - min(seen) >= KILLED_GAP


def tell(book: dict[str, Any], now: datetime) -> bool:
    """Set `told` on each incident ready and neither told nor dismissed: an incident dismissed first is never told."""
    changed = False
    for inc in book["incidents"]:
        if not inc.get("told") and not inc.get("dismissed") and ready(inc, now):
            inc["told"] = stamp(now)
            changed = True
    return changed


def _successor(graph: Mapping[str, Any], addr: str, sup: str) -> Any:
    host = addr.split("@", 1)[1] if "@" in addr else ""
    return graph.get(sup) or (graph.get(f"{sup}@{host}") if host else None)


def settled_word(line: Mapping[str, Any], graph: Mapping[str, Any]) -> str | None:
    """How a line settled (§4.2 *Settled*), or None while it stands: *forgotten* (no record), *resumed* or *restarted*
    (a new run under the same id, its `created` after the line's `ended.at`, or a successor by `superseded_by`; an
    unattended run *restarted*), *closed*."""
    rec = graph.get(line["id"])
    if rec is None:
        return "forgotten"
    at = _instant(line["ended"].get("at"))
    sup = getattr(rec, "superseded_by", None)
    if sup:
        nxt = _successor(graph, line["id"], str(sup))
        return "restarted" if getattr(nxt, "unattended", False) else "resumed"
    created = _instant(getattr(rec, "created", None))
    ended = getattr(rec, "ended", None)
    still = isinstance(ended, Mapping) and str(ended.get("at") or "") == str(line["ended"].get("at") or "")
    if (created is not None and at is not None and created > at) or not still:
        return "restarted" if getattr(rec, "unattended", False) else "resumed"
    if getattr(rec, "state", None) == "closed":
        return "closed"
    return None


def settle(book: dict[str, Any], graph: Mapping[str, Any], now: datetime) -> bool:
    """Each line not yet settled that has settled now gets `settled: {word, at}`. True where the book changed."""
    changed = False
    for inc in book["incidents"]:
        for ln in inc["sessions"]:
            if ln.get("settled"):
                continue
            if (word := settled_word(ln, graph)) is not None:
                ln["settled"] = {"word": word, "at": stamp(now)}
                changed = True
    return changed


def shown(inc: Mapping[str, Any], now: datetime) -> bool:
    """Whether the incident's row stands: until it is dismissed, a day after its last line settled, or a week after its
    `to`, whichever comes first."""
    if inc.get("dismissed"):
        return False
    to = _instant(inc.get("to"))
    if to is not None and now - to >= KILLED_SHOWN_TO:
        return False
    lines = inc.get("sessions") or []
    marks = [ln.get("settled") for ln in lines]
    if lines and all(isinstance(m, Mapping) for m in marks):
        last = max((t for m in marks if (t := _instant(m.get("at"))) is not None), default=None)
        if last is not None and now - last >= KILLED_SHOWN_SETTLED:
            return False
    return True


def drop(book: dict[str, Any], graph: Mapping[str, Any], now: datetime) -> bool:
    """An incident leaves the file once its row is not shown and no record of the graph still holds any of its
    `(id, ended.at)` (each forgotten, or a new run having cleared its `ended`), so no session is taken twice."""

    def holds(ln: Mapping[str, Any]) -> bool:
        rec = graph.get(ln["id"])
        ended = getattr(rec, "ended", None) if rec is not None else None
        return isinstance(ended, Mapping) and str(ended.get("at") or "") == str(ln["ended"].get("at") or "")

    keep = [inc for inc in book["incidents"] if shown(inc, now) or any(holds(ln) for ln in inc["sessions"])]
    if len(keep) == len(book["incidents"]):
        return False
    book["incidents"] = keep
    return True


def standing(book: Mapping[str, Any], now: datetime) -> list[dict[str, Any]]:
    """The incidents whose row stands, as the home's `host` read carries them (`killed`)."""
    return [json.loads(json.dumps(inc)) for inc in book.get("incidents") or () if shown(inc, now)]


def rows_of(book: Mapping[str, Any], now: datetime) -> dict[tuple[str, str], str]:
    """`(address, ended.at)` → the incident's key, for each line not settled on a shown incident: the view's
    `killed_row` (§4.2 *What the clients read*)."""
    out: dict[tuple[str, str], str] = {}
    for inc in book.get("incidents") or ():
        if not shown(inc, now):
            continue
        for ln in inc["sessions"]:
            if not ln.get("settled"):
                out[(ln["id"], str(ln["ended"].get("at") or ""))] = inc["key"]
    return out


def dismiss(book: dict[str, Any], key: str, now: datetime) -> dict[str, Any] | None:
    """Set the incident's `dismissed` (the `killed_dismiss` RPC); None where no incident has that key."""
    for inc in book["incidents"]:
        if inc["key"] == key:
            if not inc.get("dismissed"):
                inc["dismissed"] = stamp(now)
            return inc
    return None


# ── the words (§4.5a *Inbox row: sessions killed*, §4.10 *What is told*) ──


def cause(inc: Mapping[str, Any]) -> str:
    """The cause every line shares: *out of memory* (each ending with `oom`), *panes gone* (each `gone`), else ""."""
    endings = [ln.get("ended") or {} for ln in inc.get("sessions") or ()]
    if endings and all(e.get("oom") for e in endings):
        return "out of memory"
    if endings and all(e.get("how") == "gone" for e in endings):
        return "panes gone"
    return ""


def notify_text(inc: Mapping[str, Any]) -> str:
    """The told line's words: *<host>: <n> sessions killed · out of memory — <k> of yours* (*1 session killed*, the
    cause as the row's, *of yours* the `attended` lines, left out at none)."""
    lines = inc.get("sessions") or []
    n = len(lines)
    words = f"{inc.get('host')}: {n} {'session' if n == 1 else 'sessions'} killed"
    if c := cause(inc):
        words += f" · {c}"
    if k := sum(1 for ln in lines if ln.get("attended")):
        words += f" — {k} of yours"
    return words
