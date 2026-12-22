"""The one reader of a comment's `cadence-review:` line in the home (TD-3423).

The merge gate (agent-cadence's `check_cadence.py`, its `REVIEW_RE`; cadence.md §4.9, agent-cadence TD-087) reads a
review from any line of a comment's body, the last if several, and only the verdicts SHIP, FIXED and BLOCK, case
ignored. The director's ready fields (`director_merge.evidence`, design §4.4 *The director's ready fields*) and the
sync pass's bump reader (`sync.compare_review`, design §6 *Sync*) read it here, by the same grammar, so neither can
call a PR reviewed while the gate does not. `tests/test_review_line.py` runs this and the pinned tree's `REVIEW_RE`
over the same bodies, so a change to the cadence's grammar shows here at the next pin bump."""

from __future__ import annotations

import re

LINE = re.compile(r"^\s*cadence-review:\s*(?P<verdict>SHIP|FIXED|BLOCK)\b(?P<rest>.*)$", re.IGNORECASE)


def read(body: object) -> tuple[str, str] | None:
    """`(verdict, rest)` of the last `cadence-review:` line in `body` the gate reads: the verdict upper-cased, the
    rest as written after it (the gate strips ` ·-` from it); None when no line is one."""
    for line in reversed(str(body or "").splitlines()):
        if m := LINE.match(line):
            return m["verdict"].upper(), m["rest"]
    return None
