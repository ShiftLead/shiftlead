"""The reads of Grok Build's session log beyond what the conformance suite holds for every adapter (design §4.3
*The third adapter: Grok Build*, *Reads*, TD-3614)."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from sessionorc import seats
from shiftlead import profiles
from shiftlead.adapters import grok
from shiftlead.adapters.grok import transcript

pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).parent / "conformance" / "fixtures" / "grok" / "captured"


def _session(home: Path, name: str, log: str, cwd: str = "/w", kind: str | None = None) -> Path:
    """A captured log placed as session `name` of `cwd` under `home`, its `summary.json` naming them."""
    out = home / "sessions" / "slug" / name
    out.mkdir(parents=True)
    shutil.copy(FIXTURES / "transcripts" / f"{log}.jsonl", out / "updates.jsonl")
    doc = json.loads((FIXTURES / "transcripts" / f"{log}.summary.json").read_text())
    doc["info"] = {"id": name, "cwd": cwd}
    if kind:
        doc["session_kind"] = kind
    (out / "summary.json").write_text(json.dumps(doc))
    return out / "updates.jsonl"


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "ao"))
    (tmp_path / "ao").mkdir()
    (tmp_path / "ao" / "profiles.yml").write_text(
        f"default: t\nprofiles:\n  t: {{adapter: grok, account: t, config_dir: {tmp_path / 'gk'}}}\n"
    )
    return tmp_path / "gk"


def test_a_grok_turn_is_priced_by_its_own_cost_and_is_no_bill_on_a_subscription(home):
    _session(home, "s1", "tools")
    turns = grok.GrokAdapter().spend("t", {})["turns"]
    assert len(turns) == 2
    for t in turns:
        assert t["cost"] > 0 and t["model"].startswith("grok-")
        tokens = {k: t[k] for k in ("input", "output", "cache_read", "cache_write")}
        figure, billed = seats.figure_of(t, tokens, None, seats.WEIGHTS)
        assert figure == pytest.approx(t["cost"]) and billed is False


def test_cost_is_the_logs_ticks_and_cached_tokens_are_not_input(home):
    _session(home, "s1", "failed")
    [turn] = grok.GrokAdapter().spend("t", {})["turns"]
    assert turn["cost"] == pytest.approx(71325200 / 1e10)
    assert (turn["input"], turn["cache_read"], turn["output"]) == (17854 - 10112, 10112, 73)


def test_a_subagents_log_is_neither_charged_nor_listed(home, tmp_path):
    _session(home, "parent", "tools")
    _session(home, "child", "tools", kind="subagent")
    _session(home, "again", "tools", kind="subagent_resume")
    ad = grok.GrokAdapter()
    assert {t["conversation"] for t in ad.spend("t", {})["turns"]} == {"parent"}
    assert [c.id for c in ad.conversations(Path("/w"), "t")] == ["parent"]


def test_context_after_a_compaction_is_what_the_compaction_left(tmp_path):
    log = tmp_path / "updates.jsonl"
    log.write_bytes((FIXTURES / "transcripts" / "tools.jsonl").read_bytes())
    with log.open("a") as f:
        update = {"sessionUpdate": "auto_compact_completed", "tokens_before": 19192, "tokens_after": 4000}
        f.write(json.dumps({"timestamp": 1795056051, "params": {"update": update}}) + "\n")
    assert transcript.context(log, tmp_path) == {"tokens": 4000, "at": "2026-11-19T02:40:51Z", "window": None}


def test_a_reminder_the_tool_wrote_is_no_prompt(tmp_path):
    log = tmp_path / "updates.jsonl"
    update = {"sessionUpdate": "user_message_chunk"}
    lines = [
        {"params": {"update": update | {"content": {"type": "text", "text": t}}}}
        for t in ("<system-reminder>\na background task ended\n</system-reminder>", "go on")
    ]
    log.write_text("".join(json.dumps(x) + "\n" for x in lines))
    found, _reply, _cursor = transcript.prompts(log)
    assert [p.text for p in found] == ["go on"]


def test_a_metered_grok_profile_is_still_refused_at_load(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    (tmp_path / "profiles.yml").write_text(
        f"profiles:\n  k: {{adapter: grok, account: k, billing: metered, config_dir: {tmp_path / 'g'}}}\n"
    )
    with pytest.raises(ValueError, match="k is metered, but grok reports no spend"):
        profiles.load()[0]


@pytest.mark.parametrize("read_before", [0, 2])
def test_a_turn_of_several_calls_is_marked_by_one_calls_context_not_their_sum(home, read_before):
    """`summed.jsonl` is a captured turn of 8 calls: 1.4M input summed, 188,609 tokens at its largest. The
    readings an earlier pass already read still count (`read_before` lines of the log behind the cursor)."""
    log = _session(home, "s1", "tools")
    lines = (FIXTURES / "transcripts" / "summed.jsonl").read_bytes().splitlines(keepends=True)
    log.write_bytes(b"".join(lines))
    cursor = sum(len(x) for x in lines[:read_before])
    result = grok.GrokAdapter().spend("t", {str(log): cursor})
    [turn] = result["turns"]
    assert turn["input"] + turn["cache_read"] + turn["cache_write"] == 1_399_012
    assert turn["context"] == 188_609
    ledger: dict = {}
    now = datetime.fromisoformat(turn["at"]) + timedelta(minutes=1)
    seats.take(ledger, "h", result, [], None, seats.WEIGHTS, now)
    [row] = [m for day in ledger["days"].values() for r in day.values() for m in r["models"].values()]
    assert row["figure"] > 0 and row["past_200k"] == 0 and row["past_300k"] == 0


def test_a_summed_turn_no_update_sizes_is_past_no_mark(home):
    log = _session(home, "s1", "tools")
    log.write_bytes((FIXTURES / "transcripts" / "summed.jsonl").read_bytes().splitlines(keepends=True)[-1])
    [turn] = grok.GrokAdapter().spend("t", {})["turns"]
    assert turn["context"] == 0
