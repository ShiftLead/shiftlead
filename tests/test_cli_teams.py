"""`ao team start|stop|status|list`, `ao new`'s project badge and the role `profile` precedence (design
§4.9, TD-040 step c), with the RPC mocked as `test_cli_roles.py` does — no tmux, no real session.
What the agent does with `create` is tested against the agent elsewhere."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from shiftlead import cli, teamrun, teams
from shiftlead import org as orgmod

pytestmark = pytest.mark.unit

HOST = "kmaster"


def org_doc(root: Path, *, two_repos: bool = False) -> dict:
    repos = {"shiftlead": {HOST: str(root / "shiftlead")}}
    if two_repos:
        repos["ao-api"] = {HOST: str(root / "ao-api"), "devenv": "/workspaces/api"}
    return {
        "projects": {"ao": {"repos": repos}},
        "teams": {
            "ao-grind": {
                "repo": "shiftlead",
                "manager": {"role": "manager", "name": "orc-ao"},
                "members": [
                    {"role": "grinder", "count": 2, "name": "grind", "lane": "free-pick"},
                    {"role": "hunter", "name": "hunt", "lane": "ui"},
                ],
            }
        },
        "roles": {"grinder": {"profile": "org-grind"}},
    }


@pytest.fixture
def world(tmp_path, monkeypatch):  # noqa: C901 — TD-3730
    """A temp SHIFTLEAD_HOME with `org.yml`, `profiles.yml` and two checkouts, plus a mocked RPC."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    # both checkouts registered: `ao team` reads every registered checkout's `teams:` (§4.9, TD-229)
    registry = home / "repos.txt"
    registry.write_text("".join(f"{tmp_path / r}\n" for r in ("shiftlead", "ao-api")))
    monkeypatch.setattr(
        cli.hosts,
        "local_host",
        lambda: cli.hosts.Host(name=HOST, vscode_host=HOST, local=True, repos_registry=registry),
    )
    for repo in ("shiftlead", "ao-api"):
        (tmp_path / repo / ".git").mkdir(parents=True)
    (home / "profiles.yml").write_text(
        yaml.safe_dump(
            {
                "default": "paul",
                "profiles": {p: {"account": p} for p in ("paul", "org-grind", "repo-grind", "member-grind")},
            }
        )
    )
    (home / "org.yml").write_text(yaml.safe_dump(org_doc(tmp_path)))

    state: dict = {"sessions": [], "calls": [], "verdicts": {}}

    def fake_call(method, **params):  # noqa: C901 — TD-3730
        state["calls"].append((method, params))
        if method == "list":
            return state["sessions"]
        if method == "last_login":  # `ao new` with no login named takes the last used (§4.9e)
            return {"claude-code": "claude-code:test"}
        if method == "host":  # the build line `ao team start` ends with (design §4.7, TD-132 slice 5)
            if "host" not in state:
                raise cli.AgentError("unknown method: host")  # a stub agent that answers no `host`
            return state["host"]
        if method == "repos":  # the home's repo readings, with the balance marks (§6 *Balance*)
            return state.get("repos", {})
        if method == "sweep_switch":  # the Settings sweep switch a start reads (§4.9b *The switch*, TD-1091)
            if isinstance(state.get("sweep"), Exception):
                raise state["sweep"]
            return state.get("sweep") or {"on": False, "every": "7d", "off": []}
        if method == "set_settings":  # `ao team flow` (§4.9c): written as the home writes `settings.yml`
            for n, f in params["teams"].items():
                state.setdefault("teams", {}).setdefault(n, {}).update(f)
            (tmp_path / "home" / "settings.yml").write_text(yaml.safe_dump({"teams": state["teams"]}))
            return {"teams": state["teams"]}
        if method == "settings":  # the running-settings verbs ask which teams are switched first (§4.7, TD-2462)
            teams_now = state.get("teams", {})
            held = {n: t["repo"] for n, t in teams_now.items() if isinstance(t, dict) and t.get("repo")}
            return {"teams": teams_now, "switched_teams": held}
        if method == "name_check":
            return state["verdicts"].get(params["name"], {"name": params["name"], "verdict": "free"})
        if method == "host_dir":
            if isinstance(state.get("elsewhere"), Exception):
                raise state["elsewhere"]
            return {"host": params["host"], "dir": params["dir"], "exists": params["dir"] in state.get("elsewhere", ())}
        if method == "host_files":
            files = state.get("files")
            if isinstance(files, Exception):
                raise files
            there = (files or {}).get(params["dir"], {})
            return {"host": params["host"], "dir": params["dir"], "files": {p: there.get(p) for p in params["paths"]}}
        if method == "create":
            rec = {
                "id": f"ao-{Path(params['dir']).name}-{params['name']}",
                "name": params["name"],
                "state": "working",
                "dir": params["dir"],
                "adapter": params["adapter"],
                "profile": params.get("profile") or "",  # the home records the profile it launched
                "controllers": list(params.get("controllers") or []),
                "unattended": bool(params.get("unattended")),
                "review": params.get("review"),
                "team": params.get("team", ""),
                "project": params.get("project", ""),
                "lane": list(params.get("lane") or []),
                "seat": params.get("seat"),  # the home writes the seat on the record (§4.9b)
                "previous_run": None,
            }
            state["sessions"].append(rec)
            return rec
        if method == "relaunch":  # a person's Apply, Remove, or a Start's removal (§4.9c, §4.9, TD-706)
            if (why := state.get("refuse", {}).get(params["id"])) is not None:
                raise cli.AgentError(why)
            s = next(s for s in state["sessions"] if s["id"] == params["id"])
            if params.get("sit_out"):
                s["sit_out"] = {"at": "now", **({"dropped": True} if params.get("dropped") else {})}
            else:
                s["relaunch"] = {"at": "now", **({"name": n} if (n := params["launch"].get("name")) else {})}
                s["seat"] = params["launch"].get("seat")  # written on the record at once (TD-1435)
            return s
        if method in ("send", "kill", "close", "mark_wind_down"):
            if (why := state.get("refuse", {}).get(params["id"])) is not None:
                raise cli.AgentError(why)
            if method == "mark_wind_down":
                return None
            if method == "send" and params["id"] in state.get("brief_held", ()):  # the send's own kill (TD-1637)
                for s in state["sessions"]:
                    if s["id"] == params["id"]:
                        s["state"] = "exited"
                return {"id": params["id"], "state": "exited", "brief_killed": True}
            for s in state["sessions"]:
                if s["id"] == params["id"]:
                    s["state"] = "idle" if method == "send" else "closed"
            return None
        raise AssertionError(method)

    monkeypatch.setattr(cli, "call_sync", fake_call)
    monkeypatch.chdir(tmp_path / "shiftlead")
    return tmp_path, state


SHAPES = [pytest.param(False, marks=pytest.mark.first_shape, id="before"), pytest.param(True, id="after")]


def creates(state):
    return [p for m, p in state["calls"] if m == "create"]


def write_repo_roles(tmp_path, profile):
    doc = {"roles": {"grinder": {"profile": profile}}}
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text(yaml.safe_dump(doc))


def write_org(tmp_path, doc):
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))


# ── pre-flight: everything is checked before anything is created ──────────────────────────────


@pytest.mark.first_shape
def test_a_live_name_holder_aborts_the_whole_start_and_names_it(world, capsys):
    tmp_path, state = world
    state["host"] = {"host": "local"}  # a Start on a concluded team reads `waiting` from it, refusing without (TD-274)
    state["verdicts"]["hunt"] = {
        "name": "hunt", "verdict": "live", "holder": "ao-shiftlead-hunt", "holder_state": "working",
    }  # fmt: skip
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert not creates(state)  # never half a team (§4.9): the lead was not created either
    err = capsys.readouterr().err
    # each holder with its clause and its one-session cure (§4.9a *A refused start says why*, TD-1569)
    assert (
        "was not started" in err
        and "hunt working — let it finish, or Kill that one session (`ao kill ao-shiftlead-hunt`" in err
    )
    assert cli.main(["--json", "team", "start", "ao-grind"]) == 1
    assert json.loads(capsys.readouterr().out)["holders"][0]["holder"] == "ao-shiftlead-hunt"


@pytest.mark.first_shape
def test_a_suspended_holder_aborts_the_whole_start_too(world, capsys):
    """§4.8a *An alarm's answers* (TD-077 a2): a record a person suspended over an identity alarm
    refuses every session's create under its name — **the one exception to §4.1's rule that an
    exited holder is superseded** — so `ao team start` refuses the **whole** start and names the
    member, exactly as it does for a live holder (§4.9: there is never half a team). The person
    who suspended it lifts it, forgets it, or takes it out of the team."""
    tmp_path, state = world
    state["host"] = {"host": "local"}  # a Start on a concluded team reads `waiting` from it, refusing without (TD-274)
    state["verdicts"]["hunt"] = {
        "name": "hunt", "verdict": "suspended", "holder": "ao-shiftlead-hunt", "holder_state": "exited",
        "message": "hunt was suspended by a person at 2026-09-20T23:00:00Z over an identity alarm",
    }  # fmt: skip
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert not creates(state)  # not even the lead
    err = capsys.readouterr().err
    assert "was not started" in err and "hunt is suspended as ao-shiftlead-hunt — a person lifts it" in err


@pytest.mark.first_shape
def test_a_start_refused_by_an_idle_holder_names_the_cure(world, capsys):
    """§4.9, TD-1080: a name held by a session merely sitting there names how to free it — its own one-session
    cure, never a team stop (§4.9a *A refused start says why*, TD-1569); a holder the list does not hold reads
    its bare state."""
    tmp_path, state = world
    state["host"] = {"host": "local"}
    state["verdicts"]["hunt"] = {
        "name": "hunt", "verdict": "live", "holder": "ao-shiftlead-hunt", "holder_state": "idle",
    }  # fmt: skip
    assert cli.main(["team", "start", "ao-grind"]) == 1
    err = capsys.readouterr().err
    assert "hunt idle — let it finish, or Kill that one session (`ao kill ao-shiftlead-hunt`" in err
    assert "ao team stop" not in err


@pytest.mark.first_shape
def test_an_exited_holder_is_superseded_and_the_start_goes_ahead(world):
    tmp_path, state = world
    state["verdicts"]["grind-1"] = {"name": "grind-1", "verdict": "supersede", "holder_state": "exited"}
    assert cli.main(["team", "start", "ao-grind"]) == 0
    assert [p["name"] for p in creates(state)] == ["orc-ao", "grind-1", "grind-2", "hunt"]


@pytest.mark.first_shape
def test_a_start_under_a_closed_members_name_asks_keep_mail_for_that_create_alone(world):
    """§4.10 *The name coming back adopts it* (TD-274): a member whose name a **closed** record holds
    is created with `keep_mail`, so the note left in that mailbox is its successor's; an exited
    holder's (a crash's) and a free name's are created as before. The host agent decides whether
    the caller may hand that mailbox on (§4.9b); the start only asks."""
    tmp_path, state = world
    state["verdicts"]["grind-1"] = {"name": "grind-1", "verdict": "supersede", "holder_state": "closed"}
    state["verdicts"]["grind-2"] = {"name": "grind-2", "verdict": "supersede", "holder_state": "exited"}
    assert cli.main(["team", "start", "ao-grind"]) == 0
    assert {p["name"]: p.get("keep_mail") for p in creates(state)} == {
        "orc-ao": None, "grind-1": True, "grind-2": None, "hunt": None,
    }  # fmt: skip


@pytest.mark.first_shape
def test_a_sessions_start_asks_keep_mail_only_for_a_closed_record_it_controls(world, monkeypatch, capsys):
    """§4.9b, §9 invariant 9 (TD-274, the techlead's read of #932): the host agent hands a closed
    record's mailbox on only to a person or that record's controllers, so a session's `ao team start`
    asks `keep_mail` where it controls the holder and nowhere else — every create still goes through,
    the start stays all or nothing, and a note names the member that starts empty and why."""
    tmp_path, state = world
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-shiftlead-lead")
    state["sessions"][:] = [
        {"id": "ao-shiftlead-grind-1", "name": "grind-1", "state": "closed", "controllers": ["ao-shiftlead-lead"]},
        {"id": "ao-shiftlead-grind-2", "name": "grind-2", "state": "closed", "controllers": []},
    ]
    for n in ("grind-1", "grind-2"):
        state["verdicts"][n] = {
            "name": n,
            "verdict": "supersede",
            "holder": f"ao-shiftlead-{n}",
            "holder_state": "closed",
        }
    assert cli.main(["team", "start", "ao-grind"]) == 0
    keeps = {p["name"]: p.get("keep_mail") for p in creates(state)}
    assert keeps == {"orc-ao": None, "grind-1": True, "grind-2": None, "hunt": None}
    out = capsys.readouterr().err  # a start's notes go to stderr, beside its warnings
    assert "grind-2 starts with an empty mailbox: ao-shiftlead-lead is not a controller of ao-shiftlead-grind-2" in out
    assert "grind-1 starts with an empty mailbox" not in out


@pytest.mark.first_shape
def test_a_start_ends_with_the_build_line_once_and_never_refuses_on_it(world, capsys):
    """Design §4.7 `ao team start`, TD-132 slice 5 (TD-062): what the team runs under is said once,
    after the members — a build behind main is the person's to promote, and the start goes on."""
    tmp_path, state = world
    state["host"] = {"built_from": {}, "started_at": "2026-09-29T00:00:00Z"}
    assert cli.main(["team", "start", "ao-grind"]) == 0
    out = capsys.readouterr().out
    assert out.count("host agent: build unknown") == 1
    assert out.rstrip().splitlines()[-1].startswith("host agent: build unknown")
    assert [m for m, _ in state["calls"]].count("host") == 1


@pytest.mark.first_shape
def test_a_missing_checkout_aborts_naming_it(world, capsys):
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["projects"]["ao"]["repos"]["shiftlead"][HOST] = str(tmp_path / "gone")
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 1
    err = capsys.readouterr().err
    assert str(tmp_path / "gone") in err and "does not exist on kmaster" in err
    assert not creates(state) and not [m for m, _ in state["calls"] if m == "name_check"]


@pytest.mark.first_shape
def test_an_unresolvable_role_or_profile_aborts(world, capsys):
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][0]["role"] = "sage"
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert "unknown role 'sage'" in capsys.readouterr().err and not creates(state)
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][0]["profile"] = "nope"
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert "unknown profile 'nope'" in capsys.readouterr().err and not creates(state)


def write_profiles(tmp_path, extra):
    doc = {
        "default": "paul",
        "profiles": {p: {"account": p} for p in ("paul", "org-grind", "repo-grind", "member-grind")},
    }
    doc["profiles"].update(extra)
    (tmp_path / "home" / "profiles.yml").write_text(yaml.safe_dump(doc))


@pytest.mark.first_shape
def test_a_shell_profile_aborts_the_start_for_a_member_or_the_manager(world, capsys):
    # TD-329: a team session runs a brief, which a shell cannot — refused before anything starts,
    # whatever the role, and in the words `ao team start`, Start and `ao org check` share (all `plan`)
    tmp_path, state = world
    write_profiles(tmp_path, {"sh": {"adapter": "shell"}})
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][1]["profile"] = "sh"
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 1
    err = capsys.readouterr().err
    assert "team ao-grind: hunt: profile 'sh' runs a shell, and a team session is an agent's" in err
    assert not creates(state)
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["manager"]["profile"] = "sh"
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert "orc-ao: profile 'sh' runs a shell" in capsys.readouterr().err and not creates(state)
    with pytest.raises(teams.TeamError, match="runs a shell"):  # `--profile` on the command line too
        teams.plan(orgmod.load(), "ao-grind", HOST, profile="sh")


def test_a_create_sends_the_profiles_own_adapter(tmp_path):
    # TD-329: the record never names a profile whose tool it is not running
    x = teams.Launch(name="w", role="grinder", home="r", dir=tmp_path, team="t", project="p")
    assert x.create_params([])["adapter"] == "claude-code"  # no profile: the default adapter
    x.adapter = "other-agent"
    assert x.create_params([])["adapter"] == "other-agent"


def test_a_planned_member_carries_its_profiles_adapter(world):
    tmp_path, state = world
    write_profiles(tmp_path, {"member-grind": {"account": "g", "adapter": "other-agent"}})
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][1]["profile"] = "member-grind"
    write_org(tmp_path, doc)
    p = teams.plan(orgmod.load(), "ao-grind", HOST)
    by = {x.name: x for x in p.launches}
    assert by["hunt"].adapter == "other-agent" and by["hunt"].create_params([])["adapter"] == "other-agent"
    assert by["orc-ao"].create_params([])["adapter"] == "claude-code"


@pytest.mark.first_shape
def test_a_team_member_is_refused_when_the_file_is_read_and_nothing_starts(world, capsys):
    """§4.9 *Teams* (TD-775): no team holds another — `{team: …}` fails the load, naming the key."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["inner"] = {"repo": "shiftlead", "manager": {"role": "person"}, "members": []}
    doc["teams"]["ao-grind"]["members"].append({"team": "inner"})
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 1
    err = capsys.readouterr().err
    assert "members[2].team: no team holds another" in err and not creates(state)


@pytest.mark.first_shape
def test_an_unknown_team_names_the_defined_ones(world, capsys):
    assert cli.main(["team", "start", "nope"]) == 1
    assert "unknown team 'nope'; defined: ao-grind" in capsys.readouterr().err


# ── the create sequence ───────────────────────────────────────────────────────────────────────


@pytest.mark.first_shape
def test_the_lead_is_created_first_and_members_carry_controllers_lead(world, capsys):
    tmp_path, state = world
    assert cli.main(["team", "start", "ao-grind"]) == 0
    made = creates(state)
    assert [p["name"] for p in made] == ["orc-ao", "grind-1", "grind-2", "hunt"]
    lead, grind1, hunt = made[0], made[1], made[3]
    assert lead["controllers"] == [] and lead["capabilities"] == ["control"] and lead["role"] == "manager"
    lead_id = "ao-shiftlead-orc-ao"
    assert all(p["controllers"] == [lead_id] for p in made[1:])
    # a worktree per session in its home repo (§4.9 "Home and reach"), and both badges
    assert grind1["worktree"] == "grind-1" and grind1["dir"] == grind1["repo"] == str(tmp_path / "shiftlead")
    assert grind1["team"] == "ao-grind" and grind1["project"] == "ao" and grind1["unattended"] is True
    assert grind1["lane"] == ["free-pick"] and hunt["lane"] == ["ui"]
    assert "## Lane: free-pick" in grind1["prompt"] and "## Area: ui" in hunt["prompt"]
    assert "## Project:" not in grind1["prompt"]  # one repo: no reach to describe
    out = capsys.readouterr().out
    # the first line says what the lanes hold (§4.7, TD-265): no `repos` reading here, so unknown, never empty
    assert out.splitlines()[0] == "grinder: ledger unreadable · hunter: ledger unreadable"
    assert out.splitlines()[1].startswith("ao-shiftlead-orc-ao  manager manager")
    assert "member grinder" in out


@pytest.mark.first_shape
def test_a_definition_still_carrying_the_lead_key_is_refused(world, capsys):
    """TD-107: `lead:` is no longer read as `manager:` — it is a stray key, refused by name like any
    other, and nothing is started."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["lead"] = doc["teams"]["ao-grind"].pop("manager")
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) != 0
    assert not creates(state)
    assert "unknown key(s) ['lead']" in capsys.readouterr().err


