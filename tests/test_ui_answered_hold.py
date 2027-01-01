"""TD-1331 slice 2 (TD-1316's build), design §4.5 screen 12 *Three wants*, screen 11 *For you*, screen 6 *Later*:
a held entry whose question the person answered is drawn *answered — waiting on <asker>* — on its Queue card in the
grey section beside *with you*, uncounted, with no answers, Answer… or Start session, Lift the hold and Open in its
⋯ — and `ledger_for_you` draws the same on the Repo page's For you and the Inbox's *Later*."""

from __future__ import annotations

import re
from datetime import UTC, date, timedelta

from attached import drawn as drawn_attach
from conftest import plain_ages
from markupsafe import Markup
from test_queue import NOW

from sessionorc.queue import REASK_DAYS
from shiftlead.ui.queue import branch, item_start, qid, queue_view

ANSWERED = NOW - timedelta(minutes=30)


def _repos(tmp_path, *names: str, answers: bool = True) -> dict:
    """Repo facts with one held `decision (paul)` entry, TD-60, in each repo named."""
    out = {}
    for name in names:
        root = tmp_path / name
        led = {
            "for_page": "for-you",
            "priority": "medium",
            "id": "TD-60",
            "title": "held",
            "blocked_by": ["decision (paul)"],
            "written": (ANSWERED - timedelta(hours=2)).timestamp(),
            **({"answers": ["Yes", "No"], "default": 0} if answers else {}),
        }
        out[str(root)] = {"name": name, "root": str(root), "ledger": {"path": "docs/ledger", "entries": [led]}}
    return out


def _ask(about="TD-60", **kw) -> dict:
    """The person inbox's answered `ask` about the entry, as `person_inbox` hands it (`_owing` applied)."""
    e = {
        "id": "m-1",
        "from": "ao-r-designer",
        "to": ["person"],
        "kind": "ask",
        "text": "Lift the hold on TD-60?",
        "about": about,
        "closed_reason": "replied",
        "closed_at": ANSWERED.isoformat().replace("+00:00", "Z"),
        "outcome": None,
        "answer_given": "",
        "answer_how": "you answered",
    }
    return {**e, **kw}


FLEET = [{"id": "ao-r-designer", "name": "designer", "state": "working", "repo": "/x/r"}]


def _rows(repos, inbox, fleet=FLEET, every=None):
    from shiftlead.ui.inbox import ledger_for_you

    got = ledger_for_you(repos, fleet, {}, NOW, inbox, every)
    return [r for g in got["groups"] for r in g["rows"]]


def test_ledger_for_you_carries_answered_while_the_question_owes(tmp_path):
    (row,) = _rows(_repos(tmp_path, "r"), [_ask()])
    a = row["answered"]
    assert a["name"] == "designer" and a["kind"] == "ask" and a["mid"] == "m-1"
    assert a["words"] == "you answered" and a["age"] == "30m" and a["outcome"] is None
    # a pressed suggested answer is named in its words
    (row,) = _rows(_repos(tmp_path, "r"), [_ask(answer_given="Yes")])
    assert row["answered"]["words"] == "you answered “Yes”"
    # no question, or an asker gone with the debt unpaid: the need again
    assert _rows(_repos(tmp_path, "r"), [])[0]["answered"] is None
    assert _rows(_repos(tmp_path, "r"), [_ask()], fleet=[])[0]["answered"] is None


