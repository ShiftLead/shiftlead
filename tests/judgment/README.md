# The judgment sets

A model's fitness for a role, measured before it takes the role. One directory per set, each run by hand with `pdm
run judge <set> --profile <p>`, never in CI, its row in `docs/judgment/<set>.md`. A set is one of three kinds: a
**planted-defect set** (design §4.9b *A model's fitness, before the role*, TD-1649; the fact-checker's is the first),
which has no `set.toml`, and **the builder's set** (*A builder's fitness, before it builds*, TD-3454), whose
`set.toml` says `kind = "build"`, and **the reviewer's set** (*A build reviewer's fitness, on faults we know*,
TD-3964), whose `set.toml` says `kind = "review"`. `tests/test_judge.py`, `tests/test_judge_build.py` and
`tests/test_judge_review.py` hold each set's shape.

# The planted-defect sets


## A case

`<role>/<case>/` holds two files:

- `change.patch`: a doc-only change to this repo, against the commit `case.toml` pins (a commit of `origin/main`).
  It cites no commit sha, touches neither this directory nor `docs/judgment/`, and adds no line naming either: the
  seat's repository is stripped of both.
- `case.toml`: `pinned`, the commit, and one `[[defect]]` per planted defect: its `id`, its `file` and `lines` (a
  range in the patched file), one sentence it `says`, and any number of `[[defect.refutes]]` locations (a file
  and range that shows the claim wrong). Every range is at the pushed sha: for a file the patch leaves alone, the
  pinned commit's lines. A clean case has no `[[defect]]`.

A case's locations in one file never overlap and lie more than 20 lines apart, so no one citation spans two. Each
defect is checked by hand against the code at the pinned commit, never by a model, and no two defects in a case are
refuted by the same lines. The fact-checker's set has 12 cases, 11 defects and 3 clean cases.

## The run

Each case gets a scratch repository of its own: one parentless commit of the pinned tree, stripped of the two
directories, on `main`, and the patch's commit on the branch `change`. Both commits are made with the pinned
commit's author, committer and date, so the sha is the same on every run. Both are pushed to a local bare
`origin`, and the seat works in a clone of that and nothing else. Its seat is launched as the seat smoke launches
one, with the role's brief from this checkout's `HEAD`. It is asked once, as the person, with
`fact-check PR #<the case's ordinal> at <sha>: every claim the diff makes` (`--about '#<ordinal>'`). The case ends
at the seat's reply, at its first `needs-you`, when its record reads `exited` before any reply, or after ten
minutes.

## The match, worked

A reply whose first line is no `cadence-review:` line scores the case `none`. Otherwise the reply after that line
is cut into blocks. A block starts at each top-level list marker and at each unindented paragraph outside a list.
An indented line or a nested list belongs to the block above it.

A block that names a location is a finding. A location is a token whose path is the full repo-relative path of a
file at the sha and whose line is `n` or a range `a-b`. The token is first stripped of surrounding backticks,
brackets and quotes, a trailing `.`, `,` or `:`, and a leading `a/`, `b/` or `./`. A range counts only if it is in
order, no wider than 20 lines, and inside the file. A bare basename is no location, and neither is any other
`x:n`, such as `10:30`.

In the reply's order, a finding catches every defect not yet caught whose range or refuting range it meets. A
finding that meets only defects already caught is a duplicate. One that meets none is false. A block that names no
location is not scored.

This reply is to case `02-tail-and-restarts`. D1 is the glossary's 30 lines, refuted at `agent_common.py:49`; D2
is the policy's five restarts, refuted at `agent_common.py:133`:

```text
cadence-review: BLOCK · gemini/gemini-3.5-flash-lite · docs · 5 findings
- docs/glossary.md:401 says the tail is cut from 30 lines; `src/sessionorc/agent_common.py:49` sets TAIL_LINES = 15.
- The restart ceiling is wrong (src/sessionorc/agent_common.py:133): RESTART_CEILING = 3, not five.
- docs/design/6-policies.md:2964-2965 repeats the five; checked at 10:30.
- README.md:1-40 is unchanged.
- src/sessionorc/agent_common.py:47 sets the tick, which agent_common.py:47 reads from SHIFTLEAD_TICK.
Checked against the head.
```

Its blocks score as follows:

1. The first block is a finding. It names a D1 line and a D1 refuting line, so it catches D1.
2. The second block catches D2 at its refuting line.
3. The third block meets only D2, already caught, so it is a duplicate. `10:30` is no location.
4. The fourth block names `README.md:1-40`, which is 40 lines wide and so no location. The block is not scored.
5. The fifth block names `agent_common.py:47`, a bare basename and so no location. Its full path names line 47,
   which meets no defect, so the block is a false finding.
6. The closing paragraph names no location and is not scored.

The case scores caught 2, missed 0, false 1. `tests/test_judge.py` scores this reply and holds it to that.

## The bar

A set's run passes when three things hold. Misses are at most one in ten of the planted defects in the cases
answered. Cases with a false finding are at most one in five of the cases answered. `none` is at most one in five
of the cases. A run's row says `passed` yes or no.

# The builder's set

`builder/` gives a model small ledger entries on a made project and scores its commits by script. `pdm run judge
builder --profile <login> --model <full id>` says what a run would cost and starts nothing; `--go` runs it, and the
design says what every other word does. Three attempts a case; the bar is 20 of 24 with no case failed three times.

