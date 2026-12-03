"""TD-2463: `ao team --skill` on a switched home. Its Part A is followed step by step through the home's own writes —
**+ New team**, the login list, **Start** — on a home past the cut-over, and ends with a started team, whose head reads
*running*. The first shape's road, a definition and `ao team start`, is refused there by the words the recipe quotes."""

from __future__ import annotations

import asyncio
import copy
import re
from types import SimpleNamespace

import pytest

from sessionorc import settings as settings_mod
from sessionorc import teamstore as ts
from sessionorc.agent_common import RpcError
from sessionorc.agent_settings import SettingsMixin
from shiftlead.cli import team_skill_text


def _part_a() -> str:
    text = team_skill_text()
    return text[text.index("# Part A — a switched home") : text.index("# Part B — a home not yet switched")]


class _Home(SettingsMixin):
    """The mixin's team writes on a scratch `SHIFTLEAD_HOME`, its pushes, commit and caller graph stubbed."""

    def __init__(self):
        self._bg = set()
        self._host_rec = {}
        self.host_store = SimpleNamespace(save=lambda rec: None)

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


def test_the_recipe_says_what_a_switched_home_refuses_and_what_it_does_not(home):
    """Review of #5148: a repo's second team, undeclared in its ledger, is started by `team_mark` (TD-2670 builds the
    refusal), and nothing reads a repo's facts at Start (TD-2671), so the recipe calls the mark a warning and scopes
    step 0b's refusal of an unserved repo to the first shape. When either refusal is built this test fails, and the
    recipe's words change with it."""

    async def go():
        for name in ("r-build", "r-two"):  # one repo, two teams, and no `Fields:` line declares them
            made = await home.rpc_team_new(name=name, repo="r", flow="build")
            await home.rpc_team_set(team=name, logins=["claude-code:default"], version=made["version"])
        got = await home.rpc_team_mark(team="r-two", started=True)
        assert got["change"] == "r-two started"

    asyncio.run(go())
    part = " ".join(_part_a().split())
    assert "**That mark is a warning, not a refusal**" in part and "TD-2670" in part
    assert "before pressing **Start**" in part
    text = " ".join(team_skill_text().split())
    ready = text[text.index("## 0b. Is the repo ready?") : text.index("# Part A — a switched home")]
    assert "**Before the switch-over** an unserved repo gets no team" in ready
    assert "**On a switched home nothing refuses it**" in ready and "TD-2671" in ready


def test_the_recipe_says_a_stage_reads_the_checkout_and_a_leftover_org_team():
    """Review of #5148: a stage's supplement comes from the registered checkout's files on disk, and an `org.yml` team
    of the same name lends its member lines' brief and profile (`stage_start.launch`, `org.with_switched`)."""
    part = " ".join(_part_a().split())
    assert "as they stand on its host's disk" in part and "until that checkout holds it" in part
    assert "in place of `roles.<role>.brief`" in part