@pytest.mark.first_shape
def test_an_interactive_member_is_started_but_said_to_be_out_of_its_leads_reach(world, capsys):
    """§9 invariant 5 is a gate since TD-041: no session acts on an interactive one. A member the
    definition starts interactive keeps its `controllers: [lead]`, and they are inert until someone
    flips it — so the start says so rather than leaving a list that silently never fires (review of
    PR #118)."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][1]["unattended"] = False  # the hunter, watched by a person
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 0
    made = creates(state)
    hunt = next(p for p in made if p["name"] == "hunt")
    assert hunt["unattended"] is False and hunt["controllers"] == ["ao-shiftlead-orc-ao"]  # recorded, inert
    err = capsys.readouterr().err
    assert "hunt is interactive, so orc-ao cannot act on it" in err and "invariant 5" in err
    assert "grind-1" not in err  # the unattended members say nothing


@pytest.mark.first_shape
def test_a_person_lead_starts_no_lead_session_and_members_are_controlled_by_nobody(world):
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["manager"] = {"role": "person"}
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 0
    made = creates(state)
    assert [p["name"] for p in made] == ["grind-1", "grind-2", "hunt"]
    assert all(p["controllers"] == [] for p in made)


@pytest.mark.first_shape
def test_the_project_block_names_every_repo_of_the_heading_on_this_host_and_which_is_the_teams(world):
    """§4.9 *Home and reach* (TD-722): every session of a team works its one repo; the Project block
    lists each repo of that repo's heading and marks the team's, the same in every brief."""
    tmp_path, state = world
    doc = org_doc(tmp_path, two_repos=True)
    doc["projects"]["ao"]["title"] = "AO"
    doc["teams"]["ao-grind"]["repo"] = "ao-api"
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 0
    made = {p["name"]: p for p in creates(state)}
    block = made["grind-1"]["prompt"]
    assert block.startswith("## Project: AO")  # the heading's title, where it has one
    assert f"- ao-api: {tmp_path / 'ao-api'}  — your repo" in block
    assert f"- shiftlead: {tmp_path / 'shiftlead'}\n" in block
    assert "no credential and no permission" in block and "## Lane: free-pick" in block
    assert {p["dir"] for p in made.values()} == {str(tmp_path / "ao-api")}  # the team's repo is where each runs
    assert all(p["project"] == "ao" for p in made.values())
    assert f"- ao-api: {tmp_path / 'ao-api'}  — your repo" in made["hunt"]["prompt"]


@pytest.mark.first_shape
def test_a_repo_on_another_host_is_a_note_not_a_failure(world):
    tmp_path, state = world
    doc = org_doc(tmp_path, two_repos=True)
    doc["projects"]["ao"]["repos"]["ao-api"] = {"devenv": "/workspaces/api"}  # nothing on this host
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 0
    prompt = creates(state)[1]["prompt"]
    assert "- ao-api: not checked out on kmaster (declared on devenv) — out of reach" in prompt


# ── a team on another host (design §4.4a "Teams across hosts", TD-057 step 4a) ────────────────


def on_devenv(tmp_path):
    """The team's `host:` is `devenv`, and the repo is checked out there at the same path it has
    here — a container node's shape, where the roles and briefs are read."""
    doc = org_doc(tmp_path)
    doc["projects"]["ao"]["repos"]["shiftlead"]["devenv"] = str(tmp_path / "shiftlead")
    doc["teams"]["ao-grind"]["host"] = "devenv"
    write_org(tmp_path, doc)
    return str(tmp_path / "shiftlead")


@pytest.mark.first_shape
def test_a_team_with_a_host_is_checked_there_and_created_there(world, capsys):
    tmp_path, state = world
    checkout = on_devenv(tmp_path)
    state["elsewhere"] = {checkout}
    assert cli.main(["team", "start", "ao-grind"]) == 0
    calls = state["calls"]
    assert [p for m, p in calls if m == "host_dir"] == [{"host": "devenv", "dir": checkout}]  # once per checkout
    assert all(p["host"] == "devenv" for m, p in calls if m == "name_check")
    assert all(p["host"] == "devenv" and p["dir"] == checkout for p in creates(state))
    # the lane reading's, before (TD-265), and the sweep switch's (TD-1091)
    # `list` before the start is the lanes line's read of the repo's records (TD-1687)
    order = [m for m, _ in calls if m not in ("repos", "host_files", "sweep_switch")]
    order = order[1:] if order[:1] == ["list"] else order
    assert order[0] == "host_dir" and order.index("create") > order.index("name_check")


@pytest.mark.first_shape
def test_a_team_whose_host_is_unreachable_is_refused_whole(world, capsys):
    tmp_path, state = world
    on_devenv(tmp_path)
    state["elsewhere"] = cli.AgentError("runs on devenv: unreachable since t — ssh failed; refused, not queued")
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert "was not started — devenv: runs on devenv: unreachable" in capsys.readouterr().err and not creates(state)
    state["elsewhere"] = set()  # reachable, and the checkout is not there
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert "does not exist on devenv" in capsys.readouterr().err and not creates(state)


@pytest.mark.first_shape
def test_a_machine_nodes_roles_and_briefs_are_read_on_that_node(world, capsys):
    """TD-057 step 4b.3: a checkout that is not a directory here — a machine node's — has its
    `.shiftlead.yml` and its briefs read on that node (`host_files`), by the same loader; the start
    stays all-or-nothing when that read fails, and a brief outside the checkout is never asked for."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["projects"]["ao"]["repos"]["shiftlead"]["devenv"] = "/workspaces/agentorc"  # a laptop's path, not here
    doc["teams"]["ao-grind"]["host"] = "devenv"
    write_org(tmp_path, doc)
    there = "/workspaces/agentorc"
    state["elsewhere"] = {there}
    repo_cfg = yaml.safe_dump({"roles": {"grinder": {"brief": "docs/grind.md", "profile": "repo-grind"}}})
    state["files"] = {there: {".shiftlead.yml": repo_cfg, "docs/grind.md": "grind on the node: {lane}"}}
    assert cli.main(["team", "start", "ao-grind"]) == 0
    asked = [p for m, p in state["calls"] if m == "host_files"]
    assert asked and all(p["host"] == "devenv" and p["dir"] == there for p in asked)
    # the repo's file and brief, then what the layout slots look for: whether it is agent-cadence's source
    # (`sync.sh`, then `files/`, TD-1011), whether it is pinned (the lock, then the pin, TD-1014) and its
    # design directory (TD-588); and, the file naming no `ledger:`, whether its ledger is a v2 directory (TD-1146)
    layout = {"sync.sh", "launcher/INTERFACE", "docs/cadence-sync.lock", "docs/cadence.toml", "docs/design"}
    # and, whether it has moved (§4.4b, TD-3623), the ledger's `Ledgerboard:` line: the v1 file where it is no directory
    ledger = {"docs/ledger/README.md", "docs/technical_debt.md"}
    board = {"docs/user_attention/README.md"}  # naming no `board:`, whether its board is a v3 directory (TD-1881)
    assert {x for p in asked for x in p["paths"]} == {".shiftlead.yml", "docs/grind.md", *layout, *ledger, *board}
    made = {p["name"]: p for p in creates(state)}
    assert "grind on the node: free-pick" in made["grind-1"]["prompt"] and made["grind-1"]["profile"] == "repo-grind"
    assert all(p["host"] == "devenv" and p["dir"] == there for p in made.values())
    # the node cannot be read: nothing is started
    state["sessions"], state["calls"] = [], []
    state["files"] = cli.AgentError("runs on devenv: unreachable since t — ssh failed; refused, not queued")
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert "devenv: runs on devenv: unreachable" in capsys.readouterr().err and not creates(state)
    # a brief the repo keeps outside its checkout is refused here, never asked of the node
    state["files"] = {there: {".shiftlead.yml": yaml.safe_dump({"roles": {"grinder": {"brief": "/etc/passwd"}}})}}
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert "outside the checkout" in capsys.readouterr().err and not creates(state)
    assert "/etc/passwd" not in str([p for m, p in state["calls"] if m == "host_files"])
    del doc["projects"]["ao"]["repos"]["shiftlead"]["devenv"]  # declared nowhere on that host
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert "has no checkout on devenv (declared on kmaster)" in capsys.readouterr().err


@pytest.mark.first_shape
def test_a_container_nodes_member_is_told_the_nodes_own_launcher(world, monkeypatch):
    """TD-1014 (5), design §5 *The layout slots*: a container node shares the checkout's path, so its
    briefs are read here, but the home's Python and launcher are not in the node — a pinned repo's
    `{gate}`, `{ledger_check}` and `{cadence_rules}` name the node venv's `bin/agent-cadence` there, and the
    home's own member keeps the home's command."""
    from sessionorc import cadence, containers

    tmp_path, state = world
    checkout = tmp_path / "shiftlead"
    (checkout / "docs").mkdir()
    (checkout / "docs" / "cadence.toml").write_text('[agent-cadence]\nsource = "x"\nref = "y"\n')
    (checkout / "docs" / "grind.md").write_text("gate {gate}; check {ledger_check}; {cadence_rules}\n")
    (checkout / ".shiftlead.yml").write_text(yaml.safe_dump({"roles": {"grinder": {"brief": "docs/grind.md"}}}))
    doc = org_doc(tmp_path)
    doc["projects"]["ao"]["repos"]["shiftlead"]["cm"] = str(checkout)  # the node's volume shares the path
    doc["teams"]["ao-grind"]["host"] = "cm"
    write_org(tmp_path, doc)
    monkeypatch.setattr(containers, "container_nodes", lambda: {"cm": object()})
    state["elsewhere"] = {str(checkout)}
    assert cli.main(["team", "start", "ao-grind"]) == 0
    prompt = {p["name"]: p for p in creates(state)}["grind-1"]["prompt"]
    node = f"{containers.INSIDE_VENV}/bin/agent-cadence"
    assert f"gate {node} run check_cadence.py --pr <n>;" in prompt
    assert f"check {node} run ledger.py --check;" in prompt and f"`{node} path cadence.md` prints" in prompt
    assert cadence.typed("run", "check_cadence.py") not in prompt
    # the same team on the home: the home's own command
    doc["teams"]["ao-grind"].pop("host")
    write_org(tmp_path, doc)
    state["sessions"], state["calls"] = [], []
    assert cli.main(["team", "start", "ao-grind"]) == 0
    prompt = {p["name"]: p for p in creates(state)}["grind-1"]["prompt"]
    assert f"gate {cadence.typed('run', 'check_cadence.py')} --pr <n>;" in prompt and node not in prompt


@pytest.mark.first_shape
def test_stop_degrades_per_member_when_one_is_refused(world, capsys):
    """The 3b leftover: a member whose host is unreachable is named with the reason, and the rest
    are still wrapped up — the stop never aborts on the first refusal."""
    tmp_path, state = world
    started(state)
    state["refuse"] = {"ao-shiftlead-grind-2": "runs on devenv: unreachable since t — ssh failed; refused, not queued"}
    capsys.readouterr()
    assert cli.main(["team", "stop", "ao-grind", "--timeout", "0"]) == 0
    sent = [p["id"] for m, p in state["calls"] if m == "send"]  # every member was tried, the lead last
    assert sent == ["ao-shiftlead-grind-1", "ao-shiftlead-grind-2", "ao-shiftlead-hunt", "ao-shiftlead-orc-ao"]
    out = capsys.readouterr().out
    assert "ao-shiftlead-grind-2  member: refused: runs on devenv: unreachable" in out
    assert out.count("wrap-up sent") == 3 and "still working" not in out  # the refused one is not waited on


@pytest.mark.first_shape
def test_a_members_brief_is_a_supplement_in_the_templates_repo_slot(world, capsys):
    """Design §4.8 *A repo's brief is a supplement, never a replacement* (TD-114): a member's `brief:`
    is filled into the role template's *This repo's rules*, the template's mechanics survive it, and
    its own placeholders are filled as the template's are. It takes the slot in place of the role's
    `roles.<name>.brief`, never beside it. A supplement that repeats a template heading — a whole
    brief not yet cut — is said by the start, which goes ahead."""
    tmp_path, state = world
    docs = tmp_path / "shiftlead" / "docs"
    docs.mkdir()
    (docs / "b.md").write_text("mine: {lane}, ask {techlead}\n")
    (docs / "role.md").write_text("the role's own supplement\n")
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text(
        yaml.safe_dump({"roles": {"grinder": {"brief": "docs/role.md"}}})
    )
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][0]["brief"] = "docs/b.md"
    write_org(tmp_path, doc)
    assert cli.main(["team", "start", "ao-grind"]) == 0
    made = creates(state)
    prompt = made[1]["prompt"]
    assert "## This repo's rules" in prompt and "mine: free-pick, ask none" in prompt
    assert prompt.index("## This repo's rules") < prompt.index("mine: free-pick") < prompt.index("## Rules")
    assert "**grinder**" in prompt and "ao progress claim" in prompt  # the template's mechanics survive
    assert "the role's own supplement" not in prompt  # in place of the role's, never beside it
    assert "{repo}" not in prompt
    assert "mine: free-pick" in made[2]["prompt"]  # one member definition, both of its sessions
    assert "repeats the template's heading" not in capsys.readouterr().err

    # a whole brief, not yet cut: its heading is the template's, and the start says so
    (docs / "b.md").write_text("## Rules\n\nold copy of the mechanics\n")
    state["sessions"].clear()
    state["calls"].clear()
    assert cli.main(["team", "start", "ao-grind"]) == 0
    assert "grind-1, grind-2: the repo's brief repeats the template's heading 'Rules'" in capsys.readouterr().err


def test_a_template_with_no_supplement_reads_none_and_a_role_without_one_takes_the_brief_whole(tmp_path):
    """The slot reads `none` when the repo gives nothing (design §4.8); a role defined in a directory
    takes its own `template.md`, the repo's slots filled as a preset's are (§4.9c, TD-313)."""
    from shiftlead import repoconfig

    cfg = repoconfig.RepoConfig(root=tmp_path)
    text = repoconfig.resolve_role(cfg, "grinder").brief_text()
    assert "## This repo's rules" in text and "\n\nnone\n\n" in text and "{repo}" not in text
    (tmp_path / "r.md").write_text("inspector: {lane}\n")
    d = tmp_path / ".shiftlead" / "roles" / "inspector"
    d.mkdir(parents=True)
    (d / "role.yml").write_text("")
    (d / "template.md").write_text("inspector: {lane}\n{repo}\n")
    assert repoconfig.resolve_role(cfg, "inspector").brief_text(["TD-1"]) == "inspector: TD-1\nnone\n"
    cfg.roles = {"inspector": {"brief": "r.md"}}
    assert repoconfig.resolve_role(cfg, "inspector").brief_text(["TD-1"]) == "inspector: TD-1\ninspector: TD-1\n"
    assert repoconfig.resolve_role(cfg, "plain").brief_text() is None
    # a repo's `roles.grinder.brief` fills the slot, and a definition's `brief:` takes it instead
    (tmp_path / "g.md").write_text("the role's own\n")
    cfg.roles["grinder"] = {"brief": "g.md"}
    role = repoconfig.resolve_role(cfg, "grinder")
    assert "\n\nthe role's own\n\n" in role.brief_text()
    given = role.brief_text(supplement=str(tmp_path / "r.md"))
    assert "inspector: free-pick" in given and "the role's own" not in given and "**grinder**" in given


@pytest.mark.first_shape
def test_a_repos_own_teams_are_folded_in_and_the_org_file_wins(world):
    tmp_path, state = world
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text(
        yaml.safe_dump({"teams": {"repo-team": {"manager": {"role": "person"}, "members": [{"role": "hunter"}]}}})
    )
    assert cli.main(["team", "start", "repo-team"]) == 0
    made = creates(state)
    assert [p["name"] for p in made] == ["hunter"] and made[0]["team"] == "repo-team"
    assert made[0]["project"] == "ao"  # its repo's project: the org file's heading that lists it (TD-722)


@pytest.mark.first_shape
def test_the_org_is_one_aggregate_of_the_registered_checkouts(world, capsys, monkeypatch):
    """TD-229 slice 1, design §4.9 *The org is an aggregate*: `ao team` reads every registered
    checkout's `teams:` from any directory, as the pages do; a name two repos define is refused in
    both, each naming the other, never the later one winning silently; the org file wins a name and
    the repo's reads *shadowed*; and spanning, placing and nesting are refused on a repo's team."""
    tmp_path, state = world
    monkeypatch.chdir(tmp_path / "home")  # not in either repo: the registry is what is read
    team = {"manager": {"role": "person"}, "members": [{"role": "hunter"}]}
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text(yaml.safe_dump({"teams": {"twice": team, "ao-grind": team}}))
    (tmp_path / "ao-api" / ".shiftlead.yml").write_text(yaml.safe_dump({"teams": {"twice": team, "api": team}}))
    assert cli.main(["--json", "team", "list"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert sorted(r["name"] for r in got["teams"]) == ["ao-grind", "api"]
    why = got["refused"]["twice"]
    assert str(tmp_path / "shiftlead" / ".shiftlead.yml") in why and str(tmp_path / "ao-api" / ".shiftlead.yml") in why
    assert got["shadowed"] == {"ao-grind": [str(tmp_path / "shiftlead" / ".shiftlead.yml")]}
    assert cli.main(["team", "list"]) == 0
    out = capsys.readouterr().out
    assert "ao-grind  shadowed by org.yml" in out and "twice     refused: team 'twice' is defined twice" in out
    assert cli.main(["team", "start", "twice"]) == 1
    assert "defined twice" in capsys.readouterr().err and creates(state) == []
    # the pages read the same function: the refusal is a note beside the strip
    from shiftlead import org as orgmod

    org, notes = orgmod.with_repos(orgmod.load(), cli.hosts.local_host().repos())
    assert "twice" not in org.teams and any("defined twice" in n for n in notes)
    # one checkout written twice in the registry is one repo, not a name defined twice against itself
    reg = tmp_path / "home" / "repos.txt"
    reg.write_text(f"{tmp_path / 'shiftlead'}\n{tmp_path / 'shiftlead'}/\n")
    org, notes = orgmod.with_repos(orgmod.load(), cli.hosts.local_host().repos())
    assert "twice" in org.teams and not org.refused and notes == []
    reg.write_text("".join(f"{tmp_path / r}\n" for r in ("shiftlead", "ao-api")))
    # spanning and placing are the org file's, and no team holds another: the repo is skipped and named
    for bad, key in (
        ({"projects": ["ao"]}, "projects"),
        ({"host": "devenv"}, "host"),
        ({"members": [{"team": "ao-grind"}]}, "members[0].team"),
    ):
        (tmp_path / "ao-api" / ".shiftlead.yml").write_text(yaml.safe_dump({"teams": {"api": {**team, **bad}}}))
        assert cli.main(["--json", "team", "list"]) == 0
        captured = capsys.readouterr()
        assert "api" not in {r["name"] for r in json.loads(captured.out)["teams"]}
        assert f"teams.api.{key}:" in captured.err


# ── stop, status, list ────────────────────────────────────────────────────────────────────────


def started(state):
    assert cli.main(["team", "start", "ao-grind"]) == 0
    state["calls"].clear()
    return state


@pytest.mark.first_shape
def test_stop_wraps_the_members_up_before_the_lead_and_now_kills(world, capsys):
    tmp_path, state = world
    started(state)
    capsys.readouterr()
    assert cli.main(["team", "stop", "ao-grind", "--timeout", "0"]) == 0
    sent = [p for m, p in state["calls"] if m == "send"]
    assert [p["id"] for p in sent] == [
        "ao-shiftlead-grind-1", "ao-shiftlead-grind-2", "ao-shiftlead-hunt", "ao-shiftlead-orc-ao",
    ]  # fmt: skip
    assert all(p["text"] == teams.WRAPUP_PROMPT and p["wrapup"] is True for p in sent)  # holds the doorbell off
    # each member's wrap-up carries the Wind down's mark, never the lead's (§4.9a, TD-1898)
    assert [p["id"] for p in sent if p.get("wind_down")] == [p["id"] for p in sent[:3]]
    assert "wind_down" not in sent[3]
    assert "wrap-up sent" in capsys.readouterr().out
    state["calls"].clear()
    for s in state["sessions"]:
        s["state"] = "working"
    assert cli.main(["team", "stop", "ao-grind", "--now"]) == 0
    killed = [p["id"] for m, p in state["calls"] if m == "kill"]
    assert killed[-1] == "ao-shiftlead-orc-ao" and len(killed) == 4
    assert not [m for m, _ in state["calls"] if m == "send"]


@pytest.mark.first_shape
def test_a_lead_stopping_its_own_team_is_the_wind_down_and_is_never_typed_at(world, capsys, monkeypatch):
    """Design §4.9a, TD-053 step 3: the same sequence under a different trigger. The lead's own
    command never sends to the lead or kills it, and `--close` closes what settled with nothing to
    lose — a member holding unpushed work is left open and named."""
    tmp_path, state = world
    started(state)
    capsys.readouterr()
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-shiftlead-orc-ao")
    by_id = {s["id"]: s for s in state["sessions"]}
    # `unpushed` is the one measure the host agent computes (design §4.2, TD-080); `ahead` is kept
    # on the record beside it and is no longer what *pushed* is read from
    pushed = {"dirty": 0, "ahead": 0, "upstream": "origin/x", "unpushed": 0, "pushed_against": "origin/x"}
    by_id["ao-shiftlead-grind-1"]["git"] = pushed
    by_id["ao-shiftlead-hunt"]["git"] = pushed
    by_id["ao-shiftlead-grind-2"]["git"] = {**pushed, "ahead": 2, "unpushed": 2}
    assert cli.main(["team", "stop", "ao-grind", "--timeout", "0", "--close"]) == 0
    assert [p["id"] for m, p in state["calls"] if m == "send"] == [
        "ao-shiftlead-grind-1", "ao-shiftlead-grind-2", "ao-shiftlead-hunt",
    ]  # fmt: skip
    assert [p["id"] for m, p in state["calls"] if m == "close"] == ["ao-shiftlead-grind-1", "ao-shiftlead-hunt"]
    out = capsys.readouterr().out
    assert "manager: is you" in out and "ao close ao-shiftlead-orc-ao" in out
    assert "left open: 2 unpushed (vs origin/x)" in out
    assert "still working" not in out  # the lead's own line is not a member that missed the window
    assert by_id["ao-shiftlead-orc-ao"]["state"] == "working"  # untouched by its own command
    # `--now` from the lead kills the members and still spares the caller
    state["calls"].clear()
    by_id["ao-shiftlead-grind-2"]["state"] = "working"
    assert cli.main(["team", "stop", "ao-grind", "--now"]) == 0
    assert [p["id"] for m, p in state["calls"] if m == "kill"] == ["ao-shiftlead-grind-2"]


@pytest.mark.first_shape
def test_a_finished_member_gets_no_wrap_up_prompt_and_is_closed(world, capsys, monkeypatch):
    """§4.9a *Finished means declared, not gone*: out of work and settled — nothing to wrap up."""
    tmp_path, state = world
    started(state)
    by_id = {s["id"]: s for s in state["sessions"]}
    by_id["ao-shiftlead-grind-1"].update(
        state="idle",
        out_of_work={"at": "2026-09-17T06:00:00Z", "why": "ledger empty"},
        git={"dirty": 0, "ahead": 0, "upstream": "origin/x", "unpushed": 0},
    )
    by_id["ao-shiftlead-grind-2"]["out_of_work"] = {"at": "2026-09-17T06:00:00Z", "why": "x"}  # declared, still working
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-shiftlead-orc-ao")
    assert cli.main(["team", "stop", "ao-grind", "--timeout", "0", "--close"]) == 0
    assert [p["id"] for m, p in state["calls"] if m == "send"] == ["ao-shiftlead-grind-2", "ao-shiftlead-hunt"]
    assert "ao-shiftlead-grind-1" in [p["id"] for m, p in state["calls"] if m == "close"]
    # a Wind down marks it, so rule 9 closes it once it settles (§4.9a *A wind-down closes its members*, TD-1898)
    assert [p["id"] for m, p in state["calls"] if m == "mark_wind_down"] == ["ao-shiftlead-grind-1"]
    assert "finished (out of work), marked, closed" in capsys.readouterr().out


@pytest.mark.first_shape
def test_a_wind_down_names_a_brief_kill_and_a_refused_mark_apart(world, capsys, monkeypatch):
    """§4.9a *A wind-down closes its members* (TD-1898): a member whose brief was not in is killed by the
    send itself and reads *killed (brief not in)*, never *wrap-up sent*; a finished member whose mark is
    refused is named *refused: <why>*, and the rest of the team is still wound down."""
    tmp_path, state = world
    started(state)
    capsys.readouterr()
    by_id = {s["id"]: s for s in state["sessions"]}
    by_id["ao-shiftlead-grind-1"].update(state="idle", out_of_work={"at": "2026-09-17T06:00:00Z", "why": "x"})
    state["refuse"] = {"ao-shiftlead-grind-1": "ao-shiftlead-grind-1@n1: n1 is unreachable"}
    state["brief_held"] = {"ao-shiftlead-grind-2"}
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-shiftlead-orc-ao")
    assert cli.main(["team", "stop", "ao-grind", "--timeout", "0"]) == 0
    out = capsys.readouterr().out
    assert "refused: ao-shiftlead-grind-1@n1: n1 is unreachable" in out
    assert "killed (brief not in)" in out
    assert [p["id"] for m, p in state["calls"] if m == "send"] == ["ao-shiftlead-grind-2", "ao-shiftlead-hunt"]


def test_the_design_words_a_brief_kill_in_a_team_stop_as_it_reads():
    """TD-2966: design 4.3 *No send until it is in* and 4.9a say alike what `ao team stop` names a member killed
    because its brief was not in, which is what `_stop_one` returns; 4.3 lists it among no accepted mismatch."""
    design = Path(__file__).resolve().parents[1] / "docs" / "design"
    adapter = (design / "4.3-adapter-contract.md").read_text()
    winding = (design / "4.9a-winding-down.md").read_text()
    said = "*killed (brief not in)*, never *wrap-up sent*"
    assert said in " ".join(adapter.split()) and said in " ".join(winding.split())
    mismatches = " ".join(adapter.split("These words are left as they are, an accepted mismatch:")[1].split()[:150])
    assert "ao team stop" not in mismatches.split("The help of")[0]
    s = {"id": "ao-x-1", "name": "x-1", "state": "idle"}
    entry = teamrun._stop_one(lambda method, **kw: {"brief_killed": True}, s, "member", now=False)
    assert entry["action"] == "killed (brief not in)"


@pytest.mark.first_shape
@pytest.mark.parametrize("close", [False, True])
def test_an_out_of_work_member_with_unread_mail_is_not_called_finished(world, capsys, monkeypatch, close):
    """§4.9, TD-1080: its mail is the doorbell's, and under `--close` the name's next start keeps it."""
    tmp_path, state = world
    started(state)
    by_id = {s["id"]: s for s in state["sessions"]}
    by_id["ao-shiftlead-grind-1"].update(
        state="idle",
        unread=2,
        out_of_work={"at": "2026-09-17T06:00:00Z", "why": "ledger empty"},
        git={"dirty": 0, "ahead": 0, "upstream": "origin/x", "unpushed": 0},
    )
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-shiftlead-orc-ao")
    argv = ["team", "stop", "ao-grind", "--timeout", "0", *(["--close"] if close else [])]
    assert cli.main(argv) == 0
    assert "ao-shiftlead-grind-1" not in [p["id"] for m, p in state["calls"] if m == "send"]
    out = capsys.readouterr().out
    assert "nothing sent" not in out
    if close:
        assert "closed with 2 unread, kept for the name's next start" in out
    else:
        assert "out of work, 2 unread — marked, closed once it settles, mail kept" in out
    assert [p["id"] for m, p in state["calls"] if m == "mark_wind_down"] == ["ao-shiftlead-grind-1"]


@pytest.mark.first_shape
def test_close_needs_proof_of_pushed_not_an_absent_count(world, capsys):
    """Review of PR #192, and design §4.2's **one measure** (TD-080): a record with no `git` yet is
    unknown, not clean, and *pushed* is `git.unpushed` — computed once by the host agent, against
    the branch's own remote ref where it has one and the remote branches where it has neither ref
    nor upstream. A wind-down runs no git of its own any more: `ahead: 0` with no upstream, which
    is what a never-pushed branch looks like, is rule 3's business and not this function's."""
    tmp_path, state = world
    started(state)
    by_id = {s["id"]: s for s in state["sessions"]}
    # a merged worker sitting on a detached `origin/main`: nothing is only on this machine
    by_id["ao-shiftlead-grind-1"]["git"] = {
        "dirty": 0, "ahead": 0, "upstream": None, "unpushed": 0, "pushed_against": "remote branches",
    }  # fmt: skip
    by_id["ao-shiftlead-hunt"].pop("git", None)  # unknown
    assert cli.main(["team", "stop", "ao-grind", "--timeout", "0", "--close"]) == 0
    assert [p["id"] for m, p in state["calls"] if m == "close"] == ["ao-shiftlead-grind-1"]
    out = capsys.readouterr().out
    assert out.count("left open: git state unknown") == 2  # grind-2 and hunt
    # the same checkout with a commit origin has never seen: left open, and told against what
    by_id["ao-shiftlead-grind-1"]["git"].update(unpushed=1)
    by_id["ao-shiftlead-grind-1"]["state"] = "idle"
    state["calls"].clear()
    assert cli.main(["team", "stop", "ao-grind", "--timeout", "0", "--close"]) == 0
    assert not [m for m, _ in state["calls"] if m == "close"]
    assert "1 unpushed (vs remote branches)" in capsys.readouterr().out


@pytest.mark.first_shape
def test_a_persons_stop_without_close_closes_nothing(world, capsys):
    tmp_path, state = world
    started(state)
    assert cli.main(["team", "stop", "ao-grind", "--timeout", "0"]) == 0
    assert not [m for m, _ in state["calls"] if m == "close"]
    assert "still working" not in capsys.readouterr().out  # every member settled; the lead's `?` is not a miss


@pytest.mark.first_shape
def test_stop_with_no_live_session_says_so(world, capsys):
    tmp_path, state = world
    assert cli.main(["team", "stop", "ao-grind"]) == 1
    assert "no live session carries the team ao-grind badge" in capsys.readouterr().err


@pytest.mark.first_shape
def test_status_lists_the_members_with_state_lane_and_report_line(world, capsys):
    tmp_path, state = world
    started(state)
    capsys.readouterr()
    state["sessions"][1]["progress"] = [{"ref": "TD-027", "status": "done", "source": "declared"}]
    state["sessions"] = [s for s in state["sessions"] if s["name"] != "hunt"]  # never started
    assert cli.main(["team", "status", "ao-grind"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("ao-shiftlead-orc-ao") and "working" in out[0]  # the lead first
    assert "lane: free-pick" in out[1] and "report: TD-027 · 1/1 done" in out[1]
    assert out[-1].startswith("hunt") and "not started" in out[-1]
    assert cli.main(["--json", "team", "status", "ao-grind"]) == 0
    rows = json.loads(capsys.readouterr().out)["sessions"]
    assert [r["name"] for r in rows] == ["orc-ao", "grind-1", "grind-2", "hunt"]
    assert rows[-1]["running"] is False


@pytest.mark.first_shape
def test_status_marks_a_persons_session_in_the_team(world, capsys):
    """§4.9, TD-1080: a person's own session holds no seat whatever preset it runs; its row says so."""
    tmp_path, state = world
    started(state)
    capsys.readouterr()
    by = {s["name"]: s for s in state["sessions"]}
    by["hunt"]["unattended"] = False
    assert cli.main(["team", "status", "ao-grind"]) == 0
    lines = {ln.split()[0]: ln for ln in capsys.readouterr().out.splitlines()}
    assert lines[by["hunt"]["id"]].endswith("person's")
    assert not lines[by["grind-1"]["id"]].endswith("person's")
    assert cli.main(["--json", "team", "status", "ao-grind"]) == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)["sessions"]}
    assert rows["hunt"]["person"] is True and rows["grind-1"]["person"] is False


