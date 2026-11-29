"""TD-2072, design §4.9e *The three commands*, *The window*, *Going back*: `ao switch-over move` runs the window's nine
steps on the home and `ao switch-over undo` puts it back, asking once; step 2 reads each ssh node's last `switched`
report from the home's host agent."""

from __future__ import annotations

import io
import json

import pytest
import yaml

from sessionorc import containers
from shiftlead import cli
from shiftlead import switchover_move as sm


@pytest.fixture
def today(tmp_path, monkeypatch):
    """A first-shape home on host `h`: one profile on its own folder, one team, a director, a stored record; the host
    agents' stop and start counted, never run."""
    h = tmp_path / "today"
    h.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(h))
    registry = h / "repos.txt"
    registry.write_text("")
    monkeypatch.setattr(
        cli.hosts, "local_host", lambda: cli.hosts.Host(name="h", vscode_host="h", repos_registry=registry)
    )
    monkeypatch.setattr(cli.hosts, "is_node", lambda: False)
    monkeypatch.setattr(cli.hosts, "nodes", lambda: {})
    monkeypatch.setattr(containers, "container_nodes", lambda: {})
    calls: list[str] = []
    monkeypatch.setattr(sm, "agents_stop", lambda **kw: calls.append("stop"))
    monkeypatch.setattr(sm, "agents_start", lambda **kw: calls.append("start"))
    folder = tmp_path / "claude-p"
    (h / "profiles.yml").write_text(f"profiles:\n  p: {{config_dir: {folder}}}\n")
    team = {"repo": "r", "manager": {"role": "person"}, "members": [{"role": "grinder"}]}
    (h / "org.yml").write_text(
        yaml.safe_dump({"teams": {"grind": team}, "roles": {"grinder": {"profile": "p"}}, "director": {"profile": "p"}})
    )
    (h / "settings.yml").write_text(
        "# the person's own\nteams:\n  grind: {size: 2, schedule: {at: '09:00', profile: p}}\n"
    )
    (h / "hosts.yml").write_text("{}\n")
    (h / "sessions").mkdir()
    (h / "sessions" / "w1.json").write_text(
        json.dumps({"id": "w1", "name": "w1", "adapter": "claude-code", "profile": "p", "state": "exited"})
    )
    (h / "switch-over").mkdir()
    pick = {"flow": "design-wise", "logins": ["claude-code:paul"], "schedule_login": "claude-code:paul"}
    doc = {
        "hosts": {"h": {"logins": {f"claude-code:{folder}": {"name": "paul"}}}},
        "teams": {"grind": pick},
        "builtins": {"default": {"logins": ["claude-code:paul"]}},
        "director": {"model": "opus", "logins": ["claude-code:paul"]},
    }
    (h / "switch-over" / "answers.yml").write_text(yaml.safe_dump(doc))
    return h, calls


def _files(h):
    return {n: (h / n).read_bytes() if (h / n).is_file() else None for n in sm.FILES + (sm.LOGINS, sm.TEAMS)}


def test_move_runs_the_window_and_undo_puts_the_home_back_byte_for_byte(today, monkeypatch, capsys):
    h, calls = today
    before = _files(h)
    assert cli.main(["switch-over", "move"]) == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    assert "switched over at " in out and "ao switch-over undo puts it back" in out
    assert calls == ["stop", "start"]
    assert yaml.safe_load((h / "settings.yml").read_text())["cut_over"]
    assert not (h / "profiles.yml").exists() and (h / "logins.yml").is_file()
    assert json.loads((h / "sessions" / "w1.json").read_text())["login"] == "claude-code:paul"
    assert cli.main(["switch-over", "move"]) == 0, "a second run finds every step done and changes nothing"
    assert calls == ["stop", "start"]

    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert cli.main(["switch-over", "undo"]) == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    assert "undo loses what changed since the window began:" in out and "settings.yml: changed" in out
    assert "the home is put back from its backup" in out
    assert calls == ["stop", "start", "stop", "start"]
    assert _files(h) == before
    rec = json.loads((h / "sessions" / "w1.json").read_text())
    assert rec["profile"] == "p" and "login" not in rec
    assert not sm.journal_file(h).exists() and not sm.backup_dir(h).exists()


def test_undo_answered_no_or_at_end_of_input_changes_nothing(today, monkeypatch, capsys):
    h, calls = today
    assert cli.main(["switch-over", "move"]) == 0
    moved = _files(h)
    for said in ("n\n", ""):
        monkeypatch.setattr("sys.stdin", io.StringIO(said))
        assert cli.main(["switch-over", "undo"]) == 1
        assert "not undone, nothing changed" in capsys.readouterr().err
    assert _files(h) == moved and calls == ["stop", "start"] and sm.journal_file(h).is_file()


