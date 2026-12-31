# TD-2686: a carry of mail to a successor saves the receiver first, and a start heals a split carry

Builds TD-2686 (part of TD-2605): design §4.10 *A move outside a send saves the side the mail lands on first*, its carry.

- `_move_mail` is additive and saves the receiver first: inbox/outbox entries by id once, after the receiver's own; `sends` by id once, ordered by `at`, kept to `SENDS_KEEP`; the later `wake_refilled_at`; a `threads` key, `mail_decided` and `wakes` only where the receiver has none. It saves the receiver, and only after that save returns does it empty the old record in memory. Then it renames the person inbox's `from`, other records' pair tallies (`pair:<old>` is dropped where `pair:<new>` already exists) and pending addressees. The caller saves the old record last.
- `rpc_create`: when a create keeps the holder's mail (`keep_mail`, a scheduled start, or a same-id resume), the mail moves before the new record's first save.
- `_supersede`: each ended record is carried and saved, receiver first, before the next kill `await`. The `supersedes` entry is written before the move.
- `rpc_seat_moved`: the launch record is dropped before the move. The `supersedes` entry names `id@host` every time; the reply and the launch drop still use `_address(a)`.
- `_succeed`: `_carry` (with `mark=False`) runs before the move, and `superseded_by` is set only after the receiver's save.
- `_take_supersession`: a same-id entry is carried first, and the receiver is saved before each old record.
- `_heal_carries` runs at the end of `HostAgent.__init__` on every host. It finishes any carry a kill split: it moves the mail again (additive, so nothing is doubled), sets `superseded_by`, closes the record if it is `exited` and on this host (its pane killed), and saves the receiver, then the renames, then the old record. It skips an entry with no `at`, an entry whose record is not found (logged), a carry already finished, a same-id entry, and a record whose `created` is not before the entry's `at`. It drops no launch record and ends no attention row.
- §4.10: the carry's *designed, not built* mark is removed; history in `docs/history/TD-2686.md`.

Tests: `tests/test_carry_receiver_first.py` covers each line of the entry's *Done when*. `tests/test_store_durable.py` now says which function saves the receiver (`_move_mail`).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
