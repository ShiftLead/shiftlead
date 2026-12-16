"""TD-2841: a `limited` record's two controls, **Switch profile…** and **Wait** (design §4.5a *card: Switch profile…*,
*card: Wait*; §4.5 row 6; §4.3 *The limit dialog*). Drawn on the card's foot, its Inbox row and its entry's Queue card
holder row; Switch profile… kills the session and resumes its conversation under the picked login or profile, on the
same record; Wait sets the limited row aside until the reset."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

RESET = "2026-12-09T18:00:00Z"


def _limited(**kw) -> dict:
    s = {"id": "ao-x-w", "name": "w", "kind": "agent", "adapter": "claude-code", "dir": "/w", "repo": "/w",
         "state": "limited", "pane": True, "tail": [], "since": "2026-12-09T10:00:00Z", "confidence": "hook",
         "adapter_id": "sess-1", "profile": "paul", "login": "claude-code:paul", "unattended": False,
         "pending": {"kind": "limit", "text": "usage limit reached · resets 18:00Z"},
         "limited_reset": RESET}  # fmt: skip
    s.update(kw)
    return s


def _buttons(html: str) -> dict[str, str]:
    """Each `data-act` button's whole tag, by its act."""
    return {m.group(1): m.group(0) for m in re.finditer(r'<button[^>]*data-act="([^"]+)"[^>]*>', html)}


@pytest.mark.unit
def test_the_view_leads_a_limited_card_with_switch_profile_and_wait_where_it_names_its_reset(tmp_path, monkeypatch):
    """§4.5 row 6: `limited` → **Switch profile…**, **Wait** — Wait only where the record names its reset, and the
    pair only where the record holds a conversation to resume; a member's says Resume's sentences."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead.ui.app import view
    from shiftlead.ui.cards import MEMBER_HOLD

    v = view(_limited())
    assert v["next_act"] == "switch" and v["switchable"] and v["wait_until"] == RESET and v["switch_hold"] == ""
    assert view(_limited(limited_reset=None))["wait_until"] == ""  # no reset: nothing to wait until
    v = view(_limited(adapter_id=""))
    assert v["next_act"] == "focus" and not v["switchable"]  # no conversation to carry over
    assert view(_limited(team="t", unattended=True))["switch_hold"] == MEMBER_HOLD
    for state in ("working", "idle", "exited"):
        v = view(_limited(state=state))
        assert not v["switchable"] and v["wait_until"] == "" and v["next_act"] != "switch", state


@pytest.mark.unit
def test_the_card_the_inbox_row_and_the_queue_holder_row_draw_both(tmp_path, monkeypatch):
    """§4.5a *card: Switch profile…*, *Inbox row: state*, *Queue card: holder's state row*: the same two controls in
    all three places, Wait carrying the reset as its snooze's `until` on the record's `limited` row; no Wait without a
    reset; and the *unbuilt* text is gone."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead.ui.app import state_rows, templates, view

    def places(rec: dict) -> dict[str, str]:
        v = view(rec)
        [row] = [r for r in state_rows([v]) if r["row"] == "limited"]
        return {
            "card": templates.get_template("card.html").render(s=v),
            "inbox": templates.get_template("inbox_rows.html").render(rows=[row], section="needs"),
            "queue": templates.get_template("queue_mail.html").render(e={**row, "want": "do"}, section="needs"),
        }

    for where, html in places(_limited(team="t", unattended=True)).items():
        b = _buttons(html)
        assert "switch-profile" in b and 'data-id="ao-x-w"' in b["switch-profile"], where
        assert "data-hold=" in b["switch-profile"], where  # a member: Resume's sentences in the dialog
        assert 'data-row="limited"' in b["attention_snooze"] and f'data-until="{RESET}"' in b["attention_snooze"]
        assert ">Switch profile…<" in html and ">Wait<" in html, where
        assert "unbuilt" not in html, where
    for where, html in places(_limited(limited_reset=None)).items():
        assert ">Switch profile…<" in html and ">Wait<" not in html, where
        assert "data-hold=" not in html, where
    # no conversation id: neither is drawn, the row says why
    for where, html in places(_limited(adapter_id="")).items():
        assert "switch-profile" not in html and ">Wait<" not in html, where


