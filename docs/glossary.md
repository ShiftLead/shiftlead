# Glossary

The words shiftlead uses, one meaning each. [`design.md`](design.md) is the source of truth for
**behaviour**; this file is the source of truth for **words**. When the two disagree on a word,
this file wins and the design is corrected to match.

Every entry is marked **decided** (with the date and who decided it) or **proposed** (a
default, awaiting a decision). Dated history (design §10, `docs/decisions/`, the archive) keeps
the words of its day and is never rewritten; this glossary names the retired words so older
text stays readable.

Format: **term** — meaning. *Not:* retired or confusable words. Status.

## The rule: two layers, one genre each (Paul, 2026-09-16)

Decided after a Fable review of the whole vocabulary, so names stay intuitive and metaphors do
not mix:

- **Organisation words are workplace words** — what a person has to learn: who works (person,
  agent, worker, manager, techlead, director), how work is arranged (org, team, project, role, brief, lane,
  home), and what is handed around (report, message, inbox, board, ledger). A familiar org chart
  teaches them in one read.
- **Mechanism words are plain and tool-native** — session, turn, hook, pane, worktree, grant,
  `controllers`, the state names, tick, wake, run log. They match tmux, git and Claude Code,
  because the person sees those tools' own words in the same terminal.
- **No third genre.** No music, nautical, animal, household or driving words, with one named
  exception: **doorbell**, kept as the proper name of one fixed line. *orc* survives only in
  product, package and command names (`sessionorc`, `cmdorc`, `ao`), never for a
  session or a position.
- **Record fields, state names and `ao` verbs do not change** for a word's sake; the one
  exception is the `orchestrate` grant, renamed `control` (TD-055; no alias since TD-107).

---

## Who does the work

- **person** — the human at the top of the org: starts sessions and teams, reads the board,
  answers what agents escalate. *Not:* user, operator. Paul, in this repo's own docs. —
  *proposed* (already the design's word).
- **agent** — an AI coding session: an interactive session running a tool such as Claude Code.
  Bare *agent* never means the daemon. *Not:* bot, instance. — **decided** 2026-09-16 (Paul).
- **session** — the record shiftlead keeps for one tmux session: an agent, a shell or a command
  run. Every agent is a session; not every session is an agent. The record's field names keep
  *session*. — *proposed* (design §4.1, ADR 2026-09-13).
- **worker** — an agent on a team that coordinates nobody: its record names a manager in its
  `controllers`, and no session names it. Started from a role such as `grinder` or `hunter`.
  — **decided** 2026-09-16 (Paul).
- **manager** — one team's seat for the readings no policy makes: a Start writes it, closed
  with no pane, and the home's tick fills it only when a member needs one (below); starting,
  restarting, nudging and winding down the members are the tick's (design §6). Its members are
  the sessions whose `controllers` name it. Started from the `manager` role; shown as *Manager*. A person may
  manage a team instead (`manager: person`), in which case no manager session exists. Called
  **lead** from 2026-09-16 to 2026-09-20 and `orchestrator` before that; neither old role name
  resolves any more (TD-107). *Not:* lead, orchestrator, orc, supervisor.
  — **decided** 2026-09-19 (Paul), confirmed 2026-09-20 (TD-076, design §4.8 *The names*). Since
  2026-09-30 (TD-247; built by TD-259 and TD-410) a manager is **on call** (`on_call` in its definition, `true` by default for the `manager` role and `false` for another role named as manager):
  a seat of design §6 rule 3, filled when a member needs a reading no policy makes — a question
  to it, a permission, a `stalled?` member, one *idle · open work* — and closed when it has acted;
  the lifecycle jobs are the host agent's tick (§6 rules 1–12). A **standing** manager is the
  other shape, rounding on `ao wait`, asked for with `on_call: false`; on call is the default from the
  build (Paul, 2026-10-01). **After the cut-over there is no manager** (design §4.9d *How each one
  runs*, TD-1976): a lost or silent session is the home's to notice, a question the techlead's, and a
  permission prompt the director's or the **prompts seat**'s — a built-in seat, one per repo, written only
  where the org has no director. A **job** is what the built-in seats *board answers*, *pull requests
  nobody holds* and the *explainer* run: one question to explain, one decided board item (in a moved repo, one entry on whose gate an
  answer of the person's stands) or one pull request, with a record and a holder as an entry in a
  stage has. A **carry** job (design §4.9c) brings over the entries and board items a
  closed pull request had filed, once the person's answer archived its entry.
- **techlead** — the technical go-between of TD-075: a session that answers technical
  questions for a team's workers before they reach a person. Shown as *Tech Lead*. A team's
  optional `techlead:` seat; started per batch of questions, holds no grant (design §4.9b). —
  **decided** as a name 2026-09-19 (Paul); the seat, the preset and the briefs *built* 2026-09-20
  (TD-075 step 1), and its mail verbs (`ao msg --source`, `--pass-up`) by
  2026-09-21 (TD-075 steps 2–4).
- **lead** — **retired** 2026-09-20 (TD-076). It named the manager; it is never given a new
  meaning, so that a record badged `lead` and a definition's `lead:` key cannot come to mean a
  different session than the one they were written for. In text dated before the rename it
  means the manager.
- **ShiftLead** — the project's name (shiftlead.dev): the thing that runs a shift of agents and
  tells the person what needs them. Spelled as one word with two capitals in prose; the command
  is `ao`, and `shiftlead` is the name of the distribution, the product package, the state
  directory, the units and the config file (TD-060); the package `sessionorc` keeps its own. — **decided** 2026-09-21 (Paul).
- **designer** — a team's design member: an `unattended` session whose lane is the ledger's `design-first` entries (a decision owed to it is that `Kind:`, TD-1296). It writes the design and the entries the grinders pick, merges nothing on a held path, and shows the person only what needs them — an obvious design is merged and noted, a defensible default is a bounded `steer`, taste is an `ask` with answers (design §4.8 *Role names*, TD-120; decided 2026-09-24, an interactive seat from 2026-09-23 until then).
- **prep file** — **retired** 2026-11-14 (TD-1871). A design's `docs/reviews/TD-<design>.prep.yml`: the claims it makes about code (each with the file and line it rests on), the rules it states in more than one place (each with the terms every statement must hold), the paths its builds will create, and the waivers of false alarms; the file `scripts/design_prep.py` reads; no rule asks for one since the trial of the new shape ended at *Stop* (design §4.9c *What a design's author prepares before a review*, TD-1720, TD-1871).
- **pass line** — **retired** 2026-11-14 (TD-1871). The pre-review script's `design-prep: PASS · TD-<design> · <commit> · …`, which no reviewer is asked to meet since the trial of the new shape ended at *Stop* (design §4.9c, TD-1720, TD-1871). *Not:* a precheck, which is a PR's gate before merge.
- **replay** (of a design) — a past design designed again under the new shape, in a tree cut off from what came after it (its base, the overlay, no `ao`), its result scored against **the answer key**, the original's findings a better draft could have handled; three of them were the first half of TD-1722's trial, which ended at *Stop* on 2026-11-14 (design §4.9c *The trial of the new shape*); a word of that trial's record. *Not:* §4.9a's replay of a member, which restarts it. — *proposed* 2026-11-12.
- **answer key** — a replayed design's original findings of origin `original` and a problem kind (unspecified, wrong mechanism, contradiction, false claim) not rejected, each of which the replay's scorers mark handled, silent, wrongly handled or not applicable (design §4.9c *The trial of the new shape*, TD-1722); a word of that trial's record, which ended at *Stop* on 2026-11-14. — *proposed* 2026-11-12.
- **director** — **the director seat** (TD-636), the org's one seat of no team, which answers unattended members' permission prompts no rule of the person's answered, and the questions techleads pass up, from the person's **preferences** (TD-657), holding `permit` (design §4.9b); with `director.work` on it is to work for the person too, holding `work` (TD-1934; its Director filter TD-1935; its `merge` and act records TD-1936; its *File this?* questions TD-1937; Brief me and `direct` TD-1938).
  It holds no `control` and has no members: there is no session that coordinates managers (design §4.8
  *There is one director, and it is a seat*, TD-2648). *Not:* a manager of managers; conductor (decided and replaced the same
  day), orc-of-orcs, orchestrator of orchestrators, top orc. — **decided** 2026-09-16 (Paul).
- **What changed**, **a brief on a period** — `/changed`: what changed, which issues were found and which were fixed in each registered repo, since the person last asked or over the last n days; the home gathers the facts, the director writes the words (design §4.5f; *designed, not built*, TD-3571). *Not:* **Brief me** (a conversation about what stands now), a role's **brief** (what a session is told), the director's **digest** (its own acts). — *proposed* 2026-12-25 (the designer).
- **training**, **kind of question** — the time in which the director recommends an answer and the person gives it, kept by kind (*scope, risk, spending, style, permissions*) until the person lets it answer that kind by itself; **told** and **noticed** say whether a preference is the person's word or the director's reading of their answers (design §4.9j; *designed, not built*, TD-3781). *Not:* a level (how far past what is written it may answer), training a model. — *proposed* 2026-12-26 (the designer).
- **setup** — what a person has set up in ShiftLead that is about them and not a machine (saved prompts, page settings, permission rules, seat models, reserves, flows, roles, briefs), and the **shared copy** of it in their cadence layer, by which it follows them to another machine (design §4.9g, TD-3503). *Not:* a worktree's setup (`worktree_setup:`), the Setup of an install. — *proposed* 2026-12-25.
- **preferences** — what the person has written of what they would say, in layers the director reads
  in order, the most specific winning: the package's defaults, the person's own
  (`shiftlead/preferences.md` in their agent-cadence layer repo, private; TD-1009), a repo's (`.shiftlead/preferences.md`, checked in), and the
  person's section for that repo (design §4.9b *The director answers what is passed up to it*,
  TD-657). Groomed into general sentiments by the director's **groom pass**, every change landing as a
  *proposal* the person accepts (the groom pass, TD-663). *Not:* memory (a session's own facts, cadence §7), a brief (what a
  role does), a primer (an index of where things are written).
