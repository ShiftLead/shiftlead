"""Design §4.9 *What is left at the home has a history* (TD-210, TD-229 slice 5): at the home
`~/.shiftlead` is a git work tree tracking `org.yml`, `profiles.yml` and `settings.yml`, and the home's
host agent is its one committer — after `set_settings`, on `commit_defs`, and for a hand edit."""

from __future__ import annotations

import asyncio
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import park_ticks

from sessionorc import defs, hosts, modes, paths
from sessionorc.client import AgentError, LocalClient
from shiftlead import service


def _log(home: Path, *paths_: str) -> list[str]:
    cp = subprocess.run(["git", "-C", str(home), "log", "--format=%s", "--", *paths_], capture_output=True, text=True)
    return cp.stdout.splitlines()


def _tracked(home: Path) -> set[str]:
    return set(subprocess.run(["git", "-C", str(home), "ls-files"], capture_output=True, text=True).stdout.split())


async def _committed(agent, bound: float = 15) -> None:
    """The commit after `set_settings` runs detached (`_bg`): wait for it, bounded, so a task that
    is not a commit fails the test rather than hanging it.

    It waits only on the unfinished tasks, with `asyncio.wait`. A task that has finished stays in `_bg` until its
    `discard` callback runs, a pass of the loop later, and `gather` over tasks that have all finished completes
    without yielding: a `while agent._bg: await gather(…)` that met one spun with the loop starved, so neither the
    discard nor its `wait_for` bound ever ran and the suite's timeout ended the worker (TD-2821). `asyncio.wait`
    always yields, and at the bound it returns without waiting on the late tasks, so one that ignores its
    cancellation fails the test here too."""
    loop = asyncio.get_running_loop()
    end = loop.time() + bound
    while pending := [t for t in agent._bg if not t.done()]:
        _, late = await asyncio.wait(pending, timeout=max(0.0, end - loop.time()))
        if late and loop.time() >= end:
            pytest.fail(f"_bg still running after {bound:g}s: {sorted(repr(t.get_coro()) for t in late)}")


@pytest.mark.timeout(10)
async def test_committed_ends_on_a_finished_task_its_discard_has_not_yet_taken():
    """TD-2821: the commit task finishes in the loop pass that wakes the test, its `_bg.discard` queued behind the
    test's wakeup; the old drain spun there with the loop starved. Here it returns."""
    bg: set[asyncio.Task[None]] = set()
    woken = asyncio.get_running_loop().create_future()

    async def commit() -> None:
        woken.set_result(None)  # the test is woken (as by its reply) before this task's discard is queued

    task = asyncio.create_task(commit())
    bg.add(task)
    task.add_done_callback(bg.discard)
    await woken
    assert task.done() and task in bg, "the condition: finished, its discard not yet run"
    await _committed(SimpleNamespace(_bg=bg), bound=1)


@pytest.mark.timeout(10)
async def test_committed_fails_on_its_own_bound_with_a_message():
    """TD-2821: a task in `_bg` that never ends, or ignores its cancellation, fails `_committed` at its own bound,
    naming the task, long before the suite's timeout."""
    release = asyncio.Event()

    async def stuck() -> None:
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                continue  # ignores cancellation

    task = asyncio.create_task(stuck())
    bg = {task}
    start = time.monotonic()
    try:
        with pytest.raises(pytest.fail.Exception, match=r"still running after 0.2s: .*stuck"):
            await _committed(SimpleNamespace(_bg=bg), bound=0.2)
        assert time.monotonic() - start < 2
    finally:
        release.set()
        await task


