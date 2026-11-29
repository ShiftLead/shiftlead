"""A switched team the org file does not define is read from its settings by the stage pass (design §4.9d *Before and
after the cut-over*, TD-2403): after the cut-over a team made by + New team, or one whose repo's `teams:` block is
gone, still gets its stages and its built-in seats, and `ao org check` does not call it lacking."""

from __future__ import annotations

from pathlib import Path

import pytest

from shiftlead import org as orgmod
from shiftlead import orgcheck, stage_seats, teams

pytestmark = pytest.mark.unit

STARTED = {"t": {"started": {"since": "2026-11-28T00:00:00Z", "by": "person"}}}
SWITCHED = {"t": {"repo": "r", "host": "h", "flow": "build-review"}}


class Home:
    """The home's calls as the pass makes them: every name is free, and `create` records its arguments."""

    def __init__(self) -> None:
        self.created: list[dict] = []

    def __call__(self, method: str, **params):
        if method == "name_check":
            return {"verdict": "free"}
        assert method == "create"
        self.created.append(params)
        return {"id": f"ao-r-{params['name']}"}


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "rules.md").write_text("THE REPO RULES\n")
    (repo / ".shiftlead.yml").write_text("roles: {techlead: {brief: rules.md}, sweeper: {brief: rules.md}}\n")
    return repo


def test_a_switched_team_the_org_file_lacks_is_defined_from_its_settings(root):
    empty = orgmod.Org(path=root / "org.yml")
    got = orgmod.with_switched(empty, SWITCHED, root, "h")
    t = got.teams["t"]
    assert (t.name, t.repo, t.host, t.members, t.flows) == ("t", "r", "h", [], [])
    assert got.checkout("r", "h") == root, "the repo's checkout on this host is the root the pass reads"
    assert empty.teams == {} and empty.checkouts == {}, "a copy: the org read is untouched"


def test_a_team_the_org_file_defines_and_a_team_not_switched_are_left_as_they_are(root):
    defined = orgmod.TeamDef(name="t", repo="r", host="elsewhere")
    org = orgmod.Org(path=root / "org.yml", teams={"t": defined}, checkouts={"r": {"h": Path("/given")}})
    assert orgmod.with_switched(org, SWITCHED, root, "h") is org
    assert orgmod.with_switched(org, {"u": {"flow": "td"}}, root, "h") is org, "no repo: the first shape's"
    got = orgmod.with_switched(org, {"u": {"repo": "r", "host": "h"}}, root, "h")
    assert got.teams["t"] is defined and got.checkout("r", "h") == Path("/given"), "the org file's path stands"


def test_the_pass_writes_a_new_teams_tech_lead_sweeper_and_prompts_seat_with_no_definition_anywhere(root):
    org = orgmod.with_switched(orgmod.Org(path=root / "org.yml"), SWITCHED, root, "h")
    home = Home()
    assert stage_seats.write_techleads(home, org, SWITCHED, {}, STARTED, "h") == ["ao-r-techlead-t"]
    switch = {"on": True, "every": "7d", "off": []}
    assert stage_seats.write_sweepers(home, org, SWITCHED, {}, STARTED, "h", switch) == ["ao-r-sweeper-r"]
    assert stage_seats.write_prompts(home, org, SWITCHED, {}, STARTED, "h") == ["ao-r-prompts-r"]
    assert [(c["name"], c["dir"]) for c in home.created] == [
        ("techlead-t", str(root)),
        ("sweeper-r", str(root)),
        ("prompts-r", str(root)),
    ]


def test_the_pass_without_the_settings_definition_writes_none(root):
    """What TD-2403 found: the org file alone holds no switched team, so no seat was ever written."""
    home = Home()
    assert stage_seats.write_techleads(home, orgmod.Org(path=root / "org.yml"), SWITCHED, {}, STARTED, "h") == []


def test_org_check_does_not_call_a_switched_team_lacking(root):
    org = orgmod.Org(path=root / "org.yml")
    settings = {"teams": {**SWITCHED, "old": {"flow": "td"}}}
    got = orgcheck.check(org, [], "h", [], [], settings=settings)
    lacks = [line for line in got["lacks"] if "no definition names a team" in line]
    assert lacks == [
        "settings.yml: teams.old — no definition names a team 'old' (a repo renamed its team?); "
        "its settings are read by nothing"
    ]
