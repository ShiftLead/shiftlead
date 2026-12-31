"""`ao team set <team>` (design §4.7 *`ao team set`*, §4.9d *Controls and verbs*, TD-3001): the team page's `team_set`
from a shell. The command reads `team_show` for the version and the flow's stages, checks only the stage names, and
sends every option in one call; the home decides the rest. Here the home is the settings mixin itself, on a scratch
`SHIFTLEAD_HOME`, so its refusals are its own words."""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from homes_stub import NoHomes

from sessionorc import settings as settings_mod
from sessionorc import teamstore as ts
from sessionorc.agent_common import RpcError
from sessionorc.agent_settings import SettingsMixin
from sessionorc.client import AgentError
from shiftlead import cli

STAGES = [{"key": "build", "name": "Build"}, {"key": "protected-read", "name": "Protected read"}]


class _Home(NoHomes, SettingsMixin):
    def __init__(self):
        self._bg = set()
        self.pushed = 0

    def _graph(self):
        return {}

    async def _push_settings(self):
        self.pushed += 1

    async def _commit_defs(self, message, files):
        pass

    async def rpc_tools(self):
        return {"tools": [{"adapter": "claude-code", "logins": [{"name": "max-a"}, {"name": "max-b"}]}]}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.setattr("sessionorc.agent_settings.hosts.local_host", lambda: SimpleNamespace(name="home"))
    settings_mod.save(
        {
            "cut_over": "2026-12-01",
            "teams": {
                "ao-grind": {
                    "repo": "shiftlead",
                    "host": "home",
                    "flow": "design-wise",
                    "at_once": {"build": 2, "old": 1},
                    "most": 6,
                    "logins": ["claude-code:max-a"],
                },
                "first": {"flow": "grind"},  # a team still on the first shape: not switched
            },
        }
    )
    h = _Home()
    h.flow_read = True
    h.calls = []

    def show(team):
        doc = settings_mod.load()
        switched = ts.switched(doc, team)
        numbers = (doc["teams"].get(team) or {}).get("at_once") or {}
        keys = [s["key"] for s in STAGES]
        flow = {
            "name": "design-wise",
            "read": h.flow_read,
            "stages": STAGES if h.flow_read else [],
            "no_such_stage": {k: n for k, n in numbers.items() if h.flow_read and k not in keys},
        }
        return {
            "team": team,
            "switched": switched,
            "version": ts.version(doc, team),
            "flow": flow if switched else None,
        }

    def call(method, **kw):
        h.calls.append((method, kw))
        if method == "team_show":
            assert kw.get("entries") is False
            return show(kw["team"])
        assert method == "team_set"
        if h.before_set:
            h.before_set()
        try:
            return asyncio.run(h.rpc_team_set(caller=os.environ.get("SHIFTLEAD_SESSION") or None, **kw))
        except RpcError as e:
            raise AgentError(str(e)) from None

    h.before_set = None
    monkeypatch.setattr(cli, "call_sync", call)
    return h


def _team():
    return settings_mod.load()["teams"]["ao-grind"]


def _sets(h):
    return [kw for m, kw in h.calls if m == "team_set"]


def test_at_once_and_most_in_one_write_printing_each_with_what_it_was(home, capsys):
    assert cli.main(["team", "set", "ao-grind", "--at-once", "Build=3", "--most", "4"]) == 0
    assert _team()["at_once"] == {"build": 3, "old": 1} and _team()["most"] == 4
    assert len(_sets(home)) == 1 and home.pushed == 1
    out = capsys.readouterr().out.splitlines()
    assert out == ["ao-grind build: at most 3 at once (was 2)", "ao-grind most: 4 (was 6)"]


