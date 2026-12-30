# TD-2687: the scaled seat's mover and a failed fill save the receiving record first, and the mover drops a kill's leftover

Builds TD-2687 (part of TD-2605): design §4.10 *A move outside a send saves the side the mail lands on first*, its **mover** and **failed fill's move back** sub-bullets.

- `_seat_move_one` saves the record it moves an ask to, then the record it leaves (changed in memory only once the first save returned), then marks `to`. Where the target already holds the id in its inbox, it appends nothing and only drops the moved copy.
- `_moved_to` is the mark's rule: the target goes where `to` names the record left. Where `to` does not name it, the target is added and every seat record that no longer holds the entry is dropped. Every other name is kept, and none appears twice.
- `_seat_leftovers` is the leftover rule. On each record the mover reads, before it chooses, it drops an unread entry of any kind when another seat record holds the same id in its inbox and neither `to` nor `copies` names that record. It saves the record, marks `to` with the holder, and appends or fills nothing. Outboxes never count.
- `_send_fill_failed` saves the own record (appending only ids it does not hold), then the extra, then the marks.
- Design: the road's two *designed, not built* marks are removed, and so is TD-2687 from the bullet's lead and from *What this does not do*. History: `docs/history/TD-2687.md`.

Builder's check of the review findings named in the entry (docs/reviews/TD-2605.md):
- F56: the leftover's mark goes through `_moved_to`.
- F57: the leaving side is changed only after the receiver's save returns. A raising save rolls back the receiver's in-memory append.
- F60/F70: Done when, test by test, in `tests/test_seat_move_saves.py`.
- F69: a failed fill's marks are unchanged (`to=[own]`), so a stale `to` stands until a move, as written.

Tests: `tests/test_seat_move_saves.py` (13). 7 of them fail on main's code, and the rest are the *left alone* cases, which hold on both.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