def test_init_tracks_the_definition_files_and_ignores_the_rest(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    for f in ("org.yml", "settings.yml", "hosts.yml"):
        (home / f).write_text("a: 1\n")
    (home / "sessions").mkdir()
    (home / "sessions" / "x.json").write_text("{}")
    assert defs.init(home) is True
    assert _tracked(home) == {".gitignore", "org.yml", "settings.yml"}, "hosts.yml and state are never tracked"
    assert _log(home) == ["the home's definitions, first tracked"]
    assert defs.init(home) is False, "a work tree already: nothing done"
    (home / "profiles.yml").write_text("p: {}\n")
    (home / "hosts.yml").write_text("a: 2\n")
    assert defs.commit("edited by hand", home=home) is True
    assert _tracked(home) == {".gitignore", "org.yml", "settings.yml", "profiles.yml"}
    assert defs.commit("edited by hand", home=home) is False, "nothing changed: no commit"


def test_a_gitignore_of_the_persons_own_is_kept_and_the_definitions_let_in(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitignore").write_text("*.bak\n")
    (home / "org.yml").write_text("teams: {}\n")
    (home / "org.yml.bak-1").write_text("x\n")
    (home / "hosts.yml").write_text("a: 1\n")
    defs.init(home)
    assert (home / ".gitignore").read_text().startswith("*.bak\n")
    assert _tracked(home) == {".gitignore", "org.yml"}


def test_a_half_written_file_waits_until_it_parses(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "org.yml").write_text("teams: {}\n")
    defs.init(home)
    (home / "org.yml").write_text("teams: [unclosed\n")
    assert defs.commit("edited by hand", home=home) is False
    assert _log(home, "org.yml") == ["the home's definitions, first tracked"]
    (home / "org.yml").write_text("teams: {g: {}}\n")
    assert defs.commit("edited by hand", home=home) is True
    assert _log(home, "org.yml")[0] == "edited by hand"
    (home / "org.yml").unlink()
    assert defs.commit("edited by hand", home=home) is True, "a removal is a change"
    assert "org.yml" not in _tracked(home)


def test_clean_reads_an_untracked_or_modified_settings_file_as_dirty(tmp_path):
    """TD-1609, §6 *A reserve is the account's*: the migration moves a reserve only once `settings.yml` is
    tracked and no different from HEAD, its restore point."""
    home = tmp_path / "home"
    home.mkdir()
    s = home / "settings.yml"
    assert defs.clean(s) is False, "no tree"
    (home / "org.yml").write_text("teams: {}\n")
    defs.init(home)
    s.write_text("usage_gate: {grind: {week: 5}}\n")
    assert defs.clean(s) is False, "untracked"
    assert defs.commit("edited by hand", home=home) is True
    assert defs.clean(s) is True
    s.write_text("usage_gate: {grind: {week: 6}}\n")
    assert defs.clean(s) is False, "modified"
    assert defs.commit("edited by hand", home=home) is True and defs.clean(s) is True


def test_a_home_that_is_no_work_tree_commits_nothing(tmp_path):
    (tmp_path / "settings.yml").write_text("a: 1\n")
    assert defs.commit("settings: a 1 → 2", home=tmp_path) is False
    assert not (tmp_path / ".git").exists()


def test_the_settings_message_names_each_change():
    before = {"usage_gate": {"grind": {"week": 30}}, "teams": {"g": {"until": "x"}}}
    after = {"usage_gate": {"grind": {"week": 20}}, "teams": {"g": {"balance": {"prs": 8}}}}
    assert defs.settings_message(before, after) == (
        "settings: teams.g.balance.prs none → 8; teams.g.until x → none; usage_gate.grind.week 30 → 20"
    )
    assert defs.settings_message({}, {}) == "settings: rewritten, unchanged"
    assert len(defs.settings_message({}, {"k": "v" * 500})) == len("settings: ") + 200


async def test_set_settings_leaves_one_commit_and_a_failed_commit_leaves_the_write(agent, monkeypatch):
    await park_ticks(agent)
    home = paths.home()
    defs.init(home)
    async with LocalClient() as person:
        await person.call("set_settings", person={"open_in": "tab"})
        await _committed(agent)
        assert _log(home, "settings.yml")[0] == "settings: person.open_in none → tab"

        def boom(*a, **k):
            raise OSError("disk full")

        n = len(_log(home, "settings.yml"))  # with the first tracking, which holds td-max's stamp from the start
        monkeypatch.setattr(defs, "commit", boom)
        got = await person.call("set_settings", person={"open_in": "window"})
        await _committed(agent)
        assert got["person"]["open_in"] == "window", "the write stands"
    assert "window" in (home / "settings.yml").read_text()
    assert len(_log(home, "settings.yml")) == n, "the failed commit made none"


async def test_a_wedged_commit_holds_no_save(agent, monkeypatch):
    """The commit after `set_settings` is detached, as the tick's is: a git that hangs holds the
    history back, never the reply (the techlead's read of #800)."""
    await park_ticks(agent)
    defs.init(paths.home())
    release = threading.Event()
    monkeypatch.setattr(defs, "commit", lambda *a, **k: release.wait(10) and False)
    try:
        async with LocalClient() as person:
            got = await asyncio.wait_for(person.call("set_settings", person={"open_in": "tab"}), 5)
        assert got["person"]["open_in"] == "tab" and agent._bg, "answered while the commit still runs"
    finally:
        release.set()
    await _committed(agent)


async def test_commit_defs_is_a_persons_own_and_the_homes(agent):
    await park_ticks(agent)
    home = paths.home()
    (home / "org.yml").write_text("teams: {}\n")
    defs.init(home)
    (home / "org.yml").write_text("teams: {g: {}}\n")
    async with LocalClient(caller="ao-t-someone") as session:
        with pytest.raises(AgentError, match="a person's own"):
            await session.call("commit_defs", message="org: g added x")
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="needs the act's words"):
            await person.call("commit_defs", message="  ")
        assert await person.call("commit_defs", message="org: g added x (grinder)") == {"committed": True}
        assert await person.call("commit_defs", message="org: again") == {"committed": False}
    assert _log(home, "org.yml")[0] == "org: g added x (grinder)"
    assert "commit_defs" in modes.HOME_EDITS


async def test_a_hand_edit_is_committed_on_the_reports_cadence(agent):
    await park_ticks(agent)
    home = paths.home()
    (home / "profiles.yml").write_text("grind: {}\n")
    defs.init(home)
    (home / "profiles.yml").write_text("grind: {adapter: claude-code}\n")
    agent._defs_read_at = datetime.min.replace(tzinfo=UTC)  # the cadence due: the fixture's first tick read it
    await agent.tick()
    await agent._defs_task
    assert _log(home, "profiles.yml")[0] == "edited by hand"
    task = agent._defs_task
    await agent.tick()
    assert agent._defs_task is task, "not again inside the cadence"


def test_service_install_makes_the_home_a_work_tree_at_the_home_only(tmp_path, monkeypatch):
    home = tmp_path / "h"
    monkeypatch.setattr(hosts, "home_name", lambda: "elsewhere")
    assert service._home_history(str(home)) is None and not (home / ".git").exists()
    monkeypatch.setattr(hosts, "home_name", lambda: hosts.local_host().name)
    assert service._home_history(str(home)) == str(home / ".git")
    assert service._home_history(str(home)) is None, "already one"


def test_the_orgs_flow_and_role_directories_are_tracked_whole(tmp_path):
    """§4.9c *Where flows and roles live* (TD-313): the org's `flows/` and `roles/` are the home's to
    commit, every file under each; a `.yml` that does not parse waits, a removal is committed, and the
    state beside them stays ignored."""
    home = tmp_path / "home"
    (home / "flows" / "hunt").mkdir(parents=True)
    (home / "flows" / "hunt" / "flow.yml").write_text("stages: []\n")
    (home / "flows" / "hunt" / "hunt.md").write_text("hunt\n")
    (home / "sessions").mkdir()
    (home / "sessions" / "x.json").write_text("{}")
    assert defs.init(home) is True
    assert _tracked(home) == {".gitignore", "flows/hunt/flow.yml", "flows/hunt/hunt.md"}
    (home / "roles" / "hunter").mkdir(parents=True)
    (home / "roles" / "hunter" / "role.yml").write_text("kind: member\n")
    (home / "roles" / "hunter" / "template.md").write_text("you hunt\n")
    (home / "flows" / "hunt" / "flow.yml").write_text("stages: [\n")  # mid-edit: does not parse
    assert defs.commit("edited by hand", home=home) is True
    assert _tracked(home) >= {"roles/hunter/role.yml", "roles/hunter/template.md"}
    assert _log(home, "flows/hunt/flow.yml") == ["the home's definitions, first tracked"], "waits until it parses"
    (home / "flows" / "hunt" / "flow.yml").write_text("stages: [hunt]\n")
    (home / "roles" / "hunter" / "template.md").unlink()
    assert defs.commit("edited by hand", home=home) is True
    assert "roles/hunter/template.md" not in _tracked(home), "a removal is the change"
    assert _log(home, "flows/hunt/flow.yml") == ["edited by hand", "the home's definitions, first tracked"]
    assert "sessions/x.json" not in _tracked(home)
    assert defs.commit("edited by hand", home=home) is False


def test_a_home_tracked_before_the_directories_lets_them_in_on_its_next_commit(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "org.yml").write_text("a: 1\n")
    old = "# the home's definitions\n*\n!.gitignore\n!org.yml\n!profiles.yml\n!settings.yml\n"
    (home / ".gitignore").write_text(old)
    subprocess.run(["git", "-C", str(home), "init", "-q"], check=True)
    assert defs.commit("first", home=home, files=(".gitignore", *defs.TRACKED)) is True
    (home / "roles" / "hunter").mkdir(parents=True)
    (home / "roles" / "hunter" / "role.yml").write_text("kind: member\n")
    assert defs.commit("edited by hand", home=home) is True
    assert {".gitignore", "roles/hunter/role.yml"} <= _tracked(home)
    assert (home / ".gitignore").read_text().startswith(old), "the file's own lines are kept"


def test_a_brief_at_the_home_has_a_history(tmp_path):
    """§4.9c *Where a brief lives* (TD-2865): the org's `briefs/` is tracked whole, as its flows and roles are."""
    home = tmp_path / "home"
    (home / "briefs").mkdir(parents=True)
    (home / "org.yml").write_text("a: 1\n")
    assert defs.init(home) is True
    (home / "briefs" / "grind.md").write_text("---\nkind: build\n---\ngrind\n")
    assert defs.commit("edited by hand", home=home, files=defs.DEFINITIONS) is True
    assert "briefs/grind.md" in _tracked(home)
    (home / "briefs" / "grind.md").write_text("---\nkind: build\n---\ngrind harder\n")
    assert defs.commit("brief: grind", home=home) is True
    assert _log(home, "briefs/") == ["brief: grind", "edited by hand"]


def test_a_home_tracked_before_briefs_lets_them_in_on_its_next_commit(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "org.yml").write_text("a: 1\n")
    old = "# the home's definitions\n*\n!.gitignore\n!org.yml\n!flows/\n!flows/**\n!roles/\n!roles/**\n"
    (home / ".gitignore").write_text(old)
    subprocess.run(["git", "-C", str(home), "init", "-q"], check=True)
    assert defs.commit("first", home=home, files=(".gitignore", "org.yml")) is True
    (home / "briefs").mkdir()
    (home / "briefs" / "grind.md").write_text("grind\n")
    assert defs.commit("edited by hand", home=home) is True
    lines = (home / ".gitignore").read_text().splitlines()
    assert "!briefs/" in lines and "!briefs/**" in lines
    assert {".gitignore", "briefs/grind.md"} <= _tracked(home)
