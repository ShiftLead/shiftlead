"""Grok Build's sessions started outside ShiftLead, its sign-in screen and its instructions file (design §4.3 *The
third adapter: Grok Build*, *Reads*, TD-3615), each on what was captured from the tool; its background commands are
the conformance suite's."""

from __future__ import annotations

import json
import shutil

import pytest
from conformance._harness import RecordedProc, fixture

from sessionorc import adapters
from shiftlead import profiles as profiles_mod
from shiftlead.adapters.grok import GrokAdapter

NEW = "01a2a345-9895-7ee1-b5e5-11fcb9a56041"


def _procs() -> dict:
    return json.loads(fixture("grok", "captured/procs/background.json").read_text(encoding="utf-8"))["procs"]


def _home(tmp_path, monkeypatch, rows: str | None = None, *, logged: bool = True):
    """A home holding the captured list, and the captured conversation's `summary.json` beside a log."""
    home = tmp_path / "gh"
    home.mkdir()
    captured = fixture("grok", "captured/external/active_sessions.json").read_text(encoding="utf-8")
    (home / "active_sessions.json").write_text(captured if rows is None else rows, encoding="utf-8")
    if logged:
        sdir = home / "sessions" / "work" / NEW
        sdir.mkdir(parents=True)
        shutil.copy(fixture("grok", "captured/external/summary.json"), sdir / "summary.json")
        (sdir / "updates.jsonl").write_text("", encoding="utf-8")
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.setenv("GROK_HOME", str(home))
    monkeypatch.setattr(profiles_mod, "load", lambda *a, **k: ({}, None))
    return home


def _grok() -> GrokAdapter:
    # the captured pid's start, so the captured list reads as held by a live process
    return GrokAdapter(proc=RecordedProc(_procs()))


def test_a_hand_started_session_is_named_once_and_by_its_newest_conversation(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    got = _grok().external_sessions()
    assert [(e.adapter, e.tool_id, e.name, e.status) for e in got] == [("grok", NEW, "hello", None)]
    assert got[0].cwd.endswith("/work") and got[0].started


def test_a_session_with_no_log_yet_is_named_by_its_id(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch, logged=False)
    assert [e.name for e in _grok().external_sessions()] == [NEW]


def test_a_profile_home_and_the_default_home_are_each_read_once(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    prof = profiles_mod.Profile(name="g", adapter="grok", config_dir=str(home))
    monkeypatch.setattr(profiles_mod, "load", lambda *a, **k: ({"g": prof}, None))
    assert [e.tool_id for e in _grok().external_sessions()] == [NEW]
    monkeypatch.setenv("GROK_HOME", str(tmp_path / "none"))  # the profile's alone now
    assert [e.tool_id for e in _grok().external_sessions()] == [NEW]


@pytest.mark.parametrize("change", ["gone", "another"])
def test_a_row_whose_process_is_gone_or_is_another_is_dropped(tmp_path, monkeypatch, change):
    _home(tmp_path, monkeypatch)
    procs = _procs()
    for p in procs.values():
        p["stat"]["start"] += 1
    proc = RecordedProc({} if change == "gone" else procs)
    assert GrokAdapter(proc=proc).external_sessions() == []


def test_no_list_is_no_session_and_an_unreadable_one_holds_the_adapter_blind(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch, "not json")
    with pytest.raises(ValueError):
        _grok().external_sessions()
    monkeypatch.setattr(adapters, "_REGISTRY", {"grok": _grok()})
    assert adapters.external_sessions() == {"items": [], "blind": ["grok"]}
    (home / "active_sessions.json").unlink()
    assert _grok().external_sessions() == []


def test_the_sign_in_screen_waits_for_the_person_at_any_pane_height():
    rows = fixture("grok", "captured/panes/sign-in.txt").read_text(encoding="utf-8").splitlines()
    while not rows[-1].strip():  # as `capture_tail` hands them, the blank rows under the screen dropped
        rows.pop()
    for tail in (rows, rows[-15:], rows[-1:], [rows[-1], "", ""]):
        m = _grok().explain(tail)
        assert m and m.state == "needs-you" and m.pending.kind == "question", tail
    assert _grok().explain(["ctrl+q  quit", "  Shift+Tab:mode  │  Ctrl+x:shortcuts"]) is None


def test_the_instructions_file_is_the_one_the_tool_sent():
    sent = json.loads(fixture("grok", "captured/instructions.json").read_text(encoding="utf-8"))["content"]
    text = sent if isinstance(sent, str) else json.dumps(sent)
    assert f"MARK-{GrokAdapter.instructions_file}-MARK" in text and "MARK-GROK.md-MARK" not in text


def test_one_process_with_a_session_in_each_of_two_directories_names_both(tmp_path, monkeypatch):
    """The captured list after a `/fork --worktree`: one pid, two rows, two directories."""
    rows = fixture("grok", "captured/external/active_sessions_fork.json").read_text(encoding="utf-8")
    listed = json.loads(rows)
    assert len({(r["pid"], r["pid_start"]) for r in listed}) == 1 and len({r["cwd"] for r in listed}) == 2
    _home(tmp_path, monkeypatch, rows, logged=False)
    stat = {"ppid": 1, "sid": 1, "tty_nr": 0, "start": listed[0]["pid_start"]}
    proc = RecordedProc({str(listed[0]["pid"]): {"stat": stat}})
    got = GrokAdapter(proc=proc).external_sessions()
    assert sorted((e.cwd, e.tool_id) for e in got) == sorted((r["cwd"], r["session_id"]) for r in listed)
