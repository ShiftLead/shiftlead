"""The doorbell rings a node's session through its node (design §4.4a, §4.10 *The doorbell*, TD-1051, built
by TD-1079): the home decides for every record whose link is up, keyed by its address and its stretch by
`since`; the node types the home's line under its own checks and answers `typed`, `busy` or `failed`; the
home weighs before the act and commits on `typed` alone, and judges the ring from its own record — the mail,
the wakes and the reads it holds (§4.10 *What survives a restart and a dropped link*, TD-2592)."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc import adapters, agent_common, link, mail
from sessionorc.agent_common import _Wait
from sessionorc.models import MailEntry, Session, now_iso

pytestmark = pytest.mark.integration

HOST = "laptop"
RID = "ao-w"
ADDR = f"{RID}@{HOST}"


def _iso(at: datetime) -> str:
    return at.isoformat(timespec="seconds").replace("+00:00", "Z")


class Node:
    """A fake link to `laptop`: each `ring` act answered by the next verdict queued (or raised)."""

    def __init__(self, rec: Session):
        self.rec, self.rings, self.verdicts, self.during = rec, [], [], None

    async def request(self, method, timeout=None, **params):
        if method != "act" or params.get("rpc") != "ring":
            return {}
        self.rings.append(params["params"])
        verdict = self.verdicts.pop(0) if self.verdicts else "typed"
        if self.during is not None:
            self.during()  # what happens at the home while the node types
        if isinstance(verdict, BaseException):
            raise verdict
        if verdict == "typed" and self.rec.doorbell_failed:
            self.rec.doorbell_failed = None  # the ring that lands clears it
        if verdict == "failed" and params["params"]["retry"]:
            self.rec.doorbell_failed = {"at": _iso(datetime.now(UTC)), "error": "prompt-stuck: still there"}
        return {"result": verdict, "record": self.rec.to_dict()}

    async def notify(self, method, **params):
        pass

    def close(self, why="closed"):
        pass


async def _ring(agent) -> None:
    agent._ring_doorbells()
    await asyncio.gather(*list(agent._ringing.values()))


def _mail(agent, n: int = 1, read_at: str | None = None) -> None:
    box = agent.remote[HOST][RID].inbox
    for _ in range(n):
        at = _iso(datetime.now(UTC))
        box.append(MailEntry(id=f"m-{len(box):04x}", from_="ao-lead", to=[ADDR], at=at, kind="note", text="x"))
        box[-1].read_at = read_at


def _report(agent, node: Node) -> None:
    agent._take_records(HOST, [node.rec.to_dict()], whole=False)


@contextlib.asynccontextmanager
async def _linked(agent):
    """A hook-confirmed idle claude-code record on `laptop`, its link up, and the tick parked."""
    await park_ticks(agent)
    since = _iso(datetime.now(UTC) - timedelta(minutes=1))
    rec = Session(id=RID, name="w", kind="interactive", adapter="claude-code", dir="/x/w", host=HOST, unattended=True)
    rec.state, rec.confidence, rec.since = "idle", "hook", since
    node = Node(rec)
    agent._link_muxes[HOST] = node
    agent.links[HOST] = {"up": True, "since": "t", "why": "linked"}
    _report(agent, node)
    try:
        yield node
    finally:
        agent._link_muxes.pop(HOST, None)


async def test_a_session_on_an_adapter_only_its_node_has_is_rung_through_it(agent):
    """§4.3 *An adapter this host does not have* (TD-3443): the home goes by the node's word, never its own adapters."""
    async with _linked(agent) as node:
        node.rec.adapter = "gone-tool"
        node.rec.adapter_missing = True
        agent.remote[HOST].pop(RID)  # a record keeps its adapter for life: this one is new to the home
        _report(agent, node)
        _mail(agent)
        await _ring(agent)
        assert node.rings == [], "the node has no such adapter either"
        missing = agent._view(agent.remote[HOST][RID])["read_when"]["note"]
        node.rec.adapter_missing = False
        _report(agent, node)
        assert agent._view(agent.remote[HOST][RID])["read_when"]["note"] != missing
        await _ring(agent)
        assert len(node.rings) == 1


