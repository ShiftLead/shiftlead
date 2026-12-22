"""TD-2591, design §6 *Suites at once*, §5 `scale.suites`, §4.5a *Settings page* **Hosts**, §4.7 `ao doctor`: the number
of full test suites a host runs at a time is `scale.suites.<host>`, else the host's own from the sessions' unit's
limits (the machine's where it sets none); the host agent writes it to the slots' `limit` file at its first tick, on a
Save, on a hand edit a tick reads and when the file is gone, so every suite's holder reads a change with no restart of
its own; the Settings page and `ao doctor` name the number, its default and what runs and waits."""

from __future__ import annotations

import importlib.util
import json
import os
import pwd
import time
import tomllib
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import settings as settings_mod
from sessionorc import suites
from sessionorc.client import AgentError, LocalClient
from shiftlead import doctor
from shiftlead.ui import settings_page as setmod

GB = 1 << 30


def _unit(root: Path, memory: str | None, cpu: str | None) -> Path:
    unit = root / suites.UNIT
    unit.mkdir(parents=True)
    if memory is not None:
        (unit / "memory.max").write_text(f"{memory}\n")
    if cpu is not None:
        (unit / "cpu.max").write_text(f"{cpu}\n")
    return root


# -- the host's own number --------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_default_reads_the_sessions_units_limits(tmp_path):
    got = suites.default(_unit(tmp_path, str(16 * GB), "800000 100000"), memory=64 * GB, cores=32)
    assert got["n"] == 2, "kmaster: 16 GB and eight cores — half of 16 over 3 is 2, 8 over 4 is 2"
    assert got["from"] == "half of 16 GB over 3 GB, 8 cores over 4, the sessions' unit's"
    assert got["unit_memory"] and got["unit_cores"]


@pytest.mark.unit
def test_the_default_falls_back_to_the_machine_where_the_unit_sets_none(tmp_path):
    got = suites.default(_unit(tmp_path, "max", "max 100000"), memory=64 * GB, cores=16)
    assert got["n"] == 4 and got["from"] == "half of 64 GB over 3 GB, 16 cores over 4"
    assert not got["unit_memory"] and not got["unit_cores"]
    assert suites.default(tmp_path / "no-cgroup", memory=64 * GB, cores=8)["n"] == 2, "no unit at all: the machine"
    # the smaller of the two, and never below one
    assert suites.default(_unit(tmp_path / "small", str(4 * GB), None), memory=64 * GB, cores=32)["n"] == 1
    assert suites.number(2 * GB, 2) == 1 and suites.number(None, None) == 1
    assert suites.number(64 * GB, 12) == 3


# -- the setting ------------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_scale_suites_is_a_whole_number_per_host():
    assert settings_mod.parse_scale({"suites": {"kmaster": 3}, "live": {"kmaster": 30}}) == {
        "live": {"kmaster": 30},
        "suites": {"kmaster": 3},
    }
    for bad in (0, -1, True, "2", 1.5):
        with pytest.raises(ValueError, match="whole number of test suites at once, 1 or more"):
            settings_mod.parse_scale({"suites": {"kmaster": bad}})
    with pytest.raises(ValueError, match="scale.suites is a mapping of host names"):
        settings_mod.parse_scale({"suites": 2})
    doc = {"scale": {"suites": {"kmaster": 3, "node": 0}}}
    assert settings_mod.scale(doc) == {"suites": {"kmaster": 3}}, "the reader drops a bad host and keeps the rest"
    assert settings_mod.suites_set(doc, "kmaster") == 3
    assert settings_mod.suites_set(doc, "node") is None and settings_mod.suites_set({}, "kmaster") is None


@pytest.mark.unit
def test_the_limit_file_is_written_whole_and_read_back(tmp_path):
    d = tmp_path / "suites"
    assert suites.read_limit(d) is None
    path = suites.write_limit(3, d)
    assert path.read_text() == "3\n" and suites.read_limit(d) == 3
    assert [p.name for p in d.iterdir()] == ["limit"], "no temp file left beside it"
    (d / "limit").write_text("0\n")
    assert suites.read_limit(d) is None, "not a number a holder takes"


# -- the host agent writes it for every holder ------------------------------------------------------------------------


def _suite_slot():
    """agent-cadence's own `suite_slot.py` from the pinned tree in the real home's cache (the suite runs under a temp
    `HOME`), or None where it is not there."""
    ref = tomllib.loads((Path(__file__).parent.parent / "docs" / "cadence.toml").read_text())["agent-cadence"]["ref"]
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    path = home / ".cache" / "agent-cadence" / "trees" / ref / "files" / "scripts" / "suite_slot.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_td2591_suite_slot", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def suite_dir(tmp_path, monkeypatch):
    """A slot directory of the test's own, set before the agent fixture starts its first tick."""
    d = tmp_path / "slots"
    monkeypatch.setenv("CADENCE_SUITE_DIR", str(d))
    return d


