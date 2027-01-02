"""TD-3903, design §4.5d *Notes* (and §4.10 *The question stays with its result*): what needs nobody is on `/notes` in
six sections, each row with the buttons the section's table names and no others; a closed question that carries its
asker's outcome is one row timed by the outcome, and the home keeps it while that note stands."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from test_ui_inbox import entry

from sessionorc import mail
from sessionorc.client import LocalClient
from sessionorc.models import PERSON
from shiftlead.ui import inbox as inbox_mod
from shiftlead.ui import needs, notes
from shiftlead.ui.app import templates

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def iso(ago: timedelta = timedelta()) -> str:
    return (NOW - ago).strftime("%Y-%m-%dT%H:%M:%SZ")


def outcome(state: str, by: str = "", ago: timedelta = timedelta(hours=1), **kw):
    return {"state": state, "text": f"it is {state}", "at": iso(ago), "by": by, **kw}


def closed(mid: str, reason: str = "replied", **kw):
    return entry(mid, "ask", closed_reason=reason, closed_at=iso(timedelta(hours=2)), closed_by="m-reply", **kw)


def drawn(entries=(), **kw) -> dict[str, list[dict]]:
    secs = inbox_mod.inbox_sections(list(entries), now=NOW, **kw)
    return notes.sections(secs, {e["id"] for e in entries})


def ids(got) -> dict[str, list[str]]:
    return {name: [str(e.get("id")) for e in rows] for name, rows in got.items() if rows}


def board(key: str, kind: str, **kw) -> dict:
    return {
        "row": "board", "id": f"board:/r:{key}", "key": key, "kind": kind, "board": "/r/docs/user_attention.md",
        "repo": "repo", "repo_name": "repo", "text": "look at it", "line": 3, "at": iso(), "due": "2026-12-24",
        "due_tag": "due today", **kw,
    }  # fmt: skip


def html(section: str, rows) -> str:
    return templates.get_template("notes_rows.html").render(rows=rows, section=section, origin="")


def buttons(page: str) -> list[str]:
    """The names of every control a row draws, its **⋯** menu's among them, in order."""
    found = re.findall(
        r'<(?:button|a)\b(?![^>]*class="(?:badge|mono boardkey|ref|pagelink))[^>]*>([^<]*)</(?:button|a)>', page
    )
    return [t.strip() for t in found if t.strip() and not t.startswith("#")]


# -- which section (§4.5d *Where each thing goes*, the table) ------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    ("row", "section"),
    [
        (entry("m-note"), "sessions"),
        (entry("m-late", "reply"), "sessions"),
        (closed("m-done", outcome=outcome("done", "m-n")), "sessions"),
        (closed("m-drop", outcome=outcome("dropped", "m-n")), "sessions"),
        (closed("m-blok", outcome=outcome("blocked", "m-n", replied={"at": iso(), "by": "m-r"})), "sessions"),
        (entry("m-fyi", shows="fyi", director=True), "sessions"),
        (entry("m-watch", shows="watch", director=True), "sessions"),
        (entry("m-act", shows="act", director=True), "sessions"),
        (entry("m-ans", "note", answered={"asker": "a", "question": "q?", "answerer": "lead"}), "answered"),
        (closed("m-wait", owes=True), "waiting"),
        (entry("m-sys", from_="system"), "system"),
        (closed("m-declined", "declined"), "settled"),
        (closed("m-withdrawn", "withdrawn"), "settled"),
        (closed("m-lapsed", "lapsed"), "settled"),
        (closed("m-expired", "expired"), "settled"),
        (closed("m-merged", "merged"), "settled"),
        (closed("m-again", outcome=outcome("asked_again")), "settled"),
        (closed("m-gone", outcome=outcome("asker_gone")), "settled"),
    ],
    ids=lambda v: v if isinstance(v, str) else v["id"],
)
def test_each_row_of_the_table_is_in_its_section(row, section):
    assert ids(drawn([row])) == {section: [row["id"]]}


@pytest.mark.unit
def test_a_board_item_that_asks_nothing_a_trail_row_and_a_stuck_row_at_waiting_are_placed():
    got = drawn(
        boards=[board("board:w", "watch"), board("board:f", "fyi")],
        trail=[{"id": "t-1", "sid": "ao-w1", "kind": "question", "how": "resolved", "last": iso()}],
        states=[{"row": "stuck", "waiting": True, "id": "stuck:1", "sid": "ao-w1", "name": "w1", "at": iso()}],
    )
    assert sorted(ids(got)["boards"]) == ["board:/r:board:f", "board:/r:board:w"]
    assert ids(got)["settled"] == ["t-1"] and ids(got)["waiting"] == ["stuck:1"]


@pytest.mark.unit
def test_none_that_needs_the_person_and_no_promote_line_is_there():
    got = drawn(
        [entry("m-ask", "ask"), closed("m-blok", outcome=outcome("blocked", "m-n"))],
        states=[{"row": "promote", "fyi": True, "id": "promote:r", "sid": "promote:r", "at": iso()}],
    )
    assert ids(got) == {}