async def test_a_node_record_is_rung_once_per_idle_stretch_with_the_homes_line(agent):
    async with _linked(agent) as node:
        _mail(agent)
        await _ring(agent)
        assert len(node.rings) == 1
        act = node.rings[0]
        assert (act["id"], act["retry"], act["since"]) == (RID, False, node.rec.since)
        assert act["line"] == mail.unread_line(1) and "token" not in act
        home = agent.remote[HOST][RID]
        assert [(w["cause"], w["charged"], w["via"]) for w in home.wakes] == [("mail", True, "doorbell")]
        # the same stretch: more mail rings nothing
        _mail(agent)
        await _ring(agent)
        assert len(node.rings) == 1
        # a report changing only `doorbell_failed` keeps the stretch
        node.rec.doorbell_failed = {"at": _iso(datetime.now(UTC)), "error": "x"}
        _report(agent, node)
        await _ring(agent)
        assert len(node.rings) == 1
        # a node state change is a new stretch: rung again, the count all the unread mail
        node.rec.since = _iso(datetime.now(UTC) + timedelta(seconds=5))
        node.rec.doorbell_failed = None
        _report(agent, node)
        await _ring(agent)
        assert len(node.rings) == 2 and node.rings[1]["line"] == mail.unread_line(2)


async def test_a_spent_budget_rings_nothing_on_a_node_and_an_uncharged_lapse_still_rings(agent, monkeypatch):
    """§4.10 *Metered*, §9 invariant 13: a node's record whose wake budget is spent is not routed a ring — no wake,
    no bell, the watermark kept — and a lapsed steer's note, whose wake is uncharged, still rings through the node,
    its wake recorded uncharged (TD-2799)."""
    async with _linked(agent) as node:
        monkeypatch.setattr(mail, "WAKE_BUDGET", 0)
        _mail(agent)
        home = agent.remote[HOST][RID]
        mark = home.mail_decided
        await _ring(agent)
        assert node.rings == [] and home.wakes == [] and ADDR not in agent._bells
        assert home.mail_decided == mark
        # a steer's lapse lands as an uncharged note: rung though the budget is spent
        home.inbox.append(
            MailEntry(id="m-lapse", from_="system", to=[ADDR], at=_iso(datetime.now(UTC)), kind="note", text="lapsed")
        )
        home.inbox[-1].uncharged = True
        await _ring(agent)
        assert len(node.rings) == 1 and node.rings[0]["line"] == mail.unread_line(2)
        assert [(w["charged"], w["covered"], w["via"]) for w in home.wakes] == [(False, 2, "doorbell")]
        assert home.mail_decided["id"] == "m-lapse"


async def test_busy_charges_nothing_and_is_looked_at_again(agent):
    async with _linked(agent) as node:
        _mail(agent)
        node.verdicts = ["busy"]
        await _ring(agent)
        assert len(node.rings) == 1 and agent.remote[HOST][RID].wakes == []
        assert ADDR not in agent._bells
        await _ring(agent)
        assert len(node.rings) == 2 and node.rings[1]["retry"] is False
        assert len(agent.remote[HOST][RID].wakes) == 1


async def test_a_failed_ring_is_retried_once_then_the_nodes_doorbell_failed_says_so(agent, monkeypatch):
    async with _linked(agent) as node:
        _mail(agent)
        node.verdicts = ["failed", "failed"]
        await _ring(agent)
        await _ring(agent)
        await _ring(agent)
        assert [r["retry"] for r in node.rings] == [False, True]
        home = agent.remote[HOST][RID]
        assert home.wakes == []  # a node's failed ring is not charged
        assert home.doorbell_failed and home.doorbell_failed["error"].startswith("prompt-stuck")
        _report(agent, node)  # inside `DOORBELL_RETRY` the node's `doorbell_failed` rings nothing more in the stretch
        await _ring(agent)
        assert len(node.rings) == 2
        said = mail.read_when(home, "note", datetime.now(UTC))
        assert said.startswith("lands; its doorbell failed at") and "rung" not in said
        assert "tried again every 5 minutes while it stays idle with that mail unread" in said
        # `DOORBELL_RETRY` after the home's own last try, with nothing new landing: one try more, which lands
        monkeypatch.setattr(agent_common, "DOORBELL_RETRY", 0.0)
        await _ring(agent)
        assert len(node.rings) == 3 and node.rings[2]["retry"] is True
        _report(agent, node)
        assert [(w["charged"], w["covered"]) for w in home.wakes] == [(True, 1)]
        assert home.doorbell_failed is None, "the ring that lands clears it"
        # an older stretch's failure does not stand in this one's
        home.doorbell_failed = {"at": _iso(datetime.now(UTC)), "error": "x"}
        home.since = _iso(datetime.now(UTC) + timedelta(minutes=1))
        assert mail.read_when(home, "note", datetime.now(UTC)).startswith("rung within a tick")


