"""TD-3197, design §4.5 *Responsiveness* rule 4 and *Page loads* (*Only what is shown*): on a seeded home — 300 open
entries, 100 board items, 30 sessions and a doing log of 3,000 calls — the Sessions page and the Repo page each send
under 150 KB gzipped and 1 MB decoded. The Doing log was the most of both on the live home (4,809 rows on Sessions,
3,691 drawn twice on the Repo page, 2026-12-14): a team card sends its newest fifty and links the rest to the Repo
page, whose Doing sends its newest fifty and their doers' chips, every count whole, and the rest on *+n more* or a
pick, by the page's `part=1` read with `open=doing`."""

from __future__ import annotations

import gzip
import json
import re
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest
from fastapi.testclient import TestClient

from sessionorc import queue as queue_mod
from shiftlead.ui.org import DOING_SHOWN, doing_shown
from shiftlead.ui.queue import UP_NEXT_SHOWN, bound_up_next, queue_view, up_next_stub
from shiftlead.ui.repo import doing_sent

pytestmark = pytest.mark.unit

NOW = datetime.now(UTC)
WIRE, DECODED = 150 * 1024, 1024 * 1024  # §4.5 *Page loads*' budget, and rule 4's decoded bound
TEAMS = ("grind", "design", "audit")


def _iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def _home(root: str) -> tuple[dict, list, dict]:
    """The seeded home: one repo of 300 open entries and 100 board items, 30 sessions over three teams, and each
    team's doing log a thousand calls over two hundred doers (each stage's session its own doer, as on the live
    home)."""
    entries = [
        {
            "id": f"TD-{n}",
            "title": f"an open entry of the seeded ledger, number {n}, with a title as long as the live ones run",
            "for_page": ("pickable", "design", "for-you", "other")[n % 4],
            "priority": ("high", "medium", "low")[n % 3],
            "owner": "grinder",
            **({"blocked_by": [f"TD-{n - 1}"]} if n % 5 == 0 else {}),
        }
        for n in range(1000, 1300)
    ]
    items = [
        {
            "at": n,
            "text": f"act 2026-12-01 — **A seeded board item, number {n}.** Something a person must do. "
            f"Context: TD-{1000 + n}. Due: {(NOW.date() + timedelta(days=n % 3 - 1)).isoformat()}.",
            "context": f"TD-{1000 + n}",
            "kind": "act",
            "due": (NOW.date() + timedelta(days=n % 3 - 1)).isoformat(),
            "refs": [f"TD-{1000 + n}"],
            "key": f"board:{n:08x}",
            **({"overdue_days": 1, "due_tag": "overdue 1d"} if n % 3 == 0 else {"due_tag": "due today"}),
        }
        for n in range(100)
    ]
    reading = {
        "name": "samscrape",
        "root": root,
        "remote": "git@github.com:eye/samscrape.git",
        "ledger": {
            "path": "docs/technical_debt.md",
            "entries": entries,
            "by_priority": {"high": 100, "medium": 100, "low": 100},
            "by_kind": {"pickable": 75, "design": 75, "for-you": 75, "other": 75},
        },
        "boards": {
            "today": NOW.date().isoformat(),
            "boards": [{"root": root, "board": f"{root}/docs/user_attention.md", "items": items}],
        },
        "prs": {"open": [], "windows": {w: {"opened": 0, "closed": 0} for w in ("day", "week", "month")}},
        "at": _iso(NOW),
    }
    fleet = [
        {
            "id": f"{t}-{n}",
            "name": f"{t}-{n}",
            "state": "working",
            "kind": "agent",
            "team": t,
            "repo": root,
            "dir": root,
            "unattended": True,
            "doing": {"text": "a member's word for what it is on", "at": _iso(NOW)},
        }
        for t in TEAMS
        for n in range(10)
    ]
    doing = {
        t: [
            {
                "id": f"{t}-stage-{n % 200}",
                "text": f"TD-{1000 + n % 300}: a doing line as long as a live one, step {n}",
                "at": _iso(NOW - timedelta(minutes=1000 - n)),
            }
            for n in range(1000)
        ]
        for t in TEAMS
    }
    return {root: reading}, fleet, doing


