"""Every page's banner when the UI's own process is not the person to the host agent (design §4.8a
*The UI must not run under a pane*, TD-2456)."""

import pathlib

import httpx
import pytest
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from sessionorc import identity
from sessionorc.client import LocalClient

UI = pathlib.Path(__file__).resolve().parent.parent / "src" / "shiftlead" / "ui"
UNKNOWN = {"channel": "unknown", "session": None, "signal": "cgroup", "person": False, "mode": "enforce"}
PANE = {"channel": "session", "session": "ao-x-w", "signal": "sid", "person": False, "mode": "enforce"}
SHELL = {"channel": "session", "session": "ao-sh", "signal": "ancestry", "person": True, "mode": "enforce"}
OUTSIDE = {"channel": "outside", "session": None, "signal": None, "person": True, "mode": "enforce"}
OFF = {"channel": None, "session": None, "signal": None, "person": None, "mode": "off"}
OLDER = {"channel": "session", "session": "ao-x-w", "signal": "sid"}  # an agent before `person`


@pytest.mark.unit
def test_the_note_names_the_class_the_consequence_and_the_cure():
    from shiftlead.ui.app import who_note

    for who in (SHELL, OUTSIDE, OFF, OLDER, {}, None, []):
        assert who_note(who) == ""
    session, unknown = who_note(PANE), who_note(UNKNOWN)
    assert "inside the session ao-x-w" in session and "each press counts as that session's" in session
    assert "what only you may do" in session and "acting on another one (Send, Stop, Close)" in session
    assert "starting a session without the control grant" in session
    assert "cannot tell that this web UI is yours (cgroup)" in unknown
    assert "every press here that the host agent carries out is refused" in unknown
    for note in (session, unknown):
        assert "Start the UI outside ShiftLead's sessions" in note and "only observes" not in note
        assert "your Inbox" in note  # refused too
        assert "keys typed in it still reach its session" in note  # `/term` is the UI's own pty (§4.6)
    for who in (PANE, UNKNOWN):  # `observe`: the presses pass, and the note says so
        assert "Presses still work while this host only observes" in who_note({**who, "mode": "observe"})


@pytest.fixture
def ui(tmp_path, monkeypatch):
    """The app against a host agent whose `whoami` answer the test sets: an Exception is one that fails."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as uiapp

    state = {"who": OUTSIDE, "asked": 0}

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "whoami":
                state["asked"] += 1
                if isinstance(state["who"], Exception):
                    raise state["who"]
                return state["who"]
            if method == "inbox":
                return {"id": "person", "entries": [], "threads": {}, "sends": [], "unread": 0}
            return {"repos": {}, "list": [], "usage": {}, "host": {"name": "kmaster"}}.get(method, {})

    monkeypatch.setattr(uiapp, "LocalClient", Fake)
    return state, uiapp


@pytest.mark.unit
@pytest.mark.parametrize("who", [PANE, UNKNOWN])
@pytest.mark.parametrize("path", ["/", "/inbox", "/queue", "/help"])
def test_every_page_draws_the_banner(ui, who, path):
    state, uiapp = ui
    state["who"] = who
    html = TestClient(uiapp.create_app()).get(path).text
    assert html.count('id="whonote"') == 1
    assert ("inside the session ao-x-w" if who is PANE else "is yours (cgroup)") in html


@pytest.mark.unit
@pytest.mark.parametrize("who", [SHELL, OUTSIDE, OFF, OLDER])
def test_no_banner_for_the_person_or_with_no_channel(ui, who):
    state, uiapp = ui
    state["who"] = who
    c = TestClient(uiapp.create_app())
    assert 'id="whonote"' not in c.get("/inbox").text and state["asked"] == 1


@pytest.mark.unit
def test_it_is_asked_for_each_page_and_a_failed_read_keeps_the_last(ui):
    from sessionorc.client import AgentUnavailable

    state, uiapp = ui
    state["who"] = PANE
    c = TestClient(uiapp.create_app())
    c.get("/static/app.css")
    assert state["asked"] == 0
    assert 'id="whonote"' in c.get("/help").text
    state["who"] = AgentUnavailable("down")
    assert 'id="whonote"' in c.get("/help").text and state["asked"] == 2  # unknown is not *yours again*
    state["who"] = OUTSIDE  # the host agent is back, and says otherwise
    assert 'id="whonote"' not in c.get("/help").text and state["asked"] == 3


@pytest.mark.unit
@pytest.mark.parametrize("popped", [False, True])
def test_a_focus_draws_it_once_inside_its_own_column(monkeypatch, tmp_path, popped):
    """The phone's Focus is one fixed screen over the page, so a banner outside it is painted underneath."""
    from test_ui_phone_focus import _page

    html = _page(tmp_path, monkeypatch, popped=popped, who_note="not <yours>")
    assert html.count('id="whonote"') == 1 and "not &lt;yours&gt;" in html
    assert html.index('id="fstrip"') < html.index('id="whonote"') < html.index('id="fhead"')
    assert 'id="whonote"' not in _page(tmp_path, monkeypatch, popped=popped)


