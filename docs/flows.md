# Which flow should a team use?

A **flow** is the path a piece of work takes from filed to merged: who designs it, who builds it, who reviews it, and
where it stops for you. Each team runs one flow. You pick it when you make the team, and can change it on the
team's page. Each piece of work is an **entry** in the repo's ledger, its list of things to do.

ShiftLead comes with a few flows. This page says what each is for, and how they differ in what they ask of you.
The exact rules are in the design: [§4.9c](design/4.9c-flows.md) for the flows and
[§4.9h](design/4.9h-your-approval.md) for your approval.

**Not all of it is built yet.** As of 2026-12-26, `build`, `build-review` and `design-wise` work today. What is marked
*coming* is designed and approved but not built, and what is marked *planned* is not designed yet.

## The short answer

| If this sounds like you | Use |
|---|---|
| Small, simple work: a personal tool, scripts, a trial | `build` |
| Everyday fixes and small features that need no design, and you want a second session to read each one | `build-review` |
| Some work needs a design first, but the designs are small | `design-build-review` (*coming*, TD-4122) |
| A wrong design would cost a lot to undo, or several parts depend on each other | `design-wise` |
| The same, and you want to say yes to each design before it is built | `design-wise`, with its approval step on (*coming*, TD-4111) |
| One mistake reaching the main branch costs too much, and you have time to look at every change | `hands-on` (*coming*, TD-4286) |

If you are unsure, start with `build-review` for fixes or `design-wise` for a product you will keep building on. Moving
to another flow later is a change on the team's page.

## The flows side by side

| | `build` | `build-review` | `design-build-review` (*coming*) | `design-wise` | `hands-on` (*coming*) |
|---|---|---|---|---|---|
| Work marked as needing a design | is built like any other | is built like any other | is designed first | is designed first | is designed first |
| Reviews of a design | none | none | 1 | 3 | 3 |
| Reviews of a build | 1, run by the session that built it | 1, by a separate session | 1, by a separate session | 1, by a separate session | 1, by a separate session |
| Second review when protected files change | no | no | no | yes | yes |
| Regular audits (docs, tests, code, wasted work) | no | no | no | yes | yes |
| You approve each design | no | no | no | *coming*, and you can turn it off | yes |
| You approve each finished build | no | no | no | no | yes |

*Protected files* are the ones a repo lists under `held:` in its `.shiftlead.yml`.

**On every flow** you are asked when a session has a question only you can answer, when work has been sent back too many
times, and when you marked an entry as waiting for your decision. The table is about what stops for you every time.

**More review costs more.** Except on `build`, each review is a session of its own. On this repo, the three
reviews of a design had a median cost of about $5.87, at list price (TD-3842).

**`design-wise` and `hands-on` need a login that offers the Fable model**, which does one of the design reviews.

## If you have no Claude login

The flows above name Claude's models: Opus and Sonnet in all of them but `build`, which names Opus alone, and Fable in
`design-wise` and `hands-on`. A team whose logins offer none of them says it *cannot run*.

*Coming (TD-4451, TD-4452):* on the team's page, under **Models**, you will say once for each of those models which of
yours runs in its place. For example, on Grok: `grok` in place of Opus and Fable, `build-fast` in place of Sonnet. The team
stays on the built-in flow and gets its later changes. If two stages that check each other end up on one model, the page
says which. Until then, press **Copy** on a flow and change the models in the copy.

- **Some work still asks for a Claude reader, on every flow** (TD-4348). A few sessions start a second reader of their own,
  on a Claude model unless your repo names another, and on another tool they cannot. These are:
  - on `build`, the builder, and the built-in jobs that act on your answers and pick up pull requests nobody holds;
  - on `design-wise`, each audit's check of what it found. You can turn an audit off with `every: never` under its name in
    the repo's `.shiftlead.yml`;
  - on every flow, `build-review` too: a check of the live copy that has to wait, the job that picks up a pull request
    nobody holds (one that only files work, updates the cadence, or came from the daily gate sweep), the director, the
    tech lead, and the weekly sweep for stranded work.
- **The built-in seats** (the tech lead, the sweep and the others) have a model pick each, on the Built-in seats page, and
  you can change them today. One of them, which sorts what you add with **+ Entry**, runs only on Claude Code: without it,
  you place what you add yourself.
- **Gemini CLI needs your OK** on the Tools page before anything runs on it unattended.

## `design-wise` with approval on, or `hands-on`?

*Both are coming: the approval step (TD-4111) and `hands-on` (TD-4286) are designed and not built. This is how they will
work.*

Both have the same three design reviews, the same reviews of a build and the same audits. They differ in **where you
stand**.

- **`design-wise` with its approval step** asks you about **the plan**. You approve each design. After that, builds merge
  once their reviews pass, and you are not asked about them.
- **`hands-on`** asks you about **the plan and the result**. You approve each design, and then each finished build before
  it merges.

| | `design-wise`, approval on | `hands-on` |
|---|---|---|
| A design | waits for you | waits for you |
| A finished build | merges once its reviews pass | waits for you |
| A small entry that needs no design | is built, reviewed and merged with no question | brings one question, when it is built |
| An entry marked for a design, where the session finds none is needed | is built without asking you | asks you first |
| What you read about a build | nothing, unless you look | what changed in plain words, what was tested and what was not, and how to try it |
| A repair or wording fix that belongs to no entry | merges once reviewed | waits for you to merge it, for certain only if every running team in the repo is on `hands-on` |
| The weekly tidy-up, and the tech lead (a session that answers other sessions' questions before they reach you) | land small changes themselves | land only records themselves (entries, board items, review records) |
| Questions for a design that brings two builds | 1 | 3 |

**Choose `design-wise` with approval on** if you trust reviews and tests to catch a bad build, and what worries you is
building the wrong thing. This suits most products.

**Choose `hands-on`** if a build that passed every review could still do harm you cannot accept, and there are few enough
changes to look at each one. This repo, which is very busy, would bring about 58 questions a day.

**You can narrow either one.** On the team's page each approval step can be set to every one, only far-reaching ones, or
none (*coming*, TD-4109). *Far-reaching* means work that changes what every session reads, who acts or decides for you,
what waits for you, or something that cannot be undone. For finished builds it goes by files the repo lists, so it can be
picked only where there is such a list. No session can change this setting; only you can.

**A team already on `design-wise` will not start asking.** When the approval step arrives, such a team keeps running
without it, and you get a note saying where to turn it on. A new team starts with it on.

## Approving every pull request in a repo

A flow belongs to a team. A third way is *planned* (TD-4321): one setting for the **whole repo**, saying what waits for
you whoever opened it. The idea is three choices: nothing extra, far-reaching changes, or every pull request except plain
records. It is not designed yet, so this may change.

| | `hands-on` | The repo's setting (*planned*) |
|---|---|---|
| Covers | one team's designs and builds, and some of the repo's other work | every pull request in the repo, whoever opened it |
| Goes with | its own full set of reviews and audits | any flow, so also a light one such as `build-review` |
| Would suit | one team doing risky work beside others that are not | a repo where nothing may merge without you |

Where a team's setting and the repo's differ, the plan is that the stricter one holds.

## What you can do today

Until the approval step is built, there are three ways to make work wait for you: a copy of `design-wise` that sends each
design to you, a mark on one entry, or a list of files. The README explains each, under
[Which designs wait for you](../README.md#which-designs-wait-for-you).

If none of these flows fits, press **Copy** on one on the Flows page and change the copy.
