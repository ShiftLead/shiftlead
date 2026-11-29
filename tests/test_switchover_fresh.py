"""TD-2072, design §4.9e *A fresh home is switched by the same move*: on a home with no profiles and no teams the
check finds no blocker and `ao switch-over move` runs with no answers file, writing an empty `logins.yml`,
`builtins.default` with the package's models and an empty list, and the marker; a home with a team, a declared
profile or a director still asks for the answers."""

from __future__ import annotations

import io
import json

import pytest
import yaml

from sessionorc import builtinstore, containers
from shiftlead import cli
from shiftlead import switchover_move as sm


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """A home with nothing in it on host `h`: no profiles, no org, no settings; the host agents counted, never run."""
    h = tmp_path / "fresh"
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
    return h, calls


PACKAGE = {k: builtinstore.model({}, k) for k in builtinstore.SEAT_KEYS}


def test_the_check_on_a_fresh_home_finds_no_blocker_and_makes_no_login(fresh, capsys):
    assert cli.main(["switch-over", "check"]) == 0
    out = capsys.readouterr().out
    assert "no blockers" in out and "answers file" not in out
    assert "none: no profile here names a registered tool" in out, "the placeholder's folder becomes no login"
    assert "a fresh home: the move writes these models, no login and an empty logins.yml, asking no answers" in out


def test_move_switches_a_fresh_home_with_no_answers_and_undo_puts_it_back(fresh, monkeypatch, capsys):
    h, calls = fresh
    assert cli.main(["switch-over", "move"]) == 0, capsys.readouterr().err
    assert "switched over at " in capsys.readouterr().out
    assert calls == ["stop", "start"]
    assert not (h / "switch-over" / "answers.yml").exists(), "no answers file is written"
    assert yaml.safe_load((h / "logins.yml").read_text())["logins"] == {}
    settings = yaml.safe_load((h / "settings.yml").read_text())
    assert settings["cut_over"]
    assert settings["builtins"] == {"default": {"models": PACKAGE, "logins": []}}
    assert "teams" not in settings
    assert not (h / "org.yml").exists() and not (h / "profiles.yml").exists()
    journal = json.loads(sm.journal_file(h).read_text())
    assert journal["answers"] == sm.NO_ANSWERS and journal["done"] == list(sm.STEPS)
    assert cli.main(["switch-over", "move"]) == 0, "a second run finds every step done"
    assert calls == ["stop", "start"]

    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert cli.main(["switch-over", "undo"]) == 0, capsys.readouterr().err
    assert not (h / "logins.yml").exists() and not (h / "settings.yml").exists()


def test_an_answers_file_written_under_a_fresh_window_refuses_the_resume(fresh, monkeypatch, capsys):
    h, calls = fresh

    def killed(*_a, **_k):
        raise OSError("killed")

    monkeypatch.setattr(sm, "back_up", killed)
    assert cli.main(["switch-over", "move"]) == 1
    assert "step 'back-up' failed: killed" in capsys.readouterr().err
    assert json.loads(sm.journal_file(h).read_text())["answers"] == sm.NO_ANSWERS
    (h / "switch-over" / "answers.yml").write_text("teams: {}\n")
    assert cli.main(["switch-over", "move"]) == 1
    assert "changed since this window began" in capsys.readouterr().err
    assert calls == ["stop"], "the agents are left stopped, as any failed step leaves them"


def test_rehearse_on_a_fresh_home_runs_with_no_answers_and_changes_nothing(fresh, capsys):
    h, calls = fresh
    assert cli.main(["switch-over", "move", "--rehearse"]) == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    assert "logins.yml" in out and "settings.yml" in out
    assert calls == [] and not (h / "logins.yml").exists() and not (h / "settings.yml").exists()


@pytest.mark.parametrize(
    "shape",
    [
        {"org.yml": {"teams": {"grind": {"repo": "r", "manager": {"role": "person"}, "members": []}}}},
        {"org.yml": {"director": {}}},
        {"profiles.yml": {"profiles": {"p": {"config_dir": "/tmp/claude-p"}}}},
    ],
    ids=["a team", "a director", "a declared profile"],
)
def test_a_home_with_a_team_a_director_or_a_profile_is_not_fresh_and_wants_the_answers(fresh, shape, capsys):
    h, calls = fresh
    for name, doc in shape.items():
        (h / name).write_text(yaml.safe_dump(doc))
    assert cli.main(["switch-over", "check"]) == 1
    assert "there is no answers file" in capsys.readouterr().out
    assert cli.main(["switch-over", "move"]) == 1
    assert "answers" in capsys.readouterr().err
    assert calls == [] and not sm.journal_file(h).exists(), "refused before any journal"
