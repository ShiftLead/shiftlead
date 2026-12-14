"""TD-3197, design §4.5 *Responsiveness* rule 4 and *Page loads* (*Only what is shown*): on a seeded home — 300 open
entries, 100 board items, 30 sessions and a doing log of 3,000 calls — the Sessions page and the Repo page each send
under 150 KB gzipped and 1 MB decoded. The Doing log was the most of both on the live home (4,809 rows on Sessions,
3,691 drawn twice on the Repo page, 2026-12-14): a team card sends its newest fifty and links the rest to the Repo
page, whose Doing sends its newest fifty and their doers' chips, every count whole, and the rest on *+n more* or a
pick, by the page's `part=1` read with `open=doing`."""

from __future__ import annotations

import gzip
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from shiftlead.ui.org import DOING_SHOWN, doing_shown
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


def _app(tmp_path, monkeypatch):
    """The UI's app on the seeded home, its host agent a fake that answers from `_home`."""
    root = str(tmp_path / "samscrape")
    repos, fleet, doing = _home(root)

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "inbox":
                return {"entries": []}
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


@pytest.mark.parametrize("path", ["/", "/repo/samscrape"])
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
