# Briefs for unattended ShiftLead sessions

> **Standing a team up is not here — run `ao team --skill`** (TD-067). That recipe covers the
> project and team definition, the roles, and `ao team list / start / status / stop`, which is how
> a set of sessions is started now. **This file is the one case it does not cover: a *single*
> worker launched by hand with `ao new` — and the membership pitfall that comes with it**, which
> is real for that path and only that path, because `ao team start` attaches every member itself.

A brief is the opening prompt of an unattended worker. Launch one from the main checkout (the
session gets its own worktree and branch, per design §4.5a, New session "Where: new worktree"):

```
pdm run ao new -d ~/shiftlead -w grinder-ao-1 --unattended --prompt "$(cat docs/briefs/grinder-ao-1.md)" grinder-ao-1
```

Since 2026-09-22 a repo's brief is a **supplement** (design §4.8, TD-114): `ao team start` and `ao new --role` fill it into the package template's *This repo's rules* section, so a file here says only what this repo does differently — its first reads, where it works, the gate and who merges, the lane's exclusions, its standing rules — and where it disagrees with the template it wins, except that it may add to the template's never-list and never take from it. The `--prompt` launches below hand the file over whole, with no template around it. A brief names no run, no date and no stop time (TD-042): the same file starts the session every
time, and `ao team start` warns when one does. What used to be written into each brief is the host
agent's now — the usage gate pauses and resumes unattended sessions against the reserves in
`settings.yml` (design §6, `ao gate`), and a hand-launched worker gets a stop time with
`ao new --until <time>` (TD-026; a clock time or `+8h`). samscrape runs its own team on its own briefs, in that repo.

`manager-ao-1.md` is this repo's part of the team's manager brief, and it is never launched by hand.
ao-grind's manager is a **seat on call** (design §6 rule 3 and *What is left is judgement, and a seat
holds it*; `on_call`, §4.9): `ao team start` writes it closed, with no pane, and the home's tick fills it
on the package's `manager_on_call.md` template for one reading no policy makes — an `ask` to it, a
permission, a `stalled?` member, one *idle · open work* after the nudge — and it ends once it has acted.
Restarting and nudging the members, and the cadence check on what they call done, are the
tick's (§6 rules 1, 2, 4 and 10). A standing manager with a round of its own is what a definition asks for
with `on_call: false`, on the package's `manager.md` template; this repo runs none.

**Membership (design §4.8, TD-036).** The `control` grant lets a session act on other sessions; it
does not say which. Each worker's record carries the `controllers` that may act on *it*, and an
empty list means nobody may. A person's `ao new` sets no controller — there is no caller — so
**every worker launched by hand needs attaching**, in the same step as the grant:

```
ao control <controller> add grinder-ao-1 grinder-ao-2
ao status -v            # each worker's `under:`, and the controller's `members:`
```

Skip it and the controller holds the grant with no members, which looks exactly like a broken
controller: every send it makes is refused, and its own log is the only place that says why.
The one case that needs nothing is a worker the **controller itself** started — a session lists
its creator from birth (§4.8).

One brief is written but **not launchable yet**, so that its rules are decided before the day it
is needed: `director.md` (needs two managers before it is worth running). Its round reads the
restart ceiling (TD-036) as the mark the tick's restarts leave, and ends in `ao wait`, as a
standing manager's does (`src/shiftlead/briefs/manager.md`). guardians' team is defined in its own repo (`guardians-devenv`, its
`docs/briefs/team-setup.md`); the old `guardians-orchestrator.md` is under `archive/`.

**A direction that must outlive a restart is not mail** (design §4.10 *Where a directive that must
last goes*, TD-1118). Mail dies with the record it is delivered to, and an unattended member is
restarted often; send the mail to tell it now, and write the direction where the lanes read:

| The direction | Where it lasts |
|---|---|
| a path to keep out of | a line in the team's brief here, by PR (a changed brief restarts its members, design §6 rule 7) |
| an entry to wait or stop | `**Blocked by:** decision (<person>)` with an `**Ask:**` in its body, by a ledger PR (`agent-cadence run ledger.py set TD-n --blocked-by "…, decision (<person>)" --ask <file>`, the gate and its Ask in one write, since the writer refuses a decision with no Ask and an Ask with no decision; never `set --field Ask=…`, since Ask is no header field; design §4.4 *Holding an entry is a decision on it*; the Ask file is one line, the question alone, and any context goes in `--context <file>`, which writes a `**Context:**` section right after it) |
| a condition on an entry | the entry's **Why** or **Fix** (`agent-cadence run ledger.py edit TD-n --section Fix --from <file>`, the whole section, since it replaces what is there) or its `**Blocked by:**` (`agent-cadence run ledger.py set TD-n --blocked-by …`) |
| a path to cross only after a read | the repo's `held:` paths in `.shiftlead.yml` |

`techlead-context.md` is the techlead's **primer** (design §4.9b): its first read on every fill —
the team definition's `techlead: {…, context: docs/briefs/techlead-context.md}` names it and the
preset brief reads it as `{context}` — the project in a few thousand words, an index and never a
source. The PR that changes the architecture,
a standing decision or the merge rules updates it; `tests/test_primer.py` holds its pointers to ones
that exist.

`archive/` holds the briefs of one-off step workers that are finished: the `td052-step*.md` set,
whose steps merged, and `td036-migration.md`, a migration never run because `ao team start`
(TD-040) superseded it. It also holds `guardians-orchestrator.md`, a lead brief retired unlaunched
on 2026-10-09 once guardians' team moved to its own repo. Kept for the record, never started again. A new one-off brief moves there
when its step merges.
