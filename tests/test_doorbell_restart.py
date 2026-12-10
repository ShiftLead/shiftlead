"""The doorbell survives a restart (design §4.10 *What survives a restart and a dropped link*, *A ring counts once
it is typed*, TD-2592, built by TD-2594): a ring is weighed, typed, and only then committed — its wake stamped
with the weigh's time, its charge, the watermark moved to the weigh's last entry and never past it — and what the
doorbell remembers (the ring again, the run, the hold) is read from the record: the doorbell wakes later than its
`last_read_at` and `wake_refilled_at`. Only the per-stretch throttle (`_bells`) is held in memory."""

from __future__ import annotations

import asyncio
import inspect
import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc import adapters, agent_common, mail
from sessionorc.client import LocalClient
from sessionorc.models import PERSON, MailEntry, Session, now_iso

pytestmark = pytest.mark.integration

SID = "ao-w"


def _iso(at: datetime) -> str:
    return at.isoformat(timespec="seconds").replace("+00:00", "Z")


class _Pane:
    """The fake pane's composer and typing: what was typed, how many tries, and what happens while it types."""

    def __init__(self):
        self.left, self.typed, self.tries, self.fail, self.during = "", [], 0, False, None

    def composer(self, tail):
        return self.left


@pytest.fixture
async def home(agent, monkeypatch):
    """A home agent holding a hook-idle unattended `ao-w` of a fake adapter, its composer and typing faked, the
    tick parked: every ring is the test's own."""
    await park_ticks(agent)
    pane = _Pane()
    real = adapters.get
    monkeypatch.setattr(adapters, "get", lambda name: pane if name == "fake" else real(name))
    monkeypatch.setattr(agent.tmux, "capture_tail", lambda *a, **kw: ["> "])

    async def _type(sid, adapter, text, **kw):
        pane.tries += 1
        if pane.during is not None:
            got = pane.during()
            if inspect.isawaitable(got):
                await got
        if pane.fail:
            raise agent_common.RpcError("prompt-stuck: still there")
        pane.typed.append(text)

    monkeypatch.setattr(agent, "_type", _type)
    s = Session(id=SID, name="w", kind="interactive", adapter="fake", dir="/x/w", host=agent.host, unattended=True)
    s.state, s.confidence, s.since = "idle", "hook", _iso(datetime.now(UTC))
    agent.sessions[SID] = s
    agent._save(s)
    try:
        yield agent, pane
    finally:
        agent.sessions.pop(SID, None)


def _rec(agent) -> Session:
    return agent.sessions[SID]


def _mail(agent, n: int = 1, *, from_: str = "ao-lead", at: str | None = None) -> None:
    box = _rec(agent).inbox
    for _ in range(n):
        box.append(MailEntry(id=f"m-{len(box):04x}", from_=from_, to=[SID], at=at or now_iso(), kind="note", text="x"))
    agent._save(_rec(agent))  # landed: on disk, as a send saves it


async def _ring(agent) -> None:
    agent._ring_doorbells()
    await asyncio.gather(*list(agent._ringing.values()))


def _stretch(agent) -> None:
    """A new idle stretch: the record's state moved and came back to idle."""
    _rec(agent).rev += 1


def _restart(agent) -> Session:
    """The host agent restarted: its memory gone, the record read again from disk."""
    agent._bells.clear()
    s = agent.store.load(SID)
    s.state, s.confidence = "idle", "hook"
    agent.sessions[SID] = s
    return s


def _wakes(agent) -> list[tuple[str, bool, int]]:
    return [(w["via"], w["charged"], w["covered"]) for w in _rec(agent).wakes]


async def _read(agent) -> None:
    async with LocalClient(caller=SID) as me:
        await me.call("inbox", unread=True)


async def test_a_ring_stopped_before_its_typing_or_its_commit_rings_the_same_mail_again_charged_once(home, monkeypatch):
    agent, pane = home
    _mail(agent)
    assert agent._weigh_ring(_rec(agent)) is not None
    assert _rec(agent).wakes == [] and _rec(agent).mail_decided is None, "the weigh writes nothing"
    _restart(agent)  # stopped between the weigh and the typing
    commit = agent._commit_ring
    monkeypatch.setattr(agent, "_commit_ring", lambda s, weighed: False)  # stopped between the typing and the commit
    await _ring(agent)
    assert pane.typed == [mail.unread_line(1)] and agent.store.load(SID).wakes == []
    monkeypatch.setattr(agent, "_commit_ring", commit)
    _restart(agent)
    await _ring(agent)
    assert pane.typed == [mail.unread_line(1)] * 2, "rung again: a repeat"
    assert _wakes(agent) == [("doorbell", True, 1)], "charged once"
    assert agent.store.load(SID).mail_decided == {"id": "m-0000", "at": _rec(agent).inbox[0].at}


