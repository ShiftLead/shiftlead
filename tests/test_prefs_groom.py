"""TD-663, design §4.9b *Grown and groomed, and every change the person's press*, *Remember this*, *The interview*;
§6 rule 3 `groom`; §4.7 `ao prefs`: the director's groom pass proposes the person's preferences, which reach their
agent-cadence layer only by the person's Accept — the home commits, the person pushes — or Discard drops; `groom` is
due at the seat's first tick, on its interval and on Groom now, never while a proposal stands; a remembered answer
stays in the director's inbox until a pass concludes."""

from __future__ import annotations

import dataclasses
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import director_work, hosts, mail, paths, prefs_groom, reports
from sessionorc import settings as settings_mod
from sessionorc.agent_tick import filled_for
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import MailEntry
from shiftlead import cli
from shiftlead import prefs as prefs_mod
from shiftlead import profiles as profiles_mod

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}
PROPOSED = "## Spending\n\n- Spend an hour before asking me about a test fixture.\n"


@pytest.fixture(autouse=True)
def _no_gh(monkeypatch):
    monkeypatch.setattr(reports, "merged_prs", lambda *a, **kw: None)


async def _make(person, tmp_path, name: str, **kw) -> str:
    (tmp_path / name).mkdir(exist_ok=True)
    return (await person.call("create", **{**SHELL, "name": name, "dir": str(tmp_path / name), **kw}))["id"]


# past the 14 days the director's seat keeps the person's replies anyway (§4.9b *Acting by delegation*, TD-1938), so
# only the remembered rule can hold a copy this old
PAST_FOR = timedelta(days=director_work.FOR_DAYS + 2)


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
    assert prefs_groom.groom_cause("7d", now, {}) == {"by": "groom", "groom": "first", "due": "first"}, "the seed"
    assert prefs_groom.groom_cause("off", now, {}) is None, "off is never, the first pass too"
    # read from the director's own passes (`groomed`): an interview's conclusion is no groom pass, so the seed stands
    assert prefs_groom.groom_cause("7d", now, {"concluded": "2026-12-02T12:00:00Z"})["groom"] == "first"
    done = {"groomed": "2026-12-01T12:00:00Z"}
    assert prefs_groom.groom_cause("7d", now, done) is None, "two days of seven"
    assert prefs_groom.groom_cause("7d", now + timedelta(days=5), done) == {
        "by": "groom",
        "groom": "2026-12-01T12:00:00Z",
        "due": "2026-12-01T12:00:00Z",
    }
    assert prefs_groom.groom_cause("2d", now, done)["by"] == "groom"
    pressed = {**done, "groom_now": "2026-12-02T09:00:00Z"}
    assert prefs_groom.groom_cause("off", now, pressed)["groom"] == "2026-12-02T09:00:00Z"
    # a press the pass's conclusion came after is spent
    assert prefs_groom.groom_cause("off", now, {**pressed, "groomed": "2026-12-02T10:00:00Z"}) is None
    standing = {**pressed, "proposal": {"why": "x"}}
    assert prefs_groom.groom_cause("7d", now + timedelta(days=30), standing) is None, "never while one stands"


def test_a_groom_fill_says_why_it_came():
    assert filled_for({"by": "groom", "groom": "first"}).endswith("groom — the first pass: seed it")
    again = {"by": "groom", "groom": "first, again after 2026-12-02T09:00:00Z", "due": "first"}
    assert filled_for(again).endswith("groom — the first pass: seed it"), "a seed filled again is still the seed"
    assert filled_for({"by": "groom", "groom": "2026-12-01T12:00:00Z"}).endswith("filled for: groom")