@pytest.mark.first_shape
def test_status_json_carries_what_the_homes_reading_reads_and_the_reading(world, capsys):
    """TD-241 slice 2, design §4.9: under `--json` each row has `unattended`, `seat`, `out_of_work`
    and `restart_wanted` as the record has them, and the reply `finished` — `work.finished` over
    the same records, so a manager's round reads what the tick reads."""
    tmp_path, state = world
    started(state)
    capsys.readouterr()
    out = {"at": "2026-09-22T20:00:00Z", "why": "nothing open"}
    by = {s["name"]: s for s in state["sessions"]}
    by["grind-1"].update(state="idle", out_of_work=out)
    by["grind-2"].update(state="idle")
    by["orc-ao"].update(capabilities=["control"])  # as the team start's grant leaves the manager's record
    assert cli.main(["--json", "team", "status", "ao-grind"]) == 0
    got = json.loads(capsys.readouterr().out)
    rows = {r["name"]: r for r in got["sessions"]}
    assert rows["grind-1"]["out_of_work"] == out and rows["grind-1"]["unattended"] is True
    assert rows["grind-2"]["out_of_work"] is None and rows["grind-2"]["restart_wanted"] is None
    assert "seat" in rows["orc-ao"]
    assert got["finished"]["why"] == ["orc-ao working", "grind-2 idle, not declared", "hunt working"]
    assert got["finished"]["at"] is None

    for name in ("grind-2", "hunt"):
        by[name].update(state="idle", out_of_work=out)
    by["orc-ao"].update(state="idle")  # the manager, idle and never declared
    assert cli.main(["--json", "team", "status", "ao-grind"]) == 0
    f = json.loads(capsys.readouterr().out)["finished"]
    assert f["why"] == [] and f["at"] == out["at"] and f["restart"] is False

    state["sessions"] = [s for s in state["sessions"] if s["name"] == "nobody"]
    assert cli.main(["--json", "team", "status", "ao-grind"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["finished"] is None, "nothing live: wound_down's to describe"
    assert got["sessions"][0]["running"] is False and got["sessions"][0]["out_of_work"] is None


@pytest.mark.first_shape
def test_list_shows_every_definition_its_source_and_whether_it_is_live(world, capsys, monkeypatch):
    tmp_path, state = world
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text(
        yaml.safe_dump({"teams": {"repo-team": {"manager": {"role": "person"}, "members": [{"role": "hunter"}]}}})
    )
    assert cli.main(["team", "list"]) == 0
    out = capsys.readouterr().out
    assert "ao-grind" in out and "stopped" in out and str(tmp_path / "home" / "org.yml") in out
    assert "repo-team" in out and "manager: person" in out and str(tmp_path / "shiftlead" / ".shiftlead.yml") in out
    started(state)
    capsys.readouterr()
    assert cli.main(["--json", "team", "list"]) == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)["teams"]}
    assert rows["ao-grind"]["live"] == 4 and rows["ao-grind"]["members"] == 3
    assert rows["repo-team"]["live"] == 0
    # *stopped* and *wound down* are different facts about a team (§4.9a, TD-053 step 6), and the
    # CLI says which from the same rows the Org strip reads, or the two would disagree about one
    # definition. Every session that carried the badge declared, and each was then stopped.
    for s in state["sessions"]:
        if s.get("team") == "ao-grind":
            s["state"], s["out_of_work"] = "closed", {"at": "2026-09-17T20:00:00Z", "why": "nothing open"}
    capsys.readouterr()
    assert cli.main(["team", "list"]) == 0
    out = capsys.readouterr().out
    assert "ao-grind" in out and "wound down" in out
    # how long ago, as the card says it (TD-296 #7): the CLI's own age words
    assert re.search(r"ao-grind\s+wound down \d+[smhd] ago", out), out
    assert "repo-team" in out and "stopped" in out  # one that never ran is not wound down
    # *work waiting: n entries* beside *wound down*, from the home's `work_waiting` (§6 rule 8, TD-227)
    assert "work waiting" not in out
    state["host"] = {"work": {"ao-grind": {"at": "t", "repo": "/r", "members": {"a": ["TD-1", "TD-2"], "b": ["TD-2"]}}}}
    assert cli.main(["team", "list"]) == 0
    assert re.search(r"wound down \d+[smhd] ago, work waiting: 2 entries", capsys.readouterr().out)
    assert cli.main(["--json", "team", "list"]) == 0
    listed = {r["name"]: r["work_waiting"] for r in json.loads(capsys.readouterr().out)["teams"]}
    assert listed == {"ao-grind": 2, "repo-team": 0}
    # a team that stopped rather than wound down says it beside *stopped* (§6 rule 8 *A team that
    # stopped*, TD-781); a defined team with no record, what its lanes hold from `teamrun.lanes`, each
    # id once, and nothing where a lane cannot be read
    decl = {s["name"]: s.pop("out_of_work") for s in state["sessions"] if s.get("team") == "ao-grind"}
    hold = {"line": "hunter: 2", "empty": False, "roles": {"hunter": {"n": 2, "by_kind": {}}}, "ids": ["TD-7", "TD-9"]}
    asked: list[str] = []

    def lanes(call, org, name, host):
        asked.append(name)
        return hold

    monkeypatch.setattr(teamrun, "lanes", lanes)
    assert cli.main(["team", "list"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"ao-grind\s+stopped, work waiting: 2 entries", out), out
    assert re.search(r"repo-team\s+stopped, lanes hold 2 entries", out), out
    assert asked == ["repo-team"], "only a team with no record reads its lanes"
    assert cli.main(["--json", "team", "list"]) == 0
    listed = {r["name"]: (r["work_waiting"], r["lanes_hold"]) for r in json.loads(capsys.readouterr().out)["teams"]}
    assert listed == {"ao-grind": (2, None), "repo-team": (0, 2)}
    hold["roles"]["hunter"]["n"] = None  # a ledger that cannot be read is unknown, never a count
    assert cli.main(["--json", "team", "list"]) == 0
    assert {r["name"]: r["lanes_hold"] for r in json.loads(capsys.readouterr().out)["teams"]}["repo-team"] is None
    for s in state["sessions"]:
        if s.get("team") == "ao-grind":
            s["out_of_work"] = decl[s["name"]]
    # live, and every live session idle and declared: *concluded*, said beside the live count (TD-099)
    for s in state["sessions"]:
        if s.get("team") == "ao-grind":
            s["state"] = "idle"
    capsys.readouterr()
    assert cli.main(["team", "list"]) == 0
    assert "4 live, concluded" in capsys.readouterr().out


@pytest.mark.first_shape
def test_a_live_team_is_concluded_when_every_live_session_is_idle_and_declared(world):
    """TD-099, design §4.5a **team groups** and §4.9a *A person's Start on a concluded team*: the
    team's word, taking either declaration; the state is part of the test; the dead are ignored; a
    seat never declares and is concluded only while it is idle."""
    tmp_path, _state = world
    out = {"at": "2026-09-22T20:00:00Z", "why": "nothing open"}
    rw = {"at": "2026-09-22T21:00:00Z", "why": "usage window", "early": True}

    def rec(name, state="idle", **kw):
        return {"id": f"ao-{name}", "name": name, "team": "ao-grind", "state": state, **kw}

    c = teamrun.concluded([rec("orc-ao", restart_wanted=rw), rec("grind-1", out_of_work=out), rec("x", "exited")])
    assert c == {"at": rw["at"], "restart": True, "names": ["grind-1", "orc-ao"]}
    assert teamrun.concluded([rec("grind-1", out_of_work=out)])["restart"] is False
    # declared and then took a turn: the word is still on the record, the team is not concluded
    assert teamrun.concluded([rec("grind-1", "working", out_of_work=out)]) is None
    # idle without the word is merely idle — Wind down is owed to it (a paused team, TD-100)
    assert teamrun.concluded([rec("grind-1", out_of_work=out), rec("grind-2")]) is None
    # a declaration in any other shape is none, never a raise (review of PR #203)
    assert all(teamrun.concluded([rec("grind-1", out_of_work=j)]) is None for j in ("x", ["y"], 7, {"why": "no at"}))
    # nothing live: that is `wound_down`'s word, not this one
    assert teamrun.concluded([rec("grind-1", "closed", out_of_work=out)]) is None
    # a seat: idle and undeclared is fine, and it is closed with the rest; working is answering somebody
    seat = {"techlead-ao"}
    c = teamrun.concluded([rec("grind-1", out_of_work=out), rec("techlead-ao")], seat)
    assert c and c["names"] == ["grind-1", "techlead-ao"]
    assert teamrun.concluded([rec("grind-1", out_of_work=out), rec("techlead-ao", "working")], seat) is None
    # only a seat live: nobody is working and nobody has anything to take (§6 rule 9), with no instant to say
    assert teamrun.concluded([rec("techlead-ao")], seat) == {"at": None, "restart": False, "names": ["techlead-ao"]}
    # the manager — the record the others list as their controller, holding `control` — is idle, declared
    # or not (TD-241): its own word is not asked for, and a Start closes it with the rest
    lead = rec("orc-ao", capabilities=["control"])
    member = rec("grind-1", out_of_work=out, controllers=["ao-orc-ao"])
    assert teamrun.concluded([lead, member]) == {"at": out["at"], "restart": False, "names": ["grind-1", "orc-ao"]}
    assert teamrun.concluded([{**lead, "state": "working"}, member]) is None
    # the definition's row carries it only while something is live
    org = cli._org_here()
    # (a standing manager's record: the definition reads *on call* by default, TD-259, and a manager
    # is a seat by its record's `seat` — a team keeps the shape it was started with, so this one declares)
    (row,) = teamrun.rows(org, [rec("orc-ao", out_of_work=out)])
    assert row["live"] == 1 and row["concluded"]["at"] == out["at"] and row["wound_down"] is None
    assert teamrun.seat_names(org.teams["ao-grind"], [rec("orc-ao")]) == set()
    assert teamrun.seat_names(org.teams["ao-grind"], [rec("orc-ao", seat={"trigger": "team"})]) == {"orc-ao"}
    (row,) = teamrun.rows(org, [rec("orc-ao", "closed", out_of_work=out)])
    assert row["concluded"] is None and row["wound_down"] == out["at"]


@pytest.mark.first_shape
def test_a_member_waiting_on_the_person_keeps_its_team_from_concluded(world, capsys):
    """TD-274's client half (design §4.9a *Waiting is read, never declared*): with the home's
    `host` reading naming a member's open question, the team is not concluded — on the row, in a
    Start, which then closes nothing, and in `ao team status --json`, whose `waiting` names it."""
    tmp_path, state = world
    out = {"at": "2026-09-22T20:00:00Z", "why": "nothing open"}
    names = ["orc-ao", "grind-1"]
    state["sessions"][:] = [
        {"id": f"ao-shiftlead-{n}", "name": n, "team": "ao-grind", "state": "idle", "out_of_work": out,
         "git": {"dirty": 0, "unpushed": 0}}
        for n in names
    ]  # fmt: skip
    state["verdicts"].update(
        {n: {"name": n, "verdict": "live", "holder": f"ao-shiftlead-{n}", "holder_state": "idle"} for n in names}
    )
    q = {"id": "m-1", "ref": "TD-222", "bound": None}
    state["host"] = {"host": "local", "waiting": {"ao-shiftlead-grind-1": [q]}}
    org = cli._org_here()
    asked = teamrun.waiting_of_home(cli.call_sync)
    assert teamrun.concluded(state["sessions"], (), asked) is None
    assert teamrun.concluded(state["sessions"]) is not None  # without the reading, nobody waits
    (row,) = teamrun.rows(org, state["sessions"], asked)
    assert row["concluded"] is None and row["not_concluded"] == ["grind-1 waiting on the person: TD-222"]
    # a Start refuses as on any live holder, and closes nothing
    state["calls"].clear()
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert not [p for m, p in state["calls"] if m in ("close", "create")]
    err = capsys.readouterr().err  # the holder's clause and its cure (§4.9a *A refused start says why*, TD-1569)
    assert "grind-1 waiting on the person: TD-222 — it waits on the person: TD-222" in err
    assert cli.main(["--json", "team", "status", "ao-grind"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["waiting"] == {"grind-1": [q]} and got["finished"]["why"] == ["grind-1 waiting on the person: TD-222"]
    assert cli.main(["--json", "team", "list"]) == 0
    (listed,) = [r for r in json.loads(capsys.readouterr().out)["teams"] if r["name"] == "ao-grind"]
    assert listed["concluded"] is None
    # a Start that cannot read `waiting` closes nothing: a failed read is not *nobody waits*
    del state["host"]
    state["calls"].clear()
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert not [p for m, p in state["calls"] if m in ("close", "create")]
    capsys.readouterr()


@pytest.mark.first_shape
def test_a_start_on_a_concluded_team_closes_its_sessions_first(world, capsys):
    """TD-099 step (1), design §4.9a *A person's Start on a concluded team*: the names its concluded
    sessions hold do not refuse the start — each of them is closed, a seat with them, under the
    wrap-up close's check, and then the team is created. One holding unpushed work refuses the whole
    start by name with nothing closed; a team with one undeclared session is refused as any live
    holder refuses, and so is a holder that is not the team's own."""
    tmp_path, state = world
    state["host"] = {"host": "local"}  # a Start on a concluded team reads `waiting` from it, refusing without (TD-274)
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao"}  # a seat: idle and undeclared, closed too
    write_org(tmp_path, doc)
    out = {"at": "2026-09-22T20:00:00Z", "why": "nothing open"}
    clean = {"dirty": 0, "unpushed": 0}
    names = ["orc-ao", "techlead-ao", "grind-1", "grind-2", "hunt"]

    def concluded_team(**extra):
        state["sessions"][:] = [
            {"id": f"ao-shiftlead-{n}", "name": n, "team": "ao-grind", "state": "idle", "git": dict(clean),
             **({} if n == "techlead-ao" else {"out_of_work": out}), **extra.get(n, {})}
            for n in names
        ]  # fmt: skip
        state["verdicts"].clear()
        state["verdicts"].update(
            {n: {"name": n, "verdict": "live", "holder": f"ao-shiftlead-{n}", "holder_state": "idle"} for n in names}
        )
        state["calls"].clear()

    def closes():
        return [p["id"] for m, p in state["calls"] if m == "close"]

    # one holding unpushed work: refused whole, by name, and nothing closed or created
    concluded_team(**{"grind-2": {"git": {"dirty": 0, "unpushed": 2, "pushed_against": "origin/td1"}}})
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert not closes() and not creates(state)
    err = capsys.readouterr().err
    assert "is concluded" in err and "grind-2 has 2 unpushed (vs origin/td1)" in err
    # one that has not declared: the team is not concluded, and the start refuses as on any live holder
    concluded_team(**{"hunt": {"out_of_work": None}})
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert not closes() and not creates(state)
    assert "hunt idle, not declared — Close it (`ao close ao-shiftlead-hunt`" in capsys.readouterr().err
    # a suspended holder is refused as on any start (§4.8a), even when the team is concluded
    concluded_team()
    state["verdicts"]["hunt"] = {"name": "hunt", "verdict": "suspended", "holder": "ao-shiftlead-hunt"}
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert not closes() and not creates(state)
    assert "hunt is suspended as ao-shiftlead-hunt" in capsys.readouterr().err
    # a holder that is not one of the team's sessions is refused, even when the team is concluded
    concluded_team()
    state["verdicts"]["hunt"]["holder"] = "ao-elsewhere-hunt"
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert not closes() and not creates(state)
    capsys.readouterr()
    # concluded and clean: every one closed — before the first create — and the team started
    concluded_team()
    assert cli.main(["team", "start", "ao-grind"]) == 0
    assert sorted(closes()) == sorted(f"ao-shiftlead-{n}" for n in names)
    first_create = next(i for i, (m, _) in enumerate(state["calls"]) if m == "create")
    assert all(m != "close" for m, _ in state["calls"][first_create:])
    assert [p["name"] for p in creates(state)] == names
    assert all(p.get("keep_mail") is True for p in creates(state)), "each closed record's mail is kept (TD-274)"
    assert capsys.readouterr().out.count("closed (concluded)") == 5
    concluded_team()
    assert cli.main(["--json", "team", "start", "ao-grind"]) == 0
    assert {c["name"] for c in json.loads(capsys.readouterr().out)["closed"]} == set(names)
    # a person's idle session beside it (§4.9 *A person in the team*, TD-173): it neither stops the
    # team being concluded nor is closed by the start
    concluded_team()
    me = {"id": "ao-shiftlead-me", "name": "me", "team": "ao-grind", "state": "idle", "unattended": False}
    state["sessions"].append(me)
    assert cli.main(["team", "start", "ao-grind"]) == 0
    assert "ao-shiftlead-me" not in closes() and sorted(closes()) == sorted(f"ao-shiftlead-{n}" for n in names)


# ── the profile precedence chain, and `ao new`'s project badge ──────────────────────────────────────


@pytest.mark.first_shape
def test_profile_precedence_built_in_org_repo_member_flag(world):
    tmp_path, state = world

    def profile_of(name="grind-1", argv=("team", "start", "ao-grind")):
        state["calls"].clear()
        state["sessions"].clear()
        assert cli.main(list(argv)) == 0
        return next(p["profile"] for p in creates(state) if p["name"] == name)

    # built-in: no profile at all (profile names are the person's, §4.2a) — the host's default
    doc = org_doc(tmp_path)
    doc.pop("roles")
    write_org(tmp_path, doc)
    assert profile_of() == ""
    write_org(tmp_path, org_doc(tmp_path))  # org.yml's roles: overlay
    assert profile_of() == "org-grind"
    write_repo_roles(tmp_path, "repo-grind")
    assert profile_of() == "repo-grind"
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][0]["profile"] = "member-grind"
    write_org(tmp_path, doc)
    assert profile_of() == "member-grind"
    assert profile_of(argv=("team", "start", "ao-grind", "-p", "paul")) == "paul"
    # the lead's own `profile:` beats the role's, and `--profile` beats that
    doc["teams"]["ao-grind"]["manager"]["profile"] = "paul"
    write_org(tmp_path, doc)
    assert profile_of("orc-ao") == "paul"
    assert profile_of("orc-ao", argv=("team", "start", "ao-grind", "-p", "org-grind")) == "org-grind"


@pytest.mark.first_shape
def test_ao_new_and_ao_roles_read_the_org_overlay_too(world, capsys):
    tmp_path, state = world
    assert cli.main(["new", "g1", "--role", "grinder"]) == 0
    assert creates(state)[0]["profile"] == "org-grind"  # org.yml's roles: under the repo's file
    write_repo_roles(tmp_path, "repo-grind")
    state["calls"].clear()
    assert cli.main(["new", "g2", "--role", "grinder"]) == 0
    assert creates(state)[0]["profile"] == "repo-grind"
    assert cli.main(["roles"]) == 0
    assert "profile: repo-grind" in capsys.readouterr().out


def test_ao_new_takes_the_badge_and_the_reach_block_from_its_directorys_repo(world, capsys, monkeypatch):
    """§4.9 *Home and reach* (TD-722): a hand-started session in a registered repo carries its repo's
    project badge and, where the project has more than one repo, its Project block — read from the
    directory, as a team session's are from its team's repo. There is no `--project`."""
    tmp_path, state = world
    write_org(tmp_path, org_doc(tmp_path, two_repos=True))
    assert cli.main(["new", "solo", "--role", "hunter"]) == 0
    p = creates(state)[0]
    assert p["project"] == "ao" and p["prompt"].startswith("## Project: ao")
    assert f"- shiftlead: {tmp_path / 'shiftlead'}  — your repo" in p["prompt"]  # started in that checkout
    assert "## Area: free" in p["prompt"]
    state["calls"].clear()
    # a one-repo project has no reach to describe: the badge is set and the brief is untouched
    write_org(tmp_path, org_doc(tmp_path))
    assert cli.main(["new", "y", "--role", "hunter"]) == 0
    assert creates(state)[0]["project"] == "ao" and "## Project" not in creates(state)[0]["prompt"]
    state["calls"].clear()
    # a repo no project lists badges with its own name; a directory in no checkout carries neither
    write_org(tmp_path, {**org_doc(tmp_path), "projects": {}})
    assert cli.main(["new", "z", "--role", "hunter"]) == 0
    assert creates(state)[0]["project"] == "shiftlead"
    state["calls"].clear()
    (tmp_path / "loose").mkdir()
    assert cli.main(["new", "w", "-d", str(tmp_path / "loose")]) == 0
    assert creates(state)[0]["project"] == ""
    with pytest.raises(SystemExit):
        cli.main(["new", "v", "--project", "ao"])  # an unknown flag


# ── TD-042: a brief describes the job, not the run ────────────────────────────────────────────

BRIEFS = Path(__file__).parents[1] / "src" / "shiftlead" / "briefs"
REPO_BRIEFS = Path(__file__).parents[1] / "docs" / "briefs"


def test_the_packaged_brief_templates_name_no_run_and_no_clock():
    """Design §4.9 `brief:`: the templates `ao team start` hands out must be repeatable.

    The first real `ao team start ao-grind` brought up two sessions whose brief told them to stop
    at a time that had already passed, and one did — within 62 seconds it read its lane, found
    every item merged and stopped taking work. These are the files that would do it again.
    """
    templates = sorted(BRIEFS.glob("*.md"))
    assert templates, "no packaged brief templates found"
    for t in templates:
        assert not teams.unrepeatable(t.read_text()), f"{t.name} is written for one run"


def test_the_repos_own_briefs_name_no_run_and_no_clock():
    """The same rule for `docs/briefs/`, which is where a repo keeps the briefs its teams name."""
    briefs = sorted(REPO_BRIEFS.glob("*.md"))
    assert briefs, "no briefs found under docs/briefs/"
    for b in briefs:
        assert not teams.unrepeatable(b.read_text()), f"{b.name} is written for one run"


def test_a_dated_adr_link_is_not_a_run_and_a_fenced_example_is_not_a_clock():
    """The warning has to be worth reading. A bare date is deliberately not a marker — briefs cite
    dated ADRs and say what was true on a day — and a clock inside a fenced example is an example."""
    assert teams.unrepeatable("see [ADR](decisions/2026-09-12-orchestrator-membership-prior-art.md)") == []
    assert teams.unrepeatable("Since 2026-09-13 the grant is only half the rule.") == []
    assert teams.unrepeatable("```\nao until 05:30\n```") == []
    # the two shapes that actually broke a start, both from the briefs of 2026-09-11
    assert teams.unrepeatable("started 2026-09-11 17:15 MDT (run 5)")
    assert teams.unrepeatable("**Stop when the list is done, or at 05:30 MDT on 2026-09-12**")


@pytest.mark.first_shape
def test_a_team_start_says_when_a_brief_names_one_run_and_starts_it_anyway(world, capsys):
    """A warning, never a refusal: the team starts, and the finding names the session and the line."""
    tmp_path, state = world
    (tmp_path / "shiftlead" / "docs").mkdir()
    (tmp_path / "shiftlead" / "docs" / "b.md").write_text("You are a worker.\n\nStop at 05:30 on 2026-09-12 (run 5).\n")
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][0]["brief"] = "docs/b.md"
    write_org(tmp_path, doc)

    assert cli.main(["team", "start", "ao-grind"]) == 0  # started, not refused
    assert len(creates(state)) == 4  # the whole team started
    err = capsys.readouterr().err
    # the line is the handed-over brief's: the supplement sits inside the template now (TD-114)
    assert re.search(r"grind-1, grind-2: the brief names one run — line \d+", err) and "TD-042" in err
    assert "a clock time" in err and "a run number" in err


def test_an_unclosed_fence_does_not_hide_the_rest_of_the_brief():
    """A brief with an unterminated ``` would put every line after it out of reach, so a stale stop
    time below a typo'd fence would never be found (review of PR #139)."""
    assert teams.unrepeatable("```\nan example\n\nStop at 05:30 on 2026-09-12.\n")
    # a *closed* fence still hides its example
    assert teams.unrepeatable("```\nao until 05:30\n```\n\nplain prose\n") == []


def test_a_shell_redirect_is_not_a_run_number():
    """`pdm run test 2>&1` is a command, not a fifth run (review of PR #139)."""
    assert teams.unrepeatable("Loop: `pdm run test 2>&1 | tee log`, then `pdm run lint 2>&1`.") == []
    assert teams.unrepeatable("this is run 2 of the night")


@pytest.mark.first_shape
def test_a_partial_start_still_says_the_brief_names_one_run(world, capsys, monkeypatch):
    """The sessions that *did* start are running on that brief, so the warning matters here most."""
    tmp_path, state = world
    (tmp_path / "shiftlead" / "docs").mkdir()
    (tmp_path / "shiftlead" / "docs" / "b.md").write_text("Stop at 05:30 on 2026-09-12 (run 5).\n")
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"][0]["brief"] = "docs/b.md"
    write_org(tmp_path, doc)

    real = cli.call_sync
    calls = {"n": 0}

    def flaky(method, **params):
        if method == "create":
            calls["n"] += 1
            if calls["n"] == 3:
                raise RuntimeError("host went away")
        return real(method, **params)

    monkeypatch.setattr(cli, "call_sync", flaky)
    assert cli.main(["team", "start", "ao-grind"]) == 1
    err = capsys.readouterr().err
    assert "already started" in err
    assert "TD-042" in err and "a clock time" in err

    # a techlead seat without its primer (§4.9b) is said on this path too (review of PR #370)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao"}
    write_org(tmp_path, doc)
    state["sessions"].clear()
    calls["n"] = 0
    assert cli.main(["team", "start", "ao-grind"]) == 1
    assert "has no `context:`" in capsys.readouterr().err


@pytest.mark.first_shape
def test_on_a_node_the_org_lives_on_the_home_and_status_says_what_the_listing_is(world, capsys):
    """Design §4.4a, TD-057 step 2: `org.yml` lives on the home, so a node reads no local copy; and
    what `ao status` shows there is this host's sessions only, labelled — on stderr, so `--json`
    stays the records.

    From TD-084 the line no longer says *offline … unreachable* on every node: this fixture's stub
    agent answers no `host`, so the link state cannot be read, and **not knowing is not knowing it
    is down**. What is always true is still said."""
    tmp_path, state = world
    (tmp_path / "home" / "hosts.yml").write_text("home: elsewhere\n")  # this host is `kmaster` (the fixture)
    assert cli.main(["team", "start", "ao-grind"]) == 1
    err = capsys.readouterr().err
    assert "the org lives on elsewhere (home)" in err and not creates(state)
    assert cli.main(["status", "--json"]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "[]" and "node of elsewhere" in out.err
    assert "this host's sessions only" in out.err and "the org and your mail are at the home" in out.err
    assert "is not known" in out.err and "unreachable" not in out.err  # it was never asked


# ── ao focus on a container node's session (design §4.4a "Reach", TD-057 3c.5) ───────────────


def test_focus_on_a_container_nodes_session_runs_docker_exec_and_a_machine_nodes_the_link(world, capsys, monkeypatch):
    tmp_path, state = world
    records = {
        "ao-repo-w@cm": {
            "id": "ao-repo-w@cm",
            "state": "working",
            "host": "cm",
            "host_link": {"up": True, "reach": {"container": "abc123def456", "user": "developer"}},
        },
        "ao-repo-l@laptop": {"id": "ao-repo-l@laptop", "state": "working", "host": "laptop", "host_link": {"up": True}},
    }
    monkeypatch.setattr(cli, "call_sync", lambda method, **p: records[p["id"]] if method == "get" else None)
    monkeypatch.setattr("sessionorc.containers.container_nodes", lambda: {"cm": None})
    assert cli.main(["--json", "focus", "ao-repo-w@cm"]) == 0
    argv = json.loads(capsys.readouterr().out)["attach"]
    assert argv[:6] == ["docker", "exec", "-u", "developer", "-it", "abc123def456"] and argv[6:9] == [
        "tmux",
        "attach",
        "-t",
    ]
    assert argv[9] == "=ao-repo-w:"
    assert cli.main(["--json", "focus", "ao-repo-l@laptop"]) == 0  # a machine node's: over its link
    assert json.loads(capsys.readouterr().out)["attach"] == ["ao", "focus", "ao-repo-l@laptop"]


# ── `ao team --skill`: the recipe for standing a team up (TD-067) ────────────────────────────────


@pytest.mark.unit
def test_ao_team_skill_prints_the_recipe_without_an_agent_and_exits(capsys):
    """TD-067: Paul's most likely cadence is telling a Claude session *stand up a grind team for
    repo X*, and until now that session had to read design.md and guess. `ao team --skill` prints
    the recipe and exits **during parsing** — so it needs no host agent, and no `action`, even
    though `team`'s subcommand is `required=True`. That last part is the whole reason it is an
    `argparse.Action` rather than a subcommand of its own."""
    from shiftlead import cli as climod

    with pytest.raises(SystemExit) as e:
        climod.main(["team", "--skill"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("---\nname: ao-team\n")  # front matter, as `ao --skill` has
    # every command the recipe tells someone to run, and every key it tells them to write
    for must in (
        "ao team start",
        "ao team status",
        "ao team stop",
        "ao team list",
        "ao roles",
        "ao host up",
        "ao status -v",
        "org.yml",
        ".shiftlead.yml",
        "projects:",
        "members:",
        "manager: {role: person}",  # the form the loader accepts — the bare string is refused
        "--close",
    ):
        assert must in out, must
    # it is the other half of the pair, and says so rather than repeating it
    assert "ao --skill" in out and "design §4.9" in out


@pytest.mark.unit
def test_the_recipe_ships_in_the_package_so_it_prints_where_there_is_no_checkout():
    """It has to print inside a container node, which has no checkout of this repo — so it lives
    beside `skill.md` in the package (`includes` in pyproject covers `src/shiftlead`), and there is
    **no copy under docs/** to drift from it. The README points at it instead."""
    import pathlib

    from shiftlead.cli import team_skill_text

    root = pathlib.Path(__file__).parents[1]
    assert (root / "src/shiftlead/team_skill.md").is_file()
    assert not list((root / "docs").rglob("stand-up-a-team.md"))
    assert team_skill_text() == (root / "src/shiftlead/team_skill.md").read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "ao team --skill" in readme and "## Stand up a team" in readme
    # and the older document says which one case it still owns
    briefs = (root / "docs/briefs/README.md").read_text(encoding="utf-8")
    assert "ao team --skill" in briefs and "launched by hand" in briefs


@pytest.mark.unit
def test_every_yaml_block_in_the_recipe_is_read_by_the_loader_it_claims(tmp_path, monkeypatch):
    """The failure a guide dies of is a key that was never real. The recipe's `org.yml` block is
    fed to the loader it names, and its `.shiftlead.yml` block to `repoconfig`, so a key either
    round-trips or this test says which one did not."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    import importlib

    import yaml

    from shiftlead import org as orgmod
    from shiftlead import repoconfig

    importlib.reload(orgmod)
    org_yml = {
        "projects": {"contractmatch": {"repos": {"contractmatch": {"kmaster": "~/contractmatch"}}}},
        "teams": {
            "cm-grind": {
                "repo": "contractmatch",
                "host": "contractmatch",
                "manager": {"role": "manager", "name": "manager-cm"},
                "members": [{"role": "grinder", "count": 2, "name": "grinder-cm", "lane": "free-pick"}],
            }
        },
    }
    (tmp_path / "org.yml").write_text(yaml.safe_dump(org_yml))
    org = orgmod.load()
    team = org.teams["cm-grind"]
    assert team.host == "contractmatch" and team.manager.name == "manager-cm"
    assert team.members[0].names() == ["grinder-cm-1", "grinder-cm-2"]  # the prefix rule the recipe states
    assert org.checkout("contractmatch", "kmaster") is not None

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".shiftlead.yml").write_text(
        "roles:\n"
        "  grinder: {brief: docs/briefs/grinder.md, lane: free-pick, profile: grind, icon: wrench}\n"
        "  manager: {brief: docs/briefs/manager.md, grants: [control]}\n"
        "controllers: [manager-cm]\n"
        "ledger: docs/technical_debt.md\n"
    )
    cfg = repoconfig.discover(repo)
    assert cfg.controllers == ["manager-cm"] and cfg.ledger == "docs/technical_debt.md"
    got = {r.name: r for r in repoconfig.roles(cfg)}
    assert got["grinder"].profile == "grind" and got["grinder"].icon == "wrench"
    assert got["manager"].grants == ["control"]
    # and the built-in roles the recipe's table names all resolve
    for name in ("manager", "grinder", "hunter", "plain"):
        assert name in got, name


@pytest.mark.unit
def test_the_recipe_does_not_tell_anyone_to_write_what_the_loader_refuses(tmp_path, monkeypatch):
    """The failure a guide dies of, second kind: a shape the recipe presents as working that the code
    refuses. `{team: other-team}` once parsed and was refused only at `start`, and the first draft of
    this file told people to use it (fact-check of PR #302); since TD-775 the loader refuses it by name
    (no team holds another, design §4.9 *Teams*).

    So the recipe is held to the loader: where it names a shape that does not work it says so."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    import importlib

    import yaml

    from shiftlead import org as orgmod
    from shiftlead.cli import team_skill_text

    importlib.reload(orgmod)
    (tmp_path / "org.yml").write_text(
        yaml.safe_dump({
            "projects": {"p": {"repos": {"r": {"h": str(tmp_path)}}}},
            "teams": {
                "outer": {"repo": "r", "manager": {"role": "manager"}, "members": [{"team": "inner"}]},
                "inner": {"repo": "r", "manager": {"role": "manager"}, "members": [{"role": "grinder"}]},
            },
        })
    )  # fmt: skip
    with pytest.raises(ValueError, match=r"teams\.outer\.members\[0\]\.team: no team holds another"):
        orgmod.load()  # the loader refuses it by name

    # so the recipe says exactly that, rather than presenting it as a feature
    text = team_skill_text()
    assert "**`{team: other-team}` is refused when the file is read**" in text
    assert "no team holds another" in text


def test_the_recipe_covers_a_repos_first_team():
    """TD-683: a repo's own session standing up its first team is told to check the repo first
    (`ao doctor repos`, and that an unserved repo gets no team, TD-1011), what a repo with an empty
    ledger runs, that a public repo's team goes in `org.yml`, and the closing rules are for any tool's
    agent, not Claude's alone."""
    from shiftlead.cli import team_skill_text
    from shiftlead.repoconfig import PRESETS

    text = team_skill_text()
    step = text[text.index("## 0b. Is the repo ready?") : text.index("# Part A — a switched home")]
    assert "ao doctor repos" in step and "`ao team start` refuses it" in step and " init" not in step
    assert "**A repo with little or no work**" in text and "--anyway" in text
    # no anchor seat (§4.9b *No anchor seat*, TD-757): the recipe says none, and no preset is one
    assert "anchor" not in PRESETS and "anchor seat" not in text
    assert "**A public repo's team goes in `org.yml`**" in text
    assert "## For an agent session told to do this" in text and "Claude session" not in text


def test_the_recipe_and_every_template_agree_on_the_supplement_slot():
    """TD-114 / TD-113 (c): the recipe tells a repo its brief is filled under *This repo's rules*;
    every built-in template must carry that section and its `{repo}` slot, or the recipe lies."""
    from importlib import resources

    from shiftlead import repoconfig
    from shiftlead.cli import team_skill_text

    assert "*This repo's rules*" in team_skill_text() and "### A repo's brief" in team_skill_text()
    for preset in repoconfig.PRESETS.values():
        if preset["brief"]:
            text = resources.files("shiftlead").joinpath("briefs", preset["brief"]).read_text(encoding="utf-8")
            assert "## This repo's rules" in text and "{repo}" in text, preset["brief"]


def test_the_recipes_list_of_repo_file_keys_is_the_loaders(tmp_path):
    """TD-113 (b): the recipe lists the keys `.shiftlead.yml` takes, so a second repo does not learn
    them from samscrape's files. Each it names is accepted by `repoconfig._apply`, `projects` —
    which it says is never one — is refused, and the list is the whole of what the loader takes."""
    import re

    from shiftlead import repoconfig
    from shiftlead.cli import team_skill_text

    text = team_skill_text()
    para = text[text.index("`.shiftlead.yml` takes these keys") :].split("\n\n")[0]
    named = set(re.findall(r"`(\w+)`", para)) - {"projects"}
    accepted = {
        "ledger": "docs/technical_debt.md",
        "unattended": {},
        "roles": {},
        "controllers": [],
        "ready_when": [],
        "commands": [],
        "teams": {},
        "promote": {"run": "scripts/promote.sh", "check": "scripts/live_sha.sh"},
        "gate": "python3 scripts/check_cadence.py --pr {pr} --json",
        "worktree_setup": "scripts/hydrate_worktree.sh",
        "board": "docs/user_attention.md",
        "held": ["src/sessionorc/**"],
        "about": "What this repo is",
        "settle": {"design-first": "10m"},
        "flows": {"design-wise": {"audits": {"docs-audit": {"touching": ["src/**"]}}}},
    }
    assert named == set(accepted)
    for key, value in accepted.items():
        repoconfig._apply(repoconfig.RepoConfig(root=tmp_path), key, value, tmp_path / ".shiftlead.yml")
    for key in ("projects", *repoconfig.RETIRED):  # TD-149 (1): the retired keys are refused too
        with pytest.raises(ValueError, match="is not a `.shiftlead.yml` key"):
            repoconfig._apply(repoconfig.RepoConfig(root=tmp_path), key, {}, tmp_path / ".shiftlead.yml")
    src = Path(repoconfig.__file__).read_text(encoding="utf-8")
    body = src[src.index("def _apply(") : src.index("def _mapping(")]
    # nothing the loader takes is left out; `anchor` is there only to pass `anchor: false` over (§5, TD-757)
    assert set(re.findall(r'"(\w+)"', body)) == {*accepted, "anchor"}
    repoconfig._apply(repoconfig.RepoConfig(root=tmp_path), "anchor", False, tmp_path / ".shiftlead.yml")


@pytest.mark.first_shape
def test_a_techlead_seat_starts_under_the_manager_and_every_brief_names_it(world, capsys, monkeypatch):
    """TD-075 step 1, design §4.9b *The seat*: a definition's `techlead:` starts after the manager
    and before the members, as the `techlead` preset — no lane, no grants — with the manager as its
    controller, and `{techlead}` in every brief is the id it takes, worked out before anything was
    created. A team without a seat reads `none`. Should the seat come up under another id, the
    start says so; `ao team list` names the seat."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao", "profile": "paul"}
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["team", "start", "ao-grind"]) == 0
    made = creates(state)
    assert [p["name"] for p in made] == ["orc-ao", "techlead-ao", "grind-1", "grind-2", "hunt"]
    seat = made[1]
    assert seat["role"] == "techlead" and seat["capabilities"] == [] and seat["lane"] == []
    assert seat["controllers"] == ["ao-shiftlead-orc-ao"] and seat["team"] == "ao-grind"
    assert seat["profile"] == "paul" and "**techlead**" in seat["prompt"]
    for p in (made[0], *made[2:]):
        assert "`ao-shiftlead-techlead-ao`" in p["prompt"] and "{techlead}" not in p["prompt"]
    out = capsys.readouterr()
    assert "ao-shiftlead-techlead-ao  techlead techlead" in out.out and "stale tmux" not in out.err
    assert cli.main(["team", "list"]) == 0
    assert "techlead: techlead-ao" in capsys.readouterr().out

    # the seat came up under another id: the start stands and says so
    state["sessions"].clear()
    state["calls"].clear()
    real = cli.call_sync

    def suffixed(method, **params):
        rec = real(method, **params)
        if method == "create" and params["name"] == "techlead-ao":
            rec["id"] += "-2"
        return rec

    monkeypatch.setattr(cli, "call_sync", suffixed)
    assert cli.main(["team", "start", "ao-grind"]) == 0
    err = capsys.readouterr().err
    assert "started as ao-shiftlead-techlead-ao-2, but the briefs name ao-shiftlead-techlead-ao" in err

    # no seat: every brief says `none`, and nothing is started for it
    monkeypatch.setattr(cli, "call_sync", real)
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(org_doc(tmp_path)))
    state["sessions"].clear()
    state["calls"].clear()
    assert cli.main(["team", "start", "ao-grind"]) == 0
    made = creates(state)
    assert "techlead" not in [p["role"] for p in made]
    assert all("techlead is `none`" in p["prompt"] for p in made)


@pytest.mark.first_shape
def test_every_members_brief_names_its_manager(world, capsys, monkeypatch):
    """TD-113 (a): `{manager}` in a brief is the id the team's manager takes, worked out before
    anything is created as `{techlead}` is, so a grinder's `done` line goes to it without reading
    `under:` off its own record. Should the manager come up under another id the start says so; a
    team a person leads, and a session started by hand, read `none`."""
    tmp_path, state = world
    assert cli.main(["team", "start", "ao-grind"]) == 0
    made = creates(state)
    grinders = [p for p in made if p["role"] == "grinder"]
    assert len(grinders) == 2
    for p in grinders:
        assert "Your manager is `ao-shiftlead-orc-ao` (" in p["prompt"] and "{manager}" not in p["prompt"]
    assert "manager started as" not in capsys.readouterr().err

    # the manager came up under another id: the start stands and says so
    state["sessions"].clear()
    state["calls"].clear()
    real = cli.call_sync

    def suffixed(method, **params):
        rec = real(method, **params)
        if method == "create" and params["name"] == "orc-ao":
            rec["id"] += "-2"
        return rec

    monkeypatch.setattr(cli, "call_sync", suffixed)
    assert cli.main(["team", "start", "ao-grind"]) == 0
    assert "manager started as ao-shiftlead-orc-ao-2, but the members' briefs name ao-shiftlead-orc-ao" in (
        capsys.readouterr().err
    )

    # a person leads: `none`, and the brief says what that means
    monkeypatch.setattr(cli, "call_sync", real)
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["manager"] = {"role": "person"}
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    state["sessions"].clear()
    state["calls"].clear()
    assert cli.main(["team", "start", "ao-grind"]) == 0
    for p in creates(state):
        assert "{manager}" not in p["prompt"]
        if p["role"] == "grinder":
            assert "Your manager is `none` (where it reads `none`, a person leads your team)" in p["prompt"]


@pytest.mark.first_shape
def test_a_techlead_seat_reads_its_primer_first_and_the_start_warns_without_one(world, capsys):
    """TD-075 step 1b, design §4.9b *Its standing context*: `context:` on the seat is its primer —
    a path in its home checkout, filled into the seat's brief as `{context}` — and `ao team start`
    says so, and starts anyway, when the seat has none or the file is not there."""
    tmp_path, state = world
    primer = tmp_path / "shiftlead" / "docs" / "primer.md"
    primer.parent.mkdir(parents=True, exist_ok=True)
    primer.write_text("# primer\n")
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao", "context": "docs/primer.md"}
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["team", "start", "ao-grind"]) == 0
    seat = next(p for p in creates(state) if p["role"] == "techlead")
    assert "`docs/primer.md`" in seat["prompt"] and "{context}" not in seat["prompt"]
    assert "primer" not in capsys.readouterr().err  # there, so nothing is said

    for context, said in ((None, "has no `context:`"), ("docs/gone.md", "docs/gone.md is not in")):
        doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao", **({"context": context} if context else {})}
        (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
        state["sessions"].clear()
        state["calls"].clear()
        assert cli.main(["team", "start", "ao-grind"]) == 0  # said, and the team started
        assert said in capsys.readouterr().err
        assert [p["name"] for p in creates(state)] == ["orc-ao", "techlead-ao", "grind-1", "grind-2", "hunt"]
        seat = next(p for p in creates(state) if p["role"] == "techlead")
        assert f"`{context or 'none'}`" in seat["prompt"]  # as written; `none` sends it to the repo's map


def test_the_techlead_seat_is_not_counted_when_a_team_winds_down(world):
    """TD-075 step 4, design §4.9b *A seat is empty or filled — never finished*: a team whose members
    all declared reads *wound down* although its techlead never did — the seat is known by the name
    its definition gives it, not by a role badge (§9 invariant 9). Without a seat, one member that
    never declared still means the team stopped for another reason."""

    tmp_path, state = world
    done = {"at": "2026-09-21T06:00:00Z", "why": "nothing left"}
    sessions = [
        {"id": "a", "name": "grind-1", "team": "ao-grind", "state": "exited", "out_of_work": done},
        {"id": "b", "name": "techlead-ao", "team": "ao-grind", "state": "exited", "out_of_work": None},
    ]
    assert teamrun.wound_down(sessions) is None
    assert teamrun.wound_down(sessions, {"techlead-ao"}) == "2026-09-21T06:00:00Z"
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao"}
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    org = cli._org_here()
    (row,) = teamrun.rows(org, sessions)
    assert row["wound_down"] == "2026-09-21T06:00:00Z" and row["techlead"] == "techlead-ao"
    # a seat that came up suffixed (a stale tmux session held its id) is still the seat; a member
    # whose definition name only looks like one is never taken for it (review of PR #350)
    sessions[1]["name"] = "techlead-ao-2"
    assert teamrun.rows(org, sessions)[0]["wound_down"] == "2026-09-21T06:00:00Z"
    doc["teams"]["ao-grind"]["members"].append({"role": "grinder", "name": "techlead-ao-3"})
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    org = cli._org_here()
    assert teamrun.seat_names(org.teams["ao-grind"], [*sessions, {"name": "techlead-ao-3"}]) == {"techlead-ao-2"}
    # the page's *on call* keys on the same rule, by id, and only under the team's own badge (TD-097)
    other = {"id": "c", "name": "techlead-ao", "team": "other", "state": "exited"}
    assert teamrun.seat_ids(org, [*sessions, {"id": "d", "name": "techlead-ao-3", "team": "ao-grind"}, other]) == {
        "b": "comes on the next question"
    }


@pytest.mark.first_shape
def test_a_seat_with_a_trigger_starts_with_the_team_and_is_a_seat_everywhere(world, capsys):
    """TD-098 step 1, design §4.9b *Seats with a trigger*: each of `seats:` starts with the team,
    after the techlead and before the members, under the manager and with no grants whatever its
    role holds; `ao team list` carries the triggers the manager fills them by; and a seat is a seat
    wherever the techlead is one — not counted in a wind-down, and *on call* on the page with its
    own words."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao"}
    doc["teams"]["ao-grind"]["seats"] = [
        {"name": "audit-ao", "role": "manager-ish", "trigger": {"prs": 10}},
    ]
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["team", "start", "ao-grind"]) != 0  # an unknown role stops the start, as a member's does
    assert creates(state) == []
    capsys.readouterr()
    doc["teams"]["ao-grind"]["seats"] = [
        {"name": "audit-ao", "role": "manager", "trigger": {"prs": 10}},
    ]
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["team", "start", "ao-grind"]) != 0  # the manager role is refused as a seat's
    assert "not a seat's role" in capsys.readouterr().err
    doc["teams"]["ao-grind"]["seats"] = [{"name": "audit-ao", "role": "hunter", "trigger": {"every": "6h"}}]
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["team", "start", "ao-grind"]) != 0  # a hunter is a worker, and a seat takes a seat role (§4.9c)
    assert "a seat takes a seat role, and 'hunter' is a worker" in capsys.readouterr().err
    doc["teams"]["ao-grind"]["seats"] = [{"name": "audit-ao", "role": "auditor", "trigger": {"every": "6h"}}]
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["team", "start", "ao-grind"]) == 0
    made = creates(state)
    assert [p["name"] for p in made] == ["orc-ao", "techlead-ao", "audit-ao", "grind-1", "grind-2", "hunt"]
    assert all(p["supervised"] is True for p in made)  # every session a team start creates (§6, TD-103)
    # a seat says so on its record, with its trigger, so no crash restart acts on one (§6 rule 1)
    seats = {p["name"]: p.get("seat") for p in made}
    assert seats["techlead-ao"] == {"trigger": "asks", "tags": True}
    assert seats["audit-ao"]["trigger"] == "every" and seats["audit-ao"]["after"]  # as the definition gives it
    assert seats["orc-ao"] == {"trigger": "team"}  # the manager, on call by default (§4.9 `on_call`, TD-259)
    assert all(seats[n] is None for n in ("grind-1", "grind-2", "hunt"))  # never sent unset
    audit = made[2]
    # no lane, whatever its role's: a seat's area is its brief's
    assert audit["role"] == "auditor" and audit["capabilities"] == [] and audit["lane"] == []
    assert "(none given)" in audit["prompt"]
    assert audit["controllers"] == ["ao-shiftlead-orc-ao"] and audit["team"] == "ao-grind"
    assert "`ao-shiftlead-techlead-ao`" in audit["prompt"]
    assert "ao-shiftlead-audit-ao  seat auditor" in capsys.readouterr().out
    assert cli.main(["team", "list", "--json"]) == 0
    (row,) = json.loads(capsys.readouterr().out)["teams"]
    assert row["seats"] == [{"name": "audit-ao", "role": "auditor", "trigger": "every", "after": "6h"}]
    org = cli._org_here()
    done = {"at": "2026-09-21T06:00:00Z", "why": "nothing left"}
    sessions = [
        {"id": "a", "name": "grind-1", "team": "ao-grind", "state": "exited", "out_of_work": done},
        {"id": "b", "name": "techlead-ao", "team": "ao-grind", "state": "exited"},
        {"id": "c", "name": "audit-ao-2", "team": "ao-grind", "state": "exited"},
    ]
    assert teamrun.seat_names(org.teams["ao-grind"], sessions) == {"techlead-ao", "audit-ao-2"}
    assert teamrun.rows(org, sessions)[0]["wound_down"] == "2026-09-21T06:00:00Z"
    assert teamrun.seat_ids(org, sessions) == {"b": "comes on the next question", "c": "runs every 6h"}


