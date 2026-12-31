"""TD-217 slice 2, design §6 *Keeping a team running* rule 7's first half: a replay fills the brief
again from what it was made from (`prompt_from`), a file in a checkout read as merged
(`origin/<default>:<path>`) and never from the working tree; a file that cannot be read, or no
`prompt_from`, replays the stored prompt and the `restarts` entry says `prompt: stored`. The record
carries `brief: {at, sources: [{path, sha}]}` from each create."""

from __future__ import annotations

import contextlib
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import brief, paths
from sessionorc.agent import RESTART_SETTLE
from sessionorc.agent_common import BRIEF_SETTLE
from sessionorc.client import LocalClient


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    (r / "docs").mkdir(parents=True)
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "t")
    return r


def _merge(repo: Path, text: str) -> None:
    """A commit of the supplement, then `origin/main` moved to it: what a merged PR and a fetch leave."""
    (repo / "docs" / "b.md").write_text(text)
    _git(repo, "add", "docs/b.md")
    _git(repo, "commit", "-q", "-m", "brief")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def _made_from(tmp_path: Path, repo: Path) -> dict:
    base = tmp_path / "grinder.md"  # the installed template: outside any checkout, read from disk
    base.write_text("base: {repo} / lane {lane}\n")
    return {
        "base": str(base),
        "slots": {"{repo}": {"file": str(repo / "docs" / "b.md")}, "{lane}": {"text": "TD-1"}},
        "prefix": "P\n",
    }


@pytest.mark.unit
def test_fill_reads_a_checkouts_file_as_merged_and_the_rest_from_disk(tmp_path):
    repo = _repo(tmp_path)
    _merge(repo, "merged {lane}\n")
    (repo / "docs" / "b.md").write_text("an unmerged edit\n")  # the working tree is never a running brief
    made = _made_from(tmp_path, repo)
    text, sources = brief.fill(made)
    assert text == "P\nbase: merged TD-1 / lane TD-1\n"
    assert [s["path"] for s in sources] == [made["base"], str(repo / "docs" / "b.md")]
    assert sources[1]["sha"] == _git(repo, "rev-parse", "origin/main:docs/b.md")  # git's own blob id
    assert sources[0]["sha"] == _git(tmp_path, "hash-object", str(tmp_path / "grinder.md"))
    # a client's create reads what it read: the working tree
    assert brief.fill(made, merged=False)[0] == "P\nbase: an unmerged edit / lane TD-1\n"
    # an empty supplement is the `none` word, as the client fills it
    _merge(repo, "  \n")
    assert brief.fill(made)[0] == "P\nbase: none / lane TD-1\n"
    assert brief.record(made)["sources"][1]["sha"] == _git(repo, "rev-parse", "origin/main:docs/b.md")


@pytest.mark.unit
def test_what_cannot_be_read_is_said_and_never_guessed(tmp_path):
    repo = _repo(tmp_path)
    _merge(repo, "x\n")
    (repo / "docs" / "new.md").write_text("only here\n")  # in the checkout, never merged
    made = _made_from(tmp_path, repo)
    made["slots"]["{repo}"] = {"file": str(repo / "docs" / "new.md")}
    with pytest.raises(brief.Unreadable, match="docs/new.md is not on origin/"):
        brief.fill(made)
    with pytest.raises(brief.Unreadable):
        brief.fill({**made, "base": str(tmp_path / "gone.md")})
    with pytest.raises(brief.Unreadable, match="no base"):
        brief.fill({"slots": {}})
    assert brief.record({**made, "base": str(tmp_path / "gone.md")}) is None