def _app(tmp_path, monkeypatch, home=None):
    """The UI's app on the seeded home, its host agent a fake that answers from `_home` (or `home`, a browser test's
    own seed built on it)."""
    root = str(tmp_path / "samscrape")
    repos, fleet, doing = (home or _home)(root)
    # the Queue's reading of those 300 entries (TD-3246), and the person's mail about some of them: an ask and an
    # fyi about every tenth entry, so Up next's cards past the thirty carry Decide and Read items
    queue = queue_mod.reading(repos, [], NOW)
    mail = [
        {
            "id": f"m-{kind}{n:04d}",
            "from": f"grind-{n % 10}",
            "from_name": f"grind-{n % 10}",
            "to": "person",
            "kind": kind,
            "about": f"TD-{n}",
            "subject": f"a question about TD-{n}",
            "text": f"Should TD-{n} go the long way round? A question as long as the live ones run.",
            "at": _iso(NOW - timedelta(minutes=n % 60)),
            **({"answers": ["Yes — I go on", "No — I stop"]} if kind == "ask" else {}),
        }
        for n in range(1000, 1300, 10)
        for kind in ("ask", "note")
    ]

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "inbox":
                return {"entries": mail}
            if method == "queue":
                return queue
            return {"repos": repos, "doing_log": doing, "list": fleet, "usage": {}, "host": {"name": "kmaster"}}.get(
                method, {}
            )

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "LocalClient", Fake)
    return ui.create_app()


def _client(tmp_path, monkeypatch) -> TestClient:
    return TestClient(_app(tmp_path, monkeypatch))


def _sizes(html: str) -> tuple[int, int]:
    raw = html.encode()
    return len(gzip.compress(raw)), len(raw)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/repo/samscrape",
        # the Queue (TD-3246): with no pick, with a team chip (a repo no team names is its own chip) and with the
        # switch in its address, and `/queue#TD-n`'s archive read (`findHash`'s, answered stubbed)
        "/queue",
        "/queue?team=samscrape",
        "/queue?filter=needs-you",
        "/queue?part=1&win=month&find=TD-1100",
    ],
)
def test_each_page_on_the_seeded_home_is_within_both_sizes(tmp_path, monkeypatch, path):
    c = _client(tmp_path, monkeypatch)
    res = c.get(path)
    assert res.status_code == 200
    wire, decoded = _sizes(res.text)
    assert wire < WIRE and decoded < DECODED, f"{path}: {wire} B gzipped, {decoded} B decoded"


def test_a_team_card_sends_its_newest_fifty_and_links_the_rest_to_the_repo_page(tmp_path, monkeypatch):
    html = _client(tmp_path, monkeypatch).get("/").text
    for t in TEAMS:
        card = html[html.index(f'id="tsum-{t}"') :]
        card = card[: card.find('id="tsum-', 1) if 'id="tsum-' in card[1:] else None]
        feed = card[card.index('class="dfeed"') :]
        rows = re.findall(r'<div class="drow"><span class="dage', feed)
        assert len(rows) == DOING_SHOWN
        # newest first: the last call of the log is the first row
        assert "step 999<" in feed.split('<div class="drow">')[1] and "step 950<" in feed and "step 949<" not in feed
        assert f'href="/repo/samscrape#doing">+{1000 - DOING_SHOWN} more on the Repo page</a>' in feed


def test_the_repo_pages_doing_sends_its_newest_rows_and_the_rest_on_its_read(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)

    def doing(html: str) -> str:
        return html[html.index('<section class="rsec" id="doing">') :]

    page = doing(c.get("/repo/samscrape").text)
    # what the team cards send: each of the three teams' newest fifty, cut team by team
    assert len(re.findall(r'class="rrow drow"', page)) == 3 * DOING_SHOWN
    for t in TEAMS:
        assert len(re.findall(rf'class="rrow drow" data-who="[^"]*" data-team="{t}"', page)) == DOING_SHOWN
    assert f'data-unfold="doing" data-unsent>+{3000 - 3 * DOING_SHOWN} more</button>' in page
    # every count whole: a team's chip and *all* count the whole log; a doer's chip only where its rows are sent
    assert ">all (3000)<" in page and ">grind (1000)<" in page
    assert len(re.findall(r'data-who="[^"]+" aria-pressed', page)) < 3 * 200
    # …and the read the *+n more* or a pick makes sends it whole, every doer's chip with it
    whole = doing(c.get("/repo/samscrape?part=1&open=doing").text)
    assert len(re.findall(r'class="rrow drow"', whole)) == 3000 and 'data-unfold="doing"' not in whole
    assert len(re.findall(r'data-who="[^"]+" aria-pressed', whole)) == 3 * 200


def test_doing_sent_cuts_rows_and_chips_but_never_a_count():
    rows = [{"id": f"d{n % 7}", "name": f"d{n % 7}", "team": "t", "text": str(n)} for n in range(DOING_SHOWN + 5)]
    rows += [{"id": "quiet", "name": "quiet", "team": "t", "text": "old"}]
    chips = [{"who": "", "label": "all", "n": len(rows)}, {"who": "quiet", "label": "quiet", "n": 1}] + [
        {"who": f"d{n}", "label": f"d{n}", "n": 8} for n in range(7)
    ]
    sent, shown, more = doing_sent(rows, chips, ())
    assert sent == rows[:DOING_SHOWN] and more == len(rows) - DOING_SHOWN
    assert [c["who"] for c in shown] == ["", *(f"d{n}" for n in range(7))]  # *quiet* has no row sent
    assert doing_sent(rows, chips, ("doing",)) == (rows, chips, 0)
    assert doing_sent(rows[:3], chips, ()) == (rows[:3], chips, 0)  # a short log goes whole


