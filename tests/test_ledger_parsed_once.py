"""A reading parses its ledger once (design §4.4 *A ledger is parsed once a reading*, TD-4487): `ledger.read` runs
in one of ledgerboard's runs, looks again for what waits on the person only where an entry has no number, and finds
an id among the held ones by an index of their numbers. None of the three changes what is read."""

from __future__ import annotations

import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sessionorc import entryid, ledger
from sessionorc import ledgerboard as lb

NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)
MOVED = "# Ledger\n\nLedgerboard: 4\nPeople: paul\n\n"
ENTRIES = (
    "## TD-001: a step\n\n**Priority:** High\n**Owner:** grinder\n**Kind:** build\n"
    "**Blocked by:** step (paul)\n\n**Last step:** Buy it.\n\n"
    "## TD-042: waits on others\n\n**Priority:** Low\n**Blocked by:** TD-1, TD-0002, TD-42, TD-999\n\n"
)
LOOSE = (
    "## Buy the thing\n<!-- ledgerboard: unnumbered/2026-12-01-deadbeef.md -->\n\n**Priority:** Low\n"
    "**Blocked by:** step (paul)\n\n**Last step:** Buy it.\n"
)
ARCHIVE = (
    "# Archive\n\n## TD-002: gone\n\n**Priority:** Low\n**Part of:** TD-42\n**Status:** Resolved\n\n"
    "**Resolved:** 2026-12-01, PR #1.\n"
)


def _repo(root: Path, text: str) -> Path:
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "technical_debt.md").write_text(text, encoding="utf-8")
    (root / "docs" / "technical_debt_archive.md").write_text(ARCHIVE, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def _counted(monkeypatch: pytest.MonkeyPatch, name: str) -> list[str]:
    """The first argument of each call of `lb.<name>`, as ledgerboard's own callers make it too."""
    calls: list[str] = []
    real = getattr(lb, name)

    def counting(first, *args, **kwargs):
        calls.append(str(first))
        return real(first, *args, **kwargs)

    monkeypatch.setattr(lb, name, counting)
    return calls


@pytest.mark.unit
def test_one_reading_parses_each_text_once_and_the_next_parses_them_again(tmp_path, monkeypatch):
    root = _repo(tmp_path / "r", MOVED + ENTRIES + LOOSE)
    parsed = _counted(monkeypatch, "_parse_entries")
    ledger.read(root, NOW)
    first = Counter(parsed)
    assert any("## TD-002: gone" in text for text in first), "the archive is among them"
    assert set(first.values()) == {1}
    ledger.read(root, NOW)
    assert Counter(parsed) == Counter({text: 2 for text in first}), "nothing is kept between two readings"


@pytest.mark.unit
def test_what_waits_on_the_person_is_worked_out_again_only_for_an_entry_with_no_number(tmp_path, monkeypatch):
    plain, loose = _repo(tmp_path / "a", MOVED + ENTRIES), _repo(tmp_path / "b", MOVED + ENTRIES + LOOSE)
    calls = _counted(monkeypatch, "person_needs")
    got = ledger.read(plain, NOW)[0]
    assert len(calls) == 1 and got["unnumbered"] == [] and got["needs"]
    calls.clear()
    got = ledger.read(loose, NOW)[0]
    assert len(calls) == 2
    (row,) = got["unnumbered"]
    assert (row["title"], row["need"]["id"]) == ("Buy the thing", "unnumbered/2026-12-01-deadbeef.md")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("tid", "held", "want"),
    [
        ("TD-4", ["SL-004", "TD-005"], "SL-004"),  # held under another prefix
        ("TD-4", ["TD-0004"], "TD-004"),  # held at another width
        ("TD-004", ["TD-04", "TD-4"], "TD-004"),  # held twice
        ("TD-4", ["SL-004", "TD-004"], "SL-004"),  # held twice: the first held spelling
        ("TD-7", ["TD-004", "not an id"], "TD-007"),  # not held
    ],
)
def test_the_index_answers_as_spelled_does(tid, held, want):
    assert entryid.spelled_in(tid, entryid.by_number(held)) == entryid.spelled(tid, held) == want


@pytest.mark.unit
@pytest.mark.parametrize("preamble", ["# Ledger\n\n", MOVED], ids=["not moved", "moved"])
def test_the_reading_is_what_it_was_without_the_three_changes(tmp_path, monkeypatch, preamble):
    root = _repo(tmp_path / "r", preamble + ENTRIES + (LOOSE if preamble == MOVED else ""))
    got = ledger.read(root, NOW)
    # as before: no run, and each id looked for by going through every held one
    monkeypatch.setattr(entryid, "spelled_in", lambda tid, index: entryid.spelled(tid, index.values()))
    assert ledger.read.__wrapped__(root, NOW) == got
    reading, archived = got
    assert [e["id"] for e in archived] == ["TD-002"]
    assert next(e for e in reading["entries"] if e["id"] == "TD-042")["blocked_ids"] == [
        "TD-001",
        "TD-002",
        "TD-042",
        "TD-999",
    ]
    assert len(reading.get("unnumbered", [])) == (1 if preamble == MOVED else 0)
