"""TD-912, design §4.4 *One owner* (`start`); §4.5 screen 12 *Three verbs: Start session*; §4.5a *Queue
card: Start session / Open session*, *Inbox row: ledger entry: Start session*: once per card, the person's own
session on the card's `start` entry — its one `Owner: paul` entry, else its first `decision (paul)` entry, else its
top entry, by key alone — told the card's entries; **Open session** while the person's own session holds any of
them; beside another holder of `start` the person's own session starts beside it, never refused (TD-1984)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from attached import drawn as drawn_attach
from conftest import scratch_dir
from test_queue import NOW, _by_id, _cards, _entry, _repo
from test_ui_inbox_ledger import MANAGER, _start_world
from test_ui_queue import card, client, fake, queue, row

from sessionorc.queue import card_entries
from shiftlead import repoconfig
from shiftlead.ui.queue import card_session, item_ref, item_start, queue_view, waits_on_me


def _read(tmp: Path, entries: list[str], **marks: dict[str, Any]) -> dict[str, dict[str, Any]]:
    root, r = _repo(tmp, "r", entries)
    for e in r["ledger"]["entries"]:
        e.update(marks.get(e["id"].replace("-", "_"), {}))
    return _by_id(_cards({root: r}))


# -- the reading's `start` and the card's ids ---------------------------------------------------------------


def test_start_is_the_one_owned_entry_else_the_first_decision_else_the_top_by_key_alone(tmp_path):
    cards = _read(tmp_path, [
        # one `Owner: paul` entry beside a decision: the owned one
        _entry(1, "top", Priority="High"),
        _entry(2, "a decision", Priority="High", Blocked_by="TD-001, decision (paul)"),
        _entry(3, "mine", Priority="Medium", Owner="paul", Blocked_by="TD-001, decision (paul)"),
        # two `Owner: paul` entries, each gated (TD-1374): no one owned entry, so the first decision by key
        _entry(10, "top", Priority="High"),
        _entry(11, "mine", Priority="High", Owner="paul", Blocked_by="TD-010, decision (paul)"),
        _entry(12, "mine too", Priority="High", Owner="paul", Blocked_by="TD-010, decision (paul)"),
        _entry(13, "a later decision", Priority="Low", Blocked_by="TD-010, decision (paul)"),
        _entry(14, "the first decision", Priority="Medium", Blocked_by="TD-010, decision (paul)"),
        # two owned and no decision: an Owner alone holds nothing (TD-1375), so the top entry
        _entry(20, "top", Priority="High"),
        _entry(21, "mine", Priority="High", Owner="paul", Blocked_by="TD-020"),
        _entry(22, "mine too", Priority="High", Owner="paul", Blocked_by="TD-020"),
        # nothing of the person's: the top entry
        _entry(30, "top", Priority="High"),
        _entry(31, "a build", Priority="High", Blocked_by="TD-030"),
        # an old clock's `held` mark is read as nothing (TD-1297): the decision is chosen as any is
        _entry(40, "top", Priority="High"),
        _entry(41, "a decision", Priority="High", Blocked_by="TD-040, decision (paul)"),
    ], TD_041={"held": {"at": NOW.isoformat()}})  # fmt: skip
    start = {k: c["start"] for k, c in cards.items()}
    assert start == {
        "r#TD-001": "r#TD-003",
        "r#TD-010": "r#TD-011",
        "r#TD-020": "r#TD-020",
        "r#TD-030": "r#TD-030",
        "r#TD-040": "r#TD-041",
    }
    # two readings, one entry: the choice reads nothing a press changes
    assert {k: c["start"] for k, c in _read(tmp_path / "again", [
        _entry(1, "top", Priority="High"),
        _entry(2, "a decision", Priority="High", Blocked_by="TD-001, decision (paul)"),
        _entry(3, "mine", Priority="Medium", Owner="paul", Blocked_by="TD-001, decision (paul)"),
    ]).items()} == {"r#TD-001": "r#TD-003"}  # fmt: skip


def test_the_cards_ids_are_its_decide_and_do_entries_then_the_rest_in_key_order(tmp_path):
    cards = _read(tmp_path, [
        _entry(10, "top", Priority="High"),
        _entry(11, "a low decision", Priority="Low", Blocked_by="TD-010, decision (paul)"),
        _entry(12, "mine", Priority="High", Owner="paul", Blocked_by="TD-010, decision (paul)"),
        _entry(13, "mine, an old clock mark", Priority="High", Owner="paul", Blocked_by="TD-010, decision (paul)"),
        _entry(14, "a build", Priority="Medium", Blocked_by="TD-010"),
    ], TD_013={"held": {"at": NOW.isoformat()}})  # fmt: skip
    mine, rest = card_entries(cards["r#TD-010"])
    assert mine == ["r#TD-012", "r#TD-013", "r#TD-011"], "a `held` mark is no state since TD-1297: TD-013 is a want"
    assert rest == ["r#TD-010", "r#TD-014"]


# -- who a card's press meets -------------------------------------------------------------------------------


G1 = {"id": "g1", "name": "grinder-1", "branch": "", "pr": None, "review_pr": None, "git_branch": ""}


def _rec(rid: str, repo: str, *refs: str, unattended: bool = True, state: str = "working", name: str = "") -> dict:
    claims = [{"ref": r, "status": "claimed"} for r in refs]
    return {"id": rid, "name": name or rid, "repo": repo, "state": state, "unattended": unattended, "progress": claims}


def _card() -> dict:
    return {**card(row("s", "TD-020", "top"), [row("s", "TD-009", "mine", needs="owner", depth=1, parent="s#TD-020")]),
            "start": "s#TD-009"}  # fmt: skip


def test_card_session_opens_the_persons_own_and_names_another_holder_of_start():
    c = _card()
    assert card_session(c, []) == {"start": "s#TD-009", "own": "", "other": {}}
    # the person's own session on any entry of the card, the one holding `start` first
    own = [_rec("p2", "/x/s", "TD-20", unattended=False), _rec("p1", "/x/s", "TD-9", unattended=False)]
    assert card_session(c, own)["own"] == "p1"
    assert card_session(c, own[:1])["own"] == "p2"
    # before the tick derives its claim, a session named `td-<n>` in the entry's repo holds it
    assert card_session(c, [_rec("ao-s-td-9", "/x/s", unattended=False, name="td-9")])["own"] == "ao-s-td-9"
    # a worker on `start`, none of the person's: the holder as a small dict, which hides no button (TD-1984)
    assert card_session(c, [_rec("g1", "/x/s", "TD-009", name="grinder-1")]) == {
        "start": "s#TD-009",
        "own": "",
        "other": G1,
    }
    # the person's own `with-td-` session counts as theirs on that entry, beside the holder (TD-1984)
    beside = _rec("p3", "/x/s", unattended=False, name="with-td-9-2")
    assert card_session(c, [_rec("g1", "/x/s", "TD-009", name="grinder-1"), beside]) == {
        "start": "s#TD-009",
        "own": "p3",
        "other": {},
    }
    # a worker on another entry, an ended session, another repo's: nothing met
    others = [_rec("g1", "/x/s", "TD-020"), _rec("p", "/x/s", "TD-9", unattended=False, state="closed")]
    assert card_session(c, [*others, _rec("q", "/x/other", "TD-9", unattended=False)])["own"] == ""
    assert card_session(c, others)["other"] == {}


def test_the_card_draws_start_session_beside_another_holder_or_open_session(tmp_path, monkeypatch):
    q = queue()
    for c in q["cards"]:
        c["start"] = c["id"]
    held = q["cards"][0]  # s#TD-10, held by grinder-1 (`g1`)

    def page(fleet: list[dict]) -> str:
        class Fake(fake(q)):
            async def call(self, method, **kw):
                return fleet if method == "list" else await super().call(method, **kw)

        return client(monkeypatch, tmp_path, Fake).get("/queue").text

    def head(html: str, cid: str) -> str:
        i = html.index(f'data-card="{cid}"')
        return html[i : html.index('<div class="qbody">', i)]

    html = page([_rec("g1", "/x/s", "TD-10", name="grinder-1")])
    assert ">Start session<" in head(html, held["id"]), "another holds `start`: drawn all the same (TD-1984)"
    up = head(html, "s#TD-20")
    assert ">Start session<" in up and 'data-card="s#TD-20"' in up and 'data-ref="TD-20"' in up
    assert 'data-repo="s"' in up and 'data-act="ledger_start"' in up
    html = page([_rec("mine", "/x/s", "TD-21", unattended=False)])
    assert ">Open session<" in head(html, "s#TD-20") and ">Start session<" not in head(html, "s#TD-20")
    # the view carries what the button reads
    v = queue_view(q, NOW, fleet=[_rec("mine", "/x/s", "TD-21", unattended=False)])
    assert v["up_next"][0]["session"] == {"start": "s#TD-20", "own": "mine", "other": {}}


# -- the road, widened (`/api/ledger/start` with `card`) ----------------------------------------------------


def _q(start: str = "samscrape#TD-009") -> dict:
    """One card around TD-20 (pickable): TD-9 the person's own, TD-12 their decision."""
    top = row("samscrape", "TD-020", "top", key="2|1|000020")
    rows = [
        row("samscrape", "TD-009", "mine", needs="owner", key="2|1|000009", depth=1, parent="samscrape#TD-020"),
        row("samscrape", "TD-012", "decide", needs="decision", key="1|1|000012", depth=1, parent="samscrape#TD-020"),
    ]
    return {"cards": [{**card(top, rows), "start": start}]}


