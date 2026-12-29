"""TD-2463: `ao team --skill` on a switched home. Its Part A is followed step by step through the home's own writes —
**+ New team**, the login list, **Start** — on a home past the cut-over, and ends with a started team, whose head reads
*running*. The first shape's road, a definition and `ao team start`, is refused there by the words the recipe quotes."""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from homes_stub import NoHomes

from sessionorc import settings as settings_mod
from sessionorc import teamstore as ts
from sessionorc.agent_common import RpcError
from sessionorc.agent_ops import OpsMixin
from sessionorc.agent_settings import SettingsMixin
from shiftlead import cli, flow3, stage_start, teams
from shiftlead.cli import team_skill_text


def _part_a() -> str:
    text = team_skill_text()
    return text[text.index("# Part A — a switched home") : text.index("# Part B — a home not yet switched")]


class _Home(NoHomes, OpsMixin, SettingsMixin):
    """The mixin's team writes on a scratch `SHIFTLEAD_HOME`, its pushes, commit and caller graph stubbed."""

    def __init__(self):
        self._bg = set()
        self._host_rec = {}
        self.host_store = SimpleNamespace(save=lambda rec: None)
        self.readings: dict = {}  # the `repos` RPC's readings, by checkout

    @property
    def _repos(self):  # the home's repo facts, which the `repos` RPC serves
        return self.readings

    async def rpc_repos(self, omit=None):
        return self.readings

    async def rpc_tools(self):  # the login A1 signed in, which A4's list may name (TD-3001)
        return {"tools": [{"adapter": "claude-code", "logins": [{"name": "default"}]}]}

    def _graph(self):
        return {}

    async def _push_settings(self):
        pass

    async def _push_changes(self):
        pass

    async def _commit_defs(self, message, files):
        pass


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    settings_mod.save({"cut_over": "2026-11-29"})  # switched, and no team yet
    body = SimpleNamespace(new_refusal=lambda **_: None)
    monkeypatch.setattr("sessionorc.agent_settings.home_call", lambda name: body)
    monkeypatch.setattr(
        "sessionorc.agent_settings.hosts.local_host", lambda: SimpleNamespace(name="home", repos=lambda: ["/x/r"])
    )
    return _Home()


def test_part_a_names_its_steps_in_the_order_the_home_needs_them():
    part = _part_a()
    steps = re.findall(r"^## (A\d)\. ", part, flags=re.M)
    assert steps == [f"A{n}" for n in range(1, 9)]
    order = ["**+ Add login**", "**+ New team**", "**Add a login**", "ao team start <team>", "ao team show <team>"]
    at = [part.index(w) for w in order]
    assert at == sorted(at), order
    # what the person alone does is said, and where the first shape's file would go, it says nothing goes
    assert "**the person's own act**" in part and "refused to a session" in part
    assert "**nothing of a team goes in `org.yml` or a repo's\nfile.**" in part
    assert "the built-in `build` chosen" in part and "*running*" in part


def test_following_part_a_on_a_switched_home_ends_with_a_started_team(home):
    """The Done when: + New team with the form's default flow, a login added, Start — and the head reads running."""
    part = _part_a()
    flow = re.search(r"the built-in `(\w[\w-]*)` chosen", part).group(1)

    async def go():
        made = await home.rpc_team_new(name="r-build", repo="r", flow=flow)  # A3
        doc = settings_mod.load()
        assert doc["teams"]["r-build"] == {"repo": "r", "host": "home", "flow": "build", "logins": []}
        assert not ts.started(home._host_rec.get("teams"), "r-build"), "made stopped"
        await home.rpc_team_set(team="r-build", logins=["claude-code:default"], version=made["version"])  # A4
        got = await home.rpc_team_mark(team="r-build", started=True)  # A7: Start, or `ao team start`
        assert got["change"] == "r-build started"
        assert ts.started(home._host_rec["teams"], "r-build")
        assert home._team_head("r-build", settings_mod.load())["word"] == "running"
        stop = await home.rpc_team_mark(team="r-build", started=False)  # A8: Wind down, or `ao team stop`
        assert stop["change"] == "r-build wound down"

    asyncio.run(go())


