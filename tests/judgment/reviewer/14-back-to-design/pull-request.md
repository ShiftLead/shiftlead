# TD-3852: a build that finds its design wrong goes back to Design, its pull request closed

TD-3852: a build that finds its design wrong goes back to Design, its half-built pull request closed

Builds design §4.9c *A design begun after a build starts clean* (TD-3841). In `design-wise` a build ending `design-needs-changing` now goes to *Design* (three times at most). Before the design's session starts, the home closes the build's open pull requests, makes the entry `design-first` and clears the record. A person's answer naming a design stage does the same.

- When: `flow3.merges_alone` and `stage_end.sets_aside` decide; `set_aside_from` is written by the move itself. `design-needs-changing` on a live check is refused.
- The act: `stage_make.set_aside` asks the forge itself, outside the repo's lock; `board.design_again` writes the entry. It waits on a live build session or an unread node, leaves another login's and an open job's pull requests open, and removes the mark if the record's pull request merged first.
- What sessions are told: `stage_start.told`.
- The home now hands the stage pass `whose`, so the act can tell whose a pull request is.

Tests: `tests/test_stage_set_aside.py`. The new open-pull-request query was also run read-only against this repo. No page under `src/shiftlead/ui/` changes, so there is no UI check. No new press.

The design text was already written; this takes off its *designed, not built* marks.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
