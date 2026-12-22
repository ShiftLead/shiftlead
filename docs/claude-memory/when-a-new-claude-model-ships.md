---
name: when-a-new-claude-model-ships
description: What moves by itself when a new Claude model is released, and the two tables in the code to check by hand
metadata:
  type: project
---

A flow names a model family (`opus`, `sonnet`), and Claude Code's alias picks the version, so teams move to a new release with no change here (seen 2026-12-21: `opus` ran `claude-opus-5-6` on its release day). Two tables do not follow by themselves:

- **Prices:** `seats.WEIGHTS` in `src/sessionorc/seats.py`, with its copy in design §5 `spend.weights`. The family row covers a new version. If its price differs from the last one's, change the family row, give the older version a row of its own, and move `as_of`. Never add a row for the current model: it would hide a price the person saved for the family.
- **Context windows:** `CONTEXT_WINDOWS` in `src/shiftlead/adapters/claude_code/__init__.py` is a plain prefix match, so a new major version of a family is unknown until it has a row. A new minor version takes its prefix's window unchecked (`claude-opus-5-6` that of `claude-opus-5`), so compare that too. The window a session's status line reports wins over the table.

**Why:** `claude-opus-5-6` was weighed at the dearer Opus 5 on its first day, and the first fix hid the person's family price (#6467, TD-3519).

**How to apply:** read the prices from the official pricing page, never from memory. A day already written in `ao spend` keeps its old figure, so compare across a price change from the stored tokens.