def test_the_first_shapes_road_is_refused_on_a_switched_home_as_the_recipe_says(home):
    """A team only a definition holds is no switched team: `ao team start` (team_mark) refuses it by the words the
    recipe quotes, so a reader on a switched home is sent to Part A and never left with a team that will not start."""
    doc = settings_mod.load()
    doc["teams"] = {"cm-grind": {"reserve": 5}}  # a running setting alone: what a definition's team leaves here
    settings_mod.save(copy.deepcopy(doc))
    with pytest.raises(RpcError, match="no switched team 'cm-grind'"):
        asyncio.run(home.rpc_team_mark(team="cm-grind", started=True))
    text = team_skill_text()
    assert "answers *no switched team*" in text[: text.index("## 0. Before anything")]
    assert "**This part holds only while the home's `settings.yml` has no `cut_over:`.**" in text


def test_a_second_team_undeclared_in_its_ledger_is_refused_its_start_as_the_recipe_says(home):
    """TD-2670 (review of #5148): a repo's second switched team whose name the repo's ledger `Fields:` line does not
    declare is refused its Start, by `team_mark` (the page's Start and `ao team start` alike), naming the line to
    merge; once the ledger declares it, Start passes. A ledger not read passes, and a repo's first team needs none."""

    async def go():
        for name in ("r-build", "r-two"):  # one repo, two teams
            made = await home.rpc_team_new(name=name, repo="r", flow="build")
            await home.rpc_team_set(team=name, logins=["claude-code:default"], version=made["version"])
        assert (await home.rpc_team_mark(team="r-two", started=True))["change"] == "r-two started", "no reading passes"
        await home.rpc_team_mark(team="r-two", started=False)
        home.readings = {"/x/r": {"name": "r", "ledger": {"declared_teams": ["r-build"]}}}
        with pytest.raises(RpcError) as e:
            await home.rpc_team_mark(team="r-two", started=True)
        assert str(e.value) == (
            "r-two: undeclared in r's ledger, so its Start is refused. "
            "A pull request to that repo's ledger writes on its Fields: line: Team = r-build | r-two"
        )
        assert not ts.started(home._host_rec["teams"], "r-two"), "a refused Start writes no mark"
        assert (await home.rpc_team_mark(team="r-build", started=True))["change"] == "r-build started"
        home.readings["/x/r"]["ledger"]["declared_teams"] = ["r-build", "R-Two"]  # compared case-folded
        assert (await home.rpc_team_mark(team="r-two", started=True))["change"] == "r-two started"

    asyncio.run(go())
    part = " ".join(_part_a().split())
    assert "warning, not a refusal" not in part and "are wrong" not in part
    assert "**its Start is refused**" in part and "the page draws **Start** disabled" in part
    assert "before pressing **Start**" in part
    text = " ".join(team_skill_text().split())
    ready = text[text.index("## 0b. Is the repo ready?") : text.index("# Part A — a switched home")]
    assert "**Before the switch-over** an unserved repo gets no team" in ready
    assert "nothing refuses it" not in ready and "TD-2671" not in ready


def test_a_team_on_an_unserved_repo_is_made_and_refused_its_start_as_step_0b_says(home):
    """TD-2936: **+ New team** makes it, Start is refused naming the lack in §5's words, and passes once served."""
    lack = "unserved: no gate (no scripts/check_cadence.py) — `ao repo add /x/r --adopt`"

    async def go():
        home.readings = {
            "/x/r": {"name": "r", "seams": {"serve": {"ok": False, "lacks": [{"key": "gate", "words": lack}]}}}
        }
        made = await home.rpc_team_new(name="r-build", repo="r", flow="build")
        await home.rpc_team_set(team="r-build", logins=["claude-code:default"], version=made["version"])
        with pytest.raises(RpcError) as e:
            await home.rpc_team_mark(team="r-build", started=True)
        assert str(e.value) == f"r-build: r is {lack} (design §5 The seams)"
        home.readings["/x/r"]["seams"]["serve"] = {"ok": True, "lacks": []}
        assert (await home.rpc_team_mark(team="r-build", started=True))["change"] == "r-build started"

    asyncio.run(go())
    text = " ".join(team_skill_text().split())
    ready = text[text.index("## 0b. Is the repo ready?") : text.index("# Part A — a switched home")]
    assert "**On a switched home it is made but not started**" in ready
    assert "the schedule's start at a reset are refused for it" in ready and "merges nothing" in ready
    assert "refuses its Start until the repo is served" in text and "makes and starts a team on an unserved" not in text


