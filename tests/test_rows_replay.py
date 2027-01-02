"""`scripts/rows_replay.py` (design §4.4 *What a build costs, and what is not kept*; TD-3410): the capture is made by
reads alone, outside any repository, and never asks for the person inbox; a replay builds on it and times it."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import stat
from pathlib import Path

import pytest
from test_ui_rows import _Home, _home_app

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "rows_replay.py"


@pytest.fixture
def replay():
    spec = importlib.util.spec_from_file_location("rows_replay", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _captured(replay, ui, home) -> tuple[dict, list[str]]:
    asked: list[str] = []

    async def call(method, **kw):
        asked.append(method)
        async with ui.LocalClient() as c:
            return await c.call(method, **kw)

    return asyncio.run(replay.capture(call)), asked


def test_a_capture_never_asks_for_the_person_inbox_and_refuses_what_is_no_read(replay, tmp_path, monkeypatch):
    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    got, asked = _captured(replay, ui, home)
    assert not {"inbox", "intake"} & set(asked)
    assert {"repos", "list", "queue", "doing_log", "usage", "gate", "whoami"} <= set(asked)
    assert got[replay.key("repos", {"omit": ["completed"]})] == home.repos, "`repos` is asked for whole"

    async def writes(self):
        await self.call("send", id="x", text="hello")

    monkeypatch.setattr(ui.Readings, "rows_build", writes)
    asked.clear()
    with pytest.raises(replay.Refused, match="send"):
        _captured(replay, ui, home)


def test_a_capture_is_refused_inside_a_repository_and_is_its_owners_alone(replay, tmp_path, capsys):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    assert replay.main(["capture", str(tmp_path / "repo" / "got.json")]) == 2
    assert "inside a repository" in capsys.readouterr().err
    replay.save(tmp_path / "got.json", {"a": 1})
    assert stat.S_IMODE((tmp_path / "got.json").stat().st_mode) == 0o600
    assert json.loads((tmp_path / "got.json").read_text())["answers"] == {"a": 1}
    with pytest.raises(FileExistsError):
        replay.save(tmp_path / "got.json", {})


def test_a_replay_moves_the_largest_repo_and_draws_the_captured_rows(replay, tmp_path, monkeypatch):
    home = _Home(tmp_path, roots=("samscrape", "contractmatch"))
    ui = _home_app(monkeypatch, tmp_path, home)
    home.repos[home.roots[1]]["ledger"]["entries"] *= 3
    got, _asked = _captured(replay, ui, home)
    for _cls, fn in replay.PARTS.values():  # the replay wraps each in place
        at = getattr(ui, _cls) if _cls else ui
        monkeypatch.setattr(at, fn, getattr(at, fn))
    played = replay.Replay(json.loads(json.dumps(got)), mail=3, at="2026-12-17T09:00:00Z")

    async def run():
        still = await played.build("nothing moved")
        # the `queue` reading kept for the find is no row
        assert played.rows["queue"] is not None and "queue" not in played.drawn()
        assert played.rows["counts"]["n"] == {home.roots[0]: 1, home.roots[1]: 1}
        moved = await played.build("largest repo moved")
        title = (await played.call("repos"))[home.roots[1]]["ledger"]["entries"][0]["title"]
        edited = await played.build("largest repo's ledger moved")  # its content too, as a live build meets it
        return (still, moved, edited), title, await played.call("repos")

    builds, title, after = asyncio.run(run())
    for ms in builds:
        assert ms["own work"] == pytest.approx(ms["wall"] - ms["copying"]) and set(ms["parts"]) <= set(replay.PARTS)
        assert {"state rows", "sections", "Later's split"} <= set(ms["parts"])
    assert played.largest == home.roots[1] and played.moved == 2 and played.edited == 1 and not played.missing
    assert after[home.roots[1]]["ledger"]["entries"][0]["title"] == f"{title} (edit 1)", "the n moved alone before"
    assert after[home.roots[0]] == got[replay.key("repos", {"omit": ["completed"]})][home.roots[0]]
    assert len(played.drawn()["people"][ui.PERSON]["inbox"]["got"]["entries"]) == 3


def test_a_builds_end_is_timed_on_the_checkouts_own_keeper(replay, tmp_path, monkeypatch):
    """`end` (TD-3411): the keeper is handed the replay's reading, the largest repo moved, and a compare that holds the
    loop is a stall the heartbeat finds, where the keeper's own end, off the loop, is none of that length."""
    import gc
    import time

    home = _Home(tmp_path)
    ui = _home_app(monkeypatch, tmp_path, home)
    got, _asked = _captured(replay, ui, home)
    for _cls, fn in replay.PARTS.values():
        at = getattr(ui, _cls) if _cls else ui
        monkeypatch.setattr(at, fn, getattr(at, fn))
    played = replay.Replay(json.loads(json.dumps(got)))

    async def run():
        first = await played.end()
        put = played.keeper._put

        def slow(*a):
            time.sleep(0.2)  # the step on the loop, made long
            return put(*a)

        played.keeper._put = slow
        return first, await played.end()

    first, held = asyncio.run(run())
    assert first["end"] >= 0 and held["stall"] >= 190 and held["end"] >= held["stall"] - 10
    assert played.keeper.builds == 2 and played.moved == 2 and gc.isenabled()
    # the end it times is the app's: each repo's part, the Queue's view, and the rows line's own figure (TD-4842)
    assert played.keeper._kept_by_repo and played.keeper._of_reading is ui.reading_step
    assert 0 < first["keep"] <= first["end"]


def test_where_two_checkouts_rows_differ_is_said_by_path(replay):
    a = {"board": [{"id": 1, "x": 2}], "n": 1}
    assert replay.differs(a, json.loads(json.dumps(a))) == []
    assert replay.differs(a, {"board": [{"id": 1, "x": 3}]}) == [".board[0].x", ".n"]
    assert replay.differs([1], [1, 2]) == ["the whole"]
