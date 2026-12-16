# Making every press and every page answer within a second

**Date:** 2026-12-12 · **Status:** decided, designed as TD-3190 (design §4.5 *Responsiveness*, §4.4 *The rows a page
draws*, *A press is an operation*); built in part, what is left is filed under TD-3190 · **Asked by:** Paul — *the shiftlead ui is still not as responsive as it
should be … we want it to be immediately responsive (a second or less) on any press … this may mean decoupling the UI
from the backend and using a queue of some sort for backend items.*

## What was read

Four readings, each by a Sonnet session, on 2026-12-12: the request path in the code; the live copy by GET only; the
design, the ledger and its history; and what other products do. The last was written from the model's own knowledge
with no page fetched, so its claims about a library's version or standing are not relied on below.

### The live copy (GET only, load 10 to 20 on 16 cores, six sessions, the median of five)

| page | first byte | HTML, gzipped / decoded | DOM ready (Chromium) | tasks over 50 ms |
|---|---|---|---|---|
| Sessions | 0.81 s (1.07 worst) | 210 KB / 2.17 MB | 3.0 s | 2.5 to 3.5 s |
| Inbox | 2.72 s (2.93) | 41 KB / 343 KB | 2.6 to 3.1 s | 0.15 s |
| Queue | 3.43 s (3.87) | 215 KB / 3.25 MB | 4.9 s | 0.8 s |
| a Queue card's page | 4.34 s (6.24) | 29 KB decoded | 3.2 to 5.0 s | 0.1 s |
| Repo (shiftlead) | 1.53 s (1.93) | 325 KB / 3.71 MB | 4.4 to 5.7 s | 3.0 to 3.4 s |
| Settings | 0.18 s | 16 KB / 93 KB | 0.4 to 0.5 s | 0.1 s |
| Focus | 0.18 s (0.56 cold) | 40 KB / 145 KB | 0.5 to 1.4 s | 0.2 s |

A click on a plain link from Settings painted the Queue after 3.3 s, the Inbox after 2.8 s, Sessions after 2.6 s.
`/queue?part=1`, which the Queue asks for every 30 s and after every `queue` event, is the whole page again: 3.2 to
3.5 s and 3.2 MB. `/api/person/inbox` takes 2.4 to 2.75 s and is asked every 20 s by the Inbox.

The pages' own `Server-Timing`, one load each, in ms:

| page | total | the steps over 100 ms |
|---|---|---|
| Sessions | 1,837 | `rpc_whoami` 597, `board` 291, `rpc_repos` 114 |
| Inbox | 2,336 | `ledger` 1,380, `board` 246, `inbox` 153 |
| Queue | 3,328 | `ledger` 1,379, `render` 621, `inbox` 315, `board` 241, `rpc_doing_log` 148 |
| Repo | 1,464 | `lists` 674, `board` 311, `render` 146 |
| Settings | 164 | none |

So the host agent is not the cost of a read: but for one `whoami`, each of its RPCs answered in 5 to 150 ms. The cost
is the UI working out rows from what the RPCs answered, on every request — the ledger's on its one loop, so every
other request, press and terminal frame waits behind it. `ao card`, which makes the same
derivation, took 3.0 s. Not read: a press (the live copy is never pressed), a quiet machine, a link over the tailnet,
and where inside `ledger` the 1.4 s goes.

### The code

- One UI process and one loop; a page makes its RPCs mostly one after another, each on a new connection.
- A press is a `fetch` the page's script sends; the row is marked at once (design §4.5 *A control answers the press*).
- A board's or a ledger's press runs a fetch, a worktree reset, a commit, a push and the pull request's calls inside
  the request, under one lock for every board, bounded at 40 s. The row reads *applying* meanwhile.
- A send answers when the pane has shown the paste and taken the Enter: several tmux calls and waits of up to 1 s
  and twice 1.5 s.
- Starting a session runs its checks, its worktree and its tmux calls in a row before it answers.
- Many saves on the settings, team and tool pages end in `location.reload()`, some after a fixed 600 ms or 4 s.
- Only page GETs are timed; no press is.

### The second reading