def test_a_members_newest_five_are_sent_past_the_fifty_and_a_past_doers_are_not():
    """TD-705 stands: a seldom member, an auditor, keeps its newest five on the card past a busy member's fifty;
    a doer that is no member now (an ended stage's session) is past the fifty only on the Repo page's read."""
    busy = [{"id": "busy", "name": "busy", "text": f"busy {n}"} for n in range(DOING_SHOWN)]
    old = [{"id": who, "name": who, "text": f"{who} {n}"} for who in ("auditor", "ended") for n in range(7)]
    sent = doing_shown(busy + old, {"busy", "auditor"})
    assert sent == busy + old[:5]
    _, shown, more = doing_sent(
        busy + old, [{"who": w, "n": 1} for w in ("", "busy", "auditor", "ended")], (), {"auditor"}
    )
    assert more == 9 and [c["who"] for c in shown] == ["", "busy", "auditor"]


def test_the_repo_pages_doing_cuts_each_team_as_its_card_does():
    """Two servicing teams, one busy and one quiet: the quiet team's newest rows are sent though all of them are older
    than the busy team's fifty, as its own card sends them (§4.5a *Repo page: doing filters*: what the cards send)."""
    busy = [{"id": "b", "name": "b", "team": "busy", "text": f"busy {n}"} for n in range(2 * DOING_SHOWN)]
    quiet = [{"id": f"q{n}", "name": f"q{n}", "team": "quiet", "text": f"quiet {n}"} for n in range(DOING_SHOWN + 3)]
    sent, _, more = doing_sent(busy + quiet, [], ())
    assert sent == busy[:DOING_SHOWN] + quiet[:DOING_SHOWN] and more == DOING_SHOWN + 3


# ---- the Queue's Up next (§4.5 screen 12 *Up next*: *Only what is shown*, TD-3246) ----


def _past(html: str) -> list | None:
    got = re.search(r"data-past='([^']*)'", html)
    return json.loads(unescape(got.group(1))) if got else None


def _upnext(html: str) -> str:
    return html[html.index('id="qupnext"') :]


