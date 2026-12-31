"""Home and node (design §4.4a, TD-057 step 2). One host agent holds the org's session graph — the
**home** — and every other one is a **node** that keeps what must touch its own machine and dials
home. An agent whose `hosts.yml` names no `home:`, or names itself, is the home, which is phase 1
exactly: nothing in this module runs for it.

What is here is the one decision a node makes alone: what it answers while it cannot reach its
home. Until step 3 built the link that was always, and this table was a node's whole behaviour;
since step 5 what it refuses is forwarded to the home while the link is up, and refused, naming the
home, while it is down. It is a pure function, read before the gate, so it can be tested without
an agent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sessionorc.mail import as_person, self_decide_refusal

# The home's, written at the home: a node's replica is overridden by the home's copy on reconnect,
# so an edit made here would be lost, and said to have worked. **`suspend` is here for exactly
# that reason** (§4.8a, TD-077 a2, review of PR #301): served at the node it would kill the
# session and mark the node's replica, and the home's next copy would wipe the mark — leaving a
# session stopped, unmarked, and free for any session to start again under its name.
# **`identity_log`** likewise (review of PR #318): the message it sends is mail *from the person*,
# its `handed` debt and its trail entry are the home's, and the graph it reads a controller from
# is the home's — served at a node, all four would be written to the node's own store.
# **`promote`** (§6 *Promote*, TD-132): the run starts in the home's checkout
# and its intent file is the home's, so a press at a node goes to the home or nowhere.
# **`entry_add`** (§4.10 *An entry handed to a seat*, TD-218): mail from the person with a debt, as
# `identity_log`'s — the home's mailbox, the home's mark.
# **`board_reply_hand`** (§4.5a *Inbox board row → Reply*, TD-142 slice 2): a board reply's mail half, a
# `handed` note from the person to each lease holder, as `entry_add`'s. `board_reply` itself is served
# where the repos registry holds the repo and hands this half on (review of PR #1019).
# **`ledger_decide`** (§4.5a *Inbox row: ledger entry*, TD-565): the entry is read from the home's repo
# facts, which a node holds none of, and the line lands on the board of a checkout the home's registry names.
# **`ledger_lift_reply`** (§4.4 *The outcome's lift and reply*, TD-1879): a `blocked` outcome's lift and reply, the
# lift on a checkout the home's registry names and the reply in the home's mailbox, forwarded as `ledger_decide`.
# **`set_settings`** (§4.4a *Settings, replicated*, TD-147): `settings.yml` is the home's, and a node
# holds the replica the home last sent, which the next frame overwrites. **`set_reach`** (§4.7 `ao connect`,
# TD-648) writes the same file's `reach:` key, and the route is the home's.
# **`clear_work`** (§6 rule 8, TD-227): Dismiss writes the members' `lane_seen` and the home's own
# `host` record, where `work_waiting` lives; at a node both would be the replica's. **`work_start`**
# (§6 rule 8, TD-466): Start on a running team's row replays its finished members from the home's
# launch records and writes the same `host` record.
# **`commit_defs`** (§4.9 *What is left at the home has a history*, TD-229): the tracked files and
# their work tree are the home's; a node's `settings.yml` is a replica nobody commits.
# **`restart`** (§6 rule 2 *A person's restart*, TD-250): the launch record it replays and the marks it
# clears are the home's; a node's member is closed and created from the home, over the link.
# **`clear_mark`** (§4.5a, §6 rules 10 and 11, TD-258): Dismiss on the two rows writes `checks` and
# `held_missed`, which the home owns on every record, a node's member's too.
# **`relaunch`** (§4.9c *Switching*, TD-309 slice 5): the launch record it replaces and the mark it writes
# are the home's, a node member's too.
# **`notify_test`** (§4.10 *Told on Telegram*, TD-319): only the home sends, so a node's Send a test is
# sent from the home.
# **`ci_rerun`** (§4.5a *Inbox row: CI not starting*, TD-687): the spells and readings it names are the home's,
# and the spell it writes is on the home's `host` record.
# **`prefs_propose`**, **`prefs_accept`**, **`prefs_discard`**, **`prefs_groom`**, **`prefs_interview`** (§4.9b
# *Grown and groomed*, TD-663): the proposal and the groom state are the home's files, Accept commits in the home's
# reading of the person's layer clone, and the interview runs on the home's machine, in the person's home directory.
# **`keep`** (§4.9 *A team's size*, TD-1164): clears `run_only`, which the home owns, on the record and in
# the launch record the home holds.
# **`killed_dismiss`** (§4.5a *Inbox row: sessions killed*, TD-2820): `killed.json` is the home's.
# **`notice_offer`** / **`notice_dismiss`** (§4.4b, TD-3599): the records the notices are read from are the home's.
# **`pr_hand`** (§4.5a *Inbox row: another login's PR*, TD-3151): the readings and the attention store are the home's.
HOME_EDITS = frozenset(
    {
        "killed_dismiss",
        "notice_offer",
        "notice_dismiss",
        "pr_hand",
        "set_controllers",
        "set_grants",
        "set_stop",
        "set_start",
        "set_mode",
        "keep",
        "suspend",
        "identity_log",
        "promote",
        "set_settings",
        "set_reach",
        "entry_add",
        "entry_back",
        "intake_add",
        "intake_act",
        "intake_approve",
        "entry_approved",
        "board_reply_hand",
        "ledger_decide",
        "ledger_lift_reply",
        "clear_work",
        "work_start",
        "clear_mark",
        "commit_defs",
        "restart",
        "relaunch",
        "notify_test",
        "ci_rerun",
        "witness_press",
        "brief_save",
        "flow_save",
        "team_set",
        "team_new",
        "team_delete",
        "team_switch",
        "team_mark",
        "repo_homes_act",
        "builtins_new",
        "builtins_delete",
        "builtins_set",
        "repo_builtins",
        "repo_about",
        "prefs_propose",
        "prefs_accept",
        "prefs_discard",
        "prefs_groom",
        "prefs_interview",
    }
)
# The mailbox lives at the home (§4.4a: mail goes to one place). Reading it is refused with the
# writes: an empty inbox would say *no mail*, and the truth is *not known from here*.
# The person's own bookkeeping on that mailbox travels with it (§4.10, TD-069): the org's person
# inbox is the home's file, and a node that cannot reach it cannot pause anyone's clock.
MAILBOX = frozenset(
    {
        "msg",
        "pass_up",
        "msg_withdraw",
        "inbox",
        "inbox_ack",
        "thread",
        "pr_reads",
        "inbox_delete",
        "inbox_snooze",
        "inbox_hand",
        "inbox_pause",
        "inbox_resume",
        "inbox_go_with_it",
        "inbox_not_clear",
        "inbox_old",
    }
)
# Reports are home-owned, and a claim is a lease checked against every sibling (TD-056). `doing` is
# the third channel (§4.8, TD-074) and is home-owned like the other two, so it travels the same way:
# refused while the link is down, forwarded to the home while it is up.
REPORTS = frozenset({"progress", "finding", "doing"})
# The readings the home takes (§4.4 *Repo facts*, TD-176): a node holds none of them, so while the
# link is down a read of one is refused rather than answered with nothing — an empty answer would
# say *no PRs*, and the truth is *not known from here*.
# `queue`: the Queue's reading (§4.4, TD-769); `shape`: the teams' shape (§4.4 *Team shape*, TD-834); `seats`: the
# seat ledger's (§4.4 *Spend per seat*, TD-830)
# `pr_wait`: `ao pr wait`, a block on the PRs' reading (§4.7, TD-940)
# `pr_show`: `ao pr show`, one PR from the forge with its row's ready fields from the reading (§4.7, TD-1936)
# `briefs`: the person's own, the home's files (§4.9c *Where a brief lives*, TD-2055)
# `stage_show`: an entry's stage record, which the home alone writes (§4.9c, TD-2050)
# `flows`, `flow_check`: the Flows page's reads of the org's flows, the home's files (§4.9c, TD-2054)
# `team_show`: what the team page shows, from the home's settings and stage records (§4.9d, TD-2060)
# `repo_size`: the Repo page's size line, from the audits' records on the state branch (§4.5 screen 11, TD-3676)
# `builtins_show`: the Built-in seats page, from the home's settings, logins and repos (§4.9d, TD-2066)
# `intake`: what the person added and has not yet filed, the home's files (§4.9f *The intake*, TD-3635)
HOME_READS = frozenset(
    {
        "repos",
        "doing_log",
        "queue",
        "shape",
        "seats",
        "pr_wait",
        "pr_show",
        "briefs",
        "stage_show",
        "flows",
        "flow_check",
        "team_show",
        "builtins_show",
        "repo_size",
        "intake",
    }
)
# The calls that mean to block (§4.10, §4.7 *ao pr wait*): each holds a connection of its own, which
# a closed client cancels (`_serve_wait`), and a node forwards it with no bound but its own
BLOCKING = frozenset({"wait", "pr_wait"})
# The ledger ids the home gives (§4.4 *A ledger entry's id is handed out by the home*, TD-696): `ids.json` is the
# home's alone, so `td_next`, and `td_take` that reads its record again (TD-1484), are forwarded while the link is up
# and refused offline — a person's call too, checked
# before the person-is-served return, or a node would give its own ids and the counter would split per host. It is
# in neither `HOME_EDITS` (whose `PERSON_NODE_BOUND` would refuse a person's call from a node) nor `identity.READS`.
IDS = frozenset({"td_next", "td_take"})
# A stage's end (§4.9c, TD-2050): the stage record has one writer, so it is forwarded while the link is up and refused
# offline, since no stage ends without the home. Its own set, as `IDS` is: `HOME_EDITS` feeds `PERSON_NODE_BOUND`.
STAGES = frozenset({"stage_end"})
# The director's merge (§4.9b *Acting by delegation*, TD-1936): the host agent runs it in the home's checkout's tree
# and writes the act record in the home's mailbox, so it is forwarded while the link is up and refused offline.
MERGES = frozenset({"pr_merge"})
# The director's delegated answer (§4.9b *Acting by delegation*, *`decide`*, TD-3131): the host agent writes it in its
# own tree, as every board write-back, and its act record in the home's mailbox, so it is forwarded while the link is up
# and refused offline.
DECIDES = frozenset({"board_decide", "entry_decide"})
# The rank's intents (§4.4 *A move lands*, TD-769): `ranks.json` is the home's, and a move is a person's or an
# interactive session's wherever it sits, so `rank_move` is forwarded while the link is up and refused offline.
RANKS = frozenset({"rank_move"})
# What a session may do to itself offline, and a person to any session on this host: the node is
# the single tmux writer for its host, whether or not home can be reached.
NODE_ACTS = frozenset({"send", "keys", "kill", "close", "remove", "create", "seen", "decide", "hook", "mark_wind_down"})
# What a person's request forwarded from a node may do only to that node's records (design §4.4a:
# "a person's request arriving over a link (no caller) may act only on that node's records"):
# every act and every home-owned edit, a create for another host, and a delete from an inbox — and
# the two reads a node does not serve itself: an `inbox` with an `id` (mail bodies of a home lead
# would otherwise be readable from any laptop, where its `get` is not) and a `wait`, which is
# scoped to the node's host. A person may still message anyone. Checked at the home, in `_forwarded`.
# `NODE_ACTS` is in the set as a second line only: a person's act on a pane never leaves the node.
# `identity_ack` is in the set too: a person at a node may no more clear a home record's alarms than
# delete its mail (§4.8a, §4.4a). Neither it nor `seen` can reach this check any more: both are
# outside `FORWARDED` (TD-2581), so the home refuses them over a link before the bound is read, and
# the node refuses a home record itself (it is *no session here*, as a `kill` of one is).
PERSON_NODE_BOUND = (HOME_EDITS | NODE_ACTS | frozenset({"inbox", "inbox_delete", "identity_ack"})) - frozenset(
    {"hook"}
)
# Never served to a call forwarded from a node, whoever makes it (step 4b.3): a checkout's files on
# any host are read by a caller at the home, for a team start there — `_forwarded` refuses it. The
# New session form's two reads join it (TD-293): they name another host's sessions and worktrees,
# and a person at a node starts nothing on a third host; and Add entry's branch test (TD-1064).
# `witness_press` (§4.4 *The home keeps a log of what it witnesses*, TD-1386) joins it: a press is witnessed at
# the home alone, and the call names no `id` for `PERSON_NODE_BOUND` to bound. `seat_moved` (§4.9d *How each one
# runs*, TD-2065): the home's stage pass marks a built-in seat's old record superseded and moves its mail, which the
# home holds for every host. `team_node_cannot` (§4.9d *A team on a node*, TD-2068): the home's stage pass marks a team
# on a node *cannot run* on the home's host record, and `builtins_node_cannot` a built-in set's seat on a node.
# `stage_nudge` (§4.9c act 4 *Nudged before it is replaced*, TD-3459): the home's stage pass alone asks it, and routes
# it to a node as an act of its own; a node never forwards one. `term_open` (§4.6, TD-4447): a terminal is opened from
# the home outward, never by a node, so a node gains no way into another host's sessions.
HOME_ONLY = frozenset(
    {
        "host_branch",
        "host_files",
        "host_occupancy",
        "host_room",
        "host_worktrees",
        "witness_press",
        "seat_moved",
        "team_node_cannot",
        "builtins_node_cannot",
        "stage_nudge",
        "term_open",
    }
)
# What a node serves of its own and asks the home for the rest (§4.4 *A press is an operation*, TD-3496): `ops` by ids
# the node does not hold, which are the presses it forwarded (`agent_remote._node_ops`). Served offline for the ids it
# holds, so it is no part of `offline_refusal`
ASKED_HOME = frozenset({"ops"})
# What the home serves to a call a node forwards (§4.4a *A node forwards; the home answers*, TD-2581): an allow list,
# so a method added later is refused over the link until it is listed here. It is exactly what `offline_refusal` refuses
# to someone at a node, which the node forwards while its link is up, every `wait` (`BLOCKING`) and `ASKED_HOME`, less
# `HOME_ONLY`;
# `tests/test_modes.py` reads the list against the methods. What is not here a node serves itself (its reads, `seen`,
# `hook`, a person's act on its own sessions) or never sends, so one forwarded anyway is refused at the home: it
# would read the home's records, or act on them, through a door the design does not open.
FORWARDED = frozenset(
    {
        # the mailbox
        "msg",
        "pass_up",
        "msg_withdraw",
        "inbox",
        "inbox_ack",
        "thread",
        "pr_reads",
        "inbox_delete",
        "inbox_snooze",
        "inbox_hand",
        "inbox_pause",
        "inbox_resume",
        "inbox_go_with_it",
        "inbox_not_clear",
        "inbox_old",
        # reports
        "progress",
        "finding",
        "doing",
        # the readings, and the blocking calls
        "repos",
        "doing_log",
        "queue",
        "shape",
        "seats",
        "pr_wait",
        "pr_show",
        "briefs",
        "stage_show",
        "flows",
        "flow_check",
        "team_show",
        "builtins_show",
        "repo_size",
        "wait",
        # a forwarded press asked after (`ASKED_HOME`)
        "ops",
        # home-owned edits (`witness_press` is `HOME_ONLY`)
        "set_controllers",
        "set_grants",
        "set_stop",
        "set_start",
        "set_mode",
        "keep",
        "suspend",
        "identity_log",
        "promote",
        "set_settings",
        "set_reach",
        "entry_add",
        "entry_back",
        "intake",
        "intake_add",
        "intake_act",
        "intake_approve",
        "entry_approved",
        "board_reply_hand",
        "ledger_decide",
        "ledger_lift_reply",
        "clear_work",
        "work_start",
        "clear_mark",
        "killed_dismiss",
        "notice_offer",
        "notice_dismiss",
        "pr_hand",
        "commit_defs",
        "restart",
        "relaunch",
        "notify_test",
        "ci_rerun",
        "brief_save",
        "flow_save",
        "team_set",
        "team_new",
        "team_delete",
        "team_switch",
        "team_mark",
        "repo_homes_act",
        "builtins_new",
        "builtins_delete",
        "builtins_set",
        "repo_builtins",
        "repo_about",
        "prefs_propose",
        "prefs_accept",
        "prefs_discard",
        "prefs_groom",
        "prefs_interview",
        # ids, stages, the rank
        "td_next",
        "td_take",
        "stage_end",
        "pr_merge",
        "board_decide",
        "entry_decide",
        "rank_move",
        # a session's acts on another session, its `create`, and its `decide` (refused at the home too, TD-119)
        "send",
        "keys",
        "kill",
        "close",
        "remove",
        "create",
        "decide",
        "mark_wind_down",
    }
)


def offline_refusal(  # noqa: C901 — TD-3723
    method: str,
    caller: Any,
    params: Mapping[str, Any],
    *,
    host: str,
    home: str,
    records: Mapping[str, Any] | None = None,
) -> str | None:
    """Why a node that cannot reach `home` refuses this call, or None when it serves it (design
    §4.4a, the call-by-call table). `caller` is None for a person; `records` are the node's own,
    and a caller they hold as the person's own shell acts as a person at this host does (`as_person`,
    design §4.8 *The person's own shell is the person*, TD-801). Reads are never listed and never
    refused, but for `HOME_READS`, the readings only the home takes. Every refusal names the home
    and says nothing was queued: a refusal the caller can see, never a delivery that is not coming.
    With the link up the agent forwards what this refuses instead of asking (`HostAgent._forward`,
    step 5), so the table has one answer."""
    tail = f"{home} (home) is unreachable from {host}; refused, not queued (design §4.4a)"
    if method in MAILBOX:
        return f"the mailbox is at the home: {tail}"
    if method in REPORTS:
        return f"reports are written at the home, and a claim is checked against sessions this host cannot see: {tail}"
    if method in HOME_READS:
        return f"the repo facts and the doing log are kept at the home, and this host holds neither: {tail}"
    if method in HOME_EDITS:
        return f"{method} edits what the home owns, so it waits for the link: {tail}"
    if method == "td_take":
        return f"ids.json is the home's: the record of the ids it gave is read there alone: {tail}"
    if method in IDS:
        return (
            f"ids.json is the home's: the ledger ids are handed out there alone: {tail}; run the id script "
            "yourself, which takes from the same counter on origin: `agent-cadence run ledger_next_id.py` in a repo "
            "that pins agent-cadence, the checkout's scripts/ledger_next_id.py in one that syncs it "
            "(design §4.4 *Without the home*)"
        )
    if method in STAGES:
        return f"the stage record is written at the home, and no stage ends without it: {tail}"
    if method in MERGES:
        return f"the director's merge runs at the home, in its checkout's tree: {tail}"
    if method in DECIDES:
        return f"the director's answer is written at the home, in its own tree, with its act record: {tail}"
    if method in RANKS:
        return f"ranks.json is the home's: a move on the rank is kept and landed there alone: {tail}"
    if caller is None or method not in NODE_ACTS or as_person(caller, records or {}):
        return None  # a person at this host — or its own shell here — acts on its sessions; a read is a read
    if method == "create":
        return f"a session creates nothing while its host is offline — a create is gated on the org's graph: {tail}"
    if params.get("id") == caller:
        if method == "decide":
            return self_decide_refusal(caller)  # never served, link or no link (TD-119)
        return None  # a session acting on itself is this node's own business
    if method in ("seen", "hook"):
        return None  # not acts on another session in the gate's sense; the hook socket is the node's
    return f"{caller} cannot {method} {params.get('id', '?')}: acting on another session is gated at the home: {tail}"
