"""A claim is compared by its repo and its reference together (design §4.8 *A claim is a lease*, TD-4130): every repo
numbers its own entries."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sessionorc import ledger, mail
from sessionorc.client import AgentError, LocalClient

pytestmark = pytest.mark.integration


def _repo(tmp_path: Path, name: str, tree: str) -> str:
    """A git checkout named `name`, one for each session (one agent per directory)."""
    d = tmp_path / tree / name
    d.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    return str(d)


async def _claim(sid: str, ref: str) -> dict:
    async with LocalClient(caller=sid) as me:
        return await me.call("progress", id=sid, ref=ref)


async def test_two_repos_entries_of_one_number_are_two_leases(agent, tmp_path):
    from conftest import park_ticks

    await park_ticks(agent)
    async with LocalClient() as person:
        ids = []
        for n, (name, tree) in enumerate((("one", "a"), ("two", "a"), ("one", "b"), ("two", "b"))):
            d = _repo(tmp_path, name, tree)  # as a worktree's record and a stage's launch name their `repo`
            made = await person.call("create", name=f"w{n}", dir=d, repo=d, adapter="shell", argv=["bash", "--norc"])
            ids.append(made["id"])
    one, two, one_again, two_again = ids
    assert (await _claim(one, "TD-353"))["progress"]
    assert (await _claim(two, "TD-353"))["progress"], "the other repo's TD-353 is another entry"
    with pytest.raises(AgentError, match=f"TD-353 is claimed by {one} since"):
        await _claim(one_again, "TD-353")
    with pytest.raises(AgentError, match=f"claimed by {two}"):
        await _claim(two_again, "TD-353")
    with pytest.raises(AgentError, match=f"claimed by {one}"):
        await _claim(two_again, "one#td-353")  # a reference that names a repo counts as that repo's

    assert agent._lease_holders("TD-353", "two") == [two]
    assert agent._lease_holders("one#TD-353", "two") == [one]

    agent._first_shape_off = True
    agent._stage_teams = {}
    for name, holder in (("one", one), ("two", two), ("three", None)):
        reading = {"ledger": {"entries": [{"id": "TD-353"}]}}
        agent._switched_repos = lambda name=name: {name}
        agent._taken[name] = {}
        agent._mark_taken(str(tmp_path / name), reading)
        got = reading["ledger"]["entries"][0].get("taken")
        assert (got or {}).get("session") == holder, name


def _view(sid: str, repo: str, ref: str) -> dict:
    at = datetime.now(UTC).isoformat()
    return {"id": sid, "state": "idle", "repo": repo, "progress": [{"ref": ref, "status": "claimed", "at": at}]}


@pytest.mark.unit
def test_a_pages_reading_of_who_holds_it_goes_by_the_same_pair():
    records = [_view("a", "/x/one", "TD-353"), _view("b", "/x/two", "TD-353"), _view("c", "/x/two", "one#TD-009")]
    held = lambda ref, repo="": [r["id"] for r in mail.lease_holders(ref, records, datetime.now(UTC), repo)]  # noqa: E731
    assert held("TD-353", "one") == ["a"] and held("TD-353", "two") == ["b"]
    assert held("two#TD-353", "one") == ["b"] and held("TD-009", "one") == ["c"] and held("TD-009", "two") == []
    assert held("TD-353") == ["a", "b"], "a ref of no known repo is every repo's"


@pytest.mark.unit
def test_a_refused_start_is_marked_on_the_entry_and_said_on_its_card():
    led = {"entries": [{"id": "TD-1"}, {"id": "TD-2", "start_refused": "old"}]}
    got = ledger.mark_taken(led, {}, {"TD-1": "TD-1 is claimed by ao-x since now (a lease, design §4.8): pick"})
    assert [e.get("start_refused", "")[:30] for e in got["entries"]] == ["TD-1 is claimed by ao-x since ", ""]


@pytest.mark.unit
def test_a_records_repo_is_its_registered_checkouts_else_its_repos_name_else_none(tmp_path):
    (tmp_path / "one" / "src").mkdir(parents=True)
    names = {"uno": str(tmp_path / "one")}
    assert mail.claim_repo({"dir": str(tmp_path / "one" / "src")}, names) == "uno", "a main checkout's session"
    assert mail.claim_repo({"repo": "/node/two", "dir": "/node/two/.claude/worktrees/w"}, names) == "two"
    assert mail.claim_repo({"dir": "/somewhere/plain"}, names) == ""
    assert mail.same_claim(mail.claim_key("TD-001", "one"), "TD-001", ""), "a record in no repo meets every repo"


async def test_the_home_keeps_a_passs_refused_starts_and_marks_the_entry(agent, tmp_path, monkeypatch):
    """The pass's `start_refused` reaches the entry's mark: the stage pass's result is kept beside the tick's own
    start refusal, never in its place."""
    from types import SimpleNamespace

    from conftest import park_ticks

    from sessionorc import agent_stage

    await park_ticks(agent)
    agent._first_shape_off = True
    agent._stage_teams = {}
    root = str(tmp_path / "one")
    agent._repos[root] = {"ledger": {"entries": [{"id": "TD-353"}]}}
    got = SimpleNamespace(start_refused={"TD-353": "TD-353 is claimed by ao-x"})
    monkeypatch.setattr(agent_stage, "_stage_thread", lambda *a: got)
    await agent._stage_repo(None, root, {})
    assert agent._repos[root]["ledger"]["entries"][0]["start_refused"] == "TD-353 is claimed by ao-x"
    assert callable(agent._start_refused)


async def test_a_main_checkouts_session_is_read_by_the_pages_as_the_home_reads_it(agent, tmp_path):
    """A record with a `dir` and no `repo` is its registered checkout's on a board row and in an orphaned question's
    standing too, never every repo's."""
    from conftest import park_ticks

    from shiftlead.ui import inbox

    await park_ticks(agent)
    one, two = _repo(tmp_path, "one", "a"), _repo(tmp_path, "two", "a")
    agent._repos[one] = {"name": "uno"}  # a registry name that is not the directory's
    agent._repos[two] = {}
    async with LocalClient() as person:
        sid = (await person.call("create", name="w", dir=one, adapter="shell", argv=["bash", "--norc"]))["id"]
        await _claim(sid, "TD-353")
        records = await person.call("list")
    now = datetime.now(UTC)
    assert agent._lease_holders("TD-353", "two") == [] and agent._lease_holders("TD-353", "uno") == [sid]
    assert mail.lease_holders("TD-353", records, now, "two") == []
    row = {"refs": ["TD-353"], "repo": "Project · uno", "root": one}
    assert inbox._board_holder({**row, "repo_name": "uno"}, records, now) == ("w", "TD-353")
    assert inbox._board_holder({**row, "repo_name": "two"}, records, now) == ("", "")
    asked = {"about": "TD-353", "orphaned": {"how": "closed", "repo": two}}
    assert mail.orphan_standing(asked, records, now)["holders"] == []


