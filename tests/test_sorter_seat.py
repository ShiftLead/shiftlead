"""The sorter's seat (design §4.9f *The sorting*, TD-3636): the record the home writes, the fill, the reading of its
answer through the transcript, every way a fill ends with none, and who may read it."""

from __future__ import annotations

import json
import shlex
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import _homes
import pytest
from _stubs import HookFedStub
from conftest import park_ticks, wait_for

from sessionorc import accounts, adapters, agent_common, intake, paths, sorting, teamstore
from sessionorc.adapters import LaunchSpec, Transcript, TranscriptEntry
from sessionorc.agent_common import RpcError
from sessionorc.agent_sorter import SorterMixin
from sessionorc.client import LocalClient
from sessionorc.models import SORTER_SENT
from sessionorc.screen import Manifest, Rule

pytestmark = pytest.mark.integration

LOGINS = """logins:
  sortstub:first: {folder: /c/first, account: acct-1}
  sortstub:second: {folder: /c/second, account: acct-2}
accounts: {}
forgotten: {}
"""
SETTINGS = """cut_over: 2026-12-01
builtins:
  default:
    models: {sorter: sonnet}
    logins: [sortstub:first, sortstub:second]
"""


class SortStub(HookFedStub):
    """A hook-fed tool that can start with no tools. Its pane reads and drops what is typed."""

    name = "sortstub"
    no_tools_args = ["--none"]
    skip_args = ["--skip"]

    def __init__(self):
        self.launches: list[dict] = []
        self.said: list[TranscriptEntry] = []
        self.refuse = ""
        self.screen = ""  # what its pane shows

    def launch(self, *, profile, resume, prompt, unattended, cwd, name="", model=None, no_tools=False):
        if self.refuse:
            raise ValueError(self.refuse)
        self.launches.append({"profile": profile, "no_tools": no_tools, "model": model, "resume": resume})
        shown = f"stty -echo; echo {shlex.quote(self.screen)}; exec cat >/dev/null"
        return LaunchSpec(argv=["sh", "-c", shown], adapter_id=f"conv-{len(self.launches)}", first_prompt=prompt)

    def read_transcript(self, session_id, cwd, profile="", *, before=None, turns=20, raw=False):
        return Transcript(path="t", size=1, entries=list(self.said))


@pytest.fixture(autouse=True)
def _sorter_written(monkeypatch):
    """The suite writes no sorter record (`_homes.no_sorter_record`); these tests are of it."""
    monkeypatch.setattr(SorterMixin, "_sorter_write", _homes.SORTER_WRITE)


@pytest.fixture
def stub(monkeypatch):
    adapters.load_all()
    s = SortStub()
    monkeypatch.setitem(adapters._REGISTRY, s.name, s)
    return s


def _row(account: str, **kw) -> dict:
    return {"state": "signed_in", "account": account, "pin": None, "models": ["sonnet"], "at_reserve": False, **kw}


@pytest.fixture
def rows(agent, monkeypatch):
    held = {"sortstub:first": _row("acct-1"), "sortstub:second": _row("acct-2")}
    monkeypatch.setattr(agent, "_tools_fresh", AsyncMock(return_value={"tools": []}))
    monkeypatch.setattr(agent, "rpc_gate", AsyncMock(return_value={"accounts": {}}))
    monkeypatch.setattr(teamstore, "login_rows", lambda *a, **kw: held)
    return held


@pytest.fixture
def repo(tmp_path, agent):
    root = tmp_path / "shopfront"
    root.mkdir()
    home = paths.home()
    (home / "repos.txt").write_text(f"{root}\n")
    (home / "hosts.yml").write_text(f"local:\n  repos_registry: {home / 'repos.txt'}\n")
    return root


@pytest.fixture
async def sorter(agent, stub, rows, repo):
    """The home cut over, its ticks parked: each look at the seat is one the test takes."""
    await park_ticks(agent)
    if agent._repos_task is not None:
        await agent._repos_task  # a tick's repo reading outlives its tick, and would drop the ledger planted here
    agent._repos[str(repo)] = {"ledger": {"entries": []}}
    (paths.home() / "logins.yml").write_text(LOGINS)
    (paths.home() / "settings.yml").write_text(SETTINGS)
    agent._read_cut_over()
    return Sorter(agent, stub)