@pytest.mark.unit
def test_a_popped_terminal_leaves_the_banner_its_height():
    css, js = ((UI / "static" / f).read_text() for f in ("app.css", "app.js"))
    popped = css.split("body.popped .termwrap.cfold .termbox {")[1].split("}")[0]
    assert "- var(--whoh, 0px)" in popped
    assert 'setProperty("--whoh", `${whoEl.offsetHeight + 10}px`)' in js


def _page_routes(app):
    """Every page route: a GET that answers HTML, whatever it is called, `/api/` aside."""
    return [
        r.path
        for r in app.routes
        if getattr(r, "response_class", None) is HTMLResponse and "GET" in r.methods and not r.path.startswith("/api/")
    ]


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["unknown", "session", "outside"])
async def test_every_page_of_a_real_enforcing_agent_draws_the_banner(agent, tmp_path, monkeypatch, kind):
    """No fake: the host agent refuses what it refuses, with the UI's connections classified as the test says. A
    page it refuses is a page that draws the banner over the refusal, at the refusal's status."""
    from shiftlead.ui import app as uiapp

    async with LocalClient() as me:
        sid = (await me.call("create", name="w", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"]))["id"]
        # a controller is a session like any other, not the person's own shell (§4.8)
        other = (await me.call("create", name="x", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"]))["id"]
        agent.sessions[sid].controllers = [other]
    agent.identity_mode = "enforce"

    async def channel(*a, **k):
        signal = None if kind == "outside" else "cgroup"
        return identity.Channel(kind, session=sid if kind == "session" else None, signal=signal)

    monkeypatch.setattr(agent, "_id_channel", channel)
    app = uiapp.create_app()
    drawn = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ui") as c:
        for path in _page_routes(app):
            url = path
            for name, value in {"{sid}": sid, "{mid}": "m-0", "{cid:path}": "loose:other"}.items():
                url = url.replace(name, value)
            for name in ("{name}", "{team}"):
                url = url.replace(name, "nosuch")
            drawn[path] = await c.get(url)
        part = await c.get("/queue?part=1")
        api = await c.get("/api/person/inbox")
        unrouted = await c.get("/nosuchpage")
    n = 0 if kind == "outside" else 1
    if n:  # a refusal, and a page that is not there
        assert [r.status_code for p, r in drawn.items() if p in ("/inbox", "/inbox/{mid}")] == [400, 400]
        assert 'id="undrawnwhy"' in drawn["/inbox"].text and "ShiftLead" in drawn["/inbox"].text
        words = "identity mismatch" if kind == "unknown" else "inbox"
        assert words in drawn["/inbox"].text
        if kind == "unknown":
            assert [drawn[p].status_code for p in ("/", "/new")] == [400, 400]
        assert api.headers["content-type"].startswith("application/json") and api.status_code == 400
    else:
        assert drawn["/"].status_code == drawn["/inbox"].status_code == drawn["/new"].status_code == 200
        assert api.status_code == 200 and drawn["/teams/{team}"].json()  # no banner: a refusal is the JSON it was
    got = {p: r.text.count('id="whonote"') for p, r in drawn.items() if r.status_code not in (302, 303, 307)}
    assert got == dict.fromkeys(got, n) and len(got) >= 12
    assert 'id="whonote"' not in part.text and unrouted.json() == {"detail": "Not Found"}


@pytest.mark.integration
async def test_the_sessions_page_in_a_session_leaves_its_mail_unread(agent, tmp_path, monkeypatch):
    """`/` drawn by a UI the host agent classes as a session, under `enforce` (TD-2536): the page's read names the
    person and is refused, never answered with the session's own inbox, so its mail stays unread, its bell as it
    was, and none of it is counted as the person's. The page is still drawn, under the banner."""
    from shiftlead.ui import app as uiapp

    async with LocalClient() as me:
        # an agent's session: a plain shell has no inbox (§4.3)
        w = {"name": "w", "dir": str(tmp_path), "adapter": "agentshell", "argv": ["bash", "--norc"]}
        sid = (await me.call("create", **w))["id"]
        other = (await me.call("create", name="x", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"]))["id"]
        agent.sessions[sid].controllers = [other]
        await me.call("msg", to=sid, text="look at TD-1", kind="ask")
    s = agent.sessions[sid]
    s.doorbell_held = "2026-12-03T00:00:00+00:00"
    assert [e.read_at for e in s.inbox] == [None]
    agent.identity_mode = "enforce"

    async def channel(*a, **k):
        return identity.Channel("session", session=sid, signal="cgroup")

    monkeypatch.setattr(agent, "_id_channel", channel)
    app = uiapp.create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ui") as c:
        page = await c.get("/")
    assert page.status_code == 200 and 'id="whonote"' in page.text
    assert [e.read_at for e in s.inbox] == [None] and s.doorbell_held == "2026-12-03T00:00:00+00:00"
    assert "look at TD-1" not in page.text


@pytest.mark.integration
async def test_the_persons_own_shell_draws_the_persons_mail(agent, tmp_path, monkeypatch):
    """A UI run in the person's own shell, under `enforce` (TD-2536): `whoami` says it is the person, so no banner,
    and its reads of the person inbox name `person`, which that shell reads as the person does (§4.8 *The person's
    own shell is the person*), marking nothing. `/` and the Inbox draw the person's mail; the shell's own `inbox`
    with no id is still its own."""
    from sessionorc.models import PERSON
    from shiftlead.ui import app as uiapp

    async with LocalClient() as me:
        shell = (await me.call("create", name="sh", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"]))["id"]
        w = {"name": "w", "dir": str(tmp_path), "adapter": "agentshell", "argv": ["bash", "--norc"]}
        sid = (await me.call("create", **w))["id"]
    from sessionorc import mail

    assert mail.person_shell(agent.sessions[shell])
    async with LocalClient(caller=sid) as w:
        await w.call("msg", to=PERSON, text="look at TD-7", kind="ask")
    assert [e.read_at for e in agent.person_inbox] == [None]
    # the RPC itself: `person` named from the shell is the person inbox; no id is the shell's own
    assert (await agent.rpc_inbox(id=PERSON, caller=shell))["id"] == PERSON
    assert (await agent.rpc_inbox(caller=shell))["id"] != PERSON
    assert [e.read_at for e in agent.person_inbox] == [None]
    agent.identity_mode = "enforce"

    async def channel(*a, **k):
        return identity.Channel("session", session=shell, signal="ancestry")

    monkeypatch.setattr(agent, "_id_channel", channel)
    app = uiapp.create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ui") as c:
        home, queue = await c.get("/"), await c.get("/queue")
    assert home.status_code == queue.status_code == 200
    assert 'id="whonote"' not in home.text and 'id="whonote"' not in queue.text
    assert "look at TD-7" in queue.text  # a question on no card is under the Queue's *Alerts* (§4.5d)
    assert [e.read_at for e in agent.person_inbox] == [None]


@pytest.mark.integration
async def test_an_answer_pressed_in_a_session_never_reads_its_mail(agent, tmp_path, monkeypatch):
    """The Inbox's suggested-answer lookup names `person` (TD-2536): a UI the host agent classes as a session that
    is not the person's own shell is refused it, so a pick naming an entry of that session's own inbox is not looked
    up there, marks nothing read, and sends nothing."""
    from shiftlead.ui import app as uiapp

    async with LocalClient() as me:
        w = {"name": "w", "dir": str(tmp_path), "adapter": "agentshell", "argv": ["bash", "--norc"]}
        sid = (await me.call("create", **w))["id"]
        other = (await me.call("create", name="x", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"]))["id"]
        agent.sessions[sid].controllers = [other]
        await me.call("msg", to=sid, text="go?", kind="ask", answers=["Go — I'll go", "Stop — I'll stop"])
    s = agent.sessions[sid]
    ref = s.inbox[0].id
    agent.identity_mode = "enforce"

    async def channel(*a, **k):
        return identity.Channel("session", session=sid, signal="cgroup")

    monkeypatch.setattr(agent, "_id_channel", channel)
    app = uiapp.create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ui") as c:
        got = await c.post("/api/person/reply", json={"reply_to": ref, "answer": 0})
    assert got.status_code == 400 and "inbox" in got.text
    assert [e.read_at for e in s.inbox] == [None] and not s.sends