CLOSING = (
    "Read the entry, check the code and the design for what is already built or decided, and tell me in a few lines "
    "what it asks of me and what you would do first."
)
# TD-2427 (§4.10 *Where the rule is held*): `work.md`'s own line on naming work, after the closing sentence
NAMING = (
    "**Naming work for the person** (design §4.10 *How work is named in text for the person*): where a text names "
    "work, an entry is `TD-n` (`<repo>#TD-n` across repos) and comes first, a pull request `#n` (`<repo>#n`; GitLab "
    "`!n`), never a message id — say what the message was; no text need open with an id, since the card's head "
    "names its entry."
)
TAIL = f"{CLOSING}\n\n{NAMING}"


def bare(prompt: str) -> str:
    """The prompt with its card block (TD-1903) taken out, as one paragraph: a test about the id lists reads them."""
    head, sep, rest = prompt.partition(".\n\nThis is the card as the Queue drew it")
    return head + ". " + rest.split("— end of the card —\n\n", 1)[1] if sep else prompt


def test_a_card_press_starts_on_its_start_with_the_queue_prompt_and_the_cards_ids(tmp_path, monkeypatch):
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_q())
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-009", "card": "samscrape#TD-020"})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "id": "ao-samscrape-td-9", "name": "td-9"}, "the ledger's own spelling"
    (kw,) = created
    assert kw["worktree"] == "td-9" and kw["lane"] == ["TD-9"] and kw["unattended"] is False
    assert kw["prompt"] == (
        "I opened this session from the Queue to work TD-9 of samscrape's ledger (docs/technical_debt.md) myself: "
        "it waits on me (its owner is me). Its entries are: waits on me — samscrape#TD-012, samscrape#TD-009; "
        f"the rest — samscrape#TD-020. {TAIL}"
    )


