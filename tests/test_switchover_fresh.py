"""TD-2072, design §4.9e *A fresh home is switched by the same move*: on a home with no profiles and no teams the
check finds no blocker and `ao switch-over move` runs with no answers file, writing an empty `logins.yml`,
`builtins.default` with the package's models and an empty list, and the marker; a home with a team, a declared
profile or a director still asks for the answers."""

from __future__ import annotations

import io
import json
import os
import pwd
import shutil
import sys

import pytest
import yaml

from sessionorc import builtinstore, containers
from shiftlead import cli
from shiftlead import switchover_move as sm

# What the runner's own files are: named by `HOME` as it stood before any test, and by the account's entry.
_OWN = tuple(
    os.path.join(home, name)
    for named in (os.path.expanduser("~"), pwd.getpwuid(os.getuid()).pw_dir)
    for home in {named, os.path.realpath(named)}
    for name in (".claude", ".claude.json", ".shiftlead")
)
_opened: list[str] | None = None  # a list while one of this module's tests runs; an audit hook cannot be removed


def _record_opens(event: str, args: tuple) -> None:
    if _opened is None or event not in ("open", "os.listdir", "os.scandir") or not isinstance(args[0], str | bytes):
        return
    path = os.path.abspath(os.fsdecode(args[0]))
    if any(path == own or path.startswith(own + os.sep) for own in _OWN):
        _opened.append(path)


sys.addaudithook(_record_opens)


@pytest.fixture(autouse=True)
def no_file_of_the_runner(tmp_path_factory):
    """TD-2413: fails a test of this module that opens anything under the runner's own `~/.claude`, `~/.claude.json`
    or `~/.shiftlead`. The run's own temp directories may lie there."""
    global _opened
    _opened = []
    yield
    seen, _opened = _opened, None
    ours = str(tmp_path_factory.getbasetemp()) + os.sep
    assert not sorted({p for p in seen if not p.startswith(ours)}), "opened the runner's own files"


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """A home with nothing in it on host `h`: no profiles, no org, no settings; the host agents counted, never run."""
    h = tmp_path / "fresh"
    h.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(h))
    # the built-in default profile's folder is ~/.claude: a temp HOME keeps the check off the runner's own (TD-2413)
    me = tmp_path / "me"
    me.mkdir()
    monkeypatch.setenv("HOME", str(me))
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
        {"profiles.yml": {"profiles": {"default": {}}}},
    ],
    ids=["a team", "a director", "a declared profile", "a declared default with nothing set"],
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


def _state(h):
    out = {n: (h / n).read_text() if (h / n).is_file() else None for n in ("logins.yml", "settings.yml", "host.json")}
    out["done"] = json.loads(sm.journal_file(h).read_text())["done"]
    return out


@pytest.mark.parametrize("at", ["back_up", "host_logins", "home_settings", "teams_stopped", "marker"])
def test_a_fresh_window_killed_at_each_step_ends_where_a_straight_run_ends(fresh, tmp_path, monkeypatch, at):
    h, _calls = fresh
    assert cli.main(["switch-over", "move"]) == 0
    straight = _state(h)
    for f in list(h.iterdir()):
        if f.name != "repos.txt":
            shutil.rmtree(f) if f.is_dir() else f.unlink()

    real = getattr(sm, at)
    monkeypatch.setattr(sm, at, lambda *a, **k: (_ for _ in ()).throw(OSError("killed")))
    assert cli.main(["switch-over", "move"]) == 1
    assert sm.fresh_window(h / "switch-over" / "answers.yml", h), "the journal holds the fresh reading"
    monkeypatch.setattr(sm, at, real)
    assert cli.main(["switch-over", "move"]) == 0
    assert _state(h) == straight


def test_a_container_node_with_profiles_keeps_a_home_from_being_fresh(tmp_path):
    from types import SimpleNamespace

    from shiftlead import switchover

    org = SimpleNamespace(director=None)
    node = tmp_path / "nodes" / "c1"
    (node / "home").mkdir(parents=True)
    nodes = {"c1": SimpleNamespace(node_dir=node)}
    gone = tmp_path / "none.yml"
    assert switchover.fresh(gone, gone, [], org, nodes=nodes)
    (node / "home" / "profiles.yml").write_text("profiles: {}\n")
    assert not switchover.fresh(gone, gone, [], org, nodes=nodes)


def test_a_profiles_file_written_under_a_fresh_window_refuses_step_5_and_is_left_as_it_is(fresh, monkeypatch, capsys):
    # TD-2396: written by hand after the backup and before step 5, the backup does not hold it, so removing it would
    # keep nothing
    h, calls = fresh
    written = "profiles:\n  mine: {tool: claude-code}\n"
    back_up = sm.back_up

    def then_written(*a, **k):
        back_up(*a, **k)
        (h / "profiles.yml").write_text(written)

    monkeypatch.setattr(sm, "back_up", then_written)
    assert cli.main(["switch-over", "move"]) == 1
    err = capsys.readouterr().err
    assert (
        f"{h / 'profiles.yml'} was written during this window, begun on a fresh home, and is left as it is: "
        "run ao switch-over undo and begin a new window, or remove it and run ao switch-over move again"
    ) in err
    assert "the host agents are left stopped" in err
    assert (h / "profiles.yml").read_text() == written
    assert not (h / "logins.yml").exists()
    assert json.loads(sm.journal_file(h).read_text())["done"] == ["check", "nodes", "stop", "back-up"]
    assert calls == ["stop"]
    (h / "profiles.yml").unlink()  # one way on: remove it and run the move again
    assert cli.main(["switch-over", "move"]) == 0, capsys.readouterr().err
    assert calls == ["stop", "start"]


