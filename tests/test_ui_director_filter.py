"""TD-1935, design §4.9b *The Director filter*, §4.5 screen 12 *Filters* and screen 6 *The rail*, §4.5a *Queue page:
Director chip, Inbox rail: Director line*: where `org.yml` defines `director:`, while `director.work` is on or an open
mail from the director seat stands, the Queue's chip row gains a **Director** chip after the team and repo chips and
the Inbox rail's *Teams* group a **Director** line. A card (an Inbox row) is the director's while it carries an open
mail whose sender is the director seat; the pick adds to the team chips as they add to each other, the *Needs you*
switch narrows within it, and it is `team=@director` in the link."""

from __future__ import annotations

import re

import pytest
import yaml
from conftest import queue_needs
from design_doc import section
from test_ui_queue import NOW, client, mail, queue
from test_ui_queue_picks import _node

from shiftlead.ui.inbox import inbox_sections, rail_counts, rail_picks, rail_rows
from shiftlead.ui.queue import (
    DIRECTOR_PICK,
    apply_picks,
    attach,
    card_index,
    director_senders,
    filter_chips,
    mark_director,
    picks_query,
    queue_picks,
    queue_view,
)

DIRECTOR = {"id": "ao-dir", "name": "director", "state": "idle", "seat": {"trigger": "prompt"}}
TEAMS = {"sgrind": "s", "dbteam": "db"}


def _dmail(mid: str, text: str, kind: str = "ask", **kw) -> dict:
    return mail(mid, text, kind, **{"from": "ao-dir", **kw})


def _view(entries: list[dict], fleet=(DIRECTOR,)) -> dict:
    """The two-repo Queue with `entries` attached, as the page reads it."""
    q = queue(repo2=True)
    secs = inbox_sections(entries, now=NOW, cards=card_index(q), fleet=list(fleet))
    return queue_view(q, NOW, attach(secs, lambda e, sec: ""))


def _shown(v: dict) -> list[str]:
    return [c["id"] for c in [*v["in_progress"], *v["waiting"], *v["up_next"]] if not c["off"]]


# -- whose mail is the director's -----------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_director_seat_sends_from_a_prompt_record_of_no_team_an_earlier_fill_too():
    fleet = [
        DIRECTOR,
        {"id": "ao-dir-0", "seat": {"trigger": "prompt"}, "superseded_by": "ao-dir"},  # an earlier fill's mail stands
        {"id": "ao-prompts", "seat": {"trigger": "prompt"}, "builtin": "prompts"},  # a repo's prompts seat
        {"id": "ao-tl", "seat": {"trigger": "prompt"}, "team": "grind"},
        {"id": "g1", "name": "grinder-1"},
    ]
    assert director_senders(fleet) == {"ao-dir", "ao-dir-0"}
    assert director_senders(None) == set()


@pytest.mark.unit
def test_a_row_is_the_directors_while_it_carries_its_open_mail():
    own = _dmail("m1", "TD-30?")
    closed = _dmail("m2", "TD-30?", closed_reason="answered")
    other = mail("m3", "TD-20?")
    asked = mail("m4", "which?", director_recommends=[{"id": "m5", "text": "Take A."}])  # its recommendation under it
    state = {"row": "state", "id": "x", "from": "ao-dir"}  # a state row is no mail
    secs = {"needs": [own, other, asked, state], "fyi": [closed]}
    assert mark_director(secs, {"ao-dir"}) is True
    assert [bool(e.get("director")) for e in (own, closed, other, asked, state)] == [True, False, False, True, False]
    assert mark_director({"needs": [mail("m6", "x")], "fyi": [closed]}, {"ao-dir"}) is False, "closed mail stands not"
    got = inbox_sections([_dmail("m7", "TD-30?")], now=NOW, fleet=[DIRECTOR])
    assert got["director_open"] is True and got["needs"][0]["director"] is True
    assert inbox_sections([mail("m8", "x")], now=NOW, fleet=[DIRECTOR])["director_open"] is False