@pytest.mark.integration
async def test_a_change_reaches_every_holder_with_no_restart(suite_dir, agent):
    """The Done when: the first tick writes the host's own number; a Save writes the new one at once, before any tick;
    a hand edit is written on the next tick; a file gone is written again; a clear goes back to the host's own; and
    agent-cadence's own reader, the one every holder runs, reads each one with no restart of its own."""
    own = agent._suites_default["n"]
    await agent.tick()
    await park_ticks(agent)
    assert suites.read_limit(suite_dir) == own, "the first tick writes the host's own number"
    slot = _suite_slot()
    async with LocalClient() as person:
        got = await person.call("set_settings", scale={"suites": {agent.host: own + 2}})
        assert suites.read_limit(suite_dir) == own + 2, "a Save writes it at once, with no tick"
        assert got["scale"]["suites"] == {agent.host: own + 2}
        assert got["suites"]["n"] == own + 2 and got["suites"]["set"] == own + 2
        if slot is not None:
            assert slot.limit()[0] == own + 2, "a holder reads it in its own next look, no restart of its"
        # a hand edit of settings.yml is read on the next tick
        doc = settings_mod.load()
        doc["scale"]["suites"][agent.host] = 1
        settings_mod.save(doc)
        await agent.tick()
        assert suites.read_limit(suite_dir) == 1
        # a file gone is written again, as nothing else writes it
        (suite_dir / "limit").unlink()
        await agent.tick()
        assert suites.read_limit(suite_dir) == 1
        # another host's number is kept in the file but never written here (a node runs its own default)
        await person.call("set_settings", scale={"suites": {"elsewhere": 5}})
        assert suites.read_limit(suite_dir) == 1
        assert settings_mod.scale(settings_mod.load())["suites"] == {agent.host: 1, "elsewhere": 5}
        # a clear goes back to the host's own
        got = await person.call("set_settings", scale={"suites": {agent.host: None, "elsewhere": None}})
        assert suites.read_limit(suite_dir) == own and got["suites"]["set"] is None
        assert "suites" not in settings_mod.load()["scale"], "an emptied suites: is dropped, the rest of scale: kept"
        if slot is not None:
            assert slot.limit()[0] == own
        for bad, says in (
            ({"suites": {agent.host: 0}}, "1 or more"),
            ({"suites": {agent.host: "3"}}, "1 or more"),
            ({"live": {agent.host: 3}}, "scale.live by hand"),
            ({"suites": 3}, "scale.suites is"),
        ):
            with pytest.raises(AgentError, match=says):
                await person.call("set_settings", scale=bad)
        assert suites.read_limit(suite_dir) == own, "a refused write writes nothing"
    async with LocalClient(caller="ao-x") as session:
        with pytest.raises(AgentError):
            await session.call("set_settings", scale={"suites": {agent.host: 1}})


@pytest.mark.integration
async def test_a_node_writes_its_own_default_whatever_the_setting_names_for_its_host(suite_dir, agent):
    """TD-2996, §6 *Suites at once*: the home's setting is for its own host; a node runs its own default, even with a
    `settings.yml` that names a number for that very host."""
    await park_ticks(agent)
    own = agent._suites_default["n"]
    doc = settings_mod.load()
    doc.setdefault("scale", {})["suites"] = {agent.host: own + 3}
    settings_mod.save(doc)
    agent.mode = "node"
    try:
        agent._suites_keep()
        assert suites.read_limit(suite_dir) == own, "a node writes the host's own default, not the home's setting"
        reading = agent._suites_reading()
        assert reading["home"] is False and reading["n"] == own and reading["set"] is None
    finally:
        agent.mode = "home"
    agent._suites_keep()
    assert suites.read_limit(suite_dir) == own + 3, "the same file on the home is its setting"


