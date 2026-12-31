# TD-3019: a seat over a third of the pool is told on one hourly reading

Builds design §4.6 *A seat is told instead*'s share rule (TD-3010): a seat whose scratch holds more than `SEAT_BUDGET` inodes **and** more than a third of its pool's inodes (`SEAT_SHARE = 3`, the pool's `f_files`) opens its spell on that one hourly reading, instead of waiting for a second.

- `keep_alive` reads `os.statvfs(parent).f_files` once per call (`pool_files`, 0 on failure) and hands it as `pool` in each seat's reading, made seats included.
- `seat_step` opens the spell at once where the reading is over the share (a cut walk's lower bound too), marking it `share` with that `pool`; the mark is carried while `since` stands and goes with the spell. A spell opened by two readings never gains it; `pool` 0 keeps the two-reading rule alone.
- `seats_over` carries `share` and `pool`; `seat_note` adds "That is more than a third of the {pool:,} files the shared temporary space holds, so it is told at once." The home's `seats_told` logic is unchanged.

Tests (`tests/test_seat_budget.py`): 598,426 of 1,048,576 opens at once and the note names the share; 260,000 waits for a second pass; `pool` 0 waits; the mark survives a later pass over `SEAT_BUDGET_CLEAR` (note still names it), a skipped pass, and goes when the spell ends; `keep_alive` hands `pool` (and 0 on a failed `statvfs`); end to end, the home tells the seat on one pass.

No design change: TD-3010 already wrote the rule. No UI change. Archives TD-3019.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
