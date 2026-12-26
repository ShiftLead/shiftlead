"""TD-3622, design §4.4b *A delegate's answer*: in a moved repo the director answers a question for the person on its
entry (`ao decide`), where the ledger's `Delegates:` line grants it, and recommends on one it may not answer."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_director_decide import SEAT, _delegate, _director
from test_moved_presses import ASKED, README, TODAY, ask, entry, head, home, make, origin_entry, passes, step

from sessionorc import director_work, workorders
from sessionorc import ledger as ledger_mod
from sessionorc.agent_common import RpcError
from sessionorc.client import LocalClient
from sessionorc.models import PERSON, MailEntry, now_iso
from shiftlead import cli
from shiftlead.ui import inbox as uiinbox
from shiftlead.ui.settings_page import director_grants

GRANTED = README + f"Delegates: {SEAT} for paul (docs-wording)\n"


def question(
    n: int = 190, *, scope: str = "docs-wording", log: str = ASKED, blocked: str = "decision (paul)", **kw
) -> str:
    fields = {"Scope": scope} if scope else {}
    return entry(n, blocked=blocked, body=ask(log=log, **kw), **fields)


async def seat(agent, root: Path, tmp_path, monkeypatch) -> str:
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
    await home(agent, root, monkeypatch)
    _delegate()
    await agent._director_work_pass(agent.sessions[d])
    return d


def decide(agent, d: str, **kw):
    args = {"ref": "repo#TD-190", "answer": "Go", "why": "the preference", "for_": "person", **kw}
    return agent.rpc_entry_decide(caller=d, **args)


async def test_a_granted_question_is_answered_in_one_write_with_one_act_record(agent, tmp_path, forge, monkeypatch):
    # a lower-numbered entry asking under another scope: the answer's scope is its own entry's
    root = make(tmp_path, forge, {100: question(100, scope="naming"), 190: question()}, readme=GRANTED)
    d = await seat(agent, root, tmp_path, monkeypatch)
    before = head(root)
    got = await decide(agent, d)
    assert (got["person"], got["scope"], got["outcome"], got["repo"], got["id"]) == (
        "paul", "docs-wording", "lifted", "repo", "TD-190"
    )  # fmt: skip
    text = origin_entry(root, 190)
    assert "Blocked by" not in text
    assert re.search(rf"gate lifted: decision \(paul\) — by {SEAT} for paul \(docs-wording\); answer \"Go\"", text), (
        text
    )
    assert passes(root) == f"shiftlead: person answer TD-190 (session {SEAT})"
    assert head(root) != before
    acts = [e for e in agent.person_inbox if e.shows == "act"]
    assert [(e.id, e.about) for e in acts] == [(got["act"], "repo#TD-190")]
    assert acts[0].text.startswith('answered for you: "Go" — the preference')


NOT_YET = f'- {(TODAY - timedelta(days=1)).isoformat()}: kept waiting: decision (paul) — by paul; answer "Not yet"'
ANSWERED = f'- {(TODAY - timedelta(days=5)).isoformat()}: answered: decision (paul) — by paul; answer "Hold: later"'


@pytest.mark.parametrize(
    "kw, entry_text, readme, words",
    [
        ({}, entry(190, blocked="step (paul)", body=step()), GRANTED, "not a decision"),
        ({"answer": "Hold: <note>"}, question(), GRANTED, "never a form"),
        ({"answer": "Maybe"}, question(), GRANTED, "word for word"),
        ({"answer": "Not yet"}, question(), GRANTED, "the person's alone"),
        ({}, question(log=f"{ASKED}\n{NOT_YET}", blocked="decision (paul)").replace(
            "**Owner:**", f"**Asks again:** {(TODAY + timedelta(days=9)).isoformat()}\n**Owner:**"
        ), GRANTED, "the person said not yet"),
        ({}, question(log=f"{ASKED}\n{ANSWERED}"), GRANTED, "you answered"),
        ({}, question(log=f"{ASKED}\n{ANSWERED}", blocked="decision (paul), TD-191"), GRANTED, "you answered"),
        ({}, question(scope=""), GRANTED, "no Scope"),
        ({}, question(scope="naming"), GRANTED, "rule 2: no faultless Delegates: grant covers director for paul"),
        ({}, question(), README, "rule 2"),
        ({"for_": "me"}, question(), GRANTED, "--for person"),
        ({"why": " "}, question(), GRANTED, "needs --why"),
        ({"ref": "repo#TD-999"}, question(), GRANTED, "not an open entry"),
        ({"ref": "other#TD-190"}, question(), GRANTED, "not a registered repo"),
        ({"ref": "TD-190"}, question(), GRANTED, "name it <repo>#TD-n"),
    ],
)  # fmt: skip
async def test_each_refusal_in_its_words_and_nothing_lands(
    agent, tmp_path, forge, monkeypatch, kw, entry_text, readme, words
):
    entries = {190: entry_text, 191: entry(191)}
    root = make(tmp_path, forge, entries, readme=readme)
    d = await seat(agent, root, tmp_path, monkeypatch)
    before = head(root)
    with pytest.raises(RpcError, match=re.escape(words)):
        await decide(agent, d, **kw)
    assert head(root) == before and not [e for e in agent.person_inbox if e.shows == "act"]


async def test_only_the_director_under_its_delegation_answers(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: question()}, readme=GRANTED)
    d = await seat(agent, root, tmp_path, monkeypatch)
    before = head(root)
    for caller in (None, "ao-someone"):
        with pytest.raises(RpcError, match="not the director"):
            await decide(agent, caller)
    _delegate(delegate=())
    with pytest.raises(RpcError, match="decide not delegated"):
        await decide(agent, d)
    _delegate(work="off")
    with pytest.raises(RpcError, match="director.work is off"):
        await decide(agent, d)
    assert head(root) == before


async def test_each_command_given_the_other_kind_of_repo_names_the_right_one(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: question()}, readme=GRANTED)
    d = await seat(agent, root, tmp_path, monkeypatch)
    with pytest.raises(RpcError, match="ao decide repo#TD-n"):
        await agent.rpc_board_decide(caller=d, repo="repo", key="board:0000000b", answer="Go", why="w", for_="person")
    agent._repos[str(root)]["ledger"] = {"entries": []}  # an old repo's reading: no `moved`
    with pytest.raises(RpcError, match="ao board decide repo board:<key>"):
        await decide(agent, d)


def test_ao_decide_parses_and_is_the_homes(monkeypatch):
    from sessionorc import modes

    seen = {}
    monkeypatch.setattr(cli, "call_sync", lambda method, **kw: seen.update(method=method, **kw) or {
        "repo": "repo", "id": "TD-190", "person": "paul", "answer": "Go", "act": "m-1"
    })  # fmt: skip
    assert cli.main(["decide", "repo#TD-190", "--answer", "Go", "--for", "person", "--why", "w"]) == 0
    assert seen == {"method": "entry_decide", "ref": "repo#TD-190", "answer": "Go", "why": "w", "for_": "person"}
    assert "entry_decide" in modes.FORWARDED and "entry_decide" in modes.DECIDES


# -- the reading: scope and granted, the card's grants, the watch ----------------------------------------------------


def _reading(root: Path) -> dict:
    return ledger_mod.reading(root, datetime.now(UTC), with_history=False)


def test_the_reading_carries_the_grants_and_ao_repo_says_granted(tmp_path, forge):
    root = make(tmp_path, forge, {190: question(), 191: question(191, scope="naming")}, readme=GRANTED)
    led = _reading(root)
    assert led["delegates"] == [{"delegate": SEAT, "person": "paul", "scopes": ["docs-wording"]}]
    r = {"ledger": led}
    cli._granted(r, "Director")
    assert {n["id"]: (n["scope"], n["granted"]) for n in led["needs"]} == {
        "TD-190": ("docs-wording", True),
        "TD-191": ("naming", False),
    }
    cli._granted(r, None)
    assert not any(n["granted"] for n in led["needs"]), "no director seat: none"
    grants = director_grants({str(root): {"name": "repo", "root": str(root), "ledger": led}}, SEAT)
    assert grants == [{"repo": "repo", "grants": [{"person": "paul", "scopes": ["docs-wording"]}]}]
    assert workorders.grants_of(led, "someone") == []


def test_a_faulty_delegates_line_in_the_ledger_grants_nothing(tmp_path, forge):
    root = make(tmp_path, forge, {190: question()}, readme=README + "Delegates: paul for paul (docs-wording)\n")
    assert _reading(root)["delegates"] == []


def test_a_question_asked_on_an_entry_changes_the_watchs_digest(tmp_path, forge):
    root = make(tmp_path, forge, {190: entry(190)}, readme=GRANTED)
    led = _reading(root)
    asked = {**led, "needs": [{"id": "TD-190", "kind": "decision", "state": "now"}]}
    digest = lambda x: director_work.watch_digest({"r": {"name": "repo", "root": "/r", "ledger": x}}, [])  # noqa: E731
    assert digest(led) != digest(asked)


# -- the recommendation on a question ----------------------------------------------------------------------------------


async def test_a_recommend_joins_an_entrys_question_and_closes_with_it(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: question(), 191: entry(191)}, readme=GRANTED)
    d = await seat(agent, root, tmp_path, monkeypatch)
    monkeypatch.setattr(director_work, "live", lambda p, named, here: ("open", ""))

    async def send(about: str) -> str:
        got = await agent.rpc_msg(
            caller=d, to=["person"], kind="note", text="Take Go.", shows="recommend", about=about, again=True
        )
        return got["entry"]["id"]

    with pytest.raises(RpcError, match="no open question"):
        await send("repo#TD-191")
    mid = await send("repo#TD-190")
    held = next(e for e in agent.person_inbox if e.id == mid)
    assert held.joins == "repo#TD-190"
    await agent._director_notes(datetime.now(UTC))
    assert mid in {e.id for e in agent.person_inbox}, "its question stands"
    later = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()
    agent._repos[str(root)]["ledger"] = {**agent._repos[str(root)]["ledger"], "needs": [], "at": later}
    await agent._director_notes(datetime.now(UTC))
    assert mid not in {e.id for e in agent.person_inbox}


async def test_a_recommend_on_another_persons_question_is_refused(agent, tmp_path, forge, monkeypatch):
    readme = GRANTED + "People: paul, kim\n"
    root = make(tmp_path, forge, {190: question(blocked="decision (kim)")}, readme=readme)
    d = await seat(agent, root, tmp_path, monkeypatch)
    monkeypatch.setattr(director_work, "live", lambda p, named, here: ("open", ""))
    assert [n["person"] for n in _reading(root)["needs"]] == ["kim"]
    with pytest.raises(RpcError, match="no open question"):
        await agent.rpc_msg(
            caller=d, to=["person"], kind="note", text="Take Go.", shows="recommend", about="repo#TD-190", again=True
        )


async def test_an_answer_on_another_holders_gate_still_says_the_entrys_scope(agent, tmp_path, forge, monkeypatch):
    readme = GRANTED + "People: paul, kim\nAnswered by: any\n"
    root = make(tmp_path, forge, {190: question(blocked="decision (kim)")}, readme=readme)
    d = await seat(agent, root, tmp_path, monkeypatch)
    got = await decide(agent, d)
    assert (got["person"], got["scope"]) == ("paul", "docs-wording")


def test_a_recommend_is_drawn_under_its_entrys_row_and_leaves_its_own_section(tmp_path, forge):
    root = make(tmp_path, forge, {190: question()}, readme=GRANTED)
    note = {
        "id": "m-rec", "kind": "note", "shows": "recommend", "joins": "repo#TD-190", "text": "Take Go.",
        "about": "repo#TD-190", "from": "ao-d", "to": [PERSON], "at": now_iso(),
    }  # fmt: skip
    repos = {str(root): {"name": "repo", "root": str(root), "ledger": _reading(root)}}
    lf = uiinbox.ledger_for_you(repos, [], inbox=[note])
    (row,) = [r for g in lf["groups"] for r in g["rows"]]
    assert [r["text"] for r in row["director_recommends"]] == ["Take Go."]
    assert lf["recommended"] == ["m-rec"]
    sections = uiinbox.inbox_sections([note], entries_open=lf["entries"], recommended=lf["recommended"])
    assert not [e for got in sections.values() if isinstance(got, list) for e in got if e.get("id") == "m-rec"]
    assert sections["director_open"]
    from shiftlead.ui.app import templates

    html = templates.env.get_template("ledger_for_you.html").render(lf=lf, origin="")
    assert "The director recommends: Take Go." in html and "data-director" in html


# -- a gap the person answered File it to, with no question seat -----------------------------------------------------


async def test_a_gap_in_a_moved_repo_with_no_question_seat_is_an_entry_with_a_step(
    agent, tmp_path, forge, monkeypatch, capsys
):
    root = make(tmp_path, forge, {190: entry(190)}, readme=GRANTED)
    await home(agent, root, monkeypatch)
    monkeypatch.setattr("sessionorc.hosts.Host.repos", lambda self: [str(root)])

    async def take(where):
        return "TD-200", None

    monkeypatch.setattr(agent, "_take_id", take)
    held = MailEntry(
        id="m-gap", from_="ao-d", to=[PERSON], at=now_iso(), kind="ask", about="repo#gap:x",
        text="Nothing checks the docs.\n\nFile a check for them.",
    )  # fmt: skip
    got = await agent._file_approved(None, held, director_work.gap_of(held))
    assert (got["filed"], got["board"]) == ("TD-200", None)
    text = origin_entry(root, 200)
    assert "step (paul)" in text and "Nothing checks the docs. File a check for them." in text
    assert not (root / "docs" / "user_attention").exists()
    cli._approved_prose(got)
    said = capsys.readouterr().out
    assert said == "m-gap filed in repo: TD-200, an entry with a step for you (no question seat)\n"


def test_the_org_counts_a_recommend_under_a_ledger_row_as_the_inbox_does(tmp_path, forge, monkeypatch):
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as uiapp

    root = make(tmp_path, forge, {190: question()}, readme=GRANTED)
    home_ = tmp_path / "ui-home"
    home_.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home_))
    note = {
        "id": "m-rec", "kind": "note", "shows": "recommend", "joins": "repo#TD-190", "text": "Take Go.",
        "about": "repo#TD-190", "from": "ao-d", "to": [PERSON], "at": now_iso(),
    }  # fmt: skip
    answers = {
        "list": [],
        "inbox": {"id": PERSON, "entries": [note], "threads": {}, "sends": [], "unread": 0},
        "repos": {str(root): {"name": "repo", "root": str(root), "ledger": _reading(root)}},
        "host": {"host": "kmaster", "home": "kmaster", "mode": "home", "home_reachable": True, "links": {}},
    }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call(self, method, **params):
            return answers.get(method, {})

    monkeypatch.setattr(uiapp, "LocalClient", FakeClient)
    seen = []
    real = uiapp.tab_counts
    monkeypatch.setattr(uiapp, "tab_counts", lambda secs: seen.append(real(secs)) or seen[-1])
    with TestClient(uiapp.create_app()) as client:
        assert client.get("/").status_code == 200
    assert seen and seen[-1]["person_fyi"] == 0
