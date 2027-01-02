"""The Inbox is made from what the rows' build keeps, and drawn while the home answers (design §4.5 *Responsiveness*,
*The Inbox's own time*; TD-4813, built by TD-4817): the page asks no `list` and reads no board; `whoami`, the chips
and the boxes run at once; a settings read that is only due again is not waited for; and `render` holds the wait for
its worker thread. The build chip over a promoted copy is `test_the_build_chip_*` below."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from fastapi.testclient import TestClient
from test_ui_inbox_kept import Home, _app, _mail, _settle, ui_rows
from test_ui_repo_page import rec

from sessionorc import promote
from shiftlead.ui import common, rows, timing

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

UNKNOWN = {"channel": "unknown", "session": None, "signal": "cgroup", "person": False, "mode": "enforce"}
QUOTA = {"tool": "Claude", "account": "paul", "windows": [{"label": "week", "pct": 24}]}


class Slow(Home):
    """`Home` whose reads a test answers for: `answers` what a read returns in place of `Home`'s, `fail` what it
    raises, `before` an awaitable run ahead of a page request's read (the build's own reads are left alone), and
    `asked` the methods page requests asked."""

    def __init__(self, tmp_path) -> None:
        super().__init__(tmp_path)
        self.answers: dict[str, object] = {}
        self.fail: dict[str, Exception] = {}
        self.before: dict[str, object] = {}
        self.asked: list[str] = []

    def client(self):
        home, base = self, super().client()

        class Client(base):
            async def call(self, method, **kw):
                if timing._STEPS.get() is not None:  # a page request's: the keeper builds in a context of its own
                    home.asked.append(method)
                    if (hook := home.before.get(method)) is not None:
                        await hook()
                if method in home.fail:
                    raise home.fail[method]
                if method in home.answers:
                    return home.answers[method]
                return await super().call(method, **kw)

        return Client


def _made(monkeypatch, tmp_path):
    home = Slow(tmp_path)
    home.entries.append(_mail("m-1", "note"))  # a note: a question is drawn on the Queue, not here (§4.5d)
    return home, _app(monkeypatch, tmp_path, home)


async def _until(pred, bound: float = 5.0) -> bool:
    end = time.monotonic() + bound
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.01)
    return False


def _rebuild(c: TestClient, pred) -> None:
    """Ask the keeper for a build and wait until a kept reading meets `pred`."""
    keeper = ui_rows(c)
    keeper.stir()
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if (got := keeper.peek()) is not None and pred(got):
            return
        time.sleep(0.02)
    raise AssertionError("no build met it")


def test_a_kept_load_asks_no_list_and_reads_no_board(tmp_path, monkeypatch):
    home, ui = _made(monkeypatch, tmp_path)
    reads: list[int] = []
    real = ui.board_choices
    monkeypatch.setattr(ui, "board_choices", lambda *a: reads.append(1) or real(*a))
    with TestClient(ui.create_app()) as c:
        _settle(c)
        home.asked.clear(), reads.clear()
        assert c.get("/inbox").status_code == 200
        assert c.get("/inbox/m-1").status_code == 200
    assert not reads
    assert "usage" in home.asked and "list" not in home.asked, home.asked


def test_whoami_the_chips_and_the_boxes_run_at_once_and_the_loop_runs_meanwhile(tmp_path, monkeypatch):
    home, ui = _made(monkeypatch, tmp_path)
    started, ticked, drawn, answered = (threading.Event() for _ in range(4))
    seen: dict[str, bool] = {}
    real = ui.inbox_boxes.draw

    def draw(*a, **k):
        started.set()
        seen["loop ran while drawing"] = ticked.wait(5)
        got = real(*a, **k)
        drawn.set()
        return got

    async def usage():
        seen["boxes drawn under usage"] = await _until(drawn.is_set)
        answered.set()

    async def whoami():
        assert await _until(started.is_set)
        ticked.set()
        seen["whoami outlasted both"] = await _until(lambda: drawn.is_set() and answered.is_set())

    with TestClient(ui.create_app()) as c:
        _settle(c)
        monkeypatch.setattr(ui.inbox_boxes, "draw", draw)
        home.before = {"usage": usage, "whoami": whoami}
        assert c.get("/inbox").status_code == 200
    assert seen == {"loop ran while drawing": True, "boxes drawn under usage": True, "whoami outlasted both": True}


@pytest.mark.parametrize("kept", [True, False])
def test_the_banner_is_this_loads_whoami_and_a_failed_one_keeps_the_last(tmp_path, monkeypatch, kept):
    home, ui = _made(monkeypatch, tmp_path)
    monkeypatch.setattr(rows, "KEEP", kept)

    async def late():
        await asyncio.sleep(0.3)  # answered after the boxes

    with TestClient(ui.create_app()) as c:
        if kept:
            _settle(c)
        assert "whonote" not in c.get("/inbox").text
        home.answers["whoami"], home.before["whoami"] = UNKNOWN, late
        assert "whonote" in c.get("/inbox").text
        home.fail["whoami"] = RuntimeError("no answer")
        r = c.get("/inbox")
        assert r.status_code == 200 and "whonote" in r.text


def test_a_due_settings_read_does_not_hold_the_inbox_and_a_new_or_stale_one_does(tmp_path, monkeypatch):
    home, ui = _made(monkeypatch, tmp_path)
    release = threading.Event()

    async def held():
        await _until(release.is_set)

    def waits(c: TestClient) -> bool:
        """Whether the Inbox's load waits on a held settings read, which a timer then releases."""
        release.clear()
        timer = threading.Timer(0.6, release.set)
        timer.start()
        t0 = time.monotonic()
        assert c.get("/inbox").status_code == 200
        took = time.monotonic() - t0
        release.set()
        timer.cancel()
        return took >= 0.55

    monkeypatch.setattr(ui, "DEFS_TTL", 0.0)  # every read of the settings is due
    with TestClient(ui.create_app()) as c:
        home.before["settings"] = held
        assert waits(c), "never made"
        assert not waits(c), "only due again"
        r = c.post("/api/settings/person", json={"terminal": {"copy_on_select": True}})
        assert r.status_code == 200, r.text
        assert waits(c), "made stale by a write here"


