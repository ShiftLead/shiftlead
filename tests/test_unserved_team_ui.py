"""TD-2936, design §4.9d *A team whose repo is unserved is not started*: what the page, the card and `ao team show`
say of a switched team whose repo the home reads as unserved — the seat card's **held** line, its hover and its
composer sentence for a `by: unserved` mark (a tech lead's and a repo's seat's alike), the team page's head and
**+ New team**'s form, and `ao team show`'s line."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from shiftlead import cli, team_show
from shiftlead.ui import settings_page
from shiftlead.ui.cards import stop_held_line, stop_held_title, view

pytestmark = pytest.mark.unit

LACK = ["unserved: no gate (no scripts/check_cadence.py) — `ao repo add /r --adopt`"]
UNSERVED = {"ok": False, "lacks": [{"key": "gate", "words": LACK[0]}]}


def _seat(team: str = "g", **kw):
    base = {"id": "ao-g-tl", "name": "techlead-g", "kind": "interactive", "adapter": "shell", "dir": "/tmp/x",
            "state": "closed", "team": team, "unattended": True, "supervised": True, "pane": False, "tail": [],
            "since": "2026-11-11T10:00:00Z", "created": "2026-11-11T09:00:00Z", "confidence": "tick",
            "seat": {"trigger": "asks"}, "builtin": "techlead" if team else "prompts"}  # fmt: skip
    return {**base, **kw}


def _mark(team: str = "g"):
    return {"at": "2026-11-11T10:00:00Z", "by": "unserved", "team": team, "repo": "r", "lack": LACK}


@pytest.mark.parametrize("team", ["g", ""])
def test_a_seat_held_by_its_unserved_repo_says_so_on_its_card_never_that_its_team_stopped(team):
    s = _seat(team, stop_held=_mark(team), asks_waiting=2)
    assert stop_held_line(s, []) == "held: r is unserved — 2 questions wait until it is cured"
    assert stop_held_line({**s, "asks_waiting": 1}, []) == "held: r is unserved — 1 question waits until it is cured"
    assert stop_held_line({**s, "asks_waiting": 0}, []) == "held: r is unserved — waits until it is cured"
    line = stop_held_line(s, [])
    assert stop_held_title(s, line) == f"r is {LACK[0]} — `ao repo r` says the cure"
    d = view(s, [], seats={"ao-g-tl": "on a question"})
    assert d["stop_held_line"] == line and d["stop_held_title"] == stop_held_title(s, line)
    for kind in ("ask", "note"):
        said = d["read_when"][kind]
        assert said.startswith(f"waits in the seat's mailbox: r is {LACK[0]} — the seat is filled once it is cured")
        assert "stopped" not in said and "next tick" not in said


def test_a_stopped_team_s_seat_keeps_its_hover():
    s = _seat(stop_held={"at": "2026-11-11T10:00:00Z", "by": "person", "team": "g"}, asks_waiting=1)
    line = stop_held_line(s, [])
    assert (
        stop_held_title(s, line)
        == f"{line}: questions to it wait in its mailbox until the team's Start (design §6 rule 3)"
    )
    assert stop_held_title(_seat(), "") == ""


def test_the_team_show_read_carries_the_lack_and_the_page_draws_start_disabled():
    doc = {"cut_over": "2026-12-01", "teams": {"g": {"repo": "r", "host": "home", "flow": "build", "logins": []}}}
    got = team_show.view("g", doc, {}, {"word": "stopped"}, "home", None, (), unserved=LACK)
    assert got["unserved"] == LACK
    assert team_show.view("g", doc, {}, {"word": "stopped"}, "home", None, ())["unserved"] == []
    sw = settings_page.switched_team(got, None)
    assert sw["unserved"] == LACK[0]


def test_ao_team_show_prints_the_lack_beside_cannot_run(capsys):
    cli._team_show_prose({"team": "g", "repo": "r", "head": {"word": "stopped", "sessions": 0}, "unserved": LACK})
    assert LACK[0] in capsys.readouterr().out.splitlines()


def test_the_new_team_form_carries_each_unserved_repo_s_lack():
    readings = {"/x/r": {"name": "r", "seams": {"serve": UNSERVED}}, "/x/s": {"seams": {"serve": {"ok": True}}}}
    org = SimpleNamespace(checkouts={})
    form = settings_page.new_team_form(org, {}, ["r", "s", "t"], ["build"], "home", readings)
    assert form["unserved"] == {"r": LACK}, "a served repo and one not read carry nothing"
