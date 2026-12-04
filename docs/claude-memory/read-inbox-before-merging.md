---
name: read-inbox-before-merging
description: A session that merges reads `ao inbox` right before the merge (cadence step 5's line) — merge rights change by mail mid-run; under a flow a stage's session never merges, and a protected change is read by a review stage, never by an ask
metadata:
  type: feedback
---

Run `ao inbox --unread` immediately before merging, not only before claiming. Merge rights change mid-run by mail.

**Why:** 2026-09-20 grinder-ao-1 merged PR #343 (the doorbell, sessionorc). A reservation of that path had arrived by mail during the build, and it went unread because the `[agentorc] you have N unread` line only prints on `ao` replies, and none ran between claim and merge.

**How to apply:** the last two steps before a merge are `ao inbox --unread` and the gate, which cadence step 5's line runs itself (`check_cadence.py --pr N --trailers`; every row PASS/NA — its `review` row reads the `cadence-review:` line of cadence §4.9, and a comment posted after the merge fails forever: #343 did). Since the switch-over (design §4.9e, 2026-11-29) this is for a session that merges at all: a stage's session under a flow never merges (`merge` is the home's, design §4.9c *The merge gate under a flow*), and nobody asks a reader. A change to a protected path (`.shiftlead.yml`'s `held:`) is read by a review stage with `only-when: protected-files`, `design-wise`'s *Protected read*, and `ao pr held` answers that no PR is held for every PR, which is no leave to merge one; AGENTS.md (*Session Hygiene*) says who reads such a change today. See [[unattended-workers-run-inside-shiftlead]], [[shiftlead-td-grind-mechanics]].
