"""TD-2584, design §4.9d *A switched team is its setting*: the pages read a team only `settings.yml` holds as a team.
`org_here` defines every switched team from its setting (`org.with_home`), so the Queue's chips, a repo's team where
one is asked (Add entry's hand-to default, the start-on-work row), Back to design's refusal and the Sessions and Repo
cards all have it, with no file defining it."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from test_ui_org import sess
from test_ui_teams import world  # noqa: F401 — the fixture

from shiftlead import org as orgmod
from shiftlead.ui import uiconf
from shiftlead.ui.app import repo_teams, road_refusal, team_groups, templates
from shiftlead.ui.common import org_here
from shiftlead.ui.queue import filter_chips

pytestmark = pytest.mark.unit

HOST = "kmaster"


def settings(tmp_path: Path, teams: dict) -> None:
    (tmp_path / "home" / "settings.yml").write_text(yaml.safe_dump({"cut_over": "2026-11-28", "teams": teams}))


@pytest.fixture
def held(world, monkeypatch):  # noqa: F811
    """`world`'s home with `lb-grind` switched on the registered `ao-api`, which no file defines."""
    tmp_path, _fleet = world
    settings(tmp_path, {"lb-grind": {"repo": "ao-api", "flow": "build"}})
    monkeypatch.setattr("shiftlead.ui.app.teamstore.first_shape_off", lambda: False)
    return tmp_path


def test_a_team_only_the_settings_hold_is_defined_with_its_repos_checkout(held):
    org, _notes = org_here()
    t = org.teams["lb-grind"]
    assert (t.repo, t.flow, t.members, t.source) == ("ao-api", "build", [], None)
    assert org.checkout("ao-api", HOST) == (held / "ao-api").resolve(), "the registry's checkout, as with_repos gave it"


def test_a_team_a_file_defines_keeps_its_lines_and_takes_repo_and_flow_from_the_setting(held):
    before = org_here()[0]
    name, team = next((n, t) for n, t in before.teams.items() if t.members)
    settings(held, {name: {"repo": "ao-api", "flow": "build"}})
    t = org_here()[0].teams[name]
    assert (t.repo, t.flow, t.members, t.source) == ("ao-api", "build", team.members, team.source)


def test_a_team_not_switched_is_read_as_before(world):  # noqa: F811
    tmp_path, _fleet = world
    before = org_here()[0].teams
    settings(tmp_path, {"lb-grind": {"flow": "td"}})
    assert org_here()[0].teams.keys() == before.keys(), "a flow alone is the first shape's key, not a team"
    assert "lb-grind" not in before and str((tmp_path / "ao-api").resolve()) not in repo_teams(org_here()[0], HOST)


def test_the_queue_has_its_chip_and_a_repo_names_it_where_its_team_is_asked(held):
    org = org_here()[0]
    teams = {n: t.repo for n, t in org.teams.items() if t.repo}  # the Queue's reading (`queue_reading`)
    assert "lb-grind" in filter_chips(teams, ["ao-api"], [])["team"]
    named = repo_teams(org, HOST)
    root = str((held / "ao-api").resolve())
    assert root in named, "Add entry's hand-to default and the start-on-work row name a team for the repo"
    assert road_refusal(org, root, "done", HOST) == "", "a team services the repo, so Done… is not refused"


def test_back_to_designs_refusal_names_the_switched_team(held):
    org = org_here()[0]
    root = str((held / "ao-api").resolve())
    why = road_refusal(org, root, "design", HOST)
    assert "no team services" not in why and "lb-grind" in why, why


def test_with_home_reads_the_settings_once_for_both(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    (tmp_path / "settings.yml").write_text(yaml.safe_dump({"teams": {"t": {"repo": "r", "host": "n", "flow": "f"}}}))
    org = orgmod.Org(path=tmp_path / "org.yml", checkouts={"r": {"h": Path("/r")}})
    got = orgmod.with_home(org, "h")
    assert (got.teams["t"].repo, got.teams["t"].host, got.teams["t"].flow) == ("r", "n", "f")
    assert got.checkouts == {"r": {"h": Path("/r")}}, "no root: the checkout stands as the org holds it"
    assert org.teams == {}, "a copy"


@pytest.fixture
def cut_over():
    uiconf.set_read({"cut_over": "2026-11-28", "switched_teams": {"lb-grind": "ao-api"}})
    yield
    uiconf.set_read({})


def test_the_sessions_card_of_a_team_no_file_defines_draws_no_files_definition_line(cut_over):
    rows = [{"name": "lb-grind", "manager": "person", "members": 0, "repo": "ao-api", "source": None}]
    (g,) = [g for g in team_groups([], rows, team_marks={}) or () if g["team"] == "lb-grind"]
    assert g["defined"] is False and g["run"] is False
    head = templates.get_template("group_head.html").render(g=g)
    assert ".shiftlead.yml" not in head and "Members…" not in head and 'data-team-act="start"' in head
    filed = [{**rows[0], "source": "/home/org.yml"}]
    views = [sess("ao-b", "b", team="lb-grind")]
    (g,) = [g for g in team_groups(views, filed, team_marks={}) or () if g["team"] == "lb-grind"]
    assert g["defined"] is True, "a switched team a file defines still has its Definition line"