async def test_mail_landing_while_the_line_types_is_left_for_the_next_ring(home):
    agent, pane = home
    _mail(agent)
    pane.during = lambda: _mail(agent)
    await _ring(agent)
    assert _wakes(agent) == [("doorbell", True, 1)]
    assert _rec(agent).mail_decided["id"] == "m-0000", "never past the weigh's last entry"
    assert [e.id for e in mail.undecided_mail(_rec(agent))] == ["m-0001"]
    pane.during = None
    _stretch(agent)
    await _ring(agent)
    assert pane.typed[-1] == mail.unread_line(2) and _wakes(agent)[-1] == ("doorbell", True, 1)


@pytest.mark.parametrize("answer", ["read", "refill"])
async def test_a_ring_again_whose_typing_saw_a_read_or_a_refill_commits_nothing(home, answer):
    agent, pane = home
    _mail(agent)
    await _ring(agent)
    _stretch(agent)
    assert mail.ring_again_due(_rec(agent))
    pane.during = (lambda: _read(agent)) if answer == "read" else (lambda: agent._refill(_rec(agent)))
    await _ring(agent)
    assert len(pane.typed) == 2
    assert _wakes(agent) == [("doorbell", True, 1)], "no wake and no charge for the answered ring again"
    assert mail.charged_wakes(_rec(agent), datetime.now(UTC)) == (1 if answer == "read" else 0)


async def test_a_wait_or_a_read_during_the_typing_leaves_one_charge(home):
    agent, pane = home
    _mail(agent)
    pane.during = lambda: agent._decide_wake(_rec(agent), member_change=False)  # what a `wait` records
    await _ring(agent)
    assert _wakes(agent) == [("wait", True, 1)], "the `wait` took the mail: the ring records nothing"
    # an `ao inbox` while the line types: the ring is charged once, and the read ends the run
    _mail(agent)
    _stretch(agent)
    pane.during = lambda: _read(agent)
    await _ring(agent)
    assert _wakes(agent) == [("wait", True, 1), ("doorbell", True, 1)]
    assert mail.doorbell_run(_rec(agent)) == [], "a read in the ring's own second ends the run"
    _stretch(agent)
    pane.during = None
    await _ring(agent)
    assert len(pane.typed) == 2, "read: nothing unread, nothing rung"


async def test_a_ring_and_two_rings_again_answered_unread_are_three_charges_and_the_next_weigh_holds(home):
    agent, pane = home
    _mail(agent)
    for _ in range(mail.DOORBELL_HELD):
        await _ring(agent)
        _stretch(agent)
    assert _wakes(agent) == [("doorbell", True, 1), ("doorbell", True, 0), ("doorbell", True, 0)]
    assert _rec(agent).mail_decided["id"] == "m-0000"
    await _ring(agent)
    assert len(pane.typed) == mail.DOORBELL_HELD
    held = agent.store.load(SID).doorbell_held
    assert held and held["rings"] == mail.DOORBELL_HELD, "the hold is written and saved"
    assert agent._bell_blocked(_rec(agent), datetime.now(UTC)) == "holding its mail unread"
    await _read(agent)  # a read lifts it
    assert _rec(agent).doorbell_held is None and _rec(agent).last_read_at


async def test_a_persons_message_rung_in_the_refills_own_second_and_answered_unread_rings_again(home):
    agent, pane = home
    _rec(agent).wake_refilled_at = datetime.now(UTC).replace(microsecond=0).isoformat(timespec="microseconds")
    _mail(agent, from_=PERSON)
    await _ring(agent)
    _stretch(agent)
    await _ring(agent)
    assert pane.typed == [mail.unread_line(1)] * 2 and _wakes(agent) == [("doorbell", True, 1), ("doorbell", True, 0)]


