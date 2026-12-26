"""TD-3647, design §4.9c *A design says what would make it not worth keeping*: who is told the three questions, that
their words are in one file of the package, and that the section they are answered in stays when an entry archives."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import pinned_script
from test_stage_start import builtin

from sessionorc import brief
from shiftlead import repoconfig, stage_make, stage_start, teams

ROOT = Path(__file__).parents[1]
FILE = stage_start.WORTH_KEEPING
WORDS = FILE.read_text(encoding="utf-8").strip()
QUESTIONS = ("*Stores or adds*", "*Replaces*", "*Not worth keeping if*")


def told(key: str, **work) -> str:
    stage = stage_start.stage_of(builtin("design-wise"), key)
    return stage_start.told(stage, key, stage_start.Work("TD-7", **work), adds_review=False)


def test_the_file_holds_the_three_questions():
    assert all(q in WORDS for q in QUESTIONS) and "`Worth keeping:`" in WORDS


def test_a_design_stage_is_told_to_answer_them():
    text = told("design")
    assert WORDS in text and "answer them" in text and "check the answers" not in text


def test_a_review_of_a_design_is_told_to_check_the_answers():
    text = told("first-read", design_read=True)
    assert WORDS in text and "check the answers" in text and "is a blocking one" in text


@pytest.mark.parametrize(
    ("key", "work"),
    [
        ("review", {}),  # a review of a build
        ("build", {}),
        ("build", {"live_check": True}),
        ("design", {"live_check": True}),
        ("first-read", {"design_read": True, "live_check": True}),
    ],
)
def test_no_other_session_is_told_them(key, work):
    text = told(key, **work)
    assert WORDS not in text and not any(q in text for q in QUESTIONS)


@pytest.mark.parametrize(
    ("history", "reads"),
    [
        ([], False),
        ([("design", "work-pushed")], True),
        ([("design", "work-pushed"), ("first-read", "changes-wanted")], True),
        ([("design", "work-pushed"), ("build", "work-pushed")], False),
        ([("build", "design-needs-changing"), ("design", "work-pushed")], True),
        ([("design", "no-design-needed"), ("build", "work-pushed"), ("review", "changes-wanted")], False),
        ([("gone", "work-pushed")], False),
    ],
)
def test_a_review_reads_a_design_where_the_latest_work_pushed_row_is_a_design_stages(history, reads):
    record = {"history": [{"from": f, "outcome": o} for f, o in history]}
    assert stage_make._design_read(record, builtin("design-wise")) is reads


def test_the_no_stage_designers_brief_holds_them_and_a_replay_reads_the_file_again(tmp_path, monkeypatch):
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    text, made = repoconfig.resolve_role(repoconfig.load(tmp_path), "designer").compose()
    assert WORDS in text and "{worthkeeping}" not in text
    assert made["slots"]["{worthkeeping}"] == {"file": str(FILE)}
    again, sources = brief.fill(made, merged=False)
    assert WORDS in again and str(FILE) in [s["path"] for s in sources]
    # a record made before the slot is told what it was told before, never the slot's own word
    del made["slots"]["{worthkeeping}"]
    assert "{worthkeeping}" not in brief.fill(made, merged=False)[0]


@pytest.mark.parametrize("role", ["grinder", "reviewer"])
def test_no_other_roles_brief_holds_them(tmp_path, role):
    text, _ = repoconfig.resolve_role(repoconfig.load(tmp_path), role).compose()
    assert not any(q in text for q in QUESTIONS)


def test_the_three_questions_are_in_one_file_of_the_package_and_in_no_other_brief():
    files = [p for p in (ROOT / "src").rglob("*") if p.suffix in (".md", ".py", ".yml", ".html", ".j2")]
    files += [*(ROOT / "docs" / "briefs").rglob("*.md")]
    holding = sorted({p for p in files for q in QUESTIONS if q in p.read_text(encoding="utf-8")})
    assert holding == [FILE]


def test_archive_keeps_the_section(tmp_path):
    ledger = tmp_path / "docs" / "ledger"
    (ledger / "archive").mkdir(parents=True)
    (ledger / "README.md").write_text("# Ledger\n")
    section = "**Worth keeping:** - *Stores or adds*: nothing.\n- *Replaces*: nothing.\n- *Not worth keeping if*: x.\n"
    (ledger / "TD-001.md").write_text(
        "## TD-001: A design\n\n**Priority:** Low\n**Type:** feature\n**Added:** 2026-01-01\n**Owner:** designer\n"
        "**Kind:** design-first\n**Status:** Open\n\n**Why:** w\n\n**Done when:** d\n\n" + section
    )
    env = {**os.environ, "AGENT_CADENCE_REG_DIR": str(tmp_path / "reg")}
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
    done = subprocess.run(
        [sys.executable, str(pinned_script("ledger.py")), "archive", "TD-001", "--why", "Designed."],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr + done.stdout
    assert section.strip() in (ledger / "archive" / "TD-001.md").read_text(encoding="utf-8")
