# TD-3508: pass a job's protected-only review stage that has nothing to read

TD-3508: the review meant only for protected files also read job pull requests that touch none.

The jobs' pass had no act for it, so every job at an `only-when: protected-files` stage was offered a session.

- `stage_job.choose` now takes `pass` before offering a review session, by the entry road's `nothing_to_read_on`.
- The reading of a pull request's files is one function for both roads (`stage_fetch.judged_files`).
- A passed stage writes `{head, passed}` and takes the stage's `ship` move, through the same routing `ao stage end` uses for a job (limits and cap counted).
- Unread protected files, head or file list keep the review.
- Design §4.9d says so; history in `docs/history/TD-3508.md`.

Tests: `tests/test_stage_job_pass.py` (passes and waits on the merge; kept for a protected file or an unread one; counted move), `test_stage_job_tick.py` (merged the same tick), `test_stage_tick.py` (the tick hands over repo and protected files).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