@pytest.mark.unit
def test_wait_sets_the_limited_row_aside_until_the_reset(tmp_path, monkeypatch):
    """§4.5a *card: Wait*: the Inbox's state-row snooze keyed `<record>|limited` until the reset puts the row in the
    **Snoozed** fold, out of every count; past the reset it is back under *Needs you*. The record is not touched, and
    the host agent's snooze takes the `limited` kind."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from sessionorc.models import ATTENTION_KINDS
    from shiftlead.ui.app import state_rows, view
    from shiftlead.ui.inbox import inbox_sections

    assert "limited" in ATTENTION_KINDS
    rows = state_rows([view(_limited())])
    before = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    got = inbox_sections([], now=before, states=rows, attention_snoozed={"ao-x-w|limited": RESET})
    assert [r["row"] for r in got["snoozed"]] == ["limited"] and not any(r.get("row") for r in got["needs"])
    after = datetime(2026, 12, 9, 18, 0, tzinfo=UTC) + timedelta(minutes=1)
    got = inbox_sections([], now=after, states=rows, attention_snoozed={"ao-x-w|limited": RESET})
    assert [r["row"] for r in got["needs"]] == ["limited"] and got["snoozed"] == []


class _Agent:
    """The host agent as the route sees it: a `limited` record, `tools` with two logins of its tool and one of
    another, and a `create` that may be refused."""

    def __init__(self, rec: dict, refuse: str = "", node_read: dict | None = None):
        self.rec, self.refuse, self.calls, self.node_read = rec, refuse, [], node_read

    async def call(self, method, **kw):
        from sessionorc.client import AgentError

        self.calls.append((method, kw))
        if method == "get":
            return dict(self.rec)
        if method == "kill":
            self.rec = {**self.rec, "state": "exited", "pane": False}
            return dict(self.rec)
        if method == "tools" and kw.get("host"):  # the home's read of a node: its last report, or none held
            return {"host": kw["host"], "reported": False} if self.node_read is None else self.node_read
        if method == "tools":
            return {
                "tools": [
                    {"adapter": "claude-code",
                     "accounts": [{"key": "a1", "label": "paul@x"}, {"key": "a2", "label": "o@x"}],
                     "logins": [{"name": "paul", "account": "a1"}, {"name": "other", "account": "a2"}]},
                    {"adapter": "gemini-cli", "accounts": [], "logins": [{"name": "gem", "account": "g"}]},
                ]
            }  # fmt: skip
        if method == "create":
            if self.refuse:
                raise AgentError(self.refuse)
            return {"id": self.rec["id"], **kw}
        return {}


def _client(monkeypatch, tmp_path, agent: _Agent, switched: bool = True) -> TestClient:
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from sessionorc import teamstore
    from shiftlead.ui import app as ui

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            return await agent.call(method, **kw)

    monkeypatch.setattr(ui, "LocalClient", Fake)
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: switched)
    monkeypatch.setattr(ui, "host_name", lambda: "kmaster")
    return TestClient(ui.create_app())


@pytest.mark.unit
def test_switch_profile_lists_the_other_logins_of_its_tool_and_resumes_under_the_pick(tmp_path, monkeypatch):
    """§4.5a *card: Switch profile…*: after the switch-over the dialog lists the other logins of the record's own tool,
    its own left out; the press kills the process, then makes the one-press Resume's create under the picked login —
    the record's name, its conversation id as `resume`, attended — and leads to the new session."""
    agent = _Agent(_limited(host="kmaster", team="t", unattended=True))
    c = _client(monkeypatch, tmp_path, agent)
    got = c.get("/api/sessions/ao-x-w/switch_profile").json()
    assert [x["key"] for x in got["choices"]] == ["claude-code:other"] and got["blocked"] == ""
    assert got["choices"][0]["label"] == "claude-code:other · o@x"
    r = c.post("/api/sessions/ao-x-w/switch_profile", json={"profile": "claude-code:other"})
    assert r.status_code == 200 and r.json() == {"ok": True, "id": "ao-x-w", "profile": "claude-code:other"}
    acts = [m for m, _ in agent.calls if m in ("kill", "create")]
    assert acts == ["kill", "create"]  # the kill first, then the start
    [create] = [kw for m, kw in agent.calls if m == "create"]
    assert create["login"] == "claude-code:other" and create["adapter"] == "claude-code" and create["profile"] == ""
    assert create["name"] == "w" and create["resume"] == "sess-1" and create["unattended"] is False