@pytest.mark.first_shape
def test_a_sweeper_seat_starts_with_the_built_in_brief_and_its_swept_trigger(world, capsys):
    """TD-1090, design §4.9b *The sweep*: one `seats:` line with no `brief:` starts a seat on the built-in
    `sweeper.md`, its record carrying `{trigger: swept, after}`, no lane and no grants."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["seats"] = [{"name": "sweep-ao-1", "role": "sweeper", "trigger": {"swept": "7d"}}]
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["team", "start", "ao-grind"]) == 0
    (sweep,) = [p for p in creates(state) if p["name"] == "sweep-ao-1"]
    assert sweep["seat"] == {"trigger": "swept", "after": "7d"}
    assert sweep["role"] == "sweeper" and sweep["capabilities"] == [] and sweep["lane"] == []
    assert sweep["prompt"].startswith("You are a **sweeper**")
    assert "`agent-cadence path procedures/stranded-work.md`" in sweep["prompt"]
    capsys.readouterr()
    org = cli._org_here()
    gone = [{"id": "s", "name": "sweep-ao-1", "team": "ao-grind", "state": "exited"}]
    assert teamrun.seat_ids(org, gone) == {"s": "sweeps when unswept 7 d"}


@pytest.mark.first_shape
def test_a_fact_checker_seat_starts_on_the_built_in_brief_filled_by_an_ask(world, capsys):
    """TD-1212, design §4.9b *The fact-check*: one `seats:` line `{role: fact-checker, profile, trigger: asks}`
    starts a seat on the built-in `fact-checker.md`, no lane and no grants, its brief saying what the seat does:
    reads the head by refs, re-derives each claim, writes nothing, replies with the cadence's line naming its
    model, answers only open asks, and declares nothing."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["seats"] = [
        {"name": "fact-check-ao-1", "role": "fact-checker", "profile": "org-grind", "trigger": "asks"}
    ]
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["team", "start", "ao-grind"]) == 0
    capsys.readouterr()
    org = cli._org_here()
    (seat,) = org.teams["ao-grind"].seats
    assert (seat.role, seat.trigger, seat.brief) == ("fact-checker", "asks", None)
    (made,) = [p for p in creates(state) if p["name"] == "fact-check-ao-1"]
    assert made["role"] == "fact-checker" and made["capabilities"] == [] and made["lane"] == []
    assert made["profile"] == "org-grind" and made["seat"] == {"trigger": "asks"}
    gone = [{"id": "f", "name": "fact-check-ao-1", "team": "ao-grind", "state": "exited"}]
    assert teamrun.seat_ids(org, gone) == {"f": "comes on the next question"}
    prompt = made["prompt"]
    assert prompt.startswith("You are a **fact-checker**")
    for rule in (
        "`ao inbox` (text, never with an option: its text holds every field this brief reads) — every open ask,",
        "**An ask that is not a fact-check**",
        "**Answer only an open ask.**",
        "closed (`expired`)",
        "`git show <sha>:<path>` and `git diff origin/<default>...<sha>`",
        "never read the author's worktree",
        "the verdict is `BLOCK`, with that as its one finding",
        "**Re-derive each claim**",
        "post nothing on the PR",
        "run no `ao` command but `ao inbox` and `ao reply`",
        "`ao reply <id> '…'`",
        "carries entry",
        "asks nobody a question",
        "`cadence-review: SHIP|BLOCK · <adapter>/<model> · docs · <n> findings`",
        "is what `ao inbox` prints under its count, *your model: …*, used unchanged",
        "run no command of your own to read it",
        "it is `<adapter>/default`",
        "the claim, where it bites (file:line), and what the repo says",
        "**You declare nothing**",
    ):
        assert rule in prompt, rule
    assert "ao --skill" not in prompt and "ao doing" not in prompt  # its `ao` is `inbox` and `reply` alone
    for slot in ("{repo}", "{flow}", "{stage}", "{techlead}", "{lane}"):
        assert slot not in prompt, slot


