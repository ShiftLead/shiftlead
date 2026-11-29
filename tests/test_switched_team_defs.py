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


@pytest.mark.parametrize("spelled", ["/home/x/r/", "/home/x//r", "/home/x/r"])
def test_two_spellings_of_one_checkout_on_a_node_are_one(root, spelled):
    """Review of #5024: a registry line as written (`/home/x/r/`) and a session's resolved repo (`/home/x/r`) are one
    checkout, in the registry's spelling."""
    on_node = {"t": {"repo": "r", "host": "n"}}
    got = orgmod.with_switched(orgmod.Org(path=root / "org.yml"), on_node, root, "h", {"n": [spelled, "/home/x/r"]})
    assert got.checkout("r", "n") == Path(spelled)


def test_a_nodes_registry_is_read_before_its_sessions_repos(root):
    """Review of #5024: the registry's one checkout stands though the node's sessions work in a `~` spelling of it, a
    symlink to it, or a second clone of the same name; the sessions' repos are read only where the registry gave
    none."""
    on_node = {"t": {"repo": "r", "host": "n"}}
    blank = orgmod.Org(path=root / "org.yml")
    held = {"n": ["~/r", "/home/x/r", "/scratch/other/r"]}
    got = orgmod.with_switched(blank, on_node, root, "h", held, {"n": ["~/r"]})
    assert got.checkout("r", "n") == Path("~/r"), "the registry's one entry, whatever the sessions' repos"
    got = orgmod.with_switched(blank, on_node, root, "h", {"n": ["/home/x/r"]}, {})
    assert got.checkout("r", "n") == Path("/home/x/r"), "no registry answer: the sessions' one repo"
    two = {"n": ["/a/r", "/b/r"]}
    assert orgmod.with_switched(blank, on_node, root, "h", held, two).checkout("r", "n") is None


def test_a_team_only_a_repo_defines_is_made_with_no_members(root, monkeypatch, tmp_path):
    """Review of #5024: the pass's org is `load`'s, the org file alone, so a team only a repo's `.shiftlead.yml`
    `teams:` defines is made from its setting with no members' lines, as design §4.9d says."""
    (root / "sup.md").write_text("SUPPLEMENT\n")
    (root / ".shiftlead.yml").write_text("teams: {t: {members: [{role: grinder, profile: grind, brief: sup.md}]}}\n")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    got = orgmod.with_switched(orgmod.load(), SWITCHED, root, "h")
    assert got.teams["t"].members == []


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
