"""The Sessions page's **Teams** strip and New session's **Project** picker (design §4.5a, §4.9), with
the RPC mocked the way `test_cli_teams.py` mocks it — no agent, no tmux, no session ever created.

The strip's Start and Stop are `shiftlead.teamrun`'s, the very sequence `ao team start|stop` runs;
what is tested here is that the routes call it, that a pre-flight refusal creates nothing and comes
back as the agent's own message, and that the page renders what §4.5a's row describes.
"""

from __future__ import annotations

import json
import os
import pathlib
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from sessionorc import containers, teamstore, terminal
from sessionorc.client import AgentError, AgentUnavailable
from shiftlead import teamrun
from shiftlead.ui import app as uiapp
from shiftlead.ui import settings_page as setmod

pytestmark = pytest.mark.unit

HOST = "kmaster"


class Fleet:
    """The agent, as far as these tests are concerned: a list of records and a call log."""

    def __init__(self) -> None:
        self.sessions: list[dict] = []
        self.calls: list[tuple[str, dict]] = []
        self.verdicts: dict[str, dict] = {}
        self.repos: dict[str, dict] = {}
        self.waiting: dict[str, list] = {}  # the `host` reading's (TD-274)
        self.refuse: dict[str, str] = {}  # an act's refusal, by record id

    def handle(self, method: str, params: dict):  # noqa: C901 — TD-3730
        self.calls.append((method, params))
        if method == "list":
            return list(self.sessions)
        if method == "usage":
            return {}
        if method == "repos":  # the home's repo readings: the Start's lane line reads their ledgers (TD-265)
            return dict(self.repos)
        if method == "settings":  # the team page's read (TD-2059)
            return {"teams": {}, "labels": {}}
        if method == "recent_dirs":
            return []
        if method == "adapters":
            return ["claude-code", "shell"]
        if method == "name_check":
            return self.verdicts.get(params["name"], {"name": params["name"], "verdict": "free"})
        if method == "get":
            return next(s for s in self.sessions if s["id"] == params["id"])
        if method == "create":
            rec = {
                "id": f"ao-{params['name']}",
                "name": params["name"],
                "state": "working",
                "dir": params["dir"],
                "kind": "agent",
                "adapter": params.get("adapter") or "claude-code",
                "controllers": list(params.get("controllers") or []),
                "unattended": bool(params.get("unattended")),
                "team": params.get("team", ""),
                "project": params.get("project", ""),
                "previous_run": None,
            }
            self.sessions.append(rec)
            return rec
        if method == "host":  # the Sessions page's node line (design §4.4a): this fake is a home
            return {
                "host": "kmaster", "home": "kmaster", "mode": "home", "home_reachable": True, "links": {},
                "waiting": self.waiting,
            }  # fmt: skip
        if method == "inbox":  # the Sessions top bar's person inbox count (design §4.5a)
            return {"id": "person", "entries": [], "threads": {}, "sends": [], "unread": 0}
        if method == "identity":  # the teams line's identity note (design §4.8a, TD-077 step 2)
            return {"host": HOST, "mode": "off", "detached_check": False, "tally": {}, "alarms": [], "sessions": {}}
        if method == "set_settings":  # the person's write (§5): what it wrote comes back, as the agent's does
            return {"teams": params.get("teams") or {}}
        if method == "relaunch":  # §4.9c *Switching*: the home's half, kept in the call log (TD-309)
            return next(s for s in self.sessions if s["id"] == params["id"])
        if method in ("send", "kill", "mark_wind_down") and (why := self.refuse.get(params["id"])):
            raise uiapp.AgentError(why)
        if method == "mark_wind_down":  # a Wind down's mark on a finished member (§4.9a, TD-1898)
            return None
        if method in ("send", "kill", "seen"):
            for s in self.sessions:
                if s["id"] == params["id"]:
                    s["state"] = "closed" if method == "kill" else "idle"
            return None
        if method == "team_switch_preview":  # the flow pick (§4.9d, TD-2062): none offered unless a test says
            return {"team": params["team"], "choices": [], "version": "v1"}
        if method == "tools":  # the form's Login pick (§4.9e): this fake offers none
            return {"tools": [], "not_ready": []}
        if method == "last_login":
            return {}
        raise AssertionError(method)

    def creates(self) -> list[dict]:
        return [p for m, p in self.calls if m == "create"]

    def sent(self, method: str) -> list[str]:
        return [p["id"] for m, p in self.calls if m == method]


LOGIN = "claude-code:test"  # after the cut-over the form names a login (§4.9e)


def org_doc(root: Path) -> dict:
    return {
        "projects": {
            "ao": {"repos": {"shiftlead": {HOST: str(root / "shiftlead")}}},
            "wide": {"repos": {"ao-api": {HOST: str(root / "ao-api"), "devenv": "/workspaces/api"}}},
        },
        "teams": {
            "ao-grind": {
                "repo": "shiftlead",
                "manager": {"role": "manager", "name": "orc-ao"},
                "members": [{"role": "grinder", "count": 2, "name": "grind", "lane": "free-pick"}],
            }
        },
    }


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A temp SHIFTLEAD_HOME with `hosts.yml`, `org.yml`, two checkouts and a registry naming them,
    plus a fleet standing in for the agent on both the async and the blocking path."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    registry = home / "repos.txt"
    for repo in ("shiftlead", "ao-api"):
        (tmp_path / repo / ".git").mkdir(parents=True)
    registry.write_text(f"{tmp_path / 'shiftlead'}\n{tmp_path / 'ao-api'}\n")
    (home / "hosts.yml").write_text(
        yaml.safe_dump({"local": {"name": HOST, "local": True, "repos_registry": str(registry)}})
    )
    (home / "profiles.yml").write_text(yaml.safe_dump({"default": "paul", "profiles": {"paul": {"account": "paul"}}}))
    (home / "org.yml").write_text(yaml.safe_dump(org_doc(tmp_path)))
    fleet = Fleet()

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call(self, method, **params):
            return fleet.handle(method, params)

    monkeypatch.setattr(uiapp, "LocalClient", FakeClient)
    monkeypatch.setattr(uiapp, "rpc", lambda method, **params: fleet.handle(method, params))
    return tmp_path, fleet


@pytest.fixture
def client(world):
    with TestClient(uiapp.create_app()) as c:
        yield c


def write_org(tmp_path, doc):
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))


def badged(name, team, project="ao", state="working", unattended=True):
    return {
        "id": name, "name": name, "state": state, "dir": "/tmp", "kind": "agent", "team": team, "project": project,
        "unattended": unattended,
    }  # fmt: skip


# ── the strip's contents (design §4.5a Sessions **Teams** strip) ───────────────────────────────────


def test_an_old_key_is_refused_by_name_with_its_fix(world):
    """§4.9 *A definition written before TD-722*: `projects:` is refused by name, as any key nobody
    reads is, and the strip's note says the fix — there is no release of warnings."""
    tmp_path, fleet = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"] = {**doc["teams"]["ao-grind"], "projects": ["ao"]}
    del doc["teams"]["ao-grind"]["repo"]
    write_org(tmp_path, doc)
    v = uiapp.teams_view([])
    assert v["teams"] == [] and "`projects:` is gone — write `repo: shiftlead`" in v["notes"][0]


def test_the_strip_lists_every_definition_with_its_source_projects_members_and_live_count(world):
    tmp_path, fleet = world
    v = uiapp.teams_view([])
    (row,) = v["teams"]
    assert row["name"] == "ao-grind" and row["manager"] == "orc-ao"
    assert row["repo"] == "shiftlead" and row["project"] == "ao"  # its one repo and that repo's heading (TD-722)
    assert row["members"] == 2 and row["live"] == 0  # stopped
    assert row["source"] == str(tmp_path / "home" / "org.yml") and v["source"] == row["source"]
    # a team is live when a session carrying its badge is; a dead one does not count
    live = uiapp.teams_view([badged("orc-ao", "ao-grind"), badged("grind-1", "ao-grind", state="exited")])
    assert live["teams"][0]["live"] == 1


def test_a_team_whose_sessions_all_declared_reads_wound_down_not_stopped(world):
    """design §4.5a **Teams** strip *wound down* note (§4.9a, TD-053 step 6): *nothing running* and
    *nothing left to run* are different facts about a team, and only the second is an answer — a
    team stopped by a person, a clock or a crash looks identical otherwise. All-or-nothing on
    purpose: one member's exhaustion is not the team's (§4.9a)."""
    tmp_path, fleet = world
    at, later = "2026-09-17T20:00:00Z", "2026-09-17T21:30:00Z"

    def done(name, when, state="closed"):
        """A member that declared and was then stopped — `ao team stop --close` (§4.9a step 3) is
        what makes the team's sessions dead, and the declaration stays on each record."""
        return {**badged(name, "ao-grind", state=state), "out_of_work": {"at": when, "why": "nothing open"}}

    # nothing has ever carried the badge: never run, not wound down
    assert uiapp.teams_view([])["teams"][0]["wound_down"] is None
    # one declared, one did not: the team stopped for some other reason and says so
    half = uiapp.teams_view([done("orc-ao", at), badged("grind-1", "ao-grind", state="exited")])
    assert half["teams"][0]["wound_down"] is None
    # every one of them declared: the strip says when, from the latest instant
    all_done = uiapp.teams_view([done("orc-ao", at), done("grind-1", later)])
    row = all_done["teams"][0]
    assert row["live"] == 0 and row["wound_down"] == later and row["wound_down_age"]
    assert uiapp.teams_view([done("orc-ao", at), done("grind-1", later, state="exited")])["teams"][0]["wound_down"]
    # a declaration in any other shape is not one — the strip is on the same page as every card,
    # so a raise here would empty the grid rather than one row (review of PR #203)
    junk = [{**badged("orc-ao", "ao-grind", state="closed"), "out_of_work": j} for j in ("x", ["y"], 7)]
    assert all(uiapp.teams_view([s])["teams"][0]["wound_down"] is None for s in junk)
    # ... and a team still running is described by what it is doing, never by a stale declaration:
    # a worker that declared but has not been stopped still sits `idle` at its prompt (§4.9a step 3
    # is what closes it), and until then the team is live and its group card, not the strip, is the
    # surface — the strip row is hidden for a live definition
    running = uiapp.teams_view([done("orc-ao", at), done("grind-1", later, state="idle")])
    assert running["teams"][0]["live"] == 1 and running["teams"][0]["wound_down"] is None


@pytest.mark.first_shape
def test_a_repos_own_teams_are_folded_in_and_the_org_file_wins(world):
    tmp_path, fleet = world
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text(
        yaml.safe_dump(
            {
                "teams": {
                    "ao-grind": {"manager": {"name": "shadow"}},  # the org file wins this name
                    "repo-grind": {"manager": {"role": "person"}, "members": [{"role": "grinder"}]},
                }
            }
        )
    )
    rows = {r["name"]: r for r in uiapp.teams_view([])["teams"]}
    assert rows["ao-grind"]["manager"] == "orc-ao"  # not `shadow`
    assert rows["repo-grind"]["manager"] == "person" and rows["repo-grind"]["members"] == 1
    assert rows["repo-grind"]["source"].endswith("shiftlead/.shiftlead.yml")


def test_no_definitions_anywhere_is_an_empty_strip_that_still_names_the_file(world):
    tmp_path, fleet = world
    (tmp_path / "home" / "org.yml").unlink()
    v = uiapp.teams_view([])
    assert v["teams"] == [] and v["source"].endswith("org.yml") and v["notes"] == []


@pytest.mark.first_shape
def test_a_malformed_definition_is_a_note_not_a_500(world):
    tmp_path, fleet = world
    (tmp_path / "home" / "org.yml").write_text("teams: {bad: {projects: [nope]}}\n")
    v = uiapp.teams_view([])
    assert v["teams"] == [] and "not a defined project" in v["notes"][0]
    # and one broken repo file does not empty the strip of the definitions that do parse
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(org_doc(tmp_path)))
    (tmp_path / "ao-api" / ".shiftlead.yml").write_text("teams: {x: {members: [{nope: 1}]}}\n")
    v = uiapp.teams_view([])
    assert [r["name"] for r in v["teams"]] == ["ao-grind"] and "ao-api" in v["notes"][0]


@pytest.mark.first_shape
def test_a_stopped_team_is_a_card_with_start_and_none_defined_is_a_line(world, client):
    tmp_path, fleet = world
    html = client.get("/").text
    # Nothing is live: the definition is a card with Start, no sessions in it, and no Stop.
    assert 'data-team-act="start"' in html and 'data-team-act="stop' not in html
    assert '<section class="tgroup" data-team="ao-grind"' in html and "Manager orc-ao · 2 members" in html
    assert "team-row" not in html  # the strip's rows are retired (design §4.5a, 2026-09-18)
    (tmp_path / "home" / "org.yml").unlink()
    html = client.get("/").text
    assert "Teams: none defined" in html and "data-team-act" not in html


def test_a_wound_down_note_says_who_closed_it_how_soon_and_why(world, client):
    """design §4.5a team card *wound down* note (TD-262, built by TD-265): who closed the members from
    their records' closer — the manager's name when it closed any — *after 40 s* for a run under ten
    minutes, and the manager's own reason; `ao team list` says the same from the same row."""
    from shiftlead import teamrun

    _tmp, fleet = world
    t0, t1 = "2026-10-01T10:00:00Z", "2026-10-01T10:00:40Z"

    def closed(name, by, **kw):
        oow = {"at": t1, "why": "nothing pickable on agent-cadence's ledger\nand the rest"}
        rec = {**badged(name, "ao-grind", state="closed"), "tail": [], "created": t0, "closed_at": t1}
        return {**rec, "out_of_work": oow, "closer": {"by": by, "at": t1}, **kw}

    fleet.sessions = [closed("orc-ao", "orc-ao"), closed("grind-1", "orc-ao")]
    row = next(r for r in uiapp.teams_view(fleet.sessions)["teams"] if r["name"] == "ao-grind")
    assert (row["closed_by"], row["run_seconds"], row["after"]) == ("orc-ao", 40, "40 s")
    assert row["manager_why"] == "nothing pickable on agent-cadence's ledger"
    assert teamrun.wound_down_words(row) == " · after 40 s · by orc-ao — nothing pickable on agent-cadence's ledger"
    html = client.get("/").text
    head = html[html.index('<section class="tgroup" data-team="ao-grind"') :].split('<div class="grid">', 1)[0]
    assert "· after 40 s</span> · by orc-ao<span" in head and "— nothing pickable on agent-cadence&#39;s ledger" in head
    # a person's close, a run of an hour: no *after*, *by you*; a manager that gave no reason, no why
    late = "2026-10-01T11:00:00Z"
    fleet.sessions = [
        {**closed("orc-ao", "person", closed_at=late), "out_of_work": {"at": t1, "why": ""}},
        closed("grind-1", "person", closed_at=late),
    ]
    row = next(r for r in uiapp.teams_view(fleet.sessions)["teams"] if r["name"] == "ao-grind")
    assert row["wound_down"] and row["run_seconds"] == 3600 and teamrun.wound_down_words(row) == " · by you"
    # a record from before the closer: nothing said that the records do not hold
    fleet.sessions = [
        {**badged(n, "ao-grind", state="closed"), "tail": [], "out_of_work": {"at": t1, "why": ""}}
        for n in ("orc-ao", "grind-1")
    ]
    row = next(r for r in uiapp.teams_view(fleet.sessions)["teams"] if r["name"] == "ao-grind")
    assert row["wound_down"] and teamrun.wound_down_words(row) == ""


