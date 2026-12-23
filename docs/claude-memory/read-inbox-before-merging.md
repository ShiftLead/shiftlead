---
name: read-inbox-before-merging
description: A session that merges reads `ao inbox` right before the merge (cadence step 5's line) — merge rights change by mail mid-run; under a flow a stage's session never merges, and a protected change is never read by an ask (a flow's protected-files stage reads it where the route has one; a session with no stage waits for the person's read or Go)
metadata:
  type: feedback
---

Run `ao inbox --unread` immediately before merging, not only before claiming. Merge rights change mid-run by mail.

**Why:** 2026-09-20 grinder-ao-1 merged PR #343 (the doorbell, sessionorc). A reservation of that path had arrived by mail during the build, and it went unread because the `[agentorc] you have N unread` line only prints on `ao` replies, and none ran between claim and merge.

**How to apply:** the last two steps before a merge are `ao inbox --unread` and the gate, which cadence step 5's line runs itself (`check_cadence.py --pr N --trailers`; every row PASS/NA — its `review` row reads the `cadence-review:` line of cadence §4.9, and a comment posted after the merge fails forever: #343 did). Since the switch-over (design §4.9e, 2026-11-29) this is for a session that merges at all: a stage's session under a flow never merges (`merge` is the home's, design §4.9c *The merge gate under a flow*), and nobody asks a reader. A change to a protected path (`.shiftlead.yml`'s `held:`) is read by a review stage with `only-when: protected-files` only where the flow's route has one (`design-wise`'s *Protected read*, on its build route), and `ao pr held` answers that no PR is held for every PR, which is no leave to merge one; A session that merges holds no stage, so it merges a protected change only once the person has read it or said Go (AGENTS.md, *Session Hygiene*; design §4.9c *The merge gate under a flow*; Paul's answer "Wait for me" on TD-2869, 2026-12-23). See [[unattended-workers-run-inside-shiftlead]], [[shiftlead-td-grind-mechanics]].
