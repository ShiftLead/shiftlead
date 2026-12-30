"""How much of a Grok plan is used (design §4.3 *The plan's usage*, *The mark allows for a late bill*, TD-3627):
the reply read as one window, the ask that starts no session, and what a reading does to a `limited`, the gate and
the Tools page's gauge."""

from __future__ import annotations

import json
import logging
import os
import stat
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _stubs import AgentShellStub, HookFedStub
from conftest import park_ticks, wait_for

from sessionorc import adapters
from sessionorc import usage as core_usage
from sessionorc.client import LocalClient
from shiftlead import profiles as profiles_mod
from shiftlead.adapters.grok import LAUNCH_ENV, GrokAdapter, usage
from shiftlead.adapters.grok.hook import translate
from shiftlead.ui import settings_page as setmod

FIXTURE = Path(__file__).parent / "conformance" / "fixtures" / "grok" / "captured" / "billing.jsonl"
CAPTURED = json.loads(FIXTURE.read_text(encoding="utf-8"))
PERIOD = {"type": "USAGE_PERIOD_TYPE_WEEKLY", "end": "2026-12-29T02:28:08.085+00:00"}
FULL = {"currentPeriod": PERIOD, "creditUsagePercent": 100.0}
TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlLXBhcnQ"
USER = "0b6f2a54-1c1e-4b7a-9d3a-2f1f6a0c9e11"


def _iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def _reply(**config) -> dict:
    return {"jsonrpc": "2.0", "id": 2, "result": {"config": config}}


def _window(reply: object) -> dict:
    got = usage.parse(reply)
    assert got["reason"] == "ok", got
    [window] = got["windows"]
    return window


@pytest.mark.unit
def test_the_captured_reply_is_one_window():
    assert _window(CAPTURED) == {"label": "week", "pct": 0, "resets": "2026-12-29T02:28:08.085+00:00"}


@pytest.mark.unit
@pytest.mark.parametrize(
    "config, label, pct",
    [
        ({"currentPeriod": PERIOD}, "week", 0),  # the reply leaves out a zero
        ({"currentPeriod": PERIOD, "creditUsagePercent": 99.9}, "week", 99),  # down, as the tool prints it
        ({"currentPeriod": {"type": "USAGE_PERIOD_TYPE_MONTHLY"}, "creditUsagePercent": 12.0}, "month", 12),
        ({"currentPeriod": {"type": "USAGE_PERIOD_TYPE_SOMETHING"}}, "plan", 0),
        ({"creditUsagePercent": 7}, "plan", 7),
        ({"currentPeriod": PERIOD, "monthlyLimit": {"val": 2000}, "used": {"val": 1500}}, "week", 75),
        ({"monthlyLimit": {"val": 2000}}, "plan", 0),
        ({"monthlyLimit": 200, "used": 200}, "plan", 100),
        ({"currentPeriod": PERIOD, "creditUsagePercent": 100.0, "prepaidBalance": {"val": -500}}, "week", 99),
        ({"currentPeriod": PERIOD, "creditUsagePercent": 100.0, "onDemandCap": {"val": 500}}, "week", 99),
        ({**FULL, "onDemandCap": {"val": 5}, "onDemandUsed": {"val": 5}}, "week", 100),
        ({"currentPeriod": PERIOD, "creditUsagePercent": 100.0, "prepaidBalance": {"val": 0}}, "week", 100),
        ({"currentPeriod": PERIOD, "creditUsagePercent": 60.0, "prepaidBalance": {"val": 500}}, "week", 60),
    ],
)
def test_each_shape_of_reply(config, label, pct):
    for reply in (_reply(**config), {"result": {"config": config}}, {"result": {"result": {"config": config}}}):
        window = _window(reply)
        assert (window["label"], window["pct"]) == (label, pct)


@pytest.mark.unit
def test_a_reply_with_neither_names_its_keys_and_no_value():
    for config in ({"isUnifiedBillingUser": True, "who": USER}, {"currentPeriod": PERIOD, "creditUsagePercent": "x"}):
        got = usage.parse(_reply(**config))
        assert got["reason"] == "error" and "keys config" in got["detail"] and USER not in got["detail"]


@pytest.mark.unit
def test_each_reason():
    auth = {"code": -32000, "message": "Authentication required", "data": "needed to fetch billing data"}
    assert usage.refusal(auth) == {"reason": "no_credentials"}
    busy = usage.refusal({"code": -32603, "message": "Internal error", "data": "HTTP 429 Too Many Requests"})
    assert busy["reason"] == "rate_limited" and busy["retry_after"] is None
    gone = usage.refusal({"code": -32601, "message": "Method not found"}, lambda: "grok 9.9.9")
    assert gone["reason"] == "error" and "grok 9.9.9" in gone["detail"]
    said = f"HTTP 500 for someone@example.com user {USER} token {TOKEN} from 10.1.2.3 " + "x" * 400
    other = usage.refusal({"code": -32603, "message": said})
    assert other["reason"] == "error" and other["detail"].startswith("HTTP 500") and len(other["detail"]) <= 200
    for secret in ("someone@", USER, TOKEN[:20], "10.1.2.3"):
        assert secret not in other["detail"]


