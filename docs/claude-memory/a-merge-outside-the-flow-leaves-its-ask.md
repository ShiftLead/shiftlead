---
name: a-merge-outside-the-flow-leaves-its-ask
description: A PR a person's session merges outside the stage flow leaves the stage's "what next?" decide open on the Queue; answer it by board_edit.py decide (full item id; in the stage's own PR before its archive, or --board-only once archived), in a PR whose title names no TD id it does not touch
metadata:
  type: feedback
---

When a session that holds no stage rebases and merges a grinder's PR through the full gate (as the tds session did for nine PRs on 2026-12-09), the home's stage record still holds its last ask: *Build ended as other, what next?* or *The merge of this entry needs you, what next?*. The card sits on the Queue's Recently completed list, held, until it is answered.
- The answer is Paul's: ask him first, then record it in a PR with `board_edit.py decide --board docs/user_attention.md --id <YYYY-MM-DD-hash> --answer "Something else: merged as #N in the tds session" --by paul --no-commit`.
- The entry is usually archived by the merged PR, and then `decide` refuses with *the item's Context entry is archived — the answer lifts nothing*. Add `--board-only`, which closes the item alone.
- `--id` takes the item's full id as `board_edit.py list` prints it (`2026-12-14-f990ce9a`); the short `f990ce9a` from the Queue card is refused with *no open item has the id*.
- Better, when Paul answers before the stage's PR merges: finish that PR yourself. Rebase it, drop its archive commit, take main's copy of the entry, run `decide` (no `--board-only`: it lifts the gate and logs the answer), then `ledger.py archive`, all in the same PR. The gate's `gates` and `board` rows pass, and no `board: …` PR is needed (#6040, TD-2956, 2026-12-16).
- Title such a PR `board: …`. The merge gate's `ledger` row fails a PR whose title names TD ids when it touches none of their ledger files (#5771).

**Why:** five such asks stayed on the Queue after the 2026-12-09 rebases, and the first title cost a gate rerun.
**How to apply:** after merging a stage's PR by hand, answer its open ask in the same close-out. See [[decided-in-the-filing-pr]] and [[board-changes-close-and-add]].
