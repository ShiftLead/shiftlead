"""The orphaned question's row (design §4.5a *Inbox row: orphaned question*, §4.10 *A question about a
reference outlives its asker*; TD-216 slice 2): the standing — where an answer goes, said before the
press — the section and the count, the row's controls, the reply route's result, and `ao inbox`.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from conftest import with_origin
from test_ui_inbox import entry, iso, rows

from sessionorc import mail

NOW = datetime(2026, 9, 28, 12, tzinfo=UTC)
ORPHANED = {"at": "2026-09-28T10:00:00Z", "how": "closed", "ref": "TD-149", "name": "grinder-ao-2",
            "repo": "/home/k/agentorc", "host": "kmaster", "team": "ao-grind"}  # fmt: skip


def rec(sid, name, state="working", *progress):
    return {"id": sid, "name": name, "state": state, "progress": list(progress)}


def claim(ref, at=NOW - timedelta(hours=1), status="claimed", source="declared"):
    return {"ref": ref, "status": status, "source": source, "at": iso(at)}


def orphan(mid="m-1", kind="ask", **kw):
    return entry(mid, kind, about="TD-149", orphaned={**ORPHANED, **kw.pop("orphaned", {})}, **kw)


# -- the standing (§4.5a) -------------------------------------------------------------------------


@pytest.mark.unit
def test_the_standing_names_the_holder_or_says_nobody_holds_it():
    """A live record with an unexpired declared lease on the reference is who the answer reaches;
    an expired lease, a derived claim, a `done` and a record that is not live hold nothing."""
    e = orphan()
    fleet = [
        rec("ao-a", "grinder-ao-1", "working", claim("TD-149")),
        rec("ao-b", "old", "working", claim("TD-149", at=NOW - timedelta(hours=13))),
        rec("ao-c", "derived", "working", claim("TD-149", source="derived")),
        rec("ao-d", "gone", "exited", claim("TD-149")),
        rec("ao-e", "finished", "idle", claim("TD-149", status="done")),
    ]
    st = mail.orphan_standing(e, fleet, NOW)
    assert st["holders"] == [{"id": "ao-a", "name": "grinder-ao-1"}]
    assert (
        st["text"] == "its session was closed — grinder-ao-1 holds TD-149: your answer reaches it, and agentorc's board"
    )
    none = mail.orphan_standing(orphan(orphaned={"how": "forgotten"}), fleet[1:], NOW)
    assert none["holders"] == [] and none["text"] == (
        "its session was forgotten — nobody holds TD-149: your answer is written on agentorc's board"
    )
    two = mail.orphan_standing(e, [fleet[0], rec("ao-f", "grinder-ao-3", "idle", claim("TD-149"))], NOW)
    assert "grinder-ao-1, grinder-ao-3 hold TD-149: your answer reaches them" in two["text"]
    assert mail.orphan_standing(entry("m-2", "ask", about="TD-149"), fleet, NOW) is None  # not orphaned


# -- the section and the count (§4.10 *An orphaned steer lapses to its default*) --------------------


@pytest.mark.unit
def test_an_orphaned_steer_is_steering_while_its_clock_runs_and_counted_once_it_is_cleared():
    from shiftlead.ui.app import inbox_sections

    running = orphan("m-1", "steer", default="drop it", bound=iso(NOW + timedelta(minutes=21)))
    cleared = orphan("m-2", "steer", default="drop it", bound=None)
    ask = orphan("m-3", "ask")
    plain = entry("m-4", "steer", default="x", bound=None)  # not orphaned: no bound is still Steering
    got = inbox_sections([running, cleared, ask, plain], now=NOW)
    assert [e["id"] for e in got["steering"]] == ["m-1", "m-4"]
    assert sorted(e["id"] for e in got["needs"]) == ["m-2", "m-3"] and got["count"] == 2


# -- the row (§4.5a) ------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_orphaned_row_draws_the_standing_and_offers_no_pause_and_no_open():
    std = {"text": "its session was closed — nobody holds TD-149: your answer is written on agentorc's board"}
    ask = orphan("m-1", "ask", from_open="", from_name="grinder-ao-2", standing=std, answers=["this", "that"])
    html = rows("needs", [ask])
    assert "nobody holds TD-149: your answer is written on agentorc&#39;s board" in html
    assert 'data-act="reply"' in html and 'data-act="answer"' in html and 'data-act="unmail"' in html
    assert 'data-act="snooze"' in html  # an `ask` has no clock
    assert 'data-act="pause"' not in html and 'href="/focus/' not in html and 'data-act="gowithit"' not in html
    assert 'class="st rowerr"' in html  # where a refused write is drawn

    running = orphan("m-2", "steer", default="drop it", bound=iso(NOW + timedelta(minutes=21)), left="21m 0s",
                     from_open="", standing=std)  # fmt: skip
    html = rows("steering", [running])
    assert "its asker would have gone with: drop it" in html
    assert "21m 0s left, then its default stands" in html and 'data-then="then its default stands"' in html
    assert "waits on you" not in html
    assert 'data-act="gowithit"' in html and 'data-act="pause"' not in html
    assert 'data-act="snooze"' not in html  # Snooze once the clock is gone

    cleared = orphan("m-3", "steer", default="drop it", bound=None, from_open="", standing=std)
    html = rows("needs", [cleared])
    assert 'data-act="snooze"' in html and 'data-act="gowithit"' in html and "timeleft" not in html


@pytest.mark.unit
def test_an_orphaned_steers_time_says_what_its_bound_does_for_its_team():
    """TD-2861 (§4.5a *Inbox row: orphaned question*; §4.10 *An orphaned `steer` lapses to its default*): the
    default stands at the bound, and the asker's team, wound down, is asked to start under `on_work: ask`, is
    started under `start` and waits for Start under `off`; a team that stopped rather than wound down waits for
    Start; a team with a live record, or no team, names none. Drawn on the row and ticked by `app.js` alike."""
    from shiftlead.ui.inbox import orphan_then

    e = orphan("m-1", "steer", default="drop it", bound=iso(NOW + timedelta(minutes=21)))
    done = {"at": iso(NOW - timedelta(hours=1))}
    wound = [{**rec("ao-x", "grinder-ao-2", "closed"), "team": "ao-grind", "unattended": True, "out_of_work": done}]
    stopped = [{**rec("ao-x", "grinder-ao-2", "closed"), "team": "ao-grind", "unattended": True}]
    live = [*wound, {**rec("ao-y", "grinder-ao-1", "working"), "team": "ao-grind", "unattended": True}]
    stands = "then its default stands"
    assert orphan_then(e, wound, lambda t: "ask") == f"{stands} and ao-grind is asked to start"
    assert orphan_then(e, wound, lambda t: "start") == f"{stands} and ao-grind is started"
    assert orphan_then(e, wound, lambda t: "off") == f"{stands} and ao-grind waits for Start"
    assert orphan_then(e, stopped, lambda t: "start") == f"{stands} and ao-grind waits for Start"
    assert orphan_then(e, live, lambda t: "ask") == stands
    assert orphan_then(orphan("m-2", "steer", orphaned={"team": ""}), wound, lambda t: "ask") == stands
    # TD-3173 (§4.9e): after the cut-over rule 8 writes no work, so a switched home names no team action
    for how in ("ask", "start", "off"):
        assert orphan_then(e, wound, lambda t, how=how: how, cut_over=True) == stands
    assert orphan_then(e, stopped, lambda t: "start", cut_over=True) == stands

    then = f"{stands} and ao-grind is asked to start"
    row = {**e, "then": then, "from_open": "", "standing": {"text": "x"}}
    html = rows("steering", [{**row, "left": "21m"}])
    assert "21m left, then its default stands and ao-grind is asked to start" in html
    assert f'data-then="{then}"' in html
    gone = rows("steering", [{**row, "left": ""}])
    assert "the time is up: its default stands and ao-grind is asked to start" in gone
    js = (pathlib.Path(__file__).parents[1] / "src/shiftlead/ui/static/app.js").read_text()
    tick = js[js.index('$$(".timeleft[data-deadline]")') :][:900]
    assert 'el.textContent = left ? `${left} left, ${then}` : `the time is up: ${then.replace(/^then /, "")}`;' in tick
    assert "waits on you" not in tick


@pytest.mark.unit
def test_only_a_failed_write_is_drawn_as_not_written():
    """TD-234: *not written* is the refused board line (§4.5a), so only Reply, a suggested answer and
    Go with it draw it on the row; a failed Snooze or Delete wrote nothing and keeps only its toast.
    Read from the source: the row's error is gated by the three presses that write."""
    js = (pathlib.Path(__file__).parents[1] / "src/shiftlead/ui/static/app.js").read_text()
    catch = js[js.index("const named = { identity_log:") : js.index("if (writes) AO.drawPressErr(")]
    assert 'const writes = ["reply", "answer", "gowithit", "ledger", "ledger_reply"].includes(action);' in catch
    assert "AO.pressErr(writes ? `not written: ${e.message}`" in catch
    for press in ("snooze", "unmail", "pause"):
        assert f'"{press}"' not in catch.split("const writes = ")[1].split(";")[0]