def test_a_container_nodes_profiles_file_written_under_a_fresh_window_refuses_step_5(fresh, monkeypatch, capsys):
    # TD-2401: a node's `profiles.yml` written after the backup is refused on and named, as the home's is
    from types import SimpleNamespace

    h, calls = fresh
    node = h / "nodes" / "c1"
    (node / "home").mkdir(parents=True)
    monkeypatch.setattr(containers, "container_nodes", lambda: {"c1": SimpleNamespace(node_dir=node)})
    written = "profiles:\n  mine: {tool: claude-code}\n"
    back_up = sm.back_up

    def then_written(*a, **k):
        back_up(*a, **k)
        (node / "home" / "profiles.yml").write_text(written)

    monkeypatch.setattr(sm, "back_up", then_written)
    assert cli.main(["switch-over", "move"]) == 1
    err = capsys.readouterr().err
    assert f"{node / 'home' / 'profiles.yml'} was written during this window, begun on a fresh home" in err
    assert str(h / "profiles.yml") not in err, "only the file that stands is named"
    assert (node / "home" / "profiles.yml").read_text() == written
    assert not (h / "logins.yml").exists() and not (node / "home" / "logins.yml").exists()
    assert json.loads(sm.journal_file(h).read_text())["done"] == ["check", "nodes", "stop", "back-up"]
    assert calls == ["stop"]
    (node / "home" / "profiles.yml").unlink()
    assert cli.main(["switch-over", "move"]) == 0, capsys.readouterr().err
    assert calls == ["stop", "start"]


def test_profiles_files_written_on_the_home_and_a_node_are_both_named_by_the_refusal(fresh, monkeypatch, capsys):
    # TD-2414: every file that stands is named by the one refusal, with the two ways on
    from types import SimpleNamespace

    h, calls = fresh
    node = h / "nodes" / "c1"
    (node / "home").mkdir(parents=True)
    monkeypatch.setattr(containers, "container_nodes", lambda: {"c1": SimpleNamespace(node_dir=node)})
    written = "profiles:\n  mine: {tool: claude-code}\n"
    files = [h / "profiles.yml", node / "home" / "profiles.yml"]
    back_up = sm.back_up

    def then_written(*a, **k):
        back_up(*a, **k)
        for f in files:
            f.write_text(written)

    monkeypatch.setattr(sm, "back_up", then_written)
    assert cli.main(["switch-over", "move"]) == 1
    assert (
        f"{files[0]}, {files[1]} were written during this window, begun on a fresh home, and are left as they are: "
        "run ao switch-over undo and begin a new window, or remove them and run ao switch-over move again"
    ) in capsys.readouterr().err
    assert [f.read_text() for f in files] == [written, written]
    assert not (h / "logins.yml").exists() and not (node / "home" / "logins.yml").exists()
    assert json.loads(sm.journal_file(h).read_text())["done"] == ["check", "nodes", "stop", "back-up"]
    assert calls == ["stop"]
    for f in files:
        f.unlink()
    assert cli.main(["switch-over", "move"]) == 0, capsys.readouterr().err
    assert calls == ["stop", "start"]


def test_a_home_with_an_answers_file_and_nothing_else_is_not_fresh(tmp_path):
    # TD-2408: the answers file alone keeps a home from being fresh, so its blockers and models are read
    from types import SimpleNamespace

    from shiftlead import switchover

    org = SimpleNamespace(director=None)
    gone = tmp_path / "none.yml"
    answers = tmp_path / "answers.yml"
    assert switchover.fresh(answers, gone, [], org, nodes={})
    answers.write_text("teams: {}\n")
    assert not switchover.fresh(answers, gone, [], org, nodes={})


def test_the_check_and_the_move_read_an_answers_file_on_an_otherwise_empty_home(fresh, capsys):
    h, calls = fresh
    (h / "switch-over").mkdir()
    answers = h / "switch-over" / "answers.yml"
    answers.write_text("builtins: [not, a, mapping]\n")
    assert cli.main(["switch-over", "check"]) == 1
    out = capsys.readouterr().out
    assert "builtins must each be a mapping" in out, "the answers' blocker stands"
    assert "a fresh home" not in out
    assert cli.main(["switch-over", "move"]) == 1
    assert "builtins must each be a mapping" in capsys.readouterr().err
    assert calls == [] and not (h / "settings.yml").exists(), "refused before any agent stops"

    doc = {
        "hosts": {"h": {"logins": {"claude-code:~/.claude": {"name": "paul"}}}},
        "builtins": {"default": {"models": {"tech-lead": "haiku"}, "logins": []}},
    }
    answers.write_text(yaml.safe_dump(doc))
    assert cli.main(["switch-over", "check"]) == 0, capsys.readouterr().out
    assert "a fresh home" not in capsys.readouterr().out
    assert cli.main(["switch-over", "move"]) == 0, capsys.readouterr().err
    settings = yaml.safe_load((h / "settings.yml").read_text())
    assert settings["builtins"]["default"]["models"]["tech-lead"] == "haiku", "the answers' model, not the package's"
    assert "claude-code:paul" in (h / "logins.yml").read_text(), "the login the answers name, where fresh makes none"
    assert json.loads(sm.journal_file(h).read_text())["answers"] != sm.NO_ANSWERS