def test_a_bare_id_carried_by_two_repos_links_to_neither(tmp_path):
    """An asker whose record names no repo: its question is no repo's, and its bare id links nothing, one repo
    or two (TD-1509, TD-1541)."""
    repos, nowhere = _repos(tmp_path, "r", "s"), [{**FLEET[0], "repo": ""}]
    assert all(r["answered"] is None for r in _rows(repos, [_ask()], nowhere))
    # the Repo page passes one repo, and every repo's facts for the link's index
    one = {k: v for k, v in repos.items() if v["name"] == "r"}
    assert _rows(one, [_ask()], nowhere, every=repos)[0]["answered"] is None
    assert _rows(one, [_ask()], nowhere)[0]["answered"] is None, "one repo alone: no repo's bare id links none"
    assert _rows(one, [_ask(about="r#TD-60")], nowhere, every=repos)[0]["answered"] is not None
    by = {r["name"]: r["answered"] for r in _rows(repos, [_ask()])}  # FLEET's asker works in r
    assert by["r"] is not None and by["s"] is None, "an asker in r: r's TD-60, never s's"


def test_a_done_outcome_draws_the_askers_line(tmp_path):
    done = {"state": "done", "text": "#2900 drops the hold", "at": (NOW - timedelta(minutes=5)).isoformat()}
    (row,) = _rows(_repos(tmp_path, "r"), [_ask(outcome=done)])
    assert row["answered"]["outcome"] == {"state": "done", "text": "#2900 drops the hold", "replied": False,
                                          "replied_age": "", "replied_at": ""}  # fmt: skip
    html = _render(row)
    assert "designer: #2900 drops the hold" in html and "the hold goes when its PR merges" not in html


def _render(row, mode=None, home=None) -> str:
    from shiftlead.ui.app import templates

    e = {**row, **({"home": home} if home else {})}
    if mode == "card":
        e["want"] = "answered"
        return templates.get_template("queue_mail.html").render(e=e, section="needs")
    return templates.env.get_template("inbox_row.html").module.row(e, "later")


def test_the_inbox_and_repo_row_reads_answered_with_no_answers_and_lift_the_hold_in_its_dots(tmp_path):
    (row,) = _rows(_repos(tmp_path, "r"), [_ask()])
    html = _render(row)
    assert '<span class="st qans">answered — waiting on designer</span>' in html
    assert "you answered · in designer's ask, 30m ago — the hold goes when its PR merges" in plain_ages(html)
    assert "its answers" not in html and 'data-index="0"' not in html, "no answers"
    assert ">Reply<" not in html and ">Go with it<" not in html and ">Start session<" not in html
    assert ">Done…<" not in html
    dots = html.split('class="more qdots"')[1]
    assert ">Lift the hold</button>" in dots and 'data-words="go ahead"' in dots and ">Open</a>" in dots
    # the same row unanswered draws its answers and controls as before
    plain = _render({**row, "answered": None})
    assert "qans" not in plain and "its answers" in plain and ">Reply<" in plain and ">Start session<" in plain


def _world(tmp_path, inbox, asks=(), fleet=FLEET):
    """A card whose only member, `r#TD-60`, is held for the person, with its ledger item attached; `fleet` the
    sessions its items' Start session meets."""
    from shiftlead.ui.app import _with_you

    (row,) = _rows(_repos(tmp_path, "r"), inbox)
    q = qid("r", "TD-60")
    answered = row["answered"]
    word = "answered — waiting on designer" if answered else ""
    top = {"qid": q, "id": "TD-60", "repo": "r", "title": "held", "priority": "Medium", "needs": "decision",
           "state": word, "with_you": None, "answered": answered}  # fmt: skip
    card = {"id": q, "group": "up_next", "status": "" if answered else "needs you", "top": top, "rows": [],
            "order": [q], "start": q}  # fmt: skip
    reading = {"at": NOW.isoformat(), "cards": [card]}
    item = {**row, "home": "queue", "on_card": q, "on_row": q}
    drawn: list[dict] = []
    got = drawn_attach(
        {"needs": [item, *asks]},
        lambda e, sec: drawn.append(e) or Markup(f'<div class="mailrow">{e.get("id")}</div>'),
        (),
        lambda c, i, on_row, *_: item_start(card, i, fleet, on_row),
        lambda c, i: _with_you(card, i),
    )
    return queue_view(reading, NOW, got, fleet=fleet), drawn