def test_the_queue_draws_up_nexts_first_thirty_and_a_stub_for_each_of_the_rest(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    html = c.get("/queue").text
    up = _upnext(html)
    order = json.loads(unescape(re.search(r"data-upnext='([^']*)'", up).group(1)))
    drawn = re.findall(r'class="qcard [^"]*" data-card="([^"]+)"', up)
    past = _past(up)
    assert len(order) == 224 and drawn == order[:UP_NEXT_SHOWN] and [s["id"] for s in past] == order[UP_NEXT_SHOWN:]
    # the heading's count whole, and the line at the foot
    assert 'Up next <span class="qshare" data-of="224">(224)</span>' in up
    assert f'id="qmore" title="read the rest of Up next">+{224 - UP_NEXT_SHOWN} more up next</button>' in up
    # every mail item a stub's card draws, a Read item's among them, and its Decide and Do keys
    msgs = {m for s in past for m in s["msgs"]}
    assert any(m.startswith("m-ask") for m in msgs) and any(m.startswith("m-note") for m in msgs)
    assert {k for s in past for k in s["keys"]} >= {m for m in msgs if m.startswith("m-ask")}
    assert all(set(s) == {"id", "ids", "done", "msgs", "repos", "status", "director", "keys"} for s in past)


def test_the_switch_bounds_by_what_it_passes_and_counts_whole(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    up = _upnext(c.get("/queue?filter=needs-you").text)
    past = _past(up)
    drawn = re.findall(r'class="qcard [^"]*" data-card="[^"]+" data-ids="[^"]*" data-up="1" data-status="([^"]*)"', up)
    # the first thirty that need the person, and every other card a stub: the ones it hides among them
    assert len(drawn) == UP_NEXT_SHOWN and set(drawn) == {"needs you"}
    assert len(drawn) + len(past) == 224 and any(s["status"] != "needs you" for s in past)
    more = sum(1 for s in past if s["status"] == "needs you")
    assert f">+{more} more up next</button>" in up
    assert f'data-of="224">({UP_NEXT_SHOWN + more} of 224)</span>' in up


def test_up_next_is_sent_whole_on_its_own_read_and_on_a_load_with_a_find(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    for path in ("/queue?part=1&open=up_next", "/queue?find=TD-1100"):
        up = _upnext(c.get(path).text)
        assert _past(up) is None and 'id="qmore"' not in up, path
        assert len(re.findall(r'class="qcard [^"]*" data-card=', up)) == 224, path
    # a `part=1` read with a find and no `open=up_next` (the archive read) is stubbed, its find judged before the cut
    part = c.get("/queue?part=1&win=month&find=TD-1299").text
    assert _past(part) is not None
    assert len(re.findall(r'class="qcard [^"]*" data-card=', _upnext(part))) == UP_NEXT_SHOWN


def _view(n: int, repos=("s",)) -> dict:
    cards = [
        {"id": f"{repos[i % len(repos)]}#TD-{i}", "ids": [f"{repos[i % len(repos)]}#TD-{i}"], "rows": [],
         "repos": [repos[i % len(repos)]], "status": "needs you" if i % 3 == 0 else "ready", "wants": {}, "find": ""}
        for i in range(n)
    ]  # fmt: skip
    return {"up_next": cards, "upnext": [c["id"] for c in cards]}


NO_PICKS = {"filter": "", "team": [], "find": ""}


def test_a_load_of_thirty_five_cards_is_whole_and_a_reread_of_thirty_one_stubs_one():
    v = bound_up_next(_view(35), NO_PICKS, {}, whole=False, load=True)
    assert v["past"] is None and len(v["up_next"]) == 35
    v = bound_up_next(_view(31), NO_PICKS, {}, whole=False, load=False)
    assert [s["id"] for s in v["past"]] == ["s#TD-30"] and len(v["up_next"]) == 30 and v["more"] == 1
    v = bound_up_next(_view(30), NO_PICKS, {}, whole=False, load=False)
    assert v["past"] is None  # nothing past the thirty: whole
    v = bound_up_next(_view(36), NO_PICKS, {}, whole=False, load=True)
    assert len(v["past"]) == 6 and v["upnext"] == [f"s#TD-{i}" for i in range(36)]  # the whole order kept


def test_a_team_chip_draws_the_first_thirty_it_passes_each_at_its_place():
    v = bound_up_next(_view(100, ("a", "b")), {**NO_PICKS, "team": ["b"]}, {}, whole=False, load=True)
    drawn = [c["id"] for c in v["up_next"]]
    assert drawn == [f"b#TD-{i}" for i in range(1, 61, 2)]  # b's first thirty, in the whole order
    assert {s["id"] for s in v["past"]} == {c for c in v["upnext"] if c not in drawn}
    assert v["more"] == 20  # b's cards past its thirtieth; a's stubs are hidden by the chip
    v = bound_up_next(_view(100, ("a", "b")), {**NO_PICKS, "team": ["b"], "find": "x"}, {}, whole=False, load=True)
    assert v["more"] == 20  # a find leaves every stub


def test_a_stub_names_every_archived_row_and_mail_item_its_card_draws():
    from test_ui_queue import card, row

    top = row("s", "TD-10", "open")
    parent = row("s", "TD-11", "an archived parent", archived=True, parent="s#TD-10", depth=1)
    part = row("s", "TD-12", "its open part", parent="s#TD-11", depth=2)
    leaf = row("s", "TD-13", "a finished part", archived=True, parent="s#TD-10", depth=1)
    reading = {"cards": [card(top, [parent, part, leaf])], "other_work": [], "completed": [], "at": NOW.isoformat()}
    (c,) = queue_view(reading, NOW)["up_next"]
    assert sorted(up_next_stub(c)["done"]) == ["s#TD-11", "s#TD-13"]  # in place under an open part, and folded

    def item(mid: str, page: bool = True) -> dict:
        tag = f'<div class="mailrow" tabindex="0"{' data-page="/inbox/' + mid + '"' if page else ""} data-msg="{mid}">'
        return {"id": mid, "html": tag + "…</div>"}

    shaped = {
        "id": "s#TD-10",
        "ids": ["s#TD-10"],
        "rows": [],
        "repos": ["s"],
        "status": "needs you",
        "wants": {
            "decide": [item("m-1")],
            "do": [item("board:ab&amp;c", page=False)],
            "with_you": [],
            "answered": [],
            "read": {"fyi": [item("m-3")], "answered": [item("m-2")]},
            "director": True,
        },
    }
    st = up_next_stub(shaped)
    assert st["msgs"] == ["m-1", "m-2", "m-3"]  # in the card's order: Decide, Do, then Read's lines
    assert st["keys"] == ["m-1", "board:ab&c"] and st["director"] is True and st["status"] == "needs you"