def test_undo_is_refused_once_a_team_is_started_and_with_no_window(today, monkeypatch, capsys):
    h, calls = today
    assert cli.main(["switch-over", "undo"]) == 1
    assert "there is no journal" in capsys.readouterr().err
    assert cli.main(["switch-over", "move"]) == 0
    host = json.loads((h / "host.json").read_text())
    host["teams"]["grind"].pop("stopped")
    (h / "host.json").write_text(json.dumps(host))
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert cli.main(["switch-over", "undo"]) == 1
    assert "team grind has been started since the cut-over" in capsys.readouterr().err
    assert calls == ["stop", "start"], "refused before the agents are stopped"


def test_undo_refused_at_the_second_reading_starts_the_agents_again_and_changes_nothing(today, monkeypatch, capsys):
    h, calls = today
    assert cli.main(["switch-over", "move"]) == 0
    moved = _files(h)

    def stop(**kw):  # a team started between the first reading and the stop
        calls.append("stop")
        host = json.loads((h / "host.json").read_text())
        host["teams"]["grind"]["started"] = {"at": "2026-11-29T08:00:00Z"}
        (h / "host.json").write_text(json.dumps(host))

    monkeypatch.setattr(sm, "agents_stop", stop)
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert cli.main(["switch-over", "undo"]) == 1
    assert "the host agents are started again" in capsys.readouterr().err
    assert calls == ["stop", "start", "stop", "start"]
    assert {k: v for k, v in _files(h).items() if k != sm.TEAMS} == {k: v for k, v in moved.items() if k != sm.TEAMS}


def test_move_refused_by_the_check_changes_nothing_and_stops_no_agent(today, capsys):
    h, calls = today
    (h / "switch-over" / "answers.yml").write_text(yaml.safe_dump({"teams": {}}))
    before = _files(h)
    assert cli.main(["switch-over", "move"]) == 1
    err = capsys.readouterr().err
    assert "the check refuses the move, and nothing has changed" in err
    assert _files(h) == before and calls == []


def test_move_on_a_node_is_refused(today, monkeypatch, capsys):
    monkeypatch.setattr(cli.hosts, "is_node", lambda: True)
    assert cli.main(["switch-over", "move"]) == 1
    assert cli.main(["switch-over", "undo"]) == 1
    assert "--host" in capsys.readouterr().err


def test_step_two_reads_each_ssh_nodes_report_from_the_home(today, monkeypatch, capsys):
    """An ssh node up and switched passes; one down keeps its earlier report; one the home has no report of, or one
    whose report is not switched, refuses before the agents stop. A container node is no ssh node."""
    h, calls = today
    nodes = {"up": {}, "gone": {}, "never": {}, "box": {"container": {"devcontainer": "/x"}}}
    monkeypatch.setattr(cli.hosts, "nodes", lambda: nodes)
    monkeypatch.setattr(containers, "container_nodes", lambda: {"box": object()})
    links = {
        "up": {"up": True, "switched": True},
        "gone": {"up": False, "why": "closed", "switched": False},
        "never": {"up": False, "why": "refused"},
    }
    monkeypatch.setattr(cli, "call_sync", lambda method, **kw: {"links": links} if method == "host" else {})
    assert cli._ssh_reports() == {"gone": False, "never": None, "up": True}
    nodes.pop("box")  # the move below moves no container node
    monkeypatch.setattr(containers, "container_nodes", lambda: {})
    assert cli.main(["switch-over", "move"]) == 1
    err = capsys.readouterr().err
    assert "host gone: is not switched" in err and "host never: does not answer and has no earlier report" in err
    assert "host up" not in err and "host box" not in err and calls == []
    assert json.loads(sm.journal_file(h).read_text())["done"] == ["check"]


def test_undo_failing_after_the_stop_leaves_the_agents_stopped_and_runs_again(today, monkeypatch, capsys):
    h, calls = today
    assert cli.main(["switch-over", "move"]) == 0
    before = sm.undo
    monkeypatch.setattr(sm, "undo", lambda root: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert cli.main(["switch-over", "undo"]) == 1
    assert "the host agents are left stopped; run ao switch-over undo again" in capsys.readouterr().err
    assert calls == ["stop", "start", "stop"]
    monkeypatch.setattr(sm, "undo", before)
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert cli.main(["switch-over", "undo"]) == 0, capsys.readouterr().err
    assert calls[-2:] == ["stop", "start"] and not sm.journal_file(h).exists()


def test_undo_whose_stop_and_start_again_fail_says_so_with_no_traceback(today, monkeypatch, capsys):
    h, calls = today
    assert cli.main(["switch-over", "move"]) == 0

    def fail(**kw):
        raise OSError("no systemd")

    monkeypatch.setattr(sm, "agents_stop", fail)
    monkeypatch.setattr(sm, "agents_start", fail)
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert cli.main(["switch-over", "undo"]) == 1
    err = capsys.readouterr().err
    assert "stopping the host agents failed (no systemd); nothing changed" in err
    assert "starting the host agents again failed (no systemd): start them yourself" in err
    assert sm.journal_file(h).is_file()