@pytest.mark.unit
def test_switch_profile_is_refused_before_anything_is_touched(tmp_path, monkeypatch):
    """A record no longer `limited`, one with no conversation id, its own login and a pick it does not offer are each
    refused with nothing killed; a node's record whose node has not reported lists nothing and says so."""
    for rec, pick, words in (
        (_limited(state="working"), "claude-code:other", "not limited"),
        (_limited(adapter_id=""), "claude-code:other", "no tool session id"),
        (_limited(), "claude-code:paul", "not a profile this session can move to"),
        (_limited(), "gemini-cli:gem", "not a profile this session can move to"),
        (_limited(host="worker1"), "claude-code:other", "worker1 has not reported its logins"),
    ):
        agent = _Agent(rec)
        c = _client(monkeypatch, tmp_path, agent)
        r = c.post("/api/sessions/ao-x-w/switch_profile", json={"profile": pick})
        assert r.status_code == 409 and words in r.json()["detail"], (rec, r.json())
        assert not [m for m, _ in agent.calls if m in ("kill", "create")]
    got = _client(monkeypatch, tmp_path, _Agent(_limited(host="worker1"))).get("/api/sessions/ao-x-w/switch_profile")
    assert got.json()["choices"] == [] and got.json()["why"] == "worker1 has not reported its logins"
    unswitched = _Agent(_limited(host="worker1"), node_read={"host": "worker1", "reported": False, "switched": False})
    got = _client(monkeypatch, tmp_path, unswitched).get("/api/sessions/ao-x-w/switch_profile")
    assert got.json()["choices"] == [] and got.json()["why"] == "worker1 is not switched"


NODE_READ = {
    "host": "worker1",
    "passed_at": "2026-12-09T11:00:00Z",
    "link": {"up": True, "since": None, "why": ""},
    "tools": [
        {"adapter": "claude-code",
         "accounts": [{"key": "b1", "label": "paul@w"}, {"key": "b2", "label": "spare@w"}],
         "logins": [{"name": "paul", "account": "b1"}, {"name": "spare", "account": "b2"}]},
        {"adapter": "gemini-cli", "accounts": [], "logins": [{"name": "gem", "account": "g"}]},
    ],
}  # fmt: skip


@pytest.mark.unit
def test_a_nodes_record_lists_its_nodes_reported_logins_and_moves_onto_one(tmp_path, monkeypatch):
    """TD-3165, §4.5a *card: Switch profile…*: a node's record lists the other logins of its tool from its node's last
    report (`tools {host}`), never the home's own; the press kills it and makes the create on the record's host under
    the pick, as a one-press Resume of that record would."""
    agent = _Agent(_limited(host="worker1", id="ao-x-w@worker1"), node_read=NODE_READ)
    c = _client(monkeypatch, tmp_path, agent)
    got = c.get("/api/sessions/ao-x-w@worker1/switch_profile").json()
    assert [x["key"] for x in got["choices"]] == ["claude-code:spare"] and got["blocked"] == ""
    assert got["choices"][0]["label"] == "claude-code:spare · spare@w" and got["why"] == ""
    assert ("tools", {"host": "worker1"}) in agent.calls and ("tools", {}) not in agent.calls
    # the home's own login, which the node's report does not hold, is no choice for it
    r = c.post("/api/sessions/ao-x-w@worker1/switch_profile", json={"profile": "claude-code:other"})
    assert r.status_code == 409 and not [m for m, _ in agent.calls if m in ("kill", "create")]
    r = c.post("/api/sessions/ao-x-w@worker1/switch_profile", json={"profile": "claude-code:spare"})
    assert r.status_code == 200 and r.json() == {"ok": True, "id": "ao-x-w@worker1", "profile": "claude-code:spare"}
    assert [m for m, _ in agent.calls if m in ("kill", "create")] == ["kill", "create"]
    [create] = [kw for m, kw in agent.calls if m == "create"]
    assert create["host"] == "worker1" and create["login"] == "claude-code:spare" and create["profile"] == ""
    assert create["name"] == "w" and create["resume"] == "sess-1" and create["unattended"] is False