async def test_the_person_inbox_names_an_orphaned_askers_repo_as_its_claims_are(agent, tmp_path):
    """Where the orphan stamp's path alone would name another repo than the home does, the read carries the home's."""
    from conftest import park_ticks

    from sessionorc.models import MailEntry

    await park_ticks(agent)
    one = _repo(tmp_path, "one", "a")
    agent._repos[one] = {"name": "uno"}
    now = datetime.now(UTC).isoformat()
    agent.person_inbox.append(
        MailEntry(
            id="m-1",
            from_="ao-gone",
            to=["person"],
            kind="ask",
            text="x?",
            at=now,
            orphaned={"how": "closed", "repo": one},
        )
    )
    async with LocalClient() as person:
        got = await person.call("inbox", id="person")
    assert got["entries"][0]["orphaned"]["claim_repo"] == "uno"


async def test_a_holders_pull_request_claimed_by_a_repos_name_is_left_unmerged_by_its_readers(
    agent, tmp_path, monkeypatch
):
    """`_tell_holders` reads a holder's pull requests by the same pair it finds the holder by."""
    from types import SimpleNamespace

    from conftest import park_ticks

    from sessionorc.models import ProgressEntry

    await park_ticks(agent)
    now = datetime.now(UTC).isoformat()
    claim = ProgressEntry(ref="one#TD-353", status="claimed", at=now, source="declared", pr=7)
    holder = SimpleNamespace(unattended=True, progress=[claim], state="idle", repo="/x/one", dir="/x/one")
    reader = SimpleNamespace(state="idle", repo="/x/one", prs_waiting=lambda home: {"asks": [{"pr": 7}]})
    monkeypatch.setattr(agent, "_graph", lambda: {"h": holder, "r": reader})
    monkeypatch.setattr(agent, "_lease_holders", lambda ref, repo="": ["h"])

    async def sent(*a: object, **kw: object) -> None:
        return None

    monkeypatch.setattr(agent, "_msg", sent)
    _told, readers, _untold = await agent._tell_holders("TD-353", "is closed", "one")
    assert readers == ["r"]