@pytest.mark.unit
def test_a_brief_under_the_homes_work_tree_is_read_from_disk_whatever_its_remote(tmp_path, monkeypatch):
    """§4.9: the home is a work tree of its three definition files, not a checkout a brief is merged
    into — with a remote named `origin` added there, a brief kept under it still reads (the techlead's
    read of #800)."""
    home = tmp_path / "home"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    home.mkdir()
    _git(home, "init", "-q", "-b", "main")
    _git(home, "config", "user.email", "t@example.com")
    _git(home, "config", "user.name", "t")
    (home / "org.yml").write_text("teams: {}\n")
    _git(home, "add", "org.yml")
    _git(home, "commit", "-q", "-m", "defs")
    _git(home, "update-ref", "refs/remotes/origin/main", "HEAD")  # the person's own remote, fetched
    (home / "briefs").mkdir()
    (home / "briefs" / "mine.md").write_text("my own brief\n")  # untracked, as every brief there is
    assert brief.read(str(home / "briefs" / "mine.md"))[0] == "my own brief\n"
    # a checkout that is not the home still refuses what is not merged
    repo = _repo(tmp_path)
    _merge(repo, "x\n")
    (repo / "docs" / "new.md").write_text("only here\n")
    with pytest.raises(brief.Unreadable, match="not on origin/"):
        brief.read(str(repo / "docs" / "new.md"))


def _crash(agent, sid: str) -> None:
    rec = agent.sessions[sid]
    rec.state, rec.pane, rec.exit_code = "exited", True, 1
    agent.store.save(rec)


async def _replayed(agent, sid: str) -> None:
    """The home's replay of an ended run from its launch record, as rule 3's fill and a lost brief make it: no
    rule's own test of whom it acts on stands between."""
    _crash(agent, sid)
    await agent._replay(agent.sessions[sid], "lost-brief", keep_mail=True)


def _launched(sid: str) -> str:
    return json.loads((paths.launch_dir() / f"{sid}.json").read_text())["prompt"]


@pytest.mark.integration
async def test_a_replay_hands_the_merged_brief_and_the_record_names_what_it_read(agent, tmp_path):
    await park_ticks(agent)
    repo = _repo(tmp_path)
    _merge(repo, "first {lane}\n")
    made = _made_from(tmp_path, repo)
    work = tmp_path / "work"
    work.mkdir()
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="w",
                dir=str(work),
                adapter="shell",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                supervised=True,
                prompt="P\nbase: first TD-1 / lane TD-1\n",
                prompt_from=made,
            )
        )["id"]
        first = agent.sessions[sid].brief
        assert first and [s["path"] for s in first["sources"]] == [made["base"], str(repo / "docs" / "b.md")]

        _merge(repo, "second {lane}\n")  # a merged change to the supplement
        (repo / "docs" / "b.md").write_text("a branch's edit\n")  # and an unmerged one on top
        await _replayed(agent, sid)
        new = agent.sessions[sid]
        assert [r["why"] for r in new.restarts] == ["lost-brief"] and "prompt" not in new.restarts[0]
        assert _launched(sid) == "P\nbase: second TD-1 / lane TD-1\n"  # what `create` was handed
        assert new.brief["sources"][1]["sha"] == _git(repo, "rev-parse", "origin/main:docs/b.md")
        assert new.brief["sources"][1]["sha"] != first["sources"][1]["sha"]

        # a file that cannot be read now: the stored prompt, and the entry says so
        Path(made["base"]).unlink()
        await _replayed(agent, sid)
        again = agent.sessions[sid]
        assert [r["why"] for r in again.restarts] == ["lost-brief", "lost-brief"] and again.restarts[1][
            "prompt"
        ] == "stored"
        assert again.brief is None  # what the create would record is not what the prompt was made from
        assert _launched(sid) == "P\nbase: second TD-1 / lane TD-1\n"
        await person.call("kill", id=sid)


@pytest.mark.unit
def test_changed_names_what_reads_otherwise_as_merged_and_skips_what_cannot_be_read(tmp_path):
    repo = _repo(tmp_path)
    _merge(repo, "one\n")
    made = _made_from(tmp_path, repo)
    rec = brief.record(made)
    assert brief.changed(rec)[0] == []
    (repo / "docs" / "b.md").write_text("an unmerged edit\n")  # the working tree is no change
    assert brief.changed(rec)[0] == []
    _merge(repo, "two\n")
    paths_, shas, _whole = brief.changed(rec)
    assert paths_ == [str(repo / "docs" / "b.md")] and shas[1] == _git(repo, "rev-parse", "origin/main:docs/b.md")
    Path(made["base"]).unlink()  # unreadable now: nothing is claimed about it
    assert brief.changed(rec)[0] == [str(repo / "docs" / "b.md")] and brief.changed(rec)[2] is False
    assert brief.changed(None) == ([], (), True)


