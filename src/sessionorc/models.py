"""Session records — the one shape every layer (agent, CLI, UI, adapters) agrees on.

A session is a tmux session, with or without a repo, with or without an agent (design §2.14).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from sessionorc import entryid, naming
from sessionorc import reading as reading_mod
from sessionorc.instants import instant

# `scheduled` (design §6 *Start time*, TD-152): a record with a name, a directory, a launch record and
# the directory's slot, but no pane yet — the home's tick creates the session at its `start_at`
State = Literal["working", "needs-you", "limited", "stalled?", "idle", "exited", "closed", "unreachable", "scheduled"]
DEAD = ("exited", "closed")  # the states of a session that has ended (design §4.2): written here alone (TD-3425)
Kind = Literal["interactive", "command"]
# `tick`: the host agent observed it — a pane dead or gone, a kill, a close, `stalled?` (design §4.2, TD-490);
# `title`: the tool wrote its state into its terminal title (§4.2 *A title the tool writes its state into*, TD-785)
Confidence = Literal["hook", "scraped", "tick", "title"]
# The tool's own word for its state, a hook's or its title's: what every hook-confirmed rule acts on (§4.2)
TOLD = ("hook", "title")

# Where a report entry came from (design §4.8, on the same rule as state): the session said so,
# the tick worked it out, or a screen rule read it off the pane. §9 invariant 10 gives `declared`
# precedence over the other two.
Source = Literal["declared", "derived", "scraped"]
SOURCES = ("declared", "derived", "scraped")
ProgressStatus = Literal["claimed", "done", "dropped"]
PROGRESS_STATUSES = ("claimed", "done", "dropped")

# Grants the person gives a session (design §4.8): the New session form's boxes, `ao grant`, the Focus
# grants chip. `control`: the session may act on other sessions through the host agent (§9 invariant 11).
GRANTS = ("control",)
# Every grant a record can hold in `capabilities`: the person's, and `permit`, held by the director seat
# (TD-642) or a repo's prompts seat (TD-2065) — `decide` alone, on an unattended record of the org (the
# prompts seat's, of its own repo alone), without being among its controllers — written with the seat at
# its start, never offered on a form or by `ao grant`; and `work`, the director seat's while `director.work` is
# on, set and taken back by the home's tick and never by `set_grants` (§4.8, §4.9b *The director works for the
# person*, TD-1934): it gates the director's working options and verbs.
ALL_GRANTS = (*GRANTS, "permit", "work")


def has_control(capabilities: list[str] | None) -> bool:
    """Whether a record's grants include `control`."""
    return "control" in (capabilities or [])


def has_permit(capabilities: list[str] | None) -> bool:
    """Whether a record's grants include `permit` (design §4.8, TD-642)."""
    return "permit" in (capabilities or [])


def has_work(capabilities: list[str] | None) -> bool:
    """Whether a record's grants include `work` (design §4.8, §4.9b *On by the person's choice*, TD-1934)."""
    return "work" in (capabilities or [])


# Message kinds (design §4.10): a small closed set, so a message's purpose is read off its envelope.
MailKind = Literal["note", "ask", "steer", "reply"]
MAIL_KINDS = ("note", "ask", "steer", "reply")
# The kinds that pose a question and so carry a bound, may be closed by a reply, are left
# pending by an addressee's exit, and are never pruned while open. A `steer` is an `ask` for
# every rule in §4.10 (2026-09-19, TD-069): a `steer` differs only in that its
# bound ends in *lapsed* rather than *expired*, and runs whatever becomes of the addressee.
ASK_KINDS = ("ask", "steer")
# the kind folded into `ask` (§4.10 *Two controllers disagree*, TD-462): refused on a send, and an
# entry of it still retained is read as an `ask`
FOLDED_KINDS = {"conflict": "ask"}
# `--kind conflict` and a misplaced `--cites` are refused in the same words, at the CLI and the RPC
CITES_ON_AN_ASK = "a conflict is an `ask` to both controllers with `--cites` (design §4.10 *Two controllers disagree*)"
PERSON = "person"  # `from` when a person sent the entry; never a session id
SYSTEM = "system"  # the third sender (design §4.10): the home saying what became of a session's own message
# How an entry closed (design §4.10 "One way of being closed"). `expired` is a session-to-session
# `ask` whose bound ran out or whose addressee was closed or forgotten; `lapsed` is a `steer`
# reaching its bound, where nothing failed.
CLOSED_REASONS = (
    "replied",
    "declined",
    "asker_gone",
    "lapsed",
    "go_with_it",
    "expired",
    "asked_person",
    "withdrawn",  # its sender took it back: `ao msg --withdraw` (§4.10 *Withdrawing a question*, TD-1382)
    "rerouted",  # moved from a seat that could not answer, a copy landing elsewhere (§4.9b, TD-1480)
    "merged",  # its PR merged in its repo (§4.10 *A question the work settled closes itself*, TD-1469)
    "settled",  # the entry its `about` names was archived after it was asked (same section, TD-1469)
    "not_clear",  # the person marked it Not clear: back to its writer (§4.10 *Text a person reads…*, TD-1853)
    # a director note the tick closed (§4.9b *What closes them*, TD-1934): every ref it names closed, an `fyi` seven
    # days old, a `recommend` whose question closed, a `watch` at `director.work`'s turn-off, a `--shows done` note
    "refs_closed",
    "aged",
    "question_closed",
    "work_off",
    "done",
)


def entry_closed(e: Any) -> bool:
    """Whether something has closed a mail entry, `e` the record or its dict (design §4.10 *One way of being
    closed*): a `closed_reason`, or, on an entry written before 2026-09-19, a `closed_by` or an `expired_at`."""
    get = e.get if isinstance(e, Mapping) else lambda k: getattr(e, k, None)
    return bool(get("closed_reason") or get("closed_by") or get("expired_at"))


def entry_open(e: Any) -> bool:
    """Whether a mail entry is an **open question** (§4.10 *One place decides open*, TD-3436): an `ask` or a
    `steer` that nothing has closed. `e` is the record or its dict; every surface asks this."""
    kind = e.get("kind") if isinstance(e, Mapping) else e.kind
    return kind in ASK_KINDS and not entry_closed(e)


# the closes whose `system` note is an answer waiting in a seat's mailbox (§4.9b, TD-1051; `not_clear` TD-1853)
NOTE_ENDS = ("lapsed", "go_with_it", "declined", "not_clear")

# Who owns which field of a record (design §4.4a, §9 invariant 15): the node observes and enforces
# on its host, the home holds the graph and intent, and identity is set once at create. Merges go
# by owner, never by last write, so a field belongs to exactly one set — `test_models` pins that
# every field of `Session` is in one and only one of the three.
NODE_OWNED = frozenset(
    {
        "context_id",
        "identity_alarms",
        "state",
        "since",
        "turn_at",
        "pending",
        "limited_reset",
        "limited_hook_at",
        "pendings",
        "kept",
        "confidence",
        "pane",
        "tail",
        "title",
        "last_output",
        "screen_hash",
        "screen_at",
        "work_at",
        "tool_open_at",
        "stalled_ticks",
        "exit_code",
        "ended",
        "git",
        "cwd",
        "cwd_root",
        "model",
        "context",
        "subagents",
        "subagent_ids",
        "subagent_at",
        "turns",
        "shells",
        "shells_at",
        "stage_nudge",
        "files",
        "links",
        "prompts",
        "worktree_made",
        "worktree_kept",
        "worktree_reaped_at",
        "worktree_reaping",
        "git_end",
        "adapter_missing",
        "tool_lacks",
        "branch_kept",
        "branches_deleted",
        "wrapup_sent_at",
        "gated",
        "wrapup_at",
        "wrapup_by",
        "wind_down",
        "doorbell_failed",
        "tool_version",
        "login",
        "account",
        "moving",
        "login_moves",
        "first_prompt",
        "first_prompt_sent_at",
        "first_prompt_tries",
        "first_prompt_error",
        "hook_seen_at",
        "run_log",
        "previous_run",
        "supersedes",
        "closed_at",
    }
)
HOME_OWNED = frozenset(
    {
        "closer",
        "controllers",
        "capabilities",
        "team",
        "project",
        "role",
        "lane",
        "unattended",
        "mode_at",
        "mode_by",
        "mode_via",
        "run_until",
        "start_at",
        "supervised",
        "run_only",
        "by_person",
        "restarts",
        "restart_ceiling",
        "fill_lapsed",
        "stop_held",
        "closed_for",
        "finished_sent_at",
        "restart_blocked",
        "restart_blocked_sent_at",
        "nudged_at",
        "context_sent_at",
        "brief",
        "brief_changed",
        "relaunch",
        "sit_out",
        "seat",
        "scale",
        "seat_due",
        "seat_count",
        "seat_filled",
        "watch_seen",
        "last_digest",
        "idle_open",
        "builtin",
        "seat_model",
        "login_list",
        "permission_prompts",
        "checks",
        "conventions_seen",
        "held_missed",
        "review",
        "context_bound",
        "person_asks",
        "wrapup_prompt",
        "pause_prompt",
        "resume_prompt",
        "progress",
        "findings",
        "out_of_work",
        "lane_seen",
        "released",
        "balance_refused",
        "restart_wanted",
        "suspended",
        "doing",
        "ledger",
        "seen_at",
        "inbox",
        "outbox",
        "threads",
        "sends",
        "superseded_by",
        "mail_decided",
        "last_read_at",
        "wakes",
        "wake_refilled_at",
        "doorbell_held",
    }
)
IDENTITY = frozenset({
    "id", "name", "kind", "adapter", "dir", "profile", "repo", "worktree", "adapter_id", "transcript", "created",
    "host", "start_context", "start_parts", "model_file", "scratch", "log", "stage",
})  # fmt: skip

# Urgent-first order (design §4.5). Lower sorts first. `unreachable` is placed by the UI
# depending on whether the host is volatile, so it gets two slots.
STATE_RANK: dict[str, int] = {
    "needs-you": 0,
    "limited": 1,
    "stalled?": 2,
    "unreachable": 3,
    "working": 4,
    "idle": 5,
    "scheduled": 6,  # not started yet (§6 *Start time*): after what runs, before what has ended
    "exited": 7,
    "closed": 8,
}


def is_ended(s: Any) -> bool:
    """Whether a record, or its view, has ended: exited or closed, read off its state alone (TD-3425). A view whose
    host is away reads `unreachable` and has not; ask `is_live` where a superseded record must not count either."""
    return (s.get("state") if isinstance(s, Mapping) else getattr(s, "state", None)) in DEAD


def is_live(s: Any) -> bool:
    """Live as §6 *Balance* counts it: a record, or its view, neither ended nor superseded (TD-3425)."""
    return not is_ended(s) and not (
        s.get("superseded_by") if isinstance(s, Mapping) else getattr(s, "superseded_by", None)
    )


def winding(s: Any) -> bool:
    """Whether a record, or its view, is being wound down (design §4.9a *A wind-down closes its members*, TD-1898):
    a wrap-up typed (`wrapup_at`), the stop time's sent (`wrapup_sent_at`), or a Wind down's mark (`wind_down`).
    The one reading every pass that holds a stopping record off — the doorbell, the nudges, the restarts — reads."""
    get = s.get if isinstance(s, Mapping) else lambda k: getattr(s, k, None)
    return bool(get("wrapup_at") or get("wrapup_sent_at") or get("wind_down"))


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# the sorter's record mark, and what each of its `sends` reads in a view (design §4.9f, TD-3636)
SORTER_MARK = "sorter"
SORTER_SENT = "notes to sort"


@dataclass
class Pending:
    """What a `needs-you` or `limited` session is waiting on."""

    kind: str  # permission | question | prompt | limit | note (a screen rule's explanation, TD-032)
    text: str
    deadline: str | None = None  # ISO time the hook falls through to the terminal (permission only)
    tool_use_id: str | None = None
    # A prompt from inside a subagent (design §4.2 *A subagent's dialog is held back*, TD-950): the
    # subagent's own id and the name it is shown by, from the adapter's neutral fields; `pane_held`
    # while the pane draws nothing for it, so Allow / Deny are its one channel until the deadline.
    subagent: str | None = None
    subagent_name: str | None = None
    pane_held: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if not self.subagent:  # a main-thread prompt's shape is as it was: the three are a subagent's
            for k in ("subagent", "subagent_name", "pane_held"):
                d.pop(k)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Pending:
        return cls(
            kind=d["kind"],
            text=d.get("text", ""),
            deadline=d.get("deadline"),
            tool_use_id=d.get("tool_use_id"),
            subagent=d.get("subagent"),
            subagent_name=d.get("subagent_name"),
            pane_held=bool(d.get("pane_held")),
        )


