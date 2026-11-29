"""Every document that lists the built-in roles lists all of them (TD-2437): the glossary's *role* entry
names each of `PRESETS`, design §4.8's preset table has a row for each, and the primer and §4.5a's New
session **Role** row point at the glossary rather than keep a partial copy."""

from __future__ import annotations

import pathlib
import re

import pytest
from design_doc import section

from shiftlead.repoconfig import PRESETS

pytestmark = pytest.mark.unit

DOCS = pathlib.Path(__file__).resolve().parent.parent / "docs"


def _glossary_role_entry() -> str:
    text = (DOCS / "glossary.md").read_text(encoding="utf-8")
    m = re.search(r"^- \*\*role\*\* — .*?(?=^- \*\*)", text, re.M | re.S)
    assert m, "the glossary has no *role* entry"
    return m.group(0)


def test_the_glossary_names_every_built_in_role():
    entry = _glossary_role_entry()
    missing = [name for name in PRESETS if f"`{name}`" not in entry]
    assert not missing, f"the glossary's role entry leaves out {missing}"


def test_the_preset_table_has_a_row_for_every_built_in_role():
    rows = re.findall(r"^\| `([a-z-]+)`", section("4.8"), re.M)
    assert set(PRESETS) <= set(rows), f"§4.8's preset table has no row for {sorted(set(PRESETS) - set(rows))}"


def test_the_primer_and_the_role_row_point_at_the_glossary():
    primer = (DOCS / "briefs" / "techlead-context.md").read_text(encoding="utf-8")
    line = next(ln for ln in primer.splitlines() if ln.startswith("- **Roles** (§4.8)"))
    assert "glossary" in line
    row = next(ln for ln in section("4.5a").splitlines() if "**Role** pick + **Lane** field" in ln)
    assert "the glossary's *role* entry" in row and "built-in `grinder`, `hunter`, `manager`" not in row
