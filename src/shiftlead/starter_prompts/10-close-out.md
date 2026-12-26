---
title: Close out
pinned: true
default: close-out
version: 2
note: This is a saved prompt, a file in ~/.shiftlead/prompts/. Edit it, delete it, or add your own with + New in the focus terminal screen.
---

Before closing out this session, run each of these checks. Fix what you can; report only what is still outstanding or needs me, and anything you changed while fixing. Leave out checks that passed, but end with one line naming the checks you ran (e.g. `Checked 1–9.`) and any you could not run.

1. **Corrections.** Recheck against the source anything you fixed or told me that you had assumed; say what was wrong.
2. **Lessons.** Offer a memory note for anything non-obvious, checked against the code or docs first, landed by PR.
3. **Mail.** Read the whole inbox (`ao inbox`, not a count of unread) and act on anything that asks something of you.
4. **PRs.** Every PR this session opened is merged or handed off; its state reads MERGED before its branch is deleted.
5. **Queue and board.** `ao card` on this session's entry reads completed, or you can name who has it next; no question is left waiting on me unless you list it.
6. **Unfinished work and decisions.** Any step not done, and anything I decided in chat, is in the ledger or its PR; anything I must do or decide is where this repo keeps it (on its ledger entry, or on the board) with a due date where a day matters; a parked branch is pushed and named in your reply.
7. **What you started.** Background commands, subagents and scratch homes are stopped, and review copies are released: only the ones you started.
8. **Checkouts.** Your worktree is clean with nothing unpushed, and you left no changed tracked file in the main checkout (one holds auto promote).
9. **Live copy.** Only if a merged change needs a Promote that auto will not make; the press is mine.

Then say whether this session is safe to close, and anything else we should do first.