def test_the_card_draws_the_item_grey_and_counts_it_only_where_it_draws_start_session(tmp_path):
    """TD-1843 (§4.5 screen 12 *A press is never left stranded*): an item *answered — waiting on <asker>* counts for
    the header's rule and its walk only where no other session holds its entry; held by its asker (the usual case)
    it draws its Start session all the same, its press starting beside the asker (TD-1984), and counts for
    neither."""
    from shiftlead.ui.queue import items_n, walk_mine

    v, drawn = _world(tmp_path, [_ask()])
    (c,) = v["up_next"]
    assert c["wants"]["n"] == {"decide": 0, "do": 0, "read": 0} and len(c["wants"]["answered"]) == 1
    assert v["n"]["needs_you"] == 0 and c["edge"] != "needs"
    (e,) = drawn
    assert e["want"] == "answered" and e["start"]["item"] == "r#TD-060"
    assert c["wants"]["answered"][0]["starts"] is True and c["items_start"] is True and c["items_n"] == 1
    assert walk_mine(["r#TD-060"], c["wants"]) == ["r#TD-060"], "in the walk while it draws its button"
    # its asker holds it: the button beside it, no count, out of the walk (TD-1984)
    held = [{**FLEET[0], "unattended": True, "progress": [{"ref": "TD-60", "status": "claimed"}]}]
    v, drawn = _world(tmp_path, [_ask()], fleet=held)
    (c,) = v["up_next"]
    (e,) = drawn
    assert e["want"] == "answered" and e["start"]["held"] and c["wants"]["answered"][0]["kind"] == ""
    assert e["start"]["item"] == "r#TD-060" and not e["start"]["own"]
    assert "starts" not in c["wants"]["answered"][0] and c["items_start"] is False and items_n(c["wants"]) == 0
    assert walk_mine(["r#TD-060"], c["wants"]) == []
    from shiftlead.ui.app import templates

    html = templates.env.get_template("queue_card.html").module.card(c)
    head = html.split('<div class="qrows">')[0]
    assert 'class="qsec qwith" data-sec="with_you"' in head and "qwant" not in head
    word = templates.env.get_template("queue_row.html").module.state(c["top"])
    assert word == '<span class="qstate s-with">answered — waiting on designer</span>', "the row's word, grey"
    assert branch(c["top"]) == "open"


def test_the_card_item_draws_no_answers_and_lift_the_hold_in_slot_one(tmp_path):
    (row,) = _rows(_repos(tmp_path, "r"), [_ask()])
    html = _render(row, mode="card", home="queue")
    assert "You answered in designer's ask, 30m ago" in plain_ages(html) and 'class="qpress qp-idle"' in html
    assert 'data-index="0"' not in html and 'class="st qneed"' not in html, "none of the question's answers"
    right = html.split('class="row gap qabarright"')[1]
    assert ">Open</a>" in right and "qdots" not in html, "no ⋯: Lift the hold is in slot 1"
    assert html.count(">Lift the hold<") == 1, "Lift the hold drawn once"
    assert html.index(">Lift the hold<") < html.index(">Answer…<") < html.index('class="row gap qabarright"')


def test_a_second_open_question_is_its_own_decide_beside_the_word(tmp_path):
    from test_ui_inbox import entry

    ask = {**entry("m-2", "ask", text="and the other?"), "home": "queue", "on_card": "r#TD-060", "on_row": "r#TD-060"}
    v, _ = _world(tmp_path, [_ask()], asks=[ask])
    (c,) = v["up_next"]
    assert c["wants"]["n"]["decide"] == 1 and len(c["wants"]["answered"]) == 1
    assert c["status"] == "needs you"


def test_the_queue_reading_feeds_the_row_and_the_ui_reads_it_aware(tmp_path):
    # the `later` row's age is the answer's, read from a `Z` time
    (row,) = _rows(_repos(tmp_path, "r"), [_ask(closed_at=(NOW - timedelta(hours=2)).astimezone(UTC).isoformat())])
    assert row["answered"]["age"].startswith("2h")


