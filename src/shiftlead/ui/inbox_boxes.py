"""The Inbox's **boxes** (design §4.5 *Responsiveness*, *The Inbox's own time*; TD-4769): each part of the page a
re-read puts back — a section's rows, the board's horizon, the ledger's rows, the rail's *Teams* and *Repos* lines —
rendered by one function for the page and its poll, so what a load draws and what a re-read sends are the same markup.
Each carries a digest of that markup (`part_etag`, the Queue's validator, the clock's words emptied), which a re-read
sends back (`have=`) to be left out where the box did not move. *Answered for you* and FYI send their newest ten and
**+n more** (§4.5a)."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any, NamedTuple

from markupsafe import Markup

from .common import part_etag, templates
from .inbox import INBOX_SECTIONS, rail_picks

LONG = ("answered", "fyi")  # the two lists nobody waits on: every other section waits on somebody
NEWEST = 10


class Boxes(NamedTuple):
    html: dict[str, Markup]  # each box's markup, by the key the poll's `html` has
    have: dict[str, str]  # each box's digest, by the same key
    more: dict[str, int]  # how many rows of each long list are not sent


def asked_whole(value: str | None) -> frozenset[str]:
    """The long lists an `all=` names."""
    return frozenset(x for x in (value or "").split(",") if x in LONG)


def page_whole(query: Mapping[str, str]) -> frozenset[str]:
    """The long lists a page load sends whole: both where its address carries a pick or a find, which need every row."""
    picks = rail_picks(query)
    return frozenset(LONG) if any(picks.values()) else asked_whole(query.get("all"))


def held_digests(value: str) -> dict[str, str]:
    """A re-read's `have=`, `key:digest,…`: the boxes it holds as the server drew them."""
    return dict(pair.split(":", 1) for pair in value.split(",") if ":" in pair)


def newest(rows: Sequence[Mapping[str, Any]]) -> tuple[list[Mapping[str, Any]], int]:
    """A long list as sent, and how many rows are not: the newest `NEWEST` of its rows drawn here and every promote
    row whatever its age, since the build chip's *main +n* links to it, each in its place."""
    out: list[Mapping[str, Any]] = []
    taken = left = 0
    for e in rows:
        if e.get("home") == "queue":  # drawn on its Queue card, never here
            continue
        if e.get("row") == "promote":
            out.append(e)
        elif taken < NEWEST:
            out.append(e)
            taken += 1
        else:
            left += 1
    return out, left


def draw(
    sections: Mapping[str, Any],
    hz: Any,
    lf: Any,
    rail: Mapping[str, Any],
    origin: str = "",
    whole: Collection[str] = LONG,
    digests: bool = True,
) -> Boxes:
    """Every box of the page; `rail` is counted over every row, with no pick. `digests` is off for a reader that holds
    no box, which is spared their making."""
    rows = templates.get_template("inbox_rows.html")
    html: dict[str, str] = {}
    more = dict.fromkeys(LONG, 0)
    for k in INBOX_SECTIONS:
        sent = sections.get(k) or []
        if k in LONG and k not in whole:
            sent, more[k] = newest(sent)
        html[k] = rows.render(rows=sent, section=k, origin=origin)
    html["horizon"] = templates.get_template("board_horizon.html").render(hz=hz, origin=origin)
    html["ledger"] = templates.get_template("ledger_for_you.html").render(lf=lf, origin=origin)
    groups = templates.get_template("inbox_rail.html").module
    html["rail_teams"] = str(groups.teams_group(rail, rail_picks({})))  # type: ignore[attr-defined]  # a Jinja macro
    html["rail_repos"] = str(groups.repos_group(rail, rail_picks({})))  # type: ignore[attr-defined]  # a Jinja macro
    return Boxes(
        {k: Markup(v) for k, v in html.items()},
        # the hex alone, without `W/"…"`
        {k: part_etag(v.encode())[3:-1] for k, v in html.items()} if digests else {},
        more,
    )


# the page draws its boxes itself when a caller did not (a test rendering the template directly, as `rail_counts`)
templates.env.globals["inbox_boxes"] = draw
