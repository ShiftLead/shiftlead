"""`systemctl --user` from a session with no `XDG_RUNTIME_DIR` (design §4.1, §4.9e step 3, TD-2420): the move, its
undo and `ao service` set it to `/run/user/<uid>` as a login shell would, and name a user manager still out of reach
as that, never as no unit serving the home. `systemctl` is a fake standing in for `subprocess.run`."""

from __future__ import annotations

import os
import subprocess

import pytest

from shiftlead import service
from shiftlead import switchover_move as sm

pytestmark = pytest.mark.unit

NO_BUS = (
    "Failed to connect to bus: $DBUS_SESSION_BUS_ADDRESS and $XDG_RUNTIME_DIR not defined (consider using "
    "--machine=<user>@.host --user to connect to bus of other user)\n"
)


class UserManager:
    """`systemctl --user` whose bus answers only where the environment names `XDG_RUNTIME_DIR` (and `reachable`),
    with the agent's unit loaded and serving `serves`; records each argv."""

    def __init__(self, serves, reachable=True):
        self.serves, self.reachable, self.calls = str(serves), reachable, []

    def __call__(self, argv, **kw):
        assert argv[:2] == ["systemctl", "--user"]
        env = kw.get("env") or os.environ
        if not (self.reachable and env.get("XDG_RUNTIME_DIR")):
            return subprocess.CompletedProcess(argv, 1, "", NO_BUS)
        args = argv[2:]
        self.calls.append(tuple(args))
        if args[:3] == ["show", "-p", "Environment"]:
            return subprocess.CompletedProcess(argv, 0, f"SHIFTLEAD_HOME={self.serves}\n", "")
        if args[0] == "show":
            return subprocess.CompletedProcess(argv, 0, "loaded\n", "")
        return subprocess.CompletedProcess(argv, 0, "", "")


@pytest.fixture
def no_runtime_dir(tmp_path, monkeypatch):
    """A session's environment: no `XDG_RUNTIME_DIR`, and a `/run/user/<uid>` that exists (under `tmp_path`)."""
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(service, "RUNTIME_ROOT", tmp_path / "run-user")
    (tmp_path / "run-user" / str(os.getuid())).mkdir(parents=True)
    return tmp_path / "run-user" / str(os.getuid())


def test_the_runtime_dir_is_set_only_when_unset_and_present(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "RUNTIME_ROOT", tmp_path)
    assert "XDG_RUNTIME_DIR" not in service.user_systemd_env({}, uid=4242), "no directory, nothing set"
    (tmp_path / "4242").mkdir()
    assert service.user_systemd_env({}, uid=4242)["XDG_RUNTIME_DIR"] == str(tmp_path / "4242")
    assert service.user_systemd_env({"XDG_RUNTIME_DIR": ""}, uid=4242)["XDG_RUNTIME_DIR"] == str(tmp_path / "4242")
    kept = service.user_systemd_env({"XDG_RUNTIME_DIR": "/elsewhere", "A": "b"}, uid=4242)
    assert kept == {"XDG_RUNTIME_DIR": "/elsewhere", "A": "b"}, "one already set is kept"


def test_the_move_finds_the_active_unit_from_a_session_with_no_runtime_dir(no_runtime_dir, tmp_path, monkeypatch):
    home = tmp_path / "home"
    ctl = UserManager(serves=home)
    monkeypatch.setattr(subprocess, "run", ctl)
    said = []
    sm.agents_stop({}, home=home, say=said.append)
    sm.agents_start({}, home=home, say=said.append)
    assert ("stop", sm.AGENT_UNIT) in ctl.calls and ("start", sm.AGENT_UNIT) in ctl.calls
    assert said == [], "never told that no unit serves the home"


def test_ao_service_install_reaches_the_user_manager_from_a_session_with_no_runtime_dir(
    no_runtime_dir, tmp_path, monkeypatch
):
    from sessionorc import containers

    ctl = UserManager(serves=tmp_path)
    monkeypatch.setattr(subprocess, "run", ctl)
    monkeypatch.setattr(service, "UNIT_DIR", tmp_path / "units")
    monkeypatch.setattr(containers, "write_wheel", lambda: None)
    monkeypatch.setattr(service, "_home_history", lambda home: None)
    service.install()
    verbs = [c[0] for c in ctl.calls]
    assert verbs == ["daemon-reload", "enable", "restart"]


def test_an_unreachable_user_manager_is_named_as_that_by_the_move_and_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(service, "RUNTIME_ROOT", tmp_path / "absent")
    home = tmp_path / "home"
    monkeypatch.setattr(subprocess, "run", UserManager(serves=home))
    said = []
    with pytest.raises(sm.SystemdNotAsked, match="the user's systemd could not be asked: Failed to connect to bus"):
        sm.agents_stop({}, home=home, say=said.append)
    with pytest.raises(sm.SystemdNotAsked, match="could not be asked"):
        sm.agents_start({}, home=home, say=said.append)
    assert not any("no shiftlead-agent.service serves" in s for s in said)
    started = []
    step = sm.stop_step(lambda: sm.agents_stop({}, home=home), lambda: started.append(1), lambda: [])
    with pytest.raises(sm.MoveError) as e:
        step.run(sm.Journal(answers="x", at="t", done=[]))
    assert "could not be asked" in str(e.value) and "nothing has changed" in str(e.value)
    assert not isinstance(e.value, sm.LeftStopped) and started == [], "nothing was stopped, so nothing is started"


def test_an_unreachable_user_manager_is_named_by_ao_service(tmp_path, monkeypatch, capsys):
    from sessionorc import containers
    from shiftlead import cli

    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(service, "RUNTIME_ROOT", tmp_path / "absent")
    monkeypatch.setattr(subprocess, "run", UserManager(serves=tmp_path, reachable=False))
    monkeypatch.setattr(service, "UNIT_DIR", tmp_path / "units")
    monkeypatch.setattr(containers, "write_wheel", lambda: None)
    monkeypatch.setattr(service, "_home_history", lambda home: None)
    assert cli.main(["service", "install"]) == 1
    assert "error: the user's systemd could not be asked: Failed to connect to bus" in capsys.readouterr().err
    assert cli.main(["service", "uninstall"]) == 1
    assert "could not be asked" in capsys.readouterr().err