def test_the_usage_hover_names_the_kept_sessions_and_the_chips_are_the_usage_answers(tmp_path, monkeypatch):
    home, ui = _made(monkeypatch, tmp_path)
    home.answers["usage"] = {"p1": QUOTA, "p2": {**QUOTA, "account": "nobody-runs"}}
    home.fleet = [rec("worker-ends", home.root, profile="p1"), rec("worker-other", home.root, profile="p3")]
    with TestClient(ui.create_app()) as c:
        _settle(c)
        home.fleet = [rec("worker-new", home.root, profile="p1"), rec("worker-ends", home.root, profile="p1")]
        home.fleet[1]["state"] = "exited"
        page = c.get("/inbox").text
        chip = page[page.index('id="usagechip"') : page.index('id="usagemore"')]
        assert "worker-ends" in chip and "worker-new" not in chip
        # an account in the answer has its chip though no kept record runs under it, one not in it none though one does
        assert 'data-account="Claude · nobody-runs"' in chip and "worker-other" not in chip and "p3" not in chip
        _rebuild(c, lambda got: "worker-new" in str(ui_rows(c).records()))
        page = c.get("/inbox").text
        chip = page[page.index('id="usagechip"') : page.index('id="usagemore"')]
        assert "worker-new" in chip and "worker-ends" not in chip


@pytest.mark.parametrize("failing", ["usage", "gate", "host"])
def test_a_chip_read_that_fails_is_that_chips_absence(tmp_path, monkeypatch, failing):
    home, ui = _made(monkeypatch, tmp_path)
    home.answers["usage"] = {"p1": QUOTA}
    with TestClient(ui.create_app()) as c:
        _settle(c)
        home.fail[failing] = RuntimeError("refused")
        r = c.get("/inbox")
    assert r.status_code == 200 and "which mirror?" in r.text
    assert ('data-account="Claude · paul"' in r.text) is (failing != "usage")
    assert ('class="mono reading hidden" id="buildchip"' in r.text) is (failing == "host")