def test_a_stage_by_its_key_and_by_its_name_with_spaces(home, capsys):
    assert cli.main(["team", "set", "ao-grind", "--at-once", "Protected read=2", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["set"] == {"at_once.protected-read": {"was": None, "now": 2}}
    assert set(got) == {"team", "change", "version", "set"}
    assert cli.main(["team", "set", "ao-grind", "--at-once", "protected-read=none"]) == 0
    assert "protected-read" not in _team()["at_once"]


def test_none_removes_a_no_such_stage_number_and_most_none_clears_the_limit(home, capsys):
    assert cli.main(["team", "set", "ao-grind", "--at-once", "old=none", "--most", "none"]) == 0
    assert _team()["at_once"] == {"build": 2} and "most" not in _team()
    assert _sets(home)[0]["clear"] == "most" and "most" not in _sets(home)[0]
    assert "ao-grind most: none (was 6)" in capsys.readouterr().out


def test_logins_and_label(home, capsys):
    assert cli.main(["team", "set", "ao-grind", "--logins", "claude-code:max-a,claude-code:max-b", "--label", "B"]) == 0
    assert _team()["logins"] == ["claude-code:max-a", "claude-code:max-b"] and _team()["label"] == "B"
    out = capsys.readouterr().out
    assert "ao-grind logins: claude-code:max-a, claude-code:max-b (was claude-code:max-a)" in out
    assert 'ao-grind label: "B" (was none)' in out
    assert cli.main(["team", "set", "ao-grind", "--logins", "", "--label", ""]) == 0
    assert _team()["logins"] == [] and "label" not in _team()


def test_a_login_the_home_does_not_hold_is_refused_and_nothing_is_written(home, capsys):
    assert cli.main(["team", "set", "ao-grind", "--logins", "claude-code:max-z", "--most", "3"]) == 1
    assert "no such login on this home (ao tools" in capsys.readouterr().err
    assert _team()["most"] == 6 and home.pushed == 0


@pytest.mark.parametrize(
    "argv, says",
    [
        (["--at-once", "Deploy=2"], "'Deploy' is no stage of design-wise: its stages are build, protected-read"),
        (["--at-once", "old=2"], "'old' is no stage of design-wise"),
        (["--at-once", "build=2", "--at-once", "Build=3"], "--at-once build and --at-once Build name one stage, build"),
    ],
)
def test_the_stage_names_are_the_commands_to_refuse(home, capsys, argv, says):
    assert cli.main(["team", "set", "ao-grind", *argv]) == 1
    assert says in capsys.readouterr().err and not _sets(home)


def test_every_at_once_is_refused_on_a_flow_not_read_and_the_rest_is_sent(home, capsys):
    home.flow_read = False
    assert cli.main(["team", "set", "ao-grind", "--at-once", "build=3"]) == 1
    assert "is not read" in capsys.readouterr().err and not _sets(home)
    assert cli.main(["team", "set", "ao-grind", "--most", "5"]) == 0 and _team()["most"] == 5


def test_a_stale_read_says_run_it_again(home, capsys):
    def page_press():
        doc = settings_mod.load()
        doc["teams"]["ao-grind"]["label"] = "pressed"
        settings_mod.save(doc)

    home.before_set = page_press
    assert cli.main(["team", "set", "ao-grind", "--most", "3"]) == 1
    assert "the team changed while this read it: run it again" in capsys.readouterr().err
    assert _team()["most"] == 6


def test_nothing_to_change_exits_0_and_writes_nothing(home, capsys):
    assert cli.main(["team", "set", "ao-grind", "--at-once", "build=2", "--most", "6", "--label", ""]) == 0
    assert capsys.readouterr().out.strip() == "nothing to change" and home.pushed == 0
    assert len(_sets(home)) == 1


def test_a_session_is_refused_even_when_every_option_equals_the_teams_values(home, capsys, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-worker")
    assert cli.main(["team", "set", "ao-grind", "--at-once", "build=2", "--most", "6"]) == 1
    err = capsys.readouterr().err
    assert "nothing to change" not in err and "change a team" in err and home.pushed == 0


@pytest.mark.parametrize("team", ["no-such", "first"])
@pytest.mark.parametrize("argv", [["--most", "none"], ["--at-once", "Build=none"]])
def test_a_name_that_is_no_switched_team_is_refused_in_the_homes_words(home, capsys, team, argv):
    assert cli.main(["team", "set", team, *argv]) == 1
    assert f"no switched team {team!r}" in capsys.readouterr().err
    sent = _sets(home)[0]
    assert sent.get("at_once", {"build": None}) == {"build": None}  # sent as its key, unchecked


@pytest.mark.first_shape
def test_before_the_cut_over_the_home_says_so(home, capsys):
    doc = settings_mod.load()
    del doc["cut_over"]
    settings_mod.save(doc)
    assert cli.main(["team", "set", "ao-grind", "--most", "3"]) == 1
    assert ts.BEFORE in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv, says",
    [
        ([], "ao team show"),
        (["--most", "three"], "--most takes a whole number or none"),
        (["--at-once", "build"], "--at-once takes <stage>=<n>"),
        (["--at-once", "build=x"], "--at-once build takes a whole number or none"),
    ],
)
def test_usage_errors_exit_2_before_any_read(home, capsys, argv, says):
    assert cli.main(["team", "set", "ao-grind", *argv]) == 2
    assert says in capsys.readouterr().err and not home.calls


def test_a_number_below_one_is_the_homes_to_refuse(home, capsys):
    assert cli.main(["team", "set", "ao-grind", "--most", "0"]) == 1
    assert "whole number of 1 or more" in capsys.readouterr().err


@pytest.mark.parametrize("verb", [["size", "ao-grind", "grind", "2"], ["max", "ao-grind", "off"]])
def test_size_and_max_after_the_cut_over_name_ao_team_set(home, capsys, monkeypatch, verb):
    monkeypatch.setattr(cli.teamstore, "first_shape_off", lambda: True)
    assert cli.main(["team", *verb]) == 1
    err = capsys.readouterr().err
    assert "ao team set <team> --at-once <stage>=<n>" in err and "--most <n>" in err


@pytest.mark.parametrize("verb", [["add", "ao-grind", "grind"], ["flow", "ao-grind"], ["on-work", "ao-grind", "ask"]])
def test_flow_add_and_on_work_keep_the_plain_refusal(home, capsys, monkeypatch, verb):
    monkeypatch.setattr(cli.teamstore, "first_shape_off", lambda: True)
    assert cli.main(["team", *verb]) == 1
    assert capsys.readouterr().err.strip() == f"error: {ts.GONE}"


@pytest.mark.parametrize("value, sent", [(",", ["", ""]), ("claude-code:max-a,,claude-code:max-b", None)])
def test_only_a_blank_logins_is_the_empty_list_and_each_part_goes_as_it_is(home, capsys, value, sent):
    assert cli.main(["team", "set", "ao-grind", "--logins", value]) == 1
    assert "'' is not a login" in capsys.readouterr().err
    assert _sets(home)[0]["logins"] == (sent or value.split(","))
    assert _team()["logins"] == ["claude-code:max-a"] and home.pushed == 0


def test_two_at_once_as_one_key_on_a_team_not_switched_is_the_homes_to_answer(home, capsys):
    assert cli.main(["team", "set", "first", "--at-once", "build=2", "--at-once", "Build=3"]) == 1
    err = capsys.readouterr().err
    assert "no switched team 'first'" in err and "name one stage" not in err
