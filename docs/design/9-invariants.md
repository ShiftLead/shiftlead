## 9. Invariants

1. Only the host agent creates, kills, or sends keys to an `ao-*` tmux session. The one other process that
   runs anything against one is the terminal's (the pty bridge, which the UI runs, and `ao focus`'s attach), and only what
   §4.6 *What the terminal runs against a session* lists: the `tmux attach` that carries the person's own keys,
   copy mode and its moves for scrollback and a jump, reads of the window and the pane, and `resize-window`
   for **Fit to window**. It creates and kills nothing, and sets no option. For a machine node's session that process is
   a helper the node's agent starts on the node, held to the same list (§4.6 *The terminal to a machine node travels
   over the node's link*; *designed, not built*, TD-4447).
2. A directory has at most one agent session (`kind: interactive`, adapter other than `shell`;
   main checkout, worktree, or plain directory). Shells and command sessions are exempt. No seat runs in a main checkout (§4.9b *No anchor seat*): the one agent there is the person's own session, the anchor session.
3. Every session has a run log. One shiftlead starts has it from its first byte; one the tick
   adopts has it from its adoption, opened with the scrollback tmux still holds, unless its pane
   still pipes to a log shiftlead opened for it, which it keeps (§4.1 *An adopted session has a run
   log from its adoption*). Until
   the tick has given an adopted session its log, and while that tick's capture or pipe fails, it
   has none, and a failed attempt leaves no file; the tick tries again a minute later. The one exception is a Tools page's tools shell
   (§4.2b), which has none: a sign-in prints an account's email, links and codes.