async def test_the_director_is_filled_to_groom_once_per_due_and_not_again_while_its_proposal_stands(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        rd = agent.sessions[d]
        now = datetime.now(UTC)
        # the first tick the seat exists: the seed
        assert agent._seat_due(rd, now, [rd]) == {"at": agent._seat_due(rd, now, [rd])["at"], "by": "groom",
                                                  "groom": "first", "due": "first"}  # fmt: skip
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
        prefs_groom.propose(
            PROPOSED, "1 added, 0 merged, 0 dropped", "ao-director", director=True, base=prefs_groom.ABSENT
        )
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
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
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
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    assert target.read_text() == "mine\n"


def test_accept_is_refused_with_no_upstream_a_detached_head_a_merge_in_progress_or_a_failed_fetch(tmp_path):
    up, clone, target = _layer(tmp_path)
    _git(clone, "checkout", "-q", "--detach")
    with pytest.raises(prefs_groom.Refused, match="detached HEAD"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    _git(clone, "checkout", "-q", "main")
    (Path(_git(clone, "rev-parse", "--absolute-git-dir")) / "MERGE_HEAD").write_text(_git(clone, "rev-parse", "HEAD"))
    with pytest.raises(prefs_groom.Refused, match="a merge in progress"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    (Path(_git(clone, "rev-parse", "--absolute-git-dir")) / "MERGE_HEAD").unlink()
    _git(clone, "branch", "-q", "--unset-upstream")
    with pytest.raises(prefs_groom.Refused, match="no upstream"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    _git(clone, "branch", "-q", "-u", "origin/main")
    _git(clone, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    with pytest.raises(prefs_groom.Refused, match="could not fetch"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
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
        old = (datetime.now(UTC) - PAST_FOR).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        for e in agent.sessions[d].inbox:
            e.read_at = e.at = old
        plain_copy = MailEntry(id="m-plainold", from_=w, to=[d], at=old, kind="note", text="fyi", read_at=old)
        agent.sessions[d].inbox.append(plain_copy)
        await agent._sweep_mail(datetime.now(UTC))
        ids = [e.id for e in agent.sessions[d].inbox]
        assert mid in ids and "m-plainold" not in ids
        # a refill moves the mailbox to the new record: the remembered copy goes with it (review of #5163, finding 1)
        await person.call("kill", id=d)
        d2 = (
            await person.call(
                "create",
                **{**SHELL, "name": "director", "dir": str(tmp_path / "director")},
                prompt="brief",
                seat={"trigger": "prompt"},
                keep_mail=True,
            )
        )["id"]
        assert mid in [e.id for e in agent.sessions[d2].inbox], "a fill drops no remembered answer"
        d = d2
        # a pass concludes: the next sweep lets it age as any read entry does
        prefs_groom.propose(PROPOSED, "1 added", d, director=True)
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


# -- review of #5163 --------------------------------------------------------------------------------------------


async def test_a_remembered_answer_that_comes_while_a_proposal_stands_waits_for_the_next_pass(agent, tmp_path):
    """Release only what the concluding pass could have read: copies older than the director's own proposal; an
    answer ticked while it waits, and every one at an interview's conclusion, reaches the next pass."""
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _make(person, tmp_path, "w", team="ao-grind")
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        own = await _make(person, tmp_path, "mine", unattended=False, supervised=False)
        tl = await _make(person, tmp_path, "tl", team="ao-grind")
        async with (
            LocalClient(caller=w) as wc,
            LocalClient(caller=tl) as tc,
            LocalClient(caller=d) as dc,
            LocalClient(caller=own) as oc,
        ):
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]
            await tc.call("pass_up", id=q["id"], recommend="keep it")
            await dc.call("prefs_propose", text=PROPOSED, why="1 added; gaps: names")
            await dc.call("pass_up", id=q["id"], recommend="keep it", question="Should the flag keep its name?")
            await person.call("msg", reply_to=q["id"], kind="reply", text="keep names stable", remember=True)
            rd = agent.sessions[d]
            old = (datetime.now(UTC) - PAST_FOR).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            # the proposal came before the answer: back both by the same days, the order kept
            state = prefs_groom.read()
            before = datetime.now(UTC) - PAST_FOR - timedelta(days=1)
            state["proposal"]["at"] = before.isoformat().replace("+00:00", "Z")
            prefs_groom._write(state)
            for e in rd.inbox:
                e.read_at = e.at = old
            at = prefs_groom.standing()["at"]
            await person.call("prefs_discard", at=at)
            assert prefs_groom.read()["read_before"] == at
            assert (await person.call("host"))["prefs"]["remembered"] == 1, "the pass never saw it"
            await agent._sweep_mail(datetime.now(UTC))
            assert any(e.remember for e in rd.inbox)
            # an interview's proposal ends no groom pass: it releases nothing, and the interval is not restarted
            await oc.call("prefs_propose", text=PROPOSED, why="1 added; from the interview")
            assert prefs_groom.read()["proposal"]["director"] is False
            await person.call("prefs_discard", at=prefs_groom.standing()["at"])
            assert prefs_groom.read()["read_before"] == at and (await person.call("host"))["prefs"]["remembered"] == 1
            # the director's next pass, made after it came, releases it
            await dc.call("prefs_propose", text=PROPOSED, why="1 added")
            await person.call("prefs_discard")
            assert (await person.call("host"))["prefs"]["remembered"] == 0
            await agent._sweep_mail(datetime.now(UTC))
            assert not any(e.remember for e in rd.inbox)
        for sid in (w, d, own, tl):
            await person.call("kill", id=sid)


def test_an_interviews_proposal_leaves_the_gaps_the_directors_pass_named(tmp_path, monkeypatch):
    """The interview asks about the gaps the last groom pass named; an interview's proposal is no pass, standing or
    concluded (§4.9b *The interview*; review of #5163, finding 3)."""
    from shiftlead import prefs as prefs_mod

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))  # a director pass concluded: no other test's state
    prefs_groom.propose(PROPOSED, "2 added; gaps: spending, scope", "ao-director", director=True)
    assert "gaps: spending, scope" in prefs_mod.interview_prompt(), "the director's standing proposal"
    prefs_groom.conclude("discarded")
    prefs_groom.propose(PROPOSED, "1 added; gaps: interviewed-only", "ao-interview")
    prompt = prefs_mod.interview_prompt()
    assert "gaps: spending, scope" in prompt and "interviewed-only" not in prompt, "an interview's standing one"
    prefs_groom.conclude("accepted")
    assert prefs_groom.read()["last_why"] == "2 added; gaps: spending, scope"
    assert "gaps: spending, scope" in prefs_mod.interview_prompt(), "an interview's concluded one"


def test_an_interview_accept_before_any_director_pass_leaves_the_seed_due(tmp_path):
    prefs_groom.propose(PROPOSED, "1 added; from the interview", "person")
    prefs_groom.conclude("accepted")
    state = prefs_groom.read()
    assert state["concluded"] and "groomed" not in state and "read_before" not in state
    assert prefs_groom.groom_cause("7d", datetime.now(UTC)) == {"by": "groom", "groom": "first", "due": "first"}


def test_a_failed_commit_puts_the_persons_file_and_index_back(tmp_path):
    up, clone, target = _layer(tmp_path)
    hook = Path(_git(clone, "rev-parse", "--absolute-git-dir")) / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'hook says no' >&2\nexit 1\n")
    hook.chmod(0o755)
    # a file Accept would create: gone again, nothing staged
    with pytest.raises(prefs_groom.Refused, match="could not commit in .*: hook says no"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    assert not target.exists() and _git(clone, "status", "--porcelain") == ""
    # a file that was there: its bytes back, the index HEAD's, so the next Accept is not refused for edits
    hook.unlink()
    target.parent.mkdir(exist_ok=True)
    target.write_text("mine\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", "mine")
    _git(clone, "push", "-q")
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(prefs_groom.Refused, match="could not commit"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    assert target.read_text() == "mine\n" and _git(clone, "status", "--porcelain") == ""
    hook.unlink()
    sha = prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    assert sha == _git(clone, "rev-parse", "HEAD") and target.read_text() == PROPOSED


def _hook(clone: Path, name: str, script: str) -> Path:
    hook = Path(_git(clone, "rev-parse", "--absolute-git-dir")) / "hooks" / name
    hook.write_text(f"#!/bin/sh\n{script}\n")
    hook.chmod(0o755)
    return hook


def test_a_commit_past_its_bound_leaves_no_lock_and_nothing_staged(tmp_path, monkeypatch):
    up, clone, target = _committed(tmp_path, "mine\n")
    hook = _hook(clone, "pre-commit", "sleep 30")
    monkeypatch.setattr(prefs_groom, "COMMIT_TIMEOUT", 1.0)
    with pytest.raises(prefs_groom.Refused, match="git commit ran past 1s"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    assert not (clone / ".git" / "index.lock").exists()
    assert target.read_text() == "mine\n" and _git(clone, "status", "--porcelain") == ""
    hook.unlink()
    assert prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))


def test_a_commit_made_before_a_slow_post_commit_hook_is_accepted(tmp_path, monkeypatch):
    up, clone, target = _committed(tmp_path, "mine\n")
    _hook(clone, "post-commit", "sleep 30")
    monkeypatch.setattr(prefs_groom, "COMMIT_TIMEOUT", 2.0)
    sha = prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    assert sha == _git(clone, "rev-parse", "HEAD") and target.read_text() == PROPOSED
    assert _git(clone, "status", "--porcelain") == ""


def test_a_put_back_that_fails_is_said_in_the_refusal(tmp_path, monkeypatch):
    up, clone, target = _committed(tmp_path, "mine\n")
    _hook(clone, "pre-commit", "exit 1")
    real = prefs_groom._git

    def locked_at_reset(root, *args, **kw):
        if args[0] == "reset":  # a lock another git holds, or one a git killed outright left
            (clone / ".git" / "index.lock").write_text("")
        return real(root, *args, **kw)

    monkeypatch.setattr(prefs_groom, "_git", locked_at_reset)
    with pytest.raises(prefs_groom.Refused, match="could not be put back .*index.lock.*git status"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target))
    assert target.read_text() == "mine\n"


@pytest.mark.parametrize("node", [True, False])
def test_ao_prefs_on_a_node_says_the_groom_state_is_the_homes(monkeypatch, capsys, node):
    monkeypatch.setattr(hosts, "is_node", lambda *a, **kw: node)
    monkeypatch.setattr(prefs_mod, "listing", lambda *a, **kw: [])
    assert cli.main(["prefs"]) == 0
    out = capsys.readouterr().out
    assert ("kept at the home" in out) is node and ("none yet" in out) is not node


def test_an_unchanged_proposal_is_no_commit_whatever_else_the_clone_holds(tmp_path):
    up, clone, target = _layer(tmp_path)
    target.parent.mkdir()
    target.write_text(PROPOSED)
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", "mine")
    _git(clone, "push", "-q")
    head = _git(clone, "rev-parse", "HEAD")
    (clone / "untracked.md").write_text("not git's yet\n")  # nothing added to commit but untracked files present
    assert prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target)) == head
    (clone / "cadence-personal.md").write_text("# rules, edited\n")  # no changes added to commit
    assert prefs_groom.commit_to_layer(target, PROPOSED, "x", prefs_groom.digest(target)) == head
    assert "M cadence-personal.md" in _git(clone, "status", "--porcelain"), "the other edit left as it was"


async def test_accept_and_discard_name_their_proposal_and_conclude_that_one_alone(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    up, clone, target = _layer(tmp_path)
    async with LocalClient() as person:
        first = prefs_groom.propose(PROPOSED, "1 added", "person")
        newer = prefs_groom.propose(PROPOSED + "- Newer.\n", "2 added", "person", base=prefs_groom.ABSENT)
        assert first["at"] != newer["at"]
        for verb in ("prefs_accept", "prefs_discard"):
            with pytest.raises(AgentError, match="a newer proposal replaced the one you pressed on"):
                await person.call(verb, at=first["at"], **({"target": str(target)} if verb == "prefs_accept" else {}))
        assert prefs_groom.standing()["why"] == "2 added" and not target.exists()
        # one that lands while Accept's commit runs is not concluded with it: it stands for the person's press
        real = prefs_groom.commit_to_layer

        def slow(*a, **kw):
            got = real(*a, **kw)
            prefs_groom.propose(PROPOSED + "- Newest.\n", "3 added", "person")
            return got

        monkeypatch.setattr(prefs_groom, "commit_to_layer", slow)
        got = await person.call("prefs_accept", target=str(target), at=newer["at"])
        assert got["concluded"] is None and target.read_text() == PROPOSED + "- Newer.\n"
        assert prefs_groom.standing()["why"] == "3 added"


async def test_remember_this_on_an_orphaned_question_is_refused_not_dropped(agent, tmp_path, monkeypatch):
    from shiftlead.ui.app import remember_ok

    assert remember_ok({"passes": [{"to": "director", "by": "tl"}]})
    assert not remember_ok({"passes": [{"to": "director", "by": "tl"}], "orphaned": {"repo": "r"}})
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _make(person, tmp_path, "w", team="ao-grind")
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        tl = await _make(person, tmp_path, "tl", team="ao-grind")
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc, LocalClient(caller=d) as dc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]
            await tc.call("pass_up", id=q["id"], recommend="keep it")
            await dc.call("pass_up", id=q["id"], recommend="keep it", question="Should the flag keep its name?")
        for e in agent.person_inbox:
            if e.id == q["id"]:
                e.orphaned = {"repo": str(tmp_path), "ref": "TD-1", "name": "w", "how": "closed"}
        with pytest.raises(AgentError, match="Remember this is not kept on it"):
            await person.call("msg", reply_to=q["id"], kind="reply", text="keep names stable", remember=True)
        for sid in (w, d, tl):
            await person.call("kill", id=sid)


async def test_the_interview_is_the_persons_own(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _make(person, tmp_path, "w", team="ao-grind")
        async with LocalClient(caller=w) as wc:
            with pytest.raises(AgentError, match="a person's own act"):
                await wc.call("prefs_interview", prompt="interview", adapter="hookstub")
        assert "prefs_interview" in mail.PERSON_ONLY
        await person.call("kill", id=w)


@pytest.mark.first_shape
async def test_before_the_switch_over_the_interview_names_no_login(agent, monkeypatch):
    """Before the switch-over the interview launches on the profile, in the person's home directory."""
    created: list[dict] = []

    async def create(**kw):
        created.append(kw)
        return {"id": "ao-interview"}

    monkeypatch.setattr(agent, "rpc_create", create)
    await agent.rpc_prefs_interview(prompt="interview", adapter="hookstub")
    assert created[-1]["adapter"] == "hookstub", "the tool the client named: the home names none (§4.3)"
    assert "login" not in created[-1], "before the switch-over: the profile, no login"
    # in the person's home directory, never `~/.shiftlead`, which interview.md tells it never to write (review of
    # #5163, second round, finding 4)
    assert created[-1]["dir"] == str(Path.home()) and created[-1]["dir"] != str(paths.home())


async def test_after_the_switch_over_the_interview_launches_on_the_last_used_login(agent, monkeypatch):
    """Either road — the page's and `ao prefs interview`, which names none — launches on a login after the
    switch-over, as `ao new` does (§4.9e *The launch on a login*; review of #5163, finding 2)."""
    created: list[dict] = []

    async def create(**kw):
        created.append(kw)
        return {"id": "ao-interview"}

    monkeypatch.setattr(agent, "rpc_create", create)
    last: dict[str, str] = {}

    async def last_login():
        return last

    monkeypatch.setattr(agent, "rpc_last_login", last_login)
    with pytest.raises(Exception, match="no hookstub login was used here yet"):
        await agent.rpc_prefs_interview(prompt="interview", adapter="hookstub")
    last["hookstub"] = "hookstub:work"
    await agent.rpc_prefs_interview(prompt="interview", adapter="hookstub")
    assert created[-1]["login"] == "hookstub:work"
    assert created[-1]["adapter"] == "hookstub", "the tool the client named: the home names none (§4.3)"
    assert created[-1]["dir"] == str(Path.home()) and created[-1]["dir"] != str(paths.home())
    await agent.rpc_prefs_interview(prompt="interview", adapter="hookstub", login="hookstub:other")
    assert created[-1]["login"] == "hookstub:other", "a named login stands"


def test_an_interviews_proposal_is_drawn_as_its_sessions_not_the_directors():
    """The row reads the stored `director` flag, not `by` (§4.5a *Inbox row: preferences proposed*; review of #5163,
    finding 4)."""
    from shiftlead.ui.inbox import prefs_rows

    at = "2026-12-03T10:00:00Z"
    (d,) = prefs_rows({"proposal": {"why": "2 added; gaps: spending", "at": at, "by": "ao-director", "director": True}})
    assert d["name"] == "director" and d["text"] == "the director proposes your preferences — 2 added"
    assert d["gaps"] == "spending"
    why = "1 added; from the interview"
    (i,) = prefs_rows({"proposal": {"why": why, "at": at, "by": "ao-interview", "director": False}})
    assert i["name"] == "ao-interview" and i["text"] == "ao-interview proposes your preferences — 1 added"
    assert i["gaps"] == "", "an interview's proposal names no gaps"


# -- second review of #5163 -------------------------------------------------------------------------------------


def _iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def test_a_groom_fill_that_proposed_nothing_is_filled_again_a_day_later():
    """A fill that ends without proposing leaves its due standing; `GROOM_RETRY` after the fill it comes again under a
    new key, so the seed or the interval never stops for good (finding 3); a fill for an older due is not this one."""
    now = datetime(2026, 12, 3, 12, tzinfo=UTC)
    filled = {"filled": {"due": "first", "key": "first", "at": _iso(now - timedelta(hours=2))}}
    assert prefs_groom.groom_cause("7d", now, filled)["groom"] == "first", "the filled key while the fill is recent"
    later = now + prefs_groom.GROOM_RETRY
    again = prefs_groom.groom_cause("7d", later, filled)
    assert again == {"by": "groom", "groom": f"first, again after {filled['filled']['at']}", "due": "first"}
    # the tick fills it again: that key stands until the next retry, never a loop of fills
    second = {"filled": {"due": "first", "key": again["groom"], "at": _iso(later)}}
    assert prefs_groom.groom_cause("7d", later + timedelta(hours=1), second)["groom"] == again["groom"]
    assert prefs_groom.groom_cause("7d", later + timedelta(days=1), second)["groom"].endswith(_iso(later))
    # a fill for an earlier due says nothing of this one
    done = {"groomed": "2026-11-20T12:00:00Z", "filled": {"due": "first", "key": "first", "at": "2026-11-19T12:00:00Z"}}
    assert prefs_groom.groom_cause("7d", now, done)["groom"] == "2026-11-20T12:00:00Z"


async def test_the_tick_fills_the_director_again_after_a_groom_fill_that_proposed_nothing(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        rd = agent.sessions[d]
        now = datetime.now(UTC)
        due = agent._seat_due(rd, now, [rd])
        assert due["groom"] == "first"
        # the fill, as `_fill` records it: on the record and at the home
        rd.seat_filled = [{**{k: v for k, v in due.items() if k != "at"}, "at": _iso(now)}]
        rd.seat_due = None
        prefs_groom.filled(due)
        assert agent._seat_due(rd, now, [rd]) is None, "once per due"
        view = (await person.call("host"))["prefs"]
        assert view["unproposed"] == prefs_groom.read()["filled"]["at"], "the card says it proposed nothing yet"
        # it ended without proposing: a day on, it is filled again
        again = agent._seat_due(rd, now + prefs_groom.GROOM_RETRY + timedelta(minutes=1), [rd])
        assert again is not None and again["by"] == "groom" and again["due"] == "first"
        assert again["groom"].startswith("first, again after ")
        assert filled_for(again).endswith("the first pass: seed it")
        await person.call("kill", id=d)


def test_a_remembered_copy_is_released_by_when_the_director_read_it():
    """An answer that came while the pass was writing is unread at its proposal, or read after it, and waits for the
    next pass, whatever its `at` (finding 2)."""
    proposed = datetime(2026, 12, 3, 12, 0, 30, 500000, tzinfo=UTC)
    assert prefs_groom.kept_remembered(None, proposed), "unread at the proposal: kept"
    assert prefs_groom.kept_remembered(_iso(proposed + timedelta(minutes=5)), proposed), "read after: kept"
    assert prefs_groom.kept_remembered("2026-12-03T12:00:30Z", proposed), "read in the proposal's own second: kept"
    assert not prefs_groom.kept_remembered("2026-12-03T11:50:00Z", proposed), "read before: the pass read it"
    assert prefs_groom.kept_remembered("2026-12-03T11:50:00Z", None), "no pass concluded yet"


async def test_a_remembered_answer_carries_its_question_and_repo_past_the_sweep_and_a_refill(
    agent, tmp_path, monkeypatch
):
    """Finding 1: the question's own copies age out long before the pass; the remembered reply carries the question,
    its asking repo and the director's restatement, so after the sweep and a refill the director reads what was
    answered from its own inbox."""
    await park_ticks(agent)
    real = agent._record_repo

    async def stamped(r):
        return "alpha" if r is not None and r.name == "w" else await real(r)

    monkeypatch.setattr(agent, "_record_repo", stamped)
    async with LocalClient() as person:
        w = await _make(person, tmp_path, "w", team="ao-grind")
        tl = await _make(person, tmp_path, "tl", team="ao-grind")
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc, LocalClient(caller=d) as dc:
            q = (await wc.call("msg", to=tl, text="Ship the beta flag to everyone now?", kind="ask"))["entry"]
            await tc.call("pass_up", id=q["id"], recommend="not yet")
            await dc.call("pass_up", id=q["id"], recommend="not yet", question="Should the beta flag go to everyone?")
            await person.call("msg", reply_to=q["id"], kind="reply", text="no, not yet", remember=True)
            await dc.call("inbox")  # the director reads its inbox: every copy read, so each ages as read mail does
        rd = agent.sessions[d]
        old = _iso((datetime.now(UTC) - PAST_FOR).replace(microsecond=0))
        for e in rd.inbox:
            e.read_at = e.at = old
            if e.closed_at:
                e.closed_at = old
        await agent._sweep_mail(datetime.now(UTC))
        (kept,) = rd.inbox
        assert kept.remember and kept.text == "no, not yet", "the question's own copy aged out; the answer did not"
        about = {"about": kept.remembered["about"]} if "about" in kept.remembered else {}
        assert kept.remembered == {
            "question": "Ship the beta flag to everyone now?",
            "repo": "alpha",
            "asked_by": w,
            "restated": "Should the beta flag go to everyone?",
            **about,
        }, kept.remembered
        await person.call("kill", id=d)
        d2 = (
            await person.call(
                "create",
                **{**SHELL, "name": "director", "dir": str(tmp_path / "director")},
                prompt="brief",
                seat={"trigger": "prompt"},
                keep_mail=True,
            )
        )["id"]
        async with LocalClient(caller=d2) as dc2:
            entries = (await dc2.call("inbox"))["entries"]
        (seen,) = [e for e in entries if e.get("remember")]
        assert seen["remembered"]["question"] == "Ship the beta flag to everyone now?"
        assert seen["remembered"]["repo"] == "alpha"
        for sid in (w, tl, d2):
            await person.call("kill", id=sid)


async def test_a_remembered_overrule_carries_the_answer_it_overruled(agent, tmp_path, monkeypatch):
    """Finding 1, the Overrule: the director's copy keeps the question, the asking repo and the director's own answer
    and source the person overruled, not the question's subject alone."""
    await park_ticks(agent)
    real = agent._record_repo

    async def stamped(r):
        return "alpha" if r is not None and r.name == "w" else await real(r)

    monkeypatch.setattr(agent, "_record_repo", stamped)
    async with LocalClient() as person:
        w = await _make(person, tmp_path, "w", team="ao-grind")
        tl = await _make(person, tmp_path, "tl", team="ao-grind")
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc, LocalClient(caller=d) as dc:
            q = (await wc.call("msg", to=tl, text="squash or merge?", kind="ask"))["entry"]
            await tc.call("pass_up", id=q["id"], recommend="squash")
            await dc.call("msg", reply_to=q["id"], kind="reply", text="squash", source="preferences (person) § Style")
            (fyi,) = [e for e in agent.person_inbox if e.answered]
            await person.call("msg", reply_to=fyi.id, kind="reply", text="merge: keep the history", remember=True)
        (copy,) = [e for e in agent.sessions[d].inbox if e.remember]
        assert copy.remembered == {
            "question": "squash or merge?",
            "repo": "alpha",
            "asked_by": w,
            "overruled": "squash",
            "source": "preferences (person) § Style",
            **({"about": copy.remembered["about"]} if "about" in copy.remembered else {}),
        }, copy.remembered
        for sid in (w, tl, d):
            await person.call("kill", id=sid)


# -- Accept writes over nothing the person wrote since the proposal was (§4.9b *The home commits*) -------------------


def _committed(tmp_path: Path, text: str) -> tuple[Path, Path, Path]:
    up, clone, target = _layer(tmp_path)
    target.parent.mkdir()
    target.write_text(text)
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", "mine")
    _git(clone, "push", "-q")
    return up, clone, target


async def test_a_hand_edit_pushed_after_the_proposal_is_not_written_over_once_pulled(agent, tmp_path):
    await park_ticks(agent)
    up, clone, target = _committed(tmp_path, "- Mine.\n")
    other = tmp_path / "other-machine"
    subprocess.run(["git", "clone", "-q", str(up), str(other)], check=True, capture_output=True)
    _git(other, "config", "user.email", "p@example.invalid")
    _git(other, "config", "user.name", "P")
    async with LocalClient() as person:
        await person.call("prefs_propose", text=PROPOSED, why="1 added", target=str(target))
        (other / "shiftlead" / "preferences.md").write_text("- Mine.\n- Always ask me about money.\n")
        _git(other, "commit", "-qam", "laptop")
        _git(other, "push", "-q")
        with pytest.raises(AgentError, match="is behind origin: pull first"):
            await person.call("prefs_accept", target=str(target))
        _git(clone, "pull", "-q")
        with pytest.raises(AgentError, match="has changed since this proposal was written"):
            await person.call("prefs_accept", target=str(target))
    assert target.read_text() == "- Mine.\n- Always ask me about money.\n"
    assert _git(clone, "status", "--porcelain") == ""
    assert prefs_groom.standing() is not None, "it stands until the person discards it"


async def test_the_directors_proposal_is_held_to_the_file_its_fill_read(agent, tmp_path):
    """An edit committed between the groom fill and the propose is not written over either, and the refused
    proposal's Discard releases no remembered answer."""
    await park_ticks(agent)
    _up, clone, target = _committed(tmp_path, "- Mine.\n")
    prefs_groom.filled({"by": "groom", "groom": "first", "due": "first"}, prefs_groom.digest(target))
    target.write_text("- Mine.\n- And this.\n")
    _git(clone, "commit", "-qam", "by hand")
    async with LocalClient() as person:
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        async with LocalClient(caller=d) as dc:
            await dc.call("prefs_propose", text=PROPOSED, why="1 added", target=str(target))
        with pytest.raises(AgentError, match="has changed since this proposal was written"):
            await person.call("prefs_accept", target=str(target))
        assert target.read_text() == "- Mine.\n- And this.\n"
        await person.call("prefs_discard")
    assert "read_before" not in prefs_groom.read()


async def test_the_interviews_proposal_is_held_to_the_file_as_it_started(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    _up, clone, target = _committed(tmp_path, "- Mine.\n")

    async def create(**kw):
        return {"id": "ao-interview"}

    monkeypatch.setattr(agent, "rpc_create", create)
    await agent.rpc_prefs_interview(prompt="interview", adapter="hookstub", target=str(target))
    target.write_text("- Mine.\n- And this.\n")
    _git(clone, "commit", "-qam", "by hand")
    now = prefs_groom.digest(target)
    got = prefs_groom.propose(PROPOSED, "1 added", "ao-interview", base=now)
    assert got["base"] != now
    with pytest.raises(prefs_groom.Stale):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", got["base"])
    # a session with no reading of its own is held to the file at its propose
    assert prefs_groom.propose(PROPOSED, "1 added", "person", base=now)["base"] == now


async def test_the_interview_starts_on_no_tool_the_client_did_not_name(agent):
    with pytest.raises(Exception, match="name the tool"):
        await agent.rpc_prefs_interview(prompt="interview")


async def test_an_interview_can_have_a_second_proposal_accepted(agent, tmp_path, monkeypatch):
    """Its own accepted proposal is what the next is written from, never a change by someone else; an edit committed
    after that acceptance is still refused."""
    await park_ticks(agent)
    _up, clone, target = _committed(tmp_path, "- Mine.\n")

    async def create(**kw):
        return {"id": "ao-interview"}

    monkeypatch.setattr(agent, "rpc_create", create)
    await agent.rpc_prefs_interview(prompt="interview", adapter="hookstub", target=str(target))
    async with LocalClient() as person:
        prefs_groom.propose("- Mine.\n- One.", "1 added", "ao-interview", base=prefs_groom.digest(target))
        await person.call("prefs_accept", target=str(target))
        _git(clone, "push", "-q")
        prefs_groom.propose("- Mine.\n- Two.\n", "1 added", "ao-interview", base=prefs_groom.digest(target))
        await person.call("prefs_accept", target=str(target))
        assert target.read_text() == "- Mine.\n- Two.\n"
        target.write_text("- Mine.\n- By hand.\n")
        _git(clone, "commit", "-qam", "by hand")
        prefs_groom.propose(PROPOSED, "1 added", "ao-interview", base=prefs_groom.digest(target))
        with pytest.raises(AgentError, match="has changed since this proposal was written"):
            await person.call("prefs_accept", target=str(target))


async def test_the_fill_reads_the_persons_file_before_the_session_launches(agent, tmp_path, monkeypatch):
    """An edit saved while the director launches is not the file its prompt read, so Accept refuses rather than
    writing over it."""
    await park_ticks(agent)
    target = tmp_path / "preferences.md"
    target.write_text("- Mine.\n")
    before = prefs_groom.digest(target)

    async def replay(s, *a, **kw):
        target.write_text("- Mine.\n- Saved during the launch.\n")
        agent.sessions[s.id] = dataclasses.replace(s)

    async def on_login(s):
        return {}

    async def reads(s, cause):
        return ""

    async def refused(*a):
        return False

    monkeypatch.setattr(agent, "_replay", replay)
    monkeypatch.setattr(agent, "_builtin_login", on_login)
    monkeypatch.setattr(agent, "_director_reads", reads)
    monkeypatch.setattr(agent, "_start_refused", refused)
    async with LocalClient() as person:
        d = await _make(person, tmp_path, "director", prompt="brief", seat={"trigger": "prompt"})
        await person.call("kill", id=d)
    rd = agent.sessions[d]
    rd.seat = {**rd.seat, "prefs": {"own": str(target)}}
    rd.seat_due = {"at": _iso(datetime.now(UTC)), "by": "groom", "groom": "first", "due": "first"}
    await agent._fill(rd, datetime.now(UTC), list(agent.sessions.values()))
    assert prefs_groom.read()["filled"]["base"] == before


@pytest.mark.parametrize("node", [False, True])
def test_a_node_sends_no_path_of_its_own_layer_file(monkeypatch, tmp_path, node):
    """The home reads the path on its own disk (§4.9b *Grown and groomed*)."""
    target = tmp_path / "preferences.md"
    monkeypatch.setattr(prefs_mod, "own", lambda roots=None: (target, ""))
    monkeypatch.setattr(hosts, "is_node", lambda: node)
    assert prefs_mod.home_target() == ({} if node else {"target": str(target)})


def test_ao_prefs_interview_names_the_tool(monkeypatch, capsys):
    sent: list[tuple[str, dict]] = []

    def call_sync(method, **kw):
        sent.append((method, kw))
        return {"id": "ao-interview", "dir": "~"}

    monkeypatch.setattr(cli, "call_sync", call_sync)
    monkeypatch.setattr(prefs_mod, "interview_prompt", lambda: "interview")
    monkeypatch.setattr(prefs_mod, "home_target", dict)
    assert cli.main(["prefs", "interview"]) == 0
    assert sent == [("prefs_interview", {"prompt": "interview", "adapter": profiles_mod.DEFAULT_ADAPTER})]


def test_accept_is_refused_where_no_reading_was_kept_unless_the_file_already_says_it(tmp_path):
    _up, _clone, target = _committed(tmp_path, "- Mine.\n")
    with pytest.raises(prefs_groom.Stale, match="was not read when this proposal was written"):
        prefs_groom.commit_to_layer(target, PROPOSED, "x", None)
    assert prefs_groom.commit_to_layer(target, "- Mine.\n", "x", None)


async def test_an_interviews_conclusion_is_no_groom_pass_on_the_view(agent, tmp_path):
    await park_ticks(agent)
    prefs_groom.filled({"by": "groom", "groom": "first", "due": "first"})
    prefs_groom.propose(PROPOSED, "1 added; from the interview", "person")
    prefs_groom.conclude("accepted")
    async with LocalClient() as person:
        view = (await person.call("host"))["prefs"]
    assert view["groomed"] is None and view["unproposed"] == prefs_groom.read()["filled"]["at"]


def test_the_proposed_row_renders_with_its_presses():
    """The row's template is rendered, not only its data: a helper main no longer had made the whole Inbox a 500."""
    from shiftlead.ui import common
    from shiftlead.ui.inbox import prefs_rows

    (row,) = prefs_rows({"proposal": {"why": "1 added", "at": "2026-12-03T10:00:00Z", "by": "d", "director": True}})
    html = str(common.templates.env.get_template("inbox_row.html").module.row(row, "needs"))
    assert 'data-act="prefs_accept"' in html and 'data-act="prefs_discard"' in html


def test_every_preferences_press_has_a_route():
    """A press the person's route does not name answers *no action*, whatever its handler says."""
    from shiftlead.ui.app import PERSON_ACTIONS

    assert {"prefs_accept", "prefs_discard", "prefs_groom", "prefs_interview"} <= set(PERSON_ACTIONS)


async def test_the_cards_interview_press_names_the_tool(agent, monkeypatch):
    """The page's road hands the home the tool too, as `ao prefs interview` does (§4.3)."""
    import httpx

    from shiftlead.ui.app import create_app

    sent: list[dict] = []

    async def interview(**kw):
        sent.append(kw)
        return {"id": "ao-interview", "name": "interview"}

    monkeypatch.setattr(agent, "rpc_prefs_interview", interview)
    monkeypatch.setattr(prefs_mod, "interview_prompt", lambda: "interview")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://t") as ac:
        got = await ac.post("/api/person/prefs_interview", json={})
    assert got.json()["ok"], got.text
    assert sent[0]["adapter"] == profiles_mod.DEFAULT_ADAPTER and sent[0]["prompt"] == "interview"
