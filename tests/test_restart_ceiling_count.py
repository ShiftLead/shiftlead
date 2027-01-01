"""TD-249 slice 3, design §4.9a *What counts toward the ceiling*: the `restarts` entries inside `RESTART_WINDOW` — a
crash, a fill and a failed replay."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sessionorc.agent_common import RESTART_CEILING, RESTART_WINDOW, _counted

NOW = datetime(2026, 9, 30, 12, 0, tzinfo=UTC)


def _iso(t: datetime) -> str:
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _entry(minutes_ago: int, why: str = "wanted", done=None, **more) -> dict:
    entry = {"at": _iso(NOW - timedelta(minutes=minutes_ago)), "why": why, **more}
    if done is not None:
        entry.update(done=[{"ref": ref, "pr": pr} for ref, pr in done], left=[])
    return entry


@pytest.mark.unit
def test_three_crashes_are_the_ceiling_whatever_their_runs_had_reported():
    crashes = [_entry(30 - i, "crash", done=[]) for i in range(RESTART_CEILING)]
    assert _counted(crashes, NOW) == crashes
    busy = [_entry(30 - i, "crash", done=[(f"TD-{i}", 900 + i)]) for i in range(RESTART_CEILING)]
    assert _counted(busy, NOW) == busy


@pytest.mark.unit
def test_outside_the_window_nothing_counts_and_a_fill_and_a_failed_replay_count():
    gone = _entry(int(RESTART_WINDOW.total_seconds() // 60) + 1, "crash")
    fill = _entry(10, "fill")
    failed = _entry(5, done=[("TD-7", 850)], error="create: boom")
    assert _counted([gone, fill, failed, "junk"], NOW) == [fill, failed]
