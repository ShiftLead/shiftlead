"""TD-2973, design §4.9e *A stage's `prompts` rides the record and its launch record*, §4.9c, §4.2a *On a switched
home the word is a flow seat's*: on a switched home a flow stage's or audit's `prompts: ask | all` launches its session
keeping its prompts. The launch gives `create` the word as `permission_prompts`, the record and its launch record hold
it, so a restart, a login move and a resume (under any name, and on a node, then a restart) launch it asking too; a
stage with none launches as before, and the adapters read the word in the profile's place."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import yaml
from conftest import park_ticks

from sessionorc import adapters, paths, teamstore
from sessionorc.adapters import LaunchSpec
from sessionorc.agent_common import LAUNCH_KEYS, RpcError, permission_word
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import HOME_OWNED, Session
from shiftlead import flow3, stage_audit_start, stage_start, stage_tick
from shiftlead.adapters.claude_code import ASKING_ARGS, SKIP_FLAG, ClaudeCodeAdapter

ORDER = ["hookstub:first", "hookstub:second"]
LOGINS = """logins:
  hookstub:first: {folder: /c/first, account: acct-1}
  hookstub:second: {folder: /c/second, account: acct-2}
accounts: {}
forgotten: {}
"""


def _flow(name: str) -> dict:
    return yaml.safe_load((flow3.PACKAGE_DIR / name / flow3.FILE).read_text(encoding="utf-8"))


# -- the flow's key -----------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_a_stage_and_an_audit_take_prompts_and_any_other_word_is_a_problem():
    doc = _flow("design-wise")
    doc["stages"][4]["prompts"] = "all"
    doc["audits"][0]["prompts"] = "ask"
    assert flow3.check_text(yaml.safe_dump(doc), place="package").problems == []
    doc["stages"][4]["prompts"] = "always"
    doc["audits"][0]["prompts"] = True
    problems = flow3.check_text(yaml.safe_dump(doc), place="package").problems
    assert any(p.startswith("Build: `prompts` is one of skip, ask, all, not 'always'") for p in problems), problems
    assert any(p.startswith("Docs audit: `prompts` is one of skip, ask, all, not True") for p in problems), problems
    assert flow3.prompts_of({"prompts": "skip"}) is None and flow3.prompts_of({}) is None
    assert flow3.prompts_of({"prompts": "all"}) == "all"


@pytest.mark.unit
def test_the_packages_flows_set_no_prompts():
    for name in flow3.BUILTIN:
        doc = _flow(name)
        assert not [x for x in (*doc["stages"], *(doc.get("audits") or ())) if "prompts" in x], name


# -- the launch ---------------------------------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from shiftlead import teams

    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    monkeypatch.setattr(stage_start, "team_started", lambda *_a: True)
    (tmp_path / ".shiftlead.yml").write_text("{}\n")
    org = SimpleNamespace(
        checkout=lambda _repo, _host: str(tmp_path),
        roles={},
        project_of=lambda repo: repo,
        checkouts={"r": str(tmp_path)},
    )
    return org, SimpleNamespace(name="t", repo="r", members=[])


def _shown(*, switched: bool = True) -> dict:
    now = {"state": "usable", "login": "claude-code:main"}
    return {
        "switched": switched,
        "flow": {"stages": [{"key": "build", "now": now}]},
        "audits": [{"name": "Docs audit", "now": now}],
        "logins": [{"login": "claude-code:main"}],
    }


def _create(world, got, shown) -> dict:
    org, team = world
    calls: list[tuple[str, dict]] = []

    def call(method, **kw):
        calls.append((method, kw))
        return {"name_check": {"verdict": "free"}, "team_show": shown}.get(method, {"id": "new"})

    assert stage_start.start(call, org, team, got) == {"id": "new"}
    return next(kw for m, kw in calls if m == "create")


def _stage(world, word: str | None, host: str = "h"):
    org, team = world
    doc = _flow("build")
    if word:
        doc["stages"][0]["prompts"] = word
    return stage_start.launch(org, team, doc, "build", stage_start.Work("TD-7"), host=host, here="h")


@pytest.mark.unit
@pytest.mark.parametrize("word", ["ask", "all"])
def test_a_stage_on_a_login_or_a_node_gives_create_its_word(world, word):
    assert _create(world, _stage(world, word), _shown())["permission_prompts"] == word
    node = _create(world, _stage(world, word, host="n"), _shown())
    assert node["permission_prompts"] == word and "login" not in node, "the node picks; the word rides the call"


@pytest.mark.unit
def test_a_stage_with_none_or_skip_and_a_team_not_switched_give_none(world):
    for word in (None, "skip"):
        assert "permission_prompts" not in _create(world, _stage(world, word), _shown())
    assert "permission_prompts" not in _create(world, _stage(world, "all"), _shown(switched=False)), (
        "a host not switched over refuses the word: the profile's stands"
    )


@pytest.mark.unit
def test_an_audits_run_gives_create_its_word(world):
    org, team = world
    doc = _flow("design-wise")
    doc["audits"][0]["prompts"] = "all"
    got = stage_audit_start.launch(org, team, doc, "Docs audit", host="h", here="h")
    assert got.prompts == "all" and _create(world, got, _shown())["permission_prompts"] == "all"


@pytest.mark.unit
def test_a_jobs_launch_carries_no_word():
    """A built-in set's job, the director and every other launch is no flow stage, so none has `prompts` (§4.9d)."""
    assert stage_start.StageLaunch.__dataclass_fields__["prompts"].default is None


