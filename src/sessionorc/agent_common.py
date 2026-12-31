"""What the host agent's modules share (TD-108 step 1): its constants, the helpers that are not
methods, and the small classes around the RPC — moved out of `sessionorc.agent` so the mixins the
agent is being split into can import them without importing the agent. `sessionorc.agent` re-exports
every name here, so `from sessionorc.agent import X` still works; a test that patches one of these
constants patches it here (`sessionorc.agent_common.X`), since here is where it is read.
"""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import inspect
import json
import logging
import os
import re
import secrets
import socket
import stat
import struct
import tarfile
import time
import unicodedata
from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import adapters, entryid, identity, link, logins, mail, paths
from sessionorc.gitinfo import absolute_git_dir, clean_and_pushed, toplevel
from sessionorc.instants import instant
from sessionorc.instants import must as _parse
from sessionorc.models import (
    GRANTS,
    HOME_OWNED,
    OWNER_WORD,
    SOURCES,
    MailEntry,
    Session,
    context_over,
    normalize_context,
    normalize_ref,
    normalize_review,
    owner_word,
    report_line,
    winding,
)
from sessionorc.start_hooks import START_HOOKS_LAUNCH_TIMEOUT

log = logging.getLogger("shiftlead.agent")

TICK_SECONDS = float(os.environ.get("SHIFTLEAD_TICK", "2"))
PUSH_OPEN = b'{"event": "session", "session": '  # a pushed view's envelope, measured not guessed (TD-066)
TAIL_LINES = 15  # cards show the last 3; the screen rules (TD-015) need the dialog above the options
CLOSED_KEEP = timedelta(days=1)
STALL_AFTER = timedelta(minutes=20)
# How long an open tool call holds the liveness clocks (design §4.2 *Liveness cross-check*, TD-1475): past
# it a hung call, or one whose post-tool hook was lost, reads `stalled?` like any other silence.
OPEN_TOOL_CEILING = timedelta(hours=3)
# How long after a prompt's sure end the tool's `permission_prompt` notice is still that prompt's (design §4.2
# *Open prompts are a stack*, TD-950): it lands about six seconds after the dialog is drawn (every subagent capture).
NOTICE_LAG = 10.0
# How long a declared claim holds its reference (design §4.8 "A claim is a lease", TD-056): kept in
# `sessionorc.mail` since TD-216, where the Inbox's standing of an orphaned question reads it too.
LEASE_TTL = mail.LEASE_TTL
# A `restart` declared inside this of the record's own start is marked `early` (design §4.9a
# *A run that ends with work left*, TD-083). The word still stands — it is the session's — but a
# controller does not act on an early one and puts it on the board instead: a run that is over
# before it began did not run out of context — unless the home read it over its context bound, or it
# pushed a commit of its own this run (§4.9a, TD-1900). The home applies the bound because it holds the
# start time, so a controller reads a field and never a clock.
RESTART_EARLY = timedelta(minutes=30)
GIT_EVERY = timedelta(seconds=10)  # git status per live session, cheap and cached
# Derived report entries per session (design §4.8, TD-028 step 3): a `gh` call and a little git, so
# a slow cadence. Nothing waits on it and a failure derives nothing (`sessionorc.reports`).
DERIVE_EVERY = timedelta(minutes=5)
# The model in use per live agent session (TD-031): a local file's tail, so cheap, but not per tick.
MODEL_EVERY = timedelta(seconds=30)
CONTEXT_EVERY = timedelta(minutes=1)  # the context reading, unattended records only (§6 rule 5, TD-190)
LINKS_EVERY = timedelta(minutes=1)  # the transcript's printed URLs, from a cursor (§4.2 `links`, TD-543)
LANE_NEWS_NAMED = 5  # rule 6's note names this many new entries, then *and n more* (§6, TD-195)
OWED_NAMED = 3  # rule 4's owed clause names this many owed outcomes, then *and n more* (§6, TD-258)
# Rule 8 (§6, TD-227): a wound-down team's lanes' news is written as `work_waiting` once this long has
# passed since the home first read the newest of its entries, so entries filed together are one event
WORK_SETTLE = timedelta(minutes=10)
# §6 *Schedule* (TD-133): a reset found later than this after it passed is counted and starts nothing —
# a stale reading when the schedule is set, or an agent down across it — so a team starts at a reset
SCHEDULE_LATE = timedelta(hours=1)
# §6 *Schedule* (TD-3956): after the homes' files answer a scheduled start with a wait, they are asked again no sooner
SCHEDULE_ASK_PAUSE = timedelta(minutes=1)
# §4.10 *A lapsed cache is started again, not rung* (TD-459, built by TD-467): the tool's prompt-cache
# lifetime, and the context (tokens) over which a start on the brief writes less than a ring that
# re-writes the whole context (the ADR's break-even). Neither is a setting until a reading says one should be
CACHE_LIFETIME = timedelta(hours=1)
CACHE_FLOOR = 100_000
# Rule 9 (§6, TD-241): the home winds a team down once its reading of *finished* has held this long —
# a finished member may claim again on rule 6's news, and a manager's round may have the wind-down in hand
FINISHED_SETTLE = timedelta(minutes=10)
# Rule 8's `on_work: start` (§6, TD-227 slice 4): at most this many idle starts of one team by the rule in
# `WORK_DAY` — a start no record it replayed worked (TD-1462) — and none inside `WORK_EARLY` of the last, worked
# or not — a team that found nothing, started into the same nothing
WORK_STARTS_DAY = 3
WORK_DAY = timedelta(hours=24)
WORK_EARLY = timedelta(minutes=30)
CREATE_GRACE = timedelta(seconds=10)  # a pane snapshot older than a session cannot judge it
# A session the machine ended (design §4.2, TD-2818): a dead pane with neither status nor signal is not judged for
# `DEAD_SETTLE` from when the agent first saw it dead, since tmux can show a pane dead before it has either; the
# kernel's log is read once a tick, bounded by `OOM_READ_S`, and a `Killed process` line matches a pane whose dead
# time is no more than `OOM_MATCH` seconds after the line's and no more than 2 s before it
DEAD_SETTLE = timedelta(seconds=10)
OOM_READ_S = 5.0
OOM_MATCH = 10
# An adopted session's run log (design §4.1 *An adopted session has a run log from its adoption*, TD-2855): a create
# stamps its run log's name (`agent.py`, the create's attempt loop) before the repo's start hooks run, bounded whole at
# `START_HOOKS_LAUNCH_TIMEOUT`, and before `_start` makes the pane, so a log of a piping pane's id stamped up to
# seventy seconds before its `session_created` is still the create's. `LOG_RETRY` is the least time between a
# record's failed attempt and its next.
LOG_STAMP_LEAD = timedelta(seconds=START_HOOKS_LAUNCH_TIMEOUT) + CREATE_GRACE
LOG_RETRY = timedelta(seconds=60)
SEND_STALL_SECONDS = 5.0  # `send(wait=True)`: no sign of the prompt being taken within this → prompt-stalled
PASTE_SHOW_SECONDS = 1.0  # `send`: how long the pasted text gets to appear in the composer before Enter (TD-027)
SUBMIT_SECONDS = 1.5  # `send`: how long the composer gets to empty after Enter, per try (TD-027)
COMPOSER_LINES = 12  # raw rows an adapter's `composer` reads (the composer sits above a status line or two)
LIMIT_DIALOG_LINES = 20  # raw rows an adapter's `limit_dialog` reads (§4.3 *The limit's dialog*, TD-3626)
LIMIT_DIALOG_TRIES = 3  # the tick's closing keys for one dialog, one a tick, before it is left to the person
FIRST_PROMPT_TRIES = 3  # the brief typed at the composer (§4.1 *No prose in the argv*, TD-339), then marked
# §4.1 *A brief whose first hook is lost* (TD-348): with no hook since the launch, the brief is sent once
# on a scraped `idle` after the first, and the record is marked *no hook since launch* at the second
FIRST_PROMPT_HOOK_WAIT = 120.0  # seconds after `created`
FIRST_PROMPT_BOUND = 300.0  # seconds after `created`
FIRST_PROMPT_NO_HOOK = "no hook since launch"
DOORBELL_TRIES = 2  # a doorbell that fails to submit is tried once more, then recorded (design §4.10)
# a bell whose two tries failed is weighed again, one try at a time, this long after the home's own last try, while
# the record stays idle with that mail unread (design §4.10 *What survives a restart and a dropped link*, TD-2592)
DOORBELL_RETRY = 300.0  # seconds
TITLE_CAP = 80  # characters of the tool's own title kept (design §4.5a **title**, TD-074): a name, not a line
SETTLED = ("idle", "needs-you", "exited", "closed", "limited", "stalled?")  # where a `send(wait=True)` ends
# `ACTING_RPCS` lives in `sessionorc.mail` beside the gates, and is re-exported here for the
# callers that always read it from the agent.
REMOVED_GUARD_SECONDS = 60.0  # how long a removed session's name is checked against re-adoption
START_QUIET = 600.0  # seconds after the service starts before the hourly sweep and the gate sweep run (§4.6, TD-2507)
PRUNE_EVERY = timedelta(hours=1)  # run-log retention sweep (design §4.6, `runs_keep_days`)
ID_RECHECK = 30.0  # seconds between re-reads of the tmux server's pid (design §4.8a, TD-077)
TRAIL_KEEP = 100  # attention-trail entries kept, newest first (design §4.10, TD-079)
TRAIL_FLOOR = timedelta(seconds=5)  # a row this short leaves no trail unless a person ended it
# An entry handed to a seat is debt or a feature (cadence §2.11; design §4.10, TD-218)
ENTRY_TYPES = ("debt", "feature")
# …and its priority, the Add entry form's **Priority** pick, `medium` when absent (design §4.10, TD-851)
ENTRY_PRIORITIES = ("high", "medium", "low")
# A session past its `run_until` is asked to wrap up and then killed (design §6, TD-026): this is how
# long it is given to finish after the ask. It is a grace, not a deadline the session can see — a
# session that settles sooner is killed sooner, and one that is still working when it runs out is
# killed anyway, because the whole point is that nobody is watching.
WRAPUP_GRACE = timedelta(minutes=10)
# The usage gate (design §6, TD-100) resumes a paused session no sooner than this after the pause:
# a reading that flickers across the line must not type pause and resume at a session every minute.
RESUME_MIN = timedelta(minutes=10)
# The crash restart's ceiling (design §6 *Keeping a team running* rule 1, §4.8 — OTP's, systemd's
# and Circus's numbers): three restarts of one session inside two hours, `one_for_one`. The fourth
# exit inside the window is the person's.
RESTART_CEILING = 3
RESTART_WINDOW = timedelta(hours=2)
# A run that pushes its own work each time is not counted by `RESTART_CEILING`, yet a run that fills its
# context fast and pushes a trivial commit each time is still a loop: its wanted restarts count toward this
# ceiling of their own, read over `_counted(…, pushed=True)` (design §4.9a *A pushed commit is new work*, TD-1900).
RESTART_PUSHED_CEILING = 6
# A record a tick restart has just created is not judged crashed for this long (TD-186): the run it
# replaced may still be ending, and what it reports then is not the new run's.
RESTART_SETTLE = timedelta(seconds=60)
# §6 rule 3 (TD-103 slice 3; 25 since TD-2256, six before): 25 fills an hour over all seats sharing a
# controller, and how long a seat must sit hook-confirmed idle with nothing due before the tick closes it — so a
# seat just filled, idle for a moment before its prompt lands, is not closed on the tick that filled it.
FILL_CEILING = 25
# a built-in tech lead's record (`builtin: techlead`), counted alone (§4.9d *How each one runs*, TD-2065; Paul,
# 2026-11-22: the bound only stops a runaway): every stage's session is fresh and may ask, so it is filled far more
TECHLEAD_FILL_CEILING = 25
FILL_WINDOW = timedelta(hours=1)
MOVE_FILL_BACKOFF = timedelta(minutes=10)  # the tick's mover fills one extra again no sooner (§4.9, TD-1547)
SEAT_IDLE_GRACE = timedelta(minutes=2)
# how long a seat whose trigger is `asks` (the techlead, the fact-checker) stays open idle with nothing
# waiting, so a trickle of asks is one fill rather than one each (§6 rule 3, TD-1422)
SEAT_ASK_LINGER = timedelta(minutes=15)
# how long rule 3 leaves an idle seat open on a PR of its own that no reader holds (§6 rule 3, TD-366):
# its fact-check or CI runs in the background and wakes it; past this the seat is closed as before
SEAT_PR_WAIT = timedelta(hours=2)
# §6 rule 14 *Scale with the work* (td-max, TD-1546): how long a worker line's last filled extra holds the line's
# one guard with no claim — past it the fill is a start that stuck (`did: unstuck`), never a reason to wait
SCALE_STEP = timedelta(minutes=10)
# how long a background shell task reads as the session working on its own (§4.2 *A background shell
# task*, TD-766): a shell sends no heartbeat, and the waits it holds — CI, a deploy — run long
SHELL_WAIT = timedelta(hours=2)
# §6 rules 2 and 4 (TD-103 slice 4): how long a member sits hook-confirmed idle with open work before
# the one nudge, and how long a wanted restart held by work left waits before it is the Inbox's.
IDLE_NUDGE = timedelta(minutes=20)
# §4.9c act 4 *Nudged before it is replaced* (TD-3459): how long a stage's, a job's or an audit's holder is at rest
# before its one line, how far apart one host types two such lines (one at a time, so sessions stopped together start
# one by one), and how many lines one run is sent
STAGE_NUDGE_AFTER = IDLE_NUDGE
STAGE_NUDGE_EVERY = timedelta(minutes=1)
STAGE_NUDGES = 3
# §4.5 *A taken-over member* (TD-1440): how long a held member's unrung mail waits, counted from the take-over
# at the earliest, before the Inbox's *held · mail waiting* row is drawn
HELD_MAIL = timedelta(minutes=30)
# §4.4 *A red PR nobody holds is a work order* (TD-613): how long an open PR reads red or conflicting
# before its idle holder is told, and again before an unheld one is a `pr:<n>` work order.
ORPHAN_AFTER = timedelta(hours=1)
# §4.4 *A filing PR nobody holds is a work order* (TD-1804, TD-1811): how long a filing PR is open (`created`)
# before it can be a `pr:<n>` work order.
FILING_AFTER = timedelta(days=1)
# §6 rule 5 (TD-190): the context-bound line is typed again after this, while the member is still
# idle and over its bound.
CONTEXT_AGAIN = timedelta(minutes=20)
# Rule 7 (§6, TD-217 slice 3): a source of a record's brief that reads otherwise, as merged, marks
# `brief_changed` once the difference has stood this long unchanged — a run of merges is one change.
# Read at the reports' cadence (`DERIVE_EVERY`), detached from the tick: each read is a `git show`.
BRIEF_SETTLE = timedelta(minutes=10)
# Rule 7's clause on every `ao` reply to a member whose record carries `brief_changed` (TD-217 slice 4)
BRIEF_CLAUSE = (
    "your brief changed — it applies from your next entry: finish the one you hold, merged, dropped or waiting,"
    ' then `ao progress restart --why "brief changed"`'
)
# and its second trigger's (§4.9c *Switching*, TD-309 slice 5), to a member whose record carries `relaunch`
FLOW_CLAUSE = 'your team\'s flow changed — finish what you hold, then `ao progress restart --why "flow changed"`'
# What a relaunch replaces in a launch record (§4.9c): each as handed, an absent one removed; the rest stands.
# `profile` (TD-619) is replaced as handed and **kept** when absent: a launch without one is the default
# profile's, so a client that does not hand it yet must not move a member onto the default. `name` (TD-703,
# built by TD-706) is kept the same way: handed, it is a rename, and the record's next replay creates
# under it, succeeding the old record (§4.9 *A member renamed or removed in the definition*)
RELAUNCH_KEYS = ("prompt", "prompt_from", "lane", "review", "profile", "name", "seat")
RELAUNCH_KEPT = ("profile", "name")
# A round-log line (design §4.8 *A session's round log*, TD-191): one line, a manager's round says
# who did what, so it is allowed more than `doing`'s 200 characters.
ROUND_LINE_CAP = 500
SEND_WRITE = 30.0  # seconds a subscriber may take to accept one event before its stream is ended (§4.4, TD-2575)
PUSH_WRITE = 60.0  # and one whole push: its every changed record and what went (§4.4, TD-2575)
STEP_TOLD_AFTER = 30  # ticks in a row a step of the tick fails before the person is told, once (§4.4, TD-3443)
STEP_TELL_EVERY = 60.0  # seconds between two tries at telling them
REPORT_WRITE = 5.0  # seconds a node's report may take to write before the link is given up
# A call in flight (§4.4 *A call whose client has gone*, TD-2490): its connection is looked at every
# `DISPATCH_POLL` seconds for a client that has gone, and a call still pending at `DISPATCH_SLOW` is logged with
# what it awaits
DISPATCH_POLL = 2.0
DISPATCH_SLOW = 60.0
# An act routed to a node (§4.4a, step 4a) is answered within this, on top of any wait the act
# itself carries (`send --wait --timeout N`): a `create` runs a worktree add and a tmux start.
ACT_TIMEOUT = 120.0
# A digest's read (`conversations`, `transcript_digest`; design §4.7 *Feedback*, TD-1491) is bounded by this, by
# the RPC's name: the handler wraps a read of its own host's record in it, and the home forwards either read
# to a node's record with it in place of ACT_TIMEOUT. The CLI waits it plus CALL_TIMEOUT.
DIGEST_TIMEOUT = 300.0
DIGEST_READS = frozenset({"conversations", "transcript_digest"})
# What the home routes to the node whose name is the record's `host` (design §4.4a "A node reports
# and executes; the home decides"): the acts that touch a pane or the node's waiters, executed
# there with no gate of their own. `name_check` is a read, routed with a `host` for a team start, and so is
# `disk` (§4.6 *The sweep's reading*, TD-1946): reads that name no record, addressed by a `host` param.
# `identity_ack` is here for the same reason (§4.8a, review of PR #251): a record's identity alarms
# are **node-owned**, observed where the socket is, so the node clears its own list and the home
# learns it from the reply's record — a home that cleared its replica would have it back on the
# next report. Without an `id` the RPC is the home's own list and never leaves this host.
NODE_ACTS = frozenset(
    {
        "send",
        "keys",
        "kill",
        "close",
        "remove",
        "decide",
        "create",
        "name_check",
        "disk",
        "disk_dry_run",
        "said",
        "identity_ack",
        "mark_wind_down",
        # the stage pass's nudge of a holder at rest (§4.9c act 4, TD-3459), typed on the record's own host
        "stage_nudge",
        # the Tools page's acts on a node's logins (§4.2b *A node's logins*, TD-2768), addressed by `host`
        "tools_check",
        "login_label",
        "account_label",
        "login_account",
        "login_set",
        "login_note",
        "login_forget",
        "login_add",
    }
)
# The acts addressed by a `host` param rather than an `id`'s address (§4.4a *Acts across the link*): the link pops
# the param before the handler runs at the node.
# The eight acts on a node's logins (§4.2b *A node's logins*, TD-2768), each with what its person-only check says it
# does and the section it names: the home's routing step makes that check before anything crosses (§4.8), in the words
# the RPC's own `person_only` uses at the node, which a test holds it to.
LOGIN_ACTS = {
    "tools_check": ("check this host's tools again", "§4.2b *The page*"),
    "login_label": ("label a login", "§4.2b *Controls and verbs*"),
    "account_label": ("label an account", "§4.2b *Controls and verbs*"),
    "login_account": ("name a login's account", "§4.2b *Controls and verbs*"),
    "login_set": ("change a login's settings", "§4.2b *Controls and verbs*"),
    "login_note": ("edit a login's note", "§4.2b *Controls and verbs*"),
    "login_forget": ("forget a login", "§4.2b *Controls and verbs*"),
    "login_add": ("add a login", "§4.2b *Controls and verbs*"),
}
HOST_ADDRESSED = frozenset({"create", "name_check", "disk", "disk_dry_run", "said", *LOGIN_ACTS})
# The sweep's reading (§4.6, TD-1946) and the acts on a node's logins, after which the node makes a full read, each
# tool's `--version` run (§4.2b, TD-2768), are waited for DIGEST_TIMEOUT across the link, chosen by the method's name
# as DIGEST_READS chooses a read's; every other act waits ACT_TIMEOUT.
DIGEST_ACTS = frozenset({"disk", "disk_dry_run", "said", *LOGIN_ACTS})
# A dry run's one deadline over every kind (§4.6 *The sweep's reading*, TD-1946): inside the link's DIGEST_TIMEOUT,
# checked between steps, so the reply comes at most one step past it.
SWEEP_DRY_S = 240.0
# What the home owns and edits on its own copy (§4.4a "Each field has one owner"), and pushes to
# the node's replica in the same call so its stopping policies read the same intent. 4b generalises
# the push to every home-owned field on reconnect.
# `suspend` is deliberately **not** here (§4.8a, TD-077 a2): this set is what the home *forwards*
# to a node and then mirrors on its own copy, and a suspend forwarded that way would kill twice.
# The home does it the other way round — it marks its own record, which owns the field, and routes
# only the `kill`. `modes.HOME_EDITS` is the other table, and `suspend` **is** in that one: a node
# asked to suspend forwards the whole act here, or its mark would be wiped by the home's next copy.
HOME_EDITS = frozenset({"set_mode", "set_stop", "set_start", "set_grants", "set_controllers", "keep"})
# The controls a mode change may name as its `via` (design §4.5 *A taken-over member*, TD-1439): Focus,
# a card's more ▾, an Inbox row, `ao mode`. A start stamps `start` itself; any other word is dropped.
MODE_VIAS = frozenset({"focus", "card", "inbox", "cli"})
# What the home reads from the node whose name is the record's `host` (§4.4a, step 4b.1): a pane's
# screen, which only that node's tmux holds. Reads are never gated (§9 invariant 11), so these are
# their own set and cross as their own link method, `read`, whose allowlist is this set alone — a
# read can never reach an acting method through it, and `act`'s allowlist never grows by a read.
# A transcript is on its host too (TD-165), and so is the file a pane names (`paths`, TD-501), and
# the Git card's pick (`git_files`, TD-856).
NODE_READS = frozenset(
    {"tail", "explain", "log_tail", "transcript", "paths", "git_files", "conversations", "transcript_digest"}
)
TRANSCRIPT_TURNS_MAX = 500  # prompts one transcript read may ask for: a page is twenty
PATHS_RUNS_MAX = 8  # runs one `paths` read may ask about: one row of a pane (§4.6 *A path in the pane is a link*)
PATHS_RUN_CHARS = 512  # and the length of each
# What a `paths` read answers as nothing whatever the stat says (§4.6 *A path in the pane is a link*,
# TD-688): matched on the real path, so a symlink into one is text too. A floor, not a guarantee —
# extend it here. Three tuples: whole trees by prefix; a credential directory anywhere, by component
# or component pair (a pair is two components in a row); a credential file by name (`fnmatch`).
# ShiftLead's own token file is a container node's `nodes/<name>/env` (§4.4a, `ContainerNode.env_file`:
# a `GH_TOKEN` and a `DOPPLER_TOKEN`); the Telegram secret is Doppler's, the settings hold its name (§4.10).
PATHS_PRIVATE = (
    ("/proc", "/sys", "/dev"),
    (".ssh", ".gnupg", ".aws", ".doppler", ".kube", ".password-store")
    + (".config/doppler", ".config/gcloud", ".config/gh"),
    (".netrc", ".git-credentials", ".npmrc", ".pypirc", ".claude.json", ".credentials.json", ".docker/config.json")
    + (".bash_history", ".zsh_history", "*.pem", "*.key", ".env", ".env.*", "nodes/*/env"),
)