def test_times_are_read_parsed_a_read_to_its_second_and_a_refill_at_full_precision():
    s = Session(id=SID, name="w", kind="interactive", adapter="fake", dir="/x/w")
    s.last_read_at = "2026-12-01T10:00:00Z"
    assert not mail.after_read_and_refill(s, "2026-12-01T10:00:00.900000+00:00"), "a read in the ring's own second"
    assert mail.after_read_and_refill(s, "2026-12-01T10:00:01.000001+00:00")
    s.last_read_at, s.wake_refilled_at = None, "2026-12-01T10:00:00.200000+00:00"
    assert mail.after_read_and_refill(s, "2026-12-01T10:00:00.500000+00:00"), "a ring in the refill's second counts"
    assert not mail.after_read_and_refill(s, "2026-12-01T10:00:00.100000+00:00")
    # the newest ring by its time, never its place: a `wait`'s wake committed after a ring stamped earlier
    s.wake_refilled_at = None
    s.last_read_at = "2026-12-01T10:00:05Z"
    s.inbox = [MailEntry(id="m-1", from_="ao-lead", to=[SID], at="2026-12-01T09:59:00Z", kind="note", text="x")]
    s.mail_decided = {"id": "m-1", "at": "2026-12-01T09:59:00Z"}
    s.wakes = [
        {"at": "2026-12-01T10:00:09.000000+00:00", "via": "doorbell", "charged": True, "covered": 1},
        {"at": "2026-12-01T10:00:01.000000+00:00", "via": "doorbell", "charged": True, "covered": 0},
    ]
    assert mail.ring_again_due(s)
    assert len(mail.doorbell_run(s)) == 1


async def test_two_failed_tries_are_tried_again_after_the_retry_into_an_empty_composer_and_at_once_after_a_restart(
    home, monkeypatch
):
    agent, pane = home
    _mail(agent)
    pane.fail = True
    await _ring(agent)
    await _ring(agent)
    assert pane.tries == 2 and _rec(agent).doorbell_failed and _rec(agent).wakes == []
    await _ring(agent)
    assert pane.tries == 2, "inside `DOORBELL_RETRY`: nothing more in the stretch"
    monkeypatch.setattr(agent_common, "DOORBELL_RETRY", 0.0)
    pane.left = "[shiftlead] you have 1 unread messages — run ao inbox"  # the stuck line: never typed over
    await _ring(agent)
    assert pane.tries == 2 and _rec(agent).doorbell_failed
    pane.left, pane.fail = "", False
    await _ring(agent)  # nothing new landed: the same mail, tried again
    assert pane.typed == [mail.unread_line(1)] and _wakes(agent) == [("doorbell", True, 1)]
    assert _rec(agent).doorbell_failed is None, "cleared by the ring that lands"
    # a restart forgets the last try's time and tries at once
    monkeypatch.setattr(agent_common, "DOORBELL_RETRY", 300.0)
    _mail(agent)
    _stretch(agent)
    pane.fail = True
    await _ring(agent)
    await _ring(agent)
    await _ring(agent)
    assert pane.tries == 5 and _rec(agent).doorbell_failed
    _restart(agent)
    pane.fail = False
    await _ring(agent)
    assert pane.typed[-1] == mail.unread_line(2) and _rec(agent).doorbell_failed is None


async def test_a_restart_after_a_ring_answered_unread_rings_again_and_holds_after_the_run(home):
    agent, pane = home
    _mail(agent)
    await _ring(agent)
    for _ in range(mail.DOORBELL_HELD):
        _restart(agent)
        await _ring(agent)
    assert len(pane.typed) == mail.DOORBELL_HELD
    assert _rec(agent).doorbell_held["rings"] == mail.DOORBELL_HELD


def _write(agent, s: Session, *, drop: tuple[str, ...] = ()) -> None:
    d = s.to_dict()
    for k in drop:
        d.pop(k)
    agent.store.path(s.id).write_text(json.dumps(d), encoding="utf-8")


def _ago(**kw) -> str:
    return (datetime.now(UTC) - timedelta(**kw)).isoformat(timespec="microseconds")


def _rung_before(agent, *, rings: int, at: str) -> Session:
    """`ao-w` as the stored file holds it: one entry unread, covered by `rings` doorbell wakes."""
    s = _rec(agent)
    s.inbox = [MailEntry(id="m-0000", from_="ao-lead", to=[SID], at=_iso(datetime.now(UTC) - timedelta(hours=1)),
                         kind="note", text="x")]  # fmt: skip
    s.mail_decided = {"id": "m-0000", "at": s.inbox[0].at}
    s.wakes = [{"at": at, "cause": "mail", "charged": True, "covered": 1 if i == 0 else 0, "via": "doorbell"}
               for i in range(rings)]  # fmt: skip
    return s


async def test_a_record_of_the_older_build_is_seeded_at_load_and_never_held_for_its_old_rings(home):
    agent, pane = home
    _write(agent, _rung_before(agent, rings=3, at=_ago(minutes=10)), drop=("last_read_at",))
    s = _restart(agent)
    assert s.last_read_at, "seeded with the load's time"
    assert "last_read_at" in json.loads(agent.store.path(SID).read_text()), "and saved"
    await _ring(agent)
    assert pane.typed == [] and not s.doorbell_held, "its covered mail is not rung again, nor held"
    _mail(agent)
    await _ring(agent)
    assert pane.typed == [mail.unread_line(2)], "the next new mail rings it"
    # a key that is there, null, is kept: no second seed
    _rec(agent).last_read_at = None
    agent._save(_rec(agent))
    assert agent.store.load(SID).last_read_at is None


