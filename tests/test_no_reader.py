"""TD-4753, design §4.9b *The reader*: no record holds a reader chain, `ao pr held` is no command and no shipped
text names it. A protected change is read by a flow's `only-when: protected-files` review stage
(`test_stage_pass.py`) or by the person (§4.9c *A merge no flow makes*)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sessionorc.models import Session
from shiftlead import cli, orgcheck, repoconfig
from shiftlead import org as orgmod

SRC = Path(__file__).resolve().parent.parent / "src"


@pytest.mark.unit
def test_ao_pr_held_is_no_command(capsys):
    with pytest.raises(SystemExit):
        cli.main(["pr", "held", "12"])
    assert "invalid choice: 'held'" in capsys.readouterr().err


@pytest.mark.unit
def test_no_shipped_text_names_ao_pr_held():
    shipped = [p for p in SRC.rglob("*") if p.suffix in (".py", ".md", ".html", ".js", ".yml")]
    assert len(shipped) > 100
    named = [str(p.relative_to(SRC)) for p in shipped if re.search(r"\bpr\s+held\b", p.read_text(encoding="utf-8"))]
    assert named == []


@pytest.mark.unit
def test_a_record_holds_no_reader_and_a_stored_one_is_dropped_on_load():
    rec = Session(id="ao-x", name="x", kind="interactive", adapter="shell", dir="/tmp", state="idle")
    assert "review" not in rec.to_dict()
    stored = {**rec.to_dict(), "review": {"reader": "techlead", "held": ["**"], "bound": "2h"}}
    assert "review" not in Session.from_dict(stored).to_dict()


@pytest.mark.unit
def test_a_roles_review_still_loads_and_the_check_says_nothing_reads_it(tmp_path):
    (tmp_path / ".shiftlead.yml").write_text("roles: {grinder: {review: {reader: techlead}}}\n")
    assert not hasattr(repoconfig.resolve_role(repoconfig.load(tmp_path), "grinder"), "review")
    org = orgmod.Org(path=tmp_path / "org.yml")
    said = orgcheck.role_prompts(org, [tmp_path], [])
    assert said == [f"{tmp_path / '.shiftlead.yml'}: role grinder: {orgcheck.REVIEW_GONE}"]


@pytest.mark.unit
def test_no_shipped_brief_sends_an_ask_that_carries_a_pull_request():
    # `ao msg --pr` puts a pull request in front of a reader, which no session is (TD-4974 removes the option)
    briefs = list(SRC.rglob("*.md"))
    assert len(briefs) > 10
    sends = re.compile(r"ao msg\b[^`]*--pr\b")
    named = [str(p.relative_to(SRC)) for p in briefs if sends.search(p.read_text(encoding="utf-8"))]
    assert named == []
