"""TD-660: a held replay written on a node crosses the link with `held`."""

from __future__ import annotations

import json

import pytest

from sessionorc import paths
from sessionorc.models import Session

DECLARED = {"at": "2026-09-28T06:56:00Z", "why": "nothing pickable"}


def _rec(name: str, **kw) -> Session:
    base = dict(
        id=f"ao-t-{name}", name=name, kind="interactive", adapter="agentshell", dir="/tmp/x", state="closed",
        team="g", unattended=True, supervised=True, out_of_work=DECLARED, lane=["free-pick"],
        lane_seen={"at": "x", "ids": ["TD-001"]}, profile="grind",
    )  # fmt: skip
    return Session(**{**base, **kw})


def _launch(sid: str) -> None:
    paths.launch_dir().mkdir(parents=True, exist_ok=True)
    (paths.launch_dir() / f"{sid}.json").write_text(json.dumps({"name": sid}), encoding="utf-8")


async def test_a_held_replay_crosses_the_link_with_held_and_the_home_does_not_refuse_it(agent, monkeypatch):
    """TD-660: a seat on a node is written held through the link — `create` with `held` — and the
    entry says `held: true`; the home's anchor check for a container node lets a held create pass,
    since it makes no pane, where a session occupies the node's checkout."""
    from sessionorc import containers

    sent: list[dict] = []

    async def route(method, params, caller, host):
        sent.append({"method": method, **params})
        raise RuntimeError("the node said no")

    monkeypatch.setattr(agent, "_route_act", route)
    seat = _rec("techlead-ao", seat={"trigger": "asks"}, out_of_work=None, host="far-node", dir="/tmp")
    agent.sessions[seat.id] = seat
    _launch(agent._address(seat))
    await agent._replay(seat, "work", mark={"ids": ["TD-002"]}, keep_mail=True, held=True)
    assert sent[0]["method"] == "create" and sent[0]["held"] is True and sent[0]["host"] == "far-node"
    assert seat.restarts[-1]["held"] is True and seat.restarts[-1]["why"] == "work", "counted, failed or not"
    monkeypatch.setattr(containers, "container_nodes", lambda: {"cm": object()})
    monkeypatch.setattr(agent, "occupants", lambda d: ["ao-x-here (working)"])
    params = {"dir": "/tmp", "adapter": "claude-code", "kind": "interactive"}
    with pytest.raises(Exception, match="anchor rule"):
        await agent._check_occupancy_for("cm", params)
    await agent._check_occupancy_for("cm", {**params, "held": True})
