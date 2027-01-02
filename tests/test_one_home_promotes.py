"""A repo whose live copy is one for all homes is promoted by one home alone (design §4.4c *Work that belongs to no
team*, *The repo's file says whether each home has a live copy of its own*, *`auto` waits for one press after a move*,
TD-3971): two homes, each with its own state directory and checkout, on one bare origin, and a `promote.run` that
writes one shared file."""

# ruff: noqa: F811 — the imported fixtures are named again as arguments
from __future__ import annotations

import asyncio
import json
import subprocess
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_stagerecord import _clone, git, repo  # noqa: F401 — the fixture

from sessionorc import agent_homes, hosts, promote
from sessionorc import settings as settings_mod
from sessionorc import sync as sync_mod
from sessionorc.agent_common import RpcError
from sessionorc.agent_homes import HomesMixin
from sessionorc.agent_promote import PromoteMixin
from sessionorc.store import HostStore
from shiftlead import homes
from shiftlead.cli import _promote_line
from shiftlead.stagerecord import StageStore
from shiftlead.ui import needs
from shiftlead.ui.common import live_divider
from shiftlead.ui.inbox import promote_rows

pytestmark = pytest.mark.unit

PERSON_CALLER = None  # a person's own shell


@dataclass
class Box:
    """One machine: its state directory, its checkout and its host agent's two mixins."""

    name: str
    state: Path
    root: Path
    team: str
    monkeypatch: Any
    agent: Any = None
    prev: dict = field(default_factory=dict)
    auto: bool = True

    def on(self) -> Any:
        """Everything that asks the machine where it is, answering as this one."""
        self.monkeypatch.setenv("SHIFTLEAD_HOME", str(self.state))
        local = SimpleNamespace(name=self.name, repos=lambda: [str(self.root)])
        self.monkeypatch.setattr(hosts, "local_host", lambda: local)
        self.monkeypatch.setattr(agent_homes.hosts, "local_host", lambda: local)
        doc = {"cut_over": "2026-12-01", "teams": {self.team: {"repo": "repo", "flow": "build"}} if self.team else {}}
        self.monkeypatch.setattr(settings_mod, "read", lambda: doc)
        self.monkeypatch.setattr(settings_mod, "load", lambda: doc)
        return self.agent

    async def start(self) -> None:
        await self.on()._homes_start(self.team, "repo", person=True)
        self.on()
        await self.step()

    async def step(self) -> None:
        self.on()._shared_refused = {}
        await self.agent._homes_step(str(self.root))

    async def passed(self, later: timedelta = timedelta(hours=1), full: bool = True) -> dict[str, Any]:
        """One pass of the promote's readings, as `_refresh_promotes` runs it: the full one, or with `full` off the
        watch pass, which reads `check` for a repo with a run in flight alone."""
        a = self.on()
        subprocess.run(
            ["git", "-C", str(self.root), "fetch", "-q", "origin"], capture_output=True
        )  # origin may be away
        readings, _, bad, _, _ = await asyncio.to_thread(
            promote.survey,
            [str(self.root)],
            self.prev,
            full,
            {"repo": self.auto},
            datetime.now(UTC) + later,
            promoter=a._promoter(),
        )
        assert not bad
        self.prev = readings
        a._promotes = readings
        return readings["repo"]

    async def press(self, **kw: Any) -> dict[str, Any]:
        return await self.on().rpc_promote("repo", caller=PERSON_CALLER, **kw)

    async def finish(self) -> dict[str, Any]:
        """Passes until the run in flight has concluded."""
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            r = await self.passed(later=timedelta())
            if not r["inflight"]:
                return r
            await asyncio.sleep(0.05)
        raise AssertionError("the run did not conclude")


