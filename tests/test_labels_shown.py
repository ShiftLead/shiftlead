"""A label is shown wherever it is set (design §4.2b *The page*, *Where it lives*; §4.7 `ao team list`; §4.9d *What a
team is*; TD-2465): `ao tools`' login tree, `ao team list`, `ao team show`, `ao builtins show` and a settings commit's
change line each tell a login, an account or a team by its label, the name beside it."""

from __future__ import annotations

import yaml

from sessionorc import agent_settings, defs, logins
from shiftlead import cli, teamrun
from shiftlead import org as orgmod


def test_the_settings_message_tells_a_labelled_key_by_its_label():
    before = {"usage_gate": {"claude-code:paul": {"week": 30}, "claude-code:other": {"week": 5}}}
    after = {"usage_gate": {"claude-code:paul": {"week": 20}, "claude-code:other": {"week": 6}}}
    got = defs.settings_message(before, after, labels={"claude-code:paul": "work laptop"})
    assert got == (
        "settings: usage_gate.claude-code:other.week 5 → 6; "
        'usage_gate.claude-code:paul (shown as "work laptop").week 30 → 20'
    )
    assert defs.settings_message(before, after) == (  # no labels: the raw key paths, as before
        "settings: usage_gate.claude-code:other.week 5 → 6; usage_gate.claude-code:paul.week 30 → 20"
    )


def test_agent_settings_composes_the_labels_from_logins_and_the_document(tmp_path):
    data = logins.empty()
    data["logins"]["claude-code:claude-paul"] = {"folder": "/f", "label": "work laptop", "account": "claude-code:paul"}
    data["logins"]["claude-code:plain"] = {"folder": "/g"}
    data["accounts"]["claude-code:paul"] = {"label": "Paul's Max"}
    data["logins"]["claude-code:solo"] = {"folder": "/h", "label": "solo login"}
    data["accounts"]["claude-code:solo"] = {"label": "solo account"}  # an account's label over a login's same key
    (tmp_path / logins.LOGINS_FILE).write_text(yaml.safe_dump(data))
    before = {"teams": {"ao-grind": {"repo": "r"}}}
    after = {
        "teams": {"ao-grind": {"repo": "r", "label": "ShiftLead builders"}},
        "usage_gate": {"claude-code:paul": {}},
    }
    got = agent_settings.settings_labels(before, after, home=tmp_path)
    assert got == {
        "claude-code:claude-paul": "work laptop",
        "claude-code:paul": "Paul's Max",
        "claude-code:solo": "solo account",
        "ao-grind": "ShiftLead builders",
    }
    after["usage_gate"]["claude-code:paul"] = {"week": 10}
    line = agent_settings.settings_message(before, after, home=tmp_path)
    assert 'teams.ao-grind (shown as "ShiftLead builders").label none → ShiftLead builders' in line
    assert 'usage_gate.claude-code:paul (shown as "Paul\'s Max").week none → 10' in line


def test_a_logins_file_that_does_not_read_gives_no_labels_and_never_refuses_the_line(tmp_path):
    (tmp_path / logins.LOGINS_FILE).write_text("- not a mapping\n")
    assert agent_settings.settings_labels({}, {}, home=tmp_path) == {}
    assert agent_settings.settings_message({"a": 1}, {"a": 2}, home=tmp_path) == "settings: a 1 → 2"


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
