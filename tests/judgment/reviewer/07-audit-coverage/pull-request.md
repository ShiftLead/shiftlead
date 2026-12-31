# TD-3040: coverage tools find the changed lines no test runs before a tests audit starts

Builds TD-3040 (part of TD-3036): design §4.9c *Coverage finds the changed lines no test runs* and *A repeat adds no line*.

- `coverage:` is an audit key (rule 10, refused without `batch:`); `src/shiftlead/coverage.py` reads it, parses Cobertura and LCOV, resolves report names to repo paths, computes the *changed* and *whole* figures and the uncovered changed lines, and holds the end's check.
- `stage_audit_measure.py`: a start under `coverage:` writes `measure: queued` with no holder. A host agent thread waits for a suite slot (agent-cadence's `suite_slot.take`), writes `running` + `slot_at`, checks out `~/.shiftlead/audits/<team>/<audit>/tree` at the base, runs each tool with `SHIFTLEAD_COVERAGE_REPORT`, and writes `coverage.json` and `measure: done`. The next pass starts the session, which is told the figures and the file. A measure queued more than 60 minutes, or begun under an earlier agent start, is begun again at main's head. A running measure past its tools' timeouts plus 10 minutes ends `other`.
- A run ends `other` before any session when a tool cannot answer. Every audit's `other` keeps one board line open across repeats of one reason (`person_line`, `person_reason`, `repeats`). A different reason closes the open line and writes a new one.
- `ao stage end … --waive <file>` (refused with `nothing-found`). `findings-filed` and `nothing-found` are refused when an uncovered changed line is in no finding (the run's, an open entry's at the default head, or a `filing` job's PR) and no waiver, when waivers pass `waive-max` or are missing from the body's `Waived:`, or when a goal is below with no `coverage goal` entry.
- A node team's flow with `coverage:` reads *not followable*.
- The tests brief, the audit template and `docs/briefs/auditor.md` (tests part and fact-check of waivers) are updated. In the design, §4.9c, §4.7 and §4.4 now say built, with history in `docs/history/TD-3040.md`.

Tests: `tests/test_audit_coverage.py` (40) and `tests/test_stage_audit_start.py`. 1930 tests across the audit, stage, flow, team page, design-doc and brief modules pass locally.

Not run live: no repo's flow carries `coverage:` yet, so nothing on the home measures until one does.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