@pytest.mark.first_shape
def test_the_sweep_switch_gives_a_started_team_its_sweeper_seat(world, capsys):
    """TD-1091, design §4.9b *The switch*: while the Settings switch is on, `ao team start` adds a seat
    `sweep-<team>`, role `sweeper`, the built-in brief and the switch's profile, its mark `{trigger: swept,
    after: <every>, by: settings}` — none with the switch off, when the definition has a sweeper of its
    own, or when the team's repo is off; a switch it cannot read gives none, and the start says so."""
    tmp_path, state = world

    def start() -> list[dict]:
        state["calls"].clear()
        state["sessions"].clear()
        assert cli.main(["team", "start", "ao-grind"]) == 0
        return [p for p in creates(state) if p["name"] == "sweep-ao-grind"]

    assert start() == [], "off when absent"
    assert ("sweep_switch", {}) in state["calls"], "a start reads the switch"
    state["sweep"] = {"on": True, "every": "5d", "profile": "org-grind", "off": []}
    (sweep,) = start()
    assert sweep["seat"] == {"trigger": "swept", "after": "5d", "by": "settings"}
    assert sweep["role"] == "sweeper" and sweep["profile"] == "org-grind"
    assert sweep["capabilities"] == [] and sweep["lane"] == []
    assert sweep["prompt"].startswith("You are a **sweeper**")
    org = cli._org_here()
    gone = [{"id": "s", "name": "sweep-ao-grind", "team": "ao-grind", "state": "exited", "seat": sweep["seat"]}]
    assert teamrun.seat_ids(org, gone) == {"s": "sweeps when unswept 5 d"}, "a seat by its mark"
    state["sweep"] = {"on": True, "every": "7d", "off": ["shiftlead"]}
    assert start() == [], "the team's repo is off"
    state["sweep"] = {"on": True, "every": "7d", "off": []}
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["seats"] = [{"name": "sweep-ao-1", "role": "sweeper", "trigger": {"swept": "7d"}}]
    write_org(tmp_path, doc)
    assert start() == [], "the definition's own sweeper wins"
    write_org(tmp_path, org_doc(tmp_path))
    capsys.readouterr()
    state["sweep"] = cli.AgentError("unknown method 'sweep_switch'")
    assert start() == []
    assert "sweep: the switch not read — no sweep seat" in capsys.readouterr().err