async def test_a_record_of_this_build_never_read_keeps_its_run_across_a_restart(home):
    agent, pane = home
    _write(agent, _rung_before(agent, rings=2, at=_ago(minutes=10)))  # `last_read_at: null` on the file
    _restart(agent)
    await _ring(agent)
    assert pane.typed == [mail.unread_line(1)] and len(_rec(agent).wakes) == 3
    _restart(agent)
    await _ring(agent)
    assert len(pane.typed) == 1 and _rec(agent).doorbell_held["rings"] == mail.DOORBELL_HELD


async def test_a_record_idle_past_retention_is_not_held_for_wakes_before_its_last_read(home):
    agent, pane = home
    s = _rung_before(agent, rings=3, at=_ago(hours=13))
    s.last_read_at = _iso(datetime.now(UTC) - timedelta(hours=12, minutes=30))  # its read entries pruned since
    await _ring(agent)
    assert pane.typed == [] and not s.doorbell_held
    _mail(agent)
    await _ring(agent)
    assert pane.typed == [mail.unread_line(2)]


async def test_a_resumed_record_keeps_last_read_at(home):
    agent, _ = home
    old = _rec(agent)
    old.last_read_at = "2026-12-01T10:00:00Z"
    new = Session(id="ao-w2", name="w2", kind="interactive", adapter="fake", dir="/x/w", host=agent.host)
    agent._move_mail(old, new)
    assert new.last_read_at == "2026-12-01T10:00:00Z"


async def test_last_read_at_is_the_homes_and_never_pushed_to_a_node():
    from sessionorc.agent_common import INTENT_FIELDS
    from sessionorc.models import GROWS, HOME_OWNED

    assert "last_read_at" in HOME_OWNED and "last_read_at" not in INTENT_FIELDS and "last_read_at" not in GROWS


async def test_mail_to_a_record_whose_brief_is_due_rings_nothing_until_the_brief_is_in(home):
    """§4.3 *No send until it is in* (TD-2798): the doorbell's line would take the brief's place as the pane's first
    prompt, so a hook-idle record with a brief neither sent nor given up on is not rung whatever lands; once the brief
    is in, the same mail rings."""
    agent, pane = home
    _rec(agent).first_prompt = "the brief"
    _mail(agent)
    assert agent._bell_blocked(_rec(agent), datetime.now(UTC)) == "its brief is not typed yet"
    await _ring(agent)
    assert pane.typed == [] and _rec(agent).wakes == [], "rung before the brief was typed"
    _rec(agent).first_prompt_sent_at = now_iso()
    _stretch(agent)
    await _ring(agent)
    assert pane.typed == [mail.unread_line(1)] and _wakes(agent) == [("doorbell", True, 1)]


@pytest.mark.parametrize("ends", ["typed", "failed"])
@pytest.mark.parametrize("meanwhile", ["forgotten", "superseded"])
async def test_a_record_forgotten_or_superseded_while_its_line_types_gets_nothing_written(home, meanwhile, ends):
    """`_ring_typing` reads the record again after the typing (TD-2941): a record forgotten while its line typed, or
    whose id a new record took, gets no commit when the line lands and no failed try recorded when it fails, so the
    store keeps no file for the forgotten record and the new record's file is left as it was saved."""
    agent, pane = home
    _mail(agent)
    if ends == "failed":
        pane.fail = True
        await _ring(agent)  # the first try fails: the retry's failure is the one that would save
        assert pane.tries == 1 and _rec(agent).doorbell_failed is None
    new = Session(id=SID, name="w-new", kind="interactive", adapter="fake", dir="/x/w2", host=agent.host)
    saved: list[str] = []

    def during():
        if meanwhile == "forgotten":
            agent._forget(SID)
            return
        agent.sessions[SID] = new
        agent._save(new)
        saved.append(agent.store.path(SID).read_text(encoding="utf-8"))

    pane.during = during
    await _ring(agent)
    assert pane.tries == (2 if ends == "failed" else 1)
    if meanwhile == "forgotten":
        assert SID not in agent.sessions
        assert not agent.store.path(SID).exists(), "the forgotten record was written back to the store"
    else:
        assert agent.sessions[SID] is new and new.wakes == [] and new.doorbell_failed is None
        assert agent.store.path(SID).read_text(encoding="utf-8") == saved[0], "the old record overwrote the new one"