class Sorter:
    def __init__(self, agent, stub):
        self.agent, self.stub = agent, stub
        self.now = datetime.now(UTC)

    @property
    def record(self):
        return next((s for s in self.agent.sessions.values() if s.builtin == "sorter"), None)

    async def look(self, minutes: float = 0) -> None:
        self.now += timedelta(minutes=minutes)
        records = list(self.agent.sessions.values())
        if self.record is None:
            await self.agent._sorter_write(records)
            records = list(self.agent.sessions.values())
        await self.agent._sorter_pass(self.record, self.now, records)

    def answer(self, *replies: str) -> None:
        """The session idle with its first prompt taken, its transcript holding `replies`, one per prompt."""
        self.stub.said = []
        for reply in replies:
            self.stub.said += [TranscriptEntry(kind="prompt", text="?"), TranscriptEntry(kind="text", text=reply)]
        s = self.record
        s.state, s.first_prompt, s.first_prompt_sent_at = "idle", None, self.now.isoformat()

    async def add(self, words: str, **more) -> str:
        async with LocalClient() as person:
            return (await person.call("intake_add", words=words, **more))["id"]

    async def note(self, nid: str) -> dict:
        got = intake.read_note(nid)
        assert got is not None
        return got


def said(nid: str, *parts: dict, n: int = 0) -> str:
    return json.dumps({f"{nid}.{n}": {"parts": list(parts)}})


def part(quote: str, **kw) -> dict:
    return {"quotes": [quote], "title": kw.pop("title", "Do the thing"), "place": "shopfront", **kw}


def state() -> dict:
    return json.loads((intake.intake_dir() / "sorter.json").read_text())


async def test_the_record_is_written_and_a_fill_launches_with_no_tools(sorter):
    await sorter.look()
    s = sorter.record
    assert s.id.endswith("sorter") and s.seat == {"trigger": "notes"}
    assert s.dir == str(paths.sorter_dir()) and not s.controllers
    nid = await sorter.add("mark out of stock items")
    before = len(sorter.stub.launches)
    await sorter.look()
    launch = sorter.stub.launches[before]
    assert launch["no_tools"] and launch["model"] == "sonnet" and launch["profile"] == "first"
    s = sorter.record
    note = await sorter.note(nid)
    assert note["state"] == "sorting" and note["sorting"]["session"] == s.id
    assert state()["items"] == [f"{nid}.0"]
    assert "mark out of stock items" in s.first_prompt and "shopfront" in s.first_prompt


async def test_a_usable_answer_is_drawn_and_the_session_closed(sorter):
    nid = await sorter.add("mark out of stock items")
    await sorter.look()
    sorter.answer(said(nid, part("mark out of stock items")))
    await sorter.look()
    note = await sorter.note(nid)
    assert note["state"] == "sorted" and [p["id"] for p in note["parts"]] == [f"{nid}.1"]
    assert note["parts"][0]["place"] == "shopfront" and not state()["items"]
    assert sorter.record.state in ("closed", "exited")