def test_the_recipe_says_a_stage_reads_the_checkout_and_a_leftover_org_team():
    """Review of #5148: a stage's supplement comes from the registered checkout's files on disk, and an `org.yml` team
    of the same name lends its member lines' brief (`stage_start.launch`, `org.with_switched`) — never its profile
    (`test_a_leftover_org_teams_profile_reaches_no_switched_session` holds the code to that)."""
    part = " ".join(_part_a().split())
    assert "as they stand on its host's disk" in part and "until that checkout holds it" in part
    assert "in place of `roles.<role>.brief`" in part
    assert "Its `profile:` reaches no session" in part and "stops the stage's start" in part
    assert "`brief` and `profile`" not in " ".join(team_skill_text().split())


@pytest.fixture
def leftover(tmp_path, monkeypatch):
    """A switched team `t` on repo `r`, and an `org.yml` team of the same name whose grinder line names a profile."""
    monkeypatch.setattr(teams, "_person", lambda *_a: ([], False))
    (tmp_path / ".shiftlead.yml").write_text("{}\n")
    org = SimpleNamespace(
        checkout=lambda _repo, _host: str(tmp_path),
        roles={},
        project_of=lambda repo: repo,
        checkouts={"r": str(tmp_path)},
    )
    line = SimpleNamespace(role="grinder", brief=None, profile="grind")
    return org, SimpleNamespace(name="t", repo="r", members=[line])


def test_a_leftover_org_teams_profile_reaches_no_switched_session(leftover, monkeypatch):
    """Review of #5148: the line's profile is set on the launch, but the create a switched team sends is the login's —
    profile empty, the adapter the login's — so the recipe says only the brief is lent; a profile there that is not
    declared, or runs a shell, still stops the start (A6)."""
    org, team = leftover
    monkeypatch.setattr(teams.profiles, "get", lambda _n: SimpleNamespace(adapter="claude-code"))
    doc = yaml.safe_load((flow3.PACKAGE_DIR / "build" / flow3.FILE).read_text(encoding="utf-8"))
    got = stage_start.launch(org, team, doc, "build", stage_start.Work("TD-7"), host="h", here="h")
    assert got.launch.profile == "grind"
    monkeypatch.setattr(stage_start, "team_started", lambda *_a: True)
    shown = {
        "switched": True,
        "flow": {"stages": [{"key": "build", "now": {"state": "usable", "login": "gemini:g"}}]},
        "logins": [{"login": "gemini:g"}],
    }
    calls: list[tuple[str, dict]] = []

    def call(method, **kw):
        calls.append((method, kw))
        return {"name_check": {"verdict": "free"}, "team_show": shown}.get(method, {"id": "new"})

    assert stage_start.start(call, org, team, got) == {"id": "new"}
    create = dict(calls)["create"]
    assert (create["profile"], create["login"], create["adapter"]) == ("", "gemini:g", "gemini")
    monkeypatch.setattr(teams.profiles, "get", lambda _n: (_ for _ in ()).throw(KeyError("no profile grind")))
    with pytest.raises(teams.TeamError, match="no profile grind"):
        stage_start.launch(org, team, doc, "build", stage_start.Work("TD-7"), host="h", here="h")


def test_the_recipe_reads_the_logins_from_the_json(monkeypatch, capsys):
    """Review of #5148: the recipe reads the logins from `tools[].logins` of `ao --json tools`, which is what A1 and the
    agent rules give. Plain `ao tools` draws them as the page's login tree since TD-2465 (§4.2b), text for a person,
    so the recipe still parses the JSON."""
    login = {"name": "spare-login", "account": "claude-code:acct", "state": "signed_in"}
    tool = {"adapter": "claude-code", "label": "Claude", "binary": "/bin/claude", "version": "2.0", "found": []}
    tool |= {"logins": [login], "accounts": [{"key": "claude-code:acct", "models": {"families": ["opus"]}}]}
    r = {"host": "home", "read_at": "", "tools": [tool], "not_ready": []}
    monkeypatch.setattr(cli, "call_sync", lambda *_a, **_k: r)
    cli.cmd_tools(argparse.Namespace(json=False, action=None))
    assert "spare-login" in capsys.readouterr().out  # the login tree (TD-2465), for a person to read
    cli.cmd_tools(argparse.Namespace(json=True, action=None))
    assert json.loads(capsys.readouterr().out)["tools"][0]["logins"][0]["name"] == "spare-login"
    text = " ".join(team_skill_text().split())
    assert "ao tools #" not in text and "A login is one `ao tools` lists" not in text
    assert "ao --json tools # tools[].logins" in text and "`claude-code:default`" in text
    assert "A login is one `ao --json tools` lists under `tools[].logins`" in text
    assert "`ao --json tools` (its `tools[].logins`, A1) the logins" in text


