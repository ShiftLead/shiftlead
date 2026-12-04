"""Every document that lists the built-in roles lists all of them (TD-2437): the glossary's *role* entry
names each of `PRESETS`, design §4.8's preset table has a row for each, and the primer and §4.5a's New
session **Role** row point at the glossary rather than keep a partial copy; §4.8's icon sentence, its
*message me when* defaults and its context-bound list, and §6 rule 5's, name every preset that carries one."""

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


def _paragraph(text: str, lead: str) -> str:
    start = text.index(lead)
    end = text.find("\n\n", start)
    return text[start : end if end >= 0 else len(text)]


def test_the_icon_sentence_names_every_built_in_icon():
    sentence = _paragraph(section("4.8"), "The built-ins carry `manager: flag`")
    sentence = sentence[: sentence.index("**A card")]
    for name, preset in PRESETS.items():
        icon = preset.get("icon")
        if icon:
            assert f"`{name}: {icon}`" in sentence, f"§4.8's icon sentence leaves out {name}: {icon}"
        else:
            assert f"`{name}`" in sentence, f"§4.8's icon sentence does not say {name} carries none"


def test_the_message_defaults_name_every_built_in_role():
    para = _paragraph(section("4.8"), "**A role says when to message it.**")
    flat = " ".join(para.split())
    plain = flat.replace("`", "")
    for name, preset in PRESETS.items():
        assert f"`{name}`" in flat, f"§4.8's message defaults leave out {name}"
        msg = preset.get("message")
        assert not msg or msg in plain, f"§4.8 does not give {name}'s message as PRESETS has it"


def test_the_context_bound_lists_name_every_built_in_that_writes_one():
    writers = [name for name, preset in PRESETS.items() if preset.get("context")]
    para = " ".join(_paragraph(section("4.8"), "**A role has a context bound.**").split())
    policies = " ".join((DOCS / "design" / "6-policies.md").read_text(encoding="utf-8").split())
    rule = policies[policies.index("5. **Context bound.**") :][:1200]
    for name in writers:
        assert f"`{name}`" in para, f"§4.8's context bound leaves out {name}"
        assert name in rule, f"§6 rule 5 leaves out {name}"
