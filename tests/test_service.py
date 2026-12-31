import json
import os
from pathlib import Path

import pytest

from sessionorc import firststart
from shiftlead import service

pytestmark = pytest.mark.unit


def test_unit_text_shapes():
    a = service.unit_text("shiftlead-agent", home="/x/home")
    assert "KillMode=process" in a  # restarting the agent must never take the tmux server down
    assert "OOMPolicy=continue" in a  # a child's OOM kill, or a reload re-reading one, never stops the agent
    assert "LimitNOFILE=8192:524288" in a  # headroom past the default 1,024 descriptors (TD-2490)
    assert "shiftlead-agent serve" in a and "Environment=SHIFTLEAD_HOME=/x/home" in a
    path = f"/x/home/bin:{Path('~/.local/bin').expanduser()}:/usr/local/bin:/usr/bin:/bin"
    assert f"Environment=PATH={path}\n" in a and "WantedBy=default.target" in a
    assert f"RestartPreventExitStatus={firststart.REFUSED_EXIT}\n" in a  # an old home's refusal is not retried
    u = service.unit_text("shiftlead-ui", bind="127.0.0.1", port=8765)
    assert "--bind 127.0.0.1 --port 8765" in u and "After=shiftlead-agent.service" in u
    assert "KillMode" not in u


def test_the_ui_address_has_one_source(monkeypatch):
    """`ao ui`, `shiftlead-ui` and `ao service install` default to the same bind and port, read from
    one place (TD-149 (7)): three literals once had to be kept in step by hand."""
    from shiftlead import cli
    from shiftlead.ui import app, listener

    p = cli.build_parser()
    for argv in (["ui"], ["service", "status"]):
        a = p.parse_args(argv)
        assert (a.bind, a.port) == (service.DEFAULT_BIND, service.DEFAULT_PORT)
    assert p.parse_args(["ui"]).route_port == service.DEFAULT_ROUTE_PORT
    seen = {}

    async def serve(_app, **k):
        seen.update(k)

    monkeypatch.setattr(listener, "serve", serve)
    assert app.main([]) == 0
    assert (seen["bind"], seen["port"]) == (service.DEFAULT_BIND, service.DEFAULT_PORT)
    assert seen["route_port"] == service.DEFAULT_ROUTE_PORT and seen["allow_hosts"] == []
    assert f"--bind {service.DEFAULT_BIND} --port {service.DEFAULT_PORT}" in service.unit_text("shiftlead-ui")


def test_the_unit_names_the_route_port_only_when_given():
    """§4.5b (TD-647): the unit carries `--route-port` only when its install was given one, so the
    promote's `ao service install` picks up the default; each `--allow-host` is carried."""
    from shiftlead import cli

    assert "--route-port" not in service.unit_text("shiftlead-ui")
    u = service.unit_text("shiftlead-ui", route_port=9766, allow_hosts=["home.lan", "box"])
    assert "--port 8765 --route-port 9766 --allow-host home.lan --allow-host box" in u
    a = cli.build_parser().parse_args(["service", "install", "--allow-host", "home.lan"])
    assert a.route_port is None and a.allow_host == ["home.lan"]


def test_install_writes_the_wheel_before_it_restarts_the_units(tmp_path, monkeypatch):
    """The restarted agent takes its nodes' `hello`s at once and compares their build with the
    newest wheel (design §4.4a "The home supervises it"): written after the restart, the wheel
    left a window in which a node could be re-provisioned from the previous build (seen live at
    the promote of PR #225)."""
    from sessionorc import containers

    order = []
    monkeypatch.setattr(service, "UNIT_DIR", tmp_path / "units")
    monkeypatch.setattr(containers, "write_wheel", lambda: order.append("wheel") or tmp_path / "w.whl")

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(service, "_systemctl", lambda *a: order.append(a[0]) or Done())
    written = service.install()
    assert order == ["wheel", "daemon-reload", "enable", "restart"]
    assert written[-1] == str(tmp_path / "w.whl") and len(written) == len(service.UNITS) + 1