# -- the Queue: the chip and its pick --------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_director_chip_follows_the_team_and_repo_chips_and_is_never_a_repo():
    assert filter_chips(TEAMS, ["db", "s", "x"], [], True) == {
        "team": ["dbteam", "sgrind"],
        "repo": ["x"],
        "director": True,
    }
    assert filter_chips(TEAMS, ["db", "s"], [])["director"] is False
    # a picked `@director` with no director drawn: the chip stays so the pick can be pressed off, and is no repo chip
    assert filter_chips(TEAMS, ["db", "s"], [DIRECTOR_PICK]) == {
        "team": ["dbteam", "sgrind"],
        "repo": [],
        "director": True,
    }


@pytest.mark.unit
def test_the_link_carries_the_pick_as_team_at_director():
    p = queue_picks({"team": "@director,dbteam"})
    assert p["team"] == ["@director", "dbteam"]
    assert picks_query(queue_picks({}), team=DIRECTOR_PICK) == "/queue?team=@director"
    assert picks_query(p, team="dbteam") == "/queue?team=@director"
    assert queue_picks({"team": "%40director"})["team"] == ["%40director"]  # the raw value; the URL layer decodes it


@pytest.mark.unit
def test_the_director_pick_shows_its_cards_alone_or_beside_a_teams():
    entries = [_dmail("m1", "TD-30: keep it back?")]
    v = _view(entries)
    by = {c["id"]: c for c in [*v["in_progress"], *v["up_next"]]}
    assert by["s#TD-30"]["wants"]["director"] and not by["s#TD-20"]["wants"]["director"]
    # no pick: everything shows
    assert _shown(apply_picks(_view(entries), queue_picks({}), TEAMS)) == ["s#TD-10", "s#TD-20", "s#TD-30", "db#TD-5"]
    # on alone: the director's cards alone, and no completed or other-work line
    alone = apply_picks(_view(entries), queue_picks({"team": "@director"}), TEAMS)
    assert _shown(alone) == ["s#TD-30"]
    assert all(ln["off"] for ln in alone["completed"]["lines"]) and all(o["off"] for o in alone["other"])
    # beside a team: either picks a card
    assert _shown(apply_picks(_view(entries), queue_picks({"team": "@director,dbteam"}), TEAMS)) == [
        "s#TD-30",
        "db#TD-5",
    ]
    # off with another pick standing: its cards go unless that pick takes them
    assert _shown(apply_picks(_view(entries), queue_picks({"team": "dbteam"}), TEAMS)) == ["db#TD-5"]
    # the switch narrows within it
    needs = apply_picks(_view(entries), queue_picks({"team": "@director,dbteam", "filter": "needs-you"}), TEAMS)
    assert _shown(needs) == ["s#TD-30"]
    # closed director mail picks nothing
    shut = _view([_dmail("m1", "TD-30: keep it back?", closed_reason="answered")])
    assert _shown(apply_picks(shut, queue_picks({"team": "@director"}), TEAMS)) == []


@pytest.mark.unit
def test_the_browser_passes_the_director_pick_as_the_server_does():
    entries = [_dmail("m1", "TD-30: keep it back?")]
    view = _view(entries)
    cards = [*view["in_progress"], *view["up_next"]]
    items = [
        {"kind": "card", "status": c["status"], "repos": c["repos"], "director": bool(c["wants"]["director"])}
        | {"rows": [{"qid": r["qid"], "title": r["title"]} for r in [c["top"], *c["rows"]]]}
        for c in cards
    ]
    items += [{"kind": "line", "repos": [ln["repo"]], "find": ln["find"]} for ln in view["completed"]["lines"]]
    searches = ["", "?team=@director", "?team=%40director,dbteam", "?team=dbteam", "?team=@director&filter=needs-you"]
    got = _node([{"search": s, "items": items, "teams": TEAMS, "change": {"team": "sgrind"}} for s in searches])
    for s, g in zip(searches, got, strict=True):
        v = apply_picks(_view(entries), queue_picks(dict(_qs(s))), TEAMS)
        want = [c["off"] for c in [*v["in_progress"], *v["up_next"]]] + [ln["off"] for ln in v["completed"]["lines"]]
        assert g["off"] == want, s
        assert g["query"] == picks_query(queue_picks(dict(_qs(s))), team="sgrind"), s


