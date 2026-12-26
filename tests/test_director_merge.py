"""TD-1936, design §4.9b *Acting by delegation* (`merge`) and *How the person sees the acts*, §4.4 *The director's
ready fields*, §6 rule 3 `watch` (the wake on a ready PR), §4.7 `ao pr show` and `ao pr merge`, §5 `director.delegate`,
`director.merge_paths`, `director.review` and `director.digest_at`, §4.5a the Director card's **delegate** and
**review**, the digest's **Dismiss all** and the act record's **Seen**."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks
from design_doc import section

from sessionorc import cadence, director_merge, held, reports, sync
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError
from sessionorc.agent_director import digest_due
from sessionorc.client import LocalClient
from sessionorc.models import PERSON, ProgressEntry, Session, now_iso
from shiftlead.ui import queue as ui_queue
from shiftlead.ui.inbox import inbox_sections
from shiftlead.ui.settings_page import director_card

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}
HEAD = "a" * 40
MOVED = "b" * 40
CADENCE = (
    '[precheck-paths]\n"docs/ledger/* docs/design/* docs/design.md docs/briefs/* docs/decisions/* docs/notes/* '
    'docs/claude-memory/* README.md AGENTS.md" = "x"\n'
)


@pytest.fixture(autouse=True)
def _no_gh(monkeypatch):
    monkeypatch.setattr(reports, "merged_prs", lambda *a, **kw: None)


def _repo(tmp_path: Path, held: str = "held:\n  - docs/notes/held/**\n") -> Path:
    root = tmp_path / "shiftlead"
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "cadence.toml").write_text(CADENCE)
    (root / ".shiftlead.yml").write_text(held)
    return root


def _delegate(merge: bool = True, review: str = "none", paths=None, at: str = "08:00") -> None:
    d = {"work": "on", "delegate": ["merge"] if merge else [], "review": review, "digest_at": at}
    d["groom"] = "off"  # the seed's pass, due on a director never groomed, is test_prefs_groom's
    if paths is not None:
        d["merge_paths"] = paths
    settings_mod.save({"director": d})


# -- pure: the bound, the evidence, ready, the reader's pass, the digest's time ---------------------------------


def test_the_default_bound_is_the_docs_globs_less_the_design_briefs_decisions_and_held(tmp_path):
    root = _repo(tmp_path)
    b = director_merge.bound(root, "docs")
    assert isinstance(b, director_merge.Bound) and b.docs
    assert b.covers("docs/notes/a.md") and b.covers("README.md") and b.covers("docs/ledger/TD-1.md")
    for path in ("docs/design/4.4.md", "docs/design.md", "docs/briefs/grinder.md", "docs/decisions/x.md",
                 "AGENTS.md", "docs/notes/CLAUDE.md", "docs/claude-memory/MEMORY.md",
                 "docs/notes/held/x.md", "src/sessionorc/agent.py"):  # fmt: skip
        assert not b.covers(path), path
    assert b.outside(["docs/notes/a.md", "docs/design/4.4.md"]) == "docs/design/4.4.md"
    assert b.outside([]) == "(no files)", "a PR of no file is never in the line"
    own = director_merge.bound(root, ["docs/notes/**", "src/x.py"])
    assert own.covers("docs/notes/deep/a.md") and own.covers("src/x.py") and not own.covers("docs/notes/held/x.md")
    (root / ".shiftlead.yml").write_text("held: 3\n")
    assert isinstance(director_merge.bound(root, "docs"), str), "an unreadable held: is no bound"


def test_evidence_is_the_newest_cadence_review_verdict_and_ready_needs_every_part():
    bodies = ["cadence-review: BLOCK · head abc", "a word", "cadence-review: ship · head def"]
    assert director_merge.evidence(bodies) == "SHIP"
    assert director_merge.evidence(["nothing"]) is None
    held = ["docs/notes/held/**"]
    assert director_merge.ready(True, "SHIP", ["docs/notes/a.md"], held, False)
    assert director_merge.ready(True, "FIXED", ["docs/notes/a.md"], held, False)
    assert not director_merge.ready(False, "SHIP", ["docs/notes/a.md"], held, False), "precheck not green"
    assert not director_merge.ready(True, "BLOCK", ["docs/notes/a.md"], held, False)
    assert not director_merge.ready(True, "SHIP", [f"docs/notes/{i}.md" for i in range(100)], held, False)
    assert not director_merge.ready(True, "SHIP", ["docs/notes/held/a.md"], held, False), "held: no pass"
    assert director_merge.ready(True, "SHIP", ["docs/notes/held/a.md"], held, True)


def test_a_readers_pass_counts_only_at_the_head_the_reading_saw():
    seen = "2026-12-10T10:00:00+00:00"
    passed = [{"to": "s-r", "at": "2026-12-10T11:00:00Z", "state": "answered", "verdict": "pass"}]
    assert director_merge.reader_pass(passed, seen)
    assert not director_merge.reader_pass(passed, "2026-12-10T12:00:00+00:00"), "asked before the head"
    assert not director_merge.reader_pass([{**passed[0], "verdict": "fail"}], seen)
    assert not director_merge.reader_pass([{**passed[0], "to": "person"}], seen), "the person's copy is no read"


@pytest.mark.unit
@pytest.mark.parametrize("holder_at", ["2026-12-10T08:59:59Z", "2026-12-10T09:00:00Z", "2026-12-10T09:00:01Z"])
@pytest.mark.parametrize("flip", [False, True])
def test_a_prs_author_is_never_the_session_that_took_it_as_a_work_order(holder_at, flip):
    """TD-3132: `created` is in whole seconds, so which of two records made together read as the PR's author turned on
    the clock, and the refusal then named the author as the holder."""

    def rec(name, at, branch=None, interactive=False, *progress):
        git = {"branch": branch} if branch else None
        return Session(id=name, name=name, kind="interactive", dir="/x", adapter="shell", created=at,
                       unattended=not interactive, state="idle", git=git, progress=list(progress))  # fmt: skip

    def check(author, holder):
        records = [holder, author] if flip else [author, holder]
        assert director_merge.authors(5, "docs-notes", records)[0] is author
        assert director_merge.holders(5, "docs-notes", [], records, author) == ["w"]
        assert director_merge.waits_merge(5, "docs-notes", records, None), "the interactive author's: the person's"

    at, order = "2026-12-10T09:00:00Z", ProgressEntry(ref="pr:5")
    # the author on its branch, or gone from it with its entry naming the PR; the holder claiming the PR alone
    check(rec("author", at, "docs-notes", True), rec("w", holder_at, None, False, order))
    check(rec("author", at, None, True, ProgressEntry(ref="TD-7", pr=5)), rec("w", holder_at, None, False, order))
    # the holder has the branch checked out too, or said its order done with the PR's number
    check(rec("author", at, "docs-notes", True), rec("w", holder_at, "docs-notes", False, order))
    done = ProgressEntry(ref="pr:5", status="done", pr=5)
    check(rec("author", at, "docs-notes", True, order), rec("w", holder_at, None, False, done))


@pytest.mark.unit
def test_of_two_records_that_wrote_a_pr_the_newest_is_its_author():
    old, new = (
        Session(id=i, name=i, kind="interactive", dir="/x", adapter="shell", created=at, git={"branch": "b"})
        for i, at in (("old", "2026-12-10T09:00:00Z"), ("new", "2026-12-10T09:00:01Z"))
    )
    assert [r.id for r in director_merge.authors(5, "b", [old, new])] == ["new", "old"]


def test_the_digest_is_due_once_a_day_at_its_local_time():
    local = datetime.now().astimezone().replace(hour=9, minute=0, second=0, microsecond=0)
    now = local.astimezone(UTC)
    assert digest_due(now, "08:00", None)
    assert not digest_due(now, "10:00", None), "before its time"
    assert not digest_due(now, "08:00", (now - timedelta(minutes=30)).isoformat()), "written today"
    assert digest_due(now, "08:00", (now - timedelta(days=1)).isoformat())


# -- §4.5a: the Director card's delegate and review --------------------------------------------------------------


def test_the_director_cards_delegate_and_review_controls():
    row = next(
        line
        for line in section("4.5a").splitlines()
        if line.startswith("| Settings page: **Director** card, working for you | **work**, **delegate**, **review**")
    )
    assert "**merge paths**" in row and "**review**" in row
    card = director_card(
        True, {"level": "conservative", "work": "on", "delegate": ["merge"], "merge_paths": ["docs/notes/**"],
               "review": "digest", "digest_at": "07:30"}, [],
    )  # fmt: skip
    assert (card["merge"], card["merge_paths"], card["review"], card["digest_at"]) == (
        True, "docs/notes/**", "digest", "07:30"
    )  # fmt: skip
    assert [r["name"] for r in card["reviews"]] == ["none", "digest", "each"]
    plain = director_card(True, {"level": "conservative"}, [])
    assert (plain["merge"], plain["merge_paths"], plain["review"], plain["digest_at"]) == (False, "", "none", "")
    with pytest.raises(ValueError):
        settings_mod.parse_director({"delegate": ["deploy"]})
    with pytest.raises(ValueError):
        settings_mod.parse_director({"review": "weekly"})
    assert settings_mod.merge_delegated({"director": {"work": "on", "delegate": ["merge"]}})
    assert not settings_mod.merge_delegated({"director": {"work": "off", "delegate": ["merge"]}}), "work off"


@pytest.fixture
def client(subprocess_agent):
    from fastapi.testclient import TestClient

    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.mark.unit
def test_the_director_cards_save_writes_delegate_paths_review_and_digest(client, subprocess_agent):
    from sessionorc.client import call_sync

    body = {"level": "conservative", "groom": "", "work": "on", "watch": "", "delegate": ["merge"],
            "merge_paths": "docs/notes/** docs/ledger/*", "review": "each", "digest_at": "", "repos": {}}  # fmt: skip
    assert client.post("/api/settings/director", json=body).json()["ok"]
    got = call_sync("settings")["director"]
    assert (got["delegate"], got["merge_paths"], got["review"], got["digest_at"]) == (
        ["merge"], ["docs/notes/**", "docs/ledger/*"], "each", "08:00"
    )  # fmt: skip
    assert client.post("/api/settings/director", json={**body, "merge_paths": ""}).json()["ok"]
    assert call_sync("settings")["director"]["merge_paths"] == "docs", "empty is docs"
    bad = client.post("/api/settings/director", json={**body, "review": "weekly"})
    assert bad.status_code == 400 and "review" in bad.json()["detail"]
    assert client.post("/api/settings/director", json={**body, "work": "off", "delegate": []}).json()["ok"]


# -- the agent: ready fields, the wake, pr show, pr merge ---------------------------------------------------------


async def _director(agent, person, tmp_path) -> str:
    agent._logins[("github", "")] = "paul"  # the home's own login, whose the PRs here are (TD-3150)
    (tmp_path / "director").mkdir(exist_ok=True)
    got = await person.call(
        "create", **SHELL, name="director", dir=str(tmp_path / "director"), prompt="brief", seat={"trigger": "prompt"}
    )
    assert agent.sessions[got["id"]].repo is None, "the seat as director_create makes it: no repo"
    await agent._director_work_pass(agent.sessions[got["id"]])
    return got["id"]


async def _author(
    agent, person, tmp_path, branch: str = "docs-notes", interactive: bool = True, name: str = "author", repo=None
) -> str:
    (tmp_path / name).mkdir(exist_ok=True)
    got = await person.call("create", **SHELL, name=name, dir=str(tmp_path / name))
    rec = agent.sessions[got["id"]]
    rec.git = {"branch": branch}
    rec.unattended = not interactive
    rec.repo = str(repo or tmp_path / "shiftlead")  # a record of the PR's repo (§4.4 *The director's ready fields*)
    return got["id"]


def _row(n=5, files=("docs/notes/a.md",), evidence="SHIP", head=HEAD, green=True, **kw) -> dict:
    return {"number": n, "head": head, "branch": "docs-notes", "checks": "green", "prechecked": True,
            "precheck_seen": "SUCCESS 2026-12-10T09:00:00Z" if green else "FAILURE 2026-12-10T09:00:00Z",
            "files": list(files), "files_n": len(files), "evidence": evidence, "read_head": head,
            "head_seen": "2026-12-10T09:00:00+00:00", **kw}  # fmt: skip


def _reading(root: Path, rows, remote="git@github.com:o/shiftlead.git", pr_orders=None) -> dict:
    bound = director_merge.bound(root, settings_mod.director(settings_mod.load())["merge_paths"])
    return {
        str(root): {
            "name": "shiftlead",
            "root": str(root),
            "remote": remote,
            "at": now_iso(),
            "prs": {"at": now_iso(), "open": list(rows)},
            "pr_orders": pr_orders or {},
            "merge_bound": {**bound.as_dict(), "held": sync.held_globs(root) or []},
        }
    }


async def test_the_director_is_due_at_once_on_a_ready_pr_in_the_merge_line_only(agent, tmp_path):
    await park_ticks(agent)
    root = _repo(tmp_path)
    async with LocalClient() as person:
        _delegate()
        d = await _director(agent, person, tmp_path)
        await _author(agent, person, tmp_path)
        rec = agent.sessions[d]
        agent._repos = _reading(root, [_row(5), _row(6, files=("src/x.py",)), _row(7, evidence="BLOCK")])
        await agent._ready_pass()
        rows = {p["number"]: p for p in agent._repos[str(root)]["prs"]["open"]}
        assert rows[5]["ready"] and rows[5]["waits_merge"], "ready and waiting on the person"
        assert rows[6]["ready"], "ready, but outside the paths"
        assert not rows[7]["ready"], "review BLOCK"
        records = list(agent._graph().values())
        now = datetime.now(UTC)
        assert agent._ready_cause(rec, records, now) == {"by": "watch", "ready": ["shiftlead#5"]}
        # nor for one outside the org's, or while whose it is is not known (TD-3150)
        for why in ("author mallory is not the home's", reports.LOGIN_UNREAD):
            rows[5]["outside"] = why
            assert agent.ready_in_paths() == [] and agent._ready_cause(rec, records, now) is None
        del rows[5]["outside"]
        assert agent.ready_in_paths() == ["shiftlead#5"]
        # not without merge: the fields come off and no wake
        _delegate(merge=False)
        await agent._ready_pass()
        assert "ready" not in agent._repos[str(root)]["prs"]["open"][0]
        assert agent._ready_cause(rec, records, now) is None
        # a ready PR outside the paths alone wakes nothing
        _delegate()
        agent._repos = _reading(root, [_row(6, files=("docs/design/4.4.md",))])
        await agent._ready_pass()
        assert agent._repos[str(root)]["prs"]["open"][0]["ready"]
        assert agent._ready_cause(rec, records, now) is None
        await person.call("kill", id=d)


async def test_a_ready_fill_never_silences_the_directors_plain_watch(agent, tmp_path):
    """Review of #5804, finding 1: a ready fill's entry matches only a ready cause, so the plain watch cause standing
    beside it still fills; and a ready fill is made once per set of PRs."""
    await park_ticks(agent)
    root = _repo(tmp_path)
    async with LocalClient() as person:
        _delegate()
        d = await _director(agent, person, tmp_path)
        await _author(agent, person, tmp_path)
        rec = agent.sessions[d]
        agent._repos = _reading(root, [_row(5)])
        await agent._ready_pass()
        records = list(agent._graph().values())
        now = datetime.now(UTC)

        def fill(due):
            rec.seat_filled = [*rec.seat_filled, {**{k: v for k, v in due.items() if k != "at"}, "at": now_iso()}]
            rec.seat_due = None

        due = agent._seat_due(rec, now, records)
        assert (due["by"], due["ready"]) == ("watch", ["shiftlead#5"])
        fill(due)
        due = agent._seat_due(rec, now, records)
        assert due is not None and due["by"] == "watch" and "ready" not in due, "the plain watch still fills"
        fill(due)
        rec.watch_seen = {"at": now_iso(), "digest": due["seen"], "was": None}
        assert agent._seat_due(rec, now, records) is None, "once per set of PRs: #5 still stands, ready"
        assert [e.get("ready") for e in rec.seat_filled] == [["shiftlead#5"]], "the ready fill kept, #5 standing"
        # a second ready PR is a new set: a fill again
        agent._repos = _reading(root, [_row(5), _row(8)])
        await agent._ready_pass()
        due = agent._seat_due(rec, now, records)
        assert due is not None and due["ready"] == ["shiftlead#5", "shiftlead#8"]
        # once no PR is ready, the ready entry goes
        rec.seat_due = None
        agent._repos = _reading(root, [_row(5, evidence="BLOCK")])
        await agent._ready_pass()
        agent._seat_due(rec, now, records)
        assert not [e for e in rec.seat_filled if "ready" in e]
        await person.call("kill", id=d)


def test_the_reading_carries_files_and_evidence_read_from_the_forge(monkeypatch, tmp_path):
    monkeypatch.setattr(director_merge, "pr_files", lambda n, **kw: ["docs/notes/a.md"])
    monkeypatch.setattr(director_merge, "comment_bodies", lambda n, **kw: ["cadence-review: SHIP · x"])
    prs = [{"number": 5, "head": HEAD, "checks": "green", "precheck_seen": "SUCCESS t", "created": "x"}]
    reports._ready_flags(tmp_path, prs, {}, 5.0)
    p = prs[0]
    assert (p["files"], p["files_n"], p["evidence"], p["read_head"]) == (["docs/notes/a.md"], 1, "SHIP", HEAD)
    # the same head and precheck: carried, never read again
    monkeypatch.setattr(director_merge, "pr_files", lambda n, **kw: pytest.fail("read again"))
    again = [{"number": 5, "head": HEAD, "checks": "green", "precheck_seen": "SUCCESS t", "created": "x"}]
    reports._ready_flags(tmp_path, again, {5: p}, 5.0)
    assert again[0]["evidence"] == "SHIP" and again[0]["head_seen"] == p["head_seen"]


def _live(head=HEAD, files=("docs/notes/a.md",), fork=False, comments=("cadence-review: SHIP · h",), green=True,
          author="paul"):  # fmt: skip
    return {
        "state": "open", "title": "notes: a typo", "body": "b", "head": head, "branch": "docs-notes", "base": "main",
        "fork": fork, "author": author, "url": "https://github.com/o/shiftlead/pull/5",
        "rollup": [{"context": reports.PRECHECK_CONTEXT, "state": "SUCCESS" if green else "FAILURE"}],
        "files": list(files), "diff": "diff --git a/docs/notes/a.md", "truncated": False, "comments": list(comments),
    }  # fmt: skip


async def test_ao_pr_show_reads_the_forge_with_the_rows_ready_fields(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    root = _repo(tmp_path)
    _delegate()
    monkeypatch.setattr(director_merge, "read_pr", lambda repo, n, timeout=30.0: _live())
    async with LocalClient() as person:
        await _author(agent, person, tmp_path)
        agent._repos = _reading(root, [_row(5)])
        await agent._ready_pass()
        got = await person.call("pr_show", pr="shiftlead#5")
        assert (got["head"], got["files"], got["truncated"], got["ready"], got["waits_merge"]) == (
            HEAD, ["docs/notes/a.md"], False, True, True
        )  # fmt: skip
        assert "diff --git" in got["diff"]
        monkeypatch.setattr(director_merge, "read_pr", lambda repo, n, timeout=30.0: _live(head=MOVED))
        assert (await person.call("pr_show", pr="shiftlead#5"))["ready"] is None, "read at another head"
        with pytest.raises(Exception, match="unknown repo"):
            await person.call("pr_show", pr="nowhere#5")
        agent._repos = _reading(root, [_row(5)], remote="git@gitlab.com:o/shiftlead.git")
        with pytest.raises(Exception, match="not a GitHub repo"):
            await person.call("pr_show", pr="shiftlead#5")


class _Forge:
    """The gate, the squash's composer and the merge, faked at their seams: the composer writes the body
    `squash-message` would, its `Merged-by:` from the `AGENT_NAME` `squash_env` gives it."""

    def __init__(self, monkeypatch, tmp_path, verdict="pass"):
        self.merged: list[tuple[int, str, str]] = []
        self.where = tmp_path / "merges" / "shiftlead"
        self.where.mkdir(parents=True)
        monkeypatch.setattr(director_merge, "tree", lambda root, repo, base: self.where)
        monkeypatch.setattr(cadence, "pinned", lambda root: True)
        monkeypatch.setattr(cadence, "check", lambda *a, **kw: {"verdict": verdict, "failed": ["review"]})

        def compose(root, n, out, *, merged_by):
            env = sync.squash_env({"AGENT_MODEL": "x"}, merged_by)
            Path(out, "sha").write_text(HEAD)
            Path(out, "subject").write_text("notes: a typo (#5)")
            Path(out, "body").write_text(f"a typo\n\nMerged-by: {env['AGENT_NAME']}\n")

        def merge(root, n, head, *, subject, body_file):
            self.merged.append((n, head, Path(body_file).read_text()))

        monkeypatch.setattr(sync, "compose", compose)
        monkeypatch.setattr(sync, "merge", merge)


async def test_the_director_merges_a_doc_only_pr_and_writes_its_act_record(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    root = _repo(tmp_path)
    _delegate()
    forge = _Forge(monkeypatch, tmp_path)
    monkeypatch.setattr(director_merge, "read_pr", lambda repo, n, timeout=30.0: _live())
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        await _author(agent, person, tmp_path)
        agent._repos = _reading(root, [_row(5)])
        got = await agent.rpc_pr_merge("shiftlead#5", head=HEAD, why="a typo in the notes", for_="person", caller=d)
        assert got["merged"] and got["pr"] == "shiftlead#5"
        ((n, head, body),) = forge.merged
        assert (n, head) == (5, HEAD)
        signed = [line for line in body.splitlines() if line.startswith("Merged-by:")]
        assert signed == [f"Merged-by: {agent.sessions[d].name}"], "one trailer, naming the director seat"
        act = next(e for e in agent.person_inbox if e.id == got["act"])
        assert (act.shows, act.about, act.kind) == ("act", "shiftlead#5", "note")
        assert act.text.startswith("merged for you: a typo in the notes")
        # drawn on the entry's card where one names the PR, else in the Inbox; under Read, uncounted
        drawn = act.to_dict()
        index = {"pr:shiftlead#5": ("card-7", "shiftlead#TD-7"), "shiftlead#TD-7": ("card-7", "shiftlead#TD-7")}
        inbox = {"home": "inbox", "on_card": "", "on_row": "", "mentions": [], "tied": None}
        assert ui_queue.director_home(drawn, index, inbox)["on_card"] == "card-7"
        assert ui_queue.director_home(drawn, {}, inbox) is inbox, "no card names the PR: the Inbox"
        assert ui_queue.want_of(drawn, "fyi") == "read"
        await person.call("kill", id=d)


async def test_each_merge_refusal(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    root = _repo(tmp_path)
    _delegate()
    _Forge(monkeypatch, tmp_path)
    live = {"pr": _live()}
    monkeypatch.setattr(director_merge, "read_pr", lambda repo, n, timeout=30.0: live["pr"])
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        a = await _author(agent, person, tmp_path)
        other = (await person.call("create", **SHELL, name="w", dir=str(tmp_path)))["id"]
        agent.sessions[other].repo = str(root)
        # made a second or more after the author, as under a loaded suite: its `pr:5` claim is a hold, never authorship
        agent.sessions[a].created, agent.sessions[other].created = "2026-12-10T09:00:00Z", "2026-12-10T09:00:01Z"

        async def merge(**kw):
            return await agent.rpc_pr_merge("shiftlead#5", **{"head": HEAD, "why": "docs", "for_": "person",
                                                              "caller": d, **kw})  # fmt: skip

        agent._repos = _reading(root, [_row(5)])
        with pytest.raises(RpcError, match="not the director"):
            await merge(caller=other)
        # no agent-cadence pin in the repo's checkout
        monkeypatch.setattr(cadence, "pinned", lambda root: False)
        with pytest.raises(RpcError, match="no agent-cadence pin: shiftlead"):
            await merge()
        monkeypatch.setattr(cadence, "pinned", lambda root: True)
        # the director's own PR: its record wrote the branch
        agent.sessions[a].git, agent.sessions[d].git = {"branch": "elsewhere"}, {"branch": "docs-notes"}
        with pytest.raises(RpcError, match="the director's own PR"):
            await merge()
        agent.sessions[a].git, agent.sessions[d].git = {"branch": "docs-notes"}, None
        live["pr"] = _live(head=MOVED)
        with pytest.raises(RpcError, match=f"head moved: {MOVED}"):
            await merge()
        live["pr"] = _live(fork=True)
        with pytest.raises(RpcError, match="a fork's PR"):
            await merge()
        live["pr"] = _live(author="mallory")  # another login's, then one while the home's login is unread (TD-3150)
        with pytest.raises(RpcError, match="another login's PR .*: author mallory is not the home's"):
            await merge()
        was = dict(agent._logins)
        agent._logins.clear()
        with pytest.raises(RpcError, match="the home's login is unread: try again"):
            await merge()
        agent._logins.update(was)
        for path in ("src/x.py", "docs/design/4.4.md", "docs/briefs/grinder.md", "docs/decisions/x.md"):
            live["pr"] = _live(files=(path,))
            with pytest.raises(RpcError, match=f"outside merge paths: {path}"):
                await merge()
        live["pr"] = _live(files=("docs/notes/held/x.md",))
        with pytest.raises(RpcError, match="not ready: no reader's pass"):
            await merge()
        live["pr"] = _live(comments=("cadence-review: BLOCK",))
        with pytest.raises(RpcError, match="not ready: review BLOCK"):
            await merge()
        live["pr"] = _live()
        # a lane holding the PR
        agent.sessions[other].progress.append(ProgressEntry(ref="pr:5", status="claimed", at=now_iso()))
        with pytest.raises(RpcError, match="held by w"):
            await merge()
        agent.sessions[other].progress.clear()
        # not waiting on the person's merge: an unattended author, and no filing order
        agent.sessions[a].unattended = True
        with pytest.raises(RpcError, match="not waiting on your merge"):
            await merge()
        # a filing PR nobody holds waits on the person; one a lane holds is refused, the author's own hold never
        agent._repos = _reading(root, [_row(5)], pr_orders={"filing": [5], "held": {"5": ["w"]}})
        with pytest.raises(RpcError, match="held by w"):
            await merge()
        agent._repos = _reading(root, [_row(5)], pr_orders={"filing": [5], "held": {"5": ["author"]}})
        with pytest.raises(RpcError, match="not waiting on your merge"):
            await merge()  # its author's own hold refuses nothing, but a held filing PR is the lane's, not yours
        agent.sessions[a].unattended = False
        # not on GitHub; no checkout here
        agent._repos = _reading(root, [_row(5)], remote="git@gitlab.com:o/shiftlead.git")
        with pytest.raises(RpcError, match="not a GitHub repo"):
            await merge()
        gone = {**_reading(root, [_row(5)])[str(root)], "root": str(tmp_path / "gone")}
        agent._repos = {str(tmp_path / "gone"): gone}
        with pytest.raises(RpcError, match="no checkout on this host"):
            await merge()
        agent._repos = _reading(root, [_row(5)])
        # the gate's own FAIL
        monkeypatch.setattr(cadence, "check", lambda *a, **kw: {"verdict": "fail", "failed": ["ci"]})
        with pytest.raises(RpcError, match="gate: FAIL ci"):
            await merge()
        # merge taken out of the delegation; work off
        _delegate(merge=False)
        with pytest.raises(RpcError, match="merge not delegated"):
            await merge()
        settings_mod.save({"director": {"work": "off", "delegate": ["merge"]}})
        with pytest.raises(RpcError, match="director.work is off"):
            await merge()
        await person.call("kill", id=d)


async def test_another_repos_records_never_decide_a_prs_author_or_holder(agent, tmp_path, monkeypatch):
    """Review of #5804 round 2, finding 1: a PR number repeats across repos, so the author and holders of
    shiftlead#5 are looked for among shiftlead's records alone, never another registered repo's #5."""
    await park_ticks(agent)
    root = _repo(tmp_path)
    other = tmp_path / "other"
    (other / "docs").mkdir(parents=True)
    (other / "docs" / "cadence.toml").write_text(CADENCE)
    (other / ".shiftlead.yml").write_text("held: []\n")
    _delegate()
    _Forge(monkeypatch, tmp_path)
    monkeypatch.setattr(director_merge, "read_pr", lambda repo, n, timeout=30.0: _live())
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        a = await _author(agent, person, tmp_path, interactive=False)  # shiftlead#5: an unattended builder's
        b = await _author(agent, person, tmp_path, name="b-person", repo=other)  # other#5: the person's, newer
        agent.sessions[b].created = "9999-01-01T00:00:00+00:00"
        two = {**_reading(root, [_row(5)]), str(other): {**_reading(root, [_row(5)])[str(root)], "name": "other",
                                                        "root": str(other)}}  # fmt: skip
        agent._repos = two
        await agent._ready_pass()
        mine = agent._repos[str(root)]["prs"]["open"][0]
        assert mine["ready"] and not mine["waits_merge"], "the other repo's interactive record is not its author"
        assert agent._repos[str(other)]["prs"]["open"][0]["waits_merge"], "its own #5 waits on the person"
        assert "shiftlead#5" not in agent.ready_in_paths()
        with pytest.raises(RpcError, match="not waiting on your merge"):
            await agent.rpc_pr_merge("shiftlead#5", head=HEAD, why="docs", for_="person", caller=d)
        # the other way: shiftlead#5 the person's, a newer unattended record and a live holder of other#5
        agent.sessions[a].unattended = False
        agent.sessions[b].unattended = True
        agent.sessions[b].progress.append(ProgressEntry(ref="pr:5", status="claimed", at=now_iso()))
        await agent._ready_pass()
        assert agent._repos[str(root)]["prs"]["open"][0]["waits_merge"]
        assert "shiftlead#5" in agent.ready_in_paths()
        got = await agent.rpc_pr_merge("shiftlead#5", head=HEAD, why="docs", for_="person", caller=d)
        assert got["merged"], "neither other#5's newer record nor its holder refuses shiftlead#5"
        await person.call("kill", id=d)