def test_no_units_path_holds_the_venvs_bin(monkeypatch):
    """Design §4.1 *The units* (TD-3345): a unit finds ShiftLead through `<home>/bin`, never the interpreters beside
    it, and root's tmux unit text is the person's own, whatever `SHIFTLEAD_HOME` they have set."""
    import sys

    monkeypatch.delenv("SHIFTLEAD_HOME")
    mine = Path("~").expanduser()
    assert f"PATH={mine}/.shiftlead/bin:{mine}/.local/bin:" in service.unit_text("shiftlead-ui"), "the default home"
    by_root = service.tmux_unit_text("paul", str(mine))
    monkeypatch.setenv("SHIFTLEAD_HOME", "/x/home")
    assert service.tmux_unit_text("paul") == by_root
    venv = str(Path(sys.executable).parent)
    for text in (
        *(service.unit_text(n, home="/x/home") for n in service.UNITS),
        *service.system_units("paul", 1000).values(),
    ):
        for line in text.splitlines():
            if line.startswith("Environment=PATH="):
                assert venv not in line.removeprefix("Environment=PATH=").split(":")


def test_install_writes_the_record_and_the_bin_before_it_restarts_the_units(tmp_path, monkeypatch, capsys):
    """Design §4.1 *Who writes it* (TD-3345): the restarted agent reads its own prefix in the record. With no build
    record the file stands, and the bin is written all the same; neither stops the units."""
    import sys

    from sessionorc import build, containers, sessionbin

    home = tmp_path / "home"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    monkeypatch.setattr(service, "UNIT_DIR", tmp_path / "units")
    monkeypatch.setattr(containers, "write_wheel", lambda: None)
    monkeypatch.setattr(service, "_home_history", lambda h: None)
    seen = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    def systemctl(*a):
        seen.append((a[0], (home / "installed.json").exists(), (home / "bin" / "ao").is_symlink()))
        return Done()

    monkeypatch.setattr(service, "_systemctl", systemctl)
    monkeypatch.setattr(build, "info", lambda: {"commit": "a" * 40, "source": "/src"})
    service.install()
    assert seen == [(verb, True, True) for verb in ("daemon-reload", "enable", "restart")]
    doc = json.loads((home / "installed.json").read_text())
    assert (doc["prefix"], doc["commit"], doc["source"]) == (os.path.realpath(sys.prefix), "a" * 40, "/src")
    assert f"PATH={home}/bin:" in (tmp_path / "units" / "shiftlead-agent.service").read_text()

    before = (home / "installed.json").read_bytes()
    (home / "bin" / "ao").unlink()
    monkeypatch.setattr(build, "info", lambda: {})
    service.install()
    assert (home / "installed.json").read_bytes() == before and (home / "bin" / "ao").is_symlink()

    def refuses(home):
        raise PermissionError("read-only")

    monkeypatch.setattr(sessionbin, "write", refuses)
    seen.clear()
    service.install()
    assert [s[0] for s in seen] == ["daemon-reload", "enable", "restart"]
    assert "the sessions' bin could not be written (read-only); units go ahead" in capsys.readouterr().err


def test_a_wheel_that_cannot_be_written_never_stops_the_units(tmp_path, monkeypatch, capsys):
    """Review of PR #227: written first, the wheel must not be what stops a promote."""
    from sessionorc import containers

    order = []
    monkeypatch.setattr(service, "UNIT_DIR", tmp_path / "units")

    def refuses():
        raise PermissionError("wheels: read-only")

    monkeypatch.setattr(containers, "write_wheel", refuses)

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(service, "_systemctl", lambda *a: order.append(a[0]) or Done())
    written = service.install()
    assert order == ["daemon-reload", "enable", "restart"] and len(written) == len(service.UNITS)
    assert "the wheel could not be written (PermissionError: wheels: read-only)" in capsys.readouterr().err


def test_the_tmux_system_unit_text():
    """Design §4.1 (TD-488, TD-495): the server as the person, in the foreground, outside the user
    manager — no bus and no runtime dir for tmux to open a scope with."""
    t = service.tmux_unit_text("paul", "/home/paul")
    assert "User=paul\n" in t and "ExecStart=" in t and t.split("ExecStart=")[1].split("\n")[0].endswith("tmux -D")
    path = "/home/paul/.shiftlead/bin:/home/paul/.local/bin:/usr/local/bin:/usr/bin:/bin"
    assert f"Environment=PATH={path}\n" in t and "Environment=LANG=C.UTF-8\n" in t
    for line in (
        "Type=simple",
        "Restart=always",
        "KillMode=control-group",
        "Delegate=yes",
        "WantedBy=multi-user.target",
    ):
        assert f"{line}\n" in t
    assert "XDG_RUNTIME_DIR" not in t and "DBUS_SESSION_BUS_ADDRESS" not in t
    assert "default.target" not in t, "a system unit, never the user manager's"


