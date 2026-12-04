"""TD-2520: every place beside the design that states the acting rule names `permit`'s `decide` as its one
exception, held by the director seat or a repo's prompts seat (design §4.8 *Grants*, §9 invariant 11)."""

import inspect
import pathlib

from sessionorc import mail

ROOT = pathlib.Path(__file__).parents[1]


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_act_gate_docstring_names_the_permit_exception():
    doc = _flat(inspect.getdoc(mail.act_gate) or "")
    assert "`permit` grant" in doc and "prompts seat" in doc and "director seat" in doc


def test_grant_comments_name_the_prompts_seat():
    models = (ROOT / "src/sessionorc/models.py").read_text(encoding="utf-8")
    block = _flat(models.split("ALL_GRANTS = ", 1)[0].rsplit("GRANTS = ", 1)[1])
    assert "director seat" in block and "prompts seat" in block
    org = next(
        line
        for line in (ROOT / "src/shiftlead/org.py").read_text(encoding="utf-8").splitlines()
        if line.startswith("DIRECTOR_GRANT")
    )
    assert "only the director seat" not in org and "prompts seat" in org


def test_skill_and_primer_name_the_permit_exception():
    for rel in ("src/shiftlead/skill.md", "docs/briefs/techlead-context.md"):
        text = _flat((ROOT / rel).read_text(encoding="utf-8"))
        assert "The one exception" in text and "`permit` grant" in text, rel
        assert "director seat or a repo's prompts seat" in text, rel
