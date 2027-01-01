"""What the Settings page's own time was cut of (design §4.5 *The Settings page's own time*, TD-4825)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest
from test_ui_entry import client, fake

from sessionorc import promote, reading, suites
from sessionorc.agent import HostAgent
from shiftlead.ui import settings_page as setmod

pytestmark = pytest.mark.unit


def test_a_dead_waiter_is_passed_over_unread(tmp_path, monkeypatch):
    me = os.getpid()
    mine = {"pid": me, "start": suites.proc_start(me), "repo": "alpha"}
    (tmp_path / f"wait-{me}").write_text(json.dumps(mine))
    gone = 2**22 + 7  # past the kernel's largest pid
    (tmp_path / f"wait-{gone}").write_text(json.dumps({"pid": gone, "start": 1}))
    (tmp_path / "slot-0").write_text(json.dumps(mine))
    read: list[str] = []
    real = Path.read_text

    def spy(self, *a, **k):
        if self.parent == tmp_path:
            read.append(self.name)
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", spy)
    assert [w["file"] for w in suites.waiters(tmp_path)] == [f"wait-{me}"]
    assert [h["file"] for h in suites.holders(tmp_path)] == ["slot-0"]
    assert read == [f"wait-{me}", "slot-0"]
    assert suites.waiters(tmp_path / "absent") == []


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True)


def _commit(root: Path, run: str) -> None:
    (root / ".shiftlead.yml").write_text(f"promote:\n  run: {run}\n  check: c.sh\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", run)
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")


def test_the_promote_block_is_read_again_only_when_origin_main_moved(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q", "-b", "main")
    _commit(tmp_path, "one.sh")
    asked: list[str] = []
    real = promote._read_block

    def counted(root, at=None):
        asked.append(str(root))
        return real(root, at)

    monkeypatch.setattr(promote, "_read_block", counted)
    for _ in range(2):  # the page's **Repos** cards: one read between them
        (card,) = setmod.repo_cards([str(tmp_path)], {})
        assert card["promote"]
    assert len(asked) == 1
    assert promote.block_kept(tmp_path)["run"] == "one.sh" and len(asked) == 1
    _commit(tmp_path, "two.sh")  # the loose ref moves
    assert promote.block_kept(tmp_path)["run"] == "two.sh" and len(asked) == 2
    _git(tmp_path, "pack-refs", "--all")  # and into `packed-refs`
    assert promote.block_kept(tmp_path)["run"] == "two.sh"
    n = len(asked)
    assert promote.block_kept(tmp_path)["run"] == "two.sh" and len(asked) == n


def test_a_promote_block_that_could_not_be_used_is_asked_again(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".shiftlead.yml").write_text("promote: nonsense\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "bad")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    for _ in range(2):
        with pytest.raises(ValueError):
            promote.block_kept(tmp_path)


def test_a_git_show_that_exited_non_zero_is_asked_again(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q", "-b", "main")
    _commit(tmp_path, "one.sh")
    real = subprocess.run

    def killed(cmd, *a, **k):
        return subprocess.CompletedProcess(cmd, -9, "", "") if "show" in cmd else real(cmd, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(promote.subprocess, "run", killed)
        assert promote.block_kept(tmp_path) is None
    assert promote.block_kept(tmp_path)["run"] == "one.sh"  # origin/main has not moved


def test_the_window_labels_are_read_as_one_reading(monkeypatch, tmp_path):
    memos: list[object] = []
    monkeypatch.setattr(HostAgent, "_window_labels", lambda self, p: memos.append(reading.memo()) or [])

    async def run():
        from sessionorc.tmux import Tmux

        agent = HostAgent(tmux=Tmux(socket_name="never-started"))
        await agent.rpc_settings(profiles=["a", "b"])

    asyncio.run(run())
    assert len(memos) == 2 and memos[0] is not None and memos[0] is memos[1]


def test_the_page_asks_whoami_beside_its_reads_and_times_what_it_makes(monkeypatch, tmp_path):
    order: list[str] = []

    class Fake(fake([])):
        async def call(self, method, **kw):
            order.append(f"{method}>")
            await asyncio.sleep(0.05)
            order.append(f"<{method}")
            if method == "settings":
                return {"cut_over": True}
            return await super().call(method, **kw)

    r = client(monkeypatch, tmp_path, Fake).get("/settings")
    assert r.status_code == 200
    assert order.count("whoami>") == 1
    assert order.index("settings>") < order.index("<whoami") and order.index("whoami>") < order.index("<settings")
    for step in ("repo_cards", "director", "chips", "view"):
        assert f"{step};dur=" in r.headers["Server-Timing"]