def test_a_card_press_names_the_cards_mail_item_among_waits_on_me(tmp_path, monkeypatch):
    """The road's own `card_mail` read (TD-1256): an ask about TD-12 is a Decide item of the card, so the prompt's
    *waits on me* names its id after the card's ledger entries — not the ledger entries alone."""
    from test_ui_inbox import entry

    ask = entry("m-41", "ask", from_="ao-samscrape-manager-sam", about="samscrape#TD-012", text="which name?")
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_q(), inbox=[ask])
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-009", "card": "samscrape#TD-020"})
    assert r.status_code == 200, r.text
    (kw,) = created
    assert (
        "Its entries are: waits on me — samscrape#TD-012, samscrape#TD-009, m-41; the rest — samscrape#TD-020."
        in kw["prompt"]
    )


def test_a_card_with_nothing_of_the_persons_starts_on_its_top_entry_with_the_card_key(tmp_path, monkeypatch):
    q = {"cards": [{**card(row("samscrape", "TD-020", "top")), "start": "samscrape#TD-020"}]}
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=q)
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-020", "card": "samscrape#TD-020"})
    assert r.status_code == 200, r.text
    (kw,) = created
    assert kw["name"] == "td-20", "a pickable entry: not *for you*, started all the same from its card"
    assert kw["prompt"] == repoconfig.work_text("TD-20", "samscrape", "docs/technical_debt.md", "card", "Queue",
                                                rest=["samscrape#TD-020"])  # fmt: skip
    assert kw["prompt"].startswith(
        "I opened this session from the Queue to work the card around TD-20 of samscrape's ledger "
        "(docs/technical_debt.md). Its entries are: waits on me — none; the rest — samscrape#TD-020. "
    )


def test_a_stale_card_press_is_refused_and_starts_nothing(tmp_path, monkeypatch):
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_q())
    # the card's `start` moved on: TD-12 is not it
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-012", "card": "samscrape#TD-020"})
    assert r.status_code == 409 and "no longer the entry this card starts on" in r.text
    # the card is gone
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-009", "card": "samscrape#TD-099"})
    assert r.status_code == 409 and "no longer open" in r.text
    assert created == []


