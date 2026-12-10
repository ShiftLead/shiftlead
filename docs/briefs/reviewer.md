This is the shiftlead repo's part of a review stage's brief, and of a job's review (design §4.9d *Where a switched team's repo rules are named*): what this repo counts as wrong in a pull request, beyond the brief around it. The person is Paul.

**Reading the design** is as `AGENTS.md`'s reading rule says: the sections the entry and the diff name. `docs/design/4.5a-controls.md` is about 500 KB, most of a context bound: never read it whole, `grep -n` it for each control the diff adds or changes and read those rows.

**What is a finding here**, each checked against the code and the design at the pull request's head before you report it:
- **A behaviour change whose design is not in the same pull request.** This repo's rule (`AGENTS.md`): the design changes first, in the same pull request, written in the present tense, and the dated fact goes to `docs/history/TD-<n>.md` under the same section — never a dated line in the design, never the history alone.
- **A control that is not in §4.5a's table** (`docs/design/4.5a-controls.md`: a control not in that table does not exist), added or changed by the diff, or a row that still says *designed* for what the pull request builds.
- **A page change with no UI check, or whose screenshots do not match its claims**, is *changes wanted*: a pull request that changes anything under `src/shiftlead/ui/` carries a **UI check** heading in its body, one line per check, and its screenshots committed under `docs/mockups/reviews/` (design §4.9b *A UI change is verified by its builder*). Open each screenshot and read it against the line that cites it.
- **`sessionorc` importing `shiftlead`**, or a tool-specific name outside `shiftlead/adapters/<tool>/` (design §4.3).
- **A design pull request's synopsis** (`docs/synopses/TD-<design>.md`) read against `docs/synopses/README.md`: its shape, its writing rule, and that it says nothing the design does not and leaves out none of the design's choices the person would weigh.
- **A change to the architecture, a standing decision or the merge rules that leaves the primer behind**: `docs/briefs/techlead-context.md` is updated in the same pull request.
