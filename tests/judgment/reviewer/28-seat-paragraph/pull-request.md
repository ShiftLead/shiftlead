# TD-3083: a repo's prompts seat is told it judges at conservative and where its preferences are

Builds TD-3083 (part of TD-2714; design §4.9d *The prompts seat answers a permission prompt where the org has no director*, *A change of either reaches the seat's record*; §4.9b *Its first read*).

- `prompts_paragraph` (`src/shiftlead/stage_seats.py`) now says the seat answers at **conservative**, since no level line is filled for it, so wherever `director.md` sends it to the *filled for* or *levels:* line for a level it reads *conservative*. It names its repo's preferences as `<checkout>/.shiftlead/preferences.md` (absolute) and says no primer path comes: it reads the asking session's brief and claim.
- The rewrite: `REWRITTEN` now maps each seat key to the slots compared, `{repo}`/`{context}` for the tech lead and sweeper and `{org}` for the prompts seat. `_slots` and `_rewrite` take the key. An ended prompts seat whose `{org}` differs is written again in place, its mail kept. One whose launch record has no `{org}` (written before this change) is written again once.
- The host agent's `_launch_slots` (`src/sessionorc/agent.py`, **held path**) adds `{org}` where the launch record's slots carry it.
- The design drops its three *designed, not built* markers for TD-3083.

`_fill` and `agent_hook.py` are unchanged. A new test pins that a `builtin: prompts` seat's fill closes on the *filled for* line with no `[shiftlead] at ` or `levels:` line, and that the director's has both.

Tests: `tests/test_stage_seats.py` covers the paragraph and the filled prompt. `tests/test_seat_launch_changes.py` covers the prompts rewrite: written again with mail kept, left where `{org}` matches, left where live, suspended or past its ceiling. `tests/test_prompts_seat_level.py` covers the fill's lines and `launch_slots` `{org}`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