async def test_no_pr_reads_ready_while_the_repos_bound_is_absent_or_an_error(agent, tmp_path):
    """Review of #5804 round 2, finding 2: with no merge_bound yet, or one that is an error, the repo's held: globs
    are unknown, so no PR of it reads ready."""
    await park_ticks(agent)
    root = _repo(tmp_path)
    _delegate()
    async with LocalClient() as person:
        await _author(agent, person, tmp_path)
        reading = _reading(root, [_row(5, files=("docs/notes/held/x.md",)), _row(6)])
        for bound in (None, {"error": ".shiftlead.yml: held: could not be read"}):
            r = {k: v for k, v in reading[str(root)].items() if k != "merge_bound"}
            agent._repos = {str(root): {**r, **({"merge_bound": bound} if bound else {})}}
            await agent._ready_pass()
            assert [p["ready"] for p in agent._repos[str(root)]["prs"]["open"]] == [False, False], bound
        agent._repos = reading
        await agent._ready_pass()
        assert [p["ready"] for p in agent._repos[str(root)]["prs"]["open"]] == [False, True], "held: no pass; ready"


# -- how the person sees the acts ---------------------------------------------------------------------------------


def _act(i: str, review: str | None = None, at: str | None = None) -> dict:
    e = {"id": i, "kind": "note", "shows": "act", "from": "director", "to": [PERSON], "at": at or now_iso(),
         "about": "shiftlead#5", "abouts": ["shiftlead#5"],
         "text": "merged for you: a typo\n\n[shiftlead#5](https://github.com/o/shiftlead/pull/5) notes"}  # fmt: skip
    return {**e, **({"review": review} if review else {})}


