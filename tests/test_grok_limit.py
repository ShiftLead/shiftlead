"""What ends a Grok session's `limited`, through the host agent (design §4.3 *The plan's limit*, TD-3625): the
tool fires `idle_prompt` a minute after any turn, the failed one among them, and it must not read the plan
as having room again."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from _stubs import HookFedStub

from sessionorc import adapters
from sessionorc.client import LocalClient
from shiftlead.adapters.grok.hook import translate

PAID = "API error (status 402 Payment Required): Grok Build usage balance exhausted"
PROMPT = {"hook_event_name": "UserPromptSubmit", "sessionId": "g1", "promptId": "t1"}
FAILED = {"hook_event_name": "StopFailure", "sessionId": "g1", "promptId": "t1", "errorDetails": PAID}
IDLE = {"hook_event_name": "Notification", "notificationType": "idle_prompt", "sessionId": "g1", "promptId": "t1"}


CAPTURED = Path(__file__).parent / "conformance" / "fixtures" / "grok" / "captured" / "hooks-limit.jsonl"


class NoChannelStub(HookFedStub):
    """As Grok Build: no permission channel."""

    name = "nochannel"
    permission_channel = False


@pytest.fixture
def nochannel(monkeypatch):
    adapters.load_all()
    monkeypatch.setitem(adapters._REGISTRY, NoChannelStub.name, NoChannelStub())


async def _hook(sid: str, payload: dict) -> None:
    async with LocalClient() as h:
        await h.call("hook", session=sid, **translate(payload))


async def _limited(agent, tmp_path) -> str:
    async with LocalClient() as c:
        sid = (await c.call("create", name="g", dir=str(tmp_path), adapter="nochannel"))["id"]
    await _hook(sid, PROMPT)
    await _hook(sid, FAILED)
    s = agent.sessions[sid]
    assert (s.state, s.confidence, s.pending.kind) == ("limited", "hook", "limit")
    assert s.pending.text == f"Grok Build: {PAID}" and s.limited_hook_at is not None
    return sid


async def test_an_idle_prompt_leaves_a_hooks_limited_and_the_next_prompt_ends_it(agent, nochannel, tmp_path):
    sid = await _limited(agent, tmp_path)
    s = agent.sessions[sid]
    marked = s.limited_hook_at
    await _hook(sid, IDLE)
    assert (s.state, s.pending.kind, s.limited_hook_at) == ("limited", "limit", marked)
    await _hook(sid, {**PROMPT, "promptId": "t2"})
    assert (s.state, s.limited_hook_at) == ("working", None)
    await _hook(sid, {**IDLE, "promptId": "t2"})  # the backstop still settles any other turn
    assert s.state == "idle"


async def test_an_idle_prompt_drained_from_the_queue_leaves_it_too(agent, nochannel, tmp_path):
    sid = await _limited(agent, tmp_path)
    s = agent.sessions[sid]
    marked = s.limited_hook_at
    agent.events.append(sid, {**translate(IDLE), "at": time.time()})
    await agent.tick()
    assert (s.state, s.limited_hook_at) == ("limited", marked)


async def test_a_limit_and_its_idle_prompt_both_drained_from_the_queue_read_limited(agent, nochannel, tmp_path):
    async with LocalClient() as c:
        sid = (await c.call("create", name="g", dir=str(tmp_path), adapter="nochannel"))["id"]
    for payload in (PROMPT, FAILED, IDLE):
        agent.events.append(sid, {**translate(payload), "at": time.time()})
    await agent.tick()
    s = agent.sessions[sid]
    assert s.state == "limited" and s.limited_hook_at is not None


async def test_an_idle_prompt_leaves_an_open_prompt_over_the_limited(agent, nochannel, tmp_path):
    sid = await _limited(agent, tmp_path)
    s = agent.sessions[sid]
    marked = s.limited_hook_at
    ask = {"kind": "question", "text": "which colour?"}
    async with LocalClient() as h:
        await h.call("hook", session=sid, state="needs-you", pending=ask, subagent="a1", subagent_seen=True)
    assert s.state == "needs-you" and s.kept["state"] == "limited"
    await _hook(sid, IDLE)
    assert [(p.subagent, p.text) for p in s.pendings] == [("a1", "which colour?")]
    assert (s.state, s.kept["state"], s.limited_hook_at) == ("needs-you", "limited", marked)
    async with LocalClient() as h:  # the subagent's own answer: the prompt ends
        await h.call("hook", session=sid, subagent="a1", subagent_seen=True, event="PostToolUse")
    assert (s.state, s.pendings, s.limited_hook_at) == ("limited", [], marked)


async def test_an_idle_prompt_ends_a_main_prompt_as_before_when_nothing_is_limited(agent, nochannel, tmp_path):
    async with LocalClient() as c:
        sid = (await c.call("create", name="g", dir=str(tmp_path), adapter="nochannel"))["id"]
    await _hook(sid, PROMPT)
    await _hook(sid, {"hook_event_name": "Notification", "notificationType": "permission_prompt", "sessionId": "g1"})
    s = agent.sessions[sid]
    assert s.state == "needs-you"
    await _hook(sid, IDLE)
    assert (s.state, s.pendings) == ("idle", [])


async def test_the_captured_session_at_the_limit_reads_limited_after_its_idle_prompt(agent, nochannel, tmp_path):
    """1.0.116 behind a stub answering 402, interactive: `idle_prompt` did fire a minute after the failed turn."""
    payloads = [json.loads(line) for line in CAPTURED.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [p["hook_event_name"] for p in payloads][-2:] == ["StopFailure", "Notification"]
    assert payloads[-1]["notification_type"] == "idle_prompt"
    async with LocalClient() as c:
        sid = (await c.call("create", name="g", dir=str(tmp_path), adapter="nochannel"))["id"]
        for payload in payloads:
            if params := translate(payload):
                await c.call("hook", session=sid, **{k: v for k, v in params.items() if k != "transcript"})
    s = agent.sessions[sid]
    assert (s.state, s.pending.text) == ("limited", f"Grok Build: {PAID}")
