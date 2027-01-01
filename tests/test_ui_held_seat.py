"""TD-1575, design §4.5a (TD-1564): a held seat says so — the card's **held** line on a seat whose view carries
`stop_held`, counting the questions that wait for the team's Start."""

from __future__ import annotations

import pytest

from shiftlead.ui import app as uiapp
from shiftlead.ui.cards import stop_held_line, view

pytestmark = pytest.mark.unit

SEATS = {"ao-g-fc": "on a question"}


def _seat(**kw):
    base = {"id": "ao-g-fc", "name": "fact-check-ao-1", "kind": "interactive", "adapter": "shell", "dir": "/tmp/x",
            "state": "closed", "team": "g", "unattended": True, "supervised": True, "pane": False, "tail": [],
            "since": "2026-11-11T10:00:00Z", "created": "2026-11-11T09:00:00Z", "confidence": "tick",
            "seat": {"trigger": "asks"}}  # fmt: skip
    return {**base, **kw}


def _held(by="person"):
    return {"at": "2026-11-11T10:00:00Z", "by": by, "team": "g"}


# ── the seat's card ─────────────────────────────────────────────────────────────────────────────────────────


def test_the_held_line_counts_the_questions_and_says_who_stopped_it():
    assert stop_held_line(_seat(stop_held=_held(), asks_waiting=2)) == (
        "held: team stopped (by you) — 2 questions wait for Start"
    )
    assert stop_held_line(_seat(stop_held=_held("until"), asks_waiting=1)) == (
        "held: team stopped (at its stop time) — 1 question waits for Start"
    )
    assert stop_held_line(_seat(stop_held=_held(), asks_waiting=0)) == ("held: team stopped — waits for Start")
    assert stop_held_line(_seat(asks_waiting=3)) == "", "no `stop_held`, no line"
    # a count that is not a number reads as none waiting (TD-1617)
    assert stop_held_line(_seat(stop_held=_held(), asks_waiting="x")) == ("held: team stopped — waits for Start")


def test_both_cards_draw_the_held_line_and_none_without_the_mark(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    card = uiapp.templates.get_template("card.html")
    line = "held: team stopped (by you) — 2 questions wait for Start"
    v = view(_seat(stop_held=_held(), asks_waiting=2), [], seats=SEATS)
    assert v["stop_held_line"] == line
    html = card.render(s=v)
    drawn = html[html.index('class="meta routed stop-held"') :]
    drawn = drawn[: drawn.index("</div>")]
    assert line in drawn and "<button" not in drawn and "<a " not in drawn
    assert line in card.render(s={**v, "compact": True}), "the compact card draws it too"
    plain = view(_seat(asks_waiting=2), [], seats=SEATS)
    assert plain["stop_held_line"] == "" and "stop-held" not in card.render(s=plain)
