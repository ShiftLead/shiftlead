"""Stuck work, open asks (design §6 rule 13 *Stuck work*, TD-1470, built by TD-1496 slice 1): an open `ask` to a
session that no addressee has been able to act on for longer than `STUCK_ASK_AFTER` is kept on `host.json` as
`stuck`, its reason the first actor's and its clock the newest moment anything moved; it drops the tick an
actor acts. A steer, an ask to the person and one a seat passed up are never read; a person's own session is
passed over."""

from datetime import UTC, datetime, timedelta

import pytest
from _v3board import ref_of  # the reference a v2 line's split item keeps (ledgerboard v3.0, TD-1881)
from conftest import park_ticks

from sessionorc import hosts, mail, models, stuck, workorders
from sessionorc import ledgerboard as lb
from sessionorc.client import LocalClient
from sessionorc.store import HostStore

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
WAIT = mail.STUCK_ASK_AFTER


def _z(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def rec(n: str = "tl", state: str = "idle", **kw) -> models.Session:
    s = models.Session(id=f"ao-{n}", name=n, kind="claude", adapter="claude-code", dir="/w", state=state)
    s.supervised, s.unattended, s.team = True, True, "beta"
    s.since = _z(NOW - timedelta(hours=3))
    s.created = _z(NOW - timedelta(hours=5))
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def ask(mid: str = "m-1", to: tuple[str, ...] = ("ao-tl",), kind: str = "ask", **kw) -> models.MailEntry:
    e = models.MailEntry(id=mid, from_="ao-w", to=list(to), at=_z(NOW - timedelta(hours=2)), kind=kind, text="q")
    for k, v in kw.items():
        setattr(e, k, v)
    return e


def judge(r, stamp, *, unfillable=None, open_at=None, clock=None):
    return stuck.judge(
        r,
        r.id if r is not None else "ao-gone",
        stamp,
        unfillable=unfillable or {},
        open_at=open_at or NOW - timedelta(hours=2),
        idle_clock=clock,
        now=NOW,
    )


@pytest.mark.unit
def test_open_asks_reads_asks_to_sessions_once_and_never_a_steer_a_person_ask_or_a_passed_up_one():
    a, b = rec("a"), rec("b")
    both = ask("m-both", to=("ao-a", "ao-b"))
    a.inbox = [both, ask("m-steer", kind="steer"), ask("m-person", to=(models.PERSON,)), ask("m-up", passed_up="T")]
    b.inbox = [both, ask("m-closed", closed_reason="replied")]
    assert [e.id for e in stuck.open_asks({"ao-a": a, "ao-b": b})] == ["m-both"]


@pytest.mark.unit
def test_a_working_actor_acts_and_an_idle_one_with_a_live_shell_acts():
    assert judge(rec(state="working"), {"state": "working"}).acting
    shell = rec(shells=[{"id": "b1", "since": _z(NOW - timedelta(minutes=5))}])
    assert judge(shell, {"state": "idle"}).acting, "a live background shell is working on its own (§4.2)"


@pytest.mark.unit
def test_an_idle_actor_is_clocked_from_its_read_and_reads_its_own_idle_start():
    r = rec()
    read = NOW - timedelta(minutes=90)
    a = judge(r, {"state": "idle"}, clock=read)
    assert not a.acting and a.since == read
    assert a.reason == {"state": "idle", "since": r.since}, "the words name its own idle start"
    ended = rec(shells_at=_z(NOW - timedelta(minutes=1)))
    assert judge(ended, {"state": "idle"}, clock=read).since == NOW - timedelta(minutes=1), "a shell's grace"


@pytest.mark.unit
def test_a_stall_needs_two_ticks_and_is_clocked_from_when_nothing_new_began():
    assert judge(rec(state="stalled?", stalled_ticks=1), {"state": "working"}).acting
    began = NOW - timedelta(minutes=20)
    a = judge(rec(state="stalled?", stalled_ticks=2, work_at=_z(began), screen_at=_z(began)), {"state": "working"})
    assert not a.acting and a.reason == {"state": "stalled", "since": _z(began)} and a.since == began


@pytest.mark.unit
def test_a_fillable_ended_seat_acts_and_an_unfillable_one_reads_its_word():
    seat = rec(state="exited", seat={"trigger": "asks"})
    assert judge(seat, {"state": "ended"}).acting, "rule 3 fills it for the question"
    a = judge(seat, {"state": "ended"}, unfillable={"ao-tl": "restart ceiling"})
    assert not a.acting and a.reason == {"state": "unfillable", "why": "restart ceiling"}
    held = rec(state="exited", seat={"trigger": "asks"}, stop_held={"at": "T", "team": "beta"})
    assert not judge(held, {"state": "held"}).acting


@pytest.mark.unit
def test_a_reason_is_the_stamp_and_every_figure_is_floored_at_the_open_time():
    r = rec(state="limited", since=_z(NOW - timedelta(hours=9)))
    a = judge(r, {"state": "limited", "by": "ao-tl"})
    assert a.reason["state"] == "limited" and a.since == NOW - timedelta(hours=2)
    gone = judge(None, {"state": "gone", "by": "ao-gone"})
    assert gone.reason["state"] == "gone" and gone.since == NOW - timedelta(hours=2)


@pytest.mark.unit
def test_reading_is_stuck_past_the_wait_with_the_first_actor_and_never_for_the_persons_own_alone():
    lim = judge(rec("a", state="limited"), {"state": "limited"})
    gone = judge(None, {"state": "gone"})
    got = stuck.reading([lim, gone], NOW, WAIT)
    assert got["reason"]["state"] == "limited" and got["actor"]["id"] == "ao-a" and got["actor"]["more"] == 1
    assert got["since"] == _z(NOW - timedelta(hours=2))
    assert stuck.reading([lim], NOW - timedelta(minutes=61), WAIT) is None, "not yet past the wait"
    own = rec("me", team=None, unattended=False, supervised=False, by_person=True)
    assert stuck.reading([judge(own, {"state": "idle"})], NOW, WAIT) is None, "the person is already there"
    got = stuck.reading([judge(own, {"state": "idle"}), lim], NOW, WAIT)
    assert got["actor"]["id"] == "ao-a" and got["actor"]["more"] == 0, "a person's own session is passed over"
    assert stuck.reading([lim, judge(rec("w", state="working"), {"state": "working"})], NOW, WAIT) is None


@pytest.mark.unit
def test_a_fresh_fills_copy_is_clocked_from_its_created_and_an_unread_copy_from_since():
    fill = rec(created=_z(NOW - timedelta(minutes=10)))
    fill.inbox = [ask(read_at=_z(NOW - timedelta(hours=2)))]
    assert stuck.ask_idle_clock(fill, "m-1") == NOW - timedelta(minutes=10)
    unread = rec()
    unread.inbox = [ask()]
    assert stuck.ask_idle_clock(unread, "m-1") == NOW - timedelta(hours=3)


@pytest.mark.unit
def test_host_store_drops_a_malformed_stuck_or_stuck_open_entry(tmp_path):
    store = HostStore(tmp_path / "host.json")
    good = {"since": "2026-11-11T10:00:00Z", "reason": {"state": "limited"}, "actor": {"id": "ao-a"}}
    store.save(
        {
            "teams": {},
            "stuck": {"ask:m-1": good, "ask:m-2": {"since": 3}, "pr:9": good, "board:k": good},
            "stuck_open": {
                "board:k": {"at": "2026-11-11T10:00:00Z", "repo": "shiftlead", "holder": True},
                "board:j": {"at": "nope", "repo": "shiftlead"},
                "board:h": {"at": "2026-11-11T10:00:00Z", "repo": "shiftlead", "asked": "yes"},
            },
        }
    )
    got = store.load()
    assert list(got["stuck"]) == ["ask:m-1"], "a board entry carries its repo; no key but ask: and board:"
    assert list(got["stuck_open"]) == ["board:k"]


async def _seat_and_worker(person, tmp_path):
    async def mk(n: str, **kw):
        d = tmp_path / n
        d.mkdir(exist_ok=True)
        kw.setdefault("unattended", True)
        got = await person.call("create", name=n, dir=str(d), adapter="agentshell", argv=["bash", "--norc"], **kw)
        return got["id"]

    return await mk("rv", team="beta", seat={"trigger": "asks"}), await mk("w", team="beta")


@pytest.mark.integration
async def test_the_pass_keeps_a_stuck_ask_and_drops_it_the_tick_its_seat_acts(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        rv, w = await _seat_and_worker(person, tmp_path)
        async with LocalClient(caller=w) as c:
            got = await c.call("msg", to=rv, text="which test covers this?", kind="ask", about="TD-9")
        mid = got["entry"]["id"]
        seat = agent.sessions[rv]
        seat.state, seat.limited_reset = "limited", None
        later = datetime.now(UTC) + WAIT + timedelta(minutes=1)
        await agent._stuck_pass(datetime.now(UTC))
        assert "stuck" not in agent._host_rec, "not past the wait"
        await agent._stuck_pass(later)
        row = agent._host_rec["stuck"][f"ask:{mid}"]
        assert row["reason"]["state"] == "limited" and row["actor"]["id"] == rv and row["actor"]["more"] == 0
        assert HostStore(agent.host_store.path).load()["stuck"][f"ask:{mid}"]["since"] == row["since"], "on disk"
        assert (await agent.rpc_host())["stuck"][f"ask:{mid}"]["reason"]["state"] == "limited", "served"
        saves = []
        real = agent.host_store.save
        agent.host_store.save = lambda rec: saves.append(rec) or real(rec)
        await agent._stuck_pass(later + timedelta(minutes=5))
        assert not saves, "a reason that stands is not rewritten each tick"
        assert "at" not in agent._host_rec["stuck"][f"ask:{mid}"]["reason"]
        seat.state = "working"
        await agent._stuck_pass(later)
        assert "stuck" not in agent._host_rec, "dropped the tick an actor acts"


@pytest.mark.unit
def test_a_question_passed_to_the_director_is_the_directors_alone():
    # TD-2545 (§6 rule 13 *The work it reads*): read, its one actor the director, never the seat that passed it
    pass_ = {"by": "ao-a", "at": "T", "to": "ao-d", "recommend": {"by": "ao-a", "text": "x"}}
    up = ask("m-up", to=("ao-a", "ao-d"), passed_up="T", passes=[pass_])
    a, d = rec("a"), rec("d")
    a.inbox, d.inbox = [up], [up]
    assert [e.id for e in stuck.open_asks({"ao-a": a, "ao-d": d})] == ["m-up"]
    assert stuck.ask_actors(up) == ["ao-d"]
    on = ask("m-on", to=("ao-a", "ao-d"), passed_up="T", passes=[pass_, {**pass_, "by": "ao-d", "to": models.PERSON}])
    a.inbox = d.inbox = [on]
    assert stuck.open_asks({"ao-a": a, "ao-d": d}) == [], "passed on to the person: theirs"
    assert stuck.ask_actors(ask("m-2", to=("ao-a", "ao-b"))) == ["ao-a", "ao-b"], "never passed: its addressees"


@pytest.mark.integration
async def test_a_question_passed_to_the_director_is_stuck_while_the_passer_works(agent, tmp_path):
    # TD-2545: a busy passer no longer keeps the director's question from reading as stuck
    await park_ticks(agent)
    async with LocalClient() as person:
        rv, w = await _seat_and_worker(person, tmp_path)
        d = tmp_path / "dr"
        d.mkdir()
        dr = (
            await person.call(
                "create", name="dr", dir=str(d), adapter="agentshell", argv=["bash", "--norc"], unattended=True
            )
        )["id"]
        async with LocalClient(caller=w) as c:
            got = await c.call("msg", to=rv, text="which test covers this?", kind="ask", about="TD-9")
        mid = got["entry"]["id"]
        at = _z(datetime.now(UTC))
        agent._mark_pass(mid, {"by": rv, "at": at, "to": dr, "recommend": {"by": rv, "text": "ask the director"}})
        agent.sessions[dr].inbox.append(next(e for e in agent.sessions[rv].inbox if e.id == mid))
        agent.sessions[rv].state, agent.sessions[dr].state = "working", "limited"
        agent.sessions[dr].limited_reset = None
        await agent._stuck_pass(datetime.now(UTC) + WAIT + timedelta(minutes=1))
        row = agent._host_rec["stuck"][f"ask:{mid}"]
        assert row["actor"]["id"] == dr and row["actor"]["more"] == 0, "the passer is no actor"
        agent.sessions[dr].state = "working"
        await agent._stuck_pass(datetime.now(UTC) + WAIT + timedelta(minutes=2))
        assert "stuck" not in agent._host_rec, "the director acting moves it"


@pytest.mark.integration
async def test_the_pass_reads_no_steer_and_keeps_a_board_entry_as_stored(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(hosts.Host, "repos", lambda self: ["/repos/shiftlead"])
    agent._repos = {}  # its repo not yet read: its board entry stands as stored
    board = {"since": "2026-11-11T10:00:00Z", "reason": {"state": "no_lane"}, "repo": "shiftlead"}
    agent._host_rec["stuck"] = {"board:abc": board}
    async with LocalClient() as person:
        rv, w = await _seat_and_worker(person, tmp_path)
        async with LocalClient(caller=w) as c:
            await c.call("msg", to=rv, text="dropping it", kind="steer", default="drop it")
        agent.sessions[rv].state = "limited"
        await agent._stuck_pass(datetime.now(UTC) + timedelta(hours=3))
        assert agent._host_rec["stuck"] == {"board:abc": board}


EARLY = {"at": _z(NOW - timedelta(hours=1)), "why": "context bound", "early": True, "decided": "early: nothing done"}


@pytest.mark.unit
def test_an_actor_whose_restart_waits_on_the_person_reads_restart_with_its_word():
    # TD-1924 (§6 rule 13): the press that cures it, in place of `idle` and of whatever `read` gives
    r = rec("dz", restart_wanted=EARLY)
    a = judge(r, {"state": "idle"}, clock=NOW - timedelta(minutes=50))
    assert a.reason == {"state": "restart", "word": "restart wanted · early", "since": r.since}
    assert a.since == NOW - timedelta(minutes=50) and a.until is None, "clocked as idle's; it never comes back"
    capped = rec("dz", state="exited", restart_ceiling={"at": _z(NOW), "count": 3})
    a = judge(capped, {"state": "restart_ceiling"})
    assert a.reason["state"] == "restart" and a.reason["word"] == "restarts exhausted", "in place of read's reason"
    busy = rec("dz", restart_wanted=EARLY, subagents=1, subagent_at=_z(NOW - timedelta(minutes=1)))
    assert judge(busy, {"state": "idle"}).acting, "an early mark with a live subagent is acting"
    fill = rec("dz", state="exited", restart_ceiling={"at": _z(NOW), "why": "fill", "count": 4})
    assert judge(fill, {"state": "fills_exhausted"}).reason == {"state": "fills_exhausted"}, "a lapsing fill mark"
    asking = rec("dz", state="needs-you", restart_ceiling={"at": _z(NOW), "count": 3})
    assert judge(asking, {"state": "needs_you"}).reason == {"state": "needs_you"}, "a needs-you record keeps read's"
    assert judge(rec("dz", state="working", restart_ceiling={"at": _z(NOW)}), {"state": "working"}).acting


# -- a decided board line waiting on a session (TD-1496 slice 2) -------------------------------------------------

ROOT = "/repos/fx"
LINE = "decide 2026-11-11 (n/a) — **Keep it?** Context: TD-7. Due: 2026-11-11. Decided: keep (2026-11-11)."
KEY = ref_of(LINE)
OWAIT = mail.STUCK_ORDER_AFTER


def board(*, case: str | None = "current", lines: tuple[str, ...] = (LINE,), carried: tuple[str, ...] = ()) -> dict:
    items = [
        {"key": ref_of(t), "text": t, "decided": {"text": "keep"}, "kind": "decide", "refs": lb.item_refs(t)}
        for t in lines
    ]
    b = {"fetch_case": case, "items": items, "carried": [{"key": k} for k in carried]}
    bds = {"boards": [b]}
    # the stored orders as the board pass writes them beside the boards (`workorders.entry` of each), which
    # rule 13 reads joined (TD-1924)
    wos = {"orders": [workorders.entry(o) for o in workorders.orders(bds)]}
    return {"name": "fx", "root": ROOT, "boards": bds, "work_orders": wos}


def member(n: str, state: str = "idle", **kw) -> models.Session:
    s = rec(n, state, repo=ROOT, lane=["free-pick"], **kw)
    return s


def claimed(ref: str, at: datetime) -> models.ProgressEntry:
    return models.ProgressEntry(ref=ref, status="claimed", at=_z(at))


@pytest.fixture
async def home(agent, monkeypatch):
    """A parked home with one repo `fx` on the roster and its records in `agent.sessions`.

    Parked before the state is set (TD-1666): `park_ticks` drains a repos pass a tick started, and one that
    lands after the fixture set `_repos` replaced `fx`'s board with its own reading of a checkout that is not
    there, so the pass read no board line and the test's `stuck` or `stuck_open` was missing."""
    await park_ticks(agent)
    monkeypatch.setattr(hosts.Host, "repos", lambda self: [ROOT, "/repos/other"])
    agent._repos = {ROOT: board()}
    agent._host_rec.pop("stuck", None)
    agent._host_rec.pop("stuck_open", None)
    return agent


def put(agent, *records: models.Session) -> None:
    for r in records:
        r.host = agent.host  # this home's own records, never unreachable
    agent.sessions.clear()
    agent.sessions.update({r.id: r for r in records})


@pytest.mark.unit
def test_board_read_and_opened_follow_the_clock():
    assert stuck.board_read(None) == "unread" and stuck.board_read({"boards": {"error": "x"}}) == "unread"
    assert stuck.board_read(board(case="skipped")) == "fallback" and stuck.board_read(board(case=None)) == "fallback"
    assert stuck.board_read(board(case="behind")) == "good"
    first = stuck.opened(None, "fx", None, NOW)
    assert first == {"at": _z(NOW), "repo": "fx"}, "first read: that tick"
    claim = stuck.opened(first, "fx", NOW + timedelta(minutes=5), NOW + timedelta(minutes=6))
    assert claim["at"] == _z(NOW + timedelta(minutes=5)) and claim["holder"] is True
    back = stuck.opened(claim, "fx", NOW - timedelta(hours=3), NOW + timedelta(minutes=7))
    assert back["at"] == claim["at"], "a later re-claim never moves at back"
    rel = stuck.opened(claim, "fx", None, NOW + timedelta(minutes=30))
    assert rel["at"] == _z(NOW + timedelta(minutes=30)) and "holder" not in rel, "the release, once"
    assert stuck.opened(rel, "fx", None, NOW + timedelta(hours=1)) == rel, "the next tick moves nothing"
    assert stuck.opened({**first, "asked": True}, "fx", None, NOW, asked=True)["asked"] is True


@pytest.mark.unit
def test_team_reason_reads_a_team_none_of_whose_crew_is_live():
    done = {"at": _z(NOW)}
    a = member("a", "exited", out_of_work=done, lane_seen={"ids": [KEY]})
    b = member("b", "exited", out_of_work=done)
    by_person = member("p", "closed", closer={"by": "person", "at": _z(NOW)})
    assert stuck.team_reason("beta", [by_person], None, KEY)["held"] == {"why": "stopped"}, "a person's Stop"
    assert stuck.team_reason("beta", [a, b], None, KEY) == {
        "state": "team",
        "team": "beta",
        "held": {"why": "wound_down"},
    }, "wound down with the line seen and unpicked"
    assert stuck.team_reason("beta", [a, b], None, "board:zz")["held"] == {"why": "stopped"}, "not running"
    mark = {"members": {"a": [KEY]}, "held": {"why": "day", "count": 3}}
    assert stuck.team_reason("beta", [a, b], mark, KEY)["held"] == {"why": "day", "count": 3}
    assert "held" not in stuck.team_reason("beta", [a, b], {"members": {"a": [KEY]}}, KEY), "waits for your Start"
    held_only = {"members": {}, "seats_held": {"ao-rv": 1}}
    assert stuck.team_reason("beta", [a, b], held_only, KEY)["held"] == {"why": "wound_down"}, "a held-only mark"
    crashed = member("c", "exited", ended={"why": "crash"})
    assert stuck.team_reason("beta", [crashed], None, KEY) is None, "crashed out: each member's own state"
    assert stuck.team_reason("beta", [a, member("live")], None, KEY) is None, "a live member: read each"


@pytest.mark.integration
async def test_an_idle_claimant_reads_its_own_idle_start_while_the_clock_keeps_its_claim(home):
    claim = NOW - timedelta(minutes=30)
    w = member("w", since=_z(NOW - timedelta(minutes=10)), progress=[claimed(KEY, claim)])
    put(home, w)
    home._host_rec["stuck_open"] = {KEY: {"at": _z(NOW - timedelta(hours=2)), "repo": "fx"}}
    await home._stuck_pass(NOW)
    assert home._host_rec["stuck_open"][KEY] == {"at": _z(claim), "repo": "fx", "holder": True}
    assert "stuck" not in home._host_rec
    later = claim + OWAIT + timedelta(minutes=1)
    await home._stuck_pass(later)
    row = home._host_rec["stuck"][KEY]
    assert row["since"] == _z(claim) and row["repo"] == "fx", "clocked from the claim"
    assert row["reason"] == {"state": "idle", "since": w.since}, "the words name its own idle start"
    assert row["actor"]["id"] == "ao-w"
    w.state = "working"
    await home._stuck_pass(later)
    assert "stuck" not in home._host_rec, "dropped the tick an actor acts"


@pytest.mark.integration
async def test_two_holders_are_both_actors_and_a_seat_holding_the_lease_is_one(home):
    claim = NOW - timedelta(minutes=90)
    a = member("a", state="working", progress=[claimed(KEY, claim)])
    rv = rec("rv", state="limited", repo=ROOT, seat={"trigger": "asks"}, progress=[claimed(KEY, claim)])
    put(home, a, rv)
    home._host_rec["stuck_open"] = {KEY: {"at": _z(NOW - timedelta(hours=2)), "repo": "fx"}}
    await home._stuck_pass(NOW)
    assert "stuck" not in home._host_rec, "one of two holders acting: not stuck"
    a.state = "limited"
    await home._stuck_pass(NOW)
    row = home._host_rec["stuck"][KEY]
    assert row["actor"]["more"] == 1 and {row["actor"]["id"]} <= {"ao-a", "ao-rv"}
    a.progress = []
    await home._stuck_pass(NOW)
    assert home._host_rec["stuck_open"][KEY]["holder"] is True, "one of two dropping is no release"
    assert home._host_rec["stuck"][KEY]["actor"]["id"] == "ao-rv", "the seat holding the lease is the actor"


@pytest.mark.integration
async def test_a_released_line_is_clocked_from_the_release(home):
    w = member("w", state="limited", progress=[claimed(KEY, NOW - timedelta(hours=3))])
    put(home, w)
    home._board_waits = {"fx": {KEY.removeprefix("board:"): {"why": "next"}}}  # nobody holds it: its job's turn
    home._host_rec["stuck_open"] = {KEY: {"at": _z(NOW - timedelta(hours=4)), "repo": "fx"}}
    await home._stuck_pass(NOW)
    assert home._host_rec["stuck"][KEY]["actor"]["id"] == "ao-w", "the holder is the only actor"
    w.progress = [models.ProgressEntry(ref=KEY, status="dropped", at=_z(NOW))]
    rel = NOW + timedelta(minutes=1)
    await home._stuck_pass(rel)
    assert home._host_rec["stuck_open"][KEY] == {"at": _z(rel), "repo": "fx"}, "the release, its tick's instant"
    assert "stuck" not in home._host_rec, "not stuck at once after the release"
    await home._stuck_pass(rel + OWAIT + timedelta(minutes=1))
    assert home._host_rec["stuck_open"][KEY]["at"] == _z(rel), "moved once"
    row = home._host_rec["stuck"][KEY]
    assert row["since"] == _z(rel) and row["reason"] == {"state": "job", "why": "next"}
    w.progress = [claimed(KEY, NOW - timedelta(hours=20))]
    await home._stuck_pass(rel + OWAIT + timedelta(minutes=2))
    assert "holder" not in home._host_rec["stuck_open"][KEY], "a lease past LEASE_TTL holds nothing"


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_released_line_is_clocked_from_the_release_and_goes_back_to_its_lanes(home):
    w = member("w", progress=[claimed(KEY, NOW - timedelta(hours=3))])
    other = member("o", state="limited")
    put(home, w, other)
    home._host_rec["stuck_open"] = {KEY: {"at": _z(NOW - timedelta(hours=4)), "repo": "fx"}}
    await home._stuck_pass(NOW)
    assert home._host_rec["stuck"][KEY]["actor"]["id"] == "ao-w", "the holder is the only actor"
    w.progress = [models.ProgressEntry(ref=KEY, status="dropped", at=_z(NOW))]
    rel = NOW + timedelta(minutes=1)
    await home._stuck_pass(rel)
    assert home._host_rec["stuck_open"][KEY] == {"at": _z(rel), "repo": "fx"}, "the release, its tick's instant"
    assert "stuck" not in home._host_rec, "not stuck at once after the release"
    await home._stuck_pass(rel + OWAIT + timedelta(minutes=1))
    assert home._host_rec["stuck_open"][KEY]["at"] == _z(rel), "moved once"
    row = home._host_rec["stuck"][KEY]
    assert row["since"] == _z(rel) and row["actor"]["more"] == 1, "its lanes' records are its actors after"
    w.state = "exited"
    other.progress = [claimed(KEY, NOW - timedelta(hours=20))]
    await home._stuck_pass(rel + OWAIT + timedelta(minutes=2))
    assert "holder" not in home._host_rec["stuck_open"][KEY], "a lease past LEASE_TTL holds nothing"


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_team_held_at_day_reads_that_reason_and_a_line_no_lane_takes_reads_no_lane(home):
    done = {"at": _z(NOW - timedelta(hours=4))}
    put(home, member("a", "exited", out_of_work=done), member("b", "exited", out_of_work=done))
    home._host_rec.setdefault("teams", {})["beta"] = {
        "work_waiting": {"members": {"a": [KEY]}, "held": {"why": "day", "count": 3}}
    }
    await home._stuck_pass(NOW)
    await home._stuck_pass(NOW + OWAIT + timedelta(minutes=1))
    row = home._host_rec["stuck"][KEY]
    assert row["reason"] == {"state": "team", "team": "beta", "held": {"why": "day", "count": 3}}
    assert "actor" not in row, "a team's names no actor"
    home._host_rec["teams"].pop("beta")
    put(home, rec("solo", repo="/repos/other", lane=["free-pick"]))
    await home._stuck_pass(NOW + OWAIT + timedelta(minutes=2))
    assert home._host_rec["stuck"][KEY]["reason"] == {"state": "no_lane"}


def routed(**fields) -> dict:
    """`board()` with its one order routed by the join to the design-first lanes (§6 rule 6, TD-1705)."""
    got = board()
    (o,) = got["work_orders"]["orders"]
    got["work_orders"] = {"orders": [{**o, "lane": "design-first", "design": "TD-7", "owner": "designer", **fields}]}
    return got


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_design_answer_routed_to_the_designer_names_the_designer_never_a_grinder(home):
    # TD-1924: rule 13 reads the joined orders, so a design's answer is the design-first lane's (2026-11-16: the
    # One more round on TD-1829 named grinder-ao-1)
    home._repos = {ROOT: routed()}
    grinder = member("g")
    designer = rec("dz", repo=ROOT, lane=["design-first", "owner:designer"])
    put(home, grinder, designer)
    home._host_rec["stuck_open"] = {KEY: {"at": _z(NOW - timedelta(hours=2)), "repo": "fx"}}
    await home._stuck_pass(NOW)
    row = home._host_rec["stuck"][KEY]
    assert row["actor"]["id"] == "ao-dz" and row["actor"]["more"] == 0, "the designer alone, no grinder"
    home._repos = {ROOT: routed(**{"for": "ao-dz"})}
    await home._stuck_pass(NOW)
    assert home._host_rec["stuck"][KEY]["actor"]["id"] == "ao-dz", "the designer it names"
    designer.restart_wanted = EARLY
    await home._stuck_pass(NOW)
    reason = home._host_rec["stuck"][KEY]["reason"]
    assert reason == {"state": "restart", "word": "restart wanted · early", "since": designer.since}
    home._repos = {ROOT: board()}
    await home._stuck_pass(NOW)
    assert home._host_rec["stuck"][KEY]["actor"]["id"] == "ao-g", "unrouted, the free-pick lane's"


@pytest.mark.unit
def test_orders_reads_the_stored_orders_joined_and_falls_back_to_the_boards():
    got = stuck.orders(routed())
    assert [o["id"] for o in got] == [KEY] and got[0]["entry"]["lane"] == "design-first"
    no_stored = {k: v for k, v in board().items() if k != "work_orders"}
    (o,) = stuck.orders(no_stored)
    assert o["id"] == KEY and "lane" not in o["entry"] and o["entry"]["work_order"] is True
    pr = {**board(), "work_orders": {"orders": [{"id": "pr:12", "work_order": True}]}}
    assert stuck.orders(pr) == [], "a board line's alone"


@pytest.mark.integration
async def test_an_unread_or_fallback_repo_keeps_its_lines_and_a_repo_off_the_roster_drops_them(home):
    gone = ref_of("act 2026-11-11 (n/a) — **Gone.** Due: 2026-11-11.")
    arch = ref_of("act 2026-11-11 (n/a) — **Archived.** Due: 2026-11-11.")
    stored = {"since": "2026-11-11T09:00:00Z", "reason": {"state": "limited"}, "repo": "fx"}
    opened = {"at": "2026-11-11T08:00:00Z", "repo": "fx", "holder": True}
    other = {**stored, "repo": "other"}
    left = {**stored, "repo": "left"}
    home._host_rec["stuck"] = {KEY: stored, gone: stored, arch: stored, "board:o1": other, "board:x": left}
    home._host_rec["stuck_open"] = {KEY: opened, gone: opened, arch: opened, "board:o1": {**opened, "repo": "other"}}
    put(home, member("w", state="working", progress=[claimed(KEY, NOW)]))
    home._repos = {}  # a restart before the first pass, or a raised one: no reading
    await home._stuck_pass(NOW)
    assert home._host_rec["stuck"][KEY] == stored, "kept exactly as stored though its claimant works"
    assert "board:x" not in home._host_rec["stuck"], "a repo that left the roster drops its entries"
    home._repos = {ROOT: {**board(), "boards": {"error": "unreadable", "boards": []}}}
    await home._stuck_pass(NOW)
    assert home._host_rec["stuck_open"][KEY] == opened, "an errored board keeps the clock"
    home._repos = {ROOT: board(case="skipped", lines=(LINE,), carried=(arch,))}
    await home._stuck_pass(NOW)
    assert gone in home._host_rec["stuck"], "a fallback read never closes a line absent from it"
    assert arch not in home._host_rec["stuck"] and arch not in home._host_rec["stuck_open"], "archived: closed"
    assert home._host_rec["stuck"][KEY] == stored, "nor reads one, nor opens one"
    assert home._host_rec["stuck"]["board:o1"] == other, "the unread repo's entry is kept as stored"
    home._repos = {ROOT: board()}
    await home._stuck_pass(NOW)
    assert KEY not in home._host_rec["stuck"] and gone not in home._host_rec["stuck"], "dropped on a good read"
    assert set(home._host_rec["stuck"]) == {"board:o1"} and set(home._host_rec["stuck_open"]) == {KEY, "board:o1"}
    assert all(k.startswith(("ask:", "board:")) for k in home._host_rec["stuck"])


@pytest.mark.unit
def test_lane_records_go_by_teams_order_then_id_and_a_blank_source_claim_is_clocked():
    a, z = member("a", team="zeta"), member("b", team="alpha")
    seat = rec("rv", repo=ROOT, lane=["free-pick"], seat={"trigger": "asks"})
    out = member("x", closed_for={"why": "sit_out"})
    records = {r.id: r for r in (a, z, seat, out)}
    entry = workorders.entry({"id": KEY, "text": LINE})
    assert stuck.lane_records(ROOT, entry, records, ["zeta", "alpha"]) == ["ao-a", "ao-b"], "the teams' order"
    assert stuck.lane_records(ROOT, entry, records) == ["ao-b", "ao-a"], "by name where no order is known"
    w = member("w", progress=[models.ProgressEntry(ref=KEY, status="claimed", at=_z(NOW), source="")])
    assert stuck.claim_at(w, KEY) == NOW, "a claim lease_holders counts is clocked from its own at"


# -- the person's question mutes a line, and a reason that names its own end waits (TD-1496 slice 3) -------------


def person_ask(mid: str = "m-p", about: str = "TD-7", repo: str | None = "fx", kind: str = "ask", **kw):
    e = models.MailEntry(id=mid, from_="ao-w", to=[models.PERSON], at=_z(NOW), kind=kind, text="q", about=about)
    e.repo = repo
    for k, v in kw.items():
        setattr(e, k, v)
    return e


@pytest.mark.unit
def test_opened_sets_asked_and_moves_at_once_on_the_answer():
    first = stuck.opened(None, "fx", None, NOW, asked=True)
    assert first == {"at": _z(NOW), "repo": "fx", "asked": True}, "first read with a question open: that tick"
    still = stuck.opened(first, "fx", None, NOW + timedelta(hours=2), asked=True)
    assert still == first, "while it counts nothing moves"
    later = NOW + timedelta(hours=3)
    answered = stuck.opened(still, "fx", None, later)
    assert answered == {"at": _z(later), "repo": "fx"}, "the answer: its tick, asked cleared"
    assert stuck.opened(answered, "fx", None, later + timedelta(hours=1)) == answered, "once"
    both = {"at": _z(NOW), "repo": "fx", "holder": True, "asked": True}
    once = stuck.opened(both, "fx", None, later)
    assert once == {"at": _z(later), "repo": "fx"}, "a release and an answer on one tick move at once, clear both"
    assert stuck.open_shape_ok(KEY, both), "a restart keeps both markers"


@pytest.mark.unit
def test_in_snoozed_fold_answers_as_the_inbox_draws_it():
    from shiftlead.ui.inbox import inbox_sections

    cases = {
        "m-ahead": {"snoozed_until": _z(NOW + timedelta(hours=1))},
        "m-past": {"snoozed_until": _z(NOW - timedelta(hours=1))},
        "m-bad": {"snoozed_until": "not a time"},
        "m-look": {"snoozed_for": "m-handed"},
        "m-none": {},
        "m-steer": {"kind": "steer", "snoozed_until": _z(NOW + timedelta(hours=1))},
    }
    entries = [person_ask(mid, **kw) for mid, kw in cases.items()]
    drawn = {e["id"] for e in inbox_sections([e.to_dict() for e in entries], now=NOW)["snoozed"]}
    assert {e.id for e in entries if stuck.in_snoozed_fold(e, NOW)} == drawn == {"m-ahead", "m-look", "m-steer"}


@pytest.mark.unit
def test_asked_refs_filters_by_repo_and_the_snoozed_fold():
    roots = {"fx": ROOT, "other": "/repos/other", "reg-name": "/repos/fx-dir"}
    box = [
        person_ask("m-1", about="td-7"),
        person_ask("m-2", about="TD-8", repo=None),  # no envelope repo: counts for no line
        person_ask("m-3", about="TD-9", repo="other"),
        person_ask("m-4", about="TD-10", snoozed_until=_z(NOW + timedelta(hours=1))),
        person_ask("m-5", about="TD-11", snoozed_for="m-h"),
        person_ask("m-6", about="TD-12", kind="steer", paused_at=_z(NOW)),
        person_ask("m-7", about="TD-13", closed_reason="replied"),
        person_ask("m-8", about="fx#TD-14"),  # a repo-qualified about is no bare TD-n
        person_ask("m-9", about="TD-15", repo="nowhere"),
    ]
    assert stuck.asked_refs(box, ROOT, roots, NOW) == {"TD-007", "TD-012"}
    assert stuck.asked_refs([person_ask(repo="reg-name")], "/repos/fx-dir", roots, NOW) == {"TD-007"}, (
        "a registry name that differs from its directory's"
    )
    order = {"entry": {"refs": ["TD-7"]}}
    assert stuck.asked_about(order, {"TD-007"}), "td-7 and TD-7 are one entry"
    for refs in (["fx#TD-7"], ["PR #7"], [], ["TD-7", "PR #9"]):
        assert not stuck.asked_about({"entry": {"refs": refs}}, {"TD-007"}), refs
    assert not stuck.asked_about(order, {"TD-008"}), "an ask about another entry"


@pytest.mark.unit
def test_waiting_until_is_the_earliest_instant_when_every_actor_names_one():
    def a(until=None, **kw):
        return stuck.Actor("ao-x", "", "x", until=until, **kw)

    soon, later = NOW + timedelta(minutes=10), NOW + timedelta(minutes=40)
    assert stuck.waiting_until([a(later), a(soon)], NOW, WAIT) == (True, soon)
    assert stuck.waiting_until([a(soon), a()], NOW, WAIT) == (False, None), "one with no instant is a need"
    assert stuck.waiting_until([a(soon), a(own=True)], NOW, WAIT) == (True, soon), "a person's own session passed over"
    assert stuck.waiting_until([a(NOW + WAIT + timedelta(minutes=1))], NOW, WAIT) == (False, None), (
        "further than the wait"
    )
    assert stuck.waiting_until([a(NOW - timedelta(minutes=1))], NOW, WAIT) == (False, None), "the instant passed"
    lim = rec("lim", "limited", limited_reset=_z(soon))
    assert stuck.comes_back({"state": "limited"}, lim) == soon
    assert stuck.comes_back({"state": "limited"}, rec("l2", "limited")) is None, "no reset known"
    assert stuck.comes_back({"state": "scheduled", "start_at": _z(soon)}) == soon
    assert stuck.comes_back({"state": "gated", "gate": {"profile": "p", "resets": _z(soon)}}) == soon
    started = NOW - timedelta(minutes=20)
    early = {"state": "team", "team": "beta", "held": {"why": "early", "started": _z(started)}}
    assert stuck.comes_back(early) == started + timedelta(minutes=30)
    assert stuck.comes_back({"state": "team", "held": {"why": "usage", "profile": "p"}}) is None, "usage, no resets"
    # rule 8 writes `until` only once the team's stop time has passed: its instant is behind, and the person clears it
    for at in (NOW - timedelta(minutes=5), soon):
        assert stuck.comes_back({"state": "team", "held": {"why": "until", "until": _z(at)}}) is None, "until: a need"
    assert stuck.comes_back({"state": "idle"}) is None


@pytest.mark.integration
async def test_a_line_the_person_is_asked_about_is_muted_and_clocked_from_the_answer(home):
    w = member("w", state="limited")
    put(home, w)
    _held_job(home, w)
    home._host_rec["stuck_open"] = {KEY: {"at": _z(NOW - timedelta(hours=3)), "repo": "fx"}}
    await home._stuck_pass(NOW)
    assert KEY in home._host_rec["stuck"], "stuck before the question"
    q = person_ask("m-q", about="TD-7")
    home.person_inbox.append(q)
    await home._stuck_pass(NOW)
    assert "stuck" not in home._host_rec, "the person's question mutes the line"
    assert home._host_rec["stuck_open"][KEY] == {"at": _z(NOW - timedelta(hours=3)), "repo": "fx", "asked": True}
    later = NOW + timedelta(hours=2)
    q.closed_reason = "replied"
    await home._stuck_pass(later)
    assert home._host_rec["stuck_open"][KEY] == {"at": _z(later), "repo": "fx"}, "clocked from the answer"
    assert "stuck" not in home._host_rec, "not stuck at once"
    await home._stuck_pass(later + OWAIT + timedelta(minutes=1))
    assert home._host_rec["stuck"][KEY]["since"] == _z(later), "one wait after the answer"
    home.person_inbox.append(person_ask("m-s", about="TD-7", snoozed_until=_z(later + timedelta(days=1))))
    home.person_inbox.append(person_ask("m-o", about="TD-7", repo="other"))
    await home._stuck_pass(later + OWAIT + timedelta(minutes=2))
    assert KEY in home._host_rec["stuck"], "a snoozed ask, and one from another repo, mute nothing"
    home.person_inbox[:] = [e for e in home.person_inbox if e.id not in ("m-q", "m-s", "m-o")]


@pytest.mark.integration
async def test_waiting_until_is_served_beside_the_stuck_row_and_never_stored(home):
    reset = NOW + timedelta(minutes=10)
    w = member("w", state="limited", limited_reset=_z(reset))
    put(home, w)
    _held_job(home, w)
    home._host_rec["stuck_open"] = {KEY: {"at": _z(NOW - timedelta(hours=3)), "repo": "fx"}}
    await home._stuck_pass(NOW)
    assert "waiting_until" not in home._host_rec["stuck"][KEY], "never stored"
    assert (await home.rpc_host())["stuck"][KEY]["waiting_until"] == _z(reset), "served with the reading"
    home.sessions["ao-w"].limited_reset = None
    await home._stuck_pass(NOW)
    assert "waiting_until" not in (await home.rpc_host())["stuck"][KEY], "no reset known: a need"


def _held_job(home, w: models.Session) -> None:
    """The stage pass's last reading of the line's job: session `w` holds it (after the cut-over no lane is read)."""
    home._board_waits = {"fx": {KEY.removeprefix("board:"): {"why": "held", "holder": w.id}}}


def _muted_home(home, w: models.Session) -> datetime:
    put(home, w)
    _held_job(home, w)
    start = NOW - timedelta(hours=3)
    home._host_rec["stuck_open"] = {KEY: {"at": _z(start), "repo": "fx"}}
    return start


@pytest.mark.integration
@pytest.mark.parametrize(
    "kw",
    [
        {"kind": "steer", "from_": "ao-someone-else"},
        {"kind": "steer", "paused_at": _z(NOW)},
        {"about": "td-7"},
    ],
    ids=["a-steer-from-anyone", "a-paused-steer", "lower-case-ref"],
)
async def test_the_tick_mutes_on_a_steer_and_a_paused_steer(home, kw):
    start = _muted_home(home, member("w", state="limited"))
    home.person_inbox.append(person_ask("m-k", **kw))
    try:
        await home._stuck_pass(NOW)
        assert "stuck" not in home._host_rec
        assert home._host_rec["stuck_open"][KEY] == {"at": _z(start), "repo": "fx", "asked": True}
    finally:
        home.person_inbox[:] = [e for e in home.person_inbox if e.id != "m-k"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "kw",
    [{"repo": None}, {"snoozed_for": "m-h"}, {"snoozed_until": _z(NOW + timedelta(hours=1))}],
    ids=["no-envelope-repo", "a-look-with-a-reviewer", "snoozed"],
)
async def test_the_tick_mutes_nothing_for_these(home, kw):
    _muted_home(home, member("w", state="limited"))
    home.person_inbox.append(person_ask("m-k", **kw))
    try:
        await home._stuck_pass(NOW)
        assert KEY in home._host_rec["stuck"] and "asked" not in home._host_rec["stuck_open"][KEY]
    finally:
        home.person_inbox[:] = [e for e in home.person_inbox if e.id != "m-k"]


@pytest.mark.integration
async def test_an_unreadable_snooze_mutes_and_a_snooze_clocks_the_line_until_it_ends(home):
    _muted_home(home, member("w", state="limited"))
    q = person_ask("m-k", snoozed_until="not a time")
    home.person_inbox.append(q)
    try:
        await home._stuck_pass(NOW)
        assert "stuck" not in home._host_rec, "an unreadable snooze is read as not snoozed: it mutes"
        t1 = NOW + timedelta(minutes=5)
        q.snoozed_until = _z(t1 + timedelta(hours=4))
        await home._stuck_pass(t1)
        assert home._host_rec["stuck_open"][KEY] == {"at": _z(t1), "repo": "fx"}, "the snooze clocks it from then"
        assert "stuck" not in home._host_rec, "not stuck at once"
        await home._stuck_pass(t1 + OWAIT + timedelta(minutes=1))
        assert home._host_rec["stuck"][KEY]["since"] == _z(t1), "stuck one wait after the snooze"
        q.snoozed_until = None  # a *now* press ends it
        await home._stuck_pass(t1 + OWAIT + timedelta(minutes=2))
        assert "stuck" not in home._host_rec and home._host_rec["stuck_open"][KEY]["asked"] is True, "muted again"
    finally:
        home.person_inbox[:] = [e for e in home.person_inbox if e.id != "m-k"]


@pytest.mark.integration
@pytest.mark.parametrize("reason", ["withdrawn", "expired"])
async def test_a_withdrawn_ask_or_a_lapsed_steer_clocks_the_line_from_its_close(home, reason):
    _muted_home(home, member("w", state="limited"))
    q = person_ask("m-k", kind="steer" if reason == "expired" else "ask")
    home.person_inbox.append(q)
    try:
        await home._stuck_pass(NOW)
        q.closed_reason = reason
        t1 = NOW + timedelta(minutes=20)
        await home._stuck_pass(t1)
        assert home._host_rec["stuck_open"][KEY] == {"at": _z(t1), "repo": "fx"} and "stuck" not in home._host_rec
        await home._stuck_pass(t1 + OWAIT + timedelta(minutes=1))
        assert home._host_rec["stuck"][KEY]["since"] == _z(t1)
    finally:
        home.person_inbox[:] = [e for e in home.person_inbox if e.id != "m-k"]


@pytest.mark.integration
async def test_an_answer_while_unread_is_clocked_from_the_first_good_read_and_a_drop_with_it_moves_at_once(home):
    claim = NOW - timedelta(hours=1)
    w = member("w", state="limited", progress=[claimed(KEY, claim)])
    put(home, w)
    stored = {"at": _z(claim), "repo": "fx", "holder": True, "asked": True}
    home._host_rec["stuck_open"] = {KEY: dict(stored)}  # a restart with both markers set
    q = person_ask("m-k")
    home.person_inbox.append(q)
    try:
        await home._stuck_pass(NOW)
        assert home._host_rec["stuck_open"][KEY] == stored, "both markers kept, at unmoved"
        q.closed_reason = "replied"
        w.progress = []  # the holder drops on the answer's tick
        good = home._repos
        home._repos = {}
        await home._stuck_pass(NOW + timedelta(minutes=5))
        assert home._host_rec["stuck_open"][KEY] == stored, "unread: as stored"
        home._repos = good
        t2 = NOW + timedelta(minutes=10)
        await home._stuck_pass(t2)
        assert home._host_rec["stuck_open"][KEY] == {"at": _z(t2), "repo": "fx"}, "once, at the first good read"
    finally:
        home.person_inbox[:] = [e for e in home.person_inbox if e.id != "m-k"]


@pytest.mark.integration
async def test_a_registry_name_unlike_its_directory_mutes_that_repos_line(home):
    home._repos = {ROOT: {**board(), "name": "reg-name"}}
    _muted_home(home, member("w", state="limited"))
    home.person_inbox.append(person_ask("m-k", repo="reg-name"))
    try:
        await home._stuck_pass(NOW)
        assert "stuck" not in home._host_rec and home._host_rec["stuck_open"][KEY]["asked"] is True
        assert home._host_rec["stuck_open"][KEY]["repo"] == "fx", "the entry names the root's own name"
        home.person_inbox[:] = [e for e in home.person_inbox if e.id != "m-k"]
        await home._stuck_pass(NOW + timedelta(minutes=1))  # the answer: clocked from here
        await home._stuck_pass(NOW + OWAIT + timedelta(minutes=2))
        assert home._host_rec["stuck"][KEY]["repo"] == "fx", "read, not dropped as off the roster"
    finally:
        home.person_inbox[:] = [e for e in home.person_inbox if e.id != "m-k"]


@pytest.mark.first_shape
@pytest.mark.integration
async def test_a_team_held_early_waits_and_its_flip_is_pushed(home):
    done = {"at": _z(NOW)}
    put(home, member("a", "exited", out_of_work=done, lane_seen={"ids": []}))
    started = NOW - timedelta(minutes=20)
    mark = {"members": {"a": [KEY]}, "held": {"why": "early", "started": _z(started)}}
    home._host_rec["teams"] = {"beta": {"work_waiting": mark}}
    home._host_rec["stuck_open"] = {KEY: {"at": _z(NOW - timedelta(hours=3)), "repo": "fx"}}
    try:
        await home._stuck_pass(NOW)
        assert home._host_rec["stuck"][KEY]["reason"]["held"]["why"] == "early"
        assert (await home.rpc_host())["stuck"][KEY]["waiting_until"] == _z(started + timedelta(minutes=30))
        pushes = []
        real = home._push_changes

        async def counted():
            pushes.append(1)
            await real()

        home._push_changes = counted
        await home._stuck_pass(started + timedelta(minutes=31))  # its instant passed: a need again, nothing stored
        assert "waiting_until" not in (await home.rpc_host())["stuck"][KEY] and pushes == [1], "the flip is pushed"
    finally:
        home._host_rec.pop("teams", None)
        home.__dict__.pop("_push_changes", None)


@pytest.mark.integration
async def test_an_ask_to_a_seat_limited_with_a_near_reset_serves_waiting_until(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        rv, w = await _seat_and_worker(person, tmp_path)
        async with LocalClient(caller=w) as c:
            got = await c.call("msg", to=rv, text="which test?", kind="ask", about="TD-9")
        mid = got["entry"]["id"]
        later = (datetime.now(UTC) + WAIT + timedelta(minutes=1)).replace(microsecond=0)
        seat = agent.sessions[rv]
        seat.state, seat.limited_reset = "limited", _z(later + timedelta(minutes=10))
        await agent._stuck_pass(later)
        assert (await agent.rpc_host())["stuck"][f"ask:{mid}"]["waiting_until"] == seat.limited_reset
        seat.limited_reset = _z(later + WAIT + timedelta(minutes=5))
        await agent._stuck_pass(later)
        assert "waiting_until" not in (await agent.rpc_host())["stuck"][f"ask:{mid}"], "further than the ask's wait"


# -- a send that did not land (TD-1498) --------------------------------------------------------------------------


def _mark(home_dir, sid: str, verb: str, at: str):
    d = home_dir / "missed"
    d.mkdir(exist_ok=True)
    f = d / f"{sid}-{at.replace('-', '').replace(':', '')}.json"
    f.write_text(f'{{"at": "{at}", "verb": "{verb}"}}')
    return f


@pytest.mark.integration
async def test_a_missed_mark_brings_its_session_a_note_and_is_deleted(agent):
    from sessionorc import paths

    await park_ticks(agent)
    home = paths.home()
    w = rec("w", state="idle")
    put(agent, w)
    a = _mark(home, "ao-w", "msg", "2026-11-11T10:00:00Z")
    b = _mark(home, "ao-w", "td add", "2026-11-11T10:01:00Z")
    bad = home / "missed" / "ao-w-broken.json"
    bad.write_text('{"at": "2026-11')  # half a file: left for the next tick
    await agent._missed_pass()
    (note,) = [e for e in w.inbox if e.from_ == models.SYSTEM]
    assert "when you ran `ao msg` at 2026-11-11T10:00:00Z" in note.text
    assert "`ao td add` at 2026-11-11T10:01:00Z" in note.text and "run it again if it did not" in note.text
    assert not a.exists() and not b.exists() and bad.exists()
    assert not [e for e in agent.person_inbox if "did not land" in e.text], "a live session: the person is not told"
    c = _mark(home, "ao-w", "progress", "2026-11-11T10:05:00Z")  # written between two later ticks
    await agent.tick()  # the tick itself reads it
    # the tick reaps the record, which has no pane: the miss is told to the person instead, as it ended
    now_w = agent._graph()["ao-w"]
    told = [*now_w.inbox, *agent.person_inbox]
    assert not c.exists() and any("10:05:00Z" in e.text for e in told), "the tick itself read the mark"
    bad.unlink()


@pytest.mark.integration
async def test_a_mark_for_an_empty_seat_waits_in_its_mailbox_and_tells_the_person(agent):
    from sessionorc import paths

    await park_ticks(agent)
    seat = rec("rv", state="exited", seat={"trigger": "asks"})
    put(agent, seat)
    _mark(paths.home(), "ao-rv", "msg", "2026-11-11T10:00:00Z")
    _mark(paths.home(), "ao-gone", "doing", "2026-11-11T10:02:00Z")
    await agent._missed_pass()
    assert [e for e in seat.inbox if e.from_ == models.SYSTEM], "the empty seat's note waits for its fill"
    told = [e.text for e in agent.person_inbox if "did not land" in e.text]
    assert "a send from rv at 2026-11-11T10:00:00Z did not land and no session is left to run it again" in told
    assert any("ao-gone at 2026-11-11T10:02:00Z" in t for t in told), "no record at all: the person"
    assert not list((paths.home() / "missed").glob("*.json"))


class _Mux:
    """A node's link to its home: what `missed` it was sent, and what it answers."""

    def __init__(self, fails: Exception | None = None):
        self.sent: list[dict] = []
        self.fails = fails

    async def request(self, method, timeout=None, **params):
        if self.fails is not None:
            raise self.fails
        self.sent.append({"method": method, **params})
        return {"noted": len(params.get("marks") or [])}


@pytest.mark.integration
async def test_a_nodes_marks_go_to_the_home_and_are_deleted_once_taken(agent, monkeypatch):
    """A node's records hold no mail (§6 rule 13, TD-1498): its tick sends its marks to the home as `missed`,
    `{id, at, verb}` each and nothing more, and deletes them once taken; no link, or a home that refuses, leaves
    them for the next tick, and nothing is noted at the node."""
    from sessionorc import link, paths

    await park_ticks(agent)
    monkeypatch.setattr(agent, "mode", "node")
    w = rec("w", state="idle")
    put(agent, w)
    a = _mark(paths.home(), "ao-w", "msg", "2026-11-11T10:00:00Z")
    agent._home_mux = None
    await agent._missed_pass()
    assert a.exists(), "no link: kept for the next tick"
    agent._home_mux = _Mux(fails=link.LinkError("unknown link method 'missed'"))
    await agent._missed_pass()
    assert a.exists(), "a home that refuses: kept"
    agent._home_mux = mux = _Mux()
    await agent._missed_pass()
    assert mux.sent == [{"method": "missed", "marks": [{"id": "ao-w", "at": "2026-11-11T10:00:00Z", "verb": "msg"}]}]
    assert not a.exists(), "taken: deleted"
    # a mark the home would refuse (an address for an id) is never sent and never holds the rest back
    odd = _mark(paths.home(), "ao-w@else", "msg", "2026-11-11T10:03:00Z")
    c = _mark(paths.home(), "ao-w", "doing", "2026-11-11T10:04:00Z")
    await agent._missed_pass()
    assert mux.sent[-1]["marks"] == [{"id": "ao-w", "at": "2026-11-11T10:04:00Z", "verb": "doing"}]
    assert not odd.exists() and not c.exists()
    assert not [e for e in w.inbox if e.from_ == models.SYSTEM] and not agent.person_inbox, "the home notes it"
    agent._home_mux = None


@pytest.mark.integration
async def test_the_home_notes_a_nodes_marks_on_its_own_records_alone(agent):
    """The home takes a node's `missed` (§6 rule 13, TD-1498): each id read as the link's host's record, noted as
    the home's own marks are — a live record its note, no record the person's — and a mark that is not three
    strings, or names another host, refused whole."""
    from sessionorc import link

    await park_ticks(agent)
    w = rec("w", state="idle", host="laptop")
    agent.remote["laptop"] = {"ao-w": w}
    here = rec("w", state="idle")
    put(agent, here)  # the home's own record of the same bare id is not the node's
    got = await agent._take_missed(
        "laptop",
        {
            "marks": [
                {"id": "ao-w", "at": "2026-11-11T10:00:00Z", "verb": "msg"},
                {"id": "ao-gone", "at": "2026-11-11T10:02:00Z", "verb": "doing"},
            ]
        },
    )
    assert got == {"noted": 2}
    (note,) = [e for e in w.inbox if e.from_ == models.SYSTEM]
    assert "when you ran `ao msg` at 2026-11-11T10:00:00Z" in note.text
    assert not [e for e in here.inbox if e.from_ == models.SYSTEM], "the home's own ao-w is another record"
    told = [e.text for e in agent.person_inbox if "did not land" in e.text]
    assert told == ["a send from ao-gone at 2026-11-11T10:02:00Z did not land and no session is left to run it again"]
    for bad in ([{"id": "ao-w", "at": "t"}], [{"id": "ao-w@home", "at": "t", "verb": "msg"}], "x", [["ao-w"]]):
        with pytest.raises(link.LinkError):
            await agent._take_missed("laptop", {"marks": bad})
    assert len([e for e in w.inbox if e.from_ == models.SYSTEM]) == 1, "a refused batch notes nothing"


# -- an open pull request, after the cut-over (§6 rule 13, TD-3152) -------------------------------------------------

HOUR = timedelta(hours=1)
ORDER_WAIT, PR_WAIT = mail.STUCK_ORDER_AFTER, mail.STUCK_PR_AFTER


def pr(n: int = 5, ago: timedelta = timedelta(days=3), **kw) -> dict:
    """An open pull request's row as the home's reading keeps it, last touched `ago`."""
    base = {"number": n, "state": "open", "title": "a change", "branch": f"b-{n}", "draft": False, "fork": False}
    return {**base, "updated": _z(NOW - ago), **kw}


def prs(home, *rows: dict, waits: dict | None = None, entries=(), items=(), orders=(), root: str = ROOT) -> dict:
    """The cut-over made, and one repo's reading of `rows`, its boards and its ledger read, with what the stage pass
    left of their work (`waits`)."""
    home._first_shape_off = True
    name = root.rpartition("/")[2]
    reading = {
        "name": name,
        "root": root,
        "boards": {"boards": [{"fetch_case": "current", "items": list(items), "carried": []}]},
        "work_orders": {"orders": []},
        "prs": {"open": list(rows), "recent": []},
        "pr_orders": {"orders": list(orders)},
        "ledger": {"entries": list(entries)},
    }
    home._repos = {**(home._repos if root != ROOT else {}), root: reading}
    home._pr_waits = {**getattr(home, "_pr_waits", {}), name: {str(k): v for k, v in (waits or {}).items()}}
    return reading


def on(why: str, entry: str = "TD-7", stage: str = "build", at=(), **kw) -> dict:
    """What an open stage record that carries the pull request waits on, as `stage_job_tick.pr_waits` reads it."""
    return {"by": "stage", "why": why, "entry": entry, "stage": stage, "at": list(at), **kw}


async def read(home, now: datetime = NOW) -> dict:
    await home._stuck_pass(now)
    return home._host_rec.get("stuck") or {}


def words(stuck_: dict) -> list[str]:
    from shiftlead.ui.inbox import stuck_rows

    return [r["text"].partition(": ")[2] for r in stuck_rows(stuck_, now=NOW)]


async def ends(home, end, wait: timedelta = PR_WAIT, n: int = 5) -> None:
    """Left unread now (its clock kept, across a home restart), `end` ends that, and the pull request then has a whole
    `wait` from the first tick of it."""
    key = f"pr:fx#{n}"
    assert key not in await read(home)
    assert home._host_rec["stuck_open"][key]["asked"] is True
    home._host_rec = HostStore().load()
    assert home._host_rec["stuck_open"][key]["asked"] is True, "kept over a home restart"
    end()
    over = NOW + HOUR
    assert key not in await read(home, over)
    assert home._host_rec["stuck_open"][key] == {"at": _z(over), "repo": "fx"}
    home._host_rec = HostStore().load()
    assert key not in await read(home, over + wait)
    got = (await read(home, over + wait + timedelta(minutes=1)))[key]
    assert got["since"] == _z(over)


async def test_a_carried_pull_request_whose_team_is_stopped_and_one_waiting_for_parts_read_their_reason(home):
    put(home)
    prs(home, pr(5, ago=2 * HOUR), pr(6, ago=2 * HOUR), waits={5: on("stopped", team="t"), 6: on("parts", "TD-8")})
    got = await read(home)
    assert got["pr:fx#5"] == {
        "since": _z(NOW - 2 * HOUR),
        "reason": {"state": "job", "why": "stopped", "team": "t"},
        "repo": "fx",
        "pr": 5,
        "entry": "TD-7",
        "stage": "build",
    }
    assert words(got) == [
        "fx's PR #5 (TD-7, build) — t is not started",
        "fx's PR #6 (TD-8, build) — TD-8 waits for its parts, and nothing takes its pull request",
    ]
    prs(home, pr(5, ago=ORDER_WAIT - timedelta(minutes=1)), waits={5: on("stopped", team="t")})
    assert await read(home) == {}, "inside the wait"


async def test_one_nobody_carries_or_holds_reads_stuck_after_a_day_untouched(home):
    put(home)
    prs(home, pr(5, ago=PR_WAIT - HOUR))
    assert await read(home) == {}
    prs(home, pr(5, ago=PR_WAIT + HOUR))
    got = await read(home)
    assert got["pr:fx#5"]["reason"] == {"state": "pr", "why": "nobody"} and "actor" not in got["pr:fx#5"]
    assert words(got) == ["fx's PR #5 — no session holds it and no flow carries it"]


async def test_two_repos_pull_requests_of_one_number_are_two_entries(home):
    put(home)
    prs(home, pr(5))
    prs(home, pr(5), root="/repos/other")
    got = await read(home)
    assert sorted(got) == ["pr:fx#5", "pr:other#5"]
    assert [w.partition(" —")[0] for w in words(got)] == ["fx's PR #5", "other's PR #5"]


@pytest.mark.parametrize(
    "kw",
    [
        {"progress": [models.ProgressEntry(ref="TD-007", status="claimed", at=_z(NOW - 40 * HOUR), pr=5)]},
        {"git": {"branch": "b-5"}},
    ],
    ids=["opened under its entry's claim", "on its branch"],
)
async def test_an_uncarried_one_is_read_against_the_live_session_that_holds_it(home, kw):
    put(home, member("w", "working", **kw))
    prs(home, pr(5))
    assert await read(home) == {}, "its holder acts"
    put(home, member("w", **kw))
    got = (await read(home))["pr:fx#5"]
    assert got["actor"]["id"] == "ao-w" and got["reason"]["state"] == "idle"
    assert got["since"] == _z(NOW - (40 * HOUR if "progress" in kw else timedelta(days=3)))


async def test_one_only_the_persons_own_live_session_holds_is_never_stuck(home):
    mine = member("me", team=None, unattended=False, supervised=False, by_person=True, git={"branch": "b-5"})
    mine.lane = []
    put(home, mine)
    prs(home, pr(5))
    assert await read(home) == {}
    prs(home, pr(5), waits={5: on("next")})
    assert await read(home) == {}, "a carried one too"


def ahead(*names: str) -> list[dict]:
    return [{"holder": f"ao-{n}", "entry": f"TD-{i + 20}", "pr": i + 20} for i, n in enumerate(names)]


@pytest.mark.parametrize(
    "wait",
    [on("queued", holders=ahead("a", "b")), {"why": "queued", "offer": "TD-9", "holders": ahead("a", "b")}],
    ids=["carried", "a pickable entry's, uncarried"],
)
async def test_one_waiting_for_a_place_is_read_against_the_sessions_ahead(home, wait):
    carried = "by" in wait
    after = ORDER_WAIT if carried else PR_WAIT
    put(home, member("a"), member("b", "working"))
    prs(home, pr(5), waits={5: wait})
    await read(home, NOW - timedelta(days=2))
    assert await read(home) == {}, "one ahead works, however long it has queued"
    assert home._host_rec["stuck_open"]["pr:fx#5"]["asked"] is True
    idle = NOW - after - HOUR
    put(home, member("a", since=_z(idle)), member("b", since=_z(idle)))
    got = await read(home)
    assert got["pr:fx#5"]["queued"] is True and got["pr:fx#5"]["actor"] == {
        "id": "ao-a", "host": home.host, "name": "a", "more": 1,
    }  # fmt: skip
    (text,) = words(got)
    assert "— it waits for a place, and a has been idle since " in text and "with it open" not in text
    put(home, member("a", since=_z(idle)), member("b", since=_z(NOW - after + HOUR / 2)))
    assert await read(home) == {}, "one idle for less than the wait, though it has queued for hours"


async def test_a_session_ahead_with_its_own_question_open_counts_as_acting(home):
    a = member("a", since=_z(NOW - 9 * HOUR))
    put(home, a)
    prs(home, pr(5), waits={5: on("queued", holders=ahead("a"))})
    await read(home, NOW - timedelta(days=1))
    assert "pr:fx#5" in await read(home)
    for about in ("TD-20", "#20", "pr:20"):
        a.outbox = [ask("m-a", about=about, at=_z(NOW))]
        assert await read(home) == {}, about
    a.outbox = [ask("m-a", about="TD-99", at=_z(NOW))]
    assert "pr:fx#5" in await read(home)


async def test_a_red_one_behind_the_seats_running_job_reads_that_session(home):
    wait = {"by": "job", "why": "queued", "at": [], "holders": [{"holder": "ao-job", "pr": 4}]}
    for w in (wait, {k: v for k, v in wait.items() if k != "by"}):
        home._host_rec.pop("stuck_open", None)
        put(home, member("job", "working"))
        prs(home, pr(5), waits={5: w})
        await read(home, NOW - timedelta(days=2))
        assert await read(home) == {}
        put(home, member("job", "limited", since=_z(NOW - 30 * HOUR)))
        got = (await read(home))["pr:fx#5"]
        assert got["actor"]["id"] == "ao-job" and got["reason"]["state"] == "limited"


@pytest.mark.parametrize("wait", [on("room"), {"by": "job", "why": "room", "at": []}], ids=["stage record", "job"])
async def test_one_behind_a_start_held_for_room_is_not_read_and_has_a_whole_wait_after(home, wait):
    put(home)
    prs(home, pr(5), waits={5: wait})
    await ends(home, lambda: home._pr_waits["fx"].update({"5": {**wait, "why": "next"}}), ORDER_WAIT)


async def test_when_the_place_comes_free_it_has_a_whole_wait_before_the_home_has_not_offered(home):
    put(home, member("a", "working"))
    prs(home, pr(5), waits={5: on("queued", holders=ahead("a"))})
    await ends(home, lambda: home._pr_waits["fx"].update({"5": on("next")}), ORDER_WAIT)
    assert words(home._host_rec["stuck"]) == ["fx's PR #5 (TD-7, build) — the home has not offered TD-7's build"]


async def test_an_audits_filing_reads_merging_and_its_fix_the_runs_holder(home):
    put(home, member("aud"))
    prs(
        home,
        pr(5),
        pr(6),
        waits={
            5: {"by": "audit", "why": "merging", "at": [_z(NOW - 2 * HOUR)]},
            6: {"by": "audit", "why": "held", "holder": "ao-aud", "ref": "audit:t/docs", "at": [_z(NOW - 2 * HOUR)]},
        },
    )
    got = await read(home)
    assert got["pr:fx#5"]["reason"] == {"state": "job", "why": "merging"}
    assert got["pr:fx#5"]["since"] == _z(NOW - 2 * HOUR), "its own instants clock it"
    assert got["pr:fx#6"]["actor"]["id"] == "ao-aud"


async def test_a_push_a_move_and_an_offer_each_start_the_wait_again(home):
    w = member("w")
    put(home, w)
    prs(home, pr(5), waits={5: on("next")})
    assert "pr:fx#5" in await read(home)
    prs(home, pr(5, ago=HOUR / 2), waits={5: on("next")})
    assert await read(home) == {}, "a push or a comment"
    prs(home, pr(5), waits={5: on("next", at=[_z(NOW - 9 * HOUR), _z(NOW - HOUR / 2)])})
    assert await read(home) == {}, "a move of its record"
    offered = on("held", holder="ao-w", ref="TD-7")
    prs(home, pr(5), waits={5: offered})
    w.progress = [claimed("TD-007", NOW - HOUR / 2)]
    assert await read(home) == {}, "a holder freshly offered one untouched for hours, and idle"
    got = (await read(home, NOW + ORDER_WAIT - HOUR / 2 + timedelta(minutes=1)))["pr:fx#5"]
    assert got["actor"]["id"] == "ao-w" and got["since"] == _z(NOW - HOUR / 2)


async def test_an_idle_sessions_old_claim_never_replaces_the_records_own_reason(home):
    put(home, member("old", progress=[claimed("pr:5", NOW - 50 * HOUR)]))
    prs(home, pr(5), waits={5: on("stopped", team="t")})
    got = (await read(home))["pr:fx#5"]
    assert got["reason"]["why"] == "stopped" and "actor" not in got


def test_a_derived_claim_never_clocks_a_pull_request():
    r = rec(progress=[claimed("pr:5", NOW - 2 * HOUR), claimed("pr:5", NOW), claimed("pr:6", NOW)])
    r.progress[1].source = "derived"
    assert stuck.pr_claim_at(r, 5) == NOW - 2 * HOUR


def item(**kw) -> dict:
    return {"kind": None, "decided": None, "context": "", "refs": [], "parts": [], "due": "2027-03-01", **kw}


def _asked(home, **kw):
    home.person_inbox = [person_ask(**{"about": "TD-7", **kw})]
    return lambda: home.person_inbox.clear()


@pytest.mark.parametrize("what", ["question", "gate", "context", "parts", "the pull request alone"])
async def test_one_whose_entry_is_the_persons_is_not_read_and_has_a_whole_day_once_it_ends(home, what):
    """The entry is the one its branch names, and a board item's `Due:` ahead does not matter."""
    put(home)
    row = pr(5, branch="td-7-thing")
    end = lambda: prs(home, row)  # noqa: E731
    if what == "question":
        prs(home, row)
        end = _asked(home)
    elif what == "gate":
        prs(home, row, entries=[{"id": "TD-7", "blocked_by": ["decision (Paul)"]}])
    else:
        over = {
            "context": {"context": "TD-7", "refs": ["TD-7"]},
            "parts": {"context": "TD-3", "parts": ["TD-7"], "kind": "decide"},
            "the pull request alone": {"context": "#5", "kind": "act"},
        }[what]
        prs(home, row, items=[item(**over)])
    await ends(home, end)


@pytest.mark.parametrize(
    "over",
    [
        {"kind": "watch", "context": "TD-7"},
        {"kind": "fyi", "context": "TD-7"},
        {"kind": "decide", "context": "TD-7", "decided": {"text": "keep"}},
        {"context": "elsewhere#TD-7"},
        {"context": "TD-3 and #5"},
    ],
    ids=["watch", "fyi", "decided", "another repo's entry", "an entry beside the pull request"],
)
async def test_a_board_item_that_does_not_leave_it_to_the_person(home, over):
    put(home)
    prs(home, pr(5, branch="td-7-thing"), items=[item(**over)])
    assert "pr:fx#5" in await read(home)


@pytest.mark.parametrize("kw", [{"about": "#5"}, {"about": "5"}, {"about": "pr:5"}, {"about": None, "pr": 5}])
async def test_one_that_names_no_entry_is_left_to_the_person_by_a_question_about_it_alone(home, kw):
    put(home)
    prs(home, pr(5))
    await ends(home, _asked(home, **kw))


@pytest.mark.parametrize(
    "kw",
    [
        {"about": "#5", "repo": "other"},
        {"about": "#5", "snoozed_until": _z(NOW + HOUR)},
        {"about": "pr:55"},
        {"about": "#5", "closed_reason": "replied"},
    ],
    ids=["another repo's", "snoozed", "another number", "closed"],
)
async def test_a_question_that_does_not_count_leaves_it_read(home, kw):
    put(home)
    prs(home, pr(5))
    _asked(home, **kw)
    assert "pr:fx#5" in await read(home)


@pytest.mark.parametrize("about", ["TD-7", "#5", "pr:5"])
async def test_a_carried_one_is_not_read_while_its_holders_own_question_is_open(home, about):
    w = member("w")
    w.outbox = [ask("m-q", to=("ao-tl",), about=about, at=_z(NOW - 9 * HOUR))]
    put(home, w)
    prs(home, pr(5), waits={5: on("held", holder="ao-w", ref="TD-7")})
    await ends(home, lambda: setattr(w.outbox[0], "closed_reason", "replied"), ORDER_WAIT)


THEIRS = {"author": "stranger", "outside": "author stranger is not the home's"}


@pytest.mark.parametrize("checks", ["red", "green"])
@pytest.mark.parametrize("team", ["beta", None], ids=["serviced", "no team"])
async def test_another_logins_is_never_read_until_it_is_handed_over(home, checks, team):
    put(home, member("w", "working", team=team))
    prs(home, pr(5, checks=checks, **THEIRS))
    await ends(home, lambda: prs(home, pr(5, checks=checks, author="stranger", handed=True)))


async def test_while_the_homes_login_is_unread_nothing_opens_or_drops_but_one_open_no_longer(home):
    put(home)
    prs(home, pr(5), pr(6))
    before = await read(home)
    assert sorted(before) == ["pr:fx#5", "pr:fx#6"]
    unread = {"outside": "the home's login is unread"}
    prs(home, pr(5, **unread), pr(7, **unread))
    assert await read(home, NOW + HOUR) == {"pr:fx#5": before["pr:fx#5"]}


RED = {"id": "pr:5", "pr": 5, "pr_order": True, "red_since": _z(NOW - 3 * HOUR)}


@pytest.mark.parametrize(
    "order",
    [RED, {**RED, "sync": True}, {**RED, "sweep": True}, {**RED, "handed": True}],
    ids=["red", "sync", "gate sweep's", "handed"],
)
@pytest.mark.parametrize("wait", [None, on("stopped", team="t")], ids=["uncarried", "carried"])
async def test_one_with_a_red_pr_row_has_no_stuck_row_and_the_row_and_the_rule_are_one_function(home, order, wait):
    from shiftlead.ui.inbox import red_pr_rows

    put(home)
    waits_ = {5: wait} if wait else None
    reading = prs(home, pr(5), orders=[order], waits=waits_)
    assert [r["n"] if "n" in r else r["pr"] for r in red_pr_rows({ROOT: reading}, [], now=NOW)] == [5]
    assert [o["pr"] for o in workorders.red_row_orders(reading, ROOT, [])] == [5]
    await ends(home, lambda: prs(home, pr(5), waits=waits_), ORDER_WAIT if wait else PR_WAIT)


async def test_a_green_one_one_not_yet_an_order_a_filing_one_and_a_serviced_repos_order_are_read(home):
    from shiftlead.ui.inbox import red_pr_rows

    put(home)
    prs(home, pr(5))  # green, or red for less than the hour: no order
    assert "pr:fx#5" in await read(home)
    reading = prs(home, pr(5), orders=[{**RED, "filing": True}])
    assert "pr:fx#5" in await read(home) and red_pr_rows({ROOT: reading}, [], now=NOW) == []
    w = member("w", "working")
    put(home, w)
    reading = prs(home, pr(5), orders=[RED], waits={5: {"why": "no_team"}})
    assert workorders.red_row_orders(reading, ROOT, [w]) == []
    assert red_pr_rows({ROOT: reading}, [w.to_dict()], now=NOW, cut_over=True) == []
    got = await read(home)
    assert words(got) == ["fx's PR #5 — no team of fx is started"], "there the order is the seat's"


async def test_one_a_standing_ci_spell_lists_is_not_read_held_or_not(home):
    item_ = {"repo": "fx", "root": ROOT, "pr": 5, "runs": []}
    spell = {"owner": "o", "since": _z(NOW), "clear": 0, "row": {"items": [item_, {**item_, "root": "/x", "pr": 6}]}}
    put(home, member("w", git={"branch": "b-5"}))
    prs(home, pr(5), pr(6))
    home._host_rec["ci_spells"] = {"o": spell}
    assert sorted(await read(home)) == ["pr:fx#6"], "another repo's number is none of this one's"
    await ends(home, lambda: home._host_rec.pop("ci_spells"))


async def test_an_answer_that_writes_nothing_on_the_record_gives_a_whole_wait(home):
    """*Try the merge again* sets `merging` with no row, and **Offer it again** only clears a job's wait."""
    for then in (on("merging"), {"by": "job", "why": "next", "seat": "unheld-pull-requests", "at": []}):
        home._host_rec = {"teams": {}}
        put(home)
        prs(home, pr(5), waits={5: {**then, "why": "person"}})
        await ends(home, lambda t=then: home._pr_waits["fx"].update({"5": t}), ORDER_WAIT)
    assert words(home._host_rec["stuck"]) == ["fx's PR #5 — unheld pull requests has not started on it"]


@pytest.mark.parametrize("unread", ["ledger", "no ledger", "boards", "fallback", "prs"])
async def test_a_repo_not_read_opens_and_drops_nothing_but_one_open_no_longer(home, unread):
    put(home)
    prs(home, pr(5), pr(6))
    before = await read(home)
    reading = prs(home, pr(5), pr(7))
    if unread == "ledger":
        reading["ledger"]["error"] = "x"
    elif unread == "no ledger":
        del reading["ledger"]
    elif unread == "boards":
        reading["boards"]["error"] = "x"
    elif unread == "fallback":
        reading["boards"]["boards"][0]["fetch_case"] = "skipped"
    else:
        reading["prs"]["error"] = "x"
    got = await read(home, NOW + HOUR)
    assert got == (before if unread == "prs" else {"pr:fx#5": before["pr:fx#5"]})


async def test_a_repo_off_the_roster_drops_and_one_the_stage_pass_has_not_read_reports_none(home, monkeypatch):
    put(home)
    prs(home, pr(5), pr(6, **THEIRS))
    assert "pr:fx#5" in await read(home)
    home._pr_waits = {}
    assert await read(home) == {} and "pr:fx#6" in home._host_rec["stuck_open"], "its clock is kept"
    monkeypatch.setattr(hosts.Host, "repos", lambda self: ["/repos/other"])
    await read(home)
    assert "stuck_open" not in home._host_rec


async def test_a_row_with_no_updated_opens_nothing_and_drops_nothing(home):
    put(home)
    prs(home, pr(5))
    before = await read(home)
    prs(home, pr(5, updated=None), pr(6, updated="soon"))
    assert await read(home, NOW + HOUR) == before


async def test_the_ones_that_are_never_read(home):
    put(home)
    waits_ = {7: {"why": "board"}, 8: on("person")}
    prs(home, pr(5, draft=True), pr(6, fork=True, author="x"), pr(7), pr(8), waits=waits_)
    assert await read(home) == {}
    reading = prs(home, pr(5))
    assert "pr:fx#5" in await read(home)
    reading["prs"]["open"][0]["draft"] = True
    assert await read(home) == {}, "one made a draft drops"
    reading["prs"]["open"][0]["draft"] = False
    reading["seams"] = {"serve": {"ok": False, "lacks": [{"key": "x", "words": "no ledger"}]}}
    assert await read(home) == {}, "an unserved repo's are the person's"


async def test_before_the_cut_over_none_is_read_and_a_stored_one_drops(home):
    put(home)
    prs(home, pr(5))
    assert await read(home)
    home._first_shape_off = False
    assert await read(home) == {}


@pytest.mark.unit
def test_the_host_store_keeps_a_pr_entry_with_its_repo_and_number():
    good = {"since": "T", "reason": {"state": "pr"}, "repo": "fx", "pr": 5}
    assert stuck.shape_ok("pr:fx#5", good)
    assert not stuck.shape_ok("pr:fx#5", {k: v for k, v in good.items() if k != "repo"})
    assert not stuck.shape_ok("pr:fx#5", {**good, "pr": "5"})
    assert stuck.open_shape_ok("pr:fx#5", {"at": _z(NOW), "repo": "fx", "asked": True})
    assert not stuck.open_shape_ok("pr:fx#5", {"at": _z(NOW)})


async def test_the_host_read_names_the_repo_as_its_reading_does(home):
    put(home)
    prs(home, pr(5))["name"] = "fx-registry"
    await read(home)
    assert (await home.rpc_host())["stuck"]["pr:fx#5"]["work"] == {"repo": "fx-registry"}
    assert "work" not in home._host_rec["stuck"]["pr:fx#5"], "never stored"


async def test_an_uncarried_one_whose_pickable_entry_the_home_has_not_offered_says_so(home):
    put(home)
    prs(home, pr(5, ago=PR_WAIT - HOUR), waits={5: {"why": "next", "offer": "TD-9"}})
    assert await read(home) == {}, "the uncarried one's own wait, a day"
    prs(home, pr(5), waits={5: {"why": "next", "offer": "TD-9"}})
    assert words(await read(home)) == ["fx's PR #5 — the home has not offered TD-9"]


async def test_an_uncarried_one_behind_a_start_held_for_room_is_not_read(home):
    put(home)
    wait = {"why": "room", "offer": "TD-9"}
    prs(home, pr(5), waits={5: wait})
    await ends(home, lambda: home._pr_waits["fx"].update({"5": {**wait, "why": "next"}}))


async def test_a_red_pr_row_snoozed_still_keeps_the_stuck_row_away(home):
    from shiftlead.ui.inbox import inbox_sections, red_pr_rows

    put(home)
    reading = prs(home, pr(5), orders=[RED])
    rows = red_pr_rows({ROOT: reading}, [], now=NOW)
    got = inbox_sections([], states=rows, attention_snoozed={"red_pr:fx:5|red_pr": "2099-01-01T00:00:00Z"})
    assert got["needs"] == [] and [e["row"] for e in got["snoozed"]] == ["red_pr"]
    assert await read(home) == {}, "the rule reads the order, never its row's snooze"


def lifts_reading(home, **seven) -> dict:
    """A repo with a lifts PR open past its hour, holding up TD-9 and TD-7, in that order in its body (design §4.4
    *The sweep's lifts land together*)."""
    row = pr(5, title="ledger: gate sweep — 2 gates lifted", branch="lifts/2026-11-10T0607Z")
    row["lifts"] = [{"id": "TD-9", "gate": "until 2026-11-05"}, {"id": "TD-7", "gate": "event (x-merged)"}]
    nine = {"id": "TD-9", "gates": {"until": ["2026-11-05"], "events": []}}
    entry = {"id": "TD-7", "gates": {"until": [], "events": [{"name": "x-merged"}]}, **seven}
    return prs(home, row, entries=[nine, entry])


def lifts_cards(*first_to_last: str) -> dict:
    """A queue reading whose cards are keyed in the order given."""
    from sessionorc.queue import qid

    ids = [qid("fx", t) for t in first_to_last]
    return {"cards": [{"id": q, "key": str(k), "top": {"qid": q}, "rows": []} for k, q in enumerate(ids)]}


@pytest.mark.parametrize("order", [("TD-7", "TD-9"), ("TD-9", "TD-7")], ids=["7-first", "9-first"])
async def test_a_serviced_repos_lifts_stuck_row_is_on_the_first_held_card_and_never_the_inboxs(home, order):
    """§6 rule 13: a team services the repo, so no Queue item is drawn, and the row is homed by what it holds up."""
    from sessionorc import queue as queue_mod
    from shiftlead.ui.inbox import inbox_sections, red_pr_rows, stuck_rows

    w = member("w", "working")
    put(home, w)
    home._queue = lifts_cards(*order)
    reading = lifts_reading(home)
    assert red_pr_rows({ROOT: reading}, [w.to_dict()], now=NOW, cut_over=True) == []
    got = await read(home)
    first, other = (queue_mod.qid("fx", t) for t in order)
    assert got["pr:fx#5"]["lifts_held"] == [first, other]
    index = queue_mod.card_index(home._queue)
    sections = inbox_sections([], now=NOW, states=stuck_rows(got, now=NOW), cards=index)
    [row] = [r for r in sections["needs"] if r.get("row") == "stuck"]
    assert (row["home"], row["on_card"]) == ("queue", first)


async def test_a_lifts_stuck_row_with_no_card_stays_in_the_inbox(home):
    from shiftlead.ui.inbox import inbox_sections, stuck_rows

    put(home, member("w", "working"))
    home._queue = None
    lifts_reading(home)
    got = await read(home)
    sections = inbox_sections([], now=NOW, states=stuck_rows(got, now=NOW), cards={})
    assert [r["home"] for r in sections["needs"] if r.get("row") == "stuck"] == ["inbox"]


@pytest.mark.parametrize("by", ["gate", "question"])
async def test_a_lifts_pr_is_left_to_the_person_by_its_first_held_entry(home, by):
    put(home, member("w", "working"))
    home._queue = lifts_cards("TD-7", "TD-9")
    lifts_reading(home, **({"blocked_by": ["decision (paul)"]} if by == "gate" else {}))
    if by == "question":
        home.person_inbox.append(person_ask("m-l", about="TD-7", repo="fx"))
    assert "pr:fx#5" not in await read(home)


async def test_one_whose_record_waits_on_a_date_is_not_read_and_has_a_whole_wait_once_it_comes(home):
    """§4.9c *An entry that waits is offered no session* (TD-3763): `pr_waits` reads it `gate`, team started or not."""
    home._host_rec = {"teams": {}}
    put(home)
    then = on("stopped", team="fx")
    gated = {**then, "why": "gate", "on": "until", "words": "TD-7 waits until 2027-01-01"}
    prs(home, pr(5), waits={5: gated})
    await ends(home, lambda: home._pr_waits["fx"].update({"5": then}), ORDER_WAIT)