@pytest.mark.integration
async def test_a_merged_change_marks_brief_changed_after_the_settle(agent, tmp_path, monkeypatch):
    """Rule 7's mark (TD-217 slice 3): a source that reads otherwise as merged marks the record once
    the difference has stood `BRIEF_SETTLE`; another merge restarts the settle and keeps a mark
    already made; the files as recorded again take it away."""
    await park_ticks(agent)
    repo = _repo(tmp_path)
    _merge(repo, "first\n")
    made = _made_from(tmp_path, repo)
    work = tmp_path / "work"
    work.mkdir()
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="w",
                dir=str(work),
                adapter="shell",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                supervised=True,
                prompt="x",
                prompt_from=made,
            )
        )["id"]
        rec = agent.sessions[sid]
        t0 = datetime.now(UTC)
        await agent._brief_pass(t0)
        assert rec.brief_changed is None and sid not in agent._brief_differs
        _merge(repo, "second\n")
        await agent._brief_pass(t0)
        await agent._brief_pass(t0 + BRIEF_SETTLE - timedelta(seconds=1))
        assert rec.brief_changed is None  # shorter than the settle: nothing
        await agent._brief_pass(t0 + BRIEF_SETTLE)
        b = str(repo / "docs" / "b.md")
        assert rec.brief_changed == {"at": t0.isoformat().replace("+00:00", "Z"), "paths": [b]}
        got = (await person.call("get", id=sid))["brief_changed"]
        assert got["paths"] == [b]
        # another merge: the settle restarts, and the mark already made stands
        _merge(repo, "third\n")
        t1 = t0 + BRIEF_SETTLE + timedelta(minutes=1)
        await agent._brief_pass(t1)
        assert agent._brief_differs[sid][1] == t1 and rec.brief_changed["paths"] == [b]
        # a source that cannot be read this time: the mark and the settle stand
        base = Path(made["base"])
        kept = base.read_text()
        base.unlink()
        await agent._brief_pass(t1 + timedelta(seconds=30))
        assert rec.brief_changed["paths"] == [b] and agent._brief_differs[sid][1] == t1
        base.write_text(kept)
        # a record forgotten while the files were read is never saved back
        real = brief.changed

        def forget_meanwhile(bf):
            agent.sessions.pop(sid, None)
            return real(bf)

        saved = []
        with monkeypatch.context() as m:
            m.setattr(brief, "changed", forget_meanwhile)
            m.setattr(agent, "_save", lambda r: saved.append(r.id))
            await agent._brief_pass(t1 + timedelta(seconds=40))
        assert saved == []
        agent.sessions[sid] = rec
        # the files read as recorded again: the mark goes
        _merge(repo, "first\n")
        await agent._brief_pass(t1 + timedelta(minutes=1))
        assert rec.brief_changed is None and sid not in agent._brief_differs
        await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_prompt_typed_whole_replays_as_stored(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="w",
                dir=str(tmp_path),
                adapter="shell",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                supervised=True,
                prompt="just this",
            )
        )["id"]
        assert agent.sessions[sid].brief is None
        await _replayed(agent, sid)
        new = agent.sessions[sid]
        assert new.restarts[0]["prompt"] == "stored" and _launched(sid) == "just this"
        await person.call("kill", id=sid)


async def test_a_member_on_a_node_replays_its_stored_prompt(agent, tmp_path):
    """The techlead's read of #745: a member on a node replays as stored — its `prompt_from` names
    files on that host, and the home reads its own disk — even when the home could read a file of
    that path; the `restarts` entry says `prompt: stored`."""
    from types import SimpleNamespace

    repo = _repo(tmp_path)
    _merge(repo, "merged\n")
    made = _made_from(tmp_path, repo)
    params = {"prompt": "as handed", "prompt_from": made}
    entry: dict = {}
    node = SimpleNamespace(id="ao-w", host=f"{agent.host}-node")
    assert await agent._refill_prompt(node, params, entry) is None
    assert entry == {"prompt": "stored"} and params["prompt"] == "as handed"
    # the same launch record on the home refills from the merged file
    entry = {}
    here = SimpleNamespace(id="ao-w", host=agent.host)
    assert (await agent._refill_prompt(here, params, entry))["sources"]
    assert entry == {} and params["prompt"] == "P\nbase: merged / lane TD-1\n"


