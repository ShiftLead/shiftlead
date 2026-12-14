"""TD-2531 (design §4.9d *Where a switched team's repo rules are named*, *What this repo names*): every live file under
`docs/briefs/` is given to a session — named by `.shiftlead.yml`'s `roles:` — or read because a named brief says to
read it, or it is archived; and each file `roles:` names exists. TD-2532: the tech lead's primer is named too, by
`roles.techlead.primer`, and the loader reads it as named (design §4.9d *The tech lead's primer*)."""

import pathlib

import pytest
import yaml

from shiftlead import repoconfig

ROOT = pathlib.Path(__file__).parents[1]
BRIEFS = ROOT / "docs" / "briefs"

# TD-2837 deletes `docs/briefs/director.md`, a brief for a director of managers that was never built, and removes this
# exception with it; until then it stands neither named nor archived (design §4.9d *What this repo names*).
NOT_YET_GONE = {"director.md"}


def _named() -> dict[str, str]:
    """Each role's `brief:` in `.shiftlead.yml`, by role."""
    roles = (yaml.safe_load((ROOT / ".shiftlead.yml").read_text(encoding="utf-8")) or {}).get("roles") or {}
    return {r: v["brief"] for r, v in roles.items() if isinstance(v, dict) and isinstance(v.get("brief"), str)}


def _primer() -> str | None:
    """`roles.techlead.primer` in `.shiftlead.yml`, as written."""
    roles = (yaml.safe_load((ROOT / ".shiftlead.yml").read_text(encoding="utf-8")) or {}).get("roles") or {}
    return (roles.get("techlead") or {}).get("primer")


def _first_reads(brief: str) -> set[str]:
    """The files under `docs/briefs/` that `brief` tells its session to read: the paths in its *First reads*
    paragraph, not any mention (a brief that names a file to update sends nobody to read it)."""
    paras = (BRIEFS / brief).read_text(encoding="utf-8").split("\n\n")
    reads = " ".join(p for p in paras if p.lstrip().startswith("**First reads"))
    return {p.name for p in BRIEFS.glob("*.md") if f"docs/briefs/{p.name}" in reads}


@pytest.mark.unit
def test_each_role_this_repo_runs_names_its_file_and_each_named_file_exists():
    named = _named()
    assert named == {
        "designer": "docs/briefs/designer-ao-1.md",
        "grinder": "docs/briefs/builder.md",
        "reviewer": "docs/briefs/reviewer.md",
        "auditor": "docs/briefs/auditor.md",
    }
    for role, rel in named.items():
        assert (ROOT / rel).is_file(), f"roles.{role}.brief names {rel}, which is not in the repo"


@pytest.mark.unit
def test_every_live_brief_is_named_or_read_because_a_named_one_says_so():
    named = {pathlib.Path(rel).name for rel in [*_named().values(), _primer()] if rel}
    sent = {name for n in named for name in _first_reads(n)}
    live = {p.name for p in BRIEFS.glob("*.md")} - {"README.md"}
    loose = live - named - sent - NOT_YET_GONE
    assert not loose, f"given to no session, read by none, not archived: {sorted(loose)}"
    # the primer, given to the tech lead by `roles.techlead.primer`, and a designer's first read besides
    assert "techlead-context.md" in named
    assert "techlead-context.md" in _first_reads("designer-ao-1.md")


@pytest.mark.unit
def test_the_tech_leads_primer_is_named_and_the_loader_reads_it_as_named():
    # TD-2532: `.shiftlead.yml` names the primer, and the loader gives the tech lead's `{context}` that path
    assert _primer() == "docs/briefs/techlead-context.md"
    role = repoconfig.resolve_role(repoconfig.load(ROOT), "techlead")
    assert role.primer == "docs/briefs/techlead-context.md"
    assert role.primer_path() == "docs/briefs/techlead-context.md"
    assert not role.primer_missing()


@pytest.mark.unit
def test_the_readme_lists_each_live_brief_and_what_archive_holds():
    readme = (BRIEFS / "README.md").read_text(encoding="utf-8")
    for p in BRIEFS.glob("*.md"):
        if p.name not in {"README.md", *NOT_YET_GONE}:
            assert f"| `{p.name}` |" in readme, p.name
    for gone in ("grinder-ao-1.md", "grinder-ao-2.md", "manager-ao-1.md", "docs-audit.md", "test-audit.md"):
        assert (BRIEFS / "archive" / gone).is_file() and not (BRIEFS / gone).exists(), gone
        assert f"`{gone}`" in readme, gone


def test_both_briefs_name_the_check_and_its_widths():
    """design §4.9b *A UI change is verified by its builder* (TD-3170)."""
    for name in ("builder.md", "reviewer.md"):
        text = (ROOT / "docs" / "briefs" / name).read_text(encoding="utf-8")
        line = next((ln for ln in text.splitlines() if "scripts/page_widths.py" in ln), "")
        assert "UI check" in line and "360, 721 and 1101 px" in line, name
        assert all(w in line for w in ("a phone", "the middle", "a desk")), name
