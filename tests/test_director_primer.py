"""TD-2694, design §4.9b *Its first read*: the director's second *filled for* line names, for the asker's repo of a
passed-up question and the member's repo of a prompt, the asking team's primer in the home's checkout — the
`{context}` slot its members' launch records were filled with — and none where that slot is filled `none`; a question
that carries no repo of its own takes the asker's record's."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import reports
from sessionorc.client import LocalClient

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}
PRIMER = "docs/briefs/techlead-context.md"


@pytest.fixture(autouse=True)
def _no_gh(monkeypatch):
    monkeypatch.setattr(reports, "merged_prs", lambda *a, **kw: None)


async def _make(person, tmp_path, name: str, **kw) -> str:
    (tmp_path / name).mkdir(exist_ok=True)
    return (await person.call("create", **{**SHELL, "name": name, "dir": str(tmp_path / name), **kw}))["id"]


def _slots(agent, monkeypatch, context: dict[str, str | None]) -> None:
    """Each named record's launch record fills `{context}` with the given text (None: a launch record with no slot)."""

    def read(address: str) -> dict:
        if address not in context:
            raise FileNotFoundError(address)
        text = context[address]
        return {"prompt_from": {"slots": {} if text is None else {"{context}": {"text": text}}}}

    monkeypatch.setattr(agent, "_read_launch", read)


def _stamp(agent, monkeypatch, names: dict[str, str]) -> None:
    """The records named stand in `names[name]`'s repo, as their mail is stamped."""
    real = agent._record_repo

    async def stamped(r):
        return names[r.name] if r is not None and r.name in names else await real(r)

    monkeypatch.setattr(agent, "_record_repo", stamped)


async def _passed_up(agent, person, tmp_path) -> tuple[str, str, str, dict]:
    """A worker of ao-grind asks its tech lead, who passes it up to the director: the ids and the director's cause."""
    w = await _make(person, tmp_path, "w", team="ao-grind")
    tl = await _make(person, tmp_path, "tl", team="ao-grind")
    d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
    async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
        q = (await wc.call("msg", to=tl, text="squash or merge?", kind="ask"))["entry"]
        await tc.call("pass_up", id=q["id"], recommend="squash")
    rd = agent.sessions[d]
    return w, tl, d, agent._seat_due(rd, datetime.now(UTC), [rd])


def _repo(agent, tmp_path) -> Path:
    alpha = tmp_path / "alpha"
    (alpha / ".shiftlead").mkdir(parents=True)
    agent._repos = {str(alpha): {"name": "alpha"}}
    return alpha


@pytest.mark.integration
async def test_a_passed_up_question_s_fill_names_the_asking_team_s_primer(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    alpha = _repo(agent, tmp_path)
    _stamp(agent, monkeypatch, {"w": "alpha"})
    async with LocalClient() as person:
        w, tl, d, due = await _passed_up(agent, person, tmp_path)
        assert due.get("by") == "asks", due
        _slots(agent, monkeypatch, {w: f" {PRIMER}\n", tl: PRIMER})
        first = (await agent._director_reads(agent.sessions[d], due)).splitlines()[0]
        assert first == (
            f"[shiftlead] at conservative for alpha; its preferences: {alpha / '.shiftlead' / 'preferences.md'}"
            f"; its primer: {alpha / PRIMER}"
        ), first
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


@pytest.mark.integration
@pytest.mark.parametrize("filled", ["none", " none ", "", None], ids=["none", "none-padded", "empty", "no-slot"])
async def test_a_primer_slot_filled_none_names_no_primer(agent, tmp_path, monkeypatch, filled):
    await park_ticks(agent)
    alpha = _repo(agent, tmp_path)
    _stamp(agent, monkeypatch, {"w": "alpha"})
    async with LocalClient() as person:
        w, tl, d, due = await _passed_up(agent, person, tmp_path)
        _slots(agent, monkeypatch, {w: filled, tl: filled})
        first = (await agent._director_reads(agent.sessions[d], due)).splitlines()[0]
        assert (
            first
            == f"[shiftlead] at conservative for alpha; its preferences: {alpha / '.shiftlead' / 'preferences.md'}"
        )
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_question_carrying_no_repo_takes_the_asker_s_record_s(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    alpha = _repo(agent, tmp_path)
    async with LocalClient() as person:
        w, tl, d, due = await _passed_up(agent, person, tmp_path)
        rd = agent.sessions[d]
        asked = next(e for e in rd.inbox if e.id == due.get("ask"))
        asked.repo = None  # the question carries no repo: only the asker's record places it
        _slots(agent, monkeypatch, {tl: PRIMER})
        assert (await agent._director_reads(rd, due)).splitlines()[0] == "[shiftlead] at conservative", "no repo yet"
        _stamp(agent, monkeypatch, {"w": "alpha"})
        first = (await agent._director_reads(rd, due)).splitlines()[0]
        assert first.startswith("[shiftlead] at conservative for alpha; its preferences: "), first
        assert first.endswith(f"; its primer: {alpha / PRIMER}"), first
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_prompt_fill_names_the_member_s_team_s_primer(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    alpha = _repo(agent, tmp_path)
    _stamp(agent, monkeypatch, {"w": "alpha"})
    async with LocalClient() as person:
        w = await _make(person, tmp_path, "w", team="ao-grind")
        other = await _make(person, tmp_path, "other", team="ao-other")
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        # the member's own team's primer, never another team's
        _slots(agent, monkeypatch, {other: "docs/briefs/other-context.md", w: PRIMER})
        cause = {"by": "prompt", "member": w, "at": "2026-12-03T00:00:00+00:00"}
        first = (await agent._director_reads(agent.sessions[d], cause)).splitlines()[0]
        assert first.endswith(
            f"; its preferences: {alpha / '.shiftlead' / 'preferences.md'}; its primer: {alpha / PRIMER}"
        ), first
        for sid in (w, other, d):
            await person.call("kill", id=sid)