@pytest.mark.integration
async def test_a_scheduled_start_keeps_prompt_from_and_fills_it_at_the_instant(agent, tmp_path):
    """The techlead's note on #714: a create with `start_at` keeps `prompt_from` through
    `launch_params`, and the start — a replay — reads the files as they are then."""
    await park_ticks(agent)
    repo = _repo(tmp_path)
    _merge(repo, "then {lane}\n")
    made = _made_from(tmp_path, repo)
    work = tmp_path / "work"
    work.mkdir()
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="w",
                dir=str(work),
                adapter="shell",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                prompt="P\nbase: then TD-1 / lane TD-1\n",
                prompt_from=made,
                start_at=(datetime.now(UTC) + timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
            )
        )["id"]
        assert agent._read_launch(sid)["prompt_from"] == made
        _merge(repo, "now {lane}\n")
        await person.call("set_start", id=sid, start_at="now")
        await agent._keep_running(datetime.now(UTC) + timedelta(seconds=1))
        new = agent.sessions[sid]
        assert [r["why"] for r in new.restarts] == ["start"] and "prompt" not in new.restarts[0]
        assert _launched(sid) == "P\nbase: now TD-1 / lane TD-1\n"
        await person.call("kill", id=sid)


@pytest.mark.unit
def test_a_crlf_file_fills_as_the_client_reads_it(tmp_path):
    """The review of #745: the client reads with universal newlines, so the replay does too."""
    base = tmp_path / "b.md"
    base.write_bytes(b"one\r\ntwo {x}\r\n")
    assert brief.fill({"base": str(base), "slots": {"{x}": {"text": "X"}}})[0] == "one\ntwo X\n"


def _mark(rec) -> None:
    """What a settled `_brief_pass` leaves, and the state rule 7's restart reads."""
    rec.brief_changed = {"at": "2026-09-29T07:00:00Z", "paths": ["/r/docs/b.md"]}
    rec.state, rec.confidence, rec.pending = "idle", "hook", None
    rec.git = {"dirty": 0, "unpushed": 0}


@pytest.mark.first_shape
@pytest.mark.integration
async def test_an_idle_member_whose_brief_changed_is_restarted_once_on_the_new_brief(agent, tmp_path):
    """Rule 7's second telling (TD-217 slice 4): an idle member, holding nothing, declared nothing,
    its work pushed, is closed and replayed by the tick, `why: brief`; the new record carries no mark,
    so it is restarted once."""
    await park_ticks(agent)
    repo = _repo(tmp_path)
    _merge(repo, "first {lane}\n")
    made = _made_from(tmp_path, repo)
    work = tmp_path / "work"
    work.mkdir()
    async with LocalClient() as person:
        params = {"dir": str(work), "adapter": "shell", "argv": ["bash", "--norc", "--noprofile"]}
        sid = (
            await person.call(
                "create", name="m", unattended=True, supervised=True, prompt="old", prompt_from=made, **params
            )
        )["id"]
        _merge(repo, "second {lane}\n")
        _mark(agent.sessions[sid])
        now = datetime.now(UTC)
        await agent._keep_running(now)
        new = agent.sessions[sid]
        assert [r["why"] for r in new.restarts] == ["brief"] and new.brief_changed is None
        assert _launched(sid) == "P\nbase: second TD-1 / lane TD-1\n"
        new.state, new.confidence, new.git = "idle", "hook", {"dirty": 0, "unpushed": 0}
        await agent._keep_running(now + RESTART_SETTLE + timedelta(seconds=1))
        assert [r["why"] for r in agent.sessions[sid].restarts] == ["brief"]  # no mark, no second restart
        # marked again, then closed by a person: a Close is never undone (the techlead's read of #748)
        again = agent.sessions[sid]
        _mark(again)
        await person.call("close", id=sid)
        await agent._keep_running(now + 2 * RESTART_SETTLE + timedelta(seconds=2))
        assert agent.sessions[sid].state == "closed"
        assert [r["why"] for r in agent.sessions[sid].restarts] == ["brief"]
        with contextlib.suppress(Exception):
            await person.call("kill", id=sid)


