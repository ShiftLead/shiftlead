"""TD-2072, design §4.9e *The window* steps 3 and 9: the host agents' own stop and start — the home's user unit, and
each running container node's agent inside its container. The home's goes first and comes back last, so its
supervision of the nodes starts nothing the window stopped; a home with no unit stops nothing of its own, and the
move refuses while an agent still answers on the home's socket. Every systemctl and docker call is a fake's."""

from __future__ import annotations

import os
import socket
import subprocess

import pytest

from sessionorc import containers
from shiftlead import switchover_move as sm


class Systemctl:
    """`systemctl --user` with the agent's unit loaded or not, recording each call and failing a verb named."""

    def __init__(self, loaded=True, fail=None, calls=None, serves=None):
        self.loaded, self.fail, self.serves = loaded, fail, serves
        self.calls = calls if calls is not None else []

    def __call__(self, *args):
        self.calls.append(("systemctl", *args))
        if args[:3] == ("show", "-p", "Environment"):  # the home it serves: this process's, unless `serves` names one
            home = self.serves if self.serves is not None else os.environ.get("SHIFTLEAD_HOME", "")
            return subprocess.CompletedProcess(args, 0, f"LANG=C.UTF-8 SHIFTLEAD_HOME={home}\n" if home else "", "")
        if args[0] == "show":
            return subprocess.CompletedProcess(args, 0, "loaded\n" if self.loaded else "not-found\n", "")
        if args[0] == self.fail:
            return subprocess.CompletedProcess(args, 1, "", "Job for shiftlead-agent.service failed.\n")
        return subprocess.CompletedProcess(args, 0, "", "")


class Docker(containers.Runner):
    """docker for a set of nodes: each a container state (or none) and whether its agent lives; a stop ends the agent
    unless the node is named in `stuck`, a start begins it. Calls go to the shared list, so the order is read."""

    def __init__(self, nodes, calls, stuck=()):
        super().__init__(log=lambda line: None)
        self.nodes = nodes  # name -> {"state": str | None, "alive": bool}
        self.calls, self.stuck = calls, set(stuck)

    def _node(self, cid):
        return next(n for n, v in self.nodes.items() if v["state"] and f"cid-{n}" == cid)

    def run(self, cmd, *, check=True, stream=False):
        self.calls.append(tuple(cmd))
        out = ""
        if cmd[:2] == ["docker", "ps"]:
            name = cmd[-1].rsplit("=", 1)[1]
            out = f"cid-{name}\n" if self.nodes[name]["state"] else ""
        elif cmd[:2] == ["docker", "inspect"]:
            out = f"{self.nodes[self._node(cmd[-1])]['state']}\n"
        elif cmd[:2] == ["docker", "exec"]:
            cid = next(c for c in cmd if c.startswith("cid-"))
            name = self._node(cid)
            script = cmd[-1]
            if "kill $p" in script and "-d" not in cmd:
                if name not in self.stuck:
                    self.nodes[name]["alive"] = False
            elif "-d" in cmd:
                self.nodes[name]["alive"] = True
            elif "kill -0" in script and self.nodes[name]["alive"]:
                out = "4242\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")