def test_on_a_card_it_is_drawn_whole_its_details_folded_and_with_you_wins(tmp_path):
    (row,) = _rows(_repos(tmp_path, "r"), [_ask()])
    html = _render({**row, "ask": "Lift the hold on TD-60?", "detail": "why"}, mode="card", home="queue")
    words = re.sub(r'<a class="reflink"[^>]*>(.*?)</a>', r"\1", html)  # its references are links (TD-2428)
    assert '<div class="body sentence">Lift the hold on TD-60?</div>' in words, "its Ask: sentence, as a whole item"
    assert '" open>' not in html.split("data-fold=")[1][:80], "its details folded though it has answers"
    # the person's own session holding it: *with you* wins over the answered word, in `put` and in the row
    from shiftlead.ui.app import templates

    item = {**row, "home": "queue", "on_card": "r#TD-060", "on_row": "r#TD-060"}
    drawn: list[dict] = []
    drawn_attach({"needs": [item]}, lambda e, sec: drawn.append(e) or Markup(""), (), None, lambda c, i: "p")
    assert drawn[0]["want"] == "with_you"
    html = templates.get_template("queue_mail.html").render(e={**drawn[0], "with_you": "p"}, section="needs")
    assert "with you in p" in html and "answered — waiting on" not in html


# ---- the routes (TD-1335): each hands the person inbox to `ledger_for_you`, so the row reads answered there too ----


def _route_client(tmp_path, monkeypatch, *, inbox_fails=False, queue=None):
    """A UI over a fake home: repo `r` holding TD-60 for the person, its asker live, the person inbox holding its
    answered `ask` (or failing to read, `inbox_fails`), and `queue` as the home's Queue reading."""
    from test_ui_queue import client

    from sessionorc.client import AgentError

    repos = _repos(tmp_path, "r")
    for r in repos.values():
        r["ledger"]["path"] = "docs/technical_debt.md"
    fleet = [{**FLEET[0], "repo": str(tmp_path / "r")}]

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "inbox":
                if inbox_fails:
                    raise AgentError("the inbox could not be read")
                return {"entries": [_ask()] if kw.get("id") in (None, "person") and not kw.get("sent") else []}
            if method == "queue":
                if queue is None:
                    raise AgentError("unknown method: queue")
                return queue
            return {"repos": repos, "list": fleet, "host": {"name": "kmaster"}}.get(method, {})

    return client(monkeypatch, tmp_path, Fake)


WORD = "answered — waiting on designer"


def test_the_inbox_page_and_its_poll_draw_the_answered_row(tmp_path, monkeypatch):
    c = _route_client(tmp_path, monkeypatch)
    assert WORD in c.get("/inbox").text
    assert WORD in c.get("/api/person/inbox").json()["html"]["ledger"]


def test_the_queue_cards_item_reads_answered(tmp_path, monkeypatch):
    q = qid("r", "TD-60")
    top = {"qid": q, "id": "TD-60", "repo": "r", "title": "held", "priority": "Medium", "needs": "decision",
           "state": WORD, "with_you": None, "answered": {"mid": "m-1", "asker": "ao-r-designer"}}  # fmt: skip
    card = {"id": q, "group": "up_next", "status": "", "top": top, "rows": [], "order": [q], "start": q}
    html = _route_client(tmp_path, monkeypatch, queue={"at": NOW.isoformat(), "cards": [card]}).get("/queue").text
    item = html[html.index(f'data-card="{q}"') :]
    # its press line (TD-1843): the foot it carried, a capital first
    assert "You answered in designer's ask" in item, "the card's item is the answered row, from card_mail"


def test_the_repo_pages_for_you_reads_answered_and_an_unread_inbox_draws_it_as_before(tmp_path, monkeypatch):
    html = _route_client(tmp_path, monkeypatch).get("/repo/r").text
    assert WORD in html and "you answered · in designer's ask" in html
    plain = _route_client(tmp_path, monkeypatch, inbox_fails=True).get("/repo/r")
    assert plain.status_code == 200 and 'href="/repo/r#TD-60"' in plain.text and WORD not in plain.text


