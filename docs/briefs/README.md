# This repo's briefs

A file here is this repo's part of a session's brief (design §4.8 `{repo}`, TD-114): the package's template is filled
with it as *This repo's rules*, so it says only what this repo asks beyond the template, and where it disagrees with
the template it wins, except that it may add to the template's never-list and never take from it. A file is named
by the role the session runs in, in `.shiftlead.yml`'s `roles:` (design §4.9d *Where a switched team's repo rules
are named*, TD-2522). A rule every role needs is in `AGENTS.md`, not here. A brief names no run, no date and no stop
time (TD-042): the same file starts the session every time.

| File | Key | Given to |
|---|---|---|
| `builder.md` | `roles.grinder.brief` | a build stage's session, and a job's for board answers or a pull request nobody holds |
| `reviewer.md` | `roles.reviewer.brief` | a review stage's session, and a job's review |
| `auditor.md` | `roles.auditor.brief` | every audit run of the flow; one part each for the docs, tests, code, waste, friction and tools audits, the run telling which by its lane (`audit:<team>/<audit>`) |
| `friction-audit.md` | `flows.design-wise.audits.friction-audit.brief` | the run of the Friction audit, the repo's own added audit, as its brief; `auditor.md` is given beside it |
| `tools-audit.md` | `flows.design-wise.audits.tools-audit.brief` | the run of the Tools audit, the repo's second added audit, as its brief; `auditor.md` is given beside it |
| `designer-ao-1.md` | `roles.designer.brief` | a design stage's session, and a designer started with no stage (`ao new --role designer`) |
| `techlead-context.md` | `roles.techlead.primer` | the tech lead, as its primer (below); a designer reads it because `designer-ao-1.md` names it |

A stage's, an audit's or a job's session gets its file as the team's checkout holds it when the launch is made; a
seat's fill or a restart on the home gets it as merged, at origin's default branch. `tests/test_briefs_named.py`
holds that every file here but this one is named by `roles:` (a `brief:` or the tech lead's `primer:`), by the
`brief:` of an audit `flows:` adds, or by a named brief that says to read it, and that each file so named exists.

`techlead-context.md` is the techlead's **primer** (design §4.9b): the project in a few thousand words, an index and
never a source. `roles.techlead.primer` names it (design §4.9d *The tech lead's primer*, TD-2532), so it fills the
tech lead's `{context}`; the designer's brief also names it among its first reads. The pull request that changes the architecture, a standing decision or the merge rules updates
it; `tests/test_primer.py` holds its pointers to ones that exist.

**A session launched by hand.** Standing a team up is not here — run `ao team --skill` (TD-067). The one case it does
not cover is a *single* session launched by hand with `ao new`, in a role, from the main checkout (the session gets
its own worktree and branch, design §4.5a, New session "Where: new worktree"); the role's file here is filled in as
it is for a stage, and its *With no stage held* paragraph (`builder.md`, `designer-ao-1.md`) says what such a session does in
place of a stage's ending:

```
pdm run ao new -d ~/shiftlead -w builder-1 --unattended --role grinder --lane TD-n builder-1
```

`--lane TD-n` names the entry it builds: with no `--lane` the session takes the role's lane, `free-pick`, and picks
for itself, which is not what its *With no stage held* paragraph says it does. The usage gate pauses and resumes it as
any unattended session (design §6, `ao gate`), and `ao new --until <time>` (a clock time or `+8h`) gives it a stop
time, which no brief names (TD-026, TD-042).

**Membership (design §4.8, TD-036)** is the pitfall that comes with it. The `control` grant lets a session act on
other sessions; it does not say which. Each session's record carries the `controllers` that may act on *it*, and an
empty list means nobody may. A person's `ao new` sets no controller — there is no caller — so **every session
launched by hand that a controller is to act on needs attaching**, in the same step as the grant:

```
ao control <controller> add builder-1
ao status -v            # each session's `under:`, and the controller's `members:`
```

Skip it and the controller holds the grant with no members, which looks exactly like a broken controller: every
send it makes is refused, and its own log is the only place that says why. The one case that needs nothing is a
session the **controller itself** started — a session lists its creator from birth (§4.8).

Guardians' team is defined in its own repo (`guardians-devenv`, its `docs/briefs/team-setup.md`); the old
`guardians-orchestrator.md` is under `archive/`.

**A direction that must outlive a restart is not mail** (design §4.10 *Where a directive that must last goes*,
TD-1118). Mail dies with the record it is delivered to, and every stage's session is fresh; send the mail to tell it
now, and write the direction where sessions read:

| The direction | Where it lasts |
|---|---|
| a path to keep out of, or a rule for one role | a line in that role's file here (the table above), by PR |
| an entry to wait or stop | `**Blocked by:** decision (<person>)` with its `**Ask:**`, by a ledger PR (`agent-cadence run ledger.py ask TD-n --file <question>`, or `ledger.py new … --question <file>` for a new entry: the file holds `**Ask:**` (the question alone, in one line), `**Context:**`, `**Answers:**` and `**Lifts:**`, and the one write puts the gate with them; design §4.4 *Holding an entry is a decision on it*) |
| a condition on an entry | the entry's **Why** or **Fix** (`agent-cadence run ledger.py edit TD-n --section Fix --from <file>`, the whole section, since it replaces what is there) or its `**Blocked by:**` (`agent-cadence run ledger.py set TD-n --blocked-by …`) |
| a path to cross only after a read | the repo's `held:` paths in `.shiftlead.yml` |

`archive/` holds briefs no session is given, kept for the record and never started again: the first shape's
grinders' (`grinder-ao-1.md`, `grinder-ao-2.md`), manager's (`manager-ao-1.md`) and audit seats' (`docs-audit.md`,
`test-audit.md`), retired at the switch-over (design §4.9e; TD-2531); the `td052-step*.md` set, whose steps merged;
`td036-migration.md`, a migration never run because `ao team start` (TD-040) superseded it; and
`guardians-orchestrator.md`, a lead brief retired unlaunched on 2026-10-09 once guardians' team moved to its own
repo. A brief no role or named brief gives a session moves there.
