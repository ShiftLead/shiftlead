"""TD-2584, design §4.9d *The pages' display readings know a switched team*: the Queue's team chips, the team its
**Teams** picks filter a repo's rows by, and the Repo page's teams read every switched team from the settings read,
a file defining it or not. The org the pages act on stays the definitions' (`org_here`), so no press, Settings save or
Sessions rollup reads a team only `settings.yml` holds."""

from __future__ import annotations

import re

import pytest
import yaml
from test_ui_queue import client, fake, queue
from test_ui_teams import world  # noqa: F401 — the fixture

from shiftlead.ui import uiconf
from shiftlead.ui.app import repo_teams
from shiftlead.ui.common import org_here

pytestmark = pytest.mark.unit

HOST = "kmaster"
CUT = {"cut_over": "2026-11-28", "switched_teams": {"lb-grind": "s"}}


@pytest.fixture(autouse=True)
def forget_the_read():
    yield
    uiconf.set_read({})


def switched_fake(q: dict, answer: dict):
    base = fake(q)

    class Fake(base):
        async def call(self, method, **kw):
            return dict(answer) if method == "settings" else await super().call(method, **kw)

    return Fake


def test_the_queue_draws_a_chip_for_a_team_only_the_settings_hold(tmp_path, monkeypatch):
    html = client(monkeypatch, tmp_path, switched_fake(queue(), CUT)).get("/queue").text
    row = html[html.index('id="qfilters"') : html.index('id="qcompleted"')]
    assert re.search(r'class="qf[^"]*" data-k="team" data-v="lb-grind" href="/queue\?team=lb-grind"', row), row
    assert 'class="qf qfrepo" data-k="team" data-v="s"' not in row, "its repo no longer stands under no team"


def test_before_the_cut_over_the_queue_reads_as_before(tmp_path, monkeypatch):
    before = {k: v for k, v in CUT.items() if k != "cut_over"}
    html = client(monkeypatch, tmp_path, switched_fake(queue(), before)).get("/queue").text
    row = html[html.index('id="qfilters"') : html.index('id="qcompleted"')]
    assert 'data-v="lb-grind"' not in row and 'class="qf qfrepo" data-k="team" data-v="s"' in row


def test_its_chip_narrows_to_its_repo(tmp_path, monkeypatch):
    html = client(monkeypatch, tmp_path, switched_fake(queue(repo2=True), CUT)).get("/queue?team=lb-grind").text
    upnext = html[html.index('id="qupnext"') :]
    assert re.search(r'data-v="lb-grind" href="[^"]*" aria-pressed="true"', html)
    assert 'data-card="s#TD-20"' in upnext and 'data-card="db#TD-5"' in upnext  # drawn, the other one hidden
    off = re.search(r'class="qcard [^"]*" data-card="db#TD-5"', upnext).group(0)
    on = re.search(r'class="qcard [^"]*" data-card="s#TD-20"', upnext).group(0)
    assert " qoff" in off and " qoff" not in on, (off, on)


def test_a_repo_names_a_switched_team_where_the_display_asks_and_the_org_keeps_none(world):  # noqa: F811
    tmp_path, _fleet = world
    org = org_here()[0]
    root = str((tmp_path / "ao-api").resolve())
    assert "lb-grind" not in org.teams, "the org the pages act on is the definitions'"
    assert root not in repo_teams(org, HOST), "a press reads the definitions' team alone"
    assert repo_teams(org, HOST, {"lb-grind": "ao-api"})[root] == "lb-grind"
    assert repo_teams(org, HOST, {"lb-grind": "nowhere"}) == repo_teams(org, HOST), "no checkout here: nothing named"


def test_a_definitions_team_keeps_its_checkout_and_a_switched_one_moves_with_its_setting(world):  # noqa: F811
    tmp_path, _fleet = world
    org = org_here()[0]
    plain = repo_teams(org, HOST)
    root, name = next(iter(plain.items()))
    # a team settings.yml alone holds on the same repo comes after the definitions' team
    assert repo_teams(org, HOST, {"lb-grind": org.teams[name].repo})[root] == name
    # the definitions' team switched onto ao-api is read on ao-api
    ao_api = str((tmp_path / "ao-api").resolve())
    moved = repo_teams(org, HOST, {name: "ao-api"})
    assert moved[ao_api] == name and (root not in moved or moved[root] != name or root == ao_api)


def test_the_settings_teams_save_still_refuses_on_work_for_a_switched_team(world, monkeypatch):  # noqa: F811
    """Review of #5363, finding 1: a team only the settings hold is not in the pages' org, so the save's refusal of
    `on_work` for a switched team (decided from the settings read) still stands."""
    tmp_path, fleet = world
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as ui

    (tmp_path / "home" / "settings.yml").write_text(
        yaml.safe_dump({"cut_over": "2026-11-28", "teams": {"lb-grind": {"repo": "ao-api", "flow": "build"}}})
    )
    handle = fleet.handle
    answer = {"cut_over": "2026-11-28", "switched_teams": {"lb-grind": "ao-api"}}
    monkeypatch.setattr(fleet, "handle", lambda m, p: dict(answer) if m == "settings" else handle(m, p))
    got = TestClient(ui.create_app()).post("/api/settings/teams", json={"team": "lb-grind", "on_work": "ask"})
    assert got.status_code == 400 and "switched" in got.text, got.text
