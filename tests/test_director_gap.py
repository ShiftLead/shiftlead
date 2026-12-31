"""TD-1937, design §4.9b *A gap becomes a File this? question* and *A card it had to explain is a gap*, §4.7 `ao td
add --approved`, §4.8 (checked by its ask, never by the `work` grant): the director files a gap the person answered
*File it* to, once, in the gap key's repo and the ask's own words, handed to that repo's question seat, or an `act`
line on its board where it has none."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from conftest import park_ticks

from sessionorc import board as board_mod
from sessionorc import director_work, reports
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import PERSON, MailEntry, now_iso
from shiftlead import cli

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}
ANSWERS = ["File it (default) — the director files it in shiftlead", "Not now — nothing is filed"]
GAP = "shiftlead#gap:no-precheck-on-docs"
TEXT = (
    "Nothing checks that a docs-only pull request names its fact-check.\n\n"
    "File a check in the cadence row that fails a docs-only PR with no fact-check comment, so none merges unread.\n\n"
    "Evidence: docs/cadence.toml has no such row; #5100 merged with none.\n\nThe reviewer: *holds*."
)


@pytest.fixture(autouse=True)
def _no_gh(monkeypatch):
    monkeypatch.setattr(reports, "merged_prs", lambda *a, **kw: None)


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(director_work, "live", lambda p, named, here: ("open", ""))


def _work(on: bool) -> None:
    settings_mod.save({"director": {"work": "on" if on else "off", "watch": "1h"}})


def _registry(tmp_path: Path, repo: Path) -> None:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "repos.txt").write_text(f"{repo}\n")
    (home / "hosts.yml").write_text(f"local:\n  repos_registry: {home / 'repos.txt'}\n")


@pytest.fixture(autouse=True)
def _fills(request, monkeypatch):
    """A fill on a switched home picks its login from the record's list (`test_director_on_login`'s); here it replays
    its launch as it stands."""
    if "agent" in request.fixturenames:
        monkeypatch.setattr(request.getfixturevalue("agent"), "_builtin_login", AsyncMock(return_value={}))


async def _org(agent, person, tmp_path: Path, *, seat: bool = True) -> tuple[str, str | None, Path]:
    """A scratch home's org: the repo `shiftlead` registered, its question seat where `seat`, and the director."""
    repo = tmp_path / "shiftlead"
    repo.mkdir()
    _registry(tmp_path, repo)
    tl = None
    if seat:
        made = await person.call("create", **SHELL, name="tl", dir=str(tmp_path), prompt="b", seat={"trigger": "asks"})
        tl = made["id"]
        rec = agent.sessions[tl]
        rec.team, rec.repo, rec.seat = "ao-grind", str(repo), {"trigger": "asks", "tags": True}
        rec.builtin = "techlead"  # the one seat a switched home reads (§4.9e)
        agent.store.save(rec)
    (tmp_path / "director").mkdir()
    d = (
        await person.call(
            "create", **SHELL, name="director", dir=str(tmp_path / "director"), prompt="b", seat={"trigger": "prompt"}
        )
    )["id"]
    return d, tl, repo


async def _ask(agent, d: str, about: str = GAP, text: str = TEXT) -> str:
    sent = await agent.rpc_msg(caller=d, to=["person"], kind="ask", text=text, about=about, answers=ANSWERS, again=True)
    return sent["entry"]["id"]


# -- pure ---------------------------------------------------------------------------------------------------------


def test_the_words_filed_are_the_asks_first_two_paragraphs():
    assert director_work.filed_words(TEXT) == (
        "Nothing checks that a docs-only pull request names its fact-check.\n\n"
        "File a check in the cadence row that fails a docs-only PR with no fact-check comment, so none merges unread."
    )
    assert director_work.filed_words("one line") == "one line"


def test_file_it_is_the_persons_pick_of_the_answer_labelled_file_it():
    ask = MailEntry(id="m-a", from_="ao-d", to=[PERSON], at=now_iso(), kind="ask", text="q", about=GAP)
    ask.abouts, ask.answers = [GAP], list(ANSWERS)
    assert director_work.gap_of(ask).repo == "shiftlead"

    def reply(i, at="2026-12-10T10:00:00Z"):
        return MailEntry(
            id=f"m-r{i}", from_=PERSON, to=["ao-d"], at=at, kind="reply", text="", reply_to="m-a", answer=i
        )

    assert director_work.files_it(ask, reply(0))
    assert not director_work.files_it(ask, reply(1)) and director_work.answer_label(ask, reply(1)) == "Not now"
    assert not director_work.files_it(ask, reply(None)), "a typed reply never files"
    got = director_work.person_reply(ask, [reply(0), reply(1, "2026-12-10T11:00:00Z")])
    assert got.id == "m-r1", "the latest answer is the person's"
    plain = MailEntry(id="m-p", from_="ao-d", to=[PERSON], at=now_iso(), kind="ask", text="q", about="shiftlead#TD-1")
    assert director_work.gap_of(plain) is None


