"""`systemctl --user` from a session with no `XDG_RUNTIME_DIR` (design §4.1, TD-2420): `ao service` sets it to
`/run/user/<uid>` as a login shell would, and names a user manager still out of reach as that, never as no unit
serving the home. `systemctl` is a fake standing in for `subprocess.run`."""

from __future__ import annotations

import os
import subprocess

import pytest

from shiftlead import service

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


def test_ao_service_status_names_an_unreachable_user_manager_per_unit(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(service, "RUNTIME_ROOT", tmp_path / "absent")
    real = subprocess.run
    ctl = UserManager(serves=tmp_path, reachable=False)

    def run(argv, **kw):
        if argv[:2] == ["systemctl", "--user"]:
            return ctl(argv, **kw)
        if argv[0] == "loginctl":
            return subprocess.CompletedProcess(argv, 0, "Linger=yes\n", "")
        return real(argv, **kw)

    monkeypatch.setattr(subprocess, "run", run)
    lines = service.status().splitlines()
    for name in service.UNITS:
        said = f"{name}: the user's systemd could not be asked: Failed to connect to bus"
        assert any(ln.startswith(said) for ln in lines), lines
