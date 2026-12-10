---
name: a-merge-outside-the-flow-leaves-its-ask
description: A PR a person's session merges outside the stage flow leaves the stage's "what next?" decide open on the Queue; answer it by board_edit.py decide (--board-only once the entry is archived), in a PR whose title names no TD id it does not touch
metadata:
  type: feedback
---

When a session that holds no stage rebases and merges a grinder's PR through the full gate (as the tds session did for nine PRs on 2026-12-09), the home's stage record still holds its last ask: *Build ended as other, what next?* or *The merge of this entry needs you, what next?*. The card sits on the Queue's Recently completed list, held, until it is answered.
- The answer is Paul's: ask him first, then record it in a PR with `board_edit.py decide --board docs/user_attention.md --id <item> --answer "Something else: merged as #N in the tds session" --by paul --no-commit`.
- The entry is usually archived by the merged PR, and then `decide` refuses with *the item's Context entry is archived — the answer lifts nothing*. Add `--board-only`, which closes the item alone.
- Title such a PR `board: …`. The merge gate's `ledger` row fails a PR whose title names TD ids when it touches none of their ledger files (#5771).

**Why:** five such asks stayed on the Queue after the 2026-12-09 rebases, and the first title cost a gate rerun.
**How to apply:** after merging a stage's PR by hand, answer its open ask in the same close-out. See [[decided-in-the-filing-pr]] and [[board-changes-close-and-add]].