@pytest.mark.first_shape
@pytest.mark.integration
async def test_what_the_brief_restart_leaves_alone(agent, tmp_path):
    """Never a working member, one holding a claim, one with work left or unknown, a declared one, a
    seat, an interactive one, a gated or suspended one, one past its stop time or wrapping up, and
    not a node's."""
    from sessionorc.models import ProgressEntry

    await park_ticks(agent)
    params = {"dir": str(tmp_path), "adapter": "shell", "argv": ["bash", "--norc", "--noprofile"]}
    five = (datetime.now(UTC) - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
    cases = {
        "working": {"state": "working"},
        "scraped": {"confidence": "scraped"},
        "claim": {"progress": [ProgressEntry(ref="TD-1", status="claimed", source="declared")]},
        "dirty": {"git": {"dirty": 2, "unpushed": 0}},
        "unknown": {"git": {}},
        "declared": {"out_of_work": {"at": "2026-09-29T07:00:00Z", "why": "x"}},
        "wanted": {"restart_wanted": {"at": "2026-09-29T07:00:00Z", "why": "x", "early": True}},
        "pending": {"pending": {"kind": "permission", "text": "x"}},
        "superseded": {"superseded_by": "ao-other"},
        "ceiling": {"restarts": [{"at": five, "why": "crash"}] * 3},
        "seat": {"seat": {"trigger": "asks"}},
        "interactive": {"unattended": False},
        "gated": {"gated": {"at": "2026-09-29T07:00:00Z"}},
        "wrapup": {"wrapup_sent_at": "2026-09-29T07:00:00Z"},
        "stopped": {"run_until": "2000-01-01T00:00:00Z"},
        "node": {"host": "elsewhere"},
    }
    async with LocalClient() as person:
        ids = {}
        for n, fields in cases.items():
            sid = (await person.call("create", name=n, unattended=True, supervised=True, prompt="p", **params))["id"]
            _mark(agent.sessions[sid])
            for k, v in fields.items():
                setattr(agent.sessions[sid], k, v)
            ids[n] = sid
        await agent._keep_running(datetime.now(UTC))
        assert agent.sessions[ids["ceiling"]].restart_ceiling  # at its ceiling it is the person's
        for n, sid in ids.items():
            assert not [r for r in agent.sessions[sid].restarts if r.get("why") == "brief"], n
            agent.sessions[sid].host = agent.host
            await person.call("kill", id=sid)


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_brief_restart_takes_a_member_holding_only_waiting_claims_and_carries_them(agent, tmp_path):
    """§6 rule 7 *A changed brief applies at the next entry boundary* (TD-1485, built by TD-1517): a waiting
    claim (rule 5's: its PR open and the next move someone else's) is no claim in progress for the `brief`
    trigger, so an idle member holding only that is restarted and the claim rides the replay; a claim whose
    PR waits on its own CI holds it back, beside a waiting one too, and so does any claim on a record a
    person's Apply relaunched."""
    from sessionorc.models import MailEntry, ProgressEntry

    await park_ticks(agent)
    now = datetime.now(UTC)
    at = now.isoformat().replace("+00:00", "Z")

    def steer(sid: str, ref: str) -> MailEntry:
        return MailEntry(
            id=f"m-{sid}", from_=sid, to=["person"], at=at, kind="steer", text="go?", about=ref, default="go",
            bound=(now + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        )  # fmt: skip

    async with LocalClient() as person:
        ids = {}
        num = {"waiting": 1, "ci": 2, "relaunched": 3, "mixed": 4}
        for n in num:
            (tmp_path / n).mkdir()
            params = {"dir": str(tmp_path / n), "adapter": "shell", "argv": ["bash", "--norc", "--noprofile"]}
            sid = (await person.call("create", name=n, unattended=True, supervised=True, prompt="p", **params))["id"]
            rec = agent.sessions[sid]
            _mark(rec)
            rec.repo = "/r"
            rec.progress = [ProgressEntry(ref=f"TD-00{num[n]}", review_pr=11)]
            ids[n] = sid
        # one waiting claim beside one in progress: still mid-entry
        agent.sessions[ids["mixed"]].progress.append(ProgressEntry(ref="TD-005", review_pr=11))
        agent._repos["/r"] = {"prs": {"open": [{"number": 11}]}}
        # the waiting one's next move is the person's; the CI one's is its own; the relaunched one waits too
        agent.person_inbox[:] = [steer(ids[n], f"TD-00{num[n]}") for n in ("waiting", "relaunched", "mixed")]
        agent.sessions[ids["relaunched"]].relaunch = {"at": at}
        assert [e.ref for e in agent._waiting_claims(agent.sessions[ids["waiting"]])] == ["TD-001"]
        assert agent._waiting_claims(agent.sessions[ids["ci"]]) == []
        await agent._keep_running(now)
        new = agent.sessions[ids["waiting"]]
        assert [r["why"] for r in new.restarts] == ["brief"] and new.brief_changed is None
        (carried,) = new.progress
        assert (carried.ref, carried.status, carried.review_pr) == ("TD-001", "claimed", 11)
        for n in ("ci", "relaunched", "mixed"):
            assert not [r for r in agent.sessions[ids[n]].restarts if r.get("why") in ("brief", "flow")], n
        for sid in ids.values():
            with contextlib.suppress(Exception):
                await person.call("kill", id=sid)


async def test_every_reply_to_a_member_whose_brief_changed_carries_the_clause(agent, tmp_path, capsys):
    from sessionorc import client as clientmod
    from sessionorc.agent import BRIEF_CLAUSE
    from shiftlead import cli

    async with LocalClient() as person:
        params = {"dir": str(tmp_path), "adapter": "shell", "argv": ["bash", "--norc"], "unattended": True}
        w = (await person.call("create", name="w", **params))["id"]
    async with LocalClient(caller=w) as wc:
        await wc.call("get", id=w)
        assert not (clientmod.last_mail or {}).get("brief")
        agent.sessions[w].brief_changed = {"at": "2026-09-29T07:00:00Z", "paths": ["/r/b.md"]}
        await wc.call("get", id=w)
        assert clientmod.last_mail["brief"] == BRIEF_CLAUSE
        # it says when (§6 rule 7, TD-1485): at the next entry boundary, a waiting entry being one
        assert BRIEF_CLAUSE.startswith("your brief changed — it applies from your next entry: finish the one")
        assert "merged, dropped or waiting" in BRIEF_CLAUSE and 'restart --why "brief changed"' in BRIEF_CLAUSE
        import argparse

        cli.unread_line(argparse.Namespace(json=False))
        assert capsys.readouterr().out == f"[shiftlead] ({BRIEF_CLAUSE}) — finish the entry in hand, then declare\n"
        # a restart it declares now is never early, and once declared the clause is not repeated
        await wc.call("progress", id=w, ref=None, status="restart", why="brief changed")
        assert agent.sessions[w].restart_wanted.get("early") is None
        assert not (clientmod.last_mail or {}).get("brief")
        agent.sessions[w].brief_changed = None
    clientmod.last_mail = None


@pytest.mark.unit
def test_a_template_record_from_before_a_slot_existed_reads_the_file_beside_its_base(tmp_path):
    # design §6 rule 7; the first shape's item 5 (§4.9c *What this replaces*): a record whose slots predate `{stage}`
    # and `{flow}` is told what it was told before — `<stem>.stage.md` beside the template, `none` where there is no
    # such file
    base = tmp_path / "grinder.md"
    base.write_text("base: {repo} | {stage} | {flow} | {lane}\n")
    (tmp_path / "grinder.stage.md").write_text("held words for {lane}\n")
    sup = tmp_path / "sup.md"
    sup.write_text("repo {stage}\n")  # a brace word in a slot's text is never the default pass's
    made = {"base": str(base), "slots": {"{repo}": {"file": str(sup)}, "{lane}": {"text": "TD-1"}}}
    text, sources = brief.fill(made)
    assert text == "base: repo {stage} | held words for TD-1 | none | TD-1\n"
    assert [s["path"] for s in sources] == [str(base), str(tmp_path / "grinder.stage.md"), str(sup)]
    # a slot the record names is filled from it, never from the file beside
    made["slots"]["{stage}"] = {"text": "S"}
    sup.write_text("repo\n")  # (a later slot still replaces its name in an earlier one's text: named, not this pass's)
    assert brief.fill(made)[0] == "base: repo | S | none | TD-1\n"
    # a base no template made (its slots never name `{repo}`) is left as it is
    whole = {"base": str(base), "slots": {"{lane}": {"text": "TD-1"}}}
    assert brief.fill(whole)[0] == "base: {repo} | {stage} | {flow} | TD-1\n"


@pytest.mark.unit
def test_a_record_from_before_the_layout_slots_replays_its_stored_prompt(tmp_path):
    """TD-588, design §4.9c: a repo's layout cannot come from a file beside the package's template, so
    a record whose slots predate `{test}`, `{gate}` … — in its base or in a file slot's text — is
    `Unreadable` and replays the prompt it started with; one that names them fills them as recorded."""
    from shiftlead import repoconfig

    assert brief.LAYOUT_SLOTS == repoconfig.LAYOUT_SLOTS  # the two packages name the same slots
    base = tmp_path / "grinder.md"
    base.write_text("base: {repo} | run {test} | gate {gate} | {lane}\n")
    sup = tmp_path / "sup.md"
    sup.write_text("repo\n")
    made = {"base": str(base), "slots": {"{repo}": {"file": str(sup)}, "{lane}": {"text": "TD-1"}}}
    with pytest.raises(brief.Unreadable, match=r"\{gate\}, \{test\}"):
        brief.fill(made)
    stage = tmp_path / "grinder.stage.md"  # in a file slot's text, the {design_dir} the [a-z] pass misses
    stage.write_text("read {design_dir}\n")
    base.write_text("base: {repo} | {stage}\n")
    made["slots"]["{stage}"] = {"file": str(stage)}
    with pytest.raises(brief.Unreadable, match=r"\{design_dir\}"):
        brief.fill(made)
    made["slots"]["{design_dir}"] = {"text": "docs/design/"}  # as compose records it
    assert brief.fill(made)[0] == "base: repo | read docs/design/\n"
    base.write_text("base: {repo} | {gate}\n")  # `{pr}` after `{gate}`, as compose records them
    made["slots"] = {
        "{repo}": {"file": str(sup)},
        "{gate}": {"text": "python3 scripts/check_cadence.py --pr {pr}"},
        "{pr}": {"text": "<n>"},
    }
    assert brief.fill(made)[0] == "base: repo | python3 scripts/check_cadence.py --pr <n>\n"


@pytest.mark.unit
def test_a_record_from_before_merge_replays_its_stored_prompt(tmp_path):
    """TD-1418, design §6 rule 7 (a record written before the layout slots replays its stored prompt): the
    replay check reads `{merge}` among the layout slots, so a record made before a brief named it — its base now
    naming `{merge}`, its slots not — is `Unreadable` and replays its stored prompt; one that recorded it fills it,
    `{pr}` after it."""
    from sessionorc import person_words
    from shiftlead import repoconfig

    assert "{merge}" in brief.LAYOUT_SLOTS and len(set(brief.LAYOUT_SLOTS) - set(person_words.SLOTS)) == 10
    base = tmp_path / "grinder.md"
    base.write_text("base: {repo} | gate {gate} | {merge}\n")
    sup = tmp_path / "sup.md"
    sup.write_text("repo\n")
    gate = {"text": "python3 scripts/check_cadence.py --pr {pr}"}
    made = {"base": str(base), "slots": {"{repo}": {"file": str(sup)}, "{gate}": gate, "{pr}": {"text": "<n>"}}}
    with pytest.raises(brief.Unreadable, match=r"\{merge\}"):
        brief.fill(made)
    line = repoconfig.merge_line("python3 scripts/check_cadence.py", "python3 scripts/forge.py squash-message")
    made["slots"] = {"{repo}": {"file": str(sup)}, "{gate}": gate, "{merge}": {"text": line}, "{pr}": {"text": "<n>"}}
    filled = brief.fill(made)[0]
    assert "{pr}" not in filled and line.replace("{pr}", "<n>") in filled