def test_a_build_reads_the_boards_once_off_the_loop_and_a_new_checkout_shows_after_the_next(tmp_path, monkeypatch):
    home, ui = _made(monkeypatch, tmp_path)
    offered = [{"label": "first-repo", "root": "/r/first", "board": "/r/first/b.md"}]
    on_loop: list[bool] = []
    real = ui.board_choices

    def counted(*a):
        if not ui._DERIVING.get():
            return real(*a)
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return real(*a)

    monkeypatch.setattr("shiftlead.ui.inbox._board_choices", lambda roots: list(offered))
    monkeypatch.setattr(ui, "board_choices", counted)
    with TestClient(ui.create_app()) as c:
        _settle(c)
        before = ui_rows(c).builds
        assert on_loop == [False] * before
        offered.append({"label": "second-repo", "root": "/r/second", "board": "/r/second/b.md"})
        for url in ("/inbox", "/inbox/m-1"):
            page = c.get(url).text
            assert "first-repo" in page and "second-repo" not in page, url
        _rebuild(c, lambda got: len(got["choices"]) == 2)
        for url in ("/inbox", "/inbox/m-1"):
            assert "second-repo" in c.get(url).text, url
        assert on_loop == [False] * ui_rows(c).builds


def test_render_holds_the_wait_for_its_worker_thread(tmp_path, monkeypatch):
    home, ui = _made(monkeypatch, tmp_path)
    real = asyncio.to_thread

    async def late(fn, *a, **k):
        if fn.__name__ in ("draw_boxes", "make"):  # the route's own two calls; the gzip's and the chip's are not
            await asyncio.sleep(0.1)
        return await real(fn, *a, **k)

    with TestClient(ui.create_app()) as c:
        _settle(c)
        monkeypatch.setattr(asyncio, "to_thread", late)
        header = c.get("/inbox").headers["server-timing"]
        monkeypatch.undo()
    steps = {p.split(";")[0].strip(): float(p.split("dur=")[1]) for p in header.split(",")}
    assert steps["render"] >= 200, header  # two worker calls, the boxes' and the page's
    assert steps["total"] - steps["render"] - steps["rows"] < 30, header


# ---- the build chip of a promoted copy ----

LIVE, MAIN = "a" * 40, "b" * 40


def _info(root, source, live: str = LIVE) -> dict:
    reading = {"root": str(root), "live": live, "main": MAIN, "ahead": 1, "pending": [{"sha": MAIN, "subject": "s"}]}
    reading["acts"] = {"settles_in": 360}
    return {"built_from": {"source": str(source), "commit": LIVE}, "promotes": {"repo": reading}}


def _chip(monkeypatch, info: dict) -> tuple[dict, list[list[str]]]:
    ran: list[list[str]] = []
    real = common.build.subprocess.run

    def run(args, *a, **k):
        ran.append(list(args))
        return real(args, *a, **k)

    monkeypatch.setattr(common.build.subprocess, "run", run)
    return common.build_chip(info), ran


def _git_measured(ran: list[list[str]]) -> bool:
    return any("rev-list" in args or any(".." in str(x) for x in args) for args in ran)


@pytest.mark.parametrize("linked", [False, True])
def test_the_build_chip_knows_a_copy_built_from_the_homes_own_tree(tmp_path, monkeypatch, linked):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root = tmp_path / "repo"
    root.mkdir()
    tree = promote.repo_dir("repo") / "tree"
    tree.mkdir(parents=True)
    source = tree
    if linked:
        source = tmp_path / "link"
        source.symlink_to(tree)
    chip, ran = _chip(monkeypatch, _info(root, source))
    assert not _git_measured(ran), ran
    assert chip["href"] == "/queue#promote-repo" and chip["link"] == "main +1"
    assert "auto on" in chip["title"] and "measured from this checkout" not in chip["title"]


@pytest.mark.parametrize("other", ["another repo's tree", "another live commit"])
def test_the_build_chip_measures_as_before_where_the_reading_is_not_its_own(tmp_path, monkeypatch, other):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root = tmp_path / "repo"
    root.mkdir()
    tree = promote.repo_dir("elsewhere" if other == "another repo's tree" else "repo") / "tree"
    tree.mkdir(parents=True)
    chip, _ = _chip(monkeypatch, _info(root, tree, live=MAIN if other == "another live commit" else LIVE))
    assert "href" not in chip and "auto on" not in chip["title"]


def test_built_here_takes_the_checkout_and_its_tree_and_a_link_to_either(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    root, elsewhere = tmp_path / "repo", promote.repo_dir("other") / "tree"
    tree = promote.repo_dir("repo") / "tree"
    for d in (root, tree, elsewhere):
        d.mkdir(parents=True)
    for i, (target, want) in enumerate(((root, True), (tree, True), (elsewhere, False))):
        link = tmp_path / f"link{i}"
        link.symlink_to(target)
        assert promote.built_here(str(root), str(target)) is want
        assert promote.built_here(str(root), str(link)) is want
