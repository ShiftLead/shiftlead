"""TD-3421 (TD-3380's build), design §4.4 *When a holder is stuck*, §4.5 screen 12 *A holder's word opens the holder*,
§4.5a *Queue card: stalled's hover*: an unattended holder on a claimed row reads *stalled* only once it has been idle
`QUEUE_IDLE_AFTER` (five minutes) with nothing it waits on — no live subagent or shell, no open question of its own
that holds the row — counted from its last sign of going on (`agent_common.rest_from`); a `stalled?` holder at once.
A *stalled* row's holder carries `quiet_since` and `doing`, and the word's title says them."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from test_queue import NOW, _by_id, _cards, _entry, _rec, _repo
from test_queue_with_you import _mine

from sessionorc import agent_common, queue
from sessionorc.models import MailEntry, Session
from shiftlead.ui.common import stalled_title

pytestmark = pytest.mark.unit

AN_HOUR = timedelta(hours=1)
A_MINUTE = timedelta(minutes=1)
SIX = timedelta(minutes=6)
_N = itertools.count()


def _two(tmp_path):
    """One repo, two unconnected entries: `r#TD-001` and `r#TD-002`, each its own card; a fresh one each call."""
    tmp_path = tmp_path / f"n{next(_N)}"
    return _repo(tmp_path, "r", [_entry(1, "a build", Priority="High"), _entry(2, "another", Priority="Low")])


def _holder(root: str, *refs: str, idle: timedelta = AN_HOUR, state: str = "idle", rid: str = "w") -> Session:
    s = _rec(rid, root, *(refs or ("TD-001",)), state=state)
    s.since = (NOW - idle).isoformat()  # a record made in a test reads idle from now: its rest is set here
    return s


def _q(
    about: str | None = "TD-001",
    *,
    to: tuple[str, ...] = ("person",),
    kind: str = "ask",
    frm: str = "w",
    mid: str = "m-1",
    bound: datetime | None = None,
    pr: int | None = None,
    entry: dict[str, Any] | None = None,
    closed: timedelta | None = None,
    lapsed: timedelta | None = None,
) -> MailEntry:
    """A question `frm` sent, open unless `closed` (answered that long before NOW) or `lapsed` (its steer's bound)."""
    e = MailEntry(id=mid, from_=frm, to=list(to), at=(NOW - 2 * AN_HOUR).isoformat(), kind=kind, text="?", about=about)
    e.bound, e.pr, e.entry, e.repo = (bound.isoformat() if bound else None), pr, entry, "r"
    if closed is not None:
        e.closed_reason, e.closed_at, e.closed_by = "replied", (NOW - closed).isoformat(), "m-r"
    if lapsed is not None:
        e.closed_reason, e.expired_at = "go_with_it", (NOW - lapsed).isoformat()
    return e


def _rows(repos, recs, questions=(), **kw) -> dict[str, dict[str, Any]]:
    """Each card's top row by its id."""
    return {k: c["top"] for k, c in _by_id(_cards(repos, recs, questions=list(questions), **kw)).items()}


def _word(tmp_path, recs, questions=(), q: str = "r#TD-001", red: bool = False, **kw) -> str:
    root, r = _two(tmp_path)
    if red:
        since = (NOW - timedelta(days=3)).isoformat()
        r["prs"]["open"] = [{"number": 7, "branch": "td1-x", "checks": "red", "red_since": since}]
    got = recs(root) if callable(recs) else recs
    return _rows({root: r}, got, questions, **kw)[q]["state"]


# -- not *stalled*: a gap, or something running ------------------------------------------------------------------


def test_a_minute_between_two_turns_reads_held_by(tmp_path):
    assert _word(tmp_path, lambda root: [_holder(root, idle=A_MINUTE)]) == "held by w"


def test_a_shell_the_record_does_not_show_yet_reads_held_by(tmp_path):
    # the moment after a background shell starts: the tick has not read it into `shells`, and the record went idle
    # a moment ago
    assert _word(tmp_path, lambda root: [_holder(root, idle=timedelta(seconds=5))]) == "held by w"


@pytest.mark.parametrize("field", ["shells_at", "subagent_at"])
def test_a_last_background_task_ended_a_minute_ago_reads_held_by(tmp_path, field):
    def recs(root):
        s = _holder(root, idle=AN_HOUR)  # its turn ended an hour ago
        setattr(s, field, (NOW - A_MINUTE).isoformat())  # its last shell or subagent a minute ago
        return [s]

    assert _word(tmp_path, recs) == "held by w"


# -- its own questions -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("about", [None, "TD-002"])
def test_an_open_ask_to_another_session_with_its_bound_running_holds_every_row(tmp_path, about):
    def recs(root):
        s = _holder(root)
        s.outbox = [_q(about, to=("tl",), bound=NOW + AN_HOUR)]
        return [s]

    assert _word(tmp_path, recs) == "held by w"


@pytest.mark.parametrize(
    "ask",
    [
        _q("TD-001"),  # about the row's entry
        _q(None, pr=7),  # named by the row's PR alone
        _q("#7"),  # an `about` of `#n`
        _q("TD-001", kind="steer", bound=NOW + AN_HOUR),
    ],
    ids=["about-entry", "pr", "about-pr", "steer"],
)
def test_an_open_question_to_the_person_about_the_row_holds_it(tmp_path, ask):
    root, r = _two(tmp_path)
    r["prs"]["open"] = [{"number": 7, "branch": "td1-x", "checks": "green"}]
    s = _holder(root)
    s.outbox = [ask]
    assert _rows({root: r}, [s], [ask])["r#TD-001"]["state"] == "in review #7"
    s.outbox = []
    assert _rows({root: r}, [s])["r#TD-001"]["state"] == "stalled", "the same holder with no question"


def test_a_pr_the_claim_names_is_the_rows_pr_too(tmp_path):
    def recs(root):
        s = _holder(root)
        s.progress[0].pr = 9  # no open PR on the reading: the claim's alone
        return [s]

    assert _word(tmp_path, recs, [_q(None, pr=9)]) == "held by w"
    assert _word(tmp_path, recs, [_q(None, pr=10)]) == "stalled"


@pytest.mark.parametrize("ended", [{"closed": A_MINUTE}, {"lapsed": A_MINUTE}], ids=["answered", "lapsed"])
def test_a_question_closed_a_minute_ago_counts_as_a_sign_of_going_on(tmp_path, ended):
    kind = "steer" if "lapsed" in ended else "ask"
    q = _q("TD-001", kind=kind, **ended)
    assert _word(tmp_path, lambda root: [_holder(root)], [q]) == "held by w"
    later = {k: v + SIX - A_MINUTE for k, v in ended.items()}  # six minutes after it closed
    assert _word(tmp_path, lambda root: [_holder(root)], [_q("TD-001", kind=kind, **later)]) == "stalled"


def test_rest_from_is_the_later_of_idle_from_and_the_newest_close():
    s = Session(id="w", name="w", kind="interactive", adapter="shell", dir="/r", state="idle")
    s.since = (NOW - AN_HOUR).isoformat()
    assert agent_common.rest_from(s) == NOW - AN_HOUR
    got = agent_common.rest_from(s, [_q(closed=A_MINUTE, mid="a"), _q(kind="steer", lapsed=SIX, mid="b"), _q()])
    assert got == NOW - A_MINUTE
    s.since = "not a time"
    assert agent_common.rest_from(s) is None and agent_common.rest_from(s, [_q(closed=SIX)]) == NOW - SIX


# -- an adopted question: in the person inbox alone ---------------------------------------------------------------


def test_an_adopted_question_holds_the_row_and_its_answer_rings_the_next_run(tmp_path):
    # a closed run asked the person about the row's entry; a plain create of the same name claims the entry, its
    # `outbox` empty: the question stands in the person inbox alone, adopted
    def recs(root):
        return [_holder(root)]

    def adopted(about="TD-001", **kw):
        e = _q(about, **kw)
        e.adopted_at = (NOW - 2 * AN_HOUR).isoformat()
        return e

    assert _word(tmp_path, recs, [adopted()]) == "held by w"
    assert _word(tmp_path, recs, [adopted(closed=A_MINUTE)]) == "held by w"
    assert _word(tmp_path, recs, [adopted(closed=SIX)]) == "stalled"
    assert _word(tmp_path, recs, [adopted(about="TD-002")]) == "stalled", "about another entry"


def test_a_nodes_question_does_not_hold_a_home_records_row_of_the_same_bare_id(tmp_path):
    def recs(root):
        here = _holder(root)  # the home's `w`
        there = _holder(root, "TD-002", rid="w")
        there.host = "n1"
        return [here, there]

    q = _q("TD-001", frm="w@n1")  # the node's `w` asked about TD-001
    assert _word(tmp_path, recs, [q], host="home") == "stalled"
    assert _word(tmp_path, recs, [_q("TD-001", frm="w@home")], host="home") == "held by w", "the home's own host"


# -- passed up ---------------------------------------------------------------------------------------------------


def _passed(to: str) -> MailEntry:
    e = _q("TD-001", to=("tl",), bound=NOW + 20 * AN_HOUR)  # to its tech lead, its 24-hour bound still running
    e.passed_up = (NOW - AN_HOUR).isoformat()
    e.passes = [{"by": "tl", "at": e.passed_up, "to": to, "recommend": "x"}]
    return e


def test_a_question_passed_up_to_the_person_holds_only_its_own_row(tmp_path):
    def recs(root):
        s = _holder(root, "TD-001", "TD-002")
        s.outbox = [_passed("person")]
        return [s]

    assert _word(tmp_path, recs) == "held by w"
    assert _word(tmp_path, recs, q="r#TD-002") == "stalled"


def test_one_passed_up_to_the_director_seat_holds_both_rows(tmp_path):
    def recs(root):
        s = _holder(root, "TD-001", "TD-002")
        s.outbox = [_passed("ao-director@home")]
        return [s]

    assert _word(tmp_path, recs) == "held by w"
    assert _word(tmp_path, recs, q="r#TD-002") == "held by w"


# -- *stalled* ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("about", ["TD-001", None])
def test_an_entry_request_to_another_repos_seat_holds_no_row(tmp_path, about):
    def recs(root):
        s = _holder(root, idle=SIX)
        s.outbox = [_q(about, to=("ao-other-questions",), entry={"repo": "other", "type": "debt"})]
        return [s]

    assert _word(tmp_path, recs) == "stalled"


def test_an_unbounded_ask_to_a_session_holds_only_the_row_it_is_about(tmp_path):
    def recs(about):
        def made(root):
            s = _holder(root)
            s.outbox = [_q(about, to=("tl",))]
            return [s]

        return made

    assert _word(tmp_path, recs("TD-002")) == "stalled"
    assert _word(tmp_path, recs("TD-001")) == "held by w"


@pytest.mark.parametrize("idle", [SIX, timedelta(minutes=5)], ids=["six", "exactly-five"])
def test_idle_past_the_bound_with_nothing_running_reads_stalled(tmp_path, idle):
    # as `build-td-3372` was, paused on /tmp out of inodes
    assert timedelta(minutes=5) == queue.QUEUE_IDLE_AFTER
    assert _word(tmp_path, lambda root: [_holder(root, idle=idle)]) == "stalled"
    under = queue.QUEUE_IDLE_AFTER - timedelta(seconds=1)
    assert _word(tmp_path, lambda root: [_holder(root, idle=under)]) == "held by w"


@pytest.mark.parametrize("about", ["TD-002", None], ids=["another-entry", "nothing"])
def test_an_open_ask_to_the_person_about_something_else_holds_no_row(tmp_path, about):
    q = _q(about)
    assert _word(tmp_path, lambda root: [_holder(root)], [q]) == "stalled"


def test_a_holder_of_two_rows_reads_stalled_on_the_row_its_ask_is_not_about(tmp_path):
    def recs(root):
        return [_holder(root, "TD-001", "TD-002")]

    assert _word(tmp_path, recs, [_q("TD-001")]) == "held by w"
    assert _word(tmp_path, recs, [_q("TD-001")], q="r#TD-002") == "stalled"


def test_a_stalled_query_holder_reads_stalled_at_once(tmp_path):
    def recs(root):
        s = _holder(root, idle=timedelta(seconds=1), state="stalled?")
        s.outbox = [_q("TD-001", to=("tl",), bound=NOW + AN_HOUR)]
        return [s]

    assert _word(tmp_path, recs) == "stalled"


def test_an_idle_record_with_no_readable_time_reads_stalled(tmp_path):
    def recs(root):
        s = _holder(root)
        s.since = "garbled"
        return [s]

    assert _word(tmp_path, recs) == "stalled"


# -- *· being fixed* ---------------------------------------------------------------------------------------------


def test_a_red_pr_held_by_the_persons_session_and_an_unattended_one_is_being_fixed_for_five_minutes(tmp_path):
    def recs(idle):
        def made(root):
            mine = _mine("p", root, "TD-001")
            mine.since = (NOW - idle).isoformat()
            return [_holder(root, idle=idle), mine]

        return made

    assert _word(tmp_path, recs(A_MINUTE), red=True) == "#7 failing · being fixed"
    assert _word(tmp_path, recs(SIX), red=True) == "#7 failing"


# -- the word clears ---------------------------------------------------------------------------------------------


def test_the_word_clears_at_the_next_reading_once_the_holder_works(tmp_path):
    root, r = _two(tmp_path)
    s = _holder(root)
    assert _rows({root: r}, [s])["r#TD-001"]["state"] == "stalled"
    s.state, s.since = "working", (NOW + timedelta(seconds=2)).isoformat()
    assert _rows({root: r}, [s])["r#TD-001"]["state"] == "held by w"


def test_a_change_of_state_alone_does_not_make_the_queue_due():
    # the claims key, the only part of the due test a record gives, holds no state (§4.4 *One owner*, TD-2589)
    s = _rec("w", "/r", "TD-001", state="idle")
    before = queue.claims_key([s])
    s.state = "working"
    assert queue.claims_key([s]) == before


# -- the hover ---------------------------------------------------------------------------------------------------


def _stalled(tmp_path, recs):
    root, r = _two(tmp_path)
    q = _cards({root: r}, recs(root))
    return _by_id(q)["r#TD-001"]


def test_a_stalled_rows_holder_carries_quiet_since_and_doing_and_no_other_does(tmp_path):
    def recs(root):
        s = _holder(root)
        s.doing = {"text": "paused — /tmp out of inodes", "at": (NOW - 2 * AN_HOUR).isoformat()}
        other = _holder(root, "TD-002", idle=A_MINUTE, rid="v")
        return [s, other]

    root, r = _two(tmp_path)
    q = _by_id(_cards({root: r}, recs(root)))
    c = q["r#TD-001"]
    want = {
        "id": "w",
        "name": "w",
        "state": "idle",
        "quiet_since": (NOW - AN_HOUR).isoformat(),
        "doing": {"text": "paused — /tmp out of inodes", "at": (NOW - 2 * AN_HOUR).isoformat()},
    }
    assert c["top"]["holder"] == want and c["stalled_holder"] == want
    assert q["r#TD-002"]["top"]["state"] == "held by v"
    assert q["r#TD-002"]["top"]["holder"] in (None, {"id": "v", "name": "v", "state": "idle"}), "id, name, state"


def test_a_stalled_query_holders_quiet_since_is_its_last_output(tmp_path):
    def recs(root):
        s = _holder(root, state="stalled?")
        s.screen_at, s.work_at = (NOW - 30 * A_MINUTE).isoformat(), (NOW - 25 * A_MINUTE).isoformat()
        return [s]

    h = _stalled(tmp_path, recs)["top"]["holder"]
    assert h["quiet_since"] == (NOW - 25 * A_MINUTE).isoformat() and h["doing"] is None


def test_two_readings_a_minute_apart_over_a_stopped_holder_are_equal_but_for_at(tmp_path):
    root, r = _two(tmp_path)
    s = _holder(root)
    s.doing = {"text": "paused", "at": (NOW - AN_HOUR).isoformat()}
    one = queue.reading({root: r}, [s], NOW, archived={})
    two = queue.reading({root: r}, [s], NOW + A_MINUTE, archived={})
    assert {k: v for k, v in one.items() if k != "at"} == {k: v for k, v in two.items() if k != "at"}


def test_the_title_says_since_when_the_last_line_and_open(monkeypatch):
    today = datetime.now(UTC).replace(microsecond=0)
    at = today.astimezone()
    h = {"id": "w", "name": "build-td-3372", "state": "idle", "quiet_since": today.isoformat(),
         "doing": {"text": "paused — /tmp out of inodes", "at": today.isoformat()}}  # fmt: skip
    assert stalled_title(h) == f"idle since {at:%H:%M} · last said: paused — /tmp out of inodes · open build-td-3372"
    quiet = {**h, "state": "stalled?", "doing": None}
    assert stalled_title(quiet) == f"no output since {at:%H:%M} · open build-td-3372"
    old = (today - timedelta(days=3)).astimezone()
    assert stalled_title({**h, "quiet_since": old.isoformat(), "doing": None}).startswith(f"idle since {old:%a %H:%M}")
    assert stalled_title({**h, "quiet_since": None, "doing": None}) == "open build-td-3372"


def _templates():
    from shiftlead.ui.app import templates

    return templates.env


def test_the_title_is_on_the_row_the_header_and_the_status_and_markup_is_text(tmp_path):
    def recs(root):
        s = _holder(root)
        s.name = "build-td-3372"
        s.doing = {"text": '<b>paused</b> & "stuck"', "at": NOW.isoformat()}
        return [s]

    c = _stalled(tmp_path, recs)
    title = stalled_title(c["stalled_holder"])
    assert 'last said: <b>paused</b> & "stuck"' in title and title.endswith("open build-td-3372")
    from markupsafe import escape

    want = f'title="{escape(title)}"'
    assert "<b>" not in str(escape(title))
    env = _templates()
    row = str(env.get_template("queue_row.html").module.row({**c["top"], "depth": 1}))
    assert '<a class="qstate s-stalled" href="/focus/w" ' + want + ">stalled</a>" in row
    card = str(env.get_template("queue_card.html").module.card({**c, "group": "in_progress"}))
    assert f'<a class="qstatus s-stalled" href="/focus/w" {want}>stalled</a>' in card, "the card's status"
    assert "<b>paused</b>" not in card and "<b>paused</b>" not in row
    # the header's word, where the status is not *stalled* too (a card whose status is drawn once draws the status's)
    head = str(env.get_template("queue_card.html").module.card({**c, "group": "in_progress", "status": "blocked"}))
    assert f'<a class="qstate s-stalled" href="/focus/w" {want}>stalled</a>' in head


def test_a_stalled_with_no_holder_has_no_title(tmp_path):
    root, r = _two(tmp_path)
    since = (NOW - timedelta(days=3)).isoformat()
    r["prs"]["open"] = [{"number": 7, "branch": "td1-x", "checks": "red", "red_since": since}]
    c = _by_id(_cards({root: r}, []))["r#TD-001"]
    assert c["top"]["state"] == "stalled" and c["top"]["holder"] is None and c["stalled_holder"] is None
    row = str(_templates().get_template("queue_row.html").module.row({**c["top"], "depth": 1}))
    assert '<span class="qstate s-stalled">stalled</span>' in row and "title=" not in row.split("s-stalled")[1][:40]


def test_a_stalled_cards_stub_carries_its_link_and_no_other_stub_does(tmp_path):
    """§4.5 screen 12 *Only what is shown*: a stub carries `stalled` (the holder's id and the title the header's
    *stalled* carries) only on a card whose status is *stalled* with a holder; every other stub has no such key."""
    from shiftlead.ui.queue import up_next_stub

    def recs(root):
        s = _holder(root)
        s.name = "build-td-3372"
        s.doing = {"text": "paused", "at": NOW.isoformat()}
        return [s, _holder(root, "TD-002", idle=A_MINUTE, rid="v")]

    root, r = _two(tmp_path)
    q = _by_id(_cards({root: r}, recs(root)))
    stuck, busy = q["r#TD-001"], q["r#TD-002"]
    assert stuck["status"] == "stalled"
    assert up_next_stub(stuck)["stalled"] == {"id": "w", "title": stalled_title(stuck["stalled_holder"])}
    assert "stalled" not in up_next_stub(busy)
    # a *stalled* with no holder (a red PR nobody holds) is plain: no key
    assert "stalled" not in up_next_stub({**stuck, "stalled_holder": None})