@pytest.mark.unit
def test_a_handed_entrys_blocked_note_is_no_row_and_a_finished_ones_is():
    handed = [{"id": "m-h", "kind": "ask", "outcome": outcome("blocked", "m-n"), "handed_row": True, "at": iso()}]
    assert ids(drawn([entry("m-n")], handed=handed)) == {}
    assert ids(drawn([entry("m-n")])) == {"sessions": ["m-n"]}


# -- what came of an answer, and *new* -------------------------------------------------------------------------------


@pytest.mark.unit
def test_a_question_of_three_days_ago_answered_today_is_first_once_and_its_note_is_no_row():
    q = closed("m-q", at=iso(timedelta(days=3)), outcome=outcome("done", "m-n", timedelta(minutes=5)))
    got = drawn([q, entry("m-n", at=iso(timedelta(minutes=5))), entry("m-other", at=iso(timedelta(hours=1)))])
    assert ids(got) == {"sessions": ["m-q", "m-other"]}
    stamps = notes.new_stamps(got)
    assert stamps == [iso(timedelta(minutes=5)), iso(timedelta(hours=1))], "counted once, by the outcome's time"
    assert got["sessions"][0]["dismiss_ids"] == ["m-q", "m-n"], "one Dismiss takes both"


@pytest.mark.unit
def test_what_is_never_new():
    got = drawn(
        [
            entry("m-sys", from_="system"),
            closed("m-lapsed", "lapsed"),
            entry("m-rules", answered={"asker": "a", "answerer": "rules"}),
            closed("m-blok", outcome=outcome("blocked", "m-n", replied={"at": iso(), "by": "m-r"})),
            entry("m-report", report_replied=True),
        ]
    )
    assert notes.new_stamps(got) == []


# -- the buttons (the table's and no others) ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    ("section", "row", "names"),
    [
        ("sessions", entry("m-note"), ["Dismiss", "Put on the board"]),
        ("sessions", closed("m-done", outcome=outcome("done", "m-n")), ["Dismiss", "Put on the board"]),
        ("sessions", entry("m-act", shows="act", director=True), ["Dismiss"]),
        ("answered", entry("m-a", answered={"asker": "a", "answerer": "lead"}), ["Overrule", "Dismiss"]),
        ("answered", entry("m-r", answered={"asker": "a", "answerer": "rules"}), ["Dismiss"]),
        ("waiting", closed("m-w", owes=True), ["Dismiss", "Reply"]),
        ("system", entry("m-sys", from_="system"), ["Dismiss", "Put on the board"]),
        ("settled", closed("m-l", "lapsed"), ["Dismiss", "Put on the board"]),
    ],
)
def test_each_sections_rows_draw_the_tables_buttons_and_no_others(section, row, names):
    assert buttons(html(section, drawn([row])[section])) == names


@pytest.mark.unit
def test_a_board_items_and_a_stuck_rows_and_a_handed_entrys_buttons():
    got = drawn(
        boards=[board("board:w", "watch", editor={"href": "vscode://x", "label": "Editor"})],
        trail=[{"id": "t-1", "sid": "ao-w1", "kind": "question", "how": "resolved", "last": iso()}],
        states=[
            {
                "row": "stuck",
                "waiting": True,
                "id": "s",
                "sid": "x",
                "name": "w1",
                "open": "ao-w1",
                "text": "x",
                "at": iso(),
            }
        ],
    )
    assert buttons(html("boards", got["boards"])) == ["Done", "Reply", "Open board"]
    assert buttons(html("settled", got["settled"])) == ["Dismiss", "Put on the board"]
    assert buttons(html("waiting", got["waiting"])) == ["Open"]
    handed = {"id": "m-h", "handed_row": True, "home": "notes", "holder_name": "w1", "holder_open": "ao-w1",
              "kind": "ask", "entry": {}, "when": iso(), "isec": "waiting",
              "dismiss_ids": ["m-h"], "text": "x"}  # fmt: skip
    assert buttons(html("waiting", [handed])) == ["Dismiss"]
    assert "Snooze" not in html("boards", got["boards"])


@pytest.mark.unit
def test_a_sessions_name_opens_its_focus_where_the_home_still_has_it():
    for section, row in (
        ("sessions", entry("m-n")),
        ("waiting", closed("m-w", owes=True)),
        ("answered", entry("m-a", answered={"asker": "a", "answerer": "lead"}, asker_open="ao-w2")),
    ):
        page = html(section, drawn([row])[section])
        assert 'href="/focus/ao-w1"' in page, section
        assert "Open</a>" not in page, "the name is the link: no Open beside it"
    assert 'href="/focus/ao-w2"' in html("answered", drawn([row])["answered"])
    assert "/focus/" not in html("sessions", drawn([entry("m-n", from_open="")])["sessions"])


# -- the row's address (§4.5d *A row has an address*) -----------------------------------------------------------------