@dataclass
class ProgressEntry:
    """One reference the session set out to resolve (design §4.8 `progress`)."""

    ref: str
    status: ProgressStatus = "claimed"
    pr: int | None = None
    why: str | None = None  # `ao progress drop <ref> --why "…"`
    at: str = field(default_factory=now_iso)
    source: Source = "declared"
    # The branch a `derived` claim came from, so a claim the session has since left can be re-checked
    # by name for the PR it may have grown, and retired when it never grew one (TD-045). Never set on
    # a declared entry: what the session says about itself stands on its own.
    branch: str | None = None
    # Beside a *declared* claim, the one thing the agent adds (design §4.5a *Reports*, TD-150): the
    # open PR of the branch named for its reference, as the tick derived it — so the panel reads
    # *in review* for a claim whose session opened its PR without `--pr`. Derived, and never one
    # of the session's own fields: its status, `pr` and `why` stay as it declared them (§9
    # invariant 10). Cleared when that PR merges, since a merged PR holds no review.
    review_pr: int | None = None
    # Beside a *declared* claim too (§4.8, §4.9a *A slice is work done*, TD-325): each merged PR on
    # its reference that closed no entry, `{pr, at, source}`, one item per `pr` — declared by
    # `ao progress done <ref> --pr <n> --slice`, or derived by the tick from a merged PR the session
    # did not declare. Neither touches the claim's status, `pr` or `why` (§9 invariant 10).
    slices: list[dict[str, Any]] = field(default_factory=list)
    # On a declared `done` naming a PR (§4.8 *A `done` with a PR is told what its checks read*,
    # TD-637): `pending` while a required check of the PR's head still ran at the declaration, until
    # rule 10's read at a head clears it; `unknown` when the home could not read them. Not `checks`,
    # which rule 10's record field and the PR reading already use.
    ci: str | None = None
    # claimed with `--force`: the homes' step ends no such claim for what another home holds (§4.4c)
    forced: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def add_slice(self, pr: int, source: Source) -> bool:
        """Hold merged PR `pr` as a slice of this claim, once per `pr` (TD-325). A slice the tick
        derived and the session then declares becomes declared, since the restart reading reads the
        session's word (§4.9a); a declared one is never made derived. True when that changed."""
        for item in self.slices:
            if item.get("pr") == pr:
                if source == "declared" and item.get("source") != "declared":
                    item["source"] = "declared"
                    return True
                return False
        self.slices.append({"pr": pr, "at": now_iso(), "source": source})
        return True

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ProgressEntry:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class FindingEntry:
    """One reference the session filed on the side (design §4.8 `findings`)."""

    ref: str
    priority: str | None = None
    at: str = field(default_factory=now_iso)
    source: Source = "declared"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FindingEntry:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def open_prompts(rec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A record's open prompts as dicts, **newest first** (design §4.2 *Open prompts are a stack*,
    TD-950): its `pendings`, else its one `pending` (a record of an older build, or a screen road's)."""
    pends = [p for p in rec.get("pendings") or () if isinstance(p, dict)]
    if not pends and isinstance(rec.get("pending"), dict) and rec["pending"]:
        pends = [rec["pending"]]
    return pends[::-1]


def turn_stamp(rec: Mapping[str, Any]) -> str | None:
    """The stamp of the last turn a record ended (design §4.2 *Unseen*, TD-1228): its `turn_at`, else, on a
    record written before the stamp, its `since` while it is `idle`; None while it has ended no turn. The
    unseen mark compares it with `seen_at`, and a look (`rpc_seen`) records it there, so the two cannot drift."""
    return rec.get("turn_at") or (rec.get("since") if rec.get("state") == "idle" else None)


def permission_entry(rec: Mapping[str, Any], call: str | None = None) -> dict[str, Any] | None:
    """The permission **Allow / Deny** answer (§4.2 *Every entry is answerable where it is drawn*,
    TD-950): the entry whose `tool_use_id` is `call`, else the newest permission entry — never a
    question on top of it; None where there is none to answer."""
    perms = [p for p in open_prompts(rec) if p.get("kind") == "permission" and p.get("tool_use_id")]
    if call:
        return next((p for p in perms if p["tool_use_id"] == call), None)
    return perms[0] if perms else None


ATTENTION_KINDS = ("permission", "question", "needs", "stalled", "limited", "unpushed")


def attention_kind(s: Session) -> str:
    """Which **state row** this record is, or `""` for one that needs nobody (design §4.5a *Inbox
    row: state*, §4.10 *The Inbox is a queue*). The home needs this to know when a row **ends**,
    so that what became of it leaves a trail; the page has its own form of the same predicate over
    the view it renders (`shiftlead.ui.app.state_kind`) — **a parity pair**: a kind added to one is
    added to the other, and `tests/test_attention.py` holds them to the same answers.

    `unpushed` is the one the two read differently and deliberately: the page adds *what Ready to
    close says*, which is the page's own checklist, while the home reads the record's own git
    facts. Both mean *exited with work that is not pushed*; the page's words are richer — and both
    read the **one measure**, `git.unpushed`, never the porcelain's `ahead` (design §4.2, TD-080):
    a launch branch tracking `origin/main` and pushed to its own ref is *ahead* for ever and is
    not stranded work (review of PR #269)."""
    from sessionorc import adapters  # models is imported by adapters
    from sessionorc.gitinfo import known_work  # gitinfo imports models, through cadence

    pend = s.pending.to_dict() if s.pending else {}
    if s.state == "needs-you":
        # a permission only the terminal answers (§4.3 `permission_channel`) is a question row (TD-785)
        if pend.get("kind") == "permission" and pend.get("tool_use_id") and adapters.permission_channel(s.adapter):
            return "permission"
        return "question" if pend.get("text") or pend.get("kind") else "needs"
    if s.state == "stalled?":
        return "stalled"
    if s.state == "limited":
        return "limited"
    # the row says work is left, a fact a person reads: it is drawn when either count is a known non-zero number,
    # whatever the other is, and an unknown count draws nothing (`gitinfo.known_work`, TD-3431). Such a reading is
    # still work left to every close (`gitinfo.clean_and_pushed`). The page's card flag reads the same counts
    if s.state == "exited" and known_work(s.git):
        return "unpushed"
    return ""


# A look's commit and branch (§4.10 *A look's shots are the pushed commit's*, TD-1303): `shots_at` one 40-hex
# sha, `shots_ref` an origin branch's name; each matched whole at every hop, else dropped.
SHOTS_AT_RE = re.compile(r"[0-9a-f]{40}")
SHOTS_REF_RE = re.compile(r"[A-Za-z0-9._/-]{1,200}")


def clean_shots_at(value: object) -> str | None:
    """`shots_at` as every hop keeps it: a 40-hex sha, else None (dropped, never cleaned into one)."""
    return value if isinstance(value, str) and SHOTS_AT_RE.fullmatch(value) else None


def clean_shots_ref(value: object) -> str | None:
    """`shots_ref` as every hop keeps it: `[A-Za-z0-9._/-]{1,200}` with no `..`, no leading `-`, never
    `HEAD`, else None — an empty value is no branch."""
    if not isinstance(value, str) or not SHOTS_REF_RE.fullmatch(value):
        return None
    if ".." in value or value.startswith("-") or value == "HEAD":
        return None
    return value


@dataclass
class MailEntry:
    """One message as it sits in an inbox — or, the same entry, in its sender's `outbox`
    (design §4.10 "A message is delivered to a mailbox"). Every copy of one message carries the
    same `id`, which is what makes a thread one thread; the fields the home writes later
    (`read_at`, `closed_by`, `expired_at`, `pending`, `copies_failed`) are written on every record
    holding the id, so both cards show the same fact."""

    id: str  # minted by the home: `m-<hex>`
    from_: str  # the sender's session id, or PERSON; serialised as `from`
    to: list[str]  # the addressees the *sender* named (the recipient cap counts these)
    at: str  # stamped by the home on its own clock (§4.4a)
    kind: str  # one of MAIL_KINDS
    text: str
    about: str | None = None  # a session id, a `TD-NNN`, a PR — free text the sender chose
    read_at: str | None = None  # set only when `inbox` returned the entry to its caller (lifecycle stage 2)
    reply_to: str | None = None  # a `reply`: the entry it answers, one in the replier's own inbox
    root: str = ""  # the thread: the id of the first `ask` or `note` a chain replies to
    copies: list[str] = field(default_factory=list)  # the other controllers this landed with, expanded at send
    copies_failed: list[str] = field(default_factory=list)  # copies that could not land, dropped (§4.10)
    bound: str | None = None  # an `ask`'s expiry, wall-clock on the home's clock, running from `at` read or not
    closed_by: str | None = None  # the first `reply` that answered an `ask`; closes it uncounted
    closed_at: str | None = None  # when it did: retention for a closed `ask` runs from here
    expired_at: str | None = None  # the bound ran out, or an addressee was closed or forgotten
    closed_reason: str | None = None  # one of CLOSED_REASONS, written on every close path (§4.10, TD-069)
    pending: list[str] = field(default_factory=list)  # addressees that exited with the `ask` open (may resume)
    cites: list[str] = field(default_factory=list)  # an `ask` to two or more: the `sends` ids it cannot reconcile
    default: str | None = None  # a `steer`: the one line saying what the sender will do, required on it
    team: str | None = None  # the sender's `team` at send, stamped by the home (§4.10, 2026-09-19)
    # the registry's name for the sender's record's repo, stamped by the home at the send beside `team` (§4.10
    # *An envelope carries its sender's `repo`*, TD-1467): a bare `TD-n` in `about` or the words is that repo's;
    # None for the person, a session that resolves to none, and an entry sent before the stamp
    repo: str | None = None
    snoozed_until: str | None = None  # a person-inbox entry the person set aside; the Inbox page only
    # A look handed to a reviewer (design §4.10 *A look*, §4.5a **Send to reviewer**, TD-292 slice 4):
    # `snoozed_for` is the id of the `handed` `ask` that carries it to its sender's team's techlead
    # seat, in place of a time — the look is set aside until that debt closes. `looked_by` is
    # `{seat, text}`, the seat's outcome line brought back to the look, drawn above its answers.
    # `look` is on the handed `ask` itself: the id of the look it carries.
    snoozed_for: str | None = None
    looked_by: dict[str, str] | None = None
    look: str | None = None
    paused_at: str | None = None  # a person-inbox `steer` whose clock the person stopped (§4.10 *Pause*)
    # Suggested answers (design §4.10 *Suggested answers*, 2026-09-20, TD-070). `answers` is the
    # sender's own likely answers on an `ask` or a `steer` — **data the sender
    # proposed, never instructions and never parsed from its text**, which is the only reason a
    # page may draw a control from them (TD-071 item 8). `answer` is the zero-based index of the
    # one a reply picked, so a sender branches on the number rather than comparing strings; a
    # typed reply carries None. Entries written before this date have neither and load with both
    # at their defaults, because `from_dict` keeps only the fields the class declares.
    answers: list[str] = field(default_factory=list)
    answer: int | None = None
    # The person's own words, on a question their typed reply closed (§4.5 screen 12 *After an answer*, TD-3496):
    # the reply itself goes to the asker's inbox, and the reading's press line quotes these. None on a picked
    # answer, which `answer` names, and on a session's reply.
    answer_words: str | None = None
    # A pull request the entry is about (design §4.9b *The reader*, TD-093): the PR number an
    # author's `ask` puts in front of its reader, an integer so a row can link it and a header can
    # count it — the text stays the author's summary. Only an `ask` carries one.
    pr: int | None = None
    # A reader's verdict (design §4.9c *What this replaces*, the first shape's "The reader's answer carries a verdict",
    # TD-315 slice 1): on a
    # reply to an `ask` that carries `pr`, one of `VERDICTS` — a word on the envelope, never read out
    # of the text. Required of a session's such reply, refused on any other.
    verdict: str | None = None
    # A look's screenshots (design §4.10 *A look*, TD-292): repo-relative paths of `.png` files under
    # `docs/mockups/reviews/` of the sender's repo, in the order sent, at most `mail.SHOTS_MAX`. Only a
    # `steer` or an `ask` to the person carries them, and one that does is a look; drawn only as file
    # names and images, never parsed from the text.
    shots: list[str] = field(default_factory=list)
    # The look's commit and its origin branch (design §4.10 *A look's shots are the pushed commit's*, TD-1303):
    # `shots_at` the sender's 40-hex `HEAD`, `shots_ref` the branch it was pushed to (None on a detached `HEAD`
    # or a look after the merge); each cleaned here at every hop (`ref` only with `at`; a 64-hex SHA-256 id is
    # dropped, as any other shape is), and set by `msg` only with `shots`.
    shots_at: str | None = None
    shots_ref: str | None = None
    # A `system` note whose wake is **uncharged** (§4.10: a lapse is the home's clock, not another
    # session's message). It is on the entry rather than in a set beside the records so that it
    # survives what the entry survives: a resume moves it with the note, and a host-agent restart
    # reloads it — the wake is decided when the session is next reachable, which may be after both.
    uncharged: bool = False
    # What became of the answer (design §4.10 *Outcomes*, 2026-09-20, TD-079): `{state, text, at,
    # by}` on a question the person answered, where `state` is `done`, `blocked` or `dropped` as
    # the asker reported it, `asked_again` when the asker put a follow-up on the thread, or
    # `asker_gone` when its record was closed or forgotten. `by` is the id of the reporting `note`
    # — an ordinary entry in its own right — and is empty on the two the home writes itself.
    # Written on every copy, as `read_at` and `closed_reason` are, so the asker's card and the
    # person's Inbox say the same thing.
    outcome: dict[str, Any] | None = None
    # A handed entry's `blocked` outcome a question on its thread took up (design §4.10 *A `blocked` outcome is
    # not the last word*, TD-1694): kept here while the entry owes again, and taken as the next outcome's `was`
    # (this field then cleared). A replaced outcome on a question is kept as `outcome["was"]` instead.
    was: dict[str, Any] | None = None
    # Design §4.8a *An alarm's answers* (TD-077 b): a piece of work the **person** handed to this
    # session, which owes an outcome back exactly as the session's own answered question does.
    # TD-079's debt exists only on a session's *own* question to the person — it is read from the
    # asker's outbox — so work that travels the other way had no debt at all. §4.8a lists the acts
    # that set it.
    handed: bool = False
    # An entry handed to a seat (design §4.10 *An entry handed to a seat*, TD-180, TD-218): the
    # Add entry form's `{repo, type}` — the repo's name in the home's registry and `debt` or
    # `feature` — on a `handed` `ask` from the person. From the form's fields, never read out of
    # the text. A blank Team pick also keeps `teams`, its ordered `{team, seat}` list, which the tick's move
    # reads when the seat cannot answer (§4.9b *A question already waiting*, TD-1480).
    entry: dict[str, Any] | None = None
    # The Add entry form's draft folder the hand claimed (§4.4 *The Add entry form's draft*, TD-630):
    # `draft-<8 hex>`, beside `entry`, where the form attached files; None where it attached none.
    draft: str | None = None
    # Passed up (design §4.9b *Passing up keeps the thread and the asker*, TD-075 step 3): when the
    # addressee of an open `ask` or `steer` handed it to the person — once — with its own
    # recommendation. `passed_up` is the time, written on every copy; `recommend` is `{by, text, question, repo}`,
    # the passer's one line, drawn as text and labelled as the passer's, never the asker's, and its
    # question restated for the person (`question`, TD-1846; absent on a pass made before it). The
    # person-inbox copy carries the passer's suggested answers as its `answers`, the recommendation
    # first; the asker's and the passer's copies keep their own.
    passed_up: str | None = None
    recommend: dict[str, str] | None = None
    # One pass per passer (design §4.9b, TD-661): `{by, at, to, recommend}`, oldest first — a techlead's pass to
    # the org's director seat, then the director's to the person. `to` is who holds it to answer after that pass
    # (the director's address, or `person`); `recommend` keeps each passer's own line, `recommend` above the
    # latest. Empty on an entry never passed up, and on one passed before TD-661 (`passed_to` reads it then).
    passes: list[dict[str, Any]] = field(default_factory=list)
    # Answered from the record (design §4.9b, TD-075 step 2). `source` is on a **reply**: one line
    # saying where its answer is written down (a file and section, a dated decision), at most
    # `mail.SOURCE_CAP` characters, only ever drawn as text. `answered` is on the **FYI** the home
    # files to the person for such a reply — `{question, asker, answerer, source}` — and a reply to
    # an entry carrying it goes to the asker with a copy to the answerer (the Overrule path). Both
    # key on these fields, never on the role of whoever answered (§9 invariant 9).
    source: str | None = None
    answered: dict[str, str] | None = None
    # Orphaned (design §4.10 *A question about a reference outlives its asker*, TD-213/TD-215): an
    # open `ask` or `steer` to the person whose `about` names a reference, left standing when its
    # asker's record was closed, forgotten or cancelled. `{at, how, ref, name, repo, host, team}` —
    # `how` one of `closed`, `forgotten`, `cancelled`, `ref` the canonical reference, the rest
    # copied from the record then, since a forgotten record can be asked nothing afterwards. A
    # create under the id `from` names clears it (`adopted_at` then keeps that it ever was).
    orphaned: dict[str, str] | None = None
    adopted_at: str | None = None
    # The entry's headline (design §4.10 *A subject on every entry*, TD-561): at most
    # `mail.SUBJECT_CHARS`, given by `ao msg --subject` or derived from the text's first sentence on
    # mail the person reads; a reply, an outcome note and an *answered for you* entry carry their
    # question's — a thread has one subject. None on session mail sent without one.
    subject: str | None = None
    # Why a question taken up from a session was not answered (design §4.9b *Why it did not answer*,
    # TD-1430): the stamp `unanswered.read` makes of the addressee's record at the take-up, on the new
    # question's every copy. Written only by the take-up branch of the send — never taken from a caller.
    unanswered: dict[str, Any] | None = None
    # A question moved from a seat that could not answer (design §4.9b *A seat that cannot answer is routed
    # around*, TD-1443): `{seat, name, why, at}`, on every copy. Written only by the send's routing (and the
    # tick's move, TD-1480) — never taken from a caller. A reader's routed `ask` (carrying `pr`) owes no outcome.
    routed: dict[str, Any] | None = None
    # A question the tick would move from a seat that cannot answer but whose landing a count refuses (design §4.9b
    # *A question already waiting*, TD-1480): *waits on <name>: <the refusal>*, on every copy, cleared once it moves
    # or the seat is able again. Written only by the tick's move — never taken from a caller.
    waits: str | None = None
    # The PR that archived the entry a question closed `settled` names (§4.10 *A question the work settled closes
    # itself*, TD-1469): the closing commit's number, None where the archive names none (a direct push, a drop).
    settled_by: int | None = None
    # An `ask` that lifts the person's gate (design §4.10 *An `ask` that lifts the person's gate*, TD-1829, built by
    # TD-1833): the labels of its answers that lift its `about` entry's `decision (<p>)` on the person's press (`ao
    # msg --lift`), as §4.10's split reads them; None on any other entry. A copy handed to a seat carries none.
    lift: list[str] | None = None
    # The person's lifting reply to such an ask: `<repo>#TD-n` whose hold its press lifted (`lifted`), or found
    # already gone (`lifted_before`). Written only by the reply's lift road — never taken from a caller.
    lifted: str | None = None
    lifted_before: str | None = None
    # The director working for the person (design §4.9b *What it tells the person is a Queue item*, TD-1934): `shows`
    # on a director `note` (`fyi`, `watch`, `recommend`, `done`; `act` and `digest` the host agent's), what it is drawn
    # as; `abouts` every `--about` of a director send to the person, in order, `about` the first; and `joins` a
    # `recommend`'s question — the person-inbox id of the seat's ask or steer it sits under, or the `board:<key>` of
    # the `decide` line — written by the send's check, never taken from a caller as given.
    shows: str | None = None
    abouts: list[str] = field(default_factory=list)
    joins: str | None = None
    # The director's acts (design §4.9b *How the person sees the acts*, TD-1936), written by the host agent alone: on a
    # digest (`shows: digest`) `acts`, the act records it lists, by id; on an act record (`shows: act`) `listed`, the
    # digest that listed it, so the next day's lists only those none has.
    acts: list[str] = field(default_factory=list)
    listed: str | None = None
    # A director *File this?* ask the person answered *File it* and `ao td add --approved` filed (design §4.9b *A gap
    # becomes a File this? question*, TD-1937): the handed ask's mail id, or the `board:<key>` of the `act` line where
    # the repo has no question seat. Written on every copy by that filing alone, never taken from a caller; a second
    # `--approved` on the ask is refused by it (*already filed*).
    filed: str | None = None
    # The send's content (design §4.10 *What survives a restart and a dropped link*, TD-2592, built by TD-2541): a
    # hash of the `msg` call's parameters as sent, every one but `again`, `nonce` and the caller, written at landing
    # on every copy and carried onto a moved copy; a session's send matching its own outbox entry is a repeat.
    fp: str | None = None
    # A standing `system` note to the person (design §4.10 *The person inbox sheds its own*, rule 2, TD-2640): `fold`
    # the matter it tells, its fold key, given by its writer (`_system_note(PERSON, …, fold=…)`), None on a one-off;
    # `folds` how many notes the entry now stands for (2 or more, None on one never folded) and `first_at` the `at`
    # of the first of them. Written only by the person inbox's filing of a `system` note — never taken from a caller.
    fold: str | None = None
    folds: int | None = None
    first_at: str | None = None
    # The director's `direct` delegation (design §4.9b *Acting by delegation*, §4.10 *from the director*, TD-1938):
    # `direct_for` on a director send to a seat, the id of the person's answer its `--for` named, checked by the send
    # path and printed in the mail's header; `used_by` on that answer, the id of the one send that used it, written on
    # every copy, so each answer approves one send. Never taken from a caller as given.
    direct_for: str | None = None
    used_by: str | None = None
    # **Remember this** (design §4.9b *Remember this*, TD-663): on the person's reply to a question whose `passes` name
    # the director, or an Overrule of a director's sourced answer — the person's tick, on every copy. The director's
    # copy is kept in its inbox until a groom pass concludes rather than aging out; never taken from a session.
    remember: bool = False
    # What a remembered answer answers (§4.9b *Remember this*, review of #5163): `{question, repo, about, asked_by,
    # restated, overruled, source}` — the question's words and its asking repo, and on an Overrule the director's
    # answer it overruled and that answer's source — so the groom pass reads what was refused after the question's own
    # copies have aged out. Written by the send beside `remember`, on every copy; never taken from a caller.
    remembered: dict[str, str] | None = None

    def __post_init__(self) -> None:
        self.root = self.root or self.id  # a message replying to nothing is its own thread's root
        self.shots_at = clean_shots_at(self.shots_at)  # re-matched at every hop (§4.10, TD-1303)
        self.shots_ref = clean_shots_ref(self.shots_ref) if self.shots_at else None

    @property
    def owes(self) -> bool:
        """Design §4.10 *Outcomes*: a question **to the person** that the person **answered** owes
        an outcome back, until one is reported or the home writes one. Read from the entry alone,
        so the asker's own copy in its outbox answers it — which is what the card, the `ao` reply
        line, `ao progress none` and Ready to close all read. A `declined` or `lapsed` close owes
        nothing: nobody answered.

        **And the other direction** (§4.8a *An alarm's answers*, TD-077 b): an entry **from** the
        person marked `handed` is a debt on its **addressee**, settled the same way and by the
        same command. Until it there was no such thing — a debt existed only on a session's own
        question — so a piece of work the person handed a session could be dropped in silence.
        A handed `ask` owes as a handed `note` does, whatever its `kind`: it ends by its outcome or
        the person's Dismiss, never by a reply (§4.10 *An entry handed to a seat*). §4.8a lists the
        acts that set the mark."""
        if self.handed:
            # one moved from a seat that could not answer owes on its copy, not here (§4.9b, TD-1480)
            return self.from_ == PERSON and not self.outcome and self.closed_reason != "rerouted"
        return (
            # passed up to the person: theirs to answer (§4.9b); one a director seat answered is not (TD-661)
            (PERSON in self.to or self.passed_to == PERSON)
            and self.kind in ASK_KINDS
            and self.closed_reason in ("replied", "go_with_it")
            and not self.outcome
            and not (self.routed and self.pr is not None)  # the person's reply is the PR's read (§4.9b)
        )

    def owes_for(self, *, session_inbox: bool) -> bool:
        """`owes`, asked of one copy where it is held. A copy in a **session's inbox** owes only
        when it is `handed` — work the person handed that session. Every other debt belongs to the
        asker, on its outbox copy, and to the person inbox's copy it is listed under. Without this,
        a question passed up (§4.9b) would owe on the passer's copy too, and on any copy recipient's,
        and those could then neither be deleted nor pruned (review of PR #347). `Session.owed()`,
        `inbox_delete` and the retention sweep all ask it this way."""
        return self.owes and (self.handed or not session_inbox)

    @property
    def handed_entry(self) -> bool:
        """A piece of work the person handed as an `ask` (§4.10 *An entry handed to a seat*): it
        fills the seat, carries no bound, and closes by its outcome, never by a reply."""
        return self.handed and self.kind == "ask" and self.from_ == PERSON

    @property
    def open(self) -> bool:
        """Design §4.10 "One way of being closed": an entry is open exactly when it is an `ask`
        or a `steer` with no `closed_reason` — which is what *never pruned while open*,
        the person inbox's depths and the FYI list all read. Entries written before 2026-09-19
        carry no `closed_reason` and read as closed when `closed_by` or `expired_at` is set, which
        is the rule until then."""
        return entry_open(self)

    @property
    def passed_to(self) -> str | None:
        """Who holds a passed-up question to answer (design §4.9b, TD-661): the latest pass's `to` — the
        director seat's address or `person` — and `person` for a pass made before `passes` was kept; None
        while it was never passed up."""
        if not self.passed_up:
            return None
        return str((self.passes[-1] if self.passes else {}).get("to") or PERSON)

    def passers(self) -> list[str]:
        """Each seat that passed this question up, oldest first (design §4.9b, TD-661)."""
        if self.passes:
            return [str(p.get("by") or "") for p in self.passes]
        by = str((self.recommend or {}).get("by") or "") if self.passed_up else ""
        return [by] if by else []

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["from"] = d.pop("from_")
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> MailEntry:
        d = dict(d)
        d["from_"] = d.pop("from", d.pop("from_", ""))
        d["kind"] = FOLDED_KINDS.get(d.get("kind"), d.get("kind"))
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class Tally:
    """The exchange count of one thread — or of one pair, for messages that reply to nothing —
    kept as its own field on every record holding an entry of it, never recounted from the entries
    that survive pruning (design §4.10 "How the count works, exactly"). A pair's count is the
    entries inside a rolling window, so `at` keeps their times; a thread's is a plain count."""

    count: int = 0
    bound_hit: bool = False
    at: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Tally:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class SendEntry:
    """One `send` or `keys` that reached this session's pane (design §4.10 "A `send` is recorded
    on the record it lands on"): who typed what, minted and stamped at the home like a message, so
    an `ask` between controllers can cite two of them by id instead of guessing at the keystrokes."""

    id: str  # `s-<hex>`
    from_: str  # the caller's session id, or PERSON
    at: str
    text: str
    verdict: str = "submitted"  # or the submit error (`prompt-stuck`, …): the paste still reached the pane
    scraped: bool = False  # the brief sent on a scraped `idle`, no hook having reported (§4.1, TD-348)
    key: str | None = None  # the page's id for this send: a repeat with it lands once (§4.10, TD-806)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["from"] = d.pop("from_")
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SendEntry:
        d = dict(d)
        d["from_"] = d.pop("from", d.pop("from_", ""))
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


REVIEW_READERS = ("techlead", "person")
# What a reader's reply to a PR's `ask` came to (design §4.9c, TD-315): nothing against it on my paths
# and not merged; I am the last reader and merged it; the text says what, and the author asks again.
VERDICTS = ("pass", "merged", "findings")
REVIEW_BOUND = "2h"  # §4.9b *The reader*: a read of a diff, unless the preset says otherwise
# The one wrap-up text (design §4.5a **Wrap up**, §4.9 `ao team stop`, §4.9c a sit-out): the card, the CLI
# (`shiftlead.teams` re-exports it) and the home's sit-out send the same words.
WRAPUP_PROMPT = (
    "shiftlead: this session is being wrapped up. Stop starting new work now. Commit and push whatever "
    "is in flight, make sure the ledger and user_attention.md reflect any undone steps (ledger before "
    "idle), then stop."
)
_REVIEW_DURATION = re.compile(r"[1-9]\d*[mhd]")


def normalize_review(review: Any, *, chain: bool = True) -> dict[str, Any] | None:
    """A role preset's `review:` (design §4.9b *The reader*, TD-093) as the record keeps it:
    `{reader, held, bound}` — `reader` is `techlead` or `person`, `held` a list of path globs
    defaulting to every PR (`**`), `bound` a duration written as a seat's `every:` is (`90m`,
    `2h`), default two hours. A `ValueError` rather than a guess: a malformed setting would hold
    nothing and say nothing. The one check, read by the config loader and the host agent alike.

    Or a flow's chain (§4.9c *A review stage any seat may hold*, TD-315 slice 1): `{chain: [{stage,
    reader, held}, …], bound}`, one link per review stage in the flow's order, `reader` the seat's name
    as the definition gives it (that it names a seat of the team is the client's check, at the
    compile), `held` that stage's globs. The older shape means a chain of one (`review_links`). A chain
    is the compile's to write, never a role's `review:` in a file: `chain=False` is the config loader's."""
    if review is None:
        return None
    if not isinstance(review, dict):
        raise ValueError(f"review: a mapping of reader, held and bound, not {review!r}")
    if "chain" in review:
        if not chain:
            raise ValueError(
                "review: a role's review takes reader, held and bound; a chain is written by a flow's compile"
            )
        return _normalize_chain(review)
    unknown = sorted(str(k) for k in set(review) - {"reader", "held", "bound"})
    if unknown:
        raise ValueError(f"review: unknown key(s) {', '.join(unknown)}; it takes reader, held and bound")
    reader = str(review.get("reader") or "")
    if reader not in REVIEW_READERS:
        raise ValueError(f"review: reader is one of {', '.join(REVIEW_READERS)}, not {reader or 'nothing'!r}")
    return {
        "reader": reader,
        "held": _review_globs(review.get("held", ["**"]), "review"),
        "bound": _review_bound(review),
    }


def _review_globs(held: Any, where: str) -> list[str]:
    if isinstance(held, str):
        held = [held]
    if not isinstance(held, list) or not held or not all(isinstance(g, str) and g.strip() for g in held):
        raise ValueError(f"{where}: held is a list of path globs, not {held!r}")
    return [g.strip() for g in held]


def _review_bound(review: dict[str, Any]) -> str:
    bound = str(review.get("bound") or REVIEW_BOUND).strip()
    if not _REVIEW_DURATION.fullmatch(bound):
        raise ValueError(f"review: bound is a duration such as 90m or 2h, not {bound!r}")
    return bound


def _normalize_chain(review: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(str(k) for k in set(review) - {"chain", "bound"})
    if unknown:
        raise ValueError(f"review: unknown key(s) {', '.join(unknown)}; a chain takes chain and bound")
    chain = review.get("chain")
    if not isinstance(chain, list) or not chain:
        raise ValueError(f"review: chain is a list of links {{stage, reader, held}}, not {chain!r}")
    links: list[dict[str, Any]] = []
    for link in chain:
        if not isinstance(link, dict):
            raise ValueError(f"review: a chain's link is a mapping of stage, reader and held, not {link!r}")
        stray = sorted(str(k) for k in set(link) - {"stage", "reader", "held"})
        if stray:
            raise ValueError(f"review: unknown key(s) {', '.join(stray)} on a link; it takes stage, reader and held")
        stage, reader = str(link.get("stage") or "").strip(), str(link.get("reader") or "").strip()
        if not stage or not reader:
            raise ValueError(f"review: a chain's link names its stage and its reader, not {link!r}")
        if any(x["stage"] == stage for x in links):
            raise ValueError(f"review: the chain names stage {stage!r} twice")
        links.append({"stage": stage, "reader": reader, "held": _review_globs(link.get("held", ["**"]), "review")})
    return {"chain": links, "bound": _review_bound(review)}


def review_links(review: Any) -> list[dict[str, Any]]:
    """A record's `review` as its links, `[{stage, reader, held}]` in the order they read (§4.9c): a
    chain as it stands, the older `{reader, held}` as a chain of one (its stage `review`), none for none."""
    if not isinstance(review, dict):
        return []
    if isinstance(review.get("chain"), list):
        return [x for x in review["chain"] if isinstance(x, dict)]
    if not review.get("reader"):
        return []
    return [{"stage": "review", "reader": str(review["reader"]), "held": list(review.get("held") or ["**"])}]


_TOKENS = re.compile(r"(\d+(?:\.\d+)?)\s*([kKmM]?)")


def normalize_context(context: Any) -> int | None:
    """A role preset's `context:` (design §4.8 *A role has a context bound*, TD-190) as the record
    keeps it: the bound in tokens, `context_bound`. `{bound: 200k}` — a count written as the reading
    is (`200k`, `1M`, `1.5M`) or a plain integer; `none` (or null) is no bound, which is how a layer
    takes a built-in's away. A `ValueError` rather than a guess, as `normalize_review`'s is."""
    if context is None or context == "none":
        return None
    if not isinstance(context, dict):
        raise ValueError(f"context: a mapping {{bound: 200k}}, or none, not {context!r}")
    unknown = sorted(str(k) for k in set(context) - {"bound"})
    if unknown:
        raise ValueError(f"context: unknown key(s) {', '.join(unknown)}; it takes bound")
    bound = context.get("bound")
    if bound is None or bound == "none":
        return None
    if isinstance(bound, bool):
        bound = str(bound)
    if isinstance(bound, int):
        n = bound
    else:
        m = _TOKENS.fullmatch(str(bound).strip())
        if not m:
            raise ValueError(f"context: bound is a token count such as 200k or 1M, not {bound!r}")
        n = int(float(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(2).lower()])
    if n <= 0:
        raise ValueError(f"context: bound is a token count above zero, not {bound!r}")
    return n


def reference_of(about: str | None, repo: str | None = None) -> str | None:
    """The canonical reference `about` names, or None when it has neither machine-readable shape
    (design §4.10 *A question about a reference outlives its asker*): `normalize_ref` passes any
    other text through, so the test is the shape, not the call. A session's id or prose is None. With `repo`, the
    mail's, an id is as that repo's ledger spells the entry of its number (`entryid.as_held`): a sent mail is not
    rewritten, so one sent before the filing merge says `TD-6` of what is `SL-006` (§4.4)."""
    r = " ".join(str(about or "").split())
    if re.fullmatch(entryid.ANY_ID, r, re.I) or re.fullmatch(r"#?\d{1,6}", r):
        return entryid.as_held(normalize_ref(r), repo)
    return None


# A lane's words that are no reference (design §4.8, §6 rule 6): `free-pick` and `design-first` name
# what a member may pick, and `owner:<word>` narrows it (TD-214, TD-227). None is counted, nudged
# about or offered to `ao progress` as something held.
LANE_WORDS = ("free-pick", "design-first")
OWNER_WORD = "owner:"


def owner_word(word: Any) -> str | None:
    """The owner an `owner:<word>` lane word names, lower-cased, or None for any other word."""
    w = str(word).strip()
    if w[: len(OWNER_WORD)].lower() != OWNER_WORD:
        return None
    return w[len(OWNER_WORD) :].strip().lower() or None


def lane_refs(lane: Iterable[Any]) -> list[str]:
    """The references of a lane, in its order: its lane words and owner words left out."""
    return [str(r) for r in lane if str(r) not in LANE_WORDS and owner_word(r) is None]


def normalize_ref(ref: str) -> str:
    """A reference is a ledger id, a PR number, or an attention-board line (design §4.8). Only the
    two machine-readable shapes are canonicalised, so `td-27` and `TD-027` are one entry, not two."""
    r = " ".join(str(ref).split())
    if not r:
        raise ValueError("a report entry needs a reference (a TD id, a PR number, a board line)")
    if re.fullmatch(entryid.ANY_ID, r, re.I):
        return entryid.norm(r)
    if m := re.fullmatch(r"#?(\d{1,6})", r):
        return f"#{m[1]}"
    return r


# What counts as something worth waking a manager for (design §4.8 "Waking a manager", TD-049). The
# vocabulary is deliberately short, and the exclusions are the point: `last_output`, `tail`,
# `since`, `seen_at`, `git`, `subagents`, `subagent_at`, `shells`, `shells_at` (TD-766), `model` and
# `context` move on almost every tick of a healthy session, so a digest over the whole record would
# wake a lead continuously and be worth less
# than the poll it replaces. What is left is what a lead acts on: the state it may have to answer
# or restart, the pending thing it would answer, what the session has claimed or finished, what it
# has filed, and whether it is still this lead's to act on.
WAKE_FIELDS = ("state", "exit_code")

# How many changed files a record carries (design §4.2, TD-538): the newest twenty.
RECENT_FILES = 20
# How many printed URLs a record keeps (design §4.2 *The record's `links`*, TD-543): the newest twenty.
RECENT_LINKS = 20
# How many prompts a record keeps (design §4.2 *The record's `prompts`*, TD-976): the newest twenty, and how
# much of each the view carries — enough for the Focus Prompts card's row and its hover.
RECENT_PROMPTS = 20
PROMPT_VIEW_TEXT = 120
PROMPT_VIEW_REPLY = 100


def prompt_view(entry: dict[str, Any]) -> dict[str, Any]:
    """One of a record's `prompts` as its view carries it (design §4.2 *The view*): `text` and `reply` trimmed
    for the card's row and hover; the record keeps the whole, which the merge reads."""
    reply = entry.get("reply")
    return {
        **entry,
        "text": str(entry.get("text") or "")[:PROMPT_VIEW_TEXT],
        "reply": reply[:PROMPT_VIEW_REPLY] if reply else reply,
    }


def wake_digest(session: dict[str, Any]) -> str:
    """A stable string for the parts of a record a lead is waiting on.

    Two records with the same digest are the same *to a lead*, however much else has moved. A
    session appearing or disappearing is a change in its own right and is handled by the caller,
    which compares the set of ids as well as the digests.
    """
    p = session.get("pending") or {}
    parts: list[str] = [f"{f}={session.get(f)!r}" for f in WAKE_FIELDS]
    # A permission's `deadline` counts down every tick, so the countdown is not the event — the
    # question being asked is.
    parts.append(f"pending={(p.get('kind'), p.get('text'))!r}")
    prog = [(x.get("ref"), x.get("status"), x.get("pr")) for x in session.get("progress") or []]
    parts.append("progress=" + repr(prog))
    parts.append("findings=" + repr([(x.get("ref"), x.get("priority")) for x in session.get("findings") or []]))
    parts.append("controllers=" + repr(sorted(session.get("controllers") or [])))
    ow = session.get("out_of_work") or {}
    parts.append(f"out_of_work={(ow.get('at'), ow.get('why'))!r}")  # an ending, not a crash (§4.9a)
    # the third ending (§4.9a *A run that ends with work left*, TD-083): a lead acts on it — it
    # closes the member and starts it again — so it is exactly the kind of change a wait is for
    rw = session.get("restart_wanted") or {}
    parts.append(f"restart_wanted={(rw.get('at'), rw.get('why'), rw.get('early'))!r}")
    # a question landing on an empty techlead seat (§4.9b, TD-075 step 4): the manager fills it, so
    # a manager blocked in `ao wait` returns on it — whether any wait, never how many, so it wakes
    # on the count leaving zero and not on 1→2 (and never the text)
    parts.append(f"asks_waiting={bool(session.get('asks_waiting'))!r}")
    return "\n".join(parts)


def report_head(session: dict[str, Any]) -> dict[str, Any] | None:
    """The one `progress` entry a one-line report leads with: what the session is on now, else the
    last thing it finished, else whatever it has. One rule, so a card, `ao status -v` and the Focus
    panel all lead with the same entry."""
    progress = session.get("progress") or []
    done = [p for p in progress if p.get("status") == "done"]
    claimed = [p for p in progress if p.get("status") == "claimed"]
    return (claimed or done or progress or [None])[-1]


def stop_note(session: dict[str, Any]) -> str:
    """ "stops 06:00" for a card or `ao status -v` (design §6, TD-026), empty when nothing will stop
    it. One formatter, so the page and the CLI cannot drift — the rule `report_line` above follows.

    The record keeps UTC; this reads in the *host's* local clock, which in phase 1 is the one the
    person is looking at. A day prefix appears once the stop is not today, so *stops Mon 06:00* can
    never be read as this evening.
    """
    when = session.get("run_until")
    if not when:
        return ""
    got = instant(when)
    if got is None:
        # A record is written through `_stop_time`'s validator, so this needs a hand-edited or
        # corrupted one — and then it is one card's note, not the whole grid: `view()` runs this for
        # every session on the page. The `since` field beside it is read the same way (`_age`).
        return ""
    at = got.astimezone()
    day = "" if at.date() == datetime.now().astimezone().date() else at.strftime("%a ")
    return f"stops {day}{at:%H:%M}" + (" · wrap-up sent" if session.get("wrapup_sent_at") else "")


def start_note(session: Mapping[str, Any]) -> str:
    """ "starts 20:00" (or *starts Mon 20:00*) for a `scheduled` record's card, Focus header and
    `ao status -v` (design §6 *Start time*, §4.5a **starts** note, TD-152) — the *stops* formatter's
    clock, so the two notes read alike; empty on any record that is not scheduled."""
    when = session.get("start_at")
    if session.get("state") != "scheduled" or not when:
        return ""
    got = instant(when)
    if got is None:
        return ""  # one card's note, never the grid (see `stop_note`)
    at = got.astimezone()
    day = "" if at.date() == datetime.now().astimezone().date() else at.strftime("%a ")
    return f"starts {day}{at:%H:%M}"


PR_MARKS = ("merged", "closed")  # the words a PR that is no longer open carries (§4.5a **the PR's mark**)


def repo_reading(repo: Any, repos: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The reading of `repos` whose root is the checkout `repo`, both resolved, as `(root, reading)` — the first of
    two that resolve alike — or None. Inside a reading the readings are indexed by resolved root once (TD-3410)."""

    def index() -> dict[Path, tuple[str, dict[str, Any]]]:
        out: dict[Path, tuple[str, dict[str, Any]]] = {}
        for root, r in repos.items():
            if isinstance(r, dict):
                out.setdefault(reading_mod.resolved(root), (root, r))
        return out

    return reading_mod.once_of("models.repo_reading", (repos,), index).get(reading_mod.resolved(repo))


def pr_marks(session: Mapping[str, Any], repos: Mapping[str, Any] | None) -> dict[int, str]:
    """The PRs of the record's repo that are no longer open, by number, as *merged* or *closed* — what
    **the PR's mark** reads (§4.5a card **report line**, TD-193). `repos` is the home's repo facts
    (§4.4 *Repo facts*, the `repos` read: a registered root to its reading, whose `prs` hold the open
    list and the month's `recent`); the record's `repo` — a worktree's main checkout — picks one. A
    PR the readings do not hold is absent, so it is never guessed; no readings, no marks. A repo's PRs are read
    once a reading, however many of its records ask (TD-3410): the marks are read, never written."""
    if not repos or not session.get("repo"):
        return {}
    got = repo_reading(session["repo"], repos)
    return reading_mod.once_of("models.pr_marks", (got[1],), lambda: _pr_marks(got[1])) if got else {}


def _pr_marks(r: Mapping[str, Any]) -> dict[int, str]:
    """One repo reading's PRs no longer open, by number: `pr_marks`' one scan of them."""
    prs = r.get("prs") or {}
    return {
        p["number"]: str(p.get("state"))
        for p in [*(prs.get("recent") or []), *(prs.get("open") or [])]
        if isinstance(p, dict) and isinstance(p.get("number"), int) and p.get("state") in PR_MARKS
    }


def report_ref(session: dict[str, Any], prs: Mapping[int, str] | None = None) -> str:
    """The reference half of the report line — `TD-066 → #158`, `#359`, `TD-027~` — with **the PR's
    mark** (design §4.5a card **report line**, TD-182, built by TD-193): one word after the PR's
    number, *merged* or *closed*, when `prs` (the readings' PRs of the record's repo, by number, as
    their state) holds it so. An open PR, one the readings do not hold, and `prs` None leave it
    unmarked — never guessed. A `done` the declaration found with checks still running reads
    *· checks pending* until rule 10 reads its head (§4.8, TD-637), unless the PR is marked already.
    Display only: the record is not touched. Empty with no entry."""
    head = report_head(session)
    if not head:
        return ""
    pr = head.get("pr")
    mark = f" {prs[pr]}" if pr and prs and prs.get(pr) in PR_MARKS else ""
    if not mark and pr and head.get("status") == "done" and head.get("ci") == "pending":
        mark = " · checks pending"
    ref = head["ref"] + ("~" if head.get("source", "declared") != "declared" else "")
    if pr and head["ref"] == f"#{pr}":
        return ref + mark
    return ref + (f" → #{pr}{mark}" if pr else "")


def tokens_short(n: int) -> str:
    """A token count as a reading says it: `231k`, `1M`, `1.2M`, `2.1B`; under a thousand, as it is. A unit
    promotes where its rounding reaches the next (999,500 is `1M`, never `1000k`)."""
    if n < 1_000:
        return str(n)
    if (k := round(n / 1_000)) < 1_000:
        return f"{k}k"
    if float(m := f"{n / 1_000_000:.1f}") < 1_000:
        return m.removesuffix(".0") + "M"
    return f"{n / 1_000_000_000:.1f}".removesuffix(".0") + "B"


def context_reading(session: dict[str, Any], *, of_window: bool = True) -> str:
    """The record's context reading (design §4.5 row 4, §4.7 `ao status -v`, TD-190): *231k of
    1M*, or *231k* where the window is unknown or not asked for; "" where there is none, which is
    an adapter that cannot tell and never an error. One text for the card, Focus and the CLI."""
    ctx = session.get("context")
    if not isinstance(ctx, dict):
        return ""
    try:
        tokens = int(ctx.get("tokens") or 0)
        window = int(ctx.get("window") or 0)
    except (TypeError, ValueError):
        return ""
    if tokens <= 0:
        return ""
    return tokens_short(tokens) + (f" of {tokens_short(window)}" if of_window and window > 0 else "")


def context_over_text(session: dict[str, Any]) -> str:
    """*context 231k over the 200k bound* while the record's reading is past its role's bound (§6
    rule 5, TD-190): the text rule 5's line and the clause on every `ao` reply both carry; "" when
    it is not over."""
    if not context_over(session):
        return ""
    tokens = int(session["context"].get("tokens") or 0)
    return f"context {tokens_short(tokens)} over the {tokens_short(session['context_bound'])} bound"


def context_over(session: dict[str, Any]) -> bool:
    """Whether the record's context reading is past its role's bound (design §4.8, §6 rule 5,
    TD-190): what draws the card's reading red. False without a reading or without a bound."""
    ctx, bound = session.get("context"), session.get("context_bound")
    if not isinstance(ctx, dict) or not isinstance(bound, int) or isinstance(bound, bool) or bound <= 0:
        return False
    try:
        return int(ctx.get("tokens") or 0) > bound
    except (TypeError, ValueError):
        return False


def report_line(session: dict[str, Any], prs: Mapping[int, str] | None = None) -> str:
    """The one-line report a card or `ao status -v` shows (design §4.8): the reference in hand, the
    PR it is on, and the lane count — `TD-027 → #60 · 1/2 done`. A reference whose entry the agent
    derived rather than the session declared carries `~`, as a scraped state does (§9 invariant 10).
    A reference is shown once: where the entry's reference is the PR itself, `#359 · 1/2 done`,
    never `#359 → #359` (§4.5a card **report line**, TD-095). A PR that is no longer open carries
    its mark when `prs` says so, `TD-066 → #158 merged · 3/3 done` (`report_ref`, TD-193). Empty
    when the session has neither a lane nor a single entry."""
    progress = session.get("progress") or []
    lane = lane_refs(session.get("lane") or [])
    done = [p for p in progress if p.get("status") == "done"]
    bits = []
    if ref := report_ref(session, prs):
        bits.append(ref)
    if total := (len(lane) or len(progress)):
        bits.append(f"{len(done)}/{total} done")
    return " · ".join(bits)


@dataclass
class Session:
    id: str  # shiftlead's own id; also the tmux session name
    name: str  # what the person called it
    kind: Kind
    adapter: str  # claude-code | shell | ...
    dir: str
    profile: str = ""  # empty for shell
    repo: str | None = None
    worktree: str | None = None
    adapter_id: str | None = None  # the tool's own session id (Claude Code uuid) once known
    # the conversation whose start-context file the launch named (§4.6 *home files*, TD-2115): a `/clear` moves
    # `adapter_id` and leaves this, since the pane's environment still names that file
    context_id: str | None = None
    # the file the tool writes the conversation to, on this record's host (design §4.2, TD-578): set
    # with `adapter_id` from the hook, so a page links it without a read; None where none is reported
    transcript: str | None = None
    state: State = "working"
    since: str = field(default_factory=now_iso)
    # When `set_state` last moved the record into `idle` — the end of a turn, its `since` (design §4.2
    # *Unseen*, TD-1228): never moved back, so a state taken back with an older `since` (TD-950) leaves it.
    # None until the first turn ends; the unseen mark compares it with `seen_at`.
    turn_at: str | None = None
    pending: Pending | None = None
    # Open prompts are a stack (design §4.2 *Open prompts are a stack; the main thread's state is kept
    # beneath it*, TD-950): every open prompt, oldest first, `pending` being the newest; and `kept`, the
    # state the first one replaced — `state`, `pending` (a dict), `confidence`, `since` — which the record
    # takes back once the last ends. Both empty while nothing is open.
    pendings: list[Pending] = field(default_factory=list)
    kept: dict[str, Any] | None = None
    # When a `limited` spell's limit resets, ISO UTC (design §4.3, §4.9b *A seat that cannot answer*, TD-1474):
    # read once, at the spell's first tick, from the screen rule's `resets` or the usage cap's window, and kept
    # until the state leaves `limited` — so a daily reset already passed is not recomputed into tomorrow.
    limited_reset: str | None = None
    # When a hook's `limited` landed, ISO UTC (design §4.2's `rate_limit` row, TD-1748, TD-1750): a turn that
    # ended on a cap, which only a usage reading fetched after it lifts, and lifts to `idle`. On the record, so a
    # host-agent restart keeps both; None for the poll's or a screen rule's `limited`, and once the lift ends it or
    # a hook reports the main thread in any state but `needs-you` (TD-1752).
    limited_hook_at: str | None = None
    confidence: Confidence = "scraped"
    unattended: bool = False
    # Who last changed the mode, when and from which control (design §4.5 *A taken-over member*, §4.4a,
    # TD-1439): `mode_at` the change's time (a start's: the record's `created`), `mode_by` `person` or the
    # calling session's id (None on a start), `mode_via` one of `focus`, `card`, `inbox`, `cli`, or `start`
    # (None when the press named none). Stamped by `set_mode` on a real change and by every start; the home's.
    mode_at: str | None = None
    mode_by: str | None = None
    mode_via: str | None = None
    created: str = field(default_factory=now_iso)
    tail: list[str] = field(default_factory=list)
    # The session's name as its tool holds it (design §4.5a **title**, §4.3 `title()`, TD-074):
    # observed from the pane on the host where the pane lives, exactly as `tail` is — the tool
    # writes its terminal title, tmux holds it as `#{pane_title}`, and the session's adapter says
    # what of it is a name. Display only: shiftlead has no rename of its own, so nothing here ever
    # writes it. None when the adapter has no opinion or there is no name to show; it changes
    # rarely and no wake fires on it (it is out of `wake_digest`).
    title: str | None = None
    # design §4.8a: requests on this host's socket whose claim disagreed with their channel —
    # `{channel, claimed, rpc, count, at, last}`, coalesced, the newest `identity.ALARMS_KEEP`. Observed
    # where the socket is, so the node's to write, like `tail`.
    identity_alarms: list[dict[str, Any]] = field(default_factory=list)
    exit_code: int | None = None
    # How the run ended (design §4.2 the `SessionEnd` row, §4.5 row 5 (b), TD-490): `{how, at, code?,
    # reason?, by?, why?, found?, down_since?}` — `how` is `tool` (the tool's own end, its `reason`),
    # `pane` (a dead pane, its status as `code`), `gone` (the tick found no tmux session: `found`,
    # and `down_since` when that was the agent's first tick after a start) or `kill` (`by` who
    # pressed it, as `closer` reads a caller). Observed where the pane is, so the node's; dropped
    # when the record leaves `exited` for a live state.
    ended: dict[str, Any] | None = None
    # A tmux pane (live or dead) still backs this record. False after `kill`/`close` (the session is
    # destroyed) or when the tick finds no pane; a natural exit keeps its dead pane (TD-023).
    pane: bool = True
    subagents: int = 0  # live subagents (SubagentStart − SubagentStop); Ready to close needs zero
    # The live subagents' ids, as their `SubagentStart`s named them (§4.2, TD-960): a `SubagentStop` for an
    # id none announced (the tool's own) moves no count. A count above their number is an id-less start's,
    # or a record of an older build, and an unannounced stop still takes it down.
    subagent_ids: list[str] = field(default_factory=list)
    # When a subagent last said anything (design §4.2 *Working on its own*, TD-734): the time of the last
    # event the adapter marked `subagent_seen`, never moved back, so a replay never revives a stale
    # pill. `subagents_live` reads it with `subagents`; both are reset on a fresh conversation and on exit.
    subagent_at: str | None = None
    # The last `TURNS_KEPT` turns the tool named as started (design §4.2 *A turn's id*, TD-1637): an adapter whose
    # tool names each turn sends it as the event's neutral `turn`, `turn_start` on the one that starts it, and
    # a turn-end report of a turn in the list but not its newest is a cancelled turn's, landing late. Newest
    # last; emptied when a new `adapter_id` is adopted (a `/clear`). Observed where the hooks apply: the node's.
    turns: list[str] = field(default_factory=list)
    # The tool's background shell tasks (design §4.2 *A background shell task*, TD-766): `{pid, start, cmd,
    # since}`, read from the process tree by the tick while the record is idle with no live subagent
    # (the adapter's `background`), `since` this host's first sight of the task. `shells_at` is the last
    # tick that read one within `SHELL_WAIT`, never moved back. Both are cleared on exit.
    shells: list[dict[str, Any]] = field(default_factory=list)
    shells_at: str | None = None
    # The stage pass's nudge (design §4.9c act 4 *Nudged before it is replaced*, TD-3459): `{rest, tried_at, sent_at,
    # sent}` — the rest the last line was for, as the home sent it, its first try, when the line went in (None until it
    # did) and how many lines this run has had. Written by the host that typed, so the node's, unlike rule 4's
    # `nudged_at`: were it the home's, the merge would drop a node's report of it and the home would never see the try.
    stage_nudge: dict[str, Any] | None = None
    # The files the session's work changed (design §4.2 *The record's `files`*, TD-538): `{path, at, sha}`
    # read from git with the status — the porcelain's paths and the branch's commits since its base —
    # newest first, a path once, at most `RECENT_FILES`, `sha` absent on a dirty path. The Focus Session
    # card's recent files; computed on each read, never kept between them. Read on the record's host.
    files: list[dict[str, Any]] = field(default_factory=list)
    # The URLs the session printed (design §4.2 *The record's `links`*, TD-543): `{url, at}` from the
    # adapter's `links` read of the transcript on the tick, newest first, a URL once at its newest `at`, at
    # most `RECENT_LINKS` — the Focus Session card's recent links. Read on the record's host, so the node's.
    links: list[dict[str, Any]] = field(default_factory=list)
    # The conversation's prompts (design §4.2 *The record's `prompts`*, TD-976): `{at, text, drawn, whole,
    # reply, from}` from the adapter's `prompts` read of the transcript on the tick, newest first, at most
    # `RECENT_PROMPTS` — the Focus Prompts card's rows. `from` is who typed it: `person`, a session's id,
    # `brief` or `system`, set once from `sends`. Read on the record's host, so the node's.
    prompts: list[dict[str, Any]] = field(default_factory=list)
    # A close's reap of the worktree its start made (design §4.1 *A close reaps the worktree it made*, TD-979),
    # the node's: `worktree_made` true when `ensure_worktree` created it (or a record it supersedes at the same
    # `dir` had it), false when the start found it, None for a record from before the build. A close then
    # writes `worktree_kept` (why it stayed) or `worktree_reaped_at`; `worktree_reaping` `{at, branch}` is
    # stamped before `--dehydrate` and cleared at the end; `branch_kept` maps a branch the reap kept to why,
    # and `branches_deleted` names those it deleted.
    worktree_made: bool | None = None
    worktree_kept: str | None = None
    worktree_reaped_at: str | None = None
    worktree_reaping: dict[str, Any] | None = None
    # An exited record's checkout read after its end (§4.4 *An ended unattended record goes by how it ended*, the `git`
    # hold, TD-3025), the node's: `{end, how}`, `end` the `record_end` it was read past and `how` `read` (its `git`
    # is that reading) or `none` (no checkout there); None where no reading past the end answered.
    git_end: dict[str, Any] | None = None
    # Its adapter is not registered on its own host (§4.3 *An adapter this host does not have*, TD-3443), written by
    # that host's tick, so the home reads a node's record by the node's word and never by its own adapters.
    adapter_missing: bool = False
    # what its tool lacks for unattended work, of `usage` and `limited`, by the adapter of the host that holds the
    # session, written each tick beside `adapter_missing` (§4.3 *Unattended work needs a usage reading and a limit*)
    tool_lacks: list[str] = field(default_factory=list)
    branch_kept: dict[str, str] = field(default_factory=dict)
    branches_deleted: list[str] = field(default_factory=list)
    last_output: str | None = None  # ISO time the run log last grew (no longer the liveness clock, TD-1443)
    # The liveness clocks (design §4.2 *Liveness cross-check*, TD-1475): `screen_hash`, a hash of the pane's
    # text with the adapter's volatile rows masked, and `screen_at`, the tick it last changed — kept together,
    # so a restart that finds the same text keeps the clock; `work_at`, the last hook event naming work (a
    # tool use, a prompt, a turn's end); `tool_open_at`, the oldest open tool call's opening while any is open
    # (it holds both clocks up to `OPEN_TOOL_CEILING`, and survives a restart); `stalled_ticks`, 0 unless
    # `stalled?`, one more each tick while it is (§4.9b `seat_able` reads it, comparing no clock across hosts).
    screen_hash: str | None = None
    screen_at: str | None = None
    work_at: str | None = None
    tool_open_at: str | None = None
    stalled_ticks: int = 0
    run_log: str | None = None
    # False for a Tools page's tools shell alone (design §4.2b *The tools shell*, TD-1972): its pane is
    # piped to no run log, the tick captures nothing of it, and a send to it keeps no text. Set at its
    # start and never changed, so identity.
    log: bool = True
    # The run log of the exited session of the same name this one replaced (design §4.1, TD-030):
    # the name is reused, so the previous run stays reachable from the record that took it over.
    previous_run: str | None = None
    # What this session's create replaced or continued (design §4.4a, TD-057): `{id, mail, at}` per
    # record — the one of its name it replaced in place, the exited one whose conversation it
    # resumed — `mail` when that record's mailbox is this one's now (a resume, `--keep-mail`), `at`
    # this session's start. Written on the host the session runs on, which is where the name rule
    # ran; the home holds the mailbox, so it reads this once from a node's report and does the
    # same to its own copies (`HostAgent._take_supersession`).
    supersedes: list[dict[str, Any]] = field(default_factory=list)
    closed_at: str | None = None
    # Who closed it (design §4.5 row 5 (b), TD-262/TD-265): `{by, why, at}` — `by` is `person`, a
    # session's id (the caller the acting gate verified), or `tick` with `why` one of `finished`,
    # `wanted`, `brief`, `seat`. The home's (§4.4a): it writes its copy of a node's record as it
    # routes the close, and hands the word to the node in the close's params so the node's record
    # holds it too; absent on a record closed before this field existed.
    closer: dict[str, Any] | None = None
    seen_at: str | None = None  # the last turn a person saw: a look stamps its `turn_at` (§4.2 *Unseen*, TD-1228)
    git: dict[str, Any] | None = None  # branch, dirty, ahead, behind, files (sessionorc.gitinfo)
    # the working directory the tool last reported where it is not `dir`, as a real path, and its root as the status
    # read writes it (design §4.2 *The record's `cwd`*, TD-1988): for the page alone, never read by what `dir` drives
    cwd: str | None = None
    cwd_root: str | None = None
    capabilities: list[str] = field(default_factory=list)  # grants, from GRANTS (design §4.8)
    # Membership (design §4.8, TD-036): the session ids that may act on *this* session. The list
    # lives on the target, not on the lead, so the gate is one lookup and nothing has to be
    # kept in step; empty — the default — means nobody may act on it. A grant says a session may
    # act on others at all; this says on which. Several controllers are allowed and none is
    # privileged.
    controllers: list[str] = field(default_factory=list)
    # Badges (design §4.9): the team and project a session was started under, two plain strings
    # the clients set from `org.yml` — `sessionorc` never reads that file, and nothing here keys on
    # either (§9 invariant 9); the Sessions page derives its groups from the badge and `controllers`.
    team: str = ""
    project: str = ""
    # The model actually in use, when the adapter can tell (TD-031): observed, never the profile's
    # declared model — that is an intent (§4.2a), and a display says so when it falls back to it.
    model: str | None = None
    # `AGENT_MODEL_FILE`: the session's git directory's `shiftlead-agent-model`, which the host agent
    # writes with `<adapter>/<model>` whenever `model` is set or changes, for a commit hook's
    # `Agent-Model:` trailer (design §4.2 *And the model*, TD-638); None outside a git tree or with no agent.
    model_file: str | None = None
    # The run's scratch directory, `<scratch_root>/shiftlead-<uid>/<token>/` (design §4.6 *A session's scratch*,
    # TD-1944): `SHIFTLEAD_SCRATCH` and `TMPDIR` in its env; a restart and a Resume keep it, a fresh start a new one.
    scratch: str | None = None
    # `{tokens, at, window}`: how much context the session's last turn sent, when the adapter can
    # tell (design §4.3 `context`, §6 rule 5, TD-190) — `at` the turn's own time, `window` the
    # model's, kept beside the tokens because the model may change mid-run. Observed like `model`:
    # read on the tick for unattended records, and nothing but a display reads it yet.
    context: dict[str, Any] | None = None
    # The reading past which §6 rule 5 tells a supervised member to end its run, in tokens (design
    # §4.8 *A role has a context bound*, TD-190): from its role preset's `context: {bound}`, written
    # at start as `review` is; None is no bound. The home's, like the rest of the role's intent.
    context_bound: int | None = None
    # Text the session holds from its start that is no prompt (design §4.3 `start_context`, TD-283):
    # no turn ran for it and nothing typed it. Set once at create and handed to every launch of the
    # conversation — a resume carries it whether or not it says so — so a page can show what the
    # session was told beside the person's own words (§4.5a **told at start** row). None: there is none.
    start_context: str | None = None
    # Its parts by source (design §4.3 `start_parts`, TD-1017): `[{source: package|layer, text, path, commit,
    # root}]`, the package's `alone` when no layer was set — the joined text above is what the session holds, and
    # these only head it on the told-at-start row. None: a record from before, or a start context of one source
    # nobody split (a moved brief), which the row draws whole.
    start_parts: list[dict[str, Any]] | None = None
    # The brief, typed and never passed (design §4.1 *No prose in the argv*, TD-339): the first prompt
    # the adapter handed back (`LaunchSpec.first_prompt`) rather than put in the argv, kept until the
    # host agent has typed it at the record's first hook-reported `idle` (`first_prompt_sent_at`), or a
    # `UserPromptSubmit` says a prompt went in. `first_prompt_tries` counts the sends the composer did
    # not take; at `FIRST_PROMPT_TRIES` the last one's reason is `first_prompt_error`, the card's
    # *brief not sent* mark, which the next prompt clears. The pane's host writes all four.
    first_prompt: str | None = None
    first_prompt_sent_at: str | None = None
    first_prompt_tries: int = 0
    first_prompt_error: str | None = None
    # When the first hook event reached this record, live or drained from the queue (design §4.1 *A launch
    # whose hook never comes is recovered*, TD-717, built by TD-720): *no hook since launch* read across an
    # agent restart, where the in-memory `_last_hook` is seeded at load. Written once by the pane's host,
    # kept across saves, and carried by nothing a replay copies. None: no hook has reached it.
    hook_seen_at: str | None = None
    # Report channels (design §4.8). `lane` is the session's lane words (`["free-pick"]`, or narrowed by
    # `owner:<word>`); a list of references is kept as written and matched by no lane (§4.7 `--lane`).
    # The other two are what the session says it did.
    lane: list[str] = field(default_factory=list)
    progress: list[ProgressEntry] = field(default_factory=list)
    findings: list[FindingEntry] = field(default_factory=list)
    # `{at, why}` once the session has declared it searched and found nothing it may pick
    # (`ao progress none --why`, design §4.9a): beside `progress`, never an entry in it. Only the
    # session itself writes it and nothing derives it (§9 invariant 14); a later declared claim
    # clears it, since the session has work again.
    out_of_work: dict[str, str] | None = None
    # `{at, ids}` while `out_of_work` stands: the ledger entries matching the session's lane that it
    # has been told of — at first the ones its repo's reading held when the tick first saw the
    # declaration, then each new one as a `system` note names it (design §6 rule 6, TD-195), so an
    # entry is told once — and `dropped: {id: at}`, the instant of the last drop of a seen id by
    # another record of the repo that was told (TD-258), so a released lease is told once too. The
    # home's; cleared wherever `out_of_work` is set or cleared.
    lane_seen: dict[str, Any] | None = None
    # `{ref: {at_drop, told}}`: the work orders (`board:<key>`, `pr:<n>`) this record dropped itself (design §6
    # rule 6 *save one the member itself released*, TD-1706), so rule 6 does not tell them back to it after each
    # `none` — `at_drop` the line's `Decided:` `{text, date}` as the home's reading held it at the drop (None for
    # a `pr:<n>`), never changed after; `told` the last answer told to it. Not in `lane_seen`, which a claim and
    # a `none` clear: the record's next claim of the ref clears its mark, and the tick removes one whose order
    # the reading no longer holds. The home's; carried with `lane_seen` across a rename (`_carry`).
    released: dict[str, Any] | None = None
    # `{at, ref}` once a claim of this record's was refused because its team is over its line
    # (design §6 *Balance*, TD-239) — `ref` None for a refused `ao progress none` — so the mark's
    # clearing can ring it; while the mark stands, the idle nudge and rule 6's telling pass it by.
    # The home's; a later claim that is taken removes it.
    balance_refused: dict[str, Any] | None = None
    # `{at, why, early?, repeat?}` once the session has declared that **its run is over and its lane is
    # not** (`ao progress restart --why`, design §4.9a *A run that ends with work left*, TD-083):
    # start me again, under this name and this brief, with nothing of this conversation. A fact,
    # not a state — the record still reads `idle` or `exited` — written only by the session it is
    # about (§9 invariant 14) and cleared by a later declared claim, which means it went on after
    # all. `early` marks one declared inside `RESTART_EARLY` of the record's own start by a run that
    # reported nothing new, pushed nothing of its own and read under its context bound — a run that is
    # over before it began did not run out of context, unless the home read it over its bound or it
    # pushed (TD-1900, `pushed: <sha>` then kept here for the replay's `restarts` entry) — and
    # `repeat: {ref}` beside it one whose `done` an earlier run reported
    # or that leaves a claim a third time (`agent_common._restart_reading`, TD-249): the word
    # stands, and a controller does not act on it. It and `out_of_work` clear each other, the later
    # declaration standing (TD-1485): a session is out of work or it wants another run at it, never both.
    restart_wanted: dict[str, Any] | None = None
    # `{at, by, why}` once a **person** has suspended this session over an identity alarm
    # (design §4.8a *An alarm's answers*, TD-077 a2), `None` otherwise. **The home's field**
    # (§9 invariant 15 — intent, like `controllers`): a node's record is marked at the home and
    # only its `kill` is routed, because a `create` is gated at the home and that is where the
    # mark is read. It refuses every session's `create` under that name and `create --resume` of
    # that conversation — the one exception to §4.1's rule that an exited holder is superseded —
    # and it is lifted only by a person: their own resume of the conversation, or Forget.
    suspended: dict[str, str] | None = None
    # `{text, at}`: the session's own word for what it is doing now (`ao doing`, design §4.8, the
    # third report channel, 2026-09-19). A value, not a log — the last line replaces the one before,
    # as `out_of_work` does — and only the session itself writes it (§9 invariant 14). Never
    # derived, nothing keys on it, no wake fires on it (so it is out of `wake_digest`), and an exit
    # leaves it in place, as the last thing the session said.
    doing: dict[str, str] | None = None
    # The preset the session was started under (design §4.8): a badge, and nothing keys on it
    # (§9 invariant 9). Empty for a session started without one.
    role: str = ""
    # Where a `TD-NNN` reference resolves in this session's repo, relative to its checkout — the
    # client reads it from the repo's `.shiftlead.yml` (`ledger:`, design §5) at create and hands it
    # over, so the derived-report tick (`sessionorc.reports`) reads the right file without this
    # package knowing the config format. None: the ledger's default path.
    ledger: str | None = None
    # When this session must stop, and how to ask it to (design §6, TD-026 gap 1). A session started
    # by hand with `--unattended` had no stopper at all: nothing wrapped it up at 06:00, at a usage
    # cap or when its token lapsed, so "start it now so I can watch it" meant "remember to close it
    # yourself". `run_until` is an absolute UTC time; at it the agent sends `wrapup_prompt` once and
    # kills the session when it settles or the grace runs out. The prompt's *wording* comes from the
    # client, like `ledger` does, because this package must not know what a brief or a role is.
    run_until: str | None = None
    wrapup_prompt: str | None = None
    wrapup_sent_at: str | None = None
    # When a `scheduled` record starts (design §6 *Start time*, TD-152): an absolute UTC instant, the
    # stop time's twin. Set at create with `start_at`, moved by `set_start`; the tick replays the
    # launch record at it (`restarts: [{why: start}]`). None on every record that is not scheduled.
    start_at: str | None = None
    # The usage gate (design §6, TD-100): how to ask this session to pause when its profile crosses
    # a line, and to carry on when every window is back under — wording from the client, as the
    # wrap-up's is. `gated` is the mark, `{profile, label, pct, line, since, next, resets, sent_at}`: written
    # the tick the line is crossed, `sent_at` once the pause prompt landed, gone with the resume.
    # The node's (§4.4a: an enforcement it made from usage it fetched); the prompts are the home's.
    pause_prompt: str | None = None
    resume_prompt: str | None = None
    gated: dict[str, Any] | None = None
    # *Someone chose to keep this session running* (design §6 *Keeping a team running*, TD-103):
    # set by `ao team start` on every session it creates, by `ao new --supervised`, by any create with a
    # `start_at` (§6 *Start time*), and by the home on every session and seat record its stage pass makes
    # (§4.9c, §4.9d), carried by every resume of the record, cleared by nothing but Forget. The home's
    # intent (§4.4a). With it, every create writes the session's launch record (`launch/<id>.json`), which is
    # what a restart replays; the policies that act on it key on it and on `unattended` together.
    supervised: bool = False
    # *A run-only member* (design §4.9 *A member started from the form*, TD-1149): a team member started
    # for this run alone, by `teamrun.start_member(run_only=True)`; carried by its launch record, so a
    # restart inside the run is one too, and cleared by the `keep` act (adopted by a size step up). The
    # home's intent (§4.4a). Nothing else reads it until TD-1166.
    run_only: bool = False
    # *The person started it by hand* (design §4.10 *between the person's own sessions*, TD-1069): written
    # once by the create — the caller the person or their own shell, the start not `supervised` and no
    # `seat` — and never changed; None on a record written before the field, which `mail.by_person`
    # resolves (interactive, not supervised, no seat, and no controllers or an agent's team: TD-1793). On a node's
    # record the home's (§4.4a): the home sets it on its copy from the create's reply.
    by_person: bool | None = None
    # What the tick's restarts made of it (design §6 *Keeping a team running* rule 1, TD-103 slice 2):
    # `restarts` is every restart of this session, `[{at, why, done, left, error?}]` — `why` is `crash`,
    # `wanted` (rule 2) or `fill` (rule 3), `done: [{ref, pr}]` and `left: [ref]` what the run it
    # replaced reported `done` since its `created` and what it claimed and did not close (§4.9a,
    # TD-249: the new record keeps none of the old one's `progress`), and `error` the text of a
    # replay that failed, which counts all the same (save a node's refusal of a built-in seat's or the director's
    # list, which writes no entry, §4.9d *How each one runs*), and `said` a `wanted` one's own why (rule 9's
    # note, TD-468) — carried across the tick's own supersede so the count survives the restart it
    # counts, and empty on any other create (a
    # person's Resume starts it again; a person's Restart leaves the one entry `{at, why: person}`,
    # which never counts — §6 rule 2, TD-250). `restart_ceiling` is `{at, count}` once `RESTART_CEILING` is
    # reached: the tick stops and the session is a person's. Both the home's (§4.4a).
    restarts: list[dict[str, Any]] = field(default_factory=list)
    restart_ceiling: dict[str, Any] | None = None
    # `{at}` when a seat's plain fill ceiling (`restart_ceiling` `{why: fill}` without `held`) lapsed after
    # `FILL_WINDOW` (§6 rule 3 *The ceiling is a rate, not a stop*, TD-1422): carried by every replay, never an
    # entry in `restarts`, and read by the next trip, which holds (`held: true`) when every fill it counts
    # postdates the lapse. The home's (§4.4a).
    fill_lapsed: dict[str, Any] | None = None
    # `{at, by, team}` while a seat is **held** by its team's stop (§6 rule 3 *A stopped team's seats are held*,
    # TD-1564): `by` (`person` or `until`) and `at` are `work.seats_held_by`'s, written by the tick's every pass
    # over the seat and cleared once it does not hold. Never `seat_held`, the anchor seat's retired mark. A
    # `create` at a Start writes a fresh record without it. Display and the lapse stamp read it; the fill, the
    # send and the reply line read `work.held_for` itself. The home's (§4.4a).
    stop_held: dict[str, Any] | None = None
    # The tick's mark after its own close for a restart, `{why, closed_at}`: the rule (`wanted`, rule 2's,
    # or `brief`, rule 7's) and the `closed_at` that close wrote. Any close the home runs clears it, and
    # a close it never hears of as an act (a person's at the node) writes a new `closed_at` that no
    # longer matches: what tells the tick's failed restart from a person's Close (§6 rule 2, TD-237,
    # TD-238). The home's, so an older node is sent nothing new.
    closed_for: dict[str, Any] | None = None
    # Rule 9's (§6, TD-241): when the home typed the fixed *your team is finished* line at this
    # record, the team's manager; from then its close waits `WRAPUP_GRACE`. The home's.
    finished_sent_at: str | None = None
    # Rule 2, the wanted restart (§6, TD-103 slice 4): a `restart_wanted` with work left is not
    # restarted. `restart_blocked_sent_at` is when the one fixed send naming what is left was typed,
    # and `restart_blocked` is `{at, dirty, unpushed}` once the git fields still show work
    # `IDLE_NUDGE` later — transient: the restart that runs once the work is pushed clears it.
    # `nudged_at` is rule 4's: when the idle nudge was typed, once per idle stretch. All the home's.
    restart_blocked: dict[str, Any] | None = None
    restart_blocked_sent_at: str | None = None
    nudged_at: str | None = None
    # Rule 5's (§6, TD-190): when the context-bound line was last typed; again after `CONTEXT_AGAIN`
    # while the member is still idle and over. The home's, as `nudged_at` is.
    context_sent_at: str | None = None
    # Rule 7's (§6, TD-217): `{at, sources: [{path, sha}]}`, the files the prompt was made from as
    # they were read at this create — the working tree's at a client's start, as merged at a replay —
    # each with its git blob id. None for a prompt typed whole. The home's.
    brief: dict[str, Any] | None = None
    # Rule 7's mark (§6, TD-217 slice 3): `{at, paths}` once a source of `brief` has read otherwise,
    # as merged, for `BRIEF_SETTLE`; gone at the next create, or when the files read as recorded
    # again. The home's.
    brief_changed: dict[str, Any] | None = None
    # Rule 7's second trigger (§4.9c *Switching*, TD-309 slice 5): `{at, lane, review}` once a person's
    # Apply replaced this record's launch record (`relaunch`), the two as handed (TD-355: what the member
    # runs next, which the record's own fields are not until then); gone at the next create, which
    # writes a launch record of its own. The home's.
    relaunch: dict[str, Any] | None = None
    # A sit-out under way (§4.9c *Switching*, TD-309 slice 5b): `{at}` once a person's Apply sent the
    # wrap-up to a member the team's flow no longer uses; the tick closes it once settled and writes
    # `closed_for: {why: sit_out}`. Gone at the next create. The home's.
    sit_out: dict[str, Any] | None = None
    # A seat of its team (§4.9b), `{trigger, after?}` as the definition gives it — the techlead's
    # `{trigger: asks, tags: true}`, a candidate for its repo's tagging seat (§4.4 *An entry names its
    # team*, TD-730) — written by `ao team start` at create: a seat's ending is its own, so the crash
    # restart never acts on one (§6 rule 1, and rule 3 — the seat policy, TD-103 slice 3 — is what
    # fills one). The home's.
    seat: dict[str, Any] | None = None
    # An extra of its team's line or seat (design §4.9 *Scaling with the work*, td-max, TD-1545): `{line}`, the
    # member line's or the seat's name, set at create and carried by the launch record and every replay as
    # `seat` is; the tick adds `last`, its newest fill or close and why (§6 rule 14). Never replayed by rule 8,
    # never run-only, never counted by the size. The home's.
    scale: dict[str, Any] | None = None
    # What the tick makes of a seat's trigger (§6 rule 3, TD-103 slice 3). `seat_due` is `{at, by}`,
    # set only once the trigger is met — `by` is what met it: `asks` (a question waiting, cleared
    # again if none is by the fill), `prs` (n merged to the seat's repo since this record was
    # created), `every` (that long since it was created) or, on the repo's tagging seat, `tag`
    # (`{at, by: tag, ids}`, the `needs_team` ids no fill covers, TD-730) — and it is what fills the seat; the
    # fill's new record starts without it. `seat_count` is the count toward a `prs:` trigger as last
    # read, `{prs, at}`, so a card can say how far along it is; a `gh` outage leaves the last
    # reading and never reads as zero — or, on a switch-made sweep seat that is not due-able, why:
    # `{swept: off}` (the switch or its repo off) or `{swept: other}` (another seat sweeps the repo,
    # §4.9b *The switch*, TD-1091). Both the home's, computed at the home.
    seat_due: dict[str, Any] | None = None
    seat_count: dict[str, Any] | None = None
    # A manager on call's memory of what it was filled for (§6 rule 3 *A manager on call is a seat
    # of this rule*, TD-259): `[{by, member, at}]`, `member` the address of the member the reading
    # was of and, for `asks`, `ask` the question's id in its place; a tagging seat's `{by: tag, ids, at}`,
    # kept while any of its ids still needs a team (TD-730) — one entry per cause a fill was
    # made for, carried across the fill and dropped when the cause has gone, so a cause still
    # standing fills once. The home's.
    seat_filled: list[dict[str, Any]] = field(default_factory=list)
    # The director's watch (§6 rule 3 `watch`, §4.9b *Woken by the home*, TD-1934): `{at, digest, was}` — the last
    # watch fill's time, the digest of what it watched then (`director_work.watch_digest`) and the one before it,
    # which a fill whose send to the person was refused for its depth puts back. The home's.
    watch_seen: dict[str, Any] | None = None
    # The director's digest (§4.9b *How the person sees the acts*, TD-1936): `{at}`, the last digest the host agent
    # wrote from this seat, so one is written once a day. The home's.
    last_digest: dict[str, Any] | None = None
    # `{at, ref}` on a supervised member, not a seat, still hook-confirmed idle `IDLE_NUDGE` after
    # rule 4's nudge with work open (§6 rule 3, TD-259): *idle · open work*, the one reading the
    # card's slot, a manager on call's `open` trigger and the person-led team's Inbox row draw.
    # `ref` is the first open reference when it was written. The home's; cleared when the stretch
    # ends, the work closes or the member declares.
    idle_open: dict[str, Any] | None = None
    # The seat key (`techlead`, `sweeper`, `prompts`) of a built-in seat's record, which the home writes (§4.9d *How
    # each one runs*, TD-2065). After the cut-over rules 1, 3, 4 and 5 reach only such a record and the director's.
    builtin: str | None = None
    # A session launched on a login (§4.9e *The launch on a login*, TD-2068): `login`, its key (`<tool>:<name>`), and
    # `account`, the account it runs under, are the node's, written by the host the session runs on; `seat_model`, the
    # model family the flow or the built-in set named, and `login_list`, the list it was launched with, are the home's,
    # sent with the launch. None on a profile's launch, and `model` stays the one observed.
    login: str | None = None
    account: str | None = None
    seat_model: str | None = None
    login_list: list[str] | None = None
    # Whether a stage's or an audit's session keeps its permission prompts (§4.9e *A stage's `prompts` rides the record
    # and its launch record*, TD-2973): `ask` or `all`, its flow's word, the home's; None reads as `skip`. Handed to the
    # adapter's launch in the profile's place (§4.3 `launch(permission_prompts=…)`).
    permission_prompts: str | None = None
    # A session's move down its login list (§4.9e *A session moves down the list*, TD-2069): `moving`, `{at, from, to}`
    # while the tick of its host ends the old session and launches the new one under this record, which no other rule
    # acts on, and `login_moves`, one `{at, from, to}` per move made. Both the node's, written by the host it runs on.
    moving: dict[str, Any] | None = None
    login_moves: list[dict[str, Any]] = field(default_factory=list)
    # What the home read of this member's PRs with `scripts/check_cadence.py` (design §6 rule 10,
    # TD-258): one entry per PR, `{pr, at, sha, verdict, failed}` — the head it was read at, the
    # script's verdict and the `rule` of each failed row — with `merged` once the PR is, `told`
    # when the member was told of a fail, `row` while the Inbox row stands, and `read_by` once a
    # reader's reply on the PR's `ask` was seen. The home's: the tick writes it, and Dismiss
    # (`clear_mark`) takes `row` off.
    checks: list[dict[str, Any]] = field(default_factory=list)
    # The entries of `docs/cadence-changes.md` this member has been told of or started with (design
    # §6 rule 12, TD-258): `{at, headings}` — written at the first reading after the create as the
    # headings landed at or before `created`, a later one landed after it joining as its `system`
    # note is sent. A restart's record starts without it. The home's, written by the tick alone.
    conventions_seen: dict[str, Any] | None = None
    # The held PRs of this member that merged without their reader's reply (design §6 rule 11,
    # TD-258): one entry per crossing, `{pr, at, paths}` — the held paths it touched — with `told`
    # once the member was and `dismissed` once the person dismissed its row. Two entries not dismissed
    # are the Inbox row. The home's: the tick writes it, and Dismiss (`clear_mark`) marks it.
    held_missed: list[dict[str, Any]] = field(default_factory=list)
    # Who reads this session's PRs before they merge (design §4.9b *The reader*, TD-093):
    # `{reader, held, bound}` from its role preset's `review:`, written at start. The home stores
    # it and times nothing; the author's own `ao` reads it to decide whether a PR is held.
    review: dict[str, Any] | None = None
    # The other wrap-up (design §4.10 "A pending stop beats mail", TD-052 step 7): when a `send`
    # marked `wrapup` typed the wrap-up prompt — the card's Wrap up, `ao team stop` and a
    # manager's wind-down (§4.9a) — which this package cannot tell from any other send by its
    # text. The doorbell never rings while it is set; the next plain send clears it, since a new
    # instruction is a run carrying on.
    wrapup_at: str | None = None
    # Who sent that wrap-up (design §6 rule 8 *A team that stopped*, TD-781): `person`, or the session's id,
    # read from the caller as `closer` is; set and cleared with `wrapup_at`. A record that leaves on its own
    # after the person's Wind down names nobody at its end, and this is what says the person stopped it.
    wrapup_by: str | None = None
    # A Wind down's mark (design §4.9a *A wind-down closes its members*, TD-1898): `{at, by, waits}`, stamped by a
    # `send(wrapup=True, wind_down=True)` once its prompt is submitted — `by` read from the caller as `wrapup_by`
    # is, `waits` true while the wrap-up's turn is still to run. A person's send moves `at` and sets `waits` (and,
    # on a member's mark, `by` to `person`); a controller's plain send clears it; mail never touches it. It holds
    # the record off every pass that holds a wrapped-up record off (`winding`), as `wrapup_at` does.
    wind_down: dict[str, Any] | None = None
    # A doorbell that failed to submit twice (design §4.10): `{at, error}`, so the sender and the
    # page can see that the ring did not land; cleared by the next ring that does.
    doorbell_failed: dict[str, str] | None = None
    # The seat's tool version its launch read (design §4.3 *An upgraded seat tool asks for the smoke*, TD-1650): the
    # adapter's `tool_version` at a create carrying `seat`, on the host it runs on; None where nothing was read
    tool_version: str | None = None
    # The asks and steers this session sent the person (§4.9c *What a run records, for comparing flows*, TD-2158):
    # counted by the home's message handler as each lands, a stage row's `run.asks`; the home's field
    person_asks: int = 0
    # The bell stopped (design §4.10 *A ring is answered by a read, or the bell stops*, TD-347):
    # `{at, rings}` written by the doorbell's weigh once `mail.DOORBELL_HELD` doorbell wakes stand later than the
    # record's `last_read_at` and `wake_refilled_at` (TD-2592). The doorbell stays silent for it until it reads
    # (`inbox`) or a person acts toward it.
    doorbell_held: dict[str, Any] | None = None
    # The host this record's tmux session runs on (design §4.4a, TD-057 step 1). Ids naming a
    # session on this same host are stored bare; only another host's are stored `id@host`
    # (`naming.qualify`). The host agent fills it at create and backfills it on load.
    host: str = ""
    # The kind of work a launch of the home's made this session for (design §4.10 *A build stage's look is read by a
    # job*, TD-2562): a flow stage's `does` (`build`, `design`, `review`), `job` for a job's own session, `audit` for an
    # audit's run; "" for every other session. Set once at the create, an identity field, so a node's report carries
    # it to the home's copy; the launch record keeps it, so a login move or a Restart keeps the kind.
    stage: str = ""
    # Mail (design §4.10, TD-052 step 1). `inbox` lives on the *recipient*, on the same rule as
    # `controllers`: persisted with the record, dies when it is forgotten, moves with a resume.
    # `outbox` is the sender's own copy of what it sent, so "the sender's entry" — the one that
    # carries `copies_failed`, the expired mark, *addressee exited* — is a real entry and not a
    # scan of other records' inboxes. `threads` is the exchange tally per thread root (and per
    # pair, keyed `pair:<other>`), a field so pruning cannot reset the deadlock bound. `sends` is
    # what was typed into this pane and by whom. All home-owned (§4.4a).
    inbox: list[MailEntry] = field(default_factory=list)
    outbox: list[MailEntry] = field(default_factory=list)
    threads: dict[str, Tally] = field(default_factory=dict)
    sends: list[SendEntry] = field(default_factory=list)
    # Set on the closed record a resume left behind: the id continuing its conversation. Mail
    # addressed to this record is forwarded there; an act on it is refused as on any closed record.
    superseded_by: str | None = None
    # The wake decision (design §4.10, TD-052 step 3). `mail_decided` is the one watermark per
    # session — `{id, at}` of the newest inbox entry any wake has covered; a decision not to wake
    # leaves it where it was. `wakes` is every decision that woke the session, bounded
    # (`mail.WAKES_KEEP`): `{at, cause: "mail" | "member", charged, covered, via}` — the record step 5
    # measures, a charged mail wake apart from a free one that rode a member's change; `via` is
    # `wait` or `doorbell` (step 7), which is how the wake reached the session.
    # `wake_refilled_at` is the last person's act toward the session: charged wakes before it no
    # longer count against the budget.
    mail_decided: dict[str, str] | None = None
    # The newest read of this record's mail (design §4.10 *What survives a restart and a dropped link*, TD-2592):
    # written by every read that stamps `read_at`, never pruned, moved with the mail as `mail_decided` is; the
    # doorbell's run is the doorbell wakes later than it. Null until a first read; a stored file with no such key
    # (written before this build) is seeded once at load with the load's time (`SessionStore`).
    last_read_at: str | None = None
    wakes: list[dict[str, Any]] = field(default_factory=list)
    wake_refilled_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """The whole record, as the store writes it."""
        d = asdict(self)
        d.pop("rev")
        d["pending"] = self.pending.to_dict() if self.pending else None
        d["pendings"] = [p.to_dict() for p in self.pendings]
        d["inbox"] = [e.to_dict() for e in self.inbox]
        d["outbox"] = [e.to_dict() for e in self.outbox]
        d["threads"] = {k: t.to_dict() for k, t in self.threads.items()}
        d["sends"] = [e.to_dict() for e in self.sends]
        return d

    def view(self, *, bookkeeping: bool = False) -> dict[str, Any]:
        """The record as `list`, `get` and the `subscribe` deltas hand it out: message bodies never
        ride the push that reaches the Sessions page on every change (design §4.10 "A bounded body") —
        those carry counts, and a body is fetched by `inbox`. `sends` (what `ao status` prints)
        stays. `threads` and `wakes` are the host agent's bookkeeping — their one visible part,
        `bound_hit`, is in `mail` — and ride only a `get` of one record (`bookkeeping=True`): they
        left `list`, the stream and `wait` when a `list` of six records outgrew what a client could
        read (TD-066)."""
        d = self.to_dict()
        d.pop("inbox")
        d.pop("outbox")
        d.pop("first_prompt")  # the brief's text, as a body is: the record's file has it until it is sent
        d["prompts"] = [prompt_view(x) for x in self.prompts]
        if not bookkeeping:
            d.pop("threads")
            d.pop("wakes")
        d["unread"] = self.unread()
        d["asks_waiting"] = self.asks_waiting()
        d["prs_waiting"] = self.prs_waiting()
        d["mail"] = self.mail_marks()
        # design §4.5a *Focus side panel: Sent* (TD-1409): the outbox as counts, never bodies — what
        # the session sent that the outbox keeps, and its questions still waiting for their answer
        d["sent"] = len(self.outbox)
        d["sent_open"] = self.sent_open()
        if self.builtin == SORTER_MARK:
            self._unsaid(d)
        return d

    def _unsaid(self, d: dict[str, Any]) -> None:
        """The sorter's view holds no word of what it reads (design §4.9f *No view of its record holds a word of it*):
        nothing read from its screen or its transcript, nor typed to it, which holds every note and every repo's open
        titles. It goes from the view and not the record, whose `tail` the screen rules read."""
        d["tail"], d["prompts"], d["links"], d["title"] = [], [], [], None
        d.pop("first_said", None)
        d["sends"] = [{**x, "text": SORTER_SENT} for x in d["sends"]]
        d["start_context"] = d["start_parts"] = None
        if d.get("first_prompt_error"):
            d["first_prompt_error"] = "the sorter's composer did not take its prompt"

        def plain(p: dict[str, Any] | None) -> dict[str, Any] | None:
            if not p:
                return p
            if p.get("kind") == "limit":
                text = "the sorter is at its limit"
                text += f", until {self.limited_reset}" if self.limited_reset else ""
            else:
                text = "the sorter is waiting on an answer in its terminal"
            return {**p, "text": text, "subagent_name": None}

        d["pending"] = plain(d.get("pending"))
        d["pendings"] = [plain(p) for p in d.get("pendings") or []]
        if isinstance(d.get("kept"), dict):
            d["kept"] = {**d["kept"], "pending": plain(d["kept"].get("pending"))}

    def sent_open(self) -> int:
        """The `ask`s and `steer`s this session sent that are still open — the Sent card's *m waiting*."""
        return sum(1 for e in self.outbox if e.kind in ("ask", "steer") and e.open)

    def unread(self) -> int:
        return sum(1 for e in self.inbox if not e.read_at)

    def asks_waiting(self, *, home: str | None = None, handed_only: bool = False) -> int:
        """Design §4.9b (TD-075 step 4): the open `ask`s and `steer`s **addressed** to this record —
        a copy is not addressed to it — as a number and never their text, since nobody reads
        another session's inbox. What a manager reads to fill an empty techlead seat; computed
        here like `unread`, so every reader sees the same count. An entry the record passed up
        (§4.9b) is left out: it waits on the person, and a seat filled for it would have nothing
        to answer. **An answer waiting** counts too (§4.9b, TD-1051): the unread `reply` that closed a
        question the record itself sent, or the `system` note of that question's lapse, *Go with it* or
        decline, once per question — so a seat that closed with a question of its own out is filled
        when the answer lands, and its first `ao inbox` ends the count.

        An address is compared whole, host included (§4.4a): names are unique per host, not per
        org, so `tl@laptop` is not this record's address merely because its id is `tl`. A bare
        address names a session on the host whose store holds the entry — `home` when the reader
        says which, else the record's own host, which is the same thing for a record of this host.
        `handed_only` counts the handed entries among them alone: the nudge names those apart, since
        one already read wants its outcome, not another `ao inbox` (TD-218 slice 3)."""
        return len(self._asks(home, handed_only))

    def asks_ids(self, *, home: str | None = None) -> list[str]:
        """The ids `asks_waiting` counts, in the inbox's order: what a manager on call's `asks`
        trigger keys a fill on (§6 rule 3, TD-259), so a question it left standing fills it once."""
        return self._asks(home, False)

    def _asks(self, home: str | None, handed_only: bool) -> list[str]:
        storing = home or self.host
        mine = (self.id, self.host or storing)

        def where(address: str) -> tuple[str, str]:
            sid, host = naming.split_address(address)
            return sid, host or storing

        # a handed entry (§4.10 *An entry handed to a seat*, TD-218) counts while it owes its
        # outcome, read or not — so a seat that exited with it half done is filled again — and not
        # while a question of the record's own to the person on its thread is open: the seat waits
        # on the person then, and the person's answer closes that question and counts it again
        asking = {e.root for e in self.outbox if e.open and e.kind in ("ask", "steer") and PERSON in e.to}
        found = [
            e.id
            for e in self.inbox
            if (
                (e.owes and e.id not in asking)
                if e.handed_entry
                else (e.open and e.kind in ("ask", "steer") and (not e.passed_up or where(e.passed_to or "") == mine))
            )  # passed up: the holder's to answer now — the director's, else the person's (§4.9b, TD-661)
            and any(where(x) == mine for x in e.to)
            and (not handed_only or e.handed_entry)
        ]
        if handed_only or not self.seat:
            return found  # an answer waits in a seat's mailbox alone: a session that is not one reads its own
        # an answer waiting (§4.9b, TD-1051): the unread reply that closed a question the record sent,
        # or the `system` note of its lapse, *Go with it* or decline — counted by the question's id, once
        # per question, and never on a handed entry's thread: the entry counts while it owes, and once
        # its outcome is reported the seat has acted on the answer
        sent = {e.id: e for e in self.outbox if e.kind in ("ask", "steer") and where(e.from_) == mine}
        owing = {e.id for e in self.inbox if e.handed_entry}
        for e in self.inbox:
            q = sent.get(e.reply_to or "")
            if e.read_at or q is None or q.id in found or q.root in owing:
                continue
            if (e.kind == "reply" and q.closed_reason == "replied" and q.closed_by == e.id) or (
                e.kind == "note" and e.from_ == SYSTEM and q.closed_reason in NOTE_ENDS
            ):
                found.append(q.id)
        return found

    def prs_waiting(self, *, home: str | None = None) -> dict[str, Any] | None:
        """Design §4.9b *The reader* (TD-093): of `asks_waiting`, the `ask`s that carry a `pr` —
        `{n, oldest, asks}`, a number, the oldest one's time and `asks: [{from, pr}]`, each one's
        sender and PR in the order they came (TD-333), never their text. None when there are none,
        so a header draws nothing."""
        storing = home or self.host
        mine = (self.id, self.host or storing)

        def where(address: str) -> tuple[str, str]:
            sid, host = naming.split_address(address)
            return sid, host or storing

        held = [
            e
            for e in self.inbox
            if e.open
            and e.kind == "ask"
            and e.pr is not None
            and not e.passed_up
            and any(where(x) == mine for x in e.to)
        ]
        if not held:
            return None
        asks = [{"from": e.from_, "pr": e.pr} for e in sorted(held, key=lambda e: e.at)]
        return {"n": len(held), "oldest": min(e.at for e in held), "asks": asks}

    def mail_marks(self) -> dict[str, Any]:
        """What a card and an `ao` reply say about this session's mail without a body: open `ask`s
        it holds, its own `ask`s that expired or whose addressee exited, and copies that failed."""
        return {
            "open_asks": [e.id for e in self.inbox if e.open],
            "expired": [e.id for e in self.outbox if e.expired_at],
            "addressee_exited": [e.id for e in self.outbox if e.pending and e.open],
            "copies_failed": [e.id for e in self.outbox if e.copies_failed],
            "owed": self.owed(),
            "bound_hit": [k for k, t in self.threads.items() if t.bound_hit],
            "wake_budget_spent": self.wake_budget_spent(),
        }

    def owed(self) -> list[str]:
        """Everything this session owes the person an outcome on (design §4.10 *Outcomes*): the
        questions it asked and the person answered — its own copies in the **outbox**, in the
        order they were sent — and, since TD-077 b, the work the person **handed** it, which
        lives in its **inbox**. One number, because `ao progress none`, `ao progress restart`,
        `mail.owed` and *Ready to close* all read this and none of them cares which direction the
        work came from."""
        # the inbox half is handed work alone: a question passed up owes on the **asker's** outbox
        # copy, never on the copy the passer holds (§4.9b)
        return [e.id for e in self.outbox if e.owes_for(session_inbox=False)] + [
            e.id for e in self.inbox if e.owes_for(session_inbox=True)
        ]

    def wake_budget_spent(self) -> bool:
        """Exhaustion is visible (design §4.10): on the record, and so on the card and every `ao`
        reply. The rule and its placeholder numbers live in `mail`, beside the other bounds."""
        from sessionorc import mail  # mail imports this module; the bound is read at call time

        return mail.wake_budget_spent(self, datetime.now(UTC))

    def holds(self, msg_id: str) -> list[MailEntry]:
        """Every copy of a message this record holds: at most one in the inbox, one in the outbox."""
        return [e for e in (*self.inbox, *self.outbox) if e.id == msg_id]

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Session:
        d = dict(d)
        pending = d.pop("pending", None)
        pendings = d.pop("pendings", None) or []
        progress = d.pop("progress", None) or []
        findings = d.pop("findings", None) or []
        inbox = d.pop("inbox", None) or []
        outbox = d.pop("outbox", None) or []
        threads = d.pop("threads", None) or {}
        sends = d.pop("sends", None) or []
        known = {f for f in cls.__dataclass_fields__}
        obj = cls(**{k: v for k, v in d.items() if k in known})
        obj.pending = Pending.from_dict(pending) if pending else None
        obj.pendings = [Pending.from_dict(p) for p in pendings]
        obj.progress = [ProgressEntry.from_dict(p) for p in progress]
        obj.findings = [FindingEntry.from_dict(f) for f in findings]
        obj.inbox = [MailEntry.from_dict(e) for e in inbox]
        obj.outbox = [MailEntry.from_dict(e) for e in outbox]
        obj.threads = {k: Tally.from_dict(t) for k, t in threads.items()}
        obj.sends = [SendEntry.from_dict(e) for e in sends]
        return obj

    # Transition counter, in memory only (dropped by `to_dict`, so 0 on load): `since` is whole
    # seconds, so a turn that starts and ends inside one second would look unchanged to a waiter.
    rev: int = field(default=0, compare=False, repr=False)

    @property
    def told(self) -> bool:
        """The state is the tool's own word — a hook's or its title's — not a parse of the screen (§4.2)."""
        return self.confidence in TOLD

    def set_state(
        self, state: State, *, confidence: Confidence, pending: Pending | None = None, since: str | None = None
    ) -> None:
        """`since`: the time to read the state from instead of now, where it is one taken back — a
        `kept` state restored once the last open prompt ends (§4.2, TD-950) — and so not new."""
        if state != self.state or (since is not None and since != self.since):
            self.since = since or now_iso()
            self.rev += 1
            if state == "idle":  # a turn ended (§4.2 *Unseen*); `max`, so an older `since` taken back leaves it
                self.turn_at = max(filter(None, (self.turn_at, self.since)))
        self.state = state
        self.confidence = confidence
        self.pending = pending
        if state != "limited":
            self.limited_reset = None  # the spell is over: the next one reads its own reset (§4.3, TD-1474)
        if state not in DEAD:
            self.ended = None  # a run that came back has not ended
        else:
            self.subagents, self.subagent_at = 0, None  # no subagent outlives its process (§4.2, TD-734)
            self.subagent_ids = []
            self.shells, self.shells_at = [], None  # nor a shell task (§4.2 *A background shell task*, TD-766)
            self.pendings, self.kept = [], None  # nor a prompt, nor the state beneath one (TD-950)

    def _prefixes(self) -> tuple[str, ...]:
        """The prefixes of this record's repo (`entryid.prefixes_of`): a main checkout's record has no `repo`."""
        return entryid.prefixes_of(self.repo or self.dir)

    def _is_ref(self, a: str, b: str) -> bool:
        """Two references of this record one entry (`entryid.same`, by its repo's prefixes)."""
        return entryid.same(a, b, self._prefixes())

    def report_progress(self, entry: ProgressEntry) -> bool:
        """Upsert a `progress` entry by reference, in place so the lane order the session declared
        survives. Returns False when §9 invariant 10 refuses the write: what the session declared is
        never overwritten by what the agent derived or scraped."""
        return _upsert(self.progress, entry, self._prefixes())

    def note_review(self, entry: ProgressEntry) -> bool:
        """The tick's derived `entry`, where it is refused over a declared claim on its reference,
        leaves its PR beside the claim as `review_pr` (§4.8, TD-150). True when that changed. Only
        the tick calls it: an RPC's refused entry is refused, and says so (`refused`)."""
        old = next((e for e in self.progress if entryid.same(e.ref, entry.ref, self._prefixes())), None)
        return old is not None and _note_review(old, entry)

    def report_finding(self, entry: FindingEntry) -> bool:
        """Upsert a `findings` entry by reference; same invariant-10 rule as `report_progress`."""
        return _upsert(self.findings, entry, self._prefixes())

    def retire_branch_claims(self, refs: Iterable[str]) -> bool:
        """Drop the derived, PR-less `claimed` entries named in `refs`. Returns True if any went.

        Nothing else in the system could ever remove one: the `pending` re-check works by PR number,
        the upsert has no delete branch, and invariant 10 means a derived entry is replaced only
        when the session *declares* the same reference. So a `tdNNN-*` branch created and abandoned
        before its PR existed — what a grinder does the moment it finds a neighbour already holds
        that TD — left a `claimed` entry forever, and the idle-with-open-work send (§4.8, §6) fires
        on exactly that (TD-045). Who is retireable is decided by `sessionorc.reports.derive`, which
        is the half that can see whether the branch ever grew a PR.

        Narrow on purpose: a `done` entry is a fact about the past and stays, an entry carrying a PR
        number stays because the by-number re-check is still watching it, and a *declared* entry is
        the session's own word and is never touched (§9 invariant 10)."""
        wanted = set(refs)
        if not wanted:
            return False
        before = len(self.progress)
        self.progress = [
            e
            for e in self.progress
            if not (e.source != "declared" and e.status == "claimed" and not e.pr and e.ref in wanted)
        ]
        return len(self.progress) != before


def _upsert(entries: list[Any], entry: Any, prefixes: Sequence[str]) -> bool:
    for i, old in enumerate(entries):
        if not entryid.same(old.ref, entry.ref, prefixes):  # one record, one repo: an entry is its number
            continue
        if old.source == "declared" and entry.source != "declared":
            return False
        if isinstance(old, ProgressEntry) and old.source == "declared" and entry.status == "claimed" and not entry.pr:
            entry.review_pr = old.review_pr  # a re-claim keeps what the tick last saw; done or dropped holds none
        if isinstance(old, ProgressEntry) and old.source == entry.source == "declared" and not entry.slices:
            entry.slices = old.slices  # a re-claim, or the last slice's plain `done`, keeps them (TD-325)
        entries[i] = entry
        return True
    entries.append(entry)
    return True


# A derived entry's `why` when its PR was closed without merging (`sessionorc.reports`): no review is
# held by a closed PR, so `review_pr` clears on it as it does on a merge (TD-150).
PR_CLOSED = "PR closed unmerged"


def _note_review(old: ProgressEntry, derived: ProgressEntry) -> bool:
    """A derived progress entry on a *declared* claim's reference is refused (§9 invariant 10) —
    all but its PR, which is kept beside the claim as `review_pr` while it is open and cleared once
    it merged (TD-150), and once merged held as one of the claim's `slices`, `source: derived`,
    unless the claim holds it already (§4.9a *A slice is work done*, TD-325); a PR closed unmerged
    writes no slice. True only when that changed, so the record is saved only then."""
    if old.source != "declared" or old.status != "claimed" or derived.source == "declared":
        return False
    # the claim's own `--pr` merged is a slice too, while the claim is held: the merge is work done,
    # and a plain `done --pr` after it keeps the slice, read as one pair (techlead, #1055)
    merged = derived.status == "done" and bool(derived.pr) and derived.why != PR_CLOSED
    sliced = merged and old.add_slice(int(derived.pr or 0), "derived")
    want = derived.pr if derived.status == "claimed" and derived.pr and derived.why != PR_CLOSED else None
    if want == old.review_pr:
        return sliced
    old.review_pr = want
    return True


# -- the replica's merge, in both directions (design §4.4a, TD-057 step 2) --------------------------


class NotTheSameSession(ValueError):
    """A copy that disagrees with the record on an identity field describes another session."""


# Home-owned, and yet written on a node while it is offline: a person's `send` or `keys` there is
# recorded in `sends` and refills the wake budget, and their look sets `seen_at` (review of PR
# #198). An overlay would erase them on reconnect and say nothing. Each only ever grows — an
# append-only list keyed by id, and two timestamps that only move forward — so both directions
# **merge** these three instead: nothing a merge of monotonic fields can resurrect or lose.
GROWS = frozenset({"sends", "seen_at", "wake_refilled_at"})
SENDS_KEPT = 20  # the bound `sessionorc.mail.SENDS_KEEP` holds the list to; models cannot import mail


# What makes two copies the same session. The rest of `IDENTITY` is set or changed on the session's
# own host after it exists — `adapter_id` (and its `transcript`) by the first hook, `name` by a rename,
# `profile`, `repo`, `worktree`, `created` — so it travels with the node's report and is never grounds for refusing one
# (review of PR #202: a record reported before its first hook would have frozen at the home).
SAME_SESSION = frozenset({"id", "host", "kind", "adapter", "dir"})


def _overlay(record: Session, copy: Mapping[str, Any], owned: frozenset[str]) -> Session:
    for f in sorted(SAME_SESSION):
        if f in copy and copy[f] != getattr(record, f):
            raise NotTheSameSession(f"{record.id}: `{f}` is {getattr(record, f)!r} here and {copy[f]!r} in the copy")
    taken = (owned | GROWS) & copy.keys()
    parsed = Session.from_dict({**record.to_dict(), **{k: copy[k] for k in taken}})
    for f in taken - GROWS:
        setattr(record, f, getattr(parsed, f))
    if "sends" in taken:
        by_id = {e.id: e for e in (*parsed.sends, *record.sends)}  # on one id the record's own entry stands
        record.sends = sorted(by_id.values(), key=lambda e: (e.at, e.id))[-SENDS_KEPT:]
    for f in ("seen_at", "wake_refilled_at"):
        if f in taken:
            setattr(record, f, max(filter(None, (getattr(record, f), getattr(parsed, f))), default=None))
    return record


def apply_home(record: Session, home_copy: Mapping[str, Any]) -> Session:
    """A node's replica takes the home's copy: exactly the home-owned fields are overlaid — the
    graph and intent — and nothing the node observes is touched. Merges go by owner, never by last
    write (§4.4a): the link was down, the node wrapped a worker up and it exited, and meanwhile a
    person at the home extended its `run_until`; the node's `exited` stands, and so does the new
    `run_until`. `home_copy` is a record as `to_dict()` writes it; fields it omits are left alone.
    The three fields in `GROWS` are merged, in this direction and the other."""
    return _overlay(record, home_copy, HOME_OWNED)


def apply_node(record: Session, report: Mapping[str, Any]) -> Session:
    """The home's record takes a node's report: exactly the node-owned fields — what the node
    observes and enforces on its host, and the identity fields that are set there after the session
    exists. The mirror of `apply_home`."""
    return _overlay(record, report, NODE_OWNED | (IDENTITY - SAME_SESSION))