def test_the_recipe_names_what_the_page_draws_and_the_refusal_it_names():
    """Review of #5148: A5's Starts is the page's checkbox; since TD-2670 the page's *its Start is refused* is true, and
    A3 quotes the refusal rather than calling the page's words wrong."""
    page = (Path(cli.__file__).parent / "ui" / "templates" / "team.html").read_text(encoding="utf-8")
    part = " ".join(_part_a().split())
    assert "> start at a reset</label>" in page and "**start at a reset**, unticked by default" in part
    assert "when I press Start" not in part and "at each week's reset" not in part
    for words in ("so its Start is refused", "the team is marked undeclared and its Start is refused"):
        assert words in " ".join(page.split()), words
    assert "*undeclared in `<repo>`'s ledger, so its Start is refused*" in part
    assert ts.undeclared_refusal("t", "r", "Team = a | t").startswith("t: undeclared in r's ledger, so its Start is")


def test_what_a_switched_team_still_needs_is_in_the_shared_steps_not_part_b(leftover, monkeypatch):
    """Third review of #5148: a switched team's stage session still runs in `<repo>/.claude/worktrees/<name>` (the
    create a stage sends names a worktree), a switched home still reads `hosts.yml`'s nodes and the repo's
    `.shiftlead.yml` keys, so the `.gitignore` step, the keys and the node's setup sit in steps 0b–0d, which Part A
    reaches and TD-2056's removal keeps, and Part B only points at them."""
    org, team = leftover
    monkeypatch.setattr(teams.profiles, "get", lambda _n: SimpleNamespace(adapter="claude-code"))
    doc = yaml.safe_load((flow3.PACKAGE_DIR / "build" / flow3.FILE).read_text(encoding="utf-8"))
    got = stage_start.launch(org, team, doc, "build", stage_start.Work("TD-7"), host="h", here="h")
    assert got.launch.create_params([])["worktree"] == got.launch.name

    text = team_skill_text()
    shared = text[text.index("## 0b. Is the repo ready?") : text.index("# Part A — a switched home")]
    part_b = text[text.index("# Part B — a home not yet switched") : text.index("## For an agent session")]
    flat = " ".join(shared.split())
    assert "**`.claude/worktrees/` ignored** in the repo's `.gitignore`, on either home" in flat
    assert "## 0c. What the repo's own file takes" in shared and "`.shiftlead.yml` takes these keys" in shared
    assert "its `teams` block is not read" in flat and "`held` by a flow's review stage" in flat
    assert "## 0d. A team on a node" in shared and "nodes:\n  contractmatch:" in shared
    assert "ao host up contractmatch" in shared and "~/.shiftlead/nodes/<name>/env" in shared
    assert "`ao host up <name>` adds to it each login the node's teams' lists name" in flat
    assert "CLAUDE_CONFIG_DIR=/shiftlead/profiles/<login's name> claude" in flat
    for gone in ("nodes:\n", "takes these keys", "~/.shiftlead/nodes/", "nested checkouts", "`remoteUser`"):
        assert gone not in part_b, gone
    assert "step 0d" in part_b and "step 0c's" in part_b and "step 0b's" in part_b
    assert "a node that has the repo (step 0d" in _part_a()
    assert "Steps 0 to 0d hold on either home" in text

    readme = (Path(cli.__file__).parents[2] / "README.md").read_text(encoding="utf-8")
    para = " ".join(readme[readme.index("## Stand up a team") :].split("\n## ")[0].split())
    assert "not yet switched — the node" not in para and "a node for a team that runs on one" in para
    ledger = (Path(cli.__file__).parents[2] / "docs" / "ledger" / "TD-2056.md").read_text(encoding="utf-8")
    assert "removal keeps all four" in ledger


