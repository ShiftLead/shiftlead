"""A label is shown wherever it is set (design §4.2b *The page*, *Where it lives*; §4.7 `ao team list`; §4.9d *What a
team is*; TD-2465): `ao tools`' login tree, `ao team list`, `ao team show`, `ao builtins show` and a settings commit's
change line each tell a login, an account or a team by its label, the name beside it."""

from __future__ import annotations

import pytest
import yaml
from conftest import park_ticks

from sessionorc import agent_settings, defs, logins, paths
from sessionorc import settings as settings_mod
from sessionorc.client import LocalClient
from shiftlead import cli, teamrun
from shiftlead import org as orgmod


def test_the_settings_message_tells_a_labelled_key_by_its_label():
    before = {"usage_gate": {"claude-code:paul": {"week": 30}, "claude-code:other": {"week": 5}}}
    after = {"usage_gate": {"claude-code:paul": {"week": 20}, "claude-code:other": {"week": 6}}}
    got = defs.settings_message(before, after, labels={"usage_gate": {"claude-code:paul": "work laptop"}})
    assert got == (
        "settings: usage_gate.claude-code:other.week 5 → 6; "
        'usage_gate.claude-code:paul (shown as "work laptop").week 30 → 20'
    )
    assert defs.settings_message(before, after) == (  # no labels: the raw key paths, as before
        "settings: usage_gate.claude-code:other.week 5 → 6; usage_gate.claude-code:paul.week 30 → 20"
    )


def test_a_key_named_as_a_team_elsewhere_stays_bare(tmp_path):
    """The review of #5150: a repo key or a stage key named as a team is never told by that team's label; a label is
    by its place alone (§4.2b *Where it lives*)."""
    before = {
        "teams": {"shiftlead": {"label": "Builders", "reserve": 1}, "ao": {"at_once": {"build": 1}}},
        "repos": {"shiftlead": {"x": 1}},
    }
    after = {
        "teams": {"shiftlead": {"label": "Builders", "reserve": 2}, "ao": {"at_once": {"build": 2}}},
        "repos": {"shiftlead": {"x": 2}},
    }
    after["teams"]["build"] = {"label": "Night"}
    before["teams"]["build"] = {"label": "Night"}
    line = agent_settings.settings_message(before, after, home=tmp_path)
    assert line == (
        "settings: repos.shiftlead.x 1 → 2; teams.ao.at_once.build 1 → 2; "
        'teams.shiftlead (shown as "Builders").reserve 1 → 2'
    )


def test_a_built_in_set_is_told_by_its_label(tmp_path):
    before = {"builtins": {"night": {"label": "Night shift", "models": {"sweeper": "haiku"}}}}
    after = {"builtins": {"night": {"label": "Night shift", "models": {"sweeper": "sonnet"}}}}
    line = agent_settings.settings_message(before, after, home=tmp_path)
    assert line == 'settings: builtins.night (shown as "Night shift").models.sweeper haiku → sonnet'


def test_agent_settings_composes_the_labels_from_logins_and_the_document(tmp_path):
    data = logins.empty()
    data["logins"]["claude-code:claude-paul"] = {"folder": "/f", "label": "work laptop", "account": "claude-code:paul"}
    data["logins"]["claude-code:plain"] = {"folder": "/g"}
    data["accounts"]["claude-code:paul"] = {"label": "Paul's Max"}
    data["logins"]["claude-code:solo"] = {"folder": "/h", "label": "solo login"}
    data["accounts"]["claude-code:solo"] = {"label": "solo account"}  # an account's label over a login's same key
    data["logins"]["claude-code:own"] = {"folder": "/i", "label": "own login"}  # its own account, unlabelled
    (tmp_path / logins.LOGINS_FILE).write_text(yaml.safe_dump(data))
    before = {"teams": {"ao-grind": {"repo": "r"}}}
    after = {
        "teams": {"ao-grind": {"repo": "r", "label": "ShiftLead builders"}},
        "usage_gate": {"claude-code:paul": {}},
    }
    got = agent_settings.settings_labels(before, after, home=tmp_path)
    assert got["teams"] == {"ao-grind": "ShiftLead builders"}
    assert got["builtins"] == {}
    assert got["usage_gate"]["claude-code:paul"] == "Paul's Max"
    assert got["usage_gate"]["claude-code:solo"] == "solo account"
    assert got["usage_gate"]["claude-code:own"] == "own login"
    assert agent_settings.key_labels(tmp_path, accounts=False)["claude-code:solo"] == "solo login"
    after["usage_gate"]["claude-code:paul"] = {"week": 10}
    line = agent_settings.settings_message(before, after, home=tmp_path)
    assert 'teams.ao-grind (shown as "ShiftLead builders").label none → ShiftLead builders' in line
    assert 'usage_gate.claude-code:paul (shown as "Paul\'s Max").week none → 10' in line


