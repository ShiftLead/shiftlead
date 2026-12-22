"""The home reads a comment's `cadence-review:` line as the merge gate does (TD-3423): one reader, `review_line`,
for the director's ready fields and the sync pass, checked against the pinned tree's `REVIEW_RE`."""

from __future__ import annotations

import importlib.util
import sys

from conftest import pinned_script

from sessionorc import director_merge, review_line

# A report that ends with its verdict, and a SHIP above a BLOCK in one comment: the two bodies the director and the
# gate read differently before TD-3423 (2026-12-17).
TRAILING = (
    "Read the diff at abc1234.\n\nTwo findings, both fixed.\ncadence-review: SHIP · sonnet · abc1234 · 2 findings"
)
SHIP_THEN_BLOCK = (
    "cadence-review: SHIP · sonnet · abc1234\n\nOn a second look:\ncadence-review: BLOCK · fable · abc1234"
)
BODIES = [
    TRAILING,
    SHIP_THEN_BLOCK,
    "cadence-review: FIXED · sonnet · def5678 · 1 finding",
    "  cadence-review:   ship · lower case",
    "cadence-review: SHIPPED · not a verdict word",
    "cadence-review: CLEAN · an odd word",
    "> cadence-review: SHIP · quoted, so no line of its own",
    "cadence-review:BLOCK·no spaces",
    "the review: cadence-review: SHIP mid-line",
    "no review here",
    "",
]


def test_the_two_bodies_are_read_as_the_gate_reads_them():
    assert director_merge.evidence([TRAILING]) == "SHIP"
    assert director_merge.evidence([SHIP_THEN_BLOCK]) == "BLOCK"
    assert director_merge.evidence([TRAILING, "a word", "cadence-review: CLEAN"]) == "SHIP", "an odd word is no review"
    assert director_merge.evidence([SHIP_THEN_BLOCK, TRAILING]) == "SHIP", "the newest comment that has one"
    assert review_line.read(TRAILING) == ("SHIP", " · sonnet · abc1234 · 2 findings")
    assert review_line.read(None) is None


def _gate():
    path = pinned_script("check_cadence.py")
    sys.path.insert(0, str(path.parent))  # its siblings, as it imports them itself
    try:
        spec = importlib.util.spec_from_file_location("ac_check_cadence_review", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(path.parent))
    return mod


def test_the_reader_agrees_with_the_pinned_gates_review_re():
    gate_re = _gate().REVIEW_RE
    for body in BODIES:
        # the gate's own loop (check_cadence.py's review row): any line, the last if several
        m = next((hit for line in reversed(body.splitlines()) if (hit := gate_re.match(line))), None)
        want = (m.group("verdict").upper(), m.group("rest")) if m else None
        assert review_line.read(body) == want, body