async def test_one_bad_item_is_sent_back_once_and_the_others_are_drawn_at_once(sorter, monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(sorter.agent, "_submit", AsyncMock(side_effect=lambda sid, ad, text: sent.append(text)))
    good, bad = await sorter.add("fix the footer"), await sorter.add("fix the header")
    await sorter.look()
    first = json.dumps(
        {f"{good}.0": {"parts": [part("fix the footer")]}, f"{bad}.0": {"parts": [part("fix the sidebar")]}}
    )
    sorter.answer(first)
    await sorter.look()
    assert (await sorter.note(good))["state"] == "sorted"
    assert (await sorter.note(bad))["state"] == "sorting"
    assert len(sent) == 1 and f"{bad}.0" in sent[0] and f"{good}.0" not in sent[0]
    sorter.answer(first, said(bad, part("fix the sidebar")))
    await sorter.look()
    note = await sorter.note(bad)
    assert note["state"] == "unsorted" and note["why"] == sorting.NO_ANSWER


async def test_words_still_left_over_are_raised_in_please_clarify(sorter, monkeypatch):
    monkeypatch.setattr(sorter.agent, "_submit", AsyncMock())
    nid = await sorter.add("fix the footer and also buy milk")
    await sorter.look()
    first = said(nid, part("fix the footer"))
    sorter.answer(first)
    await sorter.look()
    assert (await sorter.note(nid))["state"] == "sorting"
    sorter.answer(first, first)
    await sorter.look()
    note = await sorter.note(nid)
    states = [(p["state"], p["words"]) for p in note["parts"]]
    assert note["state"] == "sorted" and states == [("ready", "fix the footer"), ("clarify", "and also buy milk")]
    assert note["parts"][1]["question"] == sorting.NOT_SORTED_Q


async def test_a_retry_that_breaks_something_else_leaves_a_first_answer_whose_only_fault_was_left_over(
    sorter, monkeypatch
):
    monkeypatch.setattr(sorter.agent, "_submit", AsyncMock())
    nid = await sorter.add("fix the footer and also buy milk")
    await sorter.look()
    first = said(nid, part("fix the footer"))
    sorter.answer(first)
    await sorter.look()
    sorter.answer(first, "sorry, no")
    await sorter.look()
    note = await sorter.note(nid)
    assert note["state"] == "sorted" and [p["words"] for p in note["parts"]] == ["fix the footer", "and also buy milk"]


@pytest.mark.parametrize("how", ["ended", "lost_brief", "silent", "gone"])
async def test_a_fill_with_no_answer_gives_the_note_back_and_the_second_time_ends_it(sorter, how):
    nid = await sorter.add("fix the footer")
    for n in (1, 2):
        await sorter.look()
        assert (await sorter.note(nid))["state"] == "sorting", n
        s = sorter.record
        if how == "ended":
            async with LocalClient() as person:
                await person.call("kill", id=s.id)
        elif how == "lost_brief":
            s.first_prompt_error = "not taken"
        elif how == "gone":
            s.adapter_id = "another"
        await sorter.look(minutes=11 if how == "silent" else 0)
        if how == "gone":
            sorter.record.state = "exited"
        note = await sorter.note(nid)
        assert note["state"] == ("new" if n == 1 else "unsorted")
    assert note["why"] == sorting.STOPPED


async def test_a_limited_login_is_passed_over_with_no_try_until_its_reset(sorter, rows):
    nid = await sorter.add("fix the footer")
    await sorter.look()
    s = sorter.record
    s.state, s.limited_reset = "limited", (sorter.now + timedelta(hours=2)).isoformat()
    await sorter.look()
    note = await sorter.note(nid)
    assert note["state"] == "new" and not note.get("fails")
    assert not s.login_moves
    await sorter.look()
    assert sorter.record.login == "sortstub:second", "the next login down at once"
    s = sorter.record
    s.state, s.limited_reset = "limited", (sorter.now + timedelta(hours=3)).isoformat()
    await sorter.look()
    launches = len(sorter.stub.launches)
    await sorter.look(minutes=30)
    note = await sorter.note(nid)
    assert len(sorter.stub.launches) == launches, "never on a login limited before its reset"
    assert note["why"].startswith("at its limit until ") and not note.get("fails")


async def test_no_usable_login_waits_with_why_and_a_freed_one_sorts_it(sorter, rows):
    rows.update(
        {"sortstub:first": _row("acct-1", at_reserve=True), "sortstub:second": _row("acct-2", state="signed_out")}
    )
    nid = await sorter.add("fix the footer")
    await sorter.look()
    note = await sorter.note(nid)
    assert note["state"] == "new" and note["why"] == "no login can run the sorting: see Built-in seats"
    rows["sortstub:second"] = _row("acct-2")
    await sorter.look()
    assert (await sorter.note(nid))["state"] == "sorting" and sorter.record.login == "sortstub:second"


async def test_a_login_gated_under_a_fill_closes_it_with_no_try(sorter, rows):
    nid = await sorter.add("fix the footer")
    await sorter.look()
    rows["sortstub:first"] = _row("acct-1", at_reserve=True)
    sorter.record.state = "working"
    await sorter.look()
    note = await sorter.note(nid)
    assert note["state"] == "new" and not note.get("fails")
    await sorter.look()
    assert sorter.record.login == "sortstub:second"


async def test_a_refused_launch_counts_a_try_waits_five_minutes_and_ends_at_the_second(sorter):
    await sorter.look()
    sorter.stub.refuse = "the disk is full"
    nid = await sorter.add("fix the footer")
    await sorter.look()
    note = await sorter.note(nid)
    assert note["state"] == "new" and "the disk is full" in note["why"]
    assert note["why"].startswith("the sorting could not be started")
    restarts = len(sorter.record.restarts)
    await sorter.look(minutes=1)
    assert len(sorter.record.restarts) == restarts, "not tried again within five minutes"
    await sorter.look(minutes=5)
    note = await sorter.note(nid)
    assert note["state"] == "unsorted" and "the disk is full" in note["why"]


async def test_the_fill_ceiling_waits_with_no_try_and_no_ceiling_row(sorter):
    await sorter.look()
    nid = await sorter.add("fix the footer")
    s = sorter.record
    s.restarts = [{"at": sorter.now.isoformat(), "by": "tick", "why": "fill"} for _ in range(agent_common.FILL_CEILING)]
    for _ in range(2):
        await sorter.look()
    note = await sorter.note(nid)
    assert note["state"] == "new" and not note.get("fails")
    assert note["why"].startswith("25 sortings in an hour: the next is at ")
    assert sorter.record.restart_ceiling is None and not sorter.stub.launches[1:]
    await sorter.look(minutes=61)
    assert (await sorter.note(nid))["state"] == "sorting"


async def test_an_item_of_too_many_ats_starts_nothing(sorter):
    await sorter.look()
    launches = len(sorter.stub.launches)
    nid = await sorter.add("@" * 24_000)
    mine = "n-0000000f"  # a note that named Personal, as one added once a Personal repo can be set
    whole = intake.new_part(mine, 0, "@" * 24_000, state="whole", place="personal", priority="medium")
    intake.write_note(intake.read_note(nid) | {"id": mine, "place": "personal", "parts": [whole]})
    await sorter.look()
    note = await sorter.note(nid)
    assert note["state"] == "unsorted" and note["why"] == sorting.TOO_MANY_AT
    assert [p["place"] for p in (await sorter.note(mine))["parts"]] == ["personal"]
    assert len(sorter.stub.launches) == launches


async def test_a_part_read_again_keeps_its_id_and_an_unread_one_goes_back(sorter):
    nid = await sorter.add("the footer is wrong")
    await sorter.look()
    sorter.answer(said(nid, part("the footer is wrong")))
    await sorter.look()
    async with LocalClient() as person:
        await person.call("intake_act", part=f"{nid}.1", act="fix", words="on a phone")
    note = await sorter.note(nid)
    assert note["parts"][0]["state"] == "rereading"
    await sorter.look()
    two = [part("the footer is wrong", title="Fix the footer"), part("on a phone", title="Check the phone")]
    sorter.answer(said(nid, *two, n=1))
    await sorter.look()
    note = await sorter.note(nid)
    assert [p["id"] for p in note["parts"]] == [f"{nid}.1", f"{nid}.2"]


async def test_the_reads_are_refused_to_a_session_and_the_view_holds_no_word(sorter, agent, tmp_path):
    nid = await sorter.add("the secret marmalade")
    await sorter.look()
    s = sorter.record
    s.tail = ["marmalade"]
    s.title = "marmalade"
    view = agent._view(s) if hasattr(agent, "_view") else s.view()
    assert "marmalade" not in json.dumps(view, default=str)
    assert all(e["text"] == SORTER_SENT for e in view.get("sends") or [])
    assert s.tail == ["marmalade"], "the tick reads the record, not the view"
    other = "ao-somebody"
    for method, args in (
        ("rpc_tail", {"id": s.id}),
        ("rpc_explain", {"id": s.id}),
        ("rpc_transcript", {"id": s.id}),
        ("rpc_transcript", {"adapter": s.adapter, "adapter_id": s.adapter_id, "dir": s.dir}),
        ("rpc_transcript_digest", {"id": s.id, "conversation": s.adapter_id}),
    ):
        for caller in (other, f"{other}@laptop"):  # one on a node among them
            with pytest.raises(RpcError, match="sorter"):
                await getattr(agent, method)(**args, caller=caller)
    async with LocalClient() as person:  # the person is answered
        assert await person.call("transcript", id=s.id)
        assert isinstance(await person.call("tail", id=s.id, lines=3), list)
    # an ended run, and an earlier conversation by the tool's own id from anywhere
    sorter.answer(said(nid, part("the secret marmalade")))
    await sorter.look()
    conv = s.adapter_id
    s.adapter_id = None
    for args in ({"id": s.id}, {"adapter": "sortstub", "adapter_id": conv, "dir": str(tmp_path)}):
        with pytest.raises(RpcError, match="sorter"):
            await agent.rpc_transcript(**args, caller=other)


def test_the_brief_is_within_its_bound():
    from shiftlead.stage_seats import sorter_brief

    assert len(sorter_brief().encode()) <= 12_000


def test_claude_codes_launch_with_no_tools_passes_none_of_the_logins_arguments(tmp_path, monkeypatch):
    from shiftlead import profiles
    from shiftlead.adapters.claude_code import NO_TOOLS_ARGS, ClaudeCodeAdapter

    prof = profiles.Profile(name="p", config_dir=tmp_path / "cfg", extra_args=["--mcp-config", "x", "--add-dir", "/"],
                            unattended_args=["--dangerously-skip-permissions", "--tools", "Bash"])  # fmt: skip
    monkeypatch.setattr(profiles, "get", lambda name=None: prof)
    ad = ClaudeCodeAdapter()
    for resume in (None, "conv"):
        argv = ad.launch(
            profile="p", resume=resume, prompt=None, unattended=True, cwd=Path(tmp_path), no_tools=True
        ).argv
        at = argv.index(NO_TOOLS_ARGS[0])
        assert argv[at : at + len(NO_TOOLS_ARGS)] == NO_TOOLS_ARGS
        for gone in ("--mcp-config", "--add-dir", "--dangerously-skip-permissions", "Bash"):
            assert gone not in argv
    argv = ad.launch(profile="p", resume=None, prompt=None, unattended=True, cwd=Path(tmp_path)).argv
    assert "--mcp-config" in argv and "--restricted" not in argv


def test_no_word_of_the_prompt_is_in_the_launch_of_claude_code(tmp_path, monkeypatch):
    from shiftlead import profiles
    from shiftlead.adapters.claude_code import ClaudeCodeAdapter

    monkeypatch.setattr(profiles, "get", lambda name=None: profiles.Profile(name="p", config_dir=tmp_path / "cfg"))
    spec = ClaudeCodeAdapter().launch(
        profile="p", resume=None, prompt="marmalade words", unattended=True, cwd=Path(tmp_path), no_tools=True
    )
    assert "marmalade" not in json.dumps([spec.argv, spec.env], default=str)
    assert spec.first_prompt == "marmalade words"


async def test_the_tick_writes_the_record_with_no_team_started(sorter):
    nid = await sorter.add("fix the footer")
    await sorter.agent._keep_running(sorter.now)
    await sorter.agent._keep_running(sorter.now)
    assert sorter.record is not None and (await sorter.note(nid))["state"] == "sorting"


async def test_no_view_of_the_record_holds_a_word_running_or_ended(sorter):
    nid = await sorter.add("the marmalade at https://example.com/marmalade")
    await sorter.look()
    s = sorter.record
    other = await _shell(sorter)
    for ended in (False, True):
        if ended:
            async with LocalClient() as person:
                await person.call("kill", id=s.id)
        s = sorter.record
        s.tail, s.title = ["marmalade limit reached"], "marmalade"
        sorter.agent.sessions[other].title = "marmalade"
        async with LocalClient() as person:
            got = [await person.call("list"), await person.call("get", id=s.id)]
        mine = [r for r in got[0] if r["id"] == s.id] + [got[1]]
        assert mine and "marmalade" not in json.dumps(mine), ended
        assert "marmalade" in json.dumps([r for r in got[0] if r["id"] == other]), "another's view is as it was"
        assert s.tail == ["marmalade limit reached"], "the screen rules still read it"
    assert nid


async def _shell(sorter) -> str:
    async with LocalClient() as person:
        return (await person.call("create", name="o", dir=str(paths.home()), adapter="agentshell", argv=["bash"]))["id"]


async def test_an_at_reaches_the_sorter_full_width_in_the_prompt_and_the_retry(sorter, monkeypatch, tmp_path):
    sent: list[str] = []
    monkeypatch.setattr(sorter.agent, "_submit", AsyncMock(side_effect=lambda sid, ad, text: sent.append(text)))
    words = f"read @{tmp_path}/secret and fix the footer"
    nid = await sorter.add(words)
    await sorter.look()
    assert "@" not in sorter.record.first_prompt and f"＠{tmp_path}/secret" in sorter.record.first_prompt
    sorter.answer(said(nid, part("fix the footer")))
    await sorter.look()
    assert "@" not in sent[0] and "＠" in sent[0]
    sorter.answer("x", said(nid, part(words.replace("@", "＠"), title=f"Read @{tmp_path.name}")))
    await sorter.look()
    got = (await sorter.note(nid))["parts"][0]
    assert got["words"] == words and "＠" not in got["title"]


async def test_items_past_the_bound_are_read_over_two_fills_oldest_first(sorter):
    ids = [await sorter.add(f"thing{n} " + "x" * 24_000) for n in range(3)]
    await sorter.look()
    assert state()["items"] == [f"{ids[0]}.0", f"{ids[1]}.0"]
    prompt = sorter.record.first_prompt
    assert len(prompt.encode()) <= sorting.PROMPT_CAP and "thing2" not in prompt


async def test_no_ceiling_row_however_often_it_is_refused(sorter):
    await sorter.look()
    await sorter.add("fix the footer")
    for _ in range(2):
        s = sorter.record
        s.restarts = [{"at": sorter.now.isoformat(), "why": "fill"} for _ in range(agent_common.FILL_CEILING)]
        await sorter.look()
        await sorter.look()
        assert sorter.record.restart_ceiling is None
    async with LocalClient() as person:
        assert "ceiling" not in json.dumps(await person.call("inbox"))


async def test_the_gate_neither_pauses_nor_moves_it(sorter, rows, monkeypatch):
    typed = AsyncMock()
    await sorter.add("fix the footer")
    await sorter.look()
    monkeypatch.setattr(sorter.agent, "_submit", typed)
    monkeypatch.setattr(sorter.agent, "_gate_reserves", lambda *a: {"wk": 30})
    monkeypatch.setattr(sorter.agent, "_gate_windows", lambda *a: [{"label": "wk", "pct": 75, "resets": None}])
    s = sorter.record
    s.state, s.first_prompt, s.pause_prompt = "working", None, "pause now"
    await sorter.agent._enforce_usage_gate(sorter.now)
    assert s.gated and not s.gated["sent_at"] and not typed.await_count, "gated, and nothing typed"
    assert s.supervised and s.login_list and not sorter.agent._movable(s)
    s.builtin = "sweeper"
    await sorter.agent._enforce_usage_gate(sorter.now)
    assert typed.await_args.args[2] == "pause now", "another built-in seat is still paused"
    assert sorter.agent._movable(s), "and moved"


async def test_its_limit_is_found_from_its_screen(sorter, stub):
    stub.rules = Manifest(tool=stub.name, version=1, rules=[Rule(id="lim", state="limited", any=["usage limit"])])
    stub.screen = "you have hit your usage limit"
    nid = await sorter.add("fix the footer")
    await sorter.look()
    assert sorter.record.state != "limited"

    async def passed_over() -> bool:
        await sorter.agent.tick()
        return "sortstub:first" in (state().get("passed") or {})

    assert await wait_for(passed_over, timeout=10)
    assert not (await sorter.note(nid)).get("fails")


async def test_the_prompt_of_twelve_full_repos_is_one_create_takes(sorter, monkeypatch):
    full = [
        {
            "repo": f"repo{r}",
            "root": "",
            "about": "about " * 50,
            "teams": ["grind"],
            "entries": [{"id": f"TD-{n}", "title": "é" * 200} for n in range(300)],
            "more": 0,
        }
        for r in range(12)
    ]
    monkeypatch.setattr(accounts, "repo_accounts", lambda *a: full)
    ids = [await sorter.add(f"thing{n} " + "y" * 23_000) for n in range(2)]
    await sorter.look()
    s = sorter.record
    assert not s.restarts[-1].get("error")
    assert 100_000 < len(s.first_prompt.encode()) <= sorting.PROMPT_CAP
    for nid in ids:
        assert (await sorter.note(nid))["state"] == "sorting"


async def test_a_second_fix_of_a_part_has_two_tries_of_its_own(sorter):
    nid = await sorter.add("the footer is wrong")
    await sorter.look()
    sorter.answer(said(nid, part("the footer is wrong")))
    await sorter.look()
    for said_again in ("on a phone", "on a tablet"):
        async with LocalClient() as person:
            await person.call("intake_act", part=f"{nid}.1", act="fix", words=said_again)
        for n in (1, 2):
            await sorter.look()
            sorter.record.first_prompt_error = "not taken"
            await sorter.look()
            got = (await sorter.note(nid))["parts"][0]
            assert got["state"] == ("rereading" if n == 1 else "ready"), (said_again, n)
        assert got["why"] == f"Your change could not be read: {sorting.STOPPED}"
        assert "fails" not in got


async def test_a_part_read_again_that_cannot_be_read_goes_back_to_the_state_it_left(sorter):
    nid = await sorter.add("the footer is wrong")
    await sorter.look()
    sorter.answer(said(nid, part("the footer is wrong")))
    await sorter.look()
    sorter.stub.refuse = "the disk is full"
    async with LocalClient() as person:
        await person.call("intake_act", part=f"{nid}.1", act="fix", words="on a phone")
    await sorter.look()
    assert (await sorter.note(nid))["parts"][0]["state"] == "rereading"
    other = await sorter.add("fix the header")
    sorter.stub.refuse = ""
    await sorter.look(minutes=1)
    assert state()["items"] == [f"{other}.0"], "a note added meanwhile is read at once"
    sorter.answer(said(other, part("fix the header")))
    await sorter.look()
    sorter.stub.refuse = "the disk is full"
    await sorter.look(minutes=5)
    got = (await sorter.note(nid))["parts"][0]
    assert got["state"] == "ready" and got["why"].startswith("Your change could not be read: the sorting could not")


@pytest.mark.parametrize("second", [True, False])
async def test_a_sign_in_that_goes_closes_the_fill_with_no_try(sorter, rows, second):
    nid = await sorter.add("fix the footer")
    await sorter.look()
    sorter.record.state = "working"
    rows["sortstub:first"] = _row("acct-1", state="signed_out")
    if not second:
        rows["sortstub:second"] = _row("acct-2", state="signed_out")
    await sorter.look()
    await sorter.look()
    note = await sorter.note(nid)
    assert not note.get("fails") and not sorter.record.login_moves
    if second:
        assert note["state"] == "sorting" and sorter.record.login == "sortstub:second"
    else:
        assert note["state"] == "new" and note["why"] == "no login can run the sorting: see Built-in seats"


async def test_the_pages_pick_of_the_sorters_model_is_kept_in_default_alone(sorter):
    """§4.5a *Built-in seats page: the seats*: the pick sends `builtins_set`, which takes `sorter` for `default`."""
    from sessionorc.client import AgentError

    async with LocalClient() as person:
        read = (await person.call("builtins_show", name="default"))["version"]
        await person.call("builtins_set", set="default", models={"sorter": "haiku"}, version=read)
        show = await person.call("builtins_show", name="default")
        assert next(s for s in show["seats"] if s["key"] == "sorter")["model"] == "haiku"
        await person.call("builtins_new", name="cheap")
        read = (await person.call("builtins_show", name="cheap"))["version"]
        with pytest.raises(AgentError, match="sorter"):
            await person.call("builtins_set", set="cheap", models={"sorter": "haiku"}, version=read)
