"""Reconcile and the tick's policies (TD-108 step 1): what the host agent does every tick — observe the
panes, the stop times, the usage gate, keeping a team running (design §6), git and model reads, the reports
— as a mixin `HostAgent` inherits. Moved as written; the state it reads is the agent's.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import dataclasses
import functools
import hashlib
import inspect
import json
import os
import re
import shutil
import threading
import time
from collections.abc import Callable, Collection, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePath
from typing import Any

from sessionorc import (
    accounts,
    adapters,
    agent_common,
    branchsweep,
    builtinstore,
    cachesweep,
    containers,
    cutshort,
    director_merge,
    director_work,
    diskbook,
    endedbook,
    entryid,
    gitinfo,
    homesweep,
    hosts,
    installread,
    intake,
    keptwork,
    ledgerboard,
    ledgerreader,
    link,
    logins,
    mail,
    naming,
    paths,
    prefs_groom,
    reports,
    roomwait,
    stall,
    teamstore,
    tempsweep,
    witness,
    workorders,
    worktreesweep,
)
from sessionorc import agent_steps as steps
from sessionorc import balance as balance_mod
from sessionorc import brief as brief_mod
from sessionorc import build as build_mod
from sessionorc import cadence as cadence_mod
from sessionorc import conventions as conventions_mod
from sessionorc import gatesweep as gatesweep_mod
from sessionorc import held as held_mod
from sessionorc import killed as killed_mod
from sessionorc import ledger as ledger_mod
from sessionorc import memory as memory_mod
from sessionorc import no_lane as no_lane_mod
from sessionorc import queue as queue_mod
from sessionorc import scratch as scratch_mod
from sessionorc import screen as screen_mod
from sessionorc import seams as seams_mod
from sessionorc import settings as settings_mod
from sessionorc import settle as settle_mod
from sessionorc import stuck as stuck_mod
from sessionorc import sync as sync_mod
from sessionorc import synopsis as synopsis_mod
from sessionorc import usage as usage_mod
from sessionorc import work as work_mod
from sessionorc.agent_common import (
    BOARD_EVERY,
    BRIEF_SETTLE,
    COMPOSER_LINES,
    CONTEXT_AGAIN,
    DERIVE_EVERY,
    FILING_AFTER,
    FILL_CEILING,
    FILL_WINDOW,
    GIT_EVERY,
    IDLE_NUDGE,
    LANE_NEWS_NAMED,
    LAUNCH_KEYS,
    LEASE_TTL,
    LIMIT_DIALOG_LINES,
    LIMIT_DIALOG_TRIES,
    MODEL_EVERY,
    OPEN_TOOL_CEILING,
    ORPHAN_AFTER,
    OWED_NAMED,
    PRUNE_EVERY,
    REMOVED_GUARD_SECONDS,
    REPOS_EVERY,
    RESTART_CEILING,
    RESTART_PUSHED_CEILING,
    RESTART_WINDOW,
    RESUME_MIN,
    SCHEDULE_ASK_PAUSE,
    SCHEDULE_LATE,
    SEAT_ASK_LINGER,
    SEAT_IDLE_GRACE,
    SEAT_PR_WAIT,
    SETTLED,
    STAGE_NUDGE_EVERY,
    STALL_AFTER,
    SWEEP_DRY_S,
    TAIL_LINES,
    TECHLEAD_FILL_CEILING,
    RpcError,
    _clean,
    _cool_left,
    _duration,
    _is_branch_claim,
    _pane_title,
    _parse,
    _recent,
    _usage_checked_at,
    _usage_key,
    _without_finished_designs,
    backup_store,
    log,
)
from sessionorc.agent_ids import given_of, settle_key
from sessionorc.agent_mail import handed_list
from sessionorc.agent_spend import SEAT_EVERY, _metered_of
from sessionorc.agent_stage import switched_teams
from sessionorc.gitinfo import UNKNOWN as GIT_UNKNOWN
from sessionorc.gitinfo import changed_files, clean_and_pushed, git_info, work_left
from sessionorc.instants import instant
from sessionorc.models import (
    ALL_GRANTS,
    DEAD,
    PERSON,
    PR_CLOSED,
    RECENT_FILES,
    RECENT_LINKS,
    RECENT_PROMPTS,
    SORTER_MARK,
    SYSTEM,
    WRAPUP_PROMPT,
    Pending,
    ProgressEntry,
    Session,
    context_over_text,
    has_work,
    is_ended,
    is_live,
    lane_refs,
    now_iso,
    winding,
)
from sessionorc.tmux import PaneInfo


def _stamped(mark: dict[str, Any], stopped: dict[str, str] | None) -> dict[str, Any]:
    """A `work_waiting` mark with `stopped` as the team reads now (§6 rule 8 *A team that stopped*, TD-781): set
    for a stopped team, dropped for one that reads wound down or runs on, every other field kept."""
    bare = {k: v for k, v in mark.items() if k != "stopped"}
    return {**bare, "stopped": stopped} if stopped else bare


# a `work_waiting` mark's held part (§6 rule 8 *A team that stopped*, TD-1564): the questions on its held seats
HELD_KEYS = ("seats_held", "seats_held_by", "seats_held_at")


def _after(a: Any, b: Any, *, equal: bool = False) -> bool:
    """Whether instant `a` is later than `b` (or the same, with `equal`); False where either does not parse."""
    try:
        x, y = _parse(str(a)), _parse(str(b))
    except (TypeError, ValueError):
        return False
    return x >= y if equal else x > y


def _lane_ids(mark: dict[str, Any]) -> bool:
    """Whether a `work_waiting` mark names any reference under its `members` — lane news or a question's end; a
    held-only mark names none."""
    members = mark.get("members")
    return isinstance(members, dict) and any(isinstance(ids, list) and ids for ids in members.values())


def _asked(questions: list[Any], members: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    """A `work_waiting` mark's members with each question's reference under the name that asked it
    (§6 rule 8 *A question's end is work*, TD-274): `members` (a lane's new ids) copied, or none."""
    out = {m: list(ids) for m, ids in (members or {}).items()}
    for q in questions:
        got = out.setdefault(str(q.get("name")), [])
        if str(q.get("ref")) not in got:
            got.append(str(q.get("ref")))
    return out


FILLED_FOR = "[shiftlead] you are filled for: "
# `restarts` entries that are not the tick's restarts, left out of rule 9's note (§4.9a, TD-468): a
# person's Restart, and a team's start by a schedule or by rule 8
NOT_RESTARTS = ("person", "start", "schedule", "work")
# a built-in seat's record mark → the seat's key in a built-in set (§4.9d *The store*)
BUILTIN_SEAT_KEYS = {"techlead": "tech-lead", "sweeper": "sweeper", "prompts": "prompts", "sorter": "sorter"}
# the replays of a built-in seat or the director on a node that a node's refusal of the list makes none of (§4.9d
# *How each one runs*): rule 3's fill and rule 1's lost-brief replay, which send the launch record's list; rule 1 makes
# no crash replay of a seat, whose ending is rule 3's to fill (§6 rule 1)
NODE_LIST_REPLAYS = ("fill", "lost-brief")
# a `moving` mark left with no live session this long after it was set is cleared (§4.9e)
MOVE_STALE = timedelta(minutes=10)
# how long a node's tick waits on the home's `login_move`: a routed close, then a routed create (§4.9e, TD-2070)
MOVE_WAIT = 2 * agent_common.ACT_TIMEOUT + 30.0


def _director(s: Session) -> bool:
    """The director's record (§4.9d *How each one runs*): a seat on `prompt` with no `builtin`, whatever its state."""
    return (s.seat or {}).get("trigger") == "prompt" and not s.builtin


def _person_cleared(restarts: list[Any]) -> bool:
    """A person's restart cleared this seat's fill ceiling and no fill has come since (§6 rule 2, TD-1422):
    a `{why: person}` entry with no `fill` entry after it. Its next fill goes past the count, once."""
    whys = [e.get("why") for e in restarts if isinstance(e, dict) and e.get("why") in ("person", "fill")]
    return bool(whys) and whys[-1] == "person"


def filled_for(cause: dict[str, Any] | None) -> str | None:
    """The closing line of a manager on call's fill prompt (§6 rule 3 *A fill says why it came*,
    TD-410), in fixed words from its `seat_due`: *[shiftlead] you are filled for: <by> — <member>*, the
    question's id for `asks`, and for a tagging seat's `tag` the ids it tags, *tag — TD-801, TD-802*
    (§4.4 *An entry names its team*, TD-730). None for any other fill, which says nothing more — a
    sweep seat's `swept` among them, whose brief says what brought it (§4.9b *The sweep*, TD-1090)."""
    if not cause or not cause.get("by") or cause["by"] == "swept":
        return None
    if cause["by"] == "asks":
        what = cause.get("ask")
    elif cause["by"] == "tag":
        what = ", ".join(str(i) for i in cause.get("ids") or [])
    elif cause["by"] == "watch":
        # the director's watch (§4.9b *Woken by the home*, TD-1934): a filing fill names the asks it files, a fill for
        # ready PRs the PRs (TD-1936)
        what = ", ".join(str(i) for i in cause.get("filing") or []) or None
        if cause.get("ready"):
            what = "ready " + ", ".join(str(i) for i in cause["ready"])
    elif cause["by"] == "groom":
        # the director's groom pass (§4.9b *Grown and groomed*, TD-663): `first` is the seed's
        what = "the first pass: seed it" if (cause.get("due") or cause.get("groom")) == "first" else None
    else:
        what = cause.get("member")
    return f"{FILLED_FOR}{cause['by']}" + (f" — {what}" if what else "")


def _carry_live(reading: dict[str, Any], old: dict[str, Any]) -> None:
    """A live check in `reading` takes the `live` the same id held in `old`, the checkout's last
    reading, when the live commit is unknown (`_read_repos`, TD-516); one `old` does not hold keeps
    the `no` it was read with."""
    was = {
        str(e.get("id")): e["live"]
        for e in (old.get("ledger") or {}).get("entries") or []
        if isinstance(e, dict) and e.get("kind") == "live-check" and e.get("live") in ("yes", "no")
    }
    for e in (reading.get("ledger") or {}).get("entries") or []:
        if isinstance(e, dict) and e.get("kind") == "live-check" and str(e.get("id")) in was:
            e["live"] = was[str(e.get("id"))]


# how often a record whose only change is `shells_at` is written to disk (§4.2 *A background shell task*,
# TD-766): it moves every tick in memory, and a minute's lag on disk only matters across a restart
SHELLS_SAVE_EVERY = timedelta(minutes=1)
QUEUE_EVERY = timedelta(seconds=10)  # the Queue read at most this often with nothing moved (§4.4 *One owner*, TD-2589)
# How long after a `kill` an `exited` hook on a record a new run has taken is the killed run's own
# `SessionEnd` (TD-822): the walk saw it land within a second or two; fifteen is the walk's own wait.
KILLED_END_GRACE = 15.0
# the turns a record keeps for its turn-end reports (design §4.2 *A turn's id*, TD-1637)
TURNS_KEPT = 8
# A thread's open calls (design §4.2 *A waiter is keyed by its call*, TD-950): the last eight per thread, at
# most sixteen threads per session; a call that never ends (the tool's own id, every subagent capture) ages out.
OPEN_CALLS = 8
OPEN_THREADS = 16
# `_permission_waiting`'s thread when any thread's waiter counts
ANY_THREAD = object()
# A title's `needs-you` (§4.3 *Two gaps*), written by the state it replaces: over a turn, the tool's
# embedded shell gone quiet waiting for input; over `idle`, a confirmation shown with no turn.
TITLE_SHELL_WAITS = "the tool's shell waits for input"
TITLE_CONFIRMATION = "the tool waits for a confirmation"


def _orders(r: dict[str, Any] | None) -> list[Any]:
    """A repo reading's work orders: the board's decided lines (TD-384), then its red PRs nobody holds
    (`pr_orders`, TD-613)."""
    r = r or {}
    return [*((r.get("work_orders") or {}).get("orders") or []), *((r.get("pr_orders") or {}).get("orders") or [])]


def _order_reading(r: dict[str, Any] | None, ref: str) -> dict[str, Any] | None:
    """The reading of a repo that holds work order `ref` — `{id: order}` of its board's decided lines for a
    `board:<key>`, of its red PRs for a `pr:<n>` — or None where there is none to judge by: no reading, or one
    that carries `error` (design §6 rule 6 *save one the member itself released*, TD-1706)."""
    r = r or {}
    if ref.startswith(workorders.PREFIX):
        got = r.get("work_orders")
        bad = not isinstance(got, dict) or "error" in got or "error" in (r.get("boards") or {})
    elif ref.startswith(workorders.PR_PREFIX):
        got = r.get("pr_orders")
        bad = not isinstance(got, dict) or "error" in got or "error" in (r.get("prs") or {})
    else:
        return None
    if bad:
        return None
    return {str(o["id"]): o for o in got.get("orders") or [] if isinstance(o, dict) and o.get("id")}


def _answer(order: dict[str, Any], ref: str) -> dict[str, Any] | None:
    """A work order's answer as a `released` mark keeps it: a line's `Decided:` `{text, date}`; None for a
    `pr:<n>`, which has none (TD-1706)."""
    if not ref.startswith(workorders.PREFIX):
        return None
    d = order.get("decided") if isinstance(order.get("decided"), dict) else {}
    return {"text": str(d.get("text") or ""), "date": d.get("date")}


class _NoJoin(Exception):
    """No ledger reading to join a design's answer against (`_joined`, TD-1705): the stored fields are carried."""


NODE_CHANGES = "agent-cadence path cadence-changes.md"  # rule 12's command on a node: `ao host up`'s link (TD-1046)
SETUP_EVERY = 3600.0  # seconds between the setup notes' reads with `profiles.yml` unchanged (TD-875)
VERSION_EVERY = 3600.0  # seconds between the home's seat tool-version compares (§4.3 *An upgraded seat tool*, TD-1727)
VERSION_NOTE_EVERY = 86400.0  # seconds, wall clock: at most one tool-version note to the person a day (TD-1727)


def _versions_read(store: Path) -> tuple[datetime | None, dict[str, dict[str, dict[str, dict[str, str]]]]]:
    """`tool_versions.json` as the version pass reads it (§4.3, TD-1727): `(noted_at, versions)`, an unreadable
    file, or any part of it not shaped `{<adapter>: {<profile>: {<host>: {version, at}}}}`, read as empty."""
    try:
        got = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, {}
    if not isinstance(got, dict):
        return None, {}
    noted = instant(got.get("noted_at"))
    versions: dict[str, dict[str, dict[str, dict[str, str]]]] = {}
    for ad, profs in (got.get("versions") or {}).items() if isinstance(got.get("versions"), dict) else ():
        for prof, by_host in profs.items() if isinstance(profs, dict) else ():
            for host, v in by_host.items() if isinstance(by_host, dict) else ():
                if isinstance(v, dict) and isinstance(v.get("version"), str):
                    versions.setdefault(str(ad), {}).setdefault(str(prof), {})[str(host)] = {
                        "version": v["version"],
                        "at": str(v.get("at") or ""),
                    }
    return noted, versions


def _version_line(adapter: str, profile: str, host: str, old: str, new: str, *, own: bool) -> str:
    """One changed adapter, profile and host in the version note (§4.3 *An upgraded seat tool asks for the
    smoke*, TD-1727): the adapter's `label` in the words, its registered name in the command — the name where
    the home has no such adapter (a node's own); the default profile (`""`) said, never named."""
    try:
        label = str(adapters.get(adapter).label or adapter)
    except Exception:  # noqa: BLE001 — an unregistered (or broken) adapter is its name; the pass never raises
        label = adapter
    where = "Run it:" if own else f"Run it on {host}, from a checkout there:"
    cmd = f"`pdm run conformance {adapter} --profile {profile or '<default>'} --smoke`"
    if profile:
        about, default = f"on profile {profile}", ""
    else:
        about = "on the default profile"
        default = (
            " The default profile is the profile `profiles.yml` makes default on that host; the smoke walks it only"
            " if it has a `config_dir` set aside, else it cannot be smoked."
        )
    return (
        f"{label} {about} moved from {old} to {new} on {host}; its seats there run on a tool version no seat smoke"
        f" has passed on.{default} {where} {cmd} (one prompt and one reply of the profile)."
    )


class TickMixin:
    # -- reconcile -------------------------------------------------------------------------------
    #
    # Concurrency model: every mutation of `self.sessions` and of Session objects happens on the
    # event loop, never in a thread. Only the tmux subprocess calls run in threads, and they
    # return plain data. So a tick's reconcile step and an RPC handler can never interleave
    # inside a check-then-act sequence — the loop runs them one at a time.

    _tick_panes: dict[str, PaneInfo] = {}  # this tick's pane list (`_list_panes`)
    _first_shape_off = False  # the cut-over's marker as the last readable `settings.yml` held it (§4.9e)
    _first_shape_cut: str | None = None  # …and its date, which says whose record was made before it

    def _read_cut_over(self) -> None:
        """Whether the first shape's rules are off this tick (§4.9e *What decides which shape runs*). A file that does
        not read keeps the last reading, which `host.json` holds across a restart, so a typo after the cut-over never
        turns the lanes back on. A failed write stays on the record, for the tick's own save to carry."""
        if (doc := settings_mod.read()) is None:
            return
        cut = teamstore.cut_over(doc)
        off = cut is not None
        if off == self._first_shape_off and cut == self._first_shape_cut:
            return
        self._first_shape_off, self._first_shape_cut = off, cut
        if off:
            self._host_rec["first_shape_off"] = True
            self._host_rec["first_shape_cut"] = cut
        else:
            self._host_rec.pop("first_shape_off", None)
            self._host_rec.pop("first_shape_cut", None)
        try:
            self.host_store.save(self._host_rec)
        except OSError:
            log.warning("could not write first_shape_off to %s", self.host_store.path)

    async def _setup_notes(self) -> None:  # noqa: C901 — TD-3734
        """What a machine needs a person for before an adapter's sessions can run (design §4.3 *The person
        meets the step at setup*, TD-875): on the first tick, whenever `profiles.yml` changes, and hourly
        (what the note is about lives outside the home, so its undoing is seen without a restart), each
        adapter's `setup_note` (§4.3's optional method) is read, and a note it gives goes to the person
        **once per key** — kept in `setup_notes.json`, so a restart does not repeat it; a key of None
        (all is as wanted) forgets the adapter's, so a step undone later is said again."""
        p = paths.home() / "profiles.yml"
        try:
            seen: object = p.stat().st_mtime_ns
        except OSError:
            seen = "none"
        if seen == self._setup_seen and time.monotonic() - self._setup_read_at < SETUP_EVERY:
            steps.step_not_due()
            return
        self._setup_seen, self._setup_read_at = seen, time.monotonic()

        def read() -> list[tuple[str, dict[str, Any]]]:
            out = []
            for name in adapters.names():
                fn = getattr(adapters.get(name), "setup_note", None)
                if fn is None:
                    continue
                try:
                    got = fn()
                except Exception:  # noqa: BLE001 — one adapter's reading never holds up the tick
                    log.exception("adapter %s: setup note failed", name)
                    continue
                if got is not None:
                    out.append((name, got))
            return out

        notes = await asyncio.to_thread(read)
        store = paths.home() / "setup_notes.json"
        try:
            sent: dict[str, str] = json.loads(store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            sent = {}
        before = dict(sent)
        for name, got in notes:
            key = got.get("key")
            if key is None:
                sent.pop(name, None)
            elif sent.get(name) != key and got.get("text"):
                self._system_note(PERSON, str(got["text"]), fold=f"setup:{name}")
                sent[name] = str(key)
        if sent != before:
            store.write_text(json.dumps(sent, indent=1), encoding="utf-8")

    async def _version_notes(self) -> None:
        """The home's compare of its seats' tool versions (design §4.3 *An upgraded seat tool asks for the smoke*,
        TD-1727): the home's tick alone, at most every `VERSION_EVERY`; the pass never raises."""
        if self.mode != "home":
            return
        if time.monotonic() - self._version_read_at < VERSION_EVERY:
            steps.step_not_due()
            return
        self._version_read_at = time.monotonic()
        try:
            self._compare_versions(datetime.now(UTC))
        except Exception as e:  # noqa: BLE001 — a failed compare is a log line and the next hour's retry
            log.exception("the seat tool-version pass failed")
            steps.step_caught(e)

    def _compare_versions(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Per adapter, seat profile and host, the newest (`created`) seat record carrying a `tool_version`,
        its own and its nodes' (`_graph()`), against `tool_versions.json`'s last noted version: a first sight
        is written and says nothing; the changes go to the person in one `system` note, at most one every
        `VERSION_NOTE_EVERY` since `noted_at` (a change inside it waits, unwritten); the note is sent before
        the file is written, by a temporary file and a rename. Nothing is run; no techlead is told."""
        newest: dict[tuple[str, str, str], Session] = {}
        for r in self._graph().values():
            if not r.seat or not r.tool_version:
                continue
            key = (r.adapter, r.profile or "", r.host or self.host)
            if key not in newest or r.created > newest[key].created:
                newest[key] = r
        if not newest:
            return
        store = paths.home() / "tool_versions.json"
        noted, versions = _versions_read(store)
        if self._version_noted_at is not None:
            noted = self._version_noted_at
        lapsed = noted is None or noted > now or (now - noted).total_seconds() >= VERSION_NOTE_EVERY
        at = now.isoformat(timespec="seconds").replace("+00:00", "Z")
        wrote, changes = False, []
        for (ad, prof, host), r in sorted(newest.items()):
            held = versions.get(ad, {}).get(prof, {}).get(host)
            if held is None:
                versions.setdefault(ad, {}).setdefault(prof, {})[host] = {"version": str(r.tool_version), "at": at}
                wrote = True
            elif held["version"] != r.tool_version:
                changes.append((ad, prof, host, held["version"], str(r.tool_version)))
        if changes and lapsed:
            n = len(changes)
            lead = (
                "A seat tool changed version; the home knows of no smoke on it."
                if n == 1
                else f"{n} seat tools changed version; the home knows of no smoke on them."
            )
            lines = [_version_line(ad, p, h, old, new, own=h == self.host) for ad, p, h, old, new in changes]
            self._system_note(PERSON, lead + "\n" + "\n".join(lines), fold="tools-version")
            for ad, p, h, _old, new in changes:
                versions[ad][p][h] = {"version": new, "at": at}
            self._version_noted_at, wrote = now, True
        if not wrote:
            return
        when = self._version_noted_at or noted
        out: dict[str, Any] = {"versions": versions}
        if when is not None:
            out["noted_at"] = when.isoformat(timespec="seconds").replace("+00:00", "Z")
        tmp = store.with_name(store.name + ".tmp")
        tmp.write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, store)

    async def tick(self) -> None:
        try:
            await self._tick_pass()
        finally:  # `ended.json`, once at the tick's end where marked, so a pass that raises does not skip it (§4.6)
            await self._ended_write()
            await self._killed_write()  # `killed.json` the same way (§4.2, TD-2820)

    async def _killed_write(self) -> None:
        """Write `killed.json` where it is marked (§4.2 *The incident store*, TD-2820): a copy taken here, on the loop,
        written whole off it; a failed write is the next tick's retry."""
        if not self._killed_marked:
            return
        self._killed_marked = False
        book = copy.deepcopy(self._killed)
        try:
            await asyncio.to_thread(killed_mod.write, book)
        except OSError:
            self._killed_marked = True
            log.exception("writing killed.json failed")

    def _killed_pass(self, now: datetime) -> None:
        """The incident pass (§4.2 *A session the machine ended*, *The pass* to *Settled*, TD-2820), the home's: right
        after the records are read and the nodes' copies merged, before §6's rules and any close the stage, job or audit
        passes make, so a session that ended in a tick is taken in that tick whatever the rules then do to it. It takes
        and joins, tells, settles and drops, marks the book for the tick's write where it changed, and recomputes the
        view's `killed_row` index."""
        if self.mode != "home":
            return
        graph = self._graph()

        def opened(rec: Session) -> Any:
            return ((self._repos.get(rec.repo or "") or {}).get("prs") or {}).get("open")

        book = self._killed
        changed = killed_mod.take(book, graph, now, home=self.host, opened=opened)
        changed = killed_mod.tell(book, now) or changed
        changed = killed_mod.settle(book, graph, now) or changed
        changed = killed_mod.drop(book, graph, now) or changed
        if changed:
            self._killed_marked = True
        self._killed_rows = killed_mod.rows_of(book, now)

    async def _ended_write(self) -> None:
        """Write `ended.json` where it is marked (§4.6 *Told what finished sessions left running*, TD-2680): a copy
        taken here, on the loop, written whole off it."""
        if not self._ended_marked:
            return
        self._ended_marked = False
        book = {k: [dict(r) for r in v] for k, v in self._ended.items()}
        try:
            await asyncio.to_thread(endedbook.write, book)
        except OSError:
            self._ended_marked = True  # the next tick tries again
            log.exception("writing ended.json failed")

    async def _tick_pass(self) -> None:
        """One tick (design §4.4 *One step's fault is not the tick's*, TD-3443): its steps in order, each through
        `_step`, so that one that raises is a log line and the rest run, but for those `agent_steps.NEEDS` names as
        relying on it. A step's name is what the log and the person read."""
        now = datetime.now(UTC)
        home = self.mode == "home"
        self._steps_begin()
        self._pane_tick_begun()  # a tick that never reached the pane pass clears its gone marks (§4.1, TD-2932)
        await self._step("reading the cut-over", self._read_cut_over)
        if home:
            # first in the home's part of the tick, before any pass reads a reserve (§6 *The migration*)
            await self._step("moving the usage reserves", self._migrate_reserves)
        # the number every suite's holder reads, kept in its file (§6 *Suites at once*, TD-2591)
        await self._step("keeping the suites' limit", asyncio.to_thread, self._suites_keep)
        self._tick_panes = {}
        await self._step(steps.PANES, self._list_panes)
        panes = self._tick_panes
        await self._step("noting whose pane is whose", self._id_pass, panes)
        await self._step(steps.READ, self._read_sessions, panes, now)
        # an adopted session's run log (§4.1, TD-2855): detached, never failing the tick
        await self._step("opening an adopted session's run log", self._log_pass, panes)
        # what a gone unattended pane left is ended (§4.1, TD-2932)
        await self._step("ending what a gone pane left", self._pane_end_pass)
        # the sessions the machine ended, before any rule or close reads them (§4.2, TD-2820)
        await self._step(steps.KILLED, self._killed_pass, now)
        await self._step("stamping the tick", self._note_tick, now)
        await self._step("keeping the attention trail", self._note_attention, now)
        await self._step("telling the person's devices", self._notify_pass, now)
        await self._step("clearing the worktrees that went", self._clear_gone_kept)
        await self._step(steps.GIT, self._refresh_git, now)
        await self._step("reading the models in use", self._refresh_model, now)
        await self._step("reading the context sizes", self._refresh_context, now)
        await self._step("reading the background shells", self._refresh_shells, now, panes)
        # a login's tools shell open: its identity read again (§4.2b)
        await self._step("polling a tools shell's sign-in", self._tools_poll_due, panes)
        # a linked node's logins, for its report to the home (§4.2b, TD-2767)
        await self._step("starting the node's tools report", self._node_pass_due)
        await self._step("reading the printed links", self._refresh_links, now)
        await self._step("reading the prompts", self._refresh_prompts, now)
        await self._step("starting the reports' reading", self._due_reports, now)
        await self._step("starting the hourly sweep", self._due_sweep, now)
        await self._step("starting the temporary space's reclaim", self._due_pressure, now)
        await self._step("starting the full reading", self._due_full, now)
        await self._step("starting the memory reading", self._due_memory, now)
        if home:
            await self._step("starting the hosts' disk reading", self._due_disk_low, now)
            await self._step("keeping the container nodes", self._supervise_containers)
            await self._step("starting the day's backup", self._due_backup)
            await self._step("pruning the witness log", self._due_witness)
            await self._step("starting the cut-short writes' sweep", self._due_cutshort)
            await self._step("starting the repos' reading", self._due_repos)
            await self._step("marking the teams' balance", self._balance_marks, now)
            await self._step(steps.RED_PRS, self._red_prs, now)
            # the director's ready fields, after the orders they read (§4.4, TD-1936)
            await self._step("reading which pull requests are ready", self._ready_pass)
            # the director's daily digest, under `review: digest` (TD-1936)
            await self._step("writing the director's digest", self._director_digest, now)
            await self._step(steps.QUEUE, self._due_queue, now)
            await self._step("placing the Queue's cards", self._rank_pass, now)
            await self._step("sampling the teams' shape", self._shape_tick, now)
            # the stage pass after the cut-over, detached as the repo facts are (§4.9c, TD-2051)
            await self._step("starting the stage pass", self._stage_due)
            # after the reconcile and the stage pass's start, never waiting on one (§4.4 *An ended unattended record
            # goes by how it ended*, TD-3025)
            await self._step("forgetting the ended sessions", self._forget_ended, now)
            await self._step("starting the promotes' reading", self._due_promotes)
        await self._step("starting the usage and spend readings", self._due_usage)
        await self._step("reading the adapters' setup notes", self._setup_notes)
        await self._step("comparing the seat tools' versions", self._version_notes)  # the home's alone (§4.3, TD-1727)
        await self._step("giving the teams' stop times", self._team_stop_times, now)
        # after the cut-over the stop time clears the mark (TD-2065)
        await self._step("clearing the started marks at a stop time", self._team_stop_marks, now)
        await self._step("carrying a renamed lead to its nodes", self._carry_controllers)
        # before the wrap-up and the gate's lines, which the dialog refuses (§4.3, TD-3626)
        await self._step("closing the usage-limit dialogs", self._close_limit_dialogs)
        await self._step("stopping the sessions past their stop time", self._enforce_stop_times, now)
        # before the gate and rule 1: a move first (§4.9e, TD-2069)
        await self._step("moving a session to its next login", self._login_moves, now)
        await self._step("the usage gate", self._enforce_usage_gate, now)
        await self._step("reading which sessions work on their own", self._subagent_flips, now)
        await self._step("retiring the anchor seats", self._retire_anchors)
        # before any replay this tick supersedes a claim (TD-1462)
        await self._step(steps.WORKED, self._work_worked, now)
        # before rule 1 and the fills read that end (TD-1898)
        await self._step(steps.MANAGERS, self._finished_closed_managers, now)
        await self._step(steps.KEEP, self._keep_running, now)
        await self._step(steps.FINISHED, self._finished_pass, now)
        # rule 14 up, after rule 9's reading of who winds down (TD-1546)
        await self._step("filling a short line", self._scale_pass, now)
        await self._step("starting the scheduled teams", self._schedules, now)
        await self._step("starting a team whose work came", self._work_marks, now)
        await self._step(steps.MAIL, self._sweep_mail, now)
        # before routing around: a scaled seat's records first (§4.9, TD-1547)
        await self._step(steps.SEAT_MOVE, self._seat_move, now)
        # after the sweep: an expired ask is not moved (§4.9b, TD-1480)
        await self._step("moving a question its seat cannot answer", self._reroute_waiting, now)
        # after rule 3's pass, whose `unfillable` it reads (§6 rule 13)
        await self._step("reading the stuck work", self._stuck_pass, now)
        # a send that did not land, read every tick (§6 rule 13, TD-1498)
        await self._step("reading the sends that did not land", self._missed_pass)
        # the wake decision is re-taken every tick for a session blocked in `wait`
        await self._step("waking the waits", self._poke_waits)
        # before the doorbell, which a brief not yet typed holds off
        await self._step("typing the first prompts", self._send_first_prompts)
        await self._step("ringing the doorbells", self._ring_doorbells)
        await self._steps_tell()

    async def _list_panes(self) -> None:
        self._tick_panes = await asyncio.to_thread(self.tmux.main_panes, naming.PREFIX)

    async def _id_pass(self, panes: dict[str, PaneInfo]) -> None:
        self._id_note_panes(panes)
        self._id_flush()
        await self._id_recheck_detached()

    async def _read_sessions(self, panes: dict[str, PaneInfo], snapshot_at: datetime) -> None:
        """The tick's reading of every session: the panes' tails, then the records reconciled with them."""
        tails = await asyncio.to_thread(lambda: {sid: self.tmux.capture_tail(sid, TAIL_LINES) for sid in panes})
        # the raw composer rows of a tick-set `working` or `stalled?` alone, for the way back to `idle` (TD-1807)
        waiting = [sid for sid in panes if self._composer_candidate(self.sessions.get(sid))]
        self._composer_tails = await asyncio.to_thread(
            lambda: {sid: self.tmux.capture_tail(sid, COMPOSER_LINES, raw=True) for sid in waiting}
        )
        self._oom_hits = await self._oom_pass(panes)  # the kernel's word, for `_observe`'s one save (§4.2, TD-2818)
        try:
            self._reconcile(panes, tails, snapshot_at)
        finally:
            self._oom_hits = {}

    # -- the passes a tick starts where one is due, each detached ---------------------------------

    def _due_reports(self, now: datetime) -> None:
        if self._derive_task is None or self._derive_task.done():
            # detached for the same reason the usage refresh is: `gh` talks to the network, and the
            # tick and its push must not wait on it (review 2026-09-11)
            self._derive_task = asyncio.create_task(stall.timed("task · reports", self._derive_reports(now)))

    def _due_sweep(self, snapshot_at: datetime) -> None:
        # the hourly sweep is a detached pass (§4.6 *The disk sweep*, TD-1945): a tick that finds the last pass still
        # running, or a dry run holding its lock, starts none and leaves `_pruned_at` as it was, to try at the next
        sweeping = (self._prune_task is not None and not self._prune_task.done()) or self._sweep_lock.locked()
        quiet = (
            time.monotonic() < self._quiet_until
        )  # the minutes after a start are the pages' and the smoke's (TD-2507)
        if snapshot_at - self._pruned_at > PRUNE_EVERY and not sweeping and not quiet:
            pruned_before, self._pruned_at = self._pruned_at, snapshot_at
            live, live_ids, scratch, named = self._sweep_snapshot(snapshot_at)
            if self.mode == "home":  # a note goes 14 days after its last part is done (§4.9f *The intake*)
                pruning = asyncio.create_task(self._intake_prune(snapshot_at))
                self._bg.add(pruning)
                pruning.add_done_callback(self._bg.discard)
            # kept as a pass (TD-1506) the tick never waits on (TD-1945): `_prune_task` is what the tests drain, as
            # every `*_task` pass is drained
            self._prune_task = asyncio.create_task(
                self._sweep(snapshot_at, live, live_ids, scratch, pruned_before, named)
            )
        else:
            steps.step_not_due()

    def _due_pressure(self, now: datetime) -> None:
        pressing = self._pressure_task is not None and not self._pressure_task.done()
        if now - self._pressure_at >= timedelta(seconds=scratch_mod.PRESSURE_EVERY) and not pressing:
            self._pressure_at = now
            self._pressure_task = asyncio.create_task(self._pressure_pass(now))

    def _due_full(self, now: datetime) -> None:
        reading = self._full_task is not None and not self._full_task.done()
        if now - self._full_at >= timedelta(seconds=scratch_mod.PRESSURE_EVERY) and not reading:
            self._full_at = now  # never the pressure pass's: its reclaim can run for minutes (§4.6, TD-3460)
            self._full_task = asyncio.create_task(self._full_pass())

    def _due_memory(self, now: datetime) -> None:
        reading = self._memory_task is not None and not self._memory_task.done()
        if now - self._memory_at >= timedelta(seconds=scratch_mod.PRESSURE_EVERY) and not reading:
            self._memory_at = now  # §4.6 *Told when memory runs short*, TD-2136
            self._memory_task = asyncio.create_task(self._memory_pass())

    def _due_disk_low(self, now: datetime) -> None:
        reading = self._disk_low_task is not None and not self._disk_low_task.done()
        if now - self._disk_low_at >= timedelta(seconds=scratch_mod.PRESSURE_EVERY) and not reading:
            self._disk_low_at = now  # one detached read, never a second beside it (§4.6, TD-2083)
            self._disk_low_task = asyncio.create_task(self._disk_low_pass())

    def _due_backup(self) -> None:
        day = datetime.now().astimezone().date().isoformat()
        if day != self._backed_up and (self._backup_task is None or self._backup_task.done()):
            self._backed_up = day  # tried once a day: a failure is a log line and tomorrow's retry
            self._backup_task = asyncio.create_task(self._backup(day))

    def _due_witness(self) -> None:
        month = datetime.now(UTC).strftime("%Y-%m")
        if month != self._witness_pruned:  # the first tick of each UTC month (§4.4, TD-1386)
            self._witness_pruned = month
            try:
                if gone := witness.prune():
                    log.info("the witness log's months past the kept ones removed: %s", ", ".join(gone))
            except OSError as e:
                log.warning("pruning the witness log failed: %s", e)

    def _due_cutshort(self) -> None:
        if (
            self._cutshort_task is None or self._cutshort_task.done()
        ) and time.monotonic() - self._cutshort_at >= cutshort.EVERY:
            # what a write cut short by a stop left at the forge, at the start and each hour, in a task of its own
            # (§4.4 *What a cut-short write leaves*, TD-3205): `gh` and `git` over the network, never the tick's wait
            self._cutshort_at = time.monotonic()
            self._cutshort_task = asyncio.create_task(self._cutshort_pass(hosts.local_host().repos()))

    async def _cutshort_pass(self, roots: list[Any]) -> None:
        """Two looks `cutshort.APART` apart, one wait and no thread held for it (§4.4c)."""
        if stood := await asyncio.to_thread(cutshort.LOOK, roots):
            await asyncio.sleep(cutshort.APART)
            await asyncio.to_thread(cutshort.SWEEP, roots, stood)

    def _due_repos(self) -> None:
        if self._repos_task is None or self._repos_task.done():
            # detached as the usage refresh is: `gh` talks to the network (§4.4 *Repo facts*)
            self._repos_task = asyncio.create_task(stall.timed("task · repos", self._refresh_repos()))

    async def _due_queue(self, now: datetime) -> None:
        if self._queue_due(now):  # at ten seconds, or sooner on what it reads (§4.4 *One owner*)
            await self._queue_pass(now)

    def _due_promotes(self) -> None:
        if self._promote_task is None or self._promote_task.done():
            # detached as the repo facts are: a fetch, `gh` and a repo's own `check` (§6 *Promote*)
            self._promote_task = asyncio.create_task(self._refresh_promotes())

    def _due_usage(self) -> None:
        if self._usage_task is None or self._usage_task.done():
            # detached: a slow usage endpoint (10 s timeout) must not hold up the tick or its push
            self._usage_task = asyncio.create_task(self._refresh_usage())
        if self._spend_task is None or self._spend_task.done():
            # detached as the usage poll is: it reads transcripts (§4.4 *Usage*, TD-151); a node's
            # pass sends its turns home over the link (slice 4)
            self._spend_task = asyncio.create_task(self._refresh_spend())
        if (self._seats_task is None or self._seats_task.done()) and time.monotonic() - self._seats_at >= SEAT_EVERY:
            # once a minute, not every tick: nothing waits on the seat ledger (§4.4 *Spend per seat*); a
            # node's pass sends its turns home (TD-833)
            self._seats_at = time.monotonic()
            self._seats_task = asyncio.create_task(self._refresh_seats())

    async def _stuck_pass(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Rule 13 (design §6 *Stuck work*, TD-1496): at the home, each tick, whether open work has a live
        session able to act on it, kept as `stuck: {<key>: {since, reason, actor}}` on `host.json` for the work
        none has acted on for longer than its kind's wait — recomputed whole each tick, so an entry drops the
        tick an actor acts or the work closes. Three kinds: an open `ask` to a session (`ask:<id>`), a decided
        board line waiting on a session (`board:<key>`, `_stuck_orders`, its clock kept as `stuck_open`) and, after the
        cut-over alone, an open pull request (`pr:<repo>#<n>`, `_stuck_prs`, TD-3152). It rings
        no session and presses nothing; a surprise is a log line and the last reading stands. Where every actor
        not acting names when its reason ends, soon enough, the work's `waiting_until` is kept in memory beside it
        (`_stuck_until`), recomputed each tick and served with the reading, never stored."""
        if self.mode != "home":
            return
        until: dict[str, str] = {}
        try:
            graph = self._graph()
            old = self._host_rec.get("stuck") or {}
            old_open = self._host_rec.get("stuck_open") or {}
            new, new_open = self._stuck_orders(graph, old, old_open, now, until)
            if self._first_shape_off:  # before the cut-over no pull request is read (§6 rule 13, TD-1571)
                for mine, got in zip((new, new_open), self._stuck_prs(graph, old, old_open, now, until), strict=True):
                    mine.update(got)
            for e in stuck_mod.open_asks(graph):
                opened = _parse(e.at)
                actors, walked = [], set()
                for to in stuck_mod.ask_actors(e):  # a question passed to the director: the director's (TD-2545)
                    sid = self._newest(graph, to)
                    if sid in walked:
                        continue  # two addressees that walk to one record are one actor
                    walked.add(sid)
                    r = graph.get(sid)
                    if self._first_shape_off and stuck_mod.first_shape_record(r, self._first_shape_cut):
                        continue  # a member or seat of the first shape is no actor after the cut-over (§4.9e)
                    stamp = self._unanswered_of(graph, sid, e, now, own_state=True)
                    clock = stuck_mod.ask_idle_clock(r, e.id)
                    actors.append(
                        stuck_mod.judge(
                            r,
                            sid,
                            stamp,
                            unfillable=self.unfillable,
                            open_at=opened,
                            idle_clock=clock,
                            now=now,
                            records=graph,
                        )
                    )
                if (got := stuck_mod.reading(actors, now, mail.STUCK_ASK_AFTER)) is not None:
                    new[f"ask:{e.id}"] = got
                    stuck_mod.note_waiting(until, f"ask:{e.id}", actors, now, mail.STUCK_ASK_AFTER)
        except Exception as e:  # noqa: BLE001 — a reading: the last one stands, the next tick reads again
            log.exception("reading the stuck work failed")
            steps.step_caught(e)
            return
        until = {k: v for k, v in until.items() if k in new}
        flipped, self._stuck_until = until != self._stuck_until, until
        if new == old and new_open == old_open:
            if flipped:
                await self._push_changes()  # a row between need and *waiting* is served anew, though nothing is stored
            return
        for k, v in (("stuck", new), ("stuck_open", new_open)):
            if v:
                self._host_rec[k] = v
            else:
                self._host_rec.pop(k, None)
        try:
            self.host_store.save(self._host_rec)
        except OSError:
            log.exception("writing the home's host record failed")
        await self._push_changes()

    async def _missed_pass(self) -> None:
        """Rule 13's *A send that did not land* (design §6, TD-1498): the missed marks a session's `ao` left in this
        host agent's `$SHIFTLEAD_HOME/missed/` while no host agent answered, read every tick (empty, it costs
        nothing). At the home each mark is noted here (`_missed_note`); a node's records hold no mail, so a node
        sends its marks to the home as `missed` over its link, where each is noted as the home's own are, and
        deletes them once the home has taken them — a link that is down, or a home that refuses, leaves them for
        the next tick. The files read are deleted; one that fails to parse is left for the next tick."""
        marks, read = self._missed_marks()
        if not marks:
            return
        if self.mode == "node":
            mux = self._home_mux
            if mux is None:
                return  # no link: the marks wait for the next tick that has one
            sent = [
                {"id": sid, "at": at, "verb": verb}
                for sid, got in marks.items()
                for at, verb in got
                if stuck_mod.missed_ok(sid, at, verb)
            ]  # one the home would refuse never holds back the rest: deleted with them, never sent
            try:
                if sent:
                    await mux.request("missed", timeout=agent_common.REPORT_WRITE, marks=sent)
            except (link.LinkError, link.LinkClosed, TimeoutError) as e:
                log.warning("missed marks did not reach %s: %s", self.home, e)
                return
            for files in read.values():
                for f in files:
                    with contextlib.suppress(OSError):
                        f.unlink()
            return
        graph = self._graph()
        for sid, got in marks.items():
            self._missed_note(graph, sid, got)
            for f in read[sid]:  # each session's files once its note is sent: a raise later sends none twice
                with contextlib.suppress(OSError):
                    f.unlink()

    def _missed_marks(self) -> tuple[dict[str, list[tuple[str, str]]], dict[str, list[Path]]]:
        """This host agent's missed marks by the session each names, `(at, verb)` each, and the files read."""
        marks: dict[str, list[tuple[str, str]]] = {}
        read: dict[str, list[Path]] = {}
        d = paths.home() / "missed"
        try:
            files = sorted(f for f in d.glob("*.json") if not f.name.startswith("."))
        except OSError:
            return marks, read
        for f in files:
            try:
                got = json.loads(f.read_text())
                at, verb = str(got["at"]), str(got["verb"])
            except (OSError, ValueError, KeyError, TypeError):
                continue  # half a file, or none: left for the next tick
            sid = f.stem.rpartition("-")[0]
            if not sid:
                continue
            marks.setdefault(sid, []).append((at, verb))
            read.setdefault(sid, []).append(f)
        return marks, read

    def _missed_note(self, graph: dict[str, Session], sid: str, got: list[tuple[str, str]]) -> None:
        """The home's answer to one session's missed marks (§6 rule 13): `sid` — a graph key, a node's record's
        `id@host` — walked to its newest record (`_newest`, a seat to its fill); a live record or an empty seat is
        sent one `[system]` note naming each mark, which rings it as mail does (an empty seat's waits for its next
        fill); a walk that ends on no live record (none, an ended non-seat, or an empty seat) also tells the
        person."""
        newest = self._newest(graph, sid)
        r = graph.get(newest)
        live = r is not None and r.state not in mail._NOT_LIVE
        empty_seat = r is not None and not live and r.seat is not None and is_ended(r)
        if live or empty_seat:
            lines = [f"the host agent was not answering when you ran `ao {verb}` at {at}" for at, verb in got]
            tail = ": it may not have landed — check `ao inbox --sent` or `ao status`, and run it again if it did not"
            self._system_note(newest, "\n".join(lines) + tail, team=r.team or None)
        if not live:
            name = (r.name if r is not None else "") or naming.split_address(sid)[0]
            for at, _verb in got:
                self._system_note(
                    PERSON,
                    f"a send from {name} at {at} did not land and no session is left to run it again",
                    fold=None,  # each its own send: a one-off (§4.10 rule 2)
                )

    @staticmethod
    def _stuck_kept(
        prefix: str, old: dict[str, Any], old_open: dict[str, Any]
    ) -> tuple[set[str] | None, dict[str, dict[str, Any]]]:
        """The home's roster by name (None: it could not be read, and nothing drops for it), and the stored entries of
        one kind of work in `stuck` and `stuck_open` (`open`), without those of a repo that left the roster."""
        roster: set[str] | None
        try:
            roster = {Path(p).name for p in hosts.local_host().repos()}
        except Exception:  # noqa: BLE001 — a roster that cannot be read drops nothing
            log.exception("reading the roster for rule 13 failed")
            roster = None
        return roster, {
            m: {
                k: v
                for k, v in d.items()
                if str(k).startswith(prefix) and isinstance(v, dict) and (roster is None or v.get("repo") in roster)
            }
            for m, d in (("stuck", old), ("open", old_open))
        }

    def _stuck_prs(  # noqa: C901 — TD-3733
        self,
        graph: dict[str, Session],
        old: dict[str, Any],
        old_open: dict[str, Any],
        now: datetime,
        until: dict[str, str],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Rule 13's open pull requests, after the cut-over (design §6 rule 13 *An open pull request, after the
        cut-over*, TD-3152): the `pr:` entries of `stuck` and `stuck_open` this tick. A repo whose pull requests were
        not read keeps its entries as stored; an unserved one's are the person's and drop. Of a repo read, a pull
        request no longer open, a draft, a fork's or one a board answers' job carries drops; every other is read
        (`_stuck_pr`), unless its repo's ledger or boards are not read, whose login it is is not known, or its row has
        no readable `updated`: then nothing opens and what is stored stands. A repo the stage pass has left no reading
        of (`_pr_waits`) reports none, its clocks kept."""
        roster, kept = self._stuck_kept(stuck_mod.PR, old, old_open)
        readings = {Path(root).name: (root, v) for root, v in self._repos.items()}
        roots = queue_mod.repo_roots(self._repos)
        stuck_new: dict[str, Any] = {}
        open_new: dict[str, Any] = {}
        for name in sorted({*readings, *(v["repo"] for d in kept.values() for v in d.values())}):
            root, reading = readings.get(name, ("", None))
            prs = reading.get("prs") if isinstance(reading, dict) else None
            if roster is not None and name not in roster:
                continue
            if reading is not None and seams_mod.unserved(reading):
                continue
            if not isinstance(prs, dict) or "error" in prs or not isinstance(prs.get("open"), list):
                for m, out in (("stuck", stuck_new), ("open", open_new)):
                    out.update({k: v for k, v in kept[m].items() if v.get("repo") == name})
                continue
            waits = self._pr_waits.get(name)
            held_back = name in self.__dict__.get("_homes_held", {})  # §4.4c: all but what a session holds is elsewhere
            if held_back:
                waits = waits if waits is not None else {}
            settled = stuck_mod.board_read(reading) == "good" and stuck_mod.ledger_read(reading)
            facts = self._pr_facts(graph, root, reading, roots, now) if settled and waits is not None else None
            dirname = PurePath(root).name
            there = self._homes_elsewhere(dirname)  # type: ignore[attr-defined] — §4.4c *A claim no team made*
            for row in prs["open"]:
                n = row.get("number") if isinstance(row, dict) else None
                if not isinstance(n, int) or row.get("draft") or row.get("fork"):
                    continue
                key = stuck_mod.pr_key(name, n)
                wait = (waits or {}).get(str(n)) or {}
                if held_back:
                    mine = any(workorders.holds_pr(r, row) for r in graph.values() if r.repo == root)
                    wait = {} if mine else {"why": "elsewhere"}
                if wait.get("why") == "board":
                    continue
                # no record carries it and no session here holds it, and one of another home does, or claims its
                # entry: elsewhere for as long as that counts (§4.4c *Stuck work another home has*, 3)
                if facts is not None and not wait.get("by"):
                    mine = any(workorders.holds_pr(r, row) for r in facts["peers"].values())
                    entry = str(wait.get("offer") or facts["names"].get(n) or "")
                    theirs = there.holds_pr(row, dirname) or (bool(entry) and there.claimed(entry, dirname))
                    if theirs and not mine and not (entry and stuck_mod.holders(entry, facts["peers"], now)):
                        wait = {"why": "elsewhere"}
                stored = {m: d[key] for m, d in kept.items() if key in d}
                unread = row.get("outside") == reports.LOGIN_UNREAD or stuck_mod.pr_open_at(row.get("updated")) is None
                if unread or not settled:
                    stuck_new.update({key: stored["stuck"]} if "stuck" in stored else {})
                    open_new.update({key: stored["open"]} if "open" in stored else {})
                    continue
                if facts is None:  # no reading of what its work waits on yet: not reported, its clock kept
                    open_new.update({key: stored["open"]} if "open" in stored else {})
                    continue
                opened, got, (waiting, ends) = self._stuck_pr(graph, name, row, wait, facts, stored.get("open"), now)
                if opened is not None:
                    open_new[key] = opened
                if got is not None:
                    stuck_new[key] = got
                    if waiting:
                        until[key] = stuck_mod.iso(ends) if ends else ""
        return stuck_new, open_new

    def _pr_facts(
        self, graph: dict[str, Session], root: str, reading: dict[str, Any], roots: dict[str, str], now: datetime
    ) -> dict[str, Any]:
        """What one repo's pull requests are read with (`_stuck_pr`): its records, the entry each pull request names,
        and what of it the person already has — the entries and pull requests open questions, gates and board items
        name, and those an Inbox row of the person's names (§6 rule 13 *Left to the person*)."""
        at = str(reading.get("root") or root)
        name = str(reading.get("name") or Path(root).name)
        names = {Path(root).name, name}
        entries, numbers = self._kept.with_the_person(root, reading, names)
        return {
            "peers": {a: r for a, r in graph.items() if r.repo == root},
            "name": name,
            "names": self._kept.pr_entries(root, name, reading.get("prs")),
            "lifts": self._lifts_entries(name, reading),
            "questions": stuck_mod.person_questions(self.person_inbox, at, roots, now),
            "entries": entries | stuck_mod.asked_refs(self.person_inbox, at, roots, now),
            "prs": numbers
            | {o["pr"] for o in workorders.red_row_orders(reading, at, graph.values())}
            | stuck_mod.ci_listed(self._host_rec.get("ci_spells"), root),
        }

    def _lifts_entries(self, name: str, reading: dict[str, Any]) -> dict[int, list[str]]:
        """What each open lifts PR of a repo holds up, `<repo>#TD-n`, the one its item is drawn on first (§6 rule 13
        *its entry*): first by its card's key, else, with none on a card, the body's order."""
        out: dict[int, list[str]] = {}
        for row in (reading.get("prs") or {}).get("open") or ():
            if not (isinstance(row, dict) and row.get("lifts") and isinstance(row.get("number"), int)):
                continue
            if held := [queue_mod.qid(name, i) for i in workorders.lifts_held_up(reading, row["lifts"])]:
                index = self._kept.index(self._queue)
                first = queue_mod.first_by_key(held, index) or held[0]
                out[row["number"]] = [first, *(q for q in held if q != first)]
        return out

    def _stuck_pr(  # noqa: C901 — TD-3734
        self,
        graph: dict[str, Session],
        repo: str,
        row: dict[str, Any],
        wait: dict[str, Any],
        facts: dict[str, Any],
        prev: dict[str, Any] | None,
        now: datetime,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, tuple[bool, datetime | None]]:
        """One open pull request read (§6 rule 13): its `stuck_open` entry, its `stuck` entry while it is stuck, and
        `waiting_until`'s reading where it is drawn at *waiting*. `wait` is what the stage pass read of its work
        (`stage_job_tick.pr_waits`). Left to the person, behind a start held for room, or held by a session with its own
        question open about it, it is not read; behind running sessions (`queued`) it is read against them; each keeps
        `asked` set in its `stuck_open` entry, whose `at` the first tick of none moves."""
        n, carried = int(row["number"]), bool(wait.get("by"))
        why = str(wait.get("why") or "")
        lifts = [] if wait.get("entry") else facts["lifts"].get(n, [])  # a lifts PR names no entry itself
        first = lifts[0].rpartition("#")[2] if lifts else ""
        named = stuck_mod.own_entry(wait.get("entry") or first)  # a lifts line or a record may spell it `TD-n`
        entry = entryid.as_held(named, facts["name"]) or facts["names"].get(n, "")
        mine = {a: r for a, r in facts["peers"].items() if workorders.holds_pr(r, row)}
        holder = graph.get(str(wait.get("holder") or "")) if carried and why == "held" else None
        left = (
            why in ("person", "elsewhere", "gate")
            or (bool(entry) and entry in facts["entries"])
            or n in facts["prs"]
            or reports.another_login(row)
            or any(stuck_mod.about_pr(e, n) for e in facts["questions"])
            or (holder is not None and stuck_mod.own_question(holder, entry, n))
        )
        behind = carried or not mine  # only its own holders stand before what its next session waits for
        with_person = carried and why != "held" and any(stuck_mod.persons_own(r, graph) for r in mine.values())
        room = behind and not with_person and why == "room"
        queued = behind and not with_person and why == "queued"
        asked = left or room or queued
        opened = stuck_mod.opened(prev, repo, None, now, asked=asked) if asked or prev else None
        if left or room or with_person:
            return opened, None, (False, None)
        instants: list[Any] = [row.get("updated"), (opened or {}).get("at"), *(wait.get("at") or () if carried else ())]
        if holder is not None and wait.get("ref"):
            instants.append(stuck_mod.claim_at(holder, stuck_mod.own_entry(wait["ref"])))
        elif not carried:
            instants += [stuck_mod.pr_claim_at(r, n) for r in mine.values()]
        at = stuck_mod.pr_open_at(*instants) or now

        def one(sid: str, idle_clock: datetime | None) -> stuck_mod.Actor:
            stamp = self._unanswered_at(
                graph, sid, now, question_at=stuck_mod.iso(at), kind="ask", skip=None, own_state=True
            )
            r = graph.get(sid)
            return stuck_mod.judge(
                r, sid, stamp, unfillable=self.unfillable, open_at=at, idle_clock=idle_clock, now=now, records=graph
            )

        def ahead(h: dict[str, Any]) -> stuck_mod.Actor:
            r = graph.get(str(h["holder"]))  # its own idle start: its turns are work on what it holds
            a = one(str(h["holder"]), agent_common.idle_from(r) if r is not None else None)
            a.acting = a.acting or (r is not None and stuck_mod.own_question(r, str(h.get("entry") or ""), h.get("pr")))
            return a

        if carried and why == "held":
            actors = [one(str(wait["holder"]), at)]
        elif not carried and mine:
            actors = [one(a, at) for a in mine]
        elif queued:
            actors = [ahead(h) for h in wait.get("holders") or ()]
        else:
            reason = stuck_mod.pr_reason(wait, repo)
            actors = [stuck_mod.Actor(repo, "", repo, reason=reason, since=at, team=True)]
        after = mail.STUCK_ORDER_AFTER if carried else mail.STUCK_PR_AFTER
        got = stuck_mod.reading(actors, now, after)
        if got is None:
            return opened, None, (False, None)
        got |= {"repo": repo, "pr": n}
        if lifts:
            got["lifts_held"] = lifts
        if carried and wait.get("entry"):
            got |= {"entry": str(wait["entry"]), "stage": str(wait.get("stage") or "")}
        if queued:
            got["queued"] = True
        return opened, got, stuck_mod.waiting_until(actors, now, after)  # `(waiting, instant)`

    def _stuck_orders(  # noqa: C901 — TD-3734
        self,
        graph: dict[str, Session],
        old: dict[str, Any],
        old_open: dict[str, Any],
        now: datetime,
        until: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Rule 13's decided board lines (design §6 *Stuck work*, TD-1496): the `board:` entries of `stuck` and
        `stuck_open` this tick. A repo read against origin is read whole: each open work order's `stuck_open`
        moved (`stuck.opened`) and its actors read — its lease holders while one holds it, else its lanes'
        records, a team none of whose crew is live read whole by its `work_waiting`, *no lane takes it* where
        none does; a line no longer among its orders drops. A repo whose board fell back to the checkout closes
        only the lines it carries closed; one unread (no reading yet, or an errored board) keeps its entries
        exactly as stored; a repo that left the roster drops its entries. A line whose `Context:` entry the person
        is asked about (`stuck.asked_refs`) is not read: its `stuck_open` is still moved, with `asked` set, and it
        has no `stuck` entry. `until` gains each stuck line's `waiting_until`."""
        roster, kept = self._stuck_kept("board:", old, old_open)
        # by the root's own name (`root.name`), as each entry's `repo` and the roster read it — never the reading's
        # registry name, which need not be its directory's
        readings = {Path(root).name: (root, v) for root, v in self._repos.items()}
        roots = queue_mod.repo_roots(self._repos)
        stuck_new: dict[str, Any] = {}
        open_new: dict[str, Any] = {}
        for name in sorted({*readings, *(v["repo"] for d in kept.values() for v in d.values())}):
            root, reading = readings.get(name, ("", None))
            how = stuck_mod.board_read(reading)
            if how != "good":
                closed = stuck_mod.carried(reading) if how == "fallback" else set()
                for m, out in (("stuck", stuck_new), ("open", open_new)):
                    out.update({k: v for k, v in kept[m].items() if v.get("repo") == name and k not in closed})
                continue
            if not stuck_mod.ledger_read(reading):  # an answered entry's order is the ledger's: kept as stored
                for m, out in (("stuck", stuck_new), ("open", open_new)):
                    out.update({k: v for k, v in kept[m].items() if v.get("repo") == name and "#" in k})
            if roster is not None and name not in roster:
                continue
            teams = self._host_rec.get("teams") or {}
            peers = {a: r for a, r in graph.items() if r.repo == root}
            asked = stuck_mod.asked_refs(self.person_inbox, str(reading.get("root") or root), roots, now)
            for o in stuck_mod.orders(reading, name):
                key, ref = o["id"], o.get("ref") or o["id"]
                held = stuck_mod.holders(ref, peers, now)
                held_at = max((t for a in held if (t := stuck_mod.claim_at(peers[a], ref))), default=None)
                muted = stuck_mod.asked_about(o, asked, str(reading.get("name") or ""))
                waits = (self._board_waits.get(name) or {}).get(key.removeprefix(workorders.PREFIX)) or {}
                if not waits and not held:  # no job pass read it: another home's claim holds it (§4.4c, 3)
                    there = self._homes_elsewhere(name)  # type: ignore[attr-defined]
                    waits = {"why": "elsewhere"} if there.claimed(ref, name) else waits
                if name in self.__dict__.get("_homes_held", {}):
                    away = not held  # a home held back reads what a session here holds alone
                else:  # `unheld`: no record says whose it is, so a session here holding it comes first
                    away = waits.get("why") == "elsewhere" and not (held and waits.get("unheld"))
                if away:
                    muted = True  # another home's (§4.4c *Stuck work another home has*): its clock kept, `asked` set
                entry = stuck_mod.opened(kept["open"].get(key), name, held_at, now, asked=muted)
                open_new[key] = entry
                if muted:
                    continue  # on the person's card already, as the question about its entry (§6 rule 13)
                at = _parse(entry["at"])
                got = self._stuck_order(graph, teams, root, o, held, at, now, repo=name)
                if got is not None:
                    reading_, actors = got
                    stuck_new[key] = {**reading_, "repo": name}
                    if until is not None:
                        stuck_mod.note_waiting(until, key, actors, now, mail.STUCK_ORDER_AFTER)
        return stuck_new, open_new

    def _stuck_order(
        self,
        graph: dict[str, Session],
        teams: dict[str, Any],
        root: str,
        order: dict[str, Any],
        held: list[str],
        at: datetime,
        now: datetime,
        *,
        repo: str = "",
    ) -> tuple[dict[str, Any], list[stuck_mod.Actor]] | None:
        """One work order's `stuck` reading (§6 rule 13), with the actors it was read from: its holders while one
        holds it, else its lanes' records by team — a team none of whose crew is live read whole
        (`stuck.team_reason`) — or *no lane takes it* (no actors). After the cut-over a line nobody holds is read
        against its job instead (`_job_order`). None while it is not stuck."""
        key = order["id"]

        def one(sid: str) -> stuck_mod.Actor:
            stamp = self._unanswered_at(
                graph, sid, now, question_at=stuck_mod.iso(at), kind="ask", skip=None, own_state=True
            )
            return stuck_mod.judge(
                graph.get(sid),
                sid,
                stamp,
                unfillable=self.unfillable,
                open_at=at,
                idle_clock=at,
                now=now,
                records=graph,
            )

        def read(actors: list[stuck_mod.Actor]) -> tuple[dict[str, Any], list[stuck_mod.Actor]] | None:
            got = stuck_mod.reading(actors, now, mail.STUCK_ORDER_AFTER)
            return (got, actors) if got is not None else None

        if held:
            return read([one(a) for a in held])
        if self._first_shape_off:  # no lane is read after the cut-over: the line's job is (§4.9e *Rule 13*, TD-2539)
            return self._job_order(repo, key, at, one, read)
        lanes = stuck_mod.lane_records(root, order["entry"], graph, teams)
        if not lanes:
            got = stuck_mod.no_lane(at, now, mail.STUCK_ORDER_AFTER)
            return (got, []) if got is not None else None
        actors: list[stuck_mod.Actor] = []
        done: set[str] = set()
        for sid in lanes:
            team = graph[sid].team or ""
            if team and team in done:
                continue
            if team:
                done.add(team)
                members = [r for r in graph.values() if r.team == team]
                mark = (teams.get(team) or {}).get("work_waiting")
                if (reason := stuck_mod.team_reason(team, members, mark, key)) is not None:
                    actors.append(
                        stuck_mod.Actor(
                            team, "", team, reason=reason, since=at, team=True, until=stuck_mod.comes_back(reason)
                        )
                    )
                    continue
                actors.extend(one(a) for a in lanes if (graph[a].team or "") == team)
            else:
                actors.append(one(sid))
        return read(actors)

    def _job_order(
        self,
        repo: str,
        key: str,
        at: datetime,
        one: Callable[[str], stuck_mod.Actor],
        read: Callable[[list[stuck_mod.Actor]], tuple[dict[str, Any], list[stuck_mod.Actor]] | None],
    ) -> tuple[dict[str, Any], list[stuck_mod.Actor]] | None:
        """A decided line nobody holds, after the cut-over (§4.9e *Rule 13*, TD-2539), read against what the stage pass
        last read of its job (`_board_waits`): none while no pass has read the repo, or its job waits on the person;
        the record's holder, or the seat's one running job session, read as an actor; else the job's own reason —
        `{state: job, why}` with `repo` for *no team started* and `words` for *cannot run* — read as a team's is,
        naming no actor."""
        # a line's by its eight hex digits, an answered entry's by its `TD-n` (§4.4b)
        w = (self._board_waits.get(repo) or {}).get(key.removeprefix(workorders.PREFIX).rpartition("#")[2])
        if not isinstance(w, Mapping) or w.get("why") in (None, "person"):
            return None
        why = str(w["why"])
        if why in ("held", "busy"):
            if w.get("holder"):
                return read([one(str(w["holder"]))])
            why = "next"  # a session the reading does not name: the line is still reported
        reason: dict[str, Any] = {"state": "job", "why": why}
        if why == "no_team":
            reason["repo"] = repo
        if why == "cannot_run":
            reason["words"] = str(w.get("words") or "")
        return read([stuck_mod.Actor(repo, "", repo, reason=reason, since=at, team=True)])

    async def _team_stop_times(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Design §6 *Team stop time* (TD-146): each live, unattended session carrying a team's badge
        — members and seats, this host's and every node's — whose `run_until` is unset or later than
        its team's `teams.<team>.until` takes the team's instant, exactly as `set_stop` gives one. A
        session's own earlier stop time is kept. A record created after the instant had passed is not
        given it: a team started again after its stop time is the person's word, not a stop.
        **At the home**, whose file it is; a node's record takes it through `set_stop` over the link,
        and waits for the link when it is down."""
        if self.mode != "home":
            return
        untils = {t: v["until"] for t, v in settings_mod.teams(settings_mod.load()).items() if v.get("until")}
        if not untils:
            return
        changed = False
        for s in [*self.sessions.values(), *(r for recs in self.remote.values() for r in recs.values())]:
            inst = untils.get(s.team) if s.team else None
            if not inst or not s.unattended or not is_live(s):
                continue
            if s.run_until and _parse(s.run_until) <= _parse(inst):
                continue  # its own earlier stop time, or the team's already
            with contextlib.suppress(TypeError, ValueError):
                if _parse(s.created) >= _parse(inst):
                    continue
            if s.host == self.host:
                self._take_stop(s, inst)
                changed = True
            elif s.host in self._link_muxes:
                try:
                    await self._route_act("set_stop", {"id": self._address(s), "run_until": inst}, None, s.host)
                except Exception as e:  # noqa: BLE001 — tried again on the next tick
                    log.warning("%s: the team's stop time did not reach %s: %s", s.id, s.host, e)
        if changed:
            await self._push_changes()

    async def _team_stop_marks(self, now: datetime) -> None:
        """Design §6 *Team stop time*, *After the cut-over* (§4.9d *Started is a mark the home keeps*, TD-2065): at a
        switched team's stop time the home clears its started mark and writes `stopped: {at: <the instant>, by:
        until}` beside it, so it starts nothing more for the team until a Start. Only a mark set before the instant is
        cleared (`teamstore.stop_time_due`): one that passes on a team that is not started writes nothing, and a Start
        after it is not stopped by it again. **At the home**, whose record it is; a team that is not switched, and any
        team before the cut-over, is the first shape's (`_team_stop_times`)."""
        if self.mode != "home":
            return
        try:
            doc = settings_mod.load()
            conf = settings_mod.teams(doc) if teamstore.cut_over(doc) else {}
        except Exception as e:  # noqa: BLE001 — a policy's surprise is a log line; the next tick reads again
            log.exception("reading the teams' settings for a stop time failed")
            steps.step_caught(e)
            return
        marks = self._host_rec.get("teams")
        before = copy.deepcopy(marks)
        stopped: list[str] = []
        for team, t in conf.items():
            until = t.get("until")
            if not until or not teamstore.switched(doc, team) or not teamstore.stop_time_due(marks, team, until, now):
                continue
            if teamstore.mark_stopped(self._host_rec.setdefault("teams", {}), team, "until", str(until)):
                stopped.append(team)
        if not stopped:
            return
        try:
            self.host_store.save(self._host_rec)
        except OSError:  # the record in memory is put back, so it never says what the file does not; next tick again
            if before is None:
                self._host_rec.pop("teams", None)
            else:
                self._host_rec["teams"] = before
            log.exception("writing the home's host record failed")
            return
        for team in stopped:
            log.info("team %s reached its stop time: its started mark is cleared", team)
        await self._push_changes()

    async def _carry_controllers(self) -> None:  # noqa: C901 — TD-3734
        """The node half of a rename's carry (design §4.9 *A member renamed or removed in the definition*,
        TD-712): a node member's own record whose `controllers` still name a lead the rename succeeded,
        where `_carry` already rewrote its launch record to the new address, takes the rewrite at its
        node — `set_controllers` routed as a person's edit is (`_route_act`), since `controllers` is the
        node's field and a rewrite of the home's copy would be lost to its next report. **At the home**;
        a node whose link is down is passed over and tried again on the next tick, and a refused or lost
        act is said in the log and ends that node's pass, so a stuck link holds the tick once. The launch
        record is what makes it the carry's: a resume under another id rewrites none, so it moves no
        controller."""
        if self.mode != "home":
            return
        graph = self._graph()
        for host, recs in list(self.remote.items()):
            if host not in self._link_muxes:
                continue
            for rid, r in list(recs.items()):
                if r.state == "closed" or r.superseded_by:
                    continue
                try:
                    launch = json.loads((paths.launch_dir() / f"{rid}@{host}.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                named = launch.get("controllers") if isinstance(launch, dict) else None
                if not isinstance(named, list):
                    continue
                add: list[str] = []
                remove: list[str] = []
                for c in r.controllers:
                    if c in named:
                        continue
                    was, now, seen = self._from_host(c, host), None, 0
                    t = graph.get(was)
                    while t is not None and t.superseded_by and seen < 16:  # a lead renamed twice, too
                        now, seen = t.superseded_by, seen + 1
                        t = graph.get(now)
                    if now and self._to_host(now, host) in named:
                        add.append(now)
                        remove.append(was)
                if not add:
                    continue
                try:
                    await self._route_act(
                        "set_controllers", {"id": f"{rid}@{host}", "add": add, "remove": remove}, None, host
                    )
                    log.info("%s@%s: controllers carried across the rename: %s", rid, host, ", ".join(add))
                except Exception as e:  # noqa: BLE001 — tried again on the next tick
                    log.warning("%s@%s: the rename's controllers did not reach %s: %s", rid, host, host, e)
                    break  # the rest of this node's wait for the next tick: one stuck act, not one each

    def _team_stamp(self, team: str, unattended: bool, run_until: str | None) -> str | None:
        """What a create's `run_until` is under its team's stop time (§6 *Team stop time*): the
        earlier of the two while the team's is still ahead; its own, or none, otherwise — a start
        after the instant has passed is not stopped by it."""
        if not (team and unattended):
            return run_until
        inst = (settings_mod.teams(settings_mod.load()).get(team) or {}).get("until")
        if not inst or _parse(inst) <= datetime.now(UTC):
            return run_until
        return inst if not run_until or _parse(inst) < _parse(run_until) else run_until

    def _take_stop(self, s: Session, when: str | None) -> None:
        """A stop time given by a policy as `set_stop` gives one: a new time is a new run, so a wrap-up
        already asked is spent."""
        if when != s.run_until:
            s.wrapup_sent_at = None
        s.run_until = when
        self._save(s)

    async def _restamp_team(self, team: str, old: str | None, new: str | None) -> None:
        """A team's stop time moved or was cleared (TD-146): the live members that carry the old
        instant took it from the team, so they follow — to the new one, or to none on **Clear**. A
        member's own earlier stop time is another instant and is not touched."""
        if not old or old == new:
            return
        changed = False
        for s in [*self.sessions.values(), *(r for recs in self.remote.values() for r in recs.values())]:
            if s.team != team or s.run_until != old or not is_live(s):
                continue
            if new and not s.unattended:
                # a person took it over: a move is a policy's, and policies leave it alone (§4.2); a Clear clears
                continue
            if s.host == self.host:
                self._take_stop(s, new)
                changed = True
            elif s.host in self._link_muxes:
                try:
                    await self._route_act("set_stop", {"id": self._address(s), "run_until": new}, None, s.host)
                except Exception as e:  # noqa: BLE001 — the tick's pass gives a new instant again; a clear waits
                    log.warning("%s: the team's changed stop time did not reach %s: %s", s.id, s.host, e)
        if changed:
            await self._push_changes()

    async def _enforce_stop_times(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Stop the unattended sessions whose time is up (design §6, TD-026 gap 1).

        A session started by hand with `--unattended` used to have no stopper at all: nothing wrapped
        it up at 06:00, at a usage cap or when its token lapsed, so "start it now so I can watch it"
        meant "remember to close it yourself". A `run_until` is the general form, and the weekly run
        window (phase 3) becomes one way of setting it rather than a second mechanism.

        Two steps, in the order a person would use: at the time, the session is asked to wrap up —
        once, with the words the client gave at create, because this package must not know what a
        brief is. Then it is killed when it settles (its work is done, or it is waiting on a person
        who is not there) or when `WRAPUP_GRACE` runs out, whichever comes first. Interactive
        sessions are never touched: a stop time is a policy, and policies apply to unattended
        sessions alone (§4.2).
        """
        for s in list(self.sessions.values()):
            if not (s.unattended and s.run_until) or s.state in ("exited", "closed", "scheduled"):
                continue  # a scheduled record has nothing running to stop yet (§6 *Start time*)
            if s.id in self._unread:
                continue  # its reading failed: stopped on the first tick that reads it (§4.4, TD-3443)
            if now < _parse(s.run_until):
                continue
            if not adapters.has_agent(s.adapter):
                # a shell or a command run is typed nothing: killed at once, no wrap-up, no grace (§4.3)
                log.info("%s reached its run_until and runs no agent; stopping it", s.id)
                await self.rpc_kill(s.id, killer={"by": "tick", "why": "stop time"})
                continue
            if not s.wrapup_sent_at:
                if s.pending and s.pending.kind in ("permission", "question"):
                    # A session stopped on a dialog cannot wrap up, and typing at it would answer
                    # the dialog rather than reach the composer (`send` refuses for this reason,
                    # §4.2). Nobody is coming to answer it either — that is what unattended means —
                    # so it is stopped now rather than asked something it cannot hear.
                    log.info("%s reached its run_until on a pending %s; stopping it", s.id, s.pending.kind)
                    await self.rpc_kill(s.id, killer={"by": "tick", "why": "stop time"})
                    continue
                if self._brief_holds(s):
                    # it never began its work: nothing to wrap up, and no line goes before its brief
                    # (§4.3 *No send until it is in*, TD-1637)
                    log.info("%s reached its run_until before its brief went in; stopping it", s.id)
                    await self.rpc_kill(s.id, killer={"by": "tick", "why": "stop time"})
                    continue
                if not s.wrapup_prompt:
                    # Nothing to say, so say nothing and stop it: a stop time with no wrap-up text is
                    # still a stop time, and silently running past it is the failure this fixes.
                    log.info("%s reached its run_until with no wrap-up prompt; stopping it", s.id)
                    await self.rpc_kill(s.id, killer={"by": "tick", "why": "stop time"})
                    continue
                log.info("%s reached its run_until (%s); asking it to wrap up", s.id, s.run_until)
                try:
                    text = s.wrapup_prompt
                    if text == WRAPUP_PROMPT:
                        text = await asyncio.to_thread(self._wrapup_for, s)  # in the words of its repo (§4.4b)
                    await self._submit(s.id, adapters.get(s.adapter), text)
                except Exception:  # noqa: BLE001 — a pane that will not take a prompt is killed below
                    log.warning("%s would not take the wrap-up prompt; it will be stopped anyway", s.id)
                s.wrapup_sent_at = now_iso()
                self.store.save(s)
                await self._push_changes()
                continue
            settled = s.state in SETTLED
            if settled or now - _parse(s.wrapup_sent_at) >= agent_common.WRAPUP_GRACE:
                log.info("%s stopped after its wrap-up (%s)", s.id, "settled" if settled else "grace ran out")
                await self.rpc_kill(s.id, killer={"by": "tick", "why": "stop time"})

    async def _close_limit_dialogs(self) -> None:
        """Close the tool's usage-limit dialog on an unattended session (design §4.3 *The limit's dialog*, §9
        invariant 6, TD-3626), whatever its state but `needs-you`: one key a tick, `LIMIT_DIALOG_TRIES` in all, then
        it is left to the person. The record's state does not move, `limited` being the hook's word. A person's
        session is never pressed."""
        for s in list(self.sessions.values()):
            adapter = adapters.find(s.adapter)
            if getattr(adapter, "limit_dialog", None) is None or not self._limit_dialog_reach(s):
                continue
            typing = self._typing[s.id]
            if typing.locked():
                continue  # a typist holds the pane: the next tick looks again
            async with typing:
                await self._close_limit_dialog(s, adapter)

    def _limit_dialog_reach(self, s: Session) -> bool:
        """Whether the tick may press the key that closes a usage-limit dialog on this record."""
        if not s.unattended or s.state in ("exited", "closed", "scheduled", "needs-you"):
            return False
        return s.id not in self._unread and not self._on_a_dialog(s)

    async def _close_limit_dialog(self, s: Session, adapter: Any) -> None:
        """One tick's look at one pane, under its typing lock: a reading with the pane out of copy mode, then the
        key only where that reading still shows the dialog."""
        sid = s.id
        held = self._limit_dialogs.get(sid)
        tail = await asyncio.to_thread(self.tmux.capture_tail, sid, LIMIT_DIALOG_LINES, raw=True)
        if not tail:
            return  # a pane that cannot be read is no try
        if adapter.limit_dialog(tail) is None:
            await self._limit_dialog_gone(s)
            return
        if held and held["tries"] >= LIMIT_DIALOG_TRIES:
            await self._limit_dialog_left(s, adapter, held)
            return
        await asyncio.to_thread(self.tmux.leave_copy_mode, sid)
        tail = await asyncio.to_thread(self.tmux.capture_tail, sid, LIMIT_DIALOG_LINES, raw=True)
        key = adapter.limit_dialog(tail) if tail else None
        if key is None or self.sessions.get(sid) is not s or not self._limit_dialog_reach(s):
            return  # it moved while the screen was read: the next tick looks again
        held = self._limit_dialogs.setdefault(sid, {"tries": 0, "text": None})
        held["tries"] += 1
        await asyncio.to_thread(self.tmux.send_key, sid, key)
        log.info("%s: closing its usage-limit dialog (try %d of %d)", sid, held["tries"], LIMIT_DIALOG_TRIES)
        reader = getattr(adapter, "composer", None)
        if reader is None:
            return

        async def back() -> bool:
            rows = await asyncio.to_thread(self.tmux.capture_tail, sid, COMPOSER_LINES, raw=True)
            return reader(rows) is not None

        if await self._poll(back, agent_common.SUBMIT_SECONDS):
            await self._limit_dialog_gone(s)

    async def _limit_dialog_left(self, s: Session, adapter: Any, held: dict[str, Any]) -> None:
        """The tries spent and the dialog still up: one line logged, and a `limited` record says so."""
        if not held.get("left"):
            held["left"] = True
            log.warning("%s: its usage-limit dialog did not close in %d tries", s.id, LIMIT_DIALOG_TRIES)
        words = f"{getattr(adapter, 'label', s.adapter)}'s usage-limit dialog is up: answer it in the terminal"
        if s.state == "limited" and s.pending and s.pending.kind == "limit" and s.pending.text != words:
            held["text"] = s.pending.text
            s.pending = dataclasses.replace(s.pending, text=words)
            self._save(s)
            await self._push_changes()

    async def _limit_dialog_gone(self, s: Session) -> None:
        """The dialog is off the screen: the count starts again, and the tool's own words come back to a record
        that was told to answer it."""
        held = self._limit_dialogs.pop(s.id, None)
        if held and held["text"] and s.state == "limited" and s.pending and s.pending.kind == "limit":
            s.pending = dataclasses.replace(s.pending, text=held["text"])
            self._save(s)
            await self._push_changes()

    async def _enforce_usage_gate(self, now: datetime) -> None:  # noqa: C901 — TD-3733
        """Pause the unattended sessions of a profile whose usage crossed a line, and resume them
        when every window is back under (design §6 *Usage gate*, TD-100).

        The lines come from the person's reserves in `settings.yml`, read here on every tick, and
        the windows from the profile's last good usage reading — a failed poll keeps the last one,
        and a profile with no reading at all neither pauses nor resumes anything. A pause is a
        **send, not a kill**: the mark `gated` is written the tick the line is crossed, the record's
        `pause_prompt` is typed once and retried every tick until it lands (`sent_at`), and a session
        sitting on a permission or a question is not typed at — waiting on a dialog, it is consuming
        nothing, so the mark stands and the send lands after the dialog clears. The resume is the
        `resume_prompt`, typed when every window is under its line and no sooner than `RESUME_MIN`
        after the pause; the mark goes with it. Interactive sessions are never gated: a session a
        person took over loses its mark on the next tick, with nothing typed.

        A session carrying a team's badge whose team has a **reserve priority** (`teams.<team>.
        reserve`, TD-146) pauses at its profile's line lowered by that much, on every window with a
        reserve, and its mark carries `team_extra: {team, n}` so the card can say which line it was."""
        whole = settings_mod.load()
        changed = False
        for s in list(self.sessions.values()):
            if s.id in self._unread:
                continue  # its reading failed: gated or resumed on the first tick that reads it (§4.4, TD-3443)
            if not s.unattended or s.state in ("exited", "closed", "scheduled") or not adapters.has_agent(s.adapter):
                if s.gated:
                    s.gated = None  # the gate's reach is unattended, live agents alone (§9 invariant 5, §4.3)
                    self.store.save(s)
                    changed = True
                continue
            by_label = self._gate_reserves(whole, s.profile)
            windows = self._gate_windows(s.profile, now, whole)
            if windows is None and by_label:
                continue  # no reading: the last word stands, whatever it was (§6: a failure never gates)
            extra = settings_mod.team_extra(whole, s.team)
            rows = settings_mod.lines(by_label or {}, windows, now, extra)
            over = settings_mod.crossed(rows)
            if over is not None:
                mark = {
                    "profile": s.profile,
                    "label": over["label"],
                    "pct": over["pct"],
                    "line": over["line"],
                    "since": (s.gated or {}).get("since") or now_iso(),
                    "next": over["next"],
                    "resets": over["resets"],  # so a card can say *resets* when `next` is the reset
                    "sent_at": (s.gated or {}).get("sent_at"),
                    **({"team_extra": {"team": s.team, "n": extra}} if extra else {}),
                    "switched": logins.switched(),
                }
                if account := self._account_key(s.profile):
                    mark["account"] = account  # whose reserve was read: every text names it (§4.2)
                if projected := over.get("projected"):
                    mark["projected"] = projected
                    # the instant the window was last read, which each text counts *last read* from
                    mark["read_at"] = (
                        (now - timedelta(seconds=float(projected.get("age") or 0)))
                        .astimezone(UTC)
                        .replace(microsecond=0)
                        .isoformat()
                        .replace("+00:00", "Z")
                    )
                was = s.gated or {}
                if (
                    was.get("projected")
                    and mark.get("projected")
                    and (was.get("label"), was.get("line"), was.get("account"))
                    == (mark["label"], mark["line"], mark.get("account"))
                    and abs(float(was.get("pct") or 0) - float(mark["pct"] or 0)) < 1
                ):
                    mark = was  # a projection grows by the second: rewrite the mark only as it moves a point
                if mark != s.gated:
                    if not s.gated:
                        log.info("%s paused by the usage gate: %s %s %s%% >= %s%%", s.id, s.profile,
                                 over["label"], over["pct"], over["line"])  # fmt: skip
                    s.gated = mark
                    self.store.save(s)
                    changed = True
                # the pause line waits for the brief (§4.3 *No send until it is in*): `sent_at` stays unset,
                # so it is tried again once the brief is in, and a gate that ends first sends no line
                pause_due = not s.gated.get("sent_at") and s.pause_prompt and not self._brief_holds(s)
                pause_due = pause_due and s.builtin != SORTER_MARK  # no half-done work to hand over (§4.9f)
                if pause_due and not self._on_a_dialog(s):
                    try:
                        await self._submit(s.id, adapters.get(s.adapter), s.pause_prompt)
                    except Exception:  # noqa: BLE001 — retried on the next tick (§6)
                        log.warning("%s would not take the pause prompt; retrying next tick", s.id)
                    else:
                        s.gated = {**s.gated, "sent_at": now_iso()}
                        self.store.save(s)
                        changed = True
                continue
            if not s.gated:
                continue
            if now - _parse(s.gated["since"]) < RESUME_MIN:
                continue
            if any(row["label"] == s.gated.get("label") and row.get("unknown") == "rate" for row in rows):
                continue  # §6: a pause ends on a reading, never on an old one that has no rate to project by
            if s.gated.get("sent_at") and s.resume_prompt:
                if self._on_a_dialog(s):
                    continue
                try:
                    await self._submit(s.id, adapters.get(s.adapter), s.resume_prompt)
                except Exception:  # noqa: BLE001 — the mark stands and the resume is tried again
                    log.warning("%s would not take the resume prompt; retrying next tick", s.id)
                    continue
            log.info("%s resumed by the usage gate", s.id)
            s.gated = None
            self.store.save(s)
            changed = True
        self._projection_notes(whole, now)
        if changed:
            await self._push_changes()

    def _gate_windows(self, profile: str, now: datetime, whole: dict[str, Any]) -> list[dict[str, Any]] | None:
        """The gate's **one reader** (§6 *A reading the gate can no longer trust*, TD-233 slice 4):
        the profile's windows as the gate reads them — the reading, or past `usage.max_age` its
        projection (`usage.project`) — which the gate's pass, `_profile_gated` and `gate` all ask, so
        a profile paused on a projection is not restarted or filled the next tick. A metered
        profile's windows are its spend, which does not age, and are never projected."""
        reading = self._gate_reading(profile)
        windows = reading.get("windows")
        if windows is None or self._is_metered(profile):
            return windows
        return usage_mod.project(windows, now, settings_mod.max_age(whole), reading.get("fetched"))

    def _gate_reading(self, profile: str) -> dict[str, Any]:
        """The reading the gate judges `profile` by: its own copy, else its **account's** (TD-456).
        A copy is kept only under a profile a live session runs under (the chip's rule, TD-073), so a
        team wound down while a person's session keeps the account read would start under its own
        profile with *no reading*, which is no gate. A metered profile's reading is its own spend."""
        own = self._usage.get(profile)
        if own is not None or self._is_metered(profile):
            return own or {}
        # the profile's own tool first — the adapter of a record under it — so another tool's
        # account of the same name is never read for it; every polling adapter only for a profile no
        # record names
        mine = list(dict.fromkeys(s.adapter for s in self.sessions.values() if s.profile == profile))
        for name in mine or adapters.names():
            if name not in adapters.names():
                continue
            ad = adapters.get(name)
            if not getattr(ad, "usage_for", None):
                continue
            key, account = _usage_key(ad, name, profile)
            if (acct := self._usage_acct.get(key)) is not None:
                return {**acct, "account": account, "tool": str(getattr(ad, "label", "") or name)}
        return {}

    def _projection_notes(self, whole: dict[str, Any], now: datetime) -> None:  # noqa: C901 — TD-3734
        """The person's two FYI notes on an old reading (§6 *A reading the gate can no longer
        trust*): *pausing on a projection*, once per account while a pause on a projection stands,
        and *usage unknown*, once per account per day, for a window with a reserve that is unknown
        (no rate to project by, or past its reset for longer than `max_age`) while its unattended
        sessions work. Neither under `max_age: off`."""
        limit = settings_mod.max_age(whole)
        if limit is None:
            self._projection_noted.clear()
            return
        paused: dict[str, dict[str, Any]] = {}
        unknown: dict[str, tuple[dict[str, Any], int]] = {}
        for s in self.sessions.values():
            if not s.unattended or s.state in ("exited", "closed", "scheduled"):
                continue
            name = self._usage_name(s.profile)
            if (s.gated or {}).get("projected"):
                paused.setdefault(name, s.gated)
            if s.state != "working":
                continue
            by_label = self._gate_reserves(whole, s.profile) or {}
            for row in settings_mod.lines(by_label, self._gate_windows(s.profile, now, whole), now):
                gone = self._unknown_for(row, now)
                if gone is not None and gone >= limit:
                    got = unknown.get(name)
                    unknown[name] = ({**row, "for": gone}, (got[1] if got else 0) + 1)
                    break
        for name in [n for n in self._projection_noted if n not in paused]:
            self._projection_noted.discard(name)
        for name, mark in paused.items():
            if name in self._projection_noted:
                continue
            self._projection_noted.add(name)
            pr = mark["projected"]
            self._system_note(
                PERSON,
                f"pausing on a projection: no reading of {name} for {_span(pr['age'])} — projected "
                f"{mark['label']} {mark['pct']:g}% ≥ {mark['line']}%, from {pr['from']}% at {pr['rate']:g} a hour. "
                "The pause ends on a reading under the line, at the window's reset, or when max_age or a "
                "reserve is moved (design §6 Usage gate).",
                fold=f"projection:{name}",
            )
        today = now.date().isoformat()
        for name, (row, n) in unknown.items():
            if self._unknown_noted.get(name) == today:
                continue
            self._unknown_noted[name] = today
            self._system_note(
                PERSON,
                f"usage unknown for {_span(row['for'])}: {name} {row['label']} (was {row['pct']}%), "
                f"{n} unattended session{'s' if n != 1 else ''} working — the gate cannot see this window, "
                "so it pauses nothing on it (design §6 Usage gate).",
                fold=f"usage-unknown:{name}:{row['label']}",
            )

    @staticmethod
    def _unknown_for(row: dict[str, Any], now: datetime) -> float | None:
        """How long, in seconds, a gate row has been unknown: its reading's age for `rate`, the
        time since its reset for `reset`; None for a row the gate can read."""
        if row.get("unknown") == "rate":
            return float(row.get("age") or 0)
        if row.get("unknown") == "reset" and (t := instant(row.get("resets"))) is not None:
            return (now - t).total_seconds()
        return None

    def _usage_name(self, profile: str) -> str:
        """The account's name as the chip prints it, *Claude · paul*, else the profile's own."""
        reading = self._usage.get(profile) or {}
        tool, account = reading.get("tool"), reading.get("account")
        return f"{tool} · {account}" if tool and account else str(account or profile)

    async def _subagent_flips(self, now: datetime) -> None:
        """A live subagent goes stale at `STALL_AFTER` with no event to say so (design §4.2 *Working
        on its own*, TD-734): each record's last `subagents_live` is kept, and a record whose reading
        flipped since the last tick is pushed, so the card leaves *working* without waiting for a change.
        A background shell's reading is one with it (`on_its_own`, TD-766): it goes stale at `SHELL_WAIT`."""
        records = [*self.sessions.values(), *(r for recs in self.remote.values() for r in recs.values())]
        flipped = False
        seen: dict[str, bool] = {}
        for r in records:
            key = self._address(r)
            seen[key] = live = agent_common.on_its_own(r, now)
            flipped = flipped or self._subagents_were.get(key, live) != live
        self._subagents_were = seen
        if flipped:
            await self._push_changes()

    def _rules_reach(self, s: Session) -> bool:
        """Whether rules 1, 3, 4 and 5 act on `s`: on every record before the cut-over, and after it only on a built-in
        seat's or the director's, never a member's or a stage's or an audit's session (§4.9e)."""
        return not self._first_shape_off or bool(s.builtin) or (s.seat or {}).get("trigger") == "prompt"

    async def _keep_running(self, now: datetime) -> None:  # noqa: C901 — TD-3733
        """Design §6 *Keeping a team running* (TD-103): rule 1, the crash restart; rule 2, the wanted
        restart; rule 3, the seats; rule 4, the idle nudge; rule 5, the context bound (TD-190);
        rule 6, new work in a lane (TD-195).
        **The restarts run at the home** (§4.4a: policies that start run at the home), over this
        host's records and every node's — a member on a host whose link is down is left as it is and
        looked at again on the next tick, refused rather than queued. **Each record's pass is
        isolated**: one's exception is logged and the tick goes on to the next."""
        if self.mode != "home":
            return
        records = [*self.sessions.values(), *(r for recs in self.remote.values() for r in recs.values())]
        try:
            await self._personal_pass(now)  # parts not filed yet, and notes that named Personal (§4.9f, TD-3640)
        except Exception:  # noqa: BLE001 — a note that cannot be read never costs the seats theirs
            log.exception("the Personal pass failed")
        try:
            await self._join_orders()  # a design's answer routed against the records as they are now (TD-1705)
        except Exception:  # noqa: BLE001 — the join's surprise is a log line; the rules run on the stored orders
            log.exception("joining the work orders failed")
        self._login_read = None  # read again for this pass, at the first ended built-in seat that asks (TD-2507)
        try:
            await self._director_notes(now)  # the director's notes that closed (§4.9b *What closes them*, TD-1934)
        except Exception:  # noqa: BLE001 — one pass's read never costs the seats theirs
            log.exception("the director's notes pass failed")
        if self._first_shape_off:
            await self._sorter_write(records)  # whether or not any team is started (§4.9d, TD-3636)
        for s in records:
            if s.host == self.host and s.id in self._unread:
                continue  # its reading failed: no rule acts on a state that is not this tick's (§4.4, TD-3443)
            try:
                if s.builtin == SORTER_MARK and s.host == self.host:
                    # its own rule alone: no rule restarts, moves, nudges or ceilings it (§4.9f, TD-3636)
                    await self._sorter_pass(s, now, records)
                    continue
                self._released_prune(s)  # every record of the repo, at work or not (TD-1706)
                await self._scheduled_start(s, now)
                if not self._first_shape_off and await self._extra_drop(s):
                    continue  # an extra a lowered max dropped: no rule restarts or fills it (§4.9, TD-1545)
                if not self._first_shape_off and await self._scale_down(s, now):
                    continue  # an extra out of work, back to held: never restarted (§6 rule 14, TD-1546)
                ruled = self._rules_reach(s)  # after the cut-over, a built-in seat's record or the director's (§4.9e)
                if ruled:
                    await self._crash_restart(s, now)
                if not self._first_shape_off:
                    await self._extra_hold(s, now)  # an extra's exit no rule restarts: held (TD-1547)
                if ruled and await self._lost_brief(s, now):
                    continue  # replayed: the record is the closed run's, and no other rule acts on it now
                if not self._first_shape_off:
                    await self._wanted_restart(s, now)
                if ruled:
                    await self._seat_pass(s, now, records)
                    await self._sit_out_close(s)
                else:
                    self.unfillable.pop(s.id, None)  # rule 3 does not read it, so no word of why it would not fill
                if not self._first_shape_off:
                    await self._brief_restart(s, now)  # first: a member it restarts is typed nothing else
                if ruled:
                    await self._idle_nudge(s, now)
                    await self._idle_open(s, now)
                    await self._context_line(s, now)
                elif s.idle_open:
                    s.idle_open = None  # rule 4 no longer reads this member, so its *idle · open work* goes
                    self._save(s)
                    await self._push_changes()
                if not self._first_shape_off:  # rules 10, 11 and 6 act on no member after the cut-over (§4.9e)
                    await self._cadence_line(s, now)
                    await self._held_line(s, now)
                    await self._lane_news(s, now)
            except Exception:  # noqa: BLE001 — one record's failure is never the tick's (§6)
                log.exception("%s: the keep-running pass failed", self._address(s))
        if (
            self._seat_count_task is None or self._seat_count_task.done()
        ) and now - self._seat_counted_at > DERIVE_EVERY:
            # detached, as the reports are: `gh` talks to the network, and the tick must not wait on it
            self._seat_counted_at = now
            self._seat_count_task = asyncio.create_task(self._count_seats(records))
        first_shape = not self._first_shape_off  # rules 7, 10, 11 and 12's readings run on no team after it (§4.9e)
        if (
            first_shape
            and (self._cadence_task is None or self._cadence_task.done())
            and now - self._cadence_read_at > DERIVE_EVERY
        ):
            self._cadence_read_at = now  # rule 10: the script talks to GitHub, so detached as well
            self._cadence_task = asyncio.create_task(self._cadence_pass(records))
        if (
            first_shape
            and (self._conventions_task is None or self._conventions_task.done())
            and now - self._conventions_read_at > DERIVE_EVERY
        ):
            self._conventions_read_at = now  # rule 12: the script runs git, so detached as well
            self._conventions_task = asyncio.create_task(self._conventions_pass(records))
        if (self._sweep_task is None or self._sweep_task.done()) and time.monotonic() >= self._quiet_until:
            today = now.astimezone(UTC).date()
            if any(gatesweep_mod.due(self._swept_on.get(r), today) for r in self._repos):
                # the event runner (TD-1376): the sweep asks the forge and opens PRs, so detached as well
                self._sweep_task = asyncio.create_task(self._sweep_pass(today))
        if (
            first_shape
            and (self._held_task is None or self._held_task.done())
            and now - self._held_read_at > DERIVE_EVERY
        ):
            self._held_read_at = now  # rule 11: one `gh pr view` a merged PR, so detached as well
            self._held_task = asyncio.create_task(self._held_pass(records, now))
        if (
            first_shape
            and (self._brief_task is None or self._brief_task.done())
            and now - self._brief_read_at > DERIVE_EVERY
        ):
            self._brief_read_at = now
            self._brief_task = asyncio.create_task(self._brief_pass(now))
        if (
            self.mode == "home" and (self._defs_task is None or self._defs_task.done())
        ) and now - self._defs_read_at > DERIVE_EVERY:
            # a hand edit of the definition files is committed on the reports' cadence (§4.9), detached
            self._defs_read_at = now
            self._defs_task = asyncio.create_task(self._commit_defs("edited by hand"))

    async def _brief_pass(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Rule 7's mark (design §6 *Keeping a team running*, TD-217 slice 3): each live record of
        this host with a `brief` has its sources read again as merged, in a thread; a difference
        that has stood `BRIEF_SETTLE` with the same blob ids writes `brief_changed: {at, paths}`,
        and files that read as recorded again take it away. A node's member is not read: its files
        are that host's (as the replay, slice 2)."""
        live = [s for s in self.sessions.values() if s.brief and is_live(s)]
        try:
            read = await asyncio.to_thread(lambda: {s.id: brief_mod.changed(s.brief) for s in live})
        except Exception:  # noqa: BLE001 — a failed read is no mark, never the tick's
            log.exception("the brief pass failed")
            return
        for sid in [k for k in self._brief_differs if k not in read]:
            del self._brief_differs[sid]
        dirty = False
        for s in live:
            if self.sessions.get(s.id) is not s or not is_live(s):
                continue  # forgotten, replaced or ended while the files were read: never saved back
            paths, shas, whole = read[s.id]
            if not whole:
                continue  # a source not read this time says nothing: the mark and the settle stand
            if not paths:
                self._brief_differs.pop(s.id, None)
                if s.brief_changed is not None:
                    s.brief_changed, dirty = None, True
                    self._save(s)
                continue
            was = self._brief_differs.get(s.id)
            if was is None or was[0] != shas:  # a new difference, or another merge: the settle restarts
                self._brief_differs[s.id] = was = (shas, now)
            if now - was[1] >= BRIEF_SETTLE and (s.brief_changed or {}).get("paths") != paths:
                s.brief_changed, dirty = {"at": was[1].isoformat().replace("+00:00", "Z"), "paths": paths}, True
                self._save(s)
        if dirty:
            await self._push_changes()

    @staticmethod
    def _extra_seat(s: Session) -> bool:
        """An extra of a seat (§4.9 *Scaling with the work*): a record carrying both `seat` and `scale`."""
        return s.seat is not None and isinstance(s.scale, dict)

    def _owes_reading(self, s: Session) -> bool:
        """Whether an extra seat holds what it was filled for (§6 rule 1, TD-1547): unread mail, or an open
        question addressed to it (`asks_waiting`: a copy or one it passed up is not; a reader's `pr` ask is)."""
        return bool(s.unread() or s.asks_waiting(home=self.host))

    def _crashed(self, s: Session, now: datetime) -> bool:
        """Rule 1's test: a supervised, unattended member that is not a seat — an extra seat excepted while it
        holds unread mail or an unanswered ask (`_owes_reading`, §4.9, TD-1547) — `exited` by a
        **natural exit** — `pane` true, the tool left on its own; a kill takes the pane and is a
        person's or a controller's act, never undone — with no declaration, no wrap-up asked, no
        stop time passed, not gated, not suspended, and not already at its ceiling or superseded."""
        return bool(
            s.supervised
            and s.unattended
            and (s.seat is None or (self._extra_seat(s) and self._owes_reading(s)))
            and s.state == "exited"
            and s.pane
            and not s.out_of_work
            and not s.restart_wanted
            and not winding(s)
            and not (s.run_until and now >= _parse(s.run_until))
            and not s.gated
            and not s.suspended
            and not s.restart_ceiling
            and not s.superseded_by
            and not s.moving
            and not s.sit_out
            and not work_mod.sat_out(s)
            and not self._profile_gated(s.profile, now, s.team)
            and not self._just_restarted(s, now)
        )

    @staticmethod
    def _just_restarted(s: Session, now: datetime) -> bool:
        """Whether the tick's last restart of `s` succeeded less than `RESTART_SETTLE` ago (TD-186):
        the record is the new run, whatever the ending run it replaced reports meanwhile."""
        last = s.restarts[-1] if s.restarts and isinstance(s.restarts[-1], dict) else None
        return bool(last and not last.get("error") and _recent(last.get("at"), now, agent_common.RESTART_SETTLE))

    def _profile_gated(self, profile: str, now: datetime, team: str = "") -> bool:
        """Whether `profile` is over a usage line now (`_profile_over`'s reading, as a yes or no)."""
        return self._profile_over(profile, now, team) is not None

    def _profile_over(self, profile: str, now: datetime, team: str = "") -> dict[str, Any] | None:
        """The window `profile` is over its usage line in now, or None (§6 *Usage gate*): the gate's own
        reading — the row `settings.crossed` names, with its `resets` — for a record the gate no longer
        marks (it clears `gated` on an exited one), so a policy does not restart or fill into a pause.
        No reading is no gate, as at the gate (a failure never gates).
        `team` is the record's: its reserve priority lowers the line exactly as it does at the gate
        (TD-146), or a teamed member would be restarted at 65% and paused on the next tick."""
        whole = settings_mod.load()
        windows = self._gate_windows(profile, now, whole)
        if windows is None:
            return None
        by_label = self._gate_reserves(whole, profile) or {}
        extra = settings_mod.team_extra(whole, team)
        return settings_mod.crossed(settings_mod.lines(by_label, windows, now, extra))

    async def _crash_restart(self, s: Session, now: datetime) -> None:
        """Rule 1 (design §6 *Keeping a team running*): restart a member that crashed by replaying
        its launch record — `create` again with what the last supervised create was handed, never
        the definition re-read — which supersedes the record in place under its name (§4.1). Each
        attempt is appended to `restarts` and the list is carried onto the new record, so the count
        survives the restart it counts; a replay that fails keeps its entry with `error` and counts
        all the same, so an unrepairable record reaches the ceiling within three ticks. At
        `RESTART_CEILING` inside `RESTART_WINDOW` the tick writes `restart_ceiling` and stops: the
        session is a person's."""
        if not self._crashed(s, now):
            return
        if s.host != self.host and s.host not in self._link_muxes:
            return  # its link is down: left as it is, looked at again next tick (§4.4a)
        recent = agent_common._counted(s.restarts, now)
        if len(recent) >= RESTART_CEILING:
            s.restart_ceiling = {"at": now_iso(), "count": len(recent)}
            log.warning("%s: %d restarts in %s — the ceiling; it is a person's now", s.id, len(recent), RESTART_WINDOW)
            self._save(s)
            await self._push_changes()
            return
        if await self._start_refused(s):
            return  # nothing replayed, nothing counted: taken again once the server is the unit's (§4.1, TD-2514)
        log.info("%s exited on its own with nothing declared: restarting it (%d in the window)", s.id, len(recent) + 1)
        await self._replay(s, "crash", keep_mail=True)

    async def _extra_hold(self, s: Session, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Held is an extra's one non-live state (§4.9 *Scaling with the work*, §6 rule 1, TD-1547): an extra — a
        seat's or a line's — whose run ended by a road no rule restarts is closed back to held by the next tick, its
        `scale.last` saying which: a kill (no pane), a natural exit past `RESTART_CEILING`, a wrap-up's exit or a
        stop, and an extra seat's natural exit with nothing waiting on it (rule 1 restarts it only while it owes a
        reading, `_owes_reading`). Mail left on it is the mover's (`_seat_move`). Left as it stands: one rule 1
        restarts (`_crashed`), one whose git is not known clean (for a person to read, as `_extra_drop` and
        `_scale_down` leave one), and one held by another road — gated, suspended, being dropped, superseded, just
        restarted, and a natural exit (pane kept) with a restart wanted (rule 2's) or its profile paused (rule 1's
        once the pause ends); a kill waits on neither, since no rule replays it, and nor does a `winding` record,
        since rules 1 and 2 pass over one (§4.9a, TD-2713): it is held *exited after a wrap-up*. A worker
        extra that declared out of work is rule 14's (`_scale_down`, before this). This home's records alone."""
        if not isinstance(s.scale, dict) or s.state != "exited" or s.host != self.host:
            return
        if s.superseded_by or s.scale.get("drop") or self._just_restarted(s, now) or self._crashed(s, now):
            return
        if s.gated or s.suspended:
            return
        if s.pane and not winding(s) and (s.restart_wanted or self._profile_gated(s.profile, now, s.team)):
            return  # a natural exit rule 2, or rule 1 after the pause, may replay; a kill or a winding one, neither
        if not clean_and_pushed(s.git):
            return
        if not s.pane:
            why = "killed"
        elif s.restart_ceiling:
            why = "exited past its restart ceiling"
        elif winding(s):
            why = "exited after a wrap-up"
        elif s.out_of_work:
            why = "exited after declaring out of work"
        elif s.run_until and now >= _parse(s.run_until):
            why = "stopped"
        else:
            why = "exited, nothing waiting on it"
        try:
            await self.rpc_close(s.id, closer={"by": "tick", "why": "extra_held"})
        except Exception as e:  # noqa: BLE001 — tried again next tick
            log.warning("%s: the exited extra was not closed held: %s", self._address(s), e)
            return
        s.scale = {**s.scale, "last": {"at": now_iso(), "did": "hold", "why": why}}
        self._save(s)
        log.info("%s: an extra %s, closed back to held", self._address(s), why)

    async def _lost_brief(self, s: Session, now: datetime) -> bool:  # noqa: C901 — TD-3733
        """A lost brief (design §4.1 *A launch whose hook never comes is recovered*, §6 rule 1, TD-717,
        built by TD-720 slice 2): a supervised, unattended record — a member or a seat — marked *no hook
        since launch* never started its run, so the tick closes it (closer `{by: tick, why: lost-brief}`)
        and replays it once as rule 1 does, `create` with `keep_mail`, `why: lost-brief`, counted in
        `RESTART_CEILING` and never in the fill ceiling; nothing is dirty, so no `restart_blocked` is read.
        A seat's replay repeats its fill's context: the fill's *why it came* line and `seat_filled`. Each
        sender of an `ask` or `steer` still open in the moved inbox is told by a system note. A record
        that came from a `lost-brief` replay and is marked again is not replayed: it is written
        `restart_ceiling: {at, count, why: lost-brief}` and is the person's (*brief lost twice*). A replay
        that failed after its close is retried on the next tick (`_closed_by_tick`), and so is one a node refused
        for its list or the set's mark held, which counts nothing and marks the close `pending` (§4.9d *How each one
        runs*, TD-2283); rule 3 fills no seat whose replay is pending. True when the tick
        closed the record, so the rest of the pass leaves the closed run alone (a seat is never filled
        twice)."""
        retry = self._closed_by_tick(s, "lost-brief")
        if not (s.supervised and s.unattended) or s.superseded_by or s.suspended or s.sit_out:
            return False
        if not retry and (s.first_prompt_error != agent_common.FIRST_PROMPT_NO_HOOK or is_ended(s)):
            return False
        if s.restart_ceiling or (s.run_until and now >= _parse(s.run_until)) or winding(s):
            return False
        if s.gated or self._profile_gated(s.profile, now, s.team):
            return False
        if s.host != self.host and s.host not in self._link_muxes:
            return False  # its link is down: left as it is, looked at again next tick (§4.4a)
        if await self._start_refused(s):
            return retry  # nothing closed, nothing counted: taken again once the server is the unit's (TD-2514)
        last = s.restarts[-1] if s.restarts and isinstance(s.restarts[-1], dict) else {}
        recent = agent_common._counted(s.restarts, now)
        # a record a lost-brief replay made, marked again; a failed close's entry, with its `error`, is retried
        again = not retry and last.get("why") == "lost-brief" and not last.get("error")
        if again or len(recent) >= RESTART_CEILING:
            count = sum(1 for r in s.restarts if isinstance(r, dict) and r.get("why") == "lost-brief")
            s.restart_ceiling = {"at": now_iso(), "count": count if again else len(recent)}
            if again:
                s.restart_ceiling["why"] = "lost-brief"
            how = "again" if again else "at the ceiling"
            log.warning("%s: its brief was lost %s — it is a person's now", s.id, how)
            self._save(s)
            await self._push_changes()
            return False
        if not retry:
            log.info("%s: no hook reached it since its launch and its brief was not sent: relaunching it", s.id)
            try:
                closer = {"by": "tick", "why": "lost-brief"}
                if s.host == self.host:  # a restart keeps the worktree (§4.1, TD-979)
                    await self._close(s.id, closer=closer, reap=False, keep_debt=True)
                else:
                    await self._route_act("close", {"id": s.id, "closer": closer, "reap": False}, None, s.host)
                self._mark_closed(s, "lost-brief")
            except Exception as e:  # noqa: BLE001 — a close that failed is a restart that failed, and counts
                if s.state == "closed":  # a close that failed before it marked the record leaves no mark
                    self._mark_closed(s, "lost-brief")
                s.restarts = [*s.restarts, {"at": now_iso(), "why": "lost-brief", "error": f"close: {e}"}]
                log.warning("%s: the close before a lost-brief replay failed: %s", s.id, e)
                self._save(s)
                await self._push_changes()
                return s.state == "closed"
        closing = None
        if s.seat:
            # the fill's *why it came* line, as rule 3's fill wrote it into the launch record (TD-410)
            with contextlib.suppress(Exception):
                stored = str(self._read_launch(self._address(s)).get("prompt") or "")
                if f"\n\n{FILLED_FOR}" in stored:
                    closing = FILLED_FOR + stored.split(f"\n\n{FILLED_FOR}", 1)[1]
        counted = len(s.restarts)
        await self._replay(s, "lost-brief", closing=closing, keep_mail=True, scratch=s.scratch)  # keeps it (§4.6)
        new = self.sessions.get(s.id) if s.host == self.host else self.remote.get(s.host, {}).get(s.id)
        if new is None or new is s:
            mark = s.closed_for if isinstance(s.closed_for, dict) else {}
            if len(s.restarts) == counted and mark.get("why") == "lost-brief" and not mark.get("pending"):
                # its node refused the list, or the set's mark held it, with nothing counted: the closed record
                # keeps the replay pending, so the next tick sends it again and rule 3 fills nothing (TD-2283)
                s.closed_for = {**mark, "pending": True}
                self._save(s)
                await self._push_changes()
            return True  # the replay failed or was held: its entry or its mark says so, and the next tick retries it
        if s.seat:
            new.seat_filled = list(s.seat_filled)
            self._save(new)
        at = datetime.now().astimezone().strftime("%H:%M")
        told: set[str] = set()
        for e in new.inbox:
            if not (e.open and e.kind in ("ask", "steer")) or e.from_ in (PERSON, SYSTEM) or e.from_ in told:
                continue
            told.add(e.from_)
            self._system_note(
                e.from_,
                f"the brief of {s.name} was lost at its launch; it was relaunched at {at} and reads your {e.kind} now",
            )
        if told:
            await self._push_changes()
        return True

    async def _scheduled_start(self, s: Session, now: datetime) -> None:
        """Design §6 *Start time* (TD-152): a `scheduled` record whose instant has passed is created
        from its launch record — `restarts: [{why: start}]`, the record superseded in place with its
        mail — here or at its node; a node whose link is down waits and is looked at next tick. A
        failed start counts, as a failed replay does, and at `RESTART_CEILING` inside the window the
        tick stops trying and says so: the record is a person's."""
        if s.state != "scheduled" or not s.start_at or s.restart_ceiling:
            return
        try:
            due = _parse(s.start_at) <= now
        except ValueError:
            due = False
        if not due:
            return
        if s.host != self.host and s.host not in self._link_muxes:
            return  # its link is down: left as it is, looked at again next tick (§4.4a)
        tries = [
            r
            for r in s.restarts
            if isinstance(r, dict) and r.get("why") == "start" and _recent(r.get("at"), now, RESTART_WINDOW)
        ]
        if len(tries) >= RESTART_CEILING:
            s.restart_ceiling = {"at": now_iso(), "count": len(tries)}
            log.warning("%s: its scheduled start failed %d times — the ceiling; it is a person's now", s.id, len(tries))
            self._save(s)
            await self._push_changes()
            return
        if await self._start_refused(s):
            return  # left scheduled, no try counted: started once the server is the unit's (§4.1, TD-2514)
        log.info("%s: its start time %s has come — starting it", s.id, s.start_at)
        await self._replay(s, "start", start_of=s.id)

    async def _wanted_restart(self, s: Session, now: datetime) -> None:  # noqa: C901 — TD-3733
        """Rule 2 (design §6, §4.9a): a supervised member that declared `restart_wanted` and is `idle`,
        or `exited` on its own — a kill or a Close is never undone — is closed if it is still there and
        restarted as rule 1 does, under the same ceiling, **only when its git fields are known and show
        nothing uncommitted and nothing unpushed**. With work left it is sent one fixed line naming the
        counts, and `IDLE_NUDGE` later carries `restart_blocked`; the moment the work reads pushed the
        restart runs. An `early` one is left to the person (§4.9a), and so is an unknown git state."""
        rw = s.restart_wanted
        if not (rw and s.supervised and s.unattended) or s.seat is not None or rw.get("early"):
            return
        if s.superseded_by or s.suspended or s.gated or s.sit_out or work_mod.sat_out(s):
            return  # a member its flow sits out is never started again by the tick (§4.9c)
        if winding(s):
            return  # a member being wound down is never restarted: its ending is under way (§4.9a, TD-1898)
        # A ceiling guards against a crash loop, not a member that has worked since (TD-186): a clean
        # declaration is acted on once the window holds fewer than the ceiling's restarts; the new
        # record carries no mark. Inside the window the mark stands, as it does for rule 1.
        if s.restart_ceiling and self._window_full(s, now):
            return
        closed_by_tick = self._closed_by_tick(s, "wanted")
        if not (s.state == "idle" or (s.state == "exited" and s.pane) or closed_by_tick):
            return
        if (s.run_until and now >= _parse(s.run_until)) or self._profile_gated(s.profile, now, s.team):
            return
        if s.host != self.host and s.host not in self._link_muxes:
            return  # its link is down: left as it is, looked at again next tick (§4.4a)
        left = work_left(s.git)  # the one test a person's Restart and a team's stop make too (TD-250)
        if left == GIT_UNKNOWN:
            return  # an unknown git state is left alone (§6 rule 2)
        if left:
            await self._restart_held(s, now, s.git["dirty"], s.git["unpushed"])
            return
        recent = agent_common._counted(s.restarts, now)
        if len(recent) >= RESTART_CEILING:
            s.restart_ceiling = {"at": now_iso(), "count": len(recent)}
            log.warning("%s: %d restarts in %s — the ceiling; it is a person's now", s.id, len(recent), RESTART_WINDOW)
            self._save(s)
            await self._push_changes()
            return
        # under `RESTART_CEILING`, the pushed restarts' own ceiling (§4.9a *A pushed commit is new work*,
        # TD-1900): six already in the pushed count, and this, the seventh, is the person's
        pushes = agent_common._counted(s.restarts, now, pushed=True)
        if len(pushes) >= RESTART_PUSHED_CEILING:
            s.restart_ceiling = {"at": now_iso(), "count": len(pushes), "why": "pushed"}
            log.warning("%s: %d restarts in %s, pushed ones counted — the ceiling", s.id, len(pushes), RESTART_WINDOW)
            self._save(s)
            await self._push_changes()
            return
        if await self._start_refused(s):
            return  # before the close: the member runs on, nothing counted (§4.1, TD-2514)
        log.info("%s wants another run and its work is pushed: restarting it", s.id)
        # the member's own why (*context bound*) kept on the entry, for rule 9's note (§4.9a, TD-468), and
        # the mark's `pushed` sha, which leaves the entry out of `RESTART_CEILING`'s count (TD-1900)
        said = {"said": str(rw["why"])} if rw.get("why") else {}
        if rw.get("pushed"):
            said["pushed"] = str(rw["pushed"])
        if s.state == "idle":
            try:
                closer = {"by": "tick", "why": "wanted"}
                if s.host == self.host:  # a restart keeps the worktree (§4.1, TD-979)
                    await self._close(s.id, closer=closer, reap=False, keep_debt=True)
                else:
                    await self._route_act("close", {"id": s.id, "closer": closer, "reap": False}, None, s.host)
                self._mark_closed(s, "wanted")
            except Exception as e:  # noqa: BLE001 — a close that failed is a restart that failed, and counts
                # `rpc_close` marks the record closed before its own tail runs, so a failure there
                # leaves it `closed` with nothing replayed: the entry and `closed_for` are what let the
                # next tick retry it (`closed_by_tick`) rather than strand it (review of PR #461)
                if s.state == "closed":  # a close that failed before it marked the record leaves no mark
                    self._mark_closed(s, "wanted")
                s.restarts = [*s.restarts, {"at": now_iso(), "why": "wanted", **said, "error": f"close: {e}"}]
                log.warning("%s: the close before a wanted restart failed: %s", s.id, e)
                self._save(s)
                await self._push_changes()
                return
        await self._replay(s, "wanted", mark=said, keep_mail=True, scratch=s.scratch)  # keeps it (§4.6)

    async def _retire_anchors(self) -> None:  # noqa: C901 — TD-3734
        """The retired seats' records (design §4.9 *A definition written before TD-722*, §4.9b *No anchor
        seat*, TD-757): each record whose role is `anchor`, this host's and every node's, is retired at the
        home before rule 3 or rule 8 can resolve a role the presets no longer hold — a closed one, or an
        exited one with nothing uncommitted or unpushed, is forgotten, and a scheduled one's start
        cancelled (a node's removed); a live one is closed first, under
        rule 9's close (`_finished_close`), and forgotten on a later tick. One with work left, or a node's
        whose link is down, is left as it stands and looked at again next tick. A suspended one is the
        person's (§4.8a) and never forgotten here."""
        if self.mode != "home":
            return
        records = [*self.sessions.values(), *(r for recs in self.remote.values() for r in recs.values())]
        gone = False
        for s in [r for r in records if r.role == "anchor" and not r.suspended]:
            try:
                clean = clean_and_pushed(s.git)
                if s.state == "exited" and not clean:
                    continue  # its work is the *exited with unpushed work* row's, and the person's
                if s.state == "scheduled" and s.host == self.host:
                    await self._cancel_start(s)  # a start not yet made would be a seat in a checkout
                    gone = True
                    continue
                if s.state not in ("exited", "closed", "scheduled"):
                    if not await self._finished_close(s, "retired"):
                        continue
                    log.info("%s: the anchor seat is retired — closed", self._address(s))
                if s.host == self.host:
                    await self._remove_record(s)  # type: ignore[attr-defined]
                elif s.host in self._link_muxes:
                    await self._route_act("remove", {"id": s.id}, None, s.host)
                else:
                    continue  # its link is down: looked at again next tick (§4.4a)
                log.info("%s: the anchor seat is retired — its record forgotten", self._address(s))
                gone = True
            except Exception:  # noqa: BLE001 — one record's failure is never the tick's (§6)
                log.exception("%s: retiring the anchor record failed", self._address(s))
        if gone:
            await self._push_changes()

    async def _sit_out_close(self, s: Session) -> None:
        """A sit-out's end (design §4.9c *Switching*, TD-309 slice 5b): a record carrying `sit_out` — a
        person's Apply sent it the wrap-up — is closed by the tick with rule 9's close once it is
        settled (idle, its work known and pushed), and marked `closed_for: {why: sit_out, closed_at}`;
        one that exited, or that a person closed, in the meantime is marked as it stands, `closed_at`
        the close's or, for an exit, the time it exited. A working member finishes what it holds first,
        and one left with work stays open until it reads pushed: waiting tick after tick for it to
        settle is not a retry — no `restarts` entry is written and no replay follows. Never an
        interactive record (§9 invariant 5)."""
        if not s.sit_out or not s.unattended or s.superseded_by or work_mod.sat_out(s):
            return
        if s.state == "exited":
            s.closed_for = {"why": "sit_out", "closed_at": s.closed_at or s.since}
        elif s.state == "closed" or await self._finished_close(s, "sit_out"):
            self._mark_closed(s, "sit_out")
        else:
            return
        log.info("%s: sat out by its team's flow — %s", self._address(s), s.state)
        self._save(s)
        await self._push_changes()

    async def _extra_drop(self, s: Session) -> bool:
        """An extra a lowered `max` dropped (§4.9 *Scaling with the work*, TD-1545; `relaunch`'s `drop_extra`):
        a record carrying `scale.drop` is closed with rule 9's close once it is settled — a working one finishes
        what it holds first, and one left with work stays open until it reads pushed — its claims in progress
        dropped *extra closed*, as rule 14's close drops them, and the record forgotten. One with unread mail is
        closed and kept, the mark standing, until the mail is read or a Start's reconcile says it; one that exited
        with work left (git not known clean) is kept as it stands, for a person to read. True for every record
        carrying the mark: run before rules 1 and 2, so no rule restarts, replays or fills it. This home's records
        alone (`_drop_extra` refuses a node's)."""
        if not isinstance(s.scale, dict) or not s.scale.get("drop") or s.host != self.host or s.superseded_by:
            return False
        clean = clean_and_pushed(s.git)
        # one stopped before its brief went in never worked, and may carry no git reading yet (§4.3 *No send
        # until it is in*, TD-1637): not `_first_prompt_due`, whose given-up leg may be set on the exited record
        unbriefed = bool(s.first_prompt) and not s.first_prompt_sent_at and adapters.core_runs_start_hooks(s.adapter)
        if s.state == "exited" and not clean and not unbriefed:
            return True
        if not is_ended(s) and not await self._finished_close(s, "extra_dropped"):
            return True
        at = now_iso()
        dropped = [e for e in s.progress if e.status == "claimed"]
        for e in dropped:
            e.status, e.why, e.at = "dropped", "extra closed", at
        if s.unread():
            if dropped:
                self._save(s)
                await self._push_changes()
            return True
        try:  # Forget's own road: the dead pane kept from re-adoption as a person's Forget keeps it
            await self.rpc_remove(s.id)
        except Exception as e:  # noqa: BLE001 — tried again next tick; a suspended record is a person's
            log.warning("%s: the dropped extra was not forgotten: %s", self._address(s), e)
            self._save(s)
            return True
        log.info("%s: an extra past its line's max, closed and forgotten", self._address(s))
        return True

    async def _brief_restart(self, s: Session, now: datetime) -> None:  # noqa: C901 — TD-3733
        """Rule 7's second telling (design §6, TD-217 slice 4): a member whose record carries
        `brief_changed` and that is hook-confirmed `idle`, holds no claim in progress — a waiting claim, rule
        5's, is not one, so the brief applies at the next entry boundary (TD-1485) — has declared
        nothing, and has its git fields known and showing nothing uncommitted or unpushed is closed
        and replayed by the tick itself, `why: brief`, under the ceiling as every replay is. Never a
        seat, an interactive session, one past its stop time, into a wrap-up, a gate pause or a
        suspension, and not on a node yet. A working member is told on its `ao` replies instead.

        Its second trigger (§4.9c *Switching*, TD-309 slice 5): a record a person's Apply relaunched
        carries `relaunch`, and is restarted the same way under `why: flow` — the replay reads the
        launch record the relaunch wrote — whether or not the member declared out of work, since the run
        that declared is the one the Apply replaces (TD-358).

        Its third (§4.10 *A lapsed cache is started again, not rung*, TD-467) is the doorbell's, which
        closes and replays the member itself (`_cache_restart`); what reaches here is a `cache` restart
        whose replay failed, retried as the other two are, with the hours and tokens its first try read."""
        cache = self._closed_by_tick(s, "cache")
        why = "brief" if s.brief_changed else "flow" if s.relaunch else "cache" if cache else ""
        if not (why and s.supervised and s.unattended) or s.seat is not None or s.sit_out or work_mod.sat_out(s):
            return
        if s.superseded_by or s.suspended or s.gated or s.host != self.host:
            return
        if s.restart_wanted or (s.out_of_work and not s.relaunch):
            # it declared: rule 2 or the team's next start is what starts it — except that a person's
            # Apply is the person's word, and the old run's `none` does not stand against it (TD-358)
            return
        # either trigger's failed restart is retried under the one that stands now: a person's Apply on a
        # record a `brief` restart left closed clears `brief_changed`, and the mark it left is `brief` (TD-334)
        closed_by_tick = self._closed_by_tick(s, "brief") or self._closed_by_tick(s, "flow") or cache
        if not closed_by_tick:
            if s.state != "idle" or not s.told or s.pending:
                return
            # a claim in progress: the clause on its `ao` replies says it. For the `brief` trigger alone a
            # waiting claim (rule 5's, `_waiting_claims`) is not in progress — a changed brief applies at the
            # next entry boundary (§6 rule 7, TD-1485) — and the replay carries it; a record a person's Apply
            # relaunched too keeps the relaunch's stricter boundary, as `flow` and `cache` keep every claim.
            # The replay reads the waiting claims again: one whose wait was answered between a failed replay
            # and its retry is no longer waiting, and is not carried (the retry skips this test)
            waiting = {id(e) for e in self._waiting_claims(s)} if why == "brief" and not s.relaunch else set()
            if any(e.status == "claimed" and e.source == "declared" and id(e) not in waiting for e in s.progress):
                return
        if winding(s) or (s.run_until and now >= _parse(s.run_until)):
            return
        if self._profile_gated(s.profile, now, s.team) or self._just_restarted(s, now):
            return
        clean = clean_and_pushed(s.git)
        if not (closed_by_tick or clean):
            return  # work left, or not known: its replies keep saying it, and it declares when it can
        if self._window_full(s, now):
            if not s.restart_ceiling:
                recent = agent_common._counted(s.restarts, now)
                s.restart_ceiling = {"at": now_iso(), "count": len(recent)}
                log.warning("%s: the %s changed at its restart ceiling — it is a person's now", s.id, why)
                self._save(s)
                await self._push_changes()
            return
        if await self._start_refused(s):
            return  # before the close: the member runs on, nothing counted (§4.1, TD-2514)
        log.info("%s: its %s changed and it is idle with its work pushed: restarting it", s.id, why)
        if s.state == "idle":
            try:
                await self._close(
                    s.id, closer={"by": "tick", "why": why}, reap=False, keep_debt=True
                )  # a restart keeps it
                self._mark_closed(s, why)
            except Exception as e:  # noqa: BLE001 — a close that failed is a restart that failed, and counts
                if s.state == "closed":  # a close that failed before it marked the record leaves no mark
                    self._mark_closed(s, why)
                s.restarts = [*s.restarts, {"at": now_iso(), "why": why, "error": f"close: {e}"}]
                log.warning("%s: the close before a %s restart failed: %s", s.id, why, e)
                self._save(s)
                await self._push_changes()
                return
        elif not self._closed_by_tick(s, why):
            # a retry taken from the other trigger's mark: the mark follows the trigger it is replayed under,
            # just before the replay, so a replay that fails again is taken again next tick (TD-334)
            self._mark_closed(s, why)
        last = s.restarts[-1] if why == "cache" else {}
        mark = {k: last[k] for k in ("idle", "context") if k in last}
        await self._replay(s, why, mark=mark, keep_mail=True, scratch=s.scratch)  # a restart keeps it (§4.6)

    async def _cache_restart(self, s: Session, now: datetime, before_replay: Callable[[], Any] | None = None) -> bool:
        """§4.10 *A lapsed cache is started again, not rung* (TD-459, built by TD-467): the doorbell has
        weighed a ring for `s`; a member idle past `CACHE_LIFETIME` with a context over
        `CACHE_FLOOR` that meets rule 7's precondition is closed and replayed on its brief instead, `why:
        cache` with its `idle` hours and `context` tokens, under the ceiling as every replay is, its mail
        kept. True when the restart took the ring — the close was made, so a replay that fails is the
        tick's to retry (`_brief_restart`); False rings as today: the precondition fails, the window is
        full, a node's member (rule 7 reaches no node yet), the cut-over is made (rule 7 acts on no session after
        it, §4.9e, TD-2580), or the close failed (its entry counts).
        `before_replay` is the ring's commit, run once the close is made and before the replay, so the
        restart's wake is on the record the replay carries and counts in the run (§4.10, TD-2592)."""
        if self._first_shape_off:
            return False  # rule 7 acts on no session after the cut-over: a stage's, job's or audit's is rung (§4.9e)
        lapsed = agent_common.cache_lapsed(s, now)
        if lapsed is None or s.host != self.host or not agent_common.tick_ready(s, now):
            return False
        if self._profile_gated(s.profile, now, s.team) or self._just_restarted(s, now) or self._window_full(s, now):
            return False
        if await self._start_refused(s):
            return False  # rung as today: a close now would lose it (§4.1, TD-2514)
        log.info("%s: idle %sh with %d tokens: restarting it on its brief rather than ringing", s.id, *lapsed.values())
        try:
            await self._close(s.id, closer={"by": "tick", "why": "cache"}, reap=False, keep_debt=True)  # keeps it
        except Exception as e:  # noqa: BLE001 — a close that failed is a restart that failed, and counts
            if s.state != "closed":
                s.restarts = [*s.restarts, {"at": now_iso(), "why": "cache", **lapsed, "error": f"close: {e}"}]
                log.warning("%s: the close before a cache restart failed, ringing instead: %s", s.id, e)
                self._save(s)
                return False
        self._mark_closed(s, "cache")
        if before_replay is not None:
            before_replay()  # the ring's wake, committed at the restart (§4.10, TD-2592)
        await self._replay(s, "cache", mark=lapsed, keep_mail=True, scratch=s.scratch)  # keeps it (§4.6)
        return True

    @staticmethod
    def _mark_closed(s: Session, why: str, wound_down_by: str | None = None) -> None:
        """The tick's mark after its own close for a restart: the rule and the `closed_at` that close
        wrote — the node's own stamp for a node's member, applied from the close's reply — so a later
        Close, which writes its own `closed_at`, no longer matches, even one made at the node that the
        home never hears of as an act (TD-238). `wound_down_by` on a manager rule 9 closed after a Wind
        down: who wound the run down (TD-1898)."""
        s.closed_for = {"why": why, "closed_at": s.closed_at}
        if wound_down_by:
            s.closed_for["wound_down_by"] = wound_down_by

    @staticmethod
    def _closed_by_tick(s: Session, why: str) -> bool:
        """A `closed` record the tick itself closed and failed to replay (`why` rule 2's `wanted` or rule
        7's `brief` or `flow`): it carries the tick's mark for that rule and the close the mark names is still the
        record's (`closed_at` unchanged), and the last `restarts` entry is that rule's and carries
        `error` — both failure paths, the close's and the replay's, write one — or the mark says `pending`, a
        lost-brief replay a node refused for its list or the set's mark held, which writes no entry (TD-2283). Any
        other close clears the mark or writes a new `closed_at`, so a person's Close is never undone (design §6
        rule 2; TD-235 to TD-238)."""
        last = s.restarts[-1] if s.restarts and isinstance(s.restarts[-1], dict) else {}
        mark = s.closed_for if isinstance(s.closed_for, dict) else {}
        return (
            s.state == "closed"
            and mark.get("why") == why
            and bool(s.closed_at)
            and mark.get("closed_at") == s.closed_at
            and ((last.get("why") == why and bool(last.get("error"))) or bool(mark.get("pending")))
        )

    @staticmethod
    def _window_full(s: Session, now: datetime) -> bool:
        """Whether the window still holds a ceiling's worth: a `why: pushed` mark read against the pushed count
        and `RESTART_PUSHED_CEILING`, since `RESTART_CEILING`'s count leaves pushed restarts out (TD-1900)."""
        mark = s.restart_ceiling
        if isinstance(mark, dict) and mark.get("why") == "pushed":
            return len(agent_common._counted(s.restarts, now, pushed=True)) >= RESTART_PUSHED_CEILING
        recent = agent_common._counted(s.restarts, now)
        return len(recent) >= RESTART_CEILING

    async def _restart_held(self, s: Session, now: datetime, dirty: int, unpushed: int) -> None:
        """Rule 2 with work left: one fixed send, once, naming the counts from the record and never a
        session's words; `IDLE_NUDGE` after it (after the declaration, where nothing could be typed)
        the record carries `restart_blocked` and the Inbox lists it."""
        if not s.restart_blocked_sent_at and s.state == "idle" and s.host == self.host:
            line = (
                f"[shiftlead] your restart is held: {dirty} uncommitted and {unpushed} unpushed in your checkout "
                "— commit and push them, and the host agent restarts you"
            )
            if await self._policy_send(s, line):
                s.restart_blocked_sent_at = now_iso()
                self._save(s)
        start = s.restart_blocked_sent_at or (s.restart_wanted or {}).get("at")
        if not s.restart_blocked and start and now - _parse(str(start)) >= IDLE_NUDGE:
            s.restart_blocked = {"at": now_iso(), "dirty": dirty, "unpushed": unpushed}
            log.info("%s: its restart is held by work left — the person's now", s.id)
            self._save(s)
            await self._push_changes()

    async def _idle_nudge(self, s: Session, now: datetime) -> None:
        """Rule 4 (design §6): a supervised member hook-confirmed `idle` for `IDLE_NUDGE` with open work
        — a lane reference not done or dropped, a declared claim not done or dropped, a question
        waiting (for a seat once `seat_due` is set; TD-1456), or an outcome owed to the person (TD-258)
        — and nothing declared, is sent
        one fixed line naming it, once per idle
        stretch (`nudged_at`; a stretch ends when the state changes). It spends no wake budget. The
        send needs the pane here: a node's member is not nudged yet (TD-103). A record carrying
        `restart_wanted` is never nudged: it has declared — rule 2 restarts it, and an `early` mark is the
        person's Inbox row — and since TD-1900 a run sent away at its context bound, or one that pushed, reads
        not early and is rule 2's, so no line names its open work."""
        if not (s.supervised and s.unattended) or s.superseded_by or s.suspended or s.host != self.host:
            return
        if s.state != "idle" or not s.told or s.pending or s.out_of_work or s.restart_wanted:
            return
        if agent_common.on_its_own(s, now):
            return  # its own work runs — a subagent or a shell — and its card says *working* (§4.2, TD-766)
        idle = agent_common.idle_from(s)
        if idle is None or now - idle < IDLE_NUDGE:
            return  # counted from the later of `since`, `subagent_at` and `shells_at` (TD-734, TD-766)
        if s.nudged_at and _parse(s.nudged_at) >= _parse(s.since):
            return  # this stretch was nudged already: never a second before the first is answered
        if winding(s) or (s.run_until and now >= _parse(s.run_until)):
            return
        if s.gated or self._profile_gated(s.profile, now, s.team):
            return
        if s.balance_refused and self._balance_of(s):
            return  # refused a claim over its team's line (§6 *Balance*): idling is what it was told to do
        line = self._nudge_line(s)
        if line and await self._policy_send(s, line):
            s.nudged_at = now_iso()
            log.info("%s: idle %s with work open — nudged", s.id, IDLE_NUDGE)
            self._save(s)
            await self._push_changes()

    async def rpc_stage_nudge(self, id: str, rest: str, line: str, caller: Any = None) -> dict[str, Any]:
        """The stage pass's one line to a holder at rest (design §4.9c act 4 *Nudged before it is replaced*, TD-3459):
        taken only from a call with no session caller, as `close`'s `if_ended` is, and run on the record's own host, a
        node's over the link at the home's build alone. `rest` is the rest the home read, which is never worked out
        again here: the close of the session's question about its work is the home's mail, which a node does not hold.

        Answers `left`, changing nothing, where the record no longer reads `idle` by the tool's own word, where one of
        the instants this host holds (a turn, work, its state's start, a subagent event, a background shell seen live)
        is later than `rest`, or where what rule 4 tests before it types reaches it (`_stage_nudge_held`); `later`
        where this host typed another such line under `STAGE_NUDGE_EVERY` ago, which is no try; `tried` where the line
        could not go in (`_policy_send`: a composer holding somebody's words, a dialog, another typist); else `sent`.
        A try and a line are written on the record's `stage_nudge`, the node's field."""
        if not mail.is_person(caller):
            raise RpcError("a stage_nudge is the home's own pass's: a session sends none")
        s = self._get(id)
        at = instant(rest)
        if at is None:
            raise RpcError(f"a stage_nudge's rest is an instant, not {rest!r}")
        now = datetime.now(UTC)
        if s.host != self.host or self._stage_nudge_held(s, now) or agent_common.rest_moved(s, at):
            return {"id": s.id, "answer": "left"}
        last = self._stage_nudged_at
        if last is not None and now - last < STAGE_NUDGE_EVERY:
            return {"id": s.id, "answer": "later"}  # one a minute a host: those stopped together start one by one
        was = s.stage_nudge if isinstance(s.stage_nudge, dict) else {}
        sent = int(was.get("sent") or 0)
        mark = dict(was) if instant(was.get("rest")) == at else {"rest": rest, "tried_at": None, "sent_at": None}
        mark["sent"] = sent
        mark["tried_at"] = mark.get("tried_at") or now_iso()
        self._stage_nudged_at = now  # taken before the send, so two repos' passes asking at once type one line
        typed = await self._policy_send(s, line)
        if not typed:
            self._stage_nudged_at = last  # nothing went in: the minute is not spent
        else:
            mark["sent_at"], mark["sent"] = now_iso(), sent + 1
            log.info("%s: at rest since %s with its stage not ended — nudged", s.id, rest)
        s.stage_nudge = mark
        self._save(s)
        await self._push_changes()
        return {"id": s.id, "answer": "sent" if typed else "tried"}

    def _stage_nudge_held(self, s: Session, now: datetime) -> bool:
        """What keeps a `stage_nudge` from typing (§4.9c act 4, TD-3459), rule 4's tests and the stage pass's at
        rest: the record no longer reads `idle` by the tool's own word, a prompt is pending, it was taken over, it is
        suspended, superseded, being moved to another login, winding down or past its `run_until`, the usage gate
        holds it or its profile, or it works on its own (a live subagent or background shell)."""
        if s.state != "idle" or not s.told or s.pending or s.pendings or not s.unattended:
            return True
        if s.suspended or s.superseded_by or s.moving or s.stop_held:
            return True
        if winding(s) or (s.run_until and now >= _parse(s.run_until)):
            return True
        if s.gated or self._profile_gated(s.profile, now, s.team):
            return True
        return agent_common.on_its_own(s, now)

    @staticmethod
    def _open_ref(s: Session, skip: Collection[str] = ()) -> str | None:
        """A member's first open reference (rule 4): a lane reference, then a declared claim not in
        `skip` (the waiting claims, TD-820), with no `done` or `dropped` entry."""
        ended = {e.ref for e in s.progress if e.status in ("done", "dropped")}
        claimed = [e.ref for e in s.progress if e.source == "declared" and e.status == "claimed" and e.ref not in skip]
        return next((r for r in [*lane_refs(s.lane), *claimed] if r not in ended), None)

    def _waiting_claims(self, s: Session) -> list[ProgressEntry]:
        """Rule 5's *waiting claims* (design §6, §4.2 *Waiting*, TD-820): `s`'s declared claims whose
        PR is open — the claim's `pr`, not read closed, or its `review_pr` — **and** whose next move is
        someone else's: the person inbox holds an open `ask` or `steer` of `s`'s about the reference
        (`work.waiting_of`), or a record's `prs_waiting.asks` holds `s`'s ask for that PR. Read for
        rules 4 and 5 and the replay's carry alone; rule 9 reads the held-ask half itself
        (`work.held_asks`, TD-854), and rule 3, the flow's restart and §4.10 still read every claim as
        in progress."""
        claims = [
            e
            for e in s.progress
            if e.source == "declared" and e.status == "claimed" and (e.pr or e.review_pr) and e.why != PR_CLOSED
        ]
        if not claims:
            return []
        me = (s.id, s.host or self.host)

        def mine(address: Any) -> bool:
            sid, host = naming.split_address(str(address or ""))
            return (sid, host or self.host) == me

        asked = {q["ref"] for k, qs in work_mod.waiting_of(self.person_inbox).items() if mine(k) for q in qs}
        handed: set[int] = set()
        for r in self._graph().values():
            for a in (r.prs_waiting(home=self.host) or {}).get("asks") or ():
                if isinstance(a, dict) and mine(a.get("from")) and isinstance(a.get("pr"), int):
                    handed.add(a["pr"])
        opened = ((self._repos.get(s.repo or "") or {}).get("prs") or {}).get("open")
        numbers = {p.get("number") for p in opened if isinstance(p, dict)} if isinstance(opened, list) else None

        def open_pr(e: ProgressEntry) -> int | None:
            if e.review_pr:
                return e.review_pr  # held only while that PR is open (TD-150)
            return e.pr if numbers is None or e.pr in numbers else None

        return [e for e in claims if (n := open_pr(e)) and (e.ref in asked or n in handed)]

    async def _idle_open(self, s: Session, now: datetime) -> None:
        """*idle · open work* (design §6 rule 3, TD-259): `idle_open: {at, ref}` on a supervised
        member, not a seat, that rule 4 nudged in this idle stretch and that is still hook-confirmed
        idle `IDLE_NUDGE` after the nudge with work open and nothing declared. It stands while the
        stretch does — the reference it names is the one open when it was written, None where the
        work is an outcome owed alone — and is cleared
        when the state changes, the work closes or the member declares."""
        try:
            stretch = bool(
                s.state == "idle" and s.nudged_at and s.since and _parse(s.nudged_at) >= _parse(s.since)
            ) and not (s.out_of_work or s.restart_wanted or s.superseded_by)
        except ValueError:
            stretch = False
        ref = self._open_ref(s) if stretch and s.seat is None else None
        # an outcome owed is open work too, as rule 4's nudge counts it (TD-258): the mark names no reference then
        still = ref is not None or bool(stretch and s.seat is None and s.owed())
        if s.idle_open:
            if not still:
                s.idle_open = None
                self._save(s)
                await self._push_changes()
            return
        if not still or not (s.supervised and s.unattended) or s.suspended:
            return
        if not s.told or s.pending or now - _parse(str(s.nudged_at)) < IDLE_NUDGE:
            return
        if agent_common.on_its_own(s, now):
            return  # not marked while its own work runs (§6 rule 4, TD-734, TD-766)
        s.idle_open = {"at": now_iso(), "ref": ref}
        log.info("%s: still idle %s after the nudge with %s open — idle · open work", s.id, IDLE_NUDGE, ref or "a debt")
        self._save(s)
        await self._push_changes()

    async def _context_line(self, s: Session, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Rule 5 (design §6, TD-190): a supervised member whose context reading is past its role's
        bound is told so by one fixed line once it is hook-confirmed `idle` and holds no claim in
        progress — between entries, never mid-turn — and again after `CONTEXT_AGAIN` while it is
        still idle and over (`context_sent_at`). A wrap-up under way or a gate pause beats it, as it
        beats the doorbell; a member that declared already (out of work, a restart wanted) is not
        told. The send needs the pane here: a node's member is not told yet, as rule 4's is not."""
        if not (s.supervised and s.unattended) or s.superseded_by or s.suspended or s.host != self.host:
            return
        if s.seat is not None or s.out_of_work or s.restart_wanted:
            return
        over = context_over_text({"context": s.context, "context_bound": s.context_bound})
        if not over:
            return
        if s.state != "idle" or not s.told or s.pending:
            return
        waiting = self._waiting_claims(s)
        if any(e.status == "claimed" and e.source == "declared" and e not in waiting for e in s.progress):
            return  # a claim in progress: the clause on its `ao` replies says it, and it declares after
        if s.context_sent_at and now - _parse(s.context_sent_at) < CONTEXT_AGAIN:
            return
        if winding(s) or (s.run_until and now >= _parse(s.run_until)):
            return
        if s.gated or self._profile_gated(s.profile, now, s.team):
            return
        line = f"[shiftlead] {over.replace(' over the ', ', over your ', 1)} — take nothing new: push, ledger, then "
        line += '`ao progress restart --why "context bound"`'
        if waiting:
            line += "; " + ", ".join(dict.fromkeys(f"#{e.review_pr or e.pr}" for e in waiting)) + " carry over"
        if await self._policy_send(s, line):
            s.context_sent_at = now_iso()
            log.info("%s: %s — told", s.id, over)
            self._save(s)
            await self._push_changes()

    @staticmethod
    def _cadence_member(s: Session) -> bool:
        """Rule 10's subject: a supervised member, not a seat, on the record that is its run now."""
        return bool(s.supervised and s.seat is None and not s.superseded_by)

    def _is_record(self, s: Session) -> bool:
        """Whether `s` is still the record under its address — not forgotten, replaced by a
        restart, or a node's replica read anew — so a read made off the loop is saved to it."""
        held = self.sessions if s.host == self.host else self.remote.get(s.host, {})
        return held.get(s.id) is s

    async def _cadence_pass(self, records: list[Session]) -> None:  # noqa: C901 — TD-3733
        """Rule 10's read (design §6, TD-258), detached on the reports' cadence: for each supervised
        member, not a seat, each `progress` entry `done` with a `pr` — declared or derived — whose
        `checks` entry is missing, `unknown`, older than the `done`, or read at another head, the
        repo's gate (§5 *The seams*, TD-1011: agent-cadence's script) is run in the registry root the
        record's `repo` names, **one PR per run**, the one longest unread first. A root with no gate is
        unserved: nothing is run there and nothing written. A root the home holds no reading of, a head
        `gh` cannot give and a run with no reading write nothing."""
        try:
            due: list[tuple[str, Session, int, str]] = []
            for s in records:
                if not self._cadence_member(s) or s.repo not in self._repos:
                    continue
                dones: dict[int, str] = {}
                for e in s.progress:
                    if e.status == "done" and isinstance(e.pr, int):
                        # a derived entry is written anew at every derivation, so only the
                        # member's own word dates a new report
                        dones[e.pr] = max(dones.get(e.pr, ""), e.at if e.source == "declared" else "")
                for pr, done_at in dones.items():
                    old = cadence_mod.entry_of(s.checks, pr)
                    if cadence_mod.settled(old) and not cadence_mod.stale(old, done_at):
                        continue  # a merged or closed PR's head no longer moves: the read stands
                    due.append((str((old or {}).get("at") or ""), s, pr, done_at))
            due.sort(key=lambda d: (d[0], d[2]))
            gates: dict[str, str | None] = {}
            for _, s, pr, done_at in due:
                root = str(s.repo)
                if root not in gates:
                    gates[root] = await asyncio.to_thread(cadence_mod.gate, root)
                if gates[root] is None:
                    continue  # unserved (§5): no gate run, nothing written
                # the repo reading's head first (TD-332): `gh` is asked only for a PR that reading lacks
                head = cadence_mod.head_from((self._repos.get(root) or {}).get("prs"), pr)
                if head is None:
                    head = await asyncio.to_thread(cadence_mod.head, root, pr)
                if head is None:
                    continue
                sha, state = head
                merged, closed = state == "merged", state == "closed"
                old = cadence_mod.entry_of(s.checks, pr)
                if old and not cadence_mod.stale(old, done_at) and old.get("sha") == sha:
                    if bool(old.get("merged")) == merged and bool(old.get("closed")) == closed:
                        continue
                    if closed and not old.get("merged"):
                        # closed unmerged at the head it was read at: the read stands, settled — written
                        # only to the record still under its address, as a read is
                        if self._is_record(s) and self._cadence_member(s):
                            old["closed"] = True
                            old.pop("row", None)  # a fail nothing can cure asks nobody (TD-1908)
                            self._save(s)
                        continue
                got = await asyncio.to_thread(cadence_mod.check, root, pr)
                if got is None or not self._is_record(s) or not self._cadence_member(s):
                    continue
                old = cadence_mod.entry_of(s.checks, pr)
                new = cadence_mod.record(old, pr, sha, merged, got, now_iso(), closed=closed)
                s.checks = [*(c for c in s.checks if c.get("pr") != pr), new]
                for e in s.progress:  # its read at the head clears a `done`'s `ci: pending` (TD-637)
                    if e.status == "done" and e.pr == pr and e.ci == "pending":
                        e.ci = None
                log.info("%s: PR #%s read by the cadence check: %s", self._address(s), pr, cadence_mod.said(new))
                self._save(s)
                break  # one PR per run
        except Exception:  # noqa: BLE001 — a detached task: log it, and the next pass tries again
            log.exception("the cadence check's pass failed")
        finally:
            await self._push_changes()

    async def _cadence_line(self, s: Session, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Rule 10's telling (design §6, TD-258), rule 5's two ways. A first fail of an open PR is
        one fixed line typed into the composer of an unattended member of this host that is
        hook-confirmed `idle` — never at a dialog, a wrap-up or a gate pause — and for a member
        that is working, on a node or attended it is the clause every `ao` reply carries
        (`cadence.clause`, read at the home); either way `told` marks it. `read_by` is written the
        first time a reader's reply on the PR's `ask` is seen in the record's mail, and kept."""
        if not self._cadence_member(s) or not s.checks:
            return
        dirty = False
        extras: dict[str, str] | None = None  # an extra seat answers for its seat (§4.9, TD-1547): built once, if read
        for pr in [int(c["pr"]) for c in s.checks]:
            c = cadence_mod.entry_of(s.checks, pr)
            if c is None:
                continue
            if not c.get("read_by"):
                extras = held_mod.extras_of(self._graph().values()) if extras is None else extras
            if not c.get("read_by") and (who := cadence_mod.read_by(s, pr, extras)):
                c["read_by"], dirty = who, True
            if not cadence_mod.untold(c):
                continue
            typed = s.host == self.host and s.unattended and not s.suspended
            if typed and s.state == "idle":
                if not s.told or s.pending or winding(s):
                    continue
                if s.gated or self._profile_gated(s.profile, now, s.team):
                    continue
                ref = next((e.ref for e in reversed(s.progress) if e.status == "done" and e.pr == pr), "")
                if not await self._policy_send(s, cadence_mod.line(c, ref)):
                    continue  # not typed: the next tick looks again
                # the detached read may have replaced the list while the line was typed
                c = cadence_mod.entry_of(s.checks, pr)
                if c is None:
                    continue
            elif typed and s.state != "working":
                continue  # exited, closed or at a dialog: nobody reads a reply now
            c["told"], dirty = now_iso(), True
        if dirty:
            self._save(s)
            await self._push_changes()

    @staticmethod
    def _conventions_member(s: Session) -> bool:
        """Rule 12's subject: a supervised member, not a seat (every fill starts cold, and the hook
        tells it), not finished (never sent to; its next start is told at its start), on the record
        that is its run now — one not running (`scheduled`, `exited`, `closed`) starts again as a
        new record, which the hook tells."""
        if s.state in ("scheduled", "exited", "closed"):
            return False
        return bool(s.supervised and s.seat is None and not s.out_of_work and not s.superseded_by)

    async def _conventions_pass(self, records: list[Session]) -> None:  # noqa: C901 — TD-3733
        """Rule 12 (design §6, TD-258), detached on the reports' cadence: `scripts/cadence_changes.py
        --json` is run once in each registry root that carries it and holds a member to tell, and
        each such member's `conventions_seen` is written from the reading — at the first one after
        its create, the headings landed at or before `created`; later, a heading it does not hold
        that landed after `created` is one `note` from `system` and joins it. The doorbell does
        the waking; nothing is typed here. A root with no script, or a run with no reading,
        writes nothing. In a pinned repo the note carries each entry's body and names the file by the
        resolver's command (TD-1046); a root's empty reading, and a pinned root whose tree cannot be
        made, are logged at info once while they last (`_conventions_quiet`)."""
        try:
            by_root: dict[str, list[Session]] = {}
            for s in records:
                if self._conventions_member(s) and s.repo and s.repo in self._repos:
                    by_root.setdefault(str(s.repo), []).append(s)
            for root, members in by_root.items():
                pinned = await asyncio.to_thread(cadence_mod.pinned, root)
                if not await asyncio.to_thread(conventions_mod.has_script, root):  # a pinned tree may fetch
                    if pinned:
                        payload, why = await asyncio.to_thread(cadence_mod.tree, root)  # cached
                        if payload is not None:
                            why = f"no scripts/{conventions_mod.PINNED_SCRIPT} in the tree"
                        self._conventions_once(root, f"pinned, no tree: {why}")
                    continue
                self._conventions_ended(root, "pinned, no tree: ")
                got, why = await asyncio.to_thread(conventions_mod.read, root)
                if got is None:
                    log.info("%s: %s gave no reading — %s", root, conventions_mod.PINNED_SCRIPT, why)
                    continue
                if not got["entries"]:
                    self._conventions_once(
                        root,
                        "no entries — the checkout's pin may predate agent-cadence's change"
                        if pinned
                        else "no entries — the checkout may predate the migration, "
                        "or still hold docs/cadence-sync.lock beside its pin",
                    )
                else:
                    self._conventions_ended(root, "no entries — ")
                for s in members:
                    if not self._is_record(s) or not self._conventions_member(s):
                        continue  # replaced, or declared out of work, while the script ran
                    first = s.conventions_seen is None
                    sorted_ = conventions_mod.sort(
                        got["entries"], (s.conventions_seen or {}).get("headings"), s.created
                    )
                    if sorted_ is None:
                        continue
                    seen, told = sorted_
                    if not first and seen == (s.conventions_seen or {}).get("headings"):
                        continue
                    s.conventions_seen = {"at": now_iso(), "headings": seen}
                    if told:
                        path = None
                        if pinned:  # a node's container has neither the home's Python nor its launcher
                            on_home = s.host == self.host
                            path = cadence_mod.typed("path", "cadence-changes.md") if on_home else NODE_CHANGES
                        self._system_note(self._address(s), conventions_mod.note(told, got["ref"], path))
                        where = "agent-cadence's changes" if pinned else "docs/cadence-changes.md"
                        log.info("%s: told of %d new in %s", self._address(s), len(told), where)
                    self._save(s)
        except Exception:  # noqa: BLE001 — a detached task: log it, and the next pass tries again
            log.exception("the conventions pass failed")
        finally:
            await self._push_changes()

    async def _sweep_pass(self, today: date) -> None:
        """The event runner (design §4.4 *An entry says what it waits for*, TD-1376), detached: once a UTC day,
        each registered root the home can sweep (`gatesweep.eligible`: pinned, a split ledger, a tree that
        holds the scripts) is swept in a thread, one root at a time, every registered root's board read beside
        its own (`gatesweep.sweep`). Its board items arrive as PRs the home opens and never merges, its lifts as one the
        lifts pass lands (`agent_lifts`, §4.4 *The home lands it*);
        the reading is logged, never stored. A root is marked swept for the day whatever its run said, so a
        failing one is tried again tomorrow, not every tick; why a root is not swept is logged once while it
        lasts (`_sweep_quiet`)."""
        by = gatesweep_mod.by_token(self.host)  # who lifts, in the Log
        try:
            roots = list(self._repos)
            for root in roots:
                if not gatesweep_mod.due(self._swept_on.get(root), today) or root in self._sweeping:
                    continue  # one a lifts rewrite is sweeping is due again on the next tick
                self._swept_on[root] = today
                self._sweeping.add(root)
                try:
                    if await self._sweep_root(root, roots, today, by) is False:
                        self._swept_on.pop(root, None)  # who does the shared work could not be asked: asked again
                finally:
                    self._sweep_done(root)
        except Exception:  # noqa: BLE001 — a detached task: log it, and tomorrow's pass tries again
            log.exception("the gate sweep pass failed")

    def _sweep_done(self, root: str) -> None:
        """A sweep of `root` is over; one whose live ref moved while it ran is due again on the next tick."""
        self._sweeping.discard(root)
        if root in self._resweep:
            self._resweep.discard(root)
            if not self._swept_in_half(root):  # type: ignore[attr-defined] — no second reading of its log (§4.4c)
                self._swept_on.pop(root, None)

    async def _sweep_root(
        self, root: str, roots: list[str], today: date, by: str, *, again: bool = False
    ) -> bool | None:
        """One root's run of the event runner (`_sweep_pass`), or the one that writes a closed lifts PR again
        (`again`, §4.4 *What stops it*). A home that does not do the repo's shared work reads its own log's
        `host-log` gates and no more (§4.4c *A wait each home answers from its own log*, TD-4141). False: nothing
        was read, so the day is not done."""
        ok, why = await asyncio.to_thread(gatesweep_mod.eligible, root)
        if not ok:
            if (root, str(why)) not in self._sweep_quiet:
                self._sweep_quiet.add((root, str(why)))
                log.info("%s: no gate sweep — %s", root, why)
            return None
        ours = await self._does_shared_work(root)  # type: ignore[attr-defined] — §4.4c: the event checks and record pass too
        if ours is None:
            return False
        name = Path(root).name  # the kept answer first: a held home is asked again every tick, and reads no branch
        if ours is not True and (self._homes_held_now(name) or await self._homes_held_why(name)):  # type: ignore[attr-defined]
            return False  # a home held back reads nothing, and reads its log once it is held back no more
        self._sweep_quiet = {(r, w) for r, w in self._sweep_quiet if r != root}
        others = [r for r in roots if r != root and Path(r).is_dir()]
        try:
            host = await self._host_log_args(root)
        except Exception:  # noqa: BLE001 — one root's bad origin is that root's host-log `error`, not the pass's
            log.warning("the host-log arguments for %s could not be read", root, exc_info=True)
            host = {"repo": None, "visibility": "public", "host_file": witness.host_file()}
        followed = self._lift_closed(root)
        lifts = await self._lift_sweep_args(root, again)
        if ours:
            reserve = self._numbers_reserve(root)  # the ids of a moved repo's build entries (§4.4b, TD-3600)
            run = functools.partial(
                gatesweep_mod.sweep,
                root,
                others,
                today_utc=today,
                today_local=date.today(),  # noqa: DTZ011 — a board's date is the person's
                by=by,
                host=host,
                reserve=reserve,
                **lifts,
            )
        else:
            before = (self._repos.get(root) or {}).get("host_log_stuck") or []
            run = functools.partial(
                gatesweep_mod.host_log_sweep, root, today_utc=today, by=by, host=host, stuck_before=before, **lifts
            )
        got, why = await asyncio.to_thread(run)
        await self._lift_pass_ended(root, followed if got is not None else set())
        if got is None:
            log.warning("%s: the gate sweep gave no reading — %s", root, why)
            return None
        if not ours:
            self.__dict__.setdefault("_swept_half", {})[root] = today
        await self._keep_stuck(root, got.get("stuck") or [])
        log.info("%s: gate sweep — %s", root, gatesweep_mod.summary(got))
        return None

    async def _keep_stuck(self, root: str, stuck: list[dict[str, str]]) -> None:
        """What this home's log answered and it could not lift, kept with the repo's reading until a later reading is
        clear of it (§4.4c), for `ao repo homes`; a full sweep leaves none, filing its own."""
        if (cur := self._repos.get(root)) is None or stuck == (cur.get("host_log_stuck") or []):
            return
        self._repos[root] = {**cur, "host_log_stuck": stuck}
        if hasattr(self._repos, "bump"):
            self._repos.bump(root)
        self.repos_store.save(self._repos)

    async def _host_log_args(self, root: str) -> dict[str, Any]:
        """What the event runner hands `hostlog.py check` for `root`'s host-log gates (§4.4 *The check*, TD-1388):
        its `<repo>` id (`_repo_id`, on the loop), its visibility (`private` only for a private repo; an internal,
        unknown or unread one `public`), read from the forge once per agent start and a failed read tried again
        at the next due reading, and the home's host file."""
        rid = await self._repo_id(root)
        vis = self._visibility.get(root)
        if vis is None:
            remote = str((self._repos.get(root) or {}).get("remote") or "")
            if not remote:
                remote = await asyncio.to_thread(reports.git_origin, root)
            if got := await asyncio.to_thread(gatesweep_mod.forge_visibility, root, remote):
                self._visibility[root] = vis = got
        return {
            "repo": rid,
            "visibility": "private" if vis == "private" else "public",
            "host_file": witness.host_file(),
        }

    def _conventions_once(self, root: str, line: str) -> None:
        """Rule 12's info line for `root`, logged once while it lasts (TD-1046)."""
        if (root, line) not in self._conventions_quiet:
            self._conventions_quiet.add((root, line))
            log.info("%s: %s", root, line)

    def _conventions_ended(self, root: str, prefix: str) -> None:
        """The condition of `root`'s lines starting `prefix` has ended: the next time it holds, it is logged."""
        self._conventions_quiet -= {
            (r, line) for r, line in self._conventions_quiet if r == root and line.startswith(prefix)
        }

    @staticmethod
    def _held_member(s: Session) -> bool:
        """Rule 11's subject: a supervised member whose record carries `review`, on the record that
        is its run now."""
        return bool(s.supervised and s.review and not s.superseded_by)

    async def _held_pass(self, records: list[Session], now: datetime) -> None:  # noqa: C901 — TD-3734
        """Rule 11's read (design §6, TD-258), detached on the reports' cadence: for each supervised
        member whose record carries `review`, each `progress` entry `done` with a `pr` is read once
        it has merged — its files against the record's `held:` globs, in the registry root the
        record's `repo` names, `held.READS` PRs a run, the longest unread first. A PR touching no
        held path, one merged before the record was created, and one its reader replied on (`held.
        read_by`) are settled, in memory: a restarted home reads each once more, and since mail
        is pruned, a PR merged longer ago than half `mail.MAIL_RETENTION` is settled unjudged. A
        held PR with no reply `held.GRACE` after its merge is a **crossing**: an entry on `held_missed` and one
        `system` note to the person. A PR not merged yet, a failed read and a root the home holds
        no reading of write nothing and are read again."""
        try:
            due: list[tuple[float, Session, int]] = []
            for s in records:
                if not self._held_member(s) or s.repo not in self._repos:
                    continue
                addr = self._address(s)
                crossed = {c.get("pr") for c in s.held_missed}
                for pr in {e.pr for e in s.progress if e.status == "done" and isinstance(e.pr, int)}:
                    if pr not in crossed and (addr, s.created, pr) not in self._held_settled:
                        due.append((self._held_tried.get((addr, pr), 0.0), s, pr))
            due.sort(key=lambda d: (d[0], d[2]))
            extras = held_mod.extras_of(self._graph().values())  # an extra seat answers for its seat (§4.9, TD-1547)
            for _, s, pr in due[: held_mod.READS]:
                addr = self._address(s)
                self._held_tried[(addr, pr)] = time.monotonic()
                try:
                    files, merged = await asyncio.to_thread(held_mod.pr_read, pr, str(s.repo))
                except RuntimeError:
                    continue  # no reading: never a crossing by default
                if merged is None or not self._is_record(s) or not self._held_member(s):
                    continue
                paths = held_mod.held_paths(files, s.review)
                # mail is pruned: past half its retention the reply that would clear a PR may be
                # gone (a restarted home, a first promote), and that is no reading, never a crossing
                old = mail.MAIL_RETENTION is not None and now - merged > mail.MAIL_RETENTION / 2
                read = held_mod.read_by(s, pr, files, extras)
                if not paths or merged <= _parse(s.created) or read or old:
                    self._held_settled.add((addr, s.created, pr))
                    self._held_tried.pop((addr, pr), None)
                    continue
                if now - merged < held_mod.GRACE or any(c.get("pr") == pr for c in s.held_missed):
                    continue  # the reader merges, then replies: looked at again
                self._held_settled.add((addr, s.created, pr))  # told once, whatever clears the entry
                self._held_tried.pop((addr, pr), None)
                entry = held_mod.crossing(pr, paths, now_iso())
                s.held_missed = [*s.held_missed, entry]
                reader = str((s.review or {}).get("reader") or "")
                self._system_note(PERSON, held_mod.note(entry, reader, addr), fold=f"held-missed:{addr}:{pr}")
                log.info("%s: %s", addr, held_mod.said(entry, reader))
                self._save(s)
        except Exception:  # noqa: BLE001 — a detached task: log it, and the next pass tries again
            log.exception("the held-path pass failed")
        finally:
            await self._push_changes()

    async def _held_line(self, s: Session, now: datetime) -> None:
        """Rule 11's telling (design §6, TD-258), rule 5's two ways. A crossing the member has not
        been told of is one fixed line typed into the composer of an unattended member of this host
        that is hook-confirmed `idle` — never at a dialog, a wrap-up or a gate pause; a member that
        is working, on a node or attended reads it as the clause on its next `ao` reply
        (`held.clause`, which the reply marks told). `told` marks it either way."""
        if not self._held_member(s) or not held_mod.untold(s.held_missed):
            return
        if not (s.host == self.host and s.unattended and not s.suspended and s.state == "idle"):
            return
        if not s.told or s.pending or winding(s):
            return
        if s.gated or self._profile_gated(s.profile, now, s.team):
            return
        reader = str((s.review or {}).get("reader") or "")
        for pr in [c.get("pr") for c in held_mod.untold(s.held_missed)]:
            c = next((c for c in held_mod.untold(s.held_missed) if c.get("pr") == pr), None)
            if c is None or not await self._policy_send(s, held_mod.line(c, reader)):
                return  # not typed: the next tick looks again
            # the detached read may have replaced the list while the line was typed
            for c in s.held_missed:
                if c.get("pr") == pr:
                    c["told"] = now_iso()
            self._save(s)
            await self._push_changes()
            return  # one line a tick: the composer holds the one just typed

    async def _lane_news(self, s: Session, now: datetime) -> None:  # noqa: C901 — TD-3733
        """Rule 6 (design §6, TD-195): a supervised member, not a seat, that declared out of work is
        told when its lane gains entries. The first tick that sees the declaration writes
        `lane_seen` — the ids in its repo's ledger reading that match its lane; a later reading
        holding a matching id not in it, while the member is live, not winding down, not gated and
        not suspended, becomes one `note` from `system` naming the new ids, which are then added,
        so each is told once. The doorbell does the waking; nothing is typed here. No reading —
        the repo not in this home's registry, or its file unreadable — writes nothing.

        **The first write is the ledger at the declaration** (TD-227): the file as the last commit of
        `origin/<default>` before `out_of_work.at` held it, so an entry merged between the
        declaration and a first tick that comes late (a promote, a home down) is new and is told;
        where the history cannot be read, the reading at this tick, the log saying which."""
        if not (s.supervised and s.out_of_work) or s.seat is not None or s.superseded_by:
            return
        if s.scale is not None:
            return  # an extra is never told: out of work, it closes, and new work fills a held one (rule 14)
        facts = self._repos.get(s.repo or "") or {}
        led = facts.get("ledger") or {}
        if "error" in led or not isinstance(led.get("entries"), list) or seams_mod.unserved(facts):
            return  # an unserved repo's lane reads empty (§5 *The seams*, TD-1011)

        who = self._address(s)

        def matching(got: list[Any]) -> list[str]:
            return [
                str(e["id"])
                for e in got
                if isinstance(e, dict) and e.get("id") and ledger_mod.lane_matches(s.lane, e, s.team, who)
            ]

        ledger_ids = matching(led["entries"])
        # the board's decided lines are work in the lane too (§6 rule 6, TD-384): never in the first
        # `lane_seen`, so one that sat unclaimed while its member declared is told on the next tick
        order_ids = [i for i in matching(_orders(self._repos.get(s.repo or ""))) if i not in ledger_ids]
        ids = ledger_ids + order_ids
        if s.lane_seen is None:
            seen, read = list(ledger_ids), "the reading at this tick"
            root, rel = (self._repos.get(s.repo or "") or {}).get("root") or s.repo, s.ledger or led.get("path")
            try:
                at = _parse(str((s.out_of_work or {}).get("at")))
            except (ValueError, TypeError):
                at = None
            if root and rel and at is not None:
                decl = dict(s.out_of_work or {})
                then, why, tip = await asyncio.to_thread(self._ledger_then, s, str(root), str(rel), at)
                if s.out_of_work != decl or s.lane_seen is not None:
                    return  # the declaration moved while git was read: the next tick looks afresh
                if then is not None and tip is not None:
                    # an entry the checkout holds and origin's tip does not (a branch checked out here)
                    # is seen, untold, or every tick after this one, which reads the checkout, would
                    # tell it as new — and again after each `none`
                    seen = matching(then)
                    on_tip = set(matching(tip))
                    seen += [i for i in ledger_ids if i not in on_tip and i not in seen]
                    read = f"the ledger at the declaration ({why}), the checkout's own entries seen"
                else:
                    read = f"the reading at this tick ({why})"
            s.lane_seen = {"at": now_iso(), "ids": seen}
            self._save(s)
            log.info("%s: lane_seen from %s", self._address(s), read)
            # and on: an entry merged since the declaration is told on this tick
        # the lane's memory, never the ledger's (§6 rule 6, TD-407): an id the lane no longer takes
        # leaves it, written for a gone member as for a live one, so an entry that comes back is news
        pruned, new = work_mod.reread(s, [*led["entries"], *_orders(self._repos.get(s.repo or ""))], who=who)
        if pruned is not s.lane_seen:
            s.lane_seen = pruned
            self._save(s)
        # a work order the member itself closed is no news while the reading that holds it predates the
        # close (TD-1389): untold and unseen, so a reading after the `done` that still holds it is told
        closed = self._closed_untold(s, new, facts)
        new = [i for i in new if i not in closed]
        # a work order the member dropped itself is no news to it while its answer is the one it was last
        # told (TD-1706): seen untold, before any return, so a sibling's release of it is still told below;
        # a line answered again stays new, and its mark's `told` moves only where the note is sent
        quiet, answered = self._released_untold(s, new, facts)
        if quiet:
            new = [i for i in new if i not in quiet]
            s.lane_seen = {**s.lane_seen, "ids": [*s.lane_seen.get("ids", []), *quiet]}
            self._save(s)
        seen = set(s.lane_seen.get("ids") or [])
        drops = self._lane_drops(s, [i for i in ids if i in seen])
        if not (new or drops) or is_ended(s) or s.suspended:
            return
        if winding(s) or (s.run_until and now >= _parse(s.run_until)):
            return
        if s.gated or self._profile_gated(s.profile, now, s.team):
            return
        if s.balance_refused and self._balance_of(s):
            return  # its claims are refused while its team is over its line (§6 *Balance*): told once it clears
        # a new id a live sibling already holds is its holder's (TD-899): seen untold, so only its
        # release is news, as a dropped lease — else every `none` beside a held decided line is told it
        leased = self._leased(s, new)
        s.lane_seen = {**s.lane_seen, "at": now_iso(), "ids": [*s.lane_seen.get("ids", []), *new]}
        new = [i for i in new if i not in leased]
        if not (new or drops):
            self._save(s)
            return
        if drops:
            s.lane_seen["dropped"] = {**(s.lane_seen.get("dropped") or {}), **{i: at for i, _, at in drops}}
        if s.released and (moved := {i: a for i, a in answered.items() if i in new}):
            s.released = {**s.released, **{i: {**s.released[i], "told": a} for i, a in moved.items()}}
        told = [*new, *(f"{i} (dropped by {who})" for i, who, _ in drops)]
        named = ", ".join(told[:LANE_NEWS_NAMED]) + (
            f" and {len(told) - LANE_NEWS_NAMED} more" if len(told) > LANE_NEWS_NAMED else ""
        )
        count = f"{len(told)} entr{'y' if len(told) == 1 else 'ies'}"
        self._system_note(
            self._address(s),
            f"your lane gained {count} since you declared out of work: {named} — read the "
            f"{'ledger and the board' if any(i in order_ids for i in new) else 'ledger'} on "
            "`origin/main`, then claim one or declare again",
        )
        self._save(s)
        log.info("%s: told of %s new in its lane", self._address(s), count)

    @staticmethod
    def _released_untold(
        s: Session, ids: list[str], facts: Mapping[str, Any]
    ) -> tuple[list[str], dict[str, dict[str, Any] | None]]:
        """Of `ids`, the work orders `s` carries a `released` mark for (design §6 rule 6 *save one the member
        itself released*, TD-1706): those whose answer in the reading is still the mark's `told`, which are no
        news to it, and those answered since, each with its new answer — told once, as news. A reading that
        does not hold the order, or carries `error`, leaves it as news as before."""
        quiet: list[str] = []
        answered: dict[str, dict[str, Any] | None] = {}
        for i in ids:
            mark = (s.released or {}).get(i)
            held = _order_reading(facts, i) if isinstance(mark, dict) else None
            if held is None or i not in held:
                continue
            now = _answer(held[i], i)
            if now == mark.get("told"):
                quiet.append(i)
            else:
                answered[i] = now
        return quiet, answered

    def _release(self, s: Session, ref: str) -> None:
        """The `released` mark of a work order `s` itself dropped (design §6 rule 6, TD-1706): written only where
        the home's reading holds the order, both values its answer there. The caller saves."""
        held = _order_reading(self._repos.get(s.repo or ""), ref)
        if held is None or ref not in held:
            return
        answer = _answer(held[ref], ref)
        s.released = {**(s.released or {}), ref: {"at_drop": answer, "told": answer}}

    @staticmethod
    def _teams_settings() -> dict[str, Any]:
        """The teams' settings for the join's `on_work` read; {} where they cannot be read (each team's default)."""
        try:
            return settings_mod.teams(settings_mod.load())
        except Exception:  # noqa: BLE001 — a settings file that cannot be read is each team's default
            log.exception("reading the teams' settings for the join failed")
            return {}

    def _designers(self, root: str, settings: Mapping[str, Any]) -> list[dict[str, Any]]:  # noqa: C901 — TD-3734
        """The repo's designers to reach as `workorders.join` reads them (design §6 rule 6 *save a design's answer*,
        TD-1705): each record of `root` (a node's included) that is a supervised member of a team, not a seat and not
        an extra, not superseded, not sat out and not run-only, whose lane holds `design-first`, and that is live or
        that rule 8 would start for work — its team wound down, or it finished while its team runs on, under any
        `on_work` but `off` — as `{id, lane, released, words}`: its address, its lane, its own `released` marks, and
        its newest progress word on each ref read along its line of successors (`superseded_by`)."""
        graph = self._graph()
        by_team: dict[str, list[Session]] = {}
        for r in graph.values():
            if r.team:
                by_team.setdefault(r.team, []).append(r)
        line: dict[str, list[Session]] = {}  # the current record's address → every record of its line
        for r in graph.values():
            cur, seen = r, set()
            while cur.superseded_by and (key := self._from_host(cur.superseded_by, cur.host or self.host)) in graph:
                if key in seen:
                    break
                seen.add(key)
                cur = graph[key]
            line.setdefault(self._address(cur), []).append(r)
        out = []
        for r in graph.values():
            if r.repo != root or not r.team or not r.supervised or r.seat is not None or r.scale or r.superseded_by:
                continue
            if work_mod.sat_out(r) or r.run_only or "design-first" not in (r.lane or []):
                continue
            if r.state in work_mod.DEAD:
                team = by_team.get(r.team) or []
                if (settings.get(r.team) or {}).get("on_work", settings_mod.ON_WORK_DEFAULT) == "off":
                    continue
                if work_mod.team_wound_down(team) is None and r not in work_mod.finished_alone(team):
                    continue
            words: dict[str, tuple[str, str]] = {}
            for p in line.get(self._address(r)) or [r]:
                for pe in p.progress:
                    if pe.ref not in words or str(pe.at) > words[pe.ref][1]:
                        words[pe.ref] = (pe.status, str(pe.at))
            out.append(
                {"id": self._address(r), "lane": list(r.lane), "released": dict(r.released or {}), "words": words}
            )
        return out

    def _joined(self, root: str, wos: Any, led: Any, settings: Mapping[str, Any] | None = None) -> Any:
        """`wos` with its orders joined (`workorders.join`, design §6 rule 6 *save a design's answer*, TD-1705), the
        same object where no field moved. Where the join cannot be made — a ledger reading that carries `error`, or
        none, or a join that raised — the stored reading's fields are carried onto the orders by id
        (`workorders.carry`), so a fresh board read never drops a routing the stored one holds. No order that is a
        design's answer: nothing is read but the orders."""
        if not isinstance(wos, dict) or not wos.get("orders"):
            return wos
        orders = wos["orders"]
        try:
            if not isinstance(led, dict) or "error" in led or not isinstance(led.get("entries"), list):
                raise _NoJoin
            if not any(isinstance(o, dict) and workorders.design_of(o) for o in orders):
                got = workorders.join(orders, [], [])  # none routed: any routed field goes
            else:
                teams = self._teams_settings() if settings is None else settings
                got = workorders.join(orders, led["entries"], self._designers(root, teams))
        except Exception as e:  # noqa: BLE001 — the stored fields stand; the next tick joins again
            if not isinstance(e, _NoJoin):
                log.exception("joining the work orders of %s failed", root)
            was = ((self._repos.get(root) or {}).get("work_orders") or {}).get("orders") or []
            got = workorders.carry(orders, was)
        return wos if all(a is b for a, b in zip(got, orders, strict=True)) else {**wos, "orders": got}

    async def _join_orders(self) -> None:
        """The join on every tick (design §6 rule 6 *save a design's answer*, TD-1705): each stored reading's
        orders joined against the records as they are now, saved and pushed only where a field moved."""
        moved = []
        for root, facts in list(self._repos.items()):
            try:
                wos = facts.get("work_orders")
                got = self._joined(root, wos, facts.get("ledger"))
            except Exception:  # noqa: BLE001 — one repo's surprise is a log line, never the others'
                log.exception("joining the work orders of %s failed", root)
                continue
            if got is not wos:
                self._repos[root] = {**facts, "work_orders": got}
                moved.append(root)
        if moved:
            self.repos_store.save(self._repos)
            for root in moved:
                await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})

    def _released_prune(self, s: Session) -> None:
        """Rule 6's pass over every record of a repo, at work or not (TD-1706): a `released` mark whose order
        the repo's reading no longer holds (the line closed, the PR merged or went green) is removed; a reading
        that carries `error`, or none, removes no mark."""
        if not s.released:
            return
        facts = self._repos.get(s.repo or "")
        gone = [
            i for i in s.released if (held := _order_reading(facts, i)) is not None and i not in held
        ]  # fmt: skip
        if gone:
            s.released = {i: m for i, m in s.released.items() if i not in gone} or None
            self._save(s)

    @staticmethod
    def _closed_untold(s: Session, ids: list[str], facts: Mapping[str, Any]) -> set[str]:
        """Of `ids`, the work orders `s` itself reported `done` (design §6 rule 6, TD-1389) whose reading was
        taken no later than that `done` — a `board:<key>` the board reading's `work_orders.at`, a `pr:<n>`
        the PR reading's `prs.at` (a `done` naming the PR in its `pr` counts too) — so the line or PR the
        member just closed, still in a reading up to `REPOS_EVERY` old, is not told back to it as news. A
        reading with no instant predates every `done`; a `done` whose instant cannot be read is none."""

        board_at = instant((facts.get("work_orders") or {}).get("at"))
        prs_at = instant((facts.get("prs") or {}).get("at"))
        out: set[str] = set()
        for i in ids:
            if i.startswith(workorders.PREFIX):
                read, n = board_at, None
            elif i.startswith(workorders.PR_PREFIX):
                read, n = prs_at, i[len(workorders.PR_PREFIX) :]
            else:
                continue
            done = [
                at
                for e in s.progress
                if e.status == "done" and (e.ref == i or (n is not None and str(e.pr) == n))
                if (at := instant(e.at)) is not None
            ]
            if done and (read is None or read <= max(done)):
                out.add(i)
        return out

    def _ledger_then(self, s: Session, root: str, rel: str, at: datetime) -> tuple[Any, str, Any]:
        """The ledger's entries as `origin/<default>` held them before `at`, what was read, and its tip read as
        the checkout's reading is (`(None, why, None)` where the history cannot be read) — rule 6's first write
        at a declaration (TD-227) and rule 8's baseline at a record's end (TD-781). Blocking: git is read."""
        resolve = ledger_mod.Registry(hosts.local_host().repos())
        # a live check stood in the lane at `at` when its `event (live…)` gates were lifted then: the gate
        # alone holds, its `live` reading never (§4.9b *The `Kind:` line names the build; it holds nothing*,
        # TD-1452), so neither read needs the live commit
        then, why = ledger_mod.entries_before(root, rel, at, resolve=resolve)
        if then is None:
            return then, why, None
        tip = ledger_mod.entries_before(root, rel, None, resolve=resolve)[0]
        # both marked by the settle clock as it stands, so an entry still settling is not seen now and is told
        # once it settles (§4.4, TD-710); `then` as the clock stood at `at`, so one settling then is told when
        # it settles
        facts = self._repos.get(s.repo or "") or {}
        remote = str(facts.get("remote") or "")
        for got, when in ((then, at), (tip, datetime.now(UTC))):
            if got is not None and not seams_mod.unserved(facts):  # no settle in an unserved repo (TD-1011)
                TickMixin._settle(root, remote, got, when, fresh=False)
        return then, why, tip

    def _lane_drops(self, s: Session, held: list[str]) -> list[tuple[str, str, str]]:
        """Rule 6's dropped lease (design §6, TD-258): of the ids `s` has seen and its lane still
        matches, each one a record of the same repo let go — a `dropped` entry in its `progress`
        later than `s`'s declaration and than the drop `lane_seen` holds for the id — and that no
        live record holds a lease on now, as `(id, the dropper's name, the drop's instant)`, the
        latest drop of each. An instant that cannot be read is no drop."""
        if not held:
            return []
        told = s.lane_seen.get("dropped") if isinstance((s.lane_seen or {}).get("dropped"), dict) else {}

        declared = instant((s.out_of_work or {}).get("at"))
        if declared is None:
            return []
        # a kept instant that cannot be read is no memory of that id's drop, and the others stand
        since = {i: max(declared, instant(told.get(i)) or declared) for i in held}
        last: dict[str, tuple[datetime, str, str]] = {}
        leased = self._leased(s, held)  # taken again since: the lease's holder is who it is news to
        for r in self._repo_peers(s):
            for e in r.progress:
                if e.ref not in since or e.status != "dropped":
                    continue
                at = instant(e.at)
                if at is not None and at > since[e.ref] and (e.ref not in last or at > last[e.ref][0]):
                    last[e.ref] = (at, r.name, e.at)
        return [(i, last[i][1], last[i][2]) for i in held if i in last and i not in leased]

    def _repo_peers(self, s: Session) -> list[Session]:
        """Every other record of `s`'s repo, here and on the nodes."""
        every = (*self.sessions.values(), *(r for recs in self.remote.values() for r in recs.values()))
        return [r for r in every if r is not s and r.repo and r.repo == s.repo]

    def _leased(self, s: Session, ids: Collection[str]) -> set[str]:
        """The `ids` another live record of `s`'s repo holds an unexpired declared lease on (design §4.8
        *A claim is a lease*, `LEASE_TTL`). An instant that cannot be read holds nothing."""
        if not ids:
            return set()
        now = datetime.now(UTC)
        out: set[str] = set()
        for r in self._repo_peers(s):
            if r.state in ("exited", "closed", "scheduled"):
                continue
            for e in r.progress:
                if e.ref not in ids or e.status != "claimed" or e.source != "declared":
                    continue
                if (at := instant(e.at)) is not None and now - at < LEASE_TTL:
                    out.add(e.ref)
        return out

    async def _schedules(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """§6 *Schedule* (TD-133): a team start at a window's reset, the person's standing press kept as
        `teams.<team>.schedule: {start: reset, profile, window}` in `settings.yml`. The instant is that
        window's `resets` in the profile's account reading (`_gate_reading`; no reading, no fire). The
        home keeps, on its host record under the team, `schedule_next` — the upcoming reset last read,
        with the rule it was read for, so a reading that has already rolled to the next week still
        fires the one that passed — and `schedule_fired`, the reset last acted on, so a restart of the
        agent never fires one twice. At a reset the team's records are replayed as rule 8's start
        replays them (`_work_replays`: ended by the team's own ending, none suspended or at its ceiling,
        a launch record each, the lead first, a seat held), `why: schedule`, the start's instant and
        `of` on each entry, and `work_waiting` goes. A team with anything live, a stopped one (a person's
        stop is never undone) or one with no launch record is left alone and the reset counted as
        fired; a member on a node whose link is down holds the start to the next tick. At the home only."""
        if self.mode != "home":
            return
        try:
            doc = settings_mod.load()
            conf = settings_mod.teams(doc)
        except Exception as e:  # noqa: BLE001 — a policy's surprise is a log line; the next tick reads again
            log.exception("reading the teams' settings for a schedule failed")
            steps.step_caught(e)
            return
        teams = self._host_rec.setdefault("teams", {})
        by_team: dict[str, list[Session]] = {}
        for r in self._graph().values():
            if r.team:
                by_team.setdefault(r.team, []).append(r)
        dirty = False
        for team in sorted(
            set(conf) | {t for t, rec in teams.items() if isinstance(rec, dict) and "schedule_next" in rec}
        ):
            try:
                before = teams.get(team) if isinstance(teams.get(team), dict) else {}
                # worked on a copy and written back only when the pass ends, so a surprise mid-way loses no reset
                rec = copy.deepcopy(before)
                rule = (conf.get(team) or {}).get("schedule")
                if rule and not rule.get("profile") and self._first_shape_off and teamstore.switched(doc, team):
                    # a switched team's rule names a login and sets the started mark (§6 *Schedule*, TD-2065)
                    self._schedule_switched(team, rule, rec, doc, now)
                # after the cut-over no first-shape rule replays a team (§4.9e), and before it no login's rule fires
                elif not rule or not rule.get("profile") or self._first_shape_off:
                    rec.pop("schedule_next", None)  # cleared: nothing upcoming; `schedule_fired` stays, a fact
                else:
                    await self._schedule_team(team, rule, rec, by_team.get(team) or [], now)
                if rec == before:
                    continue
                dirty = True
                if rec:
                    teams[team] = rec
                else:
                    teams.pop(team, None)
            except Exception:  # noqa: BLE001 — one team's surprise is a log line, never another's
                log.exception("reading %s's schedule failed", team)
        if dirty:
            try:
                self.host_store.save(self._host_rec)
            except OSError:
                log.exception("writing the home's host record failed")
            await self._push_changes()

    async def _schedule_team(
        self, team: str, rule: dict[str, Any], rec: dict[str, Any], records: list[Session], now: datetime
    ) -> None:
        """One team's schedule on one tick (`_schedules`): `rec` is a copy of its host record, written in
        place. Instants are compared parsed and kept in one spelling, so a reading that spells the same
        reset differently is the same reset. A reset found more than `SCHEDULE_LATE` after it passed — a
        stale reading when the schedule is set, an agent down across it — is counted and starts nothing:
        a team starts at a reset, never at an arbitrary hour after one."""
        which = {"profile": rule["profile"], "window": rule["window"]}
        resets: datetime | None = None
        for w in self._gate_reading(rule["profile"]).get("windows") or []:
            if isinstance(w, dict) and w.get("label") == rule["window"]:
                resets = _instant(w.get("resets")) or resets
        due = self._schedule_due(team, which, resets, rec, now)
        if due is None:
            return
        how = await self._schedule_start(team, records, now, _iso_of(due))
        self._schedule_fired(which, rec, due, how)

    def _schedule_switched(
        self, team: str, rule: dict[str, Any], rec: dict[str, Any], doc: dict[str, Any], now: datetime
    ) -> None:
        """A switched team's schedule on one tick (§6 *Schedule*, *After the cut-over*; §4.9d *When it runs*,
        TD-2065), in `_schedule_team`'s once-per-reset bookkeeping: the rule's login while it is in the team's list,
        else the first (`_schedule_login`), and that login's account's reset. Nothing is waited for where the list is
        empty or the login is metered. At the reset the started mark is set on a team that is not started and either
        has no `stopped` record or was stopped by its stop time; a team the person wound down waits for their Start,
        and one whose repo the home reads as unserved is left alone, logged with the lack (§4.9d *A team whose repo is
        unserved is not started*, TD-2936). Either way the reset counts as fired. Nothing is replayed: the stage pass
        reads the mark. The homes' files are asked in a task of their own (`_schedule_ask`) and the reset held until a
        later tick finds the answer. Nothing here awaits, so `rec` is the record as it stands when that is applied."""
        login = self._schedule_login(doc, team, rule)
        if login is None:
            rec.pop("schedule_next", None)  # nothing upcoming; `schedule_fired` stays, a fact
            return
        which = {"login": login, "window": rule["window"]}
        # what the reset was held for on the last tick, read before `_schedule_due` writes the next one
        waited = rec["schedule_next"].get("held") if isinstance(rec.get("schedule_next"), dict) else None
        due = self._schedule_due(team, which, self._login_resets(login, rule["window"]), rec, now)
        if due is None:
            return
        held = {team: rec}  # `rec` is the team's own host record, so its mark is written in it
        stopped = rec.get("stopped")
        repo = str(((doc.get("teams") or {}).get(team) or {}).get("repo") or "").strip()
        why = seams_mod.unserved_refusal(team, repo, seams_mod.reading_named(self._repos, repo))
        if teamstore.started(held, team) or (isinstance(stopped, dict) and stopped.get("by") != "until"):
            log.info(
                "schedule: %s at the reset %s is started or wound down by the person: left alone", team, _iso_of(due)
            )
            how = "left"
        elif why:  # a repo the home reads as unserved starts no team (§4.9d, TD-2936)
            log.info("schedule: %s at the reset %s is left alone: %s", team, _iso_of(due), why)
            how = "left"
        else:
            key = (repo, *which.values(), _iso_of(due))
            answer = self._schedule_ask(team, repo, key, now)
            if answer is None:  # no answer yet: the reset is held under the wait it already had
                how = "wait-check" if waited == SCHEDULE_WAITS["wait-check"] else "wait-branch"
            elif (refused := answer[0]) is not None:
                how, words = refused
                if how != "left":
                    self._schedule_again[team] = now + SCHEDULE_ASK_PAUSE
                if self._schedule_said.get(team) != (key[-1], how):  # a wait is said once, not every try
                    self._schedule_said[team] = (key[-1], how)
                    said = "is left alone" if how == "left" else "waits"
                    log.info("schedule: %s at the reset %s %s: %s", team, key[-1], said, words)
            else:
                teamstore.mark_started(held, team, "schedule", now_iso())
                log.info("schedule: %s started at the reset %s", team, _iso_of(due))
                how = "started"
        self._schedule_fired(which, rec, due, how)

    def _schedule_ask(
        self, team: str, repo: str, key: tuple[str, ...], now: datetime
    ) -> tuple[tuple[str, str] | None] | None:
        """What the homes' files answered for the start `key` names, as `(answer,)`, the answer `_schedule_homes`'; None
        while there is none. They are asked over the network, so in a task the tick never waits for, one a team: one
        still running is left to end, an answer for another start is dropped, and after a wait the next ask is no sooner
        than `SCHEDULE_ASK_PAUSE` on."""
        had = self._schedule_asks.get(team)
        if had is not None:
            if not had[1].done():
                return None
            del self._schedule_asks[team]
            if had[0] == key:
                return (had[1].result(),)
        if (again := self._schedule_again.get(team)) is None or now >= again:
            ask = self._schedule_homes(team, repo)  # type: ignore[attr-defined]
            self._schedule_asks[team] = (key, asyncio.create_task(ask, name=f"schedule-{team}"))
        return None

    def _schedule_due(
        self, team: str, which: dict[str, str], resets: datetime | None, rec: dict[str, Any], now: datetime
    ) -> datetime | None:
        """The reset to act on now, or None (`_schedule_team`'s bookkeeping, `rec` written in place): `which` names
        the rule's reading (its profile or login, and window), `resets` that reading's reset. A reset already fired,
        or found more than `SCHEDULE_LATE` after it passed, is None, the late one counted as fired."""
        nxt = rec.get("schedule_next") if isinstance(rec.get("schedule_next"), dict) else {}
        upcoming = _instant(nxt.get("at")) if {k: nxt.get(k) for k in which} == which else None
        if upcoming is None and resets is None:
            key = (team, *which.values())
            if key not in self._schedule_quiet:  # said once a run: a window never reported, or no reading yet
                self._schedule_quiet.add(key)
                log.info("schedule: %s has no reset to wait for: no reading of %s's %s", team, *key[1:])
            return None
        due = upcoming if upcoming is not None and upcoming <= now else None
        if due is None and resets is not None and resets <= now:
            due = resets  # a reading not yet rolled past its own reset
        if resets is not None and resets > now:
            rec["schedule_next"] = {**which, "at": _iso_of(resets)}
        elif due is not None and due == upcoming:
            rec.pop("schedule_next", None)  # acted on below; the next reading names the next reset
        if due is None or _instant(rec.get("schedule_fired")) == due:
            return None
        held = bool(nxt.get("held")) and due == upcoming  # a reset already held (a link, the tmux server) is never late
        if now - due > SCHEDULE_LATE and not held:
            log.info("schedule: %s's reset %s passed %s ago: counted, nothing started", team, _iso_of(due), now - due)
            rec["schedule_fired"] = _iso_of(due)
            return None
        return due

    def _schedule_fired(self, which: dict[str, str], rec: dict[str, Any], due: datetime, how: str) -> None:
        """What a start at the reset leaves on the team's host record: `started`, `left`, or a wait, `SCHEDULE_WAITS`'
        — a member's node link down, the tmux server's refusal (§4.1, TD-2514), a member's adapter its host does not
        have (§4.3, TD-3443), or the homes' branch not read or written, or their ten minutes' check (§4.4c)."""
        how, _, tool = how.partition(":")  # `wait-ok:<tool>`: the tool whose OK is waited for
        if how in SCHEDULE_WAITS:
            # held, with its why: the same reset, next tick, however long the wait lasts; `held` names which, for the
            # starts note (§6 *Schedule*; an older record's `true` is a link)
            rec["schedule_next"] = {**which, "at": _iso_of(due), "held": SCHEDULE_WAITS[how]}
            if tool:
                rec["schedule_next"]["adapter"] = tool
            return
        rec["schedule_fired"] = _iso_of(due)
        if how == "started":
            rec.pop("work_waiting", None)  # a schedule's start clears rule 8's mark (§6 rule 8)

    async def _schedule_start(self, team: str, records: list[Session], now: datetime, due: str) -> str:
        """The start at a reset: `started` when records were replayed, `left` when there was nothing to
        start (a live team, one a person stopped, no launch record), `wait` while a member's node link is
        down, `wait-adapter` while a member's adapter is one its host does not have (§4.3, TD-3443), `wait-tmux` while
        the tmux server would refuse its starts here (§4.1, TD-2514) — each wait tries the reset again on the next
        tick."""
        if work_mod.team_wound_down(records) is None:
            log.info("schedule: %s at the reset %s is live or stopped: left alone", team, due)
            return "left"
        replays = self._work_replays(records, now)
        if not replays:
            log.info("schedule: %s at the reset %s has no record to replay: a schedule never invents a team", team, due)
            return "left"
        down = [r.host for r in replays if r.host != self.host and r.host not in self._link_muxes]
        if down:
            log.info("schedule: %s waits for the link to %s", team, ", ".join(dict.fromkeys(down)))
            return "wait"
        if (gone := self._team_adapter_gone(replays)) is not None:
            log.info("schedule: %s waits for the adapter %s on %s", team, gone.adapter, gone.host)
            return "wait-adapter"
        if (need := self._team_needs_ok(replays)) is not None:
            log.info("schedule: %s waits for your OK on %s", team, need.adapter)
            return f"wait-ok:{need.adapter}"
        if await self._team_refused(replays):
            # held as for a link: the same reset, next tick, never counted late, nothing written (§4.1, TD-2514)
            return "wait-tmux"
        at = now_iso()
        about = {"start": at, "of": len(replays)}
        log.info("schedule: starting %s at the reset %s (%d records)", team, due, len(replays))
        await self._reconcile_extras(team, records, "a schedule")
        for r in replays:
            try:
                await self._replay(r, "schedule", mark=dict(about), keep_mail=True, held=bool(r.seat and r.unattended))
            except Exception:  # noqa: BLE001 — one record's failure is never the team's start
                log.exception("%s: a schedule's replay failed", self._address(r))
        return "started"

    async def _work_marks(self, now: datetime) -> None:  # noqa: C901 — TD-3733
        """Rule 8 (design §6 *Work for a team that wound down*, TD-227): on every tick at the home,
        each team read as **wound down** from its records (`work.team_wound_down`, the card's own
        reading) whose members' lanes hold ids their `lane_seen` does not gets `work_waiting: {at,
        repo, members: {<name>: [ids]}}` on the home's `host` record under its name, once
        `WORK_SETTLE` has passed since the home first read the newest of them (a time kept in
        memory, so a restart settles again). After the cut-over no lane exists: the marks go and none
        is written (§4.9e). It is removed when the team is no longer wound down —
        a crew session live again, or a member that never declared — when no id is new, and under
        `on_work: off`. `lane_seen` itself is rule 6's, written for a member that is gone as for a
        live one and pruned by it on the same tick, before this pass (`work.reread`, TD-407), which
        `work.gained` reads the same way. One team's surprise is a log line, never another's."""
        if self.mode != "home":
            return
        teams = self._host_rec.setdefault("teams", {})
        if self._first_shape_off:
            marked = [t for t, rec in teams.items() if "work_waiting" in rec]
            for team in marked:
                teams[team].pop("work_waiting")
                if not teams[team]:
                    del teams[team]
            if marked:
                try:
                    self.host_store.save(self._host_rec)
                except OSError:
                    log.exception("writing the home's host record failed")
                await self._push_changes()
            return
        try:
            settings = settings_mod.teams(settings_mod.load())
        except Exception as e:  # noqa: BLE001 — a policy's surprise is a log line; the next tick reads again
            log.exception("reading the teams' settings for rule 8 failed")
            steps.step_caught(e)
            return
        by_team: dict[str, list[Session]] = {}
        for r in self._graph().values():
            if r.team:
                by_team.setdefault(r.team, []).append(r)
        firsts: dict[tuple[str, str], datetime] = {}
        dirty = False
        for team in sorted(set(by_team) | {t for t, rec in teams.items() if "work_waiting" in rec}):
            try:
                rec = teams.get(team) or {}
                old = rec.get("work_waiting")
                await self._run_ended_marks(by_team.get(team) or [])
                on_work = (settings.get(team) or {}).get("on_work", settings_mod.ON_WORK_DEFAULT)
                # a record never read for news gets its baseline first, and has none on this tick (TD-781)
                fresh = await self._work_baselines(by_team.get(team) or []) if on_work != "off" else set()
                new = self._work_mark(team, old, by_team.get(team) or [], on_work, now, firsts, fresh)
                starts = rec.get("work_started")
                # a stopped team: never; a held-only mark (questions on a held seat alone) starts no team (TD-1564)
                if new is not None and on_work == "start" and not new.get("stopped") and _lane_ids(new):
                    new = await self._work_start(team, new, rec, by_team.get(team) or [], settings.get(team) or {}, now)
                elif isinstance(new, dict) and "held" in new:
                    new = {k: v for k, v in new.items() if k != "held"}  # `ask` again: no start to hold back
                if new == old and rec.get("work_started") == starts:
                    continue
                dirty = True
                if new is None:
                    rec.pop("work_waiting", None)
                    log.info("rule 8: %s has no work waiting", team)
                else:
                    rec["work_waiting"] = new
                    how = "stopped" if new.get("stopped") else "wound down"
                    log.info("rule 8: %s %s with work waiting: %s", team, how, new["members"])
                if rec:
                    teams[team] = rec
                else:
                    teams.pop(team, None)
            except Exception:  # noqa: BLE001 — one team's surprise is a log line, never the others'
                log.exception("reading %s's work for rule 8 failed", team)
        self._work_first = firsts  # an id no longer new starts its settle again if it comes back
        if dirty:
            try:
                self.host_store.save(self._host_rec)
            except OSError:
                log.exception("writing the home's host record failed")
            await self._push_changes()

    def _work_mark(
        self,
        team: str,
        old: Any,
        records: list[Session],
        on_work: str,
        now: datetime,
        firsts: dict[tuple[str, str], datetime],
        fresh: set[str] | frozenset[str] = frozenset(),
    ) -> dict[str, Any] | None:
        """One team's `work_waiting` as it reads now (`_work_marks`), or None: its lanes' reading (`_work_lanes`)
        with the questions waiting on its held seats attached on every return (§6 rule 8 *A team that stopped*,
        TD-1564) — `seats_held: {<seat address>: n}` for each seat `work.held_for` holds this pass with `n`, its
        `asks_waiting`, at least 1, beside `seats_held_by` (`seats_held_by`'s word) and `seats_held_at` (when the
        first key was written, kept while one stands). Where the lanes give none and a held seat has questions, a
        **held-only** mark: `members` empty, `repo` the seat record's, `at` the standing mark's else now, stamped as
        any mark. Under `off`, nothing."""
        if on_work == "off":
            return None
        mark = self._work_lanes(team, old, records, on_work, now, firsts, fresh)
        held: dict[str, int] = {}
        first: Session | None = None
        word = work_mod.seats_held_by(records)
        for r in sorted(records, key=lambda r: (r.name, r.id)) if word else ():
            if work_mod.held_for(r, records) and (n := r.asks_waiting(home=self.host)) >= 1:
                held[self._address(r)] = n
                first = first or r
        base = {k: v for k, v in mark.items() if k not in HELD_KEYS} if isinstance(mark, dict) else None
        if not held or word is None or first is None:
            # a mark that held nothing but the questions (held-only, or one Dismiss left) goes with them
            return base if base and (_lane_ids(base) or base.get("questions")) else None
        if base is None:
            at = old.get("at") if isinstance(old, dict) and old.get("at") else now_iso()
            wound = work_mod.team_wound_down(records) is not None
            base = _stamped(
                {"at": at, "repo": first.repo, "members": {}}, None if wound else work_mod.team_stopped(records)
            )
        since = old.get("seats_held_at") if isinstance(old, dict) and old.get("seats_held") else None
        return {**base, "seats_held": held, "seats_held_by": word["by"], "seats_held_at": since or now_iso()}

    def _work_lanes(  # noqa: C901 — TD-3734
        self,
        team: str,
        old: Any,
        records: list[Session],
        on_work: str,
        now: datetime,
        firsts: dict[tuple[str, str], datetime],
        fresh: set[str] | frozenset[str] = frozenset(),
    ) -> dict[str, Any] | None:
        """The lanes' and questions' part of one team's `work_waiting` (`_work_mark`), or None. Its repo is the ledger's
        — a registry root, since two repos may hold one id — and a team whose members' news is in two
        repos is written for the first registry root in order; the other's waits for the next
        wind-down. A crew member's ledger that cannot be read keeps what stands: *could not look*
        is not *no id new* (the techlead's read of #788). A **stopped** team (§6 rule 8 *A team that
        stopped*, TD-781) is read as a wound-down one, its mark carrying `stopped: {by, at}`, which no
        start follows; `fresh` are the records whose baseline this tick wrote, which have no news on it."""
        if on_work == "off":
            return None
        wound = work_mod.team_wound_down(records) is not None
        stopped = None if wound else work_mod.team_stopped(records)
        # a team that runs on: only its members that finished alone are read (§6 rule 8 *A member that
        # finished while its team runs on*, TD-457); none, and there is nothing for this rule
        alone = None if wound or stopped else {r.id for r in work_mod.finished_alone(records)}
        if alone is not None and not alone:
            return None
        # a question's end (§6 rule 8 *A question's end is work*, TD-274) is written once, at the
        # lapse or the answer, and stands with the mark until a start, Dismiss or a live team clears it
        questions = list(old.get("questions") or []) if isinstance(old, dict) and wound else []
        news: dict[str, dict[str, list[str]]] = {}  # repo → member → ids
        for r in sorted(work_mod.crew(records), key=lambda r: (r.name, r.id)):
            if r.seat is not None or r.superseded_by or work_mod.sat_out(r):
                continue  # a member its flow sat out has no lane that is the team's work (§4.9c)
            if alone is not None and r.id not in alone:
                continue  # live, or not finished: rule 6's, or nobody's
            if r.id in fresh:
                continue  # its baseline was written on this tick: news from the next one (TD-781)
            if seams_mod.unserved(self._repos.get(r.repo or "")):
                continue  # an unserved repo's lane reads empty: nothing in it starts its team (§5, TD-1011)
            led = (self._repos.get(r.repo or "") or {}).get("ledger") or {}
            if "error" in led or not isinstance(led.get("entries"), list):
                if isinstance(old, dict):
                    # the settle's memory kept too, so the ids read back later need no second settle
                    firsts.update({k: t for k, t in self._work_first.items() if k[0] == team})
                    return _stamped(old, stopped)
                continue
            ids = news.setdefault(str(r.repo), {}).setdefault(r.name, [])
            # the repo's work orders count as entries do (§6 rule 8, TD-384): a decided line starts its team
            orders = _orders(self._repos.get(r.repo or ""))
            ids.extend(i for i in work_mod.gained(r, [*led["entries"], *orders], self._address(r)) if i not in ids)
        news = {repo: {m: ids for m, ids in ms.items() if ids} for repo, ms in news.items()}
        news = {repo: ms for repo, ms in news.items() if ms}
        if not news:
            if questions:  # nothing new in the lanes: the questions' references alone, under their names
                at = old.get("at") or now_iso()
                return {"at": at, "repo": old.get("repo"), "members": _asked(questions), "questions": questions}
            return None
        repo = min(news)
        members = news[repo]
        newest = max(
            firsts.setdefault((team, i), self._work_first.get((team, i), now)) for ids in members.values() for i in ids
        )
        if now - newest < agent_common.WORK_SETTLE:
            return _stamped(old, stopped) if isinstance(old, dict) else None  # still settling: what stands, stands
        # news coming to a mark holding no lane ids and no questions (held-only, or one Dismiss left) is aged from
        # itself, never from the held part's instant (§6 rule 8, TD-1564)
        stands = isinstance(old, dict) and old.get("at") and (_lane_ids(old) or old.get("questions"))
        at = old.get("at") if stands else now_iso()
        if questions:  # the questions' references and repo are the mark's own, the lanes' news beside them
            members = _asked(questions, members)
            return {"at": at, "repo": old.get("repo") or repo, "members": members, "questions": questions}
        return _stamped({"at": at, "repo": repo, "members": members}, stopped)

    async def _run_ended_marks(self, records: list[Session], concluded: bool = False) -> None:
        """A run-only member's run ends with its team's (design §4.9 *A member started from the form*, §6
        rules 8 and 9, TD-1166): when the team has nobody live — wound down or stopped — or rule 9 concludes
        it (`concluded`), every dead, current run-only crew record that carries no mark is marked
        `closed_for: {why: run_ended}`, `closed_at` its close's or, for an exit, the time it exited, as a
        sit-out's exit is. A Close marks its own (`agent_common.run_ended`); this reaches the exited one no
        Close did. A record carrying the tick's restart mark is mid-restart, never its run's end."""
        mine = work_mod.crew(records)
        if not concluded and (not mine or any(r.state not in work_mod.DEAD for r in mine)):
            return
        ended = [
            r for r in mine if r.run_only and r.state in work_mod.DEAD and not r.superseded_by and r.closed_for is None
        ]
        for r in ended:
            r.closed_for = {"why": "run_ended", "closed_at": r.closed_at or r.since}
            log.info("%s: run-only, its team's run ended — never replayed", self._address(r))
            self._save(r)
        if ended:
            await self._push_changes()

    async def _work_baselines(self, records: list[Session]) -> set[str]:
        """Rule 8's baseline (§6 rule 8 *How the lanes are read*, TD-781): each record `_work_mark` reads whose
        `lane_seen` is None — never read for news, as rule 6 writes the memory only at a supervised member's
        declaration — or holds a `base` older than the record's `created` (one a supersede carried onto a run
        that ended undeclared) gets `{at, ids, base: true}`: the ledger's entries matching its lane as
        `origin/<default>` held them before the record's end (`work.record_end`), the work orders matching now,
        and the matching entries the checkout's reading holds and the ref's tip does not, pruned as `reread`
        prunes. A read that fails writes nothing, and the next tick tries again. The ids written to."""
        wound = work_mod.team_wound_down(records) is not None
        stopped = not wound and work_mod.team_stopped(records) is not None
        alone = None if wound or stopped else {r.id for r in work_mod.finished_alone(records)}
        done: set[str] = set()
        for r in work_mod.crew(records):
            if r.seat is not None or r.superseded_by or work_mod.sat_out(r):
                continue
            if alone is not None and r.id not in alone:
                continue
            seen = r.lane_seen
            if seen is not None and not (seen.get("base") and str(seen.get("at") or "") < r.created):
                continue
            facts = self._repos.get(r.repo or "") or {}
            led = facts.get("ledger") or {}
            if "error" in led or not isinstance(led.get("entries"), list):
                continue
            root, rel = facts.get("root") or r.repo, r.ledger or led.get("path")
            try:
                end = _parse(str(work_mod.record_end(r)))
            except (ValueError, TypeError):
                continue
            if not (root and rel):
                continue
            then, why, tip = await asyncio.to_thread(self._ledger_then, r, str(root), str(rel), end)
            if then is None or tip is None or r.lane_seen is not seen:
                continue  # could not read it, or rule 6 wrote it while git was read: the next tick looks again

            def matching(got: list[Any], r: Session = r) -> list[str]:
                return [
                    str(e["id"])
                    for e in got
                    if isinstance(e, dict)
                    and e.get("id")
                    and ledger_mod.lane_matches(r.lane, e, r.team, self._address(r))
                ]

            orders = _orders(facts)
            ids = matching(then)
            ids += [i for i in matching(orders) if i not in ids]  # orders keep no history: those standing now
            # an entry the checkout holds and origin's tip does not (a branch checked out here) is seen, untold
            on_tip = set(matching(tip))
            ids += [i for i in matching(led["entries"]) if i not in on_tip and i not in ids]
            r.lane_seen = {"at": now_iso(), "ids": ids, "base": True}
            r.lane_seen = work_mod.reread(r, [*led["entries"], *orders], who=self._address(r))[0]
            self._save(r)
            done.add(r.id)
            log.info("%s: rule 8's baseline from the ledger at its end (%s)", self._address(r), why)
        return done

    def _question_end(self, e: Any, how: str) -> None:
        """§6 rule 8 *A question's end is work* (TD-271, TD-274 slice 4): an orphaned question that lapsed (`how:
        lapsed`) or was answered (`answered`) while its asker's team is **wound down** writes `work_waiting` for the
        team as a lane's new id does — `members[<name>]` gaining the reference, `questions` gaining `{id, ref, name,
        how, kind}` (the Inbox row says *steer* or *ask*) — with no settle, a standing mark gaining the question and
        keeping its `at`. Under `on_work: off`, or for a team stopped rather than wound down, or one live again, nothing
        is written: a live member is waiting (§4.9a), and a stopped team's note waits in the mailbox for the person's
        Start, while that team's lanes are read (*A team that stopped*, TD-781). The next tick's `_work_marks` does
        what the team's `on_work` says. Never on a node, and never after the cut-over (§4.9e)."""
        o = e.orphaned if isinstance(e.orphaned, dict) else {}
        team, name, ref = str(o.get("team") or ""), str(o.get("name") or ""), str(o.get("ref") or "")
        ref = entryid.as_held(ref, str(o.get("repo") or ""))  # stamped before the filing merge, maybe
        if self.mode != "home" or self._first_shape_off or not (team and name and ref):
            return
        try:
            on_work = (settings_mod.teams(settings_mod.load()).get(team) or {}).get(
                "on_work", settings_mod.ON_WORK_DEFAULT
            )
        except Exception:  # noqa: BLE001 — a policy's surprise is a log line, never the answer's failure
            log.exception("reading %s's settings for rule 8's question failed", team)
            return
        records = [r for r in self._graph().values() if r.team == team]
        if on_work == "off" or work_mod.team_wound_down(records) is None:
            return
        teams = self._host_rec.setdefault("teams", {})
        rec = teams.setdefault(team, {})
        old = rec.get("work_waiting") if isinstance(rec.get("work_waiting"), dict) else {}
        if any(isinstance(q, dict) and q.get("id") == e.id for q in old.get("questions") or []):
            return  # a question ends once
        members = {m: list(ids) for m, ids in (old.get("members") or {}).items()}
        if ref not in members.setdefault(name, []):
            members[name].append(ref)
        questions = [*(old.get("questions") or []), {"id": e.id, "ref": ref, "name": name, "how": how, "kind": e.kind}]
        rec["work_waiting"] = {
            **old,
            "at": old.get("at") or now_iso(),
            "repo": old.get("repo") or str(o.get("repo") or ""),
            "members": members,
            "questions": questions,
        }
        log.info("rule 8: %s's %s about %s %s; %s has work waiting", name, e.kind, ref, how, team)
        self._question_ended = True  # the sweep pushes it: the next tick reads the mark unchanged
        try:
            self.host_store.save(self._host_rec)
        except OSError:
            log.exception("writing the home's host record failed")

    async def _work_worked(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Rule 8's **worked** reading (design §6 rule 8 *idle starts*, TD-1462): on every tick at the
        home, before `_keep_running` replays anything, each instant in a team's `work_started` not yet in
        its `work_worked` is added there once a record of the team — live or ended — has the start's own
        `restarts` entry as its newest (`why: work`, `start` that instant) and holds a declared `claimed`
        or `done` stamped strictly after that entry. A claim the replay carried is restamped with the
        entry's own `at`, so it never counts; a record a later restart superseded has another newest
        entry, and so has a seat the start replayed held, once rule 3 fills it. Kept, since the next
        replay takes the claim with the record it supersedes. The same step prunes both lists to
        `WORK_DAY`, `work_worked` to the instants still started, and saves the home's record when
        either changed. `_work_held` counts only the starts not worked toward `WORK_STARTS_DAY`."""
        if self.mode != "home":
            return
        teams = self._host_rec.get("teams") or {}
        if not any(isinstance(rec, dict) and ("work_started" in rec or "work_worked" in rec) for rec in teams.values()):
            return
        by_team: dict[str, list[Session]] = {}
        for r in self._graph().values():
            if r.team:
                by_team.setdefault(r.team, []).append(r)
        dirty = False
        for team, rec in teams.items():
            if not isinstance(rec, dict) or not ("work_started" in rec or "work_worked" in rec):
                continue
            try:
                started = [t for t in rec.get("work_started") or [] if _recent(t, now, agent_common.WORK_DAY)]
                worked = [t for t in rec.get("work_worked") or [] if t in started]
                for t in started:
                    if t not in worked and _start_worked(t, by_team.get(team) or []):
                        worked.append(t)
                        log.info("rule 8: %s's start at %s was worked", team, t)
                for key, got in (("work_started", started), ("work_worked", worked)):
                    if got == (rec.get(key) or []) and (got or key not in rec):
                        continue
                    dirty = True
                    if got:
                        rec[key] = got
                    else:
                        rec.pop(key, None)
            except Exception:  # noqa: BLE001 — one team's surprise is a log line, never the others'
                log.exception("reading %s's worked starts for rule 8 failed", team)
        if dirty:
            try:
                self.host_store.save(self._host_rec)
            except OSError:
                log.exception("writing the home's host record failed")
            await self._push_changes()

    async def _work_start(  # noqa: C901 — TD-3734
        self,
        team: str,
        mark: dict[str, Any],
        rec: dict[str, Any],
        records: list[Session],
        conf: dict[str, Any],
        now: datetime,
    ) -> dict[str, Any] | None:
        """Rule 8 under `on_work: start` (design §6, TD-227 slice 4): the person's standing press. The
        five bounds are read before the first replay, and one that holds the start back leaves the
        mark standing with `held: {why, …}`, which is what draws the row under `start`; otherwise the
        team's records are replayed (`_work_replays`, the lead first), each `restarts` entry
        `why: work` with the ids it was started for, the instant appended to `work_started` on the
        home's record once however many records it replayed, and None is returned: the mark goes.
        Every entry of one start carries the same `start` instant and `of`, the number of records it
        set out to replay, so a client counts *n of m* from the records when some replays failed
        (the techlead's read of #792). An unattended seat is replayed held — `closed`, no pane, its
        entry `held: true` — and the first tick fills it only for a cause (rule 3, TD-660); a member
        and a standing manager replay live. A member on a node whose link is down holds the whole
        start as `held: {why: link, host, hosts}` — every down host, `host` the first — and one whose
        adapter its host does not have as `{why: adapter, adapter, host}`, looked at again on the next tick."""
        if mark.get("stopped"):
            # a stopped team is never started by this rule (§6 rule 8 *A team that stopped*, TD-781): its
            # Start is the card's
            return {k: v for k, v in mark.items() if k != "held"}
        started = [t for t in rec.get("work_started") or [] if _recent(t, now, agent_common.WORK_DAY)]
        if started != (rec.get("work_started") or []):
            rec["work_started"] = started  # a start older than the day counts for nothing
        if not started:
            rec.pop("work_started", None)
        replays = self._work_replays(records, now)
        if work_mod.team_wound_down(records) is None:
            # what a start replays is read at the start (TD-457): a team that runs on has only the
            # members the mark names replayed, each alone; one left by `_work_replays` holds as `nothing`
            named = set(mark.get("members") or {})
            replays = [r for r in replays if r.name in named]
        standing = (rec.get("work_waiting") or {}).get("held")
        worked = rec.get("work_worked") or []
        held = self._work_held(replays, started, conf, now, team, records, standing, worked)
        bare = {k: v for k, v in mark.items() if k != "held"}
        if held is None:
            down = list(
                dict.fromkeys(r.host for r in replays if r.host != self.host and r.host not in self._link_muxes)
            )
            if down:  # the whole team waits for them, looked at again next tick (§4.4a); `host` for an older page
                held = {"why": "link", "host": down[0], "hosts": down}
            elif (gone := self._team_adapter_gone(replays)) is not None:
                held = {"why": "adapter", "adapter": gone.adapter, "host": gone.host}  # as for a link (§4.3, TD-3443)
            elif (need := self._team_needs_ok(replays)) is not None:
                held = {"why": "ok", "adapter": need.adapter, "host": need.host}  # as for a link (§4.3, TD-3522)
            elif await self._team_refused(replays):
                # before `work_started` is written: a start the tmux server refuses is no start (§4.1, TD-2514)
                held = {"why": "tmux"}
        if held is not None:
            return {**bare, "held": held}
        ids = list(dict.fromkeys(i for got in (mark.get("members") or {}).values() for i in got))
        at = now_iso()
        rec["work_started"] = [*started, at]
        about = {"ids": ids, "start": at, "of": len(replays)}
        log.info("rule 8: starting %s again for %s (%d records)", team, ids, len(replays))
        await self._reconcile_extras(team, records, "rule 8")
        for r in replays:
            try:
                # every record's mail kept, as a fill's and a Restart's is: a lapse note or an answer
                # written to the closed record waits there for this successor (§4.10, TD-271)
                # a seat is written held, on call again with no pane, and the first tick fills it only
                # for a cause (rule 3, TD-660); `create` takes `held` from an unattended seat alone
                await self._replay(r, "work", mark=dict(about), keep_mail=True, held=bool(r.seat and r.unattended))
            except Exception:  # noqa: BLE001 — one record's failure is never the team's start
                log.exception("%s: rule 8's replay failed", self._address(r))
        return None

    def _extras_past(self, team: str, records: list[Session]) -> list[Session]:
        """The held extras of `team` its merged `max` no longer holds, read from `settings.yml` and the records alone
        (§4.9 *Scaling with the work*, §6 rule 14; TD-1545): every one on a team at `off`, every one of a line or seat
        stored at `0`, and one whose name's number (`grind-6`, `fc-ao-3`) is past its line's written ceiling. A line
        with no key is on its default, which only the definition reads, so nothing of it is read as surplus here.
        This home's records alone, none superseded."""
        ceiling = (settings_mod.teams(settings_mod.load()).get(team) or {}).get("max")
        if ceiling is None:
            return []
        out = []
        for r in records:
            if not work_mod.held_extra(r) or r.host != self.host or r.superseded_by:
                continue
            line = str(r.scale.get("line") or "")
            top = 0 if ceiling == "off" else ceiling.get(line) if isinstance(ceiling, dict) else None
            if top is None:
                continue
            k = r.name[len(line) + 1 :] if line and r.name.startswith(f"{line}-") else ""
            if top == 0 or (k.isdigit() and int(k) > top):
                out.append(r)
        return out

    async def _reconcile_extras(self, team: str, records: list[Session], why: str) -> None:
        """Rule 8's and a schedule's start first drop the held extras the merged `max` no longer holds (§6 rule 14,
        TD-1545): each forgotten, as a Start's reconcile removes one; one with unread mail is said and left, its
        mail waiting for a fill. The missing ones are never written here: an extra's launch record is the one the
        line's next kept member would get, which only a definition gives, so they wait for the person's next Start
        or Apply (§4.9 *An extra*)."""
        try:
            past = self._extras_past(team, records)
        except Exception:  # noqa: BLE001 — a reading's surprise is a log line, never the team's start
            log.exception("%s: %s's start could not read the held extras past the max", team, why)
            return
        for r in past:
            if r.unread():
                log.info("%s: %s's start keeps the held extra past the max — its mail waits", self._address(r), why)
                continue
            try:
                await self.rpc_remove(r.id)
                log.info("%s: %s's start removed the held extra past the max", self._address(r), why)
            except Exception as e:  # noqa: BLE001 — one record's removal is never the team's start
                log.warning("%s: the held extra past the max was not removed: %s", self._address(r), e)

    def _work_replays(self, records: list[Session], now: datetime) -> list[Session]:
        """What a start by rule 8 replays: the team's crew records that ended — the wound-down reading
        has every one that is not a seat declared — seats included, none superseded, suspended, at
        its ceiling, sat out by the team's flow (§4.9c: not started until a flow that uses it returns)
        or without a launch record (no launch record, no start: the rule never invents a
        team). A seat's `fill` entries are not counted toward `RESTART_CEILING`, as rule 3 never counts
        them (the techlead's read of #792). The records other ones name as a controller come first, so
        the lead is up before its members, as a person's start makes it."""
        out = []
        for r in work_mod.crew(records):
            if r.state not in work_mod.DEAD or r.superseded_by or r.suspended or r.restart_ceiling:
                continue
            if work_mod.sat_out(r) or r.run_only or r.scale:
                # it did not end by the team's own ending: its flow sat it out (§4.9c); a run-only member is
                # never replayed, an exited one included, which no Close marks (§4.9, TD-1166); an extra is
                # filled by rules 3 and 14 at the work, never by a start (§4.9 *Scaling with the work*)
                continue
            recent = agent_common._counted(r.restarts, now, fills=False)
            if len(recent) >= RESTART_CEILING:
                continue
            if not (paths.launch_dir() / f"{self._address(r)}.json").is_file():
                continue
            out.append(r)
        leads = {c for r in out for c in self._ctl(r)}
        return sorted(out, key=lambda r: (self._address(r) not in leads, r.name, r.id))

    def _work_held(
        self,
        replays: list[Session],
        started: list[str],
        conf: dict[str, Any],
        now: datetime,
        team: str,
        records: list[Session] | None = None,
        standing: Any = None,
        worked: Collection[str] = (),
    ) -> dict[str, Any] | None:
        """The bound that holds rule 8's start back, in the design's order, or None (§6 rule 8): a
        member's profile over its usage line; the team's stop time passed and not cleared;
        `WORK_STARTS_DAY` idle starts in the day — `started` less the `worked` ones (`_work_worked`,
        TD-1462); a start inside `WORK_EARLY` of the last, worked or not; its repo over the team's
        balance line (`_work_balance`). Nothing to replay holds it too: the row of `ask` is the
        person's way to start a team the rule cannot. A standing balance hold that an earlier bound
        displaces is kept beside it as `balance`, so a failed reading when that bound lifts does not
        start a team that was over its line (TD-330)."""
        prior = _balance_hold(standing)
        kept = {"balance": prior} if prior is not None else {}
        if not replays:
            return {"why": "nothing", **kept}
        for profile in dict.fromkeys(r.profile for r in replays):
            if (over := self._profile_over(profile, now, team)) is not None:
                # the window's reset, when the reading has one, so the row can say when the hold lifts
                resets = {"resets": over["resets"]} if over.get("resets") else {}
                return {"why": "usage", "profile": profile, **resets, **kept}
        until = conf.get("until")
        with contextlib.suppress(TypeError, ValueError):
            if until and _parse(str(until)) <= now:
                return {"why": "until", "until": str(until), **kept}
        idle = [t for t in started if t not in worked]
        if len(idle) >= agent_common.WORK_STARTS_DAY:
            return {"why": "day", "count": len(idle), **kept}
        if started and _recent(started[-1], now, agent_common.WORK_EARLY):
            return {"why": "early", "started": started[-1], **kept}
        return self._work_balance(conf.get("balance"), records or replays, now, prior)

    def _work_balance(
        self, bal: dict[str, Any] | None, records: list[Session], now: datetime, standing: Any = None
    ) -> dict[str, Any] | None:
        """Rule 8's fifth bound (§6 *Balance*): the team's lines read by the rule itself, since the mark
        went with the team's last live member — against every registry root its records name, either
        crossing counts, as `_balance_mark` reads a live team, and for `review` the queue at its seats,
        which keep their inbox when they end, against the shortest bound its records carry.
        `{why: balance, repo, crossed}` when a line is crossed. A reading that cannot be told writes no
        new hold and lifts none (a failed reading crosses nothing and clears nothing); a standing hold
        whose repo, lines and limits are unchanged is kept as it stands, so an age's `value` is the
        crossing's and the tick writes nothing while it holds (the techlead's read of #799)."""
        if not bal:
            return None
        records = [r for r in records if not r.superseded_by]  # a resumed record's successor holds its inbox
        roots = sorted({r.repo for r in records if r.repo and r.repo in self._repos})
        waiting = [str(w["oldest"]) for r in records if r.seat is not None and (w := r.prs_waiting(home=self.host))]
        bounds = [d for r in records if (d := balance_mod.span((r.review or {}).get("bound")))]
        got = balance_mod.crossed(
            bal, roots, self._repos, min(waiting) if waiting else None,
            min(bounds) if bounds else balance_mod.REVIEW_BOUND, now,
        )  # fmt: skip
        kept = _balance_hold(standing)
        if got is None:
            return kept
        if not got[0]:
            return None
        if kept is not None and kept.get("repo") == got[1] and _lines(kept.get("crossed")) == _lines(got[0]):
            return kept
        return {"why": "balance", "repo": got[1], "crossed": got[0]}

    async def _finished_pass(self, now: datetime) -> None:
        """Rule 9 (design §6 *Finished is the home's reading*, TD-241): on every tick at the home,
        each team whose records read **finished** (`work.finished`, the card's own *concluded*) with
        no restart wanted, for `FINISHED_SETTLE`, is wound down by the home itself — its finished
        members closed under the wrap-up's safety check, its manager told once and closed after
        `WRAPUP_GRACE`, and the person told what the manager did not say. When the reading first held
        is kept in memory per team and dropped the tick it stops holding. One team's surprise is a
        log line, never another's. Nothing winds a team down after the cut-over (§4.9e)."""
        if self.mode != "home" or self._first_shape_off:
            return
        by_team: dict[str, list[Session]] = {}
        for r in self._graph().values():
            if r.team:
                by_team.setdefault(r.team, []).append(r)
        firsts: dict[str, datetime] = {}
        for team in sorted(by_team):
            try:
                first = await self._finished_team(team, by_team[team], now)
            except Exception:  # noqa: BLE001 — one team's surprise is a log line, never the others'
                log.exception("reading whether %s has finished failed", team)
                first = self._finished_first.get(team)  # a surprise is not the reading no longer holding
            if first is not None:
                firsts[team] = first
        self._finished_first = firsts
        live = [r for rs in by_team.values() for r in rs if r.state not in work_mod.DEAD]
        marked = {self._address(r) for r in live if r.wind_down}
        self._wind_first = {a: w for a, w in self._wind_first.items() if a in marked}  # a mark gone, or its record
        for team in [t for t in self._finished_owed if t not in by_team]:
            del self._finished_owed[team]  # its records are forgotten: nothing left to announce

    def _finished_view(self, r: Session, now: datetime) -> dict[str, Any]:
        """What `work.finished` reads of a record, as this host addresses it: a node's member names
        its controllers in its own host's form (§4.4a), and the manager is found by address; a live
        subagent is read at the tick's `now`, as the view reads it at its own (§4.2, TD-734); its held
        asks and its declared claims, as the page's view carries them, for the reader's wait (TD-854)."""
        return {
            "id": self._address(r),
            "name": r.name,
            "state": r.state,
            "pane": r.pane,
            "unattended": r.unattended,
            "superseded_by": r.superseded_by,
            "seat": r.seat,
            "capabilities": r.capabilities,
            "controllers": self._ctl(r),
            "out_of_work": r.out_of_work,
            "restart_wanted": r.restart_wanted,
            "wind_down": r.wind_down,
            "subagents_live": agent_common.subagents_live(r, now),
            "shells_live": agent_common.shells_live(r, now),
            "prs_waiting": r.prs_waiting(home=self.host),
            "progress": [
                {"ref": e.ref, "status": e.status, "source": e.source, "pr": e.pr, "review_pr": e.review_pr}
                for e in r.progress
                if e.status == "claimed" and e.source == "declared"
            ],
        }

    async def _finished_team(self, team: str, records: list[Session], now: datetime) -> datetime | None:  # noqa: C901 — TD-3733
        """One team's pass of rule 9: when its reading first held, to keep for the next tick, or None
        when it does not hold or the wind-down is over."""
        views, top, manager, members = self._finished_read(records, now)
        wound = await self._wind_down_close(members, now)
        if wound:
            views, top, manager, members = self._finished_read(records, now)  # its closes are read first
        marked = self._run_marks(team, records, top)
        if marked:
            self._finished_owed.pop(team, None)  # a Wind down's ending: nothing is owed by the reading (TD-1898)
        if (
            wound
            and (manager is None or manager.state in work_mod.DEAD)
            and not work_mod.closed_finished(manager)  # a manager rule 9 closed was told then, and never twice
            and not any(r.state not in work_mod.DEAD for r in marked)
        ):
            # with no live manager, the tick whose close leaves no live marked member is the one that tells
            # (a session's press; the person's own writes nothing, `_finished_tell` reads which)
            self._finished_tell(team, records, manager, now)
            await self._push_changes()
        wound_by = self._wound_down_by(marked)
        first = self._finished_first.get(team)
        led = manager is not None and manager.state not in work_mod.DEAD
        if (
            team in self._finished_owed
            and not members
            and not led
            and not (manager is not None and manager.finished_sent_at)
        ):
            # the member left open with work is gone by another hand — a person's Close, a kill —
            # and nobody live announced the team: the note is written now, whoever ended it
            since = self._finished_owed.pop(team)
            if not work_mod.closed_finished(manager):
                self._finished_tell(team, records, manager, since)
                await self._push_changes()
            return None
        if manager is not None and manager.finished_sent_at:
            # the manager's half: from the send on the reading is no longer asked of it — its last
            # acts are work — and only a member live and not finished takes the wind-down back
            since = first or _parse(manager.finished_sent_at) - agent_common.FINISHED_SETTLE
            if self._taken_back(team, manager, members, views):
                await self._push_changes()
                return None
            for m in members:
                # one left open with work is closed once it is pushed, the manager live or gone
                if not m.wind_down:
                    await self._finished_close(m)
            if manager.state in work_mod.DEAD:
                # one that closed itself after the line is marked by `_finished_closed_managers`, ahead of rule 1
                # and the seats' fill in the tick (TD-1898); one that `exited` is rule 1's or a person's
                return None
            grace = now - _parse(manager.finished_sent_at) >= agent_common.WRAPUP_GRACE
            if grace and await self._finished_close(manager, wound_down_by=wound_by):
                self._mark_closed(manager, "finished", wound_down_by=wound_by)
                self._save(manager)
                self._finished_tell(team, records, manager, since)
                await self._push_changes()
                return None
            return since
        reading = work_mod.finished(views, waiting=work_mod.waiting_of(self.person_inbox), home=self.host)
        if reading is None or reading["why"] or reading["restart"]:
            self._finished_owed.pop(team, None)  # at work again, or started again: nothing is owed
            return None  # not finished, or one that wants another run: rule 2's
        first = first or now
        if now - first < agent_common.FINISHED_SETTLE:
            return first
        closed = [m for m in members if await self._finished_close(m)]
        left = [m for m in members if m not in closed]
        if closed:
            log.info("rule 9: %s finished — closed %s", team, ", ".join(m.name for m in closed))
        await self._run_ended_marks(records, concluded=True)  # its closes marked theirs; an exited one too
        if manager is None or manager.state in work_mod.DEAD:
            if left:
                # one left open with work: the note waits for the tick that finds the last one gone,
                # kept in memory as the settle is, so a close by a person is announced too (TD-256);
                # never for a Wind down's team, whose ending the person or a session already made (TD-1898)
                if not marked:
                    self._finished_owed.setdefault(team, first)
                return first
            self._finished_owed.pop(team, None)
            if closed and not marked and not work_mod.closed_finished(manager):
                # nobody live to tell; one rule 9 closed was announced then, and is never told twice
                self._finished_tell(team, records, manager, first)
                await self._push_changes()
            return None
        if manager.suspended:
            return first
        if manager.host != self.host:
            # a node's manager gets no line and the close alone, routed as rule 2 routes one
            if await self._finished_close(manager, wound_down_by=wound_by):
                self._mark_closed(manager, "finished", wound_down_by=wound_by)
                self._save(manager)
                self._finished_tell(team, records, manager, first)
                await self._push_changes()
                return None
            return first
        line = (
            "[shiftlead] your team is finished: every member has declared. Make your last acts — "
            "`ao progress none`, the note to the person — then `ao close` yourself"
        )
        if wound_by:  # a Wind down's run, whose members may have closed undeclared (TD-1898)
            who = self._wound_by_words(wound_by, manager, records)
            line = line.replace(
                "your team is finished: every member has declared",
                f"your team was wound down by {who}; its members are closed",
            )
        if manager.state == "idle" and await self._policy_send(manager, line):
            manager.finished_sent_at = now_iso()
            log.info("rule 9: %s finished — its manager %s told", team, manager.name)
            self._save(manager)
            await self._push_changes()
        return first

    def _finished_read(
        self, records: list[Session], now: datetime
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None, Session | None, list[Session]]:
        """Rule 9's reading of one team's records: their views, the manager's view (`work.manager_of` over the
        unattended, unsuperseded ones) and its record, and the live members that are neither it nor a seat."""
        by_address = {self._address(r): r for r in records}
        views = [self._finished_view(r, now) for r in records]
        mine = [v for v in views if v["unattended"] is not False and not v["superseded_by"]]
        top = work_mod.manager_of(mine)
        manager = by_address[top["id"]] if top is not None else None
        members = [
            by_address[v["id"]] for v in mine if v["seat"] is None and v is not top and v["state"] not in work_mod.DEAD
        ]
        return views, top, manager, members

    def _taken_back(self, team: str, manager: Session, members: list[Session], views: list[dict[str, Any]]) -> bool:
        """Rule 9's take-back after the manager's line: a member live and not finished — at work, wanting a
        restart, undeclared, or waiting on the person or a reader (TD-854) — clears `finished_sent_at`, saved;
        a marked member is the wind-down close's alone and is passed over (TD-1898). True when it was taken back."""
        asked = work_mod.waiting_of(self.person_inbox)
        held = work_mod.held_asks(views, home=self.host)
        if not any(
            m.state != "idle"
            or m.restart_wanted
            or not m.out_of_work
            or asked.get(self._address(m))
            or held.get(self._address(m))
            for m in members
            if not m.wind_down
        ):
            return False
        manager.finished_sent_at = None
        self._save(manager)
        log.info("rule 9: %s has a member at work again — the wind-down is off", team)
        return True

    async def _finished_closed_managers(self, now: datetime) -> None:
        """Rule 9's mark on a manager that closed itself after its line (design §6 rule 9, TD-1898): at the home,
        each team whose manager is `closed` with `finished_sent_at` set and no rule 9 mark yet — unless a member
        is at work again, which takes the wind-down back — is marked `closed_for: {why: finished}` with this
        run's `wound_down_by`, saved, and the person told. A step of its own ahead of `_keep_running` in the tick,
        so no seat's fill reads that end before it carries the key; `_finished_team` then finds it marked. Off after
        the cut-over, with the rest of rule 9 (§4.9e)."""
        if self.mode != "home" or self._first_shape_off:
            return
        by_team: dict[str, list[Session]] = {}
        for r in self._graph().values():
            if r.team:
                by_team.setdefault(r.team, []).append(r)
        for team in sorted(by_team):
            records = by_team[team]
            try:
                views, top, manager, members = self._finished_read(records, now)
                if manager is None or manager.state != "closed" or not manager.finished_sent_at:
                    continue
                if work_mod.closed_finished(manager):
                    continue
                if self._taken_back(team, manager, members, views):
                    await self._push_changes()
                    continue
                first = self._finished_first.get(team)
                since = first or _parse(manager.finished_sent_at) - agent_common.FINISHED_SETTLE
                self._mark_closed(
                    manager, "finished", wound_down_by=self._wound_down_by(self._run_marks(team, records, top))
                )
                self._save(manager)
                self._finished_tell(team, records, manager, since)
                await self._push_changes()
            except Exception:  # noqa: BLE001 — one team's surprise is a log line, never the others'
                log.exception("reading whether %s's manager closed itself failed", team)

    @staticmethod
    def _wound_down_by(marks: list[Session]) -> str | None:
        """Who wound this run down (§4.9a *The manager is not marked*, TD-1898): `person` where any of this run's
        member marks is the person's, else the newest mark's `by`; None with no mark of this run."""
        bys = [
            (str(r.wind_down.get("at") or ""), r.wind_down.get("by")) for r in marks if isinstance(r.wind_down, dict)
        ]
        if not bys:
            return None
        if any(by == "person" for _, by in bys):
            return "person"
        by = max(bys, key=lambda x: x[0])[1]
        return str(by) if by else None

    def _wound_by_words(self, by: str | None, manager: Session | None, records: list[Session]) -> str:
        """`by` as the manager's line and the note name it: *the person*, *you* where it is the manager's own id,
        else that session's name where a record of the team (or the home's) is it, else the id as written."""
        if by == "person":
            return "the person"
        if manager is not None and by in (manager.id, self._address(manager)):
            return "you"
        for r in [*records, *self._graph().values()]:
            if by in (r.id, self._address(r)):
                return r.name
        return str(by)

    async def _wind_down_close(self, members: list[Session], now: datetime) -> bool:
        """Rule 9's wind-down close (design §4.9a *A wind-down closes its members*, §6 rule 9 *A wind-down's
        close*, TD-1898): each live member carrying a Wind down's mark (`members` leaves out the manager, whose
        mark is inert, and the seats), idle with no live subagent and no live shell, is closed through
        `_finished_close(why="wind_down")` once it has settled — its mark's `waits` false (nothing was sent);
        or a turn after the mark's `at`, then `SEND_STALL_SECONDS` idle on the home's clock; or `WRAPUP_GRACE`
        past the first tick that read the mark — whatever `work.finished` reads. One the close leaves open is
        tried again each tick, never killed. True when it closed one."""
        closed = False
        for m in members:
            mark = m.wind_down
            if not isinstance(mark, dict) or m.seat is not None or not m.unattended:
                continue
            addr, at = self._address(m), str(mark.get("at") or "")
            kept = self._wind_first.get(addr)
            if kept is None or kept["at"] != at:
                kept = self._wind_first[addr] = {"at": at, "seen": now, "idle": None}  # a mark new, or moved
            idle = (
                m.state == "idle" and not agent_common.subagents_live(m, now) and not agent_common.shells_live(m, now)
            )
            if not (idle and _after(m.turn_at, at)):
                kept["idle"] = None  # not idle, or no turn since the wrap-up's yet: the idle window starts again
            elif kept["idle"] is None:
                kept["idle"] = now
            if not idle:
                continue
            quiet = kept["idle"] is not None and (now - kept["idle"]).total_seconds() >= agent_common.SEND_STALL_SECONDS
            settled = mark.get("waits") is False or quiet or now - kept["seen"] >= agent_common.WRAPUP_GRACE
            if settled and await self._finished_close(m, why="wind_down"):
                log.info("rule 9: %s settled after its Wind down — closed", m.name)
                self._wind_first.pop(addr, None)
                closed = True
        return closed

    def _run_marks(self, team: str, records: list[Session], top: dict[str, Any] | None) -> list[Session]:
        """The team's records carrying a member's Wind down mark of this run (§4.9a *A mark counts for its run
        only*, TD-1898): unattended, not superseded, not a seat, not the record `work.manager_of` names (`top`,
        its view), whose mark is inert; live, or ended (`work.record_end`) at or after the home's
        `teams.<team>.started_at`, or with no end written — every mark where the host record holds no start."""
        teams = self._host_rec.get("teams")
        rec = teams.get(team) if isinstance(teams, dict) else None
        start = rec.get("started_at") if isinstance(rec, dict) else None
        out = []
        for r in records:
            if not r.wind_down or not r.unattended or r.superseded_by or r.seat is not None:
                continue
            if top is not None and self._address(r) == top["id"]:
                continue
            end = work_mod.record_end(r) if r.state in work_mod.DEAD else None
            if start and end and _after(str(start), end):
                continue  # ended before this run's start: an earlier run's (an end that does not parse is none)
            out.append(r)
        return out

    async def _finished_close(self, s: Session, why: str = "finished", wound_down_by: str | None = None) -> bool:
        """Rule 9's close, under the wrap-up's own safety check in the tick's form (rule 2's): only an
        `idle` record whose git fields are known and show nothing uncommitted and nothing unpushed,
        never a suspended one, and a node's only while its link is up. True when it was closed. A
        sit-out's close is the same close (§4.9c), under `why: sit_out`."""
        if s.state != "idle" or s.suspended or not s.unattended:
            return False
        if not clean_and_pushed(s.git):
            return False  # work left, or not known: left open, and the Inbox row it is after any wrap-up
        if s.host != self.host and s.host not in self._link_muxes:
            return False  # its link is down: looked at again next tick (§4.4a)
        try:
            closer: dict[str, Any] = {"by": "tick", "why": why}
            if wound_down_by:
                closer["wound_down_by"] = wound_down_by  # who wound the run down, on the manager's close (TD-1898)
            if s.host == self.host:
                await self.rpc_close(s.id, closer=closer)
            else:
                await self._route_act("close", {"id": s.id, "closer": closer}, None, s.host)
        except Exception as e:  # noqa: BLE001 — a close that failed is tried again on the next tick
            log.warning("%s: the %s close failed: %s", self._address(s), why, e)
            return False
        return s.state == "closed"

    def _finished_tell(self, team: str, records: list[Session], manager: Session | None, since: datetime) -> None:  # noqa: C901 — TD-3734
        """The announcement the manager did not make (design §6 rule 9, §4.9a): one `system` note to
        the person — the pull requests the members reported `done` since the team's start, the
        earliest `created` among its records that are not superseded, and each member's
        `out_of_work.why` — written only when no `note` from the manager reached the person inbox
        since the reading first held, so a team that dissolves is never quiet and never told twice. Nothing is
        written for a team the person wound down (a member's mark of this run whose `by` is `person`, TD-1898):
        the person ended it, and the page said so. Where only a session pressed it, the note is in a wound-down
        team's words (§4.9a), its `since` the earliest `wind_down.at` among this run's marks."""
        top = {"id": self._address(manager)} if manager is not None else None
        marks = self._run_marks(team, records, top)
        wound_by = self._wound_down_by(marks)
        if wound_by == "person":
            return
        if marks:
            ats = []
            for r in marks:
                with contextlib.suppress(TypeError, ValueError):
                    ats.append(_parse(str(r.wind_down.get("at"))))
            since = min(ats, default=since)
        if manager is not None:
            sender = self._address(manager)
            for e in self.person_inbox:
                try:
                    if e.from_ == sender and e.kind == "note" and _parse(e.at) >= since:
                        return
                except (ValueError, TypeError):
                    continue
        mine = [r for r in records if r.unattended and not r.superseded_by]
        start = min((r.created for r in mine if r.created), default="")
        members = [r for r in mine if r.seat is None and r is not manager]
        prs = sorted(
            {
                e.pr
                for r in members
                for e in r.progress
                if e.status == "done" and e.pr and (not start or str(e.at) >= start)
            }
        )
        said = "; its manager did not announce it" if manager is not None else ""
        head = (
            f"{team} was wound down by {self._wound_by_words(wound_by, None, records)}, and the host agent closed "
            "its members once each settled. Nothing is asked of you."
            if wound_by
            else f"{team} finished and the host agent wound it down: every member declared out of work{said}. "
            "Nothing is asked of you."
        )
        lines = [
            head,
            "",
            ("Pull requests reported done since the team started: " + ", ".join(f"#{n}" for n in prs) + ".")
            if prs
            else "No pull request was reported done since the team started.",
        ]
        for r in sorted(members, key=lambda r: (r.name, r.id)):
            why = (r.out_of_work or {}).get("why") if isinstance(r.out_of_work, dict) else None
            if why:
                lines.append(f"{r.name}: {why}")
            elif wound_by:
                lines.append(f"{r.name}: did not declare")
        if more := self._finished_more(team, mine, members, start):
            lines += ["", *more]
        self._system_note(PERSON, "\n".join(lines), team=team, fold=f"wound-down:{team}")
        log.info("rule 9: %s wound down by the tick — the person told", team)

    def _finished_more(self, team: str, mine: list[Session], members: list[Session], start: str) -> list[str]:  # noqa: C901 — TD-3733
        """What rule 9's note adds under its first lines (§4.9a *The home's note says more*, TD-468),
        each line only when it has something to say: the members' claims left standing and their
        drops since `start`, with each one's why; their restarts since `start` by `why`, and any at
        the restart ceiling (a `wanted` one under the member's own why; a person's Restart and a start
        are not the tick's restarts); the identity alarms standing on the team's records; each open
        `ask` or `steer` a member put to the person about a reference, with its bound; and each profile the
        records name, its window readings now beside `teams.<team>.usage_at_start`."""
        out: list[str] = []
        for r in sorted(members, key=lambda r: (r.name, r.id)):
            left = [f"{e.ref} left claimed" for e in r.progress if e.status == "claimed"]
            left += [
                f"{e.ref} dropped" + (f" — {e.why}" if e.why else "")
                for e in r.progress
                if e.status == "dropped" and (not start or str(e.at) >= start)
            ]
            if left:
                out.append(f"Claims left — {r.name}: {'; '.join(left)}")
        whys: dict[str, int] = {}
        for r in members:
            for e in r.restarts:
                if not isinstance(e, dict) or e.get("why") in NOT_RESTARTS:
                    continue
                if not start or str(e.get("at") or "") >= start:
                    word = str(e.get("said") or e.get("why") or "restarted")
                    word = "cache lapsed" if word == "cache" else word
                    whys[word] = whys.get(word, 0) + 1
        ceiling = sorted(r.name for r in members if r.restart_ceiling)
        if whys or ceiling:
            n = sum(whys.values())
            said = f"{n} restart{'' if n == 1 else 's'}: " + ", ".join(
                f"{c} {w}" for w, c in sorted(whys.items(), key=lambda x: (-x[1], x[0]))
            )
            if ceiling:
                said = (said + "; " if whys else "") + "at the restart ceiling: " + ", ".join(ceiling)
            out.append(f"Restarts — {said}")
        alarms = [r for r in mine if r.identity_alarms]
        if alarms:
            n = sum(len(r.identity_alarms) for r in alarms)
            names = ", ".join(sorted(r.name for r in alarms))
            out.append(f"Alarms — {n} identity alarm{'' if n == 1 else 's'} standing on {names} (§4.8a)")
        asked = work_mod.waiting_of(self.person_inbox)
        for r in sorted(members, key=lambda r: (r.name, r.id)):
            qs = asked.get(self._address(r)) or []
            if qs:
                each = [
                    f"{q['ref']} ({q['id']}"
                    + (
                        f", until {work_mod.bound_words(q.get('bound'))})"
                        if work_mod.bound_words(q.get("bound"))
                        else ")"
                    )
                    for q in qs
                ]
                out.append(f"Open to you — {r.name}: {'; '.join(each)}")
        at_start = ((self._host_rec.get("teams") or {}).get(team) or {}).get("usage_at_start") or {}
        for prof in sorted({r.profile for r in mine if r.profile}):
            now = [
                w for w in (self._usage.get(prof) or {}).get("windows") or [] if isinstance(w, dict) and w.get("label")
            ]
            was = at_start.get(prof) if isinstance(at_start.get(prof), dict) else {}
            each = []
            for w in now:
                if not isinstance(w.get("pct"), int | float):
                    continue
                then = was.get(str(w["label"]))
                from_ = f", from {round(then)}%" if isinstance(then, int | float) else ""
                each.append(f"{w['label']} {round(w['pct'])}%{from_}")
            if each:
                out.append(f"Usage — {prof}: {'; '.join(each)}")
        return out

    @staticmethod
    def _owed_part(ids: list[str]) -> str | None:
        """Rule 4's owed clause (design §6, TD-258): the outcomes a record owes the person, named
        apart from its open work — the ids from the record's own `owed()` reading, three at most."""
        if not ids:
            return None
        named = ", ".join(ids[:OWED_NAMED]) + (f" and {len(ids) - OWED_NAMED} more" if len(ids) > OWED_NAMED else "")
        return (
            f"you owe {len(ids)} outcome{'' if len(ids) == 1 else 's'} on {named} — "
            f'`ao msg person --outcome done|blocked|dropped "…" --for {ids[0] if len(ids) == 1 else "<id>"}`'
        )

    def _nudge_line(self, s: Session) -> str | None:
        if s.seat is not None:
            # an extra seat has no `seat_due` (rule 3's cause passes it over, TD-1547): its waiting asks are named
            n = s.asks_waiting(home=self.host) if s.seat_due or s.scale else 0
            # an entry the person handed the seat owes its outcome, read or not: named apart from the questions (TD-218)
            h = s.asks_waiting(home=self.host, handed_only=True) if n else 0
            parts = [f"you have {n - h} questions waiting — run `ao inbox`"] if n > h else []
            if h:
                parts.append(
                    f"{h} {'entry' if h == 1 else 'entries'} the person handed you "
                    f"{'owes its' if h == 1 else 'owe their'} outcome — "
                    '`ao msg person --outcome done|blocked|dropped "…" --for <id>`'
                )
            # the seat's own questions the person answered (TD-258): a handed entry is the part above
            owed = self._owed_part([e.id for e in s.outbox if e.owes_for(session_inbox=False)])
            parts += [owed] if owed else []
            return "[shiftlead] " + "; ".join(parts) if parts else None
        ref = self._open_ref(s, {e.ref for e in self._waiting_claims(s)})  # a waiting claim is not open work (TD-820)
        # a question waiting on a member that is no seat, read or not (TD-1435, TD-1456): the doorbell rings only
        # undecided mail, so one read and left open is named here; an answer to its own question is a seat's alone
        n = s.asks_waiting(home=self.host)
        h = s.asks_waiting(home=self.host, handed_only=True) if n else 0
        # an entry the person handed it is named once, by `owed()`'s clause, which reads the inbox's handed half too
        parts = [f"you have {n - h} questions waiting — run `ao inbox`"] if n > h else []
        owed = self._owed_part(s.owed())
        parts += [owed] if owed else []
        minutes = int(IDLE_NUDGE.total_seconds() // 60)
        if ref is None:
            return f"[shiftlead] you have been idle {minutes} minutes: " + "; ".join(parts) if parts else None
        return (
            f"[shiftlead] you have been idle {minutes} minutes with `{ref}` open "
            f"— end the run with one of `ao progress done {ref} --pr N`, `ao progress drop {ref} --why`, "
            "`ao progress none --why` or `ao progress restart --why`" + "".join(f"; {p}" for p in parts)
        )

    async def _policy_send(self, s: Session, text: str) -> bool:
        """A policy's fixed line, typed through `send`'s path under the doorbell's rules (§6, §4.10):
        one typist per pane, never at a dialog, only into an empty composer — someone's half-typed
        words would be submitted with it. Recorded on `sends` as the home's own (`system`). False
        when it was not typed: the tick looks again next time."""
        if s.host == self.host and s.id in self._unread:
            return False  # its reading failed, so whether a dialog is up is not known (§4.4, TD-3443)
        adapter = adapters.find(s.adapter)
        if not adapters.has_agent(s.adapter):
            return False  # a policy's line typed into a shell runs as a command line (§4.3)
        if self._brief_holds(s):
            return False  # it waits for the brief, as the doorbell does (§4.3 *No send until it is in*)
        if getattr(adapter, "composer", None) is None or self._on_a_dialog(s):
            return False
        typing = self._typing[s.id]
        if typing.locked():
            return False
        async with typing:
            tail = await asyncio.to_thread(self.tmux.capture_tail, s.id, COMPOSER_LINES, raw=True)
            if adapter.composer(tail) != "":
                return False
            entry = self._record_send(s, SYSTEM, text)
            try:
                await self._type(s.id, adapter, text)
            except Exception as e:  # noqa: BLE001 — a failed send is not a sent one; next tick looks again
                entry.verdict = str(e) or type(e).__name__
                self.store.save(s)
                return False
        return True

    def _mark_team_start(self, team: str, but: Session | None = None) -> None:
        """A start of `team` (§4.9a *The home's note says more*, TD-468): `ao team start`'s creates, a
        schedule's start and rule 8's — each counts only when no unattended record of the team runs
        but `but`, the one being started. The home's usage readings now (the `usage` RPC's windows)
        are kept as `teams.<team>.usage_at_start: {profile: {window: pct}}` on the host record,
        replacing the last start's; with no reading the key goes; `teams.<team>.started_at` is the start's own
        instant, which `_run_marks` reads so a Wind down's mark counts for its run only (TD-1898). At the home only."""
        if self.mode != "home" or not team:
            return
        for r in self._graph().values():
            # a live seat is passed over (§4.9a *A busy seat is left alone*, TD-1569): a start that leaves one running,
            # and rule 8's replay while one is live, write the reading
            if r is but or r.team != team or not r.unattended or r.superseded_by or r.seat is not None:
                continue
            if r.state not in ("exited", "closed", "scheduled"):
                return
        readings: dict[str, dict[str, float]] = {}
        for prof, reading in self._usage.items():
            windows = {
                str(w["label"]): w["pct"]
                for w in (reading or {}).get("windows") or []
                if isinstance(w, dict) and w.get("label") and isinstance(w.get("pct"), int | float)
            }
            if windows:
                readings[prof] = windows
        teams = self._host_rec.setdefault("teams", {})
        rec = teams.get(team) if isinstance(teams.get(team), dict) else {}
        # this run's own instant, so a Wind down's mark counts for its run only (§4.9a, TD-1898)
        rec["started_at"] = now_iso()
        if readings:
            rec["usage_at_start"] = readings
        else:
            rec.pop("usage_at_start", None)
        if rec:
            teams[team] = rec
        else:
            teams.pop(team, None)
        try:
            self.host_store.save(self._host_rec)
        except OSError:
            log.exception("writing the home's host record failed")

    def _movable(self, s: Session) -> bool:
        """Whether `s` is one the tick may move down its login list (§4.9e *A session moves down the list*): an
        unattended, supervised session on this host launched on a login with its `seat_model` and `login_list`,
        running, and not superseded, suspended, already moving or at its restart ceiling. An interactive session is
        never moved (invariant 5)."""
        return bool(
            s.unattended
            and s.builtin != SORTER_MARK  # the sorter is closed and filled afresh, never moved (§4.9f, TD-3636)
            and s.supervised  # a replay reads its launch record, which only a supervised create writes
            and s.host == self.host
            and s.seat_model
            and s.login
            and s.login_list
            and s.state not in ("exited", "closed", "scheduled")
            and not s.superseded_by
            and not s.suspended
            and not s.moving
            and not s.restart_ceiling
        )

    async def _login_moves(self, now: datetime) -> None:
        """A session moves down the list (design §4.9e, TD-2069): for each session `_movable` reads, whether its login
        is still usable, by the pick's own rows with its team's reserve; where it is not and a later login of the list
        it was launched with is usable and offers its model (`teamstore.next_login`), `_move_login` moves it. With
        none it waits where it is. A `moving` mark found with no live session `MOVE_STALE` after it was set is
        cleared, and the holder is then lost by §4.9c's own rule. On a node the reading is the node's own, over its own
        logins, and the move is `_node_move`'s: the launch record is the home's (TD-2070)."""
        stale = [s for s in self.sessions.values() if isinstance(s.moving, dict)]
        for s in stale:
            at = s.moving.get("at") if isinstance(s.moving, dict) else None
            if is_ended(s) and (not at or not _recent(at, now, MOVE_STALE)):
                log.warning("%s: its move to %s was left marked: the mark is cleared", s.id, s.moving.get("to"))
                s.moving = None
                self._save(s)
        candidates = [s for s in list(self.sessions.values()) if self._movable(s) and s.id not in self._unread]
        if self.mode == "node":  # a move the home did not make is asked again once MOVE_STALE has passed, not each tick
            held = time.monotonic() - MOVE_STALE.total_seconds()
            candidates = [s for s in candidates if self._node_move_failed.get(s.id, held) <= held]
        if not candidates or (self.mode == "node" and self._home_mux is None):
            return  # a node with no link moves nothing: the home holds what a move replays
        try:
            doc = settings_mod.load()
            read, gate = await self._tools_fresh(), await self.rpc_gate()  # a pick's read (§4.2b, TD-2734)
            accounts = self._projected(gate["accounts"], doc, now)
        except Exception as e:  # noqa: BLE001 — no reading moves nothing; the next tick reads again
            log.warning("the logins could not be read for a move: %s", e)
            return
        rows: dict[str, dict[str, Any]] = {}
        for s in candidates:
            team = s.team or ""
            if team not in rows:
                extra = settings_mod.team_extra(doc, team) if team else 0
                rows[team] = teamstore.login_rows(read, accounts, extra, now)
            unasked = _director(s) or s.builtin == "prompts"  # these pass over a login that asks (§4.9d)
            to = teamstore.next_login(
                list(s.login_list or ()), str(s.login), str(s.seat_model), rows[team], unasked=unasked
            )
            if to:
                await (self._move_login(s, to) if self.mode == "home" else self._node_move(s, to))

    async def _node_move(self, s: Session, to: str) -> None:
        """A node's move (§4.9e *A session moves down the list*, §4.4a *A login move from a node*, TD-2070): the node
        marks its record `moving`, reads the handoff from the old session's transcript, which lies on its disk, and
        asks the home `login_move {id, to, handoff}`; the home, which holds the launch record, ends the old session
        and launches the new one here on `to`, through `act`. The node then writes what is its own: the mark cleared
        and the move added to `login_moves` on the new record, or, where no new session runs on `to` (a home that
        refused, a link that failed, a launch that failed), the mark cleared on the old one."""
        mux = self._home_mux
        if mux is None:
            return
        frm, at = str(s.login), now_iso()
        s.moving = {"at": at, "from": frm, "to": to}
        self._save(s)
        await self._push_changes()
        try:
            ad: object | None = adapters.get(s.adapter)
        except KeyError:
            ad = None
        handoff = await asyncio.to_thread(adapters.handoff_of, ad, s.transcript) if ad is not None else ""
        log.info("%s: its login %s is no longer usable: asking %s to move it to %s", s.id, frm, self.home, to)
        try:
            reply = await mux.request("login_move", timeout=MOVE_WAIT, id=s.id, to=to, handoff=handoff)
        except (link.LinkError, link.LinkClosed, TimeoutError, OSError) as e:
            reply = {"moved": False, "why": str(e) or type(e).__name__}
        new = self.sessions.get(s.id)
        if new is not None and new is not s and new.login == to:
            # read from the records, not the reply: a reply lost after the home's launch still leaves the move made
            new.moving = None
            new.login_moves = [*s.login_moves, {"at": at, "from": frm, "to": to}]
            self._node_move_failed.pop(s.id, None)
            self._save(new)
            await self._push_changes()
            return
        why = reply.get("why") if isinstance(reply, dict) else None
        log.warning("%s: its move to %s was not made: %s", s.id, to, why or "no new session runs on it")
        self._node_move_failed[s.id] = time.monotonic()
        s.moving = None
        self._save(s)
        await self._push_changes()

    async def _take_login_move(self, host: str, params: dict[str, Any]) -> dict[str, Any]:  # noqa: C901 — TD-3734
        """A node's `login_move {id, to, handoff}` (§4.4a *A login move from a node*, TD-2070): the node read that its
        session's login is no longer usable and that `to`, below it on the list it was launched with, is; the home,
        which holds the launch record, ends the old session and replays the launch on `to` under the same record, the
        handoff after what its stage's session is told, both through `act`, as `_move_login` does at the home. The
        mark and `login_moves` are the node's own (§4.9e *Who owns each field*), so the home writes neither. Refused
        whole for a record that is not that link's host's, or one no move applies to; answers `{moved}`, with `why`
        where the close or the launch failed."""
        rid, to, handoff = params.get("id"), params.get("to"), params.get("handoff")
        if not isinstance(rid, str) or not rid or "@" in rid or not isinstance(to, str) or not to:
            raise link.LinkError("login_move carries no bare id and login")
        if handoff is not None and not isinstance(handoff, str):
            raise link.LinkError("login_move's handoff is not text")
        s = self.remote.get(host, {}).get(rid)
        if s is None:
            raise link.LinkError(f"no session {rid}@{host}")
        order = [str(x) for x in s.login_list or ()]
        why = None
        if not (s.unattended and s.supervised and s.seat_model and order and s.login):
            why = "it is not an unattended session launched on a list"
        elif s.state in ("exited", "closed", "scheduled") or s.superseded_by or s.suspended or s.restart_ceiling:
            why = f"it is {s.state}" if s.state in ("exited", "closed", "scheduled") else "no rule acts on it"
        elif to not in order or str(s.login) not in order or order.index(to) <= order.index(str(s.login)):
            why = f"{to} is not below {s.login} on the list it was launched with"
        if why:
            raise link.LinkError(f"{rid}@{host}: no move to {to}: {why} (design §4.9e)")
        tool = logins.split(to)[0]
        if await self._start_refused(s, tool, {"login": to}):
            # before the close, as at the home (§4.3 *A restart asks before it closes*): the session runs on
            missing = self._ok_missing(s, tool)
            why = adapters.unattended_refusal(tool, missing) or f"{host} has no {tool} adapter"
            return {"moved": False, "why": why}
        log.info("%s@%s: its login %s is no longer usable there: moving it to %s", rid, host, s.login, to)
        try:
            await self._route_act(
                "close", {"id": rid, "closer": {"by": "tick", "why": "login-move"}, "reap": False}, None, host
            )
            self._mark_closed(s, "login-move")
        except Exception as e:  # noqa: BLE001 — a close that failed moves nothing; the node's next tick reads again
            log.warning("%s@%s: the close before its move to %s failed: %s", rid, host, to, e)
            if s.state == "closed":  # a close that failed after it marked the record: ended, its holder lost
                self._mark_closed(s, "login-move")
            return {"moved": False, "why": f"close: {e}"}
        before = len(s.restarts)
        await self._replay(
            s,
            "login-move",
            closing=handoff or None,
            keep_mail=True,
            scratch=s.scratch,  # a move keeps it, as every replay does (§4.6)
            adapter=logins.split(to)[0],
            profile="",
            login=to,
        )
        if len(s.restarts) > before:  # a failed replay keeps its entry on the old record; a launch writes the new
            return {"moved": False, "why": str(s.restarts[-1].get("error") or "the launch failed")}
        return {"moved": True}

    async def _move_login(self, s: Session, to: str) -> None:
        """One move (§4.9e *A session moves down the list*): mark the record `moving`, read the handoff from the old
        session's transcript (`adapters.handoff_of`), end the old session, and replay its launch on `to` under the
        same record — `to`'s tool and the seat model's word on it, what its stage's session is told followed by the
        handoff — then clear the mark and add the move to `login_moves`. A close or a launch that fails clears the
        mark; after a failed launch the session is ended and its holder lost by §4.9c's own rule, and no crash
        restart applies, since the tick closed it."""
        if await self._start_refused(s, logins.split(to)[0], {"login": to}):
            return  # before the close: it runs on under its login, and the next tick reads it again (TD-2514)
        frm, at = str(s.login), now_iso()
        s.moving = {"at": at, "from": frm, "to": to}
        self._save(s)
        await self._push_changes()
        try:
            ad: object | None = adapters.get(s.adapter)
        except KeyError:
            ad = None
        handoff = await asyncio.to_thread(adapters.handoff_of, ad, s.transcript) if ad is not None else ""
        log.info("%s: its login %s is no longer usable: moving it to %s", s.id, frm, to)
        try:
            await self._close(s.id, closer={"by": "tick", "why": "login-move"}, reap=False, keep_debt=True)
            self._mark_closed(s, "login-move")
        except Exception as e:  # noqa: BLE001 — a close that failed moves nothing; the next tick reads it again
            log.warning("%s: the close before its move to %s failed: %s", s.id, to, e)
            if s.state == "closed":  # a close that failed after it marked the record: ended, its holder lost
                self._mark_closed(s, "login-move")
            s.moving = None
            self._save(s)
            await self._push_changes()
            return
        await self._replay(
            s,
            "login-move",
            closing=handoff or None,
            keep_mail=True,
            scratch=s.scratch,  # a move keeps it, as every replay does (§4.6)
            adapter=logins.split(to)[0],
            profile="",
            login=to,
        )
        new = self.sessions.get(s.id)
        if new is None or new is s:
            s.moving = None  # the launch failed: the session is ended, and its holder lost (§4.9c)
            self._save(s)
            await self._push_changes()
            return
        new.moving = None
        new.login_moves = [*s.login_moves, {"at": at, "from": frm, "to": to}]
        self._save(new)
        await self._push_changes()

    async def _replay(  # noqa: C901 — TD-3733
        self,
        s: Session,
        why: str,
        *,
        mark: dict[str, Any] | None = None,
        closing: str | None = None,
        held: bool = False,
        whole_prompt: bool = False,
        **extra: Any,
    ) -> None:
        """One restart by the tick (§6): the record's launch record handed to `create` again — here,
        or at its node — the attempt appended to `restarts` and the list carried onto the new record,
        so the count survives the restart it counts. A replay that fails keeps its entry with `error`
        and counts all the same, save a node's refusal of a built-in seat's or the director's list before anything
        is made (`_node_list_refused`), which writes no entry and counts toward no ceiling (§4.9d *How each one
        runs*). `mark` adds to the entry (rule 8's `ids`, what a start was for).
        `closing` is a line the prompt ends with, after it is filled again or stored (a manager on
        call's cause, `filled_for`, TD-410; a login move's handoff, §4.9e); no other replay adds one.
        `held` writes the record alone, `closed` with no pane (`create` with `held`), for rule 3 to
        fill once something is due, and the entry carries `held: true` (rule 8's start of a seat, TD-660).
        A start the tmux server would refuse here (§4.1, TD-2514) is not attempted: no entry, nothing counted.
        Every caller but a scheduled start (whose `start_of` moves the mail itself) passes `keep_mail`:
        the closed run's mail is the new record's, so a reply to its `ask` still has a thread (TD-352).
        Every entry, a failed one's too, carries `done` and `left` — what the run it replaces reported
        (`agent_common._reported`) — since the new record keeps none of the old one's `progress` (§4.9a, TD-245)."""
        if not held and await self._start_refused(s, _started_on(extra), extra):
            return  # the server's refusal is the home's, not the member's: no entry, no ceiling (§4.1, TD-2514)
        if why in (
            "start",
            "schedule",
            "work",
        ):  # a start time's, a schedule's and rule 8's: the team's, if none of it runs
            self._mark_team_start(s.team, but=s)
        now = datetime.now(UTC)
        entry: dict[str, Any] = {
            "at": now.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "why": why,
            **agent_common._reported(s, now),
            **(mark or {}),
            **({"held": True} if held else {}),
        }
        # a replay that keeps mail carries the waiting claims (§6 rule 5, TD-820): `left` is the rest
        carried = [copy.deepcopy(e) for e in self._waiting_claims(s)] if extra.get("keep_mail") else []
        if carried:
            entry["left"] = [r for r in entry.get("left") or [] if r not in {e.ref for e in carried}]
        history = [*s.restarts, entry]
        address = self._address(s)
        read: dict[str, Any] | None = None
        renamed: str | None = None
        params: dict[str, Any] = {}
        if why in NODE_LIST_REPLAYS and why != "fill" and s.host != self.host and self._on_set_login(s):
            sent: dict[str, Any] = {}
            with contextlib.suppress(Exception):  # an unreadable launch record fails below, as before
                sent = self._read_launch(address)
            # a launch record sending the list as names (§4.9e): the set's mark for what it sends holds it
            if sent.get("login_list") and not sent.get("login") and await self._node_seat_list(s, sent) is None:
                return  # nothing sent, nothing counted (§4.9d *How each one runs*)
        try:
            params = {**self._read_launch(address), **extra, "supervised": True}
            if held:
                params["held"] = True
            mark_name = s.relaunch.get("name") if isinstance(s.relaunch, dict) else None
            if mark_name and params.get("name") == mark_name and mark_name != s.name:
                # a rename (§4.9, TD-706): the create under the new name succeeds this record, and a
                # name it never held has no mail to keep under it
                params.pop("keep_mail", None)
                params["succeeds"] = s.id
                renamed = mark_name
            read = await self._refill_prompt(s, params, entry)
            if params.get("prompt") and not whole_prompt:
                # `whole_prompt`: the prompt is this fill's, built whole, and nothing of a person's words in it is cut
                # the launch record keeps the prompt as this create hands it, so a stored prompt carries
                # the last fill's line: it goes, whatever replays now, and a fill's own is added
                params["prompt"] = params["prompt"].split(f"\n\n{FILLED_FOR}", 1)[0]
                # and so does a move's handoff (§4.9e): the next replay hands over its own, or none
                params["prompt"] = params["prompt"].split(f"\n\n{adapters.HANDOFF_HEADING}\n\n", 1)[0]
                if closing:
                    params["prompt"] = f"{params['prompt']}\n\n{closing}"
            if s.host == self.host:
                view = await self.rpc_create(**params)
            else:
                view = await self._route_act("create", {**params, "host": s.host}, None, s.host)
        except Exception as e:  # noqa: BLE001 — a failed replay is a restart that failed, and counts (§6)
            if why in NODE_LIST_REPLAYS and await self._node_list_refused(s, params, e):
                return  # refused before anything was made: no fill or restart, nothing counted (§4.9d)
            entry["error"] = str(e) or type(e).__name__
            log.warning("%s: the %s restart failed: %s", s.id, why, entry["error"])
            s.restarts = history
            self._save(s)
            await self._push_changes()
            return
        if why in NODE_LIST_REPLAYS:
            await self._node_list_took(s, params)
        rid, _h = naming.split_address(str((view or {}).get("id") or ""))
        new = self.sessions.get(rid) if s.host == self.host else self.remote.get(s.host, {}).get(rid)
        if new is not None and renamed and s.host != self.host:
            self._carry(s, new)  # a node's create moved what it holds; the rest is the home's (§4.9)
            self._drop_launch(self._address(s))  # `_route_act` wrote the new id's
            self._save(s)
        if new is not None and renamed:
            await self._carry_controllers()  # a node member's own record takes the new lead now (TD-712)
        if new is not None:
            new.restarts = history
            new.fill_lapsed = s.fill_lapsed  # a lapsed fill ceiling outlives every replay (§6 rule 3, TD-1422)
            new.watch_seen = s.watch_seen  # the director's last watch outlives every replay (§6 rule 3, TD-1934)
            new.last_digest = s.last_digest  # its last digest too, so one is written once a day (TD-1936)
            held = {e.ref: e for e in new.progress if e.source == "declared" and e.status == "claimed"}
            for e in carried:
                e.at = entry["at"]  # a renewal of the lease (§4.8 *A claim is a lease*)
                if e.ref in held:
                    held[e.ref].at = e.at  # a rename's `_carry` copied it already
                elif new is not s:
                    new.progress.append(e)
            # the files as this replay read them, not as the create's check did; a replay of the stored
            # prompt carries none, since the create's working-tree read is not what the prompt was made
            # from, and the mark must not compare it (the techlead's read of #745)
            new.brief = read
            self._save(new)
            await self._push_changes()

    async def _refill_prompt(self, s: Session, params: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any] | None:
        """Rule 7's first half (design §6, TD-217 slice 2): a replay fills the brief again from what
        it was made from (`prompt_from`), with its files as merged, and hands `create` that prompt
        in place of the stored one; returns the record's `brief` as read. A launch record with no
        `prompt_from` (a prompt typed whole, a record written before it), a file that cannot be read,
        or a member on a node (its files are that host's, not the home's) replays the stored prompt,
        and the `restarts` entry says `prompt: stored`."""
        made = params.get("prompt_from")
        if not params.get("prompt"):
            return None  # nothing was typed at its start, and nothing is now
        if not isinstance(made, dict) or s.host != self.host:
            entry["prompt"] = "stored"
            return None
        try:
            text, sources = await asyncio.to_thread(brief_mod.fill, made, True)
        except brief_mod.Unreadable as e:
            log.info("%s: replaying the stored prompt: %s", s.id, e)
            entry["prompt"] = "stored"
            return None
        params["prompt"] = text
        return {"at": now_iso(), "sources": sources}

    def _read_launch(self, address: str) -> dict[str, Any]:
        """A launch record as `create`'s arguments (design §6): what `_write_launch` kept, less its own
        bookkeeping. Raises when there is none — a supervised record written before its launch record
        existed has nothing to replay, and that is a failed restart, said as one."""
        path = paths.launch_dir() / f"{address}.json"
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise RpcError(f"no launch record for {address}: nothing to replay (design §6)") from None
        if not isinstance(record, dict):
            raise RpcError(f"the launch record of {address} is not a record")
        params = {k: record[k] for k in LAUNCH_KEYS if k in record}
        if isinstance(record.get("controllers"), list):
            params["controllers"] = list(record["controllers"])
        return params

    async def _seat_pass(self, s: Session, now: datetime, records: list[Session]) -> None:  # noqa: C901 — TD-3733
        """Rule 3 (design §6 *Keeping a team running*, §4.9b): a supervised seat's `seat_due` from its
        trigger, the fill of an ended seat that is due — `create` with `keep_mail`, so a question that
        was waiting is still there — under `FILL_CEILING`, and the close of a seat that has run and
        sits idle with nothing due — or a due that is the next fill's (`_seat_done`) — and nothing
        left unpushed."""
        self.unfillable.pop(s.id, None)  # written again below where rule 3 would not fill it (TD-1443)
        if s.seat and s.suspended:
            self.unfillable[s.id] = "suspended"
        if not (s.seat and s.supervised and s.unattended) or s.superseded_by or s.suspended:
            await self._stop_held(s, None)  # (a) keeps its own words: no hold on it (§6 rule 3, TD-1564)
            return
        if s.sit_out or work_mod.sat_out(s):
            self.unfillable[s.id] = "sat out"
            await self._stop_held(s, None)  # (b)
            return  # a seat the definition dropped (TD-706): `_sit_out_close` ends it, and nothing fills it
        if _director(s) and await self._director_work_pass(s):
            return  # its watch fill closed at director.work's turn-off (§4.9b, TD-1934)
        filled, seen, count = s.seat_filled, s.lane_seen, s.seat_count
        # an extra seat has no cause of its own (§6 rule 3 *An extra seat*, TD-1547): the send and the mover fill it
        due = None if s.scale else self._seat_due(s, now, records)
        if due != s.seat_due or s.seat_filled != filled or s.lane_seen != seen or s.seat_count != count:
            s.seat_due = due
            self._save(s)
            await self._push_changes()
        # *A stopped team's seats are held* (§6 rule 3, TD-1564): read every pass, due or not, before the
        # link-down return, which keeps the mark as it keeps its others
        if s.builtin and self._first_shape_off:
            hold = self._builtin_hold(s, records)  # after the cut-over, *When they run* (§4.9d)
            held = hold is not None
            await self._stop_held(s, hold)
        else:
            held = work_mod.held_for(s, records)
            word = work_mod.seats_held_by([r for r in records if r.team == s.team]) if held else None
            await self._stop_held(s, {"at": word["at"], "by": word["by"], "team": s.team} if word else None)
        if s.host != self.host and s.host not in self._link_muxes:
            return  # its link is down: left as it is, looked at again next tick (§4.4a)
        mark = s.restart_ceiling
        if agent_common.fill_lapses(mark) and not _recent(mark.get("at"), now, FILL_WINDOW):
            # a plain fill ceiling lapses after the hour, cause due or not, so the row leaves on time (TD-1422)
            log.info(
                "%s: its fill ceiling of %s lapsed after %s — the tick fills it again", s.id, mark["at"], FILL_WINDOW
            )
            s.restart_ceiling = None
            s.fill_lapsed = {"at": now.replace(microsecond=0).isoformat().replace("+00:00", "Z")}
            self._save(s)
            await self._push_changes()
        if held:
            return  # filled for no cause until its team's Start: no `unfillable` word, never routed around
        if s.scale:
            # the cause pass never fills an extra seat and the `asks` linger never closes one: the send and the
            # mover fill it, and only the eviction closes it, when a start needs its slot (§6 rule 3, TD-1547)
            return
        if self._closed_by_tick(s, "lost-brief"):
            return  # its lost-brief replay is rule 1's, sent again each tick: not filled here (§6 rule 3, TD-2283)
        ended = is_ended(s)
        # due or not, a question asks whether rule 3 would fill it (TD-1443), a built-in seat's login too (TD-2068):
        # one the fill below reads is read there
        if ended and not self._unfillable_word(s, now) and self._on_set_login(s) and not s.seat_due:
            await self._builtin_login(s, shared=True)
        if is_ended(s) and s.seat_due and s.id not in self._send_filling:
            await self._fill(s, now, records)  # a held extra a send is filling is the send's (TD-1547)
        elif s.state == "idle" and self._seat_done(s) and self._seat_has_run(s, now):
            waits = self._seat_prs(s, records)
            if waits and now - _parse(s.since) < SEAT_PR_WAIT:
                return  # it ended its turn to wait on its own PR's fact-check or CI (TD-366)
            if waits:
                log.info(
                    "%s: a seat idle %s on its own PR %s, which no reader holds — closing it (§6 rule 3)",
                    s.id,
                    SEAT_PR_WAIT,
                    ", ".join(waits),
                )
            else:
                log.info("%s: a seat with nothing due, idle and pushed — closing it (§6 rule 3)", s.id)
            closer = {"by": "tick", "why": "seat"}
            if s.host == self.host:
                await self.rpc_close(s.id, closer=closer)
            else:
                await self._route_act("close", {"id": s.id, "closer": closer}, None, s.host)

    async def _stop_held(self, s: Session, mark: dict[str, Any] | None) -> None:
        """Write a seat's `stop_held` (§6 rule 3 *A stopped team's seats are held*, TD-1564) where it changed: the
        mark while it holds, None once it does not — saved and pushed as the seat's other home-owned marks are."""
        if s.stop_held == mark or (not s.stop_held and not mark):
            return
        if mark and mark.get("by") == "unserved":
            log.info("%s: held — %s is unserved; filled once it is cured", s.id, mark.get("repo"))
        elif mark:
            log.info("%s: held — team %s stopped (%s, %s); filled at its Start", s.id, s.team, mark["by"], mark["at"])
        else:
            log.info("%s: no longer held by its team's stop", s.id)
        s.stop_held = mark
        self._save(s)
        await self._push_changes()

    @staticmethod
    def _seat_done(s: Session) -> bool:
        """Whether an idle seat has nothing left that this run of it will take: nothing due — or a
        due that is the next fill's: a `prs` or `every` one met while it ran
        (TD-700), and for a manager on call a reading of a member that came due after its fill,
        since a fill starts cold on the one reading its `seat_due` names (§6 rule 3, TD-259). A question
        waiting is the idle seat's own to read, as the techlead's is."""
        if not s.seat_due:
            return True
        if s.seat_due.get("by") == "tag":
            return True  # a tagging seat's `tag` due is the next fill's (§4.4 *An entry names its team*, TD-730)
        # a `prs`, `every` or `swept` due met while the seat ran is the next run's cause (TD-700, TD-1090)
        if (s.seat or {}).get("trigger") in ("prs", "every", "swept"):
            return True
        # a manager on call's member reading, or a director's prompt, that came due after its fill is the next
        # fill's: a fill starts cold on the one reading its `seat_due` names (§6 rule 3, TD-259, TD-642)
        return (s.seat or {}).get("trigger") in ("team", "prompt") and s.seat_due.get("by") != "asks"

    @staticmethod
    def _permission_pending(r: Session) -> bool:
        """A hook-confirmed `needs-you` on a permission a seat may answer (§6 rule 3): a question or a menu is
        a person's, and a permission only the terminal answers is never a seat's (§4.3, TD-785)."""
        return (
            r.state == "needs-you"
            and r.told
            and r.pending is not None
            and r.pending.kind == "permission"
            and bool(adapters.permission_channel(r.adapter))
        )

    def _is_director(self, r: Session) -> bool:
        """A director seat that stands (§4.9b *The director seat*, TD-642): the record whose seat's trigger is
        `prompt`, the director's alone, that rule 3 would fill — supervised, unattended, not superseded,
        suspended or sat out, and not refused a fill at the last pass (`unfillable`: its fill ceiling, a paused
        profile, TD-1443). One that cannot be filled is passed by, as for a question passed up to it. A repo's prompts
        seat is on `prompt` too, and is the record with `builtin: prompts`: the director is the one with no `builtin`
        (§4.9d *How each one runs*, TD-2065)."""
        return (
            (r.seat or {}).get("trigger") == "prompt"
            and not r.builtin
            and r.supervised
            and r.unattended
            and not r.superseded_by
            and not r.suspended
            and not (r.sit_out or work_mod.sat_out(r))
            and r.id not in self.unfillable
        )

    def _prompt_causes(self, s: Session, records: list[Session], now: datetime | None = None) -> list[dict[str, Any]]:
        """What the director seat is filled for (§6 rule 3, §4.9b *The director seat*, TD-642), in this order:
        `asks` — each question passed up to it, by id; then `prompt` — each unattended supervised record of
        the org, neither superseded nor suspended, never itself, with a permission no rule of the person's
        answered pending (a rule answers at the hook, so one still pending is unanswered), one for each open
        permission on its stack, keyed by member and the prompt's own id (`prompt`: its `tool_use_id`, else
        its text). An interactive record's
        prompt is the person's alone, as is one only its terminal answers; an unsupervised unattended record's
        fills nothing, though `permit` may answer it (TD-2528). Then, the director's alone at the home, `groom`
        (`prefs_groom.groom_cause`, §4.9b *Grown and groomed*, TD-663)."""
        causes: list[dict[str, Any]] = [{"by": "asks", "ask": i} for i in s.asks_ids(home=self.host)]
        # a repo's prompts seat reads the unattended sessions of its repo alone (§4.9d, TD-2065), by checkout name
        mine = (Path(str(s.repo)).name if s.repo else "") if s.builtin == "prompts" else None
        for r in records:
            if (
                r is not s
                and (mine is None or (bool(mine) and bool(r.repo) and Path(str(r.repo)).name == mine))
                and r.supervised
                and r.unattended
                and not r.superseded_by
                and not r.suspended
                and self._permission_pending(r)
            ):
                # a prompt is a cause by its own id, as a question is (§6 rule 3): a second prompt the member
                # raised before any tick saw the first answered is a new cause, never the filled one standing;
                # each open permission on the stack is one, so a prompt under another keeps its own entry
                stack = [p for p in r.pendings if p.kind == "permission"] or ([r.pending] if r.pending else [])
                causes += [
                    {"by": "prompt", "member": self._address(r), "prompt": p.tool_use_id or p.text} for p in stack
                ]
        if not s.builtin:
            # a PR turned ready in the merge line wakes it at once, after every prompt and question (§6 rule 3, §4.9b
            # *Acting by delegation*, TD-1936)
            ready = self._ready_cause(s, records, datetime.now(UTC))
            if ready is not None:
                causes.append(ready)
            # the director's own last cause: its watch, after every prompt and question (§4.9b, TD-1934)
            watch = self._watch_cause(s, records, datetime.now(UTC))
            if watch is not None:
                causes.append(watch)
        if s.builtin is None and self.mode == "home":
            # the director's groom pass, last: a question or a prompt waits on it, a pass on nobody (§6 rule 3 `groom`,
            # TD-663) — keyed by when it came due, so it is filled once per due and never while its proposal stands
            groom = prefs_groom.groom_cause(
                settings_mod.director(settings_mod.load())["groom"], now or datetime.now(UTC)
            )
            if groom is not None:
                causes.append(groom)
        return causes

    def _ready_cause(self, s: Session, records: list[Session], now: datetime) -> dict[str, Any] | None:
        """The director's wake on a ready PR (§6 rule 3 `watch`, §4.9b *Woken by the home*, TD-1936): while
        `director.work` is on and `merge` is in `director.delegate`, `{by: watch, ready}` — `ready` every open PR
        read ready, waiting on the person's merge, with every file in `director.merge_paths` (`ready_in_paths`).
        `_seat_due` keeps a fill's entry while the PRs standing are among those it was made for, so a fill is once
        per set of PRs: one more turned ready is a new cause. Never while the seat has used all but one of its fills
        in the hour, as for the watch."""
        if not settings_mod.merge_delegated(settings_mod.load()):
            return None
        if len(self._fills_in_window(s, records, now)) >= FILL_CEILING - 1:
            return None
        got = self.ready_in_paths()
        return {"by": "watch", "ready": got} if got else None

    def _fills_in_window(self, s: Session, records: list[Session], now: datetime) -> list[dict[str, Any]]:
        """The fills `_fill` counts against `s`'s ceiling: its own and its fellows' (every seat sharing a controller
        with it, a built-in seat's record alone, an extra seat in no group) inside `FILL_WINDOW` (§6 rule 3)."""
        mine = set(self._ctl(s))
        fellows = [
            r
            for r in records
            if r.seat
            and not r.superseded_by
            and not r.scale  # a seat's extras are a group of their own (§6 rule 3 *An extra seat*, TD-1547)
            and (r is s or (not s.builtin and not r.builtin and mine and mine & set(self._ctl(r))))
        ]
        return [
            e
            for r in fellows
            for e in r.restarts
            if isinstance(e, dict) and e.get("why") == "fill" and _recent(e.get("at"), now, FILL_WINDOW)
        ]

    def _filing_answers(self, s: Session) -> list[str]:
        """The director's asks the person answered *File it* (§4.9b *A gap becomes a File this? question*): each of its
        own `ask`s to the person about a gap key whose latest reply from the person in its inbox picked the answer
        labelled `File it`, and which is not yet marked `filed` (TD-1937), by the ask's id, oldest first."""
        out: list[str] = []
        for e in s.outbox:
            if e.kind != "ask" or PERSON not in e.to or e.filed or director_work.gap_of(e) is None or e.id in out:
                continue
            reply = director_work.person_reply(e, s.inbox)
            if reply is not None and director_work.files_it(e, reply):
                out.append(e.id)
        return out

    def _watch_cause(self, s: Session, records: list[Session], now: datetime) -> dict[str, Any] | None:
        """The director seat's `watch` cause (§6 rule 3, §4.9b *Woken by the home*, TD-1934). Never while the seat has
        used all but one of its `FILL_CEILING` fills in the hour, so the last stays for `prompt`. With `director.work`
        off, `{by: watch, filing}` alone, for a *File it* the person gave one of its asks. On, `{by: watch, seen}`
        (`seen` the digest of what it watches now): with no watch fill yet, at once; at once on the person's answer to
        one of its asks or a note from a person's session that came since its last watch fill; else once
        `director.watch` has passed since that fill and the digest differs from `watch_seen`'s."""
        if len(self._fills_in_window(s, records, now)) >= FILL_CEILING - 1:
            return None
        held = settings_mod.director(settings_mod.load())
        if held["work"] != "on":
            filing = self._filing_answers(s)
            return {"by": "watch", "filing": filing} if filing else None
        digest = self._watch_digest(s)
        seen = s.watch_seen if isinstance(s.watch_seen, dict) else {}
        # `since` is the watch fill the cause is read after, so a cause raised after a fill never matches the entry
        # `seat_filled` keeps for that fill, which would block it until the next (review of #5164)
        cause: dict[str, Any] = {"by": "watch", "seen": digest, "since": seen.get("at")}
        if not seen.get("at"):
            return cause
        last = _parse(str(seen["at"]))
        graph = self._graph()
        mine = {e.id for e in s.outbox if e.kind == "ask" and PERSON in e.to}
        for e in s.inbox:
            if not e.at or _parse(e.at) <= last:
                continue
            if e.from_ == PERSON and e.kind == "reply" and e.reply_to in mine:
                return cause  # the person answered one of its asks
            sender = graph.get(str(e.from_))
            if e.kind == "note" and sender is not None and mail.by_person(sender):
                return cause  # a note from a person's session: a Brief me hands it what it means
        every = _duration(str(held["watch"])) or _duration(settings_mod.WATCH_EVERY)
        if every is not None and now - last >= every and digest != seen.get("digest"):
            return cause
        return None

    def _watch_digest(self, s: Session) -> str:
        """The digest of what the director's watch reads now (`director_work.watch_digest`): the readings and the
        seat's open mail."""
        return director_work.watch_digest(self._repos, [e.id for e in s.inbox if not e.closed_reason])

    async def _director_work_pass(self, s: Session) -> bool:
        """`director.work` on the director seat's record (§4.8, §4.9b *On by the person's choice*, TD-1934): the `work`
        grant set or taken back to match it, never by `set_grants`; and, off, a watch fill still running closed, as
        a fill whose cause has gone is — the run whose record its last watch fill made, not one a filing fill made.
        True where the run was closed."""
        on = settings_mod.director_works(settings_mod.load())
        if has_work(s.capabilities) != on:
            s.capabilities = [g for g in ALL_GRANTS if (g in s.capabilities and g != "work") or (g == "work" and on)]
            log.info("%s: the director's work grant %s (director.work)", s.id, "set" if on else "taken back")
            self._save(s)
            await self._push_changes()
        seen = s.watch_seen if isinstance(s.watch_seen, dict) else {}
        if on or s.state in work_mod.DEAD or not seen.get("at") or not s.created:
            return False
        if _parse(str(seen["at"])) < _parse(s.created):
            return False  # this run is a later fill's, a prompt's or a filing's
        log.info("%s: director.work turned off — closing its running watch fill (§4.9b)", s.id)
        closer = {"by": "tick", "why": "work-off"}
        if s.host == self.host:
            await self.rpc_close(s.id, closer=closer)
        else:
            await self._route_act("close", {"id": s.id, "closer": closer}, None, s.host)
        return True

    async def _director_notes(self, now: datetime) -> None:  # noqa: C901 — TD-3733
        """What closes the director's notes to the person (§4.9b *What closes them*, TD-1934), read each tick from
        the readings: a `watch` or `fyi` when every ref it names has closed, an `fyi` also seven days after it was
        sent (one of gap keys alone by the days alone), a `recommend` with its question, every `watch` once
        `director.work` is off, and an act record seven days after it was written (TD-1936). A closed note leaves Read
        and the Inbox and keeps its thread."""
        work = settings_mod.director_works(settings_mod.load())
        graph = self._graph()
        directors = {a for a, r in graph.items() if _director(r)}
        if not directors:
            return
        at = now_iso()
        closing: list[tuple[str, str]] = []
        for e in self.person_inbox:
            if e.kind != "note" or e.closed_reason or str(e.from_) not in directors:
                continue
            refs = e.abouts or ([e.about] if e.about else [])
            # closed only from a reading taken after the send, which was checked live (review of #5164)
            sent = _parse(e.at) if e.at else None
            if e.shows == "watch":
                if not work:
                    closing.append((e.id, "work_off"))
                elif director_work.refs_closed(refs, self._repos, sent):
                    closing.append((e.id, "refs_closed"))
            elif e.shows == "fyi":
                if e.at and now - _parse(e.at) >= timedelta(days=director_work.FYI_DAYS):
                    closing.append((e.id, "aged"))
                elif director_work.refs_closed(refs, self._repos, sent):
                    closing.append((e.id, "refs_closed"))
            elif e.shows == "act":
                # an act record seven days after it was written; its Dismiss or Seen takes it sooner (TD-1936)
                if e.at and now - _parse(e.at) >= timedelta(days=director_work.ACT_DAYS):
                    closing.append((e.id, "aged"))
            elif e.shows == "recommend" and e.joins:
                if e.joins.startswith("m-"):
                    q = next((x for x in self.person_inbox if x.id == e.joins), None)
                    gone = q is None or not q.open
                else:
                    p = director_work.parse(e.joins)
                    entry = p is not None and p.kind == "entry"
                    read = director_work.question_open if entry else director_work.ref_open
                    gone = p is not None and read(p, self._repos, sent) is False
                if gone:
                    closing.append((e.id, "question_closed"))
        for mid, reason in closing:
            self._close_director_note(mid, reason, at)

    def _close_director_note(self, mid: str, reason: str, at: str) -> None:
        """A director note closed (§4.9b *What closes them*): its reason on every copy, then out of the person inbox,
        as a dismissed note leaves it — the sender's outbox copy keeps the thread."""
        log.info("director note %s closed (%s)", mid, reason)
        self._close_entry(mid, reason, at)
        kept = [x for x in self.person_inbox if x.id != mid]
        if len(kept) != len(self.person_inbox):
            self.person_inbox = kept
            self.person_store.save(self.person_inbox)

    def _team_causes(self, s: Session, records: list[Session]) -> list[dict[str, Any]]:
        """What a manager on call is filled for (§6 rule 3, TD-259), each a reading of the records
        and never of a screen, in this order: `asks` — each open `ask` or `steer` addressed to it,
        by id; then, of its members (the supervised records listing it in `controllers`), `pending`
        — hook-confirmed `needs-you` on a permission (a question or a menu is a person's);
        `stalled` — `stalled?`; `open` — carrying `idle_open`."""
        causes: list[dict[str, Any]] = [{"by": "asks", "ask": i} for i in s.asks_ids(home=self.host)]
        now = datetime.now(UTC)
        me = self._address(s)
        members = [
            r
            for r in records
            if r is not s and r.supervised and not r.superseded_by and not r.suspended and me in self._ctl(r)
        ]
        # with a director seat the manager's triage of permissions stands aside — one judge, not two: an unattended
        # member's prompt goes to the director before a manager (§4.9b *The director seat*, TD-642)
        director = any(self._is_director(r) for r in records if r is not s)
        for by in ("pending", "stalled", "open"):
            for r in members:
                if by == "pending":
                    met = self._permission_pending(r) and not (director and r.unattended)
                elif by == "stalled":
                    met = r.state == "stalled?"
                else:
                    # a standing mark is no cause while a subagent or a shell of the member's runs (§6 rule 4)
                    met = r.state == "idle" and bool(r.idle_open) and not agent_common.on_its_own(r, now)
                if met:
                    causes.append({"by": by, "member": self._address(r)})
        return causes

    def _seat_due(self, s: Session, now: datetime, records: list[Session]) -> dict[str, Any] | None:  # noqa: C901 — TD-3734
        """`seat_due: {at, by}` (§6 rule 3): set once the trigger is met and kept until the fill — but
        `asks` is a question waiting now, so it clears again if none is. `prs` reads `seat_count`,
        which `_count_seats` keeps; `every` is the time since this record was created; `swept` reads
        the repo's board's stamp (`_swept_met`). `team` is a
        manager on call's (TD-259), and `prompt` the director's: `{at, by, member}` — `ask` in `member`'s place
        for `asks`, and `prompt`, the prompt's own id, beside `member` for a director's `prompt` — the
        first cause standing that no fill was made for; `seat_filled` loses each entry whose cause
        has gone, here, and a due whose cause went before the fill is cleared as `asks` is."""
        seat = s.seat or {}
        trigger = seat.get("trigger")
        if trigger in ("team", "prompt"):
            causes = self._team_causes(s, records) if trigger == "team" else self._prompt_causes(s, records, now)

            def same(a: dict[str, Any], b: dict[str, Any]) -> bool:
                if "ready" in a or "ready" in b:
                    # a fill for ready PRs stands while those standing are among them (§6 rule 3, TD-1936); it is
                    # never the director's plain watch, which keeps its own entry and fills on its own
                    return (
                        "ready" in a
                        and "ready" in b
                        and a.get("by") == b.get("by")
                        and set(b.get("ready") or ()) <= set(a.get("ready") or ())
                    )
                return all(a.get(k) == b.get(k) for k in ("by", "member", "ask", "prompt", "filing", "since", "groom"))

            kept = [e for e in s.seat_filled if isinstance(e, dict) and any(same(e, c) for c in causes)]
            if kept != s.seat_filled:
                s.seat_filled = kept
            fresh = [c for c in causes if not any(same(e, c) for e in kept)]
            if s.seat_due and any(same(s.seat_due, c) for c in fresh):
                return s.seat_due
            return {"at": now_iso(), **fresh[0]} if fresh else None
        if seat.get("tags"):
            # a tagging seat (§4.4 *An entry names its team*, TD-730): `asks` while a question waits —
            # a standing `tag` due handed back would hide it — else `tag` while uncovered ids stand
            return self._asks_cause(s) or self._tag_cause(s, records)
        if trigger == "asks":
            return self._asks_cause(s)
        if trigger == "swept":
            # read again each tick, as `asks` is: a stamp written by hand, or a board unreadable, before
            # the fill clears the due — an unreadable board fills nothing (§4.9b *The sweep*, TD-1090)
            idle = self._sweep_idle(s, records)
            # why a switch-made seat is not the repo's, for its card (§4.9b *What a sweep seat's card says*)
            if (s.seat_count or {}).get("swept") != (idle or None):
                s.seat_count = {"swept": idle} if idle else None
            if idle or not self._swept_met(s, now):
                return None
            return s.seat_due if (s.seat_due or {}).get("by") == "swept" else {"at": now_iso(), "by": "swept"}
        if s.seat_due:
            return s.seat_due
        met = False
        if trigger == "prs":
            count = (s.seat_count or {}).get("prs")
            after = str(seat.get("after") or "")
            met = after.isdigit() and isinstance(count, int) and count >= int(after)
        elif trigger == "every":
            every = _duration(str(seat.get("after") or ""))
            met = every is not None and now - _parse(s.created) >= every
        return {"at": now_iso(), "by": trigger} if met else None

    def _swept_met(self, s: Session, now: datetime) -> bool:
        """A sweep seat's `swept: <d>` cause (design §4.9b *The sweep*, §6 rule 3, TD-1090): the boards
        reading of the seat's repo carries `swept` for its board (read from origin), and its `at` is
        null — never swept — or `d` old; **and** `d` has passed since the seat's last fill for it (its
        `seat_filled` entry `by: swept`), so a run that ended without stamping is not refilled in a loop.
        An `error` reading, no reading, no board, or a null `swept` (no board on origin) is no cause."""
        mark = s.seat or {}
        # a switch-made seat's `d` is the switch's `every` now, not the mark's from its start (TD-1091)
        after = settings_mod.sweep(settings_mod.load())["every"] if mark.get("by") == "settings" else mark.get("after")
        every = _duration(str(after or ""))
        reading = (self._repos.get(s.repo or "") or {}).get("boards")
        if every is None or not isinstance(reading, dict) or "error" in reading:
            return False
        board = next(
            (b for b in reading.get("boards") or () if isinstance(b, dict) and str(b.get("root")) == str(s.repo)),
            None,
        )
        stamp = (board or {}).get("swept")
        if not isinstance(stamp, dict):
            return False
        at = stamp.get("at")
        # the stamp is a civil date, the board's local day (cadence §3.10): its age from that day's start
        if at and (day := instant(at, no_offset="local")) is not None and now - day < every:
            return False
        fills = [
            _parse(e["at"])
            for e in s.seat_filled
            if isinstance(e, dict) and e.get("by") == "swept" and isinstance(e.get("at"), str)
        ]
        return not fills or now - max(fills) >= every

    def _asks_cause(self, s: Session) -> dict[str, Any] | None:
        """A seat's `asks` due while a question waits (§6 rule 3): `{at, by: asks, ask}`, `ask` the id of
        the first question `asks_ids` counts — an answer waiting by its question's (§4.9b, TD-1051) — the
        standing due kept while its question still counts, so its `at` is the first tick's."""
        ids = s.asks_ids(home=self.host)
        if not ids:
            return None
        due = s.seat_due or {}
        if due.get("by") == "asks" and due.get("ask") in ids:
            return s.seat_due
        return {"at": now_iso(), "by": "asks", "ask": ids[0]}

    def _tagging_seat(self, root: str, records: list[Session]) -> Session | None:
        """The repo's tagging seat (§4.4 *An entry names its team*, TD-730): among the repo's records
        carrying `seat.tags` whose team is live — an unattended session carrying its badge is live
        (§4.9 *Starting and stopping*), so a stopped team's seat is never filled for this — the one
        whose team comes first in the ledger's `declared_teams`, a team it leaves out after, by name."""
        return self._first_seat(root, records, lambda mark: bool(mark.get("tags")))

    def _sweep_idle(self, s: Session, records: list[Session]) -> str:
        """Why a sweep seat's `swept` cause may not be computed (design §4.9b *The switch*, §6 rule 3,
        TD-1091), "" where it may. A definition's sweeper always may; a switch-made one (`by: settings`)
        only while `sweep.on` and its repo not `off` (else `off`), no live team's record of the repo
        carrying a `swept` mark that is not `by: settings` (a team's own sweeper wins), and it is the
        repo's first such seat by team, as the tagging seat is chosen — one filled per repo (else
        `other`). Tested before a standing due is kept."""
        if (s.seat or {}).get("by") != "settings":
            return ""
        switch = settings_mod.sweep(settings_mod.load())
        root = str(s.repo or "")
        name = str((self._repos.get(root) or {}).get("name") or Path(root).name)
        if not switch["on"] or name in switch["off"]:
            return "off"
        live = self._live_teams(records)
        if any(
            r.repo == root
            and r.team in live
            and not r.superseded_by
            and (r.seat or {}).get("trigger") == "swept"
            and (r.seat or {}).get("by") != "settings"
            and self._rules_reach(r)  # a team-defined sweeper is no seat after the cut-over (§4.9e)
            for r in records
        ):
            return "other"
        first = self._first_seat(root, records, lambda m: m.get("trigger") == "swept" and m.get("by") == "settings")
        return "" if first is s else "other"

    def _started_teams(self) -> set[str]:
        """The teams carrying the home's started mark (§4.9d *Started is a mark the home keeps*)."""
        marks = self._host_rec.get("teams")
        return {str(t) for t in marks or {} if teamstore.started(marks, str(t))} if isinstance(marks, dict) else set()

    def _repo_teams(self, root: str) -> set[str]:
        """The teams of the repo at `root`: `settings.yml`'s `teams` whose `repo` is the repo's roster name."""
        name = str((self._repos.get(root) or {}).get("name") or Path(root).name)
        doc = settings_mod.load()
        held = doc.get("teams") if isinstance(doc, dict) else None
        if not isinstance(held, dict):
            return set()
        return {str(t) for t, e in held.items() if isinstance(e, dict) and e.get("repo") == name}

    def _builtin_runs(self, r: Session, started: set[str]) -> bool:
        """Whether a built-in seat's record is one whose seat runs by its started teams (§4.9d *When they run*): a tech
        lead's while its own team is started, a repo's seat's (no `team`) while any of the repo's teams is."""
        if r.team:
            return r.team in started
        return bool(started & self._repo_teams(str(r.repo or "")))

    def _seat_repo(self, s: Session) -> str:
        """The name of a built-in seat's repo: a tech lead's its team's `repo` (`settings.yml`'s `teams`), a repo's
        seat's the home's reading's `name` of its record's checkout, else that path's last part, as `_repo_teams` reads
        it (§4.9d *A team whose repo is unserved is not started*, TD-2936)."""
        if s.team:
            doc = settings_mod.load()
            held = doc.get("teams") if isinstance(doc, dict) else None
            entry = held.get(s.team) if isinstance(held, dict) else None
            if isinstance(entry, dict) and entry.get("repo"):
                return str(entry["repo"]).strip()
        root = str(s.repo or "")
        return str((self._repos.get(root) or {}).get("name") or Path(root).name) if root else ""

    def _seat_reading(self, s: Session) -> dict[str, Any] | None:
        """The home's reading of a built-in seat's repo, found by the repo's name (`_seat_repo`) and never by the
        record's checkout path, which on a node is the node's (TD-2936); None where the home holds none."""
        return seams_mod.reading_named(self._repos, self._seat_repo(s))

    def _builtin_hold(self, s: Session, records: list[Session]) -> dict[str, Any] | None:
        """After the cut-over, a built-in seat's hold by §4.9d *When they run* (TD-2065): None where a fill is allowed,
        else its `stop_held` mark, `{at, by, team}` from the last `stopped` of the teams it serves. A tech lead's runs
        while its team is started and on while that team's unattended sessions finish; a repo's seat (the sweeper, the
        prompts seat) while any of the repo's teams is started, the prompts seat also on while a session of one of
        them finishes. A seat is counted as no team's finishing session. A seat whose repo the home reads as unserved
        (`_seat_reading`) is held as though none of the repo's teams were started, and where one it serves is started
        its mark is `{at, by: unserved, team, repo, lack}`, `at` kept while the reading stands (§4.9d *A team whose
        repo is unserved is not started*, TD-2936)."""
        if s.builtin == "prompts" and any(self._is_director(r) for r in records if r is not s):
            return {"at": "", "by": "director", "team": ""}  # a director added to the org answers instead (§4.9d)
        lack = seams_mod.unserved(self._seat_reading(s))
        started = self._started_teams()
        if not lack and self._builtin_runs(s, started):
            return None
        serves = {s.team} if s.team else self._repo_teams(str(s.repo or ""))
        if (s.team or s.builtin == "prompts") and any(
            r.team in serves and r.unattended and is_live(r) and r.seat is None and not r.builtin for r in records
        ):
            return None  # a wound-down team's session finishing: its question is still answered
        if lack and serves & started:  # a started team's seat held by its repo's lack, never said to be stopped
            was = s.stop_held if isinstance(s.stop_held, dict) and s.stop_held.get("by") == "unserved" else {}
            return {
                "at": str(was.get("at") or now_iso()),
                "by": "unserved",
                "team": s.team or "",
                "repo": self._seat_repo(s),
                "lack": list(lack),
            }
        marks = self._host_rec.get("teams") if isinstance(self._host_rec.get("teams"), dict) else {}
        recs = [m for t in serves if isinstance(m := marks.get(t), dict)]
        stops = [st for m in recs if isinstance(st := m.get("stopped"), dict)]
        last = max(stops, key=lambda st: str(st.get("at") or ""), default={})
        return {"at": str(last.get("at") or ""), "by": str(last.get("by") or "other"), "team": s.team or ""}

    @staticmethod
    def _live_teams(records: list[Session]) -> set[str]:
        """The teams with an unattended session live (§4.9 *Starting and stopping*)."""
        return {r.team for r in records if r.team and r.unattended and is_live(r)}

    def _first_seat(self, root: str, records: list[Session], marked: Any) -> Session | None:
        """Among the repo's seats whose mark `marked` takes and whose team is live — supervised,
        unattended, unsuspended — the one whose team comes first in the ledger's `declared_teams`, a
        team it leaves out after, by name (§4.4 *An entry names its team*). After the cut-over a team is
        read by its started mark, not its live sessions, and a repo's seat (no `team`) stands while any of
        the repo's teams is started (§4.9d *When they run*), so a closed built-in record is taken."""
        led = (self._repos.get(root) or {}).get("ledger") or {}
        declared = [str(t).casefold() for t in led.get("declared_teams") or []]
        live = self._live_teams(records)
        started = self._started_teams() if self._first_shape_off else None
        seats = [
            r
            for r in records
            if r.repo == root
            and marked(r.seat or {})
            and (r.team in live if started is None else self._builtin_runs(r, started))
            and r.supervised
            and r.unattended
            and not r.superseded_by
            and not r.suspended
            and self._rules_reach(r)  # after the cut-over a built-in seat's record alone (§4.9e)
        ]

        def order(r: Session) -> tuple[int, int, str]:
            team = str(r.team).casefold()
            return (0, declared.index(team), "") if team in declared else (1, 0, team)

        return min(seats, key=order, default=None)

    def _tag_cause(self, s: Session, records: list[Session]) -> dict[str, Any] | None:
        """A tagging seat's `tag` cause (§4.4 *An entry names its team*, §6 rule 3, TD-730):
        `{at, by: tag, ids}`, `ids` the repo's `needs_team` that no `seat_filled` tag entry covers —
        coverage by set, so {A, B} filled, A tagged and C joined is a due for {C} alone — and only on
        the repo's tagging seat. A tag entry of `seat_filled` is kept while any of its ids is in
        `needs_team`. A repo with no reading yet changes nothing; one the home reads as unserved raises none, so no
        tagging is done for it (§4.9d *A team whose repo is unserved is not started*, TD-2936)."""
        if seams_mod.unserved(self._seat_reading(s)):
            return None
        led = (self._repos.get(s.repo or "") or {}).get("ledger") or {}
        if "needs_team" not in led:
            return s.seat_due if (s.seat_due or {}).get("by") == "tag" else None
        need = [str(i) for i in led.get("needs_team") or []]

        def tag(e: Any) -> bool:
            return isinstance(e, dict) and e.get("by") == "tag"

        kept = [e for e in s.seat_filled if not tag(e) or set(map(str, e.get("ids") or [])) & set(need)]
        if kept != s.seat_filled:
            s.seat_filled = kept
        if self._tagging_seat(str(s.repo or ""), records) is not s:
            return None
        covered = {str(i) for e in kept if tag(e) for i in e.get("ids") or []}
        ids = [i for i in need if i not in covered]
        if not ids:
            return None
        if (s.seat_due or {}).get("by") == "tag" and s.seat_due.get("ids") == ids:
            return s.seat_due
        return {"at": now_iso(), "by": "tag", "ids": ids}

    def _unfillable_word(self, s: Session, now: datetime) -> str | None:
        """Rule 3's refusal of an ended seat for its own ceiling or its profile's gate, written to `unfillable`
        for `seat_able` (§4.9b *A seat that cannot answer is routed around*, TD-1443), or None. A built-in seat whose
        fill picks its login (`_on_set_login`) is not read by its last run's profile: the pick passes over a gated
        login to the next of its set's list (§4.9d *The login a seat starts on*, TD-2068)."""
        ceiling = s.restart_ceiling if isinstance(s.restart_ceiling, dict) else None
        if ceiling:
            why = "fill ceiling" if ceiling.get("why") == "fill" else "restart ceiling"
        elif not self._on_set_login(s) and self._profile_gated(s.profile, now, s.team):
            why = "profile gated"
        else:
            return None
        self.unfillable[s.id] = why
        return why

    async def _fill(self, s: Session, now: datetime, records: list[Session]) -> None:  # noqa: C901 — TD-3734
        """A due seat, ended, is filled — unless its profile is paused, or it or its fellows are at
        the fill ceiling: 25 fills an hour over all seats sharing a controller (the graph, never the
        team badge). The seat whose fill tripped it gets `restart_ceiling` and the Inbox row; its
        fellows are merely refused until the hour rolls. Fills never count toward `RESTART_CEILING`.
        A seat whose ceiling a person's restart cleared (a `{why: person}` entry with no fill after it)
        is filled once past the count; that fill is written and counted as any (§6 rule 2, TD-1422).
        A built-in seat's record (`builtin`) is counted alone, a tech lead's against `TECHLEAD_FILL_CEILING` (§4.9d
        *How each one runs*, TD-2065)."""
        if self._unfillable_word(s, now):
            return
        mine = set(self._ctl(s))
        ceiling = TECHLEAD_FILL_CEILING if s.builtin == "techlead" else FILL_CEILING
        fellows = [
            r
            for r in records
            if r.seat
            and not r.superseded_by
            and not r.scale  # a seat's extras are a group of their own (§6 rule 3 *An extra seat*, TD-1547)
            and (r is s or (not s.builtin and not r.builtin and mine and mine & set(self._ctl(r))))
        ]
        fills = self._fills_in_window(s, records, now)
        if len(fills) >= ceiling and not _person_cleared(s.restarts):
            self.unfillable[s.id] = "fill ceiling"
            tripped = any(
                r is not s
                and isinstance(r.restart_ceiling, dict)
                and r.restart_ceiling.get("why") == "fill"  # a lost brief's ceiling is no fill's (TD-720)
                and _recent(r.restart_ceiling.get("at"), now, FILL_WINDOW)
                for r in fellows
            )
            if not tripped:
                s.restart_ceiling = {"at": now_iso(), "count": len(fills), "why": "fill"}
                # a second trip running holds (TD-1422): no fill it counts predates the newest lapse among the
                # fellows (a fill in the lapse's own second came after it, in the same pass), a lapse no more than
                # two windows old
                lapses = [
                    str(r.fill_lapsed.get("at") or "")
                    for r in fellows
                    if isinstance(r.fill_lapsed, dict) and r.fill_lapsed.get("at")
                ]
                lapse = max(lapses, default="")
                if (
                    lapse
                    and _recent(lapse, now, 2 * FILL_WINDOW + timedelta(microseconds=1))  # two windows, inclusive
                    and all(_parse(str(e.get("at"))) >= _parse(lapse) for e in fills)
                ):
                    s.restart_ceiling["held"] = True
                log.warning(
                    "%s: %d seat fills in %s — the ceiling%s",
                    s.id,
                    len(fills),
                    FILL_WINDOW,
                    "; tripped twice running, it is a person's now" if s.restart_ceiling.get("held") else "",
                )
                self._save(s)
                await self._push_changes()
            return
        # a hand of untagged entries to a tech lead, and the built-in sweeper's fill, are the shared-work home's alone
        # (§4.4c), asked before the fill, once there is a login to fill it on, and never waited for here
        shared = s.builtin == "sweeper" or (s.seat_due or {}).get("by") == "tag"
        on_login = await self._builtin_login(s)
        if on_login is None:
            return  # no login of its set's list can run it now: `unfillable` says why (§4.9d)
        if shared and self._shared_asked(s.id, str(s.repo or "")) is not True:  # type: ignore[attr-defined]
            return
        if await self._start_refused(s, _started_on(on_login), on_login):
            return  # left closed and due, no fill counted: filled once the server is the unit's (§4.1, TD-2514)
        log.info("%s: the seat is due (%s) — filling it", s.id, (s.seat_due or {}).get("by"))
        seat = s.seat or {}
        tagged = bool(seat.get("tags")) and (s.seat_due or {}).get("by") == "tag"
        # a manager on call's cause, a tagging seat's `tag` (TD-730), or a sweep seat's `swept`, which is
        # remembered so it fills once (TD-1090) but says nothing (`filled_for`); a techlead's `asks` fill has none
        cause = s.seat_due if seat.get("trigger") in ("team", "prompt", "swept") or tagged else None
        # a manager on call says why it came (§6 rule 3 *A fill says why it came*, TD-410): its first
        # act is the reading `seat_due` names, read back from the record, never `ao status` first
        said = filled_for(cause)
        if said and _director(s):
            said = f"{said}\n{await self._director_reads(s, cause or {})}"
        if cause and any(e.id == cause.get("ask") and e.handed_entry for e in s.inbox):
            cause = None  # an entry the person handed it fills the seat while it owes, as any seat's (TD-218)
        # the watch fill stamps what it watches at the fill, never the digest its due was first set on: a due that
        # waited (the seat running, held, paused) would leave the next interval due with nothing changed since this
        # fill (§4.9b *Woken by the home*, review of #5164)
        seen_now = self._watch_digest(s) if cause and cause.get("by") == "watch" and "seen" in cause else None
        # the person's file as this fill reads it, for Accept: taken before the launch, so an edit saved while the
        # session starts is refused at Accept rather than written over (§4.9b, review of #5163)
        prefs_base = None
        if cause and cause.get("by") == "groom":
            prefs_base = prefs_groom.digest(((s.seat or {}).get("prefs") or {}).get("own"))
        await self._replay(
            s, "fill", mark={"for": "seat_due"} if said else None, closing=said, keep_mail=True, **on_login
        )
        new = self.sessions.get(s.id) if s.host == self.host else self.remote.get(s.host, {}).get(s.id)
        if cause and new is not None and new is not s:
            # the fill was made: the cause is remembered on the record that took the seat
            new.seat_filled = [*s.seat_filled, {**{k: v for k, v in cause.items() if k != "at"}, "at": now_iso()}]
            if cause.get("by") == "watch" and "seen" in cause:
                # the watch fill's digest, and the one before it, which a depth-refused send puts back (TD-1934)
                was = (s.watch_seen or {}).get("digest") if isinstance(s.watch_seen, dict) else None
                new.watch_seen = {"at": now_iso(), "digest": seen_now, "was": was}
            self._save(new)
            if cause.get("by") == "groom":
                # kept at the home, so a fill that proposed nothing comes again (§6 rule 3 `groom`, review of #5163)
                prefs_groom.filled(cause, prefs_base)

    async def _director_reads(self, s: Session, cause: dict[str, Any]) -> str:
        """The director's second closing line (§4.9b *Its first read*, *A level the person sets*, TD-662): the level in
        force for the cause's repo — the asker's of a question passed up, the member's of a prompt — and, where it has
        one, the absolute paths of that repo's `.shiftlead/preferences.md` and the asking team's primer in the home's
        checkout of it: *[shiftlead] at <level> for <repo>; its preferences: <path>; its primer: <path>*. With no repo,
        *at <level>* alone (the org's). Under it, the levels line for every other item the same run reads, from any
        repo: *[shiftlead] levels: the org at <level>; <repo> at <level>; …*, each repo with an override named."""
        graph = self._graph()
        names = queue_mod.repo_roots(self._repos)
        repo: str | None = None
        team: str | None = None
        if cause.get("by") == "asks":
            asked = next((e for e in s.inbox if e.id == cause.get("ask")), None)
            if asked is not None:
                repo, team = asked.repo, asked.team
                if not repo:
                    repo = await self._record_repo(graph.get(str(asked.from_)))
        elif (member := graph.get(str(cause.get("member") or ""))) is not None:
            # the member's repo as its mail is stamped — the registry's name for its repo, else its directory's
            # (`_record_repo`, TD-1467, TD-1509) — the name the card keeps its override under
            team = member.team
            repo = await self._record_repo(member)
        doc = settings_mod.load()
        level = settings_mod.level(doc, repo)
        held = settings_mod.director(doc)
        levels = "; ".join(
            [f"the org at {held['level']}", *(f"{r} at {lv}" for r, lv in sorted(held["repos"].items()))]
        )
        if not repo:
            return f"[shiftlead] at {level}\n[shiftlead] levels: {levels}"
        root = names.get(repo)
        line = f"[shiftlead] at {level} for {repo}"
        if root:
            line += f"; its preferences: {Path(root) / '.shiftlead' / 'preferences.md'}"
            primer = self._team_primer(team) if team else None
            if primer:
                line += f"; its primer: {Path(root) / primer}"
        return f"{line}\n[shiftlead] levels: {levels}"

    def _team_primer(self, team: str) -> str | None:
        """The asking team's primer (§4.9b `context:`), as its members' launch records were filled with it: the
        `{context}` slot's path, relative to the team's checkout; None where no record of the team on this host
        carries one."""
        for r in self.sessions.values():
            if r.team != team:
                continue
            try:
                launch = self._read_launch(self._address(r))
            except Exception:  # noqa: BLE001 — an unreadable launch record names no primer
                continue
            slots = (launch.get("prompt_from") or {}).get("slots") if isinstance(launch, dict) else None
            ctx = ((slots or {}).get("{context}") or {}).get("text") if isinstance(slots, dict) else None
            if isinstance(ctx, str) and ctx.strip() and ctx.strip() != "none":
                return ctx.strip()
        return None

    def _on_set_login(self, s: Session) -> bool:
        """Whether a fill of `s` picks its login from a list (`_builtin_login`): after the cut-over, a built-in seat's
        record or the director's, on the home's own host or on a node (where the node's own launch picks)."""
        return bool(self._first_shape_off and (BUILTIN_SEAT_KEYS.get(str(s.builtin or "")) or _director(s)))

    async def _node_seat_list(self, s: Session, sent: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
        """A built-in seat's or the director's fill on a node (§4.9d *Where a seat's session launches*, §4.9e *A team
        on a node*, TD-2068): the `create` arguments that send the list as names and the seat's model with no login,
        so the node's own launch takes its first usable login offering the model. None, `unfillable` *cannot run*,
        where the list is empty, the record names no model, the node's report offers the model on no login of a set's
        list (TD-2769; with none held the node's own refusal is the check), or the home holds the seat's model back on
        that node after the node's *no login offers* (`teamstore.NODE_HOLDS`, with its back-off, TD-2582; the set's
        mark, `builtins_node_cannot`, is the page's alone). A replay's check passes `sent`, its launch record, whose
        list and model are what it sends."""
        if _director(s):
            order, held, where, marked = list(s.login_list or ()), str(s.seat_model or ""), "the director's list", None
        else:
            name, key = self._seat_set(s)
            entry = builtinstore.sets(settings_mod.load())[name]
            order, held, where = list(entry["logins"]), builtinstore.model(entry, key), f"built-in set {name}"
            if sent is not None:
                order, held = [str(x) for x in sent.get("login_list") or ()], str(sent.get("seat_model") or "")
            marked = teamstore.NODE_HOLDS.held(teamstore.seat_owner(name, key), str(s.host), held) if held else None
        if marked is None and not _director(s) and order and held:
            marked = await self._node_offers_none(str(s.host), order, held)
        if marked or not order or not held:
            self.unfillable[s.id] = "cannot run"
            why = marked or ("its list is empty" if not order else "its record names no model")
            log.info("%s: not filled on %s — cannot run in %s: %s", s.id, s.host, where, why)
            return None
        # `login` None: a login a launch record kept from an earlier launch is never sent with the list
        return {"profile": "", "login": None, "seat_model": held, "login_list": order}

    async def _node_offers_none(self, host: str, order: list[str], model: str) -> str | None:
        """The words where node `host`'s report, as the home holds it, offers `model` on no login of `order`; None where
        one does, where a usable one's models were not read, and with no report held (§4.9d, TD-2769). The gauges and
        the gate are read only where no login offers it, so an ordinary fill reads the report alone."""
        read = (self._node_tools.get(host) or {}).get("read")
        if not read:
            return None
        rows = teamstore.login_rows(read, {})
        if any(teamstore.offers(rows.get(lk) or {}, model) for lk in order):
            return None
        got = await self._host_logins(host, settings_mod.load())
        none = got.held and got.pick(order, model)["state"] == "none"
        return f"no login in its list offers {model} on {host}" if none else None

    def _seat_set(self, s: Session) -> tuple[str, str]:
        """The built-in set a seat's record fills from, by its repo, and its seat key."""
        root = str(s.repo or "")
        repo = str((self._repos.get(root) or {}).get("name") or Path(root).name)
        return builtinstore.repo_set(settings_mod.load(), repo), BUILTIN_SEAT_KEYS[str(s.builtin)]

    async def _node_list_took(self, s: Session, params: Mapping[str, Any]) -> None:
        """A node took a built-in seat's fill or replay sent as a list: the hold on the seat's model there ends, and
        so does the set's mark naming that model (TD-2582). A mark not removed is logged; the fill stands."""
        if s.host == self.host or not self._on_set_login(s) or _director(s):
            return
        if params.get("login") or not params.get("login_list") or not params.get("seat_model"):
            return
        name, key = self._seat_set(s)
        model = str(params["seat_model"])
        if teamstore.NODE_HOLDS.clear(teamstore.seat_owner(name, key), str(s.host), model):
            log.info("%s: %s took it on %s, so the model is no longer held back", s.id, s.host, model)
        try:
            await self.rpc_builtins_node_cannot(set=name, seat=key, host=s.host, model=model, clear=True)
        except (RpcError, OSError) as err:
            log.warning("%s: the set's mark for %s was not removed: %s", s.id, s.host, err)

    async def _node_list_refused(self, s: Session, params: Mapping[str, Any], e: Exception) -> bool:
        """Whether a node refused a built-in seat's or the director's fill, or its lost-brief replay, for its
        list (§4.9d *How each one runs*, §4.9e *A team on a node*, TD-2068): before anything is made, as *no login
        usable* (a wait) or *no login offers <model>* (*cannot run*, and for a set's seat the model held back on that
        node with a back-off, `teamstore.NODE_HOLDS`, TD-2582, and the page's mark that the set cannot run it there).
        Such a refusal is no fill and no restart: the seat is unfillable with the node's words, and nothing is
        counted. Any other failure is not one, and the caller counts it as before; so is any
        refusal of a record that is no built-in seat's or the director's."""
        if s.host == self.host or not self._on_set_login(s) or params.get("login") or not params.get("login_list"):
            return False
        words = str(e)
        if teamstore.NO_LOGIN_USABLE in words:
            self.unfillable[s.id] = "no login usable"
        elif teamstore.NO_LOGIN_OFFERS in words:
            self.unfillable[s.id] = "cannot run"
            if not _director(s):  # the director has no set to mark
                name, key = self._seat_set(s)
                model = str(params.get("seat_model") or "")
                if model:
                    words = f"no login in its list offers {model} on {s.host}"
                    teamstore.NODE_HOLDS.refuse(teamstore.seat_owner(name, key), str(s.host), model, words)
                try:
                    await self.rpc_builtins_node_cannot(
                        set=name,
                        seat=key,
                        host=s.host,
                        model=model,
                        logins=list(params["login_list"]),
                    )
                except (RpcError, OSError) as err:  # unmarked, the next fill is refused as this one was
                    log.warning("%s: the set's mark for %s was not written: %s", s.id, s.host, err)
        else:
            return False
        log.info("%s: not filled — its node refused the list: %s", s.id, words)
        return True

    async def _builtin_login(self, s: Session, shared: bool = False) -> dict[str, Any] | None:
        """The `create` arguments that put a built-in seat's fill on its login (§4.9d *The login a seat starts on*,
        §4.9e *The launch on a login*, TD-2068): `{}` for a fill as before — before the cut-over, or a record that is no
        built-in seat's; on a node the list as names (`_node_seat_list`) — else the first usable login of the
        list of the set its repo uses that offers the seat's model, with that model and the list, by
        `builtinstore.seat`, no team's reserve added. None where nothing is to be filled now, `unfillable` saying why:
        *no login usable* (the usage gate holds it) or *cannot run* (no login of the list offers the model). The
        director's fill picks from its own record's `seat_model` and `login_list`, which the stage pass writes from
        `org.yml`'s `director:` (this code, `sessionorc`, reads no `org.yml`), passing over a login that leaves its
        prompts on (§4.9d). `shared` takes the pass's one reading of the tools and the gate, which is the same for every
        seat of it: a fill never does, and reads afresh (TD-2507). The tools read is a pick's (`_tools_fresh`, §4.2b *A
        launch's pick reads the logins*, TD-2734): the logins read again where the kept read is over a minute old."""
        if not self._on_set_login(s):
            return {}
        if s.host and s.host != self.host:
            return await self._node_seat_list(s)
        doc = settings_mod.load()
        if not shared or self._login_read is None:
            got = await self._tools_fresh(), await self.rpc_gate()  # a pick's read (§4.2b, TD-2734)
            if shared:
                self._login_read = got
        else:
            got = self._login_read
        read, gate = got
        now = datetime.now(UTC)
        rows = teamstore.login_rows(read, self._projected(gate["accounts"], doc, now), 0, now)
        if _director(s):
            order, held, where = list(s.login_list or ()), str(s.seat_model or ""), "the director's list"
            pick = (
                teamstore.pick(order, held, rows, unasked=True)
                if order and held
                else {"login": None, "state": "none", "why": "its record names no model or no logins"}
            )
        else:
            root = str(s.repo or "")
            repo = str((self._repos.get(root) or {}).get("name") or Path(root).name)
            got = builtinstore.seat(doc, repo, BUILTIN_SEAT_KEYS[str(s.builtin)], rows)
            order, held, where = (
                list(builtinstore.sets(doc)[got["set"]]["logins"]),
                got["model"],
                f"built-in set {got['set']}",
            )
            pick = got["now"]
        if pick["state"] != "usable" or not pick.get("login"):
            why = "no login usable" if pick["state"] == "waits" else "cannot run"
            self.unfillable[s.id] = why
            log.info("%s: not filled — %s in %s: %s", s.id, why, where, pick.get("why"))
            return None
        login = str(pick["login"])
        return {
            "login": login,
            "adapter": logins.split(login)[0],
            "profile": "",
            "seat_model": held,
            "login_list": order,
        }

    def _seat_prs(self, s: Session, records: list[Session]) -> list[str]:
        """What of its own an idle seat may be waiting on (§6 rule 3, TD-366): an open PR on the branch
        it has checked out, as the repo reading has it; a claim on its record carrying a PR not read
        merged or closed; and a claim derived from that branch whose PR no reading has yet — what a
        seat that opened its PR a minute ago holds. A PR it handed to a reader (an `ask` carrying it,
        still open in any record's inbox) is the reader's, and nothing it waits on."""
        branch = str((s.git or {}).get("branch") or "")
        found: list[str] = []
        opened = ((self._repos.get(s.repo or "") or {}).get("prs") or {}).get("open") or []
        for p in opened:
            if branch and isinstance(p, dict) and p.get("branch") == branch and isinstance(p.get("number"), int):
                found.append(f"#{p['number']}")
        for e in s.progress:
            if e.status != "claimed" or e.why == PR_CLOSED:
                continue
            number = e.pr or e.review_pr
            if number:
                found.append(f"#{number}")
            elif e.source == "derived" and branch and e.branch == branch:
                found.append(branch)
        handed: set[str] = set()
        for r in records:
            for a in (r.prs_waiting(home=self.host) or {}).get("asks", []):
                sid, host = naming.split_address(str(a.get("from") or ""))
                if (sid, host or self.host) == (s.id, s.host or self.host):
                    handed.add(f"#{a['pr']}")
        return sorted({w for w in found if w not in handed})

    def _seat_has_run(self, s: Session, now: datetime) -> bool:
        """A seat to close (§6 rule 3): hook-confirmed idle for `SEAT_IDLE_GRACE` — counted from the later
        of `since` and `subagent_at`, with no live subagent (TD-734: a seat that ended its turn on a
        reviewer subagent is working) — with its git known and nothing uncommitted or unpushed — a seat
        that left work is the board's, as today; a seat whose git is not known is not closed (TD-3431)."""
        idle = agent_common.idle_from(s)  # from the later of `since`, `subagent_at` and `shells_at` (TD-734, TD-766)
        return bool(
            s.state == "idle"
            and s.told
            and idle is not None
            and now - idle >= (SEAT_ASK_LINGER if (s.seat or {}).get("trigger") == "asks" else SEAT_IDLE_GRACE)
            and not agent_common.on_its_own(s, now)
            and clean_and_pushed(s.git)
            and not s.pending
        )

    def _turned_unserved(self, root: str, old: Any, new: dict[str, Any]) -> None:
        """A served repo that turns unserved (§5 *The seams*, TD-1011): the person gets one `system` note
        for each team running there, naming the first lack — the reading before said `ok`, so a repo read
        unserved from the first is told nothing, and the next turn is told once more. A started switched team of the
        repo (the home's started mark, live sessions or none) is named too, its text ending *starts no work until it
        is cured* (§4.9d *A team whose repo is unserved is not started*, TD-2936)."""
        was = ((old or {}).get("seams") or {}).get("serve") if isinstance(old, dict) else None
        lacks = seams_mod.unserved(new)
        if not (lacks and isinstance(was, dict) and was.get("ok") is True):
            return
        live = {s.team for s in self._graph().values() if s.team and s.repo == root and s.state not in work_mod.DEAD}
        started = self._repo_teams(root) & self._started_teams()
        for team in sorted(live | started):
            tail = "starts no work" if team in started else "has no lane"
            text = f"{Path(root).name} is {lacks[0]} — team {team} {tail} until it is cured"
            log.info("%s", text)
            self._system_note(PERSON, text, fold=f"unserved:{Path(root).name}:{team}")

    async def _refresh_repos(self) -> None:  # noqa: C901 — TD-3733
        """The repo facts (design §4.4 *Repo facts*, TD-176): for every checkout the repos registry
        lists, the PRs and the ledger with its history every `REPOS_EVERY`, and the ledger alone on
        any tick its file's mtime moved, and the board on its own clock, `BOARD_EVERY` (§4.4 *The
        boards*, TD-615). The PRs are read once per remote, so two checkouts of one
        repo are one `gh` read. A read that failed keeps the last reading with `error` and
        `failed_at` beside it — an outage is never zero PRs. A changed reading is saved and pushed
        as a `repos` event; a checkout the registry no longer lists is dropped with `repo: null`."""
        try:
            due = time.monotonic() - self._repos_read_at >= REPOS_EVERY or self._repos_fresh
            if due:  # cleared before the read: a `pr_wait --fresh` asked while it runs gets the next pass (TD-940)
                self._repos_fresh = False
            boards = due or time.monotonic() - self._boards_read_at >= BOARD_EVERY
            roots = hosts.local_host().repos()
            # the stamp taken before the pass's fetch: a fetch that moves origin costs one more read next tick
            mtimes, branches = await asyncio.to_thread(
                stall.threaded("repos", self._ledger_mtimes), roots, dict(self._ledger_branch)
            )
            self._ledger_branch.update(branches)
            ledgers = {r for r in roots if due or mtimes.get(r) != self._ledger_mtime.get(r) or r not in self._repos}
            todo = [r for r in roots if boards or r in ledgers]
            gone = [r for r in self._repos if r not in roots]
            if not (todo or gone):
                return
            prev = {r: self._repos.get(r) or {} for r in todo}
            began = time.monotonic()
            # a checkout read for the first time gets the whole reading at once, not in five minutes
            full = {r for r in todo if due or r not in self._repos}
            live = self._live_commits() if self._promotes_read else None  # None: unknown (TD-516)
            read, keys = self._read_repos, self._held_keys(roots)
            emit = self._witness_precheck_soon
            got = {}
            # the archive's entries each ledger read gave (`_archived`), and the branch names a fetch found moved
            side: dict[str, Any] = {"archived": {}, "branches": dict(self._ledger_branch), "moved": set()}
            closed: list[tuple[str, dict[str, Any]]] = []  # the hand-overs whose PR the pass reads closed (TD-3150)
            side["stamp"] = self._outside_stamp(closed)
            side["ledgers"] = ledgerreader.READER(self.build, roots)  # begins no child until a ledger is asked
            if todo:
                read = stall.threaded("repos", read)
                got = await asyncio.to_thread(read, todo, prev, full, roots, live, ledgers, boards, keys, emit, side)
            self._drop_handed(closed)
            for r in side["moved"]:
                self._ledger_branch.pop(r, None)
            if due:
                self._repos_read_at = time.monotonic()  # after the read: a read that raised is retried next tick
            if boards:
                self._boards_read_at = time.monotonic()
            for root in todo:
                self._ledger_mtime[root] = mtimes.get(root)
            for r, v in got.items():
                # the red PRs' orders and memory are the tick's (`_red_prs`), never the read's: carried
                if (po := (self._repos.get(r) or {}).get("pr_orders")) is not None:
                    v.setdefault("pr_orders", po)
                # and the sync pass's outcomes are the pass's (§6 *Sync*, TD-685)
                if (so := (self._repos.get(r) or {}).get("sync")) is not None:
                    v.setdefault("sync", so)
                # and the lifts PRs' entries are the sweep's and the lifts pass's (§4.4, TD-3632)
                if (lf := (self._repos.get(r) or {}).get("lifts")) is not None:
                    v.setdefault("lifts", lf)
                if (hs := (self._repos.get(r) or {}).get("host_log_stuck")) is not None:
                    v.setdefault("host_log_stuck", hs)
                # and the numbers PR's entry is the numbers pass's (§4.4b, TD-3600)
                if (nm := (self._repos.get(r) or {}).get("numbers")) is not None:
                    v.setdefault("numbers", nm)
                # and what the homes' step stamps of the other homes (§4.4c, TD-3958)
                if (hm := (self._repos.get(r) or {}).get("homes")) is not None:
                    v.setdefault("homes", hm)
                # a write-back re-read this board and ledger while the pass ran: its reading is the newer
                # (`_reread_board`), and the archive it read with stands too (TD-1471)
                if self._boards_pressed.get(r, float("-inf")) >= began and r in self._repos:
                    keep = ("boards", "work_orders", "ledger", "completed")
                    v.update({k: self._repos[r][k] for k in keep if k in self._repos[r]})
                elif (arch := side["archived"].get(r)) is not None:
                    self._archived[r] = arch  # installed with the reading it was read with
            for r, v in got.items():  # joined before the compare and the store: no reader sees a routed line unjoined
                v["work_orders"] = self._joined(r, v.get("work_orders"), v.get("ledger"))
            for r, v in got.items():  # marked before the compare: an unchanged mark changes nothing (TD-1573)
                self._mark_lanes(r, v)
            changed = {r: v for r, v in got.items() if v != self._repos.get(r)}
            for r, v in changed.items():
                self._turned_unserved(r, self._repos.get(r), v)
            if gone and not self._first_shape_off:  # nothing writes `no_lane_noted.json` after the cut-over
                self._drop_no_lane_roots(gone)
            for r in gone:
                self._repos.pop(r, None)
                self._kept.drop(r)
                self._ledger_mtime.pop(r, None)
                self._archived.pop(r, None)
                self._ledger_branch.pop(r, None)
            self._repos.update(changed)
            named = entryid.named_repos()
            entryid.learn(changed)
            if entryid.named_repos() != named:
                await self._push_repo_ids()  # type: ignore[attr-defined]
            for (
                r
            ) in changed:  # in the pass that first reads a number's entry (§4.4 *A number the ledger does not hold*)
                self._respell_claims(r)
            if changed or gone:
                self.repos_store.save(self._repos)
                await self._queue_before_repos()
            for r in changed:
                await self._broadcast({"event": "repos", "root": r, "repo": self._repo_view(r)})
            for r in gone:
                await self._broadcast({"event": "repos", "root": r, "repo": None})
            if due:  # one reading of the PRs, a step of the *CI not starting* spells (§4.4 *Its spell*, TD-687)
                await self._ci_spells_step()
        except Exception:  # noqa: BLE001 — a detached task: log it, and the next tick tries again
            log.exception("reading the repo facts failed")

    async def _queue_before_repos(self) -> None:
        """A move is told once its Queue is derived (§4.4 *What a build costs*, TD-3580): the pass, run by the repos'
        reading before its `repos` events, so a build the first of them asks for reads a Queue that is not behind.
        The tick then finds it not due. A pass that raises or is held back delays no event."""
        if self.mode != "home":
            return
        try:
            await self._queue_pass(datetime.now(UTC))
        except Exception:  # noqa: BLE001 — the `repos` events go out either way
            log.exception("the Queue's pass before the repos events failed")

    def _mark_taken(self, root: str, reading: dict[str, Any]) -> None:
        """The `taken` mark on a repo reading's entries (design §4.4 *Work already begun is counted apart*): the stage
        pass's answer for the repo (`_taken`), and on an entry it does not name a live session's claim
        (`_live_claims`), worked out from the records as they stand. Until the first answer since the home's start the
        `stage` and `pr` marks of the stored reading are carried. A repo no switched team names has none, and before the
        cut-over no pass runs, so nothing is marked. An entry another home holds is marked from the homes' step
        (`_homes_marks`)."""
        led = reading.get("ledger")
        if not isinstance(led, dict) or not isinstance(led.get("entries"), list):
            return
        name = PurePath(root).name
        taken: dict[str, dict[str, Any]] = {}
        ids = {str(e.get("id")) for e in led["entries"] if isinstance(e, dict)}
        listed = entryid.prefixes_of(name)

        def entry_of(ref: str) -> str:  # by number: claimed before the merge
            return next((i for i in ids if entryid.same(i, ref, listed)), ref)

        if self._first_shape_off and name in self._switched_repos():
            if (answer := self._taken.get(name)) is None:
                was = ((self._repos.get(root) or {}).get("ledger") or {}).get("entries") or []
                answer = {
                    str(e.get("id")): e["taken"]
                    for e in was
                    if isinstance(e, dict) and (e.get("taken") or {}).get("by") in ("stage", "pr")
                }
            for o, ref, _at in self._live_claims(repo=str(reading.get("name") or name)):
                if (tid := entry_of(ref)) in ids:
                    taken.setdefault(tid, {"by": "claim", "session": o.id, "why": f"claimed by {o.name or o.id}"})
            taken.update(answer)
        if self._first_shape_off:
            # another home's, over the pass's own mark and with no team of this home's on the repo too: there is no
            # session of its to name here (§4.4c *On the pages*)
            for ref, mark in (self.__dict__.get("_homes_marks", {}).get(name) or {}).items():
                taken[entry_of(ref)] = mark
        reading["ledger"] = ledger_mod.mark_taken(led, taken, self._claims_refused.get(name))

    def _switched_repos(self) -> set[str]:
        """The repos some switched team names (§4.4 *What the stage passes tell it*): the stage pass's last reading of
        `settings.yml`, read here before its first."""
        teams = self.__dict__.get("_stage_teams")
        if teams is None:
            try:
                teams = switched_teams(settings_mod.load())
            except Exception:  # noqa: BLE001 — a settings file that cannot be read names no repo until it can
                log.exception("reading the switched teams failed")
                return set()
        return set(teams.values())

    async def _retake(self, root: str) -> None:
        """A stored reading's marks worked out again (design §4.4 *Work already begun is counted apart*): where they
        differ from those it carries, it is marked again, saved and pushed as a `repos` event."""
        cur = self._repos.get(root)
        if cur is None or not isinstance(cur.get("ledger"), dict):
            return
        marked = dict(cur)
        self._mark_lanes(root, marked)
        if marked["ledger"] == cur["ledger"]:
            return
        self._repos[root] = marked
        self.repos_store.save(self._repos)
        await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})

    def _repo_lanes(self, root: str) -> list[tuple[list[str], str]]:
        """The repo's lanes (design §4.4 *An entry no lane takes is marked*): `(lane words, team)` of every record
        the home holds whose `repo` resolves to the checkout and that carries a lane — live or ended, never one
        superseded, a teamless one with team '' — the records `shiftlead.teamrun.in_repo` selects, written here
        since `sessionorc` never imports `shiftlead`."""
        return [(list(s.lane), str(s.team or "")) for s in self._repo_records(root) if s.lane]

    def _repo_records(self, root: str | Path) -> list[Session]:
        """The records of a repo as `shiftlead.teamrun.in_repo` selects them: `repo` resolving to the checkout,
        live or ended, never one superseded."""
        here = Path(root).resolve()
        out: list[Session] = []
        for s in self._graph().values():
            if not s.repo or s.superseded_by:
                continue
            try:
                if Path(s.repo).resolve() == here:
                    out.append(s)
            except (OSError, ValueError):
                continue
        return out

    def _merge_records(self, root: str | Path) -> list[Session]:
        """The records the director's merge reads for a repo (§4.4 *The director's ready fields*, TD-3130):
        `_repo_records`, and a record with no `repo` on the home's own host whose `dir` is in the checkout, matched
        as the mail stamp matches it (`queue.record_repo`, `witness.repo_named`) against the checkouts the home reads,
        so a checkout registered inside another keeps its own — a session started in a main checkout, or with `-d`
        on a directory, has no `repo`. A record with no agent is neither author nor holder: a shell opened in a
        worker's or an author's worktree shares its branch, and that branch is the agent's (§4.3 *A record with no
        agent*)."""
        here = Path(root).resolve()
        roots = [*self._repos, str(root)]
        out = [s for s in self._repo_records(root) if adapters.has_agent(s.adapter)]
        for s in self._graph().values():
            if s.repo or s.superseded_by or (s.host and s.host != self.host) or not adapters.has_agent(s.adapter):
                continue
            got = witness.repo_named(s.dir, roots)
            try:
                if got is not None and Path(got[0]).resolve() == here:
                    out.append(s)
            except (OSError, ValueError):
                continue
        return out

    @staticmethod
    def _drop_no_lane_roots(gone: list[str]) -> None:
        """A checkout the registry drops loses its key in `no_lane_noted.json` (§4.4 *The note to the taker*)."""
        try:
            store = no_lane_mod.load()
            if any([no_lane_mod.drop_root(store, str(Path(r).resolve())) for r in gone]):
                no_lane_mod.save(store)
        except OSError as e:
            log.warning("the no-lane clocks could not be kept: %s", e)

    def _mark_lanes(self, root: str, reading: dict[str, Any]) -> None:
        """The marks on a repo reading about to be compared and stored: the work already begun (`_mark_taken`), then
        the no-lane mark (design §4.4 *An entry no lane takes is marked*, TD-1573): its `ledger` replaced by
        `ledger.mark_no_lane`'s copy, from the records as they stand;
        an unserved repo marks nothing, and a reading with `error` is left as it is. After the cut-over (§4.9e,
        TD-1573's re-read, TD-2604) no lane is passed, so nothing is marked, and no note is sent: the copy, the drop
        and the rebuild alone."""
        self._mark_taken(root, reading)
        self._mark_explained(root, reading)
        led = reading.get("ledger")
        if isinstance(led, dict) and self._first_shape_off:
            reading["ledger"] = ledger_mod.mark_no_lane(led, [])
        elif isinstance(led, dict):
            records = [] if seams_mod.unserved(reading) else self._repo_records(root)
            lanes = [(list(s.lane), str(s.team or "")) for s in records if s.lane]
            reading["ledger"] = marked = ledger_mod.mark_no_lane(led, lanes)
            if not marked.get("error") and isinstance(marked.get("entries"), list):
                try:
                    self._note_no_lane(
                        root, str(reading.get("remote") or ""), marked["entries"], records if lanes else []
                    )
                except Exception:  # noqa: BLE001 — a note never stops a reading from being stored
                    log.exception("the no-lane note of %s failed", root)

    def _mark_explained(self, root: str, reading: dict[str, Any]) -> None:
        """The `explained` mark on a repo reading's entries (§4.9i *The card*, TD-4168): `{words, pr}`, `words` None
        while a session has the question, from the stage pass's answer for the repo (`_explained`), and only where
        the record's digest is the entry's present question. Until the first answer since the home's start the stored
        reading's marks are carried, the same test on them."""
        led = reading.get("ledger")
        if not isinstance(led, dict) or not isinstance(led.get("entries"), list):
            return
        if (answer := self._explained.get(PurePath(root).name)) is None:
            was = ((self._repos.get(root) or {}).get("ledger") or {}).get("entries") or []
            answer = {
                str(e.get("id")): {**e["explained"], "question": e.get("question_digest")}
                for e in was
                if isinstance(e, dict) and e.get("explained")
            }
        out = []
        for e in led["entries"]:
            if not isinstance(e, dict):
                out.append(e)
                continue
            got = answer.get(str(e.get("id")))
            new = {k: v for k, v in e.items() if k != "explained"}
            if got and e.get("question_digest") and got.get("question") == e["question_digest"]:
                new["explained"] = {"words": got.get("words"), "pr": got.get("pr")}
            out.append(new)
        reading["ledger"] = {**led, "entries": out}

    def _note_no_lane(self, root: str | Path, remote: str, entries: list[Any], records: list[Session]) -> None:
        """The note to the taker (design §4.4 *An entry no lane takes is marked*, *The note to the taker*,
        TD-1686): `no_lane_noted.json`'s pass over the checkout's marked entries, and an uncharged `system` note to
        the record each due id was given to (`ids.json`'s `given`), where its `by` resolves to a record the home
        holds — ended or not, never the person. `records` are the repo's (`_repo_records`), none where no lane of
        it was read. A store that cannot be kept is logged and sends nothing."""
        here = Path(root).resolve()
        key = settle_key(str(root), remote)
        claimed = {
            tid
            for s in records
            if not is_ended(s)
            for p in s.progress or []
            if p.status == "claimed" and (tid := no_lane_mod.norm(p.ref))
        }
        try:
            store = no_lane_mod.load()
            before = json.dumps(store, sort_keys=True)
            due = no_lane_mod.step(store, key, str(here), entries, bool(records), claimed, datetime.now(UTC))
            if json.dumps(store, sort_keys=True) != before:
                no_lane_mod.save(store)
        except OSError as e:
            log.warning("the no-lane clocks of %s could not be kept: %s", root, e)
            return
        if not due:
            return
        given = given_of(key)
        by_address = {self._address(s): s for s in self._graph().values()}
        for e in due:
            tid = no_lane_mod.norm(e.get("id")) or str(e.get("id"))
            by = no_lane_mod.taker(given, tid)
            rec = by_address.get(by) if by and by != PERSON else None
            if rec is None:
                log.info("%s: no lane takes it, and its taker %s is no record the home holds", tid, by or "unknown")
                continue
            why = str((e.get("no_lane") or {}).get("why") or "")
            text = no_lane_mod.note_text(str(e.get("id")), here.name, why, bool(e.get("waiting")))
            self._system_note(self._address(rec), text, wake="uncharged", team=rec.team)
            log.info("%s: told %s no lane takes it", tid, rec.id)

    async def _red_prs(self, now: datetime) -> None:
        """Design §4.4 *A red PR nobody holds is a work order* (TD-613): on every tick at the home, each
        repo's open PRs that have read red or conflicting for `ORPHAN_AFTER` are read against the live
        records of that repo — an unheld one is a `pr:<n>` order under the reading's `pr_orders`, an
        idle holder is told once per red spell (a `system` note, outside the wake budget), and `after`
        that, still idle, no longer holds it. A sync PR is an order from the first reading that sees
        it, first in the list (§4.4 *A sync PR is the team's at once*, TD-684), and so is a PR the gate sweep
        opened, a lift at its entry's priority (§4.4 *A PR the gate sweep opens is the team's at once*, TD-1450,
        TD-1854); its numbers the test passes, holders aside, are `gate`, and in an unserved repo its orders alone
        are kept, under `person` and never `orders` (the person's, §5 *The seams*). It
        keeps the first ask of each open PR the mail holds, `asked`, and lists the held PRs nobody
        asked, `unasked` (§4.4 *A held PR nobody asked is marked, never ordered*, TD-789), and each open
        PR's reads, `reads`, recomputed from the mail every pass (§4.4 *The PR's reads*, TD-704). A filing PR
        open `FILING_AFTER` that `workorders.is_filing_order` passes is an order the same way, after the rest, and
        the numbers it passes, holders aside, are `filing`, which the pages list (§4.4 *A filing PR nobody holds is
        a work order*, TD-1811); an unserved repo has none. A change is saved and pushed as a `repos` event."""
        graph = self._graph()
        records = [r for r in graph.values() if r.repo]
        found = held_mod.asks(graph, self.person_inbox, self._repos)
        fresh = held_mod.reads(graph, self.person_inbox, self._repos)  # the PR's reads (§4.4, TD-704)
        held_ids = held_mod.ask_ids(graph, self.person_inbox)
        sync_on, at = self._sync_on(), datetime.now(UTC)
        keys = self._held_keys(list(self._repos))  # the held key the read pass reads at (§4.4, TD-1811)
        for root, r in list(self._repos.items()):
            try:
                prs = (r.get("prs") or {}).get("open") or []
                # a sync PR the home holds is no order; one it judged takes its `why` (§6 *Sync*, TD-685)
                prs = sync_mod.mark(
                    prs, r.get("sync") or {}, self._sync_covers(root, sync_on.get(Path(root).name, True), at)
                )
                prs = workorders.mark_lifts(prs, r.get("lifts") or {})  # why a lifts PR is still open (TD-3632)
                old = r.get("pr_orders") or {}
                mine = [x for x in records if x.repo == root]
                key, pr_reads = keys.get(root) or [], fresh.get(root) or {}
                unserved = seams_mod.unserved(r)
                # a filing PR past `FILING_AFTER` is an order too, never in an unserved repo (§4.4, TD-1811)
                filing_after = None if unserved else FILING_AFTER
                # a lift order's priority is its entry's (§4.4 *A PR the gate sweep opens*, TD-1450)
                entries = (r.get("ledger") or {}).get("entries") or []
                prio = {e["id"]: e.get("priority") or "" for e in entries if isinstance(e, dict) and e.get("id")}
                told_was = old.get("told") or {}
                dirname = PurePath(root).name
                # what another home's live session holds is no order here (§4.4c *A claim no team made*)
                theirs = functools.partial(self._homes_elsewhere(dirname).holds_pr, repo=dirname)  # type: ignore[attr-defined]
                person: list[dict[str, Any]] = []
                if unserved:  # no order in an unserved repo but the gate sweep's, the person's (§5, TD-1011, TD-1854)
                    got, got_told, got_notes = workorders.red_prs(
                        prs, mine, now, told_was, ORPHAN_AFTER, prio, key=key, reads=pr_reads, elsewhere=theirs
                    )
                    gates = {
                        str(p["number"]) for p in prs if isinstance(p, dict) and reports.gate_head(p.get("branch"))
                    }
                    person = [o for o in got if o.get("lifts") or o.get("sweep")]
                    told = {n: v for n, v in told_was.items() if n not in gates}
                    told |= {n: v for n, v in got_told.items() if n in gates}
                    notes = [(sid, p) for sid, p in got_notes if str(p["number"]) in gates]
                    orders = []
                else:
                    orders, told, notes = workorders.red_prs(
                        prs, mine, now, told_was, ORPHAN_AFTER, prio,
                        filing_after=filing_after, key=key, reads=pr_reads, elsewhere=theirs,
                    )  # fmt: skip
                by_id = {x.id: x for x in mine}
                for sid, pr in notes:
                    rec = by_id[sid]  # addressed as mail is: a node's record as `<id>@<host>`
                    self._system_note(self._address(rec), workorders.pr_note(pr), wake="uncharged", team=rec.team)
                    log.info("%s: told PR #%s is red with it idle", sid, pr["number"])
                # the pages' *held by* (TD-652), a filing PR's holders too (TD-1811)
                held = workorders.red_holders(
                    prs, mine, now, ORPHAN_AFTER, filing_after=filing_after, key=key, reads=pr_reads
                )
                # the filing PRs the test passes, holders aside, which the pages list (TD-1811): none unserved
                filing = (
                    []
                    if filing_after is None
                    else [
                        p["number"]
                        for p in prs
                        if isinstance(p, dict) and workorders.is_filing_order(p, now, filing_after, key, pr_reads)
                    ]
                )
                # the gate sweep's PRs the test passes, holders aside, which the pages draw (TD-1854)
                gate = [p["number"] for p in prs if isinstance(p, dict) and workorders.is_gate_order(p, pr_reads)]
                # the first ask is kept past the mail's prune, and dropped once its PR closes
                asked = {**(found.get(root) or {}), **(old.get("asked") or {})}
                numbers: set[str] | None = None
                if "open" in (r.get("prs") or {}):
                    numbers = {str(p.get("number")) for p in prs if isinstance(p, dict)}
                    asked = {n: a for n, a in asked.items() if n in numbers}
                # no reader chain runs after the cut-over, so no held PR waits to be asked (§4.9e)
                has_reader = not self._first_shape_off and held_mod.has_reader(root, graph, self._repos)
                unasked = held_mod.unasked(prs, asked, has_reader)
                # recomputed from the mail at every pass, a saved entry kept only where its ask is gone (TD-704)
                reads = held_mod.merge_reads(fresh.get(root) or {}, old.get("reads") or {}, held_ids, numbers)
                new = {
                    "orders": orders, "told": told, "held": held, "asked": asked, "unasked": unasked, "reads": reads,
                    "filing": filing, "gate": gate, "person": person,
                }  # fmt: skip
                if new == {
                    "orders": old.get("orders") or [],
                    "told": old.get("told") or {},
                    "held": old.get("held") or {},
                    "asked": old.get("asked") or {},
                    "unasked": old.get("unasked") or [],
                    "reads": old.get("reads") or {},
                    "filing": old.get("filing") or [],
                    "gate": old.get("gate") or [],
                    "person": old.get("person") or [],
                }:
                    continue
                if (cur := self._repos.get(root)) is None:
                    continue  # dropped from the registry while this pass ran
                self._repos[root] = {**cur, "pr_orders": new}  # never the snapshot: a re-read may have landed
                self.repos_store.save(self._repos)
                await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})
            except Exception:  # noqa: BLE001 — one repo's surprise is a log line; the next tick reads again
                log.exception("reading the red PRs of %s failed", root)

    READY_FIELDS = ("files", "files_n", "evidence", "read_head", "ready_key", "head_seen")
    AGENT_READY = ("waits_merge", "reader_pass", "ready")

    async def _ready_pass(self) -> None:
        """The director's ready fields on each open PR's row (design §4.4 *The director's ready fields*, §4.9b *Acting
        by delegation*, TD-1936): while `merge` is delegated, on a GitHub repo, `waits_merge` (its author's record
        interactive, or a filing PR nobody holds), `reader_pass` (where the repo's `held:` names one of its files,
        the newest answered read of it a `pass` asked since the reading first saw its head) and `ready` (precheck
        green, evidence `SHIP` or `FIXED`, under `MANY_FILES` files, the reader's pass where held; read at the head
        it stands at), beside the `files`, `evidence` and `read_head` the PR reading gives. Not delegated, or another
        forge: every one of them taken off. A change is saved and pushed as a `repos` event."""
        delegated = settings_mod.merge_delegated(settings_mod.load())
        for root, r in list(self._repos.items()):
            prs = r.get("prs") if isinstance(r.get("prs"), dict) else None
            rows = (prs or {}).get("open")
            if not isinstance(rows, list):
                continue
            on = delegated and reports.forge_of(str(r.get("remote") or ""))[0] == "github"
            bound = r.get("merge_bound") if isinstance(r.get("merge_bound"), dict) else None
            known = bound is not None and "error" not in bound  # held: unknown: no PR of the repo reads ready
            bound = bound or {}
            # the PR's own repo's records: a PR number repeats across repos (§4.4 *The director's ready fields*)
            records = self._merge_records(root) if on else []
            po = r.get("pr_orders") or {}
            reads = po.get("reads") or {}
            out, changed = [], False
            for p in rows:
                if not isinstance(p, dict) or not isinstance(p.get("number"), int):
                    out.append(p)
                    continue
                q = {k: v for k, v in p.items() if k not in self.AGENT_READY}
                if not on:
                    q = {k: v for k, v in q.items() if k not in self.READY_FIELDS}
                else:
                    n = p["number"]
                    q["waits_merge"] = director_merge.waits_merge(n, str(p.get("branch") or ""), records, po)
                    files = p.get("files") if isinstance(p.get("files"), list) else None
                    held_files = held_mod.match(files or [], bound.get("held") or [])
                    q["reader_pass"] = bool(held_files) and director_merge.reader_pass(
                        reads.get(str(n)), p.get("head_seen")
                    )
                    many = int(p.get("files_n") or 0) >= director_merge.MANY_FILES
                    green = str(p.get("precheck_seen") or "").upper().startswith("SUCCESS")
                    passed = q["reader_pass"]
                    q["ready"] = (
                        known
                        and p.get("read_head") == p.get("head")
                        and not many
                        and director_merge.ready(green, p.get("evidence"), files, bound.get("held") or [], passed)
                    )
                changed = changed or q != p
                out.append(q)
            if not changed or (cur := self._repos.get(root)) is None:
                continue
            self._repos[root] = {**cur, "prs": {**(cur.get("prs") or {}), "open": out}}
            self.repos_store.save(self._repos)
            await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})

    def ready_in_paths(self) -> list[str]:
        """The PRs the director's `merge` may wake on (§6 rule 3, §4.9b, TD-1936): each open PR read `ready` and
        waiting on the person's merge, every file it changes in `director.merge_paths` as read in its repo, none
        outside the org's (§4.4, TD-3150) — `<repo>#<n>`, in order."""
        out: list[str] = []
        for r in director_work.by_name(self._repos).values():
            bound = r.get("merge_bound")
            if not isinstance(bound, dict) or "error" in bound:
                continue
            b = director_merge.Bound.of(bound)
            for p in ((r.get("prs") or {}).get("open") or []) if isinstance(r.get("prs"), dict) else []:
                if not isinstance(p, dict) or not p.get("ready") or not p.get("waits_merge") or workorders.theirs(p):
                    continue
                if b.outside(p.get("files") or []) is None:
                    out.append(f"{r.get('name')}#{p['number']}")
        return sorted(set(out), key=lambda x: (x.rsplit("#", 1)[0], int(x.rsplit("#", 1)[1])))

    def _queue_due(self, now: datetime) -> bool:
        """Whether the tick derives the Queue's reading (§4.4 *One owner*, TD-2589): where the home holds none, ten
        seconds after the last reading that succeeded (`_queue_ok`, which one that raised clears, so it is tried at
        the next tick), and sooner where a repo's reading is not the one last derived from, the person inbox was
        saved since, the graph's claims changed, or a full disk
        spell began or ended. While a pass is under way the test is against what that one was sent (`_queue_sent`),
        so the tick asks no second pass for what it already reads (TD-4314). A press derives it in its own call,
        whatever this says (`_applying_push`)."""
        if (sent := self._queue_sent) is not None:
            from_, rev, claims, spells = sent["from"], sent["rev"], sent["claims"], sent["spells"]
            counts = sent["n"]
        else:
            if self._queue is None or self._queue_ok is None or now - self._queue_ok >= QUEUE_EVERY:
                return True
            from_, rev, claims, spells = self._queue_from, self._queue_rev, self._queue_claims, self._queue_spells
            counts = None if self._queue_counts is None else self._queue_counts["n"]
        if self._repos.keys() != from_.keys() or any(from_[r] is not v for r, v in self._repos.items()):
            return True
        if getattr(self.person_store, "rev", None) != rev:
            return True
        # a count moved with its reading kept — a press's or a balance's mark laid over it — is a change too: the
        # `queue` reading names the counts it was derived from (TD-3217)
        if counts is not None and any(counts.get(r) != self._repos.n.get(r) for r in self._repos):
            return True
        if queue_mod.spells_key(self._disk_full()) != spells:
            return True
        return queue_mod.claims_key(self._graph().values()) != claims

    async def _queue_pass(self, now: datetime) -> None:
        """A pass of the Queue's reading that reads whatever its caller changed before calling (§4.4 *The pass runs in
        a process of its own*, *One pass at a time*, TD-4314): the pass not yet begun, or a new one, begun when the
        one under way ends and shared by all who come meanwhile. A node runs none. A caller's cancel leaves the pass
        to the others; the agent's stop cancels it (`_queue_stop`)."""
        if self.mode != "home":
            return
        if (task := self._queue_next) is None:
            task = self._queue_task = self._queue_next = asyncio.create_task(self._queue_turn(self._queue_task, now))
            self._queue_tasks.add(task)
            task.add_done_callback(self._queue_tasks.discard)
        if (failed := await asyncio.shield(task)) is not None:
            steps.step_caught(failed)  # the tick's step counts it, whichever caller made the pass

    async def _queue_turn(self, before: asyncio.Task[Any] | None, now: datetime) -> Exception | None:
        """`_queue_pass`'s task: after the pass `before`, one pass, its loop time counted once as `queue`."""
        try:
            if before is not None and not before.done():
                await asyncio.wait([before])
                now = datetime.now(UTC)
        finally:
            self._queue_next = None  # from here its inputs are taken, in this same step
        return await stall.timed("queue", self._queue_once(now))

    async def _queue_stop(self) -> None:
        """The agent's stop: the pass under way and the one waiting on it are cancelled, then the reader ended."""
        if tasks := list(self._queue_tasks):
            for task in tasks:
                task.cancel()
            await asyncio.wait(tasks)
        await self._queue_reader.close()

    async def _queue_once(self, now: datetime) -> Exception | None:
        """The Queue's reading (§4.4 *The Queue*, TD-769): derived from the repo readings, the live graph's claims and
        their holders' own questions, the person inbox and the doing log, and told by a `queue` event that carries no
        reading when it changed — its `at` aside; each page asks for its own (§4.4 *One owner*, TD-2589). The
        derivation is the reader's (`sessionorc.queuereader`, TD-4314): this takes what it is derived from in one
        step, and puts the reading in place whole. A surprise is a log line, the last reading stands, and the
        exception is returned."""
        # what this reading is derived from, taken before it is read: a change that lands while it is read is
        # still a change at the next tick
        from_ = dict(self._repos)
        from_n = {r: self._repos.n.get(r) for r in from_}  # the counts it is derived from (TD-3217)
        rev = getattr(self.person_store, "rev", None)
        held = moved = False
        try:
            graph = list(self._graph().values())
            claims = queue_mod.claims_key(graph)
            disk_full = self._disk_full()
            spells = queue_mod.spells_key(disk_full)
            applied = {r: self._applied(r, v) for r, v in self._repos.items()}
            # a repo with no archive yet (after a restart, before its first ledger read) keeps the last cards
            # rather than drawing them without one (§4.4 *The ledger is read against origin*, TD-1471), with the
            # press marks laid over them (TD-1518); one whose ledger read failed holds nothing back, so a repo
            # that keeps failing never freezes the Queue
            if self._queue is not None and any(
                r not in self._archived
                and isinstance((led := v.get("ledger") or {}).get("entries"), list)
                and "error" not in led
                for r, v in self._repos.items()
            ):
                got = queue_mod.lay_held(self._queue_read or self._queue, applied)
                held = True
            else:
                # each holder's own questions are read by the reading itself, from its `outbox` and the person inbox
                # by its address (§4.4 *When a holder is stuck*, TD-3421); of the doing log, only the lines of
                # records that hold a live claim are read
                claimers = {str(c[0]) for c in claims}
                job = {
                    "records": graph,
                    "now": now,
                    "doing": {
                        t: [e for e in ring if e.get("id") in claimers] for t, ring in self.doing_log.rings.items()
                    },
                    "questions": list(self.person_inbox),
                    "handed": handed_list(self._graph()),  # the person's handed asks: the handed cover (TD-1660)
                    "host": self.host,
                    "disk_full": disk_full,
                }
                # what the pass is sent, which the tick tests against and a mark set meanwhile moves (§4.4 *A mark
                # set or moved during a pass carries its bump onto that pass's counts*)
                self._queue_sent = {"from": from_, "n": from_n, "rev": rev, "claims": claims, "spells": spells}
                try:
                    got, moved, took = await self._queue_reader.read(applied, dict(self._archived), job)
                finally:
                    self._queue_sent = None
                stall.spent.passed(took)
                self._queue_read = got
        except Exception as e:  # noqa: BLE001 — the Queue is a reading: the last one stands, the next tick tries again
            log.exception("reading the queue failed")
            self._queue_ok = None  # tried again at the next tick, a press's own call too (whose marks gate nothing)
            return e
        # a reading held back for an archive not yet read derives nothing from the readings: it is not a success, and
        # the next tick reads again, as every tick did before TD-2589, so the archive is drawn when it lands
        self._queue_ok, self._queue_from, self._queue_rev, self._queue_claims = (
            (None, {}, None, frozenset()) if held else (now, from_, rev, claims)
        )
        self._queue_spells = frozenset() if held else spells
        # the counts it names (TD-3217): none for a reading held back, which holds no re-read back
        said = self._queue_counts
        self._queue_counts = None if held else {"n": from_n, "rev": rev}
        old = self._queue
        self._queue = got
        if held:
            differs = {k: v for k, v in got.items() if k != "at"} != {k: v for k, v in (old or {}).items() if k != "at"}
        else:  # the reader compares; the first reading after a held one counts as moved
            differs = moved or self._queue_held or old is None
        self._queue_held = held
        if differs:
            self._queue_q += 1
        # told when the cards changed, and when the counts it was derived from moved, so a build that waits on them
        # never waits on a tick that changed nothing it draws (§4.4 *It is never behind a press*, TD-3217)
        if differs or self._queue_counts != said:
            await self._broadcast({"event": "queue", "counts": self._queue_said()})
        return None

    def _applied(self, root: str, v: dict[str, Any]) -> dict[str, Any]:
        """A reading with this home's press marks laid over its board items and ledger entries (`_applying`,
        §4.4 *A press is drawn as it lands*, TD-1508): a copy where a mark stands, the reading itself where none."""
        marks = self._applying.get(root)
        if not marks or not isinstance(v, dict):
            return v
        return queue_mod.lay_applying(v, marks, str(v.get("name") or Path(root).name))

    def _repo_view(self, root: str) -> dict[str, Any] | None:
        """A checkout's reading as the `repos` RPC and event serve it: the reading, and under
        `balance` the marks of the teams over their line in this repo (§6 *Balance*), by team."""
        v = self._repos.get(root)
        if v is None:
            return None
        v = self._applied(root, v)  # a press landing, laid over (§4.4 *A press is drawn as it lands*, TD-1508)
        v = {**v, "n": self._repos.n.get(root)}  # the reading's count (§4.4 *It is never behind a press*, TD-3217)
        # the person's line over the repo's own, read now, so a press shows at once (§4.9f *The accounts*, TD-3634)
        own = accounts.person_about(settings_mod.load(), str(v.get("name") or ""))
        v = {**v, "about": own or str(v.get("about_repo") or ""), "about_own": own}
        if self._is_personal(root):  # type: ignore[attr-defined]  # it is asked for no seam (§4.9f, TD-3640)
            v["personal"] = True
        if notices := (self.__dict__.get("_notices") or {}).get(root):
            v["notices"] = [dict(x) for x in notices]  # derived, never stored (§4.4b)
        marks = {
            team: rec["balance"]
            for team, rec in (self._host_rec.get("teams") or {}).items()
            if isinstance(rec.get("balance"), dict) and rec["balance"].get("repo") == root
        }
        return {**v, "balance": marks} if marks else dict(v)

    async def _balance_marks(self, now: datetime) -> None:  # noqa: C901 — TD-3733
        """Design §6 *Balance* (TD-239): on every tick at the home, each team whose `teams.<team>.balance`
        is set is read against the repo facts of the registered repos its live members name (`repo`)
        and the reader's queue on its seats, and its mark — `balance: {since, repo, crossed}` on the
        home's `host` record under the team's name — is written, kept (its `since` with it) or removed.
        A reading that cannot be told leaves the mark as it stands; a team with no key, or with no live
        member, has none. After the cut-over a switched team is read against its `repo` key while it is
        started, with or without a live session, and without the `review` line; a stopped one has none
        (§4.9d *Holds new work*, TD-2540). A change
        is saved, and pushed as a `repos` event for each repo it touches; one team's surprise costs that
        team's reading this tick, never another's or the save."""
        teams = self._host_rec.setdefault("teams", {})
        try:
            doc = settings_mod.load()
            settings = settings_mod.teams(doc)
        except Exception as e:  # noqa: BLE001 — a policy's surprise is a log line; the next tick reads again
            log.exception("reading the teams' settings for the balance failed")
            steps.step_caught(e)
            return
        if not teams and not any(v.get("balance") for v in settings.values()):
            return
        live: dict[str, list[Session]] = {}
        for r in self._graph().values():
            if r.team and is_live(r):
                live.setdefault(r.team, []).append(r)
        touched: set[str] = set()
        dirty = False
        for team in sorted(set(teams) | set(settings)):
            try:
                rec = teams.get(team) or {}
                old = rec.get("balance")
                members = live.get(team) or []
                bal = (settings.get(team) or {}).get("balance")
                repo = str(((doc.get("teams") or {}).get(team) or {}).get("repo") or "").strip()
                switched = bool(self._first_shape_off and repo)
                started = teamstore.started(teams, team)
                if switched:
                    new = self._balance_switched(old, bal, repo, now) if started else None
                else:
                    new = self._balance_mark(old, bal, members, now)
                if new is ...:
                    continue  # could not look: the mark stands as it was, or stays absent
                if new is None:
                    self._balance_ring(team)
                told = self._balance_tell(team, rec, new, members, now, switched=switched, started=started)
                if new == old and not told:
                    continue
                dirty = True
                touched |= {m["repo"] for m in (old, new) if isinstance(m, dict) and m.get("repo")}
                if new is None:
                    rec.pop("balance", None)
                else:
                    rec["balance"] = new
                if rec:
                    teams[team] = rec
                else:
                    teams.pop(team, None)
            except Exception:  # noqa: BLE001 — one team's surprise is a log line, never the others'
                log.exception("reading %s's balance failed", team)
        if not dirty:
            return
        try:
            self.host_store.save(self._host_rec)
        except OSError:
            log.exception("writing the home's host record failed")
        for root in sorted(touched):
            if root in self._repos:
                self._repos.bump(root)  # the view's mark moved: its count with it (TD-3217)
            await self._broadcast({"event": "repos", "root": root, "repo": self._repo_view(root)})

    def _balance_tell(
        self,
        team: str,
        rec: dict[str, Any],
        mark: dict[str, Any] | None,
        members: list[Session],
        now: datetime,
        switched: bool = False,
        started: bool = True,
    ) -> bool:
        """Design §6 *Balance*, *Who is told*: one `system` note to the team's manager and one to the
        person on a crossing, and the same pair when it clears. What was last told is kept on the team's
        `host` record (`balance_told: {state, at, since}`, `at` the last note of either kind), so a restart
        tells nothing twice; a crossing inside `FLAP` of the last note waits until it is that far from
        it, so a mark that comes and goes tells one pair. A team that wound down loses its mark with
        nobody to tell, and its memory with it; a switched team's mark outlives its sessions, so it is told
        with none, the person alone where no manager is read from them, in its own words, while it is started; one
        that stopped loses its mark told nothing, as a team that wound down does (TD-2540). True when `rec` changed."""
        told = rec.get("balance_told") if isinstance(rec.get("balance_told"), dict) else {}
        if (not members and not switched) or (switched and not started):
            return rec.pop("balance_told", None) is not None
        at = _parse(told["at"]) if told.get("at") else None  # when the last note was sent, either kind
        sent = now.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")  # the tick's clock
        if mark is not None:
            if told.get("state") == "over" or (at is not None and now - at < balance_mod.FLAP):
                return False
            text, told = (
                balance_mod.crossing(team, mark, switched),
                {"state": "over", "at": sent, "since": mark.get("since")},
            )
        elif told.get("state") == "over":
            text, told = balance_mod.clearing(team, told, switched), {**told, "state": "clear", "at": sent}
        elif told and (at is None or now - at >= balance_mod.FLAP):
            return rec.pop("balance_told", None) is not None  # the flap window is over: nothing left to hold
        else:
            return False
        for lead in self._balance_leads(members):
            self._system_note(lead, text)
        self._system_note(PERSON, text, fold=f"balance:{team}")
        rec["balance_told"] = told  # after the notes: one that raised is sent again next tick
        log.info("balance: %s", text)
        return True

    def _balance_leads(self, members: list[Session]) -> list[str]:
        """The controllers the team's members share — its manager (§6 *Balance*) — read from the members
        the rule refuses (unattended, no seat) that control no teammate; none when a person leads."""
        leads = {c for m in members for c in self._ctl(m)}  # in the home's form: a node's member is `id@host`
        sets = [set(self._ctl(m)) for m in members if self._address(m) not in leads and m.unattended and m.seat is None]
        return sorted(set.intersection(*sets)) if sets else []

    def _balance_ring(self, team: str) -> None:
        """The mark went: each live member refused while it stood is rung, once, within its wake budget
        (§6 *Balance*), and the field that held it back from the nudge and the lane news goes. A node's
        member is refused at the home, so its record here carries the field and the note lands in the
        home's copy of it, which the doorbell rings through its node (§4.4a, TD-1079)."""
        for s in self._graph().values():
            if s.team != team or not s.balance_refused:
                continue
            s.balance_refused = None
            if is_ended(s):
                self._save(s)
                continue
            self._system_note(self._address(s), balance_mod.CLEAR)  # saves the record

    def _balance_switched(self, old: Any, bal: dict[str, Any] | None, repo: str, now: datetime) -> Any:
        """A switched team's mark (§6 *Balance*, after the cut-over; §4.9d *Holds new work*, TD-2540): its repo is its
        `repo` key, the registry root of that name, read whether or not the team has a live session, and its lines are
        `prs` and `oldest` alone — `review` has no seat to read after the cut-over, so a key left in the file is not
        read. A repo the registry does not list crosses nothing."""
        bal = {k: v for k, v in (bal or {}).items() if k != "review"}
        if not bal:
            return None
        root = queue_mod.repo_roots(self._repos).get(repo)
        got = balance_mod.crossed(bal, [root] if root else [], self._repos, None, balance_mod.REVIEW_BOUND, now)
        if got is None:
            return ...
        crossed, where = got
        if not crossed:
            return None
        since = old["since"] if isinstance(old, dict) and old.get("since") else now_iso()
        return {"since": since, "repo": where, "crossed": crossed}

    def _balance_mark(
        self, old: Any, bal: dict[str, Any] | None, members: list[Session], now: datetime
    ) -> dict[str, Any] | None | Any:
        """One team's mark as it reads now (`_balance_marks`): None when it has none, `...` when it
        cannot be told. The team's repos are the ones its live members name **that the home reads**
        — a registry root (§6 *Balance*); a path the registry does not list is not the team's repo."""
        if not bal or not members:
            return None
        roots = sorted({m.repo for m in members if m.repo and m.repo in self._repos})
        waiting = [str(w["oldest"]) for m in members if m.seat and (w := m.prs_waiting(home=self.host))]
        bounds = [d for m in members if (d := balance_mod.span((m.review or {}).get("bound")))]
        got = balance_mod.crossed(
            bal, roots, self._repos, min(waiting) if waiting else None,
            min(bounds) if bounds else balance_mod.REVIEW_BOUND, now,
        )  # fmt: skip
        if got is None:
            return ...
        crossed, repo = got
        if not crossed:
            return None
        since = old["since"] if isinstance(old, dict) and old.get("since") else now_iso()
        return {"since": since, "repo": repo, "crossed": crossed}

    @staticmethod
    def _ledger_mtimes(
        roots: list[str], branches: dict[str, str]
    ) -> tuple[dict[str, tuple[str, float, str | None] | None], dict[str, str]]:
        """Each root's `ledger.stamp` — the resolved path, its newest mtime, either layout, and `origin/<default>`'s
        sha (§4.4, TD-1471) — and the default branch's name by root: `branches`' where it holds the root, else
        found once (`workorders.default_branch`) and kept until a pass's fetch finds it moved, never the probes on
        each tick."""
        names = {r: branches.get(r) or workorders.default_branch(Path(r)) for r in roots}
        return {root: ledger_mod.stamp(root, names[root]) for root in roots}, names

    def _live_commits(self) -> dict[str, str]:
        """Each repo's live commit as the promote reading holds it (§6 *Promote*), by the repo's
        name, for a live check's `live` (§4.9b, TD-323): a reading that carries `live_why` — the live
        commit could not be read — names none, and unknown is never live."""
        return {name: str(r["live"]) for name, r in self._promotes.items() if r.get("live") and not r.get("live_why")}

    def _held_keys(self, roots: list[str]) -> dict[str, list[str]]:
        """Each root's held key for the PR read (§4.4 *A held PR nobody asked is marked*, TD-789):
        `held.repo_key` from the graph, and the union over the roots of one remote (`by_remote` reads
        it once for them all, at the first root's key on a pass where no `remote` is read yet). After the cut-over
        no record's `review` is read, so the key is the repo's own `held:` alone (§4.9e)."""
        records = [] if self._first_shape_off else list(self._graph().values())
        own = {r: held_mod.repo_key(r, records) for r in roots}
        union: dict[str, set[str]] = {}
        for r in roots:
            remote = str((self._repos.get(r) or {}).get("remote") or "") or r
            union.setdefault(remote, set()).update(own[r])
        return {r: sorted(union[str((self._repos.get(r) or {}).get("remote") or "") or r]) for r in roots}

    @staticmethod
    def _read_repos(
        roots: list[str],
        prev: dict[str, dict[str, Any]],
        full: set[str],
        registry: list[str] | None = None,
        live: dict[str, str] | None = None,
        ledgers: set[str] | None = None,
        boards: bool = False,
        keys: dict[str, list[str]] | None = None,
        emit: Callable[[str, str, str, datetime], None] | None = None,
        side: dict[str, Any] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Each checkout's reading, in a thread: `{name, root, remote, ledger, prs, at}`. A root in
        `full` has its PRs and the ledger's history read; the others their ledger's entries alone,
        the rest carried from `prev`. One checkout's read that raises keeps its last reading with
        the error beside it and never costs the others theirs. `ledgers`, where given, are the roots
        whose ledger is read — the others keep their last ledger, read again for the board alone —
        and `boards` is the board's own clock, `BOARD_EVERY` (`_read_repo`). `live` is `_live_commits`: a live
        check's build is read against its repo's (§4.9b). `None` — no promote reading since the
        host agent started — is unknown, not *not live*: each live check keeps the `live` its last
        reading gave it (§6 rule 6, TD-516), so a restart never takes one out of a lane and brings
        it back as new. A promote pass that keeps failing keeps it unknown, and nothing goes live
        while it does. `keys` is each root's held key (`_held_keys`): the thread has no records. `emit` is the
        witness log's `precheck-fail` writer, handed to the PR reading (`reports.pr_reading`, TD-1386).

        `side`, where given, is what the pass hands back beside the readings (TD-1471): under `archived` each root's
        archive entries its ledger read gave (`ledger.archived`, kept by the host agent as `_archived`, never in the
        reading), from `branches` each root's default branch's name as the tick keeps it, and into `moved` the
        roots whose fetch found that name moved; its `stamp` is the pass's `_outside_stamp` (TD-3150)."""
        now = datetime.now(UTC)
        stamp = now.isoformat()
        by_remote: dict[str, dict[str, Any]] = {}
        out: dict[str, dict[str, Any]] = {}
        # the pass's ledgers' reader (§4.4 *A ledger is read in a process of its own*): the host agent's, from
        # `side`, else one of this call's own. `<repo>#TD-NNN` blockers resolve among every checkout the registry
        # lists, not only the ones re-read this pass (the techlead's read of #793); each repo read once (TD-228)
        readings = (side or {}).get("ledgers") or ledgerreader.READER(
            build_mod.info(), registry if registry is not None else roots
        )
        with readings:  # its child ends with the pass
            for root in roots:
                old = prev.get(root) or {}
                try:
                    led = ledgers is None or root in ledgers or "ledger" not in old
                    with ledgerboard.prefixed(entryid.prefixes_of(Path(root).name)):  # a board's prose (§4.4)
                        out[root], arch, fetched = TickMixin._read_repo(
                            root, old, root in full, now, by_remote, readings,
                            (live or {}).get(Path(root).name), ledger=led, boards=boards,
                            held=(keys or {}).get(root), roster=registry if registry is not None else roots, emit=emit,
                            branch=((side or {}).get("branches") or {}).get(root), stamp=(side or {}).get("stamp"),
                        )  # fmt: skip
                    if side is not None:
                        if arch is not None:
                            side.setdefault("archived", {})[root] = arch
                        if fetched is not None and fetched.moved:
                            side.setdefault("moved", set()).add(root)
                    if live is None:  # no promote reading yet since the start: unknown is not *not live* (TD-516)
                        _carry_live(out[root], old)
                except Exception as e:  # noqa: BLE001 — one checkout's surprise is its reading's error, not the batch's
                    log.exception("reading the repo facts of %s failed", root)
                    why = f"the read failed: {getattr(e, 'kind', type(e).__name__)}"  # `ReadRaised` names the raise's
                    out[root] = {
                        "name": Path(root).name,
                        "root": root,
                        "remote": str(old.get("remote") or ""),
                        "ledger": {**(old.get("ledger") or {}), "error": why, "failed_at": stamp},
                        "prs": {**(old.get("prs") or {}), "error": why, "failed_at": stamp},
                        **({"seams": old["seams"]} if old.get("seams") is not None else {}),
                        **({"synopses": old["synopses"]} if old.get("synopses") is not None else {}),
                        **({"pdm_live": old["pdm_live"]} if old.get("pdm_live") is not None else {}),
                        **({"about_repo": old["about_repo"]} if old.get("about_repo") is not None else {}),
                        "at": str(old.get("at") or stamp),
                    }
        return out

    @staticmethod
    def _fork_lines(root: str, prs: Any) -> Any:
        """The PR reading as `root`'s checkout gives it (design §4.5 screen 11 *Review*, TD-1292): each
        fork's PR row carries `precheck_line`, the person's `--fork-ok` line led by `cd <root>`
        (`cadence.precheck_person`), for this checkout's own root, and another login's not handed over the same
        line without `--fork-ok` (`reports.another_login`, TD-3151). The reading is shared by every checkout
        of one remote (`by_remote`), so the rows are copied, never written in place; a GitLab reading's
        rows, which carry no `prechecked`, get none."""
        rows = prs.get("open") if isinstance(prs, dict) else None
        if not isinstance(rows, list):
            return prs
        out: list[Any] = []
        for p in rows:
            if isinstance(p, dict) and (p.get("fork") or reports.another_login(p) or "precheck_line" in p):
                p = {k: v for k, v in p.items() if k != "precheck_line"}
                fork = bool(p.get("fork"))
                theirs = (fork or reports.another_login(p)) and "prechecked" in p
                line = cadence_mod.precheck_person(root, p["number"], fork=fork) if theirs else None
                if line:
                    p["precheck_line"] = line
            out.append(p)
        return {**prs, "open": out}

    @staticmethod
    def _merge_bound(root: str) -> dict[str, Any] | None:
        """The repo's merge-line bound as the reading keeps it (§4.9b *Acting by delegation*, §5, TD-1936): while
        `merge` is delegated, `director.merge_paths` read against the repo's docs globs and `held:`
        (`director_merge.bound`'s `as_dict`), or `{error}`; None while it is not."""
        doc = settings_mod.load()
        if not settings_mod.merge_delegated(doc):
            return None
        got = director_merge.bound(root, settings_mod.director(doc)["merge_paths"])
        if isinstance(got, str):
            return {"error": got}
        return {**got.as_dict(), "held": sync_mod.held_globs(root) or []}

    @staticmethod
    def _read_repo(  # noqa: C901 — TD-3734
        root: str,
        old: dict[str, Any],
        due: bool,
        now: datetime,
        by_remote: dict[str, dict[str, Any]],
        readings: ledgerreader.Reader,
        live: str | None = None,
        *,
        ledger: bool = True,
        boards: bool = False,
        held: list[str] | None = None,
        roster: list[str] | None = None,
        emit: Callable[[str, str, str, datetime], None] | None = None,
        branch: str | None = None,
        stamp: Callable[..., Any] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]] | None, workorders.Fetched | None]:
        """One checkout's reading (`_read_repos`), the archive's entries its ledger read gave (None: not read, or
        failed) and the outcome of its fetch (None: none run): `by_remote` holds the PR readings taken in this
        pass, so two checkouts of one remote are one `gh` read. `ledger` False keeps the last
        ledger as it stands (a pass for the board alone); `boards` is the board's clock (`_read_boards`);
        `roster` the registry's checkouts, where the seams find agent-cadence's (§5 *Which agent-cadence*).
        A due pass fetches the default branch (`branch`, the tick's name for it) **before** it reads the ledger,
        and the board's read reuses that fetch (§4.4 *The ledger is read against origin*, TD-1471). `stamp` says whose
        each open PR is (`_outside_stamp`, TD-3150), a reading that failed stamped again as it stands."""
        at = now.isoformat()
        remote = reports._git(root, "remote", "get-url", "origin") if due else None
        remote = (remote or "").strip() if due else str(old.get("remote") or "")
        fetched = workorders.fetch_origin(root, branch) if due and remote else None
        if fetched is not None and fetched.ok:
            branch = fetched.branch
        old_led = old.get("ledger") or {}
        archived: list[dict[str, Any]] | None = None
        if ledger:
            led, archived = TickMixin._read_ledger(root, old_led, due, now, readings, live, branch=branch)
        else:
            led = dict(old_led)  # a pass for the board alone
        prs = old.get("prs")
        if due:
            if remote and remote in by_remote:
                prs = by_remote[remote]
            else:
                filing = workorders.filing_paths(root)  # the filing PRs' paths (§4.4, TD-1810)
                # the director's ready reads, while `merge` is delegated, on GitHub (§4.4, TD-1936)
                ready = reports.forge_of(remote)[0] == "github" and settings_mod.merge_delegated(settings_mod.load())
                fresh = reports.pr_reading(
                    root, now, old=prs, held=held, remote=remote, emit=emit, filing=filing, ready=ready
                )
                prs = {**(prs or {}), "error": fresh["error"], "failed_at": at} if "error" in fresh else fresh
                if stamp is not None:
                    prs = stamp(root, remote, prs, "error" not in fresh)
                if remote:
                    by_remote[remote] = prs
            prs = TickMixin._fork_lines(root, prs)  # this checkout's own copy (§4.5 screen 11, TD-1292)
        synopses = old.get("synopses")
        if due:  # each design's synopsis, one ls-tree per commit, beside `prs.open` (§4.5 screen 6, TD-1536)
            try:
                synopses = synopsis_mod.reading(root, prs, branch, synopses)
            except Exception:  # noqa: BLE001 — a reading that fails keeps the last one
                log.exception("reading the synopses of %s failed", root)
        seams = old.get("seams")
        if due or seams is None:  # §4.4 *The seams*: on the repo reading's own cadence
            try:
                seams = seams_mod.reading(root, roster or [root], seams)
            except Exception:  # noqa: BLE001 — a seam that cannot be read keeps the last reading
                log.exception("reading the seams of %s failed", root)
            seams = seams_mod.with_adoption(seams, root, prs)  # *adoption PR #n open* (§5 *The seams*, TD-1010)
        TickMixin._settle_ledger(root, remote, led, seams, now, fresh=ledger and "error" not in led)
        bds, wos = TickMixin._read_boards(root, old, due, boards, at, fetched=fetched)
        merge_bound = old.get("merge_bound")
        if due:  # `director.merge_paths` read against this repo's own globs (§4.9b, §5, TD-1936)
            merge_bound = TickMixin._merge_bound(root)
        pdm_live = installread.pdm_live(root) if due else old.get("pdm_live")
        about = old.get("about_repo")
        if due or about is None:  # the repo's own line, on the reading's cadence (§4.9f *The accounts*, TD-3634)
            try:
                got = accounts.repo_about(root)
                about = about if got is None else got
            except Exception:  # noqa: BLE001 — a line that cannot be read keeps the last one
                log.exception("reading the description of %s failed", root)
        reading = {
            "name": Path(root).name,
            "root": root,
            "remote": remote,
            "ledger": led,
            "prs": prs,
            "boards": bds,
            "work_orders": wos,
            "seams": seams,
            "synopses": synopses,  # where each design's synopsis is (TD-1536)
            **({"merge_bound": merge_bound} if merge_bound else {}),
            # the worktrees whose `.pdm-python` names the live copy's Python (§4.7 **repos**, TD-3346)
            **({"pdm_live": pdm_live} if pdm_live is not None else {}),
            **({"about_repo": about} if about is not None else {}),
            # what closed, and by which PR (§4.4 *Repo facts*, TD-604): the history's and the PRs' join
            "completed": ledger_mod.completed(led.get("recent"), (prs or {}).get("recent")),
            "at": at if due else str(old.get("at") or at),
        }
        return reading, archived, fetched

    @staticmethod
    def _read_ledger(
        root: str,
        old_led: dict[str, Any],
        due: bool,
        now: datetime,
        readings: ledgerreader.Reader,
        live: str | None = None,
        *,
        branch: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
        """The repo reading's ledger step (`_read_repo`, and a press's re-read, `_reread_board`): the ledger read
        against origin as last fetched (`ledger.read` through `readings`, §4.4 *The ledger is read against origin*,
        TD-1471), and the
        archive's entries it was read with. `due` reads the history; a pass that is not due carries `windows`,
        `recent` and `history_error` from `old_led`, and a history that failed carries the last good one. A read
        that fails — the file, or the compare's own git — keeps the last reading with its error beside it, and
        no archive (None: the last one stands)."""
        stamp = now.isoformat()
        led, archived = readings.read(root, now, with_history=due, live=live, branch=branch)
        if "error" in led:
            return {**old_led, "error": led["error"], "failed_at": stamp}, None
        if not due:
            led.update({k: old_led[k] for k in ("windows", "recent", "history_error") if k in old_led})
        elif "history_error" in led:
            led.update({k: old_led[k] for k in ("windows", "recent") if k in old_led})
        return led, archived

    def _reread_repo(
        self,
        root: str,
        old: dict[str, Any],
        tree: Path | None,
        live: dict[str, str] | None,
        fetched: workorders.Fetched | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None, list[dict[str, Any]] | None]:
        """A press's re-read (`_reread_board`), in a thread: the board — `tree`, the write-back's own, as the
        checkout's board read from origin, else read against origin with a fetch — and then the whole ledger
        against origin through the pass's own ledger step (`_read_ledger`, §4.4 *The ledger is read against
        origin*, TD-1471), never a bare `ledger.reading`: without its history (carried from `old`), the Registry
        and the live reader resolving each entry, each live check's last `live` where no promote reading has the
        live commits (`live` None), and the settle clock observing as the tick's own reading does. Returns the
        boards, the work orders, and the ledger and its archive (both None where the ledger read failed: the old
        ledger stands). `fetched` is a fetch the caller ran first (a sync merge's re-read, TD-1508), which the board's
        read against origin reuses rather than fetching again."""
        now = datetime.now(UTC)
        bds, wos = self._read_boards(root, old, tree is None, False, now.isoformat(), tree=tree, fetched=fetched)
        branch = self._ledger_branch.get(root)
        commit = (live or {}).get(Path(root).name)
        with ledgerreader.READER(self.build, hosts.local_host().repos()) as readings:  # the press's own child
            led, arch = self._read_ledger(root, old.get("ledger") or {}, False, now, readings, commit, branch=branch)
        if arch is None:
            return bds, wos, None, None
        if live is None:
            _carry_live({"ledger": led}, old)
        self._settle_ledger(root, str(old.get("remote") or ""), led, old.get("seams"), now, fresh=True)
        return bds, wos, led, arch

    @staticmethod
    def _settle_ledger(root: str, remote: str, led: dict[str, Any], seams: Any, now: datetime, *, fresh: bool) -> None:
        """The settle clock over a ledger reading's entries (§4.4 *A new entry settles before it is pickable*,
        TD-710): a fresh reading is recorded and marked, a carried one marked again, so a window ends when its
        time does; an unserved repo has none (§5 *The seams*, TD-1011), but its waits are marked all the same,
        since a wait needs no clock: a gated build would otherwise read pickable in every count but `ao repo`'s
        (TD-1403). `led` is the caller's own, its entries perhaps the stored reading's (a carried ledger, a failed
        read's): they are copied before they are marked, since a stored reading is never changed — the pass's compare
        must see a mark that moved, and the Queue's reader is sent a reading again only when it is another object
        (TD-4314)."""
        if not isinstance(led.get("entries"), list):
            return
        led["entries"] = [dict(e) if isinstance(e, dict) else e for e in led["entries"]]
        if not seams_mod.unserved({"seams": seams}):
            TickMixin._settle(root, remote, led["entries"], now, fresh=fresh)
        else:
            settle_mod.mark_waits([e for e in led["entries"] if isinstance(e, dict)], now)

    @staticmethod
    def _settle(root: str, remote: str, entries: list[Any], now: datetime, *, fresh: bool) -> None:
        """Mark a ledger reading's entries `settling` or `held` from the home's clock, and `waiting` from
        their `until` and `event` gates in `Blocked by:` (`sessionorc.settle`, §4.4, TD-710, TD-716, TD-1392),
        keyed by the checkout's origin (its path where it has none); `fresh` records the reading first — never
        while the checkout's origin is not yet known, since the clock is keyed by it and a first reading under
        another key would settle everything at the epoch. The durations are the repo's `settle:` over the install's
        over the built-in. A clock that cannot be written marks no settling, and says so in the log:
        entries go at once; their waits are marked all the same."""
        if not remote:
            fresh = False
        key = settle_key(root, remote)
        spans = settle_mod.spans(root)
        got = [e for e in entries if isinstance(e, dict)]
        try:
            (settle_mod.observe if fresh else settle_mod.mark)(got, key, spans, now)
        except OSError as e:
            log.warning("the settle clock of %s could not be kept: %s", root, e)
            settle_mod.mark_waits(got, now)  # a wait needs no clock (TD-716)

    @staticmethod
    def _read_boards(
        root: str,
        old: dict[str, Any],
        due: bool,
        clock: bool,
        stamp: str,
        *,
        tree: Path | None = None,
        fetched: workorders.Fetched | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """The checkout's board and the work orders derived from it (§4.4 *Each reading has one owner*,
        *The boards*, TD-615): `boards` — `workorders.read_boards`' reading, with `file` the checkout's
        board as last read (`workorders.board_stamp`), `today` the reading's day and `at` — and the lanes'
        `work_orders`, its decided open lines (TD-384), never a second read.

        `due` (the `REPOS_EVERY` pass) reads against origin (`workorders._against_origin`); `clock`
        (`BOARD_EVERY`) reads the checkout plainly, and only when its board's file or the day moved
        since the last reading, so a board read from origin stays so until the checkout pulls; `tree`
        reads that file — the write-back's tree — as the checkout's board read from origin. A failed
        read keeps the last boards and orders with `error` and `failed_at` beside them. A board read of
        the checkout alone (the clock's, or a due pass whose fetch was skipped) carries the last `swept`
        of the same board (`root` and `label`) forward: only a read against origin writes it (§4.9b
        *The sweep*, TD-1090). `fetched` is the pass's own fetch, which a read against origin reuses (TD-1471)."""
        bds, wos = old.get("boards"), old.get("work_orders")
        file = workorders.board_stamp(root)  # a v3 board's every file, not its stub alone (TD-1881)
        today = datetime.now().date().isoformat()  # the reading's own day, local
        new_day = bds is not None and bds.get("today") != today
        moved = bds is None or "error" in bds or bds.get("file") != file or new_day
        if not (due or tree is not None or (clock and moved)):
            return bds or {"boards": []}, wos or {"orders": []}
        # a new day re-reads a board last read from origin against origin: the checkout's would bring
        # back a press it has not pulled (review of TD-615)
        from_origin = new_day and any(isinstance(b, dict) and b.get("source") for b in bds.get("boards") or ())
        got = workorders.read_boards(root, fetch=due or from_origin, board=tree, fetched=fetched if due else None)
        if "error" in got:
            # the same error again is the same reading: no save and no push every `BOARD_EVERY`
            same = bds is not None and bds.get("error") == got["error"] and bds.get("failed_at")
            at = str(same) if same else stamp
            bds = {**(bds or {"boards": []}), "error": got["error"], "failed_at": at}
            wos = {**(wos or {"orders": []}), "error": got["error"], "failed_at": at}
            return bds, wos
        was = {
            (b.get("root"), b.get("label")): b["swept"]
            for b in (bds or {}).get("boards") or ()
            if isinstance(b, dict) and "swept" in b
        }
        for b in got["boards"]:
            if isinstance(b, dict) and "swept" not in b and (b.get("root"), b.get("label")) in was:
                b["swept"] = was[(b.get("root"), b.get("label"))]
        bds = {"boards": got["boards"], "today": got.get("today") or today, "file": file, "at": stamp}
        return bds, {"orders": [workorders.entry(o) for o in workorders.orders(bds)], "at": stamp}

    async def _count_seats(self, records: list[Session]) -> None:
        """`seat_count` for every supervised `prs:` seat (§6 rule 3): the PRs merged to the seat's repo
        since its record was created, one `gh` read per repo, run at the home in the seat's checkout
        — a node's is at the same absolute path (§4.4a); a path that is not a directory here gives no
        reading. A read that failed leaves the last reading: an outage is never zero merges."""
        try:
            seats = [
                r
                for r in records
                if (r.seat or {}).get("trigger") == "prs" and r.supervised and r.unattended and not r.superseded_by
            ]
            where = {r.id: r.repo or r.dir for r in seats}
            dirs = sorted(set(where.values()))
            found = await asyncio.gather(*(asyncio.to_thread(reports.merged_prs, d) for d in dirs))
            merged = dict(zip(dirs, found, strict=True))
            for r in seats:
                got = merged.get(where[r.id])
                if got is None or r.superseded_by:
                    continue  # no reading; or a fill or restart replaced it while `gh` was out
                since = _parse(r.created)
                count = {"prs": sum(1 for at in got if at > since), "at": now_iso()}
                if (r.seat_count or {}).get("prs") != count["prs"]:
                    r.seat_count = count
                    self._save(r)
        except Exception:  # noqa: BLE001 — a detached task: log it, and the next pass tries again
            log.exception("counting the seats' PRs failed")
        finally:
            await self._push_changes()

    @staticmethod
    def _on_a_dialog(s: Session) -> bool:
        """Typing at a session on a permission or a question would answer the dialog rather than
        reach the composer (§4.2) — the rule `send` refuses by."""
        return bool(s.pending and s.pending.kind in ("permission", "question"))

    async def _backup(self, day: str) -> None:
        """The nightly tarball (§4.4a "When the home is lost"): off the loop, and never an error
        anyone but the log hears of."""
        try:
            made = await asyncio.to_thread(backup_store, day)
            if made:
                log.info("backed up the store to %s", made)
        except Exception:  # noqa: BLE001 — a detached task: log, and try again tomorrow
            log.exception("the nightly backup of the store failed")

    def _sweep_snapshot(
        self, snapshot_at: datetime
    ) -> tuple[set[str], set[str], dict[str, str], dict[str, tuple[str, float | None]]]:
        """What a sweep pass, or a dry run, reads of the records: on the loop (the class's one-writer rule); only the
        file work goes to the thread. Sets `_sweep_roots` too."""
        live = {s.run_log for s in self.sessions.values() if s.run_log and not is_ended(s)}
        # a round log goes with the last record of its name (§4.6, TD-191): kept while one is live
        live |= {str(self._rounds_log(s)) for s in self.sessions.values() if not is_ended(s)}
        # an attachment's folder is kept whole while any record of its session is live (§4.4, TD-469)
        live_ids = {s.id for s in self.sessions.values() if not is_ended(s)}
        # each live record's scratch on this host is kept alive by the sweep (§4.6, TD-1944)
        scratch = {
            s.id: s.scratch for s in self.sessions.values() if s.scratch and not is_ended(s) and s.host == self.host
        }
        # and every record's, live or ended, so the pass can take an ended one's past its keep (§4.6, TD-1945)
        named = _scratch_named(self.sessions.values(), self.host, snapshot_at)
        # the cache and worktree rules' repos, each registered root (a reading's `root`, else its key): never
        # keyed by name, where two repos sharing one would keep only the first's
        self._sweep_roots = sweep_roots(self._repos)
        return live, live_ids, scratch, named

    async def _sweep(
        self,
        now: datetime,
        live: set[str],
        live_ids: set[str] | None,
        scratch: dict[str, str] | None,
        before: datetime | None = None,
        named: dict[str, tuple[str, float | None]] | None = None,
    ) -> None:
        """One pass of the hourly sweep, in a thread, under the one lock a pass holds (§4.6 *The disk sweep*,
        TD-1945); a detached task, so a failure is logged here, never left to vanish."""

        self._sweep_loop = asyncio.get_running_loop()  # the worktree rule takes a create's locks on it

        def run() -> bool:
            if not self._sweep_lock.acquire(blocking=False):
                return False
            try:
                self._prune_runs(now, live, live_ids, scratch, named)
            finally:
                self._sweep_lock.release()
            return True

        try:
            swept = await asyncio.to_thread(stall.threaded("sweep", run))
            if not swept and before is not None and self._pruned_at == now:
                self._pruned_at = before  # a dry run took the lock first: `_pruned_at` as it was, the next tick tries
        except Exception:  # noqa: BLE001 — a detached task: log, and the next pass tries again
            log.exception("the hourly sweep failed")

    def _pressure_pool(self) -> str | None:
        """The root a reclaim works in (§4.6 *The pressure pass*): `seat_root` where set, None while it has no reading
        (never `scratch_root` in its place, which then holds the person's), else `scratch_root`."""
        seat = self._seat_root()
        if not seat:
            return self._scratch_root()
        return seat if scratch_mod.has_reading(seat) else None

    def _pressure_read(self) -> tuple[str | None, diskbook.Pool | None]:
        pool = self._pressure_pool()
        return pool, diskbook.pool_reading(pool) if pool else None

    async def _pressure_pass(self, at: datetime) -> None:
        """One reading of the pool's share free, off the loop, and a reclaim where it is low (§4.6 *The pressure
        pass*, TD-2081); the records' snapshot is built here, on the loop. A detached task: a failure is logged."""
        try:
            pool, reading = await asyncio.to_thread(stall.threaded("sweep", self._pressure_read))
            share = None if reading is None else reading.share
            ran = False
            if pool is not None and share is not None and self._pressure_backoff.due(share, time.time()):
                named = _scratch_named(list(self.sessions.values()), self.host, at)
                ran = await asyncio.to_thread(stall.threaded("sweep", self._reclaim), pool, share, named)
            await asyncio.to_thread(stall.threaded("sweep", self._low_step), ran)
        except Exception:  # noqa: BLE001 — a detached task: log, and the next reading tries again
            log.exception("the pressure pass failed")

    def _full_read(self) -> tuple[list[tuple[str, str, float | None]], bool]:
        """One full reading's `(pool, path, share free)`, and whether the first pool is a disk: first the pool the
        pressure pass reclaims from, then every other pool told about, `shared` beside or without `seats` and `tmp`
        (§4.6 *A lasting record of full spells*, TD-3854). In a thread."""
        pool, reading = self._pressure_read()
        share, disk = (None, False) if reading is None else (reading.share, reading.disk)
        main = "seats" if self._seat_root() else "shared"
        readings = [(main, pool or "", share)]
        for name, path, _reclaims in self._low_pools()[0]:
            if name != main:
                readings.append((name, path, diskbook.share_free(path)))
        return readings, disk

    async def _full_pass(self) -> None:
        """One full reading, the spells of the pool the pressure pass reclaims from after it (§4.6 *A full pool stops
        every command*, TD-3460) and the lasting record of every watched pool's (TD-3854). A write that fails leaves
        both in memory, tried again at the next reading."""
        try:
            (main, *others), disk = await asyncio.to_thread(self._full_read)
            now = now_iso()
            new = scratch_mod.step_full(self._full_spells, main[2], now, disk)
            # the spell open before this reading too: one loaded from `full` that ends now is still logged
            held = scratch_mod.open_spell(self._full_spells) or scratch_mod.open_spell(new)
            readings = [(*main, held["since"] if held else None), *((*r, None) for r in others)]
            log_new = scratch_mod.step_log(self._full_log, readings, now)
            if new != self._full_spells or log_new != self._full_log:
                self._full_spells, self._full_log, self._full_unwritten = new, log_new, True
            if self._full_unwritten:
                await asyncio.to_thread(diskbook.set_full, paths.home(), self.host, new, log_new)
                self._full_unwritten = False
        except Exception:  # noqa: BLE001 — a detached task: log, and the next reading tries again
            log.exception("the full reading failed")

    def _low_pools(self) -> tuple[list[tuple[str, str, bool]], set[str]]:
        """The pools told about (§4.6 *Told before the pool is full*), each `(name, path, reclaimed from)`, and the
        names whose state is kept. No `seat_root`: `shared`, reclaimed. One on `scratch_root`'s file system: `seats`
        alone. One on another: `seats`, and `shared` on the reading alone. One with no reading: the pass reclaims
        nothing, so `scratch_root` is read as `shared`, low on the reading alone, and a `seats` state held is kept.
        `/tmp` on a file system none of these is on is `tmp`, on the reading alone (TD-3854)."""
        pools, keep = self._scratch_low_pools()
        tmp = scratch_mod.TMP_ROOT
        if tmp and not any(scratch_mod.same_fs(tmp, path) for _name, path, _reclaims in pools):
            pools.append(("tmp", tmp, False))
            keep.add("tmp")
        return pools, keep

    def _scratch_low_pools(self) -> tuple[list[tuple[str, str, bool]], set[str]]:
        """`_low_pools`' pools where scratch lies."""
        root, seat = self._scratch_root(), self._seat_root()
        if not seat:
            return [("shared", root, True)], {"shared"}
        if not scratch_mod.has_reading(seat):
            return [("shared", root, False)], {"seats", "shared"}
        if seat == root or scratch_mod.same_fs(seat, root):
            return [("seats", seat, True)], {"seats"}
        return [("seats", seat, True), ("shared", root, False)], {"seats", "shared"}

    def _low_step(self, reclaimed: bool) -> None:
        """One reading of each pool's *low* state, kept in `disk.json` so a restart neither ends nor repeats it; the
        walk naming the holders runs only as a pool turns low. In a thread."""
        pools, keep = self._low_pools()
        readings = [(name, path, reclaims, diskbook.pool_reading(path)) for name, path, reclaims in pools]
        just = next((name for name, _path, reclaims in pools if reclaims), None) if reclaimed else None
        old = diskbook.low_state(paths.home())
        new = scratch_mod.step_low(old, readings, keep, just, scratch_mod.holders, now_iso())
        if new != old:
            diskbook.set_low(paths.home(), self.host, new)

    def _pressure_view(self) -> dict[str, Any]:
        """The `pressure` of this host's `disk` reading: each *low* pool's holders and `since`, its share free read
        live where the pool has a reading, else as it was when it turned low. Touches files: run off the loop."""
        pools, keep = self._low_pools()
        paths_of = {name: path for name, path, _reclaims in pools}
        out: dict[str, Any] = {}
        for name, one in diskbook.low_state(paths.home()).items():
            if name not in keep or not one.get("low"):
                continue
            live = diskbook.pool_reading(paths_of[name]) if name in paths_of else None
            short = one.get("free_bytes") if live is None else live.free_bytes
            out[name] = {
                "since": one.get("since"),
                "share_free": one.get("share_free") if live is None else live.share,
                "holders": one.get("holders") or [],
                **({"free_bytes": short} if short is not None else {}),
            }
        return out

    def _walk_state(self) -> str:
        """The `/proc` walk's state (§4.6 *The process reading*): `idle` once its thread has returned, `stuck` past
        twice `LEFT_WALK_S` (its result then read as `cut`, never applied), else `running`."""
        if self._walk_task is None or self._walk_task.done():
            return "idle"
        if self._walk_stuck or time.monotonic() - self._walk_started > 2 * scratch_mod.LEFT_WALK_S:
            self._walk_stuck = True
            return "stuck"
        return "running"

    async def _memory_pass(self) -> None:
        """One reading of the memory halves, off the loop, and each half's state after it (§4.6 *Told when memory
        runs short*, TD-2136): two readings under `MEMORY_LOW` start a walk, whose result writes the half *low*; a walk
        is also due every `LEFT_EVERY`. A detached task: a failure is logged."""
        try:
            halves = await asyncio.to_thread(memory_mod.read_halves)
            async with self._memory_lock:
                walk = self._walk_state()
                old = await asyncio.to_thread(diskbook.memory_state, paths.home())
                new, start = self._memory_watch.step(old, halves, now_iso(), walk)
                if new != old:
                    await asyncio.to_thread(diskbook.set_memory, paths.home(), self.host, new)
            due = time.monotonic() - self._walk_at >= scratch_mod.LEFT_EVERY
            if self._walk_state() == "idle" and (start or due):
                self._start_walk(every=due)
        except Exception:  # noqa: BLE001 — a detached task: log, and the next reading tries again
            log.exception("the memory reading failed")

    def _start_walk(self, every: bool = False) -> None:
        """Start one walk of `/proc`, the records' snapshot and `ended_runs`' taken here, on the loop (§4.6 *The
        process reading*). `every`: a `LEFT_EVERY` walk, the only kind that counts toward the left-behind spell."""
        records = list(self.sessions.values())
        runs = memory_mod.Runs(
            memory_mod.live_runs(records),
            memory_mod.ended_records(records),
            memory_mod.spans(self._host_rec.get("ended_runs") or {}),
        )
        self._walk_for = set(self._memory_watch.turning)
        self._walk_started = time.monotonic()
        if every:
            self._walk_at = self._walk_started  # a walk for a turning half moves no `LEFT_EVERY` clock
        self._walk_stuck = False
        self._walk_task = asyncio.create_task(self._walk(runs, every))

    async def _walk(self, runs: memory_mod.Runs, every: bool = False) -> None:
        """One walk and its result (§4.6 *The process reading*, *Told what finished sessions left running*): a walk
        that raised is `cut` with no holders and counts toward neither left-behind line; one read as stuck meanwhile is
        not applied. `ended_runs` is trimmed as the result is taken. A half that turned during it is walked for as it
        returns."""
        try:
            try:
                got: dict[str, Any] | None = await asyncio.to_thread(memory_mod.read_holders, runs, paths.home())
            except Exception:  # noqa: BLE001 — a walk that raises is cut, with no holders
                log.exception("the process walk failed")
                got = None
            async with self._memory_lock:
                if time.monotonic() - self._walk_started > 2 * scratch_mod.LEFT_WALK_S:
                    self._walk_stuck = True  # past its bound, whether or not a reading saw it stuck: never applied
                if not self._walk_stuck:
                    old = await asyncio.to_thread(diskbook.memory_state, paths.home())
                    new = self._memory_watch.walked(old, got, self._walk_for, now_iso())
                    if new != old:
                        await asyncio.to_thread(diskbook.set_memory, paths.home(), self.host, new)
                    was = await asyncio.to_thread(diskbook.left_state, paths.home())
                    left = self._left_watch.walked(was, got, every, now_iso())
                    if left != was:
                        await asyncio.to_thread(diskbook.set_left, paths.home(), self.host, left)
            self._trim_ended_runs()
            if self._memory_watch.turning:
                self._start_walk()
        except Exception:  # noqa: BLE001 — a detached task: log, and the next reading tries again
            log.exception("the process walk's result failed")

    def _end_run(self, rec: Any) -> None:
        """Write an unattended run that ended to `ended_runs` in this host's record (§4.6 *Told what finished sessions
        left running*): at its forget, however it came to be, or as a new run replaces it in place under its id."""
        if not getattr(rec, "unattended", False) or not getattr(rec, "created", None):
            return
        now = now_iso()
        ended = memory_mod.end_run(self._host_rec.get("ended_runs") or {}, rec.id, str(rec.created), now)
        self._host_rec["ended_runs"] = ended
        if (run := endedbook.run_of(rec, now)) is not None:  # the way to its transcript (§4.7, TD-2680)
            self._ended = endedbook.keep(self._ended, rec.id, run)
            self._ended_marked = True
        try:
            self.host_store.save(self._host_rec)
        except OSError:
            log.exception("saving ended_runs failed")

    def _trim_ended_runs(self) -> None:
        """`ended_runs` without what is past `LEFT_ENDED_KEEP` or `LEFT_ENDED_RUNS`, on the loop as a walk's result is
        taken."""
        trimmed = endedbook.trim(self._ended, time.time())  # `ended.json` by the same rule (§4.6, TD-2680)
        if trimmed != self._ended:
            self._ended, self._ended_marked = trimmed, True
        old = self._host_rec.get("ended_runs") or {}
        new = memory_mod.trim_runs(old, time.time())
        if new == old:
            return
        if new:
            self._host_rec["ended_runs"] = new
        else:
            self._host_rec.pop("ended_runs", None)
        try:
            self.host_store.save(self._host_rec)
        except OSError:
            log.exception("saving ended_runs failed")

    def _left_view(self) -> dict[str, Any]:
        """The `left_behind` of this host's `disk` reading, always carried: `since` (None with no spell), the latest
        `LEFT_EVERY` walk's time, processes, bytes, `cut` and trees. Off the loop."""
        got = diskbook.left_state(paths.home())
        return {"since": got.get("since"), **{k: v for k, v in got.items() if k != "since"}}

    def _memory_view(self) -> dict[str, Any] | None:
        """The `memory` of this host's `disk` reading, each half read live; None with no reading. Off the loop."""
        halves = memory_mod.read_halves()
        return None if halves is None else memory_mod.view(diskbook.memory_state(paths.home()), halves)

    async def _disk_low_pass(self) -> None:
        """The home's read of every host's `pressure` (§4.6 *Told before the pool is full*), one `disk` call per host
        at once: a detached task, so a node that is down holds up only its own answer. A change is saved to the `host`
        record, which the page and the notify pass read."""
        try:
            got = await self._disk_everywhere("disk", self._disk_here)
            changed = False
            # the pools' spells (TD-2083) and the memory halves' (§4.6 *Told when memory runs short*, TD-2136)
            # and the left-behind spells by host (*Told what finished sessions left running*, TD-2137)
            for name, spells in (
                ("disk_low", diskbook.low_spells),
                ("memory_low", diskbook.memory_spells),
                ("left_behind", diskbook.left_spells),
                ("disk_full", diskbook.full_spells),
            ):
                old = self._host_rec.get(name) or {}
                new = spells(old, got, now_iso())
                if new == old:
                    continue
                changed = True
                if new:
                    self._host_rec[name] = new
                else:
                    self._host_rec.pop(name, None)
            changed = self._tell_seats(got) or changed
            if not changed:
                return
            self.host_store.save(self._host_rec)
            await self._push_changes()
        except Exception:  # noqa: BLE001 — a detached task: log, and the next reading tries again
            log.exception("reading the hosts' temporary space failed")

    def _tell_seats(self, answers: dict[str, Any]) -> bool:
        """Each seat over its budget told once (§4.6 *A seat is told instead*, TD-2133): every host's `seats_over`
        in this round of `disk` answers, against the spells told, kept in the host record as `seats_told` (by the
        seat's address, with its host and `since`), so a restart or a link down neither repeats nor loses a note.
        A spell not told yet gets one `system` note to its seat, wherever it runs; a host whose answer is an error
        keeps its told spells, and one the reading no longer carries is forgotten. True where `seats_told` changed."""
        old = self._host_rec.get("seats_told") or {}
        new: dict[str, dict[str, Any]] = {}
        for host, answer in answers.items():
            if not isinstance(answer, dict) or "error" in answer:
                new.update({k: v for k, v in old.items() if isinstance(v, dict) and v.get("host") == host})
                continue
            spells = answer.get("seats_over")
            for spell in spells if isinstance(spells, list) else []:
                if not isinstance(spell, dict) or not spell.get("record") or not isinstance(spell.get("since"), str):
                    continue
                addr = str(spell["record"]) if host == self.host else f"{spell['record']}@{host}"
                was = old.get(addr) if isinstance(old.get(addr), dict) else {}
                if was.get("since") != spell["since"]:
                    try:
                        self._system_note(addr, scratch_mod.seat_note(spell))
                    except Exception:  # noqa: BLE001 — one seat's note never loses the others' told state
                        log.exception("telling %s of its scratch failed", addr)
                        continue
                new[addr] = {"host": str(host), "since": spell["since"]}
        if new == old:
            return False
        if new:
            self._host_rec["seats_told"] = new
        else:
            self._host_rec.pop("seats_told", None)
        return True

    def _work_saver(self, pressure: bool = False, dry: bool = False) -> keptwork.Saver | None:
        """One pass's saver of ended runs' git work (§4.6, TD-3856), the default-path home's alone (`_work_scope` where
        a test gives it): every home's agent walks the shared root, and a scratch home would take another's work with
        it. None: a directory with git work is kept."""
        scope = self._work_scope if self._work_scope is not None else cachesweep.default_home()
        return keptwork.Saver(paths.home(), self.host, pressure=pressure, dry=dry) if scope else None

    def _reclaim(self, pool: str, start: float, named: dict[str, tuple[str, float | None]]) -> bool:
        """One reclaim, in a thread, under its own lock; its line in `disk.json`, weak passes folded. False where
        another holds the lock and none ran."""
        if not self._pressure_lock.acquire(blocking=False):
            return False
        try:
            troots, blind = adapters.transcript_roots()
            got = scratch_mod.reclaim(
                pool,
                paths.home(),
                named,
                self._live_scratch,
                None if blind else troots,
                lambda: diskbook.share_free(pool),
                time.time(),
                self._sweep_lock,
                saver=self._work_saver(pressure=True),
            )
            end = diskbook.share_free(pool)
            weak = self._pressure_backoff.after(start, end, got["skipped"], time.time())
            diskbook.note_pressure(paths.home(), self.host, got["removed"], weak, datetime.now(UTC))
            return True
        finally:
            self._pressure_lock.release()

    def _prune_runs(  # noqa: C901 — TD-3734
        self,
        now: datetime,
        live: set[str],
        live_ids: set[str] | None = None,
        scratch: dict[str, str] | None = None,
        named: dict[str, tuple[str, float | None]] | None = None,
    ) -> dict[str, Any]:
        """One pass's rules (`_prune_rules`) and its result (§4.6 *The sweep's reading*, TD-1945): per kind the
        bytes held, *partial* until each item is measured, the bytes removed and each kept item with why
        (`diskbook`), kept as `_disk_result`, written to `disk.json` (TD-1946) and returned."""
        tallies = self._disk_book.tallies()
        if named is None:  # the scratch rule does not run: what it would list stands as last read, *partial*
            tallies["scratch"].unlisted = True
        try:
            before = _run_items(live_ids)
        except Exception:  # noqa: BLE001 — the reading never stops a pass
            log.exception("the sweep's reading of the runs failed")
            before = None
        if self._branch_kept is None:  # the kept rows outlive a restart in the file (§4.6 *The sweep's reading*)
            self._branch_kept = diskbook.branch_kept(paths.home())
        branches: dict[str, Any] = {"deleted": 0}
        try:
            self._prune_rules(now, live, live_ids, scratch, named, tallies, branches=branches)
        finally:
            runs = tallies["runs"]
            try:
                after = _run_items(live_ids)
            except Exception:  # noqa: BLE001
                log.exception("the sweep's reading of the runs failed")
                after = None
            if before is None or after is None:
                runs.unlisted = True
            else:
                for path, size in before.items():
                    if path not in after:
                        runs.gone(path, size)
                for path, size in after.items():
                    runs.measure(path, size)
            self._disk_result = self._disk_book.close(tallies)
            try:
                seats = tallies["scratch"].seat  # §4.6 *A seat is told instead* (TD-2133): the hourly pass alone
                spells = None
                if seats is not None:
                    spells = scratch_mod.seat_step(diskbook.seat_state(paths.home()), seats, now_iso())
                free = diskbook.free_space(self._scratch_root())
                diskbook.write(
                    paths.home(),
                    self.host,
                    self._disk_result,
                    free,
                    self.started_at,
                    datetime.now(UTC),
                    seat_free=self._seat_free(),
                    branches=diskbook.branch_rows(int(branches["deleted"]), self._branch_kept or {}),
                    seats=seats,
                    seat_spells=spells,
                )
            except Exception:  # noqa: BLE001 — the reading never stops a pass
                log.exception("writing the sweep's reading failed")
        return self._disk_result

    @staticmethod
    def _scratch_root() -> str:
        return getattr(hosts.local_host(), "scratch_root", None) or hosts.default_scratch_root()

    @staticmethod
    def _seat_root() -> str:
        return getattr(hosts.local_host(), "seat_root", "") or ""

    def _live_scratch(self, path: str) -> bool:
        """Whether a live record holds the directory at `path`, its scratch or its twin (§4.6 *A twin among a root's
        own directories*, TD-3857): read again from a list copy just before a removal."""
        token = os.path.basename(path)
        return any(
            s.scratch and os.path.basename(s.scratch) == token and not is_ended(s) for s in list(self.sessions.values())
        )

    def _twin_root(self, walked: list[str]) -> str:
        """The `copies_root` the hourly sweep walks for twins (§4.6, TD-2626), '' for none: off, too long to be
        used, or a root already `walked`, which is walked once (TD-3857). Never made here."""
        copies = getattr(hosts.local_host(), "copies_root", "") or ""
        if not copies or len(os.fsencode(copies)) > scratch_mod.MAX_ROOT:
            return ""
        return "" if any(os.path.realpath(copies) == os.path.realpath(r) for r in walked) else copies

    def _scratch_pools(self) -> list[str]:
        """The roots the hourly sweep walks (§4.6, TD-2082): `scratch_root`, a `seat_root` that differs from it
        and has a reading, so roots set equal are swept once and a missing mount is never made, and the former
        default while a directory is there (*Scratch lies on disk*, TD-3857). The pressure pass reads none but
        its pool."""
        root, seat = self._scratch_root(), self._seat_root()
        pools = [root, seat] if seat and seat != root and scratch_mod.has_reading(seat) else [root]
        former = scratch_mod.former_root(getattr(hosts.local_host(), "former_scratch_root", ""), root, seat)
        return [*pools, former] if former else pools

    def _seat_free(self) -> dict[str, Any] | None:
        """`seat_root`'s free space, `not_mounted` where it has no reading; None where it is unset or is `scratch_root`,
        whose reading is already drawn (§4.6, TD-2082)."""
        seat = self._seat_root()
        if not seat or seat == self._scratch_root():
            return None
        return diskbook.free_space(seat) if scratch_mod.has_reading(seat) else {"path": seat, "not_mounted": True}

    def _disk_here(self) -> dict[str, Any]:
        """This host's reading (§4.6 *The sweep's reading*, TD-1946): `disk.json`'s last pass, the 30-day totals and
        the free space under `scratch_root` and `seat_root` as it is now. Touches files: run off the loop."""
        free = diskbook.free_space(self._scratch_root())
        out = diskbook.read(
            paths.home(), self.host, self.started_at, datetime.now(UTC), free, seat_free=self._seat_free()
        )
        pool = self._pressure_pool()  # §4.6 *The pressure pass*: a file system that gives no share free says so
        if pool and diskbook.share_free(pool) is None:
            out["no_pressure"] = pool
        if pressure := self._pressure_view():  # §4.6 *Told before the pool is full*, TD-2083
            out["pressure"] = pressure
        if over := scratch_mod.seats_over(diskbook.seat_state(paths.home())):  # §4.6 *A seat is told instead*
            out["seats_over"] = over
        memory = self._memory_view()  # §4.6 *Told when memory runs short*, TD-2136: always carried with a reading
        if memory is None:
            out["no_memory"] = True
        else:
            out["memory"] = memory
        if saved := keptwork.reading(paths.home()):  # §4.6 *Reading it back*, TD-3856
            out["kept_work"] = saved
        out["left_behind"] = self._left_view()  # §4.6 *Told what finished sessions left running*, TD-2137
        out["full"] = list(self._full_spells)  # §4.6 *A full pool stops every command*, TD-3460: always carried
        if self._full_log:  # §4.6 *A lasting record of full spells*, TD-3854: the home keeps no copy
            out["full_log"] = self._full_log
        return out

    async def rpc_disk(self, host: str | None = None) -> dict[str, Any]:
        """`ao disk` (§4.7, §4.6 *The sweep's reading*, TD-1946): a read, under no grant. With `host` naming another
        host the call never reaches here (`_act_host` routes it over the `act` link method); with it naming this one,
        or at a node, this host's bare reading, which carries its `host`. At the home with no `host`, this host's and
        every node's at once, `{host: entry}`, a host that fails its own `{"error": "<why>"}`, never the call's."""
        if host or self.mode != "home":
            got, rooms = await asyncio.gather(asyncio.to_thread(self._disk_here), self._disk_rooms([self.host]))
            return self._with_room({self.host: got}, rooms)[self.host]
        names = [self.host, *(n for n in hosts.nodes() if n != self.host)]
        got, rooms = await asyncio.gather(self._disk_everywhere("disk", self._disk_here), self._disk_rooms(names))
        return self._with_room(got, rooms)

    async def _disk_rooms(self, names: list[str]) -> dict[str, Any]:
        """Each host's room (its `host_room`), asked of every host at once beside the disk readings, for `ao disk`
        (§4.7, §4.9 *What waits is said*, TD-2887); a room not read is left out, never the disk reading."""
        got = await asyncio.gather(
            *(self.rpc_room() if h == self.host else self.rpc_host_room(h) for h in names), return_exceptions=True
        )
        out: dict[str, Any] = {}
        for h, room in zip(names, got, strict=True):
            if isinstance(room, dict):
                out[h] = room
            else:
                log.info("ao disk: the room of %s could not be read: %s", h, room)
        return out

    def _with_room(self, by_host: dict[str, Any], rooms: dict[str, Any]) -> dict[str, Any]:
        """Each answering host's `room`, and at the home the wait for room it holds there (`room_wait`, lapsed refs
        left out)."""
        waits = roomwait.standing(self._host_rec.get("room_waits")) if self.mode == "home" else {}
        for h, e in by_host.items():
            if not isinstance(e, dict) or "error" in e:
                continue
            if h in rooms:
                e["room"] = rooms[h]
            if h in waits:
                e["room_wait"] = waits[h]
        return by_host

    async def rpc_disk_dry_run(self, host: str | None = None) -> dict[str, Any]:
        """`ao disk --dry-run` (§4.7, §4.6 *The sweep's reading*, TD-1946): a pass that removes nothing, routed as
        `disk` is. It writes no `disk.json`, leaves the worktree pass's cursor and the sweep's memory as they were,
        weighs worktrees in path order from the first, runs every kind under `SWEEP_DRY_S` (checked between steps,
        so it answers at most one step past it) and says *partial* when it stops short; refused while a pass holds
        the lock (*a pass runs; ask again in a minute*)."""
        self._sweep_loop = asyncio.get_running_loop()
        snap = self._sweep_snapshot(datetime.now(UTC))
        if host or self.mode != "home":
            return await asyncio.to_thread(self._disk_dry_here, snap)
        return await self._disk_everywhere("disk_dry_run", lambda: self._disk_dry_here(snap))

    def _disk_dry_here(
        self, snap: tuple[set[str], set[str], dict[str, str], dict[str, tuple[str, float | None]]]
    ) -> dict[str, Any]:
        """This host's dry run, in a thread, under the pass's lock taken without waiting."""
        if not self._sweep_lock.acquire(blocking=False):
            raise RpcError("a pass runs; ask again in a minute")
        try:
            live, live_ids, _scratch, named = snap
            book = self._disk_book.copy()
            tallies = book.tallies()
            with contextlib.suppress(OSError):  # the runs held now; the rules count what they would remove
                for path, size in _run_items(live_ids).items():
                    tallies["runs"].measure(path, size)
            deadline = time.monotonic() + SWEEP_DRY_S
            branches: dict[str, Any] = {"would_delete": [], "kept": [], "partial": False}
            self._prune_rules(
                datetime.now(UTC), live, live_ids, None, named, tallies, dry=True, deadline=deadline, branches=branches
            )
            kinds = book.dry(tallies)
        finally:
            self._sweep_lock.release()
        return {
            "host": self.host,
            "dry_run": True,
            "partial": any(k["partial"] for k in kinds.values()) or bool(branches["partial"]),
            "kinds": kinds,
            "branches": branches,
        }

    async def _disk_everywhere(
        self, method: str, here: Callable[[], Any], params: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """`method` asked of this host (`here`: run in a thread, or awaited where async) and of every node
        (`hosts.nodes()`, each through `_route_act` with `host` and `params` set) under one `asyncio.gather`:
        `{host: entry}`, each entry the host's reading or `{"error": "<why>"}` — a node's refusal, its link down
        (*unreachable since …*), its silence past `DIGEST_TIMEOUT` — so one host never fails the call (§4.7
        `ao disk`)."""
        names = [n for n in hosts.nodes() if n != self.host]

        async def one(h: str) -> dict[str, Any]:
            try:
                if h == self.host:
                    if inspect.iscoroutinefunction(here):
                        return await here()
                    return await asyncio.to_thread(here)
                got = await self._route_act(method, {**(params or {}), "host": h}, None, h)
            except RpcError as e:
                return {"error": str(e)}
            except Exception as e:  # noqa: BLE001 — one host's failure is that host's entry
                log.exception("%s on %s failed", method, h)
                return {"error": f"{type(e).__name__}: {e}"}
            return got if isinstance(got, dict) else {"error": f"{h} answered {method} with no reading"}

        got = await asyncio.gather(*(one(h) for h in [self.host, *names]))
        return dict(zip([self.host, *names], got, strict=True))

    def _prune_rules(  # noqa: C901 — TD-3733
        self,
        now: datetime,
        live: set[str],
        live_ids: set[str] | None,
        scratch: dict[str, str] | None,
        named: dict[str, tuple[str, float | None]] | None,
        tallies: dict[str, diskbook.Tally],
        dry: bool = False,
        deadline: float | None = None,
        branches: dict[str, Any] | None = None,
    ) -> None:
        """Run-log retention (design §4.6): a log older than `runs_keep_days` goes unless it is in `live`, the logs of
        sessions still running (never truncate a live log: invariant 3). Logs of forgotten sessions are the common case
        — Forget keeps the file until this sweep. `0` turns off the age rule alone: `_prune_runs_by_size`
        (`runs_keep_mb`) still bounds them. A session's attachments (`attachments/<session>/`, §4.4 *An attachment's
        life*, TD-469) go by the same bound unless its id is in `live_ids` — any record of it neither exited nor closed;
        a forgotten one has none — each folder removed once empty; `None` sweeps no attachment. An attachment's `.part`
        nothing has written to for an hour goes whatever the bound (§4.4 *Attachment drop*, TD-478): a browser closed
        mid-upload leaves nothing.
        The Add entry form's draft folders go by their claim (`_prune_drafts`, TD-630), before the
        early returns, and so does `scratch`, each live record of this host's scratch directory (§4.6
        *A session's scratch*, TD-1944): made again where it is gone, its stale files' access times moved
        (`scratch.keep_alive`); `named`, every record's scratch on this host with when its record ended (None:
        live), lets the scratch rule of §4.6 *The disk sweep* take what no live record holds (`scratch.sweep`),
        the records read again from a list copy just before each removal. Runs in a thread: touches files, and
        reads `self.sessions` only through a list copy. `dry` (a dry run's, TD-1946) removes and touches nothing,
        each item a rule would remove counted gone in its kind's tally (the runs rules' through `_Removal`), every
        kind under `deadline` (monotonic), checked between steps, a kind it never reached *partial*."""
        roots = self._scratch_pools()  # §4.6 *Temporary space is a pool of its own*: each distinct root, one tally
        rm = _Removal(tallies["runs"] if dry else None)

        def late(kind: str) -> bool:
            if deadline is not None and time.monotonic() > deadline:
                tallies[kind].unlisted = True
                return True
            return False

        if scratch is not None and not dry:  # each live seat's inodes (§4.6 *A seat is told instead*, TD-2133):
            tallies["scratch"].seat = {}  # with none live, every spell ends
        if scratch and not dry:
            large: list[str] = []
            for root in roots:
                try:
                    large += scratch_mod.keep_alive(root, scratch, paths.home(), time.time_ns(), tallies["scratch"])
                except Exception:  # noqa: BLE001 — a bad record's scratch never stops the rest of the sweep
                    log.exception("scratch sweep failed")
                    tallies["scratch"].seat = None  # a pass that missed a seat moves no spell
            for rid in large:
                tallies["scratch"].keep(scratch[rid], "large scratch")
                log.warning("large scratch: %s holds more than %d stale files", rid, scratch_mod.SWEEP_TOUCH_FILES)
        if named is not None and not late("scratch"):
            kept: list[tuple[str, str]] = []
            try:
                troots, blind = adapters.transcript_roots()
                if blind:  # an adapter that cannot name its stores could have one inside a scratch: none goes
                    tallies["scratch"].unlisted = True
                    log.warning("scratch removal skipped: %s named no transcript roots", ", ".join(blind))
                else:
                    saver = self._work_saver(dry=dry)  # §4.6 *An ended run's git work is saved* (TD-3856)
                    for root in roots:
                        kept += scratch_mod.sweep(
                            root,
                            paths.home(),
                            named,
                            hosts.local_host().scratch_keep_hours,
                            time.time(),
                            self._live_scratch,
                            troots,
                            tallies["scratch"],
                            dry=dry,
                            deadline=deadline,
                            saver=saver,
                        )
                    if croot := self._twin_root(roots):  # §4.6 *A seat's copies lie on disk*: twins by record
                        kept += scratch_mod.sweep(
                            croot,
                            paths.home(),
                            named,
                            hosts.local_host().scratch_keep_hours,
                            time.time(),
                            self._live_scratch,
                            troots,
                            tallies["scratch"],
                            dry=dry,
                            deadline=deadline,
                            saver=saver,
                        )
                    if saver is not None:  # after every root, so the ones not tried yet go first
                        kept += saver.flush(deadline=deadline)
                    for root in roots:  # §4.6 *A live seat's rebuildable copies*, part 3
                        kept += scratch_mod.release(
                            root, paths.home(), troots, time.time(), tallies["scratch"], dry=dry, deadline=deadline
                        )
                    held = scratch_mod.held_once()  # part 4: a seat's copies/, `/proc` read once for every root
                    seen: set[str] = set()
                    for root in roots:
                        kept += scratch_mod.release_copies(
                            root,
                            paths.home(),
                            troots,
                            time.time(),
                            tallies["scratch"],
                            dry=dry,
                            deadline=deadline,
                            held=held,
                            seen=seen,
                        )
            except Exception:  # noqa: BLE001 — the scratch rule never stops the rest of the sweep
                tallies["scratch"].unlisted = True
                log.exception("scratch removal failed")
            for path, why in kept:
                log.info("scratch kept: %s (%s)", path, why)
        if named is not None and not late("scratch"):
            self._sweep_tool_temp(tallies["scratch"], dry=dry, deadline=deadline)
        if not late("caches"):
            self._sweep_caches(now, tallies["caches"], dry=dry, deadline=deadline)
        if not late("worktrees"):
            self._sweep_worktrees(now, tallies["worktrees"], dry=dry, deadline=deadline)
        if not late("home"):
            try:  # §4.6 *home files*, TD-2115; the board trees, TD-2116
                troots, blind = adapters.transcript_roots()
                homesweep.sweep(
                    paths.home(),
                    hosts.local_host().runs_keep_days,
                    now.timestamp(),
                    lambda: list(self.sessions.values()),
                    tallies["home"],
                    dry=dry,
                    deadline=deadline,
                    repos=lambda: list(self._repos.items()),
                    transcripts=None if blind else troots,
                )
                keptwork.expire(  # §4.6 *How long*: a rule of its own, which `runs_keep_days: 0` leaves on
                    paths.home(), hosts.local_host().work_keep_days, now.timestamp(), tallies["home"], dry=dry
                )
            except Exception:  # noqa: BLE001 — the home rule never stops the rest of the sweep
                tallies["home"].unlisted = True
                log.exception("home files sweep failed")
        if branches is not None:  # §4.6 *branches*, TD-2112: not a kind, so its result is `branches`
            if deadline is not None and time.monotonic() > deadline:
                branches["partial"] = True
            else:
                self._sweep_branches(now, branches, dry=dry, deadline=deadline)
        if late("runs"):
            return
        idle = now.timestamp() - paths.ATTACH_PART_IDLE_S
        for f in paths.attachments_dir().glob("*/*.part"):
            try:
                # an upload's `.part` alone (`<name>.<16 hex>.part`): a finished file a person named
                # `notes.part` is an attachment, kept as any other is
                if paths.UPLOAD_PART.fullmatch(f.name) and f.stat().st_mtime < idle:
                    if rm.unlink(f):
                        continue
                    log.info("pruned attachment upload %s (nothing written for an hour)", f)
            except OSError:
                continue
        # an adopted session's run log a stopped attempt left as its `.part` (§4.1, TD-2855): gone once nothing has
        # written it for an hour, unless an attempt holds it (a copy of the paths in flight, read just before)
        for f in paths.runs_dir().glob("*.log.part"):
            try:
                if f.stat().st_mtime < idle and str(f) not in set(self._log_paths):
                    if rm.unlink(f):
                        continue
                    log.info("pruned run log part %s (nothing written for an hour)", f.name)
            except OSError:
                continue
        local = hosts.local_host()
        keep = local.runs_keep_days

        def id_live_now(rid: str) -> bool:  # a record created since the snapshot (TD-2124): read just before removal
            return any(s.id == rid and not is_ended(s) for s in list(self.sessions.values()))

        def log_live_now(path: str) -> bool:
            """Read just before each removal of a run log, by both rules (§4.1 *The disk sweep never removes a log an
            attempt is making*, TD-2855): the paths of the adoption attempts in flight first, then the records (one
            created since the snapshot, TD-2092). In that order: an attempt names its log on its record before it
            drops the path, so a read in the other order could fall between the two and miss both."""
            if path in set(self._log_paths):  # replaced whole on the loop, never changed in place: a safe copy
                return True
            return any(
                not is_ended(s) and path in (s.run_log, str(self._rounds_log(s))) for s in list(self.sessions.values())
            )

        _prune_drafts(now, keep, live_ids, rm, id_live_now)
        _prune_runs_by_size(local.runs_keep_mb, live, live_ids, now, id_live_now, rm, log_live_now)
        if keep <= 0:
            return
        cutoff = (now - timedelta(days=keep)).timestamp()

        for f in paths.runs_dir().glob("*.log"):
            try:
                if str(f) not in live and f.stat().st_mtime < cutoff and not log_live_now(str(f)):
                    if rm.unlink(f):
                        continue
                    log.info("pruned run log %s (older than %d days)", f.name, keep)
            except OSError:
                continue
        # a promote's log goes with the run logs (§6 *Promote*), unless its run is still in flight
        inflight = {str(r["inflight"].get("log")) for r in self._promotes.values() if r.get("inflight")}
        for f in (paths.home() / "promotes").glob("*/*.log"):
            try:
                if str(f) not in inflight and f.stat().st_mtime < cutoff:
                    if rm.unlink(f):
                        continue
                    log.info("pruned promote log %s (older than %d days)", f, keep)
            except OSError:
                continue
        if live_ids is None:
            return
        for folder in paths.attachments_dir().glob("*"):
            if folder.name in live_ids or folder.is_symlink() or not folder.is_dir():
                continue
            if paths.DRAFT.fullmatch(folder.name):
                continue  # a draft goes by its claim (`_prune_drafts`)
            try:
                files = [f for f in folder.iterdir() if f.is_file() and not f.is_symlink()]
            except OSError:  # gone meanwhile
                continue
            for f in files:
                try:
                    if f.stat().st_mtime < cutoff:
                        if id_live_now(folder.name):
                            break  # the file left behind keeps the folder through the rmdir below
                        if rm.unlink(f):
                            continue
                        log.info("pruned attachment %s (older than %d days)", f, keep)
                except OSError as e:
                    log.warning("could not prune attachment %s: %s", f, e)
            with contextlib.suppress(OSError):  # not empty: a younger file keeps it
                rm.rmdir(folder)

    def _sweep_tool_temp(self, tally: Any, dry: bool = False, deadline: float | None = None) -> None:
        """§4.6 *tool temp* (TD-2106): what runs outside a run's scratch leave in shared temp space, swept only by the
        default home's agent, so a scratch home never reads the real `/tmp`. Runs in the sweep's thread."""
        if not cachesweep.default_home():
            return
        try:
            troots, blind = adapters.transcript_roots()
            if blind:  # a store could lie inside any candidate: none goes
                tally.unlisted = True
                log.warning("tool temp skipped: %s named no transcript roots", ", ".join(blind))
                return

            def live_cwds() -> list[str]:
                return [s.dir for s in list(self.sessions.values()) if s.host == self.host and not is_ended(s)]

            tempsweep.sweep(
                Path("/tmp"),
                adapters.temp_tools(),
                troots,
                tally,
                now=time.time(),
                idle=lambda entry: self._reap_idle(None, entry),
                externals=adapters.external_sessions,
                tool_ids=self._tool_ids,
                live_cwds=live_cwds,
                namers=adapters.temp_namers(),
                dry=dry,
                deadline=deadline,
            )
        except Exception:  # noqa: BLE001 — the rule never stops the rest of the sweep
            tally.unlisted = True
            log.exception("tool temp sweep failed")

    def _sweep_caches(
        self, now: datetime, tally: diskbook.Tally | None = None, dry: bool = False, deadline: float | None = None
    ) -> None:
        """The cache rule of §4.6 *The disk sweep* (TD-1945): agent-cadence trees no registered repo's `origin`
        default branch pins, older than `cache_keep_days`, removed only by the default home's host agent and only
        where it registers a repo (a home with no roster leaves every tree), every pin read or none removed."""
        roots = list(self._sweep_roots)
        if not roots or not cachesweep.default_home():
            return
        try:
            pinned = cachesweep.pins(roots)
            if pinned is not None:
                cachesweep.sweep_trees(
                    pinned, hosts.local_host().cache_keep_days, now.timestamp(), tally=tally, dry=dry, deadline=deadline
                )
            elif tally is not None:
                cachesweep.tally_trees(tally)  # no pin read, none removed: the trees are still held
            for node in containers.container_nodes().values():  # §4.6 *A node's shipped trees*, TD-2116
                cachesweep.sweep_node_trees(
                    node.node_dir / "cadence",
                    functools.partial(cachesweep.node_pins, pinned, node.devcontainer),
                    hosts.local_host().cache_keep_days,
                    now.timestamp(),
                    tally=tally,
                    dry=dry,
                    deadline=deadline,
                )
        except Exception:  # noqa: BLE001 — the cache rule never stops the rest of the sweep
            if tally is not None:
                tally.unlisted = True
            log.exception("cache sweep failed")

    def _sweep_worktrees(
        self, now: datetime, tally: diskbook.Tally | None = None, dry: bool = False, deadline: float | None = None
    ) -> None:
        """The worktree rule of §4.6 *The disk sweep* (TD-1945, `worktreesweep`): only the default home's host agent
        (`_worktree_scope` where a test gives it), over each registered repo, from the cursor, for at most
        `SWEEP_WORKTREE_S`. Runs in the sweep's thread; a create's two locks are taken on the loop. `dry` (TD-1946)
        weighs from the first path, for what is left before `deadline`, removes nothing and leaves the cursor."""
        scope = self._worktree_scope if self._worktree_scope is not None else cachesweep.default_home()
        roots = list(self._sweep_roots)
        if not scope or not roots:
            return
        try:
            troots, blind = adapters.transcript_roots()
            if blind:  # an adapter that cannot name its stores could have one inside a worktree: none goes
                if tally is not None:
                    tally.unlisted = True
                log.warning("worktree sweep skipped: %s named no transcript roots", ", ".join(blind))
                return
            budget = worktreesweep.SWEEP_WORKTREE_S
            if dry:
                budget = max(0.0, deadline - time.monotonic()) if deadline is not None else float("inf")
            got = worktreesweep.sweep(
                [Path(r) for r in roots],
                cursor="" if dry else self._worktree_cursor,
                keep_days=hosts.local_host().worktree_keep_days,
                idle=lambda wt: self._reap_idle(None, wt),
                record=self._record_home,
                hold=self._hold_create_locks,
                transcript_roots=troots,
                now=now.timestamp(),
                tally=tally,
                budget=budget,
                dry=dry,
            )
        except Exception:  # noqa: BLE001 — the worktree rule never stops the rest of the sweep
            if tally is not None:
                tally.unlisted = True
            log.exception("worktree sweep failed")
            return
        if dry:
            if got.stopped and tally is not None:
                tally.unlisted = True
            return
        self._worktree_cursor = got.cursor
        for path, why in got.kept:
            log.debug("worktree kept: %s (%s)", path, why)

    def _sweep_branches(
        self, now: datetime, out: dict[str, Any], dry: bool = False, deadline: float | None = None
    ) -> None:
        """The branch rule of §4.6 *The disk sweep* (TD-2112, `branchsweep`), under the worktree rule's scope: a run at
        most once a day, carried on from the cursor when its budget stopped it. `out` takes a pass's `deleted` count,
        or a dry run's lists, which weigh from the first branch and move neither the cursor, the day nor the rows."""
        scope = self._worktree_scope if self._worktree_scope is not None else cachesweep.default_home()
        roots = list(self._sweep_roots)
        if not scope or not roots:
            return
        clock = time.monotonic()
        ended = self._branch_ended
        if (
            not dry
            and self._branch_cursor is None
            and ended is not None
            and clock - ended < branchsweep.SWEEP_BRANCH_EVERY
        ):
            return
        budget = branchsweep.SWEEP_BRANCH_S
        if dry:
            budget = max(0.0, deadline - clock) if deadline is not None else float("inf")
        try:
            got = branchsweep.sweep(
                roots,
                cursor=None if dry else self._branch_cursor,
                keep_days=hosts.local_host().worktree_keep_days,
                hold=None if dry else self._hold_locks,
                budget=budget,
                now=now.timestamp(),
                dry=dry,
            )
        except Exception:  # noqa: BLE001 — the branch rule never stops the rest of the sweep
            log.exception("branch sweep failed")
            if dry:
                out["partial"] = True
            return
        if dry:
            out["would_delete"] = [{"repo": r, "branch": b, "proof": p} for r, b, _tip, p in got.deleted]
            out["kept"] = [{"repo": r, "branch": b, "why": w} for r, b, w in got.kept]
            out["partial"] = got.stopped
            return
        out["deleted"] = len(got.deleted)
        kept = self._branch_kept if self._branch_kept is not None else {}
        kept.update({(r, b): w for r, b, w in got.kept})
        for r, b, _tip, _proof in got.deleted:
            kept.pop((r, b), None)
        self._branch_kept = kept
        self._branch_cursor = got.cursor if got.stopped else None
        if not got.stopped:
            self._branch_ended = time.monotonic()
            self._branch_kept = {k: w for k, w in kept.items() if k in got.present or k[0] in got.unread}

    def _hold_create_locks(self, wt: Path, repo: Path) -> Callable[[], None] | None:
        """The create's two locks for worktree `wt` (`_hold_locks`), its main checkout read from it, else `repo`."""
        try:
            main = gitinfo.main_checkout(wt)
        except gitinfo.WorktreeError:
            main = repo
        return self._hold_locks(main, wt.name, wt)

    def _hold_locks(self, main: Path, name: str, wt: Path) -> Callable[[], None] | None:
        """Take, without waiting, the two locks a create holds before its record exists (`_dir_locks` keyed
        `worktree:<main>:<name>` and by the directory), from the sweep's thread on the loop; their release, or None
        when either is busy (§4.6 *The disk sweep*: *busy: a start is using it*)."""
        loop = self._sweep_loop
        if loop is None or loop.is_closed():
            return None
        keys = [f"worktree:{main}:{name}", str(wt)]
        abandoned = threading.Event()  # the sweep stopped waiting: whatever `take` holds, it lets go

        async def take() -> list[asyncio.Lock] | None:
            got: list[asyncio.Lock] = []
            for k in keys:
                lock = self._dir_locks[k]
                if lock.locked() or abandoned.is_set():
                    for g in got:
                        g.release()
                    return None
                await lock.acquire()  # free: taken at once, with no wait
                got.append(lock)
            return got

        def let_go(held: list[asyncio.Lock] | None) -> None:
            for lock in held or []:
                with contextlib.suppress(RuntimeError):  # the loop closed: nobody waits on the lock
                    loop.call_soon_threadsafe(lock.release)

        fut = asyncio.run_coroutine_threadsafe(take(), loop)
        try:
            held = fut.result(timeout=gitinfo.REAP_STEP)
        except Exception:  # noqa: BLE001 — a loop that cannot answer keeps the worktree, and takes nothing late
            abandoned.set()
            fut.add_done_callback(lambda f: let_go(f.result()) if not f.cancelled() and not f.exception() else None)
            return None
        if held is None:
            return None
        return lambda: let_go(held)

    async def _clear_gone_kept(self) -> None:
        """A closed record still saying its worktree is kept stops saying so once the directory is gone, such as
        one the person removed by hand (§4.1 *the record*, TD-979): the check asks only `Path.is_dir()`, no git,
        and passes over a reap still running. `_refresh_git` skips closed records and is left so."""
        held = [
            s
            for s in self.sessions.values()
            if s.state == "closed" and s.worktree_kept and not s.worktree_reaping and s.dir
        ]
        if not held:
            return
        gone = await asyncio.to_thread(lambda: {s.id for s in held if not Path(s.dir).is_dir()})  # off the loop
        for s in held:
            if s.id in gone and s.worktree_kept and not s.worktree_reaping:
                s.worktree_kept = None
                self.store.save(s)

    async def _refresh_git(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        due = [
            s
            for s in self.sessions.values()
            if s.dir
            and s.state not in ("closed",)
            and now - self._git_checked.get(s.id, datetime.min.replace(tzinfo=UTC)) > GIT_EVERY
        ]
        if not due:
            return
        # the record's `cwd` taken before git runs, its root written only where `cwd` is still that value when it
        # ends (§4.2 *The record's `cwd`*, TD-1988): a read in flight never writes the old folder's root
        cwds = {s.id: s.cwd for s in due}
        roots: dict[str, str | None] = {}
        # an exited record read past its end is stamped `git_end` (§4.4 *An ended unattended record goes by how it
        # ended*, the `git` hold, TD-3025): the end each was read past, taken before git runs, and which of those
        # that git could not read hold no checkout at all (`no_checkout`, run here, off the loop)
        past = {s.id: end for s in due if s.state == "exited" and (end := self._read_past_end(s, now)) is not None}
        absent: set[str] = set()

        def _read(s: Session) -> gitinfo.GitInfo | None:
            try:  # a root that cannot be read is none, and never costs the record its `git`
                roots[s.id] = gitinfo.cwd_root(s.dir, cwds[s.id]) if cwds[s.id] else None
            except (OSError, ValueError):
                roots[s.id] = None
            got = git_info(s.dir)
            if got is None and s.id in past and gitinfo.no_checkout(s.dir):
                absent.add(s.id)
            return got

        results = await asyncio.gather(*(asyncio.to_thread(_read, s) for s in due), return_exceptions=True)
        infos = {s.id: (r if not isinstance(r, BaseException) else None) for s, r in zip(due, results, strict=True)}
        # the recent files (§4.2 *The record's `files`*, TD-538): read again only when the status's
        # `oid` or its porcelain moved since the last read, or none was read for this record yet
        keys = {sid: (i.oid, i.dirty, tuple(i.files)) for sid, i in infos.items() if i is not None}
        stale = [s for s in due if s.id in keys and keys[s.id] != self._files_read.get(s.id)]
        read = await asyncio.gather(*(asyncio.to_thread(_recent_files, s.dir) for s in stale), return_exceptions=True)
        files = {s.id: r for s, r in zip(stale, read, strict=True) if isinstance(r, list)}
        for s in due:
            live = self.sessions.get(s.id)
            if live is None:
                continue  # forgotten while git ran: no side-table key outlives it (TD-463)
            if live.state == "closed":
                continue  # closed while git ran: a closed record is read no more, a late read writes nothing (TD-2518)
            info = infos.get(s.id)
            new = info.to_dict() if info else None
            changed = new != live.git
            live.git = new
            if live.cwd == cwds[s.id]:
                self._git_checked[s.id] = now
                root = roots.get(s.id)
                changed = changed or root != live.cwd_root
                live.cwd_root = root
            # else a hook moved `cwd` while git ran: no root written, and the record stays due
            if s.id in files:  # a read that failed keeps the list it had, and is taken again next time
                self._files_read[s.id] = keys[s.id]
                changed = changed or files[s.id] != live.files
                live.files = files[s.id]
            end = past.get(s.id)
            if end is not None and live.state == "exited" and work_mod.record_end(live) == end:
                how = "read" if info is not None else "none" if s.id in absent else None
                stamp = {"end": end, "how": how} if how else None
                changed = changed or stamp != live.git_end
                live.git_end = stamp
            if changed:
                try:  # the reading stands in memory, and the next save of the record writes it
                    self.store.save(live)
                except OSError:
                    log.exception("%s: its git reading could not be written", live.id)

    @staticmethod
    def _read_past_end(s: Session, now: datetime) -> str | None:
        """`s`'s `record_end` where a reading begun at `now` is past it (`work.begun_past`), else None."""
        at = work_mod.end_at(s)
        return work_mod.record_end(s) if at is not None and work_mod.begun_past(now, at) else None

    async def _derive_reports(self, now: datetime) -> None:
        """A detached task: log a failure, never let it vanish silently, and announce what changed
        (the tick's own push has been and gone by the time this finishes)."""
        try:
            await self._derive_reports_inner(now)
        except Exception:  # noqa: BLE001
            log.exception("deriving reports failed")
        finally:
            await self._push_changes()

    async def _derive_reports_inner(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Fill in the report channels the session did not declare (design §4.8, §9 invariant 10):
        its branch, the PRs from it, and the ledger rows those PRs put on main. Every entry is
        marked `derived`, so a declaration stands whatever this finds — the record refuses the
        write, which is why a refusal is not an error. Runs off the branch `_refresh_git` already
        read, on its own slow cadence, and never blocks the tick on a failure.

        What is checked out in a directory is derived only for the record that *holds* that
        directory now (TD-034, `reports.holds_directory`) — a worktree is reused run after run, and
        an exited predecessor sharing the `dir` would otherwise be credited with its successor's
        branch and PRs. Every record keeps the `pending`-by-PR re-check, which is attributed by a PR
        the record itself claimed, so a merge still lands on a worker that has since exited
        (TD-032).

        A branch-only claim the session has moved off is looked up one last time by the branch it
        came from and then *retired* if that branch never grew a PR (TD-045): nothing else could
        ever remove one — the re-check above works by PR number, the upsert has no delete branch,
        and invariant 10 only replaces a derived entry when the session declares the same reference
        — and a permanent false `claimed` is exactly what the idle-with-open-work send fires on."""
        if self.mode == "node" and not self.home_reachable():
            # `progress` and `findings` are the home's (§4.4a, step 4b.2): a claim written to the
            # replica is overwritten on reconnect and was never checked against the siblings' leases.
            return
        designs = queue_mod.finished_designs(self._repos)
        if self.mode == "home":
            self._retire_finished_designs(now, designs)
        holders = reports.holds_directory(self.sessions.values())
        due: list[tuple[Session, str | None, list[tuple[str, int]], list[tuple[str, str | None]]]] = []
        for s in self.sessions.values():
            if not s.dir or s.state == "closed" or not adapters.has_agent(s.adapter):
                continue  # no claim is derived for a record with no agent (§4.3, §4.4 *Repo facts*)
            if now - self._derived_at.get(s.id, datetime.min.replace(tzinfo=UTC)) <= DERIVE_EVERY:
                continue
            branch = (s.git or {}).get("branch") if s.id in holders else None
            pending = [e for e in s.progress if e.source != "declared" and e.status == "claimed" and e.pr]
            # …and a declared claim's `review_pr` (TD-150), re-checked by number, so a merge or a close
            # clears it after the session has moved to its next branch
            reviews = [
                (e.ref, e.review_pr)
                for e in s.progress
                if e.source == "declared" and e.status == "claimed" and e.review_pr and not e.pr
            ]
            # Branch-only claims from a branch this record is no longer on (TD-045). Only for a
            # record that still holds its directory: what is checked out elsewhere says nothing
            # about this one, and an exited worker's claims are its history, not a live question.
            left = (
                [(e.ref, e.branch) for e in s.progress if _is_branch_claim(e) and e.branch != branch]
                if s.id in holders
                else []
            )
            if not branch and not pending and not left and not reviews:
                continue
            due.append((s, branch, [(e.ref, e.pr) for e in pending if e.pr], left, reviews))
        if not due:
            return
        results = await asyncio.gather(
            *(
                # the ledger path the client read from the repo's config at create (design §5
                # `ledger:`), else the default — the record's own, never a re-read of `.shiftlead.yml`
                asyncio.to_thread(
                    reports.derive,
                    s.dir,
                    branch,
                    pend,
                    s.ledger or reports.LEDGER_DEFAULT,
                    left,
                    reviews,
                    # the repo, only where its ids carry a short name (§4.4); a main checkout's record has no `repo`
                    *([s.repo or s.dir] if len(entryid.prefixes_of(s.repo or s.dir)) > 1 else []),
                )
                for s, branch, pend, left, reviews in due
            ),
            return_exceptions=True,
        )
        for (s, _branch, _pending, _left, _reviews), result in zip(due, results, strict=True):
            self._derived_at[s.id] = now
            live = self.sessions.get(s.id)
            if live is None:
                continue
            if isinstance(result, BaseException):
                log.warning("deriving reports for %s failed: %s", s.id, result)
                continue
            progress, findings, retire = result
            if self.mode == "node":
                # sent to the home as the derived reports they are; the home's push brings them back
                await self._send_derived(live, progress, findings, retire)
                continue
            # a finished design's derived claim is never written (§4.8 *A finished design lets go of its derived claim*)
            progress = _without_finished_designs(progress, designs(live))
            # Lists, not generators: these upserts are the write, and `any()` over a generator
            # would stop at the first change and silently drop every later entry (review 2026-09-11).
            applied = [live.report_progress(e) for e in progress] + [live.report_finding(e) for e in findings]
            # a refused derived entry still leaves its PR beside a declared claim (TD-150)
            applied += [live.note_review(e) for e in progress]
            changed = any(applied) | live.retire_branch_claims(retire)
            if changed:
                self.store.save(live)

    def _retire_finished_designs(self, now: datetime, designs: Callable[[Any], frozenset[str]]) -> None:
        """At the home, on `DERIVE_EVERY` (§4.8 *A finished design lets go of its derived claim*, TD-1725): retire a
        derived claim with no PR on an entry whose design is done from every record the derive pass reaches —
        the home's own and each node's (`self.remote`, a pass of its own on this clock, since the derive loop walks
        `self.sessions` alone) — whether or not the record has anything else to derive. A record with no `dir`, a
        `closed` one and one with no agent are passed over, as the derive loop passes them; the delete is
        `retire_branch_claims`', whatever branch the record is on. A node's record is saved as `_take_derived`
        saves it; `_derive_reports` pushes what changed."""
        if now - self._designs_retired_at <= DERIVE_EVERY:
            return
        self._designs_retired_at = now
        recs = [*self.sessions.values(), *(s for host in list(self.remote) for s in list(self.remote[host].values()))]
        for s in recs:
            if not s.dir or s.state == "closed" or not adapters.has_agent(s.adapter):
                continue
            if s.retire_branch_claims(designs(s)):
                try:
                    self._save(s)
                except OSError as e:  # one record's disk never stops the pass; the next one saves it again
                    log.warning("retiring %s's finished-design claim was not saved: %s", s.id, e)

    async def _refresh_model(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """The model each live agent session is running (TD-031, design §4.2a). The hook reports it
        at SessionStart and on a `/model` switch; this is the cross-check and the fallback for a
        session that started before the hook carried one — a read of the transcript's tail, in a
        thread, on its own cadence. An adapter that cannot tell leaves the field alone."""
        due = []
        waiting = False  # a record whose own clock has not come round
        for s in self.sessions.values():
            if not (s.adapter_id and s.dir) or s.state == "closed":
                continue
            if now - self._model_checked.get(s.id, datetime.min.replace(tzinfo=UTC)) <= MODEL_EVERY:
                waiting = True
                continue
            try:
                fn = getattr(adapters.get(s.adapter), "model_in_use", None)
            except KeyError:
                fn = None
            if fn:
                due.append((s, fn))
        if not due:
            if waiting:  # a tick between two looks is neither a failure nor a success (§4.4)
                steps.step_not_due()
            return
        results = await asyncio.gather(
            *(asyncio.to_thread(fn, str(s.adapter_id), Path(s.dir), s.profile) for s, fn in due),
            return_exceptions=True,
        )
        for (s, _), result in zip(due, results, strict=True):
            self._model_checked[s.id] = now
            live = self.sessions.get(s.id)
            if live is None or isinstance(result, BaseException) or not result:
                continue
            if live.model != result:
                live.model = str(result)
                agent_common.write_model_file(live)  # the commit hook's trailer follows it (§4.2, TD-638)
                self.store.save(live)

    async def _refresh_context(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Each unattended record's context reading (design §4.3 `context`, §6 rule 5, TD-190): the
        adapter's read of the transcript's tail, in a thread, once per CONTEXT_EVERY. An attended
        session is a person's, and they can see their own context; an adapter that cannot tell
        leaves the field as it was."""
        every = agent_common.CONTEXT_EVERY
        due = []
        waiting = False  # a record whose own clock has not come round
        for s in self.sessions.values():
            if not (s.unattended and s.adapter_id and s.dir) or s.state == "closed":
                continue
            if now - self._context_checked.get(s.id, datetime.min.replace(tzinfo=UTC)) <= every:
                waiting = True
                continue
            try:
                fn = getattr(adapters.get(s.adapter), "context", None)
            except KeyError:
                fn = None
            if fn:
                due.append((s, fn))
        if not due:
            if waiting:  # a tick between two looks is neither a failure nor a success (§4.4)
                steps.step_not_due()
            return
        results = await asyncio.gather(
            *(asyncio.to_thread(fn, str(s.adapter_id), Path(s.dir), s.profile) for s, fn in due),
            return_exceptions=True,
        )
        for (s, _), result in zip(due, results, strict=True):
            self._context_checked[s.id] = now
            live = self.sessions.get(s.id)
            if live is None or not isinstance(result, dict) or not result.get("tokens"):
                continue
            reading = {"tokens": int(result["tokens"]), "at": result.get("at"), "window": result.get("window")}
            if live.context != reading:
                live.context = reading
                self.store.save(live)

    async def _refresh_shells(self, now: datetime, panes: Mapping[str, Any]) -> None:  # noqa: C901 — TD-3734
        """Each idle record's background shell tasks (design §4.2 *A background shell task*, §4.3
        `background`, TD-766): every tick, for each record of this host that is `idle`, attended or
        not, with no live subagent and a pane in `panes` (the tick's list, keyed by the record's id),
        whose adapter has `background` — read off the loop with the pane's pid. `shells` is written
        with `since` kept for a task (`pid`, `start`) seen before, and `shells_at` moves to `now` while
        one is within `SHELL_WAIT`, never back. Any other record, and a read that cannot tell (None),
        keeps its last reading. The record is pushed when its list changes, and saved then, or once a
        `SHELLS_SAVE_EVERY` while only `shells_at` moves."""
        due = []
        for s in self.sessions.values():
            pane = panes.get(s.id)
            if s.state != "idle" or s.host != self.host or pane is None or agent_common.subagents_live(s, now):
                continue
            try:
                fn = getattr(adapters.get(s.adapter), "background", None)
            except KeyError:
                fn = None
            if fn and getattr(pane, "pane_pid", 0) > 1:
                due.append((s, fn, int(pane.pane_pid)))
        if not due:
            return
        results = await asyncio.gather(
            *(asyncio.to_thread(fn, pid, self.proc) for _, fn, pid in due), return_exceptions=True
        )
        changed = False
        at = now.isoformat()
        for (s, _, _), result in zip(due, results, strict=True):
            if isinstance(result, BaseException):
                log.warning("%s: the background-shell read failed: %r", s.id, result)
                continue
            live = self.sessions.get(s.id)
            # read again after the thread: a turn, or a subagent's foreground call, may have begun under it
            if live is None or live.state != "idle" or agent_common.subagents_live(live, now):
                continue
            if not isinstance(result, list):
                continue
            was = {(sh.get("pid"), sh.get("start")): sh.get("since") for sh in live.shells if isinstance(sh, dict)}
            shells = [
                {
                    "pid": t.get("pid"),
                    "start": t.get("start"),
                    "cmd": str(t.get("cmd") or ""),
                    "since": was.get((t.get("pid"), t.get("start"))) or at,
                }
                for t in result
                if isinstance(t, dict)
            ]
            moved = shells != live.shells
            live.shells = shells
            if agent_common.shells_live(live, now) and (not live.shells_at or _parse(live.shells_at) < now):
                live.shells_at, moved_at = at, True
            else:
                moved_at = False
            # `shells_at` moves every tick in memory; on disk once a `SHELLS_SAVE_EVERY` unless the list moved
            last = self._shells_saved.get(s.id)
            if moved or (moved_at and (last is None or now - last >= SHELLS_SAVE_EVERY)):
                self.store.save(live)
                self._shells_saved[s.id] = now
            changed = changed or moved
        if changed:
            await self._push_changes()

    async def _refresh_links(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Each live record's printed URLs (design §4.2 *The record's `links`*, §4.3 `links`, TD-543): the
        adapter's read of the transcript from the record's cursor, in a thread, once per LINKS_EVERY,
        attended records too. A URL is kept once at its newest time, newest first, `RECENT_LINKS` of
        them; the cursor starts again at 0 for a new tool session. An adapter without the read, or a
        read that fails, leaves the field as it was."""
        every = agent_common.LINKS_EVERY
        due = []
        waiting = False  # a record whose own clock has not come round
        for s in self.sessions.values():
            if not (s.adapter_id and s.dir) or s.state == "closed":
                continue
            if now - self._links_checked.get(s.id, datetime.min.replace(tzinfo=UTC)) <= every:
                waiting = True
                continue
            try:
                fn = getattr(adapters.get(s.adapter), "links", None)
            except KeyError:
                fn = None
            if fn:
                tool, cursor = self._links_cursor.get(s.id, ("", 0))
                due.append((s, fn, str(s.adapter_id), cursor if tool == s.adapter_id else 0))
        if not due:
            if waiting:  # a tick between two looks is neither a failure nor a success (§4.4)
                steps.step_not_due()
            return
        results = await asyncio.gather(
            *(asyncio.to_thread(fn, tool, Path(s.dir), s.profile, cursor=cursor) for s, fn, tool, cursor in due),
            return_exceptions=True,
        )
        for (s, _, tool, _), result in zip(due, results, strict=True):
            self._links_checked[s.id] = now
            live = self.sessions.get(s.id)
            if live is None or not isinstance(result, tuple) or len(result) != 2:
                continue
            found, cursor = result
            self._links_cursor[s.id] = (tool, int(cursor))
            newest: dict[str, str] = {}
            for x in [*live.links, *({"url": k.url, "at": k.at or ""} for k in found)]:
                url, at = str(x.get("url") or ""), str(x.get("at") or "")
                if url and (url not in newest or at > newest[url]):
                    newest[url] = at
            merged = [
                {"url": u, "at": a or None} for u, a in sorted(newest.items(), key=lambda kv: kv[1], reverse=True)
            ][:RECENT_LINKS]
            if merged != live.links:
                live.links = merged
                self.store.save(live)

    async def _refresh_prompts(self, now: datetime) -> None:  # noqa: C901 — TD-3734
        """Each live record's prompts (design §4.2 *The record's `prompts`*, §4.3 `prompts`, TD-976): the
        adapter's read of the transcript from the record's own cursor, in a thread, once per LINKS_EVERY as
        `links` is, attended records too, and on the tick after a hook reported a prompt or the main
        thread's turn end. The merge is `merge_prompts`; a new tool session starts the list and the cursor
        again. An adapter without the read, or a read that fails, leaves the field as it was."""
        every = agent_common.LINKS_EVERY
        due = []
        waiting = False  # a record whose own clock has not come round
        for s in self.sessions.values():
            if not (s.adapter_id and s.dir) or s.state == "closed":
                continue
            checked = self._prompts_checked.get(s.id, datetime.min.replace(tzinfo=UTC))
            if s.id not in self._prompts_due and now - checked <= every:
                waiting = True
                continue
            try:
                fn = getattr(adapters.get(s.adapter), "prompts", None)
            except KeyError:
                fn = None
            if fn:
                tool, cursor = self._prompts_cursor.get(s.id, ("", 0))
                due.append((s, fn, str(s.adapter_id), tool, cursor if tool == s.adapter_id else 0))
        if not due:
            if waiting:  # a tick between two looks is neither a failure nor a success (§4.4)
                steps.step_not_due()
            return
        for s, *_ in due:
            self._prompts_due.discard(s.id)
        results = await asyncio.gather(
            *(asyncio.to_thread(fn, aid, Path(s.dir), s.profile, cursor=cursor) for s, fn, aid, _, cursor in due),
            return_exceptions=True,
        )
        for (s, _, aid, tool, cursor), result in zip(due, results, strict=True):
            self._prompts_checked[s.id] = now
            live = self.sessions.get(s.id)
            if live is None or not isinstance(result, tuple) or len(result) != 3:
                continue
            found, leading, after = result
            self._prompts_cursor[s.id] = (aid, int(after))
            held = [] if tool and tool != aid else live.prompts  # a new tool session starts the list again
            # a cursor past the file's end was read from 0: its leading text is no reply to what the record holds
            merged = merge_prompts(held, found, leading, live.sends, from_start=cursor == 0 or after < cursor)
            if merged != live.prompts:
                live.prompts = merged
                self.store.save(live)

    async def _refresh_usage(self) -> None:
        """Ask each account a live agent session's profile names for its usage, once per account
        (§4.2a, TD-122), in a thread, and only on demand (§4.4 *Usage*, TD-233 slice 3): when its
        reading is older than `USAGE_FRESH`, at most once per `USAGE_FRESH`, and not for
        `USAGE_COOL` after a 429. A fetch failure keeps the last answer and never gates anything
        (design §6).
        Then the `limited` rule: an interactive session on a profile at 100% of a window shows
        `limited` with the reset time, and goes back to what it was once the window resets."""
        try:
            await self._refresh_usage_inner()
        except Exception:  # noqa: BLE001 — a detached task: log, never let it vanish silently
            log.exception("usage refresh failed")
        finally:
            await self._push_changes()

    def _usage_live(self) -> list[Session]:
        """The records whose profile has a reading: this host's live tool sessions. The quota poll and
        the spend pass read the same list, or one would drop what the other writes."""
        return [
            s
            for s in self.sessions.values()
            if s.kind == "interactive" and adapters.has_agent(s.adapter) and not is_ended(s)
        ]

    def _usage_remote_live(self) -> list[Session]:
        """The nodes' live tool sessions, as this home holds them: shown on the chip by what they
        report (§4.4 *A node's sessions report to their node*, TD-233 slice 2), never asked for
        here, since the credentials are the node's, and never marked `limited` here, a node-owned
        field."""
        return [
            s
            for recs in self.remote.values()
            for s in recs.values()
            if s.kind == "interactive" and adapters.has_agent(s.adapter) and not is_ended(s)
        ]

    def _usage_theirs(self, here: set[str]) -> list[tuple[Session, str]]:
        """The nodes' live sessions this home shows, each with the account key its node reported it
        under, for the poll and the spread alike. A reading is per profile and the chip per account,
        so one profile carries one account's: a profile a session here runs under (`here`) is this
        host's own, and one two nodes key to two accounts goes to the first by host, never to both,
        or the reading would flip between them on every pass."""
        claimed: dict[str, str] = {}
        out: list[tuple[Session, str]] = []
        for s in sorted(self._usage_remote_live(), key=lambda r: (r.host, r.id)):
            key = self._usage_remote_keys.get((s.host, s.profile))
            if s.profile in here or key is None or claimed.setdefault(s.profile, key) != key:
                continue
            out.append((s, key))
        return out

    async def _refresh_usage_inner(self) -> None:  # noqa: C901 — TD-3733
        live = self._usage_live()
        # A metered profile is never polled (§4.2a): its reading is the spend pass's sum, and the cap
        # rule below skips it by its billing, read before the windows (TD-151)
        metered = {p for _, p in await asyncio.to_thread(_metered_of, {(s.adapter, s.profile) for s in live})}
        mono = time.monotonic()
        # One poll per account, never per profile (§4.2a, TD-122): four profiles split by role on
        # one login asked four times, and the endpoint answered `rate_limited` to all of them.
        groups: dict[str, list[str]] = {}  # account key → the live profiles sharing it
        meta: dict[str, dict[str, str]] = {}  # account key → what the chip names it by
        ask: dict[str, tuple[Any, str]] = {}  # account key → (usage_for, the profile asked through)
        for s in live:
            ad = adapters.find(s.adapter)
            fn = getattr(ad, "usage_for", None)
            if not fn or s.profile in metered:
                continue
            key, account = _usage_key(ad, s.adapter, s.profile)
            profs = groups.setdefault(key, [])
            if s.profile not in profs:
                profs.append(s.profile)
            meta.setdefault(key, {"account": account, "tool": str(getattr(ad, "label", "") or s.adapter)})
            ask.setdefault(key, (fn, s.profile))
        # a node's session is kept and shown while its node reports it, and never asked for here;
        # the key of a node's profile no live session of that node runs under any more is forgotten
        remote_live = {(s.host, s.profile) for s in self._usage_remote_live()}
        for pair in [p for p in self._usage_remote_keys if p not in remote_live]:
            del self._usage_remote_keys[pair]
        for s, key in self._usage_theirs({s.profile for s in live}):
            ad = adapters.find(s.adapter)
            account = key.split(":", 1)[1]
            profs = groups.setdefault(key, [])
            if s.profile not in profs:
                profs.append(s.profile)
            meta.setdefault(key, {"account": account, "tool": str(getattr(ad, "label", "") or s.adapter)})
        for key, profs in groups.items():
            self._usage_seed(key, profs)
        due: dict[str, tuple[Any, str]] = {}
        whole: dict[str, Any] | None = None  # the settings, read once and only for a young reading
        for key, profs in groups.items():
            if key not in ask:
                continue
            wait = self._usage_wait.get(key, agent_common.USAGE_FRESH)
            if mono - self._usage_checked.get(key, -wait) < wait:
                continue
            if not self._usage_young(key):
                due[key] = ask[key]
            elif mono - self._usage_only_at.get(key, float("-inf")) >= agent_common.USAGE_ONLY_EVERY:
                # once an hour for a window only the endpoint gives, by this clock and not the
                # window's `at`, which never moves if the endpoint stops naming it
                whole = settings_mod.load() if whole is None else whole
                if self._usage_only_due(key, profs, whole):
                    self._usage_only_at[key] = mono
                    due[key] = ask[key]
        changed = False
        if due:
            results = await asyncio.gather(
                *(asyncio.to_thread(fn, prof) for fn, prof in due.values()), return_exceptions=True
            )
            for key, r in zip(due, results, strict=True):
                self._usage_checked[key] = mono
                if (merged := self._usage_reading(key, r)) is not None:
                    self._usage_acct[key] = merged
        # every profile sharing an account carries its reading — windows, `fetched`, `reason` alike
        for key, profs in groups.items():
            if (acct := self._usage_acct.get(key)) is None:
                continue
            reading = {**acct, **meta[key]}
            for prof in profs:
                if self._usage.get(prof) != reading:
                    self._usage[prof] = reading
                    changed = True
                    await self._broadcast({"event": "usage", "profile": prof, "usage": reading})
        if changed:
            self.usage_store.save(self._usage)  # once for the batch: the file is whole either way
        # Only profiles a live session is running under are shown (TD-073, Paul 2026-09-19): one
        # account in use is one chip, and last night's profile does not sit in the top bar all day.
        # a node's account is kept while its session lives, shown or not (a profile a session here
        # runs under, or one a second node keys to another account), since the home sends it back
        keyed = {k for (h, p), k in self._usage_remote_keys.items()}
        for key in [k for k in self._usage_acct if k not in groups and k not in keyed]:
            self._usage_acct.pop(key, None)
            self._usage_checked.pop(key, None)
            self._usage_wait.pop(key, None)
            self._usage_only_at.pop(key, None)
        # …and a node's profile, restored from `usage.json` at the start and not keyed since, keeps
        # what it held while a live session of a node runs under it: its first report is merged onto
        # it (`_usage_seed`). Only until then — a profile keyed or dropped once is shown by the rule.
        self._usage_restored -= {p for _, p in self._usage_remote_keys}
        waiting = {s.profile for s in self._usage_remote_live()} & self._usage_restored
        shown = {p for profs in groups.values() for p in profs} | metered | waiting
        if dropped := [p for p in self._usage if p not in shown]:
            for prof in dropped:
                self._usage.pop(prof, None)
                self._usage_restored.discard(prof)
                await self._broadcast({"event": "usage", "profile": prof, "usage": None})
            self.usage_store.save(self._usage)
        self._usage_limits(live, metered)
        await self._push_usage_readings()

    def _hook_lift_due(self, s: Session, metered: set[str]) -> bool:
        """Whether a reading with no cap may lift `s`'s `limited` (design §4.2, TD-1748): always, but for one a
        hook set, which only a reading fetched after it lifts, since an older one cannot have seen the cap the
        tool met. A metered profile has no cap to wait for; a profile with no timed reading waits
        `USAGE_FRESH`, the poll's own age for a reading, and then lifts, since none will come."""
        if s.limited_hook_at is None or s.profile in metered:
            return True
        try:
            at = agent_common._parse(s.limited_hook_at)
        except (TypeError, ValueError):  # a mark that names no time: nothing to wait for
            return True
        fetched = (self._usage.get(s.profile) or {}).get("fetched")
        try:
            return agent_common._parse(str(fetched)) > at
        except (TypeError, ValueError):  # no reading, or one with no time: none will say more
            return (datetime.now(UTC) - at).total_seconds() >= agent_common.USAGE_FRESH

    def _usage_limits(self, live: list[Session], metered: set[str]) -> bool:  # noqa: C901 — TD-3734
        """The `limited` rule over the readings `_usage` holds (§4.2), for the poll and for a report
        between polls alike (TD-233 slice 2): a session's cap is marked when it is read, not on the
        next poll. A `limited` a modal screen rule set is never lifted: only its screen ends it (§4.3). A
        `scheduled` record is passed by: it has no turn for a cap to stop, and `limited` with no pane reads
        `gone` (TD-3573). Says whether any record moved."""
        moved = False
        for s in live:
            if s.state == "scheduled":
                continue
            found = None if s.profile in metered else agent_common.cap_window(self._usage.get(s.profile))
            cap = found[0] if found else None
            if found and s.state == "limited" and s.limited_hook_at is not None:
                # a hook's `limited` the poll now reads a cap under: the spell's reset (§4.2, TD-1748)
                if found[1] is not None and s.limited_reset is None:
                    s.limited_reset = found[1].isoformat().replace("+00:00", "Z")
                    self.store.save(s)
                    moved = True
            elif found and s.state not in ("limited", "needs-you"):
                # the tool's own endpoint, not the screen: reported, so `hook` (design §9 invariant 4)
                s.limited_hook_at = None
                self._pre_limited[s.id] = s.state
                s.set_state("limited", confidence="hook", pending=Pending(kind="limit", text=found[0]))
                if found[1] is not None:  # the spell's reset, read once (§4.3, TD-1474)
                    s.limited_reset = found[1].isoformat().replace("+00:00", "Z")
                self.store.save(s)
                moved = True
            elif not cap and s.state == "limited" and s.pending and s.pending.kind == "limit":
                if agent_common.limit_is_modal(s, adapters.find(s.adapter)):
                    continue  # the record's own tail is the authority: a restart forgets nothing
                if not self._hook_lift_due(s, metered):
                    continue  # a hook's `limited` waits for a reading taken after it (TD-1748)
                hooked, s.limited_hook_at = s.limited_hook_at is not None, None
                if s.confidence == "scraped":
                    # a screen rule's `limited` goes back to what the verdict replaced, as `_screen_gone` does
                    saved = self._hook_state.pop(s.id, None)
                    if saved is None or saved[0] != "limited":
                        self._pre_limited.pop(s.id, None)  # no poll's mark comes back with it: spent
                    if saved is None or (saved[2] == "hook" and s.id not in self._last_hook):
                        s.set_state("idle", confidence="scraped")
                    else:
                        s.set_state(saved[0], confidence=saved[2], pending=saved[1])
                else:
                    # back to what it was (idle stays idle: no hook will come to correct a wrong `working`); a
                    # hook's `limited` ended a turn, so the composer waits: `idle`, read from the record (TD-1750);
                    # what it was is memory alone, so after a restart `idle`, which a working session's next hook
                    # corrects, where a wrong `working` would read `stalled?` (§4.2, TD-1798)
                    back = self._pre_limited.pop(s.id, "idle")
                    s.set_state("idle" if hooked else back, confidence="hook")
                self.store.save(s)
                moved = True
        return moved

    def _usage_only_due(self, key: str, profs: list[str], whole: dict[str, Any]) -> bool:
        """Whether a young reading still wants the endpoint, for a window only it gives (§4.4
        *Usage*, TD-233 slice 2): once per `USAGE_ONLY_EVERY` while the account reports and a
        reserve of a profile on it names the window, or the window stood within ten points of
        its cap."""
        watched = {str(label) for p in profs for label in self._gate_reserves(whole, p) or {}}
        return usage_mod.asked_only_due(
            self._usage_acct.get(key), datetime.now(UTC), agent_common.USAGE_ONLY_EVERY, watched
        )

    async def _usage_spread(self, key: str) -> None:
        """The account's reading copied under every live profile sharing it, pushed and written
        when it moved (the refresh's own step, for a reading a report changed between polls)."""
        acct = self._usage_acct.get(key)
        if acct is None:
            return
        changed = False
        mine = [
            (s, _usage_key(ad, s.adapter, s.profile))
            for s in self._usage_live()
            if getattr(ad := adapters.find(s.adapter), "usage_for", None)
        ]
        theirs = [(s, (k, k.split(":", 1)[1])) for s, k in self._usage_theirs({s.profile for s in self._usage_live()})]
        for s, (k, account) in [*mine, *theirs]:
            if k != key:
                continue
            ad = adapters.find(s.adapter)
            reading = {**acct, "account": account, "tool": str(getattr(ad, "label", "") or s.adapter)}
            if self._usage.get(s.profile) != reading:
                self._usage[s.profile] = reading
                changed = True
                await self._broadcast({"event": "usage", "profile": s.profile, "usage": reading})
        if changed:
            self.usage_store.save(self._usage)

    def _usage_young(self, key: str) -> bool:
        """Whether the account's reading is younger than `USAGE_FRESH` by its own time (§4.4
        *Usage*, TD-233 slice 3): an account whose reading is fresh is not asked, whatever put
        it there. A reading with no readable time is not young, nor is one stamped ahead of the
        clock: a clock that stepped back must not hold the poll off for as long as it is behind
        (`_usage_checked`, seeded at now for such a reading, still waits one period)."""
        try:
            age = (datetime.now(UTC) - _parse(str((self._usage_acct.get(key) or {}).get("fetched")))).total_seconds()
        except (ValueError, TypeError):
            return False
        return 0 <= age < agent_common.USAGE_FRESH

    def _usage_seed(self, key: str, profs: list[str], strict: bool = False) -> None:
        """An account the poll has not met since the agent started takes its reading, and its
        poll's allowance, from the newest reading its profiles hold (TD-087, TD-122): a restart
        keeps the chip and does not ask sooner than `fetched + USAGE_FRESH`. A reading with no
        readable time is polled at once. `strict`, for a node's account: a held reading that
        names no account is not taken, since the profile's name here may be another login's."""
        # only a reading of this account: a node's profile can change hands between two accounts
        account = key.split(":", 1)[-1]
        held = [
            r
            for p in profs
            if isinstance(r := self._usage.get(p), dict)
            and str(r.get("account") or ("" if strict else account)) == account
        ]
        if key not in self._usage_acct and held:
            newest = max(held, key=lambda r: str(r.get("fetched") or ""))
            self._usage_acct[key] = {k: v for k, v in newest.items() if k not in ("account", "tool")}
        first = key not in self._usage_checked
        if first and (seen := [m for r in held if (m := _usage_checked_at(r)) is not None]):
            self._usage_checked[key] = max(seen)
        # …and so does a cool-off (TD-233 slice 3): a promote inside the hour after a 429 does not
        # ask at once because the held reading's `fetched` is old
        if first and key not in self._usage_wait:
            left = [s for r in held if (s := _cool_left(r)) is not None]
            if left and max(left) > 0:
                self._usage_checked[key] = time.monotonic()
                self._usage_wait[key] = max(left)

    def _usage_reading(self, key: str, r: Any) -> dict[str, Any] | None:
        """One poll's answer folded into what this account already had (TD-087, TD-122: `key` is
        the account's, so a backoff holds every profile on it), or None when nothing changed and
        nothing need be said.

        An adapter now answers with a **reason** rather than a silence: `ok` with the windows,
        or `rate_limited` / `no_credentials` / `no_profile` / `error` with none. A reading is
        replaced only by a newer reading — a failure **keeps the last one**, with the reason
        beside it, because *the chip went out* and *the allowance is spent* are different things
        to a person and a five-hour window does not change while we are refused. The backoff is
        set here too: a 429 waits `USAGE_COOL`, or the endpoint's own `Retry-After` when that is
        longer (TD-233 slice 3; the doubling it replaced could not learn a window the endpoint
        never names, TD-231); any other answer, good or bad, goes back to the ordinary cadence,
        since only a 429 is the endpoint telling us to ask less often."""
        if isinstance(r, BaseException):
            r = {"reason": "error", "detail": f"{type(r).__name__}: {r}"[:200]}
        elif not isinstance(r, dict):
            r = {"reason": "error"}
        reason = str(r.get("reason") or ("ok" if r.get("windows") is not None else "error"))
        if reason == "rate_limited":
            after = r.get("retry_after")
            # a fixed hour, and the endpoint's own word only where it is longer: it answered with
            # `Retry-After` 0 or none while refusing for six hours (TD-231), so a shorter word is
            # not believed, and a longer one is kept, never capped
            cool = agent_common.USAGE_COOL
            self._usage_wait[key] = max(float(after), cool) if isinstance(after, int | float) else cool
            until = datetime.now(UTC) + timedelta(seconds=self._usage_wait[key])
        else:
            self._usage_wait.pop(key, None)
        was = self._usage_acct.get(key) or {}
        if was.get("reason") != reason:
            # once per change of reason, never per poll: a 429 every five minutes is one line — with
            # the adapter's cause beside it, so the next look has the status or the exception (TD-1589)
            cause = f" — {r['detail']}" if isinstance(r.get("detail"), str) and r["detail"] else ""
            log.info("usage for account %s: %s (was %s)%s", key, reason, was.get("reason") or "no reading yet", cause)
        if reason == "ok":
            # merged with what the account's sessions reported, by the same rule (TD-233 slice 2)
            windows = usage_mod.clean_windows(r.get("windows"))
            fetched = r.get("fetched")
            at = fetched if isinstance(fetched, str) and fetched else now_iso()
            out = usage_mod.merge(was, windows, at=at, source="asked", fresh=True)
            out = {k: v for k, v in out.items() if k not in ("retry_after", "cool_until")} | {"reason": "ok"}
        else:
            out = {**{k: v for k, v in was.items() if k in ("windows", "fetched", "source", "by")}, "reason": reason}
            if isinstance(r.get("retry_after"), int | float):
                out["retry_after"] = r["retry_after"]
            if reason == "rate_limited":
                # when the cool-off ends, held in `usage.json` so a restart keeps it (`_usage_seed`)
                out["cool_until"] = until.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        return out if out != was else None

    def _reconcile(self, panes: dict[str, PaneInfo], tails: dict[str, list[str]], snapshot_at: datetime) -> None:
        """Every record against this tick's panes and tails. One that raises is logged with its id and the rest are
        read (§4.4 *One step's fault is not the tick's*, TD-3443); the tick ends, closes and types into none whose
        reading raised (`_unread`)."""
        unread: set[str] = set()
        for sid, event in self.events.drain():
            try:
                self._apply_event(sid, event, queued=True)
            except Exception as e:  # noqa: BLE001 — one event's fault costs its own record's reading alone
                log.exception("%s: a queued hook event could not be applied", sid)
                self._record_failed(sid, e)
                unread.add(sid)
        now = datetime.now(UTC)
        mono = time.monotonic()
        self._removed = {k: v for k, v in self._removed.items() if mono - v[1] < REMOVED_GUARD_SECONDS}
        self._dead_seen = {k: v for k, v in self._dead_seen.items() if k[0] in panes}  # a gone pane's wait is over
        for sid, s in list(self.sessions.items()):
            if sid in unread:
                continue
            try:
                self._reconcile_one(sid, s, panes, tails, snapshot_at, now)
            except Exception as e:  # noqa: BLE001 — one record's fault is never another's, nor the tick's
                self._record_failed(sid, e)
                unread.add(sid)
            else:
                self._record_read(sid)
        # tmux sessions with our prefix that we have no record of (created by hand, or the
        # store was lost): adopt them minimally as shells so they appear in the Org. A pane whose
        # create is still starting it is that create's, not a stranger's (TD-952). A tools shell's
        # (`ao--tools-…`, §4.2b) is adopted as one: `log: false`, named its id less `ao--`.
        for name, pane in panes.items():
            if name not in self.sessions and name not in self._starting and not self._is_removed_pane(name, pane):
                try:
                    self._adopt(name, pane, tails.get(name, []), now)
                except Exception as e:  # noqa: BLE001 — as a record's reading is
                    self._record_failed(name, e)
                    unread.add(name)
        self._unread = frozenset(unread)

    def _adopt(self, name: str, pane: PaneInfo, tail: list[str], now: datetime) -> None:
        s = Session(
            id=name,
            name=naming.adopted_name(name),
            kind="interactive",
            adapter="shell",
            dir="",
            host=self.host,
            log=not naming.is_tools(name),
        )
        s.created = datetime.fromtimestamp(pane.created, UTC).isoformat().replace("+00:00", "Z")
        self.sessions[name] = s
        self._mark_record(self.host, name)
        self._observe(s, pane, tail, now, self._oom_hits.get(name))

    def _reconcile_one(  # noqa: C901 — TD-3734
        self,
        sid: str,
        s: Session,
        panes: dict[str, PaneInfo],
        tails: dict[str, list[str]],
        snapshot_at: datetime,
        now: datetime,
    ) -> None:
        missing = adapters.find(s.adapter) is None
        if missing != s.adapter_missing:  # §4.3 *An adapter this host does not have* (TD-3443)
            log.warning("%s: its adapter %s is %s on this host", sid, s.adapter, "not available" if missing else "back")
            s.adapter_missing = missing
            self.store.save(s)
        if not missing and (lacks := adapters.tool_lacks(s.adapter)) != s.tool_lacks:
            s.tool_lacks = lacks
            self.store.save(s)
        if s.state == "closed":
            if s.closed_at and _parse(s.closed_at) + agent_common.CLOSED_KEEP < now and not _seat_stands(s):
                self._forget(sid)
            return
        if s.state == "scheduled":
            return  # no pane yet, by design (§6 *Start time*): the tick's start pass is its judge
        killed = self._killed_at.get(sid)
        if killed is not None and killed < snapshot_at:
            del self._killed_at[sid]  # this snapshot is newer than the kill: the guard is spent
            killed = None
        pane = panes.get(sid)
        if pane is not None and killed is not None:
            # The pane list was taken before the kill that ended this record, so it still lists
            # a tmux session that is gone. Observing it would set `pane` back to True and read a
            # state off the last screen — an `exited` record flipped back to `idle`, which then
            # refuses its own `remove` ("kill it first"). The window is the two `to_thread` hops
            # between the snapshot and here, and an RPC runs on the loop inside them (TD-063,
            # seen on a 3.12 CI runner 2026-09-17).
            return
        if pane is None:
            # A session created after the pane snapshot was taken is not judged by it.
            if _parse(s.created) + agent_common.CREATE_GRACE < snapshot_at and (s.state != "exited" or s.pane):
                if s.state != "exited" or s.ended is None:
                    s.ended = self._gone_ending(now)
                s.set_state("exited", confidence="tick")
                s.pane = False  # gone for good: killed, or the tmux server restarted (TD-023)
                self.store.save(s)
            return
        self._observe(s, pane, tails.get(sid, []), now, self._oom_hits.get(sid))

    async def _oom_pass(self, panes: dict[str, PaneInfo]) -> dict[str, str]:
        """Out of memory, from the kernel's own line (design §4.2 *A session the machine ended*, TD-2818): from the
        pane list alone, the dead panes with signal 9 and a dead time whose record does not yet hold a `signal`
        ending; where there are any, one bounded `journalctl` read in a thread, awaited; id → the matching line's
        time. A read that fails or matches nothing sets nothing, and is logged once a run."""
        want: dict[str, tuple[int, int]] = {}
        for sid, p in panes.items():
            if not (p.dead and p.dead_signal == 9 and p.dead_time):
                continue
            s = self.sessions.get(sid)
            if s is not None and s.state == "exited" and isinstance(s.ended, dict) and s.ended.get("how") == "signal":
                continue
            want[sid] = (p.pane_pid, p.dead_time)
        if not want:
            return {}
        since, until = killed_mod.oom_window([died for _, died in want.values()])
        try:
            text = await asyncio.to_thread(killed_mod.oom_read, since, until)
        except Exception:  # noqa: BLE001 — the kernel's word is an extra, never the tick's
            log.exception("reading the kernel log for OOM kills failed")
            text = None
        hits = killed_mod.oom_matches(text, want) if text else {}
        if len(hits) < len(want) and not self._oom_missed:
            self._oom_missed = True
            log.info(
                "no kernel OOM line for %s (journalctl missing, refused, past %ss, or no match): read as a signal "
                "alone; logged once a run",
                ", ".join(sorted(set(want) - set(hits))),
                agent_common.OOM_READ_S,
            )
        return hits

    def _log_pass(self, panes: dict[str, PaneInfo]) -> None:
        """Give a run log to every record with a pane in this snapshot, `log` true and no `run_log` (design §4.1 *An
        adopted session has a run log from its adoption*, §9 invariant 3, TD-2855): a session just adopted, one whose
        attempt failed or whose host agent stopped before its `run_log` was saved, one adopted before the rule. One
        detached pass at a time (`_log_task`, drained by the tests as `_prune_task` is), each record's attempt held
        in `_logging` from here to its end, a failed one waiting `LOG_RETRY`."""
        if self._log_task is not None and not self._log_task.done():
            return
        retry = agent_common.LOG_RETRY.total_seconds()
        mono = time.monotonic()
        todo: list[tuple[Session, PaneInfo]] = []
        for sid, pane in panes.items():
            s = self.sessions.get(sid)
            if s is None or not s.log or s.run_log or sid in self._starting or sid in self._logging:
                continue
            failed = self._log_failed.get(sid)
            if failed is not None and mono - failed < retry:
                continue
            self._logging.add(sid)
            todo.append((s, pane))
        if todo:
            self._log_task = asyncio.create_task(self._log_runs(todo))

    async def _log_runs(self, todo: list[tuple[Session, PaneInfo]]) -> None:
        for s, pane in todo:
            try:
                await self._log_one(s, pane)
            except Exception:  # noqa: BLE001 — one record's failure (a save, a read) never strands the batch's others
                self._log_failed[s.id] = time.monotonic()
                log.exception("%s: the adopted run log's attempt failed: tried again in a minute", s.id)
            finally:
                self._logging.discard(s.id)

    async def _log_one(self, s: Session, pane: PaneInfo) -> None:
        """One record's attempt (§4.1, TD-2855): **found**, the log the host agent's create opened (or an earlier
        adoption's) that the main pane still pipes to, recorded as it is; else **new**, a log stamped now, its
        scrollback written whole under the name, piped while the pane lives. Its `run_log` is set only if the record
        is still the one the attempt was for."""
        sid = s.id
        try:
            found = await asyncio.to_thread(_found_run_log, sid, pane)
        except OSError:
            log.debug("reading %s's run logs failed", sid, exc_info=True)
            return
        if found is not None:
            if self.sessions.get(sid) is s and not s.run_log:
                s.run_log = found
                self.store.save(s)
            return
        path = paths.runs_dir() / f"{sid}-{_log_stamp_now():%Y%m%dT%H%M%SZ}.log"
        part = path.with_name(path.name + ".part")
        if os.path.lexists(path) or os.path.lexists(part):
            return  # a name already there is never written into: a later tick, a later stamp
        held = {str(path), str(part)}
        # replaced, never changed in place: the sweep's thread copies it (`_prune_rules`' `log_live_now`)
        self._log_paths = self._log_paths | held
        try:
            made = await asyncio.to_thread(self._seed_run_log, pane, path, part)
        except Exception:  # noqa: BLE001 — a failed attempt is a log line and a retry, never a failed tick
            self._log_failed[sid] = time.monotonic()
            if sid in self._log_told:
                log.debug("%s: the adopted run log failed again", sid, exc_info=True)
            else:
                self._log_told.add(sid)
                log.exception("%s: the adopted run log failed: tried again in a minute", sid)
        else:
            if made and self.sessions.get(sid) is s:
                s.run_log = str(path)
                self.store.save(s)
        finally:
            self._log_paths = self._log_paths - held  # after `run_log` is set: the sweep's order (§4.1)

    def _seed_run_log(self, pane: PaneInfo, path: Path, part: Path) -> bool:
        """The new case, off the loop (§4.1, TD-2855): a live pane's pipe closed before any file is made; the
        scrollback written to `part` (made exclusively), dated to the window's last output and only then linked to
        the log's name; the live pane piped to it. False where a name is already there (nothing of another's
        touched); a failure removes the files this attempt made and raises. A dead pane is neither closed nor
        piped: tmux refuses it."""
        if pane.piped and not pane.dead:
            self.tmux.unpipe_pane_id(pane.pane_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            f = open(part, "xb")  # noqa: SIM115 — closed in the block below
        except FileExistsError:
            return False
        made = [part]
        try:
            with f:
                f.write(self.tmux.capture_scrollback(pane.pane_id))
            if pane.activity:
                os.utime(part, (pane.activity, pane.activity))  # `last_output` is the window's, not the adoption's
            try:
                os.link(part, path)
            except FileExistsError:
                part.unlink(missing_ok=True)
                return False
            made.append(path)
            part.unlink()
            if not pane.dead:
                self.tmux.pipe_pane_id(pane.pane_id, path)
        except Exception as e:
            for m in made:
                try:
                    m.unlink(missing_ok=True)
                except OSError as gone:
                    log.warning("could not remove %s after a failed run log (%s): %s", m, e, gone)
            raise
        return True

    def _gone_ending(self, now: datetime) -> dict[str, Any]:
        """The record's `ended` for a tmux session the tick found gone (§4.2, §4.5 row 5 (b), TD-490):
        when it was found, and — on the agent's first tick after a start, the previous run's last
        tick in `host.json` older than the create grace — since when nobody was looking."""
        found = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        ended: dict[str, Any] = {"how": "gone", "at": found, "found": found}
        prev = self._prev_last_tick
        if not self._ticked and isinstance(prev, str):
            with contextlib.suppress(ValueError):
                if now - _parse(prev) > agent_common.CREATE_GRACE:
                    ended["down_since"] = prev
        return ended

    def _note_tick(self, at: datetime) -> None:
        """`last_tick` in `host.json`, written each tick: the next run's measure of how long nobody
        was looking (§4.5 row 5 (b), TD-490). A failed write is a weaker ending, never a failed tick."""
        self._ticked = True
        self._host_rec["last_tick"] = at.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        try:
            self.host_store.save(self._host_rec, quiet=True)  # `last_tick` alone: no push made whole by it (TD-2588)
        except OSError:
            log.warning("could not write last_tick to %s", self.host_store.path)

    def _is_removed_pane(self, name: str, pane: PaneInfo) -> bool:
        """Is this the pane a recent `remove` killed (as a stale snapshot would still list it)? A
        pane born after the removed one is a new session and adopts normally (TD-021)."""
        rem = self._removed.get(name)
        if rem is None:
            return False
        created, _ = rem
        # `created` is tmux's `session_created`, whole seconds. Equal means "could be the same
        # pane", so it is skipped: a pane that was created, exited, observed, removed *and* had
        # its name reused inside one second is the only case this delays (until the guard
        # expires), and `None` (the pane was already gone at remove) is treated the same way.
        return created is None or pane.created <= created

    def _observe(self, s: Session, pane: PaneInfo, tail: list[str], now: datetime, oom: str | None = None) -> None:  # noqa: C901 — TD-3733
        adapter = adapters.find(s.adapter)
        tools = naming.is_tools(s.id)  # a tools shell: nothing of its pane is kept (§4.2b *The tools shell*)
        s.tail = [] if tools else [_clean(t) for t in tail]
        s.title = None if tools else _pane_title(adapter, pane.title)
        s.pane = True
        if s.run_log:
            with contextlib.suppress(OSError):
                mtime = datetime.fromtimestamp(Path(s.run_log).stat().st_mtime, UTC)
                s.last_output = mtime.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        if pane.dead:
            self._observe_dead(s, pane, oom)
        elif adapter is None:
            pass  # no reader of its screen here: the state stays what it was last read as (§4.3, TD-3443)
        elif adapter.state_source == "scraped":
            st = adapter.classify(pane, tail)
            if st and st != s.state:
                s.set_state(st, confidence="scraped")
        elif s.id in self._recheck and not s.pendings:
            # a screen rule's `needs-you` the emptied stack restored (§4.2 *Open prompts are a stack*, TD-950):
            # the rules are asked once, whatever the hook's freshness — the stack's own hook just made one fresh
            self._recheck.discard(s.id)
            explain = getattr(adapter, "explain", None)
            if s.state == "needs-you" and s.confidence == "scraped" and explain is not None and explain(s.tail) is None:
                s.set_state("idle", confidence="tick")
        elif (m := self._screen_verdict(s, adapter, now)) is not None:
            # Hook-fed adapter, screen rule fired, no fresher hook state: the labelled fallback
            pending = self._spell_pending(s, m)
            if s.state == m.state == "limited" and s.confidence == "hook":
                pass  # the poll's `limited` keeps its reset, pending and confidence (§4.3, TD-944)
            elif m.state != s.state or (pending and pending != s.pending):
                if not self._screen_held(s):  # what the verdict replaces, unless it is a verdict itself
                    self._hook_state[s.id] = (s.state, s.pending, s.confidence)
                s.set_state(m.state, confidence="scraped", pending=pending)
                if m.state == "limited" and s.limited_reset is None:
                    s.limited_reset = getattr(m, "resets", None)  # the spell's first tick reads it (§4.3, TD-1474)
        elif self._screen_gone(s, adapter, now):
            # The screen that set this state is gone and no hook has spoken since (TD-306): back to
            # what the last hook said, or `idle` when no hook has reported — not the scraped verdict
            # until the tool's next hook, which on a quiet session may be the next turn
            saved = self._hook_state.pop(s.id, None)
            if saved is None or (saved[2] == "hook" and s.id not in self._last_hook):
                s.set_state("idle", confidence="scraped")  # the launch's assumption is no hook's word
            else:
                s.set_state(saved[0], confidence=saved[2], pending=saved[1])
        elif self._title_verdict(s, adapter, pane, now):
            pass  # the tool's own title replaced the record's state (§4.2 *A title the tool writes its state into*)
        if not pane.dead and adapter is not None and adapter.state_source != "scraped" and not tools:
            self._stall_check(s, adapter, now)
        self.store.save(s)

    def _observe_dead(self, s: Session, pane: PaneInfo, oom: str | None) -> None:
        """A dead pane's ending (design §4.2 the `SessionEnd` row, *A session the machine ended*; TD-490, TD-2818).
        A signal writes `{how: signal, at: <dead time>, signal}` (with `oom` where the kernel's line matched),
        replacing a `pane` ending and a `tool` one (keeping its `reason`), never a `kill`, and a `signal` ending
        stays as it is. A pane with neither status nor signal is not judged for `DEAD_SETTLE` from when the agent
        first saw it dead: the record's state and ending stay as they were. Past that, or with a status, `{how:
        pane, code}` as before: the tool's own end, when its hook landed first, keeps its words."""
        key = (s.id, pane.created)
        prior = s.ended if s.state == "exited" and isinstance(s.ended, dict) else None
        how = prior.get("how") if prior else None
        if pane.dead_signal is not None:
            self._dead_seen.pop(key, None)
            s.exit_code = None
            if how in (None, "pane", "tool"):
                at = killed_mod.iso(pane.dead_time) if pane.dead_time else now_iso()
                ended: dict[str, Any] = {"how": "signal", "at": at, "signal": pane.dead_signal}
                if how == "tool" and prior and prior.get("reason"):
                    ended["reason"] = prior["reason"]
                if oom:
                    ended["oom"] = oom
                s.ended = ended
        else:
            if pane.dead_status is None:
                first = self._dead_seen.setdefault(key, time.monotonic())
                if time.monotonic() - first < agent_common.DEAD_SETTLE.total_seconds():
                    return  # not judged yet: tmux can show a pane dead before its status or signal
            else:
                self._dead_seen.pop(key, None)
            s.exit_code = pane.dead_status
            if prior is None:
                # the tool's own end, when its hook landed first, keeps its words (§4.2, TD-490)
                s.ended = {"how": "pane", "at": now_iso(), "code": pane.dead_status}
            elif how == "pane":
                s.ended["code"] = pane.dead_status  # tmux's status lags its dead flag, as `exit_code` does
        if s.state != "exited":
            s.set_state("exited", confidence="tick")

    @staticmethod
    def _spell_pending(s: Session, m: Any) -> Pending | None:
        """A verdict's pending, its *resets HH:MMZ* rewritten from the record's `limited_reset` while a
        `limited` spell holds one (design §4.3, TD-1474): a daily reset the rule recomputes each tick moves
        to tomorrow once passed, and the card, the routed lines and `seat_able` must read one time."""
        pending = m.pending
        if pending is None or m.state != "limited" or s.state != "limited" or not s.limited_reset:
            return pending
        if not getattr(m, "resets", None):
            return pending  # a rule that names no reset is given none (review of #3081)
        return dataclasses.replace(pending, text=screen_mod.resets_text(pending.text, _parse(s.limited_reset)))

    @staticmethod
    def _masked_hash(s: Session, adapter: Any) -> str:
        """A hash of the pane's painted text with the adapter's volatile rows masked (design §4.3 *An
        adapter names its volatile rows*, TD-1475): each row a `volatile_rows` regex matches, and every row
        after the last one `volatile_after` matches (a footer, a status line). An adapter naming none masks
        nothing."""
        rows = [screen_mod.painted_text(r) for r in s.tail]
        after = getattr(adapter, "volatile_after", None)
        if after and (hits := [i for i, r in enumerate(rows) if re.search(after, r)]):
            rows = rows[: hits[-1] + 1]
        pats = tuple(getattr(adapter, "volatile_rows", None) or ())
        rows = ["" if any(re.search(p, r) for p in pats) else r for r in rows]
        return hashlib.sha256("\n".join(rows).encode("utf-8", "replace")).hexdigest()[:16]

    def _stall_check(self, s: Session, adapter: Any, now: datetime) -> None:
        """The liveness cross-check (design §4.2, TD-1475), on every record the tick leaves `working`,
        whichever branch set it: `stalled?` once nothing is new for `STALL_AFTER` — the later of `screen_at`
        (the masked screen's last change) and `work_at` (the last work-naming hook event) — unless a tool call
        is open (`tool_open_at`, up to `OPEN_TOOL_CEILING`) or a subagent is live. A tick-read `stalled?`
        with something new is `working` again. `stalled_ticks` counts the ticks it has read `stalled?`."""
        h = self._masked_hash(s, adapter)
        stamp = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        moved = s.screen_hash is not None and h != s.screen_hash  # a first sight is no news
        if h != s.screen_hash or not s.screen_at:
            s.screen_hash, s.screen_at = h, stamp
        due = self._stall_due(s, now)
        worked = bool(s.work_at and s.since and s.work_at > s.since)
        if not worked and self._at_waiting_composer(s, adapter, now):
            # a tick's `working` or `stalled?` the screen shows ended: idle at the composer (§4.2, TD-1807)
            s.set_state("idle", confidence="tick")
        elif s.state == "working" and due:
            s.set_state("stalled?", confidence="tick")
        elif s.state == "stalled?" and s.confidence == "tick" and not due and (moved or worked):
            s.set_state("working", confidence="tick")
        s.stalled_ticks = s.stalled_ticks + 1 if s.state == "stalled?" else 0

    @staticmethod
    def _composer_candidate(s: Session | None) -> bool:
        """Whether the tick reads this record's raw composer rows: a hook-fed `working` or `stalled?` the tick
        itself set (`confidence: tick`), with no open prompt, of an adapter naming its busy rows and reading its
        composer (design §4.2 *A tick's `working` at a waiting composer*, TD-1807)."""
        if s is None or s.state not in ("working", "stalled?") or s.confidence != "tick" or s.pendings:
            return False
        adapter = adapters.find(s.adapter)
        return bool(getattr(adapter, "busy_rows", None)) and getattr(adapter, "composer", None) is not None

    def _at_waiting_composer(self, s: Session, adapter: Any, now: datetime) -> bool:
        """Whether a tick-set `working` or `stalled?` reads as resting at its composer (design §4.2 *A tick's
        `working` at a waiting composer*, TD-1807): no tool call open, no live subagent, no row of the tail the
        adapter's `busy_rows` match (a turn's spinner), and an empty composer on this tick's raw rows. A
        composer holding text (someone's words), or none on screen (a dialog), is not waiting."""
        raw = self._composer_tails.get(s.id)
        if raw is None or not self._composer_candidate(s):
            return False
        if agent_common.subagents_live(s, now):
            return False
        with contextlib.suppress(ValueError):
            if s.tool_open_at and now - _parse(s.tool_open_at) <= OPEN_TOOL_CEILING:
                return False
        busy = tuple(getattr(adapter, "busy_rows", None) or ())
        rows = [screen_mod.painted_text(r) for r in (*s.tail, *raw)]  # the raw rows too: a spinner pushed up
        if any(re.search(p, r) for p in busy for r in rows):
            return False
        return adapter.composer(raw) == ""

    @staticmethod
    def _stall_due(s: Session, now: datetime) -> bool:
        """Whether nothing new has been seen for `STALL_AFTER`, by `_stall_check`'s clocks."""
        if agent_common.subagents_live(s, now):
            return False
        try:
            if s.tool_open_at and now - _parse(s.tool_open_at) <= OPEN_TOOL_CEILING:
                return False
            clocks = [_parse(x) for x in (s.screen_at, s.work_at) if x]
        except ValueError:
            return False
        return bool(clocks) and now - max(clocks) > STALL_AFTER

    def _hook_fresh(self, sid: str, now: datetime) -> bool:
        last = self._last_hook.get(sid)
        return last is not None and now - last <= STALL_AFTER

    def _hook_within(self, s: Session, adapter: Any, now: datetime) -> bool:
        """Whether a hook is fresh enough that the screen yields to it: the stall window, or for a title
        adapter one tick, as `_title_reading` reads it — a working Gemini fires hooks, so the stall
        window would hold its screen rule's verdict off, and a cleared box's, for minutes (§4.3, TD-944)."""
        if not getattr(adapter, "state_in_title", False):
            return self._hook_fresh(s.id, now)
        last = self._last_hook.get(s.id)
        return last is not None and now - last <= timedelta(seconds=agent_common.TICK_SECONDS)

    def _screen_verdict(self, s: Session, adapter: Any, now: datetime) -> Any:
        """The adapter's screen-rule match for the session's tail, or None when there is no rule
        set, nothing matched, or a hook state is fresher (design §4.2: scraped never outranks it).
        A title adapter is asked without its title, so its manifest alone answers (§4.3). Nothing while
        the record's stack is open: it is the one writer of `pending` (§4.2, TD-950)."""
        explain = getattr(adapter, "explain", None)
        if explain is None or s.pendings or self._hook_within(s, adapter, now):
            return None
        return explain(s.tail)

    def _title_verdict(self, s: Session, adapter: Any, pane: PaneInfo, now: datetime) -> bool:
        """Whether the title of a tool that writes its state there replaced the record's state (design
        §4.2 *A title the tool writes its state into*, §4.3 *Two gaps*, TD-785), by `_title_reading`.
        It is not held for its screen: what it replaced is dropped, as a hook's report drops it."""
        if not getattr(adapter, "state_in_title", False) or s.pendings:
            return False  # no title, or the record's stack is open: it alone writes `pending` (§4.2, TD-950)
        m = adapter.explain(s.tail, title=pane.title)
        if m is not None and not m.title:
            return False  # the adapter's manifest matched: a screen rule's verdict, not the title's (§4.3)
        m, _why = self._title_reading(s, m, now)
        if m is None:
            return False
        pending = m.pending
        if m.state == "needs-you":
            # the glyph cannot say which: the tool's shell waits once a turn ran, a confirmation without one
            text = TITLE_SHELL_WAITS if s.state in ("working", "stalled?") else TITLE_CONFIRMATION
            pending = Pending(kind=pending.kind if pending else "question", text=text)
        self._hook_state.pop(s.id, None)
        log.info("%s: title %r: %s -> %s", s.id, pane.title.strip()[:40], s.state, m.state)
        s.set_state(m.state, confidence="title", pending=pending)
        return True

    def _title_reading(self, s: Session, m: Any, now: datetime) -> tuple[Any, str]:
        """The title's verdict `m` if it replaces the record's state, else None, and why (`ao explain`'s
        reason): read once a hook has reached the record and only past one tick since the last hook;
        compared with the record's hook-confirmed state, never `exited` or `closed`, and with
        `stalled?` only by a verdict other than `working`; a verdict equal to the record's state is no
        event, so its `pending` stands and the stall check still runs."""
        if m is None:
            return None, "the title says no state"
        if not s.hook_seen_at:
            return None, f"title {m.state}, but no hook has reached the record — the title is not read yet"
        last = self._last_hook.get(s.id)
        if last is not None and now - last <= timedelta(seconds=agent_common.TICK_SECONDS):
            return None, f"title {m.state}, but a hook reported within a tick — the hook state wins"
        if is_ended(s):
            return None, f"title {m.state}, but {s.state} stands"
        # a scraped record the title reaches holds no rule's verdict: `explain` asks the manifest first,
        # so its screen is gone and nothing was saved to restore (§4.3, TD-944) — compared as told
        fallback = s.confidence == "scraped" and getattr(m, "title", False)
        if m.state == s.state:
            if fallback:  # the same state, now the tool's own word: `since` and `rev` stand
                return m, f"title {m.state}, as the record reads — taken as the tool's own word (confidence: title)"
            return None, f"title {m.state}, as the record reads — no event"
        if s.state == "stalled?":
            if m.state == "working":
                return None, "title working, which does not end a stall"
        elif not s.told and not fallback:
            return None, f"title {m.state}, but the record's {s.state} is no hook's word — not compared"
        return m, f"title {m.state}, read as the tool's own word (confidence: title)"

    @staticmethod
    def _screen_held(s: Session) -> bool:
        """Whether a hook-fed record's state is a screen rule's verdict: scraped, and not one the
        tick reads without a rule (`exited`, `closed`, `stalled?`)."""
        return s.confidence == "scraped" and s.state not in ("exited", "closed", "stalled?")

    def _screen_gone(self, s: Session, adapter: Any, now: datetime) -> bool:
        """Whether a hook-fed record holds a screen rule's verdict that its screen no longer shows:
        no hook is fresher and no rule matches the tail. An `idle` with nothing saved has nothing to
        restore, so it is not gone: the title (a title adapter's) overrules it instead (§4.3, TD-944)."""
        explain = getattr(adapter, "explain", None)
        if explain is None or s.pendings or not self._screen_held(s) or self._hook_within(s, adapter, now):
            return False
        if s.id not in self._hook_state and s.state == "idle":
            return False
        return explain(s.tail) is None

    @staticmethod
    def _late_turn(s: Session, event: dict[str, Any], *, stale: bool = False) -> bool:
        """Read an event's neutral `turn` against the record's `turns` (design §4.2 *A turn's id*, TD-1637), and
        whether the event is to be dropped. A main-thread event that names a new `adapter_id` empties the list
        first (a `/clear`'s new conversation). `turn_start` adds its `turn`, newest last, keeping the last
        `TURNS_KEPT`. A turn-end report (`turn_end`, which only an adapter whose tool names turns sends, its
        `turn` the turn it ends where the tool names one) is dropped where its turn is in the list but not its
        newest — a cancelled turn's, landing after the next one started — or where it names none and the
        record is already `exited`; a turn not in the list (never seen to start, or older than the list) is
        applied. A `stale` start (a queued one, older than a live event) adds nothing: drained after the next
        turn's live start, it would stand newest and drop that turn's own report. An event with neither mark
        is read as before."""
        if event.get("subagent"):
            return False
        aid = event.get("adapter_id")
        if aid and s.adapter_id and aid != s.adapter_id and not is_ended(event):
            s.turns = []
        turn = event.get("turn")
        if event.get("turn_start"):
            if isinstance(turn, str) and turn and not stale:
                s.turns = [t for t in s.turns if t != turn][-(TURNS_KEPT - 1) :] + [turn]
            return False
        if not event.get("turn_end"):
            return False
        if not isinstance(turn, str) or not turn:
            return s.state == "exited"
        return turn in s.turns and turn != s.turns[-1]

    def _apply_event(self, sid: str, event: dict[str, Any], queued: bool = False) -> None:  # noqa: C901 — TD-3733
        """A hook-fed state transition (design §4.2 table). Adapters map hook names to these.

        A **queued** event (the hook's call failed and it wrote `events/<session>.jsonl`, drained
        at the tick) carries `at`, when it happened. One stamped before an event that reached the
        record live is older than the state that event set, so its state is skipped; its adapter
        id, model and subagent count still apply (TD-169)."""
        s = self.sessions.get(sid)
        if s is None:
            return
        at = event.get("at") if queued else None  # a queue written before the stamp is applied as it was
        stale = isinstance(at, int | float) and at < self._live_hook_at.get(sid, 0.0)
        if event.get("backstop") and "limited" in (s.state, (s.kept or {}).get("state")):
            # a tool's idle backstop says nothing about its limit, so its state is skipped as a stale report's is:
            # no `idle`, no mark cleared, no prompt ended (§4.3 *The plan's limit*, TD-3625); here, not in the
            # `hook` RPC, since a queued event comes this way alone
            stale = True
        aid = event.get("adapter_id")
        if aid and s.adapter_id and aid != s.adapter_id and is_ended(event):
            # The end of a run this record no longer holds (TD-186): a restart closed the old run and
            # created this one under the same id, and the old run's SessionEnd landed after it. It is
            # not this run's exit, and its tool id is not this run's — applied, it marked a live run
            # `exited` and made its own tool session read as *outside shiftlead* to the anchor rule.
            log.info("%s: ignored the end of a previous run (%s; this run is %s)", sid, aid, s.adapter_id)
            return
        killed_run = self._killed_run_at.get(sid)
        taken = not is_ended(s)  # a new run holds the id
        if killed_run is not None and (
            time.monotonic() - killed_run >= KILLED_END_GRACE or (not taken and event.get("state") == "exited")
        ):
            self._killed_run_at.pop(sid, None)  # past the grace, or the killed run's end came before any resume
            killed_run = None
        if killed_run is not None and taken and not queued and event.get("state") == "exited":
            # The end of the run a `kill` ended, landing after a resume took the id (TD-822): Claude
            # Code runs its SessionEnd on the kill's hangup, and a resume keeps the tool's session id,
            # so the check above cannot tell the runs apart. Dropped once; a new run that really
            # ends inside the grace is still read `exited` by the tick, from its pane.
            self._killed_run_at.pop(sid, None)
            log.info("%s: ignored the killed run's own end, after a new run took the id", sid)
            return
        if s.state == "closed":
            # Closed is final (§4.2 *Close*: the card kept a day, then forgotten). `ao close` kills
            # the pane, and the tool's own SessionEnd for the run it killed lands after it: applied,
            # it read `exited`, offered Forget, and the reconcile's day-long keep — which reads only
            # `closed` — never forgot the record (TD-200 (3)). Whatever a closed run still says is
            # the dying run's.
            log.info("%s: ignored %s on a closed record", sid, event.get("event") or event.get("state") or "a hook")
            return
        if self._late_turn(s, event, stale=stale):
            log.info("%s: dropped a turn-end report of turn %s, not the newest started", sid, event.get("turn"))
            return
        if not queued:
            self._live_hook_at[sid] = time.time()
        self._last_hook[sid] = datetime.now(UTC)  # apply time, also for events drained from the offline queue
        s.hook_seen_at = s.hook_seen_at or now_iso()  # the first hook, kept across restarts (§4.1, TD-720)
        if aid:
            s.adapter_id = aid
        if (path := event.get("transcript")) and isinstance(path, str):
            s.transcript = path  # the tool's file for this run, pushed with the id (§4.2, TD-578)
        if "cwd_real" in event and not queued:  # the main thread's live report, resolved by the hook RPC (TD-1988)
            cwd = event["cwd_real"] if isinstance(event["cwd_real"], str) else None
            if isinstance(event.get("cwd_raw"), str):
                self._cwd_raw[sid] = event["cwd_raw"]  # the last raw value, marked where it is written
            if cwd != s.cwd:
                s.cwd, s.cwd_root = cwd, None  # its root is the status read's to write: the read made due now
                self._git_checked.pop(sid, None)
        if (model := event.get("model")) and str(model) != s.model:
            s.model = str(model)  # SessionStart's `model`, or a `/model` switch (TD-031)
            agent_common.write_model_file(s)  # the commit hook's trailer follows it (§4.2, TD-638)
        running = s.subagents
        self._apply_subagents(s, event, at)
        if (stopped := event.get("subagent_stopped")) and isinstance(stopped, str):
            # a `TaskStop` of a subagent (TD-1277): its waiter and entries end, listed or not — an agent
            # counted with no id may still wait under its own — before the `queued` gate and whatever the
            # event's age, and before the zero branch below, so this end is the session's last sure one
            self._end_waiters(sid, None, stopped, None)
            self._end_entries(s, lambda p: p.subagent == stopped, sure=True)
        if not queued:
            self._track_call(sid, event)  # a replayed event touches no list: no waiter outlived the outage
        self._track_clocks(s, event, queued=queued, stale=stale)
        if event.get("prompt") or (event.get("state") == "idle" and not event.get("subagent")):
            self._prompts_due.add(sid)  # the prompts read on the next tick, not a minute later (§4.2, TD-976)
        if event.get("prompt") and not stale and (s.first_prompt or s.first_prompt_error):
            # a prompt went in (the tool's UserPromptSubmit, §4.1 *No prose in the argv*): the brief
            # typed by the tick, or a person's or a manager's send that cures *brief not sent*
            s.first_prompt_sent_at = s.first_prompt_sent_at or now_iso()
            s.first_prompt, s.first_prompt_error = None, None
        state = None if stale else event.get("state")
        thread = event.get("subagent") or None
        if state == "limited" and thread is None:
            # a hook's `limited` is a turn that ended on a cap (§4.2, TD-1748): once the poll reads no cap,
            # the composer waits, so the lift goes to `idle`, never the poll's own default `working`; and
            # only a reading taken after it lifts it (`_hook_lift_due`), since an older one cannot know the cap;
            # the mark is the record's, so a host-agent restart keeps it (TD-1750); to the microsecond, since a
            # reading fetched in the same second may be from before it
            # a tool whose billing trails its refusal asks for the mark that much later (`usage_lag`, §4.3, TD-3627)
            lag = event.get("usage_lag")
            lag = lag if isinstance(lag, int | float) and not isinstance(lag, bool) and 0 < lag <= 3600 else 0
            s.limited_hook_at = (datetime.now(UTC) + timedelta(seconds=lag)).isoformat().replace("+00:00", "Z")
        elif thread is None and state and state != "needs-you":
            # any other main-thread state ends the hook's `limited` (a next prompt, an exit), so its mark goes
            # with it (TD-1752); a permission prompt does not: the `limited` is kept beneath it (TD-950)
            s.limited_hook_at = None
        starting = thread is not None and (event.get("subagent_delta") or 0) > 0  # a `SubagentStart` ends nothing
        if thread is None and state and state not in ("needs-you", "exited", "closed") and s.pendings:
            # the main thread's own state goes beneath the open prompts, before any of them ends (§4.2
            # *Open prompts are a stack*): the emptied stack restores it, and a `Stop` is not lost
            self._keep_beneath(s, state)
        if state in DEAD:
            self._end_waiters(sid, every=True)  # the session's end ends every thread's waiter
        elif event.get("subagents_reset") or (running and not s.subagents):
            self._end_waiters(sid, every=True, subagents=True)  # no subagent is left to ask
            self._end_entries(s, lambda p: p.subagent is not None, sure=False)  # nor to answer in the pane
        pending_kind = (event.get("pending") or {}).get("kind")
        if stale or event.get("notice") or starting:
            pass  # a notice announces the dialog its waiter is for: the notice rule below weighs it (§4.2)
        elif thread is not None or (state and state != "needs-you") or pending_kind == "question":
            self._end_waiters(
                sid, event.get("tool_use_id"), thread, event.get("call"), question=pending_kind == "question"
            )
        # a question in the pane (a fall-through, a question) has no waiter: any event of its thread means it
        # was answered — the main thread's only once no waiter of its own is live (§4.2)
        if (
            not stale
            and not starting
            and (thread is not None or (state and state != "needs-you" and not self._permission_waiting(sid, None)))
        ):
            tid = event.get("tool_use_id")
            # a tool with no permission channel answers its permission in the terminal: no waiter ends it,
            # so it leaves as a question does (§4.3 *Permissions: no channel*, TD-786)
            terminal = not adapters.permission_channel(s.adapter)
            self._end_entries(
                s,
                lambda p: p.subagent == thread and (p.kind != "permission" or terminal),
                sure=not tid or None,
                tool_use_id=tid,
            )
        if thread is not None and not stale and state != "needs-you" and not adapters.permission_channel(s.adapter):
            # a tool with no permission channel may name no thread on a prompt (Grok Build's child's carries the
            # parent's session), so any subagent's event that opens none, its start among them, also removes the
            # main-thread permissions, and nothing else; not a sure end, and nothing written into `kept`
            # (§4.2 *A subagent's event, for a tool with no channel*, TD-1817)
            self._end_entries(s, lambda p: p.subagent is None and p.kind == "permission", sure=False)
        if state == "needs-you":
            pending = Pending.from_dict(event["pending"]) if event.get("pending") else Pending("question", "")
            if thread is not None:
                pending.subagent = thread
            if not (event.get("notice") and self._notice_dropped(s)):
                self._push_prompt(s, pending)
        elif state:
            pending = Pending.from_dict(event["pending"]) if event.get("pending") else None
            if s.pendings and state not in DEAD:
                pass  # written into `kept` above: the stack is the one writer of `pending` while it is open
            else:
                if state == "working" and s.state == "idle" and s.told and event.get("event"):
                    # An event that is not a turn's start woke a session its Stop left idle: the
                    # capture TD-201 asks for, since the one that did it once is not yet named.
                    log.info("%s: %s turned a hook-confirmed idle session working", sid, event["event"])
                if state == "exited" and s.state != "exited":
                    # the tool's own end (§4.2 the `SessionEnd` row, TD-490): its `reason`, and its
                    # code when the event carries one
                    s.ended = {"how": "tool", "at": now_iso()}
                    for k in ("reason", "code"):
                        if event.get(k) not in (None, ""):
                            s.ended[k] = event[k]
                s.set_state(state, confidence="hook", pending=pending)
                self._hook_state.pop(sid, None)  # a hook's word: no screen's verdict to go back from
        self.store.save(s)

    def _push_prompt(self, s: Session, entry: Pending) -> None:
        """An open prompt goes on top of the record's stack (design §4.2 *Open prompts are a stack*, TD-950).
        The first one keeps what the record read as `kept` — a screen or title road's `needs-you` too —
        and takes over the screen road's saved state, so nothing restores an older state later. A
        main-thread question replaces an older main-thread question, as it replaced the one pending."""
        if not s.pendings:
            s.kept = {
                "state": s.state,
                "pending": s.pending.to_dict() if s.pending else None,
                "confidence": s.confidence,
                "since": s.since,
            }
            self._hook_state.pop(s.id, None)
            self._recheck.discard(s.id)
        elif entry.subagent is None and entry.kind != "permission":
            s.pendings = [p for p in s.pendings if p.subagent is not None or p.kind == "permission"]
        s.pendings.append(entry)
        s.set_state("needs-you", confidence="hook", pending=entry)

    def _end_entries(self, s: Session, which: Any, *, sure: Any = None, tool_use_id: Any = None) -> bool:
        """The open prompts `which` picks leave the stack, wherever they sit, and the record shows what is
        left: the newest entry, or once none is, `kept` with its own confidence and `since` (§4.2). `sure`
        sets the session's last sure end (True) or clears it (False) — None: sure when an entry ended is the
        call `tool_use_id` names, cleared otherwise. True when an entry ended."""
        ended = [p for p in s.pendings if which(p)]
        if not ended:
            return False
        if sure is None:
            sure = any(p.tool_use_id == tool_use_id for p in ended)
        if sure:
            self._sure_end[s.id] = time.monotonic()
        else:
            self._sure_end.pop(s.id, None)
        s.pendings = [p for p in s.pendings if not which(p)]
        self._show_top(s)
        return True

    def _show_top(self, s: Session) -> None:
        """The record reads the newest open prompt, or with none left goes back to `kept`. A `kept` screen
        rule's `needs-you` comes back `scraped` and is rechecked by the next tick (§4.2)."""
        if s.pendings:
            s.set_state("needs-you", confidence="hook", pending=s.pendings[-1])
            return
        kept = s.kept or {"state": "idle", "pending": None, "confidence": "tick", "since": None}
        s.kept = None
        pending = Pending.from_dict(kept["pending"]) if kept.get("pending") else None
        s.set_state(kept["state"], confidence=kept["confidence"], pending=pending, since=kept.get("since"))
        if kept["state"] == "needs-you" and kept["confidence"] == "scraped":
            self._recheck.add(s.id)

    @staticmethod
    def _keep_beneath(s: Session, state: Any, confidence: Any = "hook") -> None:
        """The main thread's own state written beneath the open prompts: a fresh `since` where it changed,
        `kept`'s own where it did not (§4.2 *Open prompts are a stack*)."""
        kept = s.kept or {}
        since = kept.get("since") if kept.get("state") == state and kept.get("since") else now_iso()
        s.kept = {"state": state, "pending": None, "confidence": confidence, "since": since}

    @staticmethod
    def _sweep_prompts(s: Session) -> bool:
        """At the host agent's start (design §4.2 *A waiter does not outlive the host agent*, TD-950): a hook
        `pending` saved with no `pendings` (an older version's) moves into the stack, over `kept` `idle` at
        `tick` with its own `since`; then every permission entry, its waiter gone with the last run, takes
        the question form — the hook's call failed, so the tool drew its dialog. True when it changed."""
        if is_ended(s):
            return False
        changed = False
        if not s.pendings and s.pending is not None and s.state == "needs-you" and s.confidence == "hook":
            s.pendings = [s.pending]
            s.kept = {"state": "idle", "pending": None, "confidence": "tick", "since": s.since}
            changed = True
        for i, p in enumerate(s.pendings):
            if p.kind == "permission":
                s.pendings[i] = Pending(
                    kind="question",
                    text=p.text,
                    tool_use_id=p.tool_use_id,
                    subagent=p.subagent,
                    subagent_name=p.subagent_name,
                )
                changed = True
        if changed and s.pendings:
            s.set_state("needs-you", confidence="hook", pending=s.pendings[-1])
        return changed

    def _notice_dropped(self, s: Session) -> bool:
        """Whether the tool's `permission_prompt` notice announces a prompt the stack already holds: one
        is open (a permission, or a question that fell through from one), or one had a sure end within
        `NOTICE_LAG` — the notice lands about six seconds after the dialog (§4.2)."""
        if any(p.kind == "permission" or (p.kind == "question" and p.tool_use_id) for p in s.pendings):
            return True
        at = self._sure_end.get(s.id)
        return at is not None and time.monotonic() - at < agent_common.NOTICE_LAG

    @staticmethod
    def _apply_subagents(s: Session, event: dict[str, Any], at: Any) -> None:  # noqa: C901 — TD-3734
        """The subagent count and its time (design §4.2 *Working on its own*, TD-734). An event the
        adapter marked `subagent_seen` sets `subagent_at` to the later of the record's and its own
        time — a queued event's `at`, else now — so a drained event never moves it back; a
        `subagents_reset` older than the record's `subagent_at` is a stale start, and is not applied. A
        `SubagentStop` for an id no `SubagentStart` announced — the tool's own, about thirty seconds into
        a subagent's permission — moves no count, so it never reads as the last subagent's end (TD-960). A
        `subagent_stopped` (a `TaskStop` of it, TD-1277) counts down only an id the record lists."""
        when = datetime.fromtimestamp(at, UTC) if isinstance(at, int | float) else datetime.now(UTC)
        try:
            last = _parse(s.subagent_at) if s.subagent_at else None
        except ValueError:
            last = None
        if event.get("subagents_reset") and (last is None or when >= last):
            s.subagents, s.subagent_at, last = 0, None, None
            s.subagent_ids = []
        if delta := event.get("subagent_delta"):
            sub = event.get("subagent")
            if not isinstance(sub, str) or not sub:
                s.subagents = max(0, s.subagents + int(delta))  # an adapter with no per-subagent id
            elif int(delta) > 0:
                if sub not in s.subagent_ids:
                    s.subagent_ids.append(sub)
                    s.subagents += 1
            elif sub in s.subagent_ids:
                s.subagent_ids.remove(sub)
                s.subagents = max(0, s.subagents - 1)
            elif s.subagents > len(s.subagent_ids):
                s.subagents -= 1  # a start with no id, or counted by an older build
        if (stopped := event.get("subagent_stopped")) and isinstance(stopped, str) and stopped in s.subagent_ids:
            s.subagent_ids.remove(stopped)
            s.subagents = max(0, s.subagents - 1)
        if event.get("subagent_seen") and (last is None or when > last):
            s.subagent_at = when.replace(microsecond=0).isoformat().replace("+00:00", "Z")

    def _permission_waiting(self, sid: str, thread: Any = ANY_THREAD) -> bool:
        """Whether a waiter of the session is live: of any thread, or of the one named (a subagent's
        id, or None for the main thread)."""
        return any(
            k[0] == sid and not f.done() and (thread is ANY_THREAD or t == thread)
            for k, (f, t) in self._waiters.items()
        )

    def _end_waiters(
        self,
        sid: str,
        tool_use_id: Any = None,
        subagent: str | None = None,
        call: Any = None,
        *,
        question: bool = False,
        every: bool = False,
        subagents: bool = False,
    ) -> None:
        """A later hook event of a session whose permission is still waiting was answered in the
        terminal (design §4.2, TD-629, TD-950): the tool has moved past the dialog, and the waiter left
        live timed out ten minutes later into a false *needs you*. **The thread scopes it**: a waiter
        is ended only by an event of its own thread — a subagent's by an event carrying the same
        `subagent`, a main thread's by one carrying none. Within it, a tool event names its call, so
        it ends that call's waiter and not another's — a parallel call's event says nothing about
        this one; an event with no call (a turn's end, a prompt, a `SubagentStop`) ends every waiter
        of the thread, and so does any event for a waiter whose permission matched no call
        (`_await_permission` keyed it `<session>:<time>`). A main-thread waiter keyed by its call is
        also ended by any main-thread `call: start` or question: its dialog is drawn, and a pane Deny
        gives the asked call no end, so the turn's next call is the first sign. `every` ends the
        session's waiters whatever the event (its end), or with `subagents` every subagent's.

        An ended waiter's entry leaves the record's stack here, before the hook call returns (§4.2 *Open
        prompts are a stack*): an end by the asked call's own event or by one naming no call is sure."""
        ended: dict[str, bool] = {}
        for (k_sid, k_tid), (fut, k_thread) in list(self._waiters.items()):
            if k_sid != sid or fut.done():
                continue
            if every:
                if not subagents or k_thread is not None:
                    fut.set_result({"terminal": True})
                    ended[k_tid] = True
                continue
            if k_thread != subagent:
                continue
            if (
                tool_use_id is None
                or k_tid == tool_use_id
                or k_tid.startswith(f"{sid}:")
                or (subagent is None and (call == "start" or question))
            ):
                fut.set_result({"terminal": True})
                ended[k_tid] = tool_use_id is None or k_tid == tool_use_id
        if ended and (s := self.sessions.get(sid)) is not None:
            self._end_entries(s, lambda p: p.kind == "permission" and p.tool_use_id in ended, sure=any(ended.values()))

    def _track_call(self, sid: str, event: dict[str, Any]) -> None:  # noqa: C901 — TD-3734
        """Each thread's open calls, what `_await_permission` matches a permission to (design §4.2 *A
        waiter is keyed by its call*, TD-950): a `call: start` with its `call_sig` joins its thread's
        list, its own `call: end` leaves it. A thread's list goes at its `SubagentStop` or a `TaskStop` of
        it (TD-1277), every subagent's at a `subagents_reset`, and the session's at its end."""
        threads = self._open_calls.get(sid)
        if is_ended(event):
            self._open_calls.pop(sid, None)
            return
        thread = event.get("subagent") or None
        if threads is not None:
            if event.get("subagents_reset"):
                for k in [k for k in threads if k is not None]:
                    del threads[k]
            if thread is not None and (event.get("subagent_delta") or 0) < 0:
                threads.pop(thread, None)
            if (stopped := event.get("subagent_stopped")) and isinstance(stopped, str):
                threads.pop(stopped, None)
        tid, edge = event.get("tool_use_id"), event.get("call")
        if not isinstance(tid, str) or not tid:
            return
        if edge == "start" and (sig := event.get("call_sig")):
            threads = self._open_calls.setdefault(sid, {})
            calls = threads.pop(thread, [])  # re-inserted: the thread heard from last is the newest
            calls = [c for c in calls if c[0] != tid] + [(tid, str(sig))]
            threads[thread] = calls[-OPEN_CALLS:]
            while len(threads) > OPEN_THREADS:
                del threads[next(iter(threads))]
        elif edge == "end" and threads is not None and (calls := threads.get(thread)):
            threads[thread] = [c for c in calls if c[0] != tid]

    def _track_clocks(self, s: Session, event: dict[str, Any], *, queued: bool, stale: bool) -> None:
        """The hook half of the liveness clocks (design §4.2 *Liveness cross-check*, TD-1475): `work_at` at an
        event naming work — a tool use (any thread), a prompt, a turn's end; not a notification — and the
        open tool calls, keyed by the adapter's per-call id: a pre-tool event opens one, its post-tool event
        closes it, and a stop, a session start, a prompt or the end clears them all. `tool_open_at` is the
        oldest opening while any is open; after a restart, which empties memory, the record's stands until
        one of those clears it or the first post-tool event does. An adapter with no per-call id opens none."""
        sid, stamp = s.id, now_iso()
        main = not event.get("subagent")
        turn_end = event.get("state") == "idle" and main
        work = event.get("prompt") or event.get("call") or event.get("event") or event.get("subagent_seen")
        if (work or turn_end) and not stale:
            s.work_at = stamp
        if queued:
            return  # a replayed call is no open one: what it opened has long ended or been cleared
        if event.get("prompt") or turn_end or event.get("subagents_reset") or is_ended(event):
            self._tool_open.pop(sid, None)
            s.tool_open_at = None
            return
        tid, edge = event.get("tool_use_id"), event.get("call")
        if not isinstance(tid, str) or not tid or edge not in ("start", "end"):
            return
        opened = self._tool_open.get(sid)
        if opened is None:
            # memory lost (a restart): the record's opening stands, as "" until a post-tool event ends it
            opened = self._tool_open[sid] = {"": s.tool_open_at} if s.tool_open_at else {}
        if edge == "start":
            opened.setdefault(tid, stamp)
            while len(opened) > OPEN_CALLS * OPEN_THREADS:
                del opened[next(iter(opened))]
        else:
            opened.pop(tid, None)
            opened.pop("", None)
        s.tool_open_at = min(opened.values()) if opened else None

    def _take_call(self, sid: str, subagent: str | None, sig: Any) -> str | None:
        """The oldest open call of the thread with the permission's `call_sig`, consumed: its
        `tool_use_id` keys the waiter, and two parallel calls of one signature are matched in order."""
        calls = (self._open_calls.get(sid) or {}).get(subagent)
        if not sig or not calls:
            return None
        for i, (tid, s) in enumerate(calls):
            if s == sig:
                del calls[i]
                return tid
        return None

    def _scrub(self, sid: str) -> None:
        """No cadence or hook key outlives the session it was about — whether the record is
        forgotten or replaced in place by a new session of the same name (§4.1)."""
        for side in (
            self._git_checked,
            self._cwd_raw,
            self._cwd_asking,
            self._files_read,
            self._derived_at,
            self._model_checked,
            self._context_checked,
            self._links_checked,
            self._links_cursor,
            self._prompts_checked,
            self._prompts_cursor,
            self._pre_limited,
            self._last_hook,
            self._hook_state,
            self._live_hook_at,
            self._open_calls,
            self._tool_open,
            self._sure_end,
            self._killed_at,
            self._mail_hints,
            self._asks_hints,
            self._bells,  # a ring's stretch: a reused id starts at none
            self._limit_dialogs,
        ):
            side.pop(sid, None)
        self._lead_typed.discard(sid)  # a reused id never starts with the old run's line in the composer (TD-347)
        self._recheck.discard(sid)
        self._prompts_due.discard(sid)
        if not (lock := self._typing.get(sid)) or not lock.locked():
            self._typing.pop(sid, None)  # a held one stays: its typist is mid-paste, the name reused or not
        for key in [k for k in self._attention_how if k.split("|", 1)[0] == sid]:
            del self._attention_how[key]
        for key in [k for k in self._attention if k.split("|", 1)[0] == sid]:
            del self._attention[key]  # belt and braces: `_attention_gone` wrote these out already

    def _write_launch(self, address: str, s: Session, params: dict[str, Any]) -> None:
        """The launch record of a supervised create (design §6 *Keeping a team running*): what the
        create was handed — adapter, profile, the prompt as handed, lane, name, directory, worktree,
        role, badges — with the record's own `controllers` (the creator added), written at the home
        as `launch/<address>.json`, which a restart replays rather than re-reading any definition.
        Written at every such create, so a resume with changes leaves the person's latest choices;
        owner-only, since it holds the brief. A failure to write is logged, never the create's."""
        record = {**params, "controllers": list(s.controllers), "supervised": True, "id": address, "at": now_iso()}
        path = paths.launch_dir() / f"{address}.json"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.parent.chmod(0o700)  # as the launch scripts beside it have it (tmux.py)
            tmp = path.with_suffix(".json.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # owner-only from the start
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(record, f, indent=1)
            tmp.replace(path)
        except OSError as e:
            log.warning("%s: could not write its launch record: %s", address, e)

    @staticmethod
    def _drop_launch(address: str) -> None:
        with contextlib.suppress(OSError):
            (paths.launch_dir() / f"{address}.json").unlink(missing_ok=True)

    def _drop_context(self, conversation: str | None, gone: Session) -> None:
        """A conversation's start-context file, once no record but `gone` holds it (§4.1 *No prose in
        the argv*, TD-339): on Forget, and when a create replaces a record in place with another
        conversation. A record still holding it would hand it again on a Resume."""
        if not conversation or any(
            conversation in (r.adapter_id, r.context_id) for r in self.sessions.values() if r is not gone
        ):
            return
        with contextlib.suppress(OSError, ValueError):
            paths.context_file(conversation).unlink(missing_ok=True)

    def _forget(self, sid: str) -> None:
        gone = self.sessions.get(sid)
        if gone is None:
            return  # already forgotten (two removes of one id in flight): nothing more to announce
        self._drop_launch(sid)  # the launch record goes with the record on Forget (§6)
        for conversation in {gone.adapter_id, gone.context_id}:  # a cleared session holds two (§4.6, TD-2115)
            self._drop_context(conversation, gone)
        # Its open `ask`s expire with it (design §4.10 lifecycle): the record and its inbox go, and
        # every other holder of those asks — the askers — is told so. Done while it is still in the
        # map so `_mark` reaches it, harmlessly, along with the rest. A `steer` is the exception:
        # its bound runs whatever becomes of the addressee, so the sender's copy lapses on time.
        for e in [e for e in gone.inbox if e.open and e.kind != "steer"]:
            self._close_entry(e.id, "expired", now_iso())
        self._asker_gone(gone, self._address(gone), how="forgotten")
        self._attention_gone(gone, "forgotten")
        self._end_run(gone)  # §4.6 *Told what finished sessions left running*: its run's span (TD-2137)
        self.sessions.pop(sid, None)
        self.store.delete(sid)
        # Scrub the id from every subscriber's map and queue the one `gone`: whichever
        # `_push_changes` runs next (the caller's or a tick's) announces it exactly once.
        for last in self._subscribers.values():
            last.pop(sid, None)
        self._scrub(sid)
        self._killed_run_at.pop(sid, None)  # kept past `_scrub` for a resume (TD-822), not past a forget
        self._gone.append(sid)


# what a schedule's start waits for, as `schedule_next.held` keeps it (§6 *Schedule*)
SCHEDULE_WAITS = {
    "wait": "link",
    "wait-tmux": "tmux",
    "wait-adapter": "adapter",
    "wait-ok": "ok",
    "wait-branch": "branch",
    "wait-check": "check",
}


def _started_on(params: Mapping[str, Any]) -> str | None:
    """The adapter a replay's own arguments start it on, for `_start_refused`: the one they name, `""` where a login
    list they carry is picked from later, None for the record's own."""
    return str(params["adapter"]) if params.get("adapter") else "" if params.get("login_list") else None


def _seat_stands(s: Session) -> bool:
    """The director seat's closed record, which the reconcile's day never forgets (§4.4 *A closed record's holds end
    at a day*, §4.9b *Its questions outlive its fills*, TD-1934): its open questions to the person, the debt of one
    answered and its thirty days of gap asks live on that record, and the next fill replaces it in place, so only the
    person's removal of it is a gone asker. A record a resume superseded is no seat's."""
    return director_work.director_seat(s) and not s.superseded_by


# The home's doorbell (design §4.10): typed with no `sends` entry, it would read as the person's prompt.
_DOORBELL = re.compile(re.escape(mail.unread_line(0)).replace("0", r"\d+") + r"\Z")
BRIEF_SEND = "(the brief)"  # the `system` entry the brief's send leaves in `sends` (agent_wake)
BRIEF_NEAR = timedelta(minutes=1)  # how near a brief sent without its lead line names its prompt


def _first(text: str) -> str:
    return next((x.strip() for x in text[:300].splitlines() if x.strip()), "")


def merge_prompts(  # noqa: C901 — TD-3733
    held: list[dict[str, Any]], found: list[Any], leading: str | None, sends: list[Any], *, from_start: bool
) -> list[dict[str, Any]]:
    """A record's `prompts` after one read (design §4.2 *The record's `prompts`*, TD-976): `held` newest
    first, `found` the read's `Prompt`s oldest first, `leading` the read's first reply before any prompt.

    An entry already held is matched by `at` and `text`: it keeps its `from` and takes a reply while it has
    none, so a reread from 0 changes nothing; the leading reply fills the newest entry only on a read from a
    cursor past 0. A new entry's `from` comes from `sends`, each matched to one prompt at most — the held
    entries are matched again first, oldest first, so a send is never given twice: a prompt opening with
    the brief's lead line is the brief, consuming the *(the brief)* entry; an unconsumed *(the brief)* entry
    names the earliest prompt within a minute of it; else the oldest unconsumed send made before it with the
    same first line; else the person. The doorbell is left out, and the newest `RECENT_PROMPTS` kept."""
    out = [dict(x) for x in held]
    if leading and not from_start and out and not out[0].get("reply"):
        out[0]["reply"] = leading
    keys = {(x.get("at"), x.get("text")): x for x in out}
    briefs = [e for e in sends if e.from_ == SYSTEM and e.text == BRIEF_SEND]
    others = [e for e in sends if not (e.from_ == SYSTEM and e.text == BRIEF_SEND)]
    used: set[str] = set()
    if len(out) >= RECENT_PROMPTS and (floor := instant(out[-1].get("at"))):
        used |= {e.id for e in sends if (instant(e.at) or floor) < floor}  # their prompts left the list

    def take(sender: str, first: str, at: datetime | None) -> str | None:
        for e in others:
            if e.id in used or (sender and e.from_ != sender) or _first(e.text) != first:
                continue
            if at is not None and (made := instant(e.at)) is not None and made > at:
                continue
            used.add(e.id)
            return e.from_
        return None

    def take_brief(at: datetime | None, lead: bool) -> bool:
        for e in briefs:
            near = at is not None and (made := instant(e.at)) is not None and abs(made - at) <= BRIEF_NEAR
            if e.id not in used and (lead or near):
                used.add(e.id)
                return True
        return False

    for x in reversed(out):  # the held entries consume their sends again, oldest first
        at = instant(x.get("at"))
        if x.get("from") == "brief":
            take_brief(at, lead=str(x.get("text") or "").startswith(mail.BRIEF_LINES))
        elif x.get("from") not in (PERSON, None):
            take(str(x["from"]), _first(str(x.get("text") or "")), at)
    for p in found:
        first = _first(p.text)
        if _DOORBELL.match(first):
            continue
        same = keys.get((p.at, p.text))
        if same is not None:
            if p.reply and not same.get("reply"):
                same["reply"] = p.reply
            continue
        at = instant(p.at)
        if p.text.startswith(mail.BRIEF_LINES):
            take_brief(at, lead=True)
            sender = "brief"
        elif take_brief(at, lead=False):
            sender = "brief"
        else:
            sender = take("", first, at) or PERSON
        entry = {"at": p.at, "text": p.text, "drawn": p.drawn, "whole": p.whole, "reply": p.reply, "from": sender}
        keys[(p.at, p.text)] = entry
        out.insert(0, entry)
    out.sort(key=lambda x: instant(x.get("at")) or datetime.min.replace(tzinfo=UTC), reverse=True)
    return out[:RECENT_PROMPTS]


def _tree_size(p: Path) -> tuple[int, float]:
    """A file's, or a folder's files', bytes and newest modification time (a folder's own time only when it holds
    no file: removing a file moves it); never through a symlink."""
    st = p.lstat()
    if not p.is_dir() or p.is_symlink():
        return st.st_size, st.st_mtime
    size, newest = 0, 0.0
    for f in p.rglob("*"):
        with contextlib.suppress(OSError):
            if f.is_symlink() or not f.is_dir():
                fs = f.lstat()
                size += fs.st_size
                newest = max(newest, fs.st_mtime)
    return size, newest or st.st_mtime


class _Removal:
    """The run-log rules' removals (§4.6 *The disk sweep*): done, or — given a dry run's `tally` — counted gone in it
    and left (§4.6 *The sweep's reading*, TD-1946). Each call returns whether it was dry."""

    def __init__(self, tally: diskbook.Tally | None = None) -> None:
        self.tally = tally

    @property
    def dry(self) -> bool:
        return self.tally is not None

    def unlink(self, f: Path, size: int | None = None) -> bool:
        if self.tally is None:
            f.unlink()
            return False
        self.tally.gone(f, f.lstat().st_size if size is None else size)
        return True

    def rmtree(self, d: Path, size: int | None = None) -> bool:
        if self.tally is None:
            shutil.rmtree(d)
            return False
        self.tally.gone(d, _tree_size(d)[0] if size is None else size)
        return True

    def rmdir(self, d: Path) -> bool:
        if self.tally is None:
            d.rmdir()
            return False
        if not any(d.iterdir()):
            self.tally.gone(d, 0)
        return True


def _run_items(live_ids: set[str] | None) -> dict[str, int]:
    """The run logs (a rounds log aside) and, with `live_ids` given, the attachment folders (drafts aside) the
    sweep's reading counts as *runs*, each with its bytes (§4.6 *The sweep's reading*)."""
    out: dict[str, int] = {}
    for f in paths.runs_dir().glob("*.log"):
        if f.name.endswith(".rounds.log") or f.is_symlink():
            continue
        with contextlib.suppress(OSError):
            out[str(f)] = f.lstat().st_size
    if live_ids is not None:
        for d in paths.attachments_dir().glob("*"):
            if d.is_symlink() or not d.is_dir() or paths.DRAFT.fullmatch(d.name):
                continue
            with contextlib.suppress(OSError):
                out[str(d)] = _tree_size(d)[0]
    return out


def _log_stamp_now() -> datetime:
    """The stamp an adopted session's new run log takes (§4.1, TD-2855): a function, so a test can freeze it."""
    return datetime.now(UTC)


def _found_run_log(sid: str, pane: PaneInfo) -> str | None:
    """The found case (§4.1 *An adopted session has a run log from its adoption*, TD-2855): where the main pane pipes,
    the newest `runs/<sid>-<YYYYmmddTHHMMSSZ>.log` stamped no earlier than its `session_created` less
    `LOG_STAMP_LEAD`; None otherwise. The id is matched whole: what follows `<sid>-` must parse as a stamp."""
    if not pane.piped:
        return None
    floor = pane.created - agent_common.LOG_STAMP_LEAD.total_seconds()
    best: tuple[float, str] | None = None
    lead = sid + "-"
    for f in paths.runs_dir().glob("*.log"):
        if not f.name.startswith(lead):
            continue
        try:
            at = datetime.strptime(f.name[len(lead) : -len(".log")], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            continue
        t = at.timestamp()
        if t >= floor and (best is None or t > best[0]):
            best = (t, str(f))
    return None if best is None else best[1]


def _prune_runs_by_size(  # noqa: C901 — TD-3734
    keep_mb: int,
    live: set[str],
    live_ids: set[str] | None,
    now: datetime | None = None,
    still_live: Callable[[str], bool] | None = None,
    rm: _Removal | None = None,
    log_live: Callable[[str], bool] | None = None,
) -> None:
    """Run logs past `runs_keep_mb` (§4.6 *The disk sweep*, TD-1945): while the ended runs' logs and attachment
    folders together exceed it, the oldest go first — a live record's earlier runs among them, a live run's never.
    A base id's rounds log, the promote logs and the draft folders neither count nor go by it. `0` is no bound;
    with `live_ids` None no attachment folder counts, as the age rule sweeps none. The snapshot can go stale while
    the pass runs (TD-1945 review): an item written after `now` is passed over, a folder whose record
    `still_live` reads live again (a list copy, read just before the removal) is kept, and so is a log `log_live`
    reads live just before its removal: one an adoption's attempt is making, or a record since named (TD-2855)."""
    if keep_mb <= 0:
        return
    items: list[tuple[float, int, Path]] = []
    for f in paths.runs_dir().glob("*.log"):
        if f.name.endswith(".rounds.log") or str(f) in live or f.is_symlink():
            continue
        with contextlib.suppress(OSError):
            size, at = _tree_size(f)
            if now is None or at <= now.timestamp():
                items.append((at, size, f))
    if live_ids is not None:
        for d in paths.attachments_dir().glob("*"):
            if d.name in live_ids or d.is_symlink() or not d.is_dir() or paths.DRAFT.fullmatch(d.name):
                continue
            with contextlib.suppress(OSError):
                size, at = _tree_size(d)
                if now is None or at <= now.timestamp():
                    items.append((at, size, d))
    total, bound = sum(i[1] for i in items), keep_mb * 1024 * 1024
    for _at, size, p in sorted(items, key=lambda i: (i[0], str(i[2]))):
        if total <= bound:
            break
        if p.is_dir() and still_live is not None and still_live(p.name):
            continue  # Resumed since the snapshot
        if not p.is_dir() and log_live is not None and log_live(str(p)):
            continue  # an attempt's log, or one a record names since the snapshot
        try:
            dry = (rm or _Removal()).rmtree(p, size) if p.is_dir() else (rm or _Removal()).unlink(p, size)
        except OSError as e:
            log.warning("could not prune %s past runs_keep_mb: %s", p, e)
            continue
        total -= size
        if dry:
            continue
        log.info("pruned %s (the ended runs are past runs_keep_mb, %d MB)", p, keep_mb)


def sweep_roots(repos: Mapping[Any, Any] | None) -> list[str]:
    """The registered repos the disk sweep's cache and worktree rules read (§4.6 *The disk sweep*, TD-1945): each
    reading's `root`, else its key — never keyed by name, where two repos sharing one would keep only the first's."""
    return sorted({str(r.get("root") or k) for k, r in (repos or {}).items() if isinstance(r, Mapping)})


def _entries_archived(repo: str, ids: list[str]) -> bool:
    """Whether every one of `ids` is in the archive of `repo`'s ledger, as the home's checkout holds it. A repo the
    home does not read, a ledger that cannot be read and an id that is not archived are all *no*: the person's
    pictures are the safe direction."""
    root = next((r for r in hosts.local_host().repos() if Path(r).name == repo), None)
    if root is None:
        return False
    _led, text, archive, faults = ledger_mod.read_pair(ledger_mod.ledger_path(root), ledger_mod.fs_io(root))
    if text is None or faults:
        return False
    archived = {entryid.number(e["id"]) for e in ledgerboard.entries(archive or "")}
    return all(entryid.number(i) in archived for i in ids)


def _prune_filed(folder: Path, claim: dict[str, Any], now: datetime, keep: int, rm: _Removal) -> None:
    """A draft folder whose claim names entries (§4.9f *Pictures outlive their note*, TD-3638): kept while one is
    open, then `keep` days from the sweep that first found them all archived, written as `closed_at`; under `0` kept.
    A reopened entry takes `closed_at` off again."""
    if keep <= 0:
        return
    closed = _entries_archived(str(claim.get("repo") or ""), [str(i) for i in claim["entries"]])
    at = instant(claim.get("closed_at"))
    if not closed or at is None:
        if rm.dry or closed == (at is not None):
            return
        claim = {k: v for k, v in claim.items() if k != "closed_at"} | (
            {"closed_at": now.isoformat()} if closed else {}
        )
        agent_common.write_draft_claim(folder, claim)
    elif at < now - timedelta(days=keep) and not rm.rmtree(folder):
        log.info("pruned draft %s (its entries have been archived %d days)", folder.name, keep)


def _prune_drafts(  # noqa: C901 — TD-3733
    now: datetime,
    keep: int,
    live_ids: set[str] | None,
    rm: _Removal | None = None,
    still_live: Callable[[str], bool] | None = None,
) -> None:
    """The Add entry form's draft folders (design §4.6 *Run-log retention*, §4.4 *The Add entry form's
    draft*, TD-630), by their `claimed.json`: one with none is removed once nothing in it was written
    for `DRAFT_IDLE_S`, whatever `keep`; one claimed by a hand (`by: hand:<ask id>`) is removed
    `keep` days after its `at`, and kept under `0`; one claimed by a session lives as that session's
    own folder does — kept while its id is in `live_ids` (`None`: nothing is known, so kept), its
    files then going by age and the folder, claim and all, once nothing else is left; one whose claim
    names `entries` goes by them (`_prune_filed`). A claim that
    cannot be read is kept: the person's files are the safe direction. `rm` (a dry run's) records instead.
    `still_live` reads the records again just before a session's draft loses a file (TD-2124)."""
    rm = rm or _Removal()
    idle = now.timestamp() - paths.DRAFT_IDLE_S
    cutoff = (now - timedelta(days=keep)).timestamp()
    for folder in paths.attachments_dir().glob("draft-*"):
        if not paths.DRAFT.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
            continue
        try:
            claim = agent_common.read_draft_claim(folder)
            if claim is None:
                last = max([folder.lstat().st_mtime, *(f.lstat().st_mtime for f in folder.iterdir())])
                if last < idle and not rm.rmtree(folder):
                    log.info("pruned draft %s (unclaimed, nothing written for a day)", folder.name)
                continue
            by = str(claim.get("by") or "")
            if claim.get("entries"):  # a hand-off's pictures: kept while an entry it became is open (§4.9f)
                _prune_filed(folder, claim, now, keep, rm)
                continue
            if by.startswith("intake:"):  # a note's own folder: kept while the note is (§4.9f)
                gone = not intake.note_file(by[len("intake:") :]).exists()
                if gone and not rm.rmtree(folder):
                    log.info("pruned draft %s (its note is gone)", folder.name)
                continue
            if by.startswith("hand:") or "@" in by:  # a node's session holds no file here: kept as a hand-off's
                at = instant(claim.get("at"))
                if at is not None and keep > 0 and at.timestamp() < cutoff and not rm.rmtree(folder):
                    log.info("pruned draft %s (claimed by %s, older than %d days)", folder.name, by, keep)
                continue
            if not by or live_ids is None or by in live_ids or keep <= 0:
                continue
            if still_live is not None and still_live(by):
                continue
            files = [f for f in folder.iterdir() if f.name != paths.DRAFT_CLAIM]
            for f in files:
                if f.is_file() and not f.is_symlink() and f.lstat().st_mtime < cutoff and not rm.unlink(f):
                    log.info("pruned attachment %s (older than %d days)", f, keep)
            if not rm.dry and not any(f.name != paths.DRAFT_CLAIM for f in folder.iterdir()):
                (folder / paths.DRAFT_CLAIM).unlink(missing_ok=True)
                folder.rmdir()
        except OSError as e:  # gone meanwhile, or not ours to remove: the next sweep tries again
            log.warning("could not prune draft %s: %s", folder, e)


def _start_worked(start: str, records: list[Session]) -> bool:
    """Whether rule 8's start at `start` was worked (`TickMixin._work_worked`, TD-1462): a record whose
    newest `restarts` entry is that start's own and that declared a claim or a done after it."""
    for r in records:
        last = r.restarts[-1] if r.restarts else None
        if not isinstance(last, dict) or last.get("why") != "work" or last.get("start") != start:
            continue
        try:
            at = _parse(str(last.get("at")))
        except (TypeError, ValueError):
            continue
        for p in r.progress:
            if p.source != "declared" or p.status not in ("claimed", "done"):
                continue
            with contextlib.suppress(TypeError, ValueError):
                if _parse(str(p.at)) > at:
                    return True
    return False


def _recent_files(directory: str) -> list[dict[str, Any]] | None:
    """A record's recent files (§4.2 *The record's `files`*, TD-538): what the work in `directory` changed
    against `merge-base HEAD origin/<default>` by the cadence's default-branch rule — the tree alone with
    no origin — or None when a read failed. Blocking: a thread's."""
    return changed_files(directory, ledger_mod.default_ref(directory, timeout=5.0), RECENT_FILES)


def _span(seconds: float) -> str:
    """An age as a person reads it: *40m*, *6h*, *2d*."""
    m = int(seconds // 60)
    if m < 120:
        return f"{m}m"
    return f"{m // 60}h" if m < 48 * 60 else f"{m // 1440}d"


def _lines(crossed: Any) -> list[tuple[Any, Any]]:
    """A balance crossing's lines and limits, without the numbers that move with the clock."""
    return [(c.get("line"), c.get("limit")) for c in crossed or [] if isinstance(c, dict)]


def _balance_hold(held: Any) -> dict[str, Any] | None:
    """The balance hold a standing `held` carries (§6 rule 8's fifth bound): the hold itself, or the one
    kept beside another bound that displaced it (`_work_held`); None when it carries none."""
    if not isinstance(held, dict):
        return None
    if held.get("why") == "balance":
        return held
    inner = held.get("balance")
    return inner if isinstance(inner, dict) and inner.get("why") == "balance" else None


def _instant(value: Any) -> datetime | None:
    """An instant to the whole second, or None for anything that is not one (§6 *Schedule*): a start on the person's
    clock is never guessed, so one that names no offset is none."""
    t = instant(value, no_offset="unreadable")
    return t and t.replace(microsecond=0)


def _iso_of(t: datetime) -> str:
    """`t` in the one spelling the schedule keeps: UTC, whole seconds, `…Z`."""
    return t.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _scratch_named(records, host: str, now: datetime) -> dict[str, tuple[str, float | None]]:
    """Each scratch directory this host's records name, with the record and when it ended — None while any record
    naming it is live, else the latest end: `ended.at`, else `since` once `exited` or `closed`, else the snapshot's
    time, so an unreadable end is kept a full `scratch_keep_hours` (§4.6 *The disk sweep*, TD-1945)."""
    out: dict[str, tuple[str, float | None]] = {}
    for s in records:
        if not s.scratch or s.host != host:
            continue
        if not is_ended(s):
            out[s.scratch] = (s.id, None)
            continue
        at = now.timestamp()
        for when in ((s.ended or {}).get("at"), s.since):
            if (ended := instant(when)) is not None:
                at = ended.timestamp()
                break
        prev = out.get(s.scratch)
        if prev is None or (prev[1] is not None and at > prev[1]):
            out[s.scratch] = (s.id, at)
    return out