def _qs(search: str) -> list[tuple[str, str]]:
    from urllib.parse import parse_qsl

    return parse_qsl(search.lstrip("?"), keep_blank_values=True)


# -- the Inbox rail: the Director line -------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_rail_draws_the_director_line_last_in_teams_and_it_picks_the_directors_rows():
    secs = inbox_sections(
        [_dmail("m1", "Which?"), mail("m2", "x", team="grind"), _dmail("m3", "fyi", kind="note")],
        now=NOW,
        fleet=[DIRECTOR],
    )
    # the questions are the Queue's now (§4.5d); the rail's counting is read over them as rows the Inbox draws
    for e in secs["needs"]:
        e["home"] = "notes"
    rows = rail_rows(secs)
    rail = rail_counts(rows, rail_picks({}), True)
    assert rail["team_order"] == ["grind", "none", DIRECTOR_PICK]
    assert rail["teams"][DIRECTOR_PICK] == {"shown": 1, "all": 1}  # its *Needs you* rows, as a team's line counts
    assert DIRECTOR_PICK not in rail_counts(rows, rail_picks({}))["team_order"], "not drawn: no line"
    # picked by the link with no director drawn: the line stays, so the pick can be undone
    assert rail_counts(rows, rail_picks({"team": "@director"}))["team_order"][-1] == DIRECTOR_PICK
    picked = rail_counts(rows, rail_picks({"team": "@director"}), True)
    assert picked["sections"]["needs"]["shown"] == 1 and picked["sections"]["fyi"]["shown"] == 1
    beside = rail_counts(rows, rail_picks({"team": "@director,grind"}), True)
    assert beside["sections"]["needs"]["shown"] == 2


# -- the pages -------------------------------------------------------------------------------------------------------


def _fake(entries: list[dict], fleet: list[dict], work: str = "off"):
    from test_ui_queue import fake

    base = fake(queue(repo2=True), entries)

    class Fake(base):  # type: ignore[misc, valid-type]
        async def call(self, method, **kw):
            if method == "list":
                return [dict(r) for r in fleet]
            if method == "settings":
                return {"director": {"work": work}}
            return await super().call(method, **kw)

    return Fake


def _org(tmp_path, director: bool) -> None:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    for r in ("s", "db"):
        (tmp_path / r / ".git").mkdir(parents=True, exist_ok=True)
    doc: dict = {
        "projects": {"p": {"title": "P", "repos": {r: {"kmaster": str(tmp_path / r)} for r in ("s", "db")}}},
        "teams": {
            "sgrind": {"repo": "s", "members": [{"role": "grinder", "name": "g"}]},
            "dbteam": {"repo": "db", "members": [{"role": "grinder", "name": "d"}]},
        },
    }
    if director:
        doc["director"] = {}
    (home / "org.yml").write_text(yaml.safe_dump(doc))


def _chip(html: str) -> str | None:
    m = re.search(r'<a class="qf qfdirector"[^>]*>Director</a>', html)
    return m.group(0) if m else None


def _line(html: str) -> str | None:
    m = re.search(r'<button type="button" class="railline[^"]*" data-group="team" data-value="@director"[^>]*>', html)
    return m.group(0) if m else None


