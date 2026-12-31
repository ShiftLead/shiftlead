# TD-3989: a folder that cannot be listed no longer keeps a copy from being released

TD-3989: a folder that cannot be listed no longer keeps a copy, a test run or a tool temp entry from being released.

**Decision:** every rule that takes a directory opens such a folder of this uid the way the scratch rule does since TD-3985. That covers the hourly release of test runs and `copies/`, the pressure pass's rules 1, 3 and 4, and *tool temp*. Design §4.6 *A folder that cannot be listed* says so.

- The quiet walk opens shut folders as it goes and puts their modes back. Git-work reads and size reads are opened too. A dry run gives no bit.
- A shut folder's change time is left out. Putting a mode back moves it, so a copy read each hour would never have read as quiet.
- A folder that stays shut (another uid's) now lists the copy or tool temp entry as kept, *unreadable: '<folder>'*. Before, a copy was skipped silently.
- One existing test expected a folder of mode 000 to keep a finished test run; it now uses a folder that stays shut.

**Tests:** `tests/test_shut_folders.py`. 11 of its 12 fail without the change; the other guards that a fresh write inside a shut folder still counts.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