@pytest.mark.unit
def test_the_fixture_holds_no_token_id_or_address():
    text = FIXTURE.read_text(encoding="utf-8")
    assert not any(pattern.search(text) for pattern in usage.SECRETS[:3])
    assert not {"key", "user_id", "email", "refresh_token", "team_id", "principal_id"} & set(
        json.dumps(CAPTURED).replace('"', " ").split()
    )


# -- the ask ------------------------------------------------------------------------------------------


def _tool(tmp_path: Path, body: str) -> str:
    """A stand-in `grok` whose `agent stdio` is `body`, python with `sys`, `json`, `os` and `time`."""
    tool = tmp_path / "grok"
    tool.write_text(f"#!{sys.executable}\nimport json, os, subprocess, sys, time\n{body}\n", encoding="utf-8")
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    return str(tool)


def _profile(tmp_path: Path, monkeypatch, auth: str | None) -> Path:
    """A scratch Grok profile `g` over a home whose `auth.json` is `auth`."""
    home, state = tmp_path / "gk", tmp_path / "state"
    home.mkdir(exist_ok=True)
    state.mkdir(exist_ok=True)
    monkeypatch.setenv("SHIFTLEAD_HOME", str(state))
    (state / "profiles.yml").write_text(
        f"default: g\nprofiles:\n  g: {{adapter: grok, account: g, config_dir: {home}}}\n", encoding="utf-8"
    )
    if auth is not None:
        (home / "auth.json").write_text(auth, encoding="utf-8")
    return home


SIGNED_IN = json.dumps({"https://auth.x.ai::c": {"user_id": USER, "key": TOKEN, "email": "someone@example.com"}})

ANSWERS = """
seen = []
for line in sys.stdin:
    seen.append(json.loads(line))
    if seen[-1]["id"] == 1:
        print(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "method": "_x.ai/mcp/servers_updated", "params": {}}), flush=True)
        print("not a line of the protocol", flush=True)
    else:
        print(REPLY, flush=True)
with open("seen.json", "w") as f:
    keys = ("GROK_HOME", "HOME", "GROK_DISABLE_AUTOUPDATER", "XAI_API_KEY", "GROK_CODE_XAI_API_KEY")
    json.dump({"argv": sys.argv[1:], "sent": seen, "env": {k: os.environ.get(k) for k in keys}}, f)
"""


def test_the_ask_sends_two_requests_and_no_session(tmp_path, monkeypatch):
    home = _profile(tmp_path, monkeypatch, SIGNED_IN)
    monkeypatch.setenv("XAI_API_KEY", "xai-someone-elses")
    ad = GrokAdapter(binary=_tool(tmp_path, f"REPLY = {json.dumps(CAPTURED)!r}\n{ANSWERS}"))
    got = ad.usage_for("g")
    assert got["reason"] == "ok" and got["windows"][0]["label"] == "week" and got["fetched"]
    seen = json.loads((home / "seen.json").read_text(encoding="utf-8"))  # its working directory is the home
    assert seen["argv"] == ["agent", "stdio"]
    assert [r["method"] for r in seen["sent"]] == ["initialize", "_x.ai/billing"]
    first, second = (r["params"] for r in seen["sent"])
    assert first == {"protocolVersion": 1, "clientCapabilities": {}} and second == {}
    assert seen["env"] == {
        "GROK_HOME": str(home),
        "HOME": str(home / "launch-home"),
        "GROK_DISABLE_AUTOUPDATER": LAUNCH_ENV["GROK_DISABLE_AUTOUPDATER"],
        "XAI_API_KEY": "",
        "GROK_CODE_XAI_API_KEY": "",
    }


@pytest.mark.parametrize("auth", [None, "{}", "", "not json"])
def test_a_signed_out_home_starts_no_process(tmp_path, monkeypatch, auth):
    _profile(tmp_path, monkeypatch, auth)
    ran = tmp_path / "ran"
    ad = GrokAdapter(binary=_tool(tmp_path, f"open({str(ran)!r}, 'w').close()"))
    assert ad.usage_for("g") == {"reason": "no_credentials"}
    assert not ran.exists()


@pytest.mark.parametrize(
    "auth, answer", [(None, None), ("not json", None), ("{}", False), ("", False), (SIGNED_IN, True)]
)
def test_an_emptied_auth_file_is_not_signed_in(tmp_path, monkeypatch, auth, answer):
    home = _profile(tmp_path, monkeypatch, auth)
    assert GrokAdapter().credentials_ok(home) is answer
    assert GrokAdapter().credentials_ok(profiles_mod.get("g")) is answer