class _Agent(PromoteMixin, HomesMixin):
    host = "here"
    mode = "home"
    trail = None

    def __init__(self, state: Path) -> None:
        self.host_store = HostStore(state / "host.json")
        self._host_rec = self.host_store.load()
        self._repos: dict[str, Any] = {}
        self._logins: dict[tuple[str, str], str] = {}
        self._promotes: dict[str, Any] = {}
        self._promote_lock = asyncio.Lock()
        self._sweeping: set[str] = set()
        self._resweep: set[str] = set()
        self._swept_on: dict[str, str] = {}
        self.notes: list[str] = []

    def _graph(self):
        return {}

    def _live_claims(self, **_kw):
        return iter(())

    def _system_note(self, _to, text, *, fold):
        self.notes.append(text)

    async def _push_changes(self):
        pass


@dataclass
class World:
    a: Box
    b: Box
    origin: Path
    live: Path
    runs: Path
    seed: Path

    def merge(self, name: str = "more", pulled: tuple[Box, ...] | None = None) -> str:
        """A commit on main, pushed to origin and pulled by `pulled` (None: both homes)."""
        git(self.seed, "fetch", "-q", "origin")
        git(self.seed, "reset", "-q", "--hard", "origin/main")
        with (self.seed / name).open("a") as f:
            f.write("x\n")
        git(self.seed, "add", "-A")
        git(self.seed, "commit", "-q", "-m", name)
        git(self.seed, "push", "-q", "origin", "HEAD:main")
        for box in (self.a, self.b) if pulled is None else pulled:
            git(box.root, "pull", "-q", "--ff-only", "origin", "main")
        return git(self.seed, "rev-parse", "HEAD")

    def ran(self) -> list[str]:
        return self.runs.read_text().split() if self.runs.exists() else []

    def live_at(self) -> str:
        return self.live.read_text().strip()

    def away(self) -> None:
        for box in (self.a, self.b):
            git(box.root, "remote", "set-url", "origin", str(self.origin) + ".gone")


def _world(repo: Path, tmp_path: Path, monkeypatch, *, each_home: bool = False, smoke: str = "") -> World:
    monkeypatch.setattr(promote, "read_checks", lambda root, sha, keep=True, rule=False: ("green", "", None, None))
    monkeypatch.setattr(promote, "precheck_on_main", lambda *a, **k: None)
    monkeypatch.setattr(sync_mod, "home_login", lambda *_a: "paul")
    monkeypatch.setattr(sync_mod, "login_host", lambda _remote: ("github", "github.com"))
    live, runs = tmp_path / "live", tmp_path / "runs"
    block = f"promote:\n  run: git rev-parse HEAD > {live}; git rev-parse HEAD >> {runs}\n  check: cat {live}\n"
    block += f"  smoke: {smoke}\n" if smoke else ""
    (repo / ".shiftlead.yml").write_text(block + ("  each_home: true\n" if each_home else ""))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "promote")
    git(repo, "push", "-q", "origin", "HEAD:main")
    live.write_text(git(repo, "rev-parse", "HEAD") + "\n")
    origin = Path(git(repo, "remote", "get-url", "origin"))
    boxes = []
    for name, team in (("alpha", "ao"), ("beta", "bo")):
        state = tmp_path / name / "state"
        state.mkdir(parents=True)
        root = _clone(repo, tmp_path / name / "repo")
        box = Box(name, state, root, team, monkeypatch)
        box.agent = _Agent(state)
        boxes.append(box)
    StageStore(boxes[0].root).ensure_branch()
    return World(boxes[0], boxes[1], origin, live, runs, repo)


@pytest.fixture
def world(repo, tmp_path, monkeypatch) -> World:
    return _world(repo, tmp_path, monkeypatch)


async def _two_teams(w: World) -> None:
    """alpha starts first, so it does the shared work; beta is listed beside it."""
    w.a.auto = w.b.auto = True
    w.a.on()  # alpha has promoted the repo before, so it waits for no press
    promote._write(promote.repo_dir("repo") / "last.json", {"sha": "0" * 40})
    await w.a.start()
    await _second(w)
    await w.a.step()


