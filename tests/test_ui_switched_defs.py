"""TD-2584, design §4.9d *The pages' display readings know a switched team*: the Queue's team chips, the team its
**Teams** picks filter a repo's rows by, and the Repo page's teams read every switched team from the settings read,
a file defining it or not, and so do the start-on-work row's **Start session** and New session's **Team** picker. The
org the pages act on stays the definitions' (`org_here`), so no Settings save or Sessions rollup reads a team only
`settings.yml` holds as defined."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote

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


# -- review of #5363 (changes-wanted at b74d1f440): each reader changed is held through its page ---------------------

SAM = {"cut_over": "2026-11-28", "switched_teams": {"sam-grind": "samscrape"}}


def _switched_world(tmp_path, monkeypatch, answer=SAM, team=False, **kw):
    """`test_ui_inbox_ledger`'s samscrape with no team defined in `org.yml` (with `team`, `sam-grind` defined there
    too) and, after the cut-over, `sam-grind` held by `settings.yml` on it: the host agent's `settings` answer names
    it switched."""
    from test_ui_inbox_ledger import _start_world

    from shiftlead.ui import app as ui

    repo, c, created = _start_world(tmp_path, monkeypatch, team=team, **kw)
    if answer.get("cut_over"):
        (tmp_path / "home" / "settings.yml").write_text(
            yaml.safe_dump({"cut_over": answer["cut_over"], "teams": {"sam-grind": {"repo": "samscrape"}}})
        )
    base = ui.LocalClient

    class Fake(base):
        async def call(self, method, **kw):
            return dict(answer) if method == "settings" else await super().call(method, **kw)

    monkeypatch.setattr(ui, "LocalClient", Fake)
    uiconf.set_read(dict(answer))
    return repo, c, created


def test_a_queue_cards_ledger_row_stands_under_the_switched_team(tmp_path, monkeypatch):
    """`Readings.ledger_view`'s team per repo: the ledger row a Queue card draws carries the switched team's badge,
    which the **Teams** picks filter by, not *No team*."""
    from test_queue_start import _q

    _r, c, _created = _switched_world(tmp_path, monkeypatch, queue=_q(), inbox=[])
    # the badge is on the row's kind line, which the card's page is sent and the Queue is not (TD-4342)
    html = c.get(f"/card/{quote(_q()['cards'][0]['id'], safe='')}").text
    badges = re.findall(r'<button class="badge team" data-team="([^"]*)"', html)
    assert badges and set(badges) == {"sam-grind"}, badges


def test_the_repo_page_names_the_switched_team(tmp_path, monkeypatch):
    """The Repo page's `named`: a repo only a settings team services says it is serviced by that team."""
    _r, c, _created = _switched_world(tmp_path, monkeypatch)
    html = c.get("/repo/samscrape").text
    assert "no team services this repo" not in html and "sam-grind" in html, html[:2000]


def test_start_session_starts_on_the_switched_team_with_no_definition(tmp_path, monkeypatch):
    """The start-on-work row (`/api/ledger/start`): after the cut-over a repo only a settings team services starts the
    person's session on that team — `plain`, no definition giving a role or a manager — not the form's *no team*."""
    repo, c, created = _switched_world(tmp_path, monkeypatch)
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-9"})
    assert r.status_code == 200 and r.json().get("ok") is True, r.text
    (kw,) = created
    assert kw["team"] == "sam-grind" and kw["role"] == "plain" and kw["controllers"] == []
    assert kw["dir"] == str(repo.resolve()) and kw["lane"] == ["TD-9"]


def test_before_the_cut_over_start_session_still_lands_on_the_form(tmp_path, monkeypatch):
    _r, c, created = _switched_world(tmp_path, monkeypatch, answer={"switched_teams": SAM["switched_teams"]})
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-9"})
    assert r.json()["why"].startswith("no team services samscrape") and created == []


def test_new_sessions_team_picker_lists_the_switched_team(tmp_path, monkeypatch):
    """`teams_for_form`: the form a refused press lands on can pick the switched team, on its repo's checkout."""
    from shiftlead.ui.common import teams_for_form

    repo, _c, _created = _switched_world(tmp_path, monkeypatch)
    got = {t["name"]: t for t in teams_for_form([])}
    assert got["sam-grind"]["dirs"] == [str(repo.resolve())] and got["sam-grind"]["roles"] == []
    uiconf.set_read({})
    assert "sam-grind" not in {t["name"] for t in teams_for_form([])}


# -- review of #5363 (changes-wanted at 871ad204e): a switched team's host, the board rows, a defined team moved ------

LAPTOP = {**SAM, "switched_hosts": {"sam-grind": "laptop"}}


