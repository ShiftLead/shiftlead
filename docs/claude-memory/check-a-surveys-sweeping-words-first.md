---
name: check-a-surveys-sweeping-words-first
description: before a survey or prior-art record goes to its fact-check, check each "all", "never", "every", "commonest" and "elsewhere" against its source, or narrow it
metadata:
  type: feedback
---

Before a survey, a comparison or a prior-art record goes to review, search it for sweeping words (all, every, never, nobody, commonest, elsewhere, "X, Y and Z do this") and check each claim against its source. Narrow any the source does not carry.

**Why:** the software-factories ADR (PR #6863, 2026-12-24) had 7 blocking findings in its fact-check, and 5 were claims wider than their evidence: a reviewer "never tested" when the fact-checker has a planted set; every commercial tool said to end in a person merging; one user's complaint called the commonest; every ledger entry said to carry stages and spend, when about 1,000 of over 3,000 do; "elsewhere" plans approved in a chat, if at all, when Warp has a plan stage. A sixth put Photoroom in a group that merges by risk, which it does not.

**How to apply:**
- A search that found nothing is written "none was found", never "nobody does".
- A group's claim is checked for each member named, on that member's own page.
- A claim about ShiftLead itself is checked in the repo like any other.
- One person's report is written as one person's.

Related: [[prefer-standard-practice-before-custom-design]].