def test_a_logins_file_that_does_not_read_gives_no_labels_and_never_refuses_the_line(tmp_path):
    (tmp_path / logins.LOGINS_FILE).write_text("- not a mapping\n")
    assert agent_settings.key_labels(tmp_path) == {}
    assert agent_settings.settings_message({"a": 1}, {"a": 2}, home=tmp_path) == "settings: a 1 → 2"


def test_the_settings_read_carries_each_teams_label_and_its_schedule_logins():
    doc = {"teams": {"night": {"label": "Night", "repo": "r"}, "bare": {"repo": "r"}}}
    teams = {"night": {"schedule": {"start": "reset", "login": "claude-code:paul", "window": "5h"}}, "bare": {}}
    got = agent_settings.team_labels(teams, doc, {"claude-code:paul": "work laptop"})
    assert got["night"]["label"] == "Night" and got["night"]["login_label"] == "work laptop"
    assert "label" not in got["bare"] and "login_label" not in got["bare"]


def test_logins_change_lines_name_each_login_and_account_by_label():
    data = logins.empty()
    data["logins"]["claude-code:claude-paul"] = {"folder": "/f", "label": "work laptop"}
    data["logins"]["claude-code:other"] = {"folder": "/g"}
    data["accounts"]["claude-code:paul"] = {"label": "Paul's Max"}
    data["logins"]["claude-code:mate"] = {"folder": "/h", "account": "claude-code:paul"}
    lk = 'claude-code:claude-paul (shown as "work laptop")'
    assert logins.note_login(data, "claude-paul", "the main one") == f"{lk}'s note set"
    assert (
        logins.set_setting(
            data, "claude-paul", "extra_args", ["--x"], default_home=False, spends=True, families=["opus"]
        )
        == f"{lk} extra_args set"
    )
    assert (
        logins.join(data, "claude-paul", "claude-code:paul") == f'{lk} joined claude-code:paul (shown as "Paul\'s Max")'
    )
    assert logins.join(data, "other", "claude-code:claude-paul") == f"claude-code:other joined {lk}"
    assert logins.forget(data, "claude-paul") == f"{lk} forgotten"
    assert logins.note_login(data, "other", "") == "claude-code:other's note cleared"  # no label: the bare key


def _tools_reply() -> dict:
    return {
        "host": "kmaster",
        "read_at": "",
        "switched": True,
        "tools": [
            {
                "adapter": "claude-code",
                "label": "Claude Code",
                "binary": "/bin/claude",
                "version": "2.1.0",
                "accounts": [
                    {"key": "claude-code:paul", "label": "Paul's Max", "plan": "max", "billing": "subscription"}
                ],
                "logins": [
                    {
                        "name": "claude-paul",
                        "label": "work laptop",
                        "folder": "/home/p/.claude",
                        "account": "claude-code:paul",
                        "state": "signed_in",
                        "note": "the main one",
                    },
                    {
                        "name": "claude-bare",
                        "label": None,
                        "folder": "/home/p/.c2",
                        "account": None,
                        "state": "not_signed_in",
                    },
                    {"name": "claude-new", "label": "spare", "folder": "/home/p/.c3", "state": "name_account"},
                ],
                "found": [],
            }
        ],
        "not_ready": [],
    }


def test_ao_tools_draws_the_login_tree_by_label(monkeypatch, capsys):
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: _tools_reply())
    a = cli.build_parser().parse_args(["tools"])
    assert a.fn(a) == 0
    out = capsys.readouterr().out
    assert 'account claude-code:paul (shown as "Paul\'s Max")  max, subscription' in out
    assert 'claude-paul (shown as "work laptop")  /home/p/.claude  the main one  signed in' in out
    assert "Not signed in:" in out and "claude-bare  /home/p/.c2  not signed in" in out
    assert "Signed in, account not named:" in out
    assert 'claude-new (shown as "spare")  /home/p/.c3  signed in — name its account' in out
    lines = out.splitlines()  # the tree's order: the account, its login, then the two groups
    assert lines.index(next(x for x in lines if "account claude-code:paul" in x)) < lines.index("  Not signed in:")


