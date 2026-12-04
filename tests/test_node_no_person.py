"""A node that carries no person (design §4.4a *A node that carries no person*, TD-2537): with `person: false` on a
node's entry in the home's `hosts.yml` the home refuses every caller-less call from its link — a never-gated read of
that node's own records aside — and records an identity alarm about no record; the node's own agent refuses the same on
its own socket when its `hosts.yml` says `local: {person: false}`; and `ao host up` refuses a container entry that says
neither, and writes `person: false` into the node it brings up."""

from __future__ import annotations

import pytest
import yaml
from conftest import park_ticks
from test_containers import Fake, container_home, home  # noqa: F401 — the fixtures, by name

from sessionorc import containers, hosts, paths
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import Session

NO_PERSON = "no person is at laptop: this node carries agents only (design §4.4a)"


def _nodes(text: str) -> None:
    (paths.home() / "hosts.yml").write_text(f"local:\n  name: kmaster\nnodes:\n{text}")


@pytest.mark.unit
def test_the_flag_is_the_homes_and_only_false_takes_the_person_away(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    _nodes("  laptop: {}\n  box: {person: false}\n  odd: {person: 'false'}\n  cm: {container: {devcontainer: /x}}\n")
    assert hosts.node_person("laptop") and hosts.node_person("cm")
    # only a YAML boolean says true: a quoted 'false' carries no person (review of #5262)
    assert not hosts.node_person("box") and not hosts.node_person("odd")
    # a name the file has no entry for is no person: an entry removed while its link is up (review of #5262)
    assert not hosts.node_person("gone")
    # and a file that does not parse names nobody, so no node is taken as the person while it is broken
    (paths.home() / "hosts.yml").write_text("nodes: [laptop\n")
    assert not hosts.node_person("laptop")


def _record(rid: str) -> dict:
    return Session(id=rid, name=rid, kind="interactive", adapter="shell", dir="/tmp/x", host="laptop").to_dict()


@pytest.mark.integration
async def test_the_home_refuses_a_caller_less_call_from_a_node_that_carries_no_person(agent):
    await park_ticks(agent)
    agent._take_records("laptop", [_record("ao-w")], whole=True)
    home_rec = Session(id="ao-h", name="h", kind="interactive", adapter="shell", dir="/tmp", host=agent.host)
    agent.sessions["ao-h"] = home_rec
    _nodes("  laptop: {person: false}\n")
    for rpc, params in (
        ("msg", {"to": "ao-h", "text": "hi"}),
        ("inbox", {}),
        ("set_grants", {"id": "ao-w", "add": ["control"]}),
        ("stage_show", {"id": f"ao-h@{agent.host}"}),  # a read, but of the home's record
        ("queue", {}),
    ):
        got = await agent._forwarded("laptop", {"rpc": rpc, "params": params, "caller": None})
        assert got.get("error") == NO_PERSON, (rpc, got)
    # one alarm per method, on the home's own list, about no record — the link is named, nobody is framed
    alarms = {(a["channel"], a["claimed"], a["rpc"]) for a in agent.identity_alarms}
    assert ("link laptop", "", "msg") in alarms and ("link laptop", "", "queue") in alarms
    assert home_rec.identity_alarms == []
    # a never-gated read of that node's own record, of those a node forwards, is served (it has no stage to show)
    got = await agent._forwarded("laptop", {"rpc": "stage_show", "params": {"id": "ao-w"}, "caller": None})
    assert got.get("error") != NO_PERSON and "not served" not in got.get("error", ""), got
    # a read that takes no id, given a stray one, or an id that names no record of the node's, or a param that reaches
    # past the record, is no read of the node's own records (review of #5262)
    for rpc, params in (
        ("queue", {"id": "ao-w"}),
        ("seats", {"id": "ao-w"}),
        ("repos", {"id": "ao-w"}),
        ("stage_show", {"id": "ao-nothing"}),
        ("stage_show", {"id": "ao-w", "repo": "shiftlead"}),
    ):
        got = await agent._forwarded("laptop", {"rpc": rpc, "params": params, "caller": None})
        assert got.get("error") == NO_PERSON, (rpc, params, got)
    assert ("link laptop", "", "repos") in {(a["channel"], a["claimed"], a["rpc"]) for a in agent.identity_alarms}
    # a caller-less call the home does not serve a node (TD-2581) is still refused as no person, with its alarm: the
    # allow list is read after the no-person check, so a node not behaving as built is not let off its alarm
    for rpc, params in (
        ("get", {"id": f"ao-h@{agent.host}"}),
        ("list", {}),
        ("list", {"id": "ao-w"}),
        ("identity_ack", {"id": "ao-w"}),
        ("seen", {"id": "ao-w"}),
        ("no_such_method", {}),
    ):
        got = await agent._forwarded("laptop", {"rpc": rpc, "params": params, "caller": None})
        assert got.get("error") == NO_PERSON, (rpc, params, got)
    alarms = {a["rpc"] for a in agent.identity_alarms if a["channel"] == "link laptop" and a["claimed"] == ""}
    assert {"get", "list", "identity_ack", "seen", "no_such_method"} <= alarms
    # a read of the node's own record that the home does not serve is refused as not served, and raises no alarm
    before = len(agent.identity_alarms)
    for rpc, params in (("get", {"id": "ao-w"}), ("log_tail", {"id": "ao-w", "n": 5})):
        got = await agent._forwarded("laptop", {"rpc": rpc, "params": params, "caller": None})
        assert f"{rpc} is not served to a call from laptop" in got.get("error", ""), (rpc, got)
    assert len(agent.identity_alarms) == before
    # a session's call from the same link is that session's, judged by the gates as ever
    got = await agent._forwarded("laptop", {"rpc": "queue", "params": {}, "caller": "ao-w"})
    assert "error" not in got, got
    # where the home's entry carries a person, the same call is the person's, bound to the node as before
    _nodes("  laptop: {}\n")
    got = await agent._forwarded("laptop", {"rpc": "inbox", "params": {}, "caller": None})
    assert got.get("error") != NO_PERSON


@pytest.mark.integration
async def test_a_node_that_carries_no_person_refuses_a_caller_less_call_on_its_own_socket(agent):
    await park_ticks(agent)
    agent.carries_person = False
    async with LocalClient() as me:  # the pytest process: no pane, no caller
        with pytest.raises(AgentError, match=f"no person is at {agent.host}"):
            await me.call("inbox")
        assert isinstance(await me.call("list"), list)  # a never-gated read is served
    assert [(a["channel"], a["rpc"]) for a in agent.identity_alarms] == [(f"socket {agent.host}", "inbox")]
    agent.carries_person = True
    async with LocalClient() as me:
        await me.call("inbox")


@pytest.mark.integration
async def test_a_node_that_carries_no_person_takes_its_sessions_own_caller_less_calls(agent, monkeypatch):
    """A hook is sent the way the adapter sends it — no caller on the envelope, its session in `params` — and a
    session's other caller-less call from under its pane runs as that pane's session (review of #5262)."""
    import asyncio

    from sessionorc import identity
    from shiftlead.adapters.claude_code.hook import call_agent

    await park_ticks(agent)
    agent.carries_person = False
    sid = "ao-w"
    agent.sessions[sid] = Session(
        id=sid, name="w", kind="interactive", adapter="claude-code", dir="/tmp", host=agent.host
    )
    params = {"session": sid, "event": "Stop", "payload": {}}
    # the adapter's own function, off the loop: a sync socket
    await asyncio.to_thread(call_agent, params, 5.0)
    assert agent.identity_alarms == []
    # a caller-less call from under the session's pane is that session's, never refused as the person
    seen: list = []
    inner = agent._dispatch_inner

    async def spy(req, **kw):
        seen.append((req.get("method"), req.get("caller")))
        return await inner(req, **kw)

    monkeypatch.setattr(agent, "_dispatch_inner", spy)
    monkeypatch.setattr(agent, "_id_channel", lambda *a, **k: _ready(identity.Channel("session", sid, "sid")))
    async with LocalClient() as me:
        await me.call("inbox")
        await me.call("list")  # a read too: one the node forwards goes to the home with its caller
    assert ("inbox", sid) in seen and ("list", sid) in seen and agent.identity_alarms == []


async def _ready(value):
    return value


@pytest.mark.unit
def test_the_node_reads_its_own_flag_from_its_hosts_yml(tmp_path, monkeypatch):
    from sessionorc.agent import HostAgent
    from sessionorc.tmux import Tmux

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    (tmp_path / "hosts.yml").write_text("local:\n  name: contractmatch\n  person: false\n")
    assert HostAgent(tmux=Tmux(socket_name="ao-test-unused")).carries_person is False
    (tmp_path / "hosts.yml").write_text("local:\n  name: contractmatch\n")
    assert HostAgent(tmux=Tmux(socket_name="ao-test-unused")).carries_person is True


@pytest.mark.unit
def test_ao_host_up_refuses_a_container_entry_that_does_not_say_whether_a_person_is_there(home, monkeypatch, capsys):  # noqa: F811
    from shiftlead import cli

    text = (home / "hosts.yml").read_text()
    (home / "hosts.yml").write_text(text.replace("    person: true\n", ""))
    touched = []
    monkeypatch.setattr(containers, "host_up", lambda *a, **k: touched.append(a))
    monkeypatch.setattr(cli, "call_sync", lambda *a, **k: touched.append(a))
    for action in ("up", "rebuild"):
        assert cli.main(["host", action, "contractmatch"]) == 2
        assert "says neither `person: false` nor `person: true`" in capsys.readouterr().err
    assert touched == []  # refused before anything ran, a rebuild's clearing of the node too
    assert containers.person_unsaid("laptop") is None  # a machine's entry is no container's
    (home / "hosts.yml").write_text(text)
    assert containers.person_unsaid("contractmatch") is None


@pytest.mark.unit
def test_host_up_writes_person_false_into_the_nodes_own_hosts_yml(home):  # noqa: F811
    n = containers.node("contractmatch")
    containers.host_up("contractmatch", Fake())
    assert "person" not in yaml.safe_load((n.node_dir / "home" / "hosts.yml").read_text())["local"]
    text = (home / "hosts.yml").read_text()
    (home / "hosts.yml").write_text(text.replace("person: true", "person: false"))
    containers.host_up("contractmatch", Fake())
    assert yaml.safe_load((n.node_dir / "home" / "hosts.yml").read_text())["local"]["person"] is False


async def test_a_failing_no_person_check_refuses_rather_than_drops_the_connection(agent, monkeypatch):
    """The no-person check sits inside the same guard as identity's (review of #5262): a bug in it never takes the
    socket down, and since no person is here it refuses what it could not place, a read aside."""
    from sessionorc import identity

    await park_ticks(agent)
    agent.carries_person = False

    async def broken(*a, **k):
        raise RuntimeError("a bug in the check")

    monkeypatch.setattr(agent, "_no_person_socket", broken)
    async with LocalClient() as me:
        with pytest.raises(AgentError, match=identity.CHECK_FAILED[:30]):
            await me.call("inbox")
        assert isinstance(await me.call("list"), list)  # the same connection, still served


async def test_whoami_on_a_node_that_carries_no_person_says_no_person(agent):
    """`whoami` is answered before the no-person check (review of #5262): an outside connection there is not the
    person, and it says so."""
    await park_ticks(agent)
    agent.identity_mode = "observe"
    async with LocalClient() as me:
        assert (await me.call("whoami"))["person"] is True
    agent.carries_person = False
    async with LocalClient() as me:
        assert (await me.call("whoami"))["person"] is False


@pytest.fixture
def unsaid_home(container_home, tmp_path):  # noqa: F811
    """`container_home` with an entry that says neither `person: false` nor `person: true` — before the `agent`
    fixture's first tick."""
    hosts_yml = tmp_path / "home" / "hosts.yml"
    hosts_yml.write_text(hosts_yml.read_text().replace("    person: true\n", ""))
    return container_home


@pytest.mark.integration
async def test_the_home_never_brings_up_an_unsaid_entry_it_never_provisioned(unsaid_home, agent):
    """Blocking finding of the review of #5262: the supervisor's mending is not a way round `ao host up`'s question.
    An entry that says neither, never provisioned, is left alone and the card says why; a node the home already
    runs (its `hosts.yml` written by a provision) is mended as before."""
    from conftest import wait_for

    fakes = unsaid_home["fakes"]  # the default fake: the container is gone
    assert await wait_for(lambda: agent.supervision.get("cm", {}).get("doing") == containers.UNSAID_LEFT, timeout=5.0)
    assert not any(c[0] == f.cli and c[1] == "up" for f in fakes for c in f.calls)  # no host_up
    assert not containers.node("cm").config.is_file()
    # a node the home already runs: mended
    n = containers.node("cm")
    (n.node_dir / "home").mkdir(parents=True, exist_ok=True)
    (n.node_dir / "home" / "hosts.yml").write_text("local:\n  name: cm\n")
    assert await wait_for(lambda: "done, waiting" in agent.supervision["cm"]["doing"], timeout=5.0, step=0.05)
