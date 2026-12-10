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
from shiftlead import cli, team_show, teamrun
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
    # claude-paul has left the account claude-code:claude-paul, so its label goes with it, not to the account (§4.2b)
    assert logins.join(data, "other", "claude-code:claude-paul") == "claude-code:other joined claude-code:claude-paul"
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


def test_ao_team_show_tells_its_schedules_login_by_its_label(capsys):
    # review of 3f776e7c, finding 1: the running settings' schedule names its login by its label (§4.2b)
    rule = {"start": "reset", "login": "claude-code:claude-paul", "window": "5h"}
    rows = {"claude-code:claude-paul": {"label": "work laptop"}, "claude-code:bare": {}}
    assert team_show._schedule_label(rule, rows) == "work laptop"
    assert team_show._schedule_label({**rule, "login": "claude-code:bare"}, rows) is None
    assert team_show._schedule_label(None, rows) is None
    got = {
        "team": "ao-new",
        "head": {"sessions": 0, "word": "stopped"},
        "settings": {"schedule": rule, "until": "18:00"},
        "login_label": "work laptop",
        "logins": [],
    }
    cli._team_show_prose(got)
    out = capsys.readouterr().out
    assert "'login': 'claude-code:claude-paul (shown as \"work laptop\")'" in out
    assert "until: 18:00" in out
    cli._team_show_prose({**got, "login_label": None})
    assert "'login': 'claude-code:claude-paul'" in capsys.readouterr().out


def test_team_show_view_carries_the_schedules_login_label():
    doc = {"teams": {"ao-new": {"schedule": {"start": "reset", "login": "claude-code:claude-paul", "window": "5h"}}}}
    got = team_show.view("ao-new", doc, {"claude-code:claude-paul": {"label": "work laptop"}}, {}, "kmaster", None, [])
    assert got["login_label"] == "work laptop"


def test_ao_team_list_tells_an_unread_switched_team_and_a_refused_name_by_label(monkeypatch, capsys):
    # finding 2: a switched team the read refuses keeps its label, and so does a name two repos define (§4.7)
    doc = {"teams": {"ao-new": {"repo": "shiftlead", "label": "Builders"}, "twice": {"label": "Twice over"}}}
    org = orgmod.Org(refused={"twice": "twice is defined by a and b"})
    monkeypatch.setattr(cli, "_org_here", lambda: org)

    def call(m, **kw):
        if m == "team_show":
            raise cli.AgentError("the home is not in reach")
        return [] if m == "list" else {}

    monkeypatch.setattr(cli, "call_sync", call)
    monkeypatch.setattr(teamrun, "waiting_of_home", lambda call: {})
    monkeypatch.setattr(cli.settings_mod, "read", lambda: doc)
    assert cli.main(["team", "list"]) == 0
    out = capsys.readouterr().out
    lines = {x.split("  ")[0]: " ".join(x.split()) for x in out.splitlines()}  # each by its padded name
    assert lines['ao-new (shown as "Builders")'].endswith(
        "not read: the home is not in reach repo: shiftlead [settings.yml]"
    )
    assert lines['twice (shown as "Twice over")'].endswith("refused: twice is defined by a and b")
    assert cli.main(["--json", "team", "list"]) == 0
    rows = {r["name"]: r for r in yaml.safe_load(capsys.readouterr().out)["teams"]}
    assert rows["ao-new"]["label"] == "Builders" and rows["ao-new"]["unread"]


def test_a_joins_pin_cleared_clause_names_the_account_by_its_label():
    # finding 3: every clause of the `<change>` names the account by its label
    data = logins.empty()
    data["logins"]["claude-code:claude-paul"] = {"folder": "/f", "pin": "sonnet"}
    data["logins"]["claude-code:paul-k"] = {"folder": "/g", "label": "Paul"}
    told = 'claude-code:paul-k (shown as "Paul")'
    got = logins.join(data, "claude-paul", "claude-code:paul-k", families=lambda a: ["opus"])
    assert got == f"claude-code:claude-paul joined {told}; its pin sonnet cleared, as {told} offers no sonnet"
    data["logins"]["claude-code:claude-paul"] = {"folder": "/f", "pin": "sonnet"}
    got = logins.join(data, "claude-paul", "claude-code:paul-k", families=lambda a: None)
    assert got.endswith(f"as {told}'s families are not read yet: Check again, then pin")