def test_the_watch_unit_texts():
    """Design §4.10 *When the home itself is down* (TD-497): a oneshot as the person whose
    `ExecStartPre` is root's and starts the user manager, on a system timer every five minutes."""
    t = service.watch_service_text("paul", 1000, "/home/paul")
    for line in (
        "Type=oneshot",
        "User=paul",
        "ExecStartPre=-+/usr/bin/systemctl start user@1000.service",
        "Environment=LANG=C.UTF-8",
    ):
        assert f"{line}\n" in t
    assert t.split("ExecStart=")[1].split("\n")[0].endswith("shiftlead-watch")
    path = "/home/paul/.local/bin:/usr/local/bin:/usr/bin:/bin"
    assert f"Environment=PATH={path}\n" in t, "doppler resolves; it starts no pane, so no sessions' bin (TD-3345)"
    assert "[Install]" not in t, "the timer is what is enabled, never the service"
    timer = service.watch_timer_text()
    for line in ("OnBootSec=2min", "OnUnitActiveSec=5min", "Unit=shiftlead-watch.service", "WantedBy=timers.target"):
        assert f"{line}\n" in timer
    assert list(service.system_units("paul", 1000)) == [
        "shiftlead-tmux.service",
        "shiftlead-watch.service",
        "shiftlead-watch.timer",
    ]


def test_install_stages_the_system_units_only_when_absent_or_differing(tmp_path, monkeypatch):
    import os

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(service, "SYSTEM_DIR", tmp_path / "etc")
    units = service.system_units("paul", os.getuid())
    staged = service.stage_system_units("paul")
    assert staged == [tmp_path / "home" / "systemd" / name for name in units]
    assert [p.read_text() for p in staged] == list(units.values())
    (tmp_path / "etc").mkdir()
    for name, text in units.items():
        (tmp_path / "etc" / name).write_text(text)
    (tmp_path / "etc" / "shiftlead-tmux.service").write_text("[Service]\nExecStart=/old/tmux -D\n")
    assert service.stage_system_units("paul") == staged[:1], "an installed unit that differs is staged again"
    (tmp_path / "etc" / "shiftlead-tmux.service").write_text(units["shiftlead-tmux.service"])
    (tmp_path / "etc" / "shiftlead-watch.timer").unlink()
    assert service.stage_system_units("paul") == staged[2:], "the watch's timer absent beside a current tmux unit"
    (tmp_path / "etc" / "shiftlead-watch.timer").write_text(units["shiftlead-watch.timer"])
    assert service.stage_system_units("paul") == [], "every one current: no root line"


def test_install_system_refuses_anyone_but_root(monkeypatch):
    monkeypatch.setattr(service.os, "geteuid", lambda: 1000)
    with pytest.raises(PermissionError, match=r"root's to install: run `sudo .*ao service install --system`"):
        service.install_system()


def test_install_system_writes_the_unit_made_again_as_root_and_starts_it(tmp_path, monkeypatch):
    """Never the staged file: any session can write it, and root would run what it says (review)."""
    import getpass
    import pwd

    me = getpass.getuser()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(service, "SYSTEM_DIR", tmp_path / "etc")
    (tmp_path / "etc").mkdir()
    monkeypatch.setattr(service.os, "geteuid", lambda: 0)
    ran = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(service.subprocess, "run", lambda argv, **kw: ran.append(argv) or Done())
    monkeypatch.setattr(service, "_server_answers", lambda uid: False)
    monkeypatch.delenv("SUDO_USER", raising=False)
    with pytest.raises(RuntimeError, match="no person to run the tmux server as"):
        service.install_system()
    monkeypatch.setenv("SUDO_USER", me)
    for staged in service.stage_system_units(me):  # rewritten by a session
        staged.write_text("[Service]\nUser=root\nExecStart=/bin/sh -c 'evil'\n")
    pw = pwd.getpwnam(me)
    units = service.system_units(me, pw.pw_uid, pw.pw_dir)
    assert service.install_system() == [str(tmp_path / "etc" / name) for name in units]
    for name, text in units.items():
        assert (tmp_path / "etc" / name).read_text() == text
    assert ran[1:] == [
        ["systemctl", "daemon-reload"],
        ["systemctl", "enable", "--now", "shiftlead-tmux.service", "shiftlead-watch.timer"],
    ]
    monkeypatch.setattr(service, "_server_answers", lambda uid: True)  # the old server, not the unit's
    with pytest.raises(RuntimeError, match="already answers on .* default socket"):
        service.install_system()