def test_ledger_for_you_links_a_question_about_the_origin_path(tmp_path):
    """TD-1371: a question about `<origin path>#TD-n` links to the repo whose `remote` has that path."""
    repos = _repos(tmp_path, "r", "s")
    for r in repos.values():
        r["remote"] = f"git@github.com:O/{r['name']}.git"
    rows = _rows(repos, [_ask("o/r#TD-60")])
    assert [r["answered"] is not None for r in rows] == [True, False], "r's member alone, by its origin path"


# ---- TD-1368 slice 3: a board answer on the Inbox's *Later*, *For you* and the Queue card's item ----

# the day before NOW's local day, which the code reads: not a literal, so a zone past UTC+12 still reads 1d (TD-2492)
DECIDED = (NOW.astimezone().date() - timedelta(days=1)).isoformat()
UNTIL = (date.fromisoformat(DECIDED) + timedelta(days=REASK_DAYS)).isoformat()  # a kept wait's re-ask date


def _line(*refs, parts=(), decided=True, kind="decide", line=3) -> dict:
    """An open board item, as the boards reading carries it."""
    got = {"text": "Go", "date": DECIDED} if decided else None
    return {"kind": kind, "key": f"k{line}", "line": line, "refs": list(refs), "parts": list(parts),
            "decided": got, "decided_by": None, "session": ""}  # fmt: skip


def _carried(*refs, why="carried to TD-61", to=("TD-61",), closed=DECIDED) -> dict:
    """A closed decided line, as the boards reading's `carried` holds it."""
    return {"key": "kc", "ref": refs[0], "decided": {"text": "Go", "date": DECIDED}, "decided_by": None,
            "closed": {"date": closed, "why": why}, "to": list(to), "at": 9, "refs": list(refs),
            "parts": []}  # fmt: skip


def _board_repos(tmp_path, items=(), carried=(), extra=()) -> dict:
    repos = _repos(tmp_path, "r")
    (r,) = repos.values()
    r["ledger"]["entries"] += list(extra)
    r["boards"] = {"boards": [{"items": list(items), "carried": list(carried)}]}
    return repos


def _build(id="TD-62", part_of="TD-60", **kw) -> dict:
    """A `decision (paul)` build `Part of` TD-60, for the person."""
    return {"for_page": "for-you", "priority": "medium", "id": id, "title": "a build", "part_of": part_of,
            "blocked_by": ["decision (paul)"], "added": "2026-10-10", **kw}  # fmt: skip


def _ids(repos, inbox=(), fleet=FLEET) -> list[str]:
    return [r["id"] for r in _rows(repos, list(inbox), fleet)]


def test_an_open_decided_line_covering_an_entry_takes_its_row(tmp_path):
    # named, named second, listed in Parts:, or the parent of a held build: no ledger row while the line is open
    assert _ids(_board_repos(tmp_path, [_line("TD-60")], extra=[_build()])) == []
    assert _ids(_board_repos(tmp_path, [_line("TD-1", "TD-62")], extra=[_build()])) == ["TD-60"]
    assert _ids(_board_repos(tmp_path, [_line("TD-1", parts=["TD-62"])], extra=[_build()])) == ["TD-60"]
    # a build not held for the person is not covered by its parent's line
    free = _build(blocked_by=[])
    assert _ids(_board_repos(tmp_path, [_line("TD-60")], extra=[free])) == ["TD-62"]
    # an undecided line, or a decided fyi, leaves the rows (the undecided one is drawn in their place, below)
    assert _ids(_board_repos(tmp_path, [_line("TD-60", decided=False)], extra=[_build()])) == ["TD-60", "TD-62"]
    assert _ids(_board_repos(tmp_path, [_line("TD-60", kind="fyi")])) == ["TD-60"]