def test_a_card_press_goes_to_the_persons_session_and_starts_beside_another_holder_of_start(tmp_path, monkeypatch):
    def press(name: str, holder: dict) -> tuple[Any, list[dict]]:
        repo, c, created = _start_world(tmp_path / name, monkeypatch, fleet=[MANAGER, holder], queue=_q())
        holder["repo"] = str(repo.resolve())  # the fake serves this very dict: its repo is the world's
        r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-009", "card": "samscrape#TD-020"})
        return r, created

    # the person's own session on another of the card's entries: its Focus, a stale page's press included
    r, created = press("own", _rec("ao-samscrape-mine", "", "TD-12", unattended=False))
    assert r.status_code == 200 and r.json() == {"ok": True, "focus": "ao-samscrape-mine"}, r.text
    assert created == [], "nothing is started"
    # a worker holding `start`: never refused, the person's own session starts beside it (TD-1984)
    r, created = press("worker", _rec("ao-samscrape-g1", "", "TD-9", name="grinder-1"))
    assert r.status_code == 200 and r.json()["name"] == "with-td-9", r.text
    (kw,) = created
    assert kw["worktree"] == "with-td-9" and kw["lane"] == []


def test_an_inbox_press_names_its_entrys_card(tmp_path, monkeypatch):
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_q())
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-12"})
    assert r.status_code == 200, r.text
    (kw,) = created
    assert kw["prompt"] == (
        "I opened this session from the Inbox to work TD-12 of samscrape's ledger (docs/technical_debt.md) myself: "
        "it waits on me (it is blocked by a decision of mine). Its entries are: waits on me — samscrape#TD-012, "
        f"samscrape#TD-009; the rest — samscrape#TD-020. {TAIL}"
    )


# -- started from an item (TD-1246; §4.5 screen 12 *Started from an item*) ---------------------------------


def test_an_items_id_is_its_board_key_mail_id_entry_or_pr_and_waits_on_me_names_every_item():
    assert item_ref({"row": "board", "key": "board:91aa0c3e", "id": "board:/r:3"}) == "board:91aa0c3e"
    assert item_ref({"id": "m-1524a3b5b9cc", "kind": "ask"}) == "m-1524a3b5b9cc"
    assert item_ref({"row": "ledger", "name": "s", "id": "TD-9"}) == "s#TD-009"
    assert item_ref({"row": "red_pr", "repo": "s", "pr": 12, "id": "red_pr:s:12"}) == "s#12"
    assert item_ref({"row": "alarm", "id": "m-x"}) == "", "a state row is no item to start from"
    wants = {
        "decide": [{"item": "s#TD-012"}, {"item": "m-aa"}, {"item": ""}],
        "do": [{"item": "board:bb"}, {"item": "s#12"}, {"item": "m-aa"}],
    }
    # the ledger entries as `card_entries` orders them, then every other item once, in the card's order
    assert waits_on_me(["s#TD-012", "s#TD-009"], wants) == ["s#TD-012", "s#TD-009", "m-aa", "board:bb", "s#12"]


def test_card_session_reads_the_entry_an_item_starts_on():
    c = _card()  # start s#TD-009; TD-020 its top
    worker = _rec("g1", "/x/s", "TD-009", name="grinder-1")
    assert card_session(c, [worker], on="s#TD-020") == {"start": "s#TD-009", "own": "", "other": {}}
    got = card_session(c, [_rec("g2", "/x/s", "TD-20", name="grinder-2")], on="s#TD-020")["other"]
    assert got["name"] == "grinder-2" and got["id"] == "g2"
    # the person's own session anywhere on the card still opens, whichever entry the item reads
    own = _rec("p", "/x/s", "TD-9", unattended=False)
    assert card_session(c, [own], on="s#TD-020")["own"] == "p"


def test_a_board_items_press_starts_on_the_cards_start_and_names_the_item_first(tmp_path, monkeypatch):
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_q())
    r = c.post(
        "/api/ledger/start",
        json={"repo": "samscrape", "id": "TD-009", "card": "samscrape#TD-020", "item": "board:91aa0c3e"},
    )
    assert r.status_code == 200, r.text
    (kw,) = created
    assert kw["worktree"] == "td-9", "a board line is no entry: the card's `start`"
    assert kw["prompt"] == (
        "I opened this session from the Queue about board:91aa0c3e, on the card around TD-9 of samscrape's ledger "
        "(docs/technical_debt.md). Read it first with `ao board show board:91aa0c3e`, and walk me through its goal "
        "and what each answer leads to. Its entries are: waits on me — samscrape#TD-012, samscrape#TD-009, "
        f"board:91aa0c3e; the rest — samscrape#TD-020. {TAIL}"
    )
    # an item that is no entry starts on `start` alone
    r = c.post(
        "/api/ledger/start", json={"repo": "samscrape", "id": "TD-012", "card": "samscrape#TD-020", "item": "m-1"}
    )
    assert r.status_code == 409 and "no longer the entry this card starts on" in r.text