def test_install_system_removes_the_old_units_only_when_their_server_holds_no_session(tmp_path, monkeypatch):
    """TD-060's old units go first, as root, and never while their server holds a session: stopping
    `agentorc-tmux` ends every session in it, and a server that cannot be asked counts as holding one."""
    import getpass

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SUDO_USER", getpass.getuser())
    etc = tmp_path / "etc"
    etc.mkdir()
    monkeypatch.setattr(service, "SYSTEM_DIR", etc)
    monkeypatch.setattr(service.os, "geteuid", lambda: 0)
    monkeypatch.setattr(service, "_server_answers", lambda uid: False)
    assert service.LEGACY_SYSTEM_UNITS == ("agentorc-tmux.service", "agentorc-watch.timer", "agentorc-watch.service")
    present = ["agentorc-tmux.service", "agentorc-watch.timer"]  # agentorc-watch.service is absent
    for u in present:
        (etc / u).write_text("[Service]\n")
    ran = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(service.subprocess, "run", lambda argv, **kw: ran.append(argv) or Done())
    for answer, named in ((["ao-x"], "ao-x"), (None, "unreadable")):
        monkeypatch.setattr(service, "_server_sessions", lambda uid, a=answer: a)
        with pytest.raises(RuntimeError, match=rf"agentorc-tmux\.service, agentorc-watch\.timer.*\({named}\)"):
            service.install_system()
        assert all((etc / u).exists() for u in present)
        assert ran == []
    monkeypatch.setattr(service, "_server_sessions", lambda uid: [])
    service.install_system()
    assert not any((etc / u).exists() for u in service.LEGACY_SYSTEM_UNITS)
    assert ran[:2] == [["systemctl", "disable", "--now", *present], ["systemctl", "daemon-reload"]]


def test_status_says_where_the_tmux_server_runs(monkeypatch):
    from sessionorc import identity
    from sessionorc.tmux import Tmux

    monkeypatch.setattr(Tmux, "server_pid", lambda self: 4100)
    for cg, said in (
        ("/system.slice/shiftlead-tmux.service", "ok: tmux — server 4100, system unit shiftlead-tmux.service"),
        (
            "/user.slice/user-1000.slice/user@1000.service/app.slice/shiftlead-agent.service",
            "warning: tmux — server 4100 under the user manager (/user.slice/user-1000.slice/user@1000.service/"
            "app.slice/shiftlead-agent.service): a stop of `systemd --user` ends every session; "
            "`ao service install` prints the system unit",
        ),
        ("/user.slice/user-1000.slice/session-3.scope", "tmux: server 4100, not under systemd"),
    ):
        monkeypatch.setattr(identity.LinuxProc, "cgroup", lambda self, pid, cg=cg: cg)
        assert service.tmux_placement().startswith(said)
    monkeypatch.setattr(Tmux, "server_pid", lambda self: None)
    assert service.tmux_placement() == "tmux: no server"


def test_ao_service_install_prints_the_root_line_only_when_staged(tmp_path, monkeypatch, capsys):
    from shiftlead import cli

    monkeypatch.setattr(service, "install", lambda **kw: ["u.service"])
    monkeypatch.setattr(service, "status", lambda: "shiftlead-agent: active")
    monkeypatch.setattr(
        service, "stage_system_units", lambda: [tmp_path / "shiftlead-tmux.service", tmp_path / "shiftlead-watch.timer"]
    )
    etc = tmp_path / "etc"
    etc.mkdir()
    monkeypatch.setattr(service, "SYSTEM_DIR", etc)
    assert cli.main(["service", "install"]) == 0
    out = capsys.readouterr().out
    staged = f"{tmp_path / 'shiftlead-tmux.service'}, {tmp_path / 'shiftlead-watch.timer'}"
    assert f"staged {staged}; optional, for an always-on machine " in out
    assert "run once as root: sudo " in out
    assert out.rstrip().endswith("ao service install --system")
    (etc / "shiftlead-tmux.service").write_text("an older text")  # installed and stale: an update, not an option
    assert cli.main(["service", "install"]) == 0
    out = capsys.readouterr().out
    assert f"staged {staged}; the installed system units are out of date: run once as root: sudo " in out
    assert "optional" not in out
    monkeypatch.setattr(service, "stage_system_units", lambda: [])
    assert cli.main(["service", "install"]) == 0
    assert "run once as root" not in capsys.readouterr().out
    monkeypatch.setattr(service.os, "geteuid", lambda: 1000)
    assert cli.main(["service", "install", "--system"]) == 1
    assert "root's to install" in capsys.readouterr().err


