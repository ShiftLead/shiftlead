"""TD-663, design §4.9b *Grown and groomed, and every change the person's press*, *Remember this*, *The interview*;
§6 rule 3 `groom`; §4.7 `ao prefs`: the director's groom pass proposes the person's preferences, which reach their
agent-cadence layer only by the person's Accept — the home commits, the person pushes — or Discard drops; `groom` is
due at the seat's first tick, on its interval and on Groom now, never while a proposal stands; a remembered answer
stays in the director's inbox until a pass concludes."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import mail, prefs_groom, reports
from sessionorc import settings as settings_mod
from sessionorc.agent_tick import filled_for
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import MailEntry

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}
PROPOSED = "## Spending\n\n- Spend an hour before asking me about a test fixture.\n"


@pytest.fixture(autouse=True)
def _no_gh(monkeypatch):
    monkeypatch.setattr(reports, "merged_prs", lambda *a, **kw: None)


async def _make(person, tmp_path, name: str, **kw) -> str:
    (tmp_path / name).mkdir(exist_ok=True)
    return (await person.call("create", **{**SHELL, "name": name, "dir": str(tmp_path / name), **kw}))["id"]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def _layer(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A bare upstream, the person's layer clone of it tracking `main`, and the clone's `shiftlead/preferences.md`."""
    up, clone = tmp_path / "layer.git", tmp_path / "cadence-layer"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(up)], check=True)
    subprocess.run(["git", "clone", "-q", str(up), str(clone)], check=True, capture_output=True)
    _git(clone, "config", "user.email", "p@example.invalid")
    _git(clone, "config", "user.name", "P")
    _git(clone, "checkout", "-q", "-b", "main")
    (clone / "cadence-personal.md").write_text("# rules\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", "start")
    _git(clone, "push", "-q", "-u", "origin", "main")
    return up, clone, clone / "shiftlead" / "preferences.md"


# -- the cause (§6 rule 3 `groom`) --------------------------------------------------------------------------------


def test_groom_is_due_first_then_on_its_interval_and_on_a_press_never_while_a_proposal_stands(tmp_path):
    now = datetime(2026, 12, 3, 12, tzinfo=UTC)
    assert prefs_groom.groom_cause("7d", now, {}) == {"by": "groom", "groom": "first"}, "the seed, at once"
    assert prefs_groom.groom_cause("off", now, {}) is None, "off is never, the first pass too"
    done = {"concluded": "2026-12-01T12:00:00Z"}
    assert prefs_groom.groom_cause("7d", now, done) is None, "two days of seven"
    assert prefs_groom.groom_cause("7d", now + timedelta(days=5), done) == {
        "by": "groom",
        "groom": "2026-12-01T12:00:00Z",
    }
    assert prefs_groom.groom_cause("2d", now, done)["by"] == "groom"
    pressed = {**done, "groom_now": "2026-12-02T09:00:00Z"}
    assert prefs_groom.groom_cause("off", now, pressed) == {"by": "groom", "groom": "2026-12-02T09:00:00Z"}
    # a press the pass's conclusion came after is spent
    assert prefs_groom.groom_cause("off", now, {**pressed, "concluded": "2026-12-02T10:00:00Z"}) is None
    standing = {**pressed, "proposal": {"why": "x"}}
    assert prefs_groom.groom_cause("7d", now + timedelta(days=30), standing) is None, "never while one stands"


def test_a_groom_fill_says_why_it_came():
    assert filled_for({"by": "groom", "groom": "first"}).endswith("groom — the first pass: seed it")
    assert filled_for({"by": "groom", "groom": "2026-12-01T12:00:00Z"}).endswith("filled for: groom")


