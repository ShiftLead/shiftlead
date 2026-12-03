"""TD-2507: the host agent and the web UI each set the interpreter's switch interval before their loop starts, and no
other command does."""

from __future__ import annotations

import sys

import pytest

from sessionorc import agent, gil

pytestmark = pytest.mark.unit


@pytest.fixture
def asked(monkeypatch):
    got: list[float] = []
    monkeypatch.setattr(sys, "setswitchinterval", got.append)
    return got


def test_the_agents_service_sets_it_before_it_serves(asked, monkeypatch):
    async def serve(_agent, sock=None):
        assert asked == [gil.SWITCH]

    monkeypatch.setattr(agent, "serve_until_signal", serve)
    assert agent.main(["serve"]) == 0 and asked == [gil.SWITCH]


def test_the_ui_sets_it_before_it_serves(asked, monkeypatch):
    from shiftlead.ui import app, listener

    async def serve(*_a, **_k):
        assert asked == [gil.SWITCH]

    monkeypatch.setattr(listener, "serve", serve)
    assert app.main([]) == 0 and asked == [gil.SWITCH]


def test_the_other_agent_commands_leave_it(asked, monkeypatch):
    from sessionorc import link

    async def bridge(_host):
        return 0

    monkeypatch.setattr(link, "bridge", bridge)
    assert agent.main(["link"]) == 0 and asked == []


def test_it_is_shorter_than_pythons_own():
    assert 0 < gil.SWITCH < 0.005
