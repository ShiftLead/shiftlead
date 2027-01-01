"""A node's blocked call outlives the home's restart (design §4.10 *What survives a restart and a dropped link*,
§4.4a *A forwarded `wait` blocks at the home*; TD-2596)."""

import asyncio
import contextlib

import pytest
from conftest import wait_for
from test_link import (
    FakeMux,
    home,  # noqa: F401 — a fixture
    node_agent,
    pair,
    record,
    until,
)

from sessionorc import agent_remote, link
from sessionorc.client import LocalClient


class Dropping(FakeMux):
    """A link that drops under the call it carries."""

    closed = False

    async def request(self, method, timeout=None, **params):
        self.sent.append((method, params))
        await asyncio.sleep(0.05)
        self.closed = True
        raise link.LinkClosed("closed by the other end")


class Answering(FakeMux):
    closed = False

    def __init__(self, answer=None):
        super().__init__()
        self.answer = answer if answer is not None else {"result": {"mail": [{"id": "m-1"}], "wake": {"cause": "mail"}}}

    async def request(self, method, timeout=None, **params):
        self.sent.append((method, params))
        return self.answer


def as_node(agent):
    agent.mode, agent.home = "node", "kmaster"


async def bring_back(agent, mux, after=0.2, snapshot_after=0.0):
    """The dialer's part, by hand: a new link after `after`, its snapshot landed `snapshot_after` later."""
    await asyncio.sleep(after)
    agent._home_mux, agent._snapshot_sent = mux, False
    await asyncio.sleep(snapshot_after)
    agent._snapshot_sent = True


@pytest.mark.parametrize("rpc", ["wait", "pr_wait"])
async def test_a_blocking_call_is_held_across_a_drop_and_sent_again_with_the_time_it_has_left(agent, rpc):
    as_node(agent)
    old, new = Dropping(), Answering()
    agent._home_mux, agent._snapshot_sent = old, True
    params = {"timeout": 20.0, "scope": "all"} if rpc == "wait" else {"timeout": 20.0, "root": "/r", "pr": 5}
    call = asyncio.ensure_future(agent._forward(7, rpc, params, "ao-w"))
    assert await wait_for(lambda: agent._held_calls == 1, timeout=5.0, step=0.01)  # held, and the dialer hurries
    back = asyncio.ensure_future(bring_back(agent, new, after=0.2, snapshot_after=0.3))
    await asyncio.sleep(0.35)
    assert new.sent == [], "never sent before the new link's snapshot has landed"
    got = await asyncio.wait_for(call, timeout=5)
    await back
    assert got == {"id": 7, "result": {"mail": [{"id": "m-1"}], "wake": {"cause": "mail"}}}
    # a switched node sends its tools' report on a new link, which is no held call
    (first,), (again,) = [[s for s in mux.sent if s[0] == "forward"] for mux in (old, new)]
    assert again[0] == "forward" and again[1]["rpc"] == rpc and again[1]["caller"] == "ao-w"
    assert again[1]["token"] != first[1]["token"]
    assert 18.0 < again[1]["params"]["timeout"] < 19.9  # the time it has left, never the whole bound again
    assert {k: v for k, v in again[1]["params"].items() if k != "timeout"} == {
        k: v for k, v in params.items() if k != "timeout"
    }
    assert agent._held_calls == 0


async def test_past_the_grace_the_error_stands(agent, monkeypatch):
    as_node(agent)
    monkeypatch.setattr(agent_remote, "RECONNECT_GRACE", 0.3)
    agent._home_mux, agent._snapshot_sent = Dropping(), True
    got = await asyncio.wait_for(agent._forward(7, "wait", {"timeout": 20.0}, "ao-w"), timeout=5)
    assert "dropped while wait was out" in got["error"] and "no new link came within 0.3 s" in got["error"]
    assert agent._held_calls == 0
    # a link that is up again but whose snapshot never lands is no new link either
    agent._home_mux, agent._snapshot_sent = Dropping(), True
    call = asyncio.ensure_future(agent._forward(7, "wait", {"timeout": 20.0}, "ao-w"))
    assert await wait_for(lambda: agent._held_calls == 1, timeout=5.0, step=0.01)
    new = Answering()
    agent._home_mux, agent._snapshot_sent = new, False
    got = await asyncio.wait_for(call, timeout=5)
    assert "no new link came" in got["error"] and new.sent == []


async def test_a_cancelled_call_is_not_sent_again(agent):
    as_node(agent)
    agent._home_mux, agent._snapshot_sent = Dropping(), True
    call = asyncio.ensure_future(agent._forward(7, "wait", {"timeout": 20.0}, "ao-w"))
    assert await wait_for(lambda: agent._held_calls == 1, timeout=5.0, step=0.01)
    call.cancel()  # the client went away while the call was held
    with pytest.raises(asyncio.CancelledError):
        await call
    assert agent._held_calls == 0
    new = Answering()
    await bring_back(agent, new, after=0.0)
    await asyncio.sleep(0.3)
    # a switched node sends its tools' report on a new link, which is no held call
    assert [method for method, _ in new.sent if method != "tools_report"] == []