def _oldest_first(found: dict[str, MailEntry], chains: list[list[str]]) -> list[MailEntry]:
    """A thread's entries oldest first (TD-136). `at` is whole seconds, so a reply and the next
    question can share one; each mailbox, though, holds its entries in the order they landed, and a
    reply comes after what it answers, and whatever settled a question (its outcome, or asking
    again on the thread) after the reply that answered it. So the order is a merge all of those
    agree with — taking the earliest `at` (then id) among the entries free to go next."""
    succ: dict[str, set[str]] = {i: set() for i in found}
    indeg = dict.fromkeys(found, 0)
    answers = [[e.reply_to, e.id] for e in found.values() if e.reply_to in found]
    settled = [
        [e.closed_by, e.outcome.get("by")]
        for e in found.values()
        if e.outcome and e.closed_by in found and e.outcome.get("by") in found
    ]
    # a replaced outcome's note (`was`, TD-1694) goes after the answer too, and before its replacement's
    for e in found.values():
        was = (e.outcome or {}).get("was") or {}
        if was.get("by") in found and e.closed_by in found:
            settled.append([e.closed_by, was["by"], *([e.outcome["by"]] if e.outcome.get("by") in found else [])])
    for chain in [*chains, *answers, *settled]:
        for a, b in zip(chain, chain[1:], strict=False):
            if b not in succ[a]:
                succ[a].add(b)
                indeg[b] += 1
    ready = [(found[i].at, i) for i, n in indeg.items() if n == 0]
    heapq.heapify(ready)
    out: list[MailEntry] = []
    while ready:
        _, i = heapq.heappop(ready)
        out.append(found[i])
        for b in succ[i]:
            indeg[b] -= 1
            if indeg[b] == 0:
                heapq.heappush(ready, (found[b].at, b))
    placed = {e.id for e in out}
    left = sorted((e for e in found.values() if e.id not in placed), key=lambda e: (e.at, e.id))
    return out + left  # boxes that disagree (never expected) still lose nothing


