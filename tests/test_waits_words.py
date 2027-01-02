"""An entry says what it waits for — the words (design §4.4 *An entry says what it waits for*, §4.7
`ao repo`, §4.5a *team card: Repo facet*, *card: compact* and *Repo page: waits mark*; TD-715, built by
TD-716 slice 2): `ao repo` says what each row waits for and that a member's lane only waits, the
lanes line counts *n waiting*, the card draws *n waiting* in grey, the Repo page's row draws the mark,
and a waiting entry is not counted pickable."""

from __future__ import annotations

import pathlib
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from sessionorc import ledger, settle
from shiftlead import teamrun
from shiftlead.ui import repo as repo_ui

NOW = datetime.now(UTC)
TOMORROW = (NOW.date() + timedelta(days=1)).isoformat()
LATER = (NOW.date() + timedelta(days=9)).isoformat()
GRINDER = ["free-pick", "owner:grinder"]


def _entry(n: int, waits: str = "") -> str:
    """An entry whose wait is `until <date> — …` or `event — <why>`, written as its gate: `until <date>`, or
    `event (e<n>)` with an Event section whose line is the why (TD-1398: no `**Waits:**` line is read)."""
    head = f"## TD-{n:03d}: entry {n}\n\n**Priority:** Medium\n**Owner:** grinder\n**Kind:** build\n"
    body = "\n**Why:** a reason.\n"
    if waits.startswith("until "):
        head += f"**Blocked by:** until {waits.split()[1]}\n"
    elif waits.startswith("event"):
        head += f"**Blocked by:** event (e{n})\n"
        body += f"\n**Event (e{n}):** {waits.partition('— ')[2]}\ncheck: pr-merged o/r#5\n"
    return head + "**Status:** Open\n" + body


def _read(*parts: str) -> list[dict]:
    return settle.mark_waits(ledger.entries("# Ledger\n\n" + "\n".join(parts)), NOW)


def _three() -> list[dict]:
    """TD-001 free; TD-002 until tomorrow; TD-003 on an event; TD-004 until a later day."""
    return _read(
        _entry(1),
        _entry(2, f"until {TOMORROW} — CI runs on or after then"),
        _entry(3, "event — the next cadence-sync PR, which nobody in the lane can open on its own"),
        _entry(4, f"until {LATER} — the window resets"),
    )


def test_the_words_of_a_wait():
    by = {e["id"]: e for e in _three()}
    assert teamrun.wait_words(by["TD-001"]) == ""
    assert teamrun.wait_words(by["TD-002"]) == f"waits until {TOMORROW}"
    assert teamrun.wait_words(by["TD-002"], short=True) == f"waits until {TOMORROW[5:]}"
    assert teamrun.wait_words(by["TD-003"]).startswith("waits: the next cadence-sync PR, which nobody")
    short = teamrun.wait_words(by["TD-003"], short=True)
    assert short.endswith("…") and len(short) <= len("waits: ") + teamrun.WAIT_CLAMP
    assert teamrun.wait_line(by["TD-002"]) == f"until {TOMORROW}"
    assert teamrun.wait_line(by["TD-003"]).startswith("event (e3) — the next cadence-sync PR, which nobody")
    # a wait whose day has begun says nothing: the words read the home's mark, not the line
    assert teamrun.wait_words(settle.mark_waits([by["TD-002"]], NOW + timedelta(days=1))[0]) == ""


def test_a_waiting_entry_is_not_counted_pickable():
    entries = _three()
    assert ledger.counts(entries)["pickable"] == 1


def test_the_repo_pages_row_draws_the_waits_mark():
    entries = _three()
    r = {"ledger": {"entries": entries}}
    rows = {e["id"]: e for lst in repo_ui.ledger_lists(r, [], NOW) for e in lst["rows"]}
    assert rows["TD-001"]["wait"] == "" and rows["TD-002"]["wait"] == f"waits until {TOMORROW[5:]}"
    assert rows["TD-002"]["wait_line"] == f"until {TOMORROW}"
    assert rows["TD-003"]["wait"].startswith("waits: the next") and rows["TD-003"]["wait"].endswith("…")
    src = (pathlib.Path(repo_ui.__file__).parent / "templates" / "queue_row.html").read_text(encoding="utf-8")
    assert '<span class="meta waits" title="{{ e.wait_line }}">· {{ e.wait }}</span>' in src


@pytest.fixture
def git_repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "main"], check=True)
    return root


def _ao_repo_of_the_waiting_rows(git_repo, monkeypatch, capsys) -> str:
    from shiftlead import cli

    entries = _three()
    reading = {str(git_repo): {"name": "r", "root": str(git_repo), "prs": {"open": []},
                               "ledger": {"entries": entries, "by_kind": {"pickable": 4}}}}  # fmt: skip
    records = [
        {"id": "w1", "name": "grinder-1", "lane": GRINDER, "state": "idle", "out_of_work": {"at": "x"}},
        {"id": "w2", "name": "grinder-2", "lane": GRINDER, "state": "idle"},
    ]
    fleet = [{**r, "repo": str(git_repo), "team": "ao-grind"} for r in records]
    fleet[1]["progress"] = [{"ref": "TD-001", "status": "claimed"}]
    monkeypatch.setattr(
        cli,
        "call_sync",
        lambda rpc, **kw: {"repos": reading, "list": fleet, "doing_log": {}, "queue": {}, "inbox": {}}[rpc],
    )
    monkeypatch.chdir(git_repo)
    assert cli.main(["repo"]) == 0
    return capsys.readouterr().out


def test_ao_repo_says_what_each_row_waits_for(git_repo, monkeypatch, capsys):
    out = _ao_repo_of_the_waiting_rows(git_repo, monkeypatch, capsys)
    row = next(line for line in out.splitlines() if " TD-002 " in line)
    assert f"grinder waits until {TOMORROW}" in row
    assert "grinder waits: the next cadence-sync PR" in next(line for line in out.splitlines() if " TD-003 " in line)
    assert "grinder-1 is out of work with" not in out