- **member** — the graph relation, not a position: B is A's member when B's `controllers` name
  A. A worker is its manager's member. — **decided** 2026-09-16
  (Paul), as the relation behind *worker*.
- **controller** — the inverse: A is B's controller when B's `controllers` list names A. A
  controller may act on its members if it also holds the `control` grant (invariant 11).
  — *proposed* (design §4.8).

## How work is organised

- **org** — everything one person runs through shiftlead, across hosts; also the name of the home
  page. One per install. *Not:* fleet, herd. — *proposed* (ADR 2026-09-13); retiring *fleet* in
  prose and UI is **decided** 2026-09-16 (Paul) — code variable names keep it. Since TD-210 (designed 2026-09-28; built by TD-229, 2026-10-06) the org is an **aggregate**: the teams each registered repo defines in its own `.shiftlead.yml`, with the org file holding only what spans repos or belongs to one install (design §4.9 *The org is an aggregate*).
- **team** — a manager (or the person) plus its workers on **one repo**, defined once and started
  many times; a repo may have several teams, listed together and never combined. After the cut-over
  (§4.9d, TD-1153, built) a team is a repo, the one flow it runs and an ordered list of logins, held
  in `settings.yml`, with no members: its sessions are started for one entry in one stage. — *proposed* (ADR
  2026-09-13); one repo per team and no nesting **decided** 2026-10-15 (Paul, TD-722).
- **project** — a heading on repos that belong together; a repo sits in at most one, and a repo in
  none is its own heading. Only the mail gate and the brief's Project block act on it. — *proposed*
  (ADR 2026-09-13); a heading on repos **decided** 2026-10-15 (Paul, TD-722).