def test_start_session_refuses_a_switched_team_on_another_host_into_the_form(tmp_path, monkeypatch):
    """Finding 1: a team only the settings hold whose setting names another host (`teams.<team>.host`, which
    **+ New team** writes) does not cross the link: the press lands on the form, as a defined team's does."""
    from test_ui_inbox_ledger import _form

    _r, c, created = _switched_world(tmp_path, monkeypatch, answer=LAPTOP)
    form, why = _form(c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-9"}))
    assert why == "sam-grind runs on laptop: this press does not cross the link" and created == []
    assert form["team"] == "sam-grind"


def test_start_session_reads_a_defined_teams_host_from_its_setting(tmp_path, monkeypatch):
    """Finding 1: a team `org.yml` defines on this host, switched to another host, is refused by its setting's host;
    switched with no host it keeps its file's (this one) and starts."""
    from test_ui_inbox_ledger import _form

    _r, c, created = _switched_world(tmp_path, monkeypatch, answer=LAPTOP, team=True)
    _f, why = _form(c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-9"}))
    assert why == "sam-grind runs on laptop: this press does not cross the link" and created == []
    uiconf.set_read({**SAM, "switched_hosts": {"sam-grind": ""}})
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-9"})
    assert r.json().get("ok") is True and created and created[0]["team"] == "sam-grind", r.text


def test_new_sessions_team_picker_gives_a_switched_team_its_settings_host(tmp_path, monkeypatch):
    """Finding 1: the picker gives a switched team its setting's host and that host's checkout — none here, so no
    directory on this host is offered for it — for a settings-only team and a defined one alike."""
    from shiftlead.ui.common import teams_for_form

    for team in (False, True):
        _switched_world(tmp_path / str(team), monkeypatch, answer=LAPTOP, team=team)
        got = {t["name"]: t for t in teams_for_form([])}
        assert got["sam-grind"]["host"] == "laptop" and got["sam-grind"]["dirs"] == [], (team, got["sam-grind"])


def test_new_sessions_team_picker_puts_a_defined_team_on_its_settings_repo(world):  # noqa: F811
    """Finding 3: a team `org.yml` defines, switched onto another repo, is offered on that repo's checkout."""
    from shiftlead.ui.common import teams_for_form

    tmp_path, _fleet = world
    org = org_here()[0]
    name = next(iter(org.teams))
    ao_api = str((tmp_path / "ao-api").resolve())
    before = {t["name"]: t for t in teams_for_form([])}[name]["dirs"]
    assert before != [ao_api], "the fixture's team is not on ao-api already"
    uiconf.set_read({"cut_over": "2026-11-28", "switched_teams": {name: "ao-api"}})
    got = {t["name"]: t for t in teams_for_form([])}
    assert [str(Path(d).resolve()) for d in got[name]["dirs"]] == [ao_api]
    assert list(got).count(name) == 1, "a defined team is listed once"


def test_a_repos_board_rows_carry_a_switched_team(world):  # noqa: F811
    """Finding 2: `repo_boards` (the Inbox's board rows, `board_all`) names a switched team in its setting's repo's
    `teams`, so a team pick narrows board rows to it; a defined team switched away leaves its file's repo."""
    from shiftlead.ui.app import repo_boards

    tmp_path, _fleet = world
    org = org_here()[0]
    ao_api = str((tmp_path / "ao-api").resolve())
    plain = repo_boards(org, HOST)
    assert "lb-grind" not in plain[ao_api]["teams"]
    assert "lb-grind" in repo_boards(org, HOST, {"lb-grind": "ao-api"})[ao_api]["teams"]
    name = next(iter(org.teams))
    moved = repo_boards(org, HOST, {name: "ao-api"})
    assert name in moved[ao_api]["teams"]
    assert all(name not in e["teams"] for root, e in moved.items() if root != ao_api)


def test_the_board_read_passes_the_switched_teams(tmp_path, monkeypatch):
    """Finding 2, through the page's reader: `board_all` hands `repo_boards` the settings read's switched teams."""
    from shiftlead.ui import app as ui

    seen = []
    real = ui.repo_boards
    monkeypatch.setattr(ui, "repo_boards", lambda org, host, switched=None: seen.append(switched) or real(org, host))
    _r, c, _created = _switched_world(tmp_path, monkeypatch, inbox=[])
    assert c.get("/inbox").status_code == 200
    assert {"sam-grind": "samscrape"} in seen, seen


# -- TD-3012: a switched team's card ends in the + card (§4.5a *team card: + card*) --------------------------------


def _plus(html: str, team: str) -> str:
    """The team's section on a page, from its `tgroup` to the next."""
    sec = html[html.index(f'<section class="tgroup" data-team="{team}"') :]
    return sec[: sec.index("</section>")]


def test_a_switched_teams_card_ends_in_the_plus_card_on_the_repo_page(tmp_path, monkeypatch):
    """A team only `settings.yml` holds, which no file defines, draws the + card last in its grid on the Repo page, its
    press the New session form on that team (the Sessions page's: `test_ui_org`'s TD-3012 test)."""
    from shiftlead.ui import app as ui

    _r, c, _created = _switched_world(tmp_path, monkeypatch)
    base = ui.LocalClient

    class Marks(base):  # the host record's started marks, which a switched team's group is drawn from: none set
        async def call(self, method, **kw):
            got = await super().call(method, **kw)
            return {**got, "team_marks": {}} if method == "host" else got

    monkeypatch.setattr(ui, "LocalClient", Marks)
    sec = _plus(c.get("/repo/samscrape").text, "sam-grind")
    assert sec.count('class="card sc plus"') == 1, sec
    assert 'data-plus="sam-grind"' in sec and 'href="/new?team=sam-grind"' in sec
    grid = sec[sec.index('<div class="grid">') :]
    assert grid.rindex('class="card sc') == grid.index('class="card sc plus"'), "the last card in the grid"


def test_the_plus_cards_press_opens_the_form_with_the_switched_team_picked(tmp_path, monkeypatch):
    repo, c, _created = _switched_world(tmp_path, monkeypatch)
    html = c.get("/new?team=sam-grind").text
    assert re.search(r'<option value="sam-grind"[^>]*selected', html), html[html.find("sam-grind") - 300 :][:800]
    assert str(repo.resolve()) in html
