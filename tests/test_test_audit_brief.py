"""TD-2933 (design §4.6 *Where a session's working files go*, §6 *A session runs one test run at a time*, TD-2871):
the tests audit's part of the auditor brief says a session runs one test run at a time and how a mutation
run is done."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def _running_the_suite() -> str:
    text = (ROOT / "docs/briefs/auditor.md").read_text(encoding="utf-8")
    tests_audit = text[text.index("## If your run is the tests audit") : text.index("## If your run is the code audit")]
    assert "\n## " not in tests_audit[1:], "the tests audit's part ends where the code audit's starts"
    return tests_audit[tests_audit.index("**Running the suite.**") :]


@pytest.mark.unit
def test_the_tests_audit_runs_one_test_run_at_a_time_and_says_how_a_mutation_run_is_done():
    part = _running_the_suite()
    assert "**A session runs one test run at a time** (design §6)" in part
    assert "never start two test runs, or a pool of them, at once" in part
    for step in (
        "**A mutation run**",
        "one mutant at a time, in one clone under `$SHIFTLEAD_SCRATCH/copies/<name>/`",
        "the tree restored after each",
        "`PYTHONPATH=$PWD/src /home/kmaster/shiftlead/.venv/bin/python -m pytest …`",
        "without it the run stops before any test",
        "`sleep 15` inside the loop's own background command",
        "one background command under `timeout 3600`",
        "appended to a file under `$SHIFTLEAD_SCRATCH` as each mutant ends",
        "a surviving mutant is run alone once more before it is filed",
        "`mv` to `$SHIFTLEAD_SCRATCH/copies/.gone-<name>`",
    ):
        assert step in part, step


@pytest.mark.unit
def test_the_docs_audit_part_carries_no_mutation_run():
    text = (ROOT / "docs/briefs/auditor.md").read_text(encoding="utf-8")
    docs_audit = text[text.index("## If your run is the docs audit") : text.index("## If your run is the tests audit")]
    assert "mutation run" not in docs_audit
