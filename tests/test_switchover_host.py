"""TD-2072, design §4.9e *The window* step 2 and *Going back*: `ao switch-over move --host` on an ssh node runs its own
check, stops its host agent, backs up its files, writes its `logins.yml` from its profiles by its own answers file and
gives its records a login, then starts its agent again, from its own journal; `ao switch-over undo --host` puts it
back. Neither runs on the home, and a container node is the home's to move."""

from __future__ import annotations

import io
import json
import shutil

import pytest
import yaml

from sessionorc import logins as logins_mod
from shiftlead import cli
from shiftlead import switchover_move as sm


@pytest.fixture
def node(tmp_path, monkeypatch):
    """An ssh node `n1` of the first shape: one profile on its own folder, a stored record, and its own answers file
    holding its `hosts:` part; its host agent's stop and start counted, never run."""
    h = tmp_path / "n1"
    h.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(h))
    registry = h / "repos.txt"
    registry.write_text("")
    monkeypatch.setattr(
        cli.hosts, "local_host", lambda: cli.hosts.Host(name="n1", vscode_host="n1", repos_registry=registry)
    )
    monkeypatch.setattr(cli.hosts, "is_node", lambda: True)
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(sm, "agents_stop", lambda **kw: calls.append(("stop", kw.get("nodes"))))
    monkeypatch.setattr(sm, "agents_start", lambda **kw: calls.append(("start", kw.get("nodes"))))
    folder = tmp_path / "claude-p"
    (h / "profiles.yml").write_text(f"profiles:\n  p: {{config_dir: {folder}}}\n")
    (h / "hosts.yml").write_text("home: h\n")
    (h / "sessions").mkdir()
    (h / "sessions" / "w1.json").write_text(
        json.dumps({"id": "w1", "name": "w1", "adapter": "claude-code", "profile": "p", "state": "exited"})
    )
    (h / "switch-over").mkdir()
    doc = {"hosts": {"n1": {"logins": {f"claude-code:{folder}": {"name": "paul"}}}}}
    (h / "switch-over" / "answers.yml").write_text(yaml.safe_dump(doc))
    return h, calls


def _files(h):
    names = ("profiles.yml", "hosts.yml", "logins.yml", "settings.yml", "org.yml")
    out = {n: (h / n).read_bytes() if (h / n).is_file() else None for n in names}
    out["sessions"] = {p.name: json.loads(p.read_text()) for p in sorted((h / "sessions").glob("*.json"))}
    return out


def test_move_host_switches_the_node_and_undo_host_puts_it_back_byte_for_byte(node, monkeypatch, capsys):
    h, calls = node
    before = _files(h)
    assert cli.main(["switch-over", "move", "--host"]) == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    assert "n1 switched over at " in out and "ao switch-over undo --host" in out
    assert calls == [("stop", {}), ("start", {})], "its own agent alone: an ssh node has no container node"
    assert not (h / "profiles.yml").exists()
    assert list(logins_mod.load(h)["logins"]) == ["claude-code:paul"]
    rec = json.loads((h / "sessions" / "w1.json").read_text())
    assert (rec["login"], rec["profile"]) == ("claude-code:paul", "paul")
    assert json.loads(sm.journal_file(h).read_text())["done"] == list(sm.HOST_STEPS)
    assert not (h / "settings.yml").exists() and not (h / "host.json").exists(), "no team, set or marker: the home's"
    assert cli.main(["switch-over", "move", "--host"]) == 0, "a second run finds every step done"
    assert len(calls) == 2

    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert cli.main(["switch-over", "undo", "--host"]) == 0, capsys.readouterr().err
    assert _files(h) == before
    assert calls[2:] == [("stop", {}), ("start", {})]
    assert not sm.journal_file(h).exists(), "the journal is moved aside"


def test_move_host_refuses_a_folder_its_answers_leave_unnamed_with_nothing_changed(node, capsys):
    h, calls = node
    (h / "switch-over" / "answers.yml").write_text("hosts: {}\n")
    before = _files(h)
    assert cli.main(["switch-over", "move", "--host"]) == 1
    assert "has no name in the answers" in capsys.readouterr().err
    assert calls == [] and _files(h) == before


@pytest.mark.parametrize("at", ["back_up", "host_logins", "records_moved"])
def test_a_node_window_killed_at_each_step_ends_where_a_straight_run_ends(node, tmp_path, monkeypatch, at, capsys):
    h, _calls = node
    keep = tmp_path / "keep"
    shutil.copytree(h, keep)
    assert cli.main(["switch-over", "move", "--host"]) == 0
    straight = _files(h)
    shutil.rmtree(h)
    shutil.copytree(keep, h)

    real = getattr(sm, at)
    monkeypatch.setattr(sm, at, lambda *a, **k: (_ for _ in ()).throw(OSError("killed")))
    assert cli.main(["switch-over", "move", "--host"]) == 1
    assert "killed" in capsys.readouterr().err
    monkeypatch.setattr(sm, at, real)
    assert cli.main(["switch-over", "move", "--host"]) == 0, capsys.readouterr().err
    assert _files(h) == straight