@pytest.mark.unit
def test_before_the_switch_over_a_nodes_record_lists_none(tmp_path, monkeypatch):
    """Before the switch-over the choices are `profiles.yml`'s, the home's: a node's record lists none and names
    Resume with changes…, and no node's read is asked for."""
    agent = _Agent(_limited(host="worker1", login=None), node_read=NODE_READ)
    got = _client(monkeypatch, tmp_path, agent, switched=False).get("/api/sessions/ao-x-w/switch_profile").json()
    assert got["choices"] == [] and "Resume with changes" in got["why"]
    assert not [kw for m, kw in agent.calls if m == "tools"]


@pytest.mark.unit
def test_a_start_refused_after_the_kill_lands_on_resume_with_changes_with_the_pick(tmp_path, monkeypatch):
    """§4.5a *card: Switch profile…*: the record is `exited` once killed, so a create the agent refuses answers with
    Resume with changes…'s form, the picked login filled in and the agent's words on it — nothing is lost."""
    agent = _Agent(_limited(), refuse="login claude-code:other is not signed in")
    c = _client(monkeypatch, tmp_path, agent)
    got = c.post("/api/sessions/ao-x-w/switch_profile", json={"profile": "claude-code:other"}).json()
    assert got["ok"] is False and "not signed in" in got["why"]
    assert got["form"].startswith("/new?") and "login=claude-code%3Aother" in got["form"]
    assert "resume=sess-1" in got["form"]


@pytest.mark.unit
def test_before_the_switch_over_it_offers_the_profiles_of_the_records_adapter(tmp_path, monkeypatch):
    """Before the switch-over the choices are `profiles.yml`'s profiles naming the record's adapter, its own left out,
    and the create names the picked profile."""
    from shiftlead import profiles as profiles_mod

    agent = _Agent(_limited(login=None))
    c = _client(monkeypatch, tmp_path, agent, switched=False)
    profs = {
        "paul": profiles_mod.Profile(name="paul", adapter="claude-code"),
        "spare": profiles_mod.Profile(name="spare", adapter="claude-code"),
        "gem": profiles_mod.Profile(name="gem", adapter="gemini-cli"),
    }
    monkeypatch.setattr(profiles_mod, "load", lambda *a, **k: (profs, "paul"))
    got = c.get("/api/sessions/ao-x-w/switch_profile").json()
    assert [x["key"] for x in got["choices"]] == ["spare"]
    assert c.post("/api/sessions/ao-x-w/switch_profile", json={"profile": "spare"}).json()["ok"] is True
    [create] = [kw for m, kw in agent.calls if m == "create"]
    assert create["profile"] == "spare" and "login" not in create


@pytest.mark.unit
def test_the_page_opens_the_dialog_before_any_request_and_leads_to_the_new_session():
    """app.js: the press reads the choices, opens the dialog and sends nothing on Cancel; the Switch posts the pick and
    a refused start follows the form, as Resume's does."""
    import pathlib

    js = (pathlib.Path(__file__).parents[1] / "src/shiftlead/ui/static/app.js").read_text(encoding="utf-8")
    branch = js[js.index('if (action === "switch-profile") {') :][:900]
    assert branch.index("AO.switchProfile(") < branch.index("if (!pick) return;") < branch.index("pressed();")
    assert 'act(id, "switch_profile", { profile: pick })' in branch and "location.href = r.form" in branch
    assert "AO.switchProfile = async function (id, name, hold)" in js