@pytest.mark.first_shape
def test_every_unattended_member_carries_the_usage_gates_two_texts(world):
    """Design §6 *Usage gate* (TD-100 slice 2): the host agent types the record's `pause_prompt` and
    `resume_prompt`, so a team's unattended members get both at create, in `shiftlead.teams`' words."""
    from shiftlead import teams

    _tmp, state = world
    assert cli.main(["team", "start", "ao-grind"]) == 0
    for p in creates(state):
        want = teams.gate_prompts(p["unattended"])
        assert {k: p.get(k) for k in want} == want and ("pause_prompt" in p) == bool(p["unattended"])
    assert any(p["unattended"] for p in creates(state))


# ── Members… (design §4.9 *Add or remove a member from the team card*, TD-163, built by TD-172) ──


def _flow_org(tmp_path, *, off: bool = False):
    """The world's org, its member entries one line each — the shape the card can edit. `off`: the team
    written `max: off`, so `grind-3` is no extra's name and Add member may write it (§4.9 *Names, the size and
    the ceiling*)."""
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(org_doc(tmp_path), default_flow_style=None))
    if off:
        (tmp_path / "home" / "settings.yml").write_text("teams: {ao-grind: {max: 'off'}}\n")
    return tmp_path / "home" / "org.yml"


def test_members_on_a_stopped_team_edit_the_definition_only(world):
    tmp_path, state = world
    path = _flow_org(tmp_path, off=True)
    v = teamrun.members_view(orgmod.load(path), "ao-grind", [])
    assert v["editable"] and not v["live"] and [e["role"] for e in v["members"]] == ["grinder", "hunter"]
    assert v["members"][0]["sessions"][1] == {"name": "grind-2", "id": "", "state": "not live"}
    got = teamrun.add_member(cli.call_sync, path, "ao-grind", HOST, role="grinder", member="grind-3")
    assert got["did"] == "added grind-3 (grinder)" and got["created"] == [] and "next Start" in got["text"]
    assert not creates(state)
    got = teamrun.remove_member(cli.call_sync, path, "ao-grind", index=1, role="hunter")
    assert got["did"] == "removed hunt" and got["wound_down"] == []
    assert [m.name for m in orgmod.load(path).teams["ao-grind"].members] == ["grind", "grind-3"]


@pytest.mark.first_shape
def test_a_live_add_of_a_role_the_current_flow_does_not_use_is_written_and_sits_out(world):
    """§4.5a Members dialog under flows (TD-309 slice 3a review): Add writes a designer while
    `build-review` is current, and says it sits out rather than starting it."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"].update(flows=["build-review", "td"], techlead={"name": "techlead-ao"})
    doc["teams"]["ao-grind"]["members"].append({"role": "designer", "name": "designer-ao"})
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc, default_flow_style=None))
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text("held: [src/sessionorc/**]\n")
    started(state)
    got = teamrun.add_member(cli.call_sync, tmp_path / "home" / "org.yml", "ao-grind", HOST, role="designer")
    assert got["created"] == [] and "sits out under build-review: not started" in got["text"]
    assert not creates(state)


@pytest.mark.first_shape
def test_a_live_add_reads_the_flow_the_person_picked(world):
    """§4.9c *What this replaces*, the first shape's "the person picks one": with `td` first and `build-review` picked
    in the home's
    `settings.yml`, Add sits a designer out as it does where `build-review` is first (review of #1066)."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"].update(flows=["td", "build-review"], techlead={"name": "techlead-ao"})
    doc["teams"]["ao-grind"]["members"].append({"role": "designer", "name": "designer-ao"})
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc, default_flow_style=None))
    (tmp_path / "shiftlead" / ".shiftlead.yml").write_text("held: [src/sessionorc/**]\n")
    (tmp_path / "home" / "settings.yml").write_text("teams: {ao-grind: {flow: build-review}}\n")
    started(state)
    got = teamrun.add_member(cli.call_sync, tmp_path / "home" / "org.yml", "ao-grind", HOST, role="designer")
    assert got["created"] == [] and "sits out under build-review: not started" in got["text"]


@pytest.mark.first_shape
def test_members_on_a_live_team_start_one_under_the_manager_and_wind_one_down(world):
    tmp_path, state = world
    path = _flow_org(tmp_path, off=True)
    started(state)
    got = teamrun.add_member(cli.call_sync, path, "ao-grind", HOST, role="grinder", member="grind-3")
    (made,) = got["created"]
    assert made["name"] == "grind-3" and made["controllers"] == ["ao-shiftlead-orc-ao"] and made["team"] == "ao-grind"
    assert [p["name"] for p in creates(state)] == ["grind-3"]  # the one member, not the team again
    state["calls"].clear()
    got = teamrun.remove_member(cli.call_sync, path, "ao-grind", index=2, role="grinder")
    assert got["did"] == "removed grind-3" and [w["name"] for w in got["wound_down"]] == ["grind-3"]
    # the sit-out form a removal from the definition takes (§4.9, TD-706): the home winds it down —
    # the wrap-up, never a kill — and marks it, so rule 8 never replays it
    acts = [(m, p) for m, p in state["calls"] if m in ("relaunch", "send", "kill")]
    assert acts == [("relaunch", {"id": "ao-shiftlead-grind-3", "sit_out": True, "dropped": True})]
    assert "grind-3 is wound down by the home" in got["text"]


@pytest.mark.first_shape
def test_remove_marks_an_ended_member_sat_out_and_says_a_refusal(world):
    """§4.5a *Members dialog: Remove* (TD-706): an ended member is marked sat out as it stands, so a
    start by the tick never brings it back; a refused mark leaves the file edited and says so."""
    tmp_path, state = world
    path = _flow_org(tmp_path)
    started(state)
    by = {s["name"]: s for s in state["sessions"]}
    by["hunt"]["state"] = "closed"
    got = teamrun.remove_member(cli.call_sync, path, "ao-grind", index=1, role="hunter")
    assert [p for m, p in state["calls"] if m == "relaunch"] == [
        {"id": "ao-shiftlead-hunt", "sit_out": True, "dropped": True}
    ]
    assert by["hunt"]["sit_out"] == {"at": "now", "dropped": True} and "hunt is marked sat out" in got["text"]
    # a counted line goes whole (TD-1165): each session it held is wound down or marked, a refusal said
    by["grind-2"]["state"] = "exited"
    state["refuse"] = {"ao-shiftlead-grind-2": "the link is down"}
    got = teamrun.remove_member(cli.call_sync, path, "ao-grind", index=0, role="grinder")
    assert got["did"] == "removed grind"
    assert [(w["name"], w["action"]) for w in got["wound_down"]] == [
        ("grind-1", "wrap-up sent"), ("grind-2", "refused: the link is down"),
    ]  # fmt: skip
    assert "grind-1 is wound down by the home" in got["text"]
    assert "grind-2 could not be marked sat out (the link is down)" in got["text"]


@pytest.mark.first_shape
def test_members_default_to_a_free_name_and_remove_of_a_duplicate_keeps_the_live_session(world):
    """TD-268: the dialog offers the next free name; a definition that already names a live member
    twice says so, and Remove on either line takes the line out without winding the session down."""
    tmp_path, state = world
    path = _flow_org(tmp_path)
    v = teamrun.members_view(orgmod.load(path), "ao-grind", [], ["grinder", "auditor"])
    # past each line's extras on its default ceiling (§4.9 *Names, the size and the ceiling*): grind-3, -4; hunt-2, -3
    assert v["next"] == {"grinder": "grind-5", "auditor": "auditor", "hunter": "hunt-4"} and v["twice"] == []
    started(state)
    with pytest.raises(ValueError, match="ao-grind already has hunt$"):
        teamrun.add_member(cli.call_sync, path, "ao-grind", HOST, role="hunter", member="hunt")
    assert not creates(state)
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["members"].append(dict(doc["teams"]["ao-grind"]["members"][1]))
    path.write_text(yaml.safe_dump(doc, default_flow_style=None))  # as the duplicate add of 2026-10-01 left it
    org = orgmod.load(path)
    assert [m.name for m in org.teams["ao-grind"].members] == ["grind", "hunt", "hunt"]
    v = teamrun.members_view(org, "ao-grind", state["sessions"])
    assert v["twice"] == ["hunt"] and [e["twice"] for e in v["members"]] == [False, True, True]
    state["calls"].clear()
    got = teamrun.remove_member(cli.call_sync, path, "ao-grind", index=2, role="hunter")
    assert got["wound_down"] == [] and "another entry still names hunt, so it runs on" in got["text"]
    assert not [m for m, _ in state["calls"] if m in ("send", "kill")]
    assert orgmod.load(path).teams["ao-grind"].twice_named() == []


@pytest.mark.first_shape
def test_members_refuse_a_repo_defined_team_and_a_held_name(world):
    tmp_path, state = world
    path = _flow_org(tmp_path, off=True)
    started(state)
    state["verdicts"]["grind-3"] = {"name": "grind-3", "verdict": "live", "holder": "ao-x"}
    with pytest.raises(teams.TeamError, match="grind-3 is held by a live session, so nothing was created"):
        teamrun.add_member(cli.call_sync, path, "ao-grind", HOST, role="grinder", member="grind-3")
    org = orgmod.merge_repo_teams(
        orgmod.load(path),
        tmp_path / "shiftlead",
        {"repo-team": {"manager": {"role": "manager"}, "members": [{"role": "grinder"}]}},
    )
    v = teamrun.members_view(org, "repo-team", [])
    assert not v["editable"] and v["note"] == "defined in shiftlead's .shiftlead.yml — changed by PR"
    # the edit itself refuses a repo's file, whatever path reaches it (TD-229 slice 4)
    repo_file = tmp_path / "shiftlead" / ".shiftlead.yml"
    repo_file.write_text("teams: {repo-team: {members: [{role: grinder}]}}\n")
    with pytest.raises(ValueError, match="changed by PR"):
        orgmod.edit_members(repo_file, "repo-team", add={"role": "grinder"})
    assert repo_file.read_text() == "teams: {repo-team: {members: [{role: grinder}]}}\n"


# ── a person in the team (design §4.9 *A person in the team*, TD-160 / TD-173) ─────────────────


def _reader_org(tmp_path, *, seat: bool = True) -> None:
    doc = org_doc(tmp_path)
    if seat:
        doc["teams"]["ao-grind"]["techlead"] = {"name": "tl-ao"}
    doc["roles"] = {
        "grinder": {"review": {"reader": "techlead", "held": ["src/sessionorc/**", "docs/briefs/**"]}},
        "hunter": {"review": {"reader": "techlead", "held": ["src/sessionorc/**", "tests/**"]}},
    }
    write_org(tmp_path, doc)


def test_team_review_is_the_union_of_the_member_roles_held_when_the_team_has_a_seat(world):
    tmp_path, _ = world
    _reader_org(tmp_path)
    org = orgmod.load()
    team = org.teams["ao-grind"]
    cfg = cli.repoconfig.discover(tmp_path / "shiftlead")
    got = teams.team_review(team, teams.team_roles(team, cfg, org.roles))
    assert got == {"reader": "techlead", "held": ["docs/briefs/**", "src/sessionorc/**", "tests/**"], "bound": "2h"}
    assert teams.team_review(team, {}) is None  # no member role holds a path: nothing is held
    _reader_org(tmp_path, seat=False)
    org = orgmod.load()
    assert teams.team_review(org.teams["ao-grind"], teams.team_roles(team, cfg, org.roles)) is None


@pytest.mark.first_shape
def test_new_with_a_team_takes_its_reader_and_its_live_manager(world, capsys):
    tmp_path, state = world
    _reader_org(tmp_path)
    state["sessions"].append({"id": "ao-shiftlead-orc-ao", "name": "orc-ao", "state": "idle", "team": "ao-grind"})
    assert cli.main(["new", "me", "--team", "ao-grind"]) == 0
    (made,) = creates(state)
    assert made["team"] == "ao-grind" and made["controllers"] == ["ao-shiftlead-orc-ao"]
    assert made["review"]["held"] == ["docs/briefs/**", "src/sessionorc/**", "tests/**"]
    assert "held PRs read by team ao-grind's techlead on docs/briefs/**" in capsys.readouterr().out


@pytest.mark.first_shape
def test_new_with_a_team_takes_its_manager_when_it_is_a_seat_on_call(world, capsys):
    """TD-276: `teamrun.live` dropped a manager on call, so `ao new --team` named no controller."""
    tmp_path, state = world
    _reader_org(tmp_path)
    seat = {"id": "ao-shiftlead-orc-ao", "name": "orc-ao", "state": "closed", "team": "ao-grind"}
    seat["seat"] = {"trigger": "team"}
    state["sessions"].append(seat)
    assert cli.main(["new", "me", "--team", "ao-grind"]) == 0
    (made,) = creates(state)
    assert made["controllers"] == ["ao-shiftlead-orc-ao"]
    assert "under orc-ao · on call: whoever fills the seat may act on it" in capsys.readouterr().out
    state["calls"].clear()
    state["sessions"] = [{**seat, "seat": None}]  # closed and no seat: nobody
    assert cli.main(["new", "me2", "--team", "ao-grind"]) == 0
    assert creates(state)[0]["controllers"] == []


@pytest.mark.first_shape
def test_new_with_a_team_keeps_a_roles_own_review_and_a_typed_controller(world):
    tmp_path, state = world
    _reader_org(tmp_path)
    state["sessions"].append({"id": "ao-shiftlead-orc-ao", "name": "orc-ao", "state": "idle", "team": "ao-grind"})
    state["sessions"].append(
        {"id": "ao-shiftlead-boss", "name": "boss", "state": "idle", "dir": str(tmp_path / "shiftlead")}
    )
    assert cli.main(["new", "me", "--team", "ao-grind", "--role", "grinder", "--controller", "boss"]) == 0
    (made,) = creates(state)
    assert made["review"]["held"] == ["src/sessionorc/**", "docs/briefs/**"]  # the role's, not the team's
    assert made["controllers"] == ["ao-shiftlead-boss"]


@pytest.mark.first_shape
def test_new_with_a_team_and_no_seat_or_no_live_manager_says_no_reader(world, capsys):
    tmp_path, state = world
    _reader_org(tmp_path, seat=False)
    assert cli.main(["new", "me", "--team", "ao-grind"]) == 0
    (made,) = creates(state)
    assert made["review"] is None and made["controllers"] == []
    assert "no reader: team ao-grind has no techlead seat" in capsys.readouterr().out


@pytest.mark.first_shape
def test_new_with_an_undefined_team_is_the_badge_alone(world, capsys):
    tmp_path, state = world
    assert cli.main(["new", "me", "--team", "nope"]) == 0
    (made,) = creates(state)
    assert made["team"] == "nope" and made["review"] is None
    assert "--team nope: no such team in the org" in capsys.readouterr().err


@pytest.mark.first_shape
def test_new_with_a_team_and_a_role_names_the_teams_seat_and_manager_in_the_brief(world):
    """TD-253: `ao new --role --team` fills `{techlead}` and `{manager}` as a team start does, and
    stores them in `prompt_from`, so a replay of the record (§6 rule 7) names both too."""
    tmp_path, state = world
    _reader_org(tmp_path)
    assert cli.main(["new", "grind-9", "--role", "grinder", "--team", "ao-grind", "--unattended"]) == 0
    (made,) = creates(state)
    slots = made["prompt_from"]["slots"]
    assert slots["{techlead}"] == {"text": "ao-shiftlead-tl-ao"} and slots["{manager}"] == {
        "text": "ao-shiftlead-orc-ao"
    }
    assert "Your team's techlead is `ao-shiftlead-tl-ao`" in made["prompt"]
    assert "Your manager is `ao-shiftlead-orc-ao` (" in made["prompt"]
    assert "Your manager is `none`" not in made["prompt"]
    # what a team start stores for the same member is what this create stores
    planned = teams.plan(orgmod.load(), "ao-grind", HOST).members[0].prompt_from["slots"]
    assert (planned["{techlead}"], planned["{manager}"]) == (slots["{techlead}"], slots["{manager}"])
    # a team with no seat, an undefined one and no team at all each read `none`, as before
    _reader_org(tmp_path, seat=False)
    for argv, manager in ((["--team", "ao-grind"], "ao-shiftlead-orc-ao"), (["--team", "nope"], "none"), ([], "none")):
        state["calls"].clear()
        assert cli.main(["new", "grind-9", "--role", "grinder", *argv]) == 0
        slots = creates(state)[0]["prompt_from"]["slots"]
        assert (slots["{techlead}"]["text"], slots["{manager}"]["text"]) == ("none", manager)


@pytest.mark.first_shape
def test_stop_leaves_a_persons_session_alone_and_names_it(world, capsys):
    tmp_path, state = world
    started(state)
    state["sessions"].append(
        {"id": "ao-shiftlead-me", "name": "me", "state": "working", "team": "ao-grind", "unattended": False}
    )
    capsys.readouterr()
    assert cli.main(["team", "stop", "ao-grind", "--now"]) == 0
    killed = [p["id"] for m, p in state["calls"] if m == "kill"]
    assert "ao-shiftlead-me" not in killed and len(killed) == 4
    assert "your session me stays: a team act never stops an interactive session" in capsys.readouterr().out
    for s in state["sessions"]:
        s["state"] = "closed" if s["name"] != "me" else "working"
    assert cli.main(["team", "stop", "ao-grind"]) == 1
    err = capsys.readouterr().err
    assert "no live unattended session carries the team ao-grind badge" in err and "your session me stays" in err


@pytest.mark.first_shape
def test_new_with_a_team_keeps_a_roles_deliberately_empty_controllers(world):
    tmp_path, state = world
    _reader_org(tmp_path)
    doc = yaml.safe_load((tmp_path / "home" / "org.yml").read_text())
    doc["roles"]["solo"] = {"controllers": []}
    write_org(tmp_path, doc)
    solo = tmp_path / "home" / "roles" / "solo"  # an org role directory the overlay speaks over (§4.9c)
    solo.mkdir(parents=True)
    (solo / "role.yml").write_text("")
    (solo / "template.md").write_text("solo: {lane}\n")
    state["sessions"].append({"id": "ao-shiftlead-orc-ao", "name": "orc-ao", "state": "idle", "team": "ao-grind"})
    assert cli.main(["new", "me", "--team", "ao-grind", "--role", "solo"]) == 0
    (made,) = creates(state)
    assert made["controllers"] == []  # nobody may act on it, as the role says


