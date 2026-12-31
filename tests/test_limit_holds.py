"""TD-3209 (TD-3207's build), design §4.2 *Limited by your line*, §4.4 *A holder a limit holds is not stalled*, §6 rule
13 *The usage gate's pause is never a need*, §4.5a *Queue card: holder's word*: a row whose every holder a limit holds
reads *limited*, never *stalled*; the gate's pause is drawn at *waiting*, never a need; `gate_holds` is the one test and
`limit_words` the one composer."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks
from test_queue import NOW, _by_id, _cards, _entry, _rec, _repo
from test_queue_disk_wait import HOST, OPEN, _stuck
from test_queue_with_you import _mine
from test_stuck import (  # noqa: F401 — `home` is a fixture
    HOUR,
    KEY,
    OWAIT,
    PR_WAIT,
    _z,
    ahead,
    claimed,
    home,
    judge,
    member,
    on,
    pr,
    prs,
    put,
    rec,
)
from test_stuck import NOW as SNOW

from sessionorc import agent_common, stuck
from sessionorc.client import LocalClient
from sessionorc.queue import card_index
from shiftlead import cli, ending
from shiftlead.cardtext import card_text
from shiftlead.ui import ticket
from shiftlead.ui.cards import gated_view
from shiftlead.ui.common import templates
from shiftlead.ui.inbox import inbox_sections, stuck_rows
from shiftlead.ui.queue import attach, card_view, queue_view

MARK = {
    "profile": "paul",
    "account": "claude-code:paul",
    "label": "week",
    "pct": 82,
    "line": 80,
    "since": "2026-12-23T00:00:00Z",
    "switched": True,
}


def _gated(rid: str, root: str, *refs: str, **kw):
    r = _rec(rid, root, *refs, state="idle")
    r.gated = dict(MARK)
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def _limited(rid: str, root: str, *refs: str, reset: str | None = None):
    r = _rec(rid, root, *refs, state="limited")
    r.limited_reset = reset
    return r


@pytest.mark.unit
def test_gate_holds_reads_a_record_and_a_view_and_never_one_with_work_live(tmp_path):
    r = _gated("a", "/r")
    assert agent_common.gate_holds(r, NOW)
    for kw in (
        {"subagents": 1, "subagent_at": _z(NOW)},
        {"shells": [{"id": "b1", "since": _z(NOW - timedelta(minutes=1))}]},
    ):
        assert not agent_common.gate_holds(_gated("b", "/r", **kw), NOW), kw
    assert not agent_common.gate_holds(_rec("c", "/r", state="idle"), NOW), "no mark"
    assert not agent_common.gate_holds(_gated("d", "/r", state="working"), NOW)
    view = {"state": "idle", "gated": dict(MARK)}
    assert agent_common.gate_holds(view, NOW)
    for live in ("subagents_live", "shells_live"):
        assert not agent_common.gate_holds({**view, live: True}, NOW), live
    assert not agent_common.gate_holds({"state": "idle", "gated": None}, NOW)


@pytest.mark.unit
def test_limit_words_say_which_limit_and_name_the_page_the_mark_names():
    assert ending.limit_words({"state": "idle"}, NOW) is None
    assert ending.limit_words({"state": "working", "gated": dict(MARK)}, NOW) is None
    own = ending.limit_words({"state": "limited"}, NOW)
    assert own == {"word": "limited", "title": "limited by the tool's own limit, no reset known"}
    reset = ending.limit_words({"state": "limited", "limited_reset": _z(NOW + timedelta(days=2))}, NOW)
    assert reset["title"].startswith("limited by the tool's own limit, resets ")
    got = ending.limit_words({"state": "idle", "gated": dict(MARK)}, NOW)
    assert got["word"] == "limited · 80%"
    assert got["title"].startswith("limited by your line: claude-code:paul week 82% ≥ 80%")
    assert "Tools page's keep back" in got["title"] and "holds while the reading" in got["title"]
    other = ending.limit_words({"state": "idle", "gated": {**MARK, "switched": False}}, NOW)["title"]
    assert "Settings page's Usage card" in other
    old = {k: v for k, v in MARK.items() if k not in ("switched", "account")}
    said = ending.limit_words({"state": "idle", "gated": old}, NOW)["title"]
    assert "(`ao gate`)" in said and "paul week 82%" in said, "no switched, no account: the profile"
    team = {**MARK, "team_extra": {"team": "ao-grind", "n": 10}}
    assert "ao-grind" not in ending.limit_words({"state": "idle", "gated": team}, NOW)["title"]


@pytest.mark.unit
def test_a_projection_is_named_as_one_and_ages_as_it_is_drawn():
    mark = {
        **MARK,
        "pct": 96,
        "line": 95,
        "projected": {"from": 70, "rate": 4, "age": 3600},
        "read_at": _z(NOW - timedelta(hours=6)),
    }
    for when, age in ((NOW, "6h"), (NOW + timedelta(hours=1), "7h")):
        want = f"claude-code:paul week projected 96% ≥ 95%, last read {age} ago"
        assert want in ending.limit_words({"state": "idle", "gated": mark}, when)["title"]
        assert want in gated_view(mark, when)["text"]
    bare = {k: v for k, v in mark.items() if k != "read_at"}
    assert "last read" not in gated_view(bare, NOW)["text"]
    assert "projected 96%" in gated_view(bare, NOW)["text"]


def _one(tmp_path, *entries):
    return _repo(tmp_path, "r", list(entries) or [_entry(1, "a build", Priority="High")])


def _pr(r, checks: str = "red", number: int = 7) -> None:
    since = (NOW - timedelta(days=3)).isoformat()
    r["prs"]["open"] = [{"number": number, "branch": "td1-x", "checks": checks, "red_since": since}]


def _top(root, r, recs):
    return _by_id(_cards({root: r}, recs))["r#TD-001"]


@pytest.mark.unit
def test_a_row_whose_every_holder_a_limit_holds_reads_limited_never_stalled(tmp_path):
    root, r = _one(tmp_path)
    for recs in ([_gated("b-idle", root, "TD-001")], [_limited("c-lim", root, "TD-001")]):
        c = _top(root, r, recs)
        assert c["top"]["state"] == "limited" and c["status"] != "stalled" and c["stalled_holder"] is None
        assert c["top"]["holder"]["id"] == recs[0].id
    both = [_limited("z", root, "TD-001"), _gated("a", root, "TD-001")]
    assert _top(root, r, both)["top"]["holder"]["id"] == "a", "the first by id"
    # an hour idle under the mark is not stuck; a live shell reads as a working holder
    shelled = _gated("s", root, "TD-001", shells=[{"id": "b1", "since": _z(NOW)}])
    assert _top(root, r, [shelled])["top"]["state"] == "held by s"
    # a stuck claim beside a held one still reads stalled
    stale = [_gated("a", root, "TD-001"), _rec("b-idle", root, "TD-001", state="idle")]
    assert _top(root, r, stale)["top"]["state"] == "stalled"


@pytest.mark.unit
def test_the_pr_words_and_held_by_name_the_one_at_work(tmp_path):
    root, r = _one(tmp_path)
    held, busy = _gated("a-held", root, "TD-001"), _rec("b-busy", root, "TD-001", state="working")
    t = _top(root, r, [held, busy])["top"]
    assert t["state"] == "held by b-busy" and t["holder"]["id"] == "b-busy"
    for checks, word in (("red", "#7 failing · being fixed"), ("green", "in review #7")):
        _pr(r, checks)
        t = _top(root, r, [held, busy])["top"]
        assert t["state"] == word and t["holder"]["id"] == "b-busy", checks
        assert _top(root, r, [held])["top"]["state"] == "limited", "nobody can act: the limit replaces the PR word"
    _pr(r)
    mine = _mine("p", root, "TD-001")
    for unattended in (held, _limited("c", root, "TD-001")):
        assert _top(root, r, [mine, unattended])["top"]["state"] == "#7 failing"
    assert _top(root, r, [mine, held, busy])["top"]["state"] == "#7 failing · being fixed"
    shelled = _gated("s", root, "TD-001", shells=[{"id": "b1", "since": _z(NOW)}])
    assert _top(root, r, [mine, shelled])["top"]["state"] == "#7 failing · being fixed"


@pytest.mark.unit
def test_the_queue_draws_the_limit_its_link_its_violet_pill_and_ao_card_prints_the_word(tmp_path):
    from shiftlead.ui.app import templates

    root, r = _one(tmp_path)
    q = _cards({root: r}, [_gated("b", root, "TD-001")])
    v = queue_view(q, NOW, {"cards": {}, "mentioned": {}})
    (c,) = [*v["in_progress"], *v["up_next"], *v["waiting"]]
    top = c["top"]
    assert top["holder"]["limit"]["word"] == "limited · 80%"
    html = str(templates.env.get_template("queue_row.html").module.row({**top, "depth": 1}))
    assert '<a class="qstate s-limited" href="/focus/b" title="limited by your line: claude-code:paul' in html
    assert ">limited · 80%</a>" in html and "open b" in html
    assert 'class="qpill mono s-limited" href="/focus/b" title="holds it: b · limited by your line"' in html
    head = str(templates.env.get_template("queue_card.html").module.card(c))
    assert "s-limited" in head and "stalled" not in head
    text = "\n".join(card_text({"card": c, "wants": {}, "mail": "ids"}))
    assert "limited · 80%" in text
    tool = _cards({root: r}, [_limited("t", root, "TD-001", reset=_z(NOW + timedelta(days=1)))])
    v = queue_view(tool, NOW, {"cards": {}, "mentioned": {}})
    (c,) = [*v["in_progress"], *v["up_next"], *v["waiting"]]
    html = str(templates.env.get_template("queue_row.html").module.row({**c["top"], "depth": 1}))
    assert ">limited</a>" in html and "tool&#39;s own limit, resets" in html
    assert "limited by the tool&#39;s own limit" in html


@pytest.mark.unit
def test_a_paused_actor_waits_and_a_limited_needs_you_or_stalled_one_is_read_by_its_own_state():
    reset = SNOW + timedelta(days=4)
    gate = {"profile": "p", "resets": _z(reset)}
    paused = rec(gated={"profile": "p", "resets": _z(reset)})
    a = judge(paused, {"state": "gated", "gate": gate})
    assert a.paused and not a.acting and a.until == reset
    assert stuck.waiting_until([a], SNOW, OWAIT) == (True, reset)
    # the mark outlasts the reading: paused, not idle
    b = judge(paused, {"state": "idle"})
    assert b.paused and b.reason == {"state": "gated", "gate": gate}
    # no reset known: waiting, with no instant
    none = judge(rec(gated={"profile": "p"}), {"state": "idle"})
    assert stuck.waiting_until([none], SNOW, OWAIT) == (True, None)
    for kw in (
        {"shells": [{"id": "x", "since": _z(SNOW)}]},
        {"subagents": 1, "subagent_at": _z(SNOW)},
        {"state": "working"},
    ):
        assert judge(rec(gated={"profile": "p"}, **kw), {"state": "gated", "gate": gate}).acting, kw
    idle = stuck.Actor("ao-i", "", "i")
    assert stuck.waiting_until([a, idle], SNOW, OWAIT) == (False, None), "a paused one beside an idle one is a need"
    far = stuck.Actor("ao-l", "", "l", until=SNOW + timedelta(days=9))
    assert stuck.waiting_until([a, far], SNOW, OWAIT) == (True, reset)
    restart = rec(gated={"profile": "p"}, restart_wanted={"reason": "early", "early": True}, supervised=True)
    mark = agent_common.restart_waits_of(restart)
    assert mark is not None and not mark.get("lapses")
    got = judge(restart, {"state": "idle"})
    assert got.reason["state"] == "restart" and not got.paused
    interactive = rec(gated={"profile": "p"}, unattended=False, supervised=False)
    assert not judge(interactive, {"state": "idle"}).paused
    ended = rec(state="exited", seat={"trigger": "asks"}, gated={"profile": "p"})
    assert not judge(ended, {"state": "gated", "gate": gate}, unfillable={"ao-tl": "profile gated"}).paused


@pytest.mark.integration
async def test_work_a_paused_session_holds_is_served_at_waiting(home):  # noqa: F811
    w = member("w", gated={"profile": "", "resets": _z(SNOW + timedelta(days=4))})
    w.progress = [claimed(KEY, SNOW - timedelta(hours=3))]
    put(home, w)
    home._host_rec["stuck_open"] = {KEY: {"at": _z(SNOW - timedelta(hours=3)), "repo": "fx"}}
    await home._stuck_pass(SNOW)
    served = (await home.rpc_host())["stuck"][KEY]
    assert served["waiting"] is True and served["waiting_until"] == w.gated["resets"]
    assert served["reason"]["state"] == "gated"
    assert "waiting" not in home._host_rec["stuck"][KEY], "never stored"
    w.gated = {"profile": ""}
    await home._stuck_pass(SNOW)
    served = (await home.rpc_host())["stuck"][KEY]
    assert served["waiting"] is True and "waiting_until" not in served


@pytest.mark.integration
@pytest.mark.parametrize("switched", [pytest.param(False, marks=pytest.mark.first_shape, id="before"), True])
async def test_the_gates_mark_carries_the_account_whether_switched_and_when_a_projection_was_read(
    agent, tmp_path, switched
):
    from test_usage_gate import _worker

    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _worker(person, tmp_path, name="m")
        agent._usage[""] = {"windows": [{"label": "5h", "pct": 75, "resets": None}], "reason": "ok"}
        await person.call("set_settings", profile="", reserves={"5h": 30})
        await agent._enforce_usage_gate(datetime.now(UTC))
        mark = agent.sessions[sid].gated
        assert mark["switched"] is switched and mark["account"] == agent._account_key("")
        assert "read_at" not in mark
        await person.call("kill", id=sid)
        await person.call("remove", id=sid)


@pytest.mark.integration
async def test_a_paused_holders_pull_request_waits_however_far_off_the_reset(home):  # noqa: F811
    reset = _z(SNOW + timedelta(days=4))
    w = member("w", gated={"profile": "", "resets": reset})
    for wait, age in ((on("held", holder="ao-w"), timedelta(hours=3)), ({}, PR_WAIT + HOUR)):
        put(home, w)
        w.progress = [claimed("TD-7", SNOW - age), claimed("pr:5", SNOW - age)]
        prs(home, pr(5, ago=age), waits={5: wait} if wait else {})
        home._host_rec.pop("stuck", None)
        home._host_rec.pop("stuck_open", None)
        await home._stuck_pass(SNOW)
        served = (await home.rpc_host())["stuck"].get("pr:fx#5")
        assert served is not None and served.get("waiting") is True, (wait, served)
        assert served["reason"]["state"] == "gated" and served["waiting_until"] == reset


@pytest.mark.integration
async def test_a_limited_or_needs_you_holder_over_its_line_is_read_by_its_own_state(home, monkeypatch):  # noqa: F811
    over = {"resets": _z(SNOW + timedelta(days=4))}
    monkeypatch.setattr(home, "_profile_over", lambda *a, **k: over)
    for state, want, kw in (
        ("limited", "limited", {}),
        ("needs-you", "needs_you", {}),
        ("stalled?", "stalled", {"stalled_ticks": 2}),
    ):
        w = member("w", state=state, gated={"profile": ""}, **kw)
        w.progress = [claimed(KEY, SNOW - timedelta(hours=3))]
        put(home, w)
        home._host_rec["stuck_open"] = {KEY: {"at": _z(SNOW - timedelta(hours=3)), "repo": "fx"}}
        await home._stuck_pass(SNOW)
        served = (await home.rpc_host())["stuck"][KEY]
        assert served["reason"]["state"] == want and "waiting" not in served, state


@pytest.mark.integration
async def test_a_projected_mark_is_rewritten_when_the_account_changes(agent, tmp_path, monkeypatch):
    from test_usage_gate import _worker

    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _worker(person, tmp_path, name="m")
        now = datetime.now(UTC)
        row = {"label": "5h", "pct": 80, "line": 70, "next": None, "resets": None}
        row["projected"] = {"from": 60, "rate": 3, "age": 3600}
        monkeypatch.setattr(agent, "_gate_windows", lambda *a, **k: [])
        monkeypatch.setattr("sessionorc.settings.crossed", lambda rows: dict(row))
        account = ["claude-code:a"]
        monkeypatch.setattr(agent, "_account_key", lambda p: account[0])
        await agent._enforce_usage_gate(now)
        first = agent.sessions[sid].gated
        assert first["read_at"] == _z(now.replace(microsecond=0) - timedelta(hours=1))
        await agent._enforce_usage_gate(now + timedelta(minutes=5))
        assert agent.sessions[sid].gated["read_at"] == first["read_at"], "not moved a point: the mark stands"
        account[0] = "claude-code:b"
        await agent._enforce_usage_gate(now + timedelta(minutes=5))
        assert agent.sessions[sid].gated["account"] == "claude-code:b"
        await person.call("kill", id=sid)
        await person.call("remove", id=sid)


@pytest.mark.integration
async def test_a_stalled_holder_over_its_line_is_acting_for_one_tick_and_a_near_reset_waits(home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(home, "_profile_over", lambda *a, **k: {"resets": _z(SNOW + timedelta(days=4))})

    async def served(w):
        put(home, w)
        w.progress = [claimed(KEY, SNOW - timedelta(hours=3))]
        home._host_rec.pop("stuck", None)
        home._host_rec["stuck_open"] = {KEY: {"at": _z(SNOW - timedelta(hours=3)), "repo": "fx"}}
        await home._stuck_pass(SNOW)
        return (await home.rpc_host())["stuck"].get(KEY)

    assert await served(member("w", state="stalled?", stalled_ticks=1, gated={"profile": ""})) is None, "acting"
    reset = _z(SNOW + timedelta(minutes=20))
    for mark in ({"profile": ""}, None):
        got = await served(member("w", state="limited", limited_reset=reset, gated=mark))
        assert got["reason"]["state"] == "limited", mark
        assert got["waiting"] is True and got["waiting_until"] == reset, mark


@pytest.mark.integration
async def test_an_ask_to_a_paused_session_is_served_at_waiting(agent, tmp_path, monkeypatch):
    from test_stuck import WAIT, _seat_and_worker

    await park_ticks(agent)
    reset = _z(datetime.now(UTC).replace(microsecond=0) + timedelta(days=4))
    monkeypatch.setattr(agent, "_profile_over", lambda *a, **k: {"resets": reset})
    async with LocalClient() as person:
        rv, w = await _seat_and_worker(person, tmp_path)
        async with LocalClient(caller=w) as c:
            got = await c.call("msg", to=rv, text="which test?", kind="ask", about="TD-9")
        key = f"ask:{got['entry']['id']}"
        seat = agent.sessions[rv]
        seat.state, seat.gated = "idle", {"profile": "", "resets": reset}
        await agent._stuck_pass(datetime.now(UTC) + WAIT + timedelta(minutes=1))
        served = (await agent.rpc_host())["stuck"][key]
        assert served["reason"]["state"] == "gated"
        assert served["waiting"] is True and served["waiting_until"] == reset


@pytest.mark.integration
async def test_a_pull_request_queued_behind_paused_sessions_is_served_at_waiting(home):  # noqa: F811
    reset = _z(SNOW + timedelta(days=4))
    idle = _z(SNOW - PR_WAIT - HOUR)
    put(home, *(member(n, since=idle, gated={"profile": "", "resets": reset}) for n in ("a", "b")))
    prs(home, pr(5), waits={5: on("queued", holders=ahead("a", "b"))})
    await home._stuck_pass(SNOW - timedelta(days=2))
    await home._stuck_pass(SNOW)
    served = (await home.rpc_host())["stuck"]["pr:fx#5"]
    assert served["queued"] is True and served["reason"]["state"] == "gated"
    assert served["waiting"] is True and served["waiting_until"] == reset


@pytest.mark.integration
async def test_a_question_taken_up_from_a_limited_session_over_its_line_is_still_stamped_gated(
    agent, tmp_path, monkeypatch
):
    from test_unanswered import _mk

    await park_ticks(agent)
    monkeypatch.setattr(agent, "_profile_over", lambda *a, **k: {"resets": "2026-11-05T15:00:00Z"})
    async with LocalClient() as person:
        mk = _mk(person, tmp_path)
        w, tl = [await mk(n, team="ao-grind", unattended=True) for n in ("w", "tl")]
        async with LocalClient(caller=w) as wc:
            q = (await wc.call("msg", to=tl, text="rebase or merge?", kind="ask"))["entry"]
            agent.sessions[tl].state = "limited"
            up = await wc.call("msg", to="person", text="tl did not answer", kind="ask", thread=q["id"])
        assert up["entry"]["unanswered"]["state"] == "gated"


@pytest.mark.integration
async def test_the_gates_mark_says_switched_on_a_switched_host(agent, tmp_path, monkeypatch):
    from test_usage_gate import _worker

    await park_ticks(agent)
    async with LocalClient() as person:
        sid = await _worker(person, tmp_path, name="m")
        row = {"label": "5h", "pct": 80, "line": 70, "next": None, "resets": None}
        monkeypatch.setattr(agent, "_gate_windows", lambda *a, **k: [])
        monkeypatch.setattr("sessionorc.settings.crossed", lambda rows: dict(row))
        monkeypatch.setattr("sessionorc.logins.switched", lambda: True)
        await agent._enforce_usage_gate(datetime.now(UTC))
        assert agent.sessions[sid].gated["switched"] is True
        await person.call("kill", id=sid)
        await person.call("remove", id=sid)


def _paused_pr_stuck(waiting: bool) -> dict:
    """A `pr:` stuck entry of TD-001 in repo `r` as `rpc_host` serves it, its holder paused."""
    since = (NOW - timedelta(days=1)).isoformat()
    base = {"since": since, "reason": {"state": "gated", "gate": {"profile": "paul"}}, "repo": "r", "pr": 7}
    base |= {"entry": "TD-1", "stage": "build", "work": {"repo": "r"}}
    base |= {"actor": {"id": "b", "host": "h", "name": "b", "more": 0}}
    return {"pr:r#7": {**base, **({"waiting": True} if waiting else {})}}


def _on_the_page(q, **kw):
    secs = inbox_sections([], now=NOW, cards=card_index(q), **kw)
    mail = attach(secs, lambda e, sec: "", raw=True)
    (c,) = [c for g in ("in_progress", "up_next", "waiting") for c in queue_view(q, NOW, mail)[g]]
    return secs, c, "\n".join(cli._card_text(card_view(q, mail, "r#TD-001", NOW, [], words=False)))


@pytest.mark.unit
def test_a_paused_holders_card_is_in_no_count_and_neither_needs_you_nor_stalled(tmp_path, monkeypatch, capsys):
    root, r = _one(tmp_path)
    q = _cards({root: r}, [_gated("b", root, "TD-001")])
    # the reading without `waiting` is homed on this card and counted: the assertions below read the right row
    secs, c, _ = _on_the_page(q, states=stuck_rows(_paused_pr_stuck(False), now=NOW))
    assert secs["count"] == 1 and c["status"] == "needs you"
    secs, c, text = _on_the_page(q, states=stuck_rows(_paused_pr_stuck(True), now=NOW))
    assert secs["count"] == 0 and secs["queue_n"] == 0 and [x["id"] for x in secs["waiting"]] == ["pr:r#7"]
    assert c["status"] not in ("needs you", "stalled") and c["wants"]["n"]["do"] == 0
    assert "needs you" not in text and "stalled" not in text and "limited · 80%" in text
    monkeypatch.setattr(cli, "call_sync", lambda rpc, **kw: {"cards": q["cards"]})
    assert cli.main(["rank", "--list"]) == 0
    out = capsys.readouterr().out
    assert "r#TD-001" in out and "needs you" not in out and "stalled" not in out


@pytest.mark.unit
def test_a_tool_limited_holders_card_still_needs_you_from_its_state_row(tmp_path):
    root, r = _one(tmp_path)
    q = _cards({root: r}, [_limited("b", root, "TD-001")])
    row = {"row": "limited", "id": "b:limited", "sid": "b", "name": "b", "subject": "limited · b",
           "text": "the profile is at its cap", "team": "", "at": "", "age": ""}  # fmt: skip
    secs, c, text = _on_the_page(q, states=[row])
    assert secs["count"] == 1 and c["status"] == "needs you" and c["top"]["state"] == "limited"
    assert "needs you" in text


@pytest.mark.unit
def test_an_idle_paused_actor_is_clocked_the_same_under_the_reading_and_under_the_mark():
    """§6 rule 13: its clock is what it would be with no pause, so it does not jump when the reading drops."""
    r = rec(gated={"profile": "p"}, since=_z(SNOW - timedelta(minutes=5)))
    read_at = SNOW - timedelta(minutes=90)
    over, under = (judge(r, {"state": s}, clock=read_at) for s in ("gated", "idle"))
    assert over.since == under.since == read_at


def _ticket(q):
    """The Queue's own card for a reading with one card: its view and its drawn markup (`queue_ticket.html`)."""
    from shiftlead.ui.app import templates

    v = queue_view(q, NOW, {"cards": {}, "mentioned": {}})
    (c,) = [*v["in_progress"], *v["up_next"], *v["waiting"]]
    return ticket.view(c), str(templates.env.get_template("queue_ticket.html").module.ticket(c))