def test_ao_service_install_says_a_failed_stage_and_still_succeeds(monkeypatch, capsys):
    from shiftlead import cli

    monkeypatch.setattr(service, "install", lambda **kw: ["u.service"])
    monkeypatch.setattr(service, "status", lambda: "shiftlead-agent: active")

    def unwritable():
        raise OSError("read-only home")

    monkeypatch.setattr(service, "stage_system_units", unwritable)
    assert cli.main(["--json", "service", "install"]) == 0
    out = capsys.readouterr()
    assert "the system units could not be staged (read-only home)" in out.err
    reply = json.loads(out.out)
    assert reply["staged"] == [] and reply["root"] is None


def test_ao_service_install_system_names_what_it_wrote(monkeypatch, capsys):
    from shiftlead import cli

    monkeypatch.setattr(service, "install_system", lambda: ["/etc/systemd/system/shiftlead-tmux.service"])
    assert cli.main(["--json", "service", "install", "--system"]) == 0
    assert json.loads(capsys.readouterr().out) == {"written": ["/etc/systemd/system/shiftlead-tmux.service"]}
    assert cli.main(["service", "install", "--system"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("wrote /etc/systemd/system/shiftlead-tmux.service; ")
    assert f"{service.TMUX_UNIT} and {service.WATCH_UNIT}.timer enabled and started" in out


def test_the_watch_reads_as_not_loaded_on_a_host_without_systemd(monkeypatch):
    def missing(argv, **kw):
        raise FileNotFoundError("systemctl")

    monkeypatch.setattr(service.subprocess, "run", missing)
    assert service.watch_reading() == {"loaded": False}


def test_status_names_the_watch_timer(monkeypatch):
    class Out:
        def __init__(self, stdout):
            self.stdout, self.stderr, self.returncode = stdout, "", 0

    def fake(argv, **kw):
        if argv[:2] == ["systemctl", "show"]:
            return Out(shown)
        return Out("active\n")

    monkeypatch.setattr(service.subprocess, "run", fake)
    monkeypatch.setattr(service, "tmux_placement", lambda: "tmux: no server")
    shown = "LoadState=loaded\nActiveState=active\nLastTriggerUSec=Fri 2026-10-09 14:35:02 BST\n"
    assert service.watch_reading() == {"loaded": True, "active": "active", "last": "Fri 2026-10-09 14:35:02 BST"}
    assert service.status().endswith("tmux: no server\nshiftlead-watch.timer: active")
    shown = "LoadState=not-found\nActiveState=inactive\nLastTriggerUSec=n/a\n"
    assert service.status().endswith("shiftlead-watch.timer: not installed")


@pytest.mark.parametrize(
    ("exec_args", "ports"),
    [
        (None, (8765, 8766)),  # no unit installed
        ("--bind 127.0.0.1 --port 8765", (8765, 8766)),  # the unit names no route port
        ("--bind 127.0.0.1 --port 9000 --route-port 9123 --allow-host x.ts.net", (9000, 9123)),
        ("--bind 127.0.0.1 --port=8765 --route-port=0", (8765, 0)),
    ],
)
def test_the_ui_units_ports_are_read_from_its_exec_start(tmp_path, monkeypatch, exec_args, ports):
    """TD-2925: `ao doctor`'s route line asks the ports the installed UI unit names, each its default unnamed."""
    monkeypatch.setattr(service, "UNIT_DIR", tmp_path)
    if exec_args is not None:
        (tmp_path / "shiftlead-ui.service").write_text(f"[Service]\nExecStart=/v/bin/shiftlead-ui {exec_args}\n")
    assert service.unit_ports() == ports
