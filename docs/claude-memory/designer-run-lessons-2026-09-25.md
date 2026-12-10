---
name: designer-run-lessons-2026-09-25
description: "A steer to the person is refused once the person inbox's open questions are full (the board is the channel); a fact-check agent in the shared worktree must read explicit refs; a stacked design PR chain and the bound-merges are the next run's first job"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 111132eb-b111-40f2-842c-9895175c01c3
  modified: 2026-09-25T19:15:25.180Z
---

Three things the designer run (and one from a techlead seat) of 2026-09-25 learned (see [[shiftlead-td-grind-mechanics]], [[reviewer-prompts-keep-out-of-the-anchor]]):

1. **`ao msg --kind steer person` is refused as full** once the person inbox's open questions (its open `ask`s and `steer`s) reach their depth in all or from the caller — the figures are design §4.10 *The numbers* (`mail.PERSON_INBOX_DEPTH`, `PERSON_SENDER_DEPTH`); a note or a reply is counted apart, against the FYIs: *the person is away — write the line on user_attention.md with a Due: date*. The board line is then the channel (`agent-cadence run board_edit.py add --board docs/user_attention.md --due … --no-commit`: one line listing every open steer, its default and the alternative, `Due:` the bound's day), merged as its own small PR so it is on `main` at once; the design entry's Log (`agent-cadence run ledger.py note`) and the design PR's body name that board line instead of a steer id.
2. **Where a fact-check agent reads** is cadence §4.8 (dev-cadence TD-136): refs, never the shared worktree. Here: tell it to skip `gen.py` unless `rev-parse --abbrev-ref HEAD` is the PR's branch.
4. **A techlead's `ao msg --reply-to <id> --source …` can be refused as full too** (first seen 2026-10-01, when the person inbox had one count): the `--source` form copies the person as *answered for you*, and that copy is counted against the person inbox's FYIs, not its open questions (§4.10 *The numbers*, `mail.PERSON_FYI_DEPTH`, `PERSON_FYI_SENDER_DEPTH`), so a sender's open questions never stop it, but a full FYI count refuses the reply to the asker too. Then send the reply without `--source`, opening with `Source: <where>`, and say in the summary that no answered-for-you copy reached the person.
3. **A build entry's TD number can be taken on `main` by a grinder while the design PR is open** (TD-169 was, PR #556's review): take its id, and any renumber's, from `ao td reserve` (cadence §2.10), and at merge time rebase, renumbering the build entry across the design, the history and the ledger (the ledger's by `agent-cadence run ledger.py renumber`).

**Why:** each cost a fix commit and a second review round; the first also left a steer unsent until the refusal was read.

**How to apply:** at every `ao msg person`, read the reply for `"error"`; prompt every reviewer with refs (§4.8); `ao td reserve` before numbering, never the highest id read by hand ([[td-ids-live-in-pr-diffs]]).