Paul asked whether one mechanism would be simpler than two, and for Opus to weigh the plan. It read the code and
corrected the first reading: a failed press already leaves an error line on its row, held by the pressing page alone
(lost on a load, absent from other tabs); a send's key and verdict are already kept on its session's record; a
press's mark already clears only after the re-read; and the one lock is shared by every board, ledger and rank
writer, not presses alone. Its estimate of a board press, from the code: 5 to 15 s to the result, six and more trips
to the forge, and each press makes every open Queue, Inbox and Repo page re-read, each re-read holding the UI's loop
for the 1.4 s. So the derivation is not why a board press is slow but is why everything stalls around one. It
counted what each shape leaves to maintain, and the decision below is its recommendation.

### What had been done

TD-805 (the budget, gzip, static caching, `Server-Timing`, only what is shown), TD-1316 and TD-1436 (a board press
drawn in the frame), TD-1508 (*applying*), TD-2507 (pages of 15 to 38 s on 2026-11-29, the host agent's pushes).
Each cured one page or one press. The budget is told on a promote's note and fails nothing; no press has a budget.

## What other products do

- The limits people feel are old and stable: 0.1 s reads as instant, 1 s keeps the thought, 10 s loses the person
  (Nielsen, 1993). The web's own measure of a press, Interaction to Next Paint, calls 200 ms good.
- Products that feel instant (Linear, Superhuman, Figma) apply a change in the browser, queue it, and reconcile with
  the server. Their hard parts are the ones a dashboard over real processes must not get wrong: a change shown as
  done that the server refuses, an action lost on a reload, an action that lands twice.
- For actions with real effects the honest form is *requested, then done*: an act with an id the server accepts
  at once, a key that makes a second send harmless, a visible pending state, and a failure that stays where the
  person pressed.
- A server-rendered site gets most of the feel of an application from partial updates, morphing a new body into the
  old one by element ids, and reading a link ahead on hover, with no store in the browser.

## What is decided

1. The rows the pages draw are a reading the UI process keeps for as long as it runs, built on a change and never
   by a request, and never behind a press: each answer to a press carries the count of the reading it produced. Giving it to the host agent was drafted and dropped: the rows are classified by code the host agent
   cannot import, the reason the counts are the UI's (TD-616).
2. A slow press is an operation: the home's one record of a press under way, in memory, answered *running* after
   150 ms, its end told to every page at once, a page's re-read waiting for rows that show it; its failure is the row's error line, held by the home.
   Each repo's writes take their own tree's lock, and the home removes what a write cut short by a restart leaves.
3. No save reloads the page; the three heavy pages send what the first paint draws (210 to 325 KB gzipped against
   a budget of 150, and 2.2 to 3.7 MB decoded against a new bound of 1 MB).
4. Presses are timed like pages, the figures kept in a file so a promote does not lose them; tests hold what no
   machine's load changes; times are told from real presses.
5. Each operation carries its actor and each reading a person's view, for a team of several people (design §4.5c).

## What is not taken

| option | why not |
|---|---|
| A single-page application over a JSON API | a rewrite of 11,000 lines of working script and every template, for a gain the kept readings give |
| A sync engine with a store in the browser | it answers several people editing one document offline; here the truth is processes and decisions on one home, and a second copy of it is a second way to be wrong |
| A journal of commands on disk, replayed after a restart | drafted first. It adds a file, lanes, events and a reconciliation per kind, and removes nothing: a send's key is already on its session's record, `ao` and sessions still call synchronously, and origin already says whether a write landed |
| Every act of the home's a command through one path | a rewrite of every RPC; acts that only change memory gain nothing; a session start's target is unknown when it is accepted |
| A broker or a worker process beside the host agent | one home's presses are tens a minute |
| htmx or Turbo for the page's script | the script already reads fragments and marks rows; taking one means rewriting it to that library's shape |
| A service worker's cache of pages | a stale page after a promote, for a site that is never offline |
| Drawing more at the press than is drawn today | a decided row already reads *applying* until it lands; a board press can be refused at origin seconds later |
| A timed threshold that fails a test or a promote | the precheck runs beside the org's sessions; TD-2109 was that failure |

## What would change this

A team that works apart from its home for hours, or people editing one text together, is what a sync engine is for;
neither is asked for. Restarts of the host agent in the middle of presses becoming common, or a failed line that must
outlive a restart, would be the case for writing the operations down.