# -- create -------------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_word_is_home_owned_and_the_launch_record_keeps_it():
    assert "permission_prompts" in HOME_OWNED and "permission_prompts" in LAUNCH_KEYS
    assert Session(id="a", name="a", kind="claude", adapter="x", dir="/").permission_prompts is None
    assert permission_word(None, False) is None and permission_word("all", True) == "all"
    with pytest.raises(RpcError, match="ask or all, not 'skip'"):
        permission_word("skip", True)
    with pytest.raises(RpcError, match="still reads profiles.yml"):
        permission_word("ask", False)


@pytest.fixture
def launched(hookstub, monkeypatch):
    """The stub adapter's launch, recording what each was handed."""
    seen: list[dict] = []

    def launch(*, profile, resume, prompt, unattended, cwd, name="", **kw):
        seen.append({"profile": profile, "resume": resume, **kw})
        return LaunchSpec(argv=["bash", "--norc"])

    monkeypatch.setattr(hookstub, "launch", launch)
    return seen


def _params(tmp_path: Path, name: str, **kw) -> dict:
    (tmp_path / name).mkdir(exist_ok=True)
    return {"name": name, "dir": str(tmp_path / name), "adapter": "hookstub", "unattended": True, **kw}


def _launch_record(address: str) -> dict:
    return json.loads((paths.launch_dir() / f"{address}.json").read_text())


async def test_create_refuses_another_word_making_nothing(agent, tmp_path, launched):
    await park_ticks(agent)
    async with LocalClient() as person:
        (paths.home() / "logins.yml").write_text(LOGINS)
        with pytest.raises(AgentError, match="ask or all, not 'sometimes'"):
            await person.call("create", **_params(tmp_path, "w", login="first", permission_prompts="sometimes"))
    assert not launched and not agent.sessions


@pytest.mark.first_shape
async def test_create_refuses_the_word_on_a_host_not_switched_making_nothing(agent, tmp_path, launched):
    await park_ticks(agent)
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="still reads profiles.yml"):
            await person.call("create", **_params(tmp_path, "w", permission_prompts="all"))
    assert not launched and not agent.sessions


