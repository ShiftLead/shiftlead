"""The **Queue** page (design §4.5 screen 12, §4.5a *Queue page*; TD-748, built by TD-771).

One card per effort, ranked by the person: *where is TD-n*, and *is my org working what I think matters
first*. The cards are the home's `queue` reading (§4.4 *The Queue*, `sessionorc.queue`), drawn by the
partials the Repo page shares (`queue_card.html`, `queue_row.html`, TD-770). This module shapes that
reading for the page — the three groups, furthest through first, the window picker's counts and the
*other work* lines — and adds nothing the reading does not hold.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Container, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cached_property, partial
from itertools import chain
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote

from sessionorc import board as board_mod
from sessionorc import entryid, prmatch, workorders
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from sessionorc import mail as mail_mod
from sessionorc import rank as rank_mod
from sessionorc import reading as reading_mod
from sessionorc.instants import instant
from sessionorc.models import entry_closed, is_ended
from sessionorc.queue import (  # noqa: F401 — the home's
    DESIGN_KEY,
    HOLDER,
    ITEM_REF,
    KEPT,
    LOOSE,
    PERSON,
    SYNOPSIS_KEY,
    _key_sort,
    asker_repos,
    card_entries,
    card_index,
    context_pr,
    first_by_key,
    first_ref,
    held_refs,
    kept_or_loose,
    named_refs,
    only_pr,
    own_refs,
    parent_qid,
    pr_card,
    pr_entry,
    qid,
)
from sessionorc.queue import refs as _refs
from shiftlead import review as review_mod
from shiftlead.cardtext import CARD_NOT_MAIL, PR_KINDS
from shiftlead.ending import limit_words
from shiftlead.org import DIRECTOR_TRIGGER
from shiftlead.ui import findrule

from .common import (
    _age,
    card_path,
    clauses,
    close_state,
    editor_file_link,
    promote_reading,
    said_text,
    stalled_title,
    templates,
)

# Recently completed's window picker (§4.5 screen 12, §4.5a *Queue page, Recently completed*): its
# words, in order, and how far back each reaches; *day* is drawn first (26–69 entries close in a day)
WINDOWS: dict[str, timedelta] = {
    "4h": timedelta(hours=4),
    "day": timedelta(days=1),
    "week": timedelta(days=7),
    "month": timedelta(days=30),
}
WINDOW_LABEL = {"4h": "4 h", "day": "Day", "week": "Week", "month": "Month"}
WINDOW_WORD = {
    "4h": "in the last 4 hours",
    "day": "in the last day",
    "week": "in the last week",
    "month": "in the last month",
}
DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")
# a board line's `Context:`, ending where ledgerboard's `CONTEXT_RE` ends it: its `Parts:` ids are no Context refs
# (TD-1380), nor its `Hide until:` or `Lifts:`
CONTEXT = re.compile(r"\bContext:\s*(.*?)(?=\s+(?:Parts|Due|Hide until|Answers|Lifts|Decided|Closed):|$)", re.S)
# a stopped holder's state rows, drawn on the card of the entry it holds (§4.5 screen 6 *One place for each thing that
# needs the person*, TD-1468) — those five, and its restart row (TD-1856), and no other
HOLDER_ROWS = ("permission", "question", "needs", "limited", "stalled", "restart")
# the filter row's one status pick (§4.5 screen 12 *Filters*, §4.5a *Queue page: filters, find*): the
# **Needs you** switch, beside the team chips and the find box (TD-1287)
FILTERS = {"needs-you": "Needs you"}


def board_context(e: Mapping[str, Any]) -> str | None:
    """A board row's `Context`, from the reader's record of the item (the row's `context`, ledgerboard v3.0,
    TD-1881), None for none. A row with no such key — a reading an older host agent took, its `text` still the v2
    line — has it read from its text where `CONTEXT` finds it."""
    if "context" in e:
        got = e.get("context")
        return str(got) if isinstance(got, str) and got.strip() else None
    m = CONTEXT.search(str(e.get("text") or ""))
    return m.group(1) if m else None


def line_then_yours(e: Mapping[str, Any], entries: Mapping[str, Mapping[str, Any]] | None) -> list[str] | None:
    """An open, undecided `decide` line covering any member with counted open work (§4.4 *The card's status*,
    TD-1926): the union of those members' counted ids (`entries`' `open_work`, as `ledger_for_you` gives them), in
    key order, whatever its other members read — its answer acts on every entry it lists. None for any other item."""
    if e.get("row") != "board" or str(e.get("kind") or "").lower() != "decide" or e.get("decided") or not entries:
        return None
    work = {
        w: str((entries.get(w) or {}).get("key") or "")
        for q in covered(e, entries)
        for w in (entries.get(q) or {}).get("open_work") or ()
    }
    return sorted(work, key=lambda w: _key_sort(work[w], w)) or None


def line_early(e: Mapping[str, Any], entries: Mapping[str, Mapping[str, Any]] | None) -> str | None:
    """An open, undecided `decide` line all of whose covered `decision (paul)` members are asked early (§4.4 *A
    question whose entry only waits is asked early*, TD-2172): the first such member's `early_line` in key order, so
    the line is drawn early in their place, its question whole and counted nowhere. None where any covered member has
    the fact (`line_then_yours` reads it first) or none is early — a member asked as any makes the line a need."""
    if e.get("row") != "board" or str(e.get("kind") or "").lower() != "decide" or e.get("decided") or not entries:
        return None
    members = [
        q
        for q in covered(e, entries)
        if isinstance(entries.get(q), Mapping) and ledger_mod.decided_by(dict(entries[q]), PERSON)
    ]
    if not members or any((entries[q].get("open_work") or not entries[q].get("early_line")) for q in members):
        return None
    first = min(members, key=lambda q: _key_sort(str(entries[q].get("key") or ""), q))
    return str(entries[first]["early_line"])


def mail_early(
    e: Mapping[str, Any], askers: Mapping[str, str] | None, entries: Mapping[str, Mapping[str, Any]] | None
) -> str | None:
    """An open `ask --lift` to the person whose entry (read as `mail_then_yours` reads it) is asked early (§4.4 *A
    question whose entry only waits is asked early*, TD-2172): that entry's `early_line`, so the item is drawn whole
    with it. None for any other item."""
    if e.get("row") or e.get("kind") != "ask" or e.get("orphaned") or not e.get("lift") or not entries:
        return None
    if any(e.get(k) for k in ("closed_by", "closed_at", "closed_reason", "expired_at", "outcome", "owes")):
        return None
    repo = str(e.get("repo") or "").strip() or (askers or {}).get(str(e.get("id") or ""))
    ref = first_ref(e.get("about"), f"{e.get('subject') or ''} {e.get('text') or ''}", repo)
    x = (entries.get(ref) or {}) if ref else {}
    return str(x["early_line"]) if x.get("early_line") and not x.get("open_work") else None


def item_home(
    e: Mapping[str, Any],
    index: Mapping[str, tuple[str, str]] | None,
    askers: Mapping[str, str] | None = None,
    needs: bool = False,
    entries: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """`_item_home`, and on an open undecided `decide` line covering a member with counted open work its
    `then_yours` (`line_then_yours`, TD-1926), or, on one covering only members asked early, or on an `ask --lift`
    about one, its `early` mark and `early_line` (`line_early`, `mail_early`, TD-2172)."""
    home = _item_home(e, index, askers, needs, entries)
    if then := line_then_yours(e, entries):
        home = {**home, "then_yours": then}
    elif got := mail_then_yours(e, askers, entries):
        # its ids are bared in the entry's own repo, as the entry's row bares them (`asked_once_words`)
        home = {**home, "then_yours": got[1], "then_repo": got[0]}
    elif early := line_early(e, entries) or mail_early(e, askers, entries):
        home = {**home, "early": True, "early_line": early}
    return home


def lifts_home(held_up: Iterable[str], index: Mapping[str, tuple[str, str]], inbox: dict[str, Any]) -> dict[str, Any]:
    """Where a lifts PR's item is drawn (§4.4 *In a repo no team services… it shows on the Queue, once*): the card,
    among those of the entries it holds up, first by its key; no mention on any other row. `inbox` where no such
    entry is on a card: its item is a row the page then drops, and its stuck row the Inbox's."""
    if not (first := first_by_key(held_up, index)):
        return inbox
    card, row = index[first][:2]
    return {"home": "queue", "on_card": card, "on_row": row, "mentions": [], "tied": {"by": "lifts", "ref": first}}


def mail_then_yours(
    e: Mapping[str, Any], askers: Mapping[str, str] | None, entries: Mapping[str, Mapping[str, Any]] | None
) -> tuple[str, list[str]] | None:
    """An open `ask --lift` to the person whose entry — `first_ref` of its `about`, else its words, a bare one its
    asker's repo's — has counted open work (§4.4 *The card's status*, TD-1926): that entry's counted ids, in key
    order, so its item is drawn grey with its answers withheld as the entry's own are — with the entry's repo, `(repo,
    ids)`. None for any other item."""
    if e.get("row") or e.get("kind") != "ask" or e.get("orphaned") or not e.get("lift") or not entries:
        return None
    if any(e.get(k) for k in ("closed_by", "closed_at", "closed_reason", "expired_at", "outcome", "owes")):
        return None  # answered: no question left to withhold
    repo = str(e.get("repo") or "").strip() or (askers or {}).get(str(e.get("id") or ""))
    ref = first_ref(e.get("about"), f"{e.get('subject') or ''} {e.get('text') or ''}", repo)
    work = (entries.get(ref) or {}).get("open_work") if ref else None
    return (ref.partition("#")[0], list(work)) if ref and work else None


def _board_refs(
    e: Mapping[str, Any],
    index: Mapping[str, tuple[str, str]],
    entries: Mapping[str, Mapping[str, Any]] | None,
) -> tuple[list[str], list[str], str, int | None]:
    """A board line's `(named, refs, by, pr)`: every ref it names, those an open card holds, how it was tied and its
    `Context:` PR where it names no entry (TD-1552)."""
    named: list[str] = []
    pr: int | None = None
    by = "context"
    m = board_context(e)
    # a bare `TD-n` on a repo's board is that repo's entry, never another's (TD-1355, TD-1400), as
    # `asked_entries` reads it: one the repo holds on no card (archived, say) leaves the line off every card
    # rather than on another repo's that happens to share the number
    name = str(e.get("repo_name") or "")
    named = covered(e, entries) or ([*_refs(m, name)] if m and not name else [])
    # its home is the first entry it covers that an open card holds — its `Context:` refs, its `Parts:`, its
    # `decision (paul)` members `Part of` a `Context:` entry (TD-1380) — the later held ones its mentions
    refs = [r for r in named if r in index]
    if not refs and not name and m:
        # a line with no repo: its refs looked up bare, by `card_index`'s one-repo rule, the later its mentions
        refs = [r for r in _refs(m, name) if r in index]
    if not named and name and m and (pr := context_pr(m)) is not None:
        # a `Context:` naming no entry but a PR ties by that PR (TD-1552): the entry it names stands in for one
        # the `Context:` would name — on its open card whatever `needs` is; tied, never named
        by = "pr"
        entry = pr_entry(index, name, pr)
        refs = [entry] if entry and entry in index else []
    return named, refs, by, pr


def _pr_refs(e: Mapping[str, Any], index: Mapping[str, tuple[str, str]]) -> tuple[list[str], str]:
    """A PR row's or a notice's `(refs, by)`: the entry it names, and where that was read."""
    kind = e.get("row")
    if kind == "red_pr":
        refs, by = own_refs(_refs(str(e.get("title") or ""), e.get("repo")), e.get("repo")), "pr"
    elif kind == "fork_pr":  # by its title alone: a fork's branch is a stranger's name (TD-1292)
        refs, by = (
            own_refs(_refs(str(e.get("title") or ""), e.get("repo")), e.get("repo")),
            "title",
        )
    elif kind == "login_pr":
        # another login's PR (TD-3151): by the one entry id its branch holds, since that entry waits on it (§4.9e *Work
        # in flight*), and by its title only where the branch holds none
        ids = prmatch.branch_ids(e.get("branch"), entryid.prefixes_of(e.get("repo")), entryid.held_of(e.get("repo")))
        named_in = str(e.get("title") or "") if not ids else " ".join(ids) if len(ids) == 1 else ""
        refs, by = own_refs(_refs(named_in, e.get("repo")), e.get("repo")), "pr"
    elif kind == "notice":
        # a notice of the machinery's own (§4.4b, TD-3599): on the card of the entry it names, else of its pull
        # request's, else the Inbox's *Needs you*: never a kept or a loose card
        refs, by = (
            own_refs(_refs(str(e.get("entry") or ""), e.get("repo")), e.get("repo")),
            "about",
        )
        if (not refs or refs[0] not in index) and (named_by := pr_entry(index, e.get("repo"), e.get("pr"))) in index:
            refs, by = [str(named_by)], "pr"
    return refs, by


def _stuck_home(e: Mapping[str, Any], index: Mapping[str, tuple[str, str]], inbox: dict[str, Any]) -> dict[str, Any]:
    """A stuck row's home, by its work's refs: never a kept or a loose card."""
    # a stuck row (§6 rule 13 *What the person sees*, TD-1497): its refs are its work's — the ask's `about`, then
    # the refs its subject and text name, a bare one its sender's repo's as a mail item's — on the card of the
    # first an open card holds, a Do item; else the Inbox's *Needs you*: never a kept or a loose card. A pull
    # request's (TD-3152) is its stage record's entry, else the entry it names in its repo's rows
    w = e.get("work") if isinstance(e.get("work"), Mapping) else {}
    repo = str(w.get("repo") or "").strip() or None
    held, _ = held_refs(w.get("about"), " ".join(str(r) for r in w.get("refs") or ()), index, repo)
    if not w.get("about") and (named_by := pr_entry(index, repo, w.get("pr"))) in index:
        held = [str(named_by)]
    if not held:
        return inbox
    card, row = index[held[0]][:2]
    return {
        "home": "queue",
        "on_card": card,
        "on_row": row,
        "mentions": [],
        "tied": {"by": "stuck", "ref": held[0]},
    }


def _holder_home(e: Mapping[str, Any], index: Mapping[str, tuple[str, str]], inbox: dict[str, Any]) -> dict[str, Any]:
    """A stopped holder's state row's home: the card of the claim it draws on, else the Inbox."""
    # a stopped holder's state row: on the card of the claim it draws on (`holder_claims`, TD-1468), else the
    # Inbox's — a seat holding no entry an open card holds
    got = index.get(HOLDER + str(e.get("sid") or ""))
    if not got:
        return inbox
    ref = _refs(got[1])[0]
    return {
        "home": "queue",
        "on_card": got[0],
        "on_row": got[1],
        "mentions": [],
        "tied": {"by": "holder", "ref": ref},
    }


def _mail_refs(
    e: Mapping[str, Any], index: Mapping[str, tuple[str, str]], askers: Mapping[str, str] | None
) -> tuple[str | None, list[str], str, list[str], Any]:
    """A mail item's `(repo, refs, by, named, about)`."""
    # a bare `TD-n` is its sender's repo's (`askers`: the entry's stamped `repo`, else its orphan stamp's, else
    # its sender's live record's, TD-1467), and its home the first of its refs an open card holds, `about`'s
    # first, the later held ones its mentions — never the first ref alone (§4.5 screen 6)
    repo = str(e.get("repo") or "").strip() or (askers or {}).get(str(e.get("id") or ""))
    words = f"{e.get('subject') or ''} {e.get('text') or ''}"
    refs, by = held_refs(e.get("about"), words, index, repo)
    named, about = named_refs(e.get("about"), words, repo)
    return repo, refs, by, named, about


# the rows `_pr_refs` reads an entry from
_PR_REF_ROWS = ("red_pr", "fork_pr", "login_pr", "notice")


def _own_rule_home(
    e: Mapping[str, Any], index: Mapping[str, tuple[str, str]], inbox: dict[str, Any], needs: bool
) -> dict[str, Any] | None:
    """The rows homed by a rule of their own, or not at all; None for one homed by the refs it names."""
    kind = e.get("row")
    if (held_up := e.get("lifts_held")) is not None and kind in ("red_pr", "stuck"):
        return lifts_home(held_up, index, inbox)
    if kind == "red_pr" and e.get("sweep"):
        return inbox  # the gate sweep's board PR stays on the Inbox tab, never a card by its title (TD-1854)
    if kind == "board" or kind in _PR_REF_ROWS:
        return None
    if kind == "stuck":
        return _stuck_home(e, index, inbox)
    if kind in HOLDER_ROWS and not e.get("handed_row"):
        return _holder_home(e, index, inbox)
    if kind and not e.get("handed_row"):
        return inbox  # a state row, an alarm, a promote, a team start, the trail: no entry's
    return director_home(e, index, inbox, needs) if director_item(e) else None


def _with_holds(
    home: dict[str, Any],
    e: Mapping[str, Any],
    inbox: Mapping[str, Any],
    index: Mapping[str, tuple[str, str]],
    entries: Mapping[str, Mapping[str, Any]] | None,
) -> dict[str, Any]:
    """A board line's home with what it covers and holds; any other's as it is."""
    if e.get("row") == "board":
        home |= {"covers": inbox["covers"], **line_holds(e, inbox["covers"], home["on_row"], entries, index)}
    return home


def _unplaced_home(
    e: Mapping[str, Any],
    index: Mapping[str, tuple[str, str]],
    inbox: dict[str, Any],
    needs: bool,
    entries: Mapping[str, Mapping[str, Any]] | None,
    *,
    repo: str | None,
    named: list[str],
    about: Any,
    by: str,
    pr: int | None,
) -> dict[str, Any]:
    """Where no open card holds its first ref: a kept or a loose card where it needs the person, else the Inbox."""
    kind = e.get("row")
    got = kept_or_loose(named, index) if needs and kind in (None, "", "board") else None
    if not got and needs and not named and not kind:
        # an item whose only anchor is a PR: the entry that PR names, else the PR (TD-1468)
        got = pr_card(only_pr(e.get("pr"), e.get("about")), repo, index)
        by = "pr"
    elif not got and needs and pr is not None:
        # a board line whose `Context:` names a PR alone: its entry's kept or loose card, else the PR's (TD-1552)
        got = pr_card(pr, str(e.get("repo_name") or ""), index)
    if not got:
        return inbox
    card, row, ref = got
    if kind != "board" and by != "pr":
        by = "about" if ref in about else "words"
    home = {"home": "queue", "on_card": card, "on_row": row, "mentions": [], "tied": {"by": by, "ref": ref}}
    return _with_holds(home, e, inbox, index, entries)


def _placed_home(
    e: Mapping[str, Any],
    index: Mapping[str, tuple[str, str]],
    inbox: dict[str, Any],
    entries: Mapping[str, Mapping[str, Any]] | None,
    refs: list[str],
    by: str,
) -> dict[str, Any]:
    """On the card of its first ref, the later ones its mentions."""
    kind = e.get("row")
    card, row = index[refs[0]]
    if kind == "board":
        # a covered entry on another card names the line in its *mentioned in n items* (TD-915, TD-1380); one on
        # the line's own card is in its *holds* line instead
        mentions = [index[r][1] for r in refs[1:] if index[r][0] != card]
    else:
        mentions = [index[r][1] for r in refs[1:] if r in index and index[r][1] != row]
    home = {
        "home": "queue",
        "on_card": card,
        "on_row": row,
        "mentions": list(dict.fromkeys(mentions)),
        "tied": {"by": by, "ref": refs[0]},
    }
    return _with_holds(home, e, inbox, index, entries)