def test_a_stopped_teams_card_reads_wound_down_where_it_would_have_read_stopped(world, client):
    """The rendered half of the same row: the words a person actually sees. A wound-down team is
    startable like any other — `ao team start` is the restart (§4.9) — so **Start** stays, its
    sessions' cards sit on the team's card, and the header offers the fold."""
    _tmp, fleet = world
    assert ">stopped<" in client.get("/").text

    at = "2026-09-17T20:00:00Z"
    fleet.sessions = [
        {**badged(n, "ao-grind", state="closed"), "tail": [], "out_of_work": {"at": at, "why": "nothing open"}}
        for n in ("orc-ao", "grind-1")
    ]
    html = client.get("/").text
    assert "wound down" in html and ">stopped<" not in html and "by the tick" not in html
    # the manager never declared and rule 9 closed it: the same words, and who ended it (TD-241)
    closed_for = {"why": "finished", "closed_at": at}
    fleet.sessions[0] = {**badged("orc-ao", "ao-grind", state="closed"), "tail": [], "closed_for": closed_for}
    html = client.get("/").text
    assert "wound down" in html and "> · by the tick</span>" in html and ">stopped<" not in html
    head = html[html.index('<section class="tgroup" data-team="ao-grind"') :]
    assert 'data-live="0"' in head[:200]  # what the fold and the quieter card key on
    head, grid = head.split('<div class="grid">', 1)
    assert 'data-fold="ao-grind" data-n="2" data-live="0" data-ended="2"' in head and "▸ 2 ended</button>" in head
    assert 'data-team-act="start"' in head and 'data-team-act="stop' not in head
    assert "declared it was out of work" in head  # the hover says why the word is different
    assert "orc-ao" in grid  # the dead cards are the team's


@pytest.mark.first_shape
def test_a_concluded_team_is_drawn_like_a_stopped_one_with_start_alone(world, client):
    """TD-099, design §4.5a **team groups** and **Start / Wind down / Stop now**: a live team whose
    every live session is idle and declared stops offering a wind-down that would only wake its
    manager. It reads *concluded <t> ago · restart wanted*, sorts with the stopped teams, and carries
    Start alone, whose confirm names the sessions it closes first. It is **never folded by the
    page** (TD-156 (b)): its idle cards wait for a person's Close, and folded they read as already
    closed — so it offers the fold (TD-194) but opens unfolded, the button drawn open."""
    _tmp, fleet = world
    rw = {"at": "2026-09-22T21:00:00Z", "why": "usage window, resets 06:00", "early": True}
    out = {"at": "2026-09-22T20:00:00Z", "why": "nothing open"}
    fleet.sessions = [
        {**badged("orc-ao", "ao-grind", state="idle"), "tail": [], "restart_wanted": rw},
        {**badged("grind-1", "ao-grind", state="idle"), "tail": [], "out_of_work": out},
        {**badged("adhoc-1", "adhoc"), "tail": []},
    ]
    html = client.get("/").text
    sec = html[html.index('<section class="tgroup" data-team="ao-grind"') :]
    assert 'data-live="2"' in sec[:200]  # what the fold's default keys on: still live, so open
    head = sec[: sec.index('<div class="grid">')]
    assert "concluded" in head and "ago · restart wanted" in head and ">stopped<" not in head
    assert 'data-fold="ao-grind" data-n="2" data-live="2" data-ended="0" aria-expanded="true"' in head
    assert "▾ 2 live</button>" in head
    assert "teammail" not in head  # nothing unread
    assert 'data-team-act="start"' in head and 'data-team-act="stop' not in head
    assert "It first closes grind-1, orc-ao" in head  # the confirm names what the Start closes
    # a concluded team is live: it keeps its place among the live ones, in definition order — before
    # a badge no definition holds (§4.9 *The Sessions page*, TD-725)
    assert html.index('data-team="ao-grind"') < html.index('data-team="adhoc"')
    # every declaration out of work: the header says so
    fleet.sessions[0] = {**badged("orc-ao", "ao-grind", state="idle"), "tail": [], "out_of_work": out}
    assert "ago · out of work" in client.get("/").text
    # a member waiting on the person's answer (TD-274): not concluded, on the page and on /api/teams
    fleet.waiting = {"grind-1": [{"id": "m-1", "ref": "TD-222", "bound": None}]}
    assert "grind-1 waiting on the person: TD-222" in client.get("/").text
    (row,) = [r for r in client.get("/api/teams").json()["teams"] if r["name"] == "ao-grind"]
    assert row["concluded"] is None and row["not_concluded"] == ["grind-1 waiting on the person: TD-222"]
    fleet.waiting = {}
    # one member took a turn: not concluded, and Wind down is back
    fleet.sessions[1]["state"] = "working"
    head = (
        client.get("/").text.split('<section class="tgroup" data-team="ao-grind"', 1)[1].split('<div class="grid">')[0]
    )
    assert (
        "every session still here is idle" not in head and ">Wind down</button>" in head
    )  # the tmp path says concluded
    # …and the header says why there is no Start, a clause per session (TD-241 slice 2)
    assert '<div class="meta notconcluded"' in head and "not concluded: grind-1 working</div>" in head
    # …on the *i* panel's Definition line, not the header's row (TD-418, built by TD-428)
    assert head.index('class="note secinfo helppanel"') < head.index('class="defline"') < head.index("notconcluded")
    assert 'data-tip="not-concluded"' in head
    lead = {"tail": [], "capabilities": ["control"]}  # the manager, as the records say it: never declares
    member = {"tail": [], "controllers": ["orc-ao"]}
    fleet.sessions[0] = {**badged("orc-ao", "ao-grind", state="needs-you"), **lead}
    fleet.sessions[1] = {**badged("grind-1", "ao-grind", state="idle"), **member}
    html = client.get("/").text
    assert "not concluded: orc-ao needs-you · grind-1 idle, not declared</div>" in html
    # a concluded team, and one with nothing live, carry no such line
    fleet.sessions[0] = {**badged("orc-ao", "ao-grind", state="idle"), **lead}
    fleet.sessions[1] = {**badged("grind-1", "ao-grind", state="idle"), **member, "out_of_work": out}
    assert "concluded" in client.get("/").text
    assert "not concluded:" not in client.get("/").text
    fleet.sessions[:2] = [{**badged(n, "ao-grind", state="exited"), "tail": []} for n in ("orc-ao", "grind-1")]
    assert "not concluded:" not in client.get("/").text
    assert 'data-fold="ao-grind"' in head  # a live team folds too (TD-194)


def test_a_live_teams_card_carries_stop_and_stop_now_and_its_fold(world, client):
    """Design §4.5a **team groups** (2026-09-16): the control sits on the thing it stops. Any team
    folds (§4.5a *team card: fold*, TD-194): a live one's button is drawn open, since it opens so."""
    _tmp, fleet = world
    fleet.sessions = [{**badged("orc-ao", "ao-grind"), "tail": []}, {**badged("adhoc-1", "adhoc"), "tail": []}]
    html = client.get("/").text
    head = html[html.index('<section class="tgroup" data-team="ao-grind"') :]
    head = head[: head.index('<div class="grid">')]
    assert 'data-team-act="stop" data-team="ao-grind" data-tip' in head
    assert ">Wind down</button>" in head and ">Stop</button>" not in head  # the label says how it differs from Stop now
    assert 'data-team-act="stopnow" data-team="ao-grind" data-tip' in head
    assert 'data-team-act="start"' not in head
    assert 'data-fold="ao-grind" data-n="1" data-live="1" data-ended="0" aria-expanded="true"' in head
    assert "▾ 1 live<" in head
    # A badge with no definition has nothing `ao team start|stop` could read: no control at all.
    adhoc = html[html.index('<section class="tgroup" data-team="adhoc"') :]
    adhoc = adhoc[: adhoc.index('<div class="grid">')]
    assert "data-team-act" not in adhoc


def test_the_team_pages_head_presses_start_and_wind_down_as_the_card_does(world, client):
    """§4.5a *Team page: the head* (TD-2059): the card's Start and Wind down, and no Stop now, which the row omits."""
    _tmp_path, fleet = world
    page = client.get("/teams/ao-grind").text
    head = page.split('id="teamhead"')[1].split("</div>")[0]
    assert 'data-team-act="start" data-team="ao-grind"' in head and 'data-team-act="stop' not in head
    assert "Start or wind down on Sessions" not in head
    fleet.sessions = [badged("orc-ao", "ao-grind")]
    head = client.get("/teams/ao-grind").text.split('id="teamhead"')[1].split("</div>")[0]
    assert 'data-team-act="stop" data-team="ao-grind"' in head
    assert 'data-team-act="start"' not in head and 'data-team-act="stopnow"' not in head
    card = client.get("/").text
    assert 'data-team-act="stop" data-team="ao-grind"' in card and 'data-team-act="stopnow"' in card


def test_the_state_pill_has_a_glyph_for_every_state_the_view_can_name():
    """Design §4.5a **state icon**: the glyph is CSS keyed on the pill's state class, so a state
    class with no rule is a pill with no icon — pinned here, since there is no JS/CSS harness."""
    css = (pathlib.Path(uiapp.__file__).parent / "static" / "app.css").read_text()
    for cls in ("needs", "limited", "stalled", "working", "idle", "exited", "closed", "unreachable"):
        assert f".pill.s-{cls}::before" in css, cls


# ── Start: the shared planner, every check before any create ──────────────────────────────────


@pytest.mark.first_shape
def test_a_start_reads_the_lanes_and_every_lane_empty_asks_start_anyway(world, client):
    """design §4.5a team card **Start**, *What the lanes hold, before the start* (TD-262, built by
    TD-265): the press reads the lanes; every one empty opens the Start anyway / Cancel dialog in
    place of starting, a concluded team's closes as its second line, and a start that reaches the
    page without **Start anyway** is refused before anything is created."""
    tmp_path, fleet = world
    checkout = str(tmp_path / "shiftlead")
    some = [{"id": "TD-1", "pickable": "yes", "kind": "build", "owner": "", "for_page": "pickable"}]
    fleet.repos = {checkout: {"ledger": {"entries": some}}}
    got = client.get("/api/teams/ao-grind/lanes").json()
    assert (got["line"], got["empty"]) == ("grinder: 1 pickable", False)
    fleet.repos = {checkout: {"ledger": {"entries": [{**some[0], "pickable": "no", "for_page": "blocked"}]}}}
    got = client.get("/api/teams/ao-grind/lanes").json()
    assert (got["line"], got["empty"]) == ("grinder: 0", True)
    r = client.post("/api/teams/ao-grind/start", json={})
    assert r.status_code == 409 and r.json()["detail"].startswith("nothing to pick") and not fleet.creates()
    bad = client.post("/api/teams/ao-grind/start", content=b"not json", headers={"content-type": "application/json"})
    assert bad.status_code == 409 and not fleet.creates()  # a body that is not JSON is none: asked, never a 500
    assert client.post("/api/teams/ao-grind/start", json=[1]).status_code == 409
    assert client.post("/api/teams/ao-grind/start", json={"anyway": True}).status_code == 200 and fleet.creates()
    # unreadable: unknown, never empty — no dialog
    fleet.repos = {checkout: {"ledger": {"error": "gone"}}}
    assert client.get("/api/teams/ao-grind/lanes").json()["empty"] is False
    # the dialog and the press: one confirm, the closes in it on a concluded team
    page = client.get("/").text
    assert '<dialog id="startdlg"' in page and ">Start anyway</button>" in page and ">Cancel</button>" in page
    head = uiapp.templates.get_template("group_head.html").render(
        g={
            "team": "t",
            "label": "t",
            "defined": True,
            "stopped": True,
            "members": [],
            "live": 0,
            "concluded": {"names": ["a", "b"], "restart": False},
        },  # fmt: skip
    )
    assert 'data-closes="a, b"' in head
    js = (Path(__file__).parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js").read_text()
    assert 'if (b && b.dataset.teamAct === "start") return startPress(b);' in js
    assert "Nothing to pick: every lane is empty, so the team will wind down as soon as it starts." in js
    assert "if (picks && picks.empty)" in js and "It first closes ${b.dataset.closes}." in js


@pytest.mark.first_shape
def test_the_start_press_reads_what_no_lane_will_take_and_every_confirm_carries_it(world, client):
    """design §4.5a team card **Start**, *what no lane will take* (TD-1573, built by TD-1687): the press's read
    names each open entry no lane of the start takes, with why; the dialog draws it under its lane line, and the
    confirm and the toast carry it after the lane line."""
    tmp_path, fleet = world
    checkout = str(tmp_path / "shiftlead")
    design = {"id": "TD-2", "pickable": "yes", "kind": "design-first", "owner": "techlead", "for_page": "design"}
    fleet.repos = {checkout: {"name": "shiftlead", "ledger": {"entries": [design]}}}
    got = client.get("/api/teams/ao-grind/lanes").json()
    assert got["no_lane"] == [{"repo": "shiftlead", "id": "TD-2", "why": "no lane takes design-first"}]
    assert got["no_lane_line"] == "· no lane: TD-2 (no lane takes design-first)" and got["empty"] is True
    page = client.get("/").text
    dlg = page[page.index('<dialog id="startdlg"') :]
    dlg = dlg[: dlg.index("</dialog>")]
    assert dlg.index('id="startlanes"') < dlg.index('id="startnolane" hidden')
    js = (Path(__file__).parents[1] / "src" / "shiftlead" / "ui" / "static" / "app.js").read_text()
    assert 'const said = [line, noLane].filter(Boolean).join(" ");' in js
    assert '$("#startnolane").textContent = noLane;' in js
    assert '$("#startnolane").hidden = !noLane;' in js  # shown only when a clause stands (TD-1739)
    assert '!confirm(b.dataset.confirm + (said ? `\\n\\n${said}` : ""))' in js
    assert 'teamAct(name, "start", b, false, said)' in js and 'teamAct(name, "start", b, true, said)' in js


@pytest.mark.first_shape
def test_a_start_whose_grinders_lane_holds_a_live_check_opens_no_dialog_and_names_no_anchor(world, client):
    """design §4.5a team card **Start**, *What the lanes hold, before the start* (TD-558, built by
    TD-563): a live check in a grinder's lane is work, so the press starts, the line saying the count by
    kind — and no anchor seat's lane is read, nor its checkout (§4.9b *No anchor seat*, TD-757)."""
    tmp_path, fleet = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][0]["lane"] = ["free-pick", "owner:grinder"]
    write_org(tmp_path, doc)
    checkout = str(tmp_path / "shiftlead")
    live = {"id": "TD-9", "pickable": "yes", "kind": "live-check", "live": "yes", "owner": "grinder"}
    fleet.repos = {checkout: {"ledger": {"entries": [{**live, "for_page": "live-check"}]}}}
    got = client.get("/api/teams/ao-grind/lanes").json()
    assert (got["line"], got["empty"]) == ("grinder: 1 live check", False) and "anchor" not in got["roles"]
    assert client.post("/api/teams/ao-grind/start", json={}).status_code == 200 and fleet.creates()
    assert not any(m == "checkout_held" for m, _ in fleet.calls)
    assert not any(p["name"].endswith("-anchor") for m, p in fleet.calls if m == "create")


