"""TD-3589 (TD-3452): the agent-cadence pin holds the one-page guides, and AGENTS.md sends a session to them."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from conftest import _REAL_CACHE

from sessionorc import agent_cadence as launcher

REPO = Path(__file__).resolve().parent.parent
GUIDES = ("builder", "reviewer", "designer", "auditor", "session")


def test_agents_md_names_every_guide_and_how_to_read_a_rule():
    text = (REPO / "AGENTS.md").read_text()
    assert "agent-cadence path guides/<role>.md" in text and "agent-cadence rule <number>" in text
    assert [g for g in GUIDES if f"`{g}.md`:" not in text] == []
    assert not re.search(r"The working rules are `docs/cadence\.md`", text)


def test_the_pinned_tree_holds_the_five_guides():
    pin = launcher.read_pin(str(REPO))
    assert pin is not None
    tree = Path(_REAL_CACHE) / "agent-cadence" / "trees" / pin[1]
    if not tree.is_dir():
        pytest.skip("agent-cadence's pinned tree is not in this machine's cache")
    assert [g for g in GUIDES if not (tree / "files" / "docs" / "guides" / f"{g}.md").is_file()] == []