- **flow** — the path a ledger entry takes from filed to done, written as records: a list of **stages**, a list of
  **audits**, in one file a check must pass (design §4.9c, TD-1954). A team runs one flow; the person is in every flow
  and is no stage but at an **approval step**. Built in: `design-wise` (the first shape's `td`), `build-review`,
  `build`, `design-build-review` (*designed, not built*, TD-4122) and `hands-on`, where the person approves each design
  and each finished build (*designed, not built*, TD-4286). *Not:* workflow, pipeline. — *proposed* 2026-10-04 (Paul;
  TD-307), reshaped 2026-11-21 (TD-1954).
- **stand-in** — the model a team runs wherever its flow names another one, set once for each model on the team page, so
  that a built-in flow runs on the logins the person has (*designed, not built*, design §4.9d *A team may run another model
  in place of one its flow names*, TD-4347). *Not:* a fallback: it runs always, not when the named model is missing. —
  *proposed* 2026-12-27.
- **stage** — one step of a flow: one kind of work (`design`, `build` or `review`) on one model, done by a
  fresh session each time an entry enters it, and ended by one of the kind's **outcomes**. An entry is in one
  stage at a time; its name is the **stage chip** on *TDs in motion*, and its key is the name in lower case with
  hyphens. An **approval step** is a stage of a fourth kind, `approve`, with no model and no session: the person's
  answer ends it (*designed, not built*, design §4.9h). — *proposed* 2026-10-04, reshaped 2026-11-21 (design §4.9c).
- **approval step** — a step of a flow where the person answers on a design, or in `hands-on` on a finished build too,
  *Go*, *Changes wanted*, *Drop it* or *Not yet*, before it merges; a stage of the kind `approve`, with no session, on
  by default in `design-wise` and set per team (*designed, not built*, design §4.9h, TD-3779). *Not:* sign-off, gate. —
  *proposed* 2026-12-25.
- **finishing session** — the short session that, after the person's *Go* at an approval step, brings the pull request
  up to date and, for a design, writes the *Go* on its review record, changing nothing the person read; the home checks that
  and merges (*designed, not built*, design §4.9h, TD-4108). — *proposed* 2026-12-25.
- **far-reaching** — said of a design that changes what every session reads, who acts or decides for the person, what
  waits for the person, or something that cannot be undone; any doubt counts. The cadence's word (§4.8.7), which a repo
  adds to in `docs/cadence.toml`. An approval step or a review may run for such designs alone (*designed, not built*,
  design §4.9h). — *proposed* 2026-12-25.
- **outcome** — the word a session ends its stage with (`work-pushed`, `no-design-needed`, `not-needed`, `design-needs-changing`,
  `check-waits` on a live check, `build-waits` on a build that cannot be made yet (*designed, not built*, TD-4336),
  `pr-waits` on finished work whose pull request waits for another's merge (*designed, not built*, TD-4432),
  `waits-for-parts` on a merged design (*designed, not built*, TD-3863), `ship`, `changes-wanted`, or `other` when
  none fits), reported by `ao stage end` and checked against the facts
  before it is taken; the flow says where each sends the entry. *Not:* ending, state. — *proposed* 2026-11-21
  (design §4.9c, TD-1954).
- **limit** — how many times one entry may take one move between stages before it comes to the person; a
  flow's total cap, `max-moves`, bounds the whole trip. — *proposed* 2026-11-21 (design §4.9c).
- **known fix** — of a fault that blocks a review: its reviewer can say the one way to mend it, and mending it changes
  nothing the person was told, goes against nothing settled and is not a fault come back. A flow's `known-fixes` lets a
  review whose every blocking fault has one go on past its **limit** without the person. — *proposed* 2026-12-25 (design
  §4.9c, TD-3787; *designed, not built*, TD-4117).
- **stage's question** — what the person reads when a stage's end sends an entry to them: the decision in one
  sentence, two to four choices each with what it leads to, one of them recommended or none, and a short context. The
  session that ends the stage writes it; where none could, the home's fallback says so (design §4.9c, TD-3378). *Not:*
  stage ask.
- **stage record** — where an entry is in its flow: one file per entry on the repo's `shiftlead/state` branch,
  written only by the home, which the end-of-stage command calls (design §4.9c, §4.4). — *proposed* 2026-11-21.
- **missed defect** — something a merged change got wrong on the day it merged, whether or not a review could have seen it. The entry
  filed for it names what let it through: the pull request, the design, or *unknown* (design §4.9c). — *proposed*
  2026-12-25 (TD-3963; *designed, not built*, TD-4132 and TD-4133). *Not:* escape, although the field is `Escaped from:`.
- **audit** — a part of a flow that takes no entry: started on a clock (every n merged PRs that touch
  its paths, hours or days) with a brief (the standard docs, tests, code or waste brief, or one of the person's own) that says
  where to look, it files the problems it finds in entries, those one session would fix together in one entry where its flow batches them (a **group**),
  and changes nothing but the documents its flow lets it fix, in one pull request a run (TD-3036). One kind, the
  *Waste audit*, looks at how the whole project works and brings the person one short **list** to choose from.
  A repo may add one of its own to a built-in flow. *Not:* what a
  hunter or an auditor seat does on a trigger. — *proposed* 2026-11-21 (design §4.9c *Audits start on a clock*).
- **built-in seat** — one of the seven seats that stand outside every flow's path: tech lead, the prompts seat
  (which answers a permission prompt where the org has no director), board answers, pull requests nobody holds,
  sweeper, explainer (see **explanation**), and the sorter, which alone acts for no repo (it splits what the person
  adds). No flow or team sets them. Called a *support seat* until 2026-11-22.
  — *proposed* 2026-11-22 (design §4.9c, §4.9d).
- **explanation** — the few short parts a session that did not do the work, the **explainer** (a built-in seat), writes on
  a question that waits on the person: what it is, what matters, the recommendation and why, what waiting costs. It is
  drawn on the card (*designed, not built*, TD-4168) and changes nothing about the question (design §4.9i, TD-4162). *Not:* the
  question's context, which its asker writes; a synopsis. — *proposed* 2026-12-26.
- **built-in set** — a name, a model for each **built-in seat** (the sorter's in `default` alone) and a list of logins in order. A repo
  uses one set, `default` unless it names another, and the Built-in seats page sets them. — *proposed* 2026-11-22
  (design §4.9d *The built-in seats and their page*).
- **protected files** — the paths a repo's `.shiftlead.yml` lists under `held:`, which a review stage set to
  run *only when the work touches protected files* reads (design §4.9c *What is the repo's*). The first
  shape's **path set**, a named list a review stage picked, is read as part of the one list. — *proposed*
  2026-10-04 as path set, renamed 2026-11-21.
- **protected test** — one of at most twelve test files in a repo, under its `held:`, that each guard one rule the design
  rests on and say *Protected test* in their first lines. A build may change one, with a line in the file saying why, or
  take one off, with its header gone and that line in the directory's README.md, and the review checks it (design §4.9c *Protected tests*,
  designed, not built, TD-4139). *Not:* a test that may not change, nor every test under a protected path. — *proposed* 2026-12-25.
- **verdict** — a review stage's word on a pull request, `ship` or `changes-wanted`, recorded on its latest
  push and checked by the end-of-stage command (design §4.9c). Until the cut-over, the first shape's word on a
  reader's reply, `pass`, `merged` or `findings`. — *proposed* 2026-10-04, reshaped 2026-11-21.
- **sits out** — the first shape's word for a member whose team's current flow has no stage for its role;
  nothing sits out under a format-3 flow, where a session is started for an entry (design §4.9c *What this replaces*). — *proposed* 2026-10-04.
- **role** — a skillset preset an agent is started from: brief template, lane shape, grants,
  profile, and a **kind** (`worker`, `seat`, `manager`, `plain`) — the one fact a flow asks of it
  (design §4.9c, TD-307). Nothing keys on it at runtime (invariant 9). Built-in, the whole list (the package's `PRESETS`, which `ao roles` prints, each a row of design §4.8's
  preset table): `grinder`, `hunter`, `manager`, `techlead`, `auditor`, `sweeper`, `fact-checker`, `designer`,
  `reviewer`, `plain`; `manager` was `lead` until 2026-09-20, TD-076, and `orchestrator` until 2026-09-17, TD-055 step 2; neither old name resolves, TD-107. A role may carry a display `label:` — what the badge shows; nothing keys on it. *Not:* type. — *proposed*; the `orchestrator` → `lead` rename is **decided**.
- **form (answer)** — an offered answer with a slot for the person's words, `<head>:` alone or `<head>: <…>`:
  `Hold: <note>` on a design's end-of-rounds item, a look's `Not right: <what>`. Drawn as **<head>…**, it opens
  the word box begun with its head and is never sent as written; words that start with its head fill it, and
  on a board line they decide the line even when typed into Answer… or Reply (design §4.4 *Decide*, TD-1557).
- **held build** — a build waiting on its design's end-of-rounds question: an open entry the design's newest
  end-of-rounds item lists in `Parts:`, carrying the same `decision (paul)` hold as the design. It reads *waits on TD-n's
  question* and asks nothing of its own; the design's **Go now — build …** lifts it with the design (design §4.4
  *A design's question is asked once, on the design*, TD-2021). In a moved repo it is a part the design's `Covers` names
  (design §4.4b). — *proposed* 2026-11-19.
- **answer bar** — the row of controls a question on the Queue and a card's page ends in: the item's answers, **Something else…**, **Start session**, then **Details** (on the Queue); its other controls are in **⋯**. An item that is no question keeps its own buttons (design §4.5 screen 12 *The ticket card*, TD-1832). *Not:* the Queue's **bar**, the Refresh bar at the page's top. — *proposed* 2026-11-14.
- **press line** — the one sentence above an item's answer bar saying what became of the person's press that did not finish: still with a session, could not be done, or refused (design §4.5 screen 12 *A press is never left stranded*, TD-1832). *Not:* an outcome, which is the seat's report (§4.10) and which the press line quotes. — *proposed* 2026-11-14.
- **left behind** — of a process: still running after the ShiftLead session or scratch home that started it has gone, by the rules of design §4.6 *Told what finished sessions left running*. ShiftLead names such a process to the person and never stops it. — *proposed* 2026-11-23 (TD-2127).
- **look** — a message to the person that names screenshots: a builder's question about a
  change to a page, merged or (under a flow's stage) not yet, for the one thing its checks and the techlead could not settle. A
  `steer` with the default *Works* where the techlead leaned (under *Steering*; it lapses to
  *Works*), an `ask` with *Works* / *Not right* where nobody did (under *Needs you*). On a
  board, a line of kind `look`, only where there is no shiftlead mail. Not a `watch`, which is a
  check a session makes again before acting. — *decided* 2026-10-03, Paul (design §4.9b *A UI
  change is verified by its builder*, §4.10 *A look*, TD-290).
- **scratch home** — a host agent and a UI run from a worktree on an `SHIFTLEAD_HOME`, a tmux
  server and a port of their own, where a builder looks at its own UI change and a press is
  safe; never the live home. — *proposed* 2026-10-03 (TD-290; `scripts/look_home.py`, TD-291).
- **seat** — a place in a team definition that one session fills at a time (an `asks` seat on td-max, one and its **extras**), named by what it
  does rather than by who is in it: the team's `techlead:` seat. A seat is *empty* or *filled*
  — the session in it may end and another be started into it (`ao new --keep-mail`, so the
  questions that were waiting are still there) — and it is never *finished*, since it declares
  nothing and is not counted in a wind-down (design §4.9b). Workers are members, not seats. On
  a card a seat with nobody in it reads **on call** — *empty* and *filled* are what the home's
  tick does to it, *on call* is what a person sees (TD-097). Every seat has a **trigger**: the
  techlead's is a question; an **auditor**'s is a count of merged PRs or a period (TD-098); a **sweeper**'s is its board's `Swept:` stamp growing old (TD-1061). —
  **decided** 2026-09-21 (asked for by Paul: the word was in use and not defined; *on call* his
  choice the same evening).
- **pool** — an `asks` seat's ordered list of profiles (`pool:` in place of `profile:`), each a **member**: a record and a seat of its own, the first taking the seat's name, the k-th `<name>-p<k>`; a question to a member that cannot answer goes to the first able member after it before it leaves the seat (design §4.9b *A seat as an ordered pool*, TD-1476). *Not:* a team's members, which are workers. — *proposed* 2026-11-07
- **on call** — what a seat's card says while nobody is in it: grey, nothing for the person to
  do, and the slot says what would make it come. Not a state: the record is `exited` or `closed`.
  — **decided** 2026-09-21 (Paul; *empty* and *available* read as something to do). A manager on
  call reads *on call — comes when a member needs a reading* (TD-247, designed 2026-09-30).
- **auditor** — the role of an **audit**'s session (design §4.9c); in the first shape, a role for a seat with a trigger: checks one area (docs, tests) every n merged
  PRs or every so often, files what it finds, and ends. Hunter-shaped unless its brief says
  otherwise. — *proposed* 2026-09-21 (design §4.9b *Seats with a trigger*, TD-098).
- **sweeper** — a role for a seat with a trigger: runs its repo's stranded-work sweep once the
  board's `Swept:` stamp is old, closing only what it verified done and bringing the rest to the
  person. The Settings page's **Sweep** switch gives every served repo one. — *proposed* 2026-10-26
  (design §4.9b *The sweep*, TD-1061).
- **fact-checker** — a role for a seat with the `asks` trigger: reads a doc-only PR it is asked
  about by refs and replies with a `cadence-review:` line and its findings, editing and posting
  nothing. Its first seat runs on a Gemini profile, beside the author's own check, as a trial; a second, on a
  Grok Build profile, is a trial of its own beside it. — *proposed* 2026-10-29 (design §4.9b *The
  fact-check*, TD-857; the second seat *A second model on trial*, TD-1550).
- **builder** — a role: the session of a build stage, which takes one entry and ends the stage with an outcome (design §4.9c, §4.8). **grinder** is its name until the removal build that follows the cut-over: a role that resolves each entry it picks from its lane to a merged PR. — *proposed*; renamed 2026-11-21 (TD-1954).
- **cut-over** — the moment a home takes its marker `cut_over` in `settings.yml`; before it the first shape is what runs, after it logins, format-3 flows and teams as settings are (design §4.9e). A new home takes it at its first start. **The window** was the one run of the move on a home, with every team stopped; **the removal build** (TD-2056) takes the first shape's code out afterwards.
- **hunter** — a role: finds problems and files them with evidence, never fixes them. —
  *proposed*.
- **brief** — the job description a session is started with, written from its role's template. The template holds shiftlead's mechanics and ships with the package; a repo's brief is a **supplement** filled into the template's `{repo}` slot (design §4.8, TD-114), never a replacement.
  Describes the job, not the run (TD-042). — *proposed*.
- **guide** — agent-cadence's one page of the cadence's rules for a kind of role (builder, reviewer, designer, auditor, or `session` for any other), carried whole in a session's brief under *The cadence's rules*, where its repo's agent-cadence has one (design §4.8 *A brief carries its role's guide to the cadence*, TD-3452). *Not:* the Help page; nor a brief, which holds shiftlead's mechanics and the job.
- **start context** — text a session holds from its start that is not a prompt: no turn runs for it, nothing is typed, and the composer does not hold it (design §4.3 `start_context`, TD-283 part 2, built 2026-10-04). Carried by the adapter, kept on the record and the launch record, read on Focus in the Session card's **told at start** row (TD-993). The Project block of a session the person starts is one (design §4.9; *designed, not built*, TD-4636). *Not:* a brief, which is sent as the opening prompt of an unattended run; nor the person's words, which stay in the composer.
- **lane** — what a member may pick: its own `lane:`, else its flow stage's lane words, else its role's, `free-pick` or `design-first`, read against each entry's header, and shared by every member that carries the same words; nothing splits it between them or hands an entry to one (design §4.8 *Choosing in a free-pick lane*, TD-749). A lane written as a list of ledger ids matches nothing in the team's lanes. — *proposed*. A lane word matches a ledger entry by its header (design §6 rule 6); an `owner:<word>` in the lane narrows it to entries whose `Owner:` is that word or absent (TD-214).
- **pickable** — of a ledger entry: not blocked, which is derived and never written (design §4.4 *Repo facts*, cadence §2.4, TD-223): nothing in its `Blocked by:` still holds it, and no open entry names it in `Part of:` (TD-1129). What holds is design §4.4 *Pickable is derived*'s list: an entry named that is open or found nowhere, a `decision (<person>)`, an `event (<name>)`, an `until YYYY-MM-DD` after today's UTC date, and a retired or unreadable item; an archived entry named, in this repo or another, releases only when it closed done (any Status word the reader knows but Superseded and Dropped, Open among them, or none) or was Superseded by a chain ending in one, and one archived Dropped, with a Status word the reader does not know, or with a broken chain keeps the block (TD-2961). Whether a given worker may take it is its lane's kind and owner words. On the kind bar and `ao repo`'s first line, *pickable* counts the builds a session can take now (design §4.4 *Whether a session can take an entry is one answer*, TD-3417). *Not:* the `**Pickable:**` header line, retired. — *proposed* 2026-09-28.
- **Sessions page** — the home page, `/`: the card grid of every session, grouped project → repo → team (design §4.5 screen 1); Not: *the Org page*, its name until 2026-10-18 (TD-900) — in older text that is this page.
- **Queue** — the person's page of **cards**, one per effort, ranked by the person (design §4.5 screen 12, §4.4 *The Queue*, TD-748): where a TD is, and whether the org works what the person thinks matters first. *Not:* the Inbox, which keeps what names no TD (*designed, not built*, design §4.5d, TD-3902: what names no entry and needs the person stands at the head of the Queue); nor a message queue.
- **card** — on the Queue, one connected component of the open ledgers' `Blocked by:` and `Part of:` ids, across repos and teams, with no exception: an entry and everything it joins, headed by its **top entry** (the open root parent with the best key, else the design the rest follow, else the entry with no open blocker); a large card may be headed by another entry (*designed, not built*, design §4.9i *What a card is for*, TD-4737) and has a **title** of its own, written by the explainer (*designed, not built*, design §4.9i *What a card is for*, TD-4736). *Not:* a session's card on the Sessions page, which is a session's.
- **kept card**, **loose card** — on the Queue, where an item that needs the person draws when no open card holds its entry (design §4.5 screen 12, TD-1453): a *kept* card is the completed card its entry is on, drawn as a card at the head of Recently completed while the item is open; a *loose* card is made for a ref no card holds (an unread repo's entry, an id found nowhere), keyed by the item's entry ref, else by its PR when it names only a PR tied to no entry and drawn at the end of In progress. *Not:* an open card, which the ledger makes.
- **what was done** — a finished entry's summary for the person: a few plain sentences in the archived entry's `What was done:` section, written by the session whose pull request closes it (design §4.5g; *designed, not built*, TD-3745). *Not:* the `Resolved:` line (where the lasting content is), synopsis (a design's page, written before it is built). — *proposed* 2026-12-25 (the designer).
- **Completed** — `/completed`, the page of every finished entry of every repo, found by words, repo and date (design §4.5g; *designed, not built*, TD-3745). *Not:* Recently completed (the Queue's group, a month at most). — *proposed* 2026-12-25 (the designer).
- **part** — a ledger entry that names its one parent in **`Part of:`**, in the same ledger: a design's build or live check, or a feature's subtask (cadence §2.4, design §4.4 *Rows*, TD-1129). Its parent is not pickable while it is open and archives with the last of its parts (§4.9c); on a Queue card it hangs under its parent, the only thing indentation means. *Not:* a blocker, which is named in `Blocked by:` and drawn as *after TD-n*; nor a *slice* of one entry's work.
- **rank** — the person's order of the cards, which is the pick order by convention (design §4.8): a key per entry, its line in the rank file (`docs/ledger/rank.yml`, named from the ledger's path) when the person has moved its card, else implicit from Priority, Type and id. *Not:* Priority, which still orders every card the person has not moved; nor the order Up next is drawn in, where the repos take **turns**: every repo's 1, then every repo's 2 (design §4.5 screen 12 *The repos take turns*).
- **Waiting** — of a Queue card: nobody can pick it now and the person is not what holds it up — every open member that is not the person's own waits on a date, an event, settling, a live build or something past the org's reach (design §4.4 *Waiting*, TD-909). Unnumbered, it does not move, and draws what it waits for where Up next draws the number. *Not:* the status word *waiting*, nor *Waiting on them*, an answered question in a card's Read.
- **Decide / Do / Read** — the three things a Queue card can want of the person (design §4.5 screen 12 *Three wants*, TD-909): **Decide** a question, a steer, a `decide` or `look` board line or a `decision (paul)` entry; **Do** an `Owner: paul` entry that waits on the person (`decision (paul)`), an `act` board line (TD-1066), or a red PR nobody holds in a repo no team services; both amber and counted on the card's pill. **Read** is everything else attached, folded and counted nowhere. What the person does about them is **Answer**, **Start session** or the **⋯**. *Not:* the Inbox's five section names, which stand on the Inbox.
- **stalled** — of a Queue row: held by a holder that has stopped (idle five minutes with nothing it waits on, or `stalled?`; design §4.4 *When a holder is stuck*, TD-3380), or a red PR nobody has held for a day (never one whose entry waits for the person, a date or an event: design §4.4 *A pull request whose entry waits is no work order*, designed, not built, TD-3762); the techlead's to clear, asking the person for nothing (design §4.4 *The Queue*). A holder waiting on a restart only the person can press reads the restart's words instead, *restart wanted · early* and the like (TD-1856). *Not:* the `stalled?` state of a session (design §4.2).
- **for you** — two readings of a ledger entry. As its **page kind** (`for_page`): blocked by `decision (paul)`, so there is an answer to give; an `Owner: paul` alone holds nothing (design §4.4 *Repo facts*, TD-367, TD-1375). As a **count** (the kind bar, `ao repo`, the Repo page's For you column): an entry whose next move is the person's, that one or one they own that nothing holds (design §4.4 *Whether a session can take an entry is one answer*, TD-3417). *Not:* a decision a session owes — the designer's alone makes the entry *design* (beside an open id, *blocked*); no `decision (anchor)` is written since the anchor seat is retired (TD-418); nor the Queue's and the Inbox's numbers, which count what asks the person something. — *proposed* 2026-10-07.
- **person's step** (*yours to <verb>*, a card's *yours*) — an open entry the person owns, its `Owner:` one of the person's owner words (the home's `paul`, or the cadence's generic `person`), that nothing holds and nobody has started: no decision, no open blocker or part, no wait, no claim or PR. It reads *yours to design*, *yours to start* and so on where it would read *ready*, in indigo, and its card's status is *yours*: the person's own move, nothing asked and nothing counted (design §4.4 *The card's status*, TD-1920; designed, not built, TD-1951, and until then such an entry reads *ready*; its indigo designed, not built, TD-1952). *Not:* *for you*, an entry the person must answer (amber), nor *waiting, then yours*, a question held until open work closes (teal).
- **under way** — of a ledger entry, as a **count** alone (the kind bar, `ao repo`): nothing holds it, but its work has begun, so no session is offered it afresh: an open stage record names it, or an open pull request that is a draft, held by a session, a job's or another login's is its work, or a live session has claimed it (design §4.4 *Work already begun is counted apart*, TD-3417). *Not:* the Queue's *In progress*, a card one of whose members a session claims; nor *TDs in motion*, what a team's members hold now. — *proposed* 2026-12-22.
- **blocked** — of a ledger entry, the page's kind for one whose `Blocked by:` holds anything but a `decision (…)` — an open id, a cross-repo or unreadable one — whatever its `Kind:` (design §4.4 *Repo facts*, TD-418). It is tested right after *for you*, so a designed entry waiting on its build is blocked, not the designer's. As a **count** (the kind bar, `ao repo`) it also holds an entry that settles, waits on a date or an event, or needs a team, a live check whose build is not live among them (design §4.4 *Whether a session can take an entry is one answer*). *Not:* not pickable, which a decision alone also makes. — *proposed* 2026-10-08.
- **live check** — as a page kind: an entry with `Kind: live-check`, its build live or not (design §4.4 *Repo facts*, TD-418); a live one is still taken by a `free-pick` lane and listed among `ao repo`'s pickable rows (§4.9b). — *proposed* 2026-10-08.
- **waiting** — the pill of an `idle` session that needs a person or another session: an open `ask` or `steer` to the person whose `about` names a reference, or a seat holding its ask for its claim's PR (design §4.2 *Waiting*, §4.5, TD-418, TD-734). Read on the view; the state stays `idle`. *Not:* an open PR of its own that no reader holds (that author reads `idle`, TD-734); `ao wait`, which holds a turn open, so that session reads `working`. — *proposed* 2026-10-08, narrowed 2026-10-15.
- **working on its own** — an `idle` session drawn with the green *working* pill because a subagent of its own is live (`subagents` above zero, one of its hooks within `STALL_AFTER`): *working · 2 subagents* (design §4.2 *Working on its own*, TD-734). The state stays `idle`. *Also:* a background shell task (`shells`, read from the process tree, *working · 1 shell*, TD-761). *Not:* an idle author with an open PR and nothing running. — *proposed* 2026-10-15.
- **shell mark** — *1 shell for 2h 21m* beside the pill of an `idle` session whose background shell has run past two hours, when it no longer reads *working* (design §4.2 *A background shell task*, TD-3584; *designed, not built*, TD-3809). A mark, never a pill or a state. *Not:* *working · 1 shell*, a shell inside the two hours. — *proposed* 2026-12-23.
- **own-lane count** — on a member's card, inside its state pill: what `lane_matches` takes for its own `lane`, among the entries nothing holds and the work orders, that no live record holds, `n/k` where `k` live records of the team carry the same set of lane words (design §4.4 *In a team's lanes*, §4.5a *card: compact*, TD-418). Rule 6's count, so it may differ from the kind bar. — *proposed* 2026-10-08.
- **alert** — something that has stopped until the person acts and is on no entry's card: a row under **Alerts**, the first
  section of the Queue. All a phone is told of is an alert or on a card (design §4.5d; *designed, not built*, TD-3902). *Not:* an entry's
  question, which is on its card. — *proposed* 2026-12-24.
- **Also for you** — the Queue's second section: what else needs the person and is on no entry's card, a red pull request
  in a repo no team works among them (design §4.5d; *designed, not built*, TD-3902). — *proposed* 2026-12-24.
- **Notes** (the page) — what needs nobody: notes, answers given for the person, what waits on a session, the home's own
  record (design §4.5d; *designed, not built*, TD-3903). It holds the board's **notes** and more. — *proposed* 2026-12-24.
- **snooze** — of an Inbox row or a board item: the date it comes back on, and nothing more — the row keeps every control its kind has in the Inbox's *Snoozed* fold, and a press there answers (design §4.10 *Snooze*, TD-371). *Not:* a hiding place; **Unsnooze**, retired 2026-10-07. — *decided* 2026-10-07 (Paul).
- **in a team's lanes** — of an open entry: taken by §6 rule 6's `lane_matches` for the `lane` of some record of the team (design §4.4 *In a team's lanes*, TD-357). The Repo page's lanes line, the team card's lanes *i* (TD-418) and `ao repo`'s first line count it beside the repo's *pickable*, whose rest is counted by owner; *pickable* stays the repo's word, this the team's. — *proposed* 2026-10-06.
- **stopped by a fault** — of a started team: the home has failed to read what it needs to work the team, or to write anything for it, on three
  passes running and for ten minutes, so the home starts and merges none of its entries (design §4.9d *A started team whose entries the home cannot work*; *designed, not built*, TD-4597). The started mark stands, and it ends by itself. *Not:* **unserved**, a repo that
  lacks a piece; *cannot run*, a team with no login for a model. — *proposed* 2026-12-29.
- **over its line** — of a team: one of its balance lines is crossed (design §6 *Balance*, TD-177). On a switched team (design §4.9d *Holds new work*, TD-2540) the lines are two, more open pull requests than `n` or the oldest open longer than `d`, and the team is read while it is started, with or without a live session; while the mark stands the home offers it no entry that has no stage record yet, and an entry already in a stage carries on through its stages, its merge and its questions (its stage's session's claim on that entry is not refused; an unattended member's other new claim is, as §6 says). On the first shape a third line, the reader's queue past its bound, also crosses it, only a team with a live member is read, and its unattended members take no new claim until it clears. *Not:* the usage gate's line, which is a profile's and pauses. — *proposed* 2026-09-29.
- **work waiting** — a wound-down team whose lanes gained entries since its members declared (design §6 rule 8, TD-214): the home's `work_waiting`, the home's own start when `teams.<team>.on_work` is `start` or absent, an Inbox row under `ask`; a team that runs on has work waiting for its finished members alone (TD-466). — *proposed* 2026-09-28.
- **profile** — `(adapter, account, model)` a session runs under (design §4.2a). — *proposed*.
- **grant** — a capability on a session record (the field is `capabilities`; prose says
  *grant*). **`control`** is the one that lets a session act on its members, so one word names the
  whole authority mechanism: the `control` grant, the `controllers` list, `ao control`. The one other, **`permit`**, is the director seat's or a repo's
  prompts seat's: it answers an unattended session's permission prompt and nothing more (design §4.8 *Grants*). *Not:*
  `orchestrate`, now an unknown grant (TD-107). — **decided** 2026-09-16 (Paul); renamed 2026-09-17
  (TD-055 step 3).
- **home** — the one checkout an agent lives in; **reach** — other repos a project lets it read or
  change without moving it. *reach* means only that: a manager's members are its *members*, not its
  reach. — *proposed*.

## Machinery

- **host** — a machine sessions run on. — *proposed*.
- **host agent** — the per-host daemon (`shiftlead-agent`, `sessionorc/agent.py`): the only
  process that creates, kills or types into `ao-*` tmux sessions (invariant 1). Always written in
  full; never shortened to *agent*. Command and module names are unchanged. — **decided**
  2026-09-16 (Paul).
- **room** (on a host) — whether a host may take one more session the home starts on its own, tested inside `create` on that host as it starts: one more session within `scale.live` (its live count below the cap, or at it with an extra seat the eviction closes), and memory for one more above 20% free, and its temporary disk not in a full spell (design §4.9 *Room on a host*, §4.6 *A full pool stops every command*, TD-2512). A start with none waits; the person's own never does. *Not:* a team's numbers (`at_once`, `most`), which hold beneath it. — *proposed* 2026-12-04.
- **UI host** — the machine running `shiftlead[ui]`. — *proposed*.
- **code checks** — what agent-cadence's recommended lint rules find in a repo's code, and the precheck, commands and tests it lacks, as `ao repo checks` and the Repo page's line say them (design §4.7 *The state of a repo's code*; designed, TD-3453). *Not:* the missing seams, which are about how ShiftLead reads the repo; nor a pull request's checks. — *proposed* 2026-12-25.
- **unserved** — a registered repo that lacks what ShiftLead requires of it — agent-cadence's tree (at or
  after the oldest commit the build reads), its gate, or a ledger that parses — so the home runs nothing
  of it but its readings, *Pull* and, for an older tree, *Sync*, and its Repo page names the lack and
  the cure, `ao repo add <path> --adopt` or, for an older tree, the sync (design §5 *The seams*). *Not:* a repo without agent-cadence served by fallbacks, which no longer exists. — *proposed*
  2026-10-25 (TD-1009).
- **home** (host agent) — the one host agent that holds the org's session graph and mail; kmaster
  on Paul's machines. *Not:* hub, master, server. — **decided** 2026-09-16 (Paul, design §4.4a).
  (The *home* of an agent — its checkout — is a different, older sense; say *home host agent* when
  the context could mean either.) *Several homes on one repo*: each its own host agent, sharing only the repo's
  origin (design §4.4c, TD-2033; each home's file and a team belonging to one home are built, TD-3956, and two
  writers on one branch, TD-3957, and one home doing the shared work, TD-3958; what live sessions hold is told across
  homes, TD-3959; one home promotes a live copy that is one for all, TD-3971; an entry waiting on a press is freed by the
  home the press was made on, TD-4141; the homes on the Repo page, the take-over and a second home's Start, TD-3960).
- **shared work** — what a repo needs done once whatever its teams: board answers, pull requests nobody holds, the
  sweeper (until TD-4413, from which each home fills its own, design §4.4d *The chores, one by one*), sync merges, the
  daily gate sweep (but for waits another home's own log answers), a rank place for an entry that has none, untagged
  entries handed to a tech lead, the tidy of closed records, the live tag, the promote where one live copy serves all,
  and whatever no rule gives to a home. With several homes on a repo, one of them does it (design §4.4c *Work that
  belongs to no team*). With several people on the repo it is to pass to another person's home by that person's press alone
  (design §4.4d, TD-4163; *designed, not built*, TD-4414). — *proposed* 2026-12-24 (TD-2033).
- **the home's person** — the name on a repo's `People:` line that a home's pages, answers and questions go by; with
  several people on one repo, each home has its own (design §4.4d *Whose home it is*; *designed, not built*, TD-4410).
  *Not:* the account, which is the code host's sign-in and decides whose pull request it is. — *proposed* 2026-12-27
  (TD-4163).
- **node** — any other host agent: keeps its host's tmux, pty and hooks, and dials the home. —
  **decided** 2026-09-16 (Paul, design §4.4a).
- **sandbox node** — a node in a microVM the home makes with Docker Sandboxes, where agents hold placeholders and not
  the secrets, and reach only allowed hosts (design §4.4a *A sandbox node*; *designed, not built*, TD-3270). *Not:* a
  container node, which shares the home's kernel and holds its tokens inside. — *proposed* 2026-12-24.
- **code host** — the site a repo's pull requests live on: GitHub, GitLab, Bitbucket, Gitea; read from the origin's address and agent-cadence's `forge` setting (design §4.10 *Which code host a repo is on*; *designed, not built*, TD-4114). Pull requests are read on GitHub and GitLab alone (§4.4 *Which code hosts are read*). A flow finishes on GitHub, and on GitLab once TD-4474 is built (§4.9c *A flow on GitLab*). *Not:* host (a machine ShiftLead runs on). *Also:* forge, its name in code and in the setting. — *proposed* 2026-12-25 (the designer).
- **reference** — how text names work for the person: an entry `TD-n` (`<repo>#TD-n` across repos), a pull request `#n` (`<repo>#n`; GitLab's merge request `!n`), never a message id; the UI's renderer draws each as a link it makes itself, `a.reflink` (design §4.10 *How work is named in text for the person*, TD-2418). *Not:* link (a node's connection, below), and a markdown link, whose target the text carries. — *proposed* 2026-11-28.
- **link** — a node's one long-lived connection to the home (`shiftlead-agent link`, over ssh). —
  **decided** 2026-09-16 (Paul, design §4.4a).
- **address** — `<id>@<host>`, a session's org-wide name; a bare id means the record's own host. —
  **decided** 2026-09-16 (Paul, design §4.4a).
- **adapter** — the per-tool code that knows how a tool reports state and takes input (design
  §4.3). — *proposed*.
- **hook** — a tool's own event callback (Claude Code's `Stop`, `PreToolUse`…) that reports
  state to the host agent. A state from a hook is `hook` confidence; one read off the pane is
  `scraped`. — *proposed*.
- **transcript** — the tool's own record of one conversation (Claude Code: one JSON object per
  line under `~/.claude/projects/`), located and rendered by the adapter (design §4.3
  `transcript_path`, `read_transcript`), read on the Transcript page and by `ao transcript` (§4.5
  screen 9) and never copied off the host that holds it. Not the run log, which is the pane's output.
- **anchor session** — the first agent in a checkout; every other concurrent agent works in a
  worktree (invariant 2). — *proposed*.
- **anchor seat** — **retired** 2026-10-15 (Paul, reversing TD-381; design §4.9b *No anchor seat*): a seat that ran in a repo's main checkout and took the lane `anchor`. Its jobs went to the grinders' pick list, the designer and the person, and no seat runs in a main checkout. *Not:* the **anchor session** (above), which is unchanged. — *proposed* 2026-10-07 (the designer); **retired** 2026-10-15.
- **tick** — one pass of the host agent's own loop: derived reports, policies, the doorbell's
  next check. *Not:* a manager's loop (that is a *round*), pass. — **decided** 2026-09-16 (Paul),
  matching the code.
- **policies** — the host agent's rules that act on unattended sessions (usage gate, stall; design §6;
  the run window is *not built*). *Not:* supervisor. — *proposed*.

## What a session does

- **turn** — one cycle of work, from input to settling (design §4.3). A session outlives many
  turns. — *proposed* (TD-047).
- **send** — the act of pasting text into a session and pressing Enter. To an idle session it
  **starts a turn**; to a working one it **steers** the turn in flight. — *proposed* (TD-047).
- **round** — one iteration of a standing manager's loop: read status, act, end in `ao wait`.
  "The round ends in `ao wait --timeout 3540`; mail wakes it sooner." *Not:* tick. — **decided** 2026-09-16 (Paul).
- *nudge* — **retired** 2026-09-16 (Paul): a controller's send is a **send**. §4.10 splits send
  (control) from message (mail), and a third verb blurred it.
- **wrap up** — ask a session to finish and stop, with the fixed wrap-up prompt. — *proposed*.
- **kill / close / forget / resume** — kill ends the tmux session; close is the person's "done"
  (kill + reap worktree); forget removes the record; resume continues a tool conversation in a
  new session. — *proposed* (design §4.5a).
- **states** — `working`, `idle`, `needs-you`, `limited`, `stalled?`, `exited`, `closed`,
  `unreachable`, `scheduled` (design §2). — *proposed*.
- **limited** — of a session: a limit holds it, whichever limit (design §4.2 *Limited by your line*, TD-3207, 2026-12-14; the Queue's row built by TD-3209; the session pill and the team header's mark *designed, not built*, TD-3210, TD-3211). The state `limited` is the tool's own limit (a cap, or the tool's limit message); an `idle` session the usage gate paused, with none of its own work live, is drawn *limited · 80%*, the line it crossed after the word, its state still `idle`. On the Queue a row whose every holder a limit holds reads *limited*, never *stalled*.
- **killed (an ending)** — of a session: its process was ended by a signal nobody in shiftlead sent (the kernel's OOM
  killer, a stray `kill`), read from tmux's dead pane; the record is `exited` and its ending says *killed*. The
  person is told once per incident, with the sessions whose tmux session vanished (*pane gone*), but not of their own
  quit (a hangup, an interrupt, or the tool's own exit at the composer). *Not:* a state, nor a Kill press, which reads
  *killed by you* (design §4.2 *A session the machine ended*, TD-2641). — *proposed* 2026-12-03.
- **unattended / interactive** — whether policies (usage gate, stall; the run window once built) may act on a
  session. An interactive session is never acted on by another session (invariant 5). —
  *proposed*.
- **the person's own session** — a session the person started by hand (`by_person: true`: `ao new`
  or `ao shell` outside any pane or in the person's own shell, the New session form, Add entry's
  **Open a session**, **Open shell here**, **+ Session ▾ Shell**; never a supervised start or a Restart), still interactive and holding no seat, whoever leads it now. With no `controllers`, it may mail
  any record with an agent in any kind, whatever its team or project, and be replied to, its mail
  marked `[person-session]` (an instruction on what to do or avoid binding like the person's own);
  with a controller, only another such session (design §4.10, TD-1042, TD-1116). *Not:* a session a session
  or a team start made, even an interactive one; the person's own shell (§4.8) is one, which may send
  on that edge but is never mailed. On a host that carries no person (`person: false`) none is: no
  session or shell there is the person's own, `by_person` or not (design §4.4a *A node that carries no person*,
  TD-2839, TD-3015). — *design 2026-10-26, TD-1042; widened 2026-10-27, TD-1116; narrowed 2026-12-16, TD-3028*.
- **supervised** — a session someone chose to keep running, one started with a time, or one the home made itself: `ao team start` marks every member and seat, `ao new --supervised` marks one by hand, a start given a time (`ao new --unattended --at`, the New session form's **At**) is marked because the tick starts it (design §6 *Start time*), and the home marks each stage's, audit's and job's session it starts and each built-in seat's and the director's record it writes (design §4.9c, §4.9d). §6's *Keeping a team running* restarts, fills and nudges only sessions so marked (and `unattended`), and since the cut-over only the built-in seats and the director among them (§4.9e): a stage's, an audit's or a job's session that is lost is offered again, never restarted by those rules (a move down its login list, §4.9e, and a person's **Restart** still replay it), and the mark is what gets its permission prompt the director or the prompts seat to answer it. **The person's own session** (above) is never supervised: one a person starts with a time or with `--supervised` is not one of those. — *design 2026-09-22, TD-103*.
- **run-only member** — a member a person starts from the New session form (or `ao team add`) on one of a team's member lines, for the team's current run only: one of its crew until the team winds down, then marked `run_ended`, so it is never replayed (design §4.9 *A member started from the form*, TD-1149). *Not:* temporary member. Its kept counterpart is a **size** one higher.
- **size** (a team's) — how many sessions one member line runs, a setting in `settings.yml` (`teams.<team>.size`) over the definition's `count:` (design §4.9 *A team's size*, TD-1149). On td-max it is the floor, and `max` the ceiling.
- **td-max** — a team setting, `max:` beside `size:` (`teams.<team>.max`), under which a worker line or an `asks` seat runs **extras** past its size when work arrives and every session it has is busy, and goes back toward its size when the work runs out; on by default for teams defined after it, the size the floor and `max` the ceiling, drawn as a range (*grinder-ao 3–6*) (design §4.9 *Scaling with the work*, §6 rules 3 and 14, TD-1529). *Not:* a flow, which is the path an entry takes; a **pool**, which is a fallback, never capacity. — *proposed* 2026-11-07
- **extra** — a session td-max may run past a line's or seat's size: a record of its own, written held (closed with no pane) at a team's start and filled when its line or seat is short of hands — a seat's at the send, a worker line's at the event — then closed back to held: a worker's when it declares out of work, a seat's only when its slot is needed (design §4.9 *Scaling with the work*, TD-1529). *Not:* a **run-only member**, which a person starts and which ends with the run; a pool's member. — *proposed* 2026-11-07
- **early** — of a wanted restart: declared inside `RESTART_EARLY` of the run's start with nothing new reported `done` (design §4.9a *Inside the ceiling*, TD-245), or repeating what its last run reported or claimed and left (`repeat`): nobody acts on it, the person does. A short run with new merged work is not early; nor is one that pushed a commit since its start (*not early: pushed <sha> this run*, never the *three runs running* repeat, though a repeat of an entry an earlier run reported `done` stays early; §4.9a *A pushed commit is new work*, TD-1900), or one whose context reading is over its bound, the home having sent it away (*not early: context over its bound*; §4.9a *A run past its context bound is not early*). — *proposed* 2026-09-30.
- **restart** (a person's) — the press that puts a supervised member back into its team's run: closed if still there, replayed from its launch record unattended, its restart marks and count cleared (design §6 rule 2 *A person's restart*, TD-246). *Not:* Resume, which brings a session back attended under the person. — *proposed* 2026-09-30.
- **finished** — of a member: it declared *out of work*, is idle, exited or closed, and is not *waiting* (TD-271) (design §4.9a *Finished means declared, not gone*). Of a team: the home's reading that every unattended live member that is not a seat and not the manager is finished, no restart is wanted, the seats are idle or gone and the manager is idle (design §6 rule 9, TD-240) — read from the records each tick, never a manager's word. — *proposed* 2026-09-29.
- **concluded** — the team card's word for a live team the home reads as finished: its sessions are still there, idle, and its one control is Start (design §4.5a *team groups*, §4.9a *A person's Start on a concluded team*). *Not:* wound down, which is a team with nothing live. — *proposed* 2026-09-29.
- **waiting** — of a live member: the person inbox holds an open `ask` or `steer` from it that names a reference; it is not finished, whatever it declared, until the answer or the bound (design §4.9a *Waiting is read, never declared*, TD-271). Read from the person inbox each tick, never declared and never a state. *Not:* out of work, the member's own word about its lane, which may stand beside it. — *proposed* 2026-10-02.
- **unseen** — of an interactive record: a turn of it ended after the person last looked (`turn_at > seen_at`; a visible Focus not under automation, or a control used on its card, sets `seen_at`). A **mark** beside the pill, never a pill or a state, so a session can be *working* and unseen (design §4.2 *Unseen*, TD-1222). Never on an `unattended` record. *Not:* *finished* (a declaration, §4.9a); *idle · unseen*, the composed pill it replaced. — *proposed* 2026-10-29.
- **out of work** — a session's own declaration that its role's test finds nothing left
  (`out_of_work`, design §4.9a). **Wind down** — ending a team's run, its members finishing what they hold:
  the presser's word that the team ends — the page's press, `ao team stop` without `--now` (the person's, or a
  manager's own), or a container's `--wind-down` — after which the home closes each member once it settles; and the
  host agent's tick winds a team down itself once every member declared *finished* and that reading held for
  `FINISHED_SETTLE` (§6 rule 9). On a switched home it **clears the team's started mark**: the home starts no new
  session, each running one ends its stage, and the team reads *Stopped · n finishing* until they end; the stop time
  is the harder stop (design §4.9a *A wind-down closes its members*, §4.9d *Start and Wind down*). — *proposed*.

## Reporting and mail

- **report** — what a session declares about its work on its own record: **progress** (per
  reference) and **findings**. Addressed to nobody. — *proposed* (design §4.8).
- **message** (**mail**) — an attributed entry delivered to a recipient's **inbox**, never typed
  into a pane (design §4.10). Kinds: `note`, `ask`, `steer`, `reply` (an `ask` to two or more controllers with `--cites` is what `conflict` was until TD-462). The sender keeps its own
  copy in its **outbox**, which is where the marks it must see live. — *proposed*; built 2026-09-17
  (TD-052 step 1).
- **orphaned question** — an open `ask` or `steer` to the person whose `about` names a reference
  and whose asker's record was closed, forgotten or cancelled: it stays in the Inbox, a `steer`
  among them lapses to its default at its bound as any `steer` does (work for the asker's team),
  and the person's answer is written on the repo's board and mailed to whoever holds the reference. The asker's name coming
  back adopts it. A question with no reference closes `asker_gone`. — *designed* 2026-09-28
  (design §4.10 *A question about a reference outlives its asker*, TD-213) and *built* 2026-09-28 (TD-215, TD-216).
- **person inbox** — the host's inbox for the person; sessions reach it with `ao msg person`, a
  person reads it with `ao inbox` outside any session. — *built* 2026-09-16 (design §4.10, TD-052 step 2).
- **fold** (of a `system` note) — a note the home writes to the person takes the place of the one before it about
  the same matter (its **fold key**, a team, an entry, a repo or an account), carrying how many it stands for,
  instead of adding a row; the older one goes to the archive. *Not:* a section's fold on a page (FYI's, the Snoozed
  fold), its disclosure. — *proposed* 2026-12-03 (design §4.10 *The person
  inbox sheds its own*, TD-2593; built by TD-2640).
- **archive** (of the person inbox) — where an FYI nobody dismissed goes 7 days after it landed, and what a fold
  or the `system` cap moves out: monthly files, each kept 90 days past its month's end, read with
  `ao inbox --old`, and one entry opened by its id on the message page. *Not:* the ledger's or the
  board's `archive/`, which hold closed entries and items. — *proposed* 2026-12-03 (design §4.10 *The person inbox
  sheds its own*, TD-2593; built by TD-2639).
- **thread** — a root message and every `reply` chained to it. — *proposed*.
- **kept work** — the commits and changed files a finished session left on no remote, saved by the disk sweep as one file under the home before the session's scratch goes (design §4.6 *An ended run's git work is saved, not kept in place*, TD-3856).
- **full spell** — the time a host's temporary disk is too full to start a session on (`ao disk`'s 90-day record also counts other watched pools' spells, `/tmp`'s among them, which hold nothing back): from under 5% free until 10% or
  more (design §4.6 *A full pool stops every command*, TD-3383, TD-3460). At nought no command starts at all. On a large disk that
  is not a `tmpfs` it runs from under 2 GB free to 4, while commands still start (TD-3855). *Not:* a *low*
  pool, which the person is told of earlier, while commands still run.
- **wake** — a turn that mail caused: a doorbell starting one, or `ao wait` returning on mail.
  **Wake budget** — how many wakes a session may take in a rolling window. — *proposed*; the `wait`
  half and the budget (unlimited until step 6) *built* 2026-09-16 (TD-052 step 3); the doorbell *built* 2026-09-20 (step 7).
- **bound_hit** — the mark the home writes on a thread when its exchange bound refuses a send;
  every participant's card and `ao` replies show it, and a person's message clears it (design
  §4.10). — *proposed* (2026-09-16).
- **reachable** — the moment the host agent may decide a wake for a session: hook-confirmed
  `idle`, or blocked in `wait`, and, across hosts, its node's link up (design §4.10, §4.4a). Distinct from the
  host state `unreachable`, which is the link being down. — *proposed* (2026-09-16).
- **doorbell** — the fixed line the host agent types into an idle agent's pane to say it has
  unread mail; carries a count, never a sender's text. The one word outside the two genres, kept
  as a proper name. — **decided** 2026-09-16 (Paul).

## Records a person reads

- **entry** — one piece of work, whoever does it and wherever it is kept: the one word the screens use for it.
  Beside it stand *for the team* and *yours* (who does it; see **person's step**) and *question* (what it needs the person to answer).
  Bug, feature or debt is a detail of an entry, never its name. In a repo it is a file of the ledger, and `TD-123` is
  its number, spelled out nowhere on a screen. *Not:* task, ticket, to-do, technical debt. — **decided** 2026-12-21
  (Paul); the screens that say otherwise are TD-3505.
- **short name** — the letters a repo puts before its entries' numbers, `SL` in `SL-3505`, kept in the repo's own
  ledger (design §4.4 *An entry's id carries its repo's short name*). A repo that names none uses `TD`, and older entries
  keep the letters they were filed with. It labels a number and identifies no repo: two repos may have the same one.
  In the ledger's file and the code it is the *prefix*. *Not:* project key, code. — **decided** 2026-12-21 (Paul,
  TD-3506; the home and `ao` built by TD-3604, the screens by TD-3605).
- **step (`step (<person>)`)** — a gate on a ledger entry: something the person has to do before the entry goes on, or,
  as its **last step**, before it is finished (design §4.4b). *Yours* on a screen.
  *Not:* a stage, or a question, which is `decision (<person>)`. — *proposed* 2026-12-22.
- **note** (of the board) — in a moved repo, the one kind of thing a board holds: what the person may want to know,
  with nothing to do and no number (design §4.4b). — **decided** 2026-12-21 (Paul).
- **Not yet** — of an entry's question or step, in a moved repo: the person puts it off, for 30 days or to a day they
  pick. It stays on its card, reads *you said not yet, asks again <date>*, can be answered at any time, and needs them
  again on that day; its state is `waiting` (design §4.4b). *Not:* a **snooze**, which
  is an Inbox row's, or hidden. — **decided** 2026-12-23 (Paul).
- **moved repo** — one whose ledger declares `Ledgerboard: 4`, so what needs the person is on its entries alone
  (design §4.4b *How a repo moves*; this repo's move is made, TD-3601). — *proposed* 2026-12-22.
- **board item** — one file of the board: a question or a small step for the person, with a `Due:` date and no number.
  A word for sessions, files and these docs; on a screen it is a *question*, or an entry that is *yours*. —
  **decided** 2026-12-21 (Paul), as *entry*.
- **board** — `docs/user_attention/`: items waiting on the person, one file per item (`<id>.md`, its id
  `YYYY-MM-DD-<8 hex>` and its reference `board:<8 hex>`), each with a `Due:` date; closed ones move under
  `archive/<YYYY-MM>/`, and `docs/user_attention.md` is a stub naming the directory (ledgerboard v3.0). A
  **board line** is an older name for one item.
  *Not:* attention list. — *proposed*.
- **work order** — a board item the person has decided (`Decided:` on it), listed by the repo reading
  as `board:<key>` in the `free-pick` lanes of the repo's teams (a design's answer, its `Context:` an open
  design-first entry's gate, in the `design-first` lanes, §6 rule 6, TD-1590) until a session closes it (design §4.4
  *Board write-back*, TD-380). — *proposed* 2026-10-07 (the designer).
- **filing PR** — an open PR, not a sync PR and not on a head the gate sweep's rule reads (`reports.sweep_of` or `lifts_of`: each such PR its own order), whose changed files are all the repo's ledger, its board or the board's archive:
  it files or changes entries and nothing else. One nobody holds a day after it opened is a work order
  `pr:<n>` in the grinders' lanes (design §4.4 *A filing PR nobody holds is a work order*, TD-1804). —
  *proposed* 2026-11-13 (the designer).
- **ledger** — a v2 directory `docs/ledger/` of one `TD-NNN.md` per entry, as shiftlead's is since TD-1195, or a v1 file `docs/technical_debt.md` (design §4.4 *Either layout*, TD-1143): known issues and deferred work as `TD-NNN` entries. —
  *proposed*.
- **Add entry** — the form, on every page, by which the person adds entries in their own words (**+ Entry**): with a repo
  named the words go to its techlead, with none they are sorted and approved first, and *Talk it through instead* opens
  an interactive session with the words in its composer, not sent. The page writes no file (design §4.9f *The form*).
  *Not:* drafter, as a role or a seat: the techlead seat drafts. — *proposed 2026-09-28; built as written by TD-3637*.
- **Entries to review** — the Queue's section of what the person added and the **sorter** proposes a place for, each approved,
  answered, fixed or dropped before any work starts (design §4.9f; *built by TD-3639*). *Not:* triage. —
  **decided** 2026-12-21 (Paul).
- **sorter** — the built-in seat that splits what the person added into entries and proposes where each goes. It runs with
  no tools, so it can only propose (design §4.9f *The sorting*; *Built by TD-3636*). A word for these docs and
  the Built-in seats page. — *proposed* 2026-12-23.
- **Personal** — the person's own private repo for what is no project's, whose ledger the home writes itself (design §4.9f
  *The Personal repo*). — **decided** 2026-12-21 (Paul).
- **intake** — the home's store of what was added and not yet sent: each **note**, as typed, and its **parts**, one for each
  entry to be (design §4.9f). On no screen. — *proposed* 2026-12-23.
- **rollup** — the list under the Sessions page's title: one row per team and per repo with no team (the repo's debt by kind, the members by state, the last work, the needs-you number), then a totals line of Agents, PRs and Needs you; Agents and *answer needed* over every session the page draws, *asked you* over every team's line, PRs over the live teams (design §4.5 screen 1, TD-924, TD-1203). — *proposed 2026-09-26*.
- **summary (team card)** — the three facets between a team's header and its members: the Repo facet, TDs in motion, Answer needed / Doing; the repo's line draws the Repo facet's two-row compact form only while no card of the repo shows the facet (design §4.5 screen 1, §4.9 *The Sessions page*). *Not:* dashboard. — *proposed 2026-09-26*; two facets **decided** 2026-10-15 (Paul, TD-722); three, the Repo facet first, **decided** 2026-10-28 (Paul, TD-1189).
- **TDs in motion** — the ledger entries a team's members hold, each with its **stage chip**: the stage of the team's current flow the claim is in — its holder's stage, or the review stage whose reader has its PR's unanswered ask — in that stage's name and colour, or a grey chip (the role's label, or *you*) where no stage applies (design §4.9c *A claim's chip is its stage*, TD-704); derived from the records, never declared. — *proposed 2026-09-26*.
- **answer needed** — a member waiting on a permission or a question standing in its pane: what stops a session now; the team card's facet of that name. *Not:* needs you, which is the wider word (the Inbox's section, the rollup's totals' *Needs you*: answers, board items, states stopped on a person); not asked you, a question in the mail. — *proposed 2026-09-26; prompts alone since 2026-10-06 (TD-353)*.
- **asked you** — a team's line for its members' open `ask`s to the person — *asked you · n · <age>* on the team card's Answer needed / Doing facet, linking the Inbox row, and on a rollup row, its count in the row's needs-you number and its menu opening the team's owed questions and each member's oldest ask; a question that waits in the mail, never counted as answer needed (design §4.5a *team card: Answer needed / Doing*). — *proposed 2026-10-06 (TD-353)*.
- **doing log** — the last fifty `ao doing` calls of a team, and each doer's newest five beside them (only for a doer with a call in the last 30 days), with time and caller, kept by the host agent for the Doing feed; the record itself keeps only the latest line (design §4.8). — *proposed 2026-09-26*.
- **Repo page** — `/repo/<name>`: the repo's group of the Sessions page expanded — its line and Repo facet, every servicing team's whole card — then **the board**, one column per stage of its team's flow (TD-900), one repo at a time (design §4.5 screen 11). *Not:* dashboard — no history beyond the window. — *proposed 2026-09-25, reshaped 2026-09-26 and 2026-10-15 (Paul, TD-722)*.
- **run log** — a session's recorded pane output from its first byte, or for an adopted session from its adoption, seeded with its scrollback (invariant 3). — *proposed*.
- **feedback report** — what `/shiftlead-feedback` writes in report mode, at an install whose person cannot push
  to shiftlead: its approved findings with the install's names the scrub knows taken out, which the person submits
  themselves as a `feedback report: ` issue on `ShiftLead/shiftlead`, and which a file-mode run at shiftlead's
  home reads beside its seats (design §4.7 *Feedback*, *Reports from other installs*; TD-1718). *Not:*
  telemetry: nothing is sent by the procedure. — *proposed* 2026-11-13 (the designer).
- **run window** — the hours unattended sessions would be allowed to work: *not built* (design §6 *Run window*, phase 3). — *proposed*.
- **setting** — a value the person turns without redefining anything: an account's reserve, a team's stop time, a schedule, the promote's `auto`, the person's own editor and terminal. Every setting lives in the home's `settings.yml` (design §5), written by the writers §5 lists: most keys through `set_settings`, and some by calls of their own (`set_reach`; the team page's and the Built-in seats page's) or by the person's hand; the Settings page (§4.5 screen 8), which writes through `set_settings`, is where most are turned. *Not:* definition, option, config. — *proposed* 2026-09-25 (Paul's line).
- **definition** — what a team, a repo, a host or a profile *is*: `org.yml`, `.shiftlead.yml`, `hosts.yml`, `profiles.yml`, edited by hand or by PR and shown read-only on the Settings page with where each comes from. *Not:* setting. — *proposed* 2026-09-25.
- **start time** — the instant a `scheduled` record's start falls due (design §6 *Start time*, TD-026): it becomes a session then, or later, once its account has room (*A start waits for its account*; *designed, not built*, TD-3810): set at `ao new --at` or on the New session form, moved by `ao at`; the stop time's twin. *Not:* schedule (a team's standing rule), start_at (the field). — *proposed* 2026-09-25.
- **schedule** — a person's standing press to start a team, kept in `settings.yml` under `teams.<team>.schedule` (design §6 *Schedule*, TD-026): today one shape, *at the reset* of a profile's window, carried out as a replay of the team's last start. *Not:* cron, timer, run window (the hours a schedule would keep a team inside; *not built*). — *proposed* 2026-09-24.
- **promote** — make a repo's `main` the live copy: for this repo, install main's head, from a worktree made for the run, into the live venv and restart the units (design §6 *Promote*, *A rollback* → *How it reaches `run`*; the hand-run pair in `docs/promote.md` is the one road that installs the checkout); for any repo, its `promote.run` (design §5 `promote:`, §6 *Promote*, TD-120). While main's head is still being checked, a person's press can instead promote the newest commit of `main` the home's precheck passed (`ao promote --green`, **Promote `<sha7>`**; design §6 *The newest green commit*, TD-2405), a forward promote that leaves no hold. A person's press (`ao promote`, the Inbox row) or the home's policy under `auto: true`; never an agent's, the anchor session's included (neither its press nor the hand-run pair), and the pair is typed by the person themselves, only where no press can reach it: a first install, a press that cannot run (the host agent does not answer, or neither the row nor `ao promote` runs; for a going back, `ao`), and, for another repo's `run`, a checkout on a node only (design §6 *Who runs the pair by hand*, TD-2435). *Not:* deploy (a repo's own word for its `run`), release, upgrade. — *proposed* 2026-09-24.
- **typed deploy** — a deploy only the person can run: the repo's `promote:` block gives the command they type (`typed`) in place of a `run`, and shiftlead shows it beside what has merged since what is live, or since the last release, and never runs it (design §6 *A deploy only the person can run*; *designed, not built*, TD-4718). *Not:* promote (the home's run, by a press or by `auto`), a copy installed by hand (a repo with a `run` whose person went round it). — *proposed* 2026-12-30 (the designer).
- **What goes live** — `/live/<repo>`: the completed entries a promote of the repo would make live, with a synopsis of each (here the row's *What was done* text, not a design's synopsis page), those merged since that have not passed their checks, and what the last promote brought (design §4.5e; *designed, not built*, TD-3975). *Not:* release notes (nothing is written for it), Recently completed (every repo's closes in a window, live or not). — *proposed* 2026-12-25 (the designer).
- **rollback** — a person's promote of a commit of `main` older than what is live (`ao promote --sha`, `--back`; design §6 *A rollback*, TD-212). It leaves a **hold**: the automatic promote starts nothing for that repo until a promote of main's head the person presses concludes (TD-1554: there is no Dismiss). *Not:* revert (a commit on `main` that undoes another; the cure a rollback buys time for), downgrade. — *proposed* 2026-09-28.
- **reserve** — the usage gate's setting (design §6, TD-100, 2026-09-22): what the person keeps back of a quota window for their own interactive work — a flat percent (`30` of a session window) or a percent per day (`{per_day: 10}` of a weekly one). Per account (the usage key `<adapter>:<account>` every profile on it shares; TD-1581, 2026-11-11), per window label, in the home's `settings.yml` (replicated to nodes, §4.4a). A team has none of its own (§6, TD-2544; *designed, not built*, TD-4293). The gate computes the **line** from it. On a **metered** account the reserve is an **amount** per window — money (`$5`) or tokens (`2M tok`) — that is the window's 100, read against the account's spend (design §4.2a, §6; 2026-09-25). — *proposed 2026-09-22*
- **line** — the percentage at which the usage gate pauses an account's unattended sessions (TD-1581): `100 − reserve` for a flat reserve, `100 − per_day × days left` (today counted whole) for a per-day one, so a weekly line rises as the week goes; on a metered window 100, the amount itself. Shown beside the number on the top bar's chip; a session paused at it carries the *paused · usage* mark, not a state. — *proposed 2026-09-22*
- **metered** — a profile billed per token: `billing: metered` in `profiles.yml` (design §4.2a, TD-128) — an API key, a hosted open-weights model, a second adapter billed the same way. Each turn is priced by the model that ran it, from the Settings page's Prices, unless the profile has one price of its own for every model (§4.2a *What a metered turn costs*, TD-4612; *designed, not built*, TD-4615). Its reading is the account's spend, summed by the home over `day`, `week` and `month` (§4.4), never a poll; its bound is an amount reserve (§6). *Not:* API profile, pay-as-you-go, budget (the word for the wake budget, §4.10). — *proposed* 2026-09-25 (the designer, #547; reconciled with Paul).
- **own server** — a login whose model runs on the person's own machine or network: `billing: own` in `logins.yml` (design §4.2a, TD-4319; *designed, not built*, TD-4440). It has no plan, no price and no reserve; its account is the server's address, it works on the home's own machine alone, and what limits it is `at_once`, how many unattended sessions may be there for a new one to start, and whether the server answers. *Not:* a metered login, a local login, on-prem (goal 9's word, used of the tool).
- **API-equivalent** — a subscription profile's spend as an estimate at API prices (design §4.4 *Spend per seat*, TD-818): the tool's own figure where it prices its turns (Grok Build), else the turns weighed at the person's weights (`spend.weights`), drawn `≈$`; never a bill, and read by no gate. *Not:* cost, bill (a metered profile's). — *proposed* 2026-10-17
- **seat ledger** — the home's record of who spent what (`seat_spend.json`, design §4.4 *Spend per seat*, TD-818): each turn of every profile charged to the record that spent it and the entry it was doing. *Not:* the account's ledger (`spend.json`, a metered key's bill). — *proposed* 2026-10-17
- **starved** — a team member idle with no claim, or declared out of work, while its own lane holds nothing it could pick (design §4.4 *Team shape*, TD-819). *Not:* idle with work (idle while its lane holds work: a pick problem, not a shape one). — *proposed* 2026-10-17
- **backed up** — a team's queue in a minute when it holds work and every sampled member of its stage is working, waiting or on its claim (design §4.4 *Team shape*, TD-819); *unstaffed* when no member of its stage is live. A seat with nothing waiting is *free*, never starved. — *proposed* 2026-10-17
- **command session** — a session running a predefined shell command. *Not:* command run (as a
  noun). — **decided** 2026-09-16 (Paul).
- *run N* — **retired** 2026-09-16 (Paul). One start of a team or brief gets no name and no
  number: say when it started ("started 09:00"). TD-042 already keeps numbers out of briefs; older
  board and ledger entries keep theirs.

---
- **rail** — the Inbox's left column of filters: the sections, the teams and the kinds as
  toggles, each with its count, and the find box (design §4.5 screen 6 *The rail*, TD-129). On a
  phone it is a chip row and a sheet. *Not:* sidebar, facets, tree. — *proposed* 2026-09-24
  (Paul's shape).

## Collisions with the tools' own words

- **agent / subagent** — a *subagent* is a helper a tool starts inside one shiftlead session, by the tool's own means:
  Claude Code, Gemini CLI and Grok Build each have them. A shiftlead session is never called a subagent. The *reader a
  session starts itself* is one (design §4.9c). The daemon is always *host agent*.
- **team / teammate** — Claude Code has its own agent teams and *teammates*. Write "Claude Code
  team" if that feature is meant; never call an shiftlead member a *teammate*.
- **session** — bare *session* is the shiftlead record. Say *tmux session* and *the tool's session
  id* in full when those are meant.
- **window** — tmux's word. shiftlead's *run window* (*not built*) is a time range and is always the compound;
  never say *window* bare for one.
- **turn, hook, worktree, branch** — deliberately aligned with Claude Code and git.

## Answered 2026-09-16 (Paul, after the Fable review)

1. **run** — keep *run log* and *run window*; *command session* for the noun; *run N* retired, a
   start is named by its time.
2. **tick** — the host agent's loop; a standing manager's loop is a **round**, and a manager on call's fill is neither.
3. **`orchestrate` grant** — renamed **`control`**; `orchestrate` was an alias until TD-107 removed it.
4. **nudge** — retired; it is a **send**. *supervisor* (→ manager, or policies) and *fleet* (→ org)
   retired with it, in prose and UI only.
5. **fleet** — retired, as above.
6. **orc** — only in product, package and command names; never a session or position. Also
   decided: **conductor → director**, and **doorbell** kept.