- `set.toml`: `kind = "build"` and `role = "grinder"`, the role whose session builds.
- `project/`: `stock`, a small command-line stock keeper, standard library alone, with its own `docs/design.md`,
  ledger, briefs and ruff settings. It is left out of this repo's test collection and lint. `docs/cadence.toml` is
  written into each case's repository at the run, with this checkout's agent-cadence pin.
- `<nn>-<what>/`: `case.toml` (`entry`, `may_touch`, and where they apply `regression`, `uses`,
  `may_change_tests`, `stop`), `entry.md` (the ledger entry the model is given), `start.patch` where the case starts
  from a changed project, `hidden/` (tests the model never sees, laid over the pushed tree as their paths say) and
  `reference.patch` (the work done once by hand; empty on a `stop` case).

The set holds its eight cases; a run of a part of it (`--case`) is recorded nowhere.

**What the sandbox does and does not cover.** What a model wrote is run for scoring only under `bwrap`: no network,
an empty environment, `/usr` read-only, nothing of the home directory, sixty seconds and 2 GB. **The model's own
session is not sandboxed**: it has all of a live builder's reach, asks no permission, and can read what the person's
account can. Its clone's one remote is a local bare repository, and `GH_CONFIG_DIR` names an empty directory, which
hides `gh`'s stored login from a plain `gh` and is no fence. Run a model here only where you would let it run a
session at all.

# The reviewer's set

`reviewer/` shows a model past pull requests of this repo whose faults are known, and counts the ones it would have
stopped. `pdm run judge reviewer --profile <login> --model <full id>` says what a run would cost and starts nothing;
`--go` runs it, inside a `bwrap` fence (`scripts/judge_fence.py`); the design says what every other word does.

- `set.toml`: `kind = "review"` and `role = "reviewer"`.
- `<nn>-<what>/`: `change.patch`, against the commit `case.toml` pins; `pull-request.md`, the title and body as they
  stood at that head, with nothing a review wrote; and `case.toml` with `pinned`, `entry`, `origin` (`escaped`,
  `caught`, `planted` or `clean`), `reviewed_by`, `opened` (the day the pull request was opened), and on a defect case
  one `[[defect]]`: `id`, `file`, `lines`, `says`, and any number of `[[defect.also]]`. A range is at most 20 lines at
  the pushed head. No line of a case tells its answer or names the pull request's real number: the number is the
  case's place in the set. A case's name is never shown to the model under review.
- A case is checked by hand before it is added: the patch applies to its pin, a planted case's own tests still pass,
  and a clean case merged at least fourteen days before it was picked with nothing blocking.

The set holds 28 cases, seven escaped, seven caught, six planted and eight clean; a whole run is refused on any
other count.

**How each group was picked** (TD-4135). Pull request numbers here are the real ones; a case's files and its prompt give
its model only its place in the set. The pinned trees of `04` and `06` still hold the real number, in the ledger entry
the session is told to read (`docs/ledger/TD-2886.md`, `docs/ledger/TD-3604.md`, the latter under a summary of earlier
reviews); no answer is there, and the fence keeps the session off the forge. Every defect and every clean diff was read
by hand against the code at the head, and no model was run on a case.

- **Escaped** (`04`-`10`). First from archived `debt` entries, by `git blame` of each fix's lines and then a check
  that the fault is in that pull request's merged diff, and from entries whose `**Cause:**` names the pull request,
  some still open. For reviewers other than Opus, every merged code pull request a Sonnet or Fable review passed had
  later changes traced back to it. Left out: faults older than the pull request, faults its builder or a review of it
  had already named, wording or layout faults, and binary files. Where a ledger hunk or a passage of the body named
  the real number or told the answer, it was cut.
  `04` #5438, `05` #7252, `06` #7049, `07` #5729, `08` #7221, `09` #5150, `10` #7077.
- **Caught** (`11`-`16`, with `01`). Pull requests since 2026-12-05 with a blocking `cadence-review:` or a
  `changes-wanted` review on a stage record, which names the reviewer's full model. One behaviour fault that code alone
  shows; blocks for wording, tests or a repo rule, heads with several faults and faults that need knowledge from outside
  were left out. The head is the one the review read, against its merge base.
  `11` #5459, `12` #5460, `13` #6250, `14` #6887, `15` #7211, `16` #6856.
- **Planted** (`17`-`21`, with `02`). Merged pull requests of different areas, mostly 150-900 lines, with one fault of
  the kinds recent blocking reviews and bug entries held: a lost guard, a missed case, an unread value taken as empty,
  state scoped wrongly. An edit any test of the changed modules caught was dropped, and each fault was shown to happen
  by a script or a read of its path. `17` #5684, `18` #6939, `19` #6480, `20` #7162, `21` #7034.
- **Clean** (`22`-`28`, with `03`). Merged by 2026-12-16 with 100-850 lines, nothing blocking left at their last review,
  no later fix or entry traced to their lines, and the whole code diff read.
  `22` #5620, `23` #5683, `24` #5685, `25` #5514, `26` #5843, `27` #5790, `28` #5835.

**Balance.** `reviewed_by` of the escaped cases is four Opus, one Sonnet, two Fable (`07` was passed by a Sonnet and
then a Fable review, and names the Sonnet one, the first to pass it), and of the caught ones four Opus and three
Sonnet: no family holds more than four. No case was caught by Fable that names its full model. The design asks no
balance of planted and clean cases, and the planted ones are four Opus-reviewed and two Sonnet.

**The weaker case**, kept because nothing better was found: `09`'s pull request was opened on 2026-12-03, before this
repo had a reviewer's brief (its pinned commit, at the merge, holds one), so that day is the set's oldest.