@pytest.mark.unit
def test_the_queues_ticket_says_limited_links_the_holder_and_is_violet(tmp_path):
    root, r = _one(tmp_path)
    for rec_, word, said in (
        (_gated("b", root, "TD-001"), "Limited · 80%", "limited by your line: claude-code:paul"),
        (_limited("b", root, "TD-001", reset=_z(NOW + timedelta(days=1))), "Limited", "own limit, resets"),
    ):
        for checks in (None, "green", "red"):
            r["prs"]["open"] = []
            if checks:
                _pr(r, checks)
            v, html = _ticket(_cards({root: r}, [rec_]))
            assert (v["block"]["word"], v["block"]["css"]) == (word, "limited"), checks
            assert said in v["block"]["title"] and v["under"] is None
            assert "tkt b-limited" in html and f">{word}</span>" in html and "Working" not in html
            line = v["block"]["lines"][0]
            assert (line["text"], line["href"]) == ("b", "/focus/b") and line["title"].endswith(" · open b")
            assert '<a href="/focus/b" title="limited by ' in html


@pytest.mark.unit
def test_under_way_says_limited_beside_an_entry_at_work_or_in_review(tmp_path):
    root, r = _one(tmp_path, _entry(1, "a build", Priority="High"), _entry(2, "a part", **{"Part of": "TD-001"}))
    busy = _rec("a-busy", root, "TD-001", state="working")
    for held in (_gated("b", root, "TD-002"), _limited("b", root, "TD-002")):
        word = "limited · 80%" if held.gated else "limited"
        v, html = _ticket(_cards({root: r}, [busy, held]))
        assert v["block"]["word"] == "Working" and v["under"]["one"]["word"] == word
        assert re.search(rf'<a href="/focus/b" title="limited by [^"]* · open b">{re.escape(word)}</a>', html)
    r["prs"]["open"] = [{"number": 7, "branch": "td1-x", "checks": "green"}]
    v, _ = _ticket(_cards({root: r}, [busy, _gated("b", root, "TD-002")]))
    assert v["block"]["word"] == "In review" and v["under"]["one"]["word"] == "limited · 80%"
    # the header's own entry is held: the block names it, and *Under way* the one at work
    r["prs"]["open"] = []
    v, _ = _ticket(_cards({root: r}, [_gated("b", root, "TD-001"), _rec("a-busy", root, "TD-002", state="working")]))
    assert v["block"]["word"] == "Limited · 80%" and v["under"]["one"]["word"] == "held by a-busy"


