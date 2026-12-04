"""A control used on a session's card marks it seen (design §4.2 *Unseen*: a Focus sets `seen_at` while it is
visible, *as does a control used on the session's card, since that is the person looking*, TD-017; held by
TD-2568). The UI's action route makes the `seen` call at its end, and once in each branch that returns
early; every action but `remove`, `restart` and `start` is pressed here against a fake host agent, and each
must leave a `seen` call for the session it acted on, so removing any one of those calls, or narrowing the
closing one, fails a case.

The three with none, each said once here:

- `remove` forgets the record, so there is nothing left to mark.
- `restart` (§6 rule 2 *A person's restart*) closes the record and replays it from its launch record: the
  press reads no turn of the run it ends, and is made mostly from the Inbox's restart row, which shows no
  pane, and the run it starts has ended no turn yet. A look would record the old run's last turn as seen,
  which nobody saw.
- `start` (**Start now**) acts on a scheduled record, which has ended no turn, so it carries no mark to clear.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

SID = "ao-shiftlead-w"
RECORD = {
    "id": SID,
    "name": "w",
    "dir": "/repo/wt",
    "host": None,
    "adapter": "claude-code",
    "state": "needs-you",
    "unattended": False,
    "controllers": [],
    "capabilities": [],
    "progress": [],
    "pendings": [{"kind": "permission", "tool_use_id": "tu-1", "text": "Bash: ls"}],
}


class Agent:
    """The host agent the route asks: every read answers with the one record, and every call is kept."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def call(self, method, **kw):
        self.calls.append((method, kw))
        if method == "list":
            return [dict(RECORD)]
        if method == "name_check":
            return {"verdict": "free", "holder": None}
        if method == "create":
            return {"id": "ao-wt-w-shell"}
        if method == "msg":
            return {"entry": {"id": "m-1"}, "delivered": [SID]}
        if method in ("get", "set_mode", "set_stop", "set_grants", "set_controllers", "restart", "set_start"):
            return dict(RECORD)
        return {}

    def seen(self) -> bool:
        return ("seen", {"id": SID}) in self.calls


@pytest.fixture
def press(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead.ui import app as uiapp

    holder: dict[str, Agent] = {}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            return await holder["agent"].call(method, **kw)

    monkeypatch.setattr(uiapp, "LocalClient", Client)

    def go(action: str, body: dict | None = None) -> Agent:
        agent = holder["agent"] = Agent()
        with TestClient(uiapp.create_app()) as c:
            r = c.post(f"/api/sessions/{SID}/{action}", json=body or {})
        assert r.status_code == 200, (action, r.status_code, r.text)
        return agent

    return go


# every action of the route the person's look reaches, with a body its branch accepts; the ones that
# return early make their own `seen` call (mode, shell-here, stop, grants, controllers, message, reply),
# the rest reach the closing one
ACTIONS = [
    ("allow", {}),
    ("deny", {"reason": "no"}),
    ("kill", {}),
    ("close", {}),
    ("send", {"text": "go on", "key": "k-1"}),
    ("wrapup", {"key": "k-2"}),
    ("mode", {"unattended": False}),
    ("keys", {"keys": ["Escape"]}),
    ("shell-here", {}),
    ("drop", {"ref": "TD-1"}),
    ("stop", {"until": ""}),
    ("grants", {"add": ["control"]}),
    ("controllers", {"add": [SID]}),
    ("message", {"text": "hello"}),
    ("reply", {"text": "yes", "reply_to": "m-0"}),
    ("unmail", {"msg": "m-0"}),
    ("seen", {}),
]


@pytest.mark.unit
@pytest.mark.parametrize(("action", "body"), ACTIONS, ids=[a for a, _ in ACTIONS])
def test_a_control_used_on_the_card_marks_the_session_seen(press, action, body):
    agent = press(action, body)
    assert agent.seen(), f"{action} made no seen call: {[m for m, _ in agent.calls]}"


@pytest.mark.unit
@pytest.mark.parametrize("action", ["remove", "restart"])
def test_a_remove_or_a_restart_marks_nothing(press, action):
    """`remove` leaves no record to mark; `restart` ends a run whose last turn the press never showed
    (the module's docstring says why each has no call)."""
    agent = press(action)
    assert not agent.seen()


@pytest.mark.unit
def test_every_action_of_the_route_is_held_here():
    """A new action added to the route takes a case above, or a line in the module's docstring saying why
    it marks nothing."""
    import inspect
    import re

    from shiftlead.ui import app as uiapp

    src = inspect.getsource(uiapp)
    route = src[src.index('@app.post("/api/sessions/{sid}/{action}")') :]
    route = route[: route.index("@app.get(", 1)]
    named = set(re.findall(r'action (?:==|in) \(?((?:"[\w-]+"(?:, )?)+)\)?', route))
    found = {w for group in named for w in re.findall(r'"([\w-]+)"', group)}
    assert found == {a for a, _ in ACTIONS} | {"remove", "restart", "start"}
