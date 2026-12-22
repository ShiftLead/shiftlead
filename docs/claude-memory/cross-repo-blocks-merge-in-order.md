---
name: cross-repo-blocks-merge-in-order
description: an entry blocked by a new entry in another repo is filed and merged after that repo's PR, or `ledger.py --check` reports errors (the merge gate only notes it)
metadata:
  type: feedback
---

When a new entry here waits on a new entry in another repo (`--blocked-by "agent-cadence#TD-315"`), the order is:

1. Open the other repo's PR first. `ledger.py new` refuses a `Blocked by` naming an id that is neither on that repo's main nor added by an open PR there.
2. File the entry here. It is written with a note, but `ledger.py --check` counts each such block as an error until the other PR has merged.
3. Merge the other repo's PR, `git -C <its clone> fetch`, see `ledger.py --check` here say 0 errors, and only then run the precheck on the PR here.

**Why:** on 2026-12-17 two entries were refused, then written with two errors, until agent-cadence #323 had merged and been fetched; shiftlead #6380 was prechecked after it.

**How to apply:** reserve both repos' ids first (`ao td reserve`, with `--repo` for the other), so that each side can name the other's. Related: [[precheck-and-merge-in-one-command]], [[td-ids-live-in-pr-diffs]].