4. A state shown as `hook` came from a hook; `scraped` is visible in the UI.
5. Interactive sessions (`kind: interactive`, `unattended: false`) are never paused, killed, or
   sent to by a policy, and never acted on by another session: an acting RPC from a session onto
   one — `set_controllers` included — is refused whatever the caller's grant and membership
   (§4.8). Only a person acts on an interactive session — at a terminal, the UI, or the person's
   own shell (§4.8 *The person's own shell is the person*) — and only a person hands one to
   unattended mode or to a controller. Flipping a session to interactive takes it out of every
   controller's reach on their next call; its `controllers` entries stay, inert. A **message** is
   not an act of control and is not refused by this invariant: it lands in the target's inbox
   and changes no state (§4.10), where the graph reaches a person's session at all; a session
   that wants the *person* writes to the org's person inbox instead. Mail to an interactive
   target **lands and never wakes**, whatever wake budget the general rule would allow: the
   mediator there is a person, and nothing starts a turn in their session but them. A wait the session
   itself runs in the background (`ao wait --for`, §4.10, TD-3608; *designed, not built*, TD-3815) is its
   own command ending, and no wake of the home's.
   A line of context on a prompt the person sends (the topic reminder, §4.8, TD-3526, *designed, not built*) starts no
   turn and is no send.
6. The core never types a menu choice into a pane; permissions are answered through the hook
   where the tool has one (§4.3 `permission_channel`), everything else in the terminal. The one key it presses on
   a dialog chooses nothing: on an unattended session, the key that closes the tool's own usage-limit dialog, read on
   the screen just before (§4.3 *The limit's dialog*, `limit_dialog`; TD-3520, TD-3626).
7. The host agent's edits to a repo's board file are always committed, never left in the tree.
8. A session's process is launched as the adapter's argv, never through the person's
   interactive shell (§4.1); tmux, not the host agent, holds the process, and on the installed home
   the tmux server runs outside the user manager's subtree (§4.1), so no stop of the host agent, the
   UI or the person's user manager ends a session.
9. Nothing keys on a session's role, team or project but what this invariant names: policies key on `unattended`, `supervised` (§6), the
    schedule and a team's own settings (§5 `teams.<team>`: the stop time, `on_work` — the badge says which sessions a person's setting is about, and grants nothing), and so do the person's `permissions:` rules per role (§5, §4.9b *The director seat*: the role badge only selects which rule applies to an unattended member's prompt, the host answers the prompt, and the session is granted nothing — a preset still sets nothing on the record beyond its start defaults), acting RPCs key on grants and `controllers`, displays key on the report channels
   (§4.8). A preset sets defaults at start and is a badge afterwards; `team` and `project` are
   badges from the start (§4.9), and the Sessions page's grouping is derived from `controllers` and
   the badge on each tick, never stored. **One named exception:** the message gate's sideways
   edge admits a session carrying the same `team` badge, and its cross-team edge one carrying the
   same `project` badge (§4.10; TD-582) — for a `manager: person` team the first is the only edge
   between members, and the second is the only one between teams. Its question-seat edge admits an `ask`
   from anywhere in the org to a record whose `seat` has `trigger: asks` — a field a start writes, as it
   writes `team`, never a role (TD-995); the answer to such an `ask` passes by an edge of its own, which
   reads the thread and no badge (TD-1435). It gates mail only; nothing that acts keys on `team` or `project`.
   The edge between the person's own sessions (TD-1042) is not part of the exception: it reads
   the sender's `by_person`, `kind`, `unattended`, `seat` and `controllers` (and, for a record before
   the field, `supervised`); of the target (whose agent the send path checks first) its `seat`'s trigger and, when the sender names a
   controller, the same own-end fields; of a reply, the replied entry's sender read the same way (TD-1116),
   fields a start writes, never a role, team or project.
   **What `role` is read for** (TD-2711). The invariant forbids a grant: a role hands a session no right
   and no act, and a session with a role can do nothing the same record without it could not. A display
   prints a role as a label and decides nothing by it (a card's icon, §4.5 *The card's anatomy*; a stage's name on the
   Shape view and the Spend page's series by role, §4.5 screen 13; the source of an *Answered for you* note, §4.9b). Besides
   the `permissions:` rules above, the host agent reads `role` in four places, each named here and none a grant:
   - **an `ask` carrying a PR to a fact-check seat is refused** — to a record whose role is
     `fact-checker`, whoever sends it (§4.9b *The fact-check*, *What it does*): it takes a road away;
   - **a leftover anchor record is retired** — the tick closes and forgets a record whose role is
     `anchor`, the migration of §4.9 *A definition written before TD-722* and §4.9b *No anchor seat*;
   - **the held-PR readings count a `techlead` record as a reader** — the asks carrying a PR in its
     inbox are read as a seat's (§4.4 *Asked, remembered*), so a techlead the person drives with no
     `seat` is read as the seat it stands in for; it reads mail, and grants the record nothing;
   - **the person's own shell has no role** — a shell session with a role is not the person's own
     (§4.8 *The person's own shell is the person*): the role takes the person's standing away, never
     gives it.
   A new read of `role` that acts is a change to this list first.
   **A stage is on a record of its own, never on a session's** (§4.9c *The stage record*, TD-1954):
   where an entry is in its flow is one file per entry on the repo's `shiftlead/state` branch,
   written only by the home, which the end-of-stage command calls, and the tick
   moves an entry only as §4.9c *The home acts only where no session will* lists. A session's
   record gains no flow or stage field, and the mail gate keys on neither. Until the cut-over
   (§4.9c *What this replaces*) a flow of the first shape compiles, at a client, into fields a
   start already writes (`lane`, `review`, `prompt_from`), and the tick reads those. `relaunch: {at, lane, review, profile}`, `sit_out: {at}` and `closed_for: {why: sit_out}` are
   marks a person's act writes (the `relaunch` RPC, a person's own), and the tick reads them as
   marks — a restart's second trigger, a record to close and then pass over — never as a flow.
10. A report entry the session declared is never overwritten by one the host agent derived; a
    derived entry is shown as such, like a scraped state.
11. A session **acts on** another session only through the host agent, only with the `control`
    grant on its record, and only when the caller is in the target's `controllers` list (an
    empty list means nobody may act on it; §4.8) — and never when the target is
    interactive, whatever the list says (invariant 5). **One exception**: a holder of the `permit`
    grant may `decide` — that RPC alone — on an unattended record's pending prompt without `control`
    and without being in its `controllers`, never on itself, and a repo's prompts seat on a record
    of its own repo only (§4.8 *Grants*). Grant and membership are both read from
    the records on every call, so a revoke or a membership edit takes effect on the session's
    next call and neither is cached. Reads are never gated (save a Tools page's tools shell, whose pane reads are the person's, §4.2b, and the sorter's pane and transcript, §4.9f, *Built by TD-3636*), and a person at a terminal or the
    UI is not a session, nor is the person's own shell (§4.8, TD-801). Acting is what changes a
    session — the host agent's `ACTING_RPCS`:
    `send`, `keys`, `kill`, `close`, `set_mode`, `keep`, `create`, `remove`, `decide`, `set_grants`,
    `set_controllers`, `set_stop` (`ao until`, §6), `set_start` and `mark_wind_down` (§4.9a). **Messaging is not acting** and does not
    pass through this gate: its own, weaker rule is §4.10's graph (my controllers, my members,
    my team, a shared target), it needs no grant, and it is refused by naming that rule rather
    than this one.
