---
name: memory-edits-block-auto-promote
description: "A session's memory write lands in the main checkout; a changed tracked file there holds the precheck on main, and so auto promote — land it by PR"
metadata:
  node_type: memory
  type: project
  originSessionId: 2e9d7f1e-b4aa-416a-ad77-d2a06c54cf7a
  modified: 2026-10-05T12:23:25.096Z
---

The memory folder (`docs/claude-memory/`) is inside the main checkout, so any session's memory write — a designer's, a grinder's — lands there, uncommitted. A promote no longer reads the checkout: since #4894 (TD-2334, designed in TD-2314) every run starts in a detached worktree at its own commit (a promote's at main's head, a rollback's at the commit it goes back to), and a person's press goes through whatever the checkout holds (design §6 *Promote*, precondition (1)). What a changed **tracked** file there (the memory index, `MEMORY.md`, among them) or a branch checked out still holds is **the precheck on main**, which starts only where the checkout is on main's head with no tracked file changed (§6 *The precheck on main*, *When*). So while main's head carries no precheck status yet and the checkout is the one thing in the way (no precheck of the repo going, nothing in flight, no hold, no failure blocking the head), main's checks stay `unknown` and `auto` waits, and `ao promote status` reads *checks on main are unknown: precheck waits: the checkout has N uncommitted changes*. A head whose precheck already passed is not held; while main's own run goes the reading is *prechecking <sha7>* instead (§6 *The precheck on main*). Under `auto`, a wait that has stood two hours is told to the person (§6 *A wait that stands is told*). An **untracked** file (a new memory note) holds neither a promote nor main's precheck by itself. It does stop the sync pass's own run (§6 *Sync*). And once the same file merges from a PR, a copy left untracked in the checkout can make the checkout's fast-forward refuse (§6 *Pull*; so can a changed tracked file the merge touches), which leaves the checkout behind main and main's precheck waiting. On 2026-10-05, when the promote still ran from the checkout, one designer lesson held live 21 commits behind overnight.

**Why:** the precheck on main reads its command from the checkout's tree, so it waits for that tree to be main's head with no tracked file changed (an untracked file does not count), and the automatic promote waits for a passing precheck on main's head.

**How to apply:** when `ao promote status` says *precheck waits: …*, `git status` the checkout. Memory edits go to a worktree branch, then a PR (doc-only, a short fact-check), then the merge. Once the copies match, clear the checkout's own copy: `git checkout --` a tracked file, remove an untracked one. See [[a-park-is-a-merged-pr]].