def test_a_moved_reserves_sentences_name_each_account_as_told():
    doc = {"usage_gate": {"claude-code:a": {"week": 30}, "claude-code:b": {"5h": 10}}}
    names = {"claude-code:a": 'claude-code:a (shown as "A")', "claude-code:b": 'claude-code:b (shown as "B")'}
    said = settings_mod.move_reserve(doc, "claude-code:a", "claude-code:b", False, lambda k: names.get(k, k))
    assert said == ['claude-code:b (shown as "B") takes claude-code:a (shown as "A")\'s week reserve 30']
    doc = {"usage_gate": {"claude-code:a": {"week": 30}}}
    assert settings_mod.move_reserve(doc, "claude-code:a", "claude-code:b", False) == [
        "claude-code:b takes claude-code:a's week reserve 30"
    ]


def test_a_logins_label_never_goes_to_an_account_it_has_left(tmp_path):
    # finding 4: b joins claude-code:a, then a (labelled) joins claude-code:c; claude-code:a, b's alone, has no label
    data = logins.empty()
    for n in ("a", "b", "c"):
        data["logins"][f"claude-code:{n}"] = {"folder": f"/{n}"}
    data["logins"]["claude-code:a"]["label"] = "A's laptop"
    logins.join(data, "b", "claude-code:a")
    assert logins.label_of(data, "claude-code:a", account=True) == "A's laptop"  # still a's own account
    logins.join(data, "a", "claude-code:c")
    assert logins.label_of(data, "claude-code:a", account=True) is None
    assert logins.label_of(data, "claude-code:a") == "A's laptop"  # the login keeps its own label
    assert logins.shown(data, "claude-code:a", account=True) == "claude-code:a"
    (tmp_path / logins.LOGINS_FILE).write_text(yaml.safe_dump(data))
    assert "claude-code:a" not in agent_settings.key_labels(tmp_path)
    assert agent_settings.key_labels(tmp_path, accounts=False)["claude-code:a"] == "A's laptop"


def test_ao_tools_tells_an_unlabelled_login_own_account_by_the_logins_label(monkeypatch, capsys):
    # review of d296bac1, finding 3: `ao tools` reads an account's label as `ao gate` does (`logins.label_of`)
    r = _tools_reply()
    r["tools"][0]["accounts"][0].update(label=None, label_shown="work laptop")
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: r)
    a = cli.build_parser().parse_args(["tools"])
    assert a.fn(a) == 0
    assert 'account claude-code:paul (shown as "work laptop")  max, subscription' in capsys.readouterr().out


def _two_sets() -> dict:
    return {
        "cut_over": "2026-12-01",
        "builtins": {"default": {"label": "Day seats"}, "night": {"label": "Night seats"}},
        "repos": {"ao": {"builtins": "night"}},
    }


def test_ao_builtins_show_tells_every_set_it_names_by_its_label(capsys):
    # review of d296bac1, finding 1: the `sets:` and `repo` rows, not the head alone (§4.2b)
    got = team_show.builtins_view(name="night", doc=_two_sets(), rows={}, roots=["/x/ao", "/x/b"], director=False)
    assert got["repos"] == [
        {"repo": "ao", "set": "night", "set_label": "Night seats"},
        {"repo": "b", "set": "default", "set_label": "Day seats"},
    ]
    cli._builtins_show_prose(got)
    out = capsys.readouterr().out
    assert out.startswith('night (shown as "Night seats"): used by ao')
    assert (
        'sets: default (shown as "Day seats") (cannot run a seat), night (shown as "Night seats") (cannot run a seat)'
        in out
    )
    assert 'repo ao: night (shown as "Night seats")' in out
    assert 'repo b: default (shown as "Day seats")' in out
    # the *cannot run* lines are the page's words: the set by name alone (§4.2b)
    assert "night cannot run the tech lead: its login list is empty" in out


