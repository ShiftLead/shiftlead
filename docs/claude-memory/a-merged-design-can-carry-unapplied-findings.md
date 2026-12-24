---
name: a-merged-design-can-carry-unapplied-findings
description: a flow merges a design when its last reads say SHIP, and SHIP allows minor findings nobody applied; read those reads before recording a Go and put what a builder needs in the builds' Fix
metadata:
  type: project
---

A design's pull request merges under the flow once its reads end SHIP, and SHIP means *every finding is minor*, not
*no finding*. Cadence §4.9.1 says to fix them before the merge, but a flow can merge
with none applied. On 2026-12-24 TD-3844's design (PR #6799) merged at the very head its
last three reads named 18 minor findings on, some of them the same. One could have lost work: saved git work left out commits whose only
other copy was a local-path remote.

**Why:** the builders start from the merged design and their entries, and never see the review comments.

**How to apply:** when Paul gives a Go on a merged design, compare the merged head with the commit the last reads
name (`gh pr view <n> --json commits,comments`). Where they are the same, put what a builder needs into the Fix of
the build it concerns, marked as not reviewed, as cadence §4.8.21 does for unreviewed fixes, in the pull request that records the Go. See
[[review-what-is-written-after-the-last-round]].
