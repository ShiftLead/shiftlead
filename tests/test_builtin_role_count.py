"""TD-2472: no document counts the built-in roles differently from `PRESETS`."""

import re
from pathlib import Path

from shiftlead.repoconfig import PRESETS

ROOT = Path(__file__).resolve().parent.parent
NUMBERS = {
    w: i
    for i, w in enumerate(
        ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
    )
}
COUNT = re.compile(
    r"\b(" + "|".join(NUMBERS) + r"|\d+)\s+(?:are\s+built[- ]in|built-in\s+(?:presets|roles))\b",
    re.IGNORECASE,
)


def _counts(path: Path) -> list[int]:
    text = " ".join(path.read_text().split())
    return [int(m) if m.isdigit() else NUMBERS[m.lower()] for m in COUNT.findall(text)]


def test_no_document_miscounts_the_built_in_roles():
    files = [ROOT / "docs/design/5-configuration.md", ROOT / "src/shiftlead/team_skill.md"]
    for path in files:
        wrong = [n for n in _counts(path) if n != len(PRESETS)]
        assert not wrong, f"{path.name} counts {wrong} built-in roles; PRESETS holds {len(PRESETS)}"


def test_the_pattern_catches_the_old_wording():
    assert COUNT.findall("the three built-in presets with") == ["three"]
    assert COUNT.findall("Seven are built in —") == ["Seven"]