def test_the_agent_rules_say_what_a_start_refuses_as_a3_and_the_code_do(home):
    """TD-2945: rule 3 said nothing refuses a Start before the ledger's `Fields:` line is merged, against A3 and
    `rpc_team_mark`. The line's lack is refused; a repo's lack of a supplement is not, and the rule warns of that."""

    async def go():
        for name in ("r-build", "r-two"):
            await home.rpc_team_new(name=name, repo="r", flow="build")
        reading = {"name": "r", "ledger": {"declared_teams": ["r-build"]}}  # no supplement: no `roles` read
        home.readings = {"/x/r": reading}
        with pytest.raises(RpcError, match="undeclared in r's ledger, so its Start is refused"):
            await home.rpc_team_mark(team="r-two", started=True)
        reading["ledger"]["declared_teams"] = ["r-build", "r-two"]
        assert (await home.rpc_team_mark(team="r-two", started=True))["change"] == "r-two started"

    asyncio.run(go())
    text = " ".join(team_skill_text().split())
    rules = text[text.index("## For an agent session told to do this") :]
    assert "Until the `Fields:` line declares a repo's second team, that team's Start is refused (A3)" in rules
    assert "**nothing refuses a Start** for a missing supplement or header line" in rules
    assert "nothing refuses a Start before then" not in text


def test_the_agent_rules_name_ao_team_list_on_either_home():
    """Third review of #5148: `ao team show` needs a name and none of A's reads lists the teams; since TD-2462
    `ao team list` lists switched teams (`cli._switched_rows`), so rule 2 names it for both shapes."""
    assert callable(cli._switched_rows)
    text = " ".join(team_skill_text().split())
    rules = text[text.index("## For an agent session told to do this") :]
    assert "`ao team list`, on either home, lists the teams there are" in rules
    assert "before it, `ao team list` and `ao roles`" not in rules


def test_no_text_names_gate_as_a_key_that_is_read():
    """TD-2611: the gate is no key (§5 *The seams*, TD-1011), so neither the recipe's step 0c nor §4.7's definition
    at `<dir>` names `gate` among what `.shiftlead.yml` is read for; the recipe says a `gate:` is read by nothing."""
    from shiftlead import repoconfig

    text = " ".join(team_skill_text().split())
    step = text[text.index("## 0c. What the repo's own file takes") : text.index("## 0d.")]
    assert "`gate` (the merge gate's command" not in step
    assert "and `gate`, `worktree_setup`" not in step
    assert "a `gate:` left in the file is read by nothing, and `ao org check` names it" in step
    design = (Path(cli.__file__).parents[2] / "docs" / "design" / "4.7-cli.md").read_text(encoding="utf-8")
    assert "`gate` and `held` are the file's at `<dir>`" not in " ".join(design.split())
    assert repoconfig.load_text("gate: 'true'\n", "/x/r").gone == ["gate"]  # accepted, read by nothing


def test_b6_says_the_home_closes_each_member_once_it_settles():
    """TD-2758: B6 describes a stop as §4.9a *A wind-down closes its members* and the tick (`_wind_down_close`) do
    it: a wrapped-up member sits idle rather than leaving, the home closes each marked member once it settles with
    or without `--close`, and `--close` adds the command's own close."""
    from sessionorc import agent_tick

    assert callable(agent_tick.TickMixin._wind_down_close)
    text = " ".join(team_skill_text().split())
    step = text[text.index("## B6. Stop it") : text.index("**One member back**")]
    assert "each finishes and exits" not in step
    assert "sits idle rather than leaving" in step
    assert "the home closes each marked member once it settles**, with or without `--close`" in step
    assert "`--close` adds the close inside the command" in step
    design = (Path(cli.__file__).parents[2] / "docs" / "design" / "4.9a-winding-down.md").read_text(encoding="utf-8")
    design = " ".join(design.split())
    assert "sits `idle` rather than leaving" in design
    assert "**the home closes each member once it settles**" in design
