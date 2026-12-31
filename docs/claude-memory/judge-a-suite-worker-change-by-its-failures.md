---
name: judge-a-suite-worker-change-by-its-failures
description: "Before calling a suite worker (or a change to its slots) better or worse, compare the machines over the same hours and read which tests failed: main's broken and flaky tests move every machine's pass rate"
metadata:
  type: feedback
---

A machine's pass rate for full prechecks says as much about the tests on main as about the machine. In the trial of two checks at once on kworker2 (2026-12-24 to 12-28) three readings were wrong in turn:
- six overlapping pairs looked fine, and a second, larger count put the gain at about 40% more good checks; a third, over 160 overlapping checks, showed about no gain, with 46% of them passing (73);
- one check at a time was then expected to pass about 79%, from 28 runs; over the next two and a half days it passed 53% (49 of 92), and kworker1, which had not changed, fell from 74% to 56%;
- once #7462 (TD-3890) and #7418's change to `tests/test_term_wire.py` were on main, the two workers passed 42 of 51 with no change to either.

**Why:** Paul was told twice that a setting helped when the count was too small or the tests had changed under it.

**How to apply:** the runs are `~/.cache/agent-cadence/suites/use.jsonl`, one line each (`worker`, absent for this machine; `scope`, `ended`, `commit`, `at`, `ran_s`). Compare with a machine whose setting did not change, over the same hours, and give the count beside the rate. Group the failures by test, from each commit's `cadence/precheck` status, and the comment it links when the names do not all fit (`+N more`). For a test that fails again and again, check whether the failing heads had its fix (`git merge-base --is-ancestor`) before blaming the machine. The setting is `[[suite-workers]]` in `~/.config/agent-cadence/cadence.toml` (cadence §4.12.16), which is Paul's to change. See [[agent-settings-are-the-persons]].
