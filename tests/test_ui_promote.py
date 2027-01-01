"""TD-132 slice 3, design §4.5a *Inbox row: promote* (§6 *Promote*): the row drawn from the home's
`promotes` reading alone — counted under `auto: false` while main is ahead and on a failure, FYI while
a run is in flight, and under `auto: true` FYI while main is ahead (TD-581) — its Snooze by time in the attention
store, and Promote through `/api/person/<action>`. There is no Dismiss (TD-1554): a failure blocks only its own
commit, and a copy installed by hand at main's head is an FYI row offering Promote to tag it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import queue_needs, tab_numbers
from fastapi.testclient import TestClient

from shiftlead.ui import app as uiapp
from shiftlead.ui.app import inbox_sections, promote_rows

pytestmark = pytest.mark.unit

LIVE, MAIN = "4" * 40, "9" * 40


def reading(**kw):
    return {
        "live": LIVE,
        "main": MAIN,
        "ahead": 3,
        "checks": "green",
        "auto": False,
        "moved": "2026-09-27T10:00:00+00:00",
        **kw,
    }


def test_by_hand_main_ahead_is_a_counted_row_and_live_at_main_is_none():
    (r,) = promote_rows({"shiftlead": reading()})
    assert r["row"] == "promote" and r["sid"] == "promote:shiftlead" and not r["fyi"]
    assert r["text"] == "shiftlead · live 4444444 · main 9999999, 3 commits ahead · checks green"
    assert r["at"] == "2026-09-27T10:00:00+00:00"  # aged from when main moved
    assert promote_rows({"shiftlead": reading(live=MAIN, ahead=0)}) == []
    s = inbox_sections([], states=promote_rows({"shiftlead": reading()}))
    assert s["count"] == 1 and s["needs"][0]["row"] == "promote"


def test_in_flight_is_fyi_and_uncounted():
    flight = {"sha": MAIN, "at": "2026-09-27T10:05:00+00:00", "by": "person", "log": "/l"}
    (r,) = promote_rows({"shiftlead": reading(inflight=flight)})
    assert r["fyi"] and r["at"] == flight["at"]
    s = inbox_sections([], states=[r])
    assert s["count"] == 0 and [e["row"] for e in s["fyi"]] == ["promote"]


def test_under_auto_a_failure_is_needs_you_in_place_of_the_fyi_row():
    (r,) = promote_rows({"shiftlead": reading(auto=True)})
    assert r["fyi"] and r["auto_row"]  # TD-581: the FYI row, below
    flight = {"sha": MAIN, "at": "2026-09-27T10:05:00+00:00", "by": "auto", "log": "/l"}
    assert promote_rows({"shiftlead": reading(auto=True, inflight=flight)}) == []  # the note says when it is live
    failed = {
        "sha": MAIN,
        "at": "2026-09-27T10:30:00+00:00",
        "why": "it broke",
        "log": "/l",
        "exit": 3,
        "tail": ["boom"],
    }
    for auto in (True, False):
        (r,) = promote_rows({"shiftlead": reading(auto=auto, failed=failed)})
        assert not r["fyi"] and not r["auto_row"] and r["failed"]["why"] == "it broke"
        assert inbox_sections([], states=[r])["count"] == 1
        # under `auto`, while main's head is the failed commit, the retry clause (TD-1554)
        assert r["text"].endswith(" · auto retries when main moves past 9999999") is auto


def test_a_failure_main_moved_past_is_fyi_with_the_policys_clock_and_a_hold_wins():
    """§4.5a *Inbox row: promote* (TD-1554): a failure blocks only its commit. Once main's head is another
    commit the row is drawn under FYI, uncounted, with the policy's clock under `auto`; with `auto` off it
    is the plain failure, counted, no retry clause; beside a hold the held row wins, counted, no clock."""
    from shiftlead.ui.app import templates

    failed = {"sha": "8" * 40, "at": "2026-09-27T10:30:00+00:00", "why": "it broke", "log": "/l", "exit": 3}
    failed |= {"blocks": "8" * 40, "tail": ["boom"]}
    (r,) = promote_rows({"shiftlead": reading(auto=True, failed=failed, acts={"settles_in": 360})})
    assert r["fyi"] and r["retry"] and inbox_sections([], states=[r])["count"] == 0
    assert r["text"] == (
        "shiftlead · live 4444444 · main 9999999, 3 commits ahead · checks green · auto on · settles in 6 min"
    )
    html = templates.get_template("inbox_rows.html").render(rows=[r], section="fyi")
    assert "failed: promoting 8888888 — it broke (exit 3)." in html and "Nothing is promoted" not in html
    (r,) = promote_rows({"shiftlead": reading(failed=failed)})
    assert not r["fyi"] and "auto" not in r["text"] and inbox_sections([], states=[r])["count"] == 1
    html = templates.get_template("inbox_rows.html").render(rows=[r], section="needs")
    assert "Nothing is promoted for shiftlead until a press starts a run or a run concludes." in html
    held = {"sha": LIVE, "from": "7" * 40, "main": MAIN, "at": "2026-09-27T09:00:00+00:00"}
    (r,) = promote_rows({"shiftlead": reading(auto=True, failed=failed, held=held, acts={"settles_in": 360})})
    assert not r["fyi"] and not r["retry"] and r["text"].endswith(" · auto on · held")
    assert "settles" not in r["text"] and "retries" not in r["text"] and inbox_sections([], states=[r])["count"] == 1
    html = templates.get_template("inbox_rows.html").render(rows=[r], section="needs")
    assert "failed: promoting 8888888 — it broke (exit 3)" in html and "boom" in html


def test_a_copy_installed_by_hand_is_an_fyi_row_offering_promote_to_tag_it():
    """§4.5a *Inbox row: promote* (§6 *A copy installed by hand*, TD-1554): live at main's head that no run
    finished at, nothing in flight and no failure or hold, is drawn under FYI, uncounted, whatever `auto`
    says, with Promote; a failure, a hold or a run in flight stands in its place."""
    from shiftlead.ui.app import templates

    for auto in (True, False):
        (r,) = promote_rows({"shiftlead": reading(auto=auto, live=MAIN, ahead=0, by_hand=True)})
        assert r["text"] == "shiftlead · live 9999999 = main · installed by hand — promote to tag it"
        assert r["fyi"] and r["by_hand"] and inbox_sections([], states=[r])["count"] == 0
        # the press goes through the checks: the row reads none of them
        (r,) = promote_rows(
            {
                "shiftlead": reading(
                    auto=auto, live=MAIN, ahead=0, by_hand=True, checks="unknown", checks_why="no gh",
                    unmet={"name": "checks", "text": "checks on main are unknown"},
                )
            }
        )  # fmt: skip
        assert r["checks_why"] is None and r["unmet"] is None
        html = templates.get_template("inbox_rows.html").render(rows=[r], section="fyi")
        assert 'data-act="promote" data-id="person" data-repo="shiftlead" data-tip=' in html
    # its Snooze ▾ sets it aside, as the retry row's does (review of #3265)
    until = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    for kw in (
        {"live": MAIN, "ahead": 0, "by_hand": True},
        {"auto": True, "failed": {"sha": "8" * 40, "blocks": "8" * 40}},
    ):
        s = inbox_sections(
            [],
            states=promote_rows({"shiftlead": reading(**kw)}),
            attention_snoozed={"promote:shiftlead|promote": until},
        )
        assert s["fyi"] == [] and [e["row"] for e in s["snoozed"]] == ["promote"]
    # a precheck failed on main's head keeps a failure past its commit under *Needs you*
    pre = {"sha": MAIN, "log": "/p", "tail": []}
    (r,) = promote_rows(
        {"shiftlead": reading(auto=True, failed={"sha": "8" * 40, "blocks": "8" * 40}, precheck_failed=pre)}
    )
    assert not r["fyi"] and not r["retry"]
    flight = {"sha": MAIN, "at": "2026-09-27T10:05:00+00:00", "by": "person", "log": "/l"}
    (r,) = promote_rows({"shiftlead": reading(live=MAIN, ahead=0, by_hand=True, inflight=flight)})
    assert "installed by hand" not in r["text"]


def test_a_held_row_is_counted_whatever_auto_says_and_reads_rolled_back():
    """§4.5a *After a rollback* (§6 *The hold*, TD-226 slice 3): drawn while the home's `held` stands,
    under auto too and with live behind main, under *Needs you*, reading *rolled back from*, never
    *behind*; its Promote is the one way the hold ends, and no Dismiss is drawn (TD-1554), each control
    titled by its help paragraph."""
    from shiftlead.ui.app import templates
    from shiftlead.ui.help import first_sentence

    now = datetime(2026, 9, 29, 12, 0, tzinfo=UTC)
    held = {"sha": LIVE, "from": "7" * 40, "main": MAIN, "at": "2026-09-29T09:00:00+00:00"}
    for auto in (True, False):
        (r,) = promote_rows({"shiftlead": reading(auto=auto, held=held)}, now)
        assert r["text"] == (
            "shiftlead · live 4444444, rolled back from 7777777 3h 0m ago · main 9999999, 3 commits ahead"
            f" · checks green · auto {'on' if auto else 'off'} · held"
        )
        assert not r["fyi"] and r["held"] == held and inbox_sections([], states=[r])["count"] == 1
    # held with live at main's head (main has not moved since): still drawn, the hold is the person's
    (r,) = promote_rows({"shiftlead": reading(auto=True, live=MAIN, ahead=0, held=held)}, now)
    assert "rolled back from 7777777" in r["text"]
    html = templates.get_template("inbox_rows.html").render(rows=[r], section="needs")
    assert 'data-act="clear_promote"' not in html and 'data-act="promote"' in html and "Dismiss" not in html
    for key in ("promote", "promote-snooze"):
        assert f'data-tip="{key}"' in html and first_sentence(key), key


def test_the_smoke_reads_checking_live_and_a_smoke_hold_reads_rolled_back_by_the_smoke():
    """§4.5a *Inbox row: promote* (§6 *The smoke*, TD-811 slice 2): a run whose `check` read its commit
    (`phase: smoke`) is FYI, *checking `<sha7>` live · started <t>*, its Promote disabled; a hold a failed
    smoke wrote reads *rolled back by the smoke from `<sha7>` <t> ago — <why>*, counted."""
    from shiftlead.ui.app import templates

    now = datetime(2026, 9, 29, 12, 0, tzinfo=UTC)
    flight = {"sha": MAIN, "at": "2026-09-29T11:50:00+00:00", "by": "person", "log": "/l"}
    flight |= {"phase": "smoke", "smoke_at": "2026-09-29T11:55:00+00:00"}
    (r,) = promote_rows({"shiftlead": reading(inflight=flight)}, now)
    assert r["fyi"] and inbox_sections([], states=[r])["count"] == 0
    html = templates.get_template("inbox_rows.html").render(rows=[r], section="fyi")
    assert 'checking 9999999 live · started <span class="localtime" data-at="2026-09-29T11:55:00+00:00">' in html
    assert "promoting 9999999" not in html and 'disabled title="a promote is in flight"' in html
    assert '<span class="offwhy">a promote is in flight</span>' in html  # a touch screen shows no title (§4.5 *Widths*)
    why = "smoke failed on 9999999: the UI did not answer"
    held = {"sha": LIVE, "from": MAIN, "main": MAIN, "at": "2026-09-29T09:00:00+00:00", "by": "smoke", "why": why}
    (r,) = promote_rows({"shiftlead": reading(held=held)}, now)
    assert r["text"] == (
        f"shiftlead · live 4444444, rolled back by the smoke from 9999999 3h 0m ago — {why}"
        " · main 9999999, 3 commits ahead · checks green · auto off · held"
    )
    assert not r["fyi"] and inbox_sections([], states=[r])["count"] == 1


def test_a_snoozed_row_is_in_no_count_and_merges_do_not_wake_it():
    until = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    snoozed = {"promote:shiftlead|promote": until}
    for n in (3, 5):  # a later merge moves main and the count; the row stays aside
        s = inbox_sections([], states=promote_rows({"shiftlead": reading(ahead=n)}), attention_snoozed=snoozed)
        assert s["count"] == 0 and [e["row"] for e in s["snoozed"]] == ["promote"]


def test_under_auto_main_ahead_is_an_fyi_row_saying_when_the_home_will_act():
    """§4.5a *Inbox row: promote* under `auto: true` (TD-581): FYI, uncounted, while main is ahead and
    nothing is in flight — the reading with *· auto on ·* and the `acts` word — its press **Promote
    now**, Snooze ▾ and no Dismiss; the row is the build chip's anchor, `id="promote-<repo>"`."""
    from shiftlead.ui.app import templates
    from shiftlead.ui.help import first_sentence

    base = "shiftlead · live 4444444 · main 9999999, 3 commits ahead · checks green · auto on"
    for acts, words in (
        ({"settles_in": 360}, " · settles in 6 min"),
        ({"settles_in": 61}, " · settles in 2 min"),
        ({"at": "next tick"}, " · promotes at the next tick"),
        ({"checks": "pending"}, " · checks pending — promotes when green"),
        ({"waiting": "live"}, " · waiting for a live reading"),
        (None, ""),
    ):
        (r,) = promote_rows({"shiftlead": reading(auto=True, acts=acts)})
        assert r["text"] == base + words, acts
        s = inbox_sections([], states=[r])
        assert s["count"] == 0 and [e["row"] for e in s["fyi"]] == ["promote"]
    # the checks are the row's own words under `auto`: no *not now: checks …* line beside them
    unmet = {"name": "checks", "text": "checks on main are pending"}
    (r,) = promote_rows({"shiftlead": reading(auto=True, checks="pending", acts={"checks": "pending"}, unmet=unmet)})
    assert r["unmet"] is None
    tree = {"name": "tree", "text": "the checkout has 1 uncommitted change"}
    (r,) = promote_rows({"shiftlead": reading(auto=True, unmet=tree)})
    assert r["unmet"] == tree
    html = templates.get_template("inbox_rows.html").render(rows=[r], section="fyi")
    assert 'id="promote-shiftlead"' in html and ">Promote now</button>" in html and ">Promote</button>" not in html
    assert 'data-tip="promote-now"' in html and first_sentence("promote-now")
    assert 'data-row="promote" data-when="1w"' in html and 'data-act="clear_promote"' not in html
    assert "not now: the checkout has 1 uncommitted change" in html
    # by hand the press still reads Promote
    (r,) = promote_rows({"shiftlead": reading()})
    html = templates.get_template("inbox_rows.html").render(rows=[r], section="needs")
    assert ">Promote</button>" in html and "Promote now" not in html and 'id="promote-shiftlead"' in html