@pytest.mark.unit
def test_queue_row_lands_on_notes_for_a_note_and_for_a_boards_line_by_its_id():
    secs = inbox_mod.inbox_sections([entry("m-note"), entry("m-ask", "ask")], now=NOW, boards=[board("board:d", "fyi")])
    assert needs.landing(secs, "m-note")[0] == "notes"
    assert needs.landing(secs, "board:d")[0] == "notes"
    assert needs.landing(secs, "m-ask")[0] == "here"
    assert needs.landing(secs, "m-nope") == ("gone", None)


# -- the home keeps a question with its result (§4.10) --------------------------------------------------------------


@pytest.mark.integration
async def test_the_sweep_keeps_an_answered_question_while_its_note_stands(agent, tmp_path):
    async with LocalClient() as person:
        s = await person.call("create", name="w", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])
        sid = s["id"]
        async with LocalClient(caller=sid) as w:

            async def answered(text: str) -> str:
                q = (await w.call("msg", to=PERSON, text=text, kind="ask"))["entry"]
                await person.call("msg", to=sid, text="merge it", kind="reply", reply_to=q["id"])
                return q["id"]

            def held() -> set[str]:
                return {e.id for e in agent.person_inbox}

            def get(mid: str):
                return next(e for e in agent.person_inbox if e.id == mid)

            done, dropped = await answered("one?"), await answered("two?")
            notes_of = {}
            for q, state in ((done, "done"), (dropped, "dropped")):
                notes_of[q] = (await w.call("msg", to=PERSON, text=f"it is {state}", outcome=state, for_=q))["entry"][
                    "id"
                ]
            silent = await answered("four?")
            agent.person_inbox[[e.id for e in agent.person_inbox].index(silent)].outcome = {
                "state": "asked_again",
                "text": "",
                "at": get(silent).closed_at,
                "by": "",
            }
            blocked = await answered("three?")
            note = (await w.call("msg", to=PERSON, text="waits on a key", outcome="blocked", for_=blocked))["entry"]
            await person.call("msg", to=sid, text="here", kind="reply", reply_to=note["id"])
            assert get(note["id"]).report_replied, "its note is not new once it stands alone"

            # answered three days before the next sweep
            then = datetime.now(UTC) - timedelta(days=3)
            for q in (done, dropped, silent):
                get(q).closed_at = then.strftime("%Y-%m-%dT%H:%M:%SZ")
            now = datetime.now(UTC)
            await agent._sweep_mail(now)
            assert {done, dropped, notes_of[done], notes_of[dropped]} <= held()
            assert silent not in held(), "a question closed with no result goes 12 hours after it closed"
            await agent._sweep_mail(now + timedelta(days=6))
            assert {done, dropped} <= held()
            assert blocked not in held() and note["id"] in held(), "a replied blocked one keeps its 12 hours"
            await agent._sweep_mail(now + mail.PERSON_FYI_AGE + timedelta(hours=1))
            assert not {done, dropped, *notes_of.values()} & held(), "gone in the sweep that archives its note"
        await person.call("kill", id=sid)


# -- the page ---------------------------------------------------------------------------------------------------------


@pytest.mark.integration
def test_the_page_its_part_the_message_page_and_the_old_address(subprocess_agent, tmp_path):
    from fastapi.testclient import TestClient
    from test_ui_inbox import sender_session

    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        for e in c.get("/api/person/inbox").json()["entries"]:
            c.post("/api/person/unmail", json={"msg": e["id"]})
        sid = sender_session(c, tmp_path, name="noter")

        async def send():
            async with LocalClient(caller=sid) as w:
                return [
                    (await w.call("msg", to=PERSON, text=f"note number {n}", kind="note"))["entry"]["id"]
                    for n in range(12)
                ]

        import asyncio

        sent = asyncio.run(send())
        page = c.get("/notes")
        assert page.status_code == 200 and "Nothing here waits for you." in page.text
        # notes of one second tie, so which two are left out is not asked: ten are sent, and *+2 more* for the rest
        left = [i for i in sent if f'data-msg="{i}"' not in page.text]
        assert "+2 more" in page.text and len(left) == 2
        assert left[0] in c.get("/notes?find=number").text, "a find reads the sections whole"
        opened = c.get(f"/notes?row={left[0]}").text  # a row past the ten opens its *+n more*
        assert f'data-msg="{left[0]}"' in opened
        part = c.get("/api/notes?all=sessions").json()["sections"]["sessions"]
        assert part["n"] == 12 and part["more"] == 0 and left[0] in part["html"]
        assert len(c.get("/api/notes/new").json()["new"]) == 12

        message = c.get(f"/message/{sent[-1]}?back=/notes")
        assert message.status_code == 200 and f'href="/notes?row={sent[-1]}"' in message.text
        assert c.get(f"/inbox/{sent[-1]}").status_code == 200, "the old address stands"
        went = c.get(f"/queue?row={sent[-1]}", follow_redirects=False)
        assert went.status_code == 303 and went.headers["location"] == f"/notes?row={sent[-1]}"
        assert 'id="qnotes"' in c.get("/queue").text

        got = c.post("/api/person/dismiss", json={"msg": sent})
        assert got.status_code == 200
        assert c.get("/api/notes").json()["sections"]["sessions"]["n"] == 0