def test_each_review_value_draws_the_act_record_as_designed():
    rows = {r: next(line for line in section("4.5a").splitlines() if line.startswith(r)) for r in (
        "| Queue card: the director's act record | **Seen**", "| Inbox row: the director's digest | **Dismiss all**"
    )}  # fmt: skip
    assert all("TD-1936" in r for r in rows.values())
    for review in ("none", "digest"):
        out = inbox_sections([_act("m-1", review)])
        assert not out["needs"] and ui_queue.want_of(_act("m-1", review), "fyi") == "read", review
    each = inbox_sections([_act("m-1", "each")])
    assert [e["id"] for e in each["needs"]] == ["m-1"] and ui_queue.want_of(_act("m-1", "each"), "needs") == "do"
    digest = {"id": "m-d", "kind": "note", "shows": "digest", "from": "director", "to": [PERSON], "at": now_iso(),
              "text": "The director acted for you 2 times", "acts": ["m-1", "m-2"]}  # fmt: skip
    out = inbox_sections([digest, _act("m-1", "digest"), _act("m-2", "digest")])
    d = next(e for e in out["needs"] if e["id"] == "m-d")
    assert d["dismiss_all"] == ["m-d", "m-1", "m-2"]
    assert [a["href"] for a in d["digest_acts"]] == ["https://github.com/o/shiftlead/pull/5"] * 2