@pytest.mark.first_shape
def test_start_runs_the_shared_sequence_and_the_members_carry_controllers_lead(world, client):
    tmp_path, fleet = world
    r = client.post("/api/teams/ao-grind/start")
    assert r.status_code == 200
    body = r.json()
    assert [s["name"] for s in body["sessions"]] == ["orc-ao", "grind-1", "grind-2"]
    made = fleet.creates()
    assert made[0]["controllers"] == [] and made[0]["worktree"] == "orc-ao"
    assert all(p["controllers"] == ["ao-orc-ao"] for p in made[1:])
    assert {p["team"] for p in made} == {"ao-grind"} and {p["project"] for p in made} == {"ao"}
    # every name was checked before the first create (§4.9: never half a team)
    order = [m for m, _ in fleet.calls]
    assert order.count("name_check") == 3 and order.index("create") > max(
        i for i, m in enumerate(order) if m == "name_check"
    )


@pytest.mark.first_shape
def test_a_pre_flight_failure_reports_the_agents_message_and_creates_nothing(world, client):
    tmp_path, fleet = world
    fleet.verdicts["grind-2"] = {
        "name": "grind-2",
        "verdict": "live",
        "holder": "ao-grind-2",
        "holder_state": "working",
    }
    r = client.post("/api/teams/ao-grind/start")
    assert r.status_code == 400
    assert (
        "was not started" in r.json()["detail"]
        and "grind-2 working — let it finish, or Kill that one session" in r.json()["detail"]
    )
    assert not fleet.creates()


@pytest.mark.first_shape
def test_a_missing_checkout_stops_the_start_before_any_name_check(world, client):
    tmp_path, fleet = world
    doc = org_doc(tmp_path)
    doc["projects"]["ao"]["repos"]["shiftlead"][HOST] = str(tmp_path / "gone")
    write_org(tmp_path, doc)
    r = client.post("/api/teams/ao-grind/start")
    assert r.status_code == 400 and "does not exist on kmaster" in r.json()["detail"]
    assert not fleet.creates() and "name_check" not in [m for m, _ in fleet.calls]


@pytest.mark.first_shape
def test_an_unknown_team_names_the_defined_ones(world, client):
    r = client.post("/api/teams/nope/start")
    assert r.status_code == 400 and "unknown team 'nope'" in r.json()["detail"]


# ── Stop: what was sent comes back, the wait does not hold the page ───────────────────────────


@pytest.mark.first_shape
def test_stop_now_kills_every_badged_session_in_one_call(world, client):
    tmp_path, fleet = world
    fleet.sessions += [badged("orc-ao", "ao-grind"), badged("grind-1", "ao-grind")]
    r = client.post("/api/teams/ao-grind/stop", json={"now": True})
    assert r.status_code == 200
    body = r.json()
    assert sorted(fleet.sent("kill")) == ["grind-1", "orc-ao"] and not fleet.sent("send")
    assert body["manager"] is None and "killed 2 sessions" in body["text"]


@pytest.mark.first_shape
def test_stop_says_who_the_wrap_up_reached_who_was_marked_and_who_refused(world, client, monkeypatch):
    """§4.9a *A wind-down closes its members* (TD-1898): *wrap-up sent to N* counts only the members the
    wrap-up reached, then *, m finished and marked* and *, n refused: <name> (<why>)*; Stop now's toast takes
    the same refused tail."""
    tmp_path, fleet = world
    monkeypatch.setattr(teamrun, "stop_lead", lambda call, st, **kw: st)
    done = {**badged("grind-1", "ao-grind", state="idle"), "out_of_work": {"at": "2026-11-20T00:00:00Z"}}
    fleet.sessions += [badged("orc-ao", "ao-grind"), done, badged("grind-2", "ao-grind"), badged("hunt", "ao-grind")]
    fleet.refuse["hunt"] = "hunt has a pending permission; answer it in the terminal"
    body = client.post("/api/teams/ao-grind/stop", json={}).json()
    assert fleet.sent("mark_wind_down") == ["grind-1"] and fleet.sent("send") == ["grind-2", "hunt"]
    assert [p.get("wind_down") for m, p in fleet.calls if m == "send"] == [True, True]
    assert body["text"].startswith(
        "ao-grind: wrap-up sent to 1 session, 1 finished and marked, "
        "1 refused: hunt (hunt has a pending permission; answer it in the terminal)"
    )
    fleet.refuse["hunt"] = "n1 is unreachable"
    body = client.post("/api/teams/ao-grind/stop", json={"now": True}).json()
    assert body["text"].startswith("ao-grind: killed 3 sessions, 1 refused: hunt (n1 is unreachable)")


@pytest.mark.first_shape
def test_stop_sends_the_wrap_up_to_the_members_and_leaves_the_lead_to_the_background(world, client, monkeypatch):
    tmp_path, fleet = world
    later: list[teamrun.Stopping] = []
    monkeypatch.setattr(teamrun, "stop_lead", lambda call, st, **kw: later.append(st) or st)
    fleet.sessions += [badged("orc-ao", "ao-grind"), badged("grind-1", "ao-grind")]
    body = client.post("/api/teams/ao-grind/stop", json={}).json()
    # only the member was sent to in the request: the lead follows once they settle (§4.9)
    assert fleet.sent("send") == ["grind-1"] and not fleet.sent("kill")
    assert [e["name"] for e in body["sessions"]] == ["grind-1"]
    assert body["manager"] == "orc-ao" and "orc-ao follows when they settle" in body["text"]
    for _ in range(40):  # the second half runs behind the response; another request lets the loop turn
        if later:
            break
        client.get("/api/teams")
        time.sleep(0.05)
    assert [st.lead["name"] for st in later] == ["orc-ao"]  # the second half was handed the lead


@pytest.mark.first_shape
def test_stopping_a_team_with_nothing_live_says_so(world, client):
    r = client.post("/api/teams/ao-grind/stop", json={})
    assert r.status_code == 400 and "nothing to stop" in r.json()["detail"]


# ── New session: the badge and the block are the directory's repo's (design §4.9 *Home and reach*) ──


def test_there_is_no_project_picker(world, client):
    """TD-722: no Project picker and no `project` field — the form reads the badge from the directory."""
    html = client.get("/new").text
    assert 'name="project"' not in html and ">No project<" not in html and 'id="projectnote"' not in html


def test_a_session_in_a_projects_repo_carries_its_badge_and_one_in_no_checkout_neither(world, client):
    tmp_path, fleet = world
    (tmp_path / "elsewhere").mkdir()
    for d in (tmp_path / "shiftlead", tmp_path / "shiftlead" / ".claude" / "worktrees" / "w", tmp_path / "elsewhere"):
        d.mkdir(parents=True, exist_ok=True)
        r = client.post(
            "/new", data={"name": "x", "dir": str(d), "prompt": "go", "login": LOGIN}, follow_redirects=False
        )
        assert r.status_code == 303
    # a one-repo project badges with no block; a worktree under the checkout is its repo's; elsewhere, none
    assert [p["project"] for p in fleet.creates()] == ["ao", "ao", ""]
    assert {p["prompt"] for p in fleet.creates()} == {"go"}


def test_a_session_in_a_two_repo_projects_repo_gets_the_project_block_in_front(world, client):
    tmp_path, fleet = world
    doc = org_doc(tmp_path)  # shiftlead moves under the wide heading: a project of two repos
    doc["projects"]["wide"]["repos"]["shiftlead"] = doc["projects"].pop("ao")["repos"]["shiftlead"]
    write_org(tmp_path, doc)
    r = client.post(
        "/new",
        data={"name": "x", "dir": str(tmp_path / "shiftlead"), "prompt": "go", "project": "ignored", "login": LOGIN},
        follow_redirects=False,
    )
    assert r.status_code == 303
    (made,) = fleet.creates()
    assert made["project"] == "wide"
    assert made["prompt"].startswith("## Project: wide")
    assert f"- shiftlead: {tmp_path / 'shiftlead'}  — your repo" in made["prompt"]
    assert "ao-api: not checked out on kmaster" not in made["prompt"]  # it is checked out here
    assert made["prompt"].endswith("go")


@pytest.mark.first_shape
def test_a_background_lead_stop_that_fails_is_reported_rather_than_dropped(world, client, monkeypatch):
    """§4.5 "Errors": there is no silent failure path. The lead's stop happens after the response,
    so its outcome reaches the page through the strip's own refresh, once (review of PR #124)."""
    tmp_path, fleet = world

    def boom(call, st, **kw):
        raise RuntimeError("agent said no")

    monkeypatch.setattr(teamrun, "stop_lead", boom)
    fleet.sessions += [badged("orc-ao", "ao-grind"), badged("grind-1", "ao-grind")]
    assert client.post("/api/teams/ao-grind/stop", json={}).json()["manager"] == "orc-ao"
    row = None
    for _ in range(40):  # the failure lands behind the response; each request lets the loop turn
        row = next(t for t in client.get("/api/teams").json()["teams"] if t["name"] == "ao-grind")
        if row.get("error"):
            break
        time.sleep(0.05)
    assert row and "orc-ao did not stop" in row["error"] and "agent said no" in row["error"]
    again = next(t for t in client.get("/api/teams").json()["teams"] if t["name"] == "ao-grind")
    assert "error" not in again  # reported once, then forgotten


@pytest.mark.first_shape
def test_two_stop_presses_do_not_start_two_lead_stops(world, client, monkeypatch):
    """A second press while the first is still waiting out the wrap-up window would send the lead a
    second wrap-up or kill, and the first task would swallow the failure (review of PR #124)."""
    tmp_path, fleet = world
    started: list[str] = []

    def slow(call, st, **kw):
        started.append(st.lead["name"])
        time.sleep(0.4)  # hold the members' settle wait open, as the real one does for minutes
        return st

    monkeypatch.setattr(teamrun, "stop_lead", slow)
    fleet.sessions += [badged("orc-ao", "ao-grind"), badged("grind-1", "ao-grind")]
    first = client.post("/api/teams/ao-grind/stop", json={}).json()
    second = client.post("/api/teams/ao-grind/stop", json={}).json()
    assert first["manager"] == "orc-ao"
    assert second["manager"] is None and "already stopping" in second["text"]
    assert started == ["orc-ao"]  # one task, not two


def _closed(client, sid: str) -> tuple[int, str, bytes]:
    with client.websocket_connect(f"/term/{sid}") as ws:
        got = bytearray()
        try:
            while True:
                message = ws.receive()
                if message["type"] == "websocket.close":
                    return message["code"], message.get("reason") or "", bytes(got)
                got += message.get("bytes") or b""
        except WebSocketDisconnect as e:
            return e.code, e.reason or "", bytes(got)


def _away(fleet, host: str, **link) -> str:
    sid = f"ao-w@{host}"
    fleet.sessions.append(
        {"id": sid, "name": "w", "state": "working", "host": host, "pane": True, "host_link": link or None}
    )
    return sid


def _container_hosts(tmp_path, **entry) -> None:
    path = tmp_path / "home" / "hosts.yml"
    doc = yaml.safe_load(path.read_text())
    doc["nodes"] = {"cm": {"container": {"devcontainer": str(tmp_path)}, **entry}}
    path.write_text(yaml.safe_dump(doc))


def test_a_machine_nodes_terminal_goes_over_the_link_and_a_refusal_says_whether_waiting_helps(
    world, client, monkeypatch
):
    """§4.6 *The terminal to a machine node travels over the node's link* (TD-4447): a linked node that is not a
    container node is asked for over its link, and a refusal closes 4503 where trying again helps, 4404 where not."""
    _tmp, fleet = world
    sid = _away(fleet, "laptop", up=True)
    asked = []

    def refusing(error):
        async def open(id, kind, cols, rows):
            asked.append((id, kind))
            raise error

        return open

    monkeypatch.setattr(uiapp.TermClient, "open", refusing(AgentError("laptop is not linked: gone", {"waits": True})))
    assert _closed(client, sid) == (4503, "laptop is not linked: gone", b"")
    assert asked == [(sid, "page")]
    monkeypatch.setattr(uiapp.TermClient, "open", refusing(AgentError("no session ao-w@laptop")))
    code, _, got = _closed(client, sid)
    assert code == 4404 and b"no session ao-w@laptop" in got
    monkeypatch.setattr(uiapp.TermClient, "open", refusing(AgentUnavailable("down")))
    assert _closed(client, sid)[:2] == (4503, "the host agent is not answering")