def _item_home(
    e: Mapping[str, Any],
    index: Mapping[str, tuple[str, str]] | None,
    askers: Mapping[str, str] | None = None,
    needs: bool = False,
    entries: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Where an Inbox item is drawn (§4.5 screen 6 *Where a row is drawn*, screen 12 *What is attached to a
    card*): `{home, on_card, on_row, mentions}` — `queue` with the card and row its entry is on, for a question,
    steer or note one of whose refs an open card holds (the first held — `about`'s refs, then its subject and
    text's — the later held ones its mentions, TD-1467), a board line whose `Context:` names one, and a red PR
    whose title names one (the row carries no branch); `inbox` for the rest — a state row, a promote
    row, mail about no entry, an entry on a completed card or found nowhere, and the gate sweep's board PR's row
    (`sweep`), which stays on the Inbox tab whatever its title names (TD-1854). `tied` says how its entry was found
    (screen 6 *What tied it*, TD-1411): `{by, ref}`, `by` where its first held ref — the one that sets `on_card` —
    was read (`context` for a board line; `about`, else `words`, the subject and text read as one, for mail; `pr`
    for a red PR, its title; `title` for a fork's PR; `pr` for another login's, its branch, else
    its title) and `ref` that ref as the card's index matched it; None for
    an `inbox` home. Nothing on the page draws it.

    A bare `TD-n` is its own repo's wherever the row names one (screen 6 *A bare ref elsewhere*, TD-1509): a board
    line's `repo_name`, a red PR's or a fork PR's `repo`, a mail item's sender's repo (`askers`, `{mail id: repo}`,
    `asker_repos`: its stamped `repo`, else its orphan stamp's, else its sender's record's, else its team's one
    repo, TD-1467, TD-1541). A mail item with none is read as no repo's (`own_refs`): its bare refs match no key and
    make no loose card, so it draws in the Inbox unless a ref it writes qualified draws it; a board line with no
    repo is looked up bare, by `card_index`'s one-repo rule.

    `needs` says the item needs the person (an open `ask` or `steer` to them, an undecided Decide or Do line;
    `needs_person`, the caller's): one whose refs no open card holds draws on the completed card that holds the
    first of them, **kept** (`card_index`'s `kept:<ref>` keys), else on a **loose card**, `loose:<ref>` its first
    ref, `on_row` that ref, no mentions (§4.5 screen 6 *Every item that needs the person draws on a card*,
    TD-1468); one naming no entry but carrying a PR (its `pr`, or an `about` of `#n`) draws on the card of the entry
    that PR names in its repo's PRs, else on the PR's own loose card, `loose:<repo>#<n>` (`pr_card`, `tied.by:
    pr`) — with no `repo` it stays in the Inbox; one naming neither stays in the Inbox, and so does every row where
    `index` is empty (a home that serves no Queue).

    A stuck row for a lifts PR (`lifts_held`) is homed as that PR's item is (`lifts_home`). Any other stuck row (§6
    rule 13 *What the person sees*, TD-1497) is homed by its work's refs (`work.about`, then
    `work.refs`, a bare one `work.repo`'s), on the card of the first an open card holds, `tied.by: stuck`; one whose
    refs no open card holds stays in the Inbox — never a kept or a loose card.

    A board line whose `Context:` names no entry but a PR (`context_pr`: `PR #n`, `#n`) ties by that PR (TD-1552,
    `tied.by: pr`): the entry the PR names in its `repo_name`'s PRs stands in for one the `Context:` would name — on
    its open card whatever `needs` is; where it needs the person and no open card holds it, `pr_card`'s rest. Tied,
    never named: the PR covers no ledger row. A line with no `repo_name` stays in the Inbox.

    **A board line is one item, however many entries it covers** (§4.5 screen 12 *Three verbs*, TD-1380): its home
    is the card of the first entry of `covered(e, entries)` (`entries` the open entries by `<repo>#TD-n`) that an
    open card holds — a line with no repo's first `Context:` ref looked up bare — and its `mentions` the
    covered rows on other cards. It also carries `covers`, that list, and `holds`, the list's open entries (in
    `entries`, where it is given) less its home entry, in order, each `{id, show, href, repo_href, drawn}` — `show`
    bare for the line's own repo, `drawn` where an open card holds its row — the item's *holds* line. With `index`
    None (the snoozed section) it carries neither; with `{}` (no Queue) both, from the text and `entries`."""
    inbox: dict[str, Any] = {"home": "inbox", "on_card": "", "on_row": "", "mentions": [], "tied": None}
    if e.get("row") == "board" and index is not None:
        covers = covered(e, entries)
        inbox = {**inbox, "covers": covers, **line_holds(e, covers, "", entries, index)}
    if not index:
        return inbox
    repo: str | None = None
    named: list[str] = []  # every ref it names, in order: its kept or loose card's where no open card holds one
    about: Any = ()
    pr: int | None = None  # a board line's `Context:` PR, where it names no entry (TD-1552)
    kind = e.get("row")
    if (own := _own_rule_home(e, index, inbox, needs)) is not None:
        return own
    if kind == "board":
        named, refs, by, pr = _board_refs(e, index, entries)
    elif kind in _PR_REF_ROWS:
        refs, by = _pr_refs(e, index)
    else:
        repo, refs, by, named, about = _mail_refs(e, index, askers)
    if not refs or refs[0] not in index:
        return _unplaced_home(e, index, inbox, needs, entries, repo=repo, named=named, about=about, by=by, pr=pr)
    return _placed_home(e, index, inbox, entries, refs, by)


# the director's notes to the person that draw on a card under **Read** (§4.9b *What it tells the person is a Queue
# item*, §4.5 screen 6, TD-1934); `act` and `digest` are the host agent's (TD-1936): an act record under **Read** but
# under `director.review: each`, a digest in the Inbox under *Needs you*
DIRECTOR_SHOWS = ("fyi", "watch", "recommend", "act", "digest")


def director_needs(e: Mapping[str, Any]) -> bool:
    """A director note that needs the person (§4.9b *How the person sees the acts*, TD-1936): the digest, and an act
    record under `director.review: each` (its `review`, stamped at the read), each under *Needs you*, counted."""
    return e.get("shows") == "digest" or (e.get("shows") == "act" and e.get("review") == "each")


def director_item(e: Mapping[str, Any]) -> bool:
    """A director's send to the person drawn by its first `--about` (§4.5 screen 6 *The director's mail to the
    person*, TD-1934): a note it `shows` as `fyi`, `watch` or `recommend`, and an `ask` it sent under `work`, which
    carries `abouts` — never homed by the words it writes."""
    return not e.get("row") and (e.get("shows") in DIRECTOR_SHOWS or (e.get("kind") == "ask" and bool(e.get("abouts"))))


def director_home(
    e: Mapping[str, Any], index: Mapping[str, tuple[str, str]], inbox: dict[str, Any], needs: bool = False
) -> dict[str, Any]:
    """Where a director send to the person draws (§4.5 screen 6 *The director's mail to the person*, TD-1934): on the
    card its first `--about` names, never one its words name — an entry's open card; a PR's, the open card of the
    entry it names — else, or where that card has gone, the Inbox; a gap key names no card. One that `needs` the
    person (an open `ask`) draws as every such item does where no open card holds its ref: an entry's kept or loose
    card (`kept_or_loose`), a PR's entry's, else the PR's own loose card (`pr_card`). A board key's line and a
    `recommend`'s question are other rows, which `director_joins` reads once every row is homed."""
    from sessionorc import director_work

    abouts = [str(a) for a in e.get("abouts") or ([e.get("about")] if e.get("about") else [])]
    p = director_work.parse(abouts[0]) if abouts else None
    ref = None
    got: tuple[str, str, str] | None = None
    if p is not None and p.kind == "entry":
        ref = f"{p.repo}#{p.key}"
        if ref not in index and needs:
            got = kept_or_loose([ref], index)
    elif p is not None and p.kind == "pr":
        ref = pr_entry(index, str(p.repo), int(p.key))
        if (not ref or ref not in index) and needs:
            got = pr_card(int(p.key), str(p.repo), index)
    if got is not None:
        card, row, ref = got
    elif ref and ref in index:
        card, row = index[ref][:2]
    else:
        return inbox
    return {"home": "queue", "on_card": card, "on_row": row, "mentions": [], "tied": {"by": "about", "ref": ref}}


_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def digest_acts(sections: Mapping[str, list[dict[str, Any]]]) -> None:
    """Each act a director's digest lists (§4.9b *How the person sees the acts*, §4.5a *Inbox row: the director's
    digest*, TD-1936), over the homed rows, in place: a digest row gains `digest_acts`, `[{id, ref, text, href}]` in
    its `acts` order — `text` the act's first line, `href` the act's card where it is drawn on one, else its PR's
    address from the act's own words — and `dismiss_all`, its own id and every listed act's, which its **Dismiss all**
    sends to `inbox_dismiss`. An act no longer held is left out of both."""
    acts = {str(e["id"]): e for got in sections.values() for e in got if e.get("shows") == "act" and e.get("id")}
    for got in sections.values():
        for e in got:
            if e.get("shows") != "digest":
                continue
            listed = []
            for aid in e.get("acts") or ():
                a = acts.get(str(aid))
                if a is None:
                    continue
                text = str(a.get("text") or "")
                link = _MD_LINK.search(text)
                ref = (a.get("abouts") or [a.get("about") or ""])[0]
                href = card_path(a["on_card"]) if a.get("home") == "queue" and a.get("on_card") else None
                listed.append(
                    {
                        "id": str(aid),
                        "ref": str(ref or (link[1] if link else "")),
                        "text": (text.splitlines() or [""])[0],
                        "href": href or (link[2] if link else ""),
                    }
                )
            e["digest_acts"] = listed
            e["dismiss_all"] = [str(e["id"]), *(x["id"] for x in listed)]


def director_joins(sections: Mapping[str, list[dict[str, Any]]], drawn: Collection[str] = ()) -> None:
    """The director's notes drawn with what they are about (§4.5 screen 6 *One place for each thing that needs the
    person*, §4.9b *a recommendation*, TD-1934), over the homed rows of every section, in place: a `recommend` leaves
    its own section and is drawn under the question it `joins` — a seat's ask or steer by its mail id, a `decide`
    line by its `board:<key>` — as that row's `director_recommends` (`{id, text, repo}`, in order), wherever that row is
    drawn; and a note or ask whose first `--about` is a board key takes that line's home (its card, else the Inbox). One
    whose question or line is drawn nowhere keeps the home `director_home` gave it. A `recommend` on a moved repo's
    entry whose ledger row draws it (`drawn`, `ledger_for_you`'s `recommended`, TD-3622) leaves its section too."""
    rows = [e for k, got in sections.items() if k != "snoozed" for e in got]
    by_id = {str(e["id"]): e for e in rows if e.get("id") and not e.get("row")}
    by_key = {str(e["key"]): e for e in rows if e.get("row") == "board" and e.get("key")}
    for k, got in sections.items():
        if k == "snoozed":
            continue
        kept = []
        for e in got:
            shows = e.get("shows")
            if not director_item(e):
                kept.append(e)
                continue
            if shows == "recommend" and str(e.get("id")) in drawn:
                continue
            joins = str(e.get("joins") or "")
            if shows == "recommend" and (q := by_id.get(joins) or by_key.get(joins)) is not None:
                # its repo goes with it: both Finds read its bare refs by the director's, never the row's (TD-4036)
                one = {"id": e.get("id"), "text": e.get("text") or "", "repo": e.get("text_repo") or ""}
                q.setdefault("director_recommends", []).append(one)
                continue
            abouts = [str(a) for a in e.get("abouts") or ([e.get("about")] if e.get("about") else [])]
            line = by_key.get(abouts[0]) if abouts else None
            if line is not None:
                e.update(
                    home=line.get("home", "inbox"),
                    on_card=line.get("on_card", ""),
                    on_row=line.get("on_row", ""),
                    mentions=[],
                    tied={"by": "about", "ref": abouts[0]} if line.get("home") == "queue" else None,
                )
            kept.append(e)
        got[:] = kept


DIRECTOR_PICK = "@director"  # the Director chip's and rail line's pick, in the link's `team=` (§4.9b, TD-1935)


def director_senders(fleet: Iterable[Mapping[str, Any]] | None) -> set[str]:
    """The ids the director seat's mail is sent from (§4.9b *The Director filter*, TD-1935): every record of the
    `prompt` trigger with no team badge and no `builtin` mark (`teamrun.is_director`'s reading), a superseded one
    too, since what an earlier fill of the seat sent is the director's while it stands open."""
    out: set[str] = set()
    for s in fleet or ():
        seat = s.get("seat") if isinstance(s.get("seat"), Mapping) else {}
        if seat.get("trigger") == DIRECTOR_TRIGGER and not s.get("team") and not s.get("builtin") and s.get("id"):
            out.add(str(s["id"]))
    return out


def _mail_open(e: Mapping[str, Any]) -> bool:
    """A mail row that stands open (§4.10 *One way of being closed*): no `closed_reason`, `closed_by` or
    `expired_at`; a note stands open until it leaves the Inbox."""
    return not entry_closed(e)


def mark_director(sections: Mapping[str, list[dict[str, Any]]], senders: Collection[str]) -> bool:
    """Mark each row the Director filter picks (§4.9b *The Director filter*, TD-1935), in place: `director` on a
    row that carries an open mail whose sender is the director seat (`senders`) — the director's own item, or a
    question drawn with the director's recommendation under it (`director_recommends`, `director_joins`). True
    when any open director mail stands, which draws the chip and the rail line even with `director.work` off."""
    stands = False
    for got in sections.values():
        for e in got:
            own = not e.get("row") and str(e.get("from") or "") in senders and _mail_open(e)
            if own or e.get("director_recommends"):
                e["director"] = True
                stands = True
    return stands


def holds_of(
    e: Mapping[str, Any],
    covers: list[str],
    home_row: str,
    entries: Mapping[str, Mapping[str, Any]] | None,
    index: Mapping[str, tuple[str, ...]] | None,
) -> list[dict[str, Any]]:
    """A board line's *holds* line (§4.5 screen 12 *Three verbs*, TD-1380): `covers` less its home entry (`home_row`,
    '' where it has none), open entries alone where `entries` holds any, in order — each `{id, show, href,
    repo_href, drawn}`: `show` written as the line's repo's page writes it (`entryid.show`), `repo_href` the Repo
    page on the id, `drawn` where an open card holds its row, and `href` the row's anchor where it is drawn, else
    `repo_href`."""
    name = str(e.get("repo_name") or "")
    out = []
    for q in covers:
        if q == home_row or (entries and q not in entries):  # no entries read (`{}` too): listed as read
            continue
        repo, _, tid = q.partition("#")
        drawn = bool(index) and q in (index or {}) and not str((index or {})[q][0]).startswith(("kept:", LOOSE))
        repo_href = f"/repo/{quote(repo)}#{quote(tid)}"
        out.append(
            {
                "id": q,
                "show": entryid.show(q, own=name),
                "href": f"#{quote(q, safe='#')}" if drawn else repo_href,
                "repo_href": repo_href,
                "drawn": drawn,
            }
        )
    return out


def releases_of(
    e: Mapping[str, Any], holds: list[dict[str, Any]], entries: Mapping[str, Mapping[str, Any]] | None
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """A board line's *holds* split by what its Go releases (§4.5 screen 12 *A design's question names what Go
    releases*, TD-2026): where the line's `Context:` names a design with a question, the held builds among `holds`
    (`entries`' `held_by` naming that design, listed in the line's `Parts:`) are said *<label> releases TD-a, TD-b to
    the grinders* — `<label>` the first of the line's answers ledgerboard reads as lifting (`_lifting`: one its
    `Lifts:` lists, else *Go*), *to the grinders* where every one is `Owner: grinder`, else *to their lanes* — and
    the rest stay `holds`. `(None, holds)` where none is a held build of the line's design or no answer lifts."""
    if e.get("row") != "board" or not holds or not entries:
        return None, holds
    name = str(e.get("repo_name") or "")

    def own(r: str) -> str:
        return r if "#" in r else (f"{name}#{r}" if name else "")

    m = board_context(e)
    designs = {q for r in (_refs(m, name) if m else ()) if (q := own(r))}
    parts = {q for p in e.get("parts") or () for r in _refs(str(p), name) if (q := own(r))}
    rel = [h for h in holds if h["id"] in parts and (entries.get(h["id"]) or {}).get("held_by") in designs]
    offered = [str(a) for a in e.get("answers") or () if str(a).strip()]
    label = next((x for x in lb._labels(offered) if lb._lifting(x, e.get("lifts"), offered)), None)
    if not rel or label is None:
        return None, holds
    grinders = all(str((entries.get(h["id"]) or {}).get("owner") or "").lower() == "grinder" for h in rel)
    keep = [h for h in holds if h not in rel]
    return {"label": label, "to": "to the grinders" if grinders else "to their lanes", "ids": rel}, keep


def line_holds(
    e: Mapping[str, Any],
    covers: list[str],
    home_row: str,
    entries: Mapping[str, Mapping[str, Any]] | None,
    index: Mapping[str, tuple[str, ...]] | None,
) -> dict[str, Any]:
    """A board line's `holds` (`holds_of`) and, where its Go releases a design's held builds, its `releases`
    (`releases_of`, TD-2026), those builds then out of `holds`."""
    releases, holds = releases_of(e, holds_of(e, covers, home_row, entries, index), entries)
    return {"holds": holds, **({"releases": releases} if releases else {})}


def ledger_home(e: Mapping[str, Any], index: Mapping[str, tuple[str, str]] | None) -> dict[str, Any]:
    """Where a ledger row of the Inbox's (`ledger_for_you`'s, §4.5 screen 6 *The ledger's entries that wait on
    you*) is drawn: on the card that holds its entry, `<repo>#TD-n`, as its block of what needs the person
    (screen 12, TD-771); in *Later* where no open card holds it — a home that serves no Queue, an entry found
    nowhere — so nothing is lost. Its `tied` (screen 6 *What tied it*, TD-1411) is `{by: "entry", ref:
    "<repo>#TD-n"}`, None in *Later*."""
    refs = _refs(f"{e.get('name') or ''}#{e.get('id') or ''}")
    if not index or not refs or refs[0] not in index:
        return {"home": "inbox", "on_card": "", "on_row": "", "mentions": [], "tied": None}
    card, row = index[refs[0]]
    return {"home": "queue", "on_card": card, "on_row": row, "mentions": [], "tied": {"by": "entry", "ref": refs[0]}}


# the mail kinds whose `about` links its entry's design PR (§4.5 screen 6 *An item about a design links the
# design's PR*, TD-1531)
DESIGN_MAIL = ("ask", "steer", "note")


def synopsis_view(syn: Any) -> dict[str, Any] | None:
    """What *· synopsis · GitHub* draws for a synopsis that is there (§4.5 screen 6 *A design links its synopsis*,
    TD-1536): `{editor, web}` — `editor` the person's file link to the copy on this host's disk (`editor_file_link`,
    None under `open_in: none`, a template with no `{path}`, or no copy on the disk), `web` the file on GitHub,
    `<repo_web>/blob/<branch>/<path>`, the branch percent-encoded with its `/` kept ('' where the repo's origin is
    no GitHub; read once a reading for one synopsis, TD-3410). `syn` is the reading's `{editor_path, branch, path,
    root}` (a mapping, or `card_index`'s tuple of them in that order); None where there is neither link, or no
    synopsis."""
    if isinstance(syn, tuple):
        syn = dict(zip(("editor_path", "branch", "path", "root"), syn, strict=False))
    if not isinstance(syn, Mapping) or not syn.get("path"):
        return None
    key = ("queue.synopsis_view", *(str(syn.get(k) or "") for k in ("editor_path", "branch", "path", "root")))
    got = reading_mod.once(key, lambda: _synopsis_links(syn))
    return dict(got) if got else None


def _synopsis_links(syn: Mapping[str, Any]) -> dict[str, Any] | None:
    editor = editor_file_link(str(syn["editor_path"])) if syn.get("editor_path") else None
    base = review_mod.repo_web(str(syn.get("root") or "")) if syn.get("root") and syn.get("branch") else ""
    web = f"{base}/blob/{quote(str(syn['branch']), safe='/')}/{syn['path']}" if base else ""
    return {"editor": editor, "web": web} if editor or web else None


def design_link(
    e: Mapping[str, Any], index: Mapping[str, tuple[str, ...]] | None, askers: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """`{design_pr, design_pr_url, synopsis}` for an item about a design (§4.5 screen 6 *An item about a design links
    the design's PR*, §4.5a *Queue card: what needs the person*, TD-1531), else {}: a mail item (`ask`, `steer`,
    `note`) by its `about`'s first ref, a board line by its `Context:`'s first, a held ledger row by its own id —
    the ref qualified by the item's repo (a mail item's sender's, `askers` as `item_home` reads it, and with none
    only a ref written qualified, `own_refs`, TD-1541; a board line's
    `repo_name`; a ledger row's `name`) unless it names its own, and looked up in `card_index`'s `design:` keys,
    apart from any card. An item whose own `pr` is that number carries no `design_pr`; `design_pr_url` is the link where
    the entry's repo's origin says where it is (`review.pr_url`), else ''. `synopsis` is `synopsis_view` of the
    synopsis the link resolved to, where the file is there (TD-1536), and stays where the repeated number is
    dropped. Never from the item's words."""
    if not index:
        return {}
    kind = e.get("row")
    if kind == "board":
        m = board_context(e)
        repo = str(e.get("repo_name") or "")
        got = _refs(m, repo) if m else []
    elif kind == "ledger":
        if e.get("why") == "yours":  # the entry's own *held* row draws it, not one the person owns
            return {}
        repo = str(e.get("name") or "")
        got = _refs(str(e.get("id") or ""), repo)
    elif kind or e.get("kind") not in DESIGN_MAIL:
        return {}
    else:
        # its sender's repo, else no repo's: a bare ref then drops and a qualified one reads as written (TD-1541)
        own = str(e.get("repo") or "").strip() or (askers or {}).get(str(e.get("id") or ""))
        got = own_refs(_refs(e.get("about"), own), own or None)
        repo = ""
    if not got:
        return {}
    ref = got[0] if "#" in got[0] or not repo else f"{repo}#{got[0]}"
    hit = index.get(DESIGN_KEY + ref)
    if not hit or not hit[0].isdigit():
        return {}
    raw = index.get(SYNOPSIS_KEY + ref)
    syn = synopsis_view(raw)
    out: dict[str, Any] = {"synopsis": syn} if syn else {}
    # where a card's page reads its words (§4.5 screen 12, TD-3495): a design's own alone. A build's question, linked
    # to its `Part of:` parent's design, keeps its own *context* there
    if raw and len(raw) > 5 and raw[4] and raw[5]:
        url = review_mod.pr_url(hit[1], int(hit[0])) if hit[1] else ""
        out["synopsis_src"] = {"root": raw[3], "sha": raw[4], "path": raw[2], "pr": int(hit[0]), "pr_url": url}
    own = str(e.get("pr") or "").strip().lstrip("#")
    if (n := int(hit[0])) == (int(own) if own.isdigit() else None):
        return out  # its own `#n` is the design's: the number is not repeated, the synopsis is drawn (TD-1536)
    return {**out, "design_pr": n, "design_pr_url": review_mod.pr_url(hit[1], n) if hit[1] else ""}


def line_names(e: Mapping[str, Any]) -> set[str]:
    """The entries a board line's row names, `<repo>#TD-n`: each ref of its `Context:` and each id of its `Parts:`
    (§4.4 *The card's status*, TD-1364), a bare `TD-n` read as the line's own repo's, as `item_home` reads it."""
    m = board_context(e)
    name = str(e.get("repo_name") or "")
    out: set[str] = set()
    for r in [
        *(_refs(m, name) if m else ()),
        *(x for p in e.get("parts") or () for x in _refs(p, name)),
    ]:
        if "#" in r:
            out.add(r)
        elif name:
            out.add(f"{name}#{r}")
    return out


def covered_by(row: Mapping[str, Any], names: set[str]) -> bool:
    """Whether a ledger row (`ledger_for_you`'s) is covered by a line naming `names` (`line_names`): it is named,
    or its `parent` — the entry it is `Part of`, which a row carries while it holds `decision (paul)` — is
    (§4.4 *The card's status*, TD-1364)."""
    mine = set(_refs(f"{row.get('name') or ''}#{row.get('id') or ''}"))
    if row.get("parent"):
        mine.add(str(row["parent"]))
    return bool(mine & names)


def _td_num(q: str) -> int:
    """A `<repo>#TD-n`'s number, for the ledger's order (TD-9 before TD-10)."""
    tail = q.rpartition("-")[2]
    return int(tail) if tail.isdigit() else 0


def covered(e: Mapping[str, Any], entries: Mapping[str, Mapping[str, Any]] | None = None) -> list[str]:
    """What an open board line covers, in order (§4.5 screen 12 *Three verbs*, *One line is one item, however many
    entries it covers*; TD-1380), each `<repo>#TD-n` once: its `Context:` refs as written (gate words read past, a
    bare `TD-n` the line's own repo's), then its `Parts:` ids as written (the record's `parts`), then each open
    member of `entries` (by `<repo>#TD-n`, each with its `repo`, `part_of` and `blocked_by` as the repo facts carry
    them) that carries `decision (<the person>)` and is directly `Part of` one of the `Context:` refs' entries — ref
    by ref in the `Context:`'s order, and by number within each. Qualified ids alone: a bare ref on a line with no
    repo is left out (`item_home` still looks its refs up bare). With `entries` None, no members."""
    m = board_context(e)
    name = str(e.get("repo_name") or "")

    def own(r: str) -> str:
        return r if "#" in r else (f"{name}#{r}" if name else "")

    ctx = [q for r in (_refs(m, name) if m else ()) if (q := own(r))]
    parts = [q for p in e.get("parts") or () for r in _refs(str(p), name) if (q := own(r))]
    out = list(dict.fromkeys([*ctx, *parts]))
    if entries:
        kids = held_members(entries)
        for ref in dict.fromkeys(ctx):
            out.extend(q for q in kids.get(ref, ()) if q not in out)
    return out


# the last `entries` mapping `held_members` indexed, its size then and its index (TD-3347): one build hands every line
# the same mapping, so each line reads the index rather than every entry; the mapping is held, so its id is not reused
_HELD_MEMBERS: tuple[Mapping[str, Any], int, dict[str, tuple[str, ...]]] | None = None


def held_members(entries: Mapping[str, Mapping[str, Any]]) -> dict[str, tuple[str, ...]]:
    """`entries`' open members that carry `decision (<the person>)`, by the `<repo>#TD-n` of the entry each is directly
    `Part of`, by number within each (TD-3347): what `covered` adds for a `Context:` ref. Indexed once a mapping — the
    last one asked for is kept, while it is the same object of the same size — rather than every entry read again for
    each line's each ref."""
    global _HELD_MEMBERS
    kept = _HELD_MEMBERS
    if kept is not None and kept[0] is entries and kept[1] == len(entries):
        return kept[2]
    by: dict[str, list[str]] = {}
    for q, x in entries.items():
        if not isinstance(x, Mapping) or not (x.get("part_of") or x.get("part_of_raw")):
            continue
        ref = parent_qid({**x, "repo": x.get("repo") or q.partition("#")[0]})
        if ref and ledger_mod.decided_by(dict(x), PERSON):
            by.setdefault(ref, []).append(q)
    index = {ref: tuple(sorted(qs, key=_td_num)) for ref, qs in by.items()}
    _HELD_MEMBERS = (entries, len(entries), index)
    return index


def session_asks(e: Mapping[str, Any]) -> bool:
    """An open `act` line decided *have a session do it* (§4.5 screen 12 *Three verbs: Have a session do it*,
    TD-1624): unlike a decided `decide` line, whose lift has answered the entry, it still covers the entries its
    `Context:` and `Parts:` name while it stays open, whatever its section, so their own rows do not come back."""
    d = e.get("decided")
    return (
        e.get("row") == "board"
        and str(e.get("kind") or "").lower() == "act"
        and isinstance(d, Mapping)
        and " ".join(str(d.get("text") or "").split()) == board_mod.HAVE_A_SESSION
    )


def asked_entries(
    lines: Iterable[Mapping[str, Any]], entries: Mapping[str, Mapping[str, Any]] | None = None
) -> set[str]:
    """The entries an open Decide or Do board line asks about (§4.5 screen 12 *Three verbs*, TD-1362): each
    `<repo>#TD-n` it covers (`covered`: its `Context:`, its `Parts:` and, with `entries`, its `decision (paul)`
    members `Part of` a `Context:` entry, TD-1364, TD-1380). Such a line is the entry's question itself, so the
    entry's own row is not drawn beside it — nor a row it covers (`covered_by`). A decided line asks nothing, save
    an open `act` line decided *have a session do it* (`session_asks`, TD-1624)."""
    out: set[str] = set()
    for e in lines or ():
        if not isinstance(e, Mapping) or e.get("row") != "board" or (e.get("decided") and not session_asks(e)):
            continue
        if want_of(e, "needs") not in WANTS:
            continue
        out |= set(covered(e, entries))
    return out


def split_later(
    lf: Mapping[str, Any] | None,
    ahead: Any,
    index: Mapping[str, tuple[str, str]] | None,
    hidden: Any = (),
    due: Any = (),
    entries: Mapping[str, Mapping[str, Any]] | None = None,
    waiting: Any = (),
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """*Later*'s rows split by where each is drawn (§4.5 screen 6 *Where a row is drawn*, TD-771; screen 12 *What
    is attached to a card*, TD-828): the ledger's rows (`lf`, `ledger_for_you`'s groups) and the board's lines
    not yet due — those the horizon draws (`ahead`) and those its mode folds (`hidden`), since the mode orders
    the Inbox, not a card — whose entry an open card holds leave the Inbox for their card. Answers the Inbox's
    `lf`, `ahead`, the rows the Queue draws and the `hidden` lines no card holds (which the Inbox's *not shown*
    fold draws and counts). Each row the Queue draws is tagged `home: queue` with its card and row and the
    renderer's section it is drawn with — `later` a ledger row, `coming` a board line with its due date — and
    lands in its card's *Needs you*, counted there and never in the top bar's number. A ledger row the Inbox
    would keep is left out where an open Decide or Do line the page draws — `due` or `ahead` — asks its question
    (`asked_entries`, TD-1362): that line is drawn in its place. `entries` is the open entries by `<repo>#TD-n`
    (`ledger_entries`), which says what each line covers (`covered`, TD-1380); a line the Inbox keeps carries its
    `covers` and `holds` as `item_home` gives them. `waiting` is the horizon's *Waiting on them* rows, of which an
    open `act` line decided *have a session do it* still asks (`session_asks`, TD-1624)."""
    groups, moved = [], []
    asked = asked_entries([*(due or ()), *(ahead or ()), *(waiting or ())], entries)
    for g in (lf or {}).get("groups") or []:
        keep = []
        for e in g.get("rows") or []:
            home = ledger_home(e, index)
            link = design_link(e, index)  # an item about a design links its PR (TD-1531)
            if home["home"] == "queue":
                moved.append({**e, **home, **link, "later_section": "later"})
            elif not (asked and covered_by(e, asked)):
                keep.append({**e, **link})
        if keep:
            groups.append({**g, "rows": keep})
    rest, unshown = [], []
    for lines, keep in ((ahead, rest), (hidden, unshown)):
        for e in lines or ():
            home = item_home(e, index, entries=entries)
            link = design_link(e, index)
            if home["home"] == "queue":
                moved.append({**e, **home, **link, "later_section": "coming"})
            else:
                # the Inbox's own row of a line no card holds draws its *holds* line too (TD-1380)
                keep.append({**e, **{k: home[k] for k in ("covers", "holds", "releases") if k in home}, **link})
    # `n` here is the rows the Inbox draws, a *waiting, then yours* one among them, so its list is not hidden; the
    # rail counts through `rail_rows`, which leaves that row out (TD-1926)
    kept = {k: lf[k] for k in ("recommended",) if lf and k in lf}  # what `director_joins` takes from its section
    return {"n": sum(len(g["rows"]) for g in groups), "groups": groups, **kept}, rest, moved, unshown


# a review's verdict in words on the who-closed-it line (§4.5 screen 12 *Recently completed*, TD-1899)
VERDICT_WORDS = {"SHIP": "passed", "FIXED": "passed after fixes", "BLOCK": "blocked"}
PASSED = ("SHIP", "FIXED")


def _quiet(t: str) -> dict[str, Any]:
    return {"t": t, "w": False}


def _warn(t: str) -> dict[str, Any]:
    return {"t": t, "w": True}


def _closed_by(by: Mapping[str, Any], drawn_pr: Any) -> list[list[dict[str, Any]]]:
    """The line's head: *closed in #n* or *built by*, none where neither is said."""
    parts: list[list[dict[str, Any]]] = []
    names = " and ".join(str(b) for b in by.get("built") or () if b)
    pr = by.get("pr")
    if pr is not None and drawn_pr is not None and str(pr) != str(drawn_pr):
        parts.append([_quiet(f"closed in #{pr}" + (f" by {names}" if names else ""))])
    elif names:
        parts.append([_quiet(f"built by {names}")])
    return parts


def _reviewed_by(by: Mapping[str, Any]) -> list[dict[str, Any]]:
    """*reviewed by* each review, a *blocked* no later one passed marked; or *no review*."""
    reviews = [r for r in by.get("reviews") or () if isinstance(r, Mapping)]
    verdicts = [str(r.get("verdict") or "").upper() for r in reviews]
    if not reviews:
        return [_warn("no review")]
    spans = [_quiet("reviewed by ")]
    for i, r in enumerate(reviews):
        spans.append(_quiet(("; " if i else "") + str(r.get("model") or "an unnamed reviewer")))
        if (v := verdicts[i]) in VERDICT_WORDS:
            spans.append(_quiet(", "))
            passed_later = any(x in PASSED for x in verdicts[i + 1 :])
            spans.append({"t": VERDICT_WORDS[v], "w": v == "BLOCK" and not passed_later})
    joined: list[dict[str, Any]] = []
    for s in spans:  # quiet neighbours as one span, so the page draws one text where nothing is marked
        if joined and not s["w"] and not joined[-1]["w"]:
            joined[-1] = _quiet(joined[-1]["t"] + s["t"])
        else:
            joined.append(s)
    return joined


def who_closed(by: Any, drawn_pr: Any) -> list[list[dict[str, Any]]] | None:
    """An entry's who-closed-it line from its closing commit's trailers (§4.4 *What closed*'s `by`; §4.5 screen 12
    *Recently completed*, TD-1899, built by TD-1933): its parts in order, each a list of spans `{t, w}` (`w` the
    warning colour), the page joining parts with *·*. None where `by` is None: nothing says it is missing.
    The head is *built by* the sessions joined by *and* (left out where none), or *closed in #n*, *by* them where
    any, where the closing PR is set and is not `drawn_pr`; then *reviewed by* each review joined by *;*, or *no
    review*; *no precheck* where `precheck` is False (never None); *merged past the gate* where `override`;
    *merged by* the merger as written. A *blocked* no later review passed (`SHIP` or `FIXED`) is marked."""
    if not isinstance(by, Mapping):
        return None
    parts = [*_closed_by(by, drawn_pr), _reviewed_by(by)]
    if by.get("precheck") is False:
        parts.append([_warn("no precheck")])
    if by.get("override"):
        parts.append([_warn("merged past the gate")])
    if by.get("merged"):
        parts.append([_quiet(f"merged by {by['merged']}")])
    return parts


def _plain(text: Any) -> str:
    """A `Resolved:` line as the card opens to it: the ledger's emphasis and code marks dropped, its
    words kept (no Markdown is rendered on the page)."""
    return re.sub(r"\*\*|`|(?<![\w*])\*(?=\S)|(?<=\S)\*(?![\w*])", "", str(text or ""))


def _when(closed: Any, now: datetime) -> datetime | None:
    """When an entry closed: the closing commit's time, else its `Resolved:` date read as the end of that
    day (no later than now), so an entry resolved today is in *day* whatever the hour."""
    s = str(closed or "")
    if DATE_ONLY.fullmatch(s):
        end = instant(s + "T23:59:59+00:00")
        return min(end, now) if end else None
    return instant(s)


def _aged(closed: Any, at: datetime | None, now: datetime) -> str:
    """A close's age as the line draws it: *2h 5m* from a commit's time; a `Resolved:` date alone is no
    time of day, so it reads *today*, else its days (*3d*)."""
    if at is None:
        return ""
    s = str(closed or "")
    if DATE_ONLY.fullmatch(s):
        days = (now.date() - at.date()).days
        return "today" if days <= 0 else f"{days}d"
    return _age(at.isoformat(), now)


def _aged_from(closed: Any, at: datetime | None) -> str:
    """The instant `_aged`'s words count from, which the page's tick reads, or "" for a date alone, whose *today* or
    *3d* moves once a day and is no clock word (§4.5 *Responsiveness* rule 4, TD-3364)."""
    return at.isoformat() if at is not None and not DATE_ONLY.fullmatch(str(closed or "")) else ""


def _wins(closed: Any, at: datetime | None, now: datetime) -> list[str]:
    """The windows a close falls in; a `Resolved:` date alone, no time of day, is in none narrower than *day*."""
    dated = DATE_ONLY.fullmatch(str(closed or "")) is not None
    return [w for w, span in WINDOWS.items() if at is not None and now - at <= span and not (dated and w == "4h")]


def limited_holder(holder: Any, now: datetime | None = None) -> Any:
    """A row's holder with `limit`, `limit_words`' word and hover, where a limit holds it (§4.5a *Queue card:
    holder's word*, TD-3209); any other holder as it is."""
    if not isinstance(holder, Mapping):
        return holder
    words = limit_words(holder, now)
    return {**holder, "limit": words} if words else holder


def _row(
    r: Mapping[str, Any],
    one_repo: bool,
    mentioned: Mapping[str, Any] | None = None,
    now: datetime | None = None,
    limit: bool = True,
) -> dict[str, Any]:
    """A card's row (or its top entry) as the partials take it: `show`, `afters` (its `after`, TD-1130),
    `anchor` (the id a `/queue#TD-n` finds, its open rows alone), no `ext` — the Repo page's extras are not the
    Queue's — and `mentioned`, the first words of each item that names it beside another row, one per item
    (`attach`). What is attached to it is the card's, in the card's wants, never the row's (§4.5 screen 12
    *Three wants*)."""
    q = str(r.get("qid") or "")
    return {
        "mentioned": list(((mentioned or {}).get(q) or {}).values()),
        **r,
        "priority": str(r.get("priority") or "").lower(),
        "show": entryid.show(q, one_repo=one_repo),
        "afters": [entryid.show(str(a), one_repo=one_repo) for a in r.get("after") or []],
        "anchor": "" if r.get("archived") else entryid.show(q, one_repo=one_repo),
        "ext": None,
        "synopsis": synopsis_view(r.get("synopsis")),  # a design entry's own line ends its title with it (TD-1536)
        # `limit` False: the holder is as a card's value holds it, its limit's word already worked out
        "holder": limited_holder(r.get("holder"), now) if limit else r.get("holder"),
    }


# the Inbox's sections a card gathers its items from, in the Inbox's order (§4.5 screen 12 *Three wants*)
CARD_SECTIONS = ("needs", "steering", "waiting", "answered", "fyi")
# a card's key in `attach` for the items not drawn (§4.5 screen 12 *One press, one item*, TD-1843): no section of it
HIDDEN = "_hidden"
# a card's three wants (§4.5 screen 12 *Three wants*, TD-909, built by TD-911): Decide and Do drawn in the header,
# open and counted on the pill; Read under the rows, folded, its lines the Inbox's three it gathers
WANTS = {"decide": "Decide", "do": "Do"}
READ_LINES = {"answered": "answered for you", "waiting": "waiting on them", "fyi": "fyi"}


def want_of(e: Mapping[str, Any], sec: str) -> str:
    """An attached item's want (§4.5 screen 12 *Three wants*): `decide` — an `ask`, a `steer` running or
    paused, a `decide` or `look` board line, a `decision (paul)` entry; `do` — an `act` board line (TD-1066: Done
    its answer), a gated `Owner: paul` entry, a red PR nobody holds, and what else needs the person (a blocked
    outcome); `read` — what is answered, waits on others or is for reading. A fourth, `with_you` — the person's
    entry their own session holds, no want (TD-1281) — is `attach`'s, read from the card, never from the row."""
    if director_needs(e):
        return "do"  # the digest, and an act record under `review: each`, with its Seen (§4.9b, TD-1936)
    if sec in READ_LINES or e.get("shows") in DIRECTOR_SHOWS:
        return "read"  # a director's report, wait, recommendation or act record is never counted (§4.9b, TD-1934)
    out = e.get("outcome")
    if isinstance(out, Mapping) and out.get("state") == "blocked":
        # a blocked outcome rides on the ask or steer it settles, yet is never a decision (§4.10 *Outcomes*, TD-1695)
        return "do"
    row = e.get("row")
    if row == "ledger":
        return "do" if e.get("why") == "yours" else "decide"
    if row in PR_KINDS:
        return "do"
    if stuck_line(e):
        # a stuck decided line or handed entry moved to the Do group (§6 rule 13 *What the person sees*, TD-1497)
        return "do"
    if row == "board":
        kind = str(e.get("kind") or "").lower()
        return "read" if kind in ("watch", "fyi") else ("do" if kind == "act" else "decide")
    if sec == "steering" or e.get("kind") in ("ask", "steer"):
        return "decide"
    return "do"


def stuck_line(e: Mapping[str, Any]) -> bool:
    """A decided line's row moved while stuck (§6 rule 13 *What the person sees*, TD-1497 slice 2), or a handed
    entry's (slice 4): a board or handed row carrying `stuck` outside *Waiting on them* — drawn as the stuck row (its
    Open, no Start session, kind *stuck* in `ao card`), never a second row."""
    st = e.get("stuck")
    return (e.get("row") == "board" or bool(e.get("handed_row"))) and isinstance(st, Mapping) and not st.get("waiting")


def answered_case(e: Mapping[str, Any]) -> str:
    """Which of the four grey kinds sharing the `answered` want a ledger row is (§4.5 screen 12 *A press is never left
    stranded*, TD-1843): `applying` (a press landing, TD-1508), `until` (a kept-waiting board answer), `handed` (a step
    handed by Have a session do it, TD-1660), else `waiting` — *answered — waiting on <asker>*, the only one that draws
    **Answer…** and Start session and counts for the header where it draws its button; and after them `then_yours`
    (*waiting, then yours*, a held entry, a covering line or an `ask --lift` whose question waits on open work,
    TD-1926), its bar **Open** alone; and `early` (*asked early*, a held entry whose question only waits, TD-2172),
    which draws a Decide item's whole bar under its press line and counts for the header as one; '' for a row none of
    them."""
    if e.get("applying"):
        return "applying"
    a = e.get("answered")
    if not isinstance(a, Mapping) or not a:
        # *waiting, then yours* (TD-1926): after every other case, so a row with an earlier word keeps it
        if e.get("then_yours"):
            return "then_yours"
        if e.get("put_off"):
            return "put_off"
        return "early" if e.get("early") else ""
    if a.get("until"):
        return "until"
    return "handed" if a.get("kind") == "handed" else "waiting"


def blocked_unreplied(e: Mapping[str, Any]) -> bool:
    """A mail row whose outcome is `blocked` and carries no `replied` (§4.10 *Outcomes*), a handed entry's aside: the
    outcome item that draws its entry's Lift and that an *answered* item gives way to (TD-1843)."""
    o = e.get("outcome")
    return (
        not e.get("row")
        and not e.get("handed")
        and isinstance(o, Mapping)
        and o.get("state") == "blocked"
        and not o.get("replied")
    )


def outcome_lifts(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, str]]:
    """`{question id: {root, id, target}}` from every ledger row whose `answered.lift` is stamped (§4.4 *Where Lift the
    hold is drawn*, TD-1879): the wants join a `blocked` outcome's mail row to its entry's Lift by `mid` (TD-1843).
    `target` is the lift's operation's, `ledger:<repo>#TD-n`, which the mail row names too (TD-3199)."""
    out: dict[str, dict[str, str]] = {}
    for e in rows:
        a = e.get("answered") if e.get("row") == "ledger" else None
        lift = a.get("lift") if isinstance(a, Mapping) else None
        if isinstance(lift, Mapping) and lift.get("id") and lift.get("root") and a.get("mid"):
            tid = str(lift["id"])
            target = f"ledger:{qid(str(e.get('name') or ''), tid)}" if e.get("name") else ""
            out[str(a["mid"])] = {"root": str(lift.get("root") or ""), "id": tid, "target": target}
    return out


def gives_way(e: Mapping[str, Any], want: str, unreplied: set[str]) -> bool:
    """An *answered — waiting on <asker>* item whose question's `blocked` outcome is unreplied (§4.5 screen 12 *One
    press, one item*, TD-1843): the outcome item says what became of the same press, so this one is not drawn."""
    if e.get("row") != "ledger" or want != "answered" or answered_case(e) != "waiting":
        return False
    a = e.get("answered")
    return isinstance(a, Mapping) and bool(a.get("mid")) and str(a["mid"]) in unreplied


def item_ref(e: Mapping[str, Any]) -> str:
    """An attached item's id as **Start session** names it (§4.5 screen 12 *Started from an item*, TD-1246): a board
    line `board:<key>`, a mail item its `m-…`, a ledger row `<repo>#TD-n`, a red PR `<repo>#<n>`; '' for any other
    row, which no button starts from and the id list does not name."""
    row = e.get("row")
    if row == "board":
        return str(e.get("key") or "")
    if row == "ledger":
        tid = str(e.get("id") or "")
        return qid(str(e.get("name") or ""), tid) if ITEM_REF.fullmatch(tid) else ""
    if row == "red_pr":
        return f"{e.get('repo')}#{e.get('pr')}"
    mid = str(e.get("id") or "")
    return mid if not row and mid.startswith("m-") else ""


def question_of(e: Mapping[str, Any]) -> tuple[str, str, str] | None:
    """The question an Inbox row is, as **Tell me more** and its press records read it (§4.9i *Tell me more*,
    TD-4169): `(kind, ref, entry)` — `kind` and `ref` as **Not clear** records them (`entry` and `<repo>#TD-n` as
    `<repo>:TD-n`; `decide` and `<repo>:board:<key>`), `entry` the `<repo>#TD-n` the session would start on, "" for
    a board line that names none — or None where the row asks nothing: a step, a look, mail, a pull request, a
    stopped session."""
    row = e.get("row")
    if row == "ledger":
        if e.get("why") != "decision" or e.get("step") or e.get("look"):
            return None
        name, tid = str(e.get("name") or ""), str(e.get("id") or "")
        return ("entry", f"{name}:{tid}", qid(name, tid)) if ITEM_REF.fullmatch(tid) else None
    if row != "board" or str(e.get("kind") or "").lower() != "decide" or e.get("decided") or e.get("pair"):
        return None
    name, m = str(e.get("repo_name") or ""), board_context(e)
    # the first entry its `Context:` names, whether or not the card starts on that one
    first = next((r for r in (_refs(m, name) if m else ()) if ITEM_REF.fullmatch(r.rpartition("#")[2])), "")
    if first and "#" not in first:
        first = f"{name}#{first}" if name else ""  # a bare id is the board's own repo's (TD-1355)
    return "decide", f"{name}:{e.get('key') or ''}", _norm_qid(first)


def items_n(wants: Mapping[str, Any]) -> int:
    """The items on a card that count for the header's **Start session** (§4.5 screen 12 *Started from the header
    on a card with items*, TD-1338, built by TD-1340): every Decide and Do item but a red PR, a fork's PR or another
    login's, one whose entry another session holds included, and every item *with you in <name>*; an item *answered —
    waiting on <asker>*, in `wants['answered']`, only where no other session holds its entry (`starts`, TD-1843; beside
    a holder it draws its button all the same, TD-1984, but does not count) — an *applying*, *waits until* or
    *handed to <seat>* item never. With one the item's button is the header's; with two or more the header draws
    its own beside them, and its press walks them all. A stopped holder's state row and a stuck row are outside them
    (TD-1468, TD-1497)."""
    n = sum(
        1
        for w in WANTS
        for m in wants.get(w) or ()
        if not (m.get("red") or m.get("fork") or m.get("holder") or m.get("stuck"))
    )
    return n + len(wants.get("with_you") or ()) + sum(1 for m in wants.get("answered") or () if m.get("starts"))


def walk_mine(mine: Iterable[str], wants: Mapping[str, Any]) -> list[str]:
    """*waits on me* on the header's press that walks the card (TD-1340): the same ids but an entry whose item is
    in `wants['answered']` and does not count (`starts`, TD-1843: another session holds its entry, TD-1984), which
    waits on its asker, not the person."""
    gone = {str(m.get("item") or "") for m in wants.get("answered") or () if not m.get("starts")}
    gone |= set(wants.get("hidden") or ())  # an item given way to its outcome (TD-1843)
    return [m for m in mine if m not in gone]


def waits_on_me(mine: Iterable[str], wants: Mapping[str, Any]) -> list[str]:
    """*waits on me* in **Start session**'s id list (§4.5 screen 12 *Started from an item*, TD-1246): the card's
    Decide and Do ledger entries in key order (`card_entries`), then every other Decide and Do item — a board
    line, a mail item, a red PR — by its id, in the card's order."""
    out = list(mine)
    for w in WANTS:
        for m in wants.get(w) or ():
            ref = str(m.get("item") or "")
            if ref and not ITEM_REF.fullmatch(ref) and ref not in out:
                out.append(ref)
    return out


def asked_once(mine: Iterable[str], card: Mapping[str, Any] | None) -> list[str]:
    """*waits on me* as a Start session's prompt says it (§4.4 *The card's status*, TD-1926): an entry whose row
    reads *waiting, then yours* ends *— asked once TD-n closes*, TD-n its first counted id alone, so the session
    reads that it waits; one asked early ends *— asked early; it acts once TD-n closes*, its row's `early_line`
    (TD-2172); every other id as given."""
    rows = [(card or {}).get("top"), *((card or {}).get("rows") or ())]
    then = {str(r["qid"]): r["then_yours"] for r in rows if isinstance(r, Mapping) and r.get("then_yours")}
    # a held build ends *— asked on TD-<design>'s question* (TD-2026)
    held = {str(r["qid"]): str(r["held_by"]) for r in rows if isinstance(r, Mapping) and r.get("held_by")}
    # one asked early ends *— asked early; it acts once TD-n closes* (§4.4 *A question whose entry only waits is
    # asked early*, TD-2172)
    early = {
        str(r["qid"]): str(r.get("early_line") or "")
        for r in rows
        if isinstance(r, Mapping) and r.get("early") and r.get("early_line")
    }
    return [
        f"{m} — asked on {held[m].rpartition('#')[2]}'s question"
        if m in held
        else f"{m} — asked once {then[m][0]} closes"
        if m in then
        else f"{m} — asked early; it acts {early[m]}"
        if m in early
        else m
        for m in mine
    ]


def item_id(e: Mapping[str, Any]) -> str:
    """An attached item's id as `ao card` prints it (§4.7 *`ao card`*, TD-1411): `item_ref`, else *fork PR
    <repo>#<n>* for a fork's PR and *login PR <repo>#<n>* for another login's (its `pr`, so two repos' cannot collide),
    else its row's `id`."""
    if ref := item_ref(e):
        return ref
    if e.get("row") in PR_KINDS:
        return f"{PR_KINDS[e['row']]} {e.get('repo')}#{e.get('pr')}"
    return str(e.get("id") or "")


def _head_words(e: Mapping[str, Any], n: int, *, whole_subject: bool = False) -> str:
    """An item's words as a loose card's head (`whole_subject`: its subject whole, else its text's first `n` words,
    TD-1468) or a mention names it (the first `n` words of its subject, else its text). A question passed up to the
    person with the passer's question is headed by it (`mail.heading`, §4.9b, TD-1846), cut to `n` words."""
    if not e.get("row") and mail_mod.passed_question(e):
        return " ".join(mail_mod.heading(e).split()[:n])
    if whole_subject and e.get("subject"):
        return str(e["subject"])
    return " ".join(str(e.get("subject") or e.get("text") or "").split()[:n])


def _repo_of(e: Mapping[str, Any]) -> str:
    """An attached item's repo (TD-1411): a board line's `repo_name`, a ledger row's `name`, a PR row's `repo`;
    "" for mail."""
    row = e.get("row")
    key = {"board": "repo_name", "ledger": "name", **dict.fromkeys(PR_KINDS, "repo")}.get(str(row or ""))
    return str(e.get(key) or "") if key else ""


def row_key(e: Mapping[str, Any]) -> tuple[str, bool]:
    """A row's key and whether it opens a message page: what `inbox_row.html`'s `row` writes `data-msg` from (a
    ledger row's `row_id`, any other's `id`) and whether it writes `data-page` (mail alone), so a stub names an item
    as its drawn card does with nothing drawn (§4.5 screen 12 *The Queue's own time* item 1, TD-4703)."""
    k = "row_id" if e.get("row") == "ledger" else "id"
    return str(e[k]) if k in e else "", not e.get("row")


templates.env.globals["row_key"] = row_key


def draw_item(m: dict[str, Any]) -> None:
    """`attach`'s item drawn: its `html` and, on an *answered* item that counts, `starts` (`attach`)."""
    if later := m.pop("later", None):
        m.update(later())


def draw_wants(wants: Mapping[str, Any]) -> None:
    """Every item of a card's `wants` drawn (`draw_item`), which `items_n` needs for its `starts`."""
    groups = [wants.get(w) or () for w in (*WANTS, "with_you", "answered")]
    for m in chain(*groups, *(wants.get("read") or {}).values()):
        draw_item(m)


def _rewrite(e: Mapping[str, Any], sec: str, kind: str, with_of: Any) -> tuple[str, str, Any]:
    """An item's want and kind once *with you* and *answered* are read (TD-1281, TD-1316), and its *with you*."""
    want = want_of(e, sec)
    card, ref = str(e.get("on_card") or ""), item_ref(e)
    mine = with_of(card, ref) if with_of is not None and e.get("row") == "ledger" and want in WANTS else None
    if mine:
        return "with_you", "", mine
    if e.get("row") == "ledger" and (e.get("applying") or e.get("answered")) and want in WANTS:
        # a press landing (TD-1508) or an answer acted on (TD-1316): no need of the person
        return "answered", "", None
    if e.get("then_yours") and want in WANTS:
        # *waiting, then yours* (§4.5 screen 12 *A press is never left stranded*, TD-1926): a held entry, a line
        # covering one, or an `ask --lift` on one, whose question waits on open work — grey, never a Decide item
        return "answered", "", None
    if e.get("put_off") and want in WANTS:
        # *you said not yet* (§4.4b *Not yet puts a question or a step off*): in the grey section, counted on no
        # pill, its whole bar drawn (`answered_case` `put_off`)
        return "answered", "", None
    if e.get("early") and want in WANTS:
        # *asked early* (§4.5 screen 12 *A question asked early is no want while its entry waits*, TD-2172): an
        # entry, a line covering only such entries, or an `ask --lift` on one — in the grey section, counted on
        # no pill, its whole Decide bar drawn (`answered_case` `early`)
        return "answered", "", None
    return want, kind, None


def _covered_by_lines(sections: Mapping[str, Any], later: Any) -> tuple[set[str], set[str], set[str]]:
    """`(strip_rows, strip, asked)`: the rows and entries a placed board line stands in for, and those one asks of."""
    # a board line that names an entry is the question itself and is drawn instead of the entry's own block
    # (§4.5 screen 12 *Three verbs*, TD-1355): its answers and default are the ones pressed, and its line decided
    # — and instead of the block of every entry it covers (§4.4 *The card's status*, TD-1364): one named in its
    # `Context:` or `Parts:`, or `Part of` one so named while it carries `decision (paul)` — on every card of the
    # page, not only the line's own (TD-1380). The strip set is read before anything is drawn: every placed Decide
    # or Do board line's covered entries (`covers`, else `line_names`) and the row it is drawn on.
    placed = [(e, sec) for sec in CARD_SECTIONS for e in sections.get(sec) or () if e.get("home") == "queue"] + [
        (e, "needs") for e in later or () if e.get("later_section") == "coming"
    ]
    strip_rows: set[str] = set()
    strip: set[str] = set()
    asked: set[str] = set()
    for e, sec in placed:
        # an open `act` line decided *have a session do it* covers too, whatever its section (TD-1624)
        if e.get("row") == "board" and (want_of(e, sec) in WANTS or session_asks(e)):
            strip_rows.add(str(e.get("on_row") or ""))
            strip |= set(e["covers"]) if "covers" in e else line_names(e)
        # an open undecided line asks its design's question: the design's own *with you* item gives way (TD-2026)
        if e.get("row") == "board" and want_of(e, sec) in WANTS and not e.get("decided"):
            asked |= set(e["covers"]) if "covers" in e else line_names(e)
    return strip_rows, strip, asked


def _lifts_drawn(sections: Mapping[str, Any], later: Any) -> tuple[dict[str, Any], set[tuple[str, str]]]:
    """`(lifts, unreplied)`: each entry's Lift by its question's id, and the unreplied outcomes the Queue draws."""
    # §4.5 screen 12 *A press is never left stranded* (TD-1843): a `blocked` outcome joined by its question's id to the
    # entry row whose `answered.lift` TD-1879 stamped draws that entry's Lift (`lift_reply`), and while it is unreplied
    # the entry's *answered — waiting on <asker>* item gives way to it (*One press, one item*); read, never computed
    every = [e for sec in CARD_SECTIONS for e in sections.get(sec) or ()] + list(later or ())
    lifts = outcome_lifts(every)
    # an outcome the Queue draws, on the card it is drawn on: one in the Inbox alone, or on another card, hides nothing
    unreplied = {
        (str(e.get("on_card") or ""), str(e.get("id") or ""))
        for e in every
        if e.get("home") == "queue" and blocked_unreplied(e)
    }
    return lifts, unreplied


def _explained_entries(every: Iterable[Mapping[str, Any]]) -> dict[str, tuple[Any, str]]:
    """Each explained entry, `(its words, its checkout)` by its `qid` (§4.9i *The card*, TD-4168)."""
    return {
        _norm_qid(f"{e.get('name')}#{e.get('id')}"): (e["explained"], str(e.get("root") or ""))
        for e in every
        if e.get("row") == "ledger" and e.get("explained")
    }


def _explained_entry(e: Mapping[str, Any]) -> str:
    """The `qid` of the entry whose question the row asks, "" for none: a ledger row's own, and for an open board
    line, in a repo that has not moved, the one the explainer counts the line under (`workorders.design_of`, as
    `stage_explain.items_of` reads it), never another entry the line only names."""
    if e.get("row") == "ledger":
        return _norm_qid(f"{e.get('name')}#{e.get('id')}")
    if e.get("row") != "board" or e.get("decided"):
        return ""
    tid = workorders.design_of({"context": board_context(e) or "", "refs": e.get("refs") or ()})
    return _norm_qid(f"{e.get('repo_name')}#{tid}") if tid and e.get("repo_name") else ""


def _explanation(e: Mapping[str, Any], explained: Mapping[str, tuple[Any, str]]) -> dict[str, Any] | None:
    """What a question's card draws of the explainer's words (§4.9i *The card*), or None where it has none."""
    got = explained.get(_explained_entry(e))
    if not got:
        return None
    said, root = got
    pr = said.get("pr")
    url = review_mod.pr_url(root, int(pr)) if str(pr or "").isdigit() else ""
    detail = e.get("detail")
    return {**said, "pr_url": url, "synopsis": e.get("synopsis"), "detail": detail if isinstance(detail, str) else ""}


@dataclass(frozen=True)
class ItemDrawing:
    """An attached item's second step in its two halves (§4.5 screen 12 *The Queue's own time* item 5, TD-4846):
    `gather` is the row its renderer reads, and what the item's fields gain beside the markup; `paint` draws that row
    and reads nothing else. Called, it is `draw_item`'s."""

    gather: Callable[[], tuple[dict[str, Any], dict[str, Any]]]
    drawn: Callable[[Mapping[str, Any], str], Any]
    drawn_as: str

    def paint(self, row: Mapping[str, Any]) -> Any:
        return self.drawn(row, self.drawn_as)

    def __call__(self) -> dict[str, Any]:
        row, extra = self.gather()
        return {"html": self.paint(row), **extra}


@dataclass
class _Attaching:
    """`attach`'s work: what it is handed, what the lines on the page cover, and the answer as it fills."""

    drawn: Any
    start: Any
    with_of: Any
    raw: bool
    strip_rows: set[str]
    strip: set[str]
    asked: set[str]
    lifts: dict[str, Any]
    unreplied: set[tuple[str, str]]
    explained: dict[str, tuple[Any, str]]
    cards: dict[str, dict[str, list[Any]]] = field(default_factory=dict)
    mentioned: dict[str, dict[str, str]] = field(default_factory=dict)
    mentioned_items: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)

    def put(self, e: Mapping[str, Any], sec: str, drawn_as: str, mid: Any, kind: str) -> None:
        """One item onto its card's section, where it is drawn at all."""
        if e.get("row") == "ledger" and e.get("held_by"):
            return  # a held build is no item: its design's question is (TD-2026)
        want, kind, mine = _rewrite(e, sec, kind, self.with_of)
        said = _explanation(e, self.explained) if want == "decide" else None
        e = {k: v for k, v in e.items() if k != "explained"}  # `ao card` prints none where the card draws none
        if said:
            e["explained"] = {"words": said.get("words"), "pr": said.get("pr")}
        card, ref = str(e.get("on_card") or ""), item_ref(e)
        if self._gives_way(e, want, mine, card, ref):
            return
        if not e.get("row") and (lift := self.lifts.get(str(e.get("id") or ""))) and blocked_unreplied(e):
            e = {**e, "lift_reply": lift}
        self._add(e, sec, drawn_as, mid, kind, want, mine, said)

    def _gives_way(self, e: Mapping[str, Any], want: str, mine: Any, card: str, ref: str) -> bool:
        """Whether another item stands in its place."""
        if mine and e.get("go_builds") and set(_refs(f"{e.get('name') or ''}#{e.get('id') or ''}")) & self.asked:
            # a design with a question: its *with you* item gives way to the open undecided line that asks it, the
            # line its question (§4.4 *The design's own with you item gives way*, TD-2026); its row's word stands
            return True
        if gives_way(e, want, {m for c, m in self.unreplied if c == card}):
            # not drawn, out of every count and the walk, its entry out of the walk's own entries (TD-1843)
            self.cards.setdefault(card, {}).setdefault(HIDDEN, []).append(ref)
            return True
        # only the entry's own question goes, its grey *waiting, then yours* and *asked early* too, the line
        # standing in its place (TD-1926, TD-2172): *with you* and *answered* are no question to draw over
        return bool(
            e.get("row") == "ledger"
            and (want in WANTS or (want == "answered" and answered_case(e) in ("then_yours", "early", "put_off")))
            and (str(e.get("on_row") or "") in self.strip_rows or covered_by(e, self.strip))
        )

    def _add(
        self,
        e: Mapping[str, Any],
        sec: str,
        drawn_as: str,
        mid: Any,
        kind: str,
        want: str,
        mine: Any,
        said: Mapping[str, Any] | None,
    ) -> None:
        """The item's fields, drawn later."""
        card, ref = str(e.get("on_card") or ""), item_ref(e)
        # starts no session (TD-1246, TD-1292, TD-1468, TD-1497)
        pr_row = e.get("row") in (*PR_KINDS, "stuck", "notice", *HOLDER_ROWS) or stuck_line(e)
        # an item *answered — waiting on <asker>* draws one too (TD-1843), beside a holder as any item's (TD-1984);
        # it counts only where no other session holds its entry (`starts`, below)
        waiting = want == "answered" and answered_case(e) in ("waiting", "early")
        starting = self.start is not None and (want in (*WANTS, "with_you") or waiting) and not pr_row
        key, page = row_key(e)

        # a question that waits, the one asked early among them: its button is **Tell me more** (§4.9i, TD-4169)
        asks = question_of(e) if want == "decide" or (want == "answered" and answered_case(e) == "early") else None

        def gather() -> tuple[dict[str, Any], dict[str, Any]]:
            go = self.start(card, ref, str(e.get("on_row") or ""), asks[2] if asks else "") if starting else {}
            return (
                # its renderer's `card` mode reads the want, and draws the item's Start session from `start`
                {**e, "want": want, "start": go, **({"with_you": mine} if mine else {})},
                # an *answered — waiting on <asker>* item counts where no other session holds its entry (TD-1843,
                # TD-1984): its button is drawn beside a holder, its count is not
                {"starts": True} if waiting and go and not go.get("held") else {},
            )

        self.cards.setdefault(card, {}).setdefault(sec, []).append(
            {
                "section": sec,
                "id": str(mid or ""),
                "item": ref,
                "key": key,
                "page": page,
                "later": ItemDrawing(gather, self.drawn, drawn_as),
                "kind": kind,
                "want": want,
                **({"explain": said} if said else {}),
                # which grey kind an *answered* item is: the ticket card's block reads it (TD-3494)
                **(
                    {"case": answered_case(e)}
                    if want == "answered" or (sec == "waiting" and (e.get("applying") or e.get("answered")))
                    else {}
                ),
                # on a loose card its first words, the card's head (TD-1468); `_cut_item` drops them from a read
                # with no words
                **({"subject": _head_words(e, 12, whole_subject=True)} if card.startswith(LOOSE) else {}),
                "red": e.get("row") == "red_pr",
                # a board line's own kind, which the grouped steps read (§4.5 screen 12 *The grouped steps*, TD-3497)
                **({"board_kind": str(e.get("kind") or "")} if e.get("row") == "board" else {}),
                # a moved repo's step that is a need now, which they read too (§4.4b *The counts*, TD-4092). A look is
                # none of theirs: it wants *Works* or *Not right* from somebody who looked, and draws no **Done**
                **(
                    {"step": True}
                    if e.get("row") == "ledger"
                    and e.get("moved")
                    and e.get("why") == "yours"
                    and not e.get("look")
                    and not e.get("put_off")
                    and not e.get("early")
                    else {}
                ),
                # a fork's PR or another login's: no Start session, as a red PR's (TD-1292, TD-3151)
                "fork": e.get("row") in ("fork_pr", "login_pr"),
                # the question it asks (`question_of`): what its presses are recorded on (§4.9i, TD-4169)
                **({"question": asks} if asks else {}),
                # a stopped holder's state row: its own controls, no Start session and outside the header's count
                **({"holder": True} if e.get("row") in HOLDER_ROWS else {}),
                # a stuck row drawn as an item of its own: its Open alone, no Start session, outside that count
                # …and a decided line moved there while stuck, drawn as the stuck row (TD-1497 slice 2)
                **({"stuck": True} if e.get("row") == "stuck" or stuck_line(e) else {}),
                "running": sec == "steering",
                # *asked early* (TD-2172): a Waiting card holding one draws its edge amber (`card_edge`)
                **({"early": True} if want == "answered" and answered_case(e) == "early" else {}),
                "on_row": e["on_row"],
                # it carries the director's open mail: the Director chip picks its card (§4.9b, TD-1935)
                **({"director": True} if e.get("director") else {}),
                # the design PR it links, *· design #n* (TD-1531), and its synopsis (TD-1536)
                **({"design_pr": e["design_pr"]} if e.get("design_pr") else {}),
                **({"synopsis": e["synopsis"]} if e.get("synopsis") else {}),
                **({"synopsis_src": e["synopsis_src"]} if e.get("synopsis_src") and not self.raw else {}),
                **({"row": dict(e), "tied": e.get("tied"), "repo": _repo_of(e)} if self.raw else {}),
            }
        )

    def mention(self, e: Mapping[str, Any]) -> None:
        words = _head_words(e, 8)
        for m in e.get("mentions") or ():
            self.mentioned.setdefault(m, {}).setdefault(str(e.get("id") or words), words)
            if self.raw:
                row = str(e.get("row") or "")
                kind = str(e.get("kind") or PR_KINDS.get(row, ""))
                one = {"item": item_id(e), "row_kind": row, "kind": kind, "words": words}
                self.mentioned_items.setdefault(m, {}).setdefault(str(e.get("id") or words), one)


def _placed(sections: Mapping[str, Any], later: Any) -> Iterator[tuple[Mapping[str, Any], str, str, Any, bool]]:
    """Each row `attach` may make an item of, in the order it makes them: `(row, section, drawn as, item id,
    mentions)`, `item id` the one its item carries (`row_id` for *Later*'s ledger rows, `id` for the rest) and
    `mentions` whether the rows it names count it (*mentioned in n items*)."""
    for e in later or ():
        if e.get("later_section") == "later":
            yield e, "needs", "later", e.get("row_id"), False
    for sec in CARD_SECTIONS:
        for e in sections.get(sec) or ():
            if e.get("home") == "queue":
                yield e, sec, sec, e.get("id"), True
        if sec == "needs":
            for e in later or ():
                if e.get("later_section") == "coming":
                    # a line not yet due names its covered rows on other cards as a due one does (TD-1380)
                    yield e, "needs", "coming", e.get("id"), True


def row_cards(sections: Mapping[str, Any], later: Any) -> Iterator[str]:
    """The card each row that may be an item names (`on_card`), a loose card among them, which only the rows name."""
    return (str(e.get("on_card") or "") for e, *_ in _placed(sections, later))


def attach(
    sections: Mapping[str, Any],
    drawn: Any,
    later: Any = (),
    start: Any = None,
    with_of: Any = None,
    raw: bool = False,
    wanted: Collection[str] | None = None,
) -> dict[str, Any]:
    """The Inbox's rows the Queue draws (`home: queue`, §4.5 screen 6 *Where a row is drawn*), by the card each
    is attached to and the card's section it is in (§4.5 screen 12 *What is attached to a card*, TD-828):
    `cards`, each card's `{section: [item]}`, every item `{section, id, item, key, page, later, kind, on_row}` with
    `item` its id (`item_ref`), `key` and `page` its row's (`row_key`) and `later` what draws it, in the Inbox's order.
    **No item is drawn here** (§4.5 screen 12 *The Queue's own time* item 1, TD-4703): `draw_item` gives it its `html`,
    the row by the Inbox's own renderer (`drawn(e, section)`), and reads its Start session;
    and `mentioned`, on each row an item names beside its own, `{item id: its first words}` — one per item however
    often it is drawn, so the row's one phrase counts items (*mentioned in n items*, TD-915). The snoozed list is
    the Inbox's alone: no Snooze on the Queue. `later` is `split_later`'s rows, all under *Needs you* whatever their
    `Due:`: a ledger row the person's, drawn first, and a board line not yet due after the questions, drawn with
    its due date. `start(card id, item id, on_row, asked)` is a Decide or Do item's `item_start`, `on_row` the entry
    the item is tied to (`item_home`'s) and `asked` the entry its question is about (`question_of`, TD-4169), which
    its renderer draws as the item's own **Start session** or **Tell me more** (TD-1246; on a kept card it starts on
    `on_row`, TD-1618); without it no item draws one. `with_of(card id, ref)` names the person's
    own session holding a ledger item's entry on its card, where one does: the item's want is then `with_you`, no
    kind, drawn *with you in <name>* with its Open session (§4.5 screen 12 *Three wants*, TD-1281). Else a ledger item
    whose `later` row carries `answered` — a held entry whose question the person answered (TD-1316) — is the want
    `answered`, no kind and no Start session, drawn *answered — waiting on <asker>* beside *with you*.

    With `raw` (`ao card`'s read, §4.7, TD-1411) each item also carries `row`, the Inbox row it was drawn from,
    `tied`, that row's (`item_home`'s), and `repo` (`_repo_of`), and the answer also carries `mentioned_items`,
    `{row qid: [{item, row_kind, kind, words}]}` — one per item as `mentioned` holds one, in `attach`'s order:
    `item` the naming item's `item_id`, `row_kind` its row's `row` ("" for mail), `kind` its row's `kind`, else
    *red PR* or *fork PR*, and `words` its first eight words. The page's call passes no `raw`.

    With `wanted`, a set of card ids, only a row whose `on_card` is one of them is made an item (§4.5 *The card page's
    own time*, TD-4833); what one row decides about another — what a line covers, an entry's Lift, its explanation,
    what mentions a row — is still read from every row."""
    every = [*(e for sec in CARD_SECTIONS for e in sections.get(sec) or ()), *(later or ())]
    at = _Attaching(
        drawn,
        start,
        with_of,
        raw,
        *_covered_by_lines(sections, later),
        *_lifts_drawn(sections, later),
        _explained_entries(every),
    )
    for e, sec, drawn_as, mid, mentions in _placed(sections, later):
        if wanted is None or str(e.get("on_card") or "") in wanted:
            at.put(e, sec, drawn_as, mid, _item_kind(e, sec))
        if mentions:
            at.mention(e)
    if raw:
        return {
            "cards": at.cards,
            "mentioned": at.mentioned,
            "mentioned_items": {k: list(v.values()) for k, v in at.mentioned_items.items()},
        }
    return {"cards": at.cards, "mentioned": at.mentioned}


def card_wants(got: Mapping[str, list[Any]] | None, top: str, one_repo: bool) -> dict[str, Any]:
    """A card's attached items as its three wants draw them (§4.5 screen 12 *Three wants*): `decide` and `do`,
    each item in the Inbox's order; `read`, `{line: [item]}` for each of `READ_LINES` with any; `with_you`, the
    person's entries their own session holds, no want and in no count (TD-1281); `answered`, the held entries whose
    question the person answered, likewise (TD-1316); and `n`, the counts — `decide`,
    `do` (the pill's, a red PR in it) and `read`. Each item carries `on` — the row it is about, written as the page
    writes ids, where that is not the top entry (*on TD-n*, a link to the row). `director` is whether any Decide,
    Do or Read item carries the director's open mail (`mark_director`), which the Director chip picks (TD-1935)."""
    out: dict[str, Any] = {"decide": [], "do": [], "read": {}, "with_you": [], "answered": []}
    # the entries whose *answered* item gave way to its `blocked` outcome (TD-1843): drawn nowhere, kept for the walk
    out["hidden"] = [str(r) for r in (got or {}).get(HIDDEN) or () if r]
    for sec in CARD_SECTIONS:
        for m in (got or {}).get(sec) or ():
            on = str(m.get("on_row") or "")
            m = {**m, "on": "" if m.get("on_row") == top else entryid.show(on, one_repo=one_repo)}
            want = m.get("want") or want_of({}, sec)
            if want == "read":  # a `watch` or `fyi` board line the Inbox counts is fyi on a card
                out["read"].setdefault(sec if sec in READ_LINES else "fyi", []).append(m)
            else:
                out[want].append(m)
    early = sum(1 for m in out["answered"] if m.get("early"))
    # the card carries an open mail from the director seat, which the Director chip picks (§4.9b, TD-1935)
    out["director"] = any(m.get("director") for m in [*out["decide"], *out["do"], *chain(*out["read"].values())])
    out["n"] = {
        "decide": len(out["decide"]),
        "do": len(out["do"]),
        "read": sum(len(v) for v in out["read"].values()),
        # the items asked early (TD-2172), on no pill, where any: a Waiting card's edge reads them (`card_edge`)
        **({"early": early} if early else {}),
    }
    return out


# what `card_view` keeps of a mail item's row, a ledger row's `answered` and a queue row's `answered` where it
# serves no mail's words (`ao card` under a pane, §4.7, TD-1411): ids, kinds, names and times, never the words
NOT_MAIL = CARD_NOT_MAIL  # a stuck row's words are the home's, not mail's
MAIL_KEEP = ("id", "kind", "from", "from_name", "at")
HELD_ANSWERED_KEEP = ("asker", "name", "kind", "age", "days", "mid", "until", "board")
ROW_ANSWERED_KEEP = ("mid", "asker", "name", "kind", "until", "closed_at")


def _keep(d: Any, keys: tuple[str, ...]) -> Any:
    return {k: d[k] for k in keys if k in d} if isinstance(d, Mapping) else d


def _cut_row(r: Mapping[str, Any]) -> dict[str, Any]:
    """A card's row (or top) with no mail's words: its `answered` cut to `ROW_ANSWERED_KEEP`, and each `mentioned`
    item a message names it in without its words."""
    out = dict(r)
    if out.get("answered"):
        out["answered"] = _keep(out["answered"], ROW_ANSWERED_KEEP)
    out["mentioned"] = [_cut_mention(m) for m in out.get("mentioned") or ()]
    return out


def _cut_mention(m: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in m.items() if k != "words"} if m.get("row_kind") not in NOT_MAIL else dict(m)


def _cut_item(m: Mapping[str, Any]) -> dict[str, Any]:
    """An attached item with no mail's words: a mail row cut to `MAIL_KEEP`, a ledger row's `answered` to
    `HELD_ANSWERED_KEEP`; a board line, a ledger row and a PR row otherwise whole (the repos' files and the
    forge's)."""
    out = {k: v for k, v in m.items() if k != "subject"}
    row = out.get("row")
    if isinstance(row, Mapping):
        if row.get("row") not in NOT_MAIL:
            # a state row's stuck lines are the home's words, never mail's (TD-1497 slice 3): kept as a stuck row is
            # …and so are a stuck handed entry's (slice 4)
            out["row"] = _keep(row, (*MAIL_KEEP, "stuck_lines", "stuck", "handed_row"))
        elif row.get("answered"):
            out["row"] = {**row, "answered": _keep(row["answered"], HELD_ANSWERED_KEEP)}
    return out


def _other_spellings(index: Mapping[str, Any], id: str) -> list[str]:
    """The qids of the open cards' entries `id` names by another of its repo's names (`TD-4` for `SL-004`, `SL-3` for
    `TD-003`; §4.4 *An entry's id carries its repo's short name*): the same number, under a prefix of the card's repo,
    in the repo `id` names or, bare, in any."""
    if not (m := entryid.REF_RE.fullmatch(id.strip())):
        return []
    want, tid = str(m["repo"] or "").rpartition("/")[2].casefold(), m["id"]
    found = set()
    for k, v in index.items():
        repo, _, held = k.partition("#")
        if not held or ":" in repo or (want and repo.rpartition("/")[2].casefold() != want):
            continue
        # `held` is a card's, so its prefix is one its repo lists, known here or not
        if entryid.same(held, tid, (*entryid.prefixes_of(repo), entryid.prefix_of(held))):
            found.add(v[1])
    return sorted(found)


def _card_key(index: Mapping[str, Any], id: str) -> tuple[str, dict[str, Any] | None]:
    """`card_index`'s key for `id` as written, and the answer where it names two repos' entries."""
    key = (_refs(id) or [id])[0]
    if key not in index and len(named := _other_spellings(index, str(id))) > 0:
        if len(named) > 1:
            return key, {"ambiguous": [(_refs(x) or [x])[0] for x in named]}
        key = (_refs(named[0]) or named)[0]  # a card's id as written, the index's at the ledger's width
    return key, None


def _no_open_card(q: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    """What `card_view` says of a `key` no open card holds: two repos' bare id, a completed card, or nothing."""
    if "#" not in key:
        held = sorted(
            {
                got[0]
                for c in q.get("cards") or ()
                if isinstance(c, Mapping) and c.get("top")
                for r in [c["top"], *(c.get("rows") or ())]
                if (got := _refs(str(r.get("qid") or ""))) and "#" in got[0] and got[0].partition("#")[2] == key
            }
        )
        return {"ambiguous": held} if len(held) > 1 else None
    for c in q.get("completed") or ():
        for e in (c.get("entries") or ()) if isinstance(c, Mapping) else ():
            if isinstance(e, Mapping) and (_refs(str(e.get("qid") or "")) or [""])[0] == key:
                return {
                    "completed": {
                        "closed": e.get("closed") or c.get("closed"),
                        "pr": e.get("pr") if e.get("pr") is not None else c.get("pr"),
                    }
                }
    return None


def _card_and_wants(shaped: Mapping[str, Any], items: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The shaped card as `ao card` answers it: rows with what mentions them, items with no markup."""

    def row(r: Mapping[str, Any]) -> dict[str, Any]:
        return {**r, "mentioned": list(items.get(str(r.get("qid") or "")) or ())}

    card = {k: v for k, v in shaped.items() if k not in ("lines", "wants")}
    card["top"] = row(card["top"])
    card["rows"] = [row(r) for r in card.get("rows") or ()]

    def item(x: Mapping[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in x.items() if k not in ("html", "key", "page")}
        r = out.get("row")
        out["item"] = item_id(r) if isinstance(r, Mapping) else str(out.get("item") or "")
        return out

    w = shaped["wants"]
    wants = {
        **w,
        **{g: [item(x) for x in w.get(g) or ()] for g in (*WANTS, "with_you", "answered")},
        "read": {line: [item(x) for x in xs] for line, xs in (w.get("read") or {}).items()},
    }
    return card, wants


def _without_words(
    card: dict[str, Any], wants: dict[str, Any], mentioned: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The three with no mail's words in them."""
    card["top"] = _cut_row(card["top"])
    card["rows"] = [_cut_row(r) for r in card["rows"]]
    wants = {
        **wants,
        **{g: [_cut_item(x) for x in wants[g]] for g in (*WANTS, "with_you", "answered")},
        "read": {line: [_cut_item(x) for x in xs] for line, xs in wants["read"].items()},
    }
    mentioned = {k: [_cut_mention(x) for x in v] for k, v in mentioned.items()}
    return card, wants, mentioned


def card_view(
    queue: Mapping[str, Any] | None,
    mail: Mapping[str, Any] | None,
    id: str,
    now: datetime,
    fleet: Iterable[Mapping[str, Any]] | None,
    *,
    words: bool,
) -> dict[str, Any] | None:
    """One Queue card whole, cut from the page's own view (§4.7 *`ao card`*, §4.4 *One owner*, TD-1411):
    `{card, wants, mentioned, mail, at}` for the open card holding `id` — any entry it holds, its top or a row,
    open or archived, as `card_index` reads it (`<repo>#TD-n`, a bare `TD-n` one repo alone holds, an origin path).
    `mail` is `attach`'s answer with `raw`. `card` is `queue_view`'s shaped card but its `lines` and `wants`, each
    row's `mentioned` the row's `mentioned_items`; `wants` its `card_wants`, each item's `item` its `item_id`, its
    `row` in place of its `html`; `mentioned` the card's rows' `mentioned_items`; `at` the reading's. None where no
    open card holds `id`; `{ambiguous: [...]}` for a bare `TD-n` two repos' open cards hold; `{completed: {closed,
    pr}}` for a `<repo>#TD-n` on a completed card. With `words=False` no mail's words are in it (`_cut_item`,
    `_cut_row`, `_cut_mention`) and `mail` reads `ids`, else `full`."""
    q = queue or {}
    index = card_index(q)
    key, two = _card_key(index, str(id))
    if two:
        return two
    if key not in index:
        return _no_open_card(q, key)
    cid = index[key][0]
    m = mail or {}
    view = queue_view(q, now, m, None, fleet, only=(cid,))
    shaped = next((c for g in ("in_progress", "waiting", "up_next") for c in view[g] if str(c["id"]) == cid), None)
    if shaped is None:  # a card in no group the page draws: the page shows none, so neither does this
        return None
    items = m.get("mentioned_items") or {}

    card, wants = _card_and_wants(shaped, items)
    qids = [str(r.get("qid") or "") for r in (card["top"], *card["rows"])]
    mentioned = {k: list(items[k]) for k in qids if k in items}
    if not words:
        card, wants, mentioned = _without_words(card, wants, mentioned)
    return {"card": card, "wants": wants, "mentioned": mentioned, "mail": "full" if words else "ids", "at": q.get("at")}


def _item_kind(e: Mapping[str, Any], sec: str) -> str:
    """An attached item's kind: its want where that is Decide or Do — *stuck* for a stuck row (§4.7, TD-1497) —; ''
    for what waits on nobody (Read)."""
    want = want_of(e, sec)
    if want in WANTS and (e.get("row") == "stuck" or stuck_line(e)):
        return "stuck"
    return want if want in WANTS else ""


def _find_text(rows: list[Mapping[str, Any]]) -> str:
    """What the find box matches on a card or a completed line: each id, written whole and bare, and each
    title, lower-cased."""
    bits: list[str] = []
    for r in rows:
        q = str(r.get("qid") or r.get("show") or "")
        bits += [q, *(x for ref in _refs(q) for x in (ref, ref.rpartition("#")[2])), str(r.get("title") or "")]
    return " ".join(bits).lower()


def _line_find(rows: list[Mapping[str, Any]]) -> str:
    """A completed line's find text: `_find_text`'s, each id and each word written once (§4.5 screen 12 *Recently
    completed*, TD-3331) — a line's top entry is its card's id and title again, and a bare id its own whole form."""
    return " ".join(dict.fromkeys(_find_text(rows).split()))


def _finds(w: str, text: str) -> bool:
    """A find word in a card's or line's find text: an id word a whole token of it (`findrule.in_tokens`) — `TD-7`
    never finds TD-70 — and a title's words as written, anywhere."""
    if findrule.is_id_word(w):
        return findrule.in_tokens(w, text)
    return w in text


_find_word = findrule.find_word  # a find word as `_find_text` writes it


same_td = entryid.same  # two ids one entry, by number (`TD-9` and a card's `TD-009`), else as written


def is_beside(name: Any) -> bool:
    """`name` is a `with-td-` name, the person's own session beside another holder (§4.5 screen 12)."""
    return bool(entryid.beside_id(str(name or "").lower(), entryid.all_prefixes()))


def beside_td(name: Any, ref: Any) -> bool:
    """`name` is a `with-td-` name on `ref`, its digits compared through `same_td` as `TD-<digits>`
    (so `with-td-1` never meets `TD-12`, and `with-td-012` is `TD-12`)."""
    ref = str(ref or "")
    names = (entryid.prefix_of(ref),) if entryid.is_id(ref) else entryid.PREFIXES
    tid = entryid.beside_id(str(name or "").lower(), names)
    return bool(tid) and same_td(tid, ref)


def started_on(name: Any, lane: Iterable[Any]) -> str:
    """The entry a session being started is on (§4.4 *A start under way is drawn on every page*, TD-3523): the first
    `TD-n` of its lane, else the one its `td-<n>` or `with-td-` name names, else none."""
    for ref in lane:
        if entryid.is_id(str(ref)):
            return str(ref)
    low = str(name or "").lower()
    names = entryid.all_prefixes()
    return entryid.beside_id(low, names) or entryid.named_id(low, names)


def claim_on(s: Mapping[str, Any], ref: str) -> Mapping[str, Any] | None:
    """The record's live claim on `ref` (`same_td`, so `TD-9` meets `TD-009`), or None."""
    return next(
        (
            p
            for p in s.get("progress") or ()
            if isinstance(p, Mapping) and same_td(p.get("ref"), ref) and p.get("status") == "claimed"
        ),
        None,
    )


def _entry_key(ref: str, prefixes: Collection[str]) -> tuple[str, Any]:
    """What `same_td` compares of `ref`: two refs are one entry exactly where their keys are equal."""
    if not entryid.is_id(ref):
        return "", ref
    prefix = entryid.prefix_of(ref)
    return ("#", entryid.number(ref)) if prefix in prefixes else (prefix, entryid.number(ref))


class Sessions:
    """The live records by repo and entry, made once a request: each session under every entry it holds by a claim,
    its name (`td-<n>`) or its lane, and each repo's `with-` names, which `beside_td` reads. `card_session` looks a
    card's sessions up here (§4.5 screen 12 *The Queue's own time* item 1, TD-4703)."""

    def __init__(self, fleet: Iterable[Mapping[str, Any]] | None) -> None:
        self._prefixes = frozenset(entryid.all_prefixes())
        self._live: list[Mapping[str, Any]] = []
        self.claims: dict[tuple[str, tuple[str, Any]], list[int]] = {}
        self.names: dict[tuple[str, tuple[str, Any]], list[int]] = {}
        self.lanes: dict[tuple[str, tuple[str, Any]], list[int]] = {}
        self.withs: dict[str, list[int]] = {}
        for s in fleet or ():
            if is_ended(s) or not s.get("repo"):
                continue
            i = len(self._live)
            self._live.append(s)
            repo = Path(str(s["repo"])).name
            name = str(s.get("name") or "")
            self._under(self.names, repo, name.upper(), i)
            for p in s.get("progress") or ():
                if isinstance(p, Mapping) and p.get("status") == "claimed":
                    self._under(self.claims, repo, str(p.get("ref") or ""), i)
            for ref in s.get("lane") or ():
                self._under(self.lanes, repo, str(ref or ""), i)
            if name.lower().startswith("with-"):
                self.withs.setdefault(repo, []).append(i)

    def _under(self, index: dict[Any, list[int]], repo: str, ref: str, i: int) -> None:
        got = index.setdefault((repo, _entry_key(ref, self._prefixes)), [])
        if not got or got[-1] != i:
            got.append(i)

    def get(self, index: Mapping[Any, list[int]], q: str) -> list[Mapping[str, Any]]:
        """The records `index` holds under `<repo>#<ref>`, in the fleet's order."""
        repo, _, ref = q.partition("#")
        return [self._live[i] for i in index.get((repo, _entry_key(ref, self._prefixes)), ())]

    def beside(self, q: str) -> list[Mapping[str, Any]]:
        repo, _, ref = q.partition("#")
        return [s for i in self.withs.get(repo, ()) if beside_td((s := self._live[i]).get("name"), ref)]


Fleet = Iterable[Mapping[str, Any]] | Sessions | None


def as_sessions(fleet: Fleet) -> Sessions:
    return fleet if isinstance(fleet, Sessions) else Sessions(fleet)


def card_session(card: Mapping[str, Any], fleet: Fleet, on: str = "") -> dict[str, Any]:
    """Who a card's **Start session** meets (§4.5a *Queue card: Start session / Open session*, TD-912), one answer
    the button and `/api/ledger/start` both read: `start`, the reading's entry to start on; `own`, the person's
    own session (`unattended: false`) holding any of the card's open entries — the one holding `start`, else the
    first by id — whose Focus the press opens; `other`, while none of the person's is on the card, the holder of
    `start` as a small dict (`id`, `name`, its claim's `branch`, `pr` and `review_pr`, the record's `git_branch`):
    the first live record by id whose claim holds it, else the live session named `td-<n>` — `{}` with none. It
    hides no button: a press beside it starts the person's own session beside it (§4.5 screen 12 *Beside another
    holder*, TD-1984), and the prompt's holder sentence reads it. A session holds an entry by its claim, or by the
    name `td-<n>` in the entry's repo before the tick derives the claim (TD-678); the person's own live session
    named `with-td-<n>` or `with-td-<n>-<k>` (`beside_td`) also counts as theirs there — the button's marker alone,
    never a holder. `on` is the entry an item's press starts on where that is not `start` (§4.5 screen 12 *Started
    from an item*, TD-1246): the holder rules read it in `start`'s place, so `other` is its holder and `own` the one
    holding it first.

    A card with no `start` is a **completed card** (§4.5 screen 12 *Three verbs: An item on a kept card*, TD-1618):
    the `queue` reading's or `_kept_card`'s, whose `ids` are the archived entries a session may hold. There `own`
    also counts the person's own live session of the entry's repo whose `lane` names one of them (by `same_td`, a
    lane's refs being bare) — the button's marker alone: `other` stays claims and names, and the lane of an
    unattended session marks nothing."""
    start = str(card.get("start") or "")
    kept = not start
    if kept:
        rows = [{"qid": str(q)} for q in card.get("ids") or ()]
    else:
        rows = [
            r for r in [card.get("top"), *(card.get("rows") or [])] if isinstance(r, Mapping) and not r.get("archived")
        ]
    sessions = as_sessions(fleet)

    def mine(ss: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        return sorted((s for s in ss if not s.get("unattended")), key=lambda s: str(s.get("id")))

    def marks(q: str) -> list[Mapping[str, Any]]:  # the sessions that count as the person's on `q`, and others
        return [
            *sessions.get(sessions.claims, q),
            *sessions.get(sessions.names, q),
            *sessions.beside(q),  # the person's own `with-td-` session: the button's marker
            *(sessions.get(sessions.lanes, q) if kept else ()),  # a kept card's: the person's own session's lane
        ]

    def holder(q: str) -> dict[str, Any]:  # the first claimer by id, else the live `td-<n>`
        claimers = sorted(sessions.get(sessions.claims, q), key=lambda s: str(s.get("id")))
        s = next(iter(claimers or sessions.get(sessions.names, q)), None)
        if s is None:
            return {}
        p = claim_on(s, q.partition("#")[2]) or {}
        git = s.get("git") if isinstance(s.get("git"), Mapping) else {}
        return {
            "id": str(s.get("id") or ""),
            "name": str(s.get("name") or s.get("id") or ""),
            "branch": str(p.get("branch") or ""),
            "pr": p.get("pr") or None,
            "review_pr": p.get("review_pr") or None,
            "git_branch": str(git.get("branch") or ""),
        }

    on = on or start
    own = mine(marks(on)) if on else []
    own = own or mine(s for r in rows for s in marks(str(r.get("qid") or "")))
    return {
        "start": start,
        "own": str(own[0]["id"]) if own else "",
        "other": holder(on) if on and not own else {},
    }


def _norm_qid(q: Any) -> str:
    """A `<repo>#TD-n` as a `qid`, padded (`TD-3` and `TD-003` one entry); anything else as written."""
    name, _, tid = str(q or "").partition("#")
    return qid(name, tid) if entryid.ID_RE.fullmatch(tid) else str(q or "")


def item_start(
    card: Mapping[str, Any], item: str, fleet: Fleet, on_row: str = "", asked: str = "", opened: Container[str] = ()
) -> dict[str, Any]:
    """What an item's **Start session** / **Open session** on a card sends and reads (§4.5 screen 12 *Started from
    an item*, TD-1246): `{item, repo, ref, card, own}` — the entry it starts on (a ledger item's own where it is one
    of the card's Decide or Do entries, any other item the card's `start`) and the person's own session the press
    opens, and `held`, the name of another session holding that entry while none of the person's is on the card
    (`card_session`'s `other`), beside which the press starts (§4.5 screen 12 *Beside another holder*, TD-1984) —
    or `{}` where it draws no button: a red PR or a ledger item the road would refuse. On a **completed card** (one
    with no `start`: a kept card, §4.5 screen 12 *Three verbs: An item on a kept card*, TD-1618) the item starts on
    `on_row`, the archived entry it is tied to, which must be one of the card's `ids`; a loose card draws none.

    **Tell me more** (§4.9i, TD-4169): `asked`, the `<repo>#TD-n` the item's question is about (`question_of`), is
    where it starts, whatever the card's `start`, where it is one of `opened`, the open entries of the page's cards —
    an archived entry has no gate to lift, so its item keeps **Start session** — and `tell` says so."""
    if not item or re.fullmatch(r"[\w.-]+#\d+", item):  # a red PR draws none
        return {}
    tell = bool(asked) and asked in opened
    if tell:
        on = asked
    elif not card.get("start"):  # a completed card: the archived entry the item is tied to
        cid = str(card.get("id") or "")
        ids = {_norm_qid(q) for q in card.get("ids") or ()}
        if not cid or cid.startswith(LOOSE) or not on_row or _norm_qid(on_row) not in ids:
            return {}
        on = on_row
    else:
        on = str(card["start"])
        if ITEM_REF.fullmatch(item):
            if item not in card_entries(card)[0] and item != on:
                return {}
            on = item
    met = card_session(card, fleet, on=on)
    repo, _, ref = on.partition("#")
    return {
        **({"tell": True} if tell else {}),
        "item": item,
        "repo": repo,
        "ref": ref,
        "card": str(card.get("id") or ""),
        "own": met["own"],
        # another session holds the entry it starts on: the button is drawn all the same and its press starts
        # beside that holder (TD-1984); read by the answered item's count (`starts`) alone
        "held": str(met["other"].get("name") or ""),
    }


def _mail_status(status: str, wants: Mapping[str, Any]) -> str:
    """The mail's part of a card's status (§4.4 *The card's status*: *needs you* > *steer* > the ledger's): a
    Decide or Do item — a question, a paused `steer`, a board line due or not, the person's ledger row, a red PR —
    but a running `steer`, which is Decide and leaves the status *steer* (§4.5 screen 12 *Three wants*)."""
    items = [*(wants.get("decide") or ()), *(wants.get("do") or ())]
    if status == "needs you" or any(not m.get("running") for m in items):
        return "needs you"
    return "steer" if any(m.get("running") for m in items) else status


def card_edge(group: str, status: str, wants: Mapping[str, Any]) -> str:
    """A card's 4 px left edge (§4.5 screen 12 *A card*, TD-915), in this order: `needs` (amber) for any Decide or
    Do item — or a *needs you* status, the same need read from the ledger — or a Waiting card holding an item asked
    early, which the person is in (§4.5 screen 12 *A question asked early is no want while its entry waits*,
    TD-2172), else `waiting` (teal) on a Waiting card, else `working` (green) In progress, else `ended` (grey)."""
    n = wants.get("n") or {}
    if n.get("decide") or n.get("do") or status == "needs you" or (group == "waiting" and n.get("early")):
        return "needs"
    return {"waiting": "waiting", "in_progress": "working"}.get(group, "ended")


def branch(r: Mapping[str, Any]) -> str:
    """A row's colour in the card's tree (§4.5 screen 12 *A card*, TD-915): `done` (green) an archived row,
    `needs` (amber) the person's — *yours to do*, *your decision* — `waiting` (teal) one that
    waits — *waits until*, *waits on an event*, *waiting* (TD-1130), *settling*, *waiting, then yours* (TD-1926: it
    keeps its `needs`, which no test of need reads) — else `open` (grey), *with you in <name>* among them (TD-1281)."""
    state = str(r.get("state") or "")
    if r.get("archived"):
        return "done"
    if r.get("held_by"):  # *waits on TD-n's question*, read before its `needs` (TD-2026)
        return "waiting"
    if r.get("needs") and not (
        r.get("with_you") or r.get("answered") or r.get("then_yours") or r.get("early") or r.get("put_off")
    ):
        return "needs"
    if (
        state.startswith("waits ")
        or state in ("waiting", "settling")
        or any(r.get(k) for k in ("then_yours", "early", "put_off"))
    ):
        return "waiting"  # *asked early* too: teal, its need no test reads (TD-2184)
    return "open"


def _seg(r: Mapping[str, Any]) -> dict[str, str]:
    """A part's segment in its parent's meter: `branch()`'s colour, and its id and state word in its title, so
    *in review* keeps its word in a grey segment (§4.5 screen 12 *A card*, TD-1131)."""
    word = (
        ""
        # its own word: *waiting, then yours*, *asked early* (TD-2184), a held build's *waits on TD-n's question*
        if any(r.get(k) for k in ("with_you", "answered", "then_yours", "early", "held_by", "put_off"))
        else {"owner": "yours to do", "decision": "your decision"}.get(str(r.get("needs") or ""), "")
    )
    return {"b": branch(r), "title": f"{r.get('show') or r.get('qid')}: {word or r.get('state') or 'open'}"}


def meter(parts: list[Mapping[str, Any]]) -> dict[str, Any] | None:
    """A parent's parts meter (§4.5 screen 12 *A card*, TD-1131): one segment per part and *d/n*, `d` the
    archived; a parent with no part on the card has none."""
    if not parts:
        return None
    return {"segs": [_seg(p) for p in parts], "d": sum(1 for p in parts if p.get("archived")), "n": len(parts)}


def _finished(r: Mapping[str, Any], kids: Mapping[str, list[dict[str, Any]]], up: frozenset[int] = frozenset()) -> bool:
    """Archived, and every part of it too; a `parent` cycle reads as not finished, so it is drawn, never lost."""
    if id(r) in up or not r.get("archived"):
        return False
    return all(_finished(k, kids, up | {id(r)}) for k in kids.get(str(r.get("qid") or "")) or ())


def _fold(folded: list[dict[str, Any]], depth: int, rails: list[str], loose: bool, of: str) -> dict[str, Any]:
    """The *✓ n done* line over the finished rows of `folded`."""
    rs = [r for ln in folded for r in (ln["fold"] if "fold" in ln else [ln["row"]])]  # all of it is done
    return {"fold": rs, "n": len(rs), "depth": depth, "rails": rails, "loose": loose, "of": of}


@dataclass
class _Placing:
    """`_tree`'s walk: each parent's parts, and the rows already placed."""

    kids: dict[str, list[dict[str, Any]]]
    seen: set[int] = field(default_factory=set)

    def place(self, r: dict[str, Any], up: list[str], spine: bool, into: list[dict[str, Any]], depth: int) -> None:
        """`r` and its parts, into `into`: the row, then its finished parts' fold, then its open parts."""
        self.seen.add(id(r))
        r["depth"] = depth
        r["rails"] = [*up, branch(r)] if spine else [*up, ""]
        r["meter"] = meter(self.kids.get(str(r.get("qid") or "")) or [])
        into.append({"row": r})
        if r.get("qid"):  # `kids[""]` is the loose rows, never a row's parts
            self.hang(str(r["qid"]), r["rails"], into, depth + 1)

    def hang(self, q: str, up: list[str], into: list[dict[str, Any]], depth: int) -> None:
        ks = [k for k in self.kids.get(q) or () if id(k) not in self.seen]
        done = [k for k in ks if _finished(k, self.kids)]
        if done:
            folded: list[dict[str, Any]] = []
            for k in done:
                self.place(k, up, True, folded, depth)
            into.append(_fold(folded, depth, [*up, "done"], False, q))
        for k in ks:
            if id(k) not in self.seen:
                self.place(k, up, True, into, depth)


def _tree(rows: list[dict[str, Any]], top: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows as the card draws them (§4.4 *Rows*, §4.5 screen 12 *A card*; TD-1131): indented by *part of*
    alone, each row under its `parent` in the reading's order, which is the drawn order. A part hangs on its
    parent's **spine**: `rails`, one entry per level down to its own — an ancestor's branch where that ancestor is
    a part, "" where it is a loose row (no rule) — so the 2 px rule down a level runs unbroken past the deeper
    rows under it, and a loose row draws none. **Finished parts fold** — an archived part whose own parts are all
    archived — to one `fold` line first on the parent's spine, *✓ n done*; a parent never folds while a part of it
    is open (it is a done group head); finished loose rows fold to one line at the card's end. Each parent, and
    `top` when it is one, gains its `meter`. Returns the lines: `{"row": r}` or `{"fold": [rows], "n", "depth",
    "rails", "loose", "of"}` (`of` the parent's `qid`, "" for the loose rows' fold: with the card's id, the fold's key
    for the page's fold memory, TD-1315); a folded row keeps its `rails` for when the fold opens."""
    on = {str(r.get("qid") or "") for r in rows} | {str(top.get("qid") or "")}
    kids: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        p = str(r.get("parent") or "")
        kids.setdefault(p if p in on else "", []).append(r)  # a parent not on the card: a loose row
    top["meter"] = meter(kids.get(str(top.get("qid") or "")) or [])

    out: list[dict[str, Any]] = []
    walk = _Placing(kids)
    walk.hang(str(top.get("qid") or ""), [], out, 1)
    loose = [r for r in kids.get("") or () if id(r) not in walk.seen]
    ends: list[dict[str, Any]] = []
    for r in loose:
        if id(r) not in walk.seen:
            walk.place(r, [], False, ends if _finished(r, kids) else out, 1)
    for r in rows:  # a cycle of `parent` lines no walk reached: loose, never lost
        if id(r) not in walk.seen:
            walk.place(r, [], False, out, 1)
    if ends:
        out.append(_fold(ends, 1, [], True, ""))
    return out


def green_words(g: Mapping[str, Any], subject: bool = False) -> str:
    """`green_said`'s words, plain."""
    return said_text(green_said(g, subject))


def green_said(g: Mapping[str, Any], subject: bool = False) -> list[str | dict[str, str]]:
    """The newest green commit's words (§4.5a *Inbox row: promote*, *promote line*; TD-2406): *passed precheck:
    `<sha7>` <age>, n behind main* on the Inbox row, and with `subject` the Queue line's *passed precheck: `<sha7>`
    <subject> · <age>, m behind main*. `behind` is the reading's place of the commit in `pending`, from 0.
    As `parts` (TD-3364)."""
    head = f"passed precheck: {g.get('sha7') or str(g.get('sha') or '')[:7]}"
    if subject and g.get("subject"):
        head += f" {g['subject']}"
    n = g.get("behind")
    tail = f"{n} behind main" if isinstance(n, int) else "behind main"
    age = [{"since": str(g.get("at") or ""), "age": str(g["age"])}] if g.get("age") else []
    if subject:
        return [f"{head} · ", *age, f", {tail}" if age else tail]
    return [head, *([" "] if age else []), *age, f", {tail}"]


def promote_lines(promotes: Any, now: datetime) -> list[dict[str, Any]]:
    """Recently completed's promote lines (§4.5a *Queue page, Recently completed: promote line*, §6 *The newest
    green commit*; TD-2406): one per repo whose promote reading carries `green`, in repo-name order — *`<repo>` · live
    `<sha7>` · main `<sha7>`, n ahead · <main's checks part> · passed precheck: `<sha7>` <subject> · <age>, m behind
    main* — the checks part the reading's `checks` alone in the Inbox row's words, never a failure's, a standing wait's
    or `auto`'s clause. In no count; keyed `promote-<repo>` (`qid`); its press is the Inbox row's
    **Promote `<sha7>`**."""
    out: list[dict[str, Any]] = []
    for repo, r in sorted((promotes or {}).items()) if isinstance(promotes, Mapping) else ():
        if not isinstance(r, Mapping) or not isinstance(r.get("green"), Mapping) or not r["green"].get("sha"):
            continue
        if r.get("elsewhere") is not None:  # another home promotes it (§4.4c *One for all*)
            continue
        g = r["green"]
        main7 = str(r.get("main") or "")[:7]
        green = {
            "sha": str(g["sha"]),
            "sha7": str(g["sha"])[:7],
            "at": str(g.get("at") or ""),
            "age": _age(g.get("at"), now),
            "behind": g.get("behind"),
            "subject": str(g.get("subject") or ""),
        }
        checks = str(r.get("checks") or "unknown")
        if r.get("prechecking") and r.get("prechecking") == r.get("main"):
            part = f"prechecking {main7}"
        elif checks == "failed":
            part = f"checks failed on {main7}"
        elif checks == "unknown" and r.get("checks_why"):
            part = f"checks unknown — {r['checks_why']}"
        else:
            part = f"checks {checks}"
        ahead = r.get("ahead")
        main = f"main {main7 or 'unknown'}" + (f", {ahead} ahead" if isinstance(ahead, int) and ahead else "")
        live = str(r.get("live") or "")[:7] or "unknown"
        said = clauses(str(repo), f"live {live}", main, part, green_said(green, subject=True))
        # the changes the press would bring live, the promote line's block (§4.5 screen 12 *The block*, TD-3494)
        behind = green["behind"]
        ready = ahead - behind if isinstance(ahead, int) and isinstance(behind, int) and ahead > behind else None
        out.append(
            {
                "repo": str(repo),
                "qid": f"promote-{repo}",
                "text": said_text(said),
                "parts": said,
                "green": green,
                "ready": ready,
            }
        )
    return out


class _Line(NamedTuple):
    """A *Recently completed* line as the `queue` reading alone decides it (`fields`), with what a load's clock and
    promote reading make the rest of it from (`_laid`). Never written: a load lays a copy."""

    fields: dict[str, Any]
    closed: Any
    at: datetime | None  # a `Resolved:` date alone: the end of its day, which a load holds to its now
    dated: bool
    repo: str
    sha: Any


def _line(fields: dict[str, Any], closed: Any, repo: str, sha: Any) -> _Line:
    text = str(closed or "")
    dated = DATE_ONLY.fullmatch(text) is not None
    at = instant(text + "T23:59:59+00:00") if dated else instant(text)
    # the instant the page's tick counts the age from, none for a date alone (`_aged_from`)
    fields["since"] = _aged_from(closed, at)
    return _Line(fields, closed, at, dated, repo, sha)


def _laid(
    line: _Line, now: datetime, live: Callable[[str, Any], str], window: str | None = None
) -> dict[str, Any] | None:
    """The line a load draws from `line`, its age, windows and live mark by this load's clock and promote reading; None
    where it falls in no window. A line outside `window`, the window whose lines the request sends, is only what the
    counts, the picks and the order read (§4.5 screen 12 *The Queue's own time* item 5)."""
    at = min(line.at, now) if line.dated and line.at else line.at
    wins = _wins(line.closed, at, now)
    if not wins:
        return None
    if window is not None and window not in wins:
        f = line.fields
        return {"n": f["n"], "repo": f["repo"], "find": f["find"], "at": at, "wins": wins}
    age = _aged(line.closed, at, now)
    return {**line.fields, "at": at, "age": age, "wins": wins, "live": live(line.repo, line.sha)}


def _completed_card_line(c: Mapping[str, Any], one_repo: bool) -> _Line:
    """A completed card's line."""
    ents = _card_ents(c)
    top = next((e for e in ents if e.get("qid") == c.get("id")), ents[0] if ents else {})
    fields = {
        "kind": "card",
        # the card's own id and its entries', which a card's page and the Queue's find match (TD-1762)
        "id": str(c.get("id") or ""),
        "ids": [str(e.get("qid") or "") for e in ents if e.get("qid")],
        "repo": str(c.get("id") or "").partition("#")[0],
        "find": _line_find([*ents, {"qid": c.get("id"), "title": top.get("title")}]),
        "show": entryid.show(str(c.get("id") or ""), one_repo=one_repo),
        "priority": str(top.get("priority") or "").lower(),
        "title": str(top.get("title") or (c.get("titles") or {}).get(c.get("id")) or ""),
        "n": len(c.get("ids") or ents) or 1,
        "later": partial(_card_entries, ents, one_repo),
    }
    return _line(fields, c.get("at") or c.get("closed"), fields["repo"], (ents[0] if ents else {}).get("sha"))


def _archived_row_lines(top: Mapping[str, Any], rows: list[Mapping[str, Any]], one_repo: bool) -> list[_Line]:
    """A line per archived row of an open card."""
    lines: list[_Line] = []
    for r in rows:
        if not r.get("archived"):
            continue
        q_ = str(r.get("qid") or "")
        repo = str(r.get("repo") or q_.partition("#")[0])
        show = entryid.show(q_, one_repo=one_repo)
        on = str(top.get("qid") or "")
        fields = {
            "kind": "row",
            "ids": [q_] if q_ else [],  # the Queue's find matches it (TD-1762)
            "repo": repo,
            "find": _line_find([r]),
            "show": show,
            "priority": str(r.get("priority") or "").lower(),
            "title": r.get("title") or "",
            "n": 1,
            "on": entryid.show(on, one_repo=one_repo),
            "on_id": on,
            "later": partial(_row_entries, r, show),
        }
        lines.append(_line(fields, r.get("closed"), repo, r.get("sha")))
    return lines


class _Card(NamedTuple):
    """An open card as the `queue` reading alone decides it: its rows in the order it draws them, its find text and
    its archived rows' lines."""

    card: Mapping[str, Any]
    rows: list[Mapping[str, Any]]
    find: str
    lines: list[_Line]


class ReadingStep(NamedTuple):
    """What of the view's first step the `queue` reading alone decides (§4.5 screen 12 *The Queue's own time* item 4,
    TD-4824): no mail, no clock, no promote or fleet reading, so the rows' keeper makes it once a build and every load
    of that kept reading lays its own on it (`queue_view`). Shared between loads and never written."""

    cards: tuple[_Card, ...]
    completed: tuple[tuple[str, Mapping[str, Any], _Line], ...]  # (card id, the completed card, its line)
    other: list[dict[str, Any]]
    repos: frozenset[str]
    one_repo: bool
    served: bool
    prefixes: Mapping[str, list[str]]  # `entryid.prefix_map()` as the completed lines were written under it


def reading_step(
    queue: Mapping[str, Any] | None, only: Collection[str] | None = None, last: ReadingStep | None = None
) -> ReadingStep:
    """`ReadingStep` of a `queue` reading. With `only`, a set of card ids, no other card is shaped and no archived
    row's line is made; `repos`, `one_repo` and `served` are still read from the whole reading.

    `last` is the step of the reading before: a completed card equal to the one it was made of keeps that line's words,
    which are most of what a step costs (§4.5 screen 12 *The Queue's own time* item 4, TD-4885)."""
    q = queue or {}
    cards = [c for c in q.get("cards") or [] if isinstance(c, Mapping) and c.get("top")]
    repos = {str(r) for c in cards for r in c.get("repos") or ()}
    repos |= {
        str(e.get("qid") or "").partition("#")[0] for c in q.get("completed") or [] for e in c.get("entries") or ()
    }
    one_repo = len(repos - {""}) <= 1
    served = q.get("at") is not None or bool(cards)
    completed = [c for c in q.get("completed") or [] if isinstance(c, Mapping)]
    if only is not None:  # a card's page and `ao card`: every card shaped beside theirs was most of what a read cost
        cards = [c for c in cards if str(c.get("id")) in only]
        completed = [c for c in completed if str(c.get("id") or "") in only]
    shaped = []
    for c in cards:
        rows = _ordered(c)
        lines = _archived_row_lines(c["top"], rows, one_repo) if only is None else []  # a card alone has none
        shaped.append(_Card(c, rows, _find_text([c["top"], *rows]), lines))
    prefixes = entryid.prefix_map()
    # a line's words are written from its card, `one_repo` and the prefixes alone
    stands = last is not None and last.one_repo == one_repo and last.prefixes == prefixes
    made = {cid: (c, line) for cid, c, line in last.completed} if stands else {}
    return ReadingStep(
        tuple(shaped),
        tuple((str(c.get("id")), c, _completed_line_again(c, made.get(str(c.get("id"))), one_repo)) for c in completed),
        _other_work(q.get("other_work")),
        frozenset(repos),
        one_repo,
        served,
        prefixes,
    )


def _completed_line_again(c: Mapping[str, Any], made: tuple[Mapping[str, Any], _Line] | None, one_repo: bool) -> _Line:
    """A completed card's line: `made`'s, the last step's (card, line), where its card is this one, with what the line
    opens to read from this reading's entries; else made anew."""
    if made is None or made[0] != c:
        return _completed_card_line(c, one_repo)
    line = made[1]
    return line._replace(fields={**line.fields, "later": partial(_card_entries, _card_ents(c), one_repo)})


def _card_ents(c: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """A completed card's entries."""
    return [e for e in c.get("entries") or [] if isinstance(e, Mapping)]


def _other_work(holds: Any) -> list[dict[str, Any]]:
    """The *other work* lines: each hold that names no open entry."""
    other = []
    for o in holds or []:
        if not isinstance(o, Mapping):
            continue
        h = o.get("holder") or {}
        ref = str(o.get("ref") or "")
        other.append({"ref": ref, "pr": o.get("pr"), "holder": h if h.get("id") else None})
    return other


def queue_view(
    queue: Mapping[str, Any] | None,
    now: datetime,
    mail: Mapping[str, Any] | None = None,
    promotes: Any = None,
    fleet: Fleet = None,
    only: Collection[str] | None = None,
    draw: bool = True,
    step: ReadingStep | None = None,
    window: str | None = None,
) -> dict[str, Any]:
    """The page's groups from the `queue` reading (§4.5 screen 12 *Groups*):

    - `completed`: `{lines, counts}` — one line per completed card (its age, the top entry's id, Priority
      badge and title, *n entries*, and the entries it opens to, each its `Resolved:` text and PR) and one
      per open card's archived row (*on TD-n's card*), newest first; each line's `wins` are the windows it
      falls in, and `counts` per window the entries the group lists (a completed card all its entries);
    - `in_progress`, `waiting` and `up_next`: the cards in the reading's order, each row shaped for the
      partials, and `chips` on each where the home reads more than one repo: its `places` (a Waiting card's
      `would_be`, TD-918) are drawn each with its repo;
    - `other`: the *other work* lines, each hold that names no open entry, with its holder;
    - `promote`: Recently completed's promote lines (`promote_lines`, TD-2406), in no count;
    - `upnext`: the whole Up next order as it is drawn, in turns, each card's id; `uprank`: the same cards in key
      order, which the numbers, a card's mates and a move's place are read from (§4.5 screen 12 *The repos take
      turns*);
    - `waits`: the whole Waiting order, each card's id (`#qwaiting`'s `data-waiting`, where a stub is placed);
    - `n`: the counts — cards (the whole Queue, the summary's *of m*), in progress, waiting and up next (the
      group headings), and those whose status is *needs you* (drawn nowhere; the summary counts the cards shown,
      `apply_picks`' `bar` and `summary`, TD-1311).

    `mail` is what is attached to each card (`attach`), gathered into its `wants` (`card_wants`): Decide and Do
    drawn on its pill, Read in the body, raising the card's status to *needs you* or *steer*. `promotes` is the `host`
    reading's: each completed line's `live` is its close's promote state, *not yet live* or *live* by the
    newest close it holds, "" where its repo promotes nothing or live is unknown (§4.5 screen 12, TD-904). `fleet`
    is the live records: each open card's `session` (`card_session`) is what its **Start session** reads (TD-912).
    With `only`, a set of card ids, no other card is shaped: the open, kept and loose cards and the completed lines
    are those ids' alone, each as among them all, and no archived row's line is made. `one_repo`, `repos` and
    `served` are still read from the whole reading.

    **Two steps** (§4.5 screen 12 *The Queue's own time* item 1, TD-4703). The first, for every card, is what the
    counts, the order, the picks, the find, the grouped steps and a stub read: its `top` and `rows` as the reading has
    them, its `wants` with no item drawn, and each completed line without its `entries`. The second, `draw_card`'s, is
    the rows as drawn, the card's session, each item's markup and Start session, `items_n` and a line's `entries` with
    who closed each. With `draw=False` only the first is made, and the caller draws what it sends (`draw_view`).

    **The first step has two halves** (item 4, TD-4824): what the reading alone decides (`reading_step`), and what this
    load lays on it, its mail, clock, promote and fleet readings. `step` is the first half as made already, the
    `queue` reading's own; with `only` it is made here, for those cards.
    With `window`, the completed lines outside it are not laid (`_laid`)."""
    sessions = as_sessions(fleet)
    read = step if step is not None and only is None else reading_step(queue, only)
    one_repo = read.one_repo
    mentioned = (mail or {}).get("mentioned") or {}
    attached = (mail or {}).get("cards") or {}
    if only is not None:
        attached = {cid: got for cid, got in attached.items() if cid in only}
    shaped = [_open_card(k, attached.get(str(k.card["id"])), one_repo, mentioned, now, sessions) for k in read.cards]
    in_progress = [c for c in shaped if c.get("group") == "in_progress"]
    waiting = [c for c in shaped if c.get("group") == "waiting"]
    # Up next as it is drawn, the repos taking turns, and its key order (§4.5 screen 12 *The repos take turns*)
    keyed = [c for c in shaped if c.get("group") == "up_next"]
    up_next = rank_mod.in_turns(keyed)
    # a completed card is kept as a card only by an item attached to it, so one with none is not asked
    kept = [
        k
        for cid, c, _ in read.completed
        if cid in attached and (k := _kept_card(c, attached[cid], one_repo, mentioned))
    ]
    # a loose card is drawn while an item that needs the person is attached to it (TD-1468)
    loose = [_loose_card(cid, got, one_repo) for cid, got in sorted(attached.items()) if cid.startswith(LOOSE)]
    loose = [c for c in loose if c["wants"]["n"]["decide"] or c["wants"]["n"]["do"]]
    kept_ids = {str(c["id"]) for c in kept}

    readings: dict[str, Any] = {}

    def live(repo: str, sha: Any) -> str:
        if repo not in readings:
            readings[repo] = promote_reading(promotes, name=repo)
        return close_state(readings[repo], sha)

    # a kept card is drawn as a card, outside the window's count, until its item closes (TD-1468)
    unlaid = [ln for cid, _, ln in read.completed if cid not in kept_ids]
    if only is None:  # the archived rows' lines in the order their cards are drawn
        rows_of = {str(k.card["id"]): k.lines for k in read.cards}
        unlaid += [ln for c in in_progress + waiting + up_next for ln in rows_of[str(c["id"])]]
    lines = [laid for ln in unlaid if (laid := _laid(ln, now, live, window))]
    lines.sort(key=lambda ln: ln["at"], reverse=True)
    counts = {w: sum(ln["n"] for ln in lines if w in ln["wins"]) for w in WINDOWS}

    other = [dict(o) for o in read.other]  # the picks mark each

    n = {
        "cards": len(shaped) + len(kept) + len(loose),
        "in_progress": len(in_progress) + len(loose),
        "waiting": len(waiting),
        "up_next": len(up_next),
        "needs_you": sum(1 for c in [*shaped, *kept, *loose] if c.get("status") == "needs you"),
    }
    view = {
        "completed": {"lines": lines, "counts": counts},
        # the promote lines (TD-2406): at the group's head, above any kept card, in no count
        "promote": promote_lines(promotes, now),
        "kept": kept,
        "loose": loose,
        "in_progress": in_progress,
        "waiting": waiting,
        "up_next": up_next,
        "other": other,
        "upnext": [str(c["id"]) for c in up_next],
        "uprank": [str(c["id"]) for c in keyed],
        "waits": [str(c["id"]) for c in waiting],
        "n": n,
        "one_repo": one_repo,
        "repos": sorted(read.repos - {""}),
        "served": read.served,
    }
    if draw:
        draw_view(view)
    return view


def _ordered(c: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """A card's rows in the order it draws them (`_tree`), worked out only where two or more are archived: the
    order is read of those alone, by a stub's `done` and by *Recently completed*'s lines of one age."""
    rows = list(c.get("rows") or ())
    if sum(1 for r in rows if r.get("archived")) < 2:
        return rows
    copies = [dict(r) for r in rows]
    at = {id(x): r for x, r in zip(copies, rows, strict=True)}
    drawn = _tree(copies, dict(c["top"]))
    return [at[id(x)] for ln in drawn for x in (ln["fold"] if "fold" in ln else [ln["row"]])]


def _open_card(
    k: _Card,
    got: Mapping[str, list[Any]] | None,
    one_repo: bool,
    mentioned: Mapping[str, Any],
    now: datetime,
    sessions: Sessions,
) -> dict[str, Any]:
    """An open card's first step (`queue_view`), its second in `later`."""
    c = k.card
    top = c["top"]
    wants = card_wants(got, str(top.get("qid") or ""), one_repo)
    status = _mail_status(str(c.get("status") or ""), wants)
    return {
        **c,
        "status": status,
        # the ledger's own *needs you*, before the mail raises it: a press never draws such a card plain, since
        # its top entry carries no mark of its own need (§4.5 screen 6 rule 4, TD-1461)
        "lneed": str(c.get("status") or "") == "needs you",
        "edge": card_edge(str(c.get("group") or ""), status, wants),
        "top": top,
        "rows": k.rows,
        "wants": wants,
        "ids": list(c.get("order") or [c["id"]]),
        # the number per repo, each with its chip, where the home reads more than one (TD-901)
        "chips": not one_repo,
        "find": k.find,
        "later": CardDrawing(partial(_open_value, c, one_repo, mentioned, now, sessions), _finish_open),
    }


def _gathered_wants(wants: Mapping[str, Any]) -> dict[str, Any]:
    """A card's `wants` as its value holds it: each item's fields, the row its renderer reads (`_ctx`), and the
    renderer (`_paint`), which the digest leaves out (`cardkeep._clockless`)."""

    def item(m: Mapping[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in m.items() if k != "later"}
        if later := m.get("later"):
            row, extra = later.gather()
            out.update(extra, _ctx=row, _paint=Painter(later.paint))
        return out

    return {
        **wants,
        **{g: [item(m) for m in wants.get(g) or ()] for g in (*WANTS, "with_you", "answered")},
        "read": {line: [item(m) for m in xs] for line, xs in (wants.get("read") or {}).items()},
    }


def _drawn_wants(wants: Mapping[str, Any]) -> dict[str, Any]:
    """A value's `wants` with every item drawn from its `_ctx` alone."""

    def item(m: Mapping[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in m.items() if k not in ("_ctx", "_paint")}
        if paint := m.get("_paint"):
            out["html"] = paint(m["_ctx"])
        return out

    return {
        **wants,
        **{g: [item(m) for m in wants.get(g) or ()] for g in (*WANTS, "with_you", "answered")},
        "read": {line: [item(m) for m in xs] for line, xs in (wants.get("read") or {}).items()},
    }


def _open_value(
    c: Mapping[str, Any],
    one_repo: bool,
    mentioned: Mapping[str, Any],
    now: datetime,
    sessions: Sessions,
    card: Mapping[str, Any],
) -> dict[str, Any]:
    """Everything a sent open card's drawing reads (§4.5 screen 12 *The Queue's own time* item 5, TD-4846): its first
    step, each item's row and Start session, what names its rows, who holds it and each holder's limit word. No row
    of it is shaped."""

    def limited(r: Mapping[str, Any]) -> Mapping[str, Any]:
        held = limited_holder(r.get("holder"), now)
        return r if held is r.get("holder") else {**r, "holder": held}

    rows = c.get("rows") or []
    return {
        "card": {
            **{k: v for k, v in card.items() if k not in ("later", "wants")},
            "top": limited(c["top"]),
            "rows": [limited(r) for r in rows],
        },
        "wants": _gathered_wants(card["wants"]),
        "one_repo": one_repo,
        "mentioned": {q: mentioned[q] for r in [c["top"], *rows] if (q := str(r.get("qid") or "")) in mentioned},
        "session": card_session(c, sessions),
    }


def _finish_open(value: Mapping[str, Any]) -> dict[str, Any]:
    """An open card drawn from its value and nothing else."""
    held, one_repo, mentioned = value["card"], value["one_repo"], value["mentioned"]
    head = _row(held["top"], one_repo, mentioned, limit=False)
    lines = _tree([_row(r, one_repo, mentioned, limit=False) for r in held["rows"]], head)
    wants = _drawn_wants(value["wants"])
    n = items_n(wants)
    return {
        **held,
        "wants": wants,
        "top": head,
        "rows": [r for ln in lines for r in (ln["fold"] if "fold" in ln else [ln["row"]])],
        "lines": lines,
        "session": value["session"],
        # a Decide or Do item but a red PR draws its own Start session (TD-1246); so does an item *with you in
        # <name>*, with its Open session (TD-1281); the header draws its own beside them where two or more count,
        # none where one does (TD-1340)
        "items_start": n > 0,
        "items_n": n,
    }


@dataclass(frozen=True)
class CardDrawing:
    """A card's second step in its two halves (§4.5 screen 12 *The Queue's own time* item 5, TD-4846): `gather` is
    the one value everything its drawing reads, from the card as the load has marked it, and `finish` draws the card
    from that value alone. Called, it is `draw_card`'s."""

    gather: Callable[[Mapping[str, Any]], dict[str, Any]]
    finish: Callable[[Mapping[str, Any]], dict[str, Any]]

    def __call__(self, card: dict[str, Any]) -> None:
        card.update(self.finish(self.gather(card)))


class Painter:
    """An item's renderer inside a value: how it is drawn and no part of what from (`cardkeep._clockless`)."""

    __slots__ = ("paint",)

    def __init__(self, paint: Callable[[Mapping[str, Any]], Any]) -> None:
        self.paint = paint

    def __call__(self, row: Mapping[str, Any]) -> Any:
        return self.paint(row)


def _card_entries(ents: list[Mapping[str, Any]], one_repo: bool, line: dict[str, Any]) -> None:
    """A completed card's line's second step: what it opens to, each entry's `Resolved:`, its PR and who closed it
    (TD-1899); an entry with nothing to say is listed only on a line of more than one, and a line listing none does not
    open."""
    line["entries"] = [
        {
            "show": entryid.show(str(e.get("qid") or ""), one_repo=one_repo),
            "title": e.get("title") or "",
            "pr": e.get("pr"),
            "resolved": _plain(e.get("resolved")),
            "who": who_closed(e.get("by"), e.get("pr")),
        }
        for e in ents
        if e.get("resolved") or e.get("by") or len(ents) > 1
    ]


def _row_entries(r: Mapping[str, Any], show: str, line: dict[str, Any]) -> None:
    """An archived row's line's second step. Its PR is read from `Resolved:` alone; where that names none, the closing
    one."""
    drawn = r.get("pr") or (r.get("by") or {}).get("pr")
    line["entries"] = (
        [
            {
                "show": show,
                "title": r.get("title") or "",
                "pr": drawn,
                "resolved": _plain(r.get("resolved")),
                "who": who_closed(r.get("by"), drawn),
            }
        ]
        if r.get("resolved") or r.get("by")
        else []
    )


def draw_card(x: dict[str, Any]) -> None:
    """A card's, or a completed line's, second step (`queue_view`), once."""
    if later := x.pop("later", None):
        later(x)


def draw_view(view: Mapping[str, Any]) -> None:
    """The second step for every card the view holds and every completed line it sends (`completed.sent`, else
    `lines`): after `bound_queue`, what is past a group's cut is a stub and is not drawn."""
    for group in ("in_progress", "waiting", "up_next", "kept", "loose"):
        for c in view.get(group) or ():
            draw_card(c)
    done = view.get("completed") or {}
    for ln in done["sent"] if done.get("sent") is not None else done.get("lines") or ():
        draw_card(ln)


GROUP_WORD = {
    "in_progress": "In progress",
    "waiting": "Waiting",
    "up_next": "Up next",
    "kept": "Recently completed",
    "completed": "Recently completed",
    "loose": "In progress",
}


def _spelled(id: str) -> str:
    """An id as the reading spells it (§4.5 screen 12 *The card's page*, TD-1762): its first ref by `_refs` — the
    number zero-padded — else the id as given."""
    return (_refs(id) or [id])[0]


def card_page_find(view: Mapping[str, Any], id: str) -> dict[str, Any] | None:
    """The card whose own id equals a card page's (§4.5 screen 12 *The card's page*, TD-1762), from `queue_view`'s
    answer: `{card, group}` for an open, kept or loose card, `{line, group: "completed"}` for a completed card the
    view draws as a line — never a card that merely holds the id as a row (that is `card_view`'s lookup, `ao
    card`'s). A `loose:` id is its remainder spelled by `_refs`, compared with the loose cards' ids; any other is
    matched whole, then spelled, against the open and kept cards' ids and the completed lines'. None where the view
    holds no card with the id."""
    if id.startswith(LOOSE):
        want = _spelled(id[len(LOOSE) :])
        c = next(
            (
                c
                for c in view.get("loose") or ()
                if str(c.get("id")) == id or _spelled(str(c["id"])[len(LOOSE) :]) == want
            ),
            None,
        )
        return {"card": c, "group": "loose"} if c else None
    cards = [(c, g) for g in ("in_progress", "waiting", "up_next") for c in view.get(g) or ()]
    cards += [(c, "kept") for c in view.get("kept") or ()]
    lines = [ln for ln in (view.get("completed") or {}).get("lines") or () if ln.get("kind") == "card"]
    for same in (lambda x: x == id, lambda x: _spelled(x) == _spelled(id)):  # whole first, then spelled
        if got := next(({"card": c, "group": g} for c, g in cards if same(str(c.get("id")))), None):
            return got
        if ln := next((ln for ln in lines if same(str(ln.get("id") or ""))), None):
            return {"line": ln, "group": "completed"}
    return None


def _same_number(want: str) -> Callable[[str], bool]:
    """Whether an id may spell as `want` does: it holds `want`'s number, leading zeros apart. An id without it cannot,
    so it is never spelled (§4.5 *The card page's own time*, TD-4833); a `want` with no number is met by no spelling
    but itself, which the whole match finds."""
    runs = re.findall(r"\d+", want)
    if not runs:
        return lambda c: False
    has = re.compile(rf"(?<!\d)0*{runs[-1].lstrip('0') or '0'}(?!\d)")
    return lambda c: has.search(c) is not None


def card_page_ids(queue: Mapping[str, Any] | None, on_cards: Iterable[str], id: str) -> set[str]:
    """The ids of the cards that a card page's `id` can name (§4.5 *The card page's own time*, TD-4786, TD-4833), for
    `attach`'s `wanted` and `queue_view`'s `only` before anything is attached or shaped: a `loose:` id among the loose
    cards the rows name (`on_cards`, `row_cards`'), read for no other; any other among the reading's open and completed
    cards, whole or spelled by `_refs`. `card_page_find` then picks among them, passing over one the page would not
    draw."""
    if id.startswith(LOOSE):
        want = _spelled(id[len(LOOSE) :])
        may = _same_number(want)
        loose = {c for c in on_cards if c.startswith(LOOSE)}
        return {c for c in loose if c == id or (may(c[len(LOOSE) :]) and _spelled(c[len(LOOSE) :]) == want)}
    q, want = queue or {}, _spelled(id)
    may = _same_number(want)
    held = [c for c in q.get("cards") or () if isinstance(c, Mapping) and c.get("top")]
    held += [c for c in q.get("completed") or () if isinstance(c, Mapping)]
    ids = (str(c.get("id") or "") for c in held)
    return {c for c in ids if c and (c == id or (may(c) and _spelled(c) == want))}


class CardPageElsewhere:
    """Which other card draws what a card's page asks about (§4.5 screen 12 *The card's page*, *Opening a card's
    page*, TD-1762; *The card page's own time*, TD-4786, TD-4833): made once a request, its two indexes each only on the
    first lookup, and no card attached or shaped but one asked about. `sections` and `later` are the rows `attach`
    reads; `view_of(ids)` is `queue_view` over those cards alone, their rows alone attached."""

    def __init__(
        self,
        queue: Mapping[str, Any] | None,
        sections: Mapping[str, Any],
        later: Any,
        view_of: Callable[[Collection[str]], Mapping[str, Any]],
    ) -> None:
        self._queue, self._sections, self._later, self._view_of = queue, sections, later, view_of

    @cached_property
    def _items(self) -> dict[str, set[str]]:
        """`{item id: the ids of the cards the rows of that id name}`; whether a card draws it is the shaped card's."""
        out: dict[str, set[str]] = {}
        for e, _sec, _drawn, mid, _mentions in _placed(self._sections, self._later):
            if cid := str(e.get("on_card") or ""):
                out.setdefault(str(mid or ""), set()).add(cid)
        return out

    @cached_property
    def _index(self) -> Mapping[str, tuple[str, ...]]:
        return card_index(self._queue)

    def draws(self, asked: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str]:
        """`{(kind, value): card id}` for each `("m", item id)` or `("r", row ref)` of `asked` that a card draws:
        an item by the cards' wants, a row by `card_index` for open and kept cards (`kept:` keys) and else the loose
        cards' own rows. The cards that must be shaped to say so are shaped in one view."""
        out: dict[tuple[str, str], str] = {}
        look: dict[tuple[str, str], set[str]] = {}  # what only the shaped card can say, and the cards to shape for it
        for kind, x in asked:
            if kind == "m":
                if cards := self._items.get(x):
                    look[kind, x] = cards
                continue
            key = _spelled(x)
            if to := next((str(self._index[k][0]) for k in (key, KEPT + key) if k in self._index), ""):
                out[kind, x] = to
            else:
                if cards := card_page_ids(self._queue, row_cards(self._sections, self._later), LOOSE + x):
                    look[kind, x] = cards
        if not look:
            return out
        view = self._view_of(set().union(*look.values()))
        drawn = [c for g in ("in_progress", "waiting", "up_next", "kept", "loose") for c in view.get(g) or ()]
        for (kind, x), cards in look.items():
            for c in drawn:
                if str(c["id"]) in cards and (kind == "r" or x in _item_ids(c)):
                    out[kind, x] = str(c["id"])
                    break
        return out

    def goto(self, row: str, item: str) -> str:
        """Where a card's page whose id the view holds no card for opens at load: the card that draws the address's
        `item=`, else its `row=`, as that card's id; "" where neither is drawn."""
        asked = [(k, x) for k, x in (("m", item), ("r", row)) if x]
        got = self.draws(asked)
        return next((got[a] for a in asked if a in got), "")

    def now(self, card: Mapping[str, Any] | None, cid: str, keys: Iterable[str]) -> dict[str, str]:
        """Where the view now draws each unit a card's page drew and the re-read no longer holds on it (*gone — now
        on <card> ›*): `{key: card id}` for each `m:<item>` or `r:<row>` key another card than `cid` draws. A unit
        `card`, the one found, holds is looked up nowhere. A key no card draws is left out."""
        items, rows = (_item_ids(card), _row_refs(card)) if card else (set(), set())
        asked: dict[tuple[str, str], str] = {}
        for k in keys:
            kind, _, x = k.partition(":")
            if kind not in ("m", "r") or not x:
                continue
            if (x in items) if kind == "m" else (_spelled(x) in rows):
                continue
            asked[kind, x] = k
        return {asked[a]: to for a, to in self.draws(asked).items() if to != cid}


def _item_ids(card: Mapping[str, Any]) -> set[str]:
    """The ids of the items a shaped card draws."""
    w = card.get("wants") or {}
    blocks = [w.get("decide"), w.get("do"), w.get("with_you"), w.get("answered"), *(w.get("read") or {}).values()]
    return {str(m.get("id") or "") for b in blocks for m in b or () if isinstance(m, Mapping)} - {""}


def _row_refs(card: Mapping[str, Any]) -> set[str]:
    """The rows a shaped card holds, its top among them, each as `_refs` spells it."""
    return {_spelled(str(r.get("qid") or "")) for r in [card.get("top") or {}, *(card.get("rows") or ())]} - {""}


def _side_value(card: Mapping[str, Any]) -> dict[str, Any]:
    """A kept or loose card's value: its rows were shaped by its first step."""
    return {
        "card": {k: v for k, v in card.items() if k not in ("later", "wants")},
        "wants": _gathered_wants(card["wants"]),
    }


def _finish_side(value: Mapping[str, Any]) -> dict[str, Any]:
    wants = _drawn_wants(value["wants"])
    return {**value["card"], "wants": wants, "items_n": items_n(wants)}


_SIDE_DRAWING = CardDrawing(_side_value, _finish_side)


def _side_status(wants: Mapping[str, Any]) -> str:
    """A kept or loose card's status (TD-1468): *needs you* while an item on it is not a running steer, else
    *steer*, as an open card's mail raises it (`_mail_status`)."""
    return "needs you" if any(not m.get("running") for w in WANTS for m in wants.get(w) or ()) else "steer"


def _kept_card(
    c: Mapping[str, Any], got: Mapping[str, list[Any]] | None, one_repo: bool, mentioned: Mapping[str, Any]
) -> dict[str, Any] | None:
    """A completed card an open item that needs the person is attached to, drawn as a card (§4.5 screen 12
    *Recently completed*, TD-1468): its entries its rows, archived, the top one its header; status *needs you*,
    group `kept`, at the head of Recently completed whatever the window. None while nothing that needs the person
    is attached to it — it is then its line."""
    cid = str(c.get("id") or "")
    wants = card_wants(got, cid, one_repo)
    if not (wants["n"]["decide"] or wants["n"]["do"]):
        return None
    ents = [e for e in c.get("entries") or () if isinstance(e, Mapping)]

    def done(e: Mapping[str, Any]) -> dict[str, Any]:
        q = str(e.get("qid") or "")
        pr = e.get("pr")
        archived = {
            "qid": q,
            "repo": q.partition("#")[0],
            "id": q.rpartition("#")[2],
            "title": e.get("title") or (c.get("titles") or {}).get(q) or "",
            "priority": e.get("priority") or "",
            "state": f"done #{pr}" if pr else "done",
            "pr": pr,
            "archived": True,
            "closed": e.get("closed"),
            "resolved": e.get("resolved"),
        }
        return _row(archived, one_repo, mentioned)

    ids = [str(q) for q in c.get("ids") or ()] or [str(e.get("qid") or "") for e in ents]
    by = {str(e.get("qid") or ""): e for e in ents}
    top = done(by.get(cid) or {"qid": cid})
    rows = [done(by.get(q) or {"qid": q}) for q in ids if q != cid]
    return {
        "id": cid,
        "group": "kept",
        # when its top entry closed: the grouped steps' *oldest first* (TD-3497)
        "closed": str((by.get(cid) or {}).get("closed") or c.get("closed") or ""),
        "status": _side_status(wants),
        "edge": card_edge("kept", _side_status(wants), wants),
        "top": top,
        "rows": rows,
        "lines": [{"row": r} for r in rows],
        "wants": wants,
        "ids": [cid, *(r["qid"] for r in rows)],
        "repos": sorted({str(top.get("repo") or "")} - {""}),
        "of": len(ids),
        "chips": not one_repo,
        "find": _find_text([top, *rows]),
        "session": {},
        "items_start": False,
        "later": _SIDE_DRAWING,
    }


def _loose_card(cid: str, got: Mapping[str, list[Any]] | None, one_repo: bool) -> dict[str, Any]:
    """A loose card (§4.5 screen 12 *In progress*, TD-1468): an open item that needs the person names a ref no card
    holds, `loose:<ref>`; its head the ref and its first item's subject, no members, no number, no ⋯ but the
    items' own, status *needs you*, at the end of In progress."""
    ref = cid[len(LOOSE) :]
    wants = card_wants(got, ref, one_repo)
    first = next((m for w in WANTS for m in wants[w]), {})
    repo = ref.partition("#")[0] if "#" in ref else ""
    top = {
        "qid": ref,
        "repo": repo,
        "id": "",
        "title": str(first.get("subject") or ""),
        "priority": "",
        "state": "",
        "show": (f"#{ref.rpartition('#')[2]}" if one_repo else ref)
        if ref.rpartition("#")[2].isdigit()
        else (entryid.show(ref, one_repo=one_repo) if "#" in ref else ref),
        "afters": [],
        "anchor": "",
        "ext": None,
        "mentioned": [],
    }
    return {
        "id": cid,
        "group": "loose",
        "status": _side_status(wants),
        "edge": "",
        "top": top,
        "rows": [],
        "lines": [],
        "wants": wants,
        "ids": [],
        "repos": [repo] if repo else [],
        "chips": False,
        "find": _find_text([top]),
        "session": {},
        "items_start": False,
        "later": _SIDE_DRAWING,
    }


# the summary bar's groups, in its order: the group's key, the legend's word, the colour token (TD-1293)
SUMMARY_GROUPS = (("in_progress", "in progress", "--working"), ("waiting", "waiting", "--waiting"),
                  ("up_next", "up next", "--ended"))  # fmt: skip


def bar_flex(n: int, total: int) -> float:
    """A segment's width, as `flex`: its count, never under a sliver of 1.2% of the bar — the same one line as
    `AO.qBarFlex` in `app.js`, which redraws the bar on a pick (§4.5 screen 12 *The page's top section*); a whole
    number is an `int`, so the page prints `3` where the browser does, never `3.0`."""
    f = max(n, total * 0.012)
    return int(f) if float(f).is_integer() else f


def summary_bar(groups: Mapping[str, tuple[int, int]], shown: int) -> list[dict[str, Any]]:
    """The summary line's bar (§4.5 screen 12 *The page's top section is one block*, TD-1293, TD-1311): one
    segment per group with cards shown, `groups` its `(n, needs)` by key — the cards shown and those among them
    whose status is *needs you*, the segment's hatched share; a group at 0 draws nothing, and at 0 shown
    nothing does."""
    out = []
    for k, w, c in SUMMARY_GROUPS:
        n, needs = (int(x or 0) for x in groups.get(k) or (0, 0))
        if n:
            out.append({"key": k, "n": n, "word": w, "color": c, "needs": needs, "flex": bar_flex(n, shown)})
    return out


def _need(n: int) -> str:
    return f"{n} needs you" if n == 1 else f"{n} need you"


def summary_words(bar: Any, summary: Mapping[str, Any], filtered: bool) -> dict[str, Any]:
    """The summary line's words and the switch's hover (§4.5 screen 12 *The page's top section is one block*,
    TD-1311), the twin of `AO.qSummaryWords` in `app.js`, which redraws them on a pick: `titles`, each
    segment's (*24 up next, 24 need you*, *19 waiting*); `entries`, the legend's `{n, word}` in order — the
    groups', then *need you* while a card is shown and any the chips and the find pass needs the person; `cards`, the
    count's text (*· 47 of 231 cards* while a pick is on, its `· ` only after an entry); `hover`, the switch's
    title. Words, never markup: the template draws the swatches and the bold."""
    titles = [f"{s['n']} {s['word']}" + (f", {_need(s['needs'])}" if s["needs"] else "") for s in bar]
    k, m, shown = (int(summary.get(x) or 0) for x in ("needs", "of", "cards"))
    entries = [{"n": s["n"], "word": s["word"]} for s in bar]
    if k and shown:  # with none shown, no legend entry at all
        entries.append({"n": k, "word": "needs you" if k == 1 else "need you"})
    count = f"{shown} of {m}" if filtered else f"{m}"
    cards = ("· " if entries else "") + f"{count} card{'' if m == 1 else 's'}"
    hover = (
        f"{k} card{' needs' if k == 1 else 's need'} you — press to keep only these: it narrows the teams picked, it"
        " picks none; the completed lines are hidden while it is on"
    )
    return {"titles": titles, "entries": entries, "cards": cards, "hover": hover}


def queue_window(params: Any) -> str:
    """The window whose completed lines the page sends (§4.5 *Page loads*: *only what is shown*, TD-882):
    the URL's `win`, else *day*; an unknown one reads as *day*."""
    w = str(params.get("win") or "")
    return w if w in WINDOWS else "day"


def send_window(view: dict[str, Any], win: str) -> dict[str, Any]:
    """Recently completed's lines trimmed to those in `win` (`completed.sent`), and the window named
    (`completed.loaded`), for the page to draw; `lines`, its counts and its shares stay whole, so every
    window's button keeps its count. The windows nest, so the lines of a wider window hold a narrower's,
    and the browser asks for a wider one by `part=1&win=` once (TD-882)."""
    done = view.setdefault("completed", {"lines": [], "counts": {}})
    done["sent"] = [ln for ln in done.get("lines") or () if win in ln["wins"]]
    done["loaded"] = win
    return view


def queue_picks(params: Any) -> dict[str, Any]:
    """The filter row's picks from the URL (§4.5a *Queue page: filters, find*): `filter` (off when absent, or
    `needs-you`, the switch), `team` a list, comma-separated or repeated, and `find`. An unknown filter is
    dropped, and so are the old `repo` and `kind` picks and `filter=steering` (TD-1287), so a stale link reads
    as not picked, never an error."""

    def many(key: str) -> list[str]:
        raw = params.getlist(key) if hasattr(params, "getlist") else [params.get(key) or ""]
        out: list[str] = []
        for v in raw:
            out += [w.strip() for w in str(v or "").split(",") if w.strip() and w.strip() not in out]
        return out

    f = str(params.get("filter") or "")
    return {
        "filter": f if f in FILTERS else "",
        "team": many("team"),
        "find": " ".join(str(params.get("find") or "").split()),
    }


def picks_query(picks: Mapping[str, Any], **change: Any) -> str:
    """The page's address with `change` applied to `picks` — a toggle's link: a `team` string is toggled in its
    list and a `team` list replaces it (`team=[]` is **All**: the chips cleared, the rest kept), `filter`
    replaced (its own value again is off, as is `filter=""`), `find` set."""
    p = {k: (list(v) if isinstance(v, list) else v) for k, v in picks.items()}
    for k, v in change.items():
        if k == "team" and isinstance(v, list):
            p[k] = list(v)
        elif k == "team":
            p[k] = [x for x in p.get(k) or [] if x != v] if v in (p.get(k) or []) else [*(p.get(k) or []), v]
        elif k == "filter":
            p[k] = "" if p.get(k) == v else v
        else:
            p[k] = v
    parts = [f"filter={p['filter']}"] if p.get("filter") else []
    if p.get("team"):
        parts.append(f"team={quote(','.join(p['team']), safe='@')}")  # `team=@director` as the design writes it
    if p.get("find"):
        parts.append(f"find={quote(p['find'])}")
    return "/queue" + ("?" + "&".join(parts) if parts else "")


def filter_chips(teams: Mapping[str, str], repos: Any, picked: Any, director: bool = False) -> dict[str, Any]:
    """The filter row's chips (§4.5 screen 12 *Filters*, TD-1287): `team` — each team whose repo the Queue
    reads, or that is picked, by name; `repo` — each repo it reads that no team's repo names and no team with
    a repo (`teams`: name → repo) is named like, and each picked name no team holds, so it can be pressed off,
    by name. A repo chip's pick is a `team` name that names no team, which `apply_picks` reads as the repo.
    `director` — the **Director** chip after them (`@director`, §4.9b *The Director filter*, TD-1935), drawn where
    `director` (the org defines one, and `director.work` is on or open director mail stands) or the URL picks it."""
    read, picked = set(repos or ()), list(picked or ())
    named = set(teams.values()) | set(teams)
    return {
        "team": sorted(n for n, r in teams.items() if r in read or n in picked),
        "repo": sorted((read - named) | {t for t in picked if t not in teams and t != DIRECTOR_PICK}),
        "director": director or DIRECTOR_PICK in picked,
    }


def card_passes(c: Mapping[str, Any], picks: Mapping[str, Any], teams: Mapping[str, str]) -> bool:
    """Whether an open card passes the chips and the switch, as `apply_picks` judges them: one of its repos a picked
    chip's (or the Director chip while it carries the director's open mail), and its status *needs you* while the switch
    is on. The find is not read: the cut is made over the whole group, and a find leaves every stub."""
    repos: set[str] = set()
    if picks.get("team"):
        repos = {teams.get(t, t) for t in picks["team"] if t != DIRECTOR_PICK} - {""} or {"\0"}
    mine = DIRECTOR_PICK in (picks.get("team") or ()) and bool((c.get("wants") or {}).get("director"))
    if repos and not repos & set(c.get("repos") or ()) and not mine:
        return False
    return picks.get("filter") != "needs-you" or c.get("status") == "needs you"


def _directors(c: Mapping[str, Any]) -> bool:
    """A card carrying the director's open mail."""
    return bool((c.get("wants") or {}).get("director"))


def _mark_cards(
    cards: list[Any], extra: list[Any], passes: Callable[..., bool], only_needs: bool
) -> tuple[int, dict[str, int]]:
    """Mark each card the picks hide, and count those needing the person: all of them, and per group."""
    # the summary's needs-you counts (TD-1311): `k` the cards the chips and the find pass that need the person,
    # whatever the switch is — the legend's *need you* and the switch's own number, which its press leaves as
    # it was — and per group those among its shown cards, the segment's hatch
    k, needs = 0, dict.fromkeys(("in_progress", "waiting", "up_next"), 0)
    for c in cards:
        nf = passes(c.get("repos"), str(c.get("find") or ""), _directors(c))
        wants = c.get("status") == "needs you"
        ok = nf and wants if only_needs else nf
        c["off"] = not ok
        k += int(nf and wants)
        if ok and wants and c.get("group") in needs:
            needs[str(c["group"])] += 1
    for c in extra:
        nf = passes(c.get("repos"), str(c.get("find") or ""), _directors(c))
        wants = c.get("status") == "needs you"
        ok = nf and wants if only_needs else nf
        c["off"] = not ok
        k += int(nf and wants)
        if ok and wants and c.get("group") == "loose":
            needs["in_progress"] += 1
    return k, needs


def _find_miss(view: Mapping[str, Any], find: str, cards: list[Any], repos: set[str]) -> dict[str, Any] | None:
    """An id the find names that no open card holds, with the Repo page's address for it in the archive."""
    found = None
    ref = next(iter(findrule.typed_refs(find)), "")
    if ref:
        held = {x for c in cards for r in [c.get("top") or {}, *(c.get("rows") or ())] if not r.get("archived")
                for q in _refs(r.get("qid")) for x in (q, q.rpartition("#")[2])}  # fmt: skip
        repo, _, tid = ref.rpartition("#")
        listing = entryid.prefix_of(tid)
        # a bare `TD` id reaches no further than it did (§4.4): another repo's `SL-4` is its entry only where that repo
        # is picked, so the archive is offered beside it
        near = (h for h in held if repo or listing != entryid.PREFIX or h.rpartition("#")[0] in repos)
        if ref not in held and not any(entryid.same_word(ref, h) for h in near):
            # a repo that does not list the prefix has no such entry to link
            where = [r for r in ([repo] if repo else view.get("repos") or ()) if listing in entryid.prefixes_of(r)]
            found = {"id": tid, "repos": [{"name": r, "url": f"/repo/{quote(r)}#{tid}"} for r in where]}
    return found


def _shown_in(view: Mapping[str, Any]) -> dict[str, Any]:
    """Each group's share while a pick or a find is on (§4.5 screen 12 *Groups*: *Up next (4 of 28)*)."""
    loose = view.get("loose") or ()
    done = (view.get("completed") or {}).get("lines") or ()
    return {
        "in_progress": sum(1 for c in [*(view.get("in_progress") or ()), *loose] if not c["off"]),
        "waiting": sum(1 for c in view.get("waiting") or () if not c["off"]),
        "up_next": sum(1 for c in view.get("up_next") or () if not c["off"]),
        "completed": {w: sum(ln["n"] for ln in done if w in ln["wins"] and not ln["off"]) for w in WINDOWS},
    }


def apply_picks(view: dict[str, Any], picks: Mapping[str, Any], teams: Mapping[str, str]) -> dict[str, Any]:
    """Mark what the picks hide (`off`), never drop it: a move's neighbours are the whole Up next order,
    whatever a filter hides (§4.4 *A move lands*). A card passes when its status fits `filter` (*needs you*,
    the switch), one of its repos is a picked chip's — a team's repo (`teams`: name → repo), and a name no
    team holds is a repo, which is what a repo chip is (TD-1287) — and every word of `find` is in its ids and
    titles. The **Director** chip (`@director`, TD-1935) adds to the team chips: a card passes it while it carries
    the director's open mail (`wants.director`), and nothing else does. A completed line passes by the chips and the
    find, and by none while the switch is on: nothing on it needs the person. `find_miss` is an id the find names
    that no open card holds, with the Repo page's address for it in the archive (one per repo where the id names
    none)."""
    repos: set[str] = set()
    by_director = DIRECTOR_PICK in (picks.get("team") or ())
    if picks.get("team"):
        repos = {teams.get(t, t) for t in picks["team"] if t != DIRECTOR_PICK} - {""} or {"\0"}
    words = [_find_word(w) for w in str(picks.get("find") or "").split()]

    def by_repo_find(card_repos: Any, text: str, director: bool = False) -> bool:
        if repos and not repos & set(card_repos or ()) and not (by_director and director):
            return False
        return all(_finds(w, text) for w in words)

    cards = [*(view.get("in_progress") or ()), *(view.get("waiting") or ()), *(view.get("up_next") or ())]
    extra = [*(view.get("kept") or ()), *(view.get("loose") or ())]  # each *needs you* (TD-1468)
    k, needs = _mark_cards(cards, extra, by_repo_find, picks.get("filter") == "needs-you")
    status_pick = bool(picks.get("filter"))
    for ln in (view.get("completed") or {}).get("lines") or ():
        ln["off"] = status_pick or not by_repo_find([ln.get("repo")], str(ln.get("find") or ""))
    for o in view.get("other") or ():
        o["off"] = status_pick or bool(repos) or bool(words)
    view["find_miss"] = _find_miss(view, str(picks.get("find") or ""), cards, repos)
    view["picks"] = dict(picks)
    view["shown"] = sum(1 for c in [*cards, *extra] if not c["off"])  # a kept card is shown too (TD-1468)
    view["shown_in"] = _shown_in(view)
    view["filtered"] = bool(picks.get("filter") or picks.get("team") or words)
    # the summary line counts the cards shown (§4.5 screen 12 *The page's top section is one block*, TD-1311)
    shown_in = view["shown_in"]
    view["bar"] = summary_bar({g: (shown_in[g], needs[g]) for g in needs}, view["shown"])
    view["summary"] = {"cards": view["shown"], "needs": k, "of": int((view.get("n") or {}).get("cards") or 0)}
    view["sumwords"] = summary_words(view["bar"], view["summary"], view["filtered"])
    return view


# Up next's first paint (§4.5 screen 12 *Up next*: *Only what is shown*, TD-3223, built by TD-3246): a load and a
# re-read send the first thirty Up next cards and a stub for each of the rest, every count whole; a load of
# thirty-five cards or fewer is sent whole, since a line for five cards or fewer is not worth its read
UP_NEXT_SHOWN = 30
UP_NEXT_WHOLE_AT = 35
# Waiting's the same way (screen 12 *Waiting*: *Only what is shown*, TD-3324, built by TD-3330): its first ten, and a
# load is whole only where Waiting has fifteen cards or fewer too (*A page is cut or whole as one*)
WAITING_SHOWN = 10
WAITING_WHOLE_AT = 15
# Recently completed's lines the same way (screen 12 *Recently completed*: *Only the window's newest thirty lines are
# sent*, TD-3324, built by TD-3331): the window's newest thirty, and a load is whole only where the day window holds
# thirty-five lines or fewer too
COMPLETED_SHOWN = 30
COMPLETED_WHOLE_AT = 35

# the states of an item the person answered that a session has yet to act on (§4.5 screen 12 *The block*)
ANSWERED_CASES = ("waiting", "handed", "applying")


def _item_tag(m: Mapping[str, Any]) -> tuple[str, bool]:
    """An item's key and whether it opens a message page (`row_key`), so a stub names it as the card names it
    (`AO.qUnitKey`)."""
    return str(m.get("key") or ""), bool(m.get("page"))


def acted_on(wants: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The items the person answered that the Inbox lists as *waiting on them* (a board line landing, TD-3494): no
    note, since the Queue's card draws each with its press line until it leaves."""
    xs = (wants.get("read") or {}).get("waiting") or ()
    return [m for m in xs if isinstance(m, Mapping) and m.get("case") in ANSWERED_CASES]


def note_ids(wants: Mapping[str, Any]) -> list[str]:
    """The Read notes on a card, by the message page's id: none is drawn on the Queue (§4.5 screen 12, TD-3494)."""
    xs = [m for sec in READ_LINES for m in (wants.get("read") or {}).get(sec) or () if isinstance(m, Mapping)]
    xs = [m for m in xs if m not in acted_on(wants)]
    return [k for m in xs for k, page in [_item_tag(m)] if k and page]


def up_next_stub(c: Mapping[str, Any]) -> dict[str, Any]:
    """A card past the thirty as its stub (§4.5 screen 12 *Up next*: *Only what is shown*): its id, its open members
    (`ids`), every archived row it draws (`done`: its ✓ n done fold's, and an archived parent drawn in place), every
    mail item it draws that opens a message page (`msgs`, in the card's order: Decide, Do, the person's own and the
    answered), every Read note it holds and does not draw (`notes`, TD-3494: `/queue#<id>` lands on the card), its
    repos, its status, whether it carries the director's open mail, the keys of its Decide and Do items (`keys`), and
    its *stalled* link (`stalled`, `{id, title}`) only where it has one."""
    w = c.get("wants") or {}
    blocks = [w.get("decide"), w.get("do"), w.get("with_you"), w.get("answered"), acted_on(w)]
    msgs = [k for b in blocks for m in b or () if isinstance(m, Mapping) for k, page in [_item_tag(m)] if k and page]
    asks = [m for b in ("decide", "do") for m in w.get(b) or () if isinstance(m, Mapping)]
    keys = [k for m in asks if (k := _item_tag(m)[0])]
    out = {
        "id": str(c["id"]),
        "ids": [str(x) for x in c.get("ids") or ()],
        "done": [str(r.get("qid") or "") for r in c.get("rows") or () if r.get("archived") and r.get("qid")],
        "msgs": msgs,
        "repos": [str(r) for r in c.get("repos") or ()],
        "status": str(c.get("status") or ""),
        "director": bool(w.get("director")),
        "keys": keys,
    }
    if notes := note_ids(w):
        out["notes"] = notes
    # the card's *stalled* as the server draws it, a link to its holder with its title (§4.5a *Queue card: stalled's
    # hover*, TD-3421): only on a card that has one, so every other stub keeps its bytes
    if c.get("status") == "stalled" and isinstance(sh := c.get("stalled_holder"), Mapping):
        out["stalled"] = {"id": str(sh.get("id") or ""), "title": stalled_title(sh)}
    return out


def page_whole(view: Mapping[str, Any], *, whole: bool, load: bool) -> bool:
    """Whether a reading is sent whole, every group at once (§4.5 screen 12 *Up next*: *A page is cut or whole as
    one*, TD-3324): `whole` (`open=up_next`, or a load with a find), or a load with Up next within `UP_NEXT_WHOLE_AT`,
    Waiting within `WAITING_WHOLE_AT` and the day window's completed lines within `COMPLETED_WHOLE_AT` (TD-3331); a
    re-read otherwise is cut, however few are past each group's n."""
    if whole:
        return True
    day = sum(1 for ln in (view.get("completed") or {}).get("lines") or () if "day" in (ln.get("wins") or ()))
    return load and (
        len(view.get("up_next") or ()) <= UP_NEXT_WHOLE_AT
        and len(view.get("waiting") or ()) <= WAITING_WHOLE_AT
        and day <= COMPLETED_WHOLE_AT
    )


# a cut group's keys: its cards, how many it draws, its stubs and the stubs the picks pass (its *+n more* line)
_CUTS = {"up_next": (UP_NEXT_SHOWN, "past", "more"), "waiting": (WAITING_SHOWN, "wpast", "wmore")}


def cut_group(view: dict[str, Any], group: str, picks: Mapping[str, Any], teams: Mapping[str, str]) -> dict[str, Any]:
    """One group cut to what the first paint draws (§4.5 screen 12 *Up next* and *Waiting*: *Only what is shown*),
    after `apply_picks` has counted it whole: its first n cards in the drawn order, Up next's in turns (`UP_NEXT_SHOWN`,
    `WAITING_SHOWN`) — the
    first n a team chip or the switch passes (`team=`, `filter=needs-you`), each at its place, where the request
    carries one — and a stub (`up_next_stub`) for every other card of the group in that order, under `past` (Up next)
    or `wpast` (Waiting), None where nothing is past the n; `more` / `wmore` the stubs the picks pass (the group's
    *+n more* line, a find leaving every stub). The group's whole order (`upnext`, `waits`) is kept."""
    shown, past_key, more_key = _CUTS[group]
    cards = list(view.get(group) or ())
    if picks.get("filter") or picks.get("team"):
        passed = [c for c in cards if card_passes(c, picks, teams)]
        drawn = {id(c) for c in passed[:shown]}
    else:
        drawn = {id(c) for c in cards[:shown]}
    past = [c for c in cards if id(c) not in drawn]
    view[group] = [c for c in cards if id(c) in drawn]
    view[past_key] = [up_next_stub(c) for c in past] or None  # nothing past the n: the group is drawn whole
    view[more_key] = sum(1 for c in past if card_passes(c, picks, teams))
    return view


def line_stub(ln: Mapping[str, Any]) -> dict[str, Any]:
    """A completed line past the window's newest thirty (§4.5 screen 12 *Recently completed*, TD-3331): what the picks,
    the window picker's counts, the heading's share and an anchor read of it — its key (`data-key`), its entries' ids,
    its `n`, its repos and its windows (`data-w`)."""
    return {
        "key": f"{ln.get('kind')}:{ln.get('show')}",
        "ids": list(ln.get("ids") or ()),
        "n": int(ln.get("n") or 1),
        "repos": [str(ln.get("repo") or "")],
        "w": list(ln.get("wins") or ()),
    }


def cut_lines(view: dict[str, Any], picks: Mapping[str, Any]) -> dict[str, Any]:
    """Recently completed's sent window cut on a stubbed reading (§4.5 screen 12 *Recently completed*: *Which rule sends
    the lines*, TD-3331), after `apply_picks` has marked each line and `send_window` picked the window: a request with
    a find sends the window's lines whole (a stub holds no words for it); one with the switch sends every line as a stub
    (the switch passes no line, so none is drawn and `more` is 0); any other draws the window's newest `COMPLETED_SHOWN`
    the team chips pass and stubs the rest (`line_stub`). `completed.sent` is what is drawn, `completed.past` the stubs
    newest first (None where nothing is past), `completed.more` the stubs the picks pass (*+n more completed*)."""
    done = view.setdefault("completed", {"lines": [], "counts": {}})
    sent = list(done.get("sent") if done.get("sent") is not None else done.get("lines") or ())
    if picks.get("find"):
        return view
    if picks.get("filter"):
        drawn: list[Mapping[str, Any]] = []
    else:
        drawn = [ln for ln in sent if not ln.get("off")][:COMPLETED_SHOWN]
    keep = {id(ln) for ln in drawn}
    past = [ln for ln in sent if id(ln) not in keep]
    done["sent"] = drawn
    done["past"] = [line_stub(ln) for ln in past] or None  # nothing past the thirty: the window is drawn whole
    done["more"] = 0 if picks.get("filter") else sum(1 for ln in past if not ln.get("off"))
    return view


def bound_queue(
    view: dict[str, Any], picks: Mapping[str, Any], teams: Mapping[str, str], *, whole: bool, load: bool
) -> dict[str, Any]:
    """The Queue cut to what the first paint draws, as one page (§4.5 screen 12 *Up next*: *A page is cut or whole as
    one*): the page's judgement (`page_whole`) made once, then Up next and Waiting each cut at its own n (`cut_group`)
    and Recently completed's window at its newest thirty (`cut_lines`, TD-3331), or none of them (`past` and `wpast`
    None, `more` and `wmore` 0, `completed.past` None)."""
    for _, past_key, more_key in _CUTS.values():
        view[past_key], view[more_key] = None, 0
    done = view.setdefault("completed", {"lines": [], "counts": {}})
    done["past"], done["more"] = None, 0
    if page_whole(view, whole=whole, load=load):
        return view
    for group in _CUTS:
        cut_group(view, group, picks, teams)
    return cut_lines(view, picks)
