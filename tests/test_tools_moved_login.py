"""`moved_while_running` on a login in the `tools` read (design §4.2b *A running session follows its login*, TD-2726):
a session of this host still running under another account than the login's own marks the login."""

from __future__ import annotations

import copy

import pytest
from conftest import park_ticks
from fixture_tools_tree import read as tree_read

from sessionorc.models import Session
from shiftlead.ui import app as app_mod

WORDS = app_mod.LOGIN_WARNINGS["moved_while_running"]


def _record(sid: str, login: str, account: str | None, state: str = "working", **kw) -> Session:
    s = Session(id=sid, name=sid, host=kw.pop("host", "kmaster"), dir=f"/{sid}", kind="interactive",
                adapter="claude-code", profile="", **kw)  # fmt: skip
    s.login, s.account, s.state = f"claude-code:{login}", account, state
    return s


def _kept() -> dict:
    """The tree fixture with a signed-out login holding a stored account beside one holding none."""
    r = tree_read()
    out = copy.deepcopy(r["tools"][0]["logins"][2])  # claude-heather: not signed in, no account
    out |= {"name": "claude-out", "account": "claude-code:paul", "warnings": []}
    r["tools"][0]["logins"].append(out)
    return r


def _warned(read: dict) -> dict[str, list[str]]:
    return {lg["name"]: lg["warnings"] for c in read["tools"] for lg in c["logins"] if c["adapter"] == "claude-code"}


@pytest.fixture
async def switched(agent):
    await park_ticks(agent)
    agent._tools_kept = _kept()
    return agent


@pytest.mark.integration
async def test_a_live_session_under_another_account_marks_the_login_once_and_the_kept_read_is_unwritten(switched):
    before = copy.deepcopy(switched._tools_kept)
    switched.sessions = {
        "a": _record("a", "claude-paul", "claude-code:other"),
        "b": _record("b", "claude-paul", "claude-code:other", "idle"),
        "c": _record("c", "claude-out", "claude-code:other"),
    }
    for _ in range(2):
        got = _warned(await switched.rpc_tools())
        assert got["claude-paul"] == ["moved_while_running"]
        assert got["claude-out"] == ["moved_while_running"]  # signed out, its stored account differs
        assert got["claude-conformance"] == []
    assert switched._tools_kept == before


@pytest.mark.integration
async def test_no_mark_without_a_live_session_of_this_host_under_a_differing_account(switched):
    switched.sessions = {
        "same": _record("same", "claude-paul", "claude-code:paul"),
        "none": _record("none", "claude-paul", None),
        "exited": _record("exited", "claude-paul", "claude-code:other", "exited"),
        "closed": _record("closed", "claude-paul", "claude-code:other", "closed"),
        "sched": _record("sched", "claude-paul", "claude-code:other", "scheduled"),
        "new": _record("new", "claude-new", "claude-code:other"),  # name_account: the login's account is null
        "out": _record("out", "claude-heather", "claude-code:other"),  # signed out, no stored account
    }
    switched.remote = {"laptop": {"far": _record("far", "claude-paul", "claude-code:other", host="laptop")}}
    assert all(w == [] for w in _warned(await switched.rpc_tools()).values())


@pytest.mark.integration
async def test_a_record_is_matched_by_its_login_key_and_a_host_not_switched_adds_nothing(switched):
    by_profile = _record("p", "x", "claude-code:other")
    by_profile.login, by_profile.profile = None, "claude-paul"
    switched.sessions = {"p": by_profile}
    assert _warned(await switched.rpc_tools())["claude-paul"] == ["moved_while_running"]
    switched._tools_kept = {**_kept(), "switched": False}
    got = await switched.rpc_tools()  # `unattended` alone is filled on a host not switched (§4.2b)
    got["tools"] = [{k: v for k, v in c.items() if k != "unattended"} for c in got["tools"]]
    got["not_ready"] = [{k: v for k, v in c.items() if k != "unattended"} for c in got.get("not_ready") or []]
    assert got == {**switched._tools_kept, "not_ready": switched._tools_kept.get("not_ready") or []}


@pytest.mark.integration
async def test_a_nodes_report_carries_its_own_mark_and_the_page_draws_its_words(switched, monkeypatch):
    switched.sessions = {"a": _record("a", "claude-paul", "claude-code:other")}
    sent = switched._node_read(switched._tools_kept)
    assert _warned(sent)["claude-paul"] == ["moved_while_running"]
    assert _warned(switched._tools_kept)["claude-paul"] == []

    got = await switched.rpc_tools()

    async def call(m, **p):
        return got if m == "tools" else {}

    from fastapi.testclient import TestClient

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        assert f'<div class="note toolwarn tlline">{WORDS}</div>' in c.get("/tools").text