async def _second(w: World) -> None:
    """beta's file, written by the test since a second home's Start is refused until TD-3960."""
    w.b.on()
    w.b.agent._homes_id()
    doc = {"format": 1, "name": "beta", "teams": {"bo": {"started": "2026-12-27T00:00:00Z"}}, "login": "paul"}
    doc["seen"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    store = StageStore(w.b.root)
    store.home = w.b.agent._homes_id()
    store.write({f"homes/{store.home}.json": json.dumps(doc)}, "beta, written by the test")
    w.b.agent._host_rec.setdefault("teams", {})["bo"] = {"started": {"since": doc["seen"]}}
    w.b.agent._host_rec.setdefault("homes", {}).setdefault("repos", {})
    await w.b.step()


def _refused(e: pytest.ExceptionInfo) -> str:
    return str(e.value)


ELSEWHERE = "alpha promotes repo: press it there"


def test_one_run_for_one_head_and_the_other_home_is_refused_in_every_form(world):
    async def go() -> None:
        w = world
        await _two_teams(w)
        head = w.merge()
        first = await w.b.passed()
        assert not first["inflight"] and first["elsewhere"] == "alpha"
        assert (await w.a.passed())["inflight"]
        await w.a.finish()
        await w.b.passed()
        assert w.ran() == [head]
        for kw in ({}, {"sha": head[:12]}, {"back": True}, {"green": True}, {"green": True, "sha": head}):
            with pytest.raises(RpcError) as e:
                await w.b.press(**kw)
            assert _refused(e) == ELSEWHERE, kw
        w.merge("again")
        r = await w.b.passed()
        assert not r["inflight"] and r["acts"] is None and r["stale"] is None
        assert (
            promote_rows(w.b.prev) == []
            and needs.promote_lines({"fyi": promote_rows({"repo": {**r, "green": {"sha": head}}}, _now())}) == []
        )
        assert live_divider(r, [], "repo", _now())["press"] is False
        assert r["live"] == head, "the live reading goes on"
        assert [x["name"] for x in promote_rows((await w.a.passed(later=timedelta())) and w.a.prev)] == ["repo"]

    asyncio.run(go())


def _now() -> datetime:
    return datetime.now(UTC)


async def _rolled_back_on_alpha(w: World) -> str:
    """alpha promotes a commit and rolls it back, so it holds; the commit rolled back from."""
    await _two_teams(w)
    bad = w.merge()
    await w.a.passed()
    await w.a.finish()
    good = git(w.a.root, "rev-parse", f"{bad}~1")
    await w.a.press(sha=good)
    r = await w.a.finish()
    assert r["held"] and w.live_at() == good
    return bad


async def _move_by_pass(w: World) -> None:
    """alpha's teams stopped for longer than a night: beta takes the work at its pass."""
    w.a.on().host_store.save(w.a.agent._host_rec)
    w.a.agent._host_rec["teams"]["ao"] = {"stopped": {"at": "2026-12-01T00:00:00Z"}}
    await w.a.step()
    await _next_pass(w)


async def _next_pass(w: World) -> None:
    """Each home's next homes' step, after which its last reading is the branch as it now is."""
    for box in (w.b, w.b, w.a):
        await box.step()


async def _move_by_take_over(w: World) -> None:
    w.b.on()
    w.b.team = "ao"  # the take-over wants the same team here
    w.b.on()
    got = await w.b.agent._homes(str(w.b.root), "take_over", name="alpha", repo="repo", set_up=["ao"])
    assert "refused" not in got, got
    await _next_pass(w)


@pytest.mark.parametrize("move", [_move_by_pass, _move_by_take_over])
def test_a_commit_rolled_back_on_one_home_waits_for_a_press_after_the_work_moves(world, move):
    async def go() -> None:
        w = world
        bad = await _rolled_back_on_alpha(w)
        ran = w.ran()
        await move(w)
        r = await w.b.passed()
        assert r["elsewhere"] is None and not r["inflight"] and w.ran() == ran
        assert r["move_wait"]["name"] == "alpha"
        [row] = promote_rows(w.b.prev, _now())
        assert not row["fyi"] and "auto waits for one press here: alpha promoted repo until " in row["text"]
        assert row["text"].endswith("and may have held it back")
        assert not (await w.b.passed(later=timedelta(hours=9)))["inflight"], "no wait ends on its own"
        await w.b.press()
        r = await w.b.finish()
        assert r["move_wait"] is None and w.live_at() == bad
        w.merge("after")
        assert (await w.b.passed())["inflight"], "auto goes on once the person's press has finished"
        await w.b.finish()

    asyncio.run(go())


def test_live_at_mains_head_ends_the_wait(world):
    async def go() -> None:
        w = world
        bad = await _rolled_back_on_alpha(w)
        await _move_by_pass(w)
        assert (await w.b.passed())["move_wait"]
        w.live.write_text(bad + "\n")  # installed by hand
        assert (await w.b.passed())["move_wait"] is None
        w.merge("after")
        assert (await w.b.passed())["inflight"]
        await w.b.finish()

    asyncio.run(go())


@pytest.mark.parametrize("smoke", [False, True])
def test_a_run_in_flight_at_the_move_is_finished_by_the_home_that_began_it(repo, tmp_path, monkeypatch, smoke):
    fails = tmp_path / "smoke_fails"  # the smoke fails while it is there, once: the rollback's own smoke passes
    check = f"test ! -e {fails} || {{ rm {fails}; false; }}" if smoke else ""
    w = _world(repo, tmp_path, monkeypatch, smoke=check)

    async def go() -> None:
        await _two_teams(w)
        was = w.live_at()
        head = w.merge()
        if smoke:
            fails.touch()
        assert (await w.a.passed())["inflight"]
        await _move_by_pass(w)
        r = await w.a.finish()
        assert r["elsewhere"] == "beta"
        if smoke:
            assert w.ran() == [head, was] and w.live_at() == was, "alpha's smoke failed, and alpha put live back"
            assert r["held"]["by"] == "smoke" and r["held"]["from"] == head
            assert not (await w.b.passed())["inflight"] and w.ran() == [head, was]
        else:
            assert w.ran() == [head] and w.live_at() == head and promote.last("repo")["done"]

    asyncio.run(go())


@pytest.mark.parametrize("stale", ["watch pass", "fetch failed"])
def test_an_old_reading_of_main_never_ends_the_wait(world, stale):
    """beta read live at main's head, then alpha rolled a commit back to what beta read: only a pass that reads main
    and live again may say live is at main's head."""

    async def go() -> None:
        w = world
        await _two_teams(w)
        first = w.merge()
        await w.a.passed()
        await w.a.finish()
        assert (await w.b.passed())["live"] == first
        if stale == "watch pass":
            back = git(w.a.root, "rev-parse", f"{first}~1")
        else:  # a commit beta has not fetched, promoted and rolled back: live is its old main again
            w.merge("unfetched", pulled=(w.a,))
            await w.a.passed()
            await w.a.finish()
            back = first
        await w.a.press(sha=back)
        await w.a.finish()
        await _move_by_pass(w)
        ran = w.ran()
        if stale == "watch pass":
            assert (await w.b.passed(full=False))["move_wait"], "neither reading is this pass's"
        else:
            git(w.b.root, "remote", "set-url", "origin", str(w.origin) + ".gone")
            r = await w.b.passed()
            assert r["live"] == r["main"] == first and r["move_wait"], "main is the last fetch's"
            git(w.b.root, "remote", "set-url", "origin", str(w.origin))
        r = await w.b.passed()
        assert r["move_wait"] and not r["inflight"] and w.ran() == ran

    asyncio.run(go())


@pytest.mark.parametrize(
    ("held", "words"),
    [
        (
            {"aside": {"since": "x"}},
            "another machine runs as this home on repo: run `ao repo homes --new-id` on the copy",
        ),
        ({"wait": {"since": "2099-01-01T00:00:00Z"}}, homes.WAIT_WORDS),
    ],
)
def test_a_home_held_back_promotes_nothing_though_the_file_names_it(world, held, words):
    async def go() -> None:
        w = world
        await w.a.start()
        head = w.merge()
        w.a.on()._homes_rec().setdefault("repos", {}).setdefault("repo", {}).update(held)
        r = await w.a.passed()
        assert not r["inflight"] and r["elsewhere"] == "" and w.ran() == []
        assert promote_rows(w.a.prev) == []
        for kw in ({}, {"sha": head[:12]}, {"back": True}, {"green": True}):
            with pytest.raises(RpcError) as e:
                await w.a.press(**kw)
            assert _refused(e) == words, kw

    asyncio.run(go())


def test_each_home_promotes_its_own_copy_held_back_or_not(repo, tmp_path, monkeypatch):
    w = _world(repo, tmp_path, monkeypatch, each_home=True)

    async def go() -> None:
        await _two_teams(w)
        w.b.on()._homes_rec().setdefault("repos", {}).setdefault("repo", {})["aside"] = {"since": "x"}
        head = w.merge()
        for box in (w.a, w.b):
            r = await box.passed()
            assert r["inflight"] and r["elsewhere"] is None and r["move_wait"] is None
            await box.finish()
            w.live.write_text(git(box.root, "rev-parse", f"{head}~1") + "\n")
        assert w.ran() == [head, head]

    asyncio.run(go())


@pytest.mark.parametrize("restarted", [False, True])  # True: named by an earlier build, before this one first reads
def test_a_home_that_never_promoted_waits_for_one_press_once(world, restarted):
    async def go() -> None:
        w = world
        await w.a.start()
        if restarted:  # shared.json names it already, and this host agent has read nothing of the branch
            w.a.on()
            w.a.agent = _Agent(w.a.state)
        assert promote.moved("repo") is None
        w.merge()
        r = await w.a.passed()
        assert not r["inflight"] and r["move_wait"]["name"] is None
        [row] = promote_rows(w.a.prev, _now())
        assert "this home has not promoted repo before, and another may have held it back" in row["text"]
        assert not row["fyi"]
        await w.a.press()
        assert (await w.a.finish())["move_wait"] is None
        promote.repo_dir("repo").joinpath("last.json").unlink()
        w.merge("after")
        assert (await w.a.passed())["inflight"], "an ended wait is not begun again"
        await w.a.finish()

    asyncio.run(go())


def test_a_home_that_has_promoted_the_repo_waits_for_nothing_when_first_named(world):
    async def go() -> None:
        w = world
        w.a.auto = False
        w.a.on()
        await w.a.passed()
        w.merge()
        await w.a.press()  # no team, no shared.json: a home alone
        await w.a.finish()
        await w.a.start()
        w.a.auto = True
        w.merge("after")
        assert (await w.a.passed())["inflight"]
        await w.a.finish()

    asyncio.run(go())


def test_a_home_with_no_team_stops_promoting_once_the_other_is_named_with_no_restart(world):
    async def go() -> None:
        w = world
        w.b.team = ""
        w.b.on()
        await w.b.passed(later=timedelta())
        w.merge()
        assert (await w.b.passed())["inflight"], "no shared.json: every home does as today"
        await w.b.finish()
        await w.a.start()
        head = w.merge("after")
        assert not (await w.b.passed())["inflight"]
        assert head not in w.ran()

    asyncio.run(go())


def test_a_rollback_with_origin_away_goes_by_the_last_reading(world):
    async def go() -> None:
        w = world
        await _two_teams(w)
        head = w.merge()
        await w.a.passed()
        await w.a.finish()
        await w.b.step()
        w.away()
        with pytest.raises(RpcError) as e:
            await w.b.press(sha=git(w.b.root, "rev-parse", f"{head}~1"))
        assert _refused(e) == ELSEWHERE
        await w.a.press(back=True)
        await w.a.finish()
        assert w.live_at() != head

    asyncio.run(go())


def test_the_status_line_says_the_wait_only_where_the_row_does(world):
    async def go() -> None:
        w = world
        await w.a.start()
        w.merge()
        r = await w.a.passed()
        wait = "auto waits for one press here: this home has not promoted repo before"
        assert wait in _promote_line("repo", r)
        for other in ({"auto": False}, {"held": {"sha": "0" * 40}}, {"inflight": {"sha": "0" * 40}}):
            assert "waits for one press" not in _promote_line("repo", {**r, **other}), other
        await w.a.press()
        flying = await w.a.passed(later=timedelta())
        assert flying["inflight"] or not flying["move_wait"]
        assert "waits for one press" not in _promote_line("repo", flying)
        await w.a.finish()

    asyncio.run(go())


def test_the_status_line_says_why_another_home_or_a_held_back_one_is_refused(world):
    async def go() -> None:
        w = world
        await _two_teams(w)
        w.merge()
        assert f"\n  {ELSEWHERE}" in _promote_line("repo", await w.b.passed())
        w.a.on()._homes_rec().setdefault("repos", {}).setdefault("repo", {})["aside"] = {"since": "x"}
        assert f"\n  {homes.copy_words('repo')}" in _promote_line("repo", await w.a.passed())
        del w.a.agent._homes_rec()["repos"]["repo"]["aside"]
        assert homes.copy_words("repo") not in _promote_line("repo", await w.a.passed(later=timedelta()))
        await w.a.finish()

    asyncio.run(go())


def test_a_press_asks_the_code_host_for_no_account(world, monkeypatch):
    async def go() -> None:
        w = world
        await _two_teams(w)
        asked: list[tuple] = []
        monkeypatch.setattr(sync_mod, "home_login", lambda *a: asked.append(a))
        w.a.on()
        w.a.agent._logins.clear()
        w.a.agent.__dict__.pop("_login_asked", None)
        assert await w.a.agent._promoter_asked(str(w.a.root))
        assert asked == []

    asyncio.run(go())


def test_auto_starts_nothing_while_origin_cannot_be_asked(world):
    async def go() -> None:
        w = world
        await w.a.start()
        w.merge()
        promote.repo_dir("repo").mkdir(parents=True, exist_ok=True)
        promote._write(promote.repo_dir("repo") / "last.json", {"sha": "0" * 40})
        w.a.on()
        git(w.a.root, "fetch", "-q", "origin")
        w.away()
        later, ask = _now() + timedelta(hours=1), w.a.agent._promoter()
        readings = await asyncio.to_thread(
            promote.survey, [str(w.a.root)], w.a.prev, True, {"repo": True}, later, promoter=ask
        )
        r = readings[0]["repo"]
        assert not r["inflight"] and w.ran() == []

    asyncio.run(go())


def test_the_move_is_marked_before_shared_json_changes(world):
    async def go() -> None:
        w = world
        await _two_teams(w)
        await _move_by_pass(w)
        w.b.on()
        got = promote.moved("repo")
        assert got["name"] == "alpha" and got["ended"] is None
        w.a.on()
        assert promote.moved("repo") is None, "the home the work left is marked nothing"

    asyncio.run(go())


def test_this_repo_says_each_home_promotes_its_own_copy():
    from shiftlead import repoconfig

    root = Path(__file__).resolve().parents[1]
    assert repoconfig.load(root).promote["each_home"] is True
    assert promote.block_at(root)["each_home"] is True
