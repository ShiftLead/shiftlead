# ADR 2026-09-25: Settings — what is settable, where it lives, and the shape of a settings page

Status: audit and proposal (2026-09-25, a cloud session with Paul). **Nothing here changes the
design by itself**; the design round that follows writes §4.5 screen 7, §4.5a's controls and §5's
one file change, and this note is the reasoning behind them. Sonnet review rounds are recorded at
the end.

## Context

Paul, 2026-09-25: *we have many settings in this project and no way to currently set them other
than editing files directly … 1. do an audit to see what things are settable, and if we should
offer more. 2. see if we should collapse the location of the various settings. After those we will
start a design session to lay out a new settings screen.* And: *I definitely want the subscription
percentage (and budget) limits settable — I will probably change those once or twice weekly based
on the amount of manual work I need to do.*

Two agents read the code and the design independently; the anchor of this note is what both found.

## 1. What is settable today

Design §5 *Configuration* already has a rule — **a setting lives with whoever owns it and whoever
acts on it** — and six scopes. The code matches it, with the gaps listed in §3 below.

| Scope | File | Holds | Written by | Re-read | On a page today |
|---|---|---|---|---|---|
| Host topology | `~/.agentorc/hosts.yml` (`sessionorc.hosts`) | `local.{name, vscode_host, local, volatile, repos_registry, runs_keep_days, identity}`, `home:`, `nodes:`, `link:` | by hand; `ao host forget` removes a `nodes:` line | UI and CLI per request (mtime); the **agent snapshots `name`, `home`, `identity` and `nodes:` at start** | shown in the top bar; not editable |
| Profiles | `~/.agentorc/profiles.yml` (`agentorc.profiles`) | `default`, per profile `adapter, account, model, config_dir, permission_wait, extra_args, unattended_args` | by hand; unknown keys dropped silently | per call | the New form picks one |
| Org | `~/.agentorc/org.yml` (`agentorc.org`) | `projects`, `teams` (manager, techlead, seats, members), an org-wide `roles:` overlay | by hand | per call, clients only, never the agent | the Teams line reads it |
| Host-agent settings | `~/.agentorc/settings.yml` (`sessionorc.settings`) | `usage_gate.<profile>.<window>` = reserve or `{per_day}`; `schedules:` designed (TD-133), not built | the `set_settings` RPC only, person-only, via `ao gate`; a hand edit is read next tick | every tick | the usage chip shows the resulting line |
| The person's own | `~/.agentorc/ui.yml` (`agentorc.ui.uiconf`) | `open_in:` — `vscode` \| `none` \| `{label, url}`; nothing else | by hand; no RPC | mtime | a bad value is named on the Org |
| Repo | `.agentorc.yml`, in git (`agentorc.repoconfig`) | `roles`, `controllers`, `ledger`, `teams` do work; `adapter`, `worktrees`, `anchor`, `unattended`, `ready_when`, `commands` are parsed and read by nothing; `promote:` (designed, TD-132) is refused as an unknown key | PRs | per call, clients only | none |
| Per row | `attention.json`, `person_inbox.json` | state-row snoozes; entry snoozes and paused steers | Inbox RPCs, person-only | live | the Inbox |
| Per session | the record | mode, stop time, grants, controllers | UI and CLI | live | card and Focus |
| This browser | `localStorage` (`ao.*`) | theme, *mine*, the Inbox filter and folds, the Shell's last directory | the page | live | implicit |
| Environment | `AGENTORC_HOME`; `AGENTORC_TICK` | the home; the tick period (an override the design does not name — §5's *no env-var overrides* is TD-004's rule for `hosts.yml`) | the shell or the unit | start | no |
| Service | the systemd units | bind, port, PATH, the home if set at install | `ao service install` | install | no |
| Code | about ninety module constants | every bound and cadence (`LEASE_TTL`, `MAIL_RETENTION`, `RESTART_CEILING`, …); some twenty-five are named in the design | a PR | never | no |

**There is no settings page, route or control.** The design decided one exists in principle on
2026-09-22 (TD-100; Paul: *eventually we will want a settings page where we can change this
manually in the shiftlead ui*), named its first three settings (the 5-hour reserve, the weekly
per-day reserve, *start the team at the weekly reset*, off), and §5, §6 and §4.5a defer to it
*once §4.5 lists one* — which §4.5 never did, so by §4.5a's rule the page does not exist. The
terminal's font is two literals in `app.js` (`AO.TERM_OPTS`: JetBrains Mono, 13 px); goal 12 says
the panes stay dark in both themes and nothing more, so it may be a preference.

## 2. Should more be offered