# -- the reply route and `ao inbox`, end to end ---------------------------------------------------


def _git(root: pathlib.Path, *args: str) -> str:
    cp = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    # git's own words in the failure: a bare exit 128 in CI could not say which of its fatal causes it was (TD-659)
    assert cp.returncode == 0, f"git {' '.join(args)} exited {cp.returncode}: {cp.stderr.strip()}"
    return cp.stdout.strip()


def test_the_inbox_row_and_the_reply_route_for_an_orphaned_question(subprocess_agent, tmp_path, capsys):
    """The page's person read carries the standing under the asker's name with nothing to open; a
    Reply through the page's route writes the board and answers the toast's sentence — no reply
    entry, so the route does not look for one — and `ao inbox` prints the standing beside it."""
    from fastapi.testclient import TestClient

    from sessionorc.client import call_sync
    from shiftlead import cli
    from shiftlead.ui.app import create_app

    repo = tmp_path / "agentorc"
    (repo / "docs").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    from _v3board import write_board

    # a v3 board, the directory committed with its stub (ledgerboard v3.0, TD-1881)
    write_board(repo, "# User attention\n\n## Needs the user\n\n- [ ] 2026-09-01 — x. Due: 2026-09-22.\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    with_origin(repo)  # the write-back lands on origin's head (§4.4, TD-264); the child has the fake gh
    home = pathlib.Path(os.environ["SHIFTLEAD_HOME"])
    (home / "repos.txt").write_text(f"{repo}\n")
    (home / "hosts.yml").write_text(f"local:\n  repos_registry: {home / 'repos.txt'}\n")

    w = call_sync("create", name="asker", dir=str(repo), adapter="agentshell", argv=["bash", "--norc"])["id"]
    q = call_sync("msg", caller=w, to="person", text="Which fetcher first?", about="TD-149", kind="ask")["entry"]["id"]
    call_sync("close", id=w)
    try:
        with TestClient(create_app()) as c:
            e = next(e for e in c.get("/api/person/inbox").json()["entries"] if e["id"] == q)
            assert e["from_name"] == "asker" and e["from_open"] == ""
            assert e["standing"]["text"] == (
                "its session was closed — nobody holds TD-149: your answer is written on agentorc's board"
            )
            assert "your answer is written on agentorc&#39;s board" in c.get("/inbox").text

            assert cli.main(["inbox"]) == 0
            out = capsys.readouterr().out
            assert "  its session was closed — nobody holds TD-149" in out

            r = c.post("/api/person/reply", json={"reply_to": q, "text": "the DIU one"})
            assert r.status_code == 200, r.text
            got = r.json()
            assert got["note"].startswith("written on the board") and got["board"] and got["closed"] == q
        # read on origin's head, where the write-back landed: a pull of the checkout here raced the
        # home's own pull of it (§6 *Pull*) and once exited 128 in CI (TD-659)
        origin = pathlib.Path(_git(repo, "remote", "get-url", "origin"))
        # a new item's file in the board's directory (ledgerboard v3.0, TD-1881)
        (path,) = _git(origin, "grep", "-l", "the DIU one", "main", "--", "docs/user_attention").split()
        shown = _git(origin, "show", path)
        assert "the DIU one" in shown and "TD-149" in shown
        # `ao msg --reply-to` by a person takes the same road, and says where the answer went
        w = call_sync("create", name="asker", dir=str(repo), adapter="agentshell", argv=["bash", "--norc"])["id"]
        q2 = call_sync("msg", caller=w, to="person", text="Drop it?", about="#702", kind="ask")["entry"]["id"]
        call_sync("close", id=w)
        assert cli.main(["msg", "--reply-to", q2, "drop it"]) == 0
        out = capsys.readouterr().out
        assert out.startswith("written on the board · left in asker's mailbox for its next run\ncommitted ")
    finally:
        (home / "hosts.yml").unlink()


# -- a build stage's look (§4.10 *A build stage's look is read by a job*, TD-2562) --------------------------------

SHOT = ["docs/mockups/reviews/row.png"]


def build_look(mid="m-9", kind="ask", **kw):
    return orphan(mid, kind, shots=SHOT, orphaned={"build": True}, **kw)


@pytest.mark.unit
def test_a_build_looks_row_names_no_holder_and_its_go_with_it_confirms_by_its_default():
    """§4.5a *Inbox row: orphaned question*: a build stage's look's standing names no holder; its steer's clock
    reads *then its default stands*; **Go with it**'s confirm is by its default's label; every orphaned row's
    standing hover reads *where your answer goes (design §4.10)*, and another row's confirm is as before."""
    fleet = [rec("ao-a", "review-td-149", "working", claim("TD-149"))]
    ask = build_look()
    st = mail.orphan_standing(ask, fleet, NOW)
    assert st["holders"] == [] and st["build"] is True
    assert st["text"] == (
        "its session has ended: Works closes it, and any other answer goes on agentorc's board, where a session "
        "picks it up"
    )
    works = build_look("m-10", "steer", default="Works", bound=iso(NOW + timedelta(minutes=21)))
    other = build_look("m-11", "steer", default="Not right: too dark.", bound=None)
    plain = orphan("m-12", "steer", default="drop it", bound=None)
    for e in (ask, works, other, plain):
        e["standing"] = mail.orphan_standing(e, fleet, NOW)
    works["left"] = "21m"
    html = rows("steering", [works])
    assert "21m left, then its default stands" in html and 'data-then="then its default stands"' in html
    assert 'data-confirm="Go with it? Works closes it: nothing is written and nobody is told."' in html
    # TD-2992: a default whose label carries the `(default)` mark is Works too
    marked = build_look("m-14", "steer", default="Works (default) — it reads right", bound=None)
    marked["standing"] = mail.orphan_standing(marked, fleet, NOW)
    assert 'data-confirm="Go with it? Works closes it: nothing is written and nobody is told."' in rows(
        "needs", [marked]
    )
    html = rows("needs", [other, plain, ask])
    assert 'data-confirm="Go with it? Its default is written on the board, where a session picks it up."' in html
    assert (
        'data-confirm="Go with it? Its default is written on the board as your answer, and sent to whoever holds '
        'TD-149."' in html
    )
    assert html.count('title="where your answer goes (design §4.10)"') == 3


@pytest.mark.unit
def test_an_orphaned_look_ask_draws_send_to_reviewer_with_a_switched_teams_tech_lead():
    """TD-2562: an orphaned look that is an `ask` draws **Send to reviewer**, its seat read for the team its stamp
    names; a switched team names no techlead in `org.yml`, so the seat is its built-in tech lead from the records the
    page holds (`techlead-<team>`), never a superseded one; a team with neither draws none."""
    from types import SimpleNamespace

    from shiftlead.ui.inbox import look_review, look_seat

    org = SimpleNamespace(teams={"ao-grind": SimpleNamespace(techlead=None, host="")})
    fleet = [  # another team's seat first, so a seat read without the team match is the wrong one (TD-2994)
        {"id": "ao-other", "name": "techlead-other", "builtin": "techlead", "team": "other"},
        {"id": "ao-old", "name": "techlead-ao-grind", "builtin": "techlead", "team": "ao-grind", "superseded_by": "x"},
        {"id": "ao-tl", "name": "techlead-ao-grind", "builtin": "techlead", "team": "ao-grind"},
    ]
    assert look_seat(org, "ao-grind", fleet, "kmaster") == ("ao-tl", "techlead-ao-grind")
    assert look_seat(org, "other", fleet, "kmaster") == ("ao-other", "techlead-other")
    assert look_seat(org, "nobody", fleet, "kmaster") == ("", "")
    assert look_seat(org, "", fleet, "kmaster") == ("", "")
    e = build_look()
    e["standing"] = mail.orphan_standing(e, [], NOW)
    look_review(e, *look_seat(org, e["orphaned"]["team"], fleet, "kmaster"), {})
    assert e["review_seat"] == "ao-tl"
    e["team"] = "ao-grind"
    html = rows("needs", [e])
    assert 'data-act="hand_look"' in html and "Send to reviewer" in html and 'data-name="techlead-ao-grind"' in html
    steer = build_look("m-13", "steer", default="Works")
    look_review(steer, "ao-tl", "techlead-ao-grind", {})
    assert "review_seat" not in steer  # a steer is not handed (as on any look)


SWITCHED_FLEET = [  # a switched team's built-in tech lead, after another team's (TD-2994)
    {"id": "ao-other", "name": "techlead-other", "builtin": "techlead", "team": "other"},
    {"id": "ao-tl", "name": "techlead-ao-grind", "builtin": "techlead", "team": "ao-grind"},
]


def switched_org():
    from types import SimpleNamespace

    return SimpleNamespace(teams={"ao-grind": SimpleNamespace(techlead=None, host="")})


@pytest.mark.unit
def test_send_to_reviewer_on_a_switched_team_hands_the_look_to_its_built_in_tech_lead(tmp_path, monkeypatch):
    """TD-2994 (§4.5a *Inbox row: a look*, TD-2562): the press for a team that names no techlead in `org.yml` reads
    the records, and `inbox_hand` receives that team's built-in tech lead — never "" and never another team's."""
    from fastapi.testclient import TestClient

    from shiftlead.ui import app as uiapp

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    (home / "hosts.yml").write_text("local:\n  name: kmaster\n  local: true\n")
    monkeypatch.setattr(uiapp, "org_here", lambda: (switched_org(), []))
    calls: list[tuple[str, dict]] = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call(self, method, **params):
            calls.append((method, params))
            if method == "list":
                return [dict(o) for o in SWITCHED_FLEET]
            return {"id": "person", "msg": params.get("msg"), "handed": "m-9", "to": params.get("seat")}

    monkeypatch.setattr(uiapp, "LocalClient", FakeClient)
    with TestClient(uiapp.create_app()) as c:
        got = c.post("/api/person/hand_look", json={"msg": "m-9", "team": "ao-grind"})
        assert got.status_code == 200
        assert [p for m, p in calls if m == "inbox_hand"] == [{"msg": "m-9", "seat": "ao-tl"}]


@pytest.mark.unit
def test_the_page_reads_an_orphaned_looks_seat_from_its_stamps_team(monkeypatch):
    """TD-2994 (TD-2562): an orphaned look carrying no `team` of its own is read for the team its stamp names, so the
    page draws **Send to reviewer** with that team's tech lead and the press names the team."""
    import asyncio

    from shiftlead.ui import app as uiapp

    monkeypatch.setattr(uiapp, "org_here", lambda: (switched_org(), []))
    monkeypatch.setattr(uiapp, "look_shots", lambda *a, **k: [{"name": "row.png", "url": "/repo/x/shot/row.png"}])
    e = build_look()
    assert not e.get("team") and e["orphaned"]["team"] == "ao-grind"

    async def call(method, **params):
        return {"entries": [e], "trail": [], "handed": []} if method == "inbox" else []

    got = asyncio.run(uiapp.Readings(call).person_inbox([dict(o) for o in SWITCHED_FLEET]))
    (row,) = got["entries"]
    assert (row["review_seat"], row["review_name"], row["team"]) == ("ao-tl", "techlead-ao-grind", "ao-grind")


@pytest.mark.unit
def test_an_orphaned_look_on_a_card_has_send_to_reviewer_behind_its_dots():
    """TD-2562 (§4.5a *Inbox row: orphaned question*, **Send to reviewer** *as on any look*): on the Queue and a card's
    page the orphaned look `ask` is drawn whole, its answer bar's ⋯ holding Delete and Send to reviewer, as the
    ordinary `ask`'s does; one with no seat holds Delete alone."""
    import re

    from test_queue_item_shape import card

    def dots(html):
        return re.findall(r'class="qdotsbtn"[^>]*aria-label="the team\'s controls: ([^"]*)"', html)

    e = build_look(answers=["Works", "Not right: <what>"])
    e["standing"] = mail.orphan_standing(e, [], NOW)
    bare = card(e, "decide")
    assert dots(bare) == ["Delete"] and 'data-act="hand_look"' not in bare
    html = card({**e, "review_seat": "ao-tl", "review_name": "techlead-ao-grind", "team": "ao-grind"}, "decide")
    assert dots(html) == ["Delete, Send to reviewer"]
    menu = html.split('class="qdotsbtn"', 1)[1]
    assert 'role="menuitem" type="button" data-act="hand_look"' in menu and 'data-name="techlead-ao-grind"' in menu


@pytest.mark.unit
def test_a_live_checks_orphaned_look_keeps_the_open_lines_standing():
    """TD-2562 (§4.10 *A live check's look keeps the road above*): a build stage's look whose entry the person inbox's
    read marks `live_check` names its holders and the board as any orphaned row does, and its steer's clock and
    **Go with it**'s confirm are the open line's, never *Works closes it* or *then its default stands*."""
    fleet = [rec("ao-a", "grinder-ao-2", "working", claim("TD-149"))]
    e = build_look("m-20", "steer", default="Works", bound=iso(NOW + timedelta(minutes=21)))
    e["orphaned"] = {**e["orphaned"], "live_check": True}
    st = mail.orphan_standing(e, fleet, NOW)
    assert "build" not in st and st["holders"] == [{"id": "ao-a", "name": "grinder-ao-2"}]
    assert st["text"] == (
        "its session was closed — grinder-ao-2 holds TD-149: your answer reaches it, and agentorc's board"
    )
    e["standing"], e["left"] = st, "21m"
    html = rows("steering", [e])
    assert "21m left, then its default stands" in html and "waits on you" not in html
    assert "Works closes it" not in html
    assert 'data-confirm="Go with it? Its default is written on the board as your answer, and sent to whoever' in html


@pytest.mark.unit
@pytest.mark.parametrize("off", [False, True])
def test_a_switched_homes_orphaned_steer_names_no_team_action(monkeypatch, off):
    """TD-3173 (§4.5a *Inbox row: orphaned question*; §4.9e): the page's person read of an orphaned `steer` whose
    asker's team is wound down under `on_work: start` names the team start on a home of the first shape, and on a
    switched home, where §6 rule 8 writes no work after the cut-over, reads *then its default stands* alone."""
    import asyncio

    from sessionorc import teamstore
    from shiftlead.ui import app as uiapp
    from shiftlead.ui import uiconf

    monkeypatch.setattr(teamstore, "first_shape_off", lambda: off)
    monkeypatch.setattr(uiconf, "team_on_work", lambda team: "start")
    monkeypatch.setattr(uiapp, "org_here", lambda: (switched_org(), []))
    e = orphan("m-1", "steer", default="drop it", bound=iso(datetime.now(UTC) + timedelta(minutes=21)))
    done = {"at": iso(datetime.now(UTC) - timedelta(hours=1))}
    fleet = [{**rec("ao-x", "grinder-ao-2", "closed"), "team": "ao-grind", "unattended": True, "out_of_work": done}]

    async def call(method, **params):
        return {"entries": [e], "trail": [], "handed": []} if method == "inbox" else []

    (row,) = asyncio.run(uiapp.Readings(call).person_inbox(fleet, choices=[]))["entries"]
    stands = "then its default stands"
    assert row["then"] == (stands if off else f"{stands} and ao-grind is started")