@pytest.mark.parametrize(
    "link, entry, reason",
    [
        ({"up": False, "why": "no frame for 45 s"}, {}, "cm is not linked: no frame for 45 s"),
        ({"up": True, "why": "linked"}, {}, "the home has not found cm's container yet"),
        ({"up": True, "why": "linked"}, {"runtime": "sbx"}, "the home has not found cm's sandbox yet"),
    ],
)
def test_a_container_node_with_no_reach_is_waited_for_and_never_asked_over_the_link(
    world, client, monkeypatch, link, entry, reason
):
    tmp_path, fleet = world
    _container_hosts(tmp_path, **entry)
    sid = _away(fleet, "cm", **link)

    async def open(*args):
        raise AssertionError("a container node's terminal never goes over the link")

    monkeypatch.setattr(uiapp.TermClient, "open", open)
    assert _closed(client, sid) == (4503, reason, b"")


def test_a_sandbox_nodes_reach_with_no_container_runs_what_the_road_gives(world, client, monkeypatch):
    """A node whose reach holds no `container` is not told its container is not found (§4.6, TD-4447): the route runs
    what `containers.terminal_road` gives. `sbx exec` there is TD-3878's, so a stand-in command here."""
    tmp_path, fleet = world
    _container_hosts(tmp_path, runtime="sbx")
    sid = _away(fleet, "cm", up=True, reach={"sandbox": "box1"})
    road = containers.TerminalRoad(["stand-in", "-it"], ["stand-in"], {"PATH": "/bin"})
    monkeypatch.setattr(uiapp, "terminal_road", lambda reach: road if reach == {"sandbox": "box1"} else None)
    seen = {}

    class NoPty:
        def __init__(self, argv, **kw):
            seen.update(argv=argv, env=kw.get("env"))
            raise RuntimeError("no pty in this test")

    monkeypatch.setattr(terminal, "PtySession", NoPty)
    _code, _reason, got = _closed(client, sid)
    assert b"no pty in this test" in got
    assert seen["argv"][:3] == ["stand-in", "-it", "tmux"] and seen["env"] == {"PATH": "/bin"}


def test_a_container_nodes_session_is_reached_by_docker_exec_and_vs_code_attaches_to_it(world, client, monkeypatch):
    """3c.5: the home put `host_link.reach` on the record when the node dialed in; the Focus
    terminal runs `docker exec … tmux attach` from it and the card's VS Code link attaches to
    that container."""
    tmp_path, fleet = world
    _container_hosts(tmp_path)
    reach = {
        "container": "abc123def456",
        "user": "developer",
        "vscode": "vscode://vscode-remote/attached-container+7b7d/home/x/repo?windowId=_blank",
    }
    fleet.sessions.append(
        {
            "id": "ao-repo-w@cm",
            "name": "w",
            "state": "working",
            "host": "cm",
            "pane": True,
            "dir": "/home/x/repo",
            "kind": "interactive",
            "adapter": "claude-code",
            "tail": [],
            "host_link": {"up": True, "since": "t", "why": "linked", "reach": reach},
        }
    )
    seen = {}

    class NoPty:
        def __init__(self, argv, *, cols, rows):
            seen["argv"] = argv
            raise RuntimeError("no pty in this test")

    monkeypatch.setattr(terminal, "PtySession", NoPty)
    # the window's size is read through `docker exec` before the attach (TD-1919): a `docker` first on PATH
    # records it and fails, so the reading is none and the machine's own docker is never run (TD-2393)
    bin_dir, calls = tmp_path / "fake-bin", tmp_path / "docker-calls"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(f'#!/bin/sh\necho "$*" >> {calls}\nexit 1\n')
    (bin_dir / "docker").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    with client.websocket_connect("/term/ao-repo-w@cm") as ws:
        got = ws.receive_bytes()
    assert b"could not attach a terminal: RuntimeError: no pty in this test" in got
    read = calls.read_text().splitlines()
    assert len(read) == 1 and read[0].startswith("exec -u developer abc123def456 tmux display-message"), read
    assert seen["argv"][:6] == ["docker", "exec", "-u", "developer", "-it", "abc123def456"]
    # the bare id inside the container, the attach asking for hyperlinks (TD-847)
    assert seen["argv"][6:12] == ["tmux", "-T", "hyperlinks", "attach", "-t", "=ao-repo-w:"]
    page = client.get("/").text
    assert 'href="vscode://vscode-remote/attached-container+7b7d/home/x/repo?windowId=_blank"' in page


@pytest.mark.first_shape
def test_stop_now_leaves_a_persons_session_and_counts_only_what_it_killed(world, client):
    """Design §4.9 *A person in the team* (TD-173): Stop now kills the workers and names the
    person's session as staying — it is neither killed nor counted."""
    tmp_path, fleet = world
    fleet.sessions += [
        badged("orc-ao", "ao-grind"),
        badged("grind-1", "ao-grind"),
        badged("me", "ao-grind", unattended=False),
    ]
    body = client.post("/api/teams/ao-grind/stop", json={"now": True}).json()
    assert sorted(fleet.sent("kill")) == ["grind-1", "orc-ao"]
    assert "killed 2 sessions" in body["text"]
    assert "your session me stays: a team act never stops an interactive session" in body["text"]


# ── a person in the team (design §4.9 *A person in the team*, TD-173 slice 2) ─────────────────


def _reader_org(tmp_path) -> None:
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "tl-ao"}
    doc["roles"] = {"grinder": {"review": {"reader": "techlead", "held": ["src/sessionorc/**"]}}}
    write_org(tmp_path, doc)


def test_a_team_whose_only_live_session_is_a_persons_reads_stopped_and_offers_start(world):
    tmp_path, fleet = world
    rows = uiapp.teams_view([badged("me", "ao-grind", unattended=False)])["teams"]
    assert rows[0]["live"] == 0
    views = [
        {**badged("me", "ao-grind", unattended=False), "rank": 5},
        {**badged("grind-1", "ao-grind", state="exited"), "rank": 5},
    ]
    (g,) = [g for g in uiapp.team_groups(views, rows) if g["team"] == "ao-grind"]
    assert g["stopped"] and g["live"] == 0
    assert [m["name"] for m in g["forget"]] == ["grind-1"]  # never the person's live session
    closed_me = {**badged("me", "ao-grind", state="closed", unattended=False), "rank": 5}
    (g2,) = [x for x in uiapp.team_groups([closed_me, views[1]], rows) if x["team"] == "ao-grind"]
    assert [m["name"] for m in g2["forget"]] == ["grind-1"]  # nor a person's closed one
    org, _ = uiapp.org_here()
    assert teamrun.members_view(org, "ao-grind", [badged("me", "ao-grind", unattended=False)])["live"] is False
    assert g["stays"] == ["your session me stays: a team act never stops an interactive session"]


def test_wind_down_and_stop_now_name_a_persons_session_in_their_confirm(world, client):
    tmp_path, fleet = world
    fleet.sessions += [
        badged("orc-ao", "ao-grind"),
        badged("grind-1", "ao-grind"),
        badged("me", "ao-grind", unattended=False),
    ]
    html = client.get("/").text
    assert (
        'data-confirm="Wind down ao-grind? your session me stays: a team act never stops an interactive session."'
        in html
    )
    assert 'data-confirm="Stop ao-grind now? your session me stays' in html


@pytest.mark.first_shape
def test_the_new_session_form_offers_the_teams_and_says_their_reader(world, client):
    tmp_path, fleet = world
    _reader_org(tmp_path)
    fleet.sessions.append({**badged("orc-ao", "ao-grind"), "id": "ao-shiftlead-orc-ao"})
    html = client.get("/new").text
    assert '<select class="input" name="team" id="team">' in html
    assert 'value="ao-grind"' in html and 'data-manager="ao-shiftlead-orc-ao"' in html
    assert f"data-dirs='[\"{tmp_path / 'shiftlead'}\"]'" in html and 'data-roles="grinder"' in html
    got = client.get("/api/team_review", params={"team": "ao-grind", "dir": str(tmp_path / "shiftlead")}).json()
    assert got["line"] == "held PRs read by ao-shiftlead-tl-ao on src/sessionorc/**"
    write_org(tmp_path, org_doc(tmp_path))  # no seat
    got = client.get("/api/team_review", params={"team": "ao-grind", "dir": str(tmp_path / "shiftlead")}).json()
    assert got == {"review": None, "line": "no reader: this team has no techlead seat"}


def test_a_seat_on_call_is_a_controller_on_the_form_and_the_team_pick_ticks_it(world, client):
    """TD-269, built by TD-276: since TD-259 a manager is a seat on call, closed until a reading
    fills it; its id and grant survive the close, so the form lists it and the Team pick ticks it."""
    tmp_path, fleet = world
    _reader_org(tmp_path)
    html = client.get("/new").text
    assert "No session holds the <code>control</code> grant and no seat is on call" in html
    seat = {**badged("orc-ao", "ao-grind", state="closed"), "id": "ao-shiftlead-orc-ao", "seat": {"trigger": "team"},
            "capabilities": ["control"]}  # fmt: skip
    fleet.sessions.append(seat)
    html = client.get("/new").text
    assert 'data-manager="ao-shiftlead-orc-ao"' in html  # the Team pick ticks it
    box = html.split('value="ao-shiftlead-orc-ao"')[1].split("</label>")[0]
    assert "orc-ao" in box and 'class="pill s-oncall"' in box and ">on call</span>" in box
    assert "A seat on call holds it for whoever fills it." in html
    # a closed record that is no seat is no controller, and neither is it the Team pick's manager
    fleet.sessions[-1] = {**seat, "seat": None}
    html = client.get("/new").text
    assert 'data-manager=""' in html and 'value="ao-shiftlead-orc-ao"' not in html


@pytest.mark.first_shape
def test_start_with_a_team_badges_the_session_and_fills_the_teams_reader(world, client):
    tmp_path, fleet = world
    _reader_org(tmp_path)
    data = {"name": "me", "dir": str(tmp_path / "shiftlead"), "team": "ao-grind"}
    r = client.post("/new", data=data, follow_redirects=False)
    assert r.status_code == 303
    (made,) = fleet.creates()
    assert made["team"] == "ao-grind"
    assert made["review"] == {"reader": "techlead", "held": ["src/sessionorc/**"], "bound": "2h"}


@pytest.mark.first_shape
def test_under_a_flow_the_form_gives_a_persons_session_the_flows_reader(world, client):
    """The first shape's items 2 and 3 (§4.9c *What this replaces*; TD-309 slice 3a): a team running `build-review`
    holds a person's session on the repos' `held:`, not the union of its roles' own `review:`, and the line under the
    picker says so."""
    tmp_path, fleet = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"].update(techlead={"name": "tl-ao"}, flows=["build-review"])
    doc["roles"] = {"grinder": {"review": {"reader": "techlead", "held": ["src/shiftlead/**"]}}}
    write_org(tmp_path, doc)
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text("held: [src/sessionorc/**, docs/briefs/**]\n")
    got = client.get("/api/team_review", params={"team": "ao-grind", "dir": str(tmp_path / "shiftlead")}).json()
    assert got["line"] == "held PRs read by ao-shiftlead-tl-ao on docs/briefs/**, src/sessionorc/**"
    data = {"name": "me", "dir": str(tmp_path / "shiftlead"), "team": "ao-grind"}
    assert client.post("/new", data=data, follow_redirects=False).status_code == 303
    (made,) = fleet.creates()
    assert made["review"] == {"reader": "techlead", "held": ["docs/briefs/**", "src/sessionorc/**"], "bound": "2h"}


@pytest.mark.first_shape
def test_start_with_a_team_and_a_role_names_the_teams_seat_and_manager_in_the_brief(world, client):
    """TD-253: the form's Team pick fills the brief's `{techlead}` and `{manager}` slots, stored in
    `prompt_from`; with no team each reads `none`."""
    tmp_path, fleet = world
    _reader_org(tmp_path)
    data = {"name": "grind-9", "dir": str(tmp_path / "shiftlead"), "role": "grinder", "team": "ao-grind"}
    assert client.post("/new", data=data, follow_redirects=False).status_code == 303
    (made,) = fleet.creates()
    slots = made["prompt_from"]["slots"]
    assert slots["{techlead}"] == {"text": "ao-shiftlead-tl-ao"} and slots["{manager}"] == {
        "text": "ao-shiftlead-orc-ao"
    }
    assert "Your team's techlead is `ao-shiftlead-tl-ao`" in made["prompt"]
    fleet.calls.clear()
    assert client.post("/new", data={**data, "team": ""}, follow_redirects=False).status_code == 303
    slots = fleet.creates()[0]["prompt_from"]["slots"]
    assert slots["{techlead}"] == {"text": "none"} and slots["{manager}"] == {"text": "none"}


@pytest.mark.first_shape
def test_start_with_a_team_that_lists_flows_composes_under_its_current_flow(world, client):
    """TD-309 slice 2a (the first shape's item 5, design §4.9c *What this replaces*): the form's Team pick hands the
    role's brief the team's current flow — `{flow}` its line, `{stage}` its stage brief as a file slot."""
    tmp_path, fleet = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "tl-ao"}
    doc["teams"]["ao-grind"]["flows"] = ["build-review"]
    write_org(tmp_path, doc)
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text("held: [src/sessionorc/**]\n")
    data = {"name": "grind-9", "dir": str(tmp_path / "shiftlead"), "role": "grinder", "team": "ao-grind"}
    assert client.post("/new", data=data, follow_redirects=False).status_code == 303
    (made,) = fleet.creates()
    slots = made["prompt_from"]["slots"]
    assert slots["{stage}"]["file"].endswith("flows/build-review/build.md")
    assert slots["{flow}"]["text"].startswith("build-review: **build** (grinder) → review (ao-shiftlead-tl-ao")
    assert "**This team's flow:** build-review: **build**" in made["prompt"]