async def test_the_director_is_filled_to_groom_once_per_due_and_not_again_while_its_proposal_stands(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        rd = agent.sessions[d]
        now = datetime.now(UTC)
        # the first tick the seat exists: the seed
        assert agent._seat_due(rd, now, [rd]) == {"at": agent._seat_due(rd, now, [rd])["at"], "by": "groom",
                                                  "groom": "first"}  # fmt: skip
        # filled for it: the same due is not filled again while it stands unproposed
        rd.seat_filled = [{"by": "groom", "groom": "first", "at": "x"}]
        rd.seat_due = None
        assert agent._seat_due(rd, now, [rd]) is None
        # it proposed: the cause is gone while the proposal stands, and the filled entry with it
        async with LocalClient(caller=d) as dc:
            await dc.call("prefs_propose", text=PROPOSED, why="1 added, 0 merged, 0 dropped; gaps: scope")
        assert agent._seat_due(rd, now, [rd]) is None and rd.seat_filled == []
        with pytest.raises(AgentError, match="nothing to discard|cannot"):
            async with LocalClient(caller=d) as dc:
                await dc.call("prefs_discard")
        # a press while it stands does not refill it
        got = await person.call("prefs_groom")
        assert got["waits"] and agent._seat_due(rd, now, [rd]) is None
        # Discard concludes the pass: nothing due until the interval, or the next press
        await person.call("prefs_discard")
        assert agent._seat_due(rd, now, [rd]) is None
        assert agent._seat_due(rd, now + timedelta(days=8), [rd])["by"] == "groom"
        rd.seat_due = None
        got = await person.call("prefs_groom")
        assert got["waits"] is None
        due = agent._seat_due(rd, now, [rd])
        assert due["by"] == "groom" and due["groom"] == got["groom_now"]
        await person.call("kill", id=d)


async def test_with_groom_off_only_a_press_fills_the_director(agent, tmp_path):
    await park_ticks(agent)
    settings_mod.settings_file().write_text("director:\n  groom: off\n")
    async with LocalClient() as person:
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        rd = agent.sessions[d]
        assert agent._seat_due(rd, datetime.now(UTC), [rd]) is None
        await person.call("prefs_groom")
        assert agent._seat_due(rd, datetime.now(UTC), [rd])["by"] == "groom"
        await person.call("kill", id=d)


# -- the proposal: who may make it, and the row ----------------------------------------------------------------


async def test_a_proposal_from_the_director_draws_the_row_and_a_members_is_refused(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        w = await _make(person, tmp_path, "w", team="ao-grind")
        own = await _make(person, tmp_path, "mine", unattended=False, supervised=False)
        async with LocalClient(caller=w) as wc:
            with pytest.raises(AgentError, match="director seat's and a session the person started by hand"):
                await wc.call("prefs_propose", text=PROPOSED, why="1 added")
        assert not prefs_groom.proposed_file().exists()
        async with LocalClient(caller=d) as dc:
            with pytest.raises(AgentError, match="one line"):
                await dc.call("prefs_propose", text=PROPOSED, why="")
            with pytest.raises(AgentError, match="empty"):
                await dc.call("prefs_propose", text="  \n", why="1 added")
            got = await dc.call("prefs_propose", text=PROPOSED, why="1 added, 2 merged, 0 dropped; gaps: scope")
        assert got["proposal"]["by"] == d and prefs_groom.proposed_file().read_text() == PROPOSED
        row = (await person.call("host"))["prefs"]["proposal"]
        assert row["why"] == "1 added, 2 merged, 0 dropped; gaps: scope" and row["path"].endswith(prefs_groom.PROPOSED)
        # the interview's session, the person's own, proposes too, and a newer replaces the one standing
        async with LocalClient(caller=own) as oc:
            await oc.call("prefs_propose", text=PROPOSED + "- More.\n", why="1 added; from the interview")
        assert (await person.call("host"))["prefs"]["proposal"]["why"] == "1 added; from the interview"
        # Accept, Discard and Groom now are the person's own
        for verb in ("prefs_accept", "prefs_discard", "prefs_groom"):
            async with LocalClient(caller=d) as dc:
                with pytest.raises(AgentError, match="a person's own act"):
                    await dc.call(verb)
            assert verb in mail.PERSON_ONLY
        for sid in (d, w, own):
            await person.call("kill", id=sid)


# -- Accept: the home commits in the layer clone, never pushing ---------------------------------------------------


async def test_accept_commits_in_the_layer_clone_never_pushes_and_concludes_the_pass(agent, tmp_path):
    await park_ticks(agent)
    up, clone, target = _layer(tmp_path)
    staged = clone / "other.md"
    staged.write_text("staged, not mine to commit\n")
    _git(clone, "add", "other.md")
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="nothing to accept"):
            await person.call("prefs_accept", target=str(target))
        prefs_groom.propose(PROPOSED, "1 added, 0 merged, 0 dropped", "person")
        got = await person.call("prefs_accept", target=str(target))
    assert target.read_text() == PROPOSED, "shiftlead/ created where it was missing"
    assert _git(clone, "log", "-1", "--format=%s") == "preferences: 1 added, 0 merged, 0 dropped"
    assert got["committed"] == _git(clone, "rev-parse", "HEAD")
    assert _git(clone, "show", "--name-only", "--format=", "HEAD") == "shiftlead/preferences.md"
    assert "A  other.md" in _git(clone, "status", "--porcelain"), "what else was staged stays staged"
    assert _git(clone, "rev-list", "--count", "@{u}..HEAD") == "1", "committed, never pushed"
    assert _git(up, "log", "-1", "--format=%s", "main") == "start"
    state = prefs_groom.read()
    assert "proposal" not in state and state["concluded"] and state["concluded_how"] == "accepted"
    assert not prefs_groom.proposed_file().exists()
    assert state["last_why"] == "1 added, 0 merged, 0 dropped", "the interview reads the gaps it named"


def test_accept_is_refused_while_the_file_has_edits_or_the_clone_is_behind(tmp_path):
    up, clone, target = _layer(tmp_path)
    target.parent.mkdir()
    target.write_text("mine\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", "mine")
    _git(clone, "push", "-q")
    target.write_text("mine, edited by hand\n")
    with pytest.raises(prefs_groom.Refused, match="preferences.md has edits not committed in .*: commit or discard"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x")
    assert target.read_text() == "mine, edited by hand\n", "nothing written over the person's edit"
    _git(clone, "checkout", "--", "shiftlead/preferences.md")
    # an edit made on another machine and pushed: this clone is behind
    other = tmp_path / "other-machine"
    subprocess.run(["git", "clone", "-q", str(up), str(other)], check=True, capture_output=True)
    _git(other, "config", "user.email", "p@example.invalid")
    _git(other, "config", "user.name", "P")
    (other / "shiftlead" / "preferences.md").write_text("from the laptop\n")
    _git(other, "commit", "-qam", "laptop")
    _git(other, "push", "-q")
    with pytest.raises(prefs_groom.Refused, match="is behind origin: pull first"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x")
    assert target.read_text() == "mine\n"


def test_accept_is_refused_with_no_upstream_a_detached_head_a_merge_in_progress_or_a_failed_fetch(tmp_path):
    up, clone, target = _layer(tmp_path)
    _git(clone, "checkout", "-q", "--detach")
    with pytest.raises(prefs_groom.Refused, match="detached HEAD"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x")
    _git(clone, "checkout", "-q", "main")
    (Path(_git(clone, "rev-parse", "--absolute-git-dir")) / "MERGE_HEAD").write_text(_git(clone, "rev-parse", "HEAD"))
    with pytest.raises(prefs_groom.Refused, match="a merge in progress"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x")
    (Path(_git(clone, "rev-parse", "--absolute-git-dir")) / "MERGE_HEAD").unlink()
    _git(clone, "branch", "-q", "--unset-upstream")
    with pytest.raises(prefs_groom.Refused, match="no upstream"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x")
    _git(clone, "branch", "-q", "-u", "origin/main")
    _git(clone, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    with pytest.raises(prefs_groom.Refused, match="could not fetch"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x")
    assert not target.exists()


# -- Remember this ----------------------------------------------------------------------------------------------


async def test_a_remembered_answer_reaches_the_director_and_outlives_aging_until_a_pass_concludes(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _make(person, tmp_path, "w", team="ao-grind")
        tl = await _make(person, tmp_path, "tl", team="ao-grind")
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc, LocalClient(caller=d) as dc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]
            plain = (await wc.call("msg", to="person", text="Is the port right?", kind="ask"))["entry"]
            await tc.call("pass_up", id=q["id"], recommend="keep it")
            await dc.call("pass_up", id=q["id"], recommend="keep it", question="Should the flag keep its name?")
            # a question nobody passed to the director takes no tick
            with pytest.raises(AgentError, match="Remember this is on a reply to a question the director passed"):
                await person.call("msg", reply_to=plain["id"], kind="reply", text="yes", remember=True)
            # nor does a session's reply
            with pytest.raises(AgentError, match="the person's reply alone"):
                await tc.call("msg", reply_to=q["id"], kind="reply", text="keep it", remember=True)
            r = await person.call("msg", reply_to=q["id"], kind="reply", text="keep names stable", remember=True)
        mid = r["entry"]["id"] if "entry" in r else r["id"]
        held = [e for e in agent.sessions[d].inbox if e.id == mid]
        assert len(held) == 1 and held[0].remember, "the director's copy carries the tick"
        assert (await person.call("host"))["prefs"]["remembered"] == 1
        # read long ago: an ordinary copy ages out, the remembered one is kept
        old = (datetime.now(UTC) - timedelta(days=3)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        for e in agent.sessions[d].inbox:
            e.read_at = old
        plain_copy = MailEntry(id="m-plainold", from_=w, to=[d], at=old, kind="note", text="fyi", read_at=old)
        agent.sessions[d].inbox.append(plain_copy)
        await agent._sweep_mail(datetime.now(UTC))
        ids = [e.id for e in agent.sessions[d].inbox]
        assert mid in ids and "m-plainold" not in ids
        # a pass concludes: the next sweep lets it age as any read entry does
        prefs_groom.propose(PROPOSED, "1 added", d)
        prefs_groom.conclude("discarded")
        assert (await person.call("host"))["prefs"]["remembered"] == 0
        await agent._sweep_mail(datetime.now(UTC))
        assert mid not in [e.id for e in agent.sessions[d].inbox]
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


# -- ao prefs ---------------------------------------------------------------------------------------------------


def test_the_state_file_is_json_and_a_proposal_without_its_file_does_not_stand(tmp_path):
    prefs_groom.propose(PROPOSED, "1 added", "person")
    assert json.loads(prefs_groom.state_file().read_text())["proposal"]["why"] == "1 added"
    prefs_groom.proposed_file().unlink()
    assert "proposal" not in prefs_groom.read() and prefs_groom.standing() is None