# What the home pushes a node about each of its records (§4.4a "The home pushes each node its
# records' policy fields as they change", step 4b.2): the home-owned fields, less the mailbox — the
# inbox, outbox, threads, wakes, `mail_decided` and `last_read_at` stay the home's, and no message body ever reaches
# a node — less `sends`, which every pane's own node writes first (a send runs there) and the merge
# unions, and less `superseded_by`, which each end writes for itself: the node when a resume there
# supersedes a record, the home when the successor's report says so (`supersedes`, node-owned;
# `_take_supersession`, TD-057). Less the mode's stamp too, display only and stamped on the home's copy
# alone (§4.5 *A taken-over member*, TD-1439): no policy at the node reads it.
INTENT_FIELDS = HOME_OWNED - frozenset(
    {
        "inbox",
        "outbox",
        "threads",
        "wakes",
        "mail_decided",
        "last_read_at",
        "sends",
        "superseded_by",
        "mode_at",
        "mode_by",
        "mode_via",
    }
)


def fill_ceiling(mark: Any) -> bool:
    """A seat's fill ceiling, plain or held (§6 rule 3, TD-1422): `{why: fill}` — what a person's restart
    clears (§6 rule 2 *A person's restart*). A lost brief's and a crash ceiling are not."""
    return isinstance(mark, dict) and mark.get("why") == "fill"


def fill_lapses(mark: Any) -> bool:
    """A seat's fill ceiling that lapses after `FILL_WINDOW` (§6 rule 3 *The ceiling is a rate, not a stop*,
    TD-1422): `{why: fill}` without `held`. A lost brief's, a crash ceiling and a held second trip stay."""
    return isinstance(mark, dict) and mark.get("why") == "fill" and not mark.get("held")


def restart_waits(
    restart_wanted: Any, restart_ceiling: Any, restart_blocked: Any, superseded_by: Any, state: Any
) -> dict[str, Any] | None:
    """The one test of *this record's mark draws a restart row* (§4.5a **Inbox row: restart**, §4.4 *A holder
    waiting on a restart is not stalled*, TD-1856): `{at, word, lapses}` — the mark's own time, its short word and
    whether it is a plain fill mark that lapses (`fill_lapses`) — else None. Not superseded; a `restart_ceiling` or
    `restart_blocked` dict whatever the record reads; an `early` `restart_wanted` only while it reads idle or
    exited. The short word: *restart wanted · repeats <ref>* or *restart wanted · early*; *brief lost twice*,
    *fills exhausted* or *restarts exhausted* for a ceiling, by its `why`; *restart held*. The Inbox row's full
    words stay the UI's; the Inbox's `restart_mark`, the told row and the Queue's row word all read this."""
    if superseded_by:
        return None
    if isinstance(restart_ceiling, dict):
        why = restart_ceiling.get("why")
        word = {"lost-brief": "brief lost twice", "fill": "fills exhausted"}.get(str(why), "restarts exhausted")
        return {"at": str(restart_ceiling.get("at") or ""), "word": word, "lapses": fill_lapses(restart_ceiling)}
    if isinstance(restart_blocked, dict):
        return {"at": str(restart_blocked.get("at") or ""), "word": "restart held", "lapses": False}
    if isinstance(restart_wanted, dict) and restart_wanted.get("early") and state in ("idle", "exited"):
        repeat = restart_wanted.get("repeat")
        ref = repeat.get("ref") if isinstance(repeat, dict) else None
        word = f"restart wanted · repeats {ref}" if ref else "restart wanted · early"
        return {"at": str(restart_wanted.get("at") or ""), "word": word, "lapses": False}
    return None


_COUNT_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")


def pushed_ceiling_words(count: Any) -> str:
    """The words of a `why: pushed` `restart_ceiling` (§4.5a **Inbox row: restart**, §4.9a *A pushed commit is
    new work*, TD-1900), the Inbox row's and the card's slot's: *restarts exhausted · 6 in 2 h — pushed restarts
    counted, it restarted six times in two hours*, `count` the mark's."""
    n = count if isinstance(count, int) and not isinstance(count, bool) else None
    said = _COUNT_WORDS[n] if n is not None and 0 <= n < len(_COUNT_WORDS) else (str(n) if n is not None else "?")
    return (
        f"restarts exhausted · {n if n is not None else '?'} in 2 h — pushed restarts counted, "
        f"it restarted {said} times in two hours"
    )


def restart_waits_of(rec: Any) -> dict[str, Any] | None:
    """`restart_waits` read from a `Session`'s own fields."""
    return restart_waits(rec.restart_wanted, rec.restart_ceiling, rec.restart_blocked, rec.superseded_by, rec.state)


def ended_unheld(s: Session) -> bool:
    """Whether a close with `if_ended` may close `s` (§4.9c act 5, TD-2679): it reads `exited`, unattended,
    unsuspended and not `moving`."""
    return s.state == "exited" and bool(s.unattended) and not s.suspended and not s.moving


def closer_of(caller: Any, closer: Any, at: str) -> dict[str, Any]:
    """A close's `closer: {by, why, at}` (§4.5 row 5 (b), TD-265): `closer` as handed in — the
    tick's word, or the home's over the link — only from a call with no session caller; otherwise
    `person` for no caller and the caller's id for a session, which the acting gate verified. A handed-in
    `wound_down_by` (rule 9's close of a manager after a Wind down, TD-1898) is kept on the same terms."""
    if mail.is_person(caller) and isinstance(closer, dict) and closer.get("by"):
        why = closer.get("why")
        out = {"by": str(closer["by"]), "why": str(why) if why else None, "at": at}
        if closer.get("wound_down_by"):
            out["wound_down_by"] = str(closer["wound_down_by"])  # rule 9's manager close after a Wind down (TD-1898)
        return out
    return {"by": "person" if mail.is_person(caller) else str(caller), "why": None, "at": at}


def run_ended(s: Session, caller: Any, restart: Any, at: str) -> dict[str, Any] | None:
    """The mark a Close writes on a run-only member (design §4.9 *A member started from the form*, TD-1166):
    `closed_for: {why: run_ended}`, so rule 8 never replays it and the next Start does not plan it — on any
    Close but a person's Restart's own (`restart`, honoured only from a call with no session caller, as a
    handed-in `closer` is), whose create supersedes the record or leaves it pressable again. None for a
    record that is not run-only."""
    if not s.run_only or (restart and mail.is_person(caller)):
        return None
    return {"why": "run_ended", "closed_at": at}


# A checkout's files read across the link for a team start (§4.4a "Teams across hosts", step
# 4b.3): its repo config and the briefs its roles name. A read across a trust boundary, so bounded:
# at most this many files per call, each at most this many bytes, and only inside the checkout.
FILES_MAX = 16
FILE_CAP = 256 * 1024
# The home's nightly tarball of its store (§4.4a "When the home is lost", step 4b.3): what goes in,
# relative to SHIFTLEAD_HOME — the org's records, the files that say what the org is, the home's `host`
# record, and what the person wrote at the home but a node's `env` and a registry `hosts.yml` names
# (TD-2865) — and how many days are kept. Nothing else: never a node's `env`, a token, a run log or a
# socket, nor the switch-over's `journal.json` or `before/` (§4.4a *What the backup does not carry*).
BACKUP_KEEP = 7
BACKUP_MEMBERS = (
    "sessions",
    "remote",
    "person_inbox.json",
    "org.yml",
    "hosts.yml",
    "profiles.yml",
    "logins.yml",  # the host's logins (§4.2b *Where it lives*, TD-1974)
    "settings.yml",
    "witnessed",  # the witness log (§4.4 *The home keeps a log of what it witnesses*, TD-1386)
    "host-log.toml",  # its host file, the person's once written (§4.4 *The host file*, TD-1390)
    "flows",  # the org's flows (§4.4a *When the home is lost*, §4.9c *Where flows and roles live*, TD-2865)
    "roles",  # the org's roles (§4.4a *When the home is lost*, §4.9c *Where flows and roles live*, TD-2865)
    "briefs",  # the org's briefs (§4.4a *When the home is lost*, §4.9c *Where a brief lives*, TD-2865)
    # the home's own roster, the literal file whatever `hosts.yml`'s `repos_registry:` names (§4.4a, §5, TD-2865)
    "repos.txt",
    "switch-over/answers.yml",  # the person's answers (§4.4a *When the home is lost*, §4.9e, TD-2865)
    # the home's whole `host` record as `HostStore` keeps it (§4.4a *When the home is lost*, §6 *Balance*, §4.9d
    # *Started is a mark the home keeps*, TD-2865): the team marks, whose loss would start a wound-down team at
    # its schedule's next reset, the last tick, the alert spells, `ended_runs` and the rest
    "host.json",
)
REPORT_EVERY = 5.0  # seconds between a node's reports of one record whose state did not move (§4.4a)
# The usage endpoint is the fallback, asked on demand (design §4.4 *Usage*, TD-233 slice 3): an
# account is asked only when its reading is older than `USAGE_FRESH`, at most once per
# `USAGE_FRESH`, and not for `USAGE_COOL` after a `rate_limited` answer (a longer `Retry-After` is
# kept). The endpoint refused five-minute polls for hours (TD-231), and a back-off that doubled
# could not learn a window the endpoint never names; the tool itself spends the same allowance.
USAGE_FRESH = 900.0
USAGE_COOL = 3600.0
# A window only the endpoint gives (a per-model weekly one) is asked for this often while the account
# reports and a reserve names the window or it stood within ten points of its cap (TD-233 slice 2).
USAGE_ONLY_EVERY = 3600.0
# Seconds between reads of the repo facts (design §4.4 *Repo facts*, TD-176): each registered
# checkout's PRs through `gh` and its ledger's git history, in a thread. The ledger itself is
# re-read on any tick its file's mtime moved, since that read is a local file.
REPOS_EVERY = 300.0
GH_TIMEOUT = 30.0  # one `gh` read the home makes at a request, e.g. a `done`'s checks (TD-637)
# Seconds between reads of each registered checkout's attention board (design §4.4 *Each reading has
# one owner*, *The boards*, TD-615): a plain read, and only of a board whose file or day moved since
# the last; origin's side is read on the `REPOS_EVERY` pass, and at once after a write-back.
BOARD_EVERY = 60.0
REMOVED_GUARD_SECONDS = 60.0  # how long a removed session's name is checked against re-adoption


