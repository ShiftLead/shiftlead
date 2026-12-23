---
name: gate-the-commit-on-ruff
description: Chain ruff check into the commit with && — a `;` after it pushed lint errors to PRs several times in one session (2026-12-01)
metadata:
  type: feedback
---

Run `ruff check` (and `ruff format --check`) and the commit as one `&&` chain, never `;`-separated in the same script: the
script goes on past a failing check, the commit and push land, and the precheck fails ~6 minutes later on lint.

**Why:** in the TD-2073 session of 2026-12-01 lint errors reached several pushed branches that way (#5114's among them);
each cost a precheck rerun.

**How to apply:** `ruff check src tests && ruff format --check <files> && git commit … && git push`; read the ruff line in the
output before starting the precheck. Same rule as the cadence procedure's step 5. It holds for every gate: never read a
check through `| head` (or any pipe), which hides its failure; capture the check's own exit.