def test_a_mail_and_a_ledger_items_first_sentence():
    m = repoconfig.work_text("TD-9", "s", "L", "card", "Queue", item="m-1524a3b5b9cc")
    assert m.startswith(
        "I opened this session from the Queue about m-1524a3b5b9cc, on the card around TD-9 of s's ledger (L). "
        "Read it first with `ao inbox --thread m-1524a3b5b9cc`, and walk me through"
    )
    e = repoconfig.work_text("TD-12", "s", "L", "decision", "Queue", item="s#TD-012")
    assert e.startswith("I opened this session from the Queue about s#TD-012, on the card around TD-12 of s's ")
    assert "Read it first, in the ledger, and walk me through" in e
    pr = repoconfig.work_text("TD-9", "s", "L", "card", "Queue", item="s#12")
    assert "about s#12, on the card around TD-9 of s's ledger (L). Read it first, and walk me through" in pr


def test_a_ledger_items_press_starts_on_its_own_entry_by_the_holder_rules_of_that_entry(tmp_path, monkeypatch):
    def press(name: str, ref: str, holders: list[dict]) -> tuple[Any, list[dict]]:
        repo, c, created = _start_world(tmp_path / name, monkeypatch, fleet=[MANAGER, *holders], queue=_q())
        for h in holders:
            h["repo"] = str(repo.resolve())
        body = {"repo": "samscrape", "id": ref, "card": "samscrape#TD-020", "item": f"samscrape#{ref}"}
        return c.post("/api/ledger/start", json=body), created

    # TD-12, the card's decision, is free though a worker holds `start` (TD-9): it starts on TD-12
    r, created = press("free", "TD-12", [_rec("ao-samscrape-g1", "", "TD-9", name="grinder-1")])
    assert r.status_code == 200, r.text
    (kw,) = created
    assert kw["worktree"] == "td-12" and kw["lane"] == ["TD-12"]
    assert kw["prompt"].startswith("I opened this session from the Queue about samscrape#TD-12, on the card around")
    # an unattended worker holds TD-12: never its Focus, never refused — started beside it (TD-1984)
    r, created = press("held", "TD-12", [_rec("ao-samscrape-g2", "", "TD-12", name="grinder-2")])
    assert r.status_code == 200 and "focus" not in r.json(), r.text
    (kw,) = created
    assert kw["worktree"] == "with-td-12" and kw["lane"] == []
    assert "TD-12 is held by grinder-2, so while it holds it" in kw["prompt"]
    # the item names another repo's TD-12: not this card's item
    repo, c, created = _start_world(tmp_path / "other", monkeypatch, fleet=[MANAGER], queue=_q())
    body = {"repo": "samscrape", "id": "TD-12", "card": "samscrape#TD-020", "item": "otherrepo#TD-12"}
    r = c.post("/api/ledger/start", json=body)
    assert r.status_code == 409 and "not an item of this card" in r.text and created == []
    # TD-20 is the card's top, no Decide or Do item and not `start`
    r, created = press("not", "TD-20", [])
    assert r.status_code == 409 and "not an item of this card" in r.text and created == []


def test_the_roads_record_is_the_persons_own_end_with_the_manager_its_controller(tmp_path, monkeypatch):
    """What `thread` reads on a Queue-started session (§4.8 *thread passes an own end*): the road creates it as
    the person, interactive, not supervised, no seat — so the create writes `by_person` (`test_person_only`'s
    controlled `by_person=True` record, which passes `thread` alone) — with the live manager its controller."""
    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_q())
    r = c.post("/api/ledger/start", json={"repo": "samscrape", "id": "TD-009", "card": "samscrape#TD-020"})
    assert r.status_code == 200, r.text
    (kw,) = created
    assert kw["unattended"] is False and kw["controllers"] == [MANAGER["id"]]
    assert not kw.get("supervised") and not kw.get("seat") and "by_person" not in kw


# -- the page: Start session on every Decide and Do item (TD-1246 slice 3) --------------------------------


