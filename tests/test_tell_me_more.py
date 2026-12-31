"""TD-4169 — design §4.9i *Tell me more*, §4.5a *Queue card: a question: Tell me more*: on a question's item the card's
button is **Tell me more**, whose press starts the person's own session on the entry the question is about, holding
nothing, told to explain the question and then record the answer; and the home witnesses that press as `tell-me-more`,
and every other press of **Start session** as `start-session`, once per question it bears on."""

from __future__ import annotations

from typing import Any

import pytest
from test_queue_start import _q, _rec
from test_ui_inbox_ledger import MANAGER, _e, _form, _start_world
from test_ui_queue import row

from sessionorc.reports import branch_ref
from shiftlead import repoconfig
from shiftlead.ui.queue import card_session, item_start, question_of

pytestmark = pytest.mark.unit

CARD = "samscrape#TD-020"
TELL = {"repo": "samscrape", "id": "TD-012", "card": CARD, "item": "samscrape#TD-012", "tell": True}


def _boards(tmp_path, context: str = "TD-12") -> dict:
    """The repo's board reading holding one undecided `decide` line."""
    root = str((tmp_path / "samscrape").resolve())
    item = {"key": "board:91aa0c3e", "text": "which name?", "kind": "decide", "context": context, "answers": ["a", "b"]}
    return {
        "today": "2026-12-30",
        "boards": [{"root": root, "board": f"{root}/docs/user_attention.md", "items": [item]}],
    }


def _facts(tmp_path, **kw: Any) -> dict:
    return {
        "ledger": {
            "entries": [
                _e("TD-9", type="debt"),
                _e("TD-12", owner="grinder", type="feature", blocked_by=["decision (paul)"]),
                _e("TD-20", page="pickable", owner="grinder"),
            ]
        },
        **kw,
    }


def _world(tmp_path, monkeypatch, *, fleet=(), **kw: Any):
    """`_start_world` over the card around TD-20 (TD-9 the person's step, TD-12 their question), the home's witnessed
    presses collected."""
    from shiftlead.ui import app as ui

    kw.setdefault("queue", _q())
    kw.setdefault("inbox", [])
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER, *fleet], **kw)
    for s in fleet:
        s["repo"] = str(repo.resolve())
    presses: list[tuple[str, str]] = []
    base = ui.LocalClient

    class Witness(base):  # type: ignore[misc, valid-type]
        async def call(self, method, **k):
            if method == "witness_press":
                presses.append((k["word"], k["target"]))
                return {"recorded": "w"}
            return await super().call(method, **k)

    monkeypatch.setattr(ui, "LocalClient", Witness)
    monkeypatch.setattr(ui, "_START_LOCKS", {})
    monkeypatch.setattr(ui, "_STARTING", {})
    return repo, c, created, presses


def _button(html: str, item: str) -> str:
    """The text of the item's own start button on the drawn page."""
    at = html.index(f'data-item="{item}"')
    return html[html.index(">", at) + 1 : html.index("</button>", at)]


# -- what is a question -----------------------------------------------------------------------------------------


def test_a_question_is_an_entrys_decision_or_a_decide_line_and_nothing_else():
    ledger = {"row": "ledger", "name": "s", "id": "TD-012", "why": "decision"}
    assert question_of(ledger) == ("entry", "s:TD-012", "s#TD-012")
    for not_one in ({"why": "yours"}, {"step": True}, {"look": True}):
        assert question_of({**ledger, **not_one}) is None
    line = {"row": "board", "kind": "decide", "repo_name": "s", "key": "board:k", "context": "TD-9, TD-20"}
    assert question_of(line) == ("decide", "s:board:k", "s#TD-009"), "the first entry its Context names"
    assert question_of({**line, "context": "#12"}) == ("decide", "s:board:k", ""), "naming no entry"
    for not_one in ({"kind": "act"}, {"decided": "a"}, {"pair": True}):
        assert question_of({**line, **not_one}) is None
    assert question_of({"kind": "ask", "id": "m-1"}) is None and question_of({"row": "red_pr"}) is None