def test_a_line_on_another_repos_board_covers_that_repos_entry(tmp_path):
    repos = _repos(tmp_path, "r", "s")
    by = {r["name"]: r for r in repos.values()}
    by["s"]["boards"] = {"boards": [{"items": [_line("r#TD-60")]}]}
    assert [(r["name"], r["id"]) for r in _rows(repos, [])] == [("s", "TD-60")]


def test_a_closed_carried_line_draws_the_row_answered_with_its_foot(tmp_path):
    to = {"id": "TD-61", "title": "the carried work", "for_page": "pickable", "added": DECIDED, "owner": "grinder"}
    (row,) = _rows(_board_repos(tmp_path, carried=[_carried("TD-60")], extra=[to]), [])
    a = row["answered"]
    assert a["kind"] == "board" and a["asker"] == "TD-061" and a["board"]["to"] == ["TD-61"] and a["days"] == "1d"
    html = _render(row)
    assert '<span class="st qans">answered — waiting on TD-061</span>' in html
    assert "you answered “Go” on the board, 1d ago — carried to TD-61" in plain_ages(html)
    assert "its answers" not in html and ">Start session<" not in html
    assert ">Lift the hold</button>" in html.split('class="more qdots"')[1]
    # on the card, the same item
    card = _render(row, mode="card", home="queue")
    assert "carried to TD-61" in card and "Answer…" not in card
    # TD-61 archived: no hold, the need again
    (row,) = _rows(_board_repos(tmp_path, carried=[_carried("TD-60")]), [])
    assert row["answered"] is None


def test_a_line_closed_in_other_words_names_its_holder_acting_on_it(tmp_path):
    claim = {"ref": "TD-60", "status": "claimed", "at": (NOW - timedelta(hours=1)).isoformat()}
    fleet = [{**FLEET[0], "repo": str(tmp_path / "r"), "unattended": True, "progress": [claim]}]
    repos = _board_repos(tmp_path, carried=[_carried("TD-60", why="done in #9", to=())])
    (row,) = _rows(repos, [], fleet)
    assert row["answered"]["name"] == "designer"
    assert "you answered “Go” on the board, 1d ago — designer acts on it" in plain_ages(_render(row))
    # nobody holds it: the need again
    assert _rows(repos, [], [{**fleet[0], "progress": []}])[0]["answered"] is None


def test_a_kept_waiting_member_reads_waits_until_its_date(tmp_path):
    repos = _board_repos(tmp_path, carried=[_carried("TD-60", why="kept waiting.", to=())])
    (r,) = repos.values()
    r["ledger"]["entries"][0]["kept_waiting"] = {"decision (paul)": DECIDED}
    (row,) = _rows(repos, [])
    assert row["answered"]["until"] == UNTIL
    html = _render(row)
    assert f'<span class="st qans">waits until {UNTIL}</span>' in html and "answered — waiting" not in html
    assert "its answers" not in html


def test_an_undecided_covering_line_stands_in_the_rows_place_on_later_and_the_card(tmp_path):
    from shiftlead.ui.queue import asked_entries, split_later

    (row,) = _rows(_board_repos(tmp_path, extra=[_build()]), [])[1:]  # TD-62, the build
    assert row["parent"] == "r#TD-060"
    line = {"row": "board", "repo_name": "r", "text": "Lift it? Context: TD-1.", "parts": []}
    assert asked_entries([{**line, "text": "Lift it? Context: TD-60."}]) == {"r#TD-060"}
    assert asked_entries([{**line, "parts": ["TD-62"]}]) == {"r#TD-001", "r#TD-062"}
    lf = {"groups": [{"repo": "r", "rows": [row]}]}
    for e in ({**line, "text": "Lift it? Context: TD-60."}, {**line, "parts": ["TD-62"]}):
        kept, *_ = split_later(lf, [e], {})
        assert kept["n"] == 0, e
    kept, *_ = split_later(lf, [line], {})
    assert kept["n"] == 1, "a line naming neither leaves the row"
    # on a card: the line drawn on the card takes the block of the build it covers
    item = {**row, "home": "queue", "on_card": "r#TD-60", "on_row": "r#TD-62", "later_section": "later"}
    board = {**line, "text": "Lift it? Context: TD-60.", "id": "b1", "home": "queue", "on_card": "r#TD-60",
             "on_row": "r#TD-60", "kind": "decide"}  # fmt: skip
    got = drawn_attach({"needs": [board]}, lambda e, sec: Markup(""), [item])
    assert [m["id"] for m in got["cards"]["r#TD-60"]["needs"]] == ["b1"], "the build's block gives way"


