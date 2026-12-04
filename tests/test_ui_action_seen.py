"""A control used on a session's card marks it seen (design §4.2 *Unseen*: a Focus sets `seen_at` while it is
visible, *as does a control used on the session's card, since that is the person looking*, TD-017; held by
TD-2568). The UI's action route makes the `seen` call at its end, and once in each branch that returns
early; every action but `remove` and `start` is pressed here against a fake host agent, and each must leave
a `seen` call for the session it acted on, so removing any one of those calls, or narrowing the closing one,
fails a case.

**Restart** is pressed on both its paths (§6 rule 2 *A person's restart*): a replay, whose look finds under
the id the new record, which has ended no turn, and a seat at its fill ceiling, which the RPC clears without
closing or creating anything, so the look records the seat's own turn.

The two with none, each said once here:

- `remove` forgets the record, so there is nothing left to mark.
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

    def __init__(self, record: dict | None = None) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.record = record or RECORD

    async def call(self, method, **kw):
        self.calls.append((method, kw))
        if method == "list":
            return [dict(self.record)]
        if method == "name_check":
            return {"verdict": "free", "holder": None}
        if method == "create":
            return {"id": "ao-wt-w-shell"}
        if method == "msg":
            return {"entry": {"id": "m-1"}, "delivered": [SID]}
        if method in ("get", "set_mode", "set_stop", "set_grants", "set_controllers", "restart", "set_start"):
            return dict(self.record)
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

    def go(action: str, body: dict | None = None, record: dict | None = None) -> Agent:
        agent = holder["agent"] = Agent(record)
        with TestClient(uiapp.create_app()) as c:
            r = c.post(f"/api/sessions/{SID}/{action}", json=body or {})
        assert r.status_code == 200, (action, r.status_code, r.text)
        return agent

    return go


# every action of the route the person's look reaches, with a body its branch accepts; the ones that
# return early make their own `seen` call (mode, shell-here, stop, grants, controllers, message, reply),
# `restart` makes its own once the RPC returns, the rest reach the closing one
ACTIONS = [
    ("allow", {}),
    ("deny", {"reason": "no"}),
    ("kill", {}),
    ("close", {}),
    ("restart", {}),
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
def test_a_restart_that_clears_a_seats_fill_ceiling_marks_it_seen(press):
    """The seat path creates nothing: the record under the id is the seat itself, its turn the one the look
    records (§6 rule 3, TD-1422)."""
    agent = press("restart", record={**RECORD, "seat": {"role": "worker"}, "unattended": True})
    assert agent.seen(), [m for m, _ in agent.calls]


@pytest.mark.unit
def test_a_remove_marks_nothing(press):
    """`remove` leaves no record to mark."""
    assert not press("remove").seen()


def _route_actions(src: str) -> set[str]:
    """Every string the action route compares `action` with, in any form: `action == "x"`, `action != "x"`,
    or `action in` a tuple, list or set however it is wrapped."""
    import ast
    import textwrap

    route = src[src.rfind("\n", 0, src.index('@app.post("/api/sessions/{sid}/{action}")')) + 1 :]
    route = textwrap.dedent(route[: route.index("@app.get(", 1)])
    found: set[str] = set()
    for node in ast.walk(ast.parse(route)):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "action":
            for right in node.comparators:
                items = right.elts if isinstance(right, (ast.Tuple, ast.List, ast.Set)) else [right]
                found |= {i.value for i in items if isinstance(i, ast.Constant) and isinstance(i.value, str)}
    return found


@pytest.mark.unit
def test_every_action_of_the_route_is_held_here():
    """A new action added to the route takes a case above, or a line in the module's docstring saying why
    it marks nothing."""
    import inspect

    from shiftlead.ui import app as uiapp

    assert _route_actions(inspect.getsource(uiapp)) == {a for a, _ in ACTIONS} | {"remove", "start"}


@pytest.mark.unit
def test_the_route_reader_finds_a_wrapped_tuple_a_set_and_a_list():
    """The reader above is not fooled by how a branch is written (a tuple ruff wraps over lines, a set, a
    list)."""
    src = """@app.post("/api/sessions/{sid}/{action}")
async def act(sid, action):
    if action in (
        "a",
        "b",
    ):
        pass
    elif action in {"c"}:
        pass
    elif action in ["d"]:
        pass
    elif action == "e":
        pass

@app.get("/next")
"""
    assert _route_actions(src) == {"a", "b", "c", "d", "e"}