def test_an_items_start_reads_the_entry_it_starts_on():
    c = _card()  # start s#TD-009 (the person's Do); TD-020 its top, no need
    go = {"repo": "s", "card": "s#TD-020", "own": "", "held": ""}
    # a board line or a mail item starts on the card's `start`; a ledger item on its own Decide or Do entry
    assert item_start(c, "board:bb", []) == {"item": "board:bb", "ref": "TD-009", **go}
    assert item_start(c, "m-1", []) == {"item": "m-1", "ref": "TD-009", **go}
    assert item_start(c, "s#TD-009", []) == {"item": "s#TD-009", "ref": "TD-009", **go}
    # a ledger entry that is no Decide or Do of the card, a red PR, a card with no `start`: no button
    assert item_start(c, "s#TD-020", []) == {}
    assert item_start(c, "s#12", []) == {}
    assert item_start({**c, "start": ""}, "board:bb", []) == {}
    # another session on the entry it starts on, none of the person's: drawn all the same, its holder named, the
    # press starting beside it (TD-1984)
    assert item_start(c, "board:bb", [_rec("g1", "/x/s", "TD-9", name="grinder-1")]) == {
        "item": "board:bb",
        "ref": "TD-009",
        **go,
        "held": "grinder-1",
    }
    # the person's own session on the card: Open session, to that one
    assert item_start(c, "board:bb", [_rec("p", "/x/s", "TD-20", unattended=False)])["own"] == "p"


def test_an_item_on_a_free_entry_starts_though_a_worker_holds_start():
    top = row("s", "TD-020", "top", key="2|1|000020")
    rows = [
        row("s", "TD-009", "mine", needs="owner", key="2|1|000009", depth=1, parent="s#TD-020"),
        row("s", "TD-012", "decide", needs="decision", key="1|1|000012", depth=1, parent="s#TD-020"),
    ]
    c = {**card(top, rows), "start": "s#TD-009"}
    worker = [_rec("g1", "/x/s", "TD-9", name="grinder-1")]
    assert item_start(c, "s#TD-012", worker)["ref"] == "TD-012"
    assert item_start(c, "s#TD-012", worker)["held"] == "", "a free entry: no holder"
    # the entry the worker holds draws its button all the same, beside it (TD-1984)
    assert item_start(c, "s#TD-009", worker)["held"] == "grinder-1" and item_start(c, "m-1", worker)["held"]


def test_attach_hands_each_decide_and_do_item_its_start_but_a_red_pr():
    seen: list[dict] = []
    es = [
        {"id": "m-1", "kind": "ask", "home": "queue", "on_card": "s#TD-020", "on_row": "s#TD-020"},
        {"id": "red_pr:s:12", "row": "red_pr", "repo": "s", "pr": 12, "home": "queue", "on_card": "s#TD-020",
         "on_row": "s#TD-020"},
        {"id": "m-2", "kind": "note", "home": "queue", "on_card": "s#TD-020", "on_row": "s#TD-020"},
    ]  # fmt: skip
    asked: list[tuple[str, str, str]] = []

    def start(cid: str, item: str, on_row: str, about: str) -> dict:
        asked.append((cid, item, on_row))
        return {"item": item}

    drawn_attach({"needs": es[:2], "fyi": es[2:]}, lambda e, sec: seen.append(e) or "", (), start)
    assert asked == [("s#TD-020", "m-1", "s#TD-020")], "a red PR and a Read item ask nothing; the item's row rides"
    assert [e["start"] for e in seen] == [{"item": "m-1"}, {}, {}]
    seen.clear()
    drawn_attach({"needs": es[:1]}, lambda e, sec: seen.append(e) or "")
    assert seen[0]["start"] == {}, "with no `start` reader no item draws one"


