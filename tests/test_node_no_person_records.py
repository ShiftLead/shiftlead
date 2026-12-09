"""No record on a host that carries no person is the person's (design §4.4a *A node that carries no person* and *The
gate reads one graph*, §4.8 *The person's own shell is the person* and *A person's session passes one of them*, §4.10
*between the person's own sessions*; TD-2839, TD-3015): the one graph names the hosts that carry no person, and
`as_person`, `by_person`, `own_end` and `person_session` read every record there as a session's — at the home for a
`person: false` node's records, and at a node under `local: {person: false}` for its own."""

from __future__ import annotations

import inspect
import re
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc import mail, modes, paths
from sessionorc.agent import HostAgent
from sessionorc.agent_common import RpcError, person_only
from sessionorc.models import MailEntry, Session

BOX = "grind-box"
WORDS = f"{BOX} carries agents only: no session there is the person's (design §4.4a)"


def _z(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def _nodes(text: str) -> None:
    (paths.home() / "hosts.yml").write_text(f"local:\n  name: kmaster\nnodes:\n{text}")


def _shell(rid: str, host: str = BOX, **over) -> Session:
    """Shaped as the person's own shell: `shell`, interactive, no role, no controller."""
    return Session(
        **{"id": rid, "name": rid, "kind": "interactive", "dir": "/tmp/x", "adapter": "shell", "host": host, **over}
    )


def _own(rid: str, host: str = BOX, **over) -> Session:
    """A Claude Code record, interactive, no seat, no controllers, `by_person` true as its node pushed it."""
    return _shell(rid, host, adapter="claude-code", by_person=True, **over)


def _worker(rid: str, host: str = BOX) -> Session:
    return _shell(rid, host, adapter="claude-code", unattended=True)


# ── the functions, over a graph and over a plain mapping ────────────────────────────────────────────


@pytest.mark.unit
def test_a_graph_names_the_hosts_that_carry_no_person_and_a_copy_names_none():
    s, w, x = _shell("ao-s"), _own("ao-w"), _worker("ao-x")
    plain = {f"ao-s@{BOX}": s, f"ao-w@{BOX}": w, f"ao-x@{BOX}": x}
    g = mail.Graph(plain, {BOX})
    assert mail.personless(s, g) and not mail.personless(s, plain) and not mail.personless(s, dict(g))
    assert not mail.personless(_shell("ao-h", host="kmaster"), g)
    # the person's shape is a fact about the record alone; the person is read with the host
    assert mail.person_shell(s)
    assert mail.as_person(f"ao-s@{BOX}", plain) and not mail.as_person(f"ao-s@{BOX}", g)
    assert mail.as_person(None, g)  # no caller is the person's, as ever
    # `by_person` reads false there whatever the field holds, and the field is kept
    assert mail.by_person(w) and mail.by_person(w, plain) and not mail.by_person(w, g) and w.by_person is True
    assert mail.own_end(w) and not mail.own_end(w, g)
    assert mail.person_session(w) and not mail.person_session(w, records=g)
    # so its mail reads `other`, it forms no own edge, and its presses are its name's
    assert mail.from_role(plain, f"ao-x@{BOX}", f"ao-w@{BOX}") == "person-session"
    assert mail.from_role(g, f"ao-x@{BOX}", f"ao-w@{BOX}") == "other"
    assert mail.message_edge(plain, f"ao-w@{BOX}", f"ao-x@{BOX}") == "own"
    assert mail.message_edge(g, f"ao-w@{BOX}", f"ao-x@{BOX}") is None
    assert mail.message_gate(g, f"ao-w@{BOX}", f"ao-x@{BOX}") is not None
    assert mail.presser_words(f"ao-s@{BOX}", plain) == "the person"
    assert mail.presser_words(f"ao-s@{BOX}", g) == "ao-s"
    assert mail.presser_words(f"ao-w@{BOX}", plain) == "the person's session ao-w"
    assert mail.presser_words(f"ao-w@{BOX}", g) == "ao-w"
    # a member started by hand reads taken over there, as any member its mail does not wake
    w.team = "grind"
    assert not mail.taken_over(w, True) and mail.taken_over(w, True, records=g)


@pytest.mark.unit
def test_the_refusal_says_why_only_for_the_persons_shape():
    g = mail.Graph({f"ao-s@{BOX}": _shell("ao-s"), f"ao-w@{BOX}": _own("ao-w"), f"ao-x@{BOX}": _worker("ao-x")}, {BOX})
    assert mail.personless_words(f"ao-s@{BOX}", g) == WORDS
    assert mail.personless_words(f"ao-w@{BOX}", g) == WORDS  # by its stored `by_person`
    assert mail.personless_words(f"ao-x@{BOX}", g) is None  # an agent's record keeps every gate's own words
    assert mail.personless_words(f"ao-s@{BOX}", dict(g)) is None
    for caller in (f"ao-s@{BOX}", f"ao-w@{BOX}"):
        with pytest.raises(RpcError, match="^" + re.escape(f"{caller} cannot change the settings: {WORDS}")):
            person_only(caller, "change the settings", "§5", g)
        with pytest.raises(RpcError, match="^" + re.escape(f"{caller} cannot answer a ledger entry: {WORDS}")):
            person_only(caller, "answer a ledger entry", "§4.5", g, session_ok=True)
        with pytest.raises(RpcError, match="^" + re.escape(f"{caller} cannot read a thread: {WORDS}")):
            person_only(caller, "read a thread", "§4.10", g, own_end_ok=True)
        got = mail.act_gate(g, caller, "send", {"id": f"ao-x@{BOX}"})
        assert got == f"{caller} cannot send ao-x@{BOX}: {WORDS}"
        assert mail.act_gate(g, caller, "create", {}) == f"{caller} cannot create a new session: {WORDS}"
    with pytest.raises(RpcError, match="refused to every session but the person's own shell"):
        person_only(f"ao-x@{BOX}", "change the settings", "§5", g)
    assert "needs the control grant" in str(mail.act_gate(g, f"ao-x@{BOX}", "send", {"id": f"ao-s@{BOX}"}))


@pytest.mark.unit
def test_every_person_only_name_refuses_a_person_shaped_record_of_a_node_that_carries_no_person(tmp_path, monkeypatch):
    """The list-versus-code test's fourth class (§4.8 *A person's own act is a named RPC*): a shell of the person's
    shape and a `by_person` record on a `person: false` node fail every name, as an agent session does — and pass
    them again once the home's entry says the node carries a person."""
    from test_person_only import SUPPLY, _rpcs

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    _nodes(f"  {BOX}: {{person: false}}\n")
    rpcs = _rpcs()
    bare = HostAgent.__new__(HostAgent)
    bare.sessions, bare.remote = {}, {BOX: {"ao-s": _shell("ao-s"), "ao-w": _own("ao-w")}}

    def call(name, caller):
        params = [p for p in inspect.signature(rpcs[name]).parameters if p not in ("self", "caller")]
        out = getattr(bare, f"rpc_{name}")(**dict.fromkeys(params) | SUPPLY.get(name, {}), caller=caller)
        if inspect.iscoroutine(out):
            import asyncio

            asyncio.run(out)

    for name in sorted(mail.PERSON_ONLY):
        for caller in (f"ao-s@{BOX}", f"ao-w@{BOX}"):
            with pytest.raises(RpcError) as e:
                call(name, caller)
            assert str(e.value).startswith(f"{caller} cannot ") and WORDS in str(e.value), (name, caller, str(e.value))
    _nodes(f"  {BOX}: {{}}\n")
    for name in sorted(mail.PERSON_ONLY):
        try:
            call(name, f"ao-s@{BOX}")
        except Exception as e:  # noqa: BLE001 — the bare agent fails on whatever it reads next
            assert "a person's own act" not in str(e) and WORDS not in str(e), (name, str(e))


# ── at the home, over a node's link ───────────────────────────────────────────────────────────────


async def _home(agent):
    await park_ticks(agent)
    _nodes(f"  {BOX}: {{person: false}}\n")
    agent._take_records(BOX, [_shell("ao-s").to_dict(), _own("ao-w").to_dict(), _worker("ao-x").to_dict()], whole=True)
    agent.links[BOX] = {**(agent.links.get(BOX) or {}), "up": True}
    return agent.remote[BOX]


@pytest.mark.integration
async def test_a_person_shaped_shell_of_a_node_that_carries_no_person_is_a_session_at_the_home(agent):
    await _home(agent)
    fwd = agent._forwarded
    got = await fwd(BOX, {"rpc": "inbox", "params": {"id": "person"}, "caller": "ao-s"})
    assert "nobody reads another session's inbox" in got.get("error", ""), got  # the inbox's own words
    got = await fwd(BOX, {"rpc": "send", "params": {"id": "ao-x", "text": "hi"}, "caller": "ao-s"})
    assert got.get("error") == f"ao-s@{BOX} cannot send ao-x@{BOX}: {WORDS}", got
    # every person-only name the home serves a node is refused it in the same words, or not served at all
    from test_person_only import SUPPLY, _rpcs

    rpcs = _rpcs()
    for name in sorted(mail.PERSON_ONLY):
        params = dict.fromkeys(p for p in inspect.signature(rpcs[name]).parameters if p not in ("self", "caller"))
        got = await fwd(BOX, {"rpc": name, "params": params | SUPPLY.get(name, {}), "caller": "ao-s"})
        err = got.get("error", "")
        assert WORDS in err or f"{name} is not served to a call from {BOX}" in err, (name, got)
    assert agent.identity_alarms == []  # a call naming such a record raises none: the person may have opened it
    # the same record on a node that carries a person is the person's own shell, read at the request
    _nodes(f"  {BOX}: {{}}\n")
    assert mail.as_person(f"ao-s@{BOX}", agent._graph())
    got = await fwd(BOX, {"rpc": "inbox", "params": {"id": "person"}, "caller": "ao-s"})
    assert "error" not in got, got


@pytest.mark.integration
async def test_a_by_person_record_of_a_node_that_carries_no_person_is_no_persons_session(agent):
    recs = await _home(agent)
    w = recs["ao-w"]
    fwd = agent._forwarded
    road = {"rpc": "ledger_decide", "params": {"repo": "r", "id": "TD-1", "road": "done"}, "caller": "ao-w"}
    got = await fwd(BOX, road)
    assert got.get("error") == f"ao-w@{BOX} cannot answer a ledger entry: {WORDS}", got
    got = await fwd(BOX, {"rpc": "thread", "params": {"msg": "m-1"}, "caller": "ao-w"})
    assert WORDS in got.get("error", ""), got
    g = agent._graph()
    assert mail.from_role(g, f"ao-x@{BOX}", f"ao-w@{BOX}") == "other"
    assert mail.message_edge(g, f"ao-w@{BOX}", f"ao-x@{BOX}", controllers=agent._ctl) is None
    assert agent._view(w)["by_person"] is False
    assert agent.identity_alarms == []
    # started by hand in a team, its mail not waking it: taken over in the view, the held row and `unanswered`
    w.team = "grind"
    w.inbox.append(
        MailEntry(id="m-q1", from_=f"ao-x@{BOX}", to=[f"ao-w@{BOX}"], at="2026-12-08T10:00:00Z", kind="ask", text="?")
    )
    assert mail.taken_over(w, True, records=agent._graph())
    v = agent._view(w)
    assert v["taken_over"] is True and v["unread_unrung"] == 1, v
    now = datetime.now(UTC)
    got = agent._unanswered_at(
        agent._graph(), f"ao-w@{BOX}", now, question_at="2026-12-08T10:00:00Z", kind="ask", skip=None
    )
    assert got["state"] == "taken_over", got
    # the same records with `person: true` pass as today, read at the request
    _nodes(f"  {BOX}: {{}}\n")
    g = agent._graph()
    assert mail.from_role(g, f"ao-x@{BOX}", f"ao-w@{BOX}") == "person-session"
    assert agent._view(w)["by_person"] is True and agent._view(w)["taken_over"] is False
    got = agent._unanswered_at(g, f"ao-w@{BOX}", now, question_at="2026-12-08T10:00:00Z", kind="ask", skip=None)
    assert got["state"] != "taken_over", got
    w.team = None
    got = await fwd(BOX, road)
    assert "a person's own act" not in got.get("error", "") and WORDS not in got.get("error", ""), got
    assert "r is not a repo this home reads" in got.get("error", ""), got  # past the check, to the repo
    assert mail.from_role(agent._graph(), f"ao-x@{BOX}", f"ao-w@{BOX}") == "person-session"
    # and the person's shell there meets the node bound on a home record, as TD-801 says
    got = await fwd(BOX, {**road, "caller": "ao-s"})
    assert f"a person at {BOX} may ledger_decide only {BOX}'s sessions" in got.get("error", ""), got


# ── at a node under `local: {person: false}` ──────────────────────────────────────────────────────


@pytest.mark.integration
async def test_a_node_that_carries_no_person_reads_its_own_records_as_sessions(agent):
    await park_ticks(agent)
    h = agent.host
    agent.sessions["ao-s"] = _shell("ao-s", host=h)
    agent.sessions["ao-w"] = _own("ao-w", host=h)
    agent.sessions["ao-x"] = _worker("ao-x", host=h)
    assert mail.as_person("ao-s", agent._graph())
    agent.carries_person = False
    g = agent._graph()
    assert g.personless == frozenset({h})
    with pytest.raises(RpcError, match=f"^ao-s cannot change the settings: {h} carries agents only"):
        person_only("ao-s", "change the settings", "§5", g)
    got = modes.offline_refusal("send", "ao-s", {"id": "ao-x"}, host=h, home="home", records=g)
    assert got is not None and "acting on another session is gated at the home" in got
    assert modes.offline_refusal("send", "ao-s", {"id": "ao-x"}, host=h, home="home", records=dict(g)) is None
    assert mail.from_role(g, "ao-x", "ao-w") == "other"
    assert agent._view(agent.sessions["ao-w"])["by_person"] is False
    agent.carries_person = True
    assert mail.from_role(agent._graph(), "ao-x", "ao-w") == "person-session"


# ── the stuck walk reads the one graph (§6 rule 13, TD-3060) ──────────────────────────────────────


@pytest.mark.integration
async def test_the_stuck_walk_reads_a_by_person_record_of_a_node_that_carries_no_person_as_an_actor(agent, monkeypatch):
    """Both of rule 13's walks hand `stuck.judge` the graph they read (TD-3015): a `by_person` record on a
    `person: false` node is no one's own, so an open ask to it and a board line it holds read stuck while it sits
    idle — where a plain mapping would pass it over as the person's own session, and nothing would ever be stuck."""
    from test_stuck import KEY, ROOT, board, claimed

    from sessionorc import hosts, stuck

    now = datetime.now(UTC)
    ask_at, claim = now - mail.STUCK_ASK_AFTER - timedelta(minutes=5), now - mail.STUCK_ORDER_AFTER - timedelta(hours=1)
    w = _own("ao-w", state="idle", since=_z(now - timedelta(days=1)), repo=ROOT, progress=[claimed(KEY, claim)])
    w.inbox = [MailEntry(id="m-s1", from_=f"ao-x@{BOX}", to=[f"ao-w@{BOX}"], at=_z(ask_at), kind="ask", text="?")]
    await park_ticks(agent)
    monkeypatch.setattr(hosts.Host, "repos", lambda self: [ROOT])
    agent._repos = {ROOT: board()}
    agent._host_rec.pop("stuck", None)
    agent._host_rec["stuck_open"] = {KEY: {"at": _z(claim), "repo": "fx"}}
    _nodes(f"  {BOX}: {{person: false}}\n")
    agent._take_records(BOX, [w.to_dict(), _worker("ao-x").to_dict()], whole=True)
    agent.links[BOX] = {**(agent.links.get(BOX) or {}), "up": True}
    assert not stuck.persons_own(agent.remote[BOX]["ao-w"], agent._graph())
    await agent._stuck_pass(now)
    got = agent._host_rec.get("stuck") or {}
    for key in ("ask:m-s1", KEY):
        assert key in got and got[key]["actor"]["id"] == f"ao-w@{BOX}", (key, got)
        assert got[key]["reason"]["state"] == "idle", (key, got)
    # the same records on a node that carries a person: the person's own session, passed over by both walks
    _nodes(f"  {BOX}: {{}}\n")
    assert stuck.persons_own(agent.remote[BOX]["ao-w"], agent._graph())
    await agent._stuck_pass(now)
    assert not agent._host_rec.get("stuck"), agent._host_rec.get("stuck")
