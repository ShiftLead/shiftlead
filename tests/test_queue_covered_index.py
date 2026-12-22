"""TD-3347, design §4.4 *The rows a page draws* (*What is built*): `covered` reads each `Context:` ref's
`decision (paul)` members from an index of the `entries` mapping, made once for it, rather than every open entry for
each line's each ref; it answers what the scan answered, in the same order."""

from __future__ import annotations

import random

import pytest
from test_queue_covers_once import ENTRIES, entry, line

from sessionorc import ledger as ledger_mod
from shiftlead.ui import queue as q_mod
from shiftlead.ui.queue import PERSON, _td_num, covered, held_members, parent_qid

pytestmark = pytest.mark.unit


def scanned(e, entries) -> list[str]:
    """`covered` as it was before TD-3347: every entry read for each `Context:` ref."""
    out = covered(e, None)
    ctx = covered({**e, "parts": []}, None)
    for ref in ctx:
        kids = [
            q
            for q, x in entries.items()
            if (x.get("part_of") or x.get("part_of_raw"))
            and parent_qid({**x, "repo": x.get("repo") or q.partition("#")[0]}) == ref
            and ledger_mod.decided_by(dict(x), PERSON)
        ]
        out.extend(q for q in sorted(kids, key=_td_num) if q not in out)
    return out


CASES = [
    line(),
    line(parts=()),
    line("x. Context: TD-050, TD-051.", parts=("TD-051",)),
    line("x. Context: s#TD-001.", parts=()),
    line("x. Context: TD-099.", parts=()),
    line("x. Context: TD-099, TD-050.", parts=("TD-053",)),
    line("x. Context: none.", parts=()),
]


def test_covered_answers_what_the_scan_answered_over_the_existing_cases():
    for c in CASES:
        assert covered(c, ENTRIES) == scanned(c, ENTRIES), c["text"]
    assert covered(line(), {}) == covered(line(), None)


def test_covered_answers_what_the_scan_answered_over_many_ledgers():
    rnd = random.Random(3347)
    for _ in range(50):
        ents = dict(
            entry(n, rnd.choice(["", "TD-010", "TD-011", "TD-012", "s#TD-010"]), held=rnd.random() < 0.6)
            for n in rnd.sample(range(1, 60), 30)
        )
        for c in CASES + [line("x. Context: TD-010, TD-012, TD-011.", parts=()), line("x. Context: s#TD-010.")]:
            assert covered(c, ents) == scanned(c, ents)


def test_a_mapping_is_indexed_once_whatever_the_lines_and_a_new_or_grown_one_again(monkeypatch):
    calls: list[str] = []
    real = q_mod.parent_qid
    monkeypatch.setattr(q_mod, "parent_qid", lambda m: calls.append(m.get("repo")) or real(m))
    monkeypatch.setattr(q_mod, "_HELD_MEMBERS", None)
    ents = dict(entry(n, "TD-050") for n in range(100, 140))
    lines = [line(f"x. Context: TD-050, TD-{n:03d}.", parts=()) for n in range(100, 120)]
    got = [covered(c, ents) for c in lines]
    assert len(calls) == len(ents), "each entry read once, not the lines times the entries"
    assert all(g[0] == "r#TD-050" and len(g) == 2 + 39 for g in got)
    ents.update([entry(140, "TD-050")])  # the same mapping grown: indexed again, the new member covered
    assert "r#TD-140" in covered(lines[0], ents) and len(calls) == 2 * len(ents) - 1
    other = dict(ents)
    covered(lines[0], other)
    assert len(calls) == 3 * len(ents) - 1
    assert held_members(other) is held_members(other)