def test_start_with_a_role_hands_create_what_its_brief_was_made_from(world, client):
    """TD-217 slice 1 (design §6 rule 7): the form's preset brief goes with `prompt_from`, which filled
    again gives the prompt; a prompt the person typed fills nothing and sends none."""
    tmp_path, fleet = world
    data = {"name": "h", "dir": str(tmp_path / "shiftlead"), "role": "hunter", "lane": "TD-9", "login": LOGIN}
    assert client.post("/new", data=data, follow_redirects=False).status_code == 303
    (made,) = fleet.creates()
    base = pathlib.Path(made["prompt_from"]["base"]).read_text(encoding="utf-8")
    for slot, spec in made["prompt_from"]["slots"].items():
        base = base.replace(slot, spec["text"])
    assert base == made["prompt"] and made["prompt_from"]["slots"]["{lane}"] == {"text": "TD-9"}
    fleet.calls.clear()
    assert client.post("/new", data={**data, "prompt": "typed"}, follow_redirects=False).status_code == 303
    (made,) = fleet.creates()
    assert made["prompt"] == "typed" and "prompt_from" not in made


def test_a_placed_teams_host_registry_is_asked_once_per_ttl_and_a_refusal_is_unknown(monkeypatch):
    """Design §4.9 *Where a repo's team lands* (TD-229 slice 3): the page asks the home's `host_repos`
    for a placed team's checkout on its host — on a thread of its own, kept for `PLACE_TTL`, and a
    refusal is `OSError` (the landing's *unknown*), kept as long as an answer."""
    import asyncio

    from shiftlead.ui import common

    calls: list[tuple[str, dict]] = []

    def rpc(method: str, **params):
        calls.append((method, params))
        if params["host"] == "down":
            raise RuntimeError("down did not answer: the link dropped")
        if params["host"] == "old":
            return {"host": "old"}  # no list: never read as *holds no repo*
        return {"host": params["host"], "repos": ["/workspaces/sam"]}

    monkeypatch.setattr(common, "_call_sync", rpc)
    monkeypatch.setattr(common, "_place_cache", {})
    monkeypatch.setattr(common, "_place_asking", set())

    async def on_the_loop() -> list[str]:
        return common.repos_of("devenv")  # `org_here` is called on the event loop too

    assert asyncio.run(on_the_loop()) == ["/workspaces/sam"]
    assert common.repos_of("devenv") == ["/workspaces/sam"]
    assert calls == [("host_repos", {"host": "devenv"})]
    for host, why in (("down", "the link dropped"), ("old", "no list of checkouts")):
        for _ in range(2):
            with pytest.raises(OSError, match=why):
                common.repos_of(host)
    assert [p["host"] for _, p in calls] == ["devenv", "down", "old"]
    monkeypatch.setattr(common, "PLACE_TTL", -1.0)  # past its time: asked again
    common.repos_of("devenv")
    assert len(calls) == 4

    # a node that hangs holds a page `PLACE_WAIT` and no longer: unknown, one call out, its answer kept
    import threading

    gate = threading.Event()

    def slow(method: str, **params):
        calls.append((method, params))
        gate.wait(5)
        return {"host": params["host"], "repos": ["/w/sam"]}

    monkeypatch.setattr(common, "_call_sync", slow)
    monkeypatch.setattr(common, "PLACE_TTL", 5.0)
    monkeypatch.setattr(common, "PLACE_WAIT", 0.05)
    for _ in range(2):
        with pytest.raises(OSError, match="hung has not answered"):
            common.repos_of("hung")
    assert [p["host"] for _, p in calls].count("hung") == 1
    gate.set()
    deadline = time.monotonic() + 5
    while "hung" in common._place_asking and time.monotonic() < deadline:
        time.sleep(0.01)
    assert common.repos_of("hung") == ["/w/sam"]


# ── the header's flow (design §4.5a *team groups*, *flow changed — Apply*; §4.9c; TD-309 slice 6b) ──


def _flow_org(tmp_path, flows):
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"].update(techlead={"name": "tl-ao"}, flows=flows)
    write_org(tmp_path, doc)
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text("held: [src/sessionorc/**]\n")


def _head(html, team="ao-grind"):
    head = html[html.index(f'<section class="tgroup" data-team="{team}"') :]
    return head[: head.index('<div class="grid">')]


def test_a_teams_header_reads_its_flow_and_strip_and_why_it_cannot_follow_it(world, client):
    tmp_path, fleet = world
    _flow_org(tmp_path, ["build-review"])
    head = _head(client.get("/").text)
    # the **flow chip** (TD-418): the strip its tooltip, its press the team's page
    assert (
        '<a class="badge flowchip" href="/teams/ao-grind" '
        'title="build → review → you, through ao-shiftlead-tl-ao' in head
    )
    assert ">flow: build-review</a>" in head
    assert "flowcannot" not in head and "data-flow-apply" not in head  # stopped: nothing to compare
    # a team whose current flow needs a role it has none of: the reason, and the flow it could follow
    _flow_org(tmp_path, ["td", "build-review"])
    head = _head(client.get("/").text)
    assert '<div class="meta flowcannot">td cannot be followed by ao-grind: no designer' in head
    assert "(it could follow build-review)</div>" in head
    # …and a listed flow that is not the current one, said too
    _flow_org(tmp_path, ["build-review", "td"])
    head = _head(client.get("/").text)
    assert '<div class="meta flowcannot">td cannot be followed by ao-grind: no designer' in head
    assert "it could follow" not in head
    # a team that lists no flow says none
    write_org(tmp_path, org_doc(tmp_path))
    assert "flow:" not in _head(client.get("/").text)


@pytest.mark.first_shape
def test_a_live_team_whose_records_differ_reads_flow_changed_and_apply_relaunches(world, client):
    """§4.9c *Switching*: the header compares a live team's records with its current flow when the
    page is drawn; **Apply** is `ao team flow <team> --apply`, and the flows are read again after it."""
    tmp_path, fleet = world
    _flow_org(tmp_path, ["build-review"])
    fleet.sessions = [
        {**badged("ao-shiftlead-grind-1", "ao-grind", state="idle"), "name": "grind-1", "tail": []},
    ]
    head = _head(client.get("/").text)
    # the one live member is relaunched, and the ones the flow needs and nobody runs are started
    assert "grind-1: relaunched — lane none → free-pick; reader none → techlead&#10;" in head
    assert '<span class="meta flowchanged" title="orc-ao: starts under build-review&#10;' in head
    assert 'data-flow-apply="ao-grind"' in head and 'data-confirm="Apply build-review to ao-grind? orc-ao:' in head
    assert "the members whose lane, reader, stage brief or profile differ are relaunched" in head  # TD-651
    got = client.post("/api/teams/ao-grind/flow/apply").json()
    assert got["ok"] and {d["name"]: d["act"] for d in got["applied"]}["grind-1"] == "relaunch"
    (sent,) = [p for m, p in fleet.calls if m == "relaunch"]
    assert sent["id"] == "ao-shiftlead-grind-1" and sorted(sent["launch"]) == [
        "lane",
        "profile",
        "prompt",
        "prompt_from",
        "review",
        "seat",  # always handed: the definition's seat, or None (TD-1455)
    ]
    assert client.post("/api/teams/nobody/flow/apply").status_code == 400


def test_a_live_team_with_no_flow_that_lacks_a_seat_reads_definition_changed(world, client, monkeypatch):
    """§4.9c, §4.5a (TD-399, built by TD-400): a live team that runs no flow is compared on its seats
    alone — the manager on call it has no record of (§6 rule 3, TD-410, built by TD-413) reads
    *definition changed* and **Apply** names the start."""
    tmp_path, fleet = world
    write_org(tmp_path, org_doc(tmp_path))
    fleet.sessions = [{**badged("ao-shiftlead-grind-1", "ao-grind", state="idle"), "name": "grind-1", "tail": []}]
    head = _head(client.get("/").text)
    lines = "orc-ao: starts"
    assert f'<span class="meta flowchanged" title="{lines}">definition changed</span>' in head
    assert 'data-confirm="Apply the definition to ao-grind? orc-ao: starts.">Apply</button>' in head
    assert "flow:" not in head and ">flow changed<" not in head


def test_a_live_member_whose_roles_profile_changed_reads_definition_changed_on_the_card(world, client):
    """§4.9c *Switching*, §4.5a *flow changed — Apply* (TD-619, built by TD-620): a live member whose
    record runs another profile than its role now names reads *definition changed* on the team card,
    the line in the mark's title and in Apply's confirm."""
    tmp_path, fleet = world
    doc = org_doc(tmp_path)
    doc.setdefault("roles", {})["grinder"] = {"profile": "paul"}
    write_org(tmp_path, doc)
    grind = {**badged("ao-shiftlead-grind-1", "ao-grind", state="idle"), "name": "grind-1", "tail": []}
    fleet.sessions = [{**grind, "profile": ""}]
    head = _head(client.get("/").text)
    assert ">definition changed</span>" in head
    assert "grind-1: profile default → paul (next restart)" in head
    assert "Apply the definition to ao-grind? orc-ao: starts; grind-1: profile default → paul (next restart)." in head
    # Apply's own title names the relaunch a profile difference takes (TD-651)
    assert "a member whose profile differs is relaunched with the definition's, taken at its next restart" in head
    fleet.sessions = [{**grind, "profile": "paul"}]
    assert "profile default" not in _head(client.get("/").text)


@pytest.mark.first_shape
def test_the_header_is_one_row_and_the_definition_is_on_its_i_panel(world, client):
    """§4.5a *team groups*, ***i*** mark, *team card: Flow pick* (TD-418, built by TD-428 slice 3): the
    header is one row — the flow chip, ✉ n folded or not, the session count once (on the fold), the
    counts by state for the fold alone — and no **Flow** pick, which moved to Settings (each team's
    card there is `#team-<team>`); Members…, Open file, *Flow on Settings →* and
    *not concluded:* are on the panel's **Definition** line, on a live and a stopped team alike."""
    tmp_path, fleet = world
    _flow_org(tmp_path, ["build-review", "build", "td"])

    def row_and_panel(team="ao-grind"):
        head = _head(client.get("/").text, team)
        at = head.index('class="note secinfo helppanel"')
        return head[:at], head[at:]

    for live in (False, True):
        fleet.sessions = [
            {**badged("ao-shiftlead-grind-1", "ao-grind", state="working" if live else "exited"), "name": "grind-1"}
            | {"tail": [], "unread": 3}
        ]
        row, panel = row_and_panel()
        assert ">flow: build-review</a>" in row and "data-flow-pick" not in row and "<select" not in row
        assert "✉ 3" in row and "foldmail" not in row  # every header, folded or not
        word = "live" if live else "ended"  # the fold's count alone, live and ended apart (TD-3042)
        assert "· 1 live" not in row and "· 1 ended" not in row and row.count(f" 1 {word}</button>") == 1
        assert "foldonly" in row and "unfoldonly" not in row  # the counts by state: the fold's
        assert "data-members" not in row and ">Members…<" not in row
        assert "Open file" not in row and "not concluded:" not in row
        defline = panel[panel.index('<div class="defline"><b>Definition</b>') :]
        assert 'data-members="ao-grind"' in defline  # an org-file team: Members… pressable
        assert '<a class="btn sm ghost" href="/settings#team-ao-grind"' in defline and "Flow on Settings →" in defline
        assert ("not concluded: grind-1 working" in panel) is live
    # the Settings page's team card is the chip's target, and the old route the header's pick posted to is gone
    settings = (Path(uiapp.__file__).parent / "templates" / "settings.html").read_text()
    assert '<form class="card pad setcard" id="team-{{ t.name }}" data-section="teams"' in settings
    assert client.post("/api/teams/ao-grind/flow", json={"flow": "build"}).status_code in (404, 405)
    js = (Path(uiapp.__file__).parent / "static" / "app.js").read_text()
    css = (Path(uiapp.__file__).parent / "static" / "app.css").read_text()
    assert "flowPick" not in js and "data-flow-pick" not in js and "foldmail" not in css and "unfoldonly" not in css
    assert "Apply on the team card to switch the running team" in js  # the Settings Save's toast


def test_the_settings_pages_flow_is_written_and_nothing_more_on_save(world, client):
    """§4.5a *Settings page: Teams* **flow**: a pick of the team's flows, written on Save and nothing
    more (TD-356; the card's Flow pick moved here, TD-418); a flow it cannot follow is refused in place, naming why."""
    from shiftlead.ui import settings_page as setmod

    tmp_path, fleet = world
    _flow_org(tmp_path, ["build-review", "td"])
    fleet.sessions = [{**badged("ao-shiftlead-grind-1", "ao-grind", state="idle"), "name": "grind-1", "tail": []}]
    rows = [{"name": "build-review", "current": True, "strip": "build → review → you", "cannot": ""}]
    rows.append({"name": "td", "current": False, "strip": "", "cannot": "td cannot be followed by ao-grind"})
    (card,) = setmod.team_cards(uiapp.org_here()[0].teams, {}, flows={"ao-grind": rows})
    assert card["flow"] == "build-review" and card["flow_strip"] == "build → review → you" and card["flows"] == rows
    no = client.post("/api/settings/teams", json={"team": "ao-grind", "flow": "td", "reserve": "5"})
    assert no.status_code == 400 and no.json()["detail"].startswith("flow not set — td cannot be followed")
    assert not [m for m, _ in fleet.calls if m == "set_settings"]  # refused before anything was written
    _flow_org(tmp_path, ["build-review", "build"])
    got = client.post("/api/settings/teams", json={"team": "ao-grind", "flow": "build"}).json()
    assert ("set_settings", {"teams": {"ao-grind": {"flow": "build"}}}) in fleet.calls
    assert not [m for m, _ in fleet.calls if m in ("relaunch", "create")]
    assert got["ok"] and got["pick"]["flow"] == "build" and got["pick"]["differences"]


