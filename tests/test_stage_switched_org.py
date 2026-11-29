"""TD-2403, design §4.9d *How each one runs*: the stage pass defines a switched team by its `settings.yml` entry, so
a team made by **+ New team**, with no definition in `org.yml` or its repo's `.shiftlead.yml`, gets its tech lead,
sweeper and prompts records once it is started."""

from __future__ import annotations

from pathlib import Path

import pytest

from shiftlead import org as orgmod
from shiftlead import stage_seats, stage_tick, teams

pytestmark = pytest.mark.unit

STARTED = {"sw-team": {"started": {"since": "2026-11-28T00:00:00Z", "by": "person"}}}
SWITCHED = {"sw-team": {"repo": "scratch", "flow": "build-review"}}


class Home:
    """The home's calls as the pass makes them: `name_check` answers free, `create` records its arguments."""

    def __init__(self) -> None:
        self.created: list[dict] = []

    def __call__(self, method: str, **params):
        if method == "name_check":
            return {"verdict": "free"}
        assert method == "create"
        self.created.append(params)
        return {"id": f"ao-scratch-{params['name']}"}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    root = tmp_path / "scratch"
    root.mkdir()
    return root


def test_a_switched_team_with_no_definition_is_defined_by_its_setting(repo):
    got = stage_tick.switched_org(orgmod.Org(), {**SWITCHED, "nope": {}}, {"h": [str(repo)]})
    team = got.teams["sw-team"]
    assert (team.name, team.repo, team.host, team.flow) == ("sw-team", "scratch", "", "build-review")
    assert got.checkout("scratch", "h") == repo, "the registry's one checkout, where org.yml names none"
    assert "nope" not in got.teams, "an entry with no repo is not switched"


def test_the_setting_wins_a_first_shape_definitions_repo_and_host_and_org_yml_wins_the_path(repo, tmp_path):
    org = orgmod.Org()
    org.teams["sw-team"] = orgmod.TeamDef(name="sw-team", repo="other", host="far")
    org.checkouts["scratch"] = {"h": tmp_path / "named"}
    got = stage_tick.switched_org(org, {"sw-team": {**SWITCHED["sw-team"], "host": "h"}}, {"h": [str(repo)]})
    assert (got.teams["sw-team"].repo, got.teams["sw-team"].host) == ("scratch", "h")
    assert got.checkout("scratch", "h") == tmp_path / "named"
    assert org.teams["sw-team"].repo == "other", "the org read is not written"


def test_two_checkouts_on_a_host_name_none(repo, tmp_path):
    got = stage_tick.switched_org(orgmod.Org(), SWITCHED, {"n": [str(repo), str(tmp_path / "x" / "scratch")]})
    assert got.checkout("scratch", "n") is None


def test_a_started_team_made_by_new_team_gets_its_tech_lead_sweeper_and_prompts_records(repo):
    org = stage_tick.switched_org(orgmod.Org(), SWITCHED, {"h": [str(repo)]})
    home = Home()
    assert stage_seats.write_techleads(home, org, SWITCHED, {}, STARTED, "h") == ["ao-scratch-techlead-sw-team"]
    switch = {"on": True, "every": "1d"}
    assert stage_seats.write_sweepers(home, org, SWITCHED, {}, STARTED, "h", switch) == ["ao-scratch-sweeper-scratch"]
    assert stage_seats.write_prompts(home, org, SWITCHED, {}, STARTED, "h") == ["ao-scratch-prompts-scratch"]
    tl = home.created[0]
    assert (tl["builtin"], tl["team"], Path(tl["dir"])) == ("techlead", "sw-team", repo)