def test_no_profile_and_a_metered_one_are_never_asked(tmp_path, monkeypatch):
    _profile(tmp_path, monkeypatch, SIGNED_IN)
    ran = tmp_path / "ran"
    ad = GrokAdapter(binary=_tool(tmp_path, f"open({str(ran)!r}, 'w').close()"))
    assert ad.usage_for("nobody") == {"reason": "no_profile"}
    # `profiles.yml` refuses a metered Grok profile today, so one is handed in
    metered = replace(profiles_mod.get("g"), billing="metered")
    monkeypatch.setattr(profiles_mod, "get", lambda name: metered)
    assert ad.usage_for("g") == {"reason": "metered"}
    assert not ran.exists()


def _gone(pid: int) -> bool:
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return True
    return text[text.rindex(")") + 2] == "Z"


async def test_the_bound_kills_the_process_group(tmp_path):
    assert usage.TIMEOUT_S == 20
    pids = tmp_path / "pids"
    hang = f"""
child = subprocess.Popen(["sleep", "60"])
with open({str(pids)!r}, "w") as f:
    f.write(f"{{os.getpid()}} {{child.pid}}")
time.sleep(60)
"""
    began = time.monotonic()
    got = usage.read(_tool(tmp_path, hang), dict(os.environ), tmp_path, timeout=2)
    assert got == {"reason": "error", "detail": "no reply in 2 seconds"} and time.monotonic() - began < 15
    both = [int(p) for p in pids.read_text().split()]
    assert await wait_for(lambda: all(_gone(p) for p in both), timeout=10)


async def test_a_child_left_by_a_tool_that_has_exited_is_killed_too(tmp_path):
    pids = tmp_path / "pids"
    leave = f"""
child = subprocess.Popen(["sleep", "60"])
with open({str(pids)!r}, "w") as f:
    f.write(str(child.pid))
"""
    got = usage.read(_tool(tmp_path, leave), dict(os.environ), tmp_path, timeout=2)
    assert got == {"reason": "error", "detail": "no reply in 2 seconds"}
    child = int(pids.read_text())
    assert await wait_for(lambda: _gone(child), timeout=10)


def test_a_tool_that_ends_unanswered_or_is_missing_is_an_error(tmp_path):
    got = usage.read(_tool(tmp_path, f"print({TOKEN!r}, file=sys.stderr)"), dict(os.environ), tmp_path)
    assert got == {"reason": "error", "detail": "the tool ended with no reply"}
    assert usage.read(str(tmp_path / "nothing"), {}, tmp_path)["reason"] == "error"


def test_nothing_secret_reaches_a_reply_or_a_log_line(tmp_path, monkeypatch, caplog):
    _profile(tmp_path, monkeypatch, SIGNED_IN)
    error = {"jsonrpc": "2.0", "id": 2, "error": {"code": 1, "message": f"no plan for {USER} {TOKEN}"}}
    ad = GrokAdapter(binary=_tool(tmp_path, f"REPLY = {json.dumps(error)!r}\n{ANSWERS}"))
    with caplog.at_level(logging.DEBUG):
        got = ad.usage_for("g")
    assert got["reason"] == "error"
    for secret in (USER, TOKEN, "someone@example.com"):
        assert secret not in json.dumps(got) + caplog.text


# -- what a reading does to a `limited` (§4.3 *The mark allows for a late bill*) ---------------------

PAID = "API error (status 402 Payment Required): Grok Build usage balance exhausted"
CREDITS = "API error (status 403 Forbidden): you have run out of credits"
PROMPT = {"hook_event_name": "UserPromptSubmit", "sessionId": "g1", "promptId": "t1"}


class NoChannelStub(HookFedStub):
    name = "nochannel"
    permission_channel = False


async def _limited(agent, tmp_path, monkeypatch, details: str, *, lag: bool = True):
    adapters.load_all()
    monkeypatch.setitem(adapters._REGISTRY, NoChannelStub.name, NoChannelStub())
    await park_ticks(agent)
    async with LocalClient() as c:
        sid = (await c.call("create", name="g", dir=str(tmp_path), adapter="nochannel"))["id"]
        failed = translate({**PROMPT, "hook_event_name": "StopFailure", "errorDetails": details})
        assert failed["usage_lag"] == 300
        if not lag:
            del failed["usage_lag"]
        for params in (translate(PROMPT), failed):
            await c.call("hook", session=sid, **params)
    s = agent.sessions[sid]
    assert s.state == "limited"
    return s