async def test_a_stage_launch_on_a_login_holds_its_word_and_hands_it_to_the_adapter(agent, tmp_path, launched):
    await park_ticks(agent)
    (paths.home() / "logins.yml").write_text(LOGINS)
    async with LocalClient() as person:
        on = dict(login="first", seat_model="opus", login_list=ORDER, supervised=True, team="t")
        sid = (await person.call("create", **_params(tmp_path, "build-td-1", **on, permission_prompts="all")))["id"]
        plain = (await person.call("create", **_params(tmp_path, "build-td-2", **on)))["id"]
    s = agent.sessions[sid]
    assert (s.permission_prompts, s.profile) == ("all", "first"), "beside the login's profile name, never refused"
    assert launched[0] == {"profile": "first", "resume": None, "model": "opus", "permission_prompts": "all"}
    assert _launch_record(sid)["permission_prompts"] == "all"
    assert agent._read_launch(sid)["permission_prompts"] == "all", "a restart replays it"
    assert agent.sessions[plain].permission_prompts is None and "permission_prompts" not in launched[1]
    assert "permission_prompts" not in _launch_record(plain)


@pytest.mark.parametrize("other_name", [False, True], ids=["own-name", "another-name"])
async def test_a_resume_with_no_word_carries_the_conversations(agent, tmp_path, launched, other_name):
    await park_ticks(agent)
    (paths.home() / "logins.yml").write_text(LOGINS)
    async with LocalClient() as person:
        made = await person.call(
            "create",
            **_params(tmp_path, "build-td-1", login="first", supervised=True, team="t", permission_prompts="all"),
        )
        await person.call("hook", session=made["id"], adapter_id="cc-stage")
        await person.call("kill", id=made["id"])
        name = "elsewhere" if other_name else "build-td-1"
        # the UI's Resume and `ao new --resume`: no word, unattended
        new = await person.call("create", **_params(tmp_path, name, login="first", resume="cc-stage"))
        assert agent.sessions[new["id"]].permission_prompts == "all"
        assert launched[-1]["resume"] == "cc-stage" and launched[-1]["permission_prompts"] == "all"
        assert _launch_record(new["id"])["permission_prompts"] == "all", "every later replay asks too"
        await person.call("kill", id=new["id"])
        again = await person.call(
            "create", **_params(tmp_path, name, login="first", resume="cc-stage", permission_prompts="ask")
        )
        assert agent.sessions[again["id"]].permission_prompts == "ask", "a word the call gives wins"
        await person.call("kill", id=again["id"])


async def test_a_login_move_relaunches_with_the_word(agent, tmp_path, launched, monkeypatch):
    await park_ticks(agent)
    (paths.home() / "logins.yml").write_text(LOGINS)
    rows = {
        "hookstub:first": {"state": "limited", "account": "acct-1", "models": ["opus"], "at_reserve": False},
        "hookstub:second": {"state": "signed_in", "account": "acct-2", "models": ["opus"], "at_reserve": False},
    }
    monkeypatch.setattr(agent, "_tools_fresh", AsyncMock(return_value={"tools": []}))
    monkeypatch.setattr(agent, "rpc_gate", AsyncMock(return_value={"accounts": {}}))
    monkeypatch.setattr(teamstore, "login_rows", lambda *a, **kw: rows)
    monkeypatch.setattr(adapters, "handoff_of", lambda ad, path: None)
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                **_params(
                    tmp_path,
                    "build-td-1",
                    login="first",
                    seat_model="opus",
                    login_list=ORDER,
                    supervised=True,
                    team="t",
                    prompt="the stage's words",
                    permission_prompts="all",
                ),
            )
        )["id"]
    agent.sessions[sid].state = "limited"
    await agent._login_moves(datetime.now(UTC))
    new = agent.sessions[sid]
    assert new.login == "hookstub:second" and new.permission_prompts == "all"
    assert launched[-1]["profile"] == "second" and launched[-1]["permission_prompts"] == "all"