def test_a_members_flow_mark_says_what_a_switch_did_or_left_on_it(monkeypatch):
    """§4.5a *flow changed — Apply*'s member marks (§4.9c *Switching*, TD-309): *sits out under
    <flow>* winding down or closed for it, *— close it yourself* on a person's session, *flow changed*
    on a node member Apply skipped, and the node's own words on an idle one relaunched."""
    from shiftlead.ui import cards

    monkeypatch.setattr(cards, "FLOWS", {"t": "build"})
    monkeypatch.setattr(cards, "FLOW_ACTS", {"p": "left", "n@devenv": "relaunch"})
    mark = lambda **s: (cards.flow_mark({"team": "t", **s}, here="kmaster") or {}).get("text")  # noqa: E731
    assert mark(id="d", sit_out={"at": "x"}) == "sits out under build"
    assert mark(id="d", state="closed", closed_for={"why": "sit_out"}) == "sits out under build"
    assert mark(id="p") == "sits out under build — close it yourself"
    assert mark(id="n@devenv", host="devenv", state="unreachable") == "flow changed"  # Apply skipped it
    assert mark(id="n@devenv", host="devenv", state="idle") is None  # Apply reaches it: nothing to keep
    monkeypatch.setitem(cards.FLOW_ACTS, "d", "start")
    assert mark(id="d", state="closed", closed_for={"why": "sit_out"}) is None  # the flow starts it again
    del cards.FLOW_ACTS["d"]
    # winding down is what it does, ahead of its doing line; the other marks only where none stands
    v = {"state": "working", "pending": {}, "doing": {"text": "pushing", "age": ""}, "ready_ok": False}
    v.update(out_of_work=None, restart_wanted=None, waiting=None, open_work=None, seat=None, brief_changed=None)
    sat = {"text": "sits out under build", "full": "x", "first": True}
    assert cards.card_slot({**v, "flow_mark": sat})["text"] == "sits out under build"
    assert cards.card_slot({**v, "flow_mark": {"text": "flow changed", "full": "x"}})["text"] == "pushing"
    assert mark(id="n2@devenv", host="devenv", relaunch={"at": "x"}, state="idle") == cards.NODE_RESTART
    assert mark(id="n2@devenv", host="devenv", relaunch={"at": "x"}, state="working") is None  # it is told
    assert mark(id="h", host="kmaster", relaunch={"at": "x"}, state="idle") is None  # the home's tick restarts it
    assert mark(id="h") is None


def test_a_member_closed_for_a_sit_out_keeps_its_card_saying_so(world, client):
    tmp_path, fleet = world
    _flow_org(tmp_path, ["build-review"])
    rec = {**badged("ao-shiftlead-designer", "ao-grind", state="closed"), "name": "designer", "tail": []}
    rec.update(closed_for={"why": "sit_out"}, closer={"by": "tick", "why": "sit_out"})
    fleet.sessions = [rec, {**badged("ao-shiftlead-grind-1", "ao-grind", state="idle"), "name": "grind-1", "tail": []}]
    html = client.get("/").text
    assert "sits out under build-review" in html and "its card stays until Forget · closed by the tick" in html
    # …and a person's session the flow sits out, live: on its compact line, since nothing winds it down
    _flow_org(tmp_path, ["build-review", "td"])
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"].update(techlead={"name": "tl-ao"}, flows=["build-review", "td"])
    doc["teams"]["ao-grind"]["members"].append({"role": "designer", "name": "des"})
    write_org(tmp_path, doc)
    me = {**badged("ao-shiftlead-des", "ao-grind", state="idle", unattended=False), "name": "des", "tail": []}
    fleet.sessions = [me, {**badged("ao-shiftlead-grind-1", "ao-grind", state="idle"), "name": "grind-1", "tail": []}]
    assert "interactive · sits out under build-review — close it yourself" in client.get("/").text


def test_a_stopped_teams_rename_reads_definition_changed_beside_start_and_on_the_cards(world, client):
    """§4.5a *flow changed — Apply*, *team groups* (§4.9 *A member renamed or removed*, TD-703, built by
    TD-706 slice 1): a stopped team whose definition renamed or dropped a member reads **definition
    changed — Apply** beside Start, the title saying a start by the tick brings back the old names, and
    each member's card its own line; nothing else is read on a team with nothing live."""
    from shiftlead.ui import cards

    tmp_path, fleet = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"] = [dict(doc["teams"]["ao-grind"]["members"][0], name="mill", count=1)]
    write_org(tmp_path, doc)
    old = {**badged("ao-shiftlead-grind-1", "ao-grind", state="closed"), "name": "grind-1", "tail": []}
    hunt = {**badged("ao-shiftlead-hunt", "ao-grind", state="closed"), "name": "hunt", "tail": []}
    fleet.sessions = [{**old, "role": "grinder", "created": "1"}, {**hunt, "role": "hunter", "created": "2"}]
    head = _head(client.get("/").text)
    title = "grind-1 → mill: renamed&#10;hunt: removed from the definition&#10;"
    title += "until Apply or Start, a start by the tick brings back the old names"
    assert f'<span class="meta flowchanged" title="{title}">definition changed</span>' in head
    at = head.index(">definition changed</span>")
    assert head.index('data-flow-apply="ao-grind"', at) < head.index('data-team-act="start"', at)  # beside Start
    assert "orc-ao: starts" not in head  # a seat the run lacks is a live team's difference alone
    assert cards.FLOW_ACTS == {"ao-shiftlead-grind-1": "rename", "ao-shiftlead-hunt": "removed"}
    assert cards.flow_mark({**old, "role": "grinder"})["text"] == "grind-1 → mill: renamed"
    assert cards.flow_mark(hunt)["text"] == "removed from the definition"
    # Start reads the same pairing, and its confirm says so first (TD-706 slice 3)
    moved = "It first applies the definition: grind-1 → mill: renamed; hunt: removed from the definition."
    assert f'data-confirm="Start ao-grind? {moved}" data-moved="{moved}">Start</button>' in head


def test_start_with_a_role_carries_the_persons_layer_additions_and_a_failed_listing_refuses(world, client, monkeypatch):
    """TD-1016 (design §4.8 *The person's own additions*): the form's preset brief carries the person's own
    `briefs/<role>.md` under *Your own rules*, read at the home and among what the brief was made from; a listing
    that fails refuses the press in its words, and nothing starts."""
    from shiftlead import layers

    tmp_path, fleet = world
    mine = tmp_path / "layer" / "shiftlead" / "briefs" / "hunter.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine: look at the flaky tests first\n")
    asked = []

    def person(role, repo, roots):
        asked.append((role, repo))
        return [{"path": str(mine), "ref": None, "root": str(tmp_path / "layer"), "head": "— from your layer —"}]

    monkeypatch.setattr(layers, "person", person)
    data = {"name": "h", "dir": str(tmp_path / "shiftlead"), "role": "hunter", "lane": "TD-9", "login": LOGIN}
    assert client.post("/new", data=data, follow_redirects=False).status_code == 303
    (made,) = fleet.creates()
    assert asked == [("hunter", str(tmp_path / "shiftlead"))]
    prompt = made["prompt"]
    assert prompt.index("## Your own rules") < prompt.index("mine: look at the flaky tests first")
    assert prompt.index("mine: look at the flaky tests first") < prompt.index("## This repo's rules")
    assert made["prompt_from"]["slots"]["{person}"]["layers"][0]["path"] == str(mine)

    def failed(role, repo, roots):
        raise layers.ListingError("agent-cadence's layer listing exited 2")

    # a directory inside the repo lists under the repo's root, as `ao new` does
    asked.clear()
    sub = tmp_path / "shiftlead" / "src"
    sub.mkdir(exist_ok=True)
    assert client.post("/new", data={**data, "name": "h1", "dir": str(sub)}, follow_redirects=False).status_code == 303
    assert asked == [("hunter", str(tmp_path / "shiftlead"))]

    # no agent-cadence to list the layers: *Your own rules* reads none, and the session starts
    def none_here(role, repo, roots):
        raise layers.NoSource(layers.NO_SOURCE)

    monkeypatch.setattr(layers, "person", none_here)
    fleet.calls.clear()
    assert client.post("/new", data={**data, "name": "h3"}, follow_redirects=False).status_code == 303
    (made,) = fleet.creates()
    assert made["prompt_from"]["slots"]["{person}"] == {"text": "none"}

    monkeypatch.setattr(layers, "person", failed)
    fleet.calls.clear()
    r = client.post("/new", data={**data, "name": "h2"}, follow_redirects=False)
    assert r.status_code == 400 and "agent-cadence's layer listing exited 2" in r.text
    assert fleet.creates() == []

    # TD-1995 (§4.8 *A listing that fails*): a typed prompt is the whole opening prompt, so it reads no layer and
    # starts while the listing fails, as `ao new --prompt` does; a prompt of spaces is no prompt, and is refused
    asked.clear()
    monkeypatch.setattr(layers, "person", lambda *a: (asked.append(a), failed(*a)))
    typed = {**data, "name": "h4", "prompt": "fix the flaky test in test_link.py"}
    assert client.post("/new", data=typed, follow_redirects=False).status_code == 303
    (made,) = fleet.creates()
    assert made["prompt"].endswith("fix the flaky test in test_link.py") and asked == []
    assert "prompt_from" not in made
    fleet.calls.clear()
    r = client.post("/new", data={**typed, "name": "h5", "prompt": "   "}, follow_redirects=False)
    assert r.status_code == 400 and "agent-cadence's layer listing exited 2" in r.text
    assert fleet.creates() == []
    # a role with neither a template nor a definition reads no layer, so it starts with no prompt typed
    assert client.post("/new", data={**data, "name": "h6", "role": "plain"}, follow_redirects=False).status_code == 303
    assert len(fleet.creates()) == 1


def _switched_show(**more):
    stages = [
        {"key": "build", "name": "Build", "does": "build", "model": "opus", "at_once": 2, "entries": [], "now": {}},
        {
            "key": "check",
            "name": "Check",
            "does": "review",
            "model": "fable",
            "at_once": None,
            "entries": [],
            "now": {},
        },
    ]
    logins = [
        {"login": "claude:a", "tool": "claude", "name": "a", "label": "Paul", "state": "signed_in", "account": "acct",
         "models": ["opus"], "why": None, "runs_nothing": False},
        {"login": "claude:b", "tool": "claude", "name": "b", "label": None, "state": "limited", "account": "acct",
         "models": ["haiku"], "why": "limited", "runs_nothing": True},
    ]  # fmt: skip
    return {
        "team": "solo",
        "switched": True,
        "version": "v1",
        "label": "Solo team",
        "repo": "shiftlead",
        "host": HOST,
        "head": {"word": "running", "sessions": 2, "by": None, "most": 3},
        "flow": {
            "name": "build",
            "read": True,
            "stages": stages,
            "lines": [{"head": "Every entry", "stops": ["build", "check"], "end": "merged", "back_to": None}],
            "no_such_stage": {"gone": 4},
        },
        "logins": logins,
        "cannot_run": None,
        "note": None,
        "unread": None,
        **more,
    }


def _switched_tools():
    login = {"name": "c", "label": None, "state": "signed_in"}
    metered = {"name": "a", "settings": {"billing": "metered"}}
    return {"tools": [{"adapter": "claude", "accounts": [], "logins": [metered, {"name": "b"}, login]}]}


def test_a_switched_teams_words_numbers_and_logins():
    got = setmod.switched_team(_switched_show(), _switched_tools())
    assert (got["title"], got["name_beside"], got["word"]) == ("Solo team", "solo", "Running · 2 of 3 sessions")
    assert [(s["key"], s["number"]) for s in got["stages"]] == [("build", 2), ("check", 1)]
    assert got["no_such_stage"] == {"gone": 4} and got["sum"] == 3 and got["held_back"] == []
    assert got["order"] == ["claude:a", "claude:b"] and [o["key"] for o in got["can_add"]] == ["claude:c"]
    assert got["logins"][0]["metered"] is True and got["logins"][1]["metered"] is False


def test_a_stopped_switched_team_says_who_stopped_it():
    for by, word in (("person", "Stopped by you"), ("until", "Stopped at its stop time"), (None, "Stopped")):
        head = {"word": "stopped", "sessions": 0, "by": by, "most": None}
        assert setmod.switched_team(_switched_show(head=head), {})["word"] == word
    head = {"word": "stopped", "sessions": 2, "by": "person", "finishing": 2, "most": None}
    assert setmod.switched_team(_switched_show(head=head), {})["word"] == "Stopped by you · 2 finishing"


def test_a_team_only_the_settings_hold_gets_a_tab_in_the_repo_order():
    defs = {"zed": SimpleNamespace(repo="ao-api")}
    assert setmod.team_tabs(defs, {"solo": "shiftlead", "alpha": "ao-api"}) == ["alpha", "zed", "solo"]


def test_the_switched_team_page_draws_from_team_show_and_a_press_is_team_set(world, client, monkeypatch):
    _tmp_path, fleet = world
    plain = fleet.handle

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead"}}
        if method == "team_show":
            return _switched_show()
        if method == "tools":
            return _switched_tools()
        if method == "team_set":
            fleet.calls.append((method, params))
            return {"team": params["team"], "change": "set", "version": "v2"}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    page = client.get("/teams/solo").text
    assert "Solo team" in page and "Running · 2 of 3 sessions" in page and "team.js" in page
    assert "spends money" in page and "Passed over: limited" in page and "no such stage" in page
    assert "build names none of its models, so nothing runs on it yet" in page
    assert 'href="/teams/solo"' in client.get("/teams/ao-grind").text
    r = client.post("/api/teams/solo/set", json={"at_once": {"gone": None}, "version": "v1", "ignored": 1})
    assert r.status_code == 200
    sent = next(p for m, p in fleet.calls if m == "team_set")
    assert sent == {"team": "solo", "at_once": {"gone": None}, "version": "v1"}


