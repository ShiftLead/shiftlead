# TD-3854: full spells are kept 90 days, and /tmp is watched as a pool of its own

TD-3854 (part of TD-3844).

**What changed** (design §4.6 *A lasting record of full spells*)
- `disk.json` gains `full_log`: `since`, `watched` (pool → since when it has been read) and `spells` (pool, path, since, until, lowest), an ended spell kept 90 days. The hourly rewrite carries it over, a failed write is tried again, and the `disk` reading carries it; the home keeps no copy. `full` and its readers are unchanged.
- The pool `tmp`: `/tmp` where it lies on another file system than every scratch pool. Never reclaimed from, *low* on the reading alone (so it gets the existing *temporary space low* row), and its spells go to `full_log` alone, so nothing is held back by them.
- `ao disk` prints per pool *full N times since <date>, last 23:11 to 23:14*, or *not full since <date>*.

**Two additions the design had not said, now written into it:** a spell is logged as it begins (`tmp`'s open spell has no `full` to carry it over a restart), and `watched` keeps *not full since* from claiming time a pool was never read.

No file under `src/shiftlead/ui/` changes: the Inbox row draws any pool name already. On kmaster no `tmp` pool appears today, since scratch is in `/tmp`.

**Tests** (`tests/test_full_disk.py`, stubbed readings): the seven new ones fail without the change. A test run watches no `/tmp` unless it says so (`tests/conftest.py`). Full suite on this machine at load about 50: 16000 passed, 6 failed; all six pass run alone, and each is already named by an open entry (TD-3850, TD-3525, TD-3489/3490, TD-3887, TD-3702, TD-3882). Lint is clean.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