async def test_a_nodes_login_move_replays_the_word(agent, monkeypatch):
    """`_take_login_move` at the home replays the node session's launch record, whose word stands beside the new
    login and the empty profile."""
    await park_ticks(agent)
    s = Session(id="ao-build", name="build", kind="claude", adapter="hookstub", dir="/w", state="limited")
    s.host, s.supervised, s.unattended, s.team = "laptop", True, True, "t"
    s.login, s.seat_model, s.login_list, s.permission_prompts = "hookstub:first", "opus", list(ORDER), "all"
    agent.remote["laptop"] = {s.id: s}
    paths.launch_dir().mkdir(parents=True, exist_ok=True)
    launch = {"name": "build", "dir": "/w", "adapter": "hookstub", "profile": "", "prompt": "the stage's words"}
    launch |= {"unattended": True, "team": "t", "seat_model": "opus", "login_list": ORDER, "permission_prompts": "all"}
    (paths.launch_dir() / "ao-build@laptop.json").write_text(json.dumps(launch))
    creates: list[dict] = []

    async def route(method, params, caller, host):
        if method == "close":
            s.state = "closed"
            return s.view()
        creates.append(params)
        new = Session(id="ao-build", name="build", kind="claude", adapter="hookstub", dir="/w", state="working")
        new.host, new.login = "laptop", params["login"]
        agent.remote["laptop"]["ao-build"] = new
        return {"id": "ao-build@laptop"}

    monkeypatch.setattr(agent, "_route_act", route)
    got = await agent._take_login_move("laptop", {"id": "ao-build", "to": "hookstub:second", "handoff": ""})
    assert got == {"moved": True}
    got = creates[0]
    assert (got["login"], got["profile"], got["permission_prompts"]) == ("hookstub:second", "", "all")


async def test_a_resume_on_a_node_writes_the_replicas_word_into_the_homes_launch_record(agent):
    """§4.9e: the node's `create` carries the word on a resume, and the home writes its launch record from the call's
    params, which hold none: the replica's word goes in, so a restart (a replay with no resume) still asks."""
    from test_link import record

    class _Node:
        """A node's link that takes a Resume's create and answers with the replica it made."""

        def __init__(self, replica: dict):
            self.replica = replica

        async def request(self, method, timeout=None, **params):
            return {"record": self.replica}

    await park_ticks(agent)
    agent._link_muxes["laptop"] = _Node(record(name="b", supervised=True, unattended=True, permission_prompts="all"))
    try:
        await agent._route_act("create", {"name": "b", "dir": "/tmp/x", "resume": "cc-stage"}, None, "laptop")
        made = json.loads((paths.launch_dir() / "ao-x-w@laptop.json").read_text())
        assert made["permission_prompts"] == "all" and "resume" not in made
    finally:
        del agent._link_muxes["laptop"]


# -- the adapters -------------------------------------------------------------------------------------------------