def test_a_snoozed_auto_row_is_set_aside_as_any_row_is():
    until = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    rows = promote_rows({"shiftlead": reading(auto=True, acts={"settles_in": 360})})
    s = inbox_sections([], states=rows, attention_snoozed={"promote:shiftlead|promote": until})
    assert s["count"] == 0 and [e["row"] for e in s["snoozed"]] == ["promote"] and s["fyi"] == []
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    s = inbox_sections([], states=rows, attention_snoozed={"promote:shiftlead|promote": past})
    assert [e["row"] for e in s["fyi"]] == ["promote"] and s["snoozed"] == []


@pytest.fixture
def page(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    (home / "hosts.yml").write_text("local:\n  name: kmaster\n  local: true\n")
    calls: list[tuple[str, dict]] = []
    promotes = {"shiftlead": reading()}
    answers = {
        "list": [],
        "inbox": {"id": "person", "entries": [], "threads": {}, "sends": [], "unread": 0},
        "identity": {
            "host": "kmaster",
            "mode": "off",
            "detached_check": False,
            "tally": {},
            "alarms": [],
            "sessions": {},
        },
        "usage": {},
        "queue": {},  # the Queue page reads it: no cards here
        "intake": {},
        "host": {
            "host": "kmaster",
            "home": "kmaster",
            "mode": "home",
            "home_reachable": True,
            "links": {},
            "promotes": promotes,
        },
        "promote": {
            "repo": "shiftlead",
            "sha": MAIN,
            "started": "t",
            "log": "/l",
            "checks": "green",
            "checks_why": None,
        },
    }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call(self, method, **params):
            calls.append((method, params))
            return answers[method]

    monkeypatch.setattr(uiapp, "LocalClient", FakeClient)
    with TestClient(uiapp.create_app()) as c:
        yield c, calls, promotes


def test_the_inbox_draws_the_row_with_promote_and_snooze_and_counts_it(page):
    c, calls, promotes = page
    html = queue_needs(c)
    assert "shiftlead · live 4444444 · main 9999999, 3 commits ahead · checks green" in html
    assert 'data-act="promote" data-id="person" data-repo="shiftlead"' in html
    assert 'data-row="promote" data-when="1w"' in html and 'data-act="clear_promote"' not in html
    assert c.get("/api/person/inbox").json()["needs"] == 1
    promotes["shiftlead"] = reading(
        failed={"sha": MAIN, "at": "t", "why": "it broke", "log": "/l", "exit": 3, "tail": ["boom"]}
    )
    html = queue_needs(c)
    assert "failed: promoting 9999999 — it broke (exit 3)" in html and 'data-act="clear_promote"' not in html


def test_promote_goes_to_the_rpc_with_the_repo_and_dismiss_is_gone(page):
    c, calls, _ = page
    assert c.post("/api/person/promote", json={"repo": "shiftlead"}).json()["sha"] == MAIN
    assert [(m, p) for m, p in calls if m == "promote"] == [("promote", {"repo": "shiftlead"})]
    assert c.post("/api/person/clear_promote", json={"repo": "shiftlead"}).status_code != 200
    assert c.post("/api/person/promote", json={}).status_code == 400


def test_the_org_top_bar_counts_the_row_as_the_queue_does(page):
    """The review of #668: the Org's first render builds its own count, and it must agree with the
    Queue's (the two numbers cannot drift apart, review of PR #251)."""
    c, _calls, _ = page
    got = c.get("/")
    assert got.status_code == 200 and tab_numbers(got.text) == (0, 1)


def test_every_page_and_the_inbox_poll_draw_the_build_chip(page, monkeypatch):
    """Design §4.5a top bar **build** chip (TD-539): on every page, always drawn; the agent here
    reports no build, so it reads *build unknown* with `build.line` on hover. A live build carries
    `data-at` for the page to reprint in the browser's zone, and the Inbox poll brings it again."""
    c, _calls, _ = page
    for path in ("/", "/inbox"):
        html = c.get(path).text
        assert 'id="buildchip" title="host agent: build unknown' in html and ">build unknown</span>" in html, path
    assert c.get("/api/person/inbox").json()["build_chip"]["text"] == "build unknown"
    live = {"text": "live 10-10 15:41 · main +2", "title": "a\nb", "cls": "behind", "at": "2026-10-10T15:41:00+00:00",
            "rest": " · main +2"}  # fmt: skip
    monkeypatch.setattr(uiapp, "build_chip", lambda info: live)
    html = c.get("/inbox").text
    want = 'class="mono reading behind" id="buildchip" title="a\nb" data-at="2026-10-10T15:41:00+00:00"'
    want += ' data-rest=" · main +2"'
    assert want in html
    # a subject is the committer's text: escaped in the hover, never markup
    live = {**live, "title": 'abc "x" <b>&'}
    assert 'title="abc &#34;x&#34; &lt;b&gt;&amp;"' in c.get("/inbox").text
    # the agent did not answer at load: an empty, hidden span the Inbox poll can draw into
    monkeypatch.setattr(uiapp, "build_chip", lambda info: None)
    assert '<span class="mono reading hidden" id="buildchip"></span>' in c.get("/").text
    assert c.get("/api/person/inbox").json()["build_chip"] is None


def test_a_standing_wait_is_counted_under_needs_you_with_promote_now():
    """§4.5a *Inbox row: promote* (§6 *A wait that stands is told*, TD-2314): under `auto`, a reading carrying
    `stale` is counted under *Needs you*, reading *· auto has not promoted for <age> — <why>*, its press
    **Promote now**, its Snooze the generic one; it wins over the FYI retry row of a failure at an older commit."""
    from shiftlead.ui.app import templates

    since = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
    stale = {"since": since, "why": "checks on main are pending"}
    unmet = {"name": "checks", "text": "checks on main are pending"}
    stale_r = reading(
        auto=True, checks="pending", checks_why="no run", stale={**stale, "why": unmet["text"] + ": no run"}
    )
    (r,) = promote_rows({"shiftlead": stale_r})
    assert r["checks_why"] is None  # its `why` says it already
    (r,) = promote_rows({"shiftlead": reading(auto=True, checks="pending", stale=stale, unmet=unmet)})
    assert not r["fyi"] and r["stale"] == stale and r["unmet"] is None
    assert r["text"] == (
        "shiftlead · live 4444444 · main 9999999, 3 commits ahead · checks pending"
        " · auto has not promoted for 3h — checks on main are pending"
    )
    s = inbox_sections([], states=[r])
    assert s["count"] == 1 and [e["row"] for e in s["needs"]] == ["promote"]
    html = templates.get_template("inbox_rows.html").render(rows=[r], section="needs")
    assert ">Promote now</button>" in html and 'data-row="promote" data-when="1w"' in html
    # a snooze holds it aside as on any counted row
    until = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    s = inbox_sections([], states=[r], attention_snoozed={"promote:shiftlead|promote": until})
    assert s["count"] == 0 and [e["row"] for e in s["snoozed"]] == ["promote"]
    # past a failure at an older commit it wins over the FYI retry row and reads Promote now
    older = {"sha": "8" * 40, "blocks": "8" * 40, "at": "t", "why": "it broke", "log": "/l", "exit": 3, "tail": []}
    (r,) = promote_rows({"shiftlead": reading(auto=True, failed=older, stale=stale, acts={"settles_in": 60})})
    assert not r["fyi"] and not r["retry"] and r["auto_row"] and "settles" not in r["text"]
    html = templates.get_template("inbox_rows.html").render(rows=[r], section="needs")
    assert ">Promote now</button>" in html and ">Promote</button>" not in html
    # a hold, a failure at main's head and a run in flight win over it; with `auto` off nothing is added
    held = {"sha": LIVE, "from": "7" * 40, "main": MAIN, "at": "2026-09-27T09:00:00+00:00"}
    at_main = {**older, "sha": MAIN, "blocks": MAIN}
    for kw in ({"held": held}, {"failed": at_main}):
        (r,) = promote_rows({"shiftlead": reading(auto=True, stale=stale, **kw)})
        assert r["stale"] is None and "has not promoted" not in r["text"]
    flight = {"sha": MAIN, "at": "t", "by": "auto", "log": "/l"}
    assert promote_rows({"shiftlead": reading(auto=True, stale=stale, inflight=flight)}) == []
    (r,) = promote_rows({"shiftlead": reading(stale=stale)})
    assert r["stale"] is None and "has not promoted" not in r["text"]
