---
name: decided-in-the-filing-pr
description: When the person answers a held entry's decide before its filing PR merges, lift with board_edit.py decide, remove the Ask, and drop the board item from the PR; a gate main already holds takes a second PR instead; ledger.py refuses bold paragraph openers
metadata:
  type: feedback
---

When the person answers a held entry's question while its filing PR is still open (TD-1581, 2026-11-10):
- `board_edit.py decide --id <id> --answer … --by paul --no-commit` (the id from `board_edit.py list`; `--line`/`--expect` were retired with ledgerboard v3.0) lifts the gate in the entry and writes a lifted line to its Log.
- `decide` lifts the gate but leaves a stale `**Ask:**` in each entry: remove it with `ledger.py edit TD-n --section Ask --remove`, which the helper allows once Blocked by names no decision (TD-2894, 2026-12-04). `decide` takes no `--said`.
- Then drop the item's file under `docs/user_attention/` from the PR, since main never held it: an answer that lifts its one gate closes it and moves it to `archive/<YYYY-MM>/`, so delete that copy. The merge gate's `board` row fails a closed item that closes nothing open on main, and the `gates` row passes without the item, since main never held the gate.

That road is only for an entry whose gate main has never held. Where main already holds the entry with its gate (TD-3575, 2026-12-22: filed in one PR, designed in the next), an item added and answered in the same PR does not lift it: the gate matches an item open on main. Land the design with its new item open and the builds held, then record the answer in a second PR with `board_edit.py decide` (PRs #6536 and #6555).

`ledger.py new` and `ledger.py edit` refuse a paragraph that opens in bold, because it reads as a section of its own (`**X:**` / `**X.**`). Open with plain words, and keep bold for inside a sentence or a list item.

**Why:** each one cost a refused precheck-and-merge cycle (about 12 minutes) or a retry.
**How to apply:** check the drafted Why/Fix files for lines starting with `**` before calling `ledger.py new`. Decide in the filing PR only when the answer came before the merge. See AGENTS.md *Every role's rules here* and [[precheck-and-merge-in-one-command]].
