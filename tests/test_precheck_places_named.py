"""TD-2834, design §4.6: a precheck's two places under `/var/tmp` are both named, and the clean worktree's is §6's.

agent-cadence's precheck makes its clean worktree under `/var/tmp/agent-cadence-<uid>` (or `CADENCE_PRECHECK_DIR`);
`/var/tmp/pc.*` is only this repo's `precheck` command's own temp. No passage of §4.6 or of a role brief gives
`/var/tmp/pc.*` as the only precheck path there.
"""

import os
from pathlib import Path

from sessionorc import promote

ROOT = Path(__file__).resolve().parents[1]
TRANSPORT = ROOT / "docs" / "design" / "4.6-transport.md"
POLICIES = ROOT / "docs" / "design" / "6-policies.md"
BRIEFS = ROOT / "src" / "shiftlead" / "briefs"
CLEAN = "/var/tmp/agent-cadence-<uid>"


def _paragraphs_naming_pc(text: str) -> list[str]:
    return [p for p in text.split("\n") if "/var/tmp/pc.*" in p]


def test_transport_names_both_places_wherever_it_names_pc():
    lines = _paragraphs_naming_pc(TRANSPORT.read_text())
    assert len(lines) >= 3
    for line in lines:
        assert "the one place" not in line, line
    # Each passage naming the repo command's temp names the tool's clean worktree beside it.
    text = TRANSPORT.read_text()
    assert text.count(CLEAN) >= 3
    assert "CADENCE_PRECHECK_DIR" in text


def test_transport_and_policies_name_the_same_clean_worktree_place(monkeypatch):
    assert CLEAN in POLICIES.read_text()
    assert CLEAN in TRANSPORT.read_text()
    monkeypatch.delenv("CADENCE_PRECHECK_DIR", raising=False)
    assert promote.precheck_roots()[0] == Path(f"/var/tmp/agent-cadence-{os.getuid()}")


def test_briefs_never_give_pc_as_the_precheck_place_alone():
    briefs = [p for p in sorted(BRIEFS.glob("*.md")) if "/var/tmp/pc.*" in p.read_text()]
    assert briefs
    for p in briefs:
        for line in _paragraphs_naming_pc(p.read_text()):
            assert CLEAN in line, p.name
            assert "a precheck's `/var/tmp/pc.*` and" not in line, p.name