**Offer on the page, editable.** (a) The **usage reserves**, per profile and per window label as
the adapter reports them, flat or per day, grouped by account as the chip is (TD-122): the one
setting Paul moves weekly, RPC-backed today, effective next tick. (b) The **budget limits** of a
metered profile — an amount per window with a warning line and a hard stop — once TD-128 designs
them; the page reserves the row. (c) **Schedules** per team (TD-133; off by default). (d) The
**person's own**: `open_in`, and the **terminal's font size, and its face from the monospace faces
the browser has** — JetBrains Mono bundled, ligatures off regardless (goal 12: *a pane you type
into*), `monospace` always the fallback — a person who reads terminals all day wants it, and it is
one xterm option and a refit. Not the default profile: `profiles.yml` has no writer and sits beside
credentials; a `person:` override of it is a later question.

**Show on the page, read-only, each value with an *i* mark saying which file it comes from, when
it is re-read, and whether a change needs the agent restarted, and the editor button `open_in`
already gives** (Paul, 2026-09-25: *show the readonly values, with an info icon telling where they
come from*): hosts, profiles, org and the repo file. Each has a reason to stay a file: identity
mode deliberately has no RPC so a locked-out person recovers by hand (§4.8a); profiles sit beside
credentials; the org file is a team editor in waiting; the repo file belongs to PRs.