def test_each_item_draws_its_start_session_after_its_answers_and_before_its_dots(tmp_path, monkeypatch):
    from test_ui_board import host, item, report
    from test_ui_inbox import entry

    from shiftlead.ui.app import board_rows, templates

    host(tmp_path, monkeypatch)
    root = tmp_path / "samscrape"
    of = {"name": "samscrape", "label": "samscrape", "teams": ["sam"]}
    (line,) = board_rows(
        report(root, item(9, "pick a name. Due: 2026-09-20.", "2026-09-20", "2d overdue")),
        {str(root.resolve()): of},
    )
    ask = entry("m-1", "ask", text="merge PR 9?", subject="merge PR 9?", answers=["merge it", "hold it"])
    one = templates.get_template("queue_mail.html")
    go = {"repo": "samscrape", "ref": "TD-009", "card": "samscrape#TD-020", "own": ""}
    for e, want, ref in ((ask, "decide", "m-1"), (line, "do", line["key"])):
        html = one.render(e={**e, "want": want, "start": {**go, "item": ref}}, section="needs")
        btn = html[html.index('class="btn sm qstart qistart"') :]
        assert btn.index(">Start session<") < btn.index('class="more qdots"'), "before its ⋯"
        assert f'data-item="{ref}"' in btn and 'data-card="samscrape#TD-020"' in btn and 'data-ref="TD-009"' in btn
        assert html.index(">Start session<") > html.index(">Answer…<"), "after its answers"
        row = html[html.index('class="row gap wrap sugg qanswers"') :]
        assert row.index(">Start session<") < row.index("</div>"), "the last of its answer row"
        own = one.render(e={**e, "want": want, "start": {**go, "item": ref, "own": "p"}}, section="needs")
        assert ">Open session<" in own and ">Start session<" not in own and f"with {ref} on the clipboard" in own
        assert "qistart" not in one.render(e={**e, "want": want, "start": {}}, section="needs")
        # the Inbox draws none: the card's alone
        inbox = templates.get_template("inbox_rows.html").render(rows=[{**e, "start": {**go, "item": ref}}])
        assert "qistart" not in inbox


def test_the_header_draws_start_session_only_where_no_item_does():
    from shiftlead.ui.app import templates

    q = _q()
    cid = "samscrape#TD-020"
    head = templates.env.from_string('{% from "queue_card.html" import card %}{{ card(c) }}')

    def drawn(got: dict) -> str:
        (c,) = queue_view(q, NOW, {"cards": {cid: got}} if got else None)["up_next"]
        html = head.render(c=c)
        return html[: html.index('<span class="qgap">')]

    item = {"section": "needs", "id": "m-1", "item": "m-1", "html": "", "kind": "decide", "want": "decide",
            "red": False, "running": False, "on_row": cid}  # fmt: skip
    red = {**item, "id": "red_pr:s:12", "item": "samscrape#12", "want": "do", "kind": "do", "red": True}
    assert ">Start session<" in drawn({}), "no item: the header's"
    assert ">Start session<" in drawn({"needs": [red]}), "a red PR draws none of its own"
    assert ">Start session<" not in drawn({"needs": [item]}), "an item draws its own: none in the header"
    assert ">Open session<" not in drawn({"needs": [item, red]})


PRESS_PROBE = """
const fs = require("fs");
const js = fs.readFileSync(process.argv[2], "utf8");
const block = js.slice(js.indexOf('if (action === "ledger_start") {'), js.indexOf('if (action === "board_add")'));
const press = new Function("b", "row", "fetch", "navigator", "location", "AO", "pressed", "say", "opPress",
  "return (async () => { const action = 'ledger_start'; " + block + " })();");
(async () => {
  const out = {}, posted = {};
  for (const [name, focus, item, refuse, card = "s#TD-20"] of [
    ["copied", "ao-p", "m-41", false], ["refused", "ao-p", "m-41", true], ["started", "", "m-41", false],
    ["entry", "ao-p", "", false], ["bare", "ao-p", "", false, ""], ["lost", "", "", false],
  ]) {
    const seen = [], loc = { href: "/queue" };
    const clip = { writeText: async (t) => {
      seen.push(`clip ${t} at ${loc.href}`);
      if (refuse) throw new Error("no");
    } };
    // the press is sent as an operation (TD-3195); answered at once here, so `startedOr` hands the answer back
    const ao = { poppedId: "", OP_WAIT: 0.15, mintKey: () => "op-1", opMineAdd: () => {},
      startedOr: async (r) => (name === "lost" ? { ok: false, lost: true, why: "the page lost its answer" } : r),
      unPend: () => seen.push("unpend"),
      toast: (t, bad, to) => seen.push(`toast ${t} → ${to}`) };
    const got = { ok: true, json: async () => (focus ? { ok: true, focus } : { ok: true, id: "ao-n", name: "td-9" }) };
    const b = { dataset: { repo: "s", ref: "TD-9", ...(card ? { card } : {}), ...(item ? { item } : {}) } };
    const post = async (url, opts) => { posted[name] = [url, JSON.parse(opts.body)]; return got; };
    await press(b, { isConnected: true }, post, { clipboard: clip }, loc, ao, () => {},
      (t) => seen.push(`say ${t}`), {});
    out[name] = [...seen, `href ${loc.href}`];
  }
  console.log(JSON.stringify({ out, posted }));
})().catch((e) => { console.error(e); process.exit(1); });
"""


