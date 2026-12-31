# TD-4406: a build ends each finding of a grouped entry, and may leave the rest

Builds design §4.9c *A build ends each finding, and may leave the rest* and, for the build and its review, *A line no test runs ends in one of three ways*.

- `findings.py`: the one reader of a findings line and its end, and the check.
- `work-pushed` at a build stage whose next is `merge` or a review checks an entry with a `Group:`, archived or left behind a last step, at the head and on the default branch.
- The build and review of such an entry are told their words; the offer reads the `Group:` kind.
- Two readings settled here and written into the design and history: a line whose own words hold an arrow, and "the same kind" for `left to` (the `Group:`'s).
- Files TD-4437: a one-file ledger's archived entry is not seen by `work-pushed` (there before this change).

No page changes.

Tests: `tests/test_findings.py` (with the three calls taken out, 30 of its 48 fail). The full run had 28 failures: 26 were older fakes and a keyword call that did not fit the new reads, fixed; `test_queue_card_find_browser` and `test_ui_inbox_timing` are timing tests that pass alone.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