def _team() -> orgmod.TeamDef:
    return orgmod.TeamDef(
        name="ao-grind",
        manager=orgmod.ManagerDef(role="manager", name="manager-ao-1"),
        members=[orgmod.MemberDef(role="grinder", name="grinder-ao", count=1)],
    )


def test_ao_team_list_prints_a_team_by_its_label_the_name_beside_it(monkeypatch, capsys):
    org = orgmod.Org(
        teams={
            "ao-grind": _team(),
            "ao-plain": orgmod.TeamDef(
                name="ao-plain", manager=orgmod.ManagerDef(role="manager", name="manager-p"), members=[]
            ),
        }
    )
    monkeypatch.setattr(cli, "_org_here", lambda: org)
    monkeypatch.setattr(cli, "call_sync", lambda m, **kw: [] if m == "list" else {})
    monkeypatch.setattr(teamrun, "waiting_of_home", lambda call: {})
    monkeypatch.setattr(teamrun, "flow_view", lambda *a, **kw: {})
    monkeypatch.setattr(cli.settings_mod, "read", lambda: {"teams": {"ao-grind": {"label": "ShiftLead builders"}}})
    assert cli.main(["team", "list"]) == 0
    out = capsys.readouterr().out
    assert 'ao-grind (shown as "ShiftLead builders")  stopped' in out
    assert next(x for x in out.splitlines() if x.startswith("ao-plain")).startswith("ao-plain ")
    assert cli.main(["--json", "team", "list"]) == 0
    rows = {r["name"]: r for r in yaml.safe_load(capsys.readouterr().out)["teams"]}
    assert rows["ao-grind"]["label"] == "ShiftLead builders" and rows["ao-plain"]["label"] is None


def test_ao_team_show_and_builtins_show_tell_each_login_by_its_label(capsys):
    now = {"login": "claude-code:claude-paul", "state": "usable"}
    labelled = {"login": "claude-code:claude-paul", "label": "work laptop", "state": "usable"}
    cli._team_show_prose(
        {
            "team": "ao-grind",
            "label": "ShiftLead builders",
            "head": {"sessions": 0, "word": "stopped"},
            "flow": {
                "name": "td",
                "read": True,
                "no_such_stage": {},
                "stages": [{"name": "build", "does": "build", "model": "opus", "now": now, "entries": []}],
            },
            "audits": [{"name": "a", "every": "1d", "model": "opus", "now": now}],
            "logins": [labelled, {"login": "claude-code:bare", "label": None, "state": "usable"}],
        }
    )
    out = capsys.readouterr().out
    assert out.startswith('ao-grind (shown as "ShiftLead builders"): stopped')
    assert 'build [build]  opus on claude-code:claude-paul (shown as "work laptop")' in out
    assert 'audit a  every 1d  opus on claude-code:claude-paul (shown as "work laptop")' in out
    assert 'login claude-code:claude-paul (shown as "work laptop")  usable' in out
    assert "login claude-code:bare  usable" in out
    cli._builtins_show_prose(
        {
            "set": "default",
            "label": "Everyday",
            "used_by": [],
            "sets": [],
            "seats": [{"name": "techlead", "director": False, "model": "opus", "now": now, "for": "every repo"}],
            "logins": [labelled],
        }
    )
    out = capsys.readouterr().out
    assert out.startswith('default (shown as "Everyday"): used by no repo')
    assert 'techlead  opus on claude-code:claude-paul (shown as "work laptop")' in out
    assert 'login claude-code:claude-paul (shown as "work laptop")  usable' in out


def test_ao_tools_names_the_lists_holding_each_login_by_label(monkeypatch, capsys):
    reply = _tools_reply()
    lgs = reply["tools"][0]["logins"]
    lgs[0]["lists"] = {
        "teams": [{"name": "night", "label": "Night"}, {"name": "ao-grind", "label": None}],
        "sets": [{"name": "default", "label": "Everyday"}],
    }
    lgs[1]["lists"] = {"teams": [], "sets": []}
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: reply)
    assert cli.main(["tools"]) == 0
    out = capsys.readouterr().out
    assert 'in night (shown as "Night"), ao-grind, built-in set default (shown as "Everyday")  signed in' in out
    assert "claude-bare  /home/p/.c2  in no team's list  not signed in" in out