async def test_no_verdict_charges_and_writes_nothing_and_rings_again_once_the_link_is_up(agent):
    async with _linked(agent) as node:
        _mail(agent)
        node.verdicts = [link.LinkClosed("dropped")]
        await _ring(agent)
        home = agent.remote[HOST][RID]
        assert len(node.rings) == 1 and home.wakes == [] and ADDR not in agent._bells
        assert home.doorbell_failed is None
        del agent._link_muxes[HOST]  # the link down: nothing is rung, and the sentence is *unreachable*
        await _ring(agent)
        assert len(node.rings) == 1
        assert mail.read_when(home, "note", datetime.now(UTC), unreachable=True).startswith("lands at the home")
        agent._link_muxes[HOST] = node
        await _ring(agent)
        assert len(node.rings) == 2 and node.rings[1]["retry"] is False and len(home.wakes) == 1


async def test_a_node_that_does_not_know_the_ring_is_no_verdict_and_another_refusal_fails(agent):
    """TD-1095: a node on an older build refuses `ring` as an unknown act — no failure counted, no bell kept,
    rung again next tick and recorded once it answers `typed`; a refusal of any other kind still fails."""
    async with _linked(agent) as node:
        _mail(agent)
        node.verdicts = [link.LinkError(f"'ring'{link.UNKNOWN_ACT}")] * 3
        for _ in range(3):
            await _ring(agent)
        home = agent.remote[HOST][RID]
        assert len(node.rings) == 3 and [r["retry"] for r in node.rings] == [False] * 3
        assert home.wakes == [] and ADDR not in agent._bells and home.doorbell_failed is None
        await _ring(agent)  # re-provisioned: the ring lands and is recorded as before
        assert len(node.rings) == 4 and [(w["cause"], w["via"]) for w in home.wakes] == [("mail", "doorbell")]
        assert agent._bells[ADDR]["rung"] is True
        node.rec.since = _iso(datetime.now(UTC) + timedelta(seconds=5))  # a new stretch
        _report(agent, node)
        _mail(agent)
        node.verdicts = [link.LinkError("a ring types the unread line and nothing else")]
        await _ring(agent)
        assert agent._bells[ADDR]["failures"] == 1 and agent._bells[ADDR]["rung"] is False


async def test_a_record_blocked_in_a_forwarded_wait_is_not_rung(agent):
    async with _linked(agent) as node:
        _mail(agent)
        bare = _Wait(RID)  # a home session of the same bare id: not this record
        agent._waits.add(bare)
        forwarded = _Wait(ADDR)
        agent._waits.add(forwarded)
        try:
            await _ring(agent)
            assert node.rings == []
            agent._waits.discard(forwarded)
            await _ring(agent)
            assert len(node.rings) == 1
        finally:
            agent._waits.discard(bare)
            agent._waits.discard(forwarded)


async def test_a_lapsed_cache_on_a_node_is_rung_never_restarted(agent, monkeypatch):
    monkeypatch.setattr(agent_common, "cache_restarts", lambda s, now: True)

    async def never(*a, **kw):
        raise AssertionError("a node's record is never cache-restarted")

    monkeypatch.setattr(agent, "_cache_restart", never)
    async with _linked(agent) as node:
        _mail(agent)
        await _ring(agent)
        assert len(node.rings) == 1


@pytest.mark.parametrize("move", ["replaced", "forgotten"])
async def test_a_typed_ring_whose_record_moved_while_it_was_out_commits_nothing(agent, move):
    """A ring's `typed` is the record's it was weighed for (§4.10 *A ring counts once it is typed*, TD-2592, TD-2942):
    a record replaced at its address while the act was out takes no wake, and the store keeps the new record's file;
    one forgotten meanwhile, and adopted again from the node's reply, is a new record and takes none either."""
    async with _linked(agent) as node:
        _mail(agent)
        old = agent.remote[HOST][RID]
        new = Session.from_dict({**old.to_dict(), "dir": "/x/w2", "wakes": []})

        def moved() -> None:
            if move == "replaced":
                agent.remote[HOST][RID] = new
                agent._remote_store(HOST).save(new)
            else:
                agent._forget_remote(HOST, RID)

        node.during = moved
        await _ring(agent)
        assert len(node.rings) == 1
        assert old.wakes == [], "the superseded record is charged nothing"
        stored = agent._remote_store(HOST).load(RID)
        if move == "replaced":
            assert agent.remote[HOST][RID] is new and new.wakes == []
            assert stored is not None and stored.dir == "/x/w2" and stored.wakes == []
        else:
            again = agent.remote[HOST][RID]
            assert again is not old and again.wakes == []
            assert stored is not None and stored.wakes == []