# ── ao td add: the terminal's Hand to the techlead (design §4.7 *Entries*, TD-218 slice 4) ─────


def _resolved_at_home(params):
    """`entry_add` with no `teams`: the home resolves the repo and its seat itself."""
    # a registered checkout here, sent by its path: after the cut-over the home picks its built-in tech lead (§4.9e)
    if params["repo"].startswith("/"):
        return {
            "id": "m-1",
            "to": "ao-shiftlead-techlead-ao",
            "repo": Path(params["repo"]).name,
            "type": params["type"],
            "read_when": "fills this seat",
        }
    # a call by name, resolved at the home (a session's, TD-995; a node's, TD-1404)
    if params["repo"] not in ("samscrape", "contractmatch"):  # the home's registry
        raise cli.AgentError(f"no registered repo is {params['repo']!r} (the home's repos registry lists 2)")
    return {"id": "m-1", "to": "ao-seat", "repo": params["repo"], "type": params["type"]}


def _td_world(world, monkeypatch, *, seat=True, declared=None):
    """The world with a techlead seat on ao-grind and an `entry_add` that answers as the agent does;
    `declared`, the ledger's `Team` vocabulary in the home's repo reading (none: no reading)."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    if seat:
        doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao"}
    write_org(tmp_path, doc)
    handed = []

    def fake(method, **params):
        if method == "get":  # the caller's own record, inside a pane: an agent session's
            return {"id": params["id"], "name": "w", "kind": "interactive", "adapter": "claude-code", "dir": "/"}
        if method == "repos":
            if declared is None:
                raise cli.AgentError("unknown method: repos")
            root = str(tmp_path / "shiftlead")
            return {root: {"name": "shiftlead", "root": root, "ledger": {"declared_teams": declared}}}
        assert method == "entry_add", method
        handed.append(params)
        if "teams" not in params:
            return _resolved_at_home(params)
        if not params["teams"]:
            raise cli.AgentError("no team services shiftlead: there is no techlead seat to hand it to (design §4.10)")
        if not params["teams"][0]["seat"]:
            raise cli.AgentError("ao-grind has no techlead seat: there is nobody to hand the entry to (design §4.9b)")
        return {
            "id": "m-1",
            "to": params["teams"][0]["seat"],
            "team": params["teams"][0]["team"],
            "repo": Path(params["repo"]).name,
            "type": params["type"],
            "read_when": "fills this seat",
        }

    monkeypatch.setattr(cli, "call_sync", fake)
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    return tmp_path, handed


@pytest.mark.parametrize("cut", SHAPES)
def test_td_add_hands_the_words_to_the_repos_techlead_seat(world, capsys, monkeypatch, cut):
    tmp_path, handed = _td_world(world, monkeypatch)
    assert cli.main(["td", "add", "--repo", "shiftlead", "--type", "feature", "a", "picker for the lane"]) == 0
    assert handed == [
        {
            "repo": str(tmp_path / "shiftlead"),
            "type": "feature",
            "text": "a picker for the lane",
            "team": "",
            "priority": "medium",  # the form's **Priority** pick, *medium* when absent (TD-851)
            # before the cut-over the definitions' seats go with the call
            **({} if cut else {"teams": [{"team": "ao-grind", "seat": "ao-shiftlead-techlead-ao"}]}),
        }
    ]
    out = capsys.readouterr().out.splitlines()
    seat = "ao-shiftlead-techlead-ao" if cut else "techlead-ao"  # a definition's seat is named by its name
    assert out == [f"m-1 handed to {seat} (shiftlead, feature)", "ao-shiftlead-techlead-ao: fills this seat"]
    # standard input when there are no words, the Type debt unless said, and the result under --json
    monkeypatch.setattr(sys, "stdin", io.StringIO("  the parser drops\na trailing line\n"))
    assert cli.main(["--json", "td", "add", "--repo", "shiftlead"]) == 0
    assert handed[1]["text"] == "the parser drops\na trailing line" and handed[1]["type"] == "debt"
    assert handed[1]["priority"] == "medium"
    assert json.loads(capsys.readouterr().out)["id"] == "m-1"
    # a repo is named as the registry spells it — a symlinked checkout by its link — or by a path
    (tmp_path / "link").symlink_to(tmp_path / "shiftlead")
    (tmp_path / "home" / "repos.txt").write_text(f"{tmp_path / 'link'}\n")
    for said in ("link", str(tmp_path / "shiftlead"), "../shiftlead"):
        assert cli.main(["td", "add", "--repo", said, "words"]) == 0, said
        assert handed[-1]["repo"] == str(tmp_path / "shiftlead")
    assert cli.main(["td", "add", "--repo", "shiftlead", "words"]) == 1  # the registry calls it `link`
    # a name the local registry lacks goes to the home (TD-1404), whose registry refuses it here
    assert "no registered repo is 'shiftlead'" in capsys.readouterr().err and "teams" not in handed[-1]


@pytest.mark.first_shape
def test_td_add_team_hands_to_that_teams_seat_and_a_blank_one_takes_the_ledgers_order(world, capsys, monkeypatch):
    """`ao td add --team` (§4.7 *Entries*, §4.10 *An entry handed to a seat*, TD-764): the named team's
    seat takes it and `team` carries it; without it the first team with a seat in the ledger's `Team`
    order; a name no team of the repo has is refused, naming the repo's teams, and nothing is sent."""
    tmp_path, handed = _td_world(world, monkeypatch, declared=["ao-db", "ao-grind"])
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao"}
    doc["teams"]["ao-db"] = {
        "repo": "shiftlead",
        "manager": {"role": "manager", "name": "orc-db"},
        "techlead": {"name": "techlead-db"},
        "members": [{"role": "grinder", "name": "db-grind"}],
    }
    write_org(tmp_path, doc)
    assert cli.main(["td", "add", "--repo", "shiftlead", "words"]) == 0
    assert [t["team"] for t in handed[-1]["teams"]] == ["ao-db", "ao-grind"] and handed[-1]["team"] == ""
    assert capsys.readouterr().out.startswith("m-1 handed to techlead-db ")
    assert cli.main(["td", "add", "--repo", "shiftlead", "--team", "AO-grind", "words"]) == 0
    assert [t["team"] for t in handed[-1]["teams"]] == ["ao-grind", "ao-db"] and handed[-1]["team"] == "ao-grind"
    assert capsys.readouterr().out.startswith("m-1 handed to techlead-ao ")
    assert cli.main(["td", "add", "--repo", "shiftlead", "--team", "ops", "words"]) == 1
    assert "ops does not service shiftlead: its teams are ao-db, ao-grind" in capsys.readouterr().err
    assert len(handed) == 2


def test_td_add_priority_carries_the_pick_and_medium_without_it(world, capsys, monkeypatch):
    """`ao td add --priority` is the form's **Priority** pick (§4.7 *Entries*, TD-851): carried to
    `entry_add`, *medium* with no flag, and a word outside the ledger's three refused by the parser."""
    _tmp, handed = _td_world(world, monkeypatch)
    assert cli.main(["td", "add", "--repo", "shiftlead", "--priority", "low", "words"]) == 0
    assert cli.main(["td", "add", "--repo", "shiftlead", "words"]) == 0
    assert [h["priority"] for h in handed] == ["low", "medium"]
    with pytest.raises(SystemExit):
        cli.main(["td", "add", "--repo", "shiftlead", "--priority", "urgent", "words"])
    assert len(handed) == 2


def test_td_add_runs_from_the_persons_own_shell_and_a_session_names_another_repo(world, capsys, monkeypatch):
    """§4.8 *The person's own shell is the person* (TD-580): inside a pane the record decides — a shell
    with no role, team or controller is handed on as the person is. Any other session (§4.7 *Entries*,
    TD-995) sends `repo` as typed and `team` where given, reading no registry and no `org.yml`; with no
    `--repo` it is refused here, before its standard input is read."""
    tmp_path, handed = _td_world(world, monkeypatch)
    fake = cli.call_sync
    records = {
        "ao-sh": {"id": "ao-sh", "name": "sh", "kind": "interactive", "adapter": "shell", "dir": "/"},
        "ao-w": {"id": "ao-w", "name": "w", "kind": "interactive", "adapter": "claude-code", "dir": "/"},
    }
    monkeypatch.setattr(
        cli, "call_sync", lambda method, **p: records[p["id"]] if method == "get" else fake(method, **p)
    )
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-sh")
    assert cli.main(["td", "add", "--repo", "shiftlead", "words"]) == 0 and handed[-1]["text"] == "words"
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-w")
    assert cli.main(["td", "add", "more"]) == 1
    assert "ao-w cannot add an entry to its own ledger this way" in capsys.readouterr().err and len(handed) == 1

    def no_org():
        raise AssertionError("a session's call reads no org.yml")

    monkeypatch.setattr(cli, "_org_here", no_org)
    monkeypatch.setattr(cli, "_td_repo", lambda _r: no_org())
    assert cli.main(["td", "add", "--repo", "samscrape", "--team", "ss-grind", "more"]) == 0
    assert {k: handed[-1].get(k) for k in ("repo", "team", "text", "teams")} == {
        "repo": "samscrape",
        "team": "ss-grind",
        "text": "more",
        "teams": None,
    }


def test_td_add_from_a_persons_shell_on_a_node_sends_another_repo_by_name(world, capsys, monkeypatch):
    """§4.7 *Entries* (TD-1404): the person's own call for a repo the local registry has no name for — a
    node's registry holds only its own repos — is sent with `repo` as typed and `team` where given, with no
    `teams` and no `org.yml` read, and the home resolves the repo and its seat; the call is still handed.
    A name the home does not know is refused in the home's words."""
    tmp_path, handed = _td_world(world, monkeypatch)

    def no_org():
        raise AssertionError("a call by name reads no org.yml")

    monkeypatch.setattr(cli, "_org_here", no_org)
    assert cli.main(["td", "add", "--repo", "samscrape", "--priority", "high", "parse the feed"]) == 0
    assert handed[-1] == {
        "repo": "samscrape",
        "type": "debt",
        "text": "parse the feed",
        "team": "",
        "priority": "high",
    }
    assert capsys.readouterr().out.startswith("m-1 handed to ao-seat (samscrape, debt)")
    assert cli.main(["td", "add", "--repo", "samscrape", "--team", "ss-grind", "more"]) == 0
    assert handed[-1]["team"] == "ss-grind"
    capsys.readouterr()
    assert cli.main(["td", "add", "--repo", "elsewhere", "words"]) == 1
    assert "no registered repo is 'elsewhere'" in capsys.readouterr().err


def test_td_add_says_when_standard_input_cannot_be_read(world, capsys, monkeypatch):
    tmp_path, handed = _td_world(world, monkeypatch)

    class Bytes:
        def isatty(self):
            return False

        def read(self):
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(sys, "stdin", Bytes())
    assert cli.main(["td", "add", "--repo", "shiftlead"]) == 1
    assert "standard input could not be read" in capsys.readouterr().err and not handed


