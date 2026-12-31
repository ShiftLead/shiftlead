"""The Queue's view in two steps (design §4.5 screen 12 *The Queue's own time* item 1, TD-4703): only a card that is
sent is worked out whole, and a card's session is looked up in an index of the live records, not searched for."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_ui_queue import at, card, client, done_entry, fake, mail, row

from sessionorc import entryid
from sessionorc.models import is_ended
from shiftlead.ui import queue as queue_mod
from shiftlead.ui.common import templates

pytestmark = pytest.mark.unit

UP, WAITING, DONE = 45, 20, 45  # past the page's thirty, ten and thirty


def seeded() -> tuple[dict, list[dict]]:
    """A home whose Queue is cut: `UP` Up next, `WAITING` Waiting and `DONE` completed lines, each line closed by a
    PR of its own, with a question on the first and last card of each group."""
    cards = [card(row("s", f"TD-{n}", f"Up {n}"), place=n) for n in range(100, 100 + UP)]
    cards += [card(row("s", f"TD-{n}", f"Waits {n}"), group="waiting") for n in range(200, 200 + WAITING)]
    done = [
        {
            "id": f"s#TD-{n}",
            "closed": at(n - 299),
            "at": at((n - 299) / 10),
            "ids": [f"s#TD-{n}"],
            "entries": [{**done_entry(f"TD-{n}", f"Done {n}", at(1), n, "did it"), "by": {"pr": n}}],
        }
        for n in range(300, 300 + DONE)
    ]
    asked = [100, 100 + UP - 1, 200, 200 + WAITING - 1]
    return {"cards": cards, "completed": done, "other_work": [], "at": at(0)}, [
        mail(f"m-{n}", f"TD-{n}: which one?", answers=["a", "b"]) for n in asked
    ]


@pytest.fixture
def seen(monkeypatch):
    """What the second step worked out: the rows drawn, the cards whose session was looked up, the closers."""
    got: dict[str, list] = {"rows": [], "sessions": [], "closers": []}
    row_key, card_session, who_closed = queue_mod.row_key, queue_mod.card_session, queue_mod.who_closed

    def rows(e):
        got["rows"].append(e["id"])
        return row_key(e)

    def sessions(c, fleet, on=""):
        got["sessions"].append(c["id"])
        return card_session(c, fleet, on)

    def closers(by, pr):
        got["closers"].append(pr)
        return who_closed(by, pr)

    monkeypatch.setitem(templates.env.globals, "row_key", rows)  # the row's template alone calls it
    monkeypatch.setattr(queue_mod, "card_session", sessions)
    monkeypatch.setattr(queue_mod, "who_closed", closers)
    return got


def test_a_cut_page_draws_no_row_looks_up_no_session_and_reads_no_closer_for_a_stub(tmp_path, monkeypatch, seen):
    q, entries = seeded()
    html = client(monkeypatch, tmp_path, fake(q, entries)).get("/queue").text
    assert "data-past=" in html and "data-wpast=" in html and "data-dpast=" in html
    assert sorted(set(seen["rows"])) == ["m-100", "m-200"]  # the two sent cards' items, none of the stubs'
    drawn = {f"s#TD-{n}" for n in [*range(100, 130), *range(200, 210)]}
    assert set(seen["sessions"]) == drawn
    assert sorted(seen["closers"]) == list(range(300, 330))


def test_a_card_page_works_out_the_found_card_or_line_alone(tmp_path, monkeypatch, seen):
    q, entries = seeded()
    c = client(monkeypatch, tmp_path, fake(q, entries))

    def load(cid: str) -> None:
        for v in seen.values():
            v.clear()
        assert c.get(f"/card/s%23{cid}").status_code == 200

    load("TD-100")
    assert set(seen["rows"]) == {"m-100"} and set(seen["sessions"]) == {"s#TD-100"} and not seen["closers"]
    load("TD-340")  # a completed card's line
    assert not seen["rows"] and not seen["sessions"] and seen["closers"] == [340]
    load("TD-999")  # no card has it
    assert not seen["rows"] and not seen["sessions"] and not seen["closers"]


def test_the_queue_names_the_views_work_as_the_step_view(tmp_path, monkeypatch):
    q, entries = seeded()
    got = client(monkeypatch, tmp_path, fake(q, entries)).get("/queue").headers["Server-Timing"]
    assert "view;dur=" in got


# -- the index against a plain search ------------------------------------------------------------------------------


def plain(c: dict, fleet: list[dict], on: str = "") -> dict:
    """`card_session` as a search of every record, as it was before the index."""
    start = str(c.get("start") or "")
    kept = not start
    rows = (
        [{"qid": str(q)} for q in c.get("ids") or ()]
        if kept
        else [r for r in [c.get("top"), *(c.get("rows") or [])] if r and not r.get("archived")]
    )
    live = [s for s in fleet if not is_ended(s) and s.get("repo")]

    def of(q):
        repo, _, ref = q.partition("#")
        return ref, [s for s in live if Path(str(s["repo"])).name == repo]

    def holders(q):
        ref, here = of(q)
        return [
            s
            for s in here
            if queue_mod.same_td(str(s.get("name") or "").upper(), ref) or queue_mod.claim_on(s, ref) is not None
        ]

    def mine(ss):
        return sorted((s for s in ss if not s.get("unattended")), key=lambda s: str(s.get("id")))

    def marks(q):
        ref, here = of(q)
        beside = [s for s in here if not s.get("unattended") and queue_mod.beside_td(s.get("name"), ref)]
        laned = [
            s for s in here if not s.get("unattended") and any(queue_mod.same_td(x, ref) for x in s.get("lane") or ())
        ]
        return [*holders(q), *beside, *(laned if kept else ())]

    def holder(q):
        ref, here = of(q)
        s = next((s for s in sorted(here, key=lambda s: str(s.get("id"))) if queue_mod.claim_on(s, ref)), None)
        s = s or next((s for s in here if queue_mod.same_td(str(s.get("name") or "").upper(), ref)), None)
        if s is None:
            return {}
        p = queue_mod.claim_on(s, ref) or {}
        git = s.get("git") if isinstance(s.get("git"), dict) else {}
        return {
            "id": str(s.get("id") or ""),
            "name": str(s.get("name") or s.get("id") or ""),
            "branch": str(p.get("branch") or ""),
            "pr": p.get("pr") or None,
            "review_pr": p.get("review_pr") or None,
            "git_branch": str(git.get("branch") or ""),
        }

    on = on or start
    own = mine(marks(on)) if on else []
    own = own or mine(s for r in rows for s in marks(str(r.get("qid") or "")))
    return {
        "start": start,
        "own": str(own[0]["id"]) if own else "",
        "other": holder(on) if on and not own else {},
    }


def rec(sid: str, name: str = "w", unattended: bool = True, repo: str = "/x/s", state: str = "working", **kw) -> dict:
    return {"id": sid, "name": name, "unattended": unattended, "repo": repo, "state": state, **kw}


def claim(ref: str, status: str = "claimed", pr: int | None = None) -> dict:
    return {"ref": ref, "status": status, "pr": pr, "branch": f"b-{ref}"}


FLEETS = {
    "claimed": [rec("b", progress=[claim("TD-005", pr=3)]), rec("a", progress=[claim("TD-5")])],
    "released": [rec("a", progress=[claim("TD-005", "done")])],
    "ended": [rec("a", "td-5", state="exited", progress=[claim("TD-005")]), rec("b", "td-5", state="closed")],
    "named": [rec("b", "td-5", unattended=False), rec("a", "td-005"), rec("c", "TD-6")],
    "beside": [rec("a", "with-td-5", unattended=False), rec("b", "with-td-005-2", unattended=False)],
    "beside, unattended": [rec("a", "with-td-5")],
    "laned": [rec("a", unattended=False, lane=["TD-5"]), rec("b", lane=["TD-005"])],
    "another repo": [rec("a", "td-5", repo="/x/other", progress=[claim("TD-005")]), rec("b", "td-5", repo="")],
    "a second prefix": [rec("a", "sl-5", unattended=False), rec("b", progress=[claim("SL-005")], lane=["SL-5"])],
    "two on one entry": [
        rec("z", "td-5"),
        rec("y", progress=[claim("TD-007"), claim("TD-005")]),
        rec("x", "with-td-5", unattended=False, progress=[claim("TD-005")]),
    ],
}


@pytest.mark.parametrize("shape", FLEETS)
def test_card_session_by_the_index_answers_as_a_search_does(shape, monkeypatch):
    monkeypatch.setattr(entryid, "_REPO_PREFIXES", {})
    entryid.learn({"/x/s": {"name": "s", "ledger": {"prefixes": ["TD", "SL"]}}})
    fleet = FLEETS[shape]
    open_card = card(row("s", "TD-005", "one"), rows=[row("s", "TD-007", "two"), row("s", "TD-9", "three")])
    cards = [
        {**open_card, "start": "s#TD-005"},
        {**open_card, "start": "s#TD-007"},
        {"id": "s#TD-005", "ids": ["s#TD-5", "s#TD-007"]},  # a kept card
    ]
    index = queue_mod.Sessions(fleet)
    for c in cards:
        for on in ("", "s#TD-005", "s#TD-007"):
            assert queue_mod.card_session(c, index, on) == plain(c, fleet, on), (shape, c.get("start"), on)
