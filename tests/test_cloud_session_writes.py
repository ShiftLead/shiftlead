"""A cloud session writes no new entry, takes no id and types no board line: its PR's reader files what it names
(AGENTS.md *If you are a cloud session*; design §4.4 *Without the home*; TD-2745). Neither the memory that walks a
cloud design round nor §4.4's paragraph on sessions without the home asks it for one."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _without_the_home() -> str:
    text = (ROOT / "docs" / "design" / "4.4-host-agent.md").read_text()
    start = text.index("**Without the home.**")
    return text[start : text.index("**Why not subtask ids**", start)]


@pytest.mark.unit
def test_the_cloud_round_memory_asks_for_no_board_line_entry_or_id():
    text = (ROOT / "docs" / "claude-memory" / "cloud-design-round.md").read_text()
    assert "- [ ]" not in text  # a typed board line
    assert "ledger_next_id" not in text  # an id of its own
    assert not re.search(r"ledger\.py new|build entries\s+`Owner", text)  # an entry of its own
    assert "reader files them" in text


@pytest.mark.unit
def test_without_the_home_gives_a_cloud_session_no_id():
    para = " ".join(_without_the_home().split())
    runs = para[: para.index("It reserves on the same counter")]
    assert "cloud session" not in runs  # not among those that run the counter
    assert "A cloud session ([ADR 2026-09-24](../decisions/2026-09-24-cloud-sessions.md)) takes no id at all" in para
    assert "reader files it" in para