class RpcError(Exception):
    """A refusal the caller is meant to act on. `data` rides along in the error envelope — the id
    of the session that already holds a name, say, so `ao new --json` can print it (design §4.1)."""

    def __init__(self, message: str, **data: Any):
        super().__init__(message)
        self.data = data


class LeadTyped(RpcError):
    """`_type`'s line went in as keys and its paste was refused (§4.1, TD-347): the composer holds the
    line alone, which a retry must not submit — nor recognise by reading it back, since the tool may
    paint a long line over two rows and the composer read returns only the first (review of PR #1158)."""


def person_only(
    caller: Any,
    act: str,
    section: str,
    records: Mapping[str, Session],
    *,
    session_ok: bool = False,
    own_end_ok: bool = False,
) -> None:
    """The one check of a person's own act (`mail.PERSON_ONLY`, design §4.8 *A person's own act is a
    named RPC, and the gate is one list*): the first statement of each such RPC, refusing every
    session in one shape — who called, what it may not do, the section that says why — but the
    person's own shell (`mail.person_shell`, TD-580), read from `records` at the call: the one graph
    (`_graph`), so a node's shell forwarding a home edit is read from the home's copy of its record
    under `id@host`. A caller it does not hold stays a session, refused. With `session_ok` — set by
    `mail.PERSON_SESSION`'s RPCs alone — a person's session (`mail.person_session`) passes too, and the
    refusal names it (§4.8 *A person's session passes one of them*, TD-1117). With `own_end_ok` — set by
    `thread` alone — an own end (`mail.own_end`) passes whatever its `controllers`, since a session the
    person starts from a Queue card has the team's live manager as its controller (§4.8, TD-1066). Every one
    reads `records` as the one graph: a record on a host that carries no person passes none of them, and
    one of the person's shape is told why (`mail.personless_words`, §4.4a, TD-3015)."""
    if mail.as_person(caller, records):
        return
    if session_ok and isinstance(caller, str) and mail.person_session(records.get(caller), records=records):
        return
    if own_end_ok and isinstance(caller, str) and (record := records.get(caller)) and mail.own_end(record, records):
        return
    if why := mail.personless_words(caller, records):
        # §4.4a *A node that carries no person* (TD-3015): the person's shape on such a host is a session's
        raise RpcError(f"{caller} cannot {act}: {why}")
    but = "the person's own shell" + (" and a session the person started by hand" if session_ok else "")
    but += " and an own end of the person's" if own_end_ok else ""
    raise RpcError(f"{caller} cannot {act}: a person's own act, refused to every session but {but} (design {section})")


def mint_draft() -> str:
    """A new draft token (§4.4 *The Add entry form's draft*, TD-630): `draft-<8 hex>` whose folder
    does not exist yet; the folder itself is made by the first file's write."""
    while True:
        token = f"draft-{secrets.token_hex(4)}"
        if not (paths.attachments_dir() / token).exists():
            return token


def draft_folder(draft: Any, act: str) -> Path:
    """The Add entry form's draft folder a call names (design §4.4 *The Add entry form's draft*,
    TD-630), refused in words unless it is a `draft-<8 hex>` token whose folder this host holds and
    no way out has claimed: a claimed draft's files are the claimer's, and a node holds no draft
    (the form attaches at the home; *this call does not cross the link*)."""
    token = str(draft or "")
    if not paths.DRAFT.fullmatch(token):
        raise RpcError(f"{act}: {token!r} is not a draft (draft-<8 hex>, as attach mints it)")
    folder = paths.attachments_dir() / token
    if folder.is_symlink() or not folder.is_dir():
        raise RpcError(f"{act}: no draft {token} on this host (swept after a day unclaimed, or another host's)")
    if (folder / paths.DRAFT_CLAIM).exists():
        raise RpcError(f"{act}: draft {token} is already claimed")
    return folder


MODEL_FILE = "shiftlead-agent-model"


def model_env(adapter: str, model: str | None, directory: Path) -> dict[str, str]:
    """`AGENT_MODEL` (`<adapter>/<the profile's alias>`, absent where the profile names none) and
    `AGENT_MODEL_FILE` (the session's git directory's `shiftlead-agent-model`, absent outside a git
    tree), for a commit hook's `Agent-Model:` trailer (design §4.2 *And the model*, TD-638). A record
    with no agent gets neither. No file yet: the full id is the tool's to report, so an earlier run's
    file in the same git directory is removed rather than read as this run's."""
    if not adapters.has_agent(adapter):
        return {}
    env = {"AGENT_MODEL": f"{adapter}/{model}"} if model else {}
    if git_dir := absolute_git_dir(directory):
        env["AGENT_MODEL_FILE"] = str(Path(git_dir) / MODEL_FILE)
        try:
            Path(env["AGENT_MODEL_FILE"]).unlink(missing_ok=True)
        except OSError as e:
            log.warning("could not remove %s: %s", env["AGENT_MODEL_FILE"], e)
    return env


def limit_is_modal(s: Session | None, adapter: Any) -> bool:
    """Whether a record's `limited` is a modal screen rule's (design §4.3 *The limit dialog is read off the
    screen*): `scraped`, and the adapter's `explain` on the record's own tail a `modal` match. A title
    adapter is asked without a title, so its manifest alone answers. No record, no `explain`, or no match
    is not modal."""
    if s is None or s.state != "limited" or s.confidence != "scraped":
        return False  # asked of every view and every send: only a scraped `limited` reads its tail
    explain = getattr(adapter, "explain", None)
    m = explain(s.tail) if explain is not None else None
    return bool(m is not None and m.modal)


def write_model_file(s: Session) -> None:
    """`<adapter>/<model>` into the record's `AGENT_MODEL_FILE`, called where `model` is set or changes
    (§4.2, TD-638). A write that fails is logged, never the caller's."""
    if not (s.model_file and s.model):
        return
    try:
        Path(s.model_file).write_text(f"{s.adapter}/{s.model}\n")
    except OSError as e:
        log.warning("%s: could not write %s: %s", s.id, s.model_file, e)


def claim_draft(folder: Path, by: str, now: datetime) -> None:
    """A draft claimed at a way out's press (§4.4 *The Add entry form's draft*, TD-630): `claimed.json`
    `{by, at}` in its folder, `by` the new session's id or `hand:<the ask's id>` — the one link the
    sweep reads, so no record gains a field. Written whole under a temporary name and linked into
    place, so a second claimant (a double press) is refused rather than writing over the first."""
    tmp = folder / f".{paths.DRAFT_CLAIM}.{os.getpid()}.{time.monotonic_ns()}.tmp"
    tmp.write_text(json.dumps({"by": by, "at": now.isoformat()}) + "\n", encoding="utf-8")
    try:
        os.link(tmp, folder / paths.DRAFT_CLAIM)
    except FileExistsError:
        raise RpcError(f"draft {folder.name} is already claimed") from None
    finally:
        tmp.unlink(missing_ok=True)


def claim_entries(folder: Path, repo: str, ids: list[str], now: datetime) -> None:
    """The ledger entries a hand-off became, written into its draft folder's claim (§4.9f *Pictures outlive their
    note*, TD-3638): `repo` and `entries`, added to any already there, so the sweep keeps the folder while one is
    open. A folder with no claim is claimed now. Replaced whole, under a temporary name."""
    claim = read_draft_claim(folder) or {"by": "", "at": now.isoformat()}
    had = claim.get("entries") or []
    claim |= {"repo": repo, "entries": list(dict.fromkeys([*had, *ids]))}
    claim.pop("closed_at", None)
    write_draft_claim(folder, claim)


def write_draft_claim(folder: Path, claim: dict[str, Any]) -> None:
    """A draft folder's claim replaced whole, under a temporary name."""
    tmp = folder / f".{paths.DRAFT_CLAIM}.{os.getpid()}.{time.monotonic_ns()}.tmp"
    tmp.write_text(json.dumps(claim) + "\n", encoding="utf-8")
    os.replace(tmp, folder / paths.DRAFT_CLAIM)


def read_draft_claim(folder: Path) -> dict[str, Any] | None:
    """A draft folder's claim, or None where it has none; one that cannot be read is a claim by
    nobody, kept rather than swept as unclaimed (the person's files are the safe direction)."""
    f = folder / paths.DRAFT_CLAIM
    try:
        got = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"by": "", "at": ""}
    return got if isinstance(got, dict) else {"by": "", "at": ""}


def _is_branch_claim(e: Any) -> bool:
    """A derived `claimed` entry with no PR: only the branch it came from ever supported it, so it
    is the one kind of report entry the tick may retire (TD-045)."""
    return e.source != "declared" and e.status == "claimed" and not e.pr


def _without_finished_designs(progress: list[Any], done: Collection[str]) -> list[Any]:
    """Derived reports less the branch claims on an entry whose design is done (`queue.finished_designs`): the set
    `retire_branch_claims` deletes, never written (§4.8 *A finished design lets go of its derived claim*, TD-1725)."""
    return [e for e in progress if not (_is_branch_claim(e) and e.ref in done)]


class _Wait:
    """One session (or person) blocked in `wait` (design §4.10: *blocked in `wait`* is what makes a
    session reachable). Registered while the RPC is blocked, removed the moment it returns or its
    connection closes, so the tick's decision never finds a ghost."""

    def __init__(self, caller: str | None) -> None:
        self.caller = caller
        self.poke = asyncio.Event()


PEER_UNREADABLE = (-1, -1)  # a socket whose credential could not be read: classified *unknown*, never skipped


def _peer_pid(writer: asyncio.StreamWriter) -> tuple[int, int] | None:
    """The pid and effective uid at the other end of a unix socket (`SO_PEERCRED`: pid, uid, gid).
    None only where there is no socket to ask — an in-memory stream, a platform without
    `SO_PEERCRED`; `PEER_UNREADABLE` where the socket's credential cannot be read; a pid of 0 (not
    visible in this pid namespace) is passed on, for the classification to read (§4.8a, TD-1093)."""
    sock = writer.get_extra_info("socket")
    if sock is None or not hasattr(socket, "SO_PEERCRED"):
        return None
    try:
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    except OSError:
        return PEER_UNREADABLE
    pid, uid, _gid = struct.unpack("3i", raw)
    return pid, uid


def _peer_args(writer: asyncio.StreamWriter) -> dict[str, int | None]:
    """`_dispatch`'s `peer` and `peer_uid` for a connection, from `_peer_pid`."""
    cred = _peer_pid(writer)
    return {"peer": None, "peer_uid": None} if cred is None else {"peer": cred[0], "peer_uid": cred[1]}