def test_move_and_undo_host_are_refused_on_the_home(node, monkeypatch, capsys):
    h, calls = node
    monkeypatch.setattr(cli.hosts, "is_node", lambda: False)
    for verb in ("move", "undo"):
        assert cli.main(["switch-over", verb, "--host"]) == 1
        assert "--host is an ssh node's own, run on it" in capsys.readouterr().err
    assert calls == [] and (h / "profiles.yml").exists()


def test_the_homes_move_and_undo_on_an_ssh_node_name_host(node, capsys):
    h, calls = node
    for verb in ("move", "undo"):
        assert cli.main(["switch-over", verb]) == 1
        assert f"this host is an ssh node: run ao switch-over {verb} --host here" in capsys.readouterr().err
    assert calls == [] and (h / "profiles.yml").exists()


def test_a_container_node_is_the_homes_to_move(node, monkeypatch, capsys):
    from sessionorc import containers

    monkeypatch.setenv("SHIFTLEAD_HOME", f"{containers.INSIDE}/home")
    assert cli.main(["switch-over", "move", "--host"]) == 1
    assert "this is a container node: the home's move moves it" in capsys.readouterr().err
    assert cli.main(["switch-over", "undo"]) == 1
    assert "this is a container node: the home's undo puts it back" in capsys.readouterr().err


def test_move_host_refuses_rehearse_with_nothing_stopped_or_moved(node, capsys):
    """TD-2409: a rehearsal is the home's; on an ssh node `--host --rehearse` must never run the real move."""
    h, calls = node
    before = _files(h)
    assert cli.main(["switch-over", "move", "--host", "--rehearse"]) == 1
    assert "--rehearse is the home's" in capsys.readouterr().err
    assert calls == [] and _files(h) == before
    assert not sm.journal_file(h).exists()


def test_a_blocker_found_only_once_the_agent_is_stopped_starts_it_again_and_changes_nothing(node, monkeypatch, capsys):
    """TD-2409, §4.9e *The window* step 3: the check is read once more with the agent stopped, by the same reading."""
    from shiftlead import switchover

    h, calls = node
    before = _files(h)
    readings: list[int] = []

    def blockers(*_a, **_k):
        readings.append(1)
        return [] if len(readings) == 1 else [switchover.Blocker("host n1", "a team started", "stop it")]

    monkeypatch.setattr(switchover, "host_blockers", blockers)
    assert cli.main(["switch-over", "move", "--host"]) == 1
    err = capsys.readouterr().err
    assert "refuses the move" in err and "a team started" in err
    assert "started again and nothing has changed" in err
    assert len(readings) == 2
    assert calls == [("stop", {}), ("start", {})]
    assert _files(h) == before


def test_an_unparsable_profiles_file_is_refused_as_a_blocker_to_mend(node, capsys):
    """TD-2409: a `profiles.yml` that does not parse is the check's blocker, naming the file and its cure."""
    h, calls = node
    (h / "profiles.yml").write_text("profiles: [unclosed\n")
    before = _files(h)
    assert cli.main(["switch-over", "move", "--host"]) == 1
    err = capsys.readouterr().err
    assert "profiles.yml cannot be read" in err and "mend it" in err
    assert calls == [] and _files(h) == before


def test_a_failure_outside_a_step_names_both_ways_on(node, monkeypatch, capsys):
    """TD-2409: a failure outside a step (the journal's write) is told with both ways on, never a traceback."""
    monkeypatch.setattr(sm, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert cli.main(["switch-over", "move", "--host"]) == 1
    err = capsys.readouterr().err
    assert "disk full" in err and "run it again" in err and "ao switch-over undo --host" in err


def test_move_host_json_prints_one_reply(node, capsys):
    """TD-2706, §4.7: `move --host --json` prints one JSON reply on stdout naming the host, the steps done and the
    backup."""
    h, calls = node
    doc = yaml.safe_load((h / "profiles.yml").read_text())
    doc["profiles"]["p"]["model"] = "claude-opus-4-1"
    (h / "profiles.yml").write_text(yaml.safe_dump(doc))
    assert cli.main(["switch-over", "move", "--host", "--json"]) == 0, capsys.readouterr().err
    got = json.loads(capsys.readouterr().out)
    assert got["host"] == "n1" and got["switched"] and got["backup"]
    assert got["done"] == list(sm.HOST_STEPS)
    assert got["models_left"] == [
        "n1: login claude-code:paul: p ran claude-opus-4-1, family opus: pin opus on the login's Settings to keep it"
    ]
    assert calls == [("stop", {}), ("start", {})]