def test_open_decided_covers_reads_every_board(tmp_path):
    from sessionorc import queue

    opens = {"r#TD-060": {"id": "TD-60", "repo": "r"}, "r#TD-062": {**_build(), "repo": "r"}}
    got = queue.open_decided_covers({"s": [{"items": [_line("r#TD-60")]}]}, opens, queue.open_refs(opens, {}))
    assert got == {"r#TD-060", "r#TD-062"}


def test_a_kept_wait_keeps_its_age(tmp_path):
    other = {**_line("TD-60"), "decided_by": "alice"}
    assert _ids(_board_repos(tmp_path, [other])) == ["TD-60"], "not the person's answer: the row stays, as on the Queue"
    repos = _board_repos(tmp_path, carried=[_carried("TD-60", why="kept waiting.", to=())])
    (r,) = repos.values()
    r["ledger"]["entries"][0]["kept_waiting"] = {"decision (paul)": DECIDED}
    (row,) = _rows(repos, [])
    assert row["answered"]["days"] == "1d" and f"on the board, 1d ago — it waits until {UNTIL}" in plain_ages(
        _render(row)
    )


def test_a_build_covered_only_by_its_designs_carried_line_offers_lift_the_hold(tmp_path):
    """TD-1424 (TD-1368's Done when): a build whose only covering line names its design reads answered, and its
    row offers Lift the hold in its ⋯, as the design's own row does."""
    to = {"id": "TD-61", "title": "the carried work", "for_page": "pickable", "added": DECIDED, "owner": "grinder"}
    rows = _rows(_board_repos(tmp_path, carried=[_carried("TD-60")], extra=[_build(), to]), [])
    (row,) = [r for r in rows if r["id"] == "TD-62"]
    assert row["answered"]["kind"] == "board" and row["answered"]["asker"] == "TD-061"
    html = _render(row)
    assert '<span class="st qans">answered — waiting on TD-061</span>' in html
    assert ">Lift the hold</button>" in html.split('class="more qdots"')[1]


def test_a_stale_open_decided_line_is_a_need_standing_in_its_members_place(tmp_path):
    """TD-1424 (TD-1368's Done when, its reading half): an open decided line `BOARD_WAIT_DAYS` past its answer is a
    need again (`board_waits` false, so Needs you, counted) and still takes the rows of the entries it covers —
    stale or not, the member draws no row of its own. Where the line is then drawn on the card, in the member's
    block's place, is `test_an_undecided_covering_line_stands_in_the_rows_place_on_later_and_the_card`'s `attach`."""
    from shiftlead.ui.inbox import BOARD_WAIT_DAYS, board_answered, board_waits

    old = (NOW.date() - timedelta(days=BOARD_WAIT_DAYS)).isoformat()
    line = _line("TD-60")
    line["decided"] = {"text": "Go", "date": old}
    assert _ids(_board_repos(tmp_path, [line], extra=[_build()])) == []
    got = board_answered({"decided": line["decided"]}, NOW.date().isoformat())
    assert got["stale"] and not board_waits(got)