@pytest.mark.unit
def test_an_items_open_session_copies_its_id_and_the_toast_shows_it_where_refused():
    """TD-1257: the `ledger_start` press, run as itself under node with a stub clipboard and `location` — an item's
    **Open session** copies its id before it leaves for the session; refused, the toast shows the id and the page
    stays; a start, or a press with no item, copies nothing. The request names the entry, and the card and the item
    where the button has them (TD-1274)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the press is JavaScript, and nothing else runs it")
    probe = scratch_dir() / "open_session_probe.js"
    probe.write_text(PRESS_PROBE)
    js = Path(__file__).parents[1] / "src/shiftlead/ui/static/app.js"
    out = subprocess.run([node, str(probe), str(js)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["out"] == {
        "copied": ["clip m-41 at /queue", "say m-41 copied — paste it into your session", "href /focus/ao-p"],
        "refused": [
            "clip m-41 at /queue",
            "unpend",
            "toast copy m-41 — the browser refused the clipboard → /focus/ao-p",
            "href /queue",
        ],
        "started": ["say started td-9 on m-41", "href /focus/ao-n"],
        "entry": ["href /focus/ao-p"],
        "bare": ["href /focus/ao-p"],
        "lost": ["say the page lost its answer", "href /queue"],
    }
    # the item's press names its item and card, so the prompt names the item and the road checks the card's start
    op = {"op": "op-1", "wait": 0.15}
    item = {"repo": "s", "id": "TD-9", **op, "card": "s#TD-20", "item": "m-41"}
    assert got["posted"]["copied"] == got["posted"]["started"] == ["/api/ledger/start", item]
    assert got["posted"]["entry"] == ["/api/ledger/start", {"repo": "s", "id": "TD-9", **op, "card": "s#TD-20"}]
    assert got["posted"]["bare"] == ["/api/ledger/start", {"repo": "s", "id": "TD-9", **op}]


def test_the_queue_page_draws_an_asks_start_session_on_its_card_and_none_in_the_header(tmp_path, monkeypatch):
    from test_ui_inbox import entry

    ask = entry("m-1", "ask", text="TD-20: merge PR 9?", subject="TD-20: merge PR 9?", answers=["merge it"])
    html = client(monkeypatch, tmp_path, fake(_q(), entries=[{**ask, "about": "samscrape#TD-020"}])).get("/queue").text
    i = html.index('data-card="samscrape#TD-020"')
    head = html[i : html.index('<div class="qbody">', i)]
    assert 'data-act="ledger_start"' not in head, "the item draws its own: none in the header"
    btn = html[html.index('class="btn sm qstart qistart"') :]
    assert btn.index('data-item="m-1"') < btn.index(">") and 'data-ref="TD-009"' in btn[: btn.index(">")]


def test_a_start_that_runs_past_the_pages_wait_is_waited_on_and_never_started_twice(tmp_path, monkeypatch):
    """§4.4 *A press is an operation* (TD-3195): the create answered *running*, the route answers the page the
    operation and the form a failure lands on; a second press while it runs answers the same operation."""
    from shiftlead.ui import app as ui

    repo, c, created = _start_world(tmp_path, monkeypatch, fleet=[MANAGER], queue=_q())
    under_way = {"state": "running"}
    fake = ui.LocalClient

    class Running(fake):
        async def call(self, method, **kw):
            if method == "create":
                created.append(kw)
                return {"op": kw["op"], "state": "running", "started": "S1"}
            if method == "ops":
                return {"ops": [{"id": kw["ids"][0], **under_way}]}
            return await super().call(method, **kw)

    monkeypatch.setattr(ui, "LocalClient", Running)
    monkeypatch.setattr(ui, "_STARTING", {})
    body = {"repo": "samscrape", "id": "TD-009", "card": "samscrape#TD-020", "op": "op-1", "wait": 0.15}
    got = c.post("/api/ledger/start", json=body).json()
    assert (got["op"], got["state"], got["name"]) == ("op-1", "running", "td-9")
    assert created[0]["op"] == "op-1" and created[0]["wait"] == 0.15
    assert got["form_on_fail"].startswith("/new?") and "why=" not in got["form_on_fail"]
    again = c.post("/api/ledger/start", json={**body, "op": "op-2"}).json()
    assert again == got and len(created) == 1, "the second press waits on the first's operation"
    under_way["state"] = "done"  # ended: the next press is a press of its own again
    c.post("/api/ledger/start", json={**body, "op": "op-3"})
    assert len(created) == 2