def test_a_second_switched_team_undeclared_in_its_ledger_draws_start_disabled(world, client, monkeypatch):
    """§4.9d *New team* (TD-2670): a repo's second switched team its ledger's `Fields:` line does not declare is marked
    undeclared, and its Start is drawn disabled beside the mark (the home refuses the press too); declared, not."""
    _tmp_path, fleet = world
    plain = fleet.handle
    declared = ["solo"]

    def handle(method, params):
        if method == "settings":
            teams = {"solo": "shiftlead", "duo": "shiftlead"}
            return {"teams": {}, "labels": {}, "switched_teams": teams, "cut_over": "2026-11-29"}
        if method == "team_show":
            return _switched_show(team=params["team"], head={"word": "stopped", "by": "person"})
        if method == "tools":
            return _switched_tools()
        if method == "repos":
            return {"/x/shiftlead": {"name": "shiftlead", "ledger": {"declared_teams": list(declared)}}}
        if method in ("flows", "team_switch_preview"):
            return {"flows": []}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    page = client.get("/teams/duo").text
    head = page.split('id="teamhead"')[1].split("</div>")[0]
    assert 'data-team-act="start"' not in head and "disabled" in head and ">Start</button>" in head
    assert "so its Start is refused" in page
    assert "<code>Team = solo | duo</code>" in page, "the switched teams alone, as Start's refusal counts them"
    note = page.split('id="teamundeclared">')[1].split("</div>")[0]
    assert note.startswith("<span>Undeclared") and note.endswith("</code></span>"), (
        "TD-3181: the note's sentence is one child of its flex box, so it reads in order rather than as columns"
    )
    declared.append("duo")
    page = client.get("/teams/duo").text
    head = page.split('id="teamhead"')[1].split("</div>")[0]
    assert 'data-team-act="start" data-team="duo"' in head and 'id="teamundeclared"' not in page


def test_a_running_team_a_newer_home_holds_says_so_under_its_head(world, client, monkeypatch):
    """§4.4c (TD-3956): a started team draws no **Start**, and the words `team_show` sends stand under its head."""
    _tmp_path, fleet = world
    plain = fleet.handle
    words = "alpha runs a newer ShiftLead on shiftlead: promote this one"

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"duo": "shiftlead"}, "cut_over": "2026-11-29"}
        if method == "team_show":
            return _switched_show(team=params["team"], head={"word": "running"}, start_refused=words)
        if method == "tools":
            return _switched_tools()
        if method in ("flows", "team_switch_preview"):
            return {"flows": []}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    page = client.get("/teams/duo").text
    assert f'<div class="note warn">{words}</div>' in page
    assert ">Start</button>" not in page.split('id="teamhead"')[1].split("</div>")[0]


def test_beside_the_path_draws_each_audits_next_clock(world, client, monkeypatch):
    """§4.9d *The page*: the flow's audits each with its clock and when it next comes round (TD-2053)."""
    _tmp_path, fleet = world
    plain = fleet.handle
    audits = [
        {"name": "Docs audit", "model": "opus", "every": "10 merged-pull-requests", "next": "4 to go", "now": {}},
        {"name": "Test audit", "model": "opus", "every": "6 hours", "next": None, "now": {}},
    ]

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead"}}
        if method == "team_show":
            return _switched_show(audits=audits)
        if method == "tools":
            return _switched_tools()
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    page = client.get("/teams/solo").text
    # a row each in the route map's card (§4.5 screen 16): name | clock and next | model on login
    assert '<span class="note">every 10 merged-pull-requests · <span class="auditnext">4 to go</span></span>' in page
    assert '<span class="note">every 6 hours</span>' in page
    assert page.count('class="auditnext"') == 1  # none read: no next clock drawn


def test_the_flow_pick_disables_a_flow_the_team_cannot_run_and_keeps_one_no_longer_offered():
    """§4.5a *Team page: the flow it runs* (TD-2062): every flow the team could be given, the one it runs selected."""
    fable = "cannot run here: no login offers fable"
    pick = {"choices": [{"name": "build", "current": True}, {"name": "pricey", "cannot_run": fable}]}
    got = setmod.flow_pick(pick, "build")
    assert (
        got["choices"]
        == [
            {"name": "build", "current": True, "cannot_run": None},
            {"name": "pricey", "current": False, "cannot_run": fable},
        ]
        and got["choices_unread"] is None
    )
    gone = setmod.flow_pick({"choices": [{"name": "lean"}]}, "build")["choices"][0]
    assert gone["name"] == "build" and gone["current"] and "no flow of that name" in gone["cannot_run"]
    none = setmod.flow_pick({"choices": [{"name": "lean"}]}, None)["choices"][0]
    assert none == {"name": "", "current": True, "cannot_run": "it runs no flow yet"}, "never the first flow, selected"
    unread = setmod.flow_pick(SimpleNamespace(detail="origin away"), "build")
    assert unread == {"choices": [], "choices_unread": "origin away"}


def test_the_switched_team_page_draws_the_flow_pick_and_sends_the_preview_and_switch_now(world, client, monkeypatch):
    """§4.5a *Team page: the flow it runs*, *the switch preview* (TD-2062): the pick from `team_switch_preview` with no
    flow; a pick reads the preview with its flow; **Switch now** is `team_switch {team, flow, version}` alone."""
    _tmp_path, fleet = world
    plain = fleet.handle
    fable = "cannot run here: no login offers fable"
    picks = [{"name": "build", "current": True}, {"name": "lean"}, {"name": "pricey", "cannot_run": fable}]

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead"}}
        if method == "team_show":
            return _switched_show()
        if method == "tools":
            return _switched_tools()
        if method in ("team_switch_preview", "team_switch"):
            fleet.calls.append((method, params))
            if method == "team_switch":
                return {"team": "solo", "change": "solo switched to lean", "version": "v2"}
            return {"team": "solo", "choices": picks, "records": [], "none_ended": True, "drops": [], "refused": None}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    page = client.get("/teams/solo").text
    assert 'id="teamflow"' in page and 'id="teamswitch"' in page
    assert '<option value="build" selected>build</option>' in page
    assert '<option value="lean">lean</option>' in page
    assert f'value="pricey" disabled title="{fable}">pricey · {fable}</option>' in page
    assert client.get("/api/teams/solo/switch-preview", params={"flow": "lean"}).json()["none_ended"] is True
    r = client.post("/api/teams/solo/switch", json={"flow": "lean", "version": "v1", "ignored": 1})
    assert r.status_code == 200 and r.json()["change"] == "solo switched to lean"
    sent = [(m, p) for m, p in fleet.calls if m.startswith("team_switch")]
    assert sent == [
        ("team_switch_preview", {"team": "solo"}),
        ("team_switch_preview", {"team": "solo", "flow": "lean"}),
        ("team_switch", {"team": "solo", "flow": "lean", "version": "v1"}),
    ]


def test_a_switched_teams_page_draws_its_running_rows_and_saves_them(world, client, monkeypatch):
    """§4.9d *When it runs* (TD-2091): no *When work appears*, no reader's-queue line, no *after the switch-over*
    in the band; each row saves through `set_settings`, for a team held only in `settings.yml`."""
    _tmp_path, fleet = world
    plain = fleet.handle

    def handle(method, params):
        if method == "settings":
            teams = {"solo": {"reserve": 5, "balance": {"prs": 4, "review": True}}}
            return {"teams": teams, "labels": {}, "switched_teams": {"solo": "shiftlead"}}
        if method == "team_show":
            return _switched_show()
        if method == "tools":
            return _switched_tools()
        if method == "set_settings":
            fleet.calls.append((method, params))
            return {"teams": {}}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    page = client.get("/teams/solo").text
    band = page.split('<div class="h2">When it runs</div>')[1].split('id="teamdelete"')[0]
    for row in ("Stops", "Reserve priority", "Holds new work"):
        assert row in band
    assert "When work appears" not in band and "after the switch-over" not in band
    assert "queue past its bound" not in band and "reader's queue" not in band and "no live member" not in band
    assert client.post("/api/settings/teams", json={"team": "solo", "reserve": 7}).status_code == 200
    assert next(p for m, p in fleet.calls if m == "set_settings") == {"teams": {"solo": {"reserve": 7}}}
    assert client.post("/api/settings/teams", json={"team": "solo", "on_work": "ask"}).status_code == 400
    assert client.post("/api/settings/teams", json={"team": "nobody", "reserve": 7}).status_code == 400


def _sw(*rows, **more):
    return {"logins": [{"login": k, "shown": k[2:], "metered": m, "windows": w} for k, m, w in rows], **more}


def test_a_standing_schedule_can_always_be_turned_off():
    """§4.9d *When it runs* (TD-2091): an empty list, an all-metered list and a node team start nothing, and the rule
    that stands on each can still be cleared; with no rule, none of them offers the switch."""
    rule, m = {"start": "reset", "window": "week"}, ("c:m", True, [])
    for sw in (_sw(), _sw(m), _sw(("c:a", False, ["week"]), on_node=True)):
        assert (setmod.switched_schedule(rule, sw)["on"], setmod.switched_schedule(rule, sw)["can"]) == (True, True)
        assert setmod.switched_schedule(None, sw)["can"] is False


def test_the_starts_row_of_a_switched_team():
    """§4.9d *When it runs* (TD-2091): the rule's login, the first by default, and what the row says when it moved."""
    a, b, m = ("c:a", False, ["week"]), ("c:b", False, ["week", "5h"]), ("c:m", True, [])
    off = setmod.switched_schedule(None, _sw(m, a, b))
    assert (off["on"], off["can"], off["profile"], off["window"], off["was"]) == (False, True, "c:a", "week", "null")
    assert [o["disabled"] for o in off["options"]] == [True, False, False]
    rule = {"start": "reset", "login": "c:b", "window": "5h"}
    on = setmod.switched_schedule(rule, _sw(a, b))
    assert on["profile"] == "c:b" and json.loads(on["was"]) == rule and on["starts"] == "at the reset of b's 5h"
    assert setmod.switched_schedule(rule, _sw(a))["starts"] == "the schedule now reads a"
    assert "starts nothing" in setmod.switched_schedule(rule, _sw())["starts"]
    assert "is metered" in setmod.switched_schedule(rule, _sw(m, a))["starts"]
    assert setmod.switched_schedule(None, _sw(("c:n", False, [])))["window"] == "week", "no reading: it saves"
    node = setmod.switched_schedule(None, _sw(a, on_node=True))
    assert node["can"] is False and node["starts"] == "not for a team on a node"


def test_a_switched_teams_page_draws_starts_and_saves_a_login(world, client, monkeypatch):
    _tmp_path, fleet = world
    plain = fleet.handle
    rule = {"start": "reset", "login": "claude:b", "window": "week"}

    def handle(method, params):
        if method == "settings":
            return {"teams": {"solo": {"schedule": rule}}, "labels": {}, "switched_teams": {"solo": "shiftlead"}}
        if method == "team_show":
            return _switched_show()
        if method == "tools":
            return _switched_tools()
        if method == "set_settings":
            fleet.calls.append((method, params))
            return {"teams": {}}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    band = client.get("/teams/solo").text.split('<div class="h2">When it runs</div>')[1]
    assert "Starts" in band and 'data-who="login"' in band and "at the reset of b&#39;s week" in band
    assert client.post("/api/settings/teams", json={"team": "solo", "schedule": rule}).status_code == 200
    assert next(p for m, p in fleet.calls if m == "set_settings") == {"teams": {"solo": {"schedule": rule}}}


def test_a_switched_teams_balance_reads_its_own_repo_with_no_live_session():
    """§6 *Balance*, after the cut-over: the numbers are the `repo` key's, and the reader's-queue line is gone."""
    prs = {"open": [{"created": "2026-01-01T00:00:00Z"}, {"created": "2026-01-02T00:00:00Z"}]}
    readings = {"/r/mine": {"name": "mine", "prs": prs}, "/r/other": {"name": "other", "prs": {"open": [{}] * 9}}}
    got = setmod.balance_card("solo", {"prs": 1, "review": True}, [], readings, root="/r/mine")
    assert got["now"][0] == "open PRs: 2 (line 1) — over" and len(got["now"]) == 2
    assert not got["review"] and "review" not in got["was"]
    assert setmod.balance_card("solo", {"prs": 1}, [], readings, root="")["now"][0].startswith("open PRs: could not")
    assert len(setmod.balance_card("solo", {"prs": 1}, [], readings)["now"]) == 3  # a first-shape team keeps its three


def test_a_switched_team_that_cannot_run_has_a_dot_on_its_tab(world, client, monkeypatch):
    """§4.9d *The page*: the dot is on the tab of the team that cannot run, read the cheap way, on any team's page."""
    _tmp_path, fleet = world
    plain = fleet.handle
    why = "solo cannot run build: no login in its list offers fable"
    asked = []

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead", "duo": "shiftlead"}}
        if method == "team_show":
            asked.append(params)
            return _switched_show(cannot_run=why if params["team"] == "solo" else None)
        if method == "tools":
            return _switched_tools()
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    page = client.get("/teams/duo").text
    tabs = page.split('class="row wrap teamtabs"')[1].split("</div>")[0]
    assert tabs.count('class="teamdot"') == 1 and f'title="{why}"' in tabs
    assert tabs.index("teamdot") > tabs.index('href="/teams/solo"') and tabs.index("teamdot") < tabs.index(">solo<") + 1
    assert {"team": "solo", "entries": False} in [{k: p.get(k) for k in ("team", "entries")} for p in asked]


def test_a_team_held_only_in_settings_is_not_called_missing_while_the_agent_is_away(world, client, monkeypatch):
    _tmp_path, fleet = world
    plain = fleet.handle

    def handle(method, params):
        if method in ("settings", "host"):
            raise uiapp.AgentUnavailable("the host agent is restarting")
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    r = client.get("/teams/solo")
    assert r.status_code == 200, r.text[:200]
    assert "host agent unreachable" in r.text and "settings could not be read" in r.text
    assert "after the switch-over</div>" not in r.text.split("settings could not be read")[1]