def _gate_accounts() -> dict:
    return {
        "claude-code:paul": {
            "label": "Paul's Max",
            "profiles": ["grind"],
            "billing": "subscription",
            "reserves": {"5h": 30},
            "windows": [{"label": "5h", "reserve": 30, "unread": True}],
        },
        "claude-code:bare": {
            "profiles": [],
            "billing": "subscription",
            "reserves": {"5h": 10},
            "windows": [{"label": "5h", "reserve": 10, "unread": True}],
        },
    }


def test_ao_gate_names_each_account_by_its_label(monkeypatch, capsys):
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: {"accounts": _gate_accounts(), "file": "s.yml"})
    assert cli.main(["gate"]) == 0
    out = capsys.readouterr().out
    assert 'claude-code:paul (shown as "Paul\'s Max") (grind) · 5h 30 → no reading yet' in out
    assert "claude-code:bare · 5h 10 → no reading yet" in out
    said = {
        "account": "claude-code:paul",
        "account_label": "Paul's Max",
        "profiles": ["grind"],
        "reserves": {"5h": 30},
        "windows": [],
    }
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: said)
    assert cli.main(["gate", "claude-code:paul", "5h=30"]) == 0
    assert capsys.readouterr().out.startswith('claude-code:paul (shown as "Paul\'s Max") (grind) · 5h 30')


def _settings_read() -> dict:
    rule = {"start": "reset", "login": "claude-code:claude-paul", "window": "5h"}
    return {
        "file": "s.yml",
        "usage_accounts": _gate_accounts(),
        "teams": {"night": {"reserve": 5, "schedule": rule, "label": "Night", "login_label": "work laptop"}},
        "team_labels": {"night": "Night", "quiet": "Quiet ones"},
        "repos": {},
        "switched_teams": {"night": "shiftlead"},
    }


def test_ao_settings_names_accounts_teams_and_schedule_logins_by_label(monkeypatch, capsys):
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: _settings_read())
    monkeypatch.setattr(cli, "_org_notes", lambda: (orgmod.Org(teams={}), []))
    assert cli.main(["settings"]) == 0
    out = capsys.readouterr().out
    assert '  claude-code:paul (shown as "Paul\'s Max") (grind) · 5h 30' in out
    assert '  night (shown as "Night"): no stop time · reserve priority +5 · starts at the reset of ' in out
    assert 'claude-code:claude-paul (shown as "work laptop")\'s 5h' in out


def test_ao_schedule_names_each_team_and_login_by_label(monkeypatch, capsys):
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: _settings_read())
    monkeypatch.setattr(cli, "_org_here", lambda: orgmod.Org(teams={"quiet": _team()}))
    assert cli.main(["schedule"]) == 0
    out = capsys.readouterr().out
    assert 'quiet (shown as "Quiet ones") · no schedule' in out
    assert (
        'night (shown as "Night") · starts at the reset of claude-code:claude-paul (shown as "work laptop")\'s 5h'
        in out
    )


@pytest.mark.integration
async def test_the_gate_and_settings_replies_carry_the_labels(agent, hookstub, tmp_path):
    await park_ticks(agent)
    hookstub.accounts = {"pa": "paul"}
    data = logins.empty()
    data["logins"]["hookstub:lap"] = {"folder": "/f", "label": "work laptop", "account": "hookstub:paul"}
    data["accounts"]["hookstub:paul"] = {"label": "Paul's Max"}
    (paths.home() / logins.LOGINS_FILE).write_text(yaml.safe_dump(data))
    settings_mod.save({**settings_mod.load(), "teams": {"night": {"label": "Night", "reserve": 5}}})
    async with LocalClient() as person:
        await person.call("create", name="a", dir=str(tmp_path), adapter="hookstub", profile="pa")
        got = await person.call("set_settings", profile="pa", reserves={"5h": 30})
        assert got["account"] == "hookstub:paul" and got["account_label"] == "Paul's Max"
        gate = (await person.call("gate"))["accounts"]
        read = await person.call("settings")
    assert gate["hookstub:paul"]["label"] == "Paul's Max"
    assert read["usage_accounts"]["hookstub:paul"]["label"] == "Paul's Max"
    assert read["teams"]["night"]["label"] == "Night" and read["team_labels"] == {"night": "Night"}
