"""TD-2072, design §4.9e *The three commands*, *The window*, *Going back*: `ao switch-over move` runs the window's nine
steps on the home and `ao switch-over undo` puts it back, asking once; step 2 reads each ssh node's last `switched`
report from the home's host agent."""

from __future__ import annotations

import io
import json
from pathlib import Path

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


# `ao switch-over move --rehearse` (§4.9e *The three commands*, *Blockers*): the window on a copy in a scratch
# directory, stopping and starting nothing, running past a blocker of the day, refusing on one to cure beforehand, and
# printing what the home would hold.


def _tree(h):
    return {p.relative_to(h): p.read_bytes() for p in sorted(h.rglob("*")) if p.is_file()}


def _scratch(tmp_path, monkeypatch):
    import tempfile

    t = tmp_path / "scratch"
    t.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(t))
    return t


def test_rehearse_prints_what_the_home_would_hold_and_changes_nothing_with_a_team_started(
    today, tmp_path, monkeypatch, capsys
):
    from sessionorc import models

    h, calls = today
    (h / "host.json").write_text(json.dumps({"teams": {"grind": {"started": {"since": "x", "by": "person"}}}}))
    live = models.Session(id="w2", name="w2", kind="claude", adapter="claude-code", dir="/w", team="grind",
                          unattended=True, profile="p")  # fmt: skip
    (h / "sessions" / "w2.json").write_text(json.dumps(live.to_dict()))
    scratch = _scratch(tmp_path, monkeypatch)
    assert cli.main(["switch-over", "move"]) == 1, "the move itself refuses on the blockers of the day"
    assert "session w2" in capsys.readouterr().err
    before = _tree(h)
    assert cli.main(["switch-over", "move", "--rehearse"]) == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    assert out.startswith("rehearsed on a copy; the home would hold:\n")
    assert "--- logins.yml ---" in out and "claude-code:paul" in out and "--- profiles.yml: removed ---" in out
    assert "--- settings.yml ---" in out and "cut_over:" in out and "--- org.yml ---" in out
    assert "sessions: 2 stored records given a login" in out and "team grind: stopped at " in out
    assert calls == [], "a rehearsal stops and starts no host agent"
    assert _tree(h) == before, "nothing of the home's is written, its journal neither"
    assert list(scratch.iterdir()) == [], "the scratch copy is removed"


def test_rehearse_refuses_on_a_blocker_to_cure_beforehand_naming_no_agent_left_stopped(today, monkeypatch, capsys):
    h, calls = today
    doc = yaml.safe_load((h / "switch-over" / "answers.yml").read_text())
    doc["hosts"]["h"]["logins"] = {}  # the profile's folder left unnamed
    (h / "switch-over" / "answers.yml").write_text(yaml.safe_dump(doc))
    before = _tree(h)
    assert cli.main(["switch-over", "move", "--rehearse"]) == 1
    err = capsys.readouterr().err
    assert "ao switch-over move --rehearse: the check refuses the move" in err and "left stopped" not in err
    assert _tree(h) == before and calls == []


def test_a_failed_step_in_a_rehearsal_names_no_agent_left_stopped(today, tmp_path, monkeypatch):
    h, _calls = today

    def fail(*a, **kw):
        raise OSError("the settings could not be written")

    monkeypatch.setattr(sm, "home_settings", fail)
    with pytest.raises(sm.MoveError) as e:
        sm.rehearse(h / "switch-over" / "answers.yml", tmp_path / "copy", host="h", repos=[], home=h, nodes={})
    assert "could not be written" in str(e.value) and "left stopped" not in str(e.value)


def test_a_rehearsal_moves_a_container_nodes_copy_and_reads_its_paths_as_the_homes(today, tmp_path):
    from types import SimpleNamespace

    h, _calls = today
    node = h / "nodes" / "box" / "home"
    node.mkdir(parents=True)
    (node / "profiles.yml").write_text("profiles: {box: {config_dir: /shiftlead/profiles/box}}\n")
    doc = yaml.safe_load((h / "switch-over" / "answers.yml").read_text())
    doc["hosts"]["box"] = {"logins": {"claude-code:/shiftlead/profiles/box": {"name": "box"}}}
    (h / "switch-over" / "answers.yml").write_text(yaml.safe_dump(doc))
    before = _tree(h)
    copy = tmp_path / "copy"
    nodes = {"box": SimpleNamespace(node_dir=node.parent)}
    sm.rehearse(h / "switch-over" / "answers.yml", copy, host="h", repos=[], home=h, nodes=nodes)
    assert _tree(h) == before
    assert not (copy / "nodes/box/home/profiles.yml").exists() and (copy / "nodes/box/home/logins.yml").is_file()
    lines = sm.rehearsal_lines(copy, h)
    assert "--- nodes/box/home/logins.yml ---" in lines and "--- nodes/box/home/profiles.yml: removed ---" in lines
    text = "\n".join(lines)
    assert "    folder: /shiftlead/profiles/box" in lines and str(copy) not in text, "the node's folder, inside it"


def test_a_rehearsal_refuses_a_container_nodes_home_outside_the_homes(today, tmp_path):
    from types import SimpleNamespace

    h, _calls = today
    with pytest.raises(sm.MoveError, match="lies under the home's"):
        sm.rehearse(
            h / "switch-over" / "answers.yml", tmp_path / "copy", host="h", repos=[], home=h,
            nodes={"far": SimpleNamespace(node_dir=tmp_path / "elsewhere")},
        )  # fmt: skip


def test_a_rehearsal_reads_a_container_nodes_login_folders_where_they_are_on_the_home(today, tmp_path):
    """The copy holds a node's home, not its login folders: they are read at the node's directory on the home, so the
    rehearsal finds the account each signs in to, as the move does, and refuses where two share one."""
    from types import SimpleNamespace

    h, _calls = today
    node = h / "nodes" / "box" / "home"
    node.mkdir(parents=True)
    (node / "profiles.yml").write_text(
        "profiles:\n  a: {config_dir: /shiftlead/profiles/a}\n  b: {config_dir: /shiftlead/profiles/b}\n"
    )
    doc = yaml.safe_load((h / "switch-over" / "answers.yml").read_text())
    doc["hosts"]["box"] = {"logins": {f"claude-code:/shiftlead/profiles/{n}": {"name": n} for n in "ab"}}
    (h / "switch-over" / "answers.yml").write_text(yaml.safe_dump(doc))
    seen = []

    class Spy:
        def default_home(self, _env):
            return tmp_path / "default"

        def model_family(self, _model):
            return None

        def identity(self, home, _salt):
            seen.append(Path(home))
            return {"match": "one account"} if Path(home).is_relative_to(node.parent) else None

    with pytest.raises(sm.MoveError) as e:
        sm.rehearse(
            h / "switch-over" / "answers.yml", tmp_path / "copy", host="h", repos=[], home=h,
            nodes={"box": SimpleNamespace(node_dir=node.parent)}, adapter_of=lambda _n: Spy(),
        )  # fmt: skip
    assert "host box: the keys claude-code:a, claude-code:b are signed in as one account" in str(e.value)
    assert node.parent / "profiles" / "a" in seen and not any(p.is_relative_to(tmp_path / "copy") for p in seen)