# -- in a scratch home ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("work_after", ["on", "off"])
async def test_a_file_it_is_filed_once_handed_at_the_fill_the_answer_makes_due(
    agent, tmp_path, live, monkeypatch, work_after
):
    """The person's *File it* makes the seat due (with `director.work` turned off after the ask was sent too), and
    that fill's `ao td add --approved` hands the ask's own words to the gap key's repo's question seat, marked
    `handed`, and marks the ask `filed`; a second use is refused, and the gap is not asked again within the month."""
    await park_ticks(agent)
    monkeypatch.setattr(agent, "_unfillable_word", lambda *a: None)
    async with LocalClient() as person:
        d, tl, _repo = await _org(agent, person, tmp_path)
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        gap = await _ask(agent, d)
        if work_after == "off":
            _work(False)
            await agent._director_work_pass(agent.sessions[d])
            assert "work" not in agent.sessions[d].capabilities
        await person.call("msg", kind="reply", reply_to=gap, text="File it", answer=0)
        rec = agent.sessions[d]
        cause = agent._watch_cause(rec, list(agent._graph().values()), datetime.now(UTC))
        assert cause is not None and cause["by"] == "watch"
        # off, a fill that files and does nothing else; on, a full watch fill whose brief files it (§6 rule 3)
        assert cause.get("filing") == ([gap] if work_after == "off" else None)
        assert agent._filing_answers(agent.sessions[d]) == [gap]
        rec.seat_due = {**cause, "at": now_iso()}
        await agent._fill(rec, datetime.now(UTC), list(agent._graph().values()))
        assert agent.sessions[d].state not in ("closed", "exited"), "filled for the filing"

        got = await agent.rpc_entry_approved(ask=gap, caller=d)
        assert (got["ask"], got["repo"], got["to"], got["board"]) == (gap, "shiftlead", tl, None)
        handed = next(e for e in agent.sessions[tl].inbox if e.id == got["filed"])
        assert handed.kind == "ask" and handed.from_ == PERSON and handed.handed and handed.handed_entry
        assert handed.bound is None, "it waits behind no other question and never lapses"
        assert handed.text == director_work.filed_words(TEXT)
        assert handed.entry["repo"] == "shiftlead" and handed.entry["approved"] == gap
        assert handed.owes, "the seat owes the person its outcome"
        for copy in (*agent.sessions[d].outbox, *agent.person_inbox):
            if copy.id == gap:
                assert copy.filed == got["filed"]
        assert agent._filing_answers(agent.sessions[d]) == [], "filed: no filing fill comes again"
        with pytest.raises(RpcError, match=f"already filed: {got['filed']}"):
            await agent.rpc_entry_approved(ask=gap, caller=d)
        if work_after == "on":
            with pytest.raises(RpcError, match=f"already asked: {gap}"):
                await _ask(agent, d, text="Still nothing checks it.\n\nFile it.")
        for sid in (d, tl):
            await person.call("kill", id=sid)


async def test_each_refusal(agent, tmp_path, live):
    """Refused for another sender, an unanswered ask, a *Not now*, an ask not the director's and one about no gap."""
    await park_ticks(agent)
    async with LocalClient() as person:
        d, tl, _repo = await _org(agent, person, tmp_path)
        (tmp_path / "w").mkdir()
        w = (await person.call("create", **SHELL, name="w", dir=str(tmp_path / "w")))["id"]
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        gap = await _ask(agent, d)
        for caller in (w, None):  # a member, and the person: neither is the director seat
            with pytest.raises(RpcError, match="the director seat's alone"):
                await agent.rpc_entry_approved(ask=gap, caller=caller)
        with pytest.raises(RpcError, match=f"unanswered: the person has not answered {gap}"):
            await agent.rpc_entry_approved(ask=gap, caller=d)
        await person.call("msg", kind="reply", reply_to=gap, text="Not now", answer=1)
        with pytest.raises(RpcError, match="not filed: the person answered Not now"):
            await agent.rpc_entry_approved(ask=gap, caller=d)
        theirs = (await agent.rpc_msg(caller=w, to=["person"], kind="ask", text="May I?", again=True))["entry"]["id"]
        with pytest.raises(RpcError, match=f"not the director's ask: {theirs} is from {w}"):
            await agent.rpc_entry_approved(ask=theirs, caller=d)
        entry = await _ask(agent, d, about="shiftlead#TD-1", text="Should TD-1 go first?")
        await person.call("msg", kind="reply", reply_to=entry, text="File it", answer=0)
        with pytest.raises(RpcError, match="not a File this\\? ask"):
            await agent.rpc_entry_approved(ask=entry, caller=d)
        with pytest.raises(RpcError, match="no ask m-none in your outbox"):
            await agent.rpc_entry_approved(ask="m-none", caller=d)
        assert not any(e.handed_entry for e in agent.sessions[tl].inbox), "nothing was filed"
        for sid in (d, tl, w):
            await person.call("kill", id=sid)


