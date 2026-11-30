"""An open ledger entry's Status is `Open` and nothing else (cadence §2.12; TD-2451), and `ledger.py` refuses any
other word: no text a session is started from, and no design section, tells it to write about an entry there."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEXTS = [
    *sorted((ROOT / "docs" / "briefs").glob("*.md")),  # its archive/ is the record
    *sorted((ROOT / "src" / "shiftlead").rglob("*.md")),
    *sorted((ROOT / "docs" / "design").glob("*.md")),
]
# An entry's Status named as a place to write, or the ledger writer's `--status` given a value. Reading an archived
# entry's Status word (`feedback.md`, §4.7) is no such thing.
WRITES = re.compile(
    r"(?:entry's|entry’s|check's|the|its|a)\s+\*{0,2}Status\b(?!\*{0,2}\s+(?:word|(?:that\s+)?opens|is\s+`|to\s+`Open`))"
    r"|whose\s+[Ss]tatus\s+says"
    r"|\bhas\s+a\s+Status\s+that"
    r"|--status`?\s+(?:…|\"|only)"
)


def _told(text: str) -> list[str]:
    return [" ".join(text[max(0, m.start() - 40) : m.end() + 60].split()) for m in WRITES.finditer(text)]


@pytest.mark.unit
@pytest.mark.parametrize(
    "said",
    [
        'ledger.py set TD-n --kind "live-check #<n>" --status …',
        "`--status` only when not Open",
        "the shared entry's **Status** (*Agreed with",
        "writes what was decided into its Status, never",
        "`Owner: designer`, a Status line with the words",
        "any entry whose status says its design round has not landed",
        "(each `TD-NNN.md` has a\nStatus that says what is built",
    ],
)
def test_the_reading_catches_the_words_it_replaced(said):
    assert _told(said)


@pytest.mark.unit
@pytest.mark.parametrize("path", TEXTS, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_brief_skill_or_design_section_writes_in_an_entrys_status(path):
    assert _told(path.read_text(encoding="utf-8")) == []


@pytest.mark.unit
def test_the_replacements_name_where_the_ledger_tool_writes():
    read = {p.name: " ".join(p.read_text(encoding="utf-8").split()) for p in TEXTS if "vendor" not in p.parts}
    assert "in the shared entry's Log (`ledger.py note`)" in read["skill.md"]
    assert "the shared entry's **Log** (`ledger.py note`" in read["4.10-messages.md"]
    for name in ("README.md", "4.10-messages.md"):
        assert "| a condition on an entry | the entry's **Why** or **Fix** (" in read[name]
    assert "its **Done when** saying what to read" in read["grinder-ao-1.md"]
    assert "the designed entry's Log says *Designed*" in read["designer-ao-1.md"]
