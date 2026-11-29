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


def test_a_team_not_switched_is_left_as_it_is_and_the_org_files_path_stands(root):
    defined = orgmod.TeamDef(name="t", repo="r", host="elsewhere")
    org = orgmod.Org(path=root / "org.yml", teams={"t": defined}, checkouts={"r": {"h": Path("/given")}})
    assert orgmod.with_switched(org, {"u": {"flow": "td"}}, root, "h") is org, "no repo: the first shape's"
    got = orgmod.with_switched(org, {"u": {"repo": "r", "host": "h"}}, root, "h", {"h": [str(root)]})
    assert got.teams["t"] is defined, "a team with no repo in its setting keeps its definition as it stands"
    assert got.checkout("r", "h") == Path("/given"), "the org file's path stands"


def test_the_setting_wins_a_first_shape_definitions_repo_host_and_flow_and_its_members_stay(root):
    """TD-2417: a team the org file also defines takes its repo, host and flow from the setting, never from the
    definition, and keeps the definition's members' lines, which a stage's launch reads."""
    member = orgmod.MemberDef(role="grinder", profile="p")
    defined = orgmod.TeamDef(name="t", repo="other", host="far", flow="td", members=[member])
    org = orgmod.Org(path=root / "org.yml", teams={"t": defined})
    got = orgmod.with_switched(org, SWITCHED, root, "h", {"h": [str(root)]})
    t = got.teams["t"]
    assert (t.repo, t.host, t.flow, t.members) == ("r", "h", "build-review", [member])
    assert org.teams["t"] is defined and defined.repo == "other", "a copy: the org read is untouched"


def test_a_switched_team_on_a_node_takes_the_nodes_one_checkout_and_none_of_two(root, tmp_path):
    node = tmp_path / "node" / "r"
    node.mkdir(parents=True)
    on_node = {"t": {"repo": "r", "host": "n", "flow": "build-review"}}
    got = orgmod.with_switched(
        orgmod.Org(path=root / "org.yml"), on_node, root, "h", {"h": [str(root)], "n": [str(node)]}
    )
    assert got.checkout("r", "n") == node and got.checkout("r", "h") == root
    two = {"h": [str(root)], "n": [str(node), str(tmp_path / "again" / "r")]}
    assert orgmod.with_switched(orgmod.Org(path=root / "org.yml"), on_node, root, "h", two).checkout("r", "n") is None
    named = orgmod.Org(path=root / "org.yml", checkouts={"r": {"n": Path("/named")}})
    got = orgmod.with_switched(named, on_node, root, "h", {"n": [str(node)]})
    assert got.checkout("r", "n") == Path("/named"), "the org file's path for the node stands"


def test_a_switched_team_on_a_node_gets_its_seats_on_the_nodes_registered_checkout(root, tmp_path):
    """TD-2417's Done when: the tech lead, sweeper and prompts records of a team placed on a node whose checkout
    `org.yml` does not name are on that node's registered checkout; a node holding two gets none."""
    node = tmp_path / "node" / "r"
    node.mkdir(parents=True)
    (node / ".shiftlead.yml").write_text("roles: {techlead: {brief: rules.md}, sweeper: {brief: rules.md}}\n")
    (node / "rules.md").write_text("THE REPO RULES\n")
    on_node = {"t": {"repo": "r", "host": "n", "flow": "build-review"}}
    org = orgmod.with_switched(
        orgmod.Org(path=root / "org.yml"), on_node, root, "h", {"h": [str(root)], "n": [str(node)]}
    )
    home = Home()
    assert stage_seats.write_techleads(home, org, on_node, {}, STARTED, "h") == ["ao-r-techlead-t"]
    switch = {"on": True, "every": "7d", "off": []}
    assert stage_seats.write_sweepers(home, org, on_node, {}, STARTED, "h", switch) == ["ao-r-sweeper-r"]
    assert stage_seats.write_prompts(home, org, on_node, {}, STARTED, "h") == ["ao-r-prompts-r"]
    assert [(c["name"], c["dir"], c.get("host")) for c in home.created] == [
        ("techlead-t", str(node), "n"),
        ("sweeper-r", str(node), "n"),
        ("prompts-r", str(node), "n"),
    ]
    two = {"h": [str(root)], "n": [str(node), str(tmp_path / "again" / "r")]}
    org = orgmod.with_switched(orgmod.Org(path=root / "org.yml"), on_node, root, "h", two)
    home = Home()
    assert stage_seats.write_techleads(home, org, on_node, {}, STARTED, "h") == []
    assert home.created == [], "no checkout on the node: nothing is written"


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
