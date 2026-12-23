---
name: alternate-review-rounds
description: Who reads a design's rounds, and in what order — a flow's review stages under a flow; outside one, cadence §4.8, Sonnet then Fable with Paul
metadata:
  type: feedback
---

**Under a flow** (a design stage's session): a design's rounds are passes through the flow's review stages, each on
its own model, and nothing orders reviewers by round (design §4.9c *What ends a design's rounds*). The session runs
no rounds of its own.

**Outside a flow** (a design round Paul runs in a session he started, or a cloud session's): cadence §4.8 holds —
reviewers run one at a time, cheaper first, each round's fixes committed before the next starts. With Paul that is
Sonnet, fix, Fable, fix, until a round returns READY with nothing to adopt (Paul, 2026-10-19); count rounds per
reviewer in the review record.

**Why:** two reviewers on the same text at once spend twice and give clashing fixes; under a flow the stages already
fix who reads.

**How to apply:** holding a stage, end it and let the flow's review stages read; holding none, run the order above.
Related: [[design-review-loop-with-sonnet]], the person's §4.8 rule on agreeing the shape.