async def test_with_no_question_seat_it_is_an_act_line_on_the_repos_board(agent, tmp_path, live, monkeypatch):
    await park_ticks(agent)
    wrote: list[tuple] = []

    def add(root, text, due, **kw):
        wrote.append((str(root), text, due, kw))
        return {"key": "board:0a1b2c3d", "id": "2026-12-10-0a1b2c3d", "commit": "c", "message": "m", "pr": 1}

    async def reread(root, **kw):
        return True

    monkeypatch.setattr(board_mod, "add", add)
    monkeypatch.setattr(agent, "_reread_board", reread)
    async with LocalClient() as person:
        d, _none, repo = await _org(agent, person, tmp_path, seat=False)
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        gap = await _ask(agent, d)
        await person.call("msg", kind="reply", reply_to=gap, text="File it", answer=0)
        got = await agent.rpc_entry_approved(ask=gap, caller=d)
        assert (got["filed"], got["board"], got["to"]) == ("board:0a1b2c3d", "board:0a1b2c3d", None)
        ((root, text, _due, kw),) = wrote
        assert root == str(repo) and kw["kind"] == "act" and kw["session"] == "director"
        assert text == " ".join(director_work.filed_words(TEXT).split()), "one line: the ask's two paragraphs"
        assert next(e for e in agent.person_inbox if e.id == gap).filed == "board:0a1b2c3d"
        with pytest.raises(RpcError, match="already filed: board:0a1b2c3d"):
            await agent.rpc_entry_approved(ask=gap, caller=d)
        await person.call("kill", id=d)


async def test_a_seat_lookup_refused_otherwise_is_no_board_line(agent, tmp_path, live, monkeypatch):
    """Only *has no question seat* reads as no seat: a repo two teams serve refuses the filing, and no `act` line is
    written though the repo has question seats (review of #5801)."""
    await park_ticks(agent)
    monkeypatch.setattr(board_mod, "add", lambda *a, **kw: pytest.fail("no board line"))

    async def two_teams(*a, **kw):
        raise RpcError("shiftlead is served by a, b: name one with --team <team> (design §4.10)")

    async with LocalClient() as person:
        d, _none, _repo = await _org(agent, person, tmp_path, seat=False)
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        gap = await _ask(agent, d)
        await person.call("msg", kind="reply", reply_to=gap, text="File it", answer=0)
        monkeypatch.setattr(agent, "_question_seat", two_teams)
        with pytest.raises(RpcError, match="served by a, b"):
            await agent.rpc_entry_approved(ask=gap, caller=d)
        assert not next(e for e in agent.person_inbox if e.id == gap).filed, "not filed: it can be used again"
        await person.call("kill", id=d)


def test_an_act_line_is_written_with_its_kind():
    got = board_mod.item_file("File the docs check.", "2026-12-10", "2026-12-10", "director", "kmaster", None, "act")
    assert "**Kind:** act" in got


# -- the CLI and the brief --------------------------------------------------------------------------------------


def test_ao_td_add_approved_sends_the_ask_alone(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        cli,
        "call_sync",
        lambda m, **kw: (
            calls.append((m, kw)) or {"ask": "m-a", "filed": "m-f", "repo": "shiftlead", "to": "ao-tl", "board": None}
        ),
    )
    args = cli.build_parser().parse_args(["td", "add", "--approved", "m-a"])
    assert cli.cmd_td_add(args) == 0
    assert calls == [("entry_approved", {"ask": "m-a"})]
    assert "m-a filed in shiftlead: m-f handed to ao-tl" in capsys.readouterr().out
    args = cli.build_parser().parse_args(["td", "add", "--approved", "m-a", "--repo", "x", "more words"])
    with pytest.raises(AgentError, match="drop words, --repo"):
        cli.cmd_td_add(args)
    for flag, value in (("--type", "feature"), ("--priority", "high")):
        args = cli.build_parser().parse_args(["td", "add", "--approved", "m-a", flag, value])
        with pytest.raises(AgentError, match=f"drop {flag}"):
            cli.cmd_td_add(args)


def test_the_brief_carries_the_fact_check_the_cap_and_the_home_host_rule():
    brief = (Path(cli.__file__).parent / "briefs" / "director.md").read_text()
    gap = brief[brief.index("### A gap nobody filed") :]
    assert "checked out on the home's host" in gap
    assert "`fact-check-model`" in gap and "read-only at `origin/<default>`" in gap and "forge.py in-flight" in gap
    assert director_work.GAPS_A_FILL == 3 and "**At most three** gaps a fill" in gap
    assert "`ao inbox --sent --json`" in gap and "reuse its slug" in gap
    assert "`ao td add --approved <the ask's id>`" in gap
    assert "raise a *File this?* against `shiftlead`" in gap and "not a registered repo, raise nothing" in gap
    assert "File it (default) — the director files it in <repo>" in gap and "Not now — nothing is filed" in gap
    assert "until `ao td add --help` lists `--approved`" not in brief, "the interim rule is gone"