def test_tell_starts_on_the_questions_entry_only_where_it_is_open():
    card = _q()["cards"][0]
    got = item_start(card, "board:bb", [], "", "samscrape#TD-012", {"samscrape#TD-012"})
    assert (got["tell"], got["ref"]) == (True, "TD-012"), "not the card's start, TD-009"
    closed = item_start(card, "board:bb", [], "", "samscrape#TD-012", set())
    assert "tell" not in closed and closed["ref"] == "TD-009", "no gate to lift: Start session as before"
    none = item_start(card, "board:bb", [], "", "", {"samscrape#TD-012"})
    assert "tell" not in none, "a board line that names no entry keeps Start session"


def test_the_card_draws_tell_me_more_on_a_question_and_start_session_elsewhere(tmp_path, monkeypatch):
    repo, c, created, _ = _world(tmp_path, monkeypatch, facts=_facts(tmp_path))
    html = c.get("/queue").text
    assert _button(html, "samscrape#TD-012") == "Tell me more"
    assert _button(html, "samscrape#TD-009") == "Start session", "a step of the person's asks nothing"
    header = html[: html.index('data-item="')]
    assert ">Tell me more<" not in header, "the header's button stays Start session"


# -- the press --------------------------------------------------------------------------------------------------


def test_tell_me_more_starts_a_session_that_holds_nothing_and_records_the_answer(tmp_path, monkeypatch):
    repo, c, created, presses = _world(tmp_path, monkeypatch, facts=_facts(tmp_path))
    r = c.post("/api/ledger/start", json=TELL)
    assert r.status_code == 200 and r.json()["name"] == "with-td-12", r.text
    (kw,) = created
    assert (kw["name"], kw["worktree"], kw["lane"]) == ("with-td-12", "with-td-12", []), "nobody holds it, yet `with-`"
    assert kw["controllers"] == [], "a session with a controller cannot lift the person's gate (cadence §2.4.7)"
    assert kw["unattended"] is False and kw["team"] == "sam-grind"
    assert branch_ref(kw["name"]) is None, "no claim is derived, so the lifted entry is a team's to take"
    prompt = kw["prompt"]
    assert prompt.startswith("I opened this session from the Queue with Tell me more on samscrape#TD-012, ")
    assert "under 150 words" in prompt and "say where you disagree with the card" in prompt
    assert '`agent-cadence lift TD-12 --answer "<label>"`' in prompt
    assert repoconfig.WORK_CLOSE not in prompt
    assert "This is the card as the Queue drew it" in prompt, "it carries the card"
    assert presses == [("tell-me-more", "entry samscrape:TD-12 -")]


def test_a_board_lines_button_starts_on_the_entry_it_names_not_the_cards_start(tmp_path, monkeypatch):
    repo, c, created, presses = _world(tmp_path, monkeypatch, facts=_facts(tmp_path, boards=_boards(tmp_path)))
    assert _button(c.get("/queue").text, "board:91aa0c3e") == "Tell me more"
    r = c.post("/api/ledger/start", json={**TELL, "item": "board:91aa0c3e"})
    assert r.status_code == 200 and r.json()["name"] == "with-td-12", r.text
    assert "Tell me more on board:91aa0c3e, a question about TD-12 " in created[0]["prompt"]
    assert presses == [("tell-me-more", "decide samscrape:board:91aa0c3e -")]


def test_beside_a_holder_its_sentence_leaves_the_answer_to_this_session(tmp_path, monkeypatch):
    holder = _rec("ao-samscrape-g1", "", "TD-12", name="grinder-1")
    repo, c, created, _ = _world(tmp_path, monkeypatch, fleet=[holder], facts=_facts(tmp_path))
    assert c.post("/api/ledger/start", json=TELL).status_code == 200
    prompt = created[0]["prompt"]
    assert "TD-12 is held by grinder-1" in prompt and "Recording my answer is still yours to do." in prompt
    assert "open no PR of your own" not in prompt


