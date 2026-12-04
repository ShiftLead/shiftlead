---
name: primer-is-a-held-path
description: docs/briefs/techlead-context.md sits under the protected path docs/briefs/**, so a design PR that updates the primer becomes a protected change — put the primer row in the build entry instead
metadata:
  type: feedback
---

The techlead's primer (`docs/briefs/techlead-context.md`) lives under `docs/briefs/**`, one of the protected paths in `.shiftlead.yml`'s `held:`, so touching it in a design PR turns a docs-only design PR into a protected change (seen 2026-09-30 on TD-247's PR #845, reverted before the push). Under `design-wise` the design route has no protected-files stage, so the primer would get only that route's own reads (*First read*, *Second read*, *Fact-check*) and no protected-files read; the build route's *Protected read* is where a briefs change is read (design §4.9c *The built-in flows*).

**Why:** the design says the primer updates "in the PR that changes the architecture", but a design PR should touch no protected path; the two collide on every architecture-level design.

**How to apply:** when a design changes who does what, write the primer's new row as a slice of the build entry (the build's briefs slice is a protected change anyway, read on the build route) and keep the design PR to the design's files under `docs/design/`, the history, the glossary and the ledger. Related: [[design-help-text-is-bound-to-help-py]], [[read-inbox-before-merging]].