def test_ao_team_show_tells_its_built_in_set_by_its_label(capsys):
    doc = {**_two_sets(), "teams": {"t": {"repo": "ao", "host": "home", "flow": "build", "logins": []}}}
    got = team_show.view("t", doc, {}, {"word": "stopped", "sessions": 0, "by": None}, "home", None, ())
    assert got["builtins"] == "night" and got["builtins_label"] == "Night seats"
    cli._team_show_prose({**got, "team": "t"})
    assert 'built-in set: night (shown as "Night seats")' in capsys.readouterr().out
    unlabelled = {**got, "team": "t", "builtins_label": None}
    cli._team_show_prose(unlabelled)
    assert "built-in set: night\n" in capsys.readouterr().out


def test_a_settings_line_tells_each_login_and_set_it_names_as_a_value_by_its_label(tmp_path):
    """The read at 3cd4b927 (TD-2465, its blocking finding): a login named as a value — a team's or a built-in set's
    `logins`, a switched team's `schedule.login` — and a built-in set a repo's `builtins` names are told by their
    labels, by position (§4.2b *Where it lives*); the same word as a value anywhere else stays bare."""
    data = logins.empty()
    data["logins"]["claude-code:claude-paul"] = {"folder": "/f", "label": "work laptop"}
    data["logins"]["claude-code:plain"] = {"folder": "/g"}
    (tmp_path / logins.LOGINS_FILE).write_text(yaml.safe_dump(data))
    before = {
        "builtins": {"night": {"label": "Night seats", "logins": []}},
        "teams": {"night": {"label": "Night", "logins": [], "schedule": {"login": "claude-code:plain"}}},
        "repos": {"ao": {"note": "claude-code:claude-paul"}},
    }
    after = {
        "builtins": {"night": {"label": "Night seats", "logins": ["claude-code:claude-paul"]}},
        "teams": {
            "night": {
                "label": "Night",
                "logins": ["claude-code:plain", "claude-code:claude-paul"],
                "schedule": {"login": "claude-code:claude-paul"},
            }
        },
        "repos": {"ao": {"builtins": "night", "note": "night"}},
    }
    got = defs.changes(
        before,
        after,
        labels=agent_settings.settings_labels(before, after, tmp_path),
        values=agent_settings.settings_values(before, after, tmp_path),
    )
    assert got == [
        'builtins.night (shown as "Night seats").logins [] → [claude-code:claude-paul (shown as "work laptop")]',
        'repos.ao.builtins none → night (shown as "Night seats")',
        "repos.ao.note claude-code:claude-paul → night",  # a value nowhere a label is told: bare
        'teams.night (shown as "Night").logins [] → [claude-code:plain, claude-code:claude-paul (shown as "work '
        'laptop")]',
        'teams.night (shown as "Night").schedule.login claude-code:plain → claude-code:claude-paul (shown as "work '
        'laptop")',
    ]
    line = agent_settings.settings_message(before, after, home=tmp_path)
    assert line.startswith(
        'settings: builtins.night (shown as "Night seats").logins [] → [claude-code:claude-paul (shown as "work '
    )


def test_a_value_list_with_no_label_reads_as_it_did():
    before = {"teams": {"t": {"logins": []}}}
    after = {"teams": {"t": {"logins": ["claude-code:a"]}}}
    values = {("teams", "*", "logins"): {"claude-code:b": "B"}}
    assert defs.changes(before, after, values=values) == ["teams.t.logins [] → ['claude-code:a']"]


def test_a_reserve_moves_commit_line_tells_the_account_left_by_the_label_read_before_the_join(tmp_path):
    """The read at 3cd4b927, its second finding: the account a join empties has no entry in `logins.yml` once the join
    is written, so the move's commit line takes the label the join read before it (`told`)."""
    (tmp_path / logins.LOGINS_FILE).write_text(yaml.safe_dump(logins.empty()))
    before = {"usage_gate": {"claude-code:api": {"week": 20}, "claude-code:paul-k": {"week": 10}}}
    after = {"usage_gate": {"claude-code:paul-k": {"week": 20}}}
    told = {"claude-code:api": "API key", "claude-code:paul-k": None}
    line = agent_settings.settings_message(before, after, home=tmp_path, told=told)
    assert line == (
        'settings: usage_gate.claude-code:api (shown as "API key").week 20 → none; '
        "usage_gate.claude-code:paul-k.week 10 → 20"
    )