def test_the_persons_own_session_is_opened_and_nothing_is_recorded(tmp_path, monkeypatch):
    mine = _rec("ao-samscrape-with-td-12", "", name="with-td-12", unattended=False)
    repo, c, created, presses = _world(tmp_path, monkeypatch, fleet=[mine], facts=_facts(tmp_path))
    assert card_session(_q()["cards"][0], [mine], on="samscrape#TD-012")["own"] == mine["id"]
    assert _button(c.get("/queue").text, "samscrape#TD-012") == "Open session"
    r = c.post("/api/ledger/start", json=TELL)
    assert r.json() == {"ok": True, "focus": mine["id"]} and created == [] and presses == []


def test_a_question_that_is_gone_is_refused_and_records_nothing(tmp_path, monkeypatch):
    repo, c, created, presses = _world(tmp_path, monkeypatch, facts=_facts(tmp_path))
    r = c.post("/api/ledger/start", json={**TELL, "id": "TD-009", "item": "samscrape#TD-009"})
    assert r.status_code == 409 and "no longer asks a question about TD-9" in r.json()["detail"], r.text
    assert c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-012", "tell": True}).status_code == 400
    assert created == [] and presses == []


def test_the_form_road_ticks_no_controller_and_is_recorded(tmp_path, monkeypatch):
    repo, c, created, presses = _world(tmp_path, monkeypatch, facts=_facts(tmp_path), refuse="no room")
    q, why = _form(c.post("/api/ledger/start", json=TELL))
    assert why == "no room" and q["name"] == "with-td-12" and q["nobody"] == "1"
    assert "controllers" not in q and "lane" not in q
    assert presses == [("tell-me-more", "entry samscrape:TD-12 -")]
    page = c.get("/new", params=q).text
    assert 'data-nobody="1"' in page, "the form's script ticks neither the role's controllers nor the team's manager"


def test_the_header_records_one_start_session_for_each_question_on_the_card(tmp_path, monkeypatch):
    repo, c, created, presses = _world(tmp_path, monkeypatch, facts=_facts(tmp_path, boards=_boards(tmp_path, "TD-20")))
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-009", "card": CARD})
    assert r.status_code == 200 and r.json()["ok"], r.text
    assert sorted(presses) == [
        ("start-session", "decide samscrape:board:91aa0c3e -"),
        ("start-session", "entry samscrape:TD-12 -"),
    ]
    assert created[0]["controllers"] == [MANAGER["id"]], "Start session is as before"


@pytest.mark.parametrize(("ref", "recorded"), [("TD-12", ["entry samscrape:TD-12 -"]), ("TD-9", [])])
def test_an_inbox_row_press_records_its_own_entrys_question(tmp_path, monkeypatch, ref, recorded):
    repo, c, created, presses = _world(tmp_path, monkeypatch, facts=_facts(tmp_path))
    assert c.post("/api/ledger/start", json={"repo": "samscrape", "id": ref}).status_code == 200
    assert presses == [("start-session", t) for t in recorded]


def test_a_card_that_asks_nothing_and_a_refused_press_record_nothing(tmp_path, monkeypatch):
    top = row("samscrape", "TD-020", "top", key="2|1|000020")
    quiet = {"cards": [{**_q()["cards"][0], "top": top, "rows": [], "start": "samscrape#TD-020"}]}
    facts = {"ledger": {"entries": [_e("TD-20", page="pickable", owner="grinder")]}}
    repo, c, created, presses = _world(tmp_path, monkeypatch, queue=quiet, facts=facts)
    assert c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-020", "card": CARD}).status_code == 200
    assert created and presses == []
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-012", "card": CARD})
    assert r.status_code == 409 and presses == []