@pytest.fixture
def login_home(tmp_path, monkeypatch) -> Path:
    """A switched home whose `logins.yml` holds `<tool>:grind` with a folder of its own, and the launch's directory."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    (tmp_path / "w").mkdir()
    return tmp_path


def _logins(t: Path, tool: str) -> None:
    (t / "home" / "logins.yml").write_text("logins:\n  " + tool + ":grind: {folder: " + str(t / "cfg") + "}\n")


@pytest.mark.unit
def test_claude_codes_launch_reads_the_word_in_the_logins_profiles_place(login_home):
    _logins(login_home, "claude-code")
    ad = ClaudeCodeAdapter(binary="claude")
    kw = {"profile": "grind", "resume": None, "prompt": None, "unattended": True, "cwd": login_home / "w"}
    skip, ask, every = (ad.launch(**kw, **({"permission_prompts": w} if w else {})) for w in (None, "ask", "all"))
    assert SKIP_FLAG in skip.argv and ASKING_ARGS[0] not in skip.argv, "none: as today"
    assert SKIP_FLAG not in ask.argv and ASKING_ARGS[0] not in ask.argv, "ask: the tool's own mode"
    assert SKIP_FLAG not in every.argv and every.argv[every.argv.index(ASKING_ARGS[0]) + 1] == ASKING_ARGS[1]


@pytest.mark.unit
def test_geminis_launch_drops_yolo_under_the_word(login_home, monkeypatch):
    from test_gemini_adapter import rooted

    from shiftlead.adapters import gemini

    _logins(login_home, "gemini")
    machine = login_home / "etc" / "gemini-settings.json"
    monkeypatch.setattr(gemini, "MACHINE_LAYER", machine)
    monkeypatch.setattr(gemini, "_lstat", rooted())
    machine.parent.mkdir()
    machine.write_text(gemini.write_layer().read_text())
    ad = gemini.GeminiAdapter(binary="/opt/gemini")
    kw = {"profile": "grind", "resume": None, "prompt": None, "unattended": True, "cwd": login_home / "w"}
    assert "yolo" in ad.launch(**kw).argv
    assert "yolo" not in ad.launch(**kw, permission_prompts="all").argv


@pytest.mark.unit
def test_groks_launch_drops_always_approve_and_asks_under_all(login_home, monkeypatch):
    from shiftlead.adapters import grok

    _logins(login_home, "grok")
    binary = login_home / "bin" / "grok"
    binary.parent.mkdir()
    binary.write_text("#!/bin/sh\n")
    (login_home / "person").mkdir()
    monkeypatch.setattr(grok, "PERSON_HOME", login_home / "person")
    monkeypatch.setattr(grok, "MANAGED_SETTINGS", login_home / "etc" / "managed-settings.json")
    ad = grok.GrokAdapter(binary=str(binary), hook_cmd="/venv/bin/shiftlead-hook")
    kw = {"profile": "grind", "resume": None, "prompt": None, "unattended": True, "cwd": login_home / "w"}
    assert "--always-approve" in ad.launch(**kw).argv
    every = ad.launch(**kw, permission_prompts="all").argv
    assert "--always-approve" not in every and all(a in every for a in grok.ASKING_ARGS)
    (login_home / "etc").mkdir()
    (login_home / "etc" / "managed-settings.json").write_text(json.dumps({"defaultMode": "auto"}))
    with pytest.raises(ValueError, match="not asking as permission_prompts: all says"):
        ad.launch(**kw, permission_prompts="all")


# -- Grok's doctor notes on a switched host -----------------------------------------------------------------------


def _flow_with(word: str | None) -> str:
    doc = _flow("build")
    if word:
        doc["stages"][0]["prompts"] = word
    doc["name"] = "mine"
    return yaml.safe_dump(doc)


@pytest.mark.unit
@pytest.mark.parametrize(("word", "listed", "noted"), [("all", True, True), ("all", False, False), (None, True, False)])
def test_groks_doctor_notes_a_login_a_prompts_all_flows_team_lists(login_home, monkeypatch, word, listed, noted):
    from shiftlead.adapters import grok

    _logins(login_home, "grok")
    (login_home / "person").mkdir()
    monkeypatch.setattr(grok, "PERSON_HOME", login_home / "person")
    managed = login_home / "etc" / "managed-settings.json"
    managed.parent.mkdir()
    managed.write_text(json.dumps({"defaultMode": "auto"}))
    monkeypatch.setattr(grok, "MANAGED_SETTINGS", managed)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("GROK_CODE_XAI_API_KEY", raising=False)
    (login_home / "home" / "flows" / "mine").mkdir(parents=True)
    (login_home / "home" / "flows" / "mine" / flow3.FILE).write_text(_flow_with(word))
    lists = ["grok:grind"] if listed else ["claude-code:main"]
    settings = {"cut_over": "2026-11-29", "teams": {"t": {"repo": "r", "flow": "mine", "logins": lists}}}
    (login_home / "home" / "settings.yml").write_text(yaml.safe_dump(settings))
    assert stage_tick.login_prompts("grok:grind", roots=()) == ({"all"} if word and listed else set())
    row = {r["profile"]: r for r in grok.GrokAdapter(binary="/nowhere/grok").doctor_profiles()}["grind"]
    assert ("every unattended launch is refused" in row.get("note", "")) is noted