def test_td_add_from_a_worktree_hands_the_main_checkout(world, capsys, monkeypatch):
    """The repo defaults to the one the command is run in, and a worktree's path is not in the
    registry: it is the main checkout that `entry_add` is handed."""
    tmp_path, handed = _td_world(world, monkeypatch)
    repo = tmp_path / "shiftlead"
    (repo / ".git").rmdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "first"], check=True)
    subprocess.run([*git, "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "topic"], check=True)
    monkeypatch.chdir(tmp_path / "wt")
    assert cli.main(["td", "add", "one line"]) == 0
    assert handed[0]["repo"] == str(repo.resolve())
    monkeypatch.chdir(tmp_path)  # outside every repo: said, and nothing is handed
    assert cli.main(["td", "add", "one line"]) == 1
    assert "not in a registered repo" in capsys.readouterr().err and len(handed) == 1


@pytest.mark.first_shape
def test_td_add_is_refused_in_words_where_the_forms_button_is_disabled(world, capsys, monkeypatch):
    tmp_path, handed = _td_world(world, monkeypatch, seat=False)
    assert cli.main(["td", "add", "--repo", "shiftlead", "words"]) == 1
    assert "ao-grind has no techlead seat" in capsys.readouterr().err
    assert cli.main(["td", "add", "--repo", "ao-api", "words"]) == 1  # registered, and no team's project holds it
    assert "no team services" in capsys.readouterr().err
    assert cli.main(["td", "add", "--repo", "nowhere", "words"]) == 1  # refused at the home (TD-1404)
    assert "no registered repo is 'nowhere'" in capsys.readouterr().err and len(handed) == 3
    # a seat the team defines whose repo has no checkout on its host: the form's own reason
    tmp_path, handed = _td_world(world, monkeypatch)
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["techlead"] = {"name": "techlead-ao"}
    doc["teams"]["ao-grind"]["host"] = "devenv"  # it lands where shiftlead is not checked out
    write_org(tmp_path, doc)
    assert cli.main(["td", "add", "--repo", "shiftlead", "words"]) == 1
    assert "techlead-ao: the techlead seat has no checkout on its host" in capsys.readouterr().err and not handed


def test_td_add_is_a_persons_only_and_a_session_is_refused_before_stdin_is_read(world, capsys, monkeypatch):
    tmp_path, handed = _td_world(world, monkeypatch)
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-shiftlead-grind-1")

    class Unread:
        def read(self):
            raise AssertionError("a session's standard input was read")

    monkeypatch.setattr(sys, "stdin", Unread())
    assert cli.main(["td", "add"]) == 1  # its own repo: another takes `--repo` (TD-995)
    err = capsys.readouterr().err
    assert "a person's own act" in err and "ao finding" in err and "--repo <name>" in err and not handed


# ── the balance rule's words in the terminal (design §4.7, §6 *Balance*, TD-239 slice 4) ───────


@pytest.mark.first_shape
def test_team_list_and_repo_say_a_team_is_over_its_line(world, capsys):
    tmp_path, state = world
    started(state)
    root = str(tmp_path / "shiftlead")
    mark = {"since": "2026-09-30T14:02:00Z", "repo": root, "crossed": [{"line": "prs", "value": 9, "limit": 8}]}
    reading = {"name": "shiftlead", "root": root, "prs": {"open": []}, "ledger": {"entries": []}, "at": mark["since"]}
    state["repos"] = {root: {**reading, "balance": {"ao-grind": mark}}}
    note = teamrun.balance_note(mark)
    assert note.startswith("over its line since ") and note.endswith(": 9 open PRs, line 8")
    assert cli.main(["team", "list"]) == 0
    assert f"live, {note}" in capsys.readouterr().out
    assert cli.main(["--json", "team", "list"]) == 0
    assert json.loads(capsys.readouterr().out)["teams"][0]["balance"] == mark
    state["repos"] = {root: reading}  # the mark gone, the line gone
    assert cli.main(["team", "list"]) == 0
    assert "over its line" not in capsys.readouterr().out
    # `ao repo`'s last line is the same words, with the team's name
    assert teamrun.balance_marks({root: {**reading, "balance": {"ao-grind": mark}}}) == {"ao-grind": mark}
    both = {"crossed": [{"line": "oldest", "value": 3 * 86400, "limit": 2 * 86400},
                        {"line": "review", "value": 5 * 3600, "limit": 7200}]}  # fmt: skip
    assert teamrun.balance_note(both) == "over its line: oldest PR 3d, line 2d, review waiting 5h, bound 2h"


def test_team_list_says_a_started_switched_team_with_no_session_is_over_its_line(world, capsys):
    """§6 *Balance* *What a person sees*, §4.9d *Holds new work* (TD-2540): a switched team a file still defines carries
    its mark with no live session while it is started, so `ao team list` says it; stopped, it says nothing."""
    tmp_path, state = world
    root = str(tmp_path / "shiftlead")
    mark = {"since": "", "repo": root, "crossed": [{"line": "prs", "value": 9, "limit": 8}]}
    reading = {"name": "shiftlead", "root": root, "prs": {"open": []}, "ledger": {"entries": []}, "at": ""}
    state["repos"] = {root: {**reading, "balance": {"ao-grind": mark}}}
    (tmp_path / "home" / "settings.yml").write_text(
        yaml.safe_dump({"cut_over": "2026-12-01", "teams": {"ao-grind": {"repo": "shiftlead", "balance": {"prs": 8}}}})
    )
    state["host"] = {"team_marks": {"ao-grind": {"started": {"since": "2026-12-01T06:00:00Z", "by": "person"}}}}
    assert cli.main(["team", "list"]) == 0
    assert "over its line: 9 open PRs, line 8" in capsys.readouterr().out
    assert cli.main(["--json", "team", "list"]) == 0
    assert json.loads(capsys.readouterr().out)["teams"][0]["balance"] == mark
    state["host"] = {"team_marks": {"ao-grind": {"stopped": {"at": "2026-12-01T07:00:00Z", "by": "person"}}}}
    assert cli.main(["team", "list"]) == 0
    assert "over its line" not in capsys.readouterr().out


def test_balance_now_reads_the_numbers_as_the_tick_gathers_them():
    now = datetime(2026, 9, 30, 12, 0, tzinfo=UTC)
    repos = {
        "/r/a": {"prs": {"open": [{"created": "2026-09-27T12:00:00Z"}, {"created": "2026-09-30T11:00:00Z"}]}},
        "/r/b": {"prs": {"error": "gh failed"}},
    }
    fleet = [
        {"id": "g1", "team": "t", "state": "working", "repo": "/r/a", "review": {"bound": "90m"}},
        {"id": "g2", "team": "t", "state": "idle", "repo": "/r/b"},
        {
            "id": "tl",
            "team": "t",
            "state": "idle",
            "repo": "/r/a",
            "seat": "techlead",
            "prs_waiting": {"n": 2, "oldest": "2026-09-30T09:00:00Z"},
        },  # fmt: skip
        {"id": "gone", "team": "t", "state": "exited", "repo": "/r/zzz"},
        {"id": "other", "team": "u", "state": "working", "repo": "/r/a"},
    ]
    got = teamrun.balance_now("t", fleet, repos, now)
    assert got == {"members": 3, "repos": ["/r/a", "/r/b"], "prs": 2, "oldest": 3 * 86400, "review": 3 * 3600,
                   "bound": 90 * 60}  # fmt: skip
    # a failed read keeps its last `open` beside the error: could not look, as the tick reads it
    stale = {"/r/a": {"prs": {"open": [{"created": "2026-09-27T12:00:00Z"}], "error": "gh failed"}}}
    assert teamrun.balance_now("t", fleet, stale, now)["prs"] is None
    rows = teamrun.balance_rows({"prs": 1, "oldest": "2d", "review": True}, got)
    assert rows == [
        "  open PRs: 2 (line 1) — over",
        "  oldest PR: 3d (line 2d) — over",
        "  reader's queue: 3h (bound 1h 30m) — over",
    ]
    assert teamrun.balance_rows({"prs": 2}, {**got, "prs": None, "oldest": None}) == [
        "  open PRs: could not look (line 2)",
        "  oldest PR: could not look (no line)",
        "  reader's queue: 3h (no line)",
    ]
    none = teamrun.balance_now("nobody", fleet, repos, now)
    assert (none["members"], none["prs"], none["oldest"], none["review"], none["bound"]) == (0, None, None, None, 7200)


@pytest.mark.first_shape
def test_a_team_start_plans_300k_for_every_role_and_none_for_a_seat(world):
    tmp_path, _ = world
    _reader_org(tmp_path)
    planned = teams.plan(orgmod.load(), "ao-grind", HOST)
    assert planned.lead.context_bound == 300_000 and planned.techlead.context_bound is None
    assert {m.context_bound for m in planned.members} == {300_000}


def test_a_role_with_no_context_takes_300k_and_a_seat_and_a_persons_own_session_none(world, capsys):
    """TD-249 slice 4, design §4.8 *The bound has two layers*: 300k is the default of every role that
    sets no `context:` — an attended member's included — while a session a person starts for themselves
    takes none."""
    tmp_path, state = world
    _reader_org(tmp_path)
    assert cli.main(["new", "me", "--team", "ao-grind", "--unattended"]) == 0  # no role, so no role's bound
    assert cli.main(["new", "mine", "--team", "ao-grind", "--role", "plain"]) == 0  # attended: a person's own
    assert cli.main(["new", "bot", "--team", "ao-grind", "--role", "plain", "--unattended"]) == 0
    assert cli.main(["new", "g", "--team", "ao-grind", "--role", "grinder"]) == 0  # the preset's own bound
    assert cli.main(["new", "sup", "--team", "ao-grind", "--role", "plain", "--supervised"]) == 0  # a member
    assert [m["context_bound"] for m in creates(state)] == [None, None, 300_000, 300_000, 300_000]
    capsys.readouterr()
    assert cli.main(["roles", "-d", str(tmp_path / "shiftlead")]) == 0
    out = capsys.readouterr().out
    lines = {line.split()[0]: line for line in out.splitlines() if line and not line.startswith(" ")}
    assert lines["manager"].endswith("context bound: 300k (default)")
    assert "context bound: 300k" in lines["grinder"] and "(default)" not in lines["grinder"]


@pytest.mark.first_shape
def test_a_manager_on_call_starts_as_a_seat_with_the_team_trigger(world, capsys):
    """TD-259 slice 1, design §6 rule 3 *A manager on call is a seat of this rule*: `ao team start`
    writes `seat: {trigger: team}` on a manager whose definition says `on_call: true` — still first,
    still supervised, still holding its grants and its members' `controllers` — and nothing on a
    standing one; `ao team list` says which."""
    tmp_path, state = world
    doc = org_doc(tmp_path)
    doc["teams"]["ao-grind"]["manager"]["on_call"] = True
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["team", "start", "ao-grind"]) == 0
    lead, *members = creates(state)
    assert lead["name"] == "orc-ao" and lead["seat"] == {"trigger": "team"}
    assert lead["supervised"] is True and lead["capabilities"] == ["control"] and lead["controllers"] == []
    assert all(m.get("seat") is None and m["controllers"] == ["ao-shiftlead-orc-ao"] for m in members)
    # its brief is the seat's (TD-259 slice 5): one reading from its own record, then the end — no round
    assert lead["prompt"].startswith("You are a **manager on call**") and "`seat_due`" in lead["prompt"]
    assert "ao wait --timeout" not in lead["prompt"] and "{" not in re.sub(r"`\{[^`]*\}`", "", lead["prompt"])
    assert lead["prompt_from"]["base"].endswith("briefs/manager_on_call.md")  # what a fill composes again (rule 7)
    assert "ao-shiftlead-orc-ao  manager" in capsys.readouterr().out  # a manager on the start's own lines
    assert cli.main(["--json", "team", "list"]) == 0
    (row,) = json.loads(capsys.readouterr().out)["teams"]
    assert row["on_call"] is True and row["manager"] == "orc-ao"
    assert cli.main(["team", "list"]) == 0
    assert "manager: orc-ao (on call)" in capsys.readouterr().out
    # the page's seat for it (TD-259 slice 4): *on call — comes when a member needs a reading* while empty
    empty = {"id": "m", "name": "orc-ao", "team": "ao-grind", "state": "closed", "seat": {"trigger": "team"}}
    assert teamrun.seat_ids(cli._org_here(), [empty])["m"] == "comes when a member needs a reading"

    doc["teams"]["ao-grind"]["manager"]["on_call"] = False
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    assert "m" not in teamrun.seat_ids(cli._org_here(), [empty])  # a standing manager is no seat
    standing = teams.plan(cli._org_here(), "ao-grind", "kmaster").lead.create_params([])
    assert standing.get("seat") is None and standing["prompt_from"]["base"].endswith("briefs/manager.md")
    assert "ao wait --timeout" in standing["prompt"]
    assert cli.main(["--json", "team", "list"]) == 0
    (row,) = json.loads(capsys.readouterr().out)["teams"]
    assert row["on_call"] is False
    assert cli.main(["team", "list"]) == 0
    assert "(on call)" not in capsys.readouterr().out


@pytest.mark.first_shape
def test_a_start_says_what_the_lanes_hold_and_stops_at_empty_lanes_unless_anyway(world, capsys):
    """design §4.5a team card **Start**, *What the lanes hold, before the start*, and §4.7 (TD-262,
    built by TD-265): the first line reads each role's lane against its checkout's ledger, as rules
    6 and 8 do; every lane empty is a refusal, exit 1, unless `--anyway`; an unreadable ledger is
    *unknown*, never empty, and starts."""
    tmp_path, state = world
    checkout = str(tmp_path / "shiftlead")

    def entry(n, pickable="yes", kind="build"):
        page = "blocked" if pickable != "yes" else "design" if kind == "design-first" else "pickable"
        return {"id": f"TD-{n}", "pickable": pickable, "kind": kind, "owner": "", "for_page": page}

    state["repos"] = {checkout: {"ledger": {"entries": [entry(1), entry(2), entry(3), entry(4, "no")]}}}
    assert cli.main(["team", "start", "ao-grind"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "grinder: 3 pickable · hunter: 0"
    # every lane empty: refused before anything is created, in the dialog's words, with the line
    state["calls"].clear()
    state["repos"] = {checkout: {"ledger": {"entries": [entry(4, "no"), entry(5, kind="design-first")]}}}
    assert cli.main(["team", "start", "ao-grind"]) == 1
    err = capsys.readouterr().err
    assert (
        "nothing to pick: every lane is empty, so the team" in err
        and "(grinder: 0 · hunter: 0 · no lane: TD-5 (no lane takes design-first))" in err
    )
    assert "anchor" not in err  # no seat's lane to name (§4.9b *No anchor seat*, TD-757)
    assert "--anyway" in err and not creates(state)
    assert cli.main(["--json", "team", "start", "ao-grind"]) == 1
    got = json.loads(capsys.readouterr().out)
    assert got["error"].startswith("nothing to pick") and got["lanes"]["empty"] is True
    assert cli.main(["team", "start", "ao-grind", "--anyway"]) == 0 and creates(state)
    assert (
        capsys.readouterr().out.splitlines()[0] == "grinder: 0 · hunter: 0 · no lane: TD-5 (no lane takes design-first)"
    )
    # a ledger the home could not read: unknown, never empty — it starts
    state["calls"].clear()
    state["repos"] = {checkout: {"ledger": {"error": "no ledger", "entries": []}}}
    assert cli.main(["team", "start", "ao-grind"]) == 0 and creates(state)
    assert capsys.readouterr().out.splitlines()[0] == "grinder: ledger unreadable · hunter: ledger unreadable"


@pytest.mark.first_shape
def test_a_start_counts_every_lane_it_creates_by_kind_the_managers_too(world, capsys):
    """design §4.5a team card **Start**, *What the lanes hold, before the start* (TD-558, built by
    TD-563): the line reads every lane the start creates — the manager's where it carries one and each
    member role's once — by the page's kinds in the kind bar's order; `--json`'s `roles` is
    `{n, by_kind}`. No anchor seat's lane and no checkout reading (§4.9b *No anchor seat*, TD-757)."""
    tmp_path, state = world
    checkout = str(tmp_path / "shiftlead")
    doc = org_doc(tmp_path)
    team = doc["teams"]["ao-grind"]
    team["manager"]["lane"] = "design-first"  # a manager whose role carries a lane: counted, once
    team["members"][0]["lane"] = ["free-pick", "owner:grinder"]  # as a grinder's is
    team["members"].append({"role": "grinder", "name": "grind-x", "lane": "free-pick"})
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    real = cli.call_sync

    def call(method, **params):
        assert method != "checkout_held", "the RPC is gone (TD-757)"
        return real(method, **params)

    cli.call_sync = call  # the fixture's monkeypatch restores the original at teardown
    grinders = [
        {"id": "TD-60", "pickable": "yes", "kind": "build", "owner": "grinder", "for_page": "pickable"},
        *(
            {"id": f"TD-7{i}", "pickable": "yes", "kind": "live-check", "live": "yes", "owner": "grinder",
             "for_page": "live-check"}
            for i in range(6)
        ),
    ]  # fmt: skip
    design = {"id": "TD-80", "pickable": "yes", "kind": "design-first", "owner": "designer", "for_page": "design"}
    state["repos"] = {checkout: {"ledger": {"entries": [*grinders, design]}}}
    assert cli.main(["team", "start", "ao-grind"]) == 0 and creates(state)
    line = capsys.readouterr().out.splitlines()[0]
    assert line == "manager: 1 design · grinder: 1 pickable, 6 live check · hunter: 0"
    assert not any(p.get("name", "").endswith("-anchor") for m, p in state["calls"] if m == "create")
    for s in state["sessions"]:
        s["state"] = "closed"
    state["sessions"].clear()
    state["repos"] = {checkout: {"ledger": {"entries": grinders}}}
    assert cli.main(["--json", "team", "start", "ao-grind"]) == 0
    got = json.loads(capsys.readouterr().out)["lanes"]
    assert got["line"] == "manager: 0 · grinder: 1 pickable, 6 live check · hunter: 0" and got["empty"] is False
    assert got["roles"]["grinder"]["n"] == 7 and got["roles"]["grinder"]["by_kind"]["live-check"] == 6
    assert "anchor" not in got["roles"] and "held" not in got["roles"]["grinder"]
    # the distinct ids every lane matched, each once (§6 rule 8 *A team with no record*, TD-781)
    assert got["ids"] == ["TD-60", *(f"TD-7{i}" for i in range(6))]
    state["repos"] = {checkout: {"ledger": {"entries": []}}}
    picks = teamrun.lanes(call, cli._org_here(), "ao-grind", HOST)
    assert picks["line"] == "manager: 0 · grinder: 0 · hunter: 0" and picks["empty"] is True
    assert picks["ids"] == []


@pytest.mark.first_shape
def test_the_lanes_line_counts_only_the_teams_own_entries(world, capsys):
    """§4.4 *An entry names its team* (TD-730, TD-762; TD-773): the pre-start count reads each entry's
    `team` against the team starting — an entry tagged for another team is not its lane's, one tagged for
    it (case-folded) or untagged is — so the line and `roles[...]["n"]` hold only the team's own. Nor does
    it hold the person's, though the lane matches one (§4.4 *The test*, TD-3487)."""
    tmp_path, state = world
    checkout = str(tmp_path / "shiftlead")
    build = {"pickable": "yes", "kind": "build", "owner": "grinder", "for_page": "pickable"}
    state["repos"] = {
        checkout: {
            "ledger": {
                "entries": [
                    {**build, "id": "TD-1", "team": "AO-Grind"},
                    {**build, "id": "TD-2"},
                    {**build, "id": "TD-3", "team": "ops"},
                    {**build, "id": "TD-4", "team": "ops"},
                    {**build, "id": "TD-5", "owner": "person"},
                ]
            }
        }
    }
    picks = teamrun.lanes(cli.call_sync, cli._org_here(), "ao-grind", HOST)
    assert picks["ids"] == ["TD-1", "TD-2"]
    assert sum(picks["roles"]["grinder"]["by_kind"].values()) == 2
    assert picks["roles"]["grinder"]["n"] == 2, "TD-3 and TD-4 are ops' entries, not ao-grind's"
    assert "grinder: 2 pickable" in picks["line"]
    assert "no_lane" not in picks  # the cached readers never compute it (TD-1687)
    assert cli.main(["--json", "team", "start", "ao-grind"]) == 0
    got = json.loads(capsys.readouterr().out)["lanes"]
    assert got["roles"]["grinder"]["n"] == 2
    # a build tagged with a team no record carries is what no lane will take (§4.5a **Start**, TD-1687)
    assert [(g["id"], g["why"]) for g in got["no_lane"]] == [("TD-3", "Team ops: no lane of ops")] + [
        ("TD-4", "Team ops: no lane of ops")
    ]
    assert got["no_lane_line"] == "· no lane: TD-3 (Team ops: no lane of ops), TD-4 (Team ops: no lane of ops)"


def _tag_seat(name, team, root, **kw):
    """A techlead seat carrying `tags`, live in a live team unless told otherwise (TD-777)."""
    return {"id": name, "name": name, "state": "idle", "repo": str(root), "team": team, "unattended": True,
            "seat": {"trigger": "asks", "tags": True}, **kw}  # fmt: skip


def test_the_tagging_seat_is_the_first_live_one_in_declared_order(tmp_path):
    """§4.4 *An untagged or unknown entry is handed to a techlead* (TD-730, TD-777): among live tagging
    seats, `ao repo` names the one the tick picks — the first in `declared`'s order (case-folded), never
    the first by name — and one in no declared team after them all."""
    root = tmp_path.resolve()
    fleet = [_tag_seat("tl-alpha", "alpha", root), _tag_seat("tl-zulu", "zulu", root)]
    assert teamrun.tagging_seat(fleet, root, ["ZULU", "alpha"]) == ("tl-zulu", "")
    assert teamrun.tagging_seat(fleet, root, ["alpha", "zulu"]) == ("tl-alpha", "")
    assert teamrun.tagging_seat(fleet, root, ["alpha"]) == ("tl-alpha", ""), "an undeclared team's seat comes after"
    assert teamrun.tagging_seat(fleet, root, ["zulu"]) == ("tl-zulu", "")


@pytest.mark.parametrize("bad", [{"unattended": False}, {"suspended": True}])
def test_an_attended_or_suspended_tagging_seat_is_passed_over_for_a_good_one(tmp_path, bad):
    """TD-777: a seat a person took over, or one suspended, is not handed the tagging, though its team is
    live and it is declared first; the good seat of the next team is."""
    root = tmp_path.resolve()
    worker = {"id": "g", "name": "g", "state": "idle", "repo": str(root), "team": "alpha", "unattended": True}
    fleet = [_tag_seat("tl-alpha", "alpha", root, **bad), worker, _tag_seat("tl-zulu", "zulu", root)]
    assert teamrun.tagging_seat(fleet, root, ["alpha", "zulu"]) == ("tl-zulu", "")


# ── a team its repo's ledger does not declare (§4.4 *The move from one team to two*, TD-763) ─────


def _two_teams(tmp_path, state, declared):
    doc = org_doc(tmp_path)
    doc["teams"]["ops"] = {
        "repo": "shiftlead",
        "manager": {"role": "person"},
        "members": [{"role": "grinder", "name": "ops-grind", "lane": "free-pick"}],
    }
    write_org(tmp_path, doc)
    if declared is not None:
        led = {"entries": [], "declared_teams": declared}
        state["repos"] = {str(tmp_path / "shiftlead"): {"name": "shiftlead", "ledger": led}}


@pytest.mark.first_shape
def test_a_start_is_refused_for_a_team_a_two_team_repos_ledger_does_not_declare(world, capsys):
    tmp_path, state = world
    _two_teams(tmp_path, state, ["ao-grind"])
    assert cli.main(["team", "start", "ops", "--anyway"]) != 0
    err = capsys.readouterr().err
    assert "ops: shiftlead has 2 teams and its ledger's Fields: line does not declare ops" in err
    assert "add `Team = ao-grind | ops`" in err
    assert creates(state) == [], "refused before anything is created"


@pytest.mark.first_shape
@pytest.mark.parametrize("declared", [["ao-grind", "OPS"], None])
def test_a_declared_team_or_a_repo_with_no_reading_starts(world, declared):
    tmp_path, state = world
    _two_teams(tmp_path, state, declared)
    assert cli.main(["team", "start", "ops", "--anyway"]) == 0
    assert [p["name"] for p in creates(state)] == ["ops-grind"]


# ── a team of an unserved repo (§5 *The seams*, §4.7 *Teams*, TD-1011) ─────────────────────────────

UNSERVED = {
    "ok": False,
    "lacks": [
        {"key": "cadence", "words": "unserved: no agent-cadence (no docs/cadence-sync.lock) — sync it"},
        {"key": "gate", "words": "unserved: no gate (no scripts/check_cadence.py) — sync it"},
    ],
}


@pytest.mark.first_shape
def test_a_start_is_refused_for_a_team_of_an_unserved_repo_naming_each_lack(world, capsys):
    tmp_path, state = world
    grinders = [{"id": "TD-1", "pickable": "yes", "kind": "build", "owner": "grinder", "for_page": "pickable"}]
    reading = {"name": "shiftlead", "ledger": {"entries": grinders}, "seams": {"serve": UNSERVED}}
    state["repos"] = {str(tmp_path / "shiftlead"): reading}
    assert cli.main(["team", "start", "ao-grind"]) != 0
    err = capsys.readouterr().err
    assert "ao-grind: shiftlead is unserved: no agent-cadence (no docs/cadence-sync.lock) — sync it; " in err
    assert "unserved: no gate (no scripts/check_cadence.py) — sync it" in err
    assert creates(state) == [], "refused before anything is created"
    # its lanes read empty, as the team card's Start reads them before the start (§4.5a)
    assert cli.main(["team", "start", "ao-grind", "--anyway"]) != 0, "--anyway does not pass it"
    assert "shiftlead is unserved: no agent-cadence" in capsys.readouterr().err
    picks = teamrun.lanes(cli.call_sync, cli._org_here(), "ao-grind", HOST)
    assert picks["roles"]["grinder"]["n"] == 0 and picks["empty"] is True
    assert picks["unserved"].startswith("ao-grind: shiftlead is unserved: no agent-cadence")
    # the start itself refuses it too, as the team card's Start calls it (§4.5a)
    plan = teams.plan(cli._org_here(), "ao-grind", HOST)
    assert teamrun.unserved(cli.call_sync, plan) == picks["unserved"]
    # served, or read by an agent that predates `serve`, it starts: never unserved on a guess
    for serve in ({"ok": True, "lacks": []}, None):
        state["repos"] = {str(tmp_path / "shiftlead"): {**reading, "seams": {"serve": serve}}}
        assert teamrun.lanes(cli.call_sync, cli._org_here(), "ao-grind", HOST)["roles"]["grinder"]["n"] == 1
    assert cli.main(["team", "start", "ao-grind"]) == 0
    assert creates(state)


@pytest.mark.first_shape
def test_a_one_team_repo_starts_with_nothing_declared(world):
    tmp_path, state = world
    state["repos"] = {str(tmp_path / "shiftlead"): {"name": "shiftlead", "ledger": {"declared_teams": []}}}
    assert cli.main(["team", "start", "ao-grind"]) == 0
    assert creates(state)


@pytest.mark.first_shape
def test_no_agent_cadence_to_list_the_persons_layers_is_said_once_and_the_team_starts(world, capsys, monkeypatch):
    """Design §4.8 *The person's own additions* (TD-1016): a layer named on the machine, and agent-cadence neither
    under the team's repo nor among the home's: the start names it once for its members and goes on."""
    from shiftlead import layers

    tmp_path, state = world
    reg = tmp_path / "reg"
    reg.mkdir()
    (reg / "cadence.toml").write_text('[[layers]]\npath = "~/x.md"\n')
    monkeypatch.setenv("AGENT_CADENCE_REG_DIR", str(reg))
    layers._listed.clear()
    assert cli.main(["team", "start", "ao-grind"]) == 0
    err = capsys.readouterr().err
    assert err.count(layers.NO_SOURCE) == 1 and "grind-1, grind-2" in err
    assert creates(state)


@pytest.mark.first_shape
def test_close_says_a_member_the_tick_closed_after_the_wind_down(world, capsys, monkeypatch):
    """§4.9a *What it leaves* (TD-1898): under `--close` the tick may close a marked member first; that close
    stands, and the entry reads *closed by the tick after the wind-down*."""
    tmp_path, state = world
    started(state)
    capsys.readouterr()
    by_id = {s["id"]: s for s in state["sessions"]}
    real = cli.call_sync

    def call(method, **params):
        out = real(method, **params)
        if method == "send" and params["id"] == "ao-shiftlead-grind-1":
            by_id["ao-shiftlead-grind-1"].update(
                state="closed", closer={"by": "tick", "why": "wind_down", "at": "2026-11-21T00:00:00Z"}
            )
        return out

    monkeypatch.setattr(cli, "call_sync", call)
    assert cli.main(["team", "stop", "ao-grind", "--timeout", "0", "--close"]) == 0
    assert "ao-shiftlead-grind-1" not in [p["id"] for m, p in state["calls"] if m == "close"]
    assert "closed by the tick after the wind-down" in capsys.readouterr().out


def test_team_show_says_how_many_of_a_stopped_teams_sessions_are_still_finishing(capsys):
    """`ao team show`'s head line names a wound-down team's sessions still ending, and a team with none names no
    count (§4.9d *Start and Wind down*, TD-2065 slice 6)."""
    head = {"word": "stopped", "sessions": 2, "by": "person"}
    cli._team_show_prose({"team": "grind", "head": {**head, "finishing": 2}})
    cli._team_show_prose({"team": "grind", "head": head})
    assert capsys.readouterr().out.splitlines() == ["grind: stopped by you · 2 finishing", "grind: stopped by you"]


def test_ao_builtins_show_json_leaves_out_the_tools_reads_it_carries_for_the_page(monkeypatch, capsys):
    """TD-3228 (§4.9d *The built-in seats and their page*): `--json` is the `builtins_show` read less the home's `tools`
    read and each node's report (`node_tools`, TD-2769), which only the page draws from."""
    asked = []

    def fake(method, **params):
        asked.append((method, params))
        return {"set": "default", "seats": [], "tools": {"tools": []}, "node_tools": {"laptop": {"tools": []}}}

    monkeypatch.setattr(cli, "call_sync", fake)
    assert cli.main(["--json", "builtins", "show"]) == 0
    assert json.loads(capsys.readouterr().out) == {"set": "default", "seats": []}
    assert asked == [("builtins_show", {"set": "default"})]
