"""Every page's banner when the UI's own process is not the person to the host agent (design §4.8a
*The UI must not run under a pane*, TD-2456)."""

import pathlib

import pytest
from fastapi.testclient import TestClient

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
    assert "every press here that changes something is refused" in unknown
    for note in (session, unknown):
        assert "Start the UI outside ShiftLead's sessions" in note and "only observes" not in note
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
