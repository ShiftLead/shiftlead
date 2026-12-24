---
name: priority-does-not-place-a-card
description: raising an entry's priority does not put it near the top of the Queue — read where it lands with `ao rank --list`, and place it with `ao rank` when the person asked for it to move up
metadata:
  type: feedback
---

"Move TD-n up" is a request about its place in the Queue, not only its `**Priority:**`. On 2026-12-23 TD-3651 went
from Low to High, which alone put it 8th in this repo's queue; Paul had warned that a priority change "may not move
it up the queue as far as we should like", and `ao rank` then placed it.

**Why:** a card the person has placed keeps the spot they gave it, whatever its priority is changed to; the rest sort by
priority, then debt before a feature, then id (design §4.4 *The Queue*). So a new High entry can land below other High
cards, and a priority change does not move a placed card at all.

**How to apply:** once the priority change has merged, read the entry's place in `ao rank --list`. If it is lower than
the person meant, `ao rank TD-n --above TD-m`, then list again and tell them the place. The order is the person's:
move a card only where they asked for it. `ao rank` moves an *Up next* card within its own repo,
and an unattended session is refused it (design §4.7).

*Lands within a minute* is no proof: a move between two cards of one rank key is dropped with only a journal line
(TD-3906, seen 2026-12-24 with `--top`). So read `ao rank --list` again after that minute, and where the place did not
change, name the next card down with `--below`.