def _read(agent, s, pct: int, fetched: datetime) -> None:
    window = {"label": "week", "pct": pct, "resets": _iso(datetime.now(UTC) + timedelta(days=3))}
    agent._usage[s.profile] = {"windows": [window], "fetched": _iso(fetched), "reason": "ok"}
    agent._usage_limits([s], set())


def _marked(s) -> datetime:
    return datetime.fromisoformat(s.limited_hook_at)


async def test_a_bill_that_trails_leaves_the_limited_and_one_past_the_mark_lifts_it(agent, tmp_path, monkeypatch):
    landed = datetime.now(UTC)
    s = await _limited(agent, tmp_path, monkeypatch, PAID)
    assert timedelta(seconds=299) < _marked(s) - landed < timedelta(seconds=330)
    _read(agent, s, 99, landed + timedelta(seconds=18))
    assert s.state == "limited"
    _read(agent, s, 99, _marked(s) + timedelta(seconds=1))
    assert (s.state, s.limited_hook_at, s.pending) == ("idle", None, None)


async def test_a_reading_of_100_gives_the_record_its_reset(agent, tmp_path, monkeypatch):
    s = await _limited(agent, tmp_path, monkeypatch, PAID)
    assert s.limited_reset is None
    _read(agent, s, 100, datetime.now(UTC) + timedelta(seconds=18))
    assert s.state == "limited" and s.limited_reset is not None


async def test_a_403_over_a_reading_of_40_lifts_at_the_first_reading_past_the_mark(agent, tmp_path, monkeypatch):
    s = await _limited(agent, tmp_path, monkeypatch, CREDITS)
    _read(agent, s, 40, _marked(s) - timedelta(seconds=1))
    assert s.state == "limited"
    _read(agent, s, 40, _marked(s) + timedelta(seconds=1))
    assert s.state == "idle"


async def test_a_limited_with_no_lag_is_marked_at_its_landing(agent, tmp_path, monkeypatch):
    before = datetime.now(UTC)
    s = await _limited(agent, tmp_path, monkeypatch, PAID, lag=False)
    assert before <= _marked(s) <= datetime.now(UTC)


# -- the gate and the gauge -----------------------------------------------------------------------------


async def test_the_gate_pauses_a_grok_session_and_the_tools_page_draws_the_gauge(agent, tmp_path, monkeypatch):
    home = tmp_path / "gk"
    home.mkdir()
    (home / "auth.json").write_text(SIGNED_IN, encoding="utf-8")
    Path(os.environ["SHIFTLEAD_HOME"], "profiles.yml").write_text(
        f"default: g\nprofiles:\n  g: {{adapter: grok, account: g, config_dir: {home}}}\n", encoding="utf-8"
    )
    # the gate reads a week that has ended as over, so this one ends after now
    period = {**PERIOD, "end": _iso(datetime.now(UTC) + timedelta(days=3))}
    reply = _reply(currentPeriod=period, creditUsagePercent=75.0)
    grok = GrokAdapter(binary=_tool(tmp_path, f"REPLY = {json.dumps(reply)!r}\n{ANSWERS}"))

    class GrokPane(AgentShellStub):
        """A shell for the pane, so the pause can be typed; the usage is Grok's own, asked as the poll asks."""

        name = "grokpane"
        label = grok.label
        usage_for = staticmethod(grok.usage_for)
        account_for = staticmethod(grok.account_for)

    pane = GrokPane()
    pane.name = "grokpane"
    # the profile names `grok`, whose account the stub answers for
    monkeypatch.setattr(pane, "account_for", lambda profile: "g")
    adapters.load_all()
    monkeypatch.setitem(adapters._REGISTRY, "grokpane", pane)
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="w",
                dir=str(tmp_path),
                adapter="grokpane",
                profile="g",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                pause_prompt="echo PAUSE-NOW",
                resume_prompt="echo RESUME-NOW",
            )
        )["id"]
        await agent._refresh_usage()
        assert await wait_for(lambda: agent._usage.get("g", {}).get("windows"), timeout=25)
        await person.call("set_settings", profile="g", reserves={"week": 30})
        await agent._enforce_usage_gate(datetime.now(UTC))
        gated = agent.sessions[sid].gated
        assert gated and (gated["label"], gated["pct"], gated["line"]) == ("week", 75, 70)

        async def typed() -> bool:
            return any("PAUSE-NOW" in row for row in await agent.rpc_tail(sid, 20))

        assert await wait_for(typed, timeout=10)
        gate = await person.call("gate")
        entry = next(a for a in gate["accounts"].values() if "g" in a["profiles"])
        view = setmod.gauge_view(core_usage.gauges(entry, agent._usage["g"], None, datetime.now(UTC)))
        [week] = view["gauges"]
        assert (week["label"], week["used"], week["keep"], week["line"]) == ("week", 75.0, 30, "→ line 70%")
        await person.call("kill", id=sid)