12. Within a scope (repo, or directory), a name identifies at most one session record: a live
    holder refuses a second, an exited or closed holder is superseded by it (§4.1). Suffixes
    exist only for tmux-level accidents and are then shown, never hidden.
13. A message is delivered to the recipient's inbox and may start a turn there, bounded by the
    recipient's wake budget: the mail-caused wakes — a doorbell, or `wait` returning on mail,
    each decided by the host agent when the recipient is next reachable — it may take in a
    rolling window, restored by time and by a person, never by anything a session does (§4.10).
    A spent budget makes a message land without waking — never dropped, never refused — and the
    difference is visible on the record and to the sender. That is the *recipient's* budget and
    *incoming* mail; a controller's `send` is never charged to it. A sender that needs the
    recipient's next turn to *be* its text is asking for an act of control and is bound by
    invariant 11. Whatever tells a session it has mail — a doorbell in its pane, a line on an
    `ao` reply — is fixed text carrying a count, never anything a sender wrote; no doorbell is
    typed into a person's session or into a pane whose composer cannot be read. Reading marks an
    entry read and never deletes it. Messages are coordination and die with the record;
    anything that must outlive the session belongs to the ledger, the board or a PR.
14. No session is stopped, and no team wound down, for lack of work by anything but the
    sessions' own declarations: the core never infers that work has run out (§4.9a).
    `out_of_work` is written only by the session it is about, through the ungated `progress`
    channel, and is never derived — alone among what the channels carry, it has no derived form,
    because every clause of the test is a judgement over prose the core cannot read. A worker
    that exits without declaring it is a crash and is restarted. `restart_wanted`
    (§4.9a) is the same kind of word under the same rule: the session's own, never derived, and acted on by its controller or, for a supervised member,
    by the host agent's tick under §6 *Keeping a team running* rule 2, never inferred by the core.
15. The org's **graph, intent and mail have one writer, the home host agent**; a session's
    **observed state has one writer, its node** (§4.4a). Where several homes work one repo, each is this for its own
    org, and a stage record on the repo's branch has one writer too, its team's home (but for the tidy
    of closed records, which the pass of the home that does the shared work runs over every team's, TD-3958,
    and a person's take-over; §4.4c). `controllers`, grants, team,
    `unattended`, `supervised` and the supervision marks (§6), stop time, reports, inboxes, `sends`,
    tallies, wake budgets and `suspended` (§4.8a) change only at the home, and every gate reads them there; `state`, pane, exit code,
    usage and `wrapup_sent_at` change only on the node that owns the session's tmux
    (invariant 1). Merges go by owner, never by last write. A request's identity is the channel
    it arrived on, never a field it carries — between hosts the link and its key (§4.4a), and
    on one host the connecting process's pane (§4.8a): *no caller* is a person only from outside
    every pane, and only on a host that carries one. Inside one OS account that is
    tamper-evidence, and the design says so; the wall is a node that carries no person, none of whose
    records is the person's, whatever shape the node reports (TD-2839, TD-3015). While a
    node's link is down its sessions neither send mail, act on another session nor create one —
    refused, visibly — its stopping policies keep running, and a person at that host may still
    act through it.
16. **Transcripts are never removed.** No sweep or reap ShiftLead runs removes a path inside an adapter's
    `transcript_roots()` (§4.3), or a path that holds one, since later analysis reads them; the disk
    sweep (§4.6) refuses one,
    never follows a symlink into one, and a test holds it (Paul, TD-1921).