def test_the_route_map_draws_a_filled_pill_a_dashed_pill_and_a_stage_gone():
    now = datetime.now(UTC)
    held = {
        "id": "TD-1",
        "holder": "w",
        "waits": None,
        "since": (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    asked = {"id": "TD-2", "waits": "person", "asked_at": (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    show = _switched_show()
    show["flow"]["stages"][0].update(entries=[held], now={"state": "usable", "login": "claude:a"})
    show["flow"]["stages"][1].update(entries=[asked], now={"state": "none"})
    show["flow"]["gone"] = [{"id": "TD-3", "waits": "person", "stage": "old"}]
    got = setmod.switched_team(show, _switched_tools())
    build, check = got["lines"][0]["stops"]
    assert build["on_login"] == "opus on Paul" and check["on_login"] == "fable · no login offers it"
    assert [(p["id"], p["dashed"], p["word"]) for p in build["pills"]] == [("TD-1", False, "2h 0m")]
    assert [(p["id"], p["dashed"], p["word"]) for p in check["pills"]] == [("TD-2", True, "asked 3h 0m ago")]
    assert build["pills"][0]["href"] == "/card/shiftlead%23TD-1" and got["lines"][0]["end"] == "merged"
    assert [(p["id"], p["word"]) for p in got["gone"]] == [("TD-3", "waits on you")]


# -- New team and Delete (design §4.9d, TD-2063) -----------------------------------------------------------------------


def test_the_second_team_line_keeps_the_declared_names_first():
    assert setmod.declared_line(["a", "db"], ["db"]) == "Team = db | a"
    teams = {"r": ["a", "b"], "solo": ["c"]}
    read = {"/x/r": {"name": "r", "ledger": {"declared_teams": ["a"]}}, "/x/solo": {"name": "solo", "ledger": {}}}
    assert setmod.undeclared("b", "r", teams, read) == "Team = a | b"
    assert setmod.undeclared("a", "r", teams, read) is None, "a declared team is not marked"
    assert setmod.undeclared("c", "solo", teams, read) is None, "a repo's only team needs no declaration"
    assert setmod.undeclared("b", "r", teams, {}) is None, "a ledger not read marks nothing"


def test_the_new_team_form_carries_what_the_ledger_declares():
    """§4.9d: a deleted name stays declared, so the form's line must not drop it."""
    org = SimpleNamespace(checkouts={})
    read = {"/x/r": {"name": "r", "ledger": {"declared_teams": ["solo", "old"]}}, "/x/s": {"name": "s", "ledger": {}}}
    got = setmod.new_team_form(org, {"r": ["solo"]}, ["r", "s"], ["build"], "home", read)
    assert got["declared"] == {"r": ["solo", "old"], "s": []}
    script = (Path(setmod.__file__).parent / "static" / "team.js").read_text()
    assert "declared[repo]" in script and script.index("declared[repo]") < script.index("teams[repo] || []), form")


def test_new_team_is_disabled_before_the_cut_over_and_a_form_after(world, client, monkeypatch):
    _tmp_path, fleet = world
    plain = fleet.handle
    marker = {"cut_over": None}

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead"}, **marker}
        if method == "team_show":
            return _switched_show()
        if method == "tools":
            return _switched_tools()
        if method == "flows":
            return {"flows": [{"name": "quick"}, {"name": "build"}]}
        if method in ("team_new", "team_delete"):
            fleet.calls.append((method, params))
            return {"team": params.get("team") or params.get("name")}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    page = client.get("/teams/solo").text
    assert 'disabled title="after the switch-over">+ New team' in page and 'id="teamnew"' not in page
    assert 'id="teamdelete"' in page and 'disabled title="after the switch-over">Delete solo' in page
    marker["cut_over"] = "2026-12-01"
    page = client.get("/teams/solo").text
    assert 'id="teamnewopen"' in page and 'id="teamnew"' in page
    assert page.index('value="build"') < page.index('value="quick"'), "the built-in build is the form's first flow"
    assert (
        client.post("/api/teams/new", json={"name": "db", "repo": "shiftlead", "flow": "build", "x": 1}).status_code
        == 200
    )
    assert next(p for m, p in fleet.calls if m == "team_new") == {"name": "db", "repo": "shiftlead", "flow": "build"}
    assert client.post("/api/teams/solo/delete", json={"version": "v1"}).status_code == 200
    assert next(p for m, p in fleet.calls if m == "team_delete") == {"team": "solo", "version": "v1"}


def test_a_start_is_refused_where_a_team_made_on_its_page_makes_the_repo_two_teams(tmp_path, monkeypatch):
    """§4.9d *New team*: the second team is in `settings.yml` and in no definition, and both must be declared."""
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(teamrun.teams, "entry_teams", lambda *_a, **_k: [{"team": "a"}])
    plan = SimpleNamespace(launches=[SimpleNamespace(dir=root)], host="h", team="a")
    made = {"a": "repo", "b": "repo"}

    def call(method):
        if method == "repos":
            return {str(root): {"name": "repo", "ledger": {"declared_teams": ["b"]}}}
        return {"switched_teams": made}

    assert "add `Team = b | a`" in teamrun.undeclared(call, None, plan, "h")
    made.pop("b")
    assert teamrun.undeclared(call, None, plan, "h") is None, "one team needs no declaration"


def test_a_switched_teams_head_presses_start_and_wind_down_after_the_cut_over(world, client, monkeypatch):
    """§4.9d *Start and Wind down*, §4.5a *Team page: the head* (TD-2065): a team only settings.yml holds draws Start
    while it is not started and Wind down while it is, once the cut-over's marker stands; each press sets or clears its
    started mark (`team_mark`) and runs no first-shape start or stop. Before the marker the head keeps its link."""
    _tmp_path, fleet = world
    plain = fleet.handle
    marker = {"cut_over": None}
    head = {"word": "running", "sessions": 2, "by": None, "most": 3}

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead"}, **marker}
        if method == "team_show":
            return _switched_show(head=head)
        if method == "tools":
            return _switched_tools()
        if method == "flows":
            return {"flows": [{"name": "build"}]}
        if method == "team_mark":
            fleet.calls.append((method, params))
            return {"team": params["team"], "started": params["started"], "change": "solo wound down"}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)

    def head_of():
        return client.get("/teams/solo").text.split('id="teamhead"')[1].split("</div>")[0]

    assert "Start or wind down on Sessions" in head_of() and "data-team-act" not in head_of()
    marker["cut_over"] = "2026-12-01"
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    got = head_of()
    assert 'data-team-act="stop" data-team="solo"' in got and 'data-team-act="start"' not in got
    assert "Start or wind down on Sessions" not in got
    assert 'data-tip="wind-down-mark"' in got  # titled as the Sessions card's (TD-2717)
    head.update(word="stopped", by="person", finishing=1)
    got = head_of()
    assert 'data-team-act="start" data-team="solo"' in got and 'data-team-act="stop' not in got
    assert 'data-tip="start-mark"' in got
    said = client.post("/api/teams/solo/stop", json={})
    assert said.status_code == 200 and said.json()["text"] == "solo wound down"
    assert client.post("/api/teams/solo/start", json={}).status_code == 200
    assert [p for m, p in fleet.calls if m == "team_mark"] == [
        {"team": "solo", "started": False},
        {"team": "solo", "started": True},
    ]
    now = client.post("/api/teams/solo/stop", json={"now": True})
    assert now.status_code == 409 and now.json()["detail"] == teamrun.NO_STOP_NOW
    assert client.get("/api/teams/solo/lanes").json() == {"line": "", "empty": False, "roles": {}}


def test_a_start_and_a_delete_sent_as_operations_are_passed_on_and_answered_running(world, client, monkeypatch):
    """§4.4 *A press is an operation* (TD-4309): the page's `op` and `wait` go to `team_mark` and `team_delete`, and a
    home that answers *running* is answered to the page as that."""
    _tmp_path, fleet = world
    plain = fleet.handle
    running = {"op": "op-1", "state": "running", "started": "2026-12-28T00:00:00Z"}

    def handle(method, params):
        if method in ("team_mark", "team_delete"):
            fleet.calls.append((method, params))
            return dict(running)
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    press = {"op": "op-1", "wait": 0.15}
    got = client.post("/api/teams/solo/start", json=press)
    assert got.status_code == 200 and got.json() == running
    got = client.post("/api/teams/solo/delete", json={"version": "v1", **press})
    assert got.status_code == 200 and got.json() == running
    assert [(m, p["op"], p["wait"]) for m, p in fleet.calls if m.startswith("team_")] == [
        ("team_mark", "op-1", 0.15),
        ("team_delete", "op-1", 0.15),
    ]


def test_the_page_says_a_repo_that_sets_no_precheck_on_its_flow_band(world, client, monkeypatch):
    """§4.9d *A team whose repo sets no precheck says so* (TD-2421): the words and the cure, drawn as a warning."""
    _tmp_path, fleet = world
    plain = fleet.handle
    why = "shiftlead sets no precheck, so its pull requests cannot finish"
    why += ": set precheck in shiftlead's docs/cadence.toml"

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead"}}
        if method == "team_show":
            return _switched_show(no_precheck=why)
        if method == "tools":
            return _switched_tools()
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    page = client.get("/teams/solo").text
    band = page.split('<div class="note warn" id="teamnoprecheck">')[1].split("</div>")[0]
    assert band.replace("&#39;", "'") == why
    monkeypatch.setattr(fleet, "handle", lambda m, p: _switched_show() if m == "team_show" else handle(m, p))
    assert 'id="teamnoprecheck"' not in client.get("/teams/solo").text


ORG_PAST_CUT = {
    "projects": {
        "guardians": {"title": "Guardians", "repos": {"guardians": {"devenv": "/workspaces/guardians"}}},
        "ao": {"repos": {"shiftlead": {HOST: "/home/k/shiftlead", "devenv": "/w/shiftlead"}}},
    },
    "roles": {"grinder": {"context": {"bound": "300k"}, "profile": "grind"}, "auditor": {}},
    "place": {"sam-grind": "devenv"},
    "director": {"model": "opus", "logins": ["claude-code:paul", "claude-code:work"], "profile": "grind",
                 "brief": "docs/briefs/director.md"},
}  # fmt: skip


def test_org_cards_draw_every_key_the_file_holds_past_the_cut_over(tmp_path):
    """TD-3215 (§4.5 screen 8 *Org*, screen 16 *What moves*): past the cut-over Org draws the projects with their
    titles and checkouts, the `roles:` overlay, `place:` and the director's every key; a key not set draws no row."""
    from shiftlead import org as orgmod

    f = tmp_path / "org.yml"
    f.write_text(yaml.safe_dump(ORG_PAST_CUT, sort_keys=False))
    cards = {c["name"]: c for c in setmod.org_cards(orgmod.load(f), cut_over=True)}
    assert list(cards) == ["Guardians", "ao", "roles", "place", "director"]
    rows = {n: {r["key"]: r["value"] for r in c["rows"]} for n, c in cards.items()}
    assert cards["Guardians"]["tag"] == "project guardians" and cards["ao"]["tag"] == "project"
    assert rows["Guardians"] == {"guardians": "devenv: /workspaces/guardians"}
    assert rows["ao"] == {"shiftlead": f"{HOST}: /home/k/shiftlead; devenv: /w/shiftlead"}
    assert rows["roles"] == {"grinder": "context.bound 300k · profile grind", "auditor": "nothing set"}
    assert rows["place"] == {"sam-grind": "devenv"}
    assert rows["director"] == {
        "model": "opus", "logins": "claude-code:paul → claude-code:work", "profile": "grind",
        "brief": "docs/briefs/director.md",
    }  # fmt: skip
    f.write_text(yaml.safe_dump({"director": {}}))
    (only,) = setmod.org_cards(orgmod.load(f), cut_over=True)
    assert only["name"] == "director" and only["rows"] == [] and only["empty"] == "on the defaults"
    f.write_text(yaml.safe_dump({"director": {"model": "sonnet"}}))
    (only,) = setmod.org_cards(orgmod.load(f), cut_over=True)
    assert [r["key"] for r in only["rows"]] == ["model"]  # a key the file does not set draws no row


def test_a_role_overlays_list_is_joined_and_an_empty_one_reads_none(tmp_path):
    """TD-3292: a `roles:` overlay's list draws as its items joined by a comma, and *none* where the file empties it."""
    from shiftlead import org as orgmod

    f = tmp_path / "org.yml"
    f.write_text(yaml.safe_dump({"roles": {"grinder": {"lane": ["TD-1", "TD-2"], "grants": []}}}, sort_keys=False))
    (roles,) = setmod.org_cards(orgmod.load(f), cut_over=True)
    assert [(r["key"], r["value"]) for r in roles["rows"]] == [("grinder", "lane TD-1, TD-2 · grants none")]


def test_an_org_teams_card_lists_its_seats_with_their_triggers(tmp_path):
    """TD-3292: before the cut-over a team's card has a *seats* row, each seat by name with its trigger, and no such
    row for a team without seats."""
    from shiftlead import org as orgmod

    doc = {"projects": ORG_PAST_CUT["projects"]}
    doc["teams"] = {
        "seated": {
            "repo": "shiftlead",
            "seats": [
                {"name": "docs-audit", "role": "auditor", "trigger": {"prs": 10}},
                {"role": "auditor", "trigger": {"every": "6h"}},
            ],
        },
        "bare": {"repo": "guardians"},
    }
    f = tmp_path / "org.yml"
    f.write_text(yaml.safe_dump(doc, sort_keys=False))
    cards = {c["name"]: {r["key"]: r["value"] for r in c["rows"]} for c in setmod.org_cards(orgmod.load(f))}
    assert cards["seated"]["seats"] == "docs-audit (prs), seated-auditor (every)"
    assert "seats" not in cards["bare"]


def test_the_org_section_draws_teams_before_the_cut_over_and_what_the_file_holds_after(world, client, monkeypatch):
    """TD-3215: the Settings page's Org section, before the cut-over a card per team as before beside the projects,
    after it no team card and an info text that names no Members dialog; the Prices head says what the weights price."""
    tmp_path, fleet = world
    plain = fleet.handle
    marker = {"cut_over": None}

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, **marker}
        try:
            return plain(method, params)
        except AssertionError:  # the page's other reads (gate, tools, …), none of them this test's
            return {}

    monkeypatch.setattr(fleet, "handle", handle)
    doc = dict(ORG_PAST_CUT)
    doc["teams"] = {"ao-grind": {"repo": "shiftlead", "manager": {"role": "manager"}, "members": [{"role": "grinder"}]}}
    doc["place"] = {}
    write_org(tmp_path, doc)

    def org_section(page):
        return page[page.index('id="sec-org"') : page.index('id="sec-settingsfile"')]

    page = client.get("/settings").text
    sec = org_section(page)
    assert '>ao-grind</span><span class="note">team</span>' in sec and "Guardians" in sec
    assert "Members dialog" in sec
    prices = page[page.index('id="sec-prices"') : page.index('id="sec-prices"') + 900]
    assert "no cost of its own and no login price" in prices and "Tools page" in prices
    marker["cut_over"] = "2026-12-01"
    sec = org_section(client.get("/settings").text)
    assert "ao-grind" not in sec and "Members dialog" not in sec
    for words in ("Guardians", "project guardians", "context.bound 300k", "claude-code:paul → claude-code:work"):
        assert words in sec, words