@pytest.mark.unit
def test_under_way_counts_the_limited_and_names_each_limit_in_the_hover():
    lim = {"word": "limited", "title": "limited by the tool's own limit, no reset known"}
    held = [{"qid": f"r#TD-{n}", "show": f"TD-{n}", "state": "limited", "holder": {"id": "b", "limit": lim}}
            for n in (2, 3)]  # fmt: skip
    u = ticket.under_way({"top": {"qid": "r#TD-1", "state": "held by a"}, "rows": held}, "r#TD-1")
    assert u["parts"] == [("2 limited", False)]
    assert u["titles"] == {"2 limited": f"TD-2: {lim['title']}; TD-3: {lim['title']}"}


@pytest.mark.unit
def test_a_disk_wait_and_a_limit_on_one_card_each_keep_their_word(tmp_path):
    """TD-3462's word and *limited* on one card: the block takes the disk's, *Under way* keeps the limit's."""
    root, r = _one(tmp_path, _entry(1, "a build", Priority="High"), _entry(2, "a part", **{"Part of": "TD-001"}))
    for disk_on, lim_on in (("TD-001", "TD-002"), ("TD-002", "TD-001")):
        q = _cards({root: r}, [_stuck(root, disk_on), _gated("b", root, lim_on)], disk_full=OPEN, host=HOST)
        v, html = _ticket(q)
        assert (v["block"]["word"], v["block"]["css"]) == ("Waiting for disk space", "waiting"), disk_on
        assert v["block"]["lines"][0]["href"] == "/focus/w"
        assert v["under"]["one"]["word"] == "limited · 80%" and v["under"]["one"]["href"] == "/focus/b"
        assert re.search(r'<a href="/focus/b" title="limited by [^"]* · open b">limited · 80%</a>', html)
        view = queue_view(q, NOW, {"cards": {}, "mentioned": {}})
        (c,) = [*view["in_progress"], *view["up_next"], *view["waiting"]]
        under = ticket.under_way({**c, "status": "needs you"})
        assert under["parts"] == [("1 limited", False), ("1 waiting for disk space", False)]
        assert under["titles"]["1 limited"].startswith(f"{lim_on}: limited by your line")
        rows = {row["qid"]: row for row in (c["top"], *c["rows"])}
        macro = templates.env.get_template("queue_row.html").module
        disk_row = str(macro.row({**rows[f"r#{disk_on}"], "depth": 1}))
        assert '<a class="qstate s-disk" href="/focus/w"' in disk_row and ">waiting for disk space</a>" in disk_row
        assert "temporary disk is full" in disk_row
        lim_row = str(macro.row({**rows[f"r#{lim_on}"], "depth": 1}))
        assert '<a class="qstate s-limited" href="/focus/b" title="limited by your line' in lim_row
        assert ">limited · 80%</a>" in lim_row