**Never on the page.** The constants (§4.10: the bounds are part of the design); the terminal's
colours (goal 12); density (TD-130 turned it down for the browser's zoom); live identity mode.

## 3. Should the locations collapse

**One move, not a merge.** The scopes are right; the fault is that *the person's own* is split
across two files with different write paths (`ui.yml` by hand, `settings.yml` by RPC), which is the
one thing a page cannot work around. **Retire `ui.yml` into `settings.yml` under a `person:` key**
(`open_in`, the terminal font and size, later anything else that is a person's alone): one file the
page writes, one person-only RPC that writes it (`set_settings` grows the key), one backup entry
(today neither `settings.yml` — the only file the agent writes — nor `ui.yml` is in
`BACKUP_MEMBERS`; the merged file goes in, which the round's build entry names), and the agent ignores `person:`, which keeps §5's rule that nothing of the
person's reaches a host agent. Why that is safe rather than merely asserted: the gate reads
`usage_gate:` by key (`sessionorc.settings.reserves`; `schedules:` will be read the same way when
TD-133 lands), so a stanza it does not name is inert to it, and the page reaches the key only through the agent's own RPCs; the coupling is one file on
one disk, not one reader. §5's reason for two files — a second person, or a UI off the home —
is the trigger §5 already names for moving the scope when it comes. The page reads and writes through the agent's RPCs, never the file (§4 *Nodes and ownership*).
The theme stays per browser: a phone and a desk differ.

**YAML stays.** Python reads TOML from the standard library (3.11+) but has no writer in it; a
write needs a third-party package, so a move buys nothing on dependencies (PyYAML is one already)
and costs a migration of five files, the node-copy writer, README and tests. Revisit at the TD-060
rename boundary, when every path changes anyway. The one real cost of YAML — `safe_dump` flattens a
hand-written file's comments — falls away for `settings.yml`, which is machine-owned (§5: nobody
edits it by hand while the agent runs) and carries no comments.

**Housekeeping found by the audit** (a ledger entry, not design): the six dead `.agentorc.yml`
keys; `promote:` refused today; `settings.yml` not backed up; the org-level `roles:` overlay skips
the validation the repo layer gets; `AGENTORC_TICK` undocumented; a hand edit of `home:`, the host's
name or `identity` leaves the agent and the UI disagreeing until a restart; bind and port live in
three places; `hosts.yml` `transport` and `ssh` in the design and not the code, and `local.person` parsed but consumed by nothing;
`AGENTORC_PROFILE` exported and read by nothing.

## 4. The page, in outline (for the design round)

Screen 8, **Settings**, `/settings` (7 stays the struck *Attention* line, TD-123), a top-bar tab once built (TD-123's rule). One centred column
as the Inbox (TD-082), sections in this order, each with its *i* mark: **Usage** (the reserves
matrix by account → profile → window, each cell a reserve, flat or per day, with the line it
produces; budgets per metered profile when TD-128 lands), **Teams** (per team, Paul's decision of 2026-09-25 — *agreed on the first 3*: its **schedule**, drawn disabled with *not built — TD-133* until that lands as the budget rows wait on TD-128; its **stop time**, the team-wide `until`; its **reserve priority**, a flat percent added to the profile's reserve for that team's sessions, so two teams on one profile pause at different lines — restart ceilings stay constants), **Repos** (per registered checkout: its `.agentorc.yml` read-only, and the one setting a person flips, the promote's **auto**, moved out of the checked-in file by the same reasoning TD-100 used for the wind-down figure),
**You**, in two halves the §4.5a rows keep apart by write path: *yours everywhere* — `open_in`,
the terminal's size and face (a typed or picked `font-family` name with the ordinary CSS fallback;
no font enumeration), written through `set_settings` — and *this browser* — theme, *mine*, the
folds, remembered in `localStorage`, with **Reset this browser**, a new control, **Hosts**, **Profiles**, **Org**, **Repos** (read-only, display only: the file's values, the
re-read rule and whether a change needs a restart on the *i* mark; **Repos** one card per
registered checkout, its `.agentorc.yml` when it has one; an **Open file** button per file, a new
use of `open_in`'s template with a file path rather than a session directory, which the round adds
to the editor button's §4.5a row). The disabled Schedules rows and the *set at <node>* words are
display only. Writes to the home's file go through `set_settings`, the browser half of **You** through
`localStorage`, and nothing on the page writes any other file. **Nodes and ownership (decided for the round; Paul confirms).** Today §5 says the page edits the
home's file and *a node's is edited at the node until the replica carries settings*, the gate runs
on each session host reading its own file, and §4.4a's offline table serves `set_settings` at a
node *link or no link* because the file is that host's own — so a reserve set on the home would not
reach a profile's sessions on a container node, which is where the page's first user would be
misled. The round makes **`settings.yml` home-owned**, one file for the org, and the four things
that follow are decided here, not left to the build: (1) **the replica is new work**, not
continuous with anything today — `write_node_config` copies `profiles.yml` into a container's
bind-mounted home only at `ao host up` and a promote, a local write that never crosses the link,
and the link (§4.4a *Frames*) carries records, not files; the round adds a **`settings` frame** — a
notification, no reply (§4.4a *Frames*) — that the home sends **to every node whose link is up
after every `set_settings` write, and to a node on its `hello` at every dial**, from which the node
rewrites its own `settings.yml`; a write may originate at the home with no node involved, so the
send is a broadcast, never a reply to the caller; (2) **`set_settings` becomes a home-owned edit**: served at
the home, forwarded from a node while the link is up, refused at an offline node in the words
`set_controllers` uses — the offline table's row changes from *served* to *forwarded / refused* —
while **the node's gate keeps reading its replica offline**, so the last reserves it was sent stay
in force — the pattern §4.4a already names for the stop time and the gate, *policies that stop run
on the node, from its replica, offline included*, so a node still acts only on its own files; a reserve moved while a node is offline
reaches it on the next dial, and the page says *nodes offline: <n> — takes effect when it dials*;
(3) **the page never reads the file from disk**: it reads through the agent — `gate` today, which
already returns each profile's reserves, windows and labels; the round adds a `settings` read RPC
beside it for `person:`, `schedules:` and the budgets — and writes through `set_settings`. On a node
both reads **serve the node's replica**, as `gate` does today, never a forward, and the page
discloses *set at <home>* on every editable value rather than treating the link as a state; only
the write forwards, and is refused offline. This is unlike `ao team` on a node, which has no replica
and names the home instead of reading a file; the §3 sentence that the UI
reads the file *as it reads `hosts.yml`* is withdrawn; (4) **the person's own follows the home**:
folding `open_in` and the terminal font into the home-owned file retires §5's *read on the machine
the UI runs on* — one person, one org, one place, and a UI on a node shows them through the link.
This is a scope change named as such, and it is the reason Open decision 1 is a decision. A
reserve changed while a node holds a paused session needs no new rule: the gate reloads the file
every tick and resumes under `RESUME_MIN` as for any change.
**Until the replica lands**, a profile with a live session on a node (a record lookup by host and
profile — every profile is copied to every node at provision, so nothing static says where a
profile runs) carries the node's name and *set at <node>* on its row, display only. Edits
apply on the next tick and the page says so; a reserve's new line is shown as the chip will show
it before the press lands.

## 5. Per team and per repo (Paul, 2026-09-25)

The line is *definition versus setting*, not repo versus team. A definition says what a team, a
repo, a host or a profile is and belongs in its file, by hand or by PR; a setting is a number a
person turns without redefining anything and belongs in `settings.yml`, under a key for its
scope: `teams.<team>.{schedule, until, reserve}` (the designed top-level `schedules:` folds in,
unbuilt and free to move) and `repos.<repo>.promote.auto`. No override layer for settings existed;
definitions layer already (built-in preset → org `roles:` → repo `roles:`; org `teams:` over a
repo's), and that stays as it is.

**2026-09-25, later (TD-163, the designer): the first definition edit from the page.** Paul asked
for a button on the team card to add or remove a member. The line above holds: a member is a
definition, so the control is the team card's **Members…** (design §4.9 *Add or remove a member from
the team card*), which edits `org.yml` as text in place — one line, comments kept, re-parsed, refused
when it cannot be one line — and never the Settings page, which keeps to settings. *A team editor
in waiting* (§2) has its first key.

## Open decisions (Paul, 2026-09-25: *agreed on the three*)

1. The `ui.yml` fold into `settings.yml`, and with it **the person's own following the home** rather
   than the machine the UI runs on (§4) — recommended yes.
2. `settings.yml` home-owned, replicated to nodes by a `settings` frame; `set_settings` forwarded from
   a node and refused offline, the node's gate reading its replica (§4) — recommended yes.
3. A top-bar tab — recommended, once built.

## Review rounds

**Round 1 (Sonnet, 2026-09-25): NOT READY — 1 BLOCK, 3 FIX, 4 NOTE, all adopted.** BLOCK: the outline said a node's settings are the home's; §5 says the opposite, and the gate reads each host's own file, so a reserve set on the home would not reach a node's sessions — the round now designs the replica and the page marks node-run profiles until it lands. FIX: the default profile was listed as editable with no writer (dropped); `local.person` is parsed, not absent from the code; `ui.yml` is also outside `BACKUP_MEMBERS`. NOTE: the fold's safety argued rather than asserted; Schedules drawn disabled until TD-133; the terminal face from monospace faces with ligatures off (goal 12); `AGENTORC_TICK`'s framing. Verified correct by the round: the six-scope table, `set_settings`'s person-only rule and next-tick effect, `promote:` refused today (executed), the org `roles:` overlay unvalidated, no `/settings` route, the localStorage keys, the TOML facts, the TD quotes, screen 7 free since TD-123.

**Round 2 (Sonnet, 2026-09-25): NOT READY — 3 BLOCK, 2 FIX, 2 NOTE, all adopted; the blocks forced decisions.** BLOCK: the replica was described as continuous with `profiles.yml`'s provision-time copy, which is a local bind-mount write at `ao host up`, never over the link — the replica is now named as new work, a `settings` frame on `hello` and after each write; once the file is home-owned, `set_settings` at a node can no longer be *served link or no link* — decided: forwarded while linked, refused offline, the node's gate reading its replica; the UI is not guaranteed to run on the home (§5 allows a laptop, §4.4a a node) and the chip already reads through the `gate` RPC, so the page reads and writes through RPCs, never the file. FIX: folding `person:` into a replicated file retires *read on the machine the UI runs on* — named as a scope change and made Open decision 1; the You section split by write path with **Reset this browser** a new control. NOTE: the font is a typed or picked family name with CSS fallback, no enumeration (`AO.termFont` already refits without a reload); display-only marks named; *runs on a node* is a record lookup by host and profile; Repos one card per checkout; **Open file** a new use of `open_in`. Verified correct: `set_settings`'s guard covers the whole RPC so no session can write `person:`; a `person:` stanza is inert to the gate; `save()` loses nothing on a machine-owned file; goal 12 permits a chosen face; TD-082's layout fits the outline.

**Round 3 (Sonnet, 2026-09-25): NOT READY — 2 FIX, 1 NOTE, all adopted; both fixes were follow-ons of round 2's decisions.** FIX: the read side on a node was unpinned — decided: reads serve the node's replica as `gate` does, *set at <home>* is a disclosure, only the write forwards; the frame's scope was *a node* — decided: a broadcast to every linked node after each write, and to a node on its `hello`. NOTE: the precedent for a node acting on a replica offline is §4.4a's own *policies that stop run on the node, from its replica* line, now cited. Verified: adding `set_settings` to `modes.HOME_EDITS` yields exactly `set_controllers`'s words and touches nothing on the home, so TD-100's built behaviour stands; the paused-session race is covered by the gate's per-tick reload and `RESUME_MIN`; `rpc_gate` already returns the reserves, so the new read RPC is for the other keys only; no stale sentence remained.

**Round 4 (Sonnet, 2026-09-25, confirmation): READY — 0 BLOCK, 0 FIX, 1 NOTE (adopted: the gate reads `schedules:` only once TD-133 lands).** Verified: the text is internally consistent with §4 and the Open decisions, no leftover claim from an earlier draft; the read side matches how `gate` is served today and the write's refusal is `modes.offline_refusal`'s own template; the broadcast has direct precedent in the home's per-linked-node `intent` notifications; the round record matches the body. Status of this note: converged; the design round starts from it.

**Landed (2026-09-25, the same PR):** §4.5 screen 8, §4.5a's Settings rows, §5's one file, §4.4a *Settings, replicated*, §6 *Team stop time* and the team's reserve priority, §4.7's commands, goal 12; TD-146–149.

## 2026-12-14: what changed since, card by card (TD-3208)

Since this audit the Tools page took the reserves and *trust a reading for* (TD-1953, TD-2894), the team pages
took the flow pick and every running team's setting (TD-1153), the settings area became six pages (TD-2894), and
the switch-over took `profiles.yml` and the org's teams (§4.9e). Paul found a Usage card on Settings for an
account with no login and asked for a full review, on Sonnet, of what still belongs. Sonnet read every card,
field and switch the page can draw against the other pages, the files and the code's readers (57 items). Most
items stay: the page is still the one place for what it sets. Its verdicts, item by item:

| Section | Item | Verdict | Reason |
|---|---|---|---|
| Usage | an account's reserve fields, amounts, the stale row, **Save** — on a switched host | **remove** (TD-3214) | Every reserve on a switched host is the Tools page's **keep back**; what the card still held was an account with no gauge there. On the live home that is `claude-code:grind`, week 5%: its `grind` profile went at the switch-over and no login is on it. It moves to the Tools page's *Kept reserves*, which names a login or node still on an account and offers **Clear** only where none is |
| Usage | the same, and *trust a reading for* — before the switch | **keep until TD-2056** | A new home starts unswitched until TD-2056 makes it start switched; until then this card is the reserves' one place |
| Prices | the weights (`spend.weights`) | **keep**, head reworded (TD-3215) | Settings is their one place; read by `seats.weight_for`. They price a turn with no cost of its own and no login price; a metered login's own prices come first, which the head now says |
| Teams | the **flow** pick, its link and *the org defines no teams* | **remove with TD-2056** | Not drawn past the cut-over (the team page decides the flow); still needed on a home before it |
| Repos | **settle**, **keep ended sessions** | **keep** | One place each; read by the settle and forget paths |
| Repos | per repo **Promote auto**, **Pull**, **Sync**, **Swept**, the `.shiftlead.yml` fold | **keep** | One place each; each has a reader (`agent_promote`, `agent_sync`, `settings.sweep`) |
| Sweep | **on**, **every** | **keep** | Read after the cut-over (`stage_tick`, `stage_seats`) |
| Sweep | **profile** | **remove with TD-2056** | Drawn only before the switch; a seat's login is the Built-in seats page's |
| Director | **level**, **work**, **watch every**, **delegate**, **merge paths**, **review**, **digest at**, **Brief me**, the layers | **keep** | One place each; drawn where `org.yml` defines a director |
| Director | **groom every** | **keep** | Nothing acts on it yet; TD-663 (PR #5163, open) builds its reader |
| You | editor and its template, file link, terminal size and face, copy on select, composer, board items shown | **keep** | Yours everywhere, one key each; copy on select is also the Focus menu's, the same key |
| You | **attachment bound** | **keep**, row written | Drawn with no §4.5a row; this design adds it to the *You* row |
| You | Telegram, Push, *this browser* | **keep** | One place each |
| Read from files | Hosts and **suites at once** | **keep** | The one sight of `hosts.yml`; `scale.suites` set here alone |
| Read from files | Profiles | **remove with TD-2056** | `profiles.yml` is gone on a switched host; the section is drawn only before the switch |
| Read from files | Org | **rewrite** (TD-3215) | Past the cut-over it draws only `org.yml`'s teams, so it is an empty heading; it draws every key the file holds: the projects with their titles, the `roles:` overlay, `place:` and the director with each key it sets |
| Read from files | the settings file, malformed `permissions:` notes | **keep** | The one place a malformed rule is said |
| Elsewhere | *Flow on Settings →* on a group head, *today's flow pick is on Settings* on a team page | **remove with TD-2056** | Both link to a team card Settings no longer draws; both sit in first-shape branches |

What the design changes: §4.5 screen 8 lists the page as screen 16 draws it, Usage drawn only before the switch;
§4.2b gains *Kept reserves*; §4.5a gains *Tools page: Kept reserves* and the attachment bound, and its Usage, Save
and read-only rows say what is drawn when; the top bar's gear hover, which names reserves among the settings moved here, is reworded with TD-3214. The first-shape items go with TD-2056, which carries the list.
