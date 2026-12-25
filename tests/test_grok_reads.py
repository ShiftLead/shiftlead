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


# -- subagents and forks (TD-3649): a capture's own home, its sessions under one cwd ------------------------------

FG, FG_CHILD = "01a2ac30-06de-74c2-b797-7bc311941a29", "01a2ac30-18ec-7b73-aa2d-1056ca02cdb3"
BG, BG_CHILD = "01a2ac30-a035-70f2-ba83-291f8aa60b2d", "01a2ac30-d49f-7251-b843-f09853ac4bfd"
FORK = "01a2ac32-9eed-7440-a44b-a79c5251035d"
TWO, TWO_INSIDE = "01a2ac33-5d6a-74e2-ac88-8c95e9c21a01", "01a2ac33-7e91-7ef3-aebb-fd0474aa8fe5"
TWO_LATE = "01a2ac34-a1fc-71d2-a14e-cbd20ce8750a"


def _captured(home: Path, *ids: str) -> Path:
    for sid in ids:
        shutil.copytree(FIXTURES / "spend" / sid, home / "sessions" / "slug" / sid)
    return home / "sessions" / "slug"


def _ledger(sid: str) -> tuple[int, int]:
    """A captured session's input tokens (uncached and cached) and output, over the turns of its own log."""
    lines = (FIXTURES / "spend" / sid / "updates.jsonl").read_text().splitlines()
    ups = [json.loads(line)["params"]["update"] for line in lines]
    used = [u["usage"] for u in ups if u["sessionUpdate"] == "turn_completed"]
    return sum(u["inputTokens"] for u in used), sum(u["outputTokens"] for u in used)


def _total(turns: list[dict]) -> tuple[int, int]:
    return sum(t["input"] + t["cache_read"] + t["cache_write"] for t in turns), sum(t["output"] for t in turns)


def _spent(home: Path, cursors: dict | None = None) -> dict:
    return grok.GrokAdapter().spend("t", cursors)


def test_a_subagent_that_ends_inside_the_turn_is_counted_once(home):
    _captured(home, FG, FG_CHILD)
    turns = _spent(home)["turns"]
    # the parent's one turn made three calls, one of them the child's (10862 input): nothing is added for it
    assert _total(turns) == _ledger(FG) == (44400, 337)
    assert _ledger(FG_CHILD)[0] == 10862 and not any(t["subagent"] for t in turns)


def test_a_background_subagent_that_outlives_its_turn_is_counted_once_from_its_own_log(home):
    _captured(home, BG, BG_CHILD)
    turns = _spent(home)["turns"]
    [late] = [t for t in turns if t["subagent"]]
    assert _total([late]) == _ledger(BG_CHILD) == (22005, 227)
    assert late["cost"] == pytest.approx(263640000 / 1e10) and late["conversation"] == BG
    assert late["source"].endswith(f"{BG}/updates.jsonl") and late["context"] > 0
    # with it the turns are the tool's own session total (`usage.json`'s 74363 input, 2013 + 227 output)
    assert _total(turns)[0] == 74363 and len({t["id"] for t in turns}) == len(turns) == 3


def test_of_two_background_subagents_only_the_one_that_outlived_its_turn_is_added(home):
    _captured(home, TWO, TWO_INSIDE, TWO_LATE)
    turns = _spent(home)["turns"]
    [late] = [t for t in turns if t["subagent"]]
    assert _total([late]) == _ledger(TWO_LATE)
    assert _total(turns)[0] == _ledger(TWO)[0] + _ledger(TWO_LATE)[0] == 155430  # `usage.json`'s session total


def test_a_late_subagent_is_counted_once_however_the_reads_fall(home):
    log = _captured(home, BG, BG_CHILD) / BG / "updates.jsonl"
    lines = log.read_bytes().splitlines(keepends=True)
    log.write_bytes(b"")
    cursors: dict = {}
    seen: list[dict] = []
    for line in lines:  # a read after every line: the spawn and the spawning turn are behind the cursor at the end
        with log.open("ab") as f:
            f.write(line)
        got = _spent(home, cursors)
        cursors = got["cursors"]
        seen += got["turns"]
    assert _total(seen)[0] == 74363 and len(seen) == 3


def test_a_forks_copied_turns_are_counted_once(home):
    _captured(home, BG, BG_CHILD, FORK)
    turns = _spent(home)["turns"]
    [own] = [t for t in turns if t["conversation"] == FORK]  # the fork's one turn; its two copied ones are none
    assert _total([own]) == (19023, 34) and not own["subagent"]
    assert own["context"] == 18186  # its own updates, not a copied one's
    assert _total(turns)[0] == 93386  # the fork's `usage.json`: the source's three and its own, each once


def test_the_turn_that_left_a_subagent_running_is_weighed_and_the_child_once(home):
    """TD-3990: the tool puts no cost on the spawning turn, so the ledger weighs its tokens."""
    _captured(home, BG, BG_CHILD)
    result = _spent(home)
    [spawning] = [t for t in result["turns"] if t["cost"] is None]
    priced = [t for t in result["turns"] if t["cost"] is not None]
    ledger: dict = {}
    now = datetime.fromisoformat(spawning["at"].replace("Z", "+00:00"))
    assert seats.take(ledger, "h", result, [], None, seats.WEIGHTS, now)
    [day] = ledger["days"].values()
    [m] = day[seats.OUTSIDE]["models"].values()
    weight = seats.WEIGHTS["grok"]
    worth = sum(spawning[k] * weight.get(k, weight["input"]) for k in seats.KINDS) / 1e6
    assert worth > 0 and m.get("unweighed", 0) == 0
    # the two priced turns (the wake and the child's own) keep the tool's figures; nothing else is added
    assert m["figure"] == pytest.approx(sum(t["cost"] for t in priced) + worth, abs=1e-5)
    assert m["turns"] == 3 and m["subagent"] == 1
    assert sum(m[k] for k in ("input", "cache_read", "cache_write")) == 74363  # no token counted twice


def test_the_shipped_grok_weights_are_the_tools_own_prices(home):
    """Every captured turn the tool priced is what the weights would have made of it (1.0.116, under 200k)."""
    _captured(home, FG, FG_CHILD, BG, BG_CHILD, TWO, TWO_INSIDE, TWO_LATE)
    priced = [t for t in _spent(home)["turns"] if t["cost"] is not None]
    assert len(priced) >= 5
    for t in priced:
        tokens = {k: t[k] for k in seats.KINDS}
        fig, _billed = seats.figure_of(t | {"cost": None}, tokens, None, seats.WEIGHTS)
        assert fig == pytest.approx(t["cost"], abs=1e-6), t["id"]


@pytest.mark.parametrize(
    "model, output",
    [("grok-4.7-build", 6), ("grok-4.7-build-fast", 12), ("grok-4.6", 6), ("grok-4.20-0309-reasoning", 2.5)],
)
def test_each_grok_model_is_weighed_at_its_own_price(model, output):
    assert seats.weight_for(model, seats.WEIGHTS)["output"] == output