@pytest.mark.unit
def test_only_the_live_home_or_a_named_directory_writes_the_limit(tmp_path, monkeypatch):
    """A scratch home shares the machine's real slot directory with the live home: it writes no number there."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CADENCE_SUITE_DIR", raising=False)
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "scratch"))
    assert not suites.writes_limit(), "a scratch home with no directory of its own"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / ".shiftlead"))
    assert suites.writes_limit(), "the default home is the live one"
    (tmp_path / "live").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "live")
    monkeypatch.setenv("HOME", str(tmp_path / "link"))
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "live" / ".shiftlead"))
    assert suites.writes_limit(), "the default path through a symlink is the default home"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "scratch"))
    monkeypatch.setenv("CADENCE_SUITE_DIR", str(tmp_path / "own"))
    assert suites.writes_limit(), "a scratch home that names its own directory writes there"


@pytest.fixture
def shared_dir(tmp_path, monkeypatch):
    """The machine's real slot directory as a scratch home sees it: no `CADENCE_SUITE_DIR`, the user's `~/.cache`
    (a temp `HOME` here), set before the agent fixture starts its first tick."""
    monkeypatch.delenv("CADENCE_SUITE_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    d = tmp_path / "user" / ".cache" / "agent-cadence" / "suites"
    assert suites.slot_dir() == d
    return d


@pytest.mark.integration
async def test_a_scratch_home_never_writes_the_machines_limit(shared_dir, agent):
    """Review of #5330: every scratch agent wrote its own default, or its scratch Save, over the live home's number in
    the shared directory. Neither a tick nor a Save writes there now; the reading says so, and doctor is *ok*."""
    await agent.tick()
    await park_ticks(agent)
    assert not (shared_dir / "limit").exists(), "a tick of a scratch home writes no limit"
    shared_dir.mkdir(parents=True)
    (shared_dir / "limit").write_text("4\n")  # the live home's number
    async with LocalClient() as person:
        got = await person.call("set_settings", scale={"suites": {agent.host: 1}})
        await agent.tick()
        assert suites.read_limit(shared_dir) == 4, "neither a Save nor a tick moves the live home's number"
        assert settings_mod.suites_set(settings_mod.load(), agent.host) == 1, "the Save is kept in the scratch file"
        reading = got["suites"]
    assert reading["writes"] is False and reading["written"] == 4
    [row] = doctor.suites(reading)
    assert row["verdict"] == "ok" and row["text"].endswith(doctor.NOT_WRITTEN)
    assert setmod.suites_card(reading)["writes"] is False


@pytest.mark.integration
async def test_the_settings_read_names_the_holders_and_the_waiters(suite_dir, agent):
    await park_ticks(agent)
    suite_dir.mkdir(exist_ok=True)
    me = {"pid": os.getpid(), "start": suites.proc_start(os.getpid())}
    since = time.time() - 240
    (suite_dir / "slot-0").write_text(
        json.dumps({**me, "sid": "s1", "repo": "shiftlead", "what": "PR 5021", "since": since})
    )
    (suite_dir / "slot-1").write_text(
        json.dumps({"pid": 1, "start": 1, "repo": "gone", "what": "main", "since": since})
    )
    short = "short of memory, 2.1 GB free of 4 needed"
    (suite_dir / f"wait-{os.getpid()}").write_text(
        json.dumps({**me, "repo": "samscrape", "what": "main", "since": since, "short": short})
    )
    async with LocalClient() as person:
        got = (await person.call("settings"))["suites"]
    assert got["home"] and got["host"] == agent.host and got["set"] is None
    assert [h["repo"] for h in got["holders"]] == ["shiftlead"], "a slot whose holder is no live process is free"
    assert [w["repo"] for w in got["waiters"]] == ["samscrape"]
    line = suites.line(got)
    assert f"{got['n']} at once, the host's own: half of" in line
    assert "running 1: shiftlead PR 5021, 4m" in line and f"waiting 1: samscrape main, 4m, {short}" in line
    card = setmod.suites_card(got)
    assert card["running"] == ["shiftlead PR 5021, 4m"] and card["waiting"] == [f"samscrape main, 4m, {short}"]
    assert card["set"] == "" and card["default"].startswith(f"{got['default']['n']} · half of")


@pytest.mark.unit
def test_a_waiter_refused_for_memory_is_named_with_its_numbers(tmp_path, monkeypatch):
    """TD-2892's Done when: a run refused a free second slot for memory, its wait file written by the pinned
    agent-cadence's own `take()` (its TD-308), is named with the numbers on the Hosts card and in `ao doctor`'s suites
    line; once every slot is held the same waiter is named alone."""
    from conftest import _suite_slot_module

    mod = _suite_slot_module()
    if mod is None or "short" not in Path(mod.__file__).read_text(encoding="utf-8"):
        pytest.skip("agent-cadence's suite_slot.py at the pin is not in the launcher's cache here")
    import fcntl

    d = tmp_path / "slots"
    d.mkdir()
    monkeypatch.setenv("CADENCE_SUITE_DIR", str(d))
    monkeypatch.delenv(mod.ENV_SLOT, raising=False)  # this pytest run's own slot is another directory's
    (d / "limit").write_text("2\n")
    short = "short of memory, 2.1 GB free of 4 needed"
    monkeypatch.setattr(mod, "room", lambda others: short)
    me = {"pid": os.getpid(), "start": suites.proc_start(os.getpid())}
    held = []

    def hold(i: int) -> None:
        fd = os.open(d / f"slot-{i}", os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.write(fd, json.dumps({**me, "repo": "shiftlead", "what": "PR 5021", "since": time.time()}).encode())
        held.append(fd)

    hold(0)  # slot-1 free: the take is refused it for memory
    seen: list[tuple[str, str, str]] = []

    def look(_secs: float) -> None:
        reading = _reading(holders=suites.holders(d), waiters=suites.waiters(d))
        [row] = doctor.suites(reading)
        seen.append((row["text"], setmod.suites_card(reading)["waiting"][0], suites.line(reading)))
        if len(seen) == 1:
            hold(1)  # now every slot is held: the wait is for a slot, no `short`
            return
        raise KeyboardInterrupt

    try:
        with pytest.raises(KeyboardInterrupt):
            mod.take("main", repo="samscrape", say=lambda _line: None, sleep=look)
    finally:
        for fd in held:
            os.close(fd)
    (memory_text, memory_card, _), (slot_text, slot_card, slot_line) = seen
    assert memory_card == f"samscrape main, 0m, {short}"
    assert memory_text.endswith(f"· waiting 1: samscrape main, 0m, {short}")
    assert slot_card == "samscrape main, 0m" and slot_line.endswith("· waiting 1: samscrape main, 0m")
    assert "short" not in slot_text
    assert not list(d.glob("wait-*")), "the wait file goes with the wait"


# -- ao doctor and the page -------------------------------------------------------------------------------------------


def _reading(**over):
    return {
        "host": "kmaster",
        "home": True,
        "n": 2,
        "set": None,
        "written": 2,
        "dir": "/x/suites",
        "writes": True,
        "default": {"n": 2, "from": "half of 16 GB over 3 GB, 8 cores over 4, the sessions' unit's"},
        "holders": [],
        "waiters": [],
        **over,
    }


@pytest.mark.unit
def test_doctor_draws_the_pages_line():
    assert "suites" in doctor.CHECKS and doctor.CHECKS.index("suites") == doctor.CHECKS.index("nodes") + 1
    [row] = doctor.suites(_reading())
    assert (row["verdict"], row["text"]) == (
        "ok",
        "suites — 2 at once, the host's own: half of 16 GB over 3 GB, 8 cores over 4, the sessions' unit's"
        " · none running · none waiting",
    )
    [row] = doctor.suites(_reading(n=3, set=3, written=3))
    assert row["text"].startswith("suites — 3 at once, set ·")
    [row] = doctor.suites(_reading(written=None))
    assert row["verdict"] == "warning" and "the limit file in /x/suites does not hold it" in row["text"]
    [row] = doctor.suites(None)
    assert row["verdict"] == "warning" and "predates" in row["text"]


@pytest.mark.unit
def test_the_card_is_the_homes_alone_and_its_field_takes_a_whole_number():
    assert setmod.suites_card(_reading(home=False)) is None, "a node's card has no field: it runs its own default"
    assert setmod.suites_card(None) is None
    card = setmod.suites_card(_reading(n=3, set=3))
    assert card["set"] == "3" and card["default_n"] == "2" and card["host"] == "kmaster"
    assert setmod.suites_body("") is None and setmod.suites_body(" 3 ") == 3
    for bad in ("0", "two", "-1", "1.5"):
        with pytest.raises(ValueError, match="whole number, 1 or more"):
            setmod.suites_body(bad)


@pytest.fixture
def client(subprocess_agent):
    from fastapi.testclient import TestClient

    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.mark.integration
def test_the_page_draws_the_field_and_its_save_writes_the_setting(client):
    page = client.get("/settings").text
    assert 'data-section="suites"' in page and "suites at once" in page
    assert "the host's own:" in page and ("none running" in page or "running " in page)
    # another host's name: the shared slot directory of this run is never moved by the test
    r = client.post("/api/settings/suites", json={"host": "elsewhere", "suites": "4"})
    assert r.status_code == 200, r.text
    assert settings_mod.suites_set(settings_mod.load(), "elsewhere") == 4
    r = client.post("/api/settings/suites", json={"host": "elsewhere", "suites": "none"})
    assert r.status_code == 400 and "whole number, 1 or more" in r.text
    r = client.post("/api/settings/suites", json={"host": "elsewhere", "suites": ""})
    assert r.status_code == 200 and settings_mod.suites_set(settings_mod.load(), "elsewhere") is None
