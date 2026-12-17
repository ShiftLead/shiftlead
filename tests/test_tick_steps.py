"""The tick's steps (design §4.4 *One step's fault is not the tick's*) and a record whose adapter its host has not
registered (§4.3 *An adapter this host does not have*), TD-3443: one session, or one step, that fails does not stop the
home from running the rest."""

import ast
import inspect
import textwrap
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc import agent_common, link
from sessionorc import agent_steps as steps
from sessionorc.agent_tick import TickMixin
from sessionorc.client import LocalClient
from sessionorc.models import PERSON, Session
from shiftlead import cli
from shiftlead.ui import cards
from shiftlead.ui.common import templates

GONE = "gone-tool"  # an adapter no host here registers


def _ago(**kw) -> str:
    return (datetime.now(UTC) - timedelta(**kw)).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _tick_steps() -> list[str]:
    """Every step of `_tick_pass` by name, in its order, read off the source: what the tick runs, not what a test says
    it runs."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(TickMixin._tick_pass)))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "_step" and n.args]
    out = []
    for c in sorted(calls, key=lambda c: c.lineno):
        a = c.args[0]
        out.append(a.value if isinstance(a, ast.Constant) else getattr(steps, a.attr))
    return out


# -- the table -------------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_every_step_of_the_table_is_a_step_of_the_tick_after_those_it_needs():
    names = _tick_steps()
    assert len(names) == len(set(names)) and len(names) > 50
    for name, needs in steps.NEEDS.items():
        assert name in names, name
        for n in needs:
            assert names.index(n) < names.index(name), f"{name} runs before {n}, which it needs"


@pytest.mark.unit
def test_what_a_failed_reading_keeps_from_running():
    """What ends, closes, starts, removes, merges or types is not run on a reading that failed; a reading that acts on
    nothing is."""
    off = set(steps.waiting_on({steps.READ}))
    assert {
        "ending what a gone pane left",
        "starting the hourly sweep",
        "starting the temporary space's reclaim",
        "starting the stage pass",
        "forgetting the ended sessions",
        "stopping the sessions past their stop time",
        "moving a session to its next login",
        "the usage gate",
        "retiring the anchor seats",
        steps.KEEP,
        steps.FINISHED,
        "filling a short line",
        "starting the scheduled teams",
        "starting a team whose work came",
        "typing the first prompts",
        "ringing the doorbells",
    } <= off
    assert not off & {steps.GIT, steps.RED_PRS, steps.QUEUE, "starting the repos' reading", steps.MAIL}
    assert steps.waiting_on({"the usage gate"}) == []
    assert steps.waiting_on({steps.GIT}) == [
        "forgetting the ended sessions",
        "retiring the anchor seats",
        steps.KEEP,
        steps.FINISHED,
        "filling a short line",
        "starting a team whose work came",
        "reading the stuck work",
    ]


@pytest.mark.integration
async def test_a_step_that_raises_stops_only_what_relies_on_it(agent, monkeypatch):
    """Each step of the tick made to raise in turn: every other one runs but those the table names."""
    await park_ticks(agent)
    real = agent._step
    ran: dict[str, bool] = {}
    failing = ""

    def boom(*_a):
        raise OSError("no space left on device")

    async def stubbed(name, _fn, *args):
        ran[name] = await real(name, boom if name == failing else lambda *_a: None, *args)
        return ran[name]

    monkeypatch.setattr(agent, "_step", stubbed)
    names = [n for n in _tick_steps()]
    for failing in names:
        ran.clear()
        await agent.tick()
        assert list(ran) == names
        assert {n for n, ok in ran.items() if not ok} == {failing, *steps.waiting_on({failing})}, failing


@pytest.mark.integration
async def test_a_real_tick_goes_on_past_a_step_that_raises(agent, monkeypatch):
    await park_ticks(agent)
    seen = []

    async def boom(_now):
        raise OSError("no space left on device")

    async def keep(_now):
        seen.append("keep")

    monkeypatch.setattr(agent, "_enforce_usage_gate", boom)
    monkeypatch.setattr(agent, "_keep_running", keep)
    monkeypatch.setattr(agent, "_ring_doorbells", lambda: seen.append("bells"))
    await agent.tick()
    assert seen == ["keep", "bells"]
    assert agent._step_fails["the usage gate"] == {"n": 1, "error": "OSError: no space left on device"}


# -- told once -------------------------------------------------------------------------------------------------------


def _notes(agent) -> list[str]:
    return [e.text for e in agent.person_inbox if "keeps failing" in e.text]


@pytest.mark.integration
async def test_a_step_failing_on_every_tick_is_told_once_and_anew_after_it_worked(agent, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(agent_common, "STEP_TOLD_AFTER", 3)
    monkeypatch.setattr(agent_common, "STEP_TELL_EVERY", 0.0)
    broken = True

    def git():
        if broken:
            raise OSError("no space left on device")

    async def one():
        agent._steps_begin()
        await agent._step(steps.GIT, git)
        await agent._step(steps.KEEP, lambda: None)
        await agent._steps_tell()

    for _ in range(2):
        await one()
    assert _notes(agent) == []
    for _ in range(4):
        await one()
    (text,) = _notes(agent)
    assert f"- {steps.GIT}: OSError: no space left on device (3 times running)" in text
    assert steps.KEEP in text.split("Not done until that works again:")[1]
    assert set(agent.host_store.load()["steps_told"]) == {steps.GIT}, "kept, so a restart does not tell it again"
    agent._steps_init()  # a restart: the counts start again, what was told does not
    for _ in range(5):
        await one()
    assert len(_notes(agent)) == 1
    broken = False
    await one()
    assert "steps_told" not in agent.host_store.load()
    broken = True
    for _ in range(3):
        await one()
    (text,) = _notes(agent)  # folded onto the first (§4.10)
    assert next(e for e in agent.person_inbox if e.text == text).folds == 2


@pytest.mark.integration
async def test_a_pass_that_logs_its_own_fault_is_counted_as_a_step_that_failed(agent, monkeypatch):
    await park_ticks(agent)

    async def boom(_now):
        raise RuntimeError("a pass that fails")

    monkeypatch.setattr(agent, "_forget_pass", boom)
    await agent.tick()
    assert agent._step_fails["forgetting the ended sessions"]["n"] == 1
    steps.step_caught(RuntimeError("outside a step"))  # a press's own call: nothing to count


@pytest.mark.integration
async def test_a_note_that_cannot_be_filed_is_tried_again(agent, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(agent_common, "STEP_TELL_EVERY", 0.0)
    agent._step_fails["the usage gate"] = {"n": agent_common.STEP_TOLD_AFTER, "error": "OSError: x"}
    with monkeypatch.context() as m:

        def full(*_a, **_k):
            raise OSError("no space left on device")

        m.setattr(agent, "_system_note", full)
        await agent._steps_tell()
    assert "steps_told" not in agent._host_rec
    await agent._steps_tell()
    assert len(_notes(agent)) == 1


@pytest.mark.unit
def test_the_note_names_few_of_many_sessions():
    faults = [{"name": f"{steps.RECORD}ao-{i}", "error": "OSError: full", "n": 30} for i in range(9)]
    text = steps.fault_note(faults, "kmaster")
    assert text.count("- reading the session ao-") == 5 and "- and 4 more sessions' reading" in text


@pytest.mark.integration
async def test_a_nodes_failing_step_is_told_by_its_home(agent, monkeypatch):
    await park_ticks(agent)
    asked = []

    class Mux:
        async def request(self, method, timeout=None, **params):
            asked.append((method, params))
            return {"filed": True}

    fault = {"n": agent_common.STEP_TOLD_AFTER, "error": "OSError: x"}
    agent._step_fails["the usage gate"] = dict(fault)
    with monkeypatch.context() as m:
        m.setattr(agent, "mode", "node")
        m.setattr(agent, "_home_mux", None)
        await agent._steps_tell()
        assert "steps_told" not in agent._host_rec, "no link: told once there is one"
        m.setattr(agent, "_home_mux", Mux())
        agent._steps_told_at = float("-inf")
        await agent._steps_tell()
    assert asked == [("tick_fault", {"steps": [{"name": "the usage gate", **fault}]})]
    assert _notes(agent) == []
    await agent._take_tick_fault("web-1", asked[0][1])
    (text,) = _notes(agent)
    assert "on web-1 keeps failing" in text
    for bad in ({}, {"steps": []}, {"steps": ["x"]}, {"steps": [{"name": "x", "n": "3"}]}):
        with pytest.raises(link.LinkError):
            await agent._take_tick_fault("web-1", bad)


# -- one record's fault ----------------------------------------------------------------------------------------------


@pytest.mark.integration
async def test_one_record_that_raises_is_logged_and_the_rest_are_read(agent, tmp_path, monkeypatch, caplog):
    async with LocalClient() as c:
        ids = []
        for n in ("a", "b", "c"):
            (tmp_path / n).mkdir()
            s = await c.call("create", name=n, dir=str(tmp_path / n), adapter="agentshell", unattended=True)
            ids.append(s["id"])
        await park_ticks(agent)
        bad = ids[1]
        for sid in ids:
            agent.sessions[sid].run_until = _ago(minutes=5)  # past its stop time: the tick would end each
        observe, seen, broken = agent._observe, [], True

        def picky(s, *a, **k):
            if s.id == bad and broken:
                raise ValueError("a record that cannot be read")
            seen.append(s.id)
            return observe(s, *a, **k)

        monkeypatch.setattr(agent, "_observe", picky)
        await agent.tick()
        assert set(seen) == {ids[0], ids[2]} and agent._unread == {bad}
        assert bad in caplog.text and "a record that cannot be read" in caplog.text
        assert [agent.sessions[i].state == "exited" for i in ids] == [True, False, True], "not ended on an old reading"
        with pytest.raises(Exception, match="last reading failed"):
            await agent.rpc_close(bad, closer={"by": "tick", "why": "seat"})
        broken = False
        await agent.tick()
        assert agent._unread == frozenset() and steps.RECORD + bad not in agent._step_fails
        assert agent.sessions[bad].state == "exited", "ended on the first tick that reads it"


# -- an adapter this host does not have -----------------------------------------------------------------------------


@pytest.mark.integration
async def test_a_live_and_an_ended_record_of_an_unregistered_adapter_stop_nothing(agent, tmp_path, monkeypatch, capsys):
    """The *Done when*: a tick reads and serves every other record, `ao status` and the Sessions page's cards list them
    all, and the card and the status say why."""
    async with LocalClient() as c:
        ids = {}
        for n in ("first", "gone", "last"):
            (tmp_path / n).mkdir()
            ids[n] = (await c.call("create", name=n, dir=str(tmp_path / n), adapter="agentshell", unattended=True))[
                "id"
            ]
        await park_ticks(agent)
        live = agent.sessions[ids["gone"]]
        live.adapter, live.state, live.confidence = GONE, "working", "tick"
        agent.sessions["ao-old"] = Session(
            id="ao-old", name="old", kind="interactive", adapter=GONE, dir=str(tmp_path), host=agent.host,
            state="exited", pane=False, ended={"how": "pane", "at": _ago(minutes=3), "code": 0}, created=_ago(hours=1),
            supervised=True, unattended=True,
        )  # fmt: skip
        for n in ("first", "last"):
            agent.sessions[ids[n]].tail = ["stale"]
        for _ in range(2):
            await agent.tick()
        assert not agent._unread and not agent._step_fails, "nothing failed"
        assert all(agent.sessions[ids[n]].tail != ["stale"] for n in ("first", "last"))
        assert (live.state, live.adapter_missing) == ("working", True), "its state as it was last read"
        assert not live.restarts and not agent.sessions["ao-old"].restarts
        views = {v["id"]: v for v in await c.call("list")}
        assert {*ids.values(), "ao-old"} <= set(views)
        why = f"no {GONE} adapter on {agent.host}"
        for sid, v in views.items():
            for compact in (False, True):
                d = cards.view(v) | {"compact": compact}
                html = templates.get_template("card.html").render(s=d)
                assert (why in html) is (sid in (ids["gone"], "ao-old")), sid
        monkeypatch.setattr(cli, "call_sync", lambda method, **_k: list(views.values()) if method == "list" else {})
        cli.main(["status"])
        out = capsys.readouterr().out
        assert all(sid in out for sid in views) and out.count(why) == 2
        # its pane's end is still read, and the adapter back is said by the next tick
        live.adapter = "agentshell"
        await agent.tick()
        assert live.adapter_missing is False and cards.view(live.view())["adapter_missing"] is None


@pytest.mark.integration
async def test_nothing_is_started_or_typed_on_an_adapter_the_host_has_not(agent, tmp_path):
    await park_ticks(agent)
    s = Session(id="ao-x", name="x", kind="interactive", adapter=GONE, dir=str(tmp_path), host=agent.host,
                state="exited", pane=True, supervised=True, unattended=True, created=_ago(hours=1))  # fmt: skip
    agent.sessions[s.id] = s
    assert agent._crashed(s, datetime.now(UTC))
    await agent._crash_restart(s, datetime.now(UTC))
    assert s.restarts == [] and s.restart_ceiling is None, "left for the tick that finds it back, counted nowhere"
    assert await agent._start_refused(s) and not await agent._start_refused(s, "agentshell")
    s.state = "idle"
    assert await agent._policy_send(s, "go on") is False
    s.first_prompt = "the brief"
    agent._last_hook[s.id] = datetime.now(UTC)
    assert agent._first_prompt_road(s, datetime.now(UTC)) is None
    await agent._refresh_usage_inner()  # every account's reading, though one session's adapter is unknown


@pytest.mark.integration
async def test_a_nodes_record_is_read_by_the_nodes_word(agent):
    """An adapter only the node has is no fault: the home draws the line only where the node says so."""
    await park_ticks(agent)
    r = Session(id="ao-n", name="n", kind="interactive", adapter=GONE, dir="/w", host="web-1", state="idle")
    agent.remote["web-1"] = {r.id: r}
    (v,) = [v for v in agent._views() if v["name"] == "n"]
    assert cards.view(v)["adapter_missing"] is None
    assert not await agent._start_refused(r)
    r.adapter_missing = True
    (v,) = [v for v in agent._views() if v["name"] == "n"]
    assert cards.view(v)["adapter_missing"]["text"] == f"no {GONE} adapter on web-1"
    assert await agent._start_refused(r)
    assert [e for e in agent.person_inbox if e.to == [PERSON]] == []