@pytest.fixture
def nodes(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    return {n: containers.ContainerNode(n, tmp_path / n) for n in ("box", "cm", "gone")}


def _docker(calls, **kw):
    state = {
        "box": {"state": "running", "alive": True},
        "cm": {"state": "exited", "alive": False},
        "gone": {"state": None, "alive": False},
    }
    return Docker(state, calls, **kw)


def _execs(calls):
    return [c for c in calls if c[:2] == ("docker", "exec")]


def test_the_stop_stops_the_homes_unit_first_then_each_running_nodes_agent(nodes, tmp_path):
    calls = []
    r = _docker(calls)
    sm.agents_stop(nodes, home=tmp_path / "home", runner=r, systemctl=Systemctl(calls=calls))
    assert calls.index(("systemctl", "stop", sm.AGENT_UNIT)) < calls.index(_execs(calls)[0]), "the home's first"
    assert r.nodes["box"]["alive"] is False
    stopped = [c for c in _execs(calls) if "kill $p" in c[-1]]
    assert len(stopped) == 1 and "cid-box" in stopped[0], "only the running container's agent"


def test_a_nodes_agent_that_does_not_stop_refuses_the_step(nodes, tmp_path):
    with pytest.raises(sm.MoveError, match="container node box did not stop"):
        sm.agents_stop(nodes, home=tmp_path / "home", runner=_docker([], stuck={"box"}), systemctl=Systemctl())


def test_a_unit_that_does_not_stop_refuses_before_any_node_is_touched(nodes, tmp_path):
    calls = []
    with pytest.raises(sm.MoveError, match="systemctl --user stop shiftlead-agent.service failed: Job for"):
        sm.agents_stop(nodes, home=tmp_path / "home", runner=_docker(calls), systemctl=Systemctl(fail="stop"))
    assert not _execs(calls)


def test_a_home_with_no_unit_says_so_and_refuses_while_its_agent_still_answers(short, monkeypatch):
    said = []
    sock = short / "agent.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(sock))
    listener.listen(1)
    try:
        with pytest.raises(sm.MoveError, match="a host agent still answers on"):
            sm.agents_stop({}, home=short, systemctl=Systemctl(loaded=False), say=said.append)
    finally:
        listener.close()
    assert said == [f"no {sm.AGENT_UNIT} serves {short}: its host agent is not stopped by the move"]
    sm.agents_stop({}, home=short, systemctl=Systemctl(loaded=False))  # a socket nobody listens on is no answer


def test_the_start_starts_each_running_nodes_agent_first_then_the_homes_unit(nodes):
    calls = []
    r = _docker(calls)
    r.nodes["box"]["alive"] = False
    sm.agents_start(nodes, runner=r, systemctl=Systemctl(calls=calls))
    started = [c for c in _execs(calls) if "-d" in c]
    assert len(started) == 1 and "cid-box" in started[0]
    assert calls.index(started[0]) < calls.index(("systemctl", "start", sm.AGENT_UNIT)), "the home's last"
    assert r.nodes["box"]["alive"] is True


def test_a_second_start_starts_no_second_agent_and_a_failed_unit_start_is_told(nodes):
    calls = []
    r = _docker(calls)  # box's agent already lives
    sm.agents_start(nodes, runner=r, systemctl=Systemctl(calls=calls))
    assert not [c for c in _execs(calls) if "-d" in c], "an agent that lives is not started beside itself"
    with pytest.raises(sm.MoveError, match="systemctl --user start shiftlead-agent.service failed"):
        sm.agents_start(nodes, runner=r, systemctl=Systemctl(fail="start"))


def test_a_home_with_no_unit_is_told_to_start_its_agent_itself(nodes):
    said = []
    calls = []
    sm.agents_start({}, systemctl=Systemctl(loaded=False, calls=calls), say=said.append)
    assert said == [f"no {sm.AGENT_UNIT} serves {sm.paths.home()}: start its host agent yourself"]
    assert ("systemctl", "start", sm.AGENT_UNIT) not in calls


def test_a_window_on_a_home_not_this_hosts_own_never_touches_the_unit(nodes, short):
    said = []
    calls = []
    ctl = Systemctl(calls=calls)  # loaded: the live agent's unit, which serves another home
    sm.agents_stop({}, home=short, systemctl=ctl, say=said.append)
    sm.agents_start({}, home=short, systemctl=ctl, say=said.append)
    assert not [c for c in calls if c[1] in ("stop", "start")], "the live agent is neither stopped nor started"
    assert len(said) == 2


def test_a_socket_that_cannot_be_read_refuses_rather_than_reads_as_no_answer(short, monkeypatch):
    def denied(self, where):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(socket.socket, "connect", denied)
    with pytest.raises(sm.MoveError, match="cannot be read"):
        sm.agents_stop({}, home=short, systemctl=Systemctl(loaded=False))


def test_the_window_stops_and_starts_through_them_and_a_refused_second_reading_starts_them_again(nodes, tmp_path):
    calls = []
    r = _docker(calls)
    ctl = Systemctl(calls=calls)
    blocker = type("B", (), {"where": "team ao-grind", "what": "started", "cure": "stop it", "day": True})()
    step = sm.stop_step(
        lambda: sm.agents_stop(nodes, home=tmp_path / "home", runner=r, systemctl=ctl),
        lambda: sm.agents_start(nodes, runner=r, systemctl=ctl),
        lambda: [blocker],
    )
    with pytest.raises(sm.MoveError, match="the host agents are started again and nothing has changed"):
        step.run(None)
    verbs = [c[1] for c in calls if c[0] == "systemctl" and c[1] != "show"]
    assert verbs == ["stop", "start"]
    assert r.nodes["box"]["alive"] is True, "the node's agent is back too"


def test_a_scratch_home_never_touches_the_unit_serving_the_default_home(nodes, short, monkeypatch):
    """TD-2072 slice 10 review (the test audit's probe): a scratch home sets `SHIFTLEAD_HOME` to itself, so the unit's
    home is read from the unit, whose environment names none for the default home."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(short))
    calls = []
    ctl = Systemctl(calls=calls, serves="")  # the live unit: no SHIFTLEAD_HOME, so the default home
    sm.agents_stop({}, home=short, systemctl=ctl)
    sm.agents_start({}, home=short, systemctl=ctl)
    assert not [c for c in calls if c[1] in ("stop", "start")], "the live agent is neither stopped nor started"
    sm.agents_stop({}, home=short, systemctl=Systemctl(calls=calls, serves=str(short)))
    assert ("systemctl", "stop", sm.AGENT_UNIT) in calls, "a unit that serves this very home is stopped"


# TD-2387 (the test audit of #4956 and #4963): the parts of steps 3 and 9 a change could break with every test above
# still passing.


def test_the_stop_and_the_start_given_no_nodes_read_this_hosts_container_nodes(nodes, tmp_path, monkeypatch):
    """The form the home's move and undo use: no `nodes`, so the container nodes are read from `hosts.yml`."""
    monkeypatch.setattr(containers, "container_nodes", lambda: nodes)
    r = _docker([])
    sm.agents_stop(home=tmp_path / "home", runner=r, systemctl=Systemctl())
    assert r.nodes["box"]["alive"] is False, "the running node's agent is stopped"
    sm.agents_start(home=tmp_path / "home", runner=r, systemctl=Systemctl())
    assert r.nodes["box"]["alive"] is True, "and started again"


def test_a_nodes_agent_is_stopped_and_started_as_its_remote_user(nodes, tmp_path):
    definition = nodes["box"].config
    definition.parent.mkdir(parents=True)
    definition.write_text('{"remoteUser": "dev"}\n')
    calls = []
    r = _docker(calls)
    sm.agents_stop(nodes, home=tmp_path / "home", runner=r, systemctl=Systemctl())
    sm.agents_start(nodes, home=tmp_path / "home", runner=r, systemctl=Systemctl())
    execs = [c for c in _execs(calls) if "cid-box" in c]
    assert any("kill $p" in c[-1] for c in execs) and any("-d" in c for c in execs), "both a stop and a start"
    assert all(c[c.index("-u") + 1] == "dev" for c in execs), execs


def test_an_agent_still_answering_once_the_unit_is_stopped_refuses_the_step(short):
    """A unit that serves the home stops cleanly, yet an agent answers on its socket: one the unit does not run."""
    calls = []
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(short / "agent.sock"))
    listener.listen(1)
    try:
        with pytest.raises(sm.MoveError, match="a host agent still answers on"):
            sm.agents_stop({}, home=short, systemctl=Systemctl(calls=calls, serves=str(short)))
    finally:
        listener.close()
    assert ("systemctl", "stop", sm.AGENT_UNIT) in calls, "the unit was stopped first"


def test_systemctl_is_run_for_the_users_own_manager(monkeypatch):
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(sm.subprocess, "run", run)
    sm._systemctl("stop", sm.AGENT_UNIT)
    assert seen == [["systemctl", "--user", "stop", sm.AGENT_UNIT]]


def test_a_unit_whose_home_cannot_be_read_refuses_rather_than_reads_as_the_default_home():
    def systemctl(*args):
        if args[:3] == ("show", "-p", "Environment"):
            return subprocess.CompletedProcess(args, 1, "", "Failed to connect to bus\n")
        return subprocess.CompletedProcess(args, 0, "loaded\n", "")

    with pytest.raises(sm.MoveError, match="which home shiftlead-agent.service serves cannot be read: Failed to"):
        sm._unit_home(systemctl)
    with pytest.raises(sm.MoveError, match="cannot be read"):
        sm.agents_stop({}, home=sm.paths.DEFAULT_HOME.expanduser(), systemctl=systemctl)
