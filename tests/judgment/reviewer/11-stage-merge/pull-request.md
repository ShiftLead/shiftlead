# TD-2772: a merging pull request read open by its number gives the kept reading its head

Builds TD-2772.

**What was wrong.** On 2026-12-04 TD-836's build pushed a review fix and ended its stage at `c1ae1b8`; three minutes later the merge stage refused it as *the head is ef7a2ba5d584, not the one the verdict read* and sent it back to build. `ef7a2ba` was the head before the push. The tick does read each `merging` record's pull request by its number every pass (`stage_fetch.with_merging`, TD-2579), but it used that read only when it showed the pull request merged or closed: a read showing it open left the kept reading, minutes old, untouched — and its pre-push head is what `stage_merge.run` compared.

**The change.**
- `with_merging`: a by-number read that shows the pull request open gives every open row of it in the reading the head read then (the open read's own marks — fork, filing — kept). Same head: the reading is returned as it was.
- Design §4.9c (*A merge the home made is never gated again*): one sentence saying so; history line in `docs/history/TD-2772.md`.
- No change to `stage_merge.run`: with the fresh head in the reading, a differing head there is a real push after the stage's end, which stays a refusal as the design says.

**Tests.**
- `test_stage_fetch.py::test_a_merging_pull_request_read_open_at_a_newer_head_gives_the_reading_that_head` — reading at A in both reads, by-number read at B: rows carry B, nothing fetched or kept, `forge_on` reads head B.
- `test_stage_merge.py::test_a_reading_older_than_the_push_is_read_again_and_the_pushed_head_merges` — the *Done when*: record merging at the pushed head, kept reading at the old head; through `with_merging` → `rows_of` → `forge_on` → `run`, the gate runs and the merge lands at the pushed head, no refusal counted.
- The old test that encoded the bug (read open at another head leaves the reading) now asserts the same-head case.

Both new tests fail on main and pass here; stage, ledger and design-doc suites green locally (1596 passed).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