def test_the_pages_draw_the_chip_and_the_line_and_the_link_keeps_the_pick(tmp_path, monkeypatch):
    _org(tmp_path, director=True)
    entries = [_dmail("m1", "TD-30: keep it back?"), _dmail("m2", "a question of no card"),
               _dmail("m3", "fyi", kind="note")]  # fmt: skip
    c = client(monkeypatch, tmp_path, _fake(entries, [DIRECTOR]))
    html = c.get("/queue").text
    chip = _chip(html)
    assert chip and 'aria-pressed="false"' in chip and 'href="/queue?team=@director"' in chip
    assert html.index('class="qf qfteam"') < html.index('class="qf qfdirector"'), "after the team chips"
    card30 = html[html.index('data-card="s#TD-30"') :]
    assert "data-director" in card30[: card30.index(">")]
    # the link's `team=@director` draws it pressed, and the server hides the cards it does not pick
    picked = c.get("/queue?team=@director").text
    assert 'aria-pressed="true"' in _chip(picked)
    cards = dict(x[::-1] for x in re.findall(r'<div class="qcard ([^"]*)" data-card="([^"]+)"', picked))
    assert "qoff" not in cards["s#TD-30"] and "qoff" in cards["s#TD-20"] and "qoff" in cards["db#TD-5"]
    beside = c.get("/queue?team=@director,dbteam").text
    cards = dict(x[::-1] for x in re.findall(r'<div class="qcard ([^"]*)" data-card="([^"]+)"', beside))
    assert "qoff" not in cards["s#TD-30"] and "qoff" not in cards["db#TD-5"] and "qoff" in cards["s#TD-20"]
    # the question on no card is under *Alerts* with the mark the Queue's chip picks (§4.5d)
    assert re.search(r'data-need="m2"[^>]*data-director', queue_needs(c))
    # the Inbox: the Director line in the Teams group, and the row it picks carries the mark
    inbox = c.get("/inbox").text
    line = _line(inbox)
    assert line and ">Director<" in inbox[inbox.index(line) :][:400]
    teams = inbox[inbox.index('id="railteams"') : inbox.index('id="railh-repo"')]
    assert _line(teams), "in the Teams group"
    assert 'aria-pressed="true"' in _line(c.get("/inbox?team=@director").text)
    assert re.search(r'data-msg="m3"[^>]*data-director', inbox)


def test_the_chip_and_the_line_go_with_no_director_or_with_work_off_and_no_open_mail(tmp_path, monkeypatch):
    entries = [_dmail("m1", "TD-30: keep it back?")]
    _org(tmp_path, director=False)
    c = client(monkeypatch, tmp_path, _fake(entries, [DIRECTOR], work="on"))
    assert _chip(c.get("/queue").text) is None and _line(c.get("/inbox").text) is None, "no `director:`"
    _org(tmp_path, director=True)
    quiet = client(monkeypatch, tmp_path, _fake([mail("m9", "TD-20?")], [DIRECTOR], work="off"))
    assert _chip(quiet.get("/queue").text) is None and _line(quiet.get("/inbox").text) is None, "work off, no mail"
    working = client(monkeypatch, tmp_path, _fake([mail("m9", "TD-20?")], [DIRECTOR], work="on"))
    assert _chip(working.get("/queue").text) and _line(working.get("/inbox").text), "work on, no mail"


# -- the design's row ------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_section_4_5a_queue_page_director_chip_inbox_rail_director_line():
    """The test key of §4.5a's *Queue page: Director chip, Inbox rail: Director line* row: the row is built, so it
    says nothing is left to build, and §4.5 screen 12 and §4.9b say so too."""
    (row,) = [
        ln
        for ln in section("4.5a").splitlines()
        if ln.startswith("| Queue page: **Director** chip, Inbox rail: **Director** line | toggle |")
    ]
    assert "TD-1935" in row and "not built" not in row
    assert "team=@director" in row
    for num in ("4.5", "4.9b"):
        lines = [ln for ln in section(num).splitlines() if "TD-1935" in ln]
        assert lines and not [ln for ln in lines if re.search(r"[Dd]esigned, not built\*?[,:)]? ?\(?TD-1935", ln)]
