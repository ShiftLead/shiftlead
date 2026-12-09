"""TD-3025, design §4.4 *An ended unattended record goes by how it ended*: on a home cut over to flows the forget pass
takes an unattended ended record at its close where it ended cleanly, and `unattended_keep` after its end where it did
not, once nothing names or holds it; a home not cut over forgets as before."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import park_ticks

from sessionorc import containers, gitinfo, work
from sessionorc import settings as settings_mod
from sessionorc.agent_common import CLOSED_KEEP, RpcError
from sessionorc.client import LocalClient
from sessionorc.models import MailEntry, Session

NOW = datetime.now(UTC)
KEEP = timedelta(minutes=settings_mod.UNATTENDED_KEEP_DEFAULT)
CLEAN_CLOSE = {"by": "tick", "why": "its part is over"}


def iso(at: datetime) -> str:
    return at.isoformat(timespec="seconds").replace("+00:00", "Z")


def ended_at(s: Session, at: datetime, *, ended: dict[str, Any] | None = None, closer: dict | None = None) -> None:
    """Mark `s` as ended at `at`: `ended` where it exited, `closer` (and closed) where it was closed."""
    if ended is not None:
        s.ended = {**ended, "at": iso(at)}
        s.state = "exited"
    if closer is not None:
        s.closer = {**closer, "at": iso(at)}
        s.closed_at = iso(at)
        s.state = "closed"


def record(agent, name: str, *, at: datetime = NOW, ended=None, closer=CLEAN_CLOSE, **over: Any) -> Session:
    """An unattended record on this host with no pane and no directory, ended at `at`."""
    s = Session(id=f"ao-{name}", name=name, kind="agent", adapter="shell", dir="", host=agent.host)
    s.unattended, s.supervised = True, True
    ended_at(s, at, ended=ended, closer=closer if ended is None else None)
    for k, v in over.items():
        setattr(s, k, v)
    agent.sessions[s.id] = s
    agent.store.save(s)
    return s


def cut_over(agent, teams: dict[str, Any] | None = None, **doc: Any) -> None:
    settings_mod.save({"cut_over": "2026-12-01", "teams": teams or {}, **doc})
    agent._first_shape_off = True
    agent._stage_teams = {t: e["repo"] for t, e in (teams or {}).items()}


def read_team(agent, team: str, *, began: datetime, holders=(), closing=()) -> None:
    agent.__dict__.setdefault("_stage_holds", {})[team] = (began, frozenset(holders), frozenset(closing))


async def forget(agent, now: datetime = NOW) -> None:
    await agent._forget_ended(now)


@pytest.fixture
async def home(agent):
    await park_ticks(agent)
    return agent


# -- a clean end and its keep -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ended", "closer", "clean"),
    [
        (None, CLEAN_CLOSE, True),
        (None, {"by": "tick", "why": "seat"}, True),
        (None, {"by": "tick", "why": "wind_down"}, True),
        ({"how": "pane", "code": 0}, None, True),
        ({"how": "tool", "reason": "prompt_input_exit"}, None, True),
        ({"how": "tool", "reason": "logout"}, CLEAN_CLOSE, True),
        ({"how": "tool", "reason": "other"}, None, False),
        ({"how": "pane", "code": 1}, None, False),
        ({"how": "pane", "code": None}, None, False),
        ({"how": "kill", "by": "person"}, None, False),
        ({"how": "gone"}, None, False),
        ({"how": "signal", "signal": 9}, None, False),
        (None, {"by": "tick", "why": "its stage record no longer names it"}, False),
        (None, {"by": "person", "why": None}, False),
        (None, {"by": "tick", "why": "stop time"}, False),
        ({"how": "pane", "code": 0}, {"by": "tick", "why": "no open record names it"}, False),
    ],
)
def test_a_clean_end_is_one_whose_part_is_over_and_every_other_is_abnormal(ended, closer, clean) -> None:
    s = Session(id="a", name="a", kind="agent", adapter="shell", dir="")
    ended_at(s, NOW, ended=ended)
    if closer is not None:
        s.closer, s.closed_at, s.state = {**closer, "at": iso(NOW)}, iso(NOW), "closed"
    assert work.clean_end(s) is clean
    assert work.keep_of(s, {}) == (timedelta(0) if clean else KEEP)
    assert work.keep_of(s, {"unattended_keep": 90}) == (timedelta(0) if clean else timedelta(minutes=90))


def test_a_record_holding_mail_its_next_run_reads_keeps_a_day() -> None:
    s = Session(id="a", name="a", kind="agent", adapter="shell", dir="")
    ended_at(s, NOW, closer=CLEAN_CLOSE)
    s.inbox = [MailEntry(id="m-1", from_="system", to=["a"], at=iso(NOW), kind="note", text="x")]
    assert work.keep_of(s, {}) == timedelta(0), "an unread system entry holds nothing"
    s.inbox.append(MailEntry(id="m-2", from_="person", to=["a"], at=iso(NOW), kind="note", text="x"))
    assert work.keep_of(s, {}) == CLOSED_KEEP
    s.inbox[1].read_at = iso(NOW)
    s.outbox = [MailEntry(id="m-3", from_="a", to=["b"], at=iso(NOW), kind="ask", text="?")]
    assert work.keep_of(s, {}) == CLOSED_KEEP, "an open ask it sent"


async def test_a_clean_close_and_a_clean_exit_go_at_once(home) -> None:
    cut_over(home)
    a = record(home, "a")
    b = record(home, "b", ended={"how": "pane", "code": 0})
    await forget(home)
    assert a.id not in home.sessions and b.id not in home.sessions
    assert home.store.load(a.id) is None and home.store.load(b.id) is None


@pytest.mark.parametrize(
    ("ended", "closer"),
    [
        ({"how": "kill", "by": "person"}, None),
        ({"how": "gone"}, None),
        ({"how": "pane", "code": 2}, None),
        (None, {"by": "tick", "why": "its stage record no longer names it"}),
    ],
)
async def test_an_abnormal_end_goes_at_its_keep_and_not_before(home, ended, closer) -> None:
    cut_over(home)
    s = record(home, "a", at=NOW - KEEP + timedelta(minutes=1), ended=ended, closer=closer)
    await forget(home)
    assert s.id in home.sessions and home._forget_seen[s.id]["held"] is None
    await forget(home, NOW + timedelta(minutes=2))
    assert s.id not in home.sessions


async def test_a_record_with_unread_mail_from_the_person_keeps_a_day(home) -> None:
    cut_over(home)
    s = record(home, "a", at=NOW - timedelta(hours=2))
    s.inbox = [MailEntry(id="m-2", from_="person", to=[s.id], at=iso(NOW), kind="note", text="x")]
    await forget(home)
    assert s.id in home.sessions
    assert home._forget_seen[s.id]["forget_at"] == iso(NOW - timedelta(hours=2) + CLOSED_KEEP)


async def test_a_home_not_cut_over_forgets_nothing_new(home) -> None:
    s = record(home, "a", at=NOW - timedelta(hours=2), ended={"how": "gone"})
    await forget(home)
    assert s.id in home.sessions and home._forget_seen == {}


async def test_the_persons_own_record_and_one_taken_over_are_never_taken(home) -> None:
    cut_over(home)
    mine = record(home, "a", by_person=True)
    taken = record(home, "b", unattended=False)
    suspended = record(home, "c", suspended={"at": "x", "by": "person", "why": "alarm"})
    await forget(home, NOW + timedelta(days=2))
    assert {mine.id, taken.id, suspended.id} <= set(home.sessions)


# -- the stage passes' reading ----------------------------------------------------------------------------------------


async def test_a_holder_an_open_record_names_waits_and_goes_once_no_reading_names_it(home) -> None:
    cut_over(home, {"t": {"repo": "r"}})
    s = record(home, "build-td-7", at=NOW - timedelta(hours=1), ended={"how": "gone"}, team="t")
    read_team(home, "t", began=NOW - timedelta(minutes=5), holders={s.id})
    await forget(home)
    assert s.id in home.sessions and home._forget_seen[s.id]["held"] == "stage"
    read_team(home, "t", began=NOW - timedelta(minutes=4))
    await forget(home)
    assert s.id not in home.sessions


async def test_a_reading_begun_before_the_end_does_not_release_it(home) -> None:
    cut_over(home, {"t": {"repo": "r"}})
    s = record(home, "a", at=NOW - timedelta(hours=1), team="t")
    read_team(home, "t", began=NOW - timedelta(hours=2))
    await forget(home)
    assert s.id in home.sessions and home._forget_seen[s.id]["held"] == "unread"


async def test_a_team_with_no_reading_or_before_the_first_pass_loses_no_record(home) -> None:
    cut_over(home, {"t": {"repo": "r"}})
    s = record(home, "a", at=NOW - timedelta(hours=1), ended={"how": "gone"}, team="t")
    await forget(home)
    assert s.id in home.sessions and home._forget_seen[s.id]["held"] == "unread"
    home._stage_teams = None  # a start: no pass has read settings.yml yet
    read_team(home, "t", began=NOW)
    await forget(home)
    assert s.id in home.sessions and home._forget_seen[s.id]["held"] == "unread"


async def test_a_record_of_a_team_no_longer_in_any_flows_goes_at_its_keep(home) -> None:
    cut_over(home)
    s = record(home, "a", at=NOW - KEEP - timedelta(minutes=1), ended={"how": "gone"}, team="gone-team")
    await forget(home)
    assert s.id not in home.sessions


async def test_an_exited_stage_session_a_pass_will_close_waits_for_its_close(home) -> None:
    cut_over(home, {"t": {"repo": "r"}})
    s = record(home, "build-td-7", at=NOW - timedelta(hours=1), ended={"how": "pane", "code": 0}, team="t")
    read_team(home, "t", began=NOW - timedelta(minutes=5), closing={s.id})
    await forget(home)
    assert s.id in home.sessions and home._forget_seen[s.id]["held"] == "close"


async def test_a_switching_team_keeps_what_its_last_reading_names_and_holds_later_ends_as_unread(home) -> None:
    cut_over(home, {"t": {"repo": "r"}})
    home._host_rec.setdefault("teams", {})["t"] = {"switching": "f2"}
    before = record(home, "a", at=NOW - timedelta(hours=1), ended={"how": "gone"}, team="t")
    after = record(home, "b", at=NOW - timedelta(minutes=50), ended={"how": "gone"}, team="t")
    read_team(home, "t", began=NOW - timedelta(minutes=55), holders={before.id})
    for _ in range(3):
        await forget(home)
        assert home._forget_seen[before.id]["held"] == "stage" and home._forget_seen[after.id]["held"] == "unread"
    assert {before.id, after.id} <= set(home.sessions)


# -- the seats -------------------------------------------------------------------------------------------------------


async def test_a_defined_tech_leads_exited_record_stays_and_a_deleted_teams_goes(home) -> None:
    cut_over(home, {"t": {"repo": "r"}})
    read_team(home, "t", began=NOW)
    tl = record(home, "techlead-t", at=NOW - timedelta(hours=3), ended={"how": "gone"}, team="t", builtin="techlead")
    tl.restarts, tl.seat_filled = [{"at": "x"}], {"asks": ["m-1"]}
    await forget(home)
    assert tl.id in home.sessions and home._forget_seen[tl.id]["held"] == "seat"
    assert home.sessions[tl.id].restarts == [{"at": "x"}] and home.sessions[tl.id].seat_filled == {"asks": ["m-1"]}
    cut_over(home, {})  # the team deleted
    await forget(home)
    assert tl.id not in home.sessions


async def test_a_held_tech_leads_closed_record_is_capped_at_its_close_plus_a_day(home) -> None:
    cut_over(home, {"t": {"repo": "r"}})
    tl = record(home, "techlead-t", at=NOW - timedelta(hours=3), team="t", builtin="techlead")
    tl.closer = {"by": "start", "why": "held", "at": tl.closed_at}
    await forget(home)
    assert home._forget_seen[tl.id] == {"forget_at": iso(NOW - timedelta(hours=3) + KEEP), "held": "seat"}


async def test_a_repos_sweeper_and_the_director_stay_while_defined(home) -> None:
    cut_over(home, {"t": {"repo": "r"}})
    sw = record(home, "sweeper-r", at=NOW - timedelta(hours=3), ended={"how": "gone"}, builtin="sweeper", repo="/x/r")
    di = record(home, "director", at=NOW - timedelta(hours=3), ended={"how": "gone"}, seat={"trigger": "prompt"})
    await forget(home)
    assert home._forget_seen[sw.id]["held"] == "seat" and home._forget_seen[di.id]["held"] == "seat"


async def test_an_exited_members_record_of_a_cut_over_home_is_not_held(home) -> None:
    cut_over(home)
    m = record(home, "grinder-t", at=NOW - KEEP - timedelta(minutes=1), ended={"how": "gone"})
    await forget(home)
    assert m.id not in home.sessions


# -- git and the worktree ---------------------------------------------------------------------------------------------


async def test_an_exited_record_with_work_left_or_no_git_read_stays_and_no_checkout_goes(home) -> None:
    cut_over(home)
    old = NOW - KEEP - timedelta(minutes=5)
    unread = record(home, "a", at=old, ended={"how": "gone"}, dir="/x/a")
    dirty = record(home, "b", at=old, ended={"how": "gone"}, dir="/x/b", git={"dirty": 2, "unpushed": 0})
    dirty.git_end = {"end": iso(old), "how": "read"}
    none = record(home, "c", at=old, ended={"how": "gone"}, dir="/x/c", git=None)
    none.git_end = {"end": iso(old), "how": "none"}
    stale = record(home, "d", at=old, ended={"how": "gone"}, dir="/x/d", git={"dirty": 0, "unpushed": 0})
    stale.git_end = {"end": iso(old - timedelta(hours=1)), "how": "read"}  # a Resume's run that ended again
    await forget(home)
    seen = home._forget_seen
    assert seen[unread.id]["held"] == "git" and seen[dirty.id]["held"] == "work" and seen[stale.id]["held"] == "git"
    assert none.id not in home.sessions


async def test_a_closed_record_with_a_kept_worktree_stays_until_the_field_clears(home) -> None:
    cut_over(home)
    s = record(home, "a", at=NOW - timedelta(hours=2), worktree_kept="2 uncommitted")
    other = record(home, "b", at=NOW - timedelta(hours=2), worktree_kept="not made here")
    await forget(home)
    assert s.id in home.sessions and home._forget_seen[s.id]["held"] == "worktree" and other.id not in home.sessions
    assert home._forget_seen[s.id]["forget_at"] == iso(NOW - timedelta(hours=2))
    s.worktree_kept = None
    await forget(home)
    assert s.id not in home.sessions


def git(root: Path, *args: str) -> None:
    import subprocess

    subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True)


def checkout(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "commit", "-q", "--allow-empty", "-m", "init")
    return root


async def test_the_git_stamp_is_written_once_past_the_end_and_reads_none_for_no_checkout(home, tmp_path) -> None:
    end = NOW - timedelta(minutes=1)
    repo = checkout(tmp_path, "r")
    plain = tmp_path / "plain"
    plain.mkdir()
    a = record(home, "a", at=end, ended={"how": "gone"}, dir=str(repo))
    b = record(home, "b", at=end, ended={"how": "gone"}, dir=str(tmp_path / "removed"))
    c = record(home, "c", at=end, ended={"how": "gone"}, dir=str(plain))
    early = record(home, "d", at=NOW + timedelta(minutes=1), ended={"how": "gone"}, dir=str(repo))
    saves: list[str] = []
    save = home.store.save
    home.store.save = lambda s: saves.append(s.id) or save(s)
    await home._refresh_git(NOW)
    assert a.git_end == {"end": iso(end), "how": "read"} and isinstance(a.git, dict)
    assert b.git_end == {"end": iso(end), "how": "none"} and c.git_end == {"end": iso(end), "how": "none"}
    assert early.git_end is None, "a reading begun before the end leaves the stamp alone"
    saves.clear()
    home._git_checked.clear()
    await home._refresh_git(NOW + timedelta(seconds=1))
    assert a.id not in saves, "a second reading after one end saves the record no more"
    # a Resume's run that ends again is read anew
    later = NOW + timedelta(minutes=5)
    a.ended = {"how": "gone", "at": iso(later)}
    home._git_checked.clear()
    await home._refresh_git(NOW + timedelta(seconds=2))
    assert a.git_end == {"end": iso(end), "how": "read"}, "a reading begun before the new end keeps the old stamp"
    cut_over(home)
    await forget(home, later + timedelta(seconds=1))
    assert home._forget_seen[a.id]["held"] == "git"
    home._git_checked.clear()
    await home._refresh_git(later + timedelta(seconds=1))
    assert a.git_end == {"end": iso(later), "how": "read"}


async def test_a_git_read_that_times_out_drops_the_stamp(home, tmp_path, monkeypatch) -> None:
    end = NOW - timedelta(minutes=1)
    repo = checkout(tmp_path, "r")
    a = record(home, "a", at=end, ended={"how": "gone"}, dir=str(repo))
    a.git_end = {"end": iso(end), "how": "read"}
    from sessionorc import agent_tick

    monkeypatch.setattr(agent_tick, "git_info", lambda d: None)
    monkeypatch.setattr(gitinfo, "no_checkout", lambda d: False)
    await home._refresh_git(NOW)
    assert a.git_end is None
    cut_over(home)
    await forget(home, NOW + timedelta(hours=1))
    assert home._forget_seen[a.id]["held"] == "git"


def test_no_checkout_reads_a_removed_directory_and_a_plain_one_and_never_a_checkout(tmp_path) -> None:
    repo = checkout(tmp_path, "r")
    (tmp_path / "plain").mkdir()
    assert gitinfo.no_checkout(tmp_path / "gone") and gitinfo.no_checkout(tmp_path / "plain")
    assert not gitinfo.no_checkout(repo)


# -- how it goes: the pane, a close in flight, the seat read ----------------------------------------------------------


async def test_an_exited_record_with_a_dead_pane_goes_with_its_pane_killed_and_is_not_adopted(home, tmp_path) -> None:
    cut_over(home)
    async with LocalClient() as person:
        made = await person.call(
            "create", name="a", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"], unattended=True
        )
    sid = made["id"]
    s = home.sessions[sid]
    s.by_person = False
    ended_at(s, NOW - timedelta(minutes=1), ended={"how": "pane", "code": 0})
    s.dir = ""
    await forget(home)
    assert sid not in home.sessions and sid in home._removed
    assert sid not in await asyncio.to_thread(home.tmux.main_panes, "ao-")
    await home.tick()
    assert sid not in home.sessions, "not adopted again as a nameless shell"


async def test_a_record_whose_close_is_in_flight_is_left_and_its_reap_writes_nothing_back(home, hookstub) -> None:
    """`close_ended`'s close (`FINISHED`) of a clean exit whose seat read is done: while its `_push_changes` is held
    after the `closed` save, neither the pass nor a `remove` with `if_end` takes it; once released, the reap's save
    leaves a kept worktree on a record still there."""
    cut_over(home)
    s = record(home, "a", ended={"how": "pane", "code": 0}, closer=None, adapter="hookstub", profile="sub")
    s.kind, s.worktree = "interactive", "a"
    home._seat_read[("hookstub", "sub")] = datetime.now(UTC) + timedelta(seconds=1)
    held, entered = asyncio.Event(), asyncio.Event()
    push = home._push_changes

    async def slow_push() -> None:
        entered.set()
        await held.wait()
        await push()

    home._push_changes = slow_push
    close = asyncio.create_task(home._close(s.id, None, CLEAN_CLOSE, reap="2 uncommitted", if_ended=True))
    await entered.wait()
    assert s.state == "closed" and work.clean_end(s) and home._reaping.get(s.id) == 1
    home._push_changes = push
    await forget(home, datetime.now(UTC) + timedelta(minutes=1))
    got = await home.rpc_remove(s.id, if_end=work.record_end(s))
    assert s.id in home.sessions and got["left"] is True
    held.set()
    await close
    assert home._reaping == {} and home.sessions[s.id].worktree_kept == "2 uncommitted"
    assert home.store.load(s.id).worktree_kept == "2 uncommitted"
    await forget(home, datetime.now(UTC) + timedelta(minutes=1))
    assert s.id in home.sessions and home._forget_seen[s.id]["held"] == "worktree"


async def test_a_clean_close_waits_for_a_seat_pass_begun_past_its_end(home, hookstub, tmp_path) -> None:
    cut_over(home)
    s = record(home, "a", adapter="hookstub", profile="sub")
    s.kind = "interactive"
    await forget(home)
    assert s.id in home.sessions, "no seat read past its end"
    assert ("hookstub", "sub") in home._seat_owed(datetime.now(UTC))
    home._seat_read[("hookstub", "sub")] = datetime.now(UTC) + timedelta(seconds=1)
    await forget(home)
    assert s.id not in home.sessions


async def test_a_pair_whose_read_fails_holds_its_record_up_to_the_keep(home, hookstub, monkeypatch) -> None:
    cut_over(home)
    s = record(home, "a", adapter="hookstub", profile="sub", at=NOW - timedelta(minutes=10))
    s.kind = "interactive"

    def boom(*_a, **_k):
        raise RuntimeError("unreadable")

    monkeypatch.setattr(type(hookstub), "spend", boom)
    for _ in range(2):
        await home._refresh_seats_inner()
        assert ("hookstub", "sub") not in home._seat_read and home._seat_failed(("hookstub", "sub"))
        await forget(home)
        assert s.id in home.sessions
    s.closer["at"] = s.closed_at = iso(datetime.now(UTC) - KEEP - timedelta(minutes=1))
    await forget(home)
    assert s.id not in home.sessions, "past unattended_keep its turns go to outside shiftlead"


async def test_a_pair_answering_no_profile_releases_its_record(home, hookstub, monkeypatch) -> None:
    cut_over(home)
    s = record(home, "a", adapter="hookstub", profile="sub", at=NOW - timedelta(minutes=10))
    s.kind = "interactive"
    monkeypatch.setattr(type(hookstub), "spend", lambda self, prof, cursors=None: {"reason": "no_profile"})
    await home._refresh_seats_inner()
    await forget(home)
    assert s.id not in home.sessions


async def test_a_shells_record_is_not_held_by_the_seat_read(home) -> None:
    cut_over(home)
    s = record(home, "a")
    assert not home._seat_owed(datetime.now(UTC))
    await forget(home)
    assert s.id not in home.sessions


# -- `remove` with `if_end`, and a node's records ---------------------------------------------------------------------


async def test_if_end_is_the_homes_word_and_a_resume_since_leaves_the_record(home) -> None:
    s = record(home, "a", ended={"how": "gone"}, closer=None)
    with pytest.raises(RpcError, match="if_end"):
        await home.rpc_remove(s.id, caller="ao-some-worker", if_end=work.record_end(s))
    end = work.record_end(s)
    s.state = "idle"  # a Resume took it back
    assert (await home.rpc_remove(s.id, if_end=end))["left"] is True and s.id in home.sessions
    s.state = "exited"
    assert (await home.rpc_remove(s.id, if_end="2020-01-01T00:00:00Z"))["left"] is True
    assert (await home.rpc_remove(s.id, if_end=end))["removed"] is True and s.id not in home.sessions


class Mux:
    def __init__(self, result) -> None:
        self.sent: list[dict] = []
        self.result = result

    async def request(self, name, timeout=None, **kw):
        self.sent.append(kw["params"])
        return {"result": self.result, "record": None, "gone": not (self.result or {}).get("left")}


def node_record(agent, *, at: datetime, **over: Any) -> Session:
    w = Session(id="ao-w", name="build-td-7", kind="agent", adapter="shell", dir="/on/node", host="node")
    w.unattended, w.supervised = True, True
    ended_at(w, at, ended={"how": "pane", "code": 0})
    for k, v in over.items():
        setattr(w, k, v)
    agent.remote = {"node": {"ao-w": w}}
    return w


async def test_a_nodes_clean_exited_record_goes_through_the_nodes_remove(home, monkeypatch) -> None:
    cut_over(home)
    end = NOW - timedelta(minutes=1)
    w = node_record(home, at=end, git={"dirty": 0, "unpushed": 0}, git_end={"end": iso(end), "how": "read"})
    monkeypatch.setattr(containers, "home_build", lambda: "b1")
    home.links["node"] = {"up": True, "build": "b1"}
    home._link_muxes["node"] = object()
    mux = Mux({"id": "ao-w", "removed": True})
    monkeypatch.setattr(home, "_node_mux", lambda host: mux)
    await forget(home)
    assert mux.sent == [{"id": "ao-w", "if_end": iso(end)}]
    assert "ao-w" not in home.remote.get("node", {})
    del w


async def test_a_nodes_record_with_work_left_or_no_stamp_stays(home, monkeypatch) -> None:
    cut_over(home)
    end = NOW - timedelta(hours=1)
    node_record(home, at=end, git={"dirty": 0, "unpushed": 1}, git_end={"end": iso(end), "how": "read"})
    home._link_muxes["node"] = object()
    await forget(home)
    assert home._forget_seen["ao-w@node"]["held"] == "work"
    home.remote["node"]["ao-w"].git_end = None  # an older node writes none
    await forget(home)
    assert home._forget_seen["ao-w@node"]["held"] == "git"


async def test_a_node_record_reads_its_own_stamp_not_a_home_records_of_the_same_id(home) -> None:
    cut_over(home)
    end = NOW - timedelta(hours=1)
    mine = record(home, "w", at=end, ended={"how": "gone"}, dir="/x")
    mine.git_end = {"end": iso(end), "how": "none"}
    node_record(home, at=end, git_end=None)
    home._link_muxes["node"] = object()
    await forget(home)
    assert home._forget_seen["ao-w@node"]["held"] == "git" and mine.id not in home.sessions


@pytest.mark.parametrize("theirs", ["b0", None])
async def test_a_node_at_another_build_is_sent_no_remove(home, monkeypatch, theirs) -> None:
    node_record(home, at=NOW)
    monkeypatch.setattr(containers, "home_build", lambda: "b1")
    home.links["node"] = {"up": True, **({"build": theirs} if theirs else {})}
    mux = Mux({})
    monkeypatch.setattr(home, "_node_mux", lambda host: mux)
    got = await home._route_act("remove", {"id": "ao-w@node", "if_end": iso(NOW)}, None, "node")
    assert got == {"id": "ao-w@node", "left": True, "skipped": "build"} and mux.sent == []


async def test_a_node_takes_if_end_from_the_homes_act_and_leaves_a_record_still_closing(home) -> None:
    s = record(home, "a", ended={"how": "pane", "code": 0}, closer=None)
    home._reaping[s.id] = 1
    end = work.record_end(s)
    got = await home._act({"rpc": "remove", "params": {"id": s.id, "if_end": end}, "caller": None})
    assert got["result"]["left"] is True and s.id in home.sessions
    home._reaping.clear()
    got = await home._act({"rpc": "remove", "params": {"id": s.id, "if_end": end}, "caller": None})
    assert got["gone"] is True and s.id not in home.sessions


# -- the view and the setting -----------------------------------------------------------------------------------------


async def test_the_view_carries_held_seat_for_a_tech_lead_and_forget_at_alone_for_a_killed_stage_session(home) -> None:
    cut_over(home, {"t": {"repo": "r"}})
    read_team(home, "t", began=NOW)
    at = NOW - timedelta(minutes=5)
    tl = record(home, "techlead-t", at=at, ended={"how": "gone"}, team="t", builtin="techlead")
    killed = record(home, "build-td-7", at=at, ended={"how": "kill", "by": "person"}, team="t")
    await forget(home)
    v = home._view(tl)
    assert v["held"] == "seat" and v["forget_at"] == iso(at + KEEP)
    v = home._view(killed)
    assert "held" not in v and v["forget_at"] == iso(at + KEEP)
    fresh = record(home, "c")
    assert "forget_at" not in home._view(fresh), "a record the pass has not read carries neither"


@pytest.mark.parametrize("bad", [4, 1441, "30", True])
async def test_set_settings_refuses_a_keep_out_of_bounds(home, bad) -> None:
    async with LocalClient() as person:
        with pytest.raises(Exception, match="from 5 to 1440 minutes"):
            await person.call("set_settings", unattended_keep=bad)
        got = await person.call("set_settings", unattended_keep=45)
    assert got["unattended_keep"] == 45 and settings_mod.unattended_keep(settings_mod.load()) == 45