async def test_a_node_record_is_judged_from_the_homes_record(agent):
    """The run is read at the home, which holds the node's record's mail, wakes and reads (§4.10, TD-2592): a read
    before the ring never ends it, a ring and two rings again answered with nothing read are three charged wakes,
    and the next weigh holds the bell, written on the home's copy."""
    async with _linked(agent) as node:
        before = _iso(datetime.now(UTC) - timedelta(seconds=30))
        _mail(agent, read_at=before)
        home = agent.remote[HOST][RID]
        home.last_read_at = before  # read before the ring: never ends the run
        _mail(agent)
        for k in range(3):
            node.rec.since = _iso(datetime.now(UTC) + timedelta(seconds=5 * (k + 1)))
            _report(agent, node)
            await _ring(agent)
        assert len(node.rings) == 3 and {r["line"] for r in node.rings} == {mail.unread_line(1)}
        assert [(w["charged"], w["covered"]) for w in home.wakes] == [(True, 1), (True, 0), (True, 0)]
        assert len(mail.doorbell_run(home)) == 3 and not home.doorbell_held
        node.rec.since = _iso(datetime.now(UTC) + timedelta(seconds=30))
        _report(agent, node)
        await _ring(agent)
        assert len(node.rings) == 3 and home.doorbell_held["rings"] == mail.DOORBELL_HELD


async def test_a_ring_answered_with_nothing_read_is_rung_again_with_no_new_mail(agent):
    """TD-1488 through a node: the ring's mail is still unread at the home, and the record's next stretch rings the
    same mail again though nothing rose past the watermark — the watermark stays put."""
    async with _linked(agent) as node:
        _mail(agent)
        await _ring(agent)
        decided = agent.remote[HOST][RID].mail_decided
        node.rec.since = _iso(datetime.now(UTC) + timedelta(seconds=5))
        _report(agent, node)
        await _ring(agent)
        assert len(node.rings) == 2 and node.rings[1]["line"] == mail.unread_line(1)
        home = agent.remote[HOST][RID]
        assert [(w["charged"], w["covered"]) for w in home.wakes] == [(True, 1), (True, 0)]
        assert home.mail_decided == decided


async def test_a_read_during_the_nodes_typing_is_judged_as_the_homes(agent):
    """A read at the home while the node types: a ring covering new mail is still charged once and the run ends;
    a ring again commits nothing, and the bell is quiet until new mail lands (§4.10, TD-2592)."""
    async with _linked(agent) as node:
        home = agent.remote[HOST][RID]

        def read() -> None:
            for e in home.inbox:
                e.read_at = e.read_at or now_iso()
            home.last_read_at = now_iso()

        _mail(agent)
        node.during = read
        await _ring(agent)
        assert [(w["charged"], w["covered"]) for w in home.wakes] == [(True, 1)]
        assert mail.doorbell_run(home) == [], "a read in the ring's own second ends the run"
        # a ring again whose typing saw a read: no wake, no charge
        node.during = None
        home.last_read_at = _iso(datetime.now(UTC) - timedelta(seconds=5))  # that read, seconds ago
        _mail(agent)
        node.rec.since = _iso(datetime.now(UTC) + timedelta(seconds=5))
        _report(agent, node)
        await _ring(agent)  # rings the new mail, read by nobody
        node.during = read
        node.rec.since = _iso(datetime.now(UTC) + timedelta(seconds=10))
        _report(agent, node)
        await _ring(agent)  # the ring again, read while it typed
        assert len(node.rings) == 3 and [w["covered"] for w in home.wakes] == [1, 1]
        node.during = None
        node.rec.since = _iso(datetime.now(UTC) + timedelta(seconds=15))
        _report(agent, node)
        await _ring(agent)
        assert len(node.rings) == 3, "nothing unread: nothing rings"


# -- the node's half: `_ring_here` and the stamps ------------------------------------------------


class _Composer:
    def __init__(self):
        self.left = ""

    def composer(self, tail):
        return self.left