def test_ledger_for_you_reads_a_bare_ref_as_its_askers_repos(tmp_path):
    """TD-1509 (§4.5 screen 6 *A bare ref elsewhere*): the Inbox's *ledger · your decision* row links a question as
    the Queue's reading does — a bare `TD-60` from a session of repo `a` is never `b`'s, though `b` alone holds one
    open; from a session of `b`, by its record's root named as the reading names it, it is."""
    repos = _repos(tmp_path, "b")
    in_a = [{**FLEET[0], "repo": str(tmp_path / "a")}]
    (row,) = _rows(repos, [_ask()], in_a)
    assert row["answered"] is None and row["answers"] == ["Yes", "No"]
    (row,) = _rows(repos, [_ask()], [{**FLEET[0], "repo": str(tmp_path / "b")}])
    assert row["answered"] is not None and row["answered"]["mid"] == "m-1"


def _pressed(tmp_path, act="decide", answer="Yes") -> dict:
    """The ledger row of `r#TD-60` while a press on it lands: the mark `lay_applying` gives the entry (TD-1508)."""
    repos = _repos(tmp_path, "r")
    for v in repos.values():
        v["ledger"]["entries"][0]["applying"] = {"act": act, "answer": answer, "at": NOW.isoformat()}
    (row,) = _rows(repos, [_ask()])
    return row


def test_a_ledger_row_under_a_press_reads_its_mark_and_draws_only_open(tmp_path):
    """TD-1508 slice 3 (§4.4 *A press is drawn as it lands*, §4.5a *Inbox row: ledger entry*): the mark wins over an
    answer's hold, the row reads its words with what was pressed, and draws no answers, Reply, Go with it, Start
    session or Lift the hold — Open alone, in its ⋯; a road reads *applying <act>*."""
    row = _pressed(tmp_path)
    assert row["applying"]["act"] == "decide" and row["applying_words"] == "answered — applying"
    for html in (_render(row), _render(row, mode="card", home="queue")):
        assert "waiting on designer" not in html
        # the card's line is what the send drew (TD-3496); the Inbox row keeps the mark's words
        said = "You answered: <strong>Yes</strong>. Being written."
        old = "nswered — applying" in html and "you answered &ldquo;Yes&rdquo; — landing on r's board" in html
        assert said in html if "qpress" in html else old  # a capital first on its card
        assert 'data-index="0"' not in html and ">Reply<" not in html and ">Go with it<" not in html
        assert ">Start session<" not in html and ">Lift the hold<" not in html and "Answer…" not in html
    assert '<span class="st qans">answered — applying</span>' in _render(row), "the Inbox's word in its heading"
    assert ">Open</a>" in _render(row).split('class="more qdots"')[1]  # the Inbox keeps it in its ⋯
    # on its card Open alone, its answer bar's, and no ⋯ (TD-1842 step 4)
    on_card = _render(row, mode="card", home="queue")
    assert "qdots" not in on_card and ">Open</a></span></div>" in on_card.split('class="row gap qabarright"')[1]
    road = _pressed(tmp_path, act="back to design", answer="")
    assert road["applying_words"] == "applying back to design"
    assert "landing on r" in _render(road) and "you answered" not in _render(road)
    worded = _pressed(tmp_path, act="done", answer="shipped in #1")
    assert "you wrote &ldquo;shipped in #1&rdquo; — landing on r" in _render(worded)
    assert _rows(_repos(tmp_path, "r"), [])[0]["applying"] is None, "no press: no mark"


def test_on_its_card_a_ledger_row_under_a_press_is_no_want(tmp_path):
    """TD-1508 slice 3: on the Queue card the pressed row leaves the Decide count, as an answered one does."""
    row = _pressed(tmp_path)
    q = qid("r", "TD-60")
    item = {**row, "home": "queue", "on_card": q, "on_row": q}
    drawn: list[dict] = []
    drawn_attach({"needs": [item]}, lambda e, sec: drawn.append(e) or Markup("<div></div>"), ())
    (e,) = drawn
    assert e["want"] == "answered"