async def test_review_is_read_at_the_draw_so_a_change_applies_to_open_records(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        _delegate(review="none")
        agent._act_record(agent.sessions[d], "shiftlead#5", "a typo", "notes")
        got = await person.call("inbox")
        assert next(e for e in got["entries"] if e.get("shows") == "act")["review"] == "none"
        _delegate(review="each")
        got = await person.call("inbox")
        assert next(e for e in got["entries"] if e.get("shows") == "act")["review"] == "each"
        await person.call("kill", id=d)


async def test_the_digest_is_written_once_a_day_and_dismiss_all_closes_it_with_its_acts(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        _delegate(review="digest", at="00:00")
        # TD-3301: local noon today, so `now + 5 minutes` stays on `now`'s day whatever the wall clock reads (a run
        # started at 23:58 wrote a second digest at 00:03); the seat's `last_digest` is the wall clock's, today's or
        # just past midnight, after today's 00:00 either way.
        now = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0).astimezone(UTC)
        await agent._director_digest(now)
        assert not [e for e in agent.person_inbox if e.shows == "digest"], "no act: no digest"
        a1 = agent._act_record(rec, "shiftlead#5", "a typo", "notes")
        a2 = agent._act_record(rec, "shiftlead#6", "a link", "notes")
        await agent._director_digest(now)
        (digest,) = [e for e in agent.person_inbox if e.shows == "digest"]
        assert (digest.kind, digest.about, digest.acts) == ("note", None, [a1, a2])
        assert digest.text.startswith("The director acted for you 2 times")
        agent._act_record(rec, "shiftlead#7", "a third", "notes")
        await agent._director_digest(now + timedelta(minutes=5))
        assert len([e for e in agent.person_inbox if e.shows == "digest"]) == 1, "once a day"
        got = await person.call("inbox_dismiss", msg=[digest.id, a1, a2])
        assert set(got["dismissed"]) == {digest.id, a1, a2}
        assert not [e for e in agent.person_inbox if e.id in (digest.id, a1, a2)]
        await person.call("kill", id=d)


async def test_the_act_record_closes_after_seven_days(agent, tmp_path):
    """Review of #5804, finding 3: `_director_notes` closes an act record seven days after it was written, and
    leaves a younger one open."""
    from sessionorc import director_work

    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        rec = agent.sessions[d]
        old = agent._act_record(rec, "shiftlead#5", "a typo", "notes")
        young = agent._act_record(rec, "shiftlead#6", "a link", "notes")
        now = datetime.now(UTC)
        by = {e.id: e for e in agent.person_inbox}
        by[old].at = (now - timedelta(days=director_work.ACT_DAYS, minutes=1)).isoformat()
        by[young].at = (now - timedelta(days=director_work.ACT_DAYS - 1)).isoformat()
        await agent._director_notes(now)
        left = {e.id: e for e in agent.person_inbox if not e.closed_reason}
        assert old not in left, "seven days old: closed"
        assert young in left, "six days old: open"
        await person.call("kill", id=d)


@pytest.mark.parametrize(("said", "read"), [("PullRequest.diff too_large", True), ("HTTP 502: Bad Gateway", False)])
def test_read_pr_reads_a_pull_request_whose_diff_the_forge_refuses_as_too_large(monkeypatch, said, read):
    """TD-3531: read without its diff, which says so; any other failure of that read is still the whole read's."""

    def gh(args, _cwd, _timeout):
        if args[:2] == ["pr", "diff"]:
            return said, ""
        return None, json.dumps({"state": "OPEN", "headRefOid": HEAD}) if args[:2] == ["pr", "view"] else ""

    monkeypatch.setattr(director_merge, "_gh", gh)
    monkeypatch.setattr(director_merge, "pr_files", lambda n, *a, **kw: ["a", "b"])
    got = director_merge.read_pr("o/r", 9)
    if read:
        assert (got["files"], got["diff"], got["diff_refused"], got["truncated"]) == (["a", "b"], None, said, False)
    else:
        assert got == said


def test_a_list_of_another_repos_files_cut_at_the_cap_is_never_taken_as_whole(monkeypatch):
    out = "".join(f"\nf{i}\n" for i in range(3000))
    monkeypatch.setattr(director_merge, "_gh", lambda *a, **kw: ("", out))
    assert director_merge.pr_files(9, "o/r") == held.FILES_CUT
    monkeypatch.setattr(director_merge, "_gh", lambda args, *a, **kw: ("", "{}" if args[1] == "view" else out))
    assert director_merge.read_pr("o/r", 9) == held.FILES_CUT, "the merge's read refuses it too"


def test_ao_pr_parses_show_and_merge():
    from shiftlead.cli import build_parser

    a = build_parser().parse_args(["pr", "merge", "shiftlead#5", "--head", HEAD, "--for", "person", "--why", "docs"])
    assert (a.action, a.n, a.head, a.for_, a.why) == ("merge", "shiftlead#5", HEAD, "person", "docs")
    assert build_parser().parse_args(["pr", "show", "shiftlead#5"]).action == "show"


def test_the_merge_trees_are_the_homes_own(tmp_path, monkeypatch):
    from sessionorc import paths

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    assert paths.merges_dir() == tmp_path / "home" / "merges", "never the person's checkout (§4.9b)"


async def test_a_record_with_no_repo_counts_by_its_directory(agent, tmp_path, monkeypatch):
    """TD-3130: a session started in a main checkout, or with `-d` on a directory, has `repo: null`; the director's
    merge reads it as the repo its `dir` is in, as the mail stamp does, so its PR waits on the person's merge, and a
    live one of the same shape holding the PR as `pr:<n>` refuses the merge as *held by*."""
    await park_ticks(agent)
    root = _repo(tmp_path)
    nested = root / "vendor" / "inner"  # a checkout registered inside it keeps its own records
    (nested / "docs").mkdir(parents=True)
    _delegate()
    _Forge(monkeypatch, tmp_path)
    monkeypatch.setattr(director_merge, "read_pr", lambda repo, n, timeout=30.0: _live())
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        a = await _author(agent, person, tmp_path)
        agent.sessions[a].repo, agent.sessions[a].dir = None, str(root)  # the person's own, in the main checkout
        agent._repos = {**_reading(root, [_row(5)]), str(nested): {"name": "inner", "root": str(nested)}}
        await agent._ready_pass()
        row = agent._repos[str(root)]["prs"]["open"][0]
        assert row["ready"] and row["waits_merge"], "its interactive author is found by its directory"
        assert "shiftlead#5" in agent.ready_in_paths()
        # a live record of the same shape, in a subdirectory, holding the PR as a work order
        (root / "sub").mkdir()
        h = (await person.call("create", **SHELL, name="h", dir=str(root / "sub")))["id"]
        assert agent.sessions[h].repo is None
        agent.sessions[h].unattended = True
        agent.sessions[h].progress.append(ProgressEntry(ref="pr:5", status="claimed", at=now_iso()))
        agent.sessions[a].created, agent.sessions[h].created = "2026-12-10T09:00:00Z", "2026-12-10T09:00:01Z"
        with pytest.raises(RpcError, match="held by h"):
            await agent.rpc_pr_merge("shiftlead#5", head=HEAD, why="docs", for_="person", caller=d)
        # in the nested checkout instead: another repo's record, holding nothing of shiftlead's
        agent.sessions[h].dir = str(nested)
        assert h not in {s.id for s in agent._merge_records(root)}
        assert h in {s.id for s in agent._merge_records(nested)}
        # the author's directory outside the checkout: no author, so the PR waits on nobody's merge
        agent.sessions[a].dir = str(tmp_path / "author")
        await agent._ready_pass()
        assert not agent._repos[str(root)]["prs"]["open"][0]["waits_merge"]
        await person.call("kill", id=d)


async def test_a_shell_beside_a_session_is_neither_author_nor_holder(agent, tmp_path, monkeypatch):
    """TD-3130 protected read, finding 1: a shell opened by *Open shell here* in a worker's or an author's worktree has
    no `repo` and carries that worktree's branch; the branch is the agent's (§4.3 *A record with no agent*), so the
    shell is neither the PR's author nor its holder."""
    await park_ticks(agent)
    root = _repo(tmp_path)
    tree = root / ".claude" / "worktrees" / "w"
    tree.mkdir(parents=True)
    _delegate()
    forge = _Forge(monkeypatch, tmp_path)
    monkeypatch.setattr(director_merge, "read_pr", lambda repo, n, timeout=30.0: _live())
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        w = await _author(agent, person, tmp_path, interactive=False, name="worker")
        sh = (await person.call("create", **SHELL, name="sh", dir=str(tree)))["id"]
        shell = agent.sessions[sh]
        shell.adapter, shell.unattended, shell.git = "shell", False, {"branch": "docs-notes"}
        assert shell.repo is None
        agent.sessions[w].created, shell.created = "2026-12-10T09:00:00Z", "2026-12-10T09:00:01Z"
        agent._repos = _reading(root, [_row(5)])
        assert sh not in {s.id for s in agent._merge_records(root)}, "a record with no agent is left out"
        # beside an unattended worker, ended or live: the worker's PR, which the director does not merge
        for state in ("exited", "idle"):
            agent.sessions[w].state = state
            await agent._ready_pass()
            assert not agent._repos[str(root)]["prs"]["open"][0]["waits_merge"], state
            with pytest.raises(RpcError, match=re.escape(director_merge.NOT_WAITING)):
                await agent.rpc_pr_merge("shiftlead#5", head=HEAD, why="docs", for_="person", caller=d)
        # beside a live interactive author: the author's PR, merged, the shell named as no holder
        agent.sessions[w].unattended = False
        await agent._ready_pass()
        assert agent._repos[str(root)]["prs"]["open"][0]["waits_merge"]
        got = await agent.rpc_pr_merge("shiftlead#5", head=HEAD, why="docs", for_="person", caller=d)
        assert got["merged"] and [m[0] for m in forge.merged] == [5]
        await person.call("kill", id=d)


async def test_the_merge_records_leave_out_each_record_that_is_not_the_repos(agent, tmp_path, monkeypatch):
    """TD-3338: each record here differs from a counted one in one thing, so a filter lost from `_merge_records` counts
    another host's, another checkout's or a superseded record, or a shell, as a PR's author or holder."""
    await park_ticks(agent)
    root = _repo(tmp_path)
    other, broken = tmp_path / "other", root / "vendor" / "broken"
    other.mkdir()
    broken.mkdir(parents=True)
    agent._repos = {str(r): {"name": r.name, "root": str(r)} for r in (root, other, broken)}

    def put(name, **kw):
        fields = {"dir": str(root), "adapter": "agentshell", "host": agent.host, **kw}
        held = agent.sessions if fields["host"] == agent.host else agent.remote.setdefault(fields["host"], {})
        held[name] = Session(id=name, name=name, kind="interactive", created=now_iso(), **fields)

    put("unresolved", dir=str(broken))  # first, so the read has to go on past it
    put("by-dir")
    put("by-repo", repo=str(root))
    put("other-host", host="elsewhere")
    put("superseded", superseded_by="by-dir")
    put("other-repo", repo=str(other))
    put("shell-by-repo", repo=str(root), adapter="shell")
    put("shell-by-dir", adapter="shell")

    resolve, failed = Path.resolve, []

    def failing(self, *a, **kw):
        if self == broken:
            failed.append(self)
            raise OSError("the checkout cannot be resolved")
        return resolve(self, *a, **kw)

    monkeypatch.setattr(Path, "resolve", failing)
    got = [s.id for s in agent._merge_records(root)]
    assert failed, "the record in the checkout that cannot be resolved was matched to it"
    assert sorted(got) == ["by-dir", "by-repo"]


@pytest.mark.unit
def test_a_record_with_no_repo_on_the_branch_alone_is_the_prs_author_last():
    """TD-3130 protected read, finding 2: a session in a main checkout carries whatever branch the checkout has out,
    so checking out an ended worker's PR branch there does not make a newer interactive session the PR's author."""

    def rec(name, at, repo, interactive, *progress, branch="docs-notes"):
        return Session(id=name, name=name, kind="interactive", dir="/x", repo=repo, adapter="agentshell", created=at,
                       unattended=not interactive, state="idle", git={"branch": branch},
                       progress=list(progress))  # fmt: skip

    worker = rec("worker", "2026-12-10T09:00:00Z", "/x", False)
    person = rec("person", "2026-12-10T10:00:00Z", None, True)
    assert director_merge.authors(5, "docs-notes", [person, worker])[0] is worker
    assert not director_merge.waits_merge(5, "docs-notes", [person, worker], None)
    # alone, or naming the PR in its progress, it is the author as before
    assert director_merge.authors(5, "docs-notes", [person])[0] is person
    named = rec("person", "2026-12-10T10:00:00Z", None, True, ProgressEntry(ref="TD-7", pr=5))
    assert director_merge.authors(5, "docs-notes", [worker, named])[0] is named
    # a record with no repo that names the PR by its work order is not demoted for holding the branch too (TD-3339 a)
    taker = rec("taker", "2026-12-10T08:00:00Z", "/x", False, ProgressEntry(ref="pr:5"), branch="main")
    holder = rec("holder", "2026-12-10T10:00:00Z", None, True, ProgressEntry(ref="pr:5"))
    assert director_merge.authors(5, "docs-notes", [taker, holder])[0] is holder
    # only a record of the repo that wrote the PR demotes one with no repo on the branch alone (TD-3339 b)
    stranger = rec("stranger", "2026-12-10T11:00:00Z", "/x", False, branch="main")
    alone = rec("alone", "2026-12-10T09:00:00Z", None, True)
    order = rec("order", "2026-12-10T10:00:00Z", None, False, ProgressEntry(ref="pr:5"), branch="main")
    assert director_merge.authors(5, "docs-notes", [stranger, order, alone])[0] is alone