@pytest.fixture
async def here(agent, monkeypatch):
    """A node-mode agent holding `ao-w`, its pane's composer and its typing faked."""
    await park_ticks(agent)
    agent.mode, agent.home = "node", "kmaster"
    fake = _Composer()
    real = adapters.get
    monkeypatch.setattr(adapters, "get", lambda name: fake if name == "fake" else real(name))
    monkeypatch.setattr(agent.tmux, "capture_tail", lambda *a, **kw: ["> "])
    typed: list[str] = []

    async def _type(sid, adapter, text, **kw):
        if fake.left == "stuck":
            raise agent_common.RpcError("prompt-stuck: still there")
        typed.append(text)

    monkeypatch.setattr(agent, "_type", _type)
    s = Session(id=RID, name="w", kind="interactive", adapter="fake", dir="/x/w", host=agent.host, unattended=True)
    s.state, s.confidence, s.since = "idle", "hook", "2026-10-26T10:00:00Z"
    agent.sessions[RID] = s
    try:
        yield agent, s, fake, typed
    finally:
        agent.sessions.pop(RID, None)
        agent.mode, agent.home = "home", agent.host


def _act(**kw):
    base = {"id": RID, "retry": False, "since": "2026-10-26T10:00:00Z", "line": mail.unread_line(2)}
    return {**base, **kw}


async def test_the_node_types_the_homes_line_and_records_nothing_of_the_ring(here):
    agent, s, fake, typed = here
    s.doorbell_failed = {"at": "2026-10-26T09:59:00Z", "error": "prompt-stuck"}
    got = await agent._ring_here(_act(token="t1"))  # an older home's token is ignored
    assert got["result"] == "typed" and typed == [mail.unread_line(2)]
    assert "ring_seen" not in got["record"] and got["record"]["doorbell_failed"] is None
    with pytest.raises(agent_common.RpcError):
        await agent._ring_here(_act(line="rm -rf / 2"))


async def test_the_node_answers_busy_and_failed_by_its_own_checks(here):
    agent, s, fake, typed = here
    assert (await agent._ring_here(_act(since="2026-10-26T09:00:00Z")))["result"] == "busy"  # the state moved
    fake.left = "half-typed"
    assert (await agent._ring_here(_act()))["result"] == "busy"  # someone's words
    assert s.doorbell_failed is None
    # a retry finding a line in the composer is the first try's: failed, and the node writes it
    assert (await agent._ring_here(_act(retry=True)))["result"] == "failed"
    assert s.doorbell_failed["error"].startswith("prompt-stuck")
    # a first try whose paste does not submit fails without writing
    s.doorbell_failed = None
    fake.left = ""
    real = fake.composer
    fake.composer = lambda tail: ""
    fake.left = "stuck"
    assert (await agent._ring_here(_act()))["result"] == "failed" and s.doorbell_failed is None
    fake.composer = real
    assert typed == []
    async with agent._typing[RID]:
        fake.left = ""
        assert (await agent._ring_here(_act()))["result"] == "busy"  # a send is typing


async def test_a_node_refuses_an_act_it_does_not_know_in_the_words_the_home_reads_as_no_verdict(here):
    agent, s, fake, typed = here
    with pytest.raises(link.LinkError) as refused:
        await agent._act({"rpc": "chime", "params": {"id": RID}})
    assert str(refused.value) == f"'chime'{link.UNKNOWN_ACT}"  # TD-1095: an older node's refusal of `ring` reads so


@pytest.mark.parametrize("move", ["since", "replaced"])
async def test_a_record_that_moves_while_the_screen_is_read_is_busy_and_nothing_is_typed(here, monkeypatch, move):
    """§4.10: the ring is *busy* when the record moved, and the doorbell rings only at a hook-confirmed idle. The
    node's second look, after the screen is read, catches a state change — or the record replaced — in that read
    (TD-2800)."""
    agent, s, fake, typed = here

    def capture(*a, **kw):
        if move == "since":
            s.state, s.since = "working", "2026-10-26T10:00:05Z"
        else:
            agent.sessions[RID] = Session(
                id=RID, name="w", kind="interactive", adapter="fake", dir="/x/w", host=agent.host, unattended=True
            )
        return ["> "]

    monkeypatch.setattr(agent.tmux, "capture_tail", capture)
    got = await agent._ring_here(_act())
    assert got["result"] == "busy" and typed == []
    assert s.doorbell_failed is None