async def test_a_msg_over_a_dropped_link_is_refused_as_today(agent):
    as_node(agent)
    old = Dropping()
    agent._home_mux, agent._snapshot_sent = old, True
    got = await asyncio.wait_for(agent._forward(7, "msg", {"to": ["ao-x"], "text": "hi"}, "ao-w"), timeout=2)
    assert got == {"id": 7, "error": "the link to kmaster dropped while msg was out: its verdict is unknown"}
    assert agent._held_calls == 0 and len(old.sent) == 1


async def test_the_dialer_tries_every_first_while_a_call_is_held_so_a_home_back_in_20_s_is_reached(monkeypatch):
    """A home back 20 s after the drop: backed off, the dialer's tries fall at 1, 3, 7, 15 and 31 s, past the 30 s
    grace; hurried, one a second, so the try after the home is back lands within the grace."""
    from sessionorc.client import RECONNECT_GRACE

    async def run(hurry):
        clock, tries = [0.0], []
        real_sleep = asyncio.sleep

        async def dial_once(*a, **kw):
            tries.append(clock[0])
            if clock[0] >= 20.0:
                raise asyncio.CancelledError  # the home is back: the first try past 20 s is the one we time
            return (not tries[:-1]), "agent down on the home"  # the first try is the drop of a link that was up

        async def sleep(d):
            clock[0] += d
            await real_sleep(0)

        monkeypatch.setattr(link, "_dial_once", dial_once)
        monkeypatch.setattr(link.asyncio, "sleep", sleep)
        with contextlib.suppress(asyncio.CancelledError):
            await link.dial(
                ["x"], host="laptop", handler=None, on_state=lambda *a: None, first=1.0, top=60.0, hurry=hurry
            )
        monkeypatch.setattr(link.asyncio, "sleep", real_sleep)
        return tries[-1]

    assert await run(lambda: True) <= 21.0 < RECONNECT_GRACE
    assert await run(lambda: False) > RECONNECT_GRACE
    assert await run(None) > RECONNECT_GRACE


async def test_a_link_dropped_alone_leaves_the_homes_old_wait_cancelled_taking_no_wake(agent, tmp_path):
    """The home stays up and the link drops: the home's end closes, every call it serves for the link is cancelled,
    so the node's resent wait is the only one and mail landing after charges no wake to the old one."""
    agent._take_records("laptop", [record(kind="interactive", unattended=True)], whole=True)
    agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}

    async def at_home(method, params):
        assert method == "forward"
        return await agent._forwarded("laptop", params)

    async def nothing(method, params):
        return None

    async with pair(tmp_path, nothing, at_home) as (node_end, _home_end, tasks):
        out = asyncio.ensure_future(
            node_end.request("forward", rpc="wait", params={"timeout": 30, "scope": "all"}, caller="ao-x-w", token="t1")
        )
        assert await wait_for(lambda: agent.blocked_in_wait("ao-x-w@laptop"), timeout=5.0, step=0.05)
        node_end.close("the lid closed")
        with pytest.raises(link.LinkClosed):
            await out
        assert await wait_for(lambda: not agent.blocked_in_wait("ao-x-w@laptop"), timeout=5.0, step=0.05)
        assert not agent._waits and not agent._forwarded_calls
    held = agent.remote["laptop"]["ao-x-w"]
    async with LocalClient() as person:
        await person.call("msg", to=["ao-x-w@laptop"], text="after the drop")
    await asyncio.sleep(0.3)
    assert held.wakes == [] and not held.mail_decided


async def test_the_home_restarted_under_a_nodes_wait_returns_it_on_mail_after(home, hookstub, tmp_path, monkeypatch):  # noqa: F811
    """End to end: a node's session blocks in `ao wait`, the home restarts under it (a promote), and the wait —
    held at the node and sent again on the new link — returns on the lead's mail that lands after."""
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        async with LocalClient() as c:
            w = await c.call("create", name="w", dir=str(tmp_path), adapter=hookstub.name, unattended=True)
        address = f"{w['id']}@laptop"
        await until(home, address, lambda v: v is not None and v["state"] != "unreachable")
        sock = home.dir / "agent.sock"
        async with LocalClient(sock=sock) as person:
            lead = await person.call(
                "create", name="lead", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"], unattended=True
            )
            await person.call("set_controllers", id=address, add=[lead["id"]])
        async with LocalClient(caller=w["id"]) as as_w:
            waiting = asyncio.ensure_future(as_w.call("wait", timeout=60, scope="all"))
            await asyncio.sleep(0.5)
            home.stop()
            assert await wait_for(lambda: node._held_calls == 1, timeout=10.0, step=0.05), node.home_link
            assert not waiting.done()
            await home.start()
            assert await wait_for(lambda: node._held_calls == 0, timeout=15.0, step=0.05), node.home_link
            assert not waiting.done(), waiting.result() if waiting.done() else None
            async with LocalClient(sock=sock, caller=lead["id"]) as as_lead:
                sent = await as_lead.call("msg", to=[address], text="after the restart", kind="note")
                assert sent["delivered"] == [address]
            woke = await asyncio.wait_for(waiting, timeout=20)
            assert woke["wake"] and woke["wake"]["cause"] == "mail"
            assert [m["from"] for m in woke["mail"]] == [f"{lead['id']}@kmaster"]  # the one mail, the lead's
        async with LocalClient(sock=sock) as person:
            await person.call("kill", id=lead["id"])
