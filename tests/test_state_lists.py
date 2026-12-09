"""TD-2615: every list of a session's states names every value of ``State``."""

from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

from sessionorc.models import State

ROOT = Path(__file__).resolve().parent.parent
STATES = set(get_args(State))


def _ticked(text: str) -> set[str]:
    return set(re.findall(r"`([a-z?-]+)`", text))


def test_skill_state_table_names_every_state():
    text = (ROOT / "src/shiftlead/skill.md").read_text()
    table = text.split("## States (design §4.2)", 1)[1].split("\n## ", 1)[0]
    rows = {m.group(1) for m in re.finditer(r"^\| `([a-z?-]+)`", table, re.M)}
    rows |= {m.group(1) for m in re.finditer(r"^\| `[a-z?-]+` / `([a-z?-]+)`", table, re.M)}
    assert rows >= STATES, STATES - rows


def test_glossary_states_line_names_every_state():
    text = (ROOT / "docs/glossary.md").read_text()
    entry = text.split("- **states** — ", 1)[1].split("\n- **", 1)[0]
    assert _ticked(entry) >= STATES, STATES - _ticked(entry)


def test_goal_one_names_every_state():
    text = (ROOT / "docs/design/2-goals.md").read_text()
    goal = text.split("1. **One view**", 1)[1].split("\n2. ", 1)[0]
    assert _ticked(goal) >= STATES, STATES - _ticked(goal)