def _reply_line(req: dict[str, Any], reply: dict[str, Any]) -> bytes:
    """One reply is one line. A line longer than the limit every client opens its stream with is a
    line no client can read: the reader raises `Separator is found, but chunk is longer than
    limit`, the connection is lost, and the agent's log says nothing — on 2026-09-17 a `list` that
    had grown past asyncio's 64 KiB default took every `ao` on the machine down at once, and a
    person had to work out why (TD-066). So the agent refuses its own oversize reply rather than
    writing it: the request is answered, in words, against its own id, and the method that produced
    it is logged."""
    line = (json.dumps(reply) + "\n").encode()
    if len(line) <= link.FRAME_LIMIT:
        return line
    method = req.get("method")
    log.error("reply to %s is %d bytes, past the %d-byte line limit: refused", method, len(line), link.FRAME_LIMIT)
    refusal = {
        "id": reply.get("id", req.get("id")),
        "error": (
            f"the reply to {method!r} is {len(line)} bytes, past the {link.FRAME_LIMIT}-byte line "
            "limit — ask for less of it, or raise the limit at both ends"
        ),
    }
    return (json.dumps(refusal) + "\n").encode()


def backup_store(day: str) -> Path | None:
    """`backups/store-<day>.tar.gz` of `BACKUP_MEMBERS` under SHIFTLEAD_HOME (design §4.4a "When
    the home is lost", TD-057 step 4b.3), mode `0600`, written under a temporary name and renamed
    so a half-written tarball never counts as one; the newest `BACKUP_KEEP` kept. Regular files
    only — a socket, a symlink or anything else found among them is not followed. None when
    today's already exists. Blocking: run it in a thread."""
    out_dir = paths.backups_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    target = out_dir / f"store-{day}.tar.gz"
    if target.exists():
        return None
    home = paths.home()
    tmp = out_dir / f".store-{day}.tar.gz.part"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh, tarfile.open(fileobj=fh, mode="w:gz") as tar:
            for member in BACKUP_MEMBERS:
                top = home / member
                for f in sorted([top] if top.is_file() else top.rglob("*") if top.is_dir() else []):
                    if f.is_file() and not f.is_symlink():
                        tar.add(f, arcname=str(f.relative_to(home)), recursive=False)
        os.chmod(tmp, 0o600)
        tmp.rename(target)
    finally:
        tmp.unlink(missing_ok=True)
    for old in sorted(out_dir.glob("store-*.tar.gz"))[:-BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    return target


def read_checkout(directory: Any, rel_paths: Any) -> dict[str, Any]:
    """Files inside one checkout, by their paths relative to it (design §4.4a "Teams across
    hosts", step 4b.3): `{dir, files: {path: text, or None when there is no such file}}`. A file
    read across a trust boundary, so everything is refused rather than guessed: a directory that
    is not one, an absolute path or one that climbs out, a path — symlinks followed — that
    resolves outside the checkout, anything but a regular file, a file over `FILE_CAP` bytes, and
    more than `FILES_MAX` paths. Blocking: run it in a thread."""
    if not directory or not str(directory).strip():
        raise ValueError("no checkout named")
    try:
        root = Path(str(directory)).expanduser().resolve(strict=True)
    except OSError:
        raise ValueError(f"{directory} does not exist here") from None
    if not root.is_dir():
        raise ValueError(f"{directory} is not a directory")
    if not (root / ".git").exists():
        # a team's checkout is a repo (a worktree's `.git` is a file): a directory that is not one
        # — a home directory, `~/.ssh` — is not read, whoever asks (review of PR #224)
        raise ValueError(f"{directory} is not a git checkout")
    wanted = [str(p) for p in (rel_paths or [])]
    if len(wanted) > FILES_MAX:
        raise ValueError(f"{len(wanted)} files asked for: at most {FILES_MAX} in one call")
    out: dict[str, str | None] = {}
    for rel in wanted:
        if not rel.strip() or Path(rel).is_absolute():
            raise ValueError(f"{rel!r}: a path relative to the checkout, please")
        full = (root / rel).resolve()  # symlinks followed, then checked: a link out is refused like `..`
        if not full.is_relative_to(root):
            raise ValueError(f"{rel}: outside the checkout {root}")
        if not full.exists():
            out[rel] = None
            continue
        out[rel] = _read_capped(full, rel)
    return {"dir": str(root), "files": out}


def _read_capped(full: Path, rel: str) -> str:
    """One file, judged and read through one descriptor (review of PR #224): opened without
    blocking and without following a final symlink swapped in since the check, then `fstat` says
    whether it is a regular file, and no more than `FILE_CAP` + 1 bytes are ever read — so a file
    replaced by a FIFO, or grown, between the check and the read is refused rather than trusted."""
    try:
        fd = os.open(full, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError as e:
        raise ValueError(f"{rel}: cannot be read ({e.strerror or e})") from None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError(f"{rel}: not a regular file")
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(FILE_CAP + 1)
    if len(data) > FILE_CAP:
        raise ValueError(f"{rel}: over {FILE_CAP} bytes, which is not a repo config or a brief")
    return data.decode("utf-8", errors="replace")


def _drop_unknown(method: Any, params: dict[str, Any]) -> list[str]:
    """Design §4.4, TD-062 fix (b): remove the parameters `method` does not take and name them,
    so a client newer than this host agent degrades instead of failing.

    The other half of the skew rule — a client never sends a parameter it has not set (§4.4,
    `LocalClient.call`) — means a dropped parameter is always one the caller *did* set, i.e. a
    feature this agent predates. The call still runs, without it, and the reply says which ones
    went: `ao` prints that line, so the skew is visible rather than silent. A method that takes
    `**kwargs` (`rpc_hook`) accepts everything and nothing is dropped.
    """
    sig = inspect.signature(method).parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.values()):
        return []
    dropped = sorted(k for k in params if k not in sig)
    for k in dropped:
        del params[k]
    return dropped


_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")  # title sets etc.
_CSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ESC_OTHER = re.compile(r"\x1b[ -/]*[0-~]")  # remaining ESC sequences (charset, keypad, …)


def _prune_tallies(r: Session) -> None:
    """A thread's tally lives as long as the record holds an entry of it (§4.10): pruned with its
    last entry — by retention or by a person's delete — or it would grow by one key per message
    forever (TD-066). A reply must name an entry the replier holds, so a pruned thread cannot come
    back. Pair tallies are windowed by `_pair` and stay."""
    held = {e.root for e in (*r.inbox, *r.outbox)}
    for key in [k for k in r.threads if not k.startswith("pair:") and k not in held]:
        del r.threads[key]


LAUNCH_KEYS = (
    "name", "dir", "adapter", "profile", "repo", "worktree", "argv", "unattended", "prompt", "capabilities",
    "lane", "role", "ledger", "team", "project", "run_until", "wrapup_prompt", "pause_prompt", "resume_prompt",
    "seat", "builtin", "review", "context_bound", "prompt_from", "start_context", "start_parts", "run_only",
    "scale",
    "login", "seat_model", "login_list", "stage", "permission_prompts",
)  # fmt: skip


def launch_params(given: dict[str, Any]) -> dict[str, Any]:
    """The create's own arguments a launch record keeps (design §6): what a replay hands to `create`
    again, taken from the call as it arrived — never the conversation (`resume`), the caller, or
    the mail hand-over, which are the start's own and not the session's. `stage`, the launch's kind, is kept only
    where one was given (TD-2562), so a session that is no stage's has none in its launch record."""
    return {
        k: given[k]
        for k in LAUNCH_KEYS
        if k in given and given[k] is not None and (k != "stage" or (given[k] and given[k] is not True))
    }


def _alarm_since(s: Session) -> str:
    """When an alarm row began: the first alarm's own time, not the record's state transition."""
    first = (s.identity_alarms or [{}])[0]
    return str(first.get("at") or first.get("first") or "")


def _ended_by(s: Session, slot: str, was: str) -> str:
    """The word for a state row that ended **because its session did** (design §4.10 rule 2,
    TD-088): the record now reads `exited` or `closed`, so the home can tell, and *resolved* — the
    word for when it cannot — would tell a person whose question a worker died holding that it had
    sorted itself out. An alarm row does not end with the session, and an `unpushed` row is itself
    a row of an exited record, so the exit is not what ended it; a close is.

    The record still standing tells the rest (TD-308): an `unpushed` row whose record reads its git
    clean — nothing uncommitted, nothing unpushed — ended because its work was pushed (a forget
    leaves no record to read; a git read that failed, `git: None`, tells nothing); a pending that
    cleared with no `decide`, the record no longer waiting on anyone, was answered in the terminal,
    since an act's own word (*allowed by you*, *resumed*) is read before this one — a permission
    whose hook timed out into the terminal's own question is still waiting, so not that; a
    `limited` row ended when the limit reset. A `stalled?` row that cleared stays *resolved*:
    nothing says why output resumed. One limit is known: a row that was only uncommitted files,
    discarded rather than pushed, also reads *pushed*, since the home keeps no record of which
    fact made the row."""
    if slot != "state":
        return ""
    if s.state == "closed":
        return "the session was closed"
    if s.state == "exited" and was != "unpushed":
        return "the session exited"
    if was == "unpushed":
        # *pushed* is a claim a person reads: only a reading that knows both counts are nothing makes it; a count
        # missing or not a number tells nothing, as a failed read does (TD-3431)
        return "pushed" if clean_and_pushed(s.git) else ""
    if was in ("permission", "question", "needs"):
        return "answered in the terminal" if s.state != "needs-you" else ""
    if was == "limited":
        return "the limit reset"
    return ""


def _alarm_report(s: Session, mode: str | None) -> str:
    """The words **Log TD** hands on (design §4.8a *An alarm's answers*, TD-077 b). Composed by
    the home from the alarm's own fields and the record's, so nothing here is a model's prose
    being passed off as a report: the two lines a session wrote — its `doing` and its report
    line — are quoted as text and labelled, and everything else is a field.

    It says which identity mode the alarm was raised under, because *observe* records what
    *enforce* would have refused and a reader needs to know which they are looking at. That is
    the mode on the alarm itself — the raising host's — and `mode` (this host's) only for a record
    of this host whose alarm predates the field; for a node's record without it the clause is left
    out rather than said with the home's mode under the node's name (review of PR #318)."""
    a = (s.identity_alarms or [{}])[0]
    n = len(s.identity_alarms or [])
    mode = a.get("mode") or mode
    lines = [
        f"Identity alarm on {s.name} ({s.id}) — this session made a request under another session's name.",
        f"channel: {a.get('channel') or 'unknown'} · claimed: {a.get('claimed') or 'unknown'} "
        f"· rpc: {a.get('rpc') or 'unknown'} · seen {a.get('count') or 1}×",
        f"first {a.get('first') or a.get('at') or 'unknown'} · last {a.get('last') or a.get('at') or 'unknown'}"
        + (f" · raised on {s.host} in identity {mode}" if mode else ""),
    ]
    if n > 1:
        lines.append(f"and {n - 1} more distinct claim{'' if n == 2 else 's'} on the same record.")
    if doing := (s.doing or {}).get("text"):
        lines.append(f'it said it was doing: "{doing}"')
    if line := report_line(s.view()):
        lines.append(f"its report line: {line}")
    lines.append(
        "This is either a bug of ours or a session misbehaving. File it where work is picked up, "
        'then report the outcome: ao msg person --outcome done|blocked|dropped "<one line>" --for <this id>.'
    )
    return "\n".join(lines)


def _alarm_words(s: Session) -> str:
    """The record's newest identity alarm in words (design §4.8a, TD-2709): what `suspend` writes as
    `suspended.why` and what the alarm's Inbox row and trail entry say, worded as the card's mark words it."""
    newest = identity.newest_alarm(s.identity_alarms)
    return identity.alarm_words(newest) if newest else "an identity alarm"


def _older(stamp: Any, now: datetime) -> bool:
    """Past the retention window, for a trail entry's own stamp. An unreadable stamp is kept: the
    trail is evidence, and losing it to a bad clock would be worse than one stale row."""
    if mail.MAIL_RETENTION is None or not stamp:
        return False
    try:
        return _parse(str(stamp)) + mail.MAIL_RETENTION <= now
    except (ValueError, TypeError):
        return False


def _urgent(s: Session) -> str:
    """What a node reports at once when it moves (§4.4a): the rest waits for `REPORT_EVERY`."""
    return json.dumps([s.state, s.exit_code, s.pane, s.pending.to_dict() if s.pending else None])


def _controllers(ids: list[Any]) -> list[str]:
    """Session ids for a `controllers` list (design §4.8): stripped, deduped, order kept. Ids are
    not checked against live records on purpose — a controller that has exited keeps its entry
    (§4.8: an exited lead's workers are surfaced, not silently released), and a list may
    be set before the session it names is created."""
    out: list[str] = []
    for raw in ids:
        cid = str(raw).strip()
        if not cid:
            raise RpcError("a controller is a session id, not an empty string")
        if cid not in out:
            out.append(cid)
    return out


def _lane(refs: list[str]) -> list[str]:
    """The references a session was handed (design §4.8), in the order given and each canonical, so
    a listed reference and the session's own claim are the same string. `free-pick` is a lane of its own.
    An `owner:<word>` narrows the lane (§6 rule 6, TD-227): set aside before the checks, kept last
    as `owner:<word>`, and never a lane by itself."""
    owners = list(dict.fromkeys(f"{OWNER_WORD}{o}" for r in refs if (o := owner_word(r))))
    bad = [r for r in refs if str(r).strip().lower().startswith(OWNER_WORD) and owner_word(r) is None]
    if bad:
        raise RpcError(f"an owner word names an owner: `owner:<word>`, not {bad[0]!r}")
    refs = [r for r in refs if owner_word(r) is None]
    if owners and not refs:
        raise RpcError("an owner word narrows a lane and is not one: give it `free-pick` or references")
    if [r for r in refs if str(r).strip() == "free-pick"]:
        if len(refs) > 1:
            raise RpcError("a lane is either `free-pick` or a list of references, not both")
        return ["free-pick", *owners]
    # deduped after canonicalisation: `--lane TD-027,td-27` is one reference, so the record keeps it once
    return [*dict.fromkeys(_ref(r) for r in refs), *owners]


def _review(review: Any) -> dict[str, Any] | None:
    """A role preset's `review:` as the record keeps it (design §4.9b *The reader*, TD-093)."""
    try:
        return normalize_review(review)
    except ValueError as e:
        raise RpcError(str(e)) from None


def _scale(scale: Any) -> dict[str, Any] | None:
    """An extra's mark as the create is handed it (design §4.9 *Scaling with the work*, td-max, TD-1545):
    `{line}`, the member line's or the seat's name it is an extra of, or None. The tick's `last` is its own,
    never a create's, so a mark carrying anything else is refused."""
    if scale is None:
        return None
    line = scale.get("line") if isinstance(scale, dict) else None
    if not isinstance(scale, dict) or set(scale) != {"line"} or not isinstance(line, str) or not line.strip():
        raise RpcError(f"scale is {{line: <the line's or seat's name>}} (§4.9 Scaling with the work), not {scale!r}")
    return {"line": line.strip()}


def permission_word(word: Any, switched: bool) -> str | None:
    """`create(permission_prompts=…)` checked (§4.9e *A stage's `prompts` rides the record and its launch record*,
    TD-2973): None where none is given; `ask` or `all` on a host switched over to logins; refused otherwise, any other
    word, and any word on a host still reading `profiles.yml`, where the profile's own `permission_prompts` stands."""
    if word is None:
        return None
    if word not in ("ask", "all"):
        raise RpcError(f"permission_prompts is ask or all, not {word!r} (design §4.9e)")
    if not switched:
        raise RpcError(
            "permission_prompts rides a launch on a switched host: this host still reads profiles.yml, where the "
            "profile's own permission_prompts stands (design §4.9e, §4.2a)"
        )
    return str(word)


def _on_login(  # noqa: C901 — TD-3723
    login: Any,
    adapter: str,
    profile: str,
    seat_model: Any,
    login_list: Any,
    home: Path | None = None,
    *,
    held: bool = False,
) -> dict[str, Any] | None:
    """A create's launch on a login (design §4.9e *The launch on a login*, TD-2068), resolved in this host's
    `logins.yml`: `{login, account, profile, login_list}`, the login's key, its account, the name it is read under as
    a profile and the list as given; None for a launch with no login. Refused, before anything is made: a seat model or
    a list with no login, a login this host does not hold, and a profile or an adapter that is not the login's. A
    `held` record (the director's, written with no session) keeps a seat model and a list with no login: its fill
    picks the login from them (§4.9d *How each one runs*)."""
    if seat_model is not None and (not isinstance(seat_model, str) or not seat_model.strip()):
        raise RpcError(f"seat_model is a model family's name, not {seat_model!r} (design §4.9e)")
    if login_list is not None and (
        not isinstance(login_list, list) or not all(isinstance(x, str) and x for x in login_list)
    ):
        raise RpcError(f"login_list is the logins' keys in order, not {login_list!r} (design §4.9e)")
    if not login:
        if (seat_model or login_list) and not held:
            raise RpcError("seat_model and login_list ride a launch on a login: name the login (design §4.9e)")
        if not (seat_model and login_list):
            if seat_model or login_list:
                raise RpcError("a held record on a login list names its seat_model and its login_list (design §4.9e)")
            return None
        return {"login": None, "account": None, "profile": profile, "login_list": list(login_list)}
    try:
        data = logins.load(home)
    except logins.LoginError as e:
        raise RpcError(str(e)) from None
    if data is None:
        raise RpcError("this host holds no logins.yml: a launch on a login is a switched host's (design §4.9e)")
    try:
        lk, entry = logins.resolve(data, str(login))
    except logins.LoginError as e:
        raise RpcError(str(e)) from None
    tool = logins.split(lk)[0]
    if adapter != tool:
        raise RpcError(f"login {lk} runs {tool}, not {adapter}: a launch on a login runs its tool (design §4.9e)")
    as_profile = logins.profile_name(data, lk)
    if profile and profile != as_profile:
        raise RpcError(f"a launch on login {lk} names no profile of its own, not {profile!r} (design §4.9e)")
    return {
        "login": lk,
        "account": logins.account_of(lk, entry),
        "profile": as_profile,
        "login_list": list(login_list) if login_list else None,
        "folder": str(entry.get("folder") or ""),
    }


def _model_word(adapter: object, family: str, folder: str = "") -> str:
    """The tool's word for a seat model's family (design §4.9e *The launch on a login*, §4.3 `model_arg`, TD-2068):
    the adapter's `model_arg`, read against the login's folder, where it declares one; else the family itself, which is
    Claude Code's alias and Gemini CLI's. A `model_arg` that fails hands the family on, as an undeclared one does."""
    mapper = getattr(adapter, "model_arg", None)
    if mapper is None or "model_arg" not in adapters.implements(adapter):
        return family
    try:
        word = mapper(family, Path(folder).expanduser() if folder else None)
    except Exception as e:  # an adapter's bug never fails the create: the family is the fallback (review of #4744)
        log.warning("model_arg %s: %s", family, e)
        return family
    return word if isinstance(word, str) and word else family


def _context_bound(bound: Any) -> int | None:
    """A role preset's context bound as the record keeps it (design §4.8, TD-190): tokens, or None.
    The create is handed the number the client resolved, and checks it as the preset key is."""
    if bound is None:
        return None
    try:
        return normalize_context({"bound": bound})
    except ValueError as e:
        raise RpcError(str(e)) from None


def _ref(ref: str) -> str:
    try:
        return normalize_ref(ref)
    except ValueError as e:
        raise RpcError(str(e)) from None


def _pr(pr: Any) -> int | None:
    """A PR number, however it was typed (`59`, `"#59"`, a URL's tail) — or an error, never a lie."""
    if pr is None or pr == "":
        return None
    try:
        return int(str(pr).lstrip("#"))
    except ValueError:
        raise RpcError(f"not a PR number: {pr!r}") from None


def _source(source: str) -> str:
    if source not in SOURCES:
        raise RpcError(f"unknown report source {source!r}; sources are: {', '.join(SOURCES)}")
    return source


def _grants(names: list[str], allowed: tuple[str, ...] = GRANTS) -> list[str]:
    """Validate a list of grant names against `allowed` (the person's `GRANTS`; a create takes `ALL_GRANTS`, the
    seat's `permit` too, TD-642), in canonical order."""
    bad = [n for n in names if n not in allowed]
    if bad:
        raise RpcError(f"unknown grant {', '.join(map(str, bad))}; grants are: {', '.join(allowed)}")
    return [g for g in allowed if g in names]


async def _falsy(coro: Any) -> bool:
    """`not await coro`: a composer that reads empty ("") or unreadable (None) counts as emptied."""
    return not await coro


def _pane_title(adapter: Any, pane_title: str) -> str | None:
    """The session's name as its tool holds it (design §4.5a **title**, TD-074): the pane's terminal
    title handed to the session's adapter, which alone knows what of it is a name (§4.3 `title()`).
    An adapter without the method — `shell`, a command run — gives none, and so does a broken one:
    a title is a display, and no tick is lost over one. Cleaned as a tail is, and shorter."""
    reader = getattr(adapter, "title", None)
    if reader is None:
        return None
    try:
        name = reader(pane_title or "")
    except Exception:  # noqa: BLE001 — one adapter's title never costs the tick
        log.exception("adapter %s: title() failed", getattr(adapter, "name", adapter))
        return None
    return (_clean(str(name)).strip()[:TITLE_CAP] or None) if name else None


def _clean(text: str, cap: int = 200) -> str:
    """Strip ANSI/control bytes and cap width: pane output is untrusted everywhere but xterm.js."""
    text = _OSC.sub("", text)
    text = _CSI.sub("", text)
    text = _ESC_OTHER.sub("", text)
    text = "".join(ch for ch in text if ch == "\t" or ch >= " ")
    return text[:cap]


_LINE_BREAKS = re.compile("[\n\r\x0b\x0c\x85\u2028\u2029]")


def _clean_answer(text: Any) -> str:
    """One suggested answer, cleaned **more strictly than displayed text is** (design §4.10
    *Suggested answers*, TD-070): the tail's cleaning (`_clean` — ANSI, bytes under U+0020) and
    also **every Unicode format character** (category `Cf`: the bidi overrides and isolates, the
    zero-width marks), because an answer becomes the label of something a person presses and a
    label that can reorder or hide its own letters can look like what it is not. One line — the
    first, taken before `_clean`, which would otherwise drop the newline and run two lines
    together — stripped, and capped at `ANSWER_LINE_CAP`, consequence and all: its reader caps the label at
    `ANSWER_CAP` after the split (§4.10 *The answers' split*, TD-913).

    Two things this costs and one it does not cover, so nobody reads it as more: a zero-width
    joiner is `Cf` too, so a multi-part emoji falls apart in a label, and a soft hyphen goes —
    both accepted; and look-alike letters from another script are not addressed — the quoted,
    separately grouped drawing of §4.5a is what answers those, not the cleaning.

    `_clean` itself is untouched: displayed text stays displayed text, and this is the label rule."""
    # Every line break a renderer honours ends the label, not `\n` alone: `\r`, NEL (U+0085, a
    # control `_clean` keeps because it is above U+0020), and the line and paragraph separators
    # (U+2028, U+2029: categories Zl and Zp, so the `Cf` strip below does not see them). And the
    # work is bounded by the cap, not by what was sent: a 10 MB item costs what 800 characters do.
    raw = str(text or "")[: mail.ANSWER_LINE_CAP * 4]
    line = _clean(_LINE_BREAKS.split(raw, 1)[0])
    line = "".join(ch for ch in line if unicodedata.category(ch) != "Cf")
    return line.strip()[: mail.ANSWER_LINE_CAP]


def _cap(usage: dict[str, Any] | None) -> str | None:
    """The pending text of `cap_window`, or None."""
    found = cap_window(usage)
    return found[0] if found else None


def cap_window(usage: dict[str, Any] | None) -> tuple[str, datetime | None] | None:
    """The pending text and the reset (None: unknown) for a capped profile, or None: **any** window
    the adapter reports at or over 100% whose `resets` has not passed (TD-073); the reset is what a
    poll's `limited` keeps as `limited_reset` (§4.3, TD-1474). The windows and their labels are the
    adapter's — a tool with one daily window, three windows or none says so and this package names
    none of them (design §4.3). A window whose `resets` has passed is not a cap any more even
    before the next poll says so."""
    if not usage:
        return None
    now = datetime.now(UTC)
    for w in usage.get("windows") or ():
        if not isinstance(w, dict):
            continue
        try:
            pct = int(w.get("pct") or 0)
        except (TypeError, ValueError):
            continue
        if pct < 100:
            continue
        try:
            at = _parse(str(w.get("resets"))) if w.get("resets") else None
        except (TypeError, ValueError):
            at = None  # unparseable: still a cap, reset time unknown
        if at is not None and at <= now:
            continue
        label = _clean(str(w.get("label") or "usage"))[:24] or "usage"
        return f"{label} cap · resets {at.strftime('%H:%MZ') if at else 'unknown'}", at
    return None


PART_KEYS = ("source", "text", "path", "commit", "root")  # a start part's string keys (TD-1017)


def _start_parts(value: Any) -> list[dict[str, Any]] | None:
    """A create's `start_parts` as the record keeps it (design §4.3 `start_parts`, TD-1017): each part a dict with
    a `source` of `package` or `layer` and a `text`, its other keys strings or `alone`; anything else drops them
    all, so the told-at-start row draws the joined text as before — a part is never guessed at."""
    if not isinstance(value, list) or not value:
        return None
    out: list[dict[str, Any]] = []
    for part in value:
        if not isinstance(part, dict) or part.get("source") not in ("package", "layer"):
            return None
        if not isinstance(part.get("text"), str):
            return None
        keep = {k: v for k, v in part.items() if k in PART_KEYS and isinstance(v, str)}
        out.append({**keep, **({"alone": True} if part.get("alone") is True else {})})
    return out


def _absolute(field: str, value: str) -> datetime:
    """`field`'s instant as a call gave it; refused where it is not one, or names no offset."""
    text = str(value).strip()
    if instant(text) is None:
        raise RpcError(f"{field}: not a time: {value}")
    when = instant(text, no_offset="unreadable")
    if when is None:
        raise RpcError(f"{field}: needs a timezone (got {value})")
    return when


def _stop_time(value: str | None) -> str | None:
    """An ISO stop time, normalised to UTC, or None. A malformed one is an error at create rather
    than a session nothing ever stops (design §6, TD-026) — the clients do the friendly parsing of
    `06:00` and `+8h`, because "next 06:00" is a question about the *caller's* clock and this
    package only ever deals in absolute instants."""
    if not value:
        return None
    when = _absolute("run_until", value)
    return when.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _start_time(value: str | None, unattended: bool, run_until: str | None) -> str | None:
    """A scheduled start's instant (design §6 *Start time*, TD-152), normalised to UTC, or None when
    none was asked. Refused: without `unattended` — a start nobody is at the keyboard for is a
    policy's act, and §9 invariant 5 keeps those off an interactive session — an instant not ahead
    (*start it now*), and a `run_until` that is not after it. The friendly `20:00` / `+2h` are the
    clients', as `run_until`'s are."""
    if not value:
        return None
    when = _absolute("start_at", value)
    if not unattended:
        raise RpcError(
            "start_at applies to unattended sessions: a scheduled start is a policy's act, and policies leave an "
            "interactive session alone (design §6 Start time, §9 invariant 5)"
        )
    if when <= datetime.now(UTC):
        raise RpcError(f"start_at {value} is not ahead: start it now instead (design §6 Start time)")
    stop = _stop_time(run_until)
    if stop and _parse(stop) <= when:
        raise RpcError(f"run_until {stop} is not after start_at {value}: a stop comes after the start (design §6)")
    return when.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _duration(text: str) -> timedelta | None:
    """A seat's `every:` as written (§4.9b: `30m`, `6h`, `1d`), or None when it is not one."""
    m = re.fullmatch(r"([1-9]\d*)([mhd])", text.strip())
    if not m:
        return None
    unit = {"m": "minutes", "h": "hours", "d": "days"}[m.group(2)]
    return timedelta(**{unit: int(m.group(1))})


def _recent(at: Any, now: datetime, window: timedelta) -> bool:
    """Whether an instant off a record falls inside `window` before `now`. An unreadable one is not
    recent: a restart entry is the host agent's own, so one it cannot read was never written by it."""
    try:
        return now - _parse(str(at)) < window
    except (TypeError, ValueError):
        return False


def _reported(s: Session, now: datetime) -> dict[str, Any]:
    """What a run reported, for the `restarts` entry of the replay that replaces it (design §4.9a
    *Early is decided from the record, not from the clock alone*, §6 rule 1; TD-249): `done`, the `{ref, pr}`
    of each `progress` entry reported `done` since the record's `created`, and `left`, the references it
    declared a claim on and neither finished nor dropped. A derived claim is the tick's reading, not the
    run's word; a derived `done` is a merged pull request, and is work done whoever read it.

    **A run's `done` holds its slices** (§4.9a *A slice is work done*, TD-325): each item of a
    claim's `slices` written since `created` is in `done` as `{ref, pr, slice: true}`, declared or
    derived alike, and a reference with a slice that is new by `_new_done` against the `restarts`
    inside `RESTART_WINDOW` of `now` is not `left` — a slice derived again after a replay is a pair
    an earlier entry holds, so it is neither."""
    done = [{"ref": e.ref, "pr": e.pr} for e in s.progress if e.status == "done" and str(e.at) >= str(s.created)]
    done += _slices(s)
    window = [r for r in s.restarts if isinstance(r, dict) and _recent(r.get("at"), now, RESTART_WINDOW)]
    moved = {d["ref"] for d in _new_done([d for d in done if d.get("slice")], window)}
    left = [e.ref for e in s.progress if e.status == "claimed" and e.source == "declared" and e.ref not in moved]
    return {"done": done, "left": left}


def _slices(s: Session, declared: bool = False) -> list[dict[str, Any]]:
    """The `{ref, pr, slice: true}` of each slice on a claim of `s` written since its `created`
    (TD-325) — the declared ones alone with `declared`."""
    return [
        {"ref": e.ref, "pr": item.get("pr"), "slice": True}
        for e in s.progress
        for item in e.slices
        if isinstance(item, dict)
        and str(item.get("at")) >= str(s.created)
        and (not declared or item.get("source") == "declared")
    ]


def _new_done(done: Any, earlier: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The `{ref, pr}` of `done` that none of the `restarts` entries in `earlier` holds in its own
    `done` — the same pair, a `done` with no `pr` matching on `ref` alone (design §4.9a *Early is
    decided from the record*): new work, by the one test the declaration and the ceiling share."""
    held = [d for r in earlier for d in (r.get("done") or []) if isinstance(d, dict)]

    def seen(d: dict[str, Any]) -> bool:
        return any(e.get("ref") == d.get("ref") and (d.get("pr") is None or e.get("pr") == d.get("pr")) for e in held)

    return [d for d in (done or []) if isinstance(d, dict) and not seen(d)]


def _counted(restarts: list[Any], now: datetime, fills: bool = True, pushed: bool = False) -> list[dict[str, Any]]:
    """The `restarts` entries that count toward `RESTART_CEILING` now (design §4.9a *What counts
    toward the ceiling*, §6 rule 1; TD-249 slice 3): those inside `RESTART_WINDOW`, leaving out a
    `wanted` restart that carried new work — its `done` holds something no entry in the window
    before its own held. A crash, a fill, a failed replay and a wanted restart with nothing new
    (an early one a person let run, a repeat) count; an entry written before the fields has no
    `done` and counts. A `person` entry — the one a person's Restart leaves — never counts,
    nor a `login-move` that launched (§4.9e *A session moves down the list*).
    `fills=False` leaves a seat's `fill` entries out, as rule 8's reading does. A `wanted` entry carrying a
    `pushed` sha (§4.9a *A pushed commit is new work*, TD-1900) carried new work too and is left out; with
    `pushed=True` the count is `RESTART_PUSHED_CEILING`'s: this one's entries and, beside them, those left out
    only for a push — a `pushed` sha and no new `done` (one with a new `done` counts toward neither)."""
    entries = [r for r in restarts if isinstance(r, dict)]
    out = []
    for i, r in enumerate(entries):
        if not _recent(r.get("at"), now, RESTART_WINDOW) or (r.get("why") == "fill" and not fills):
            continue
        if r.get("why") == "person":
            continue  # a person's Restart never counts toward the ceiling it lifts (§6 rule 2, TD-250)
        if r.get("why") == "login-move" and not r.get("error"):
            continue  # a move down the login list spends nothing (§4.9e *A session moves down the list*, TD-2069)
        if r.get("why") == "wanted" and not r.get("error"):
            try:
                at = _parse(str(r.get("at")))
            except ValueError:
                at = now
            if _new_done(r.get("done"), [e for e in entries[:i] if _recent(e.get("at"), at, RESTART_WINDOW)]):
                continue
            if r.get("pushed") and not pushed:
                continue
        out.append(r)
    return out


def _restart_reading(s: Session, now: datetime, pushed: str | None = None) -> dict[str, Any]:
    """What a `restart` declared now is, read from the record (design §4.9a *Early is decided from
    the record*, *Repeated work is the person's at once*; TD-249 slice 2): `{early, repeat, words}`.

    `new` is this run's `done` that no `restarts` entry inside `RESTART_WINDOW` holds — the same
    `{ref, pr}`, a `done` with no `pr` matching on `ref` alone. Inside `RESTART_EARLY` of the
    record's start the word is **early** only when `new` is empty. It is a **repeat** — `{ref}`,
    and early whenever it is declared — when the run reported `done` and none of it is new, or
    when a claim it leaves is in the `left` of both of the last two `restarts` entries: the third
    run on it. An entry with no `done` or `left` (one written before the fields, or by a close that
    failed) says nothing either way. `words` is what decided it, for the reply, and for the mark
    of an early one (`restart_wanted.decided`), which the row, the card and `ao status -v` print.

    Two readings make a restart inside `RESTART_EARLY` with nothing new **not early** (TD-1900): `pushed`, the
    sha `gitinfo.pushed_since` found on the branch's own remote ref since the record began (§4.9a *A pushed
    commit is new work*) — not early, never the *three runs running* repeat, and kept on the mark as `pushed`;
    and the record's context reading over its bound (§4.9a *A run past its context bound is not early*), the
    home having sent that run away itself. The order: the same-`done` repeat, a push, the three-runs repeat
    (nothing pushed), the context reading, then `RESTART_EARLY`.

    The repeat test reads what the run **declared** `done`, never what the tick derived (slice 6):
    after a replay the new record sits on the old branch, so the tick's first derivation writes a
    `done {ref, pr}` the last `restarts` entry already holds, and a run that then did nothing
    would read as a repeat of work it never reported. A derived `done` with a new pair is still
    new work — a merged pull request is work done whoever read it. A declared slice is the run's
    word as a declared `done` is, and a derived one is not (TD-325)."""
    run = _reported(s, now)
    entries = [r for r in s.restarts if isinstance(r, dict)]
    window = [r for r in entries if _recent(r.get("at"), now, RESTART_WINDOW)]
    new = _new_done(run["done"], window)
    said = [
        {"ref": e.ref, "pr": e.pr}
        for e in s.progress
        if e.status == "done" and e.source == "declared" and str(e.at) >= str(s.created)
    ] + [{"ref": d["ref"], "pr": d["pr"]} for d in _slices(s, declared=True)]
    last = entries[-2:]
    both = len(last) == 2
    thrice = next((ref for ref in run["left"] if both and all(ref in (r.get("left") or []) for r in last)), None)
    if said and not new:
        ref = said[0]["ref"]
        return {"early": True, "repeat": {"ref": ref}, "words": f"repeats {ref}: reported done by an earlier run too"}
    if not pushed and thrice is not None:
        words = f"repeats {thrice}: claimed and left three runs running"
        return {"early": True, "repeat": {"ref": thrice}, "words": words}
    if pushed:
        return {"early": False, "repeat": None, "words": f"not early: pushed {pushed[:7]} this run", "pushed": pushed}
    try:
        inside = now - _parse(s.created) < RESTART_EARLY
    except (TypeError, ValueError):
        inside = False
    if inside and not new and context_over({"context": s.context, "context_bound": s.context_bound}):
        return {"early": False, "repeat": None, "words": "not early: context over its bound"}
    if inside and not new:
        return {"early": True, "repeat": None, "words": "early: nothing reported done this run"}
    if inside:
        named = ", ".join(d["ref"] + (f" #{d['pr']}" if d["pr"] else "") for d in new)
        return {"early": False, "repeat": None, "words": f"not early: {named} reported done this run"}
    return {"early": False, "repeat": None, "words": None}


def subagents_live(s: Session, now: datetime) -> bool:
    """A **live subagent** (design §4.2 *Working on its own*, TD-734): `subagents` above zero and a
    subagent's hook within `STALL_AFTER` of `now` (`subagent_at`), so a lost `SubagentStop` never
    reads live for good. The one reading the view's `subagents_live` and §6 rules 3, 4 and 9 take."""
    if s.subagents <= 0 or not s.subagent_at:
        return False
    try:
        return now - _parse(s.subagent_at) <= STALL_AFTER
    except ValueError:
        return False


def shells_live(s: Session, now: datetime) -> bool:
    """A **live background shell** (design §4.2 *A background shell task*, TD-766): a task on the record's
    `shells` whose `since` is within `SHELL_WAIT` of `now`, so a server left running holds no rule for
    good. The view's `shells_live` and §6 rules 3, 4 and 9 read it beside `subagents_live`."""
    for sh in s.shells or ():
        try:
            if now - _parse(str(sh.get("since"))) <= SHELL_WAIT:
                return True
        except (ValueError, AttributeError):
            continue
    return False


def on_its_own(s: Session, now: datetime) -> bool:
    """Working on its own (§4.2): a live subagent or a live background shell — what rules 3, 4 and 9
    read as not idle, and what the tick's flips push."""
    return subagents_live(s, now) or shells_live(s, now)


def gate_holds(rec: Any, now: datetime) -> bool:
    """**The one test** of the usage gate's pause (design §4.2 *Limited by your line*, TD-3209): `state` is `idle`, the
    record carries the gate's `gated` mark (a dict) and none of its own work is live — on a record, not `on_its_own`;
    on a view mapping, neither `subagents_live` nor `shells_live`. Nothing else reads `gated` to decide the pill or the
    stall."""
    if isinstance(rec, Mapping):
        if rec.get("state") != "idle" or not isinstance(rec.get("gated"), dict):
            return False
        return not (rec.get("subagents_live") or rec.get("shells_live"))
    if getattr(rec, "state", None) != "idle" or not isinstance(getattr(rec, "gated", None), dict):
        return False
    return not on_its_own(rec, now)


def idle_from(s: Session) -> datetime | None:
    """When an idle stretch counts from (§6 rules 3 and 4, TD-734, TD-766): the later of `since`,
    `subagent_at` and `shells_at`, so a session whose last subagent or shell has just ended is not read
    idle at once."""
    times = []
    for iso in (s.since, s.subagent_at, s.shells_at):
        with contextlib.suppress(ValueError, TypeError):
            if iso:
                times.append(_parse(iso))
    return max(times) if times else None


def _own_instants(s: Session) -> list[datetime]:
    """The instants of a holder's rest its own host holds (§4.9c act 4 *Nudged before it is replaced*, TD-3459): its
    last turn (`turn_at`), its last work (`work_at`), its start (`created`), its state's start (`since`), its last
    subagent event (`subagent_at`) and the last tick that saw a background shell of its own live (`shells_at`)."""
    vals = (s.turn_at, s.work_at, s.created, s.since, s.subagent_at, s.shells_at)
    return [at for v in vals if (at := instant(v)) is not None]


def stage_rest(s: Session, closed: datetime | None = None) -> datetime | None:
    """When a stage's, a job's or an audit's holder's **rest** counts from (design §4.9c act 4 *Nudged before it is
    replaced*, TD-3459): the latest of Silent's instants — its last turn, its last work, its start and `closed`, the
    close of its own question about its work, which only the home's mail holds — its state's start, its last subagent
    event and the last tick that saw a background shell of its own live. The one reader of it: the stage pass's
    nudge and its Silent for a holder reading `idle` read it. None where no instant is readable."""
    times = _own_instants(s) + ([closed] if closed is not None else [])
    return max(times) if times else None


def own_question(s: Session, tid: str) -> tuple[bool, datetime | None]:
    """A holder's own questions about `tid` (design §4.9c *Lost*: a question of its own holds the lease, TD-2898):
    whether an `ask` or `steer` in its outbox about `tid` is open, and the newest instant one of them closed — its
    `expired_at` where an `ask` expired at its bound, else its `closed_at` (an answer, a Go with it, a withdrawal, a
    `steer`'s lapse, which writes no `expired_at`). The stage pass's and the Queue's reader of the close `stage_rest`
    takes."""
    is_open, closed = False, None
    for e in s.outbox:
        if e.kind not in ("ask", "steer") or not _same_ref(e.about, tid, e.repo or s.repo):
            continue
        if e.open:
            is_open = True
        elif (at := instant(e.closed_at or e.expired_at)) is not None and (closed is None or at > closed):
            closed = at
    return is_open, closed


def _same_ref(about: str | None, tid: str, repo: str | None = None) -> bool:
    """Whether a message's `about` names `tid`, both read as `normalize_ref` writes a claim's reference and as the
    ledger of `repo`, the message's, spells the entry (`entryid.as_held`)."""
    try:
        if not about:
            return False
        return entryid.as_held(normalize_ref(str(about)), repo) == entryid.as_held(normalize_ref(tid), repo)
    except ValueError:
        return False


def rest_moved(s: Session, rest: datetime) -> bool:
    """Whether one of the instants the record's host holds itself is later than `rest`, the rest the home sent with a
    `stage_nudge` (§4.9c act 4 *How it is sent*, TD-3459): the session has taken a turn, worked, changed state, run a
    subagent or a background shell since. The rest is never worked out again here, since its question's close is the
    home's mail, which a node does not hold."""
    return any(at > rest for at in _own_instants(s))


def rest_from(s: Session, questions: Iterable[Any] = ()) -> datetime | None:
    """When a holder's rest counts from on a Queue row (design §4.4 *When a holder is stuck*, TD-3421): the later of
    `idle_from(s)` and the newest readable `closed_at` or `expired_at` among `questions`, its own
    (`queue.own_questions`), since an answer or a lapse rings it; None where none of them is readable. `idle_from`
    is the idle rules'."""
    times = [t] if (t := idle_from(s)) else []
    for q in questions:
        for name in ("closed_at", "expired_at"):
            v = q.get(name) if isinstance(q, Mapping) else getattr(q, name, None)
            if (at := instant(v)) is not None:
                times.append(at)
    return max(times) if times else None


def cache_lapsed(s: Session, now: datetime) -> dict[str, Any] | None:
    """A member whose ring would re-write a lapsed cache (design §4.10 *A lapsed cache is started
    again, not rung*, TD-459): hook-confirmed `idle` for longer than `CACHE_LIFETIME`, its context
    reading over `CACHE_FLOOR`. Returns the `restarts` entry's `{idle, context}` — the hours idle,
    rounded, and the tokens — or None. Only the cache's half: rule 7's precondition is `tick_ready`."""
    if s.state != "idle" or not s.told:
        return None
    tokens = (s.context or {}).get("tokens")
    if not isinstance(tokens, int) or tokens <= CACHE_FLOOR:
        return None
    try:
        idle = now - _parse(s.since)
    except (TypeError, ValueError):
        return None
    if idle <= CACHE_LIFETIME:
        return None
    return {"idle": round(idle.total_seconds() / 3600, 1), "context": tokens}


def cache_restarts(s: Session, now: datetime) -> bool:
    """Whether the doorbell would restart `s` rather than ring it (§4.10, TD-467), as far as the record
    says: its cache lapsed and rule 7's precondition holds. `read_when`'s `cache`, for a record of the
    caller's own host — a node's member is rung."""
    return cache_lapsed(s, now) is not None and tick_ready(s, now)


def tick_ready(s: Session, now: datetime) -> bool:
    """Rule 7's precondition for the tick's own restart of an idle member, as the record holds it (design
    §6 rule 7, rule 5's): supervised and unattended, not a seat or sat out, not superseded, suspended or
    gated, hook-confirmed `idle` with nothing pending, no claim in progress, nothing declared, its git
    fields known and showing nothing uncommitted or unpushed, not past its stop or in a wrap-up. The
    home's own halves — the profile's gate, *just restarted*, the host — are the caller's."""
    return bool(
        s.supervised
        and s.unattended
        and s.seat is None
        and not s.sit_out
        and not s.superseded_by
        and not s.suspended
        and not s.gated
        and s.state == "idle"
        and s.told
        and not s.pending
        and not s.out_of_work
        and not s.restart_wanted
        and not any(e.status == "claimed" and e.source == "declared" for e in s.progress)
        and not (winding(s) or (s.run_until and now >= _parse(s.run_until)))
        and clean_and_pushed(s.git)
    )


def _usage_key(adapter: Any, name: str, profile: str) -> tuple[str, str]:
    """The key a profile's usage is polled, cached and backed off under, and the account's name
    for the chip (§4.2a, TD-122): `(adapter, account)`, the account from the adapter's optional
    `account_for` — this package cannot read a profile. An adapter without it, or one that cannot
    say, keys on the profile, which is the per-profile poll as it was."""
    try:
        account = (getattr(adapter, "account_for", None) or (lambda _p: None))(profile)
    except Exception:  # noqa: BLE001 — an adapter's lookup never stops the poll
        account = None
    account = str(account or profile or "default")
    return f"{name}:{account}", account


def _cool_left(reading: dict[str, Any]) -> float | None:
    """Seconds left of the cool-off a 429 set on `reading` (`cool_until`, TD-233 slice 3), or None
    when it names none or not a time; zero or less once it has passed."""
    try:
        return (_parse(str(reading.get("cool_until"))) - datetime.now(UTC)).total_seconds()
    except (ValueError, TypeError):
        return None


def _usage_checked_at(reading: dict[str, Any]) -> float | None:
    """The monotonic clock's reading when `reading` was fetched, for seeding `_usage_checked`, or
    None when its `fetched` is not a time. A `fetched` in the future counts as now: a clock that
    stepped back may delay one poll by a period, never bring it forward."""
    try:
        age = (datetime.now(UTC) - _parse(str(reading.get("fetched")))).total_seconds()
    except (ValueError, TypeError):
        return None
    return time.monotonic() - max(age, 0.0)


def stat_dir(dir: str) -> dict[str, Any]:
    """The `stat` link method's reply, and `host_dir`'s for this host: whether `dir` is a directory
    here and `root`, the top level of the checkout it is in ("" outside one, or where it is not
    there) — design §4.4a *The New session form on another host*. Blocking: a thread's."""
    d = Path(str(dir or "")).expanduser()
    exists = bool(str(dir or "").strip()) and d.is_dir()
    return {"dir": str(d), "exists": exists, "root": toplevel(d) if exists else ""}
