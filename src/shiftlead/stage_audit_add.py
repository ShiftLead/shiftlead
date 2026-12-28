"""Whether an audit's run can still add findings to an open entry (design §4.9c *A later run adds to an open entry in
place of filing another*, TD-4357).

One test, `cannot_add`, made of the entry on the default branch, the repo's open stage records and the live claims. It
is read afresh each time and never kept: at the run's end (`stage_audit_filing.refusal`), just before the home merges
the filing pull request (`stage_audit_pass.land_filing`), and at the end and the merge of a `filing` job that takes it
over (`merge_check`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import entryid, mail
from sessionorc import ledgerboard as lb
from sessionorc.instants import instant
from sessionorc.models import is_ended
from shiftlead.stage_audit_filing import kept, lines_of, section

RULE = "§4.9c *A later run adds to an open entry in place of filing another*"
CURE = "put those lines in a new entry, under an id `ao td reserve` gives, and give the entry back its lines"

# `{tid: (the default branch's findings lines, the pull request's)}`, of each open entry whose list it changes
Lists = Mapping[str, tuple[Sequence[str], Sequence[str]]]


def grown(lists: Lists) -> list[str]:
    """The entries whose list gained a line, or had one rewritten."""
    return [tid for tid, (was, now) in lists.items() if Counter(now) - Counter(was)]


def claimed_refs(
    sessions: Iterable[Any], root: Path | str, others: Iterable[str] = (), now: datetime | None = None
) -> set[str]:
    """The entry references of `root`'s repo that a live session holds by an unexpired declared claim (§4.8 *A claim
    is a lease*, read as the host agent's `_live_claims` reads it). `sessions` are records or their views, and
    `others` the references other homes' live sessions claim (§4.4c)."""
    now = now or datetime.now(UTC)
    repo = Path(root).name
    out = {ref for of, ref in (mail.claim_key(o, repo) for o in others) if of == repo.casefold()}
    for s in sessions:
        if is_ended(s):
            continue
        get = s.get if isinstance(s, Mapping) else lambda k, s=s: getattr(s, k, None)
        theirs = mail.claim_repo(s, {repo: str(root)})
        for p in get("progress") or []:
            read = p.get if isinstance(p, Mapping) else lambda k, p=p: getattr(p, k, None)
            at = instant(read("at"))
            if read("status") != "claimed" or read("source") != "declared" or at is None or now - at >= mail.LEASE_TTL:
                continue
            of, ref = mail.claim_key(str(read("ref") or ""), theirs)
            if of in ("", repo.casefold()):
                out.add(ref)
    return out


def cannot_add(
    tid: str, text: str | None, record: Mapping[str, Any] | None, claimed: Collection[str], repo: str = ""
) -> str | None:
    """Why nothing can be added to the entry `tid`, or None. `text` is its file on the default branch (None: no open
    entry there), `record` its stage record, `claimed` the references live claims hold."""
    if text is None:
        return f"{tid} is no open entry on the default branch"
    found = lb.entries(text)
    fields = found[0]["fields"] if len(found) == 1 else {}
    if not section(text, "Group"):
        return f"{tid} has no `**Group:**`"
    kind = lb.first_word(fields.get("kind"))
    if kind != "build":
        return f"{tid} is `Kind: {kind or 'none'}`, not `build`"
    if fields.get("blocked by", "").strip() not in ("", "—", "-"):
        return f"{tid} has a blocker in its `**Blocked by:**`"
    if record is not None and not record.get("closed_at"):
        return f"{tid} has an open stage record: a build has begun it"
    prefixes = entryid.prefixes_of(repo)
    if any(entryid.same(ref, tid, prefixes) for ref in claimed):
        return f"{tid} is claimed by a live session"
    return None


def changed_lists(
    files: Sequence[str],
    ledger: str,
    at_base: Callable[[str], str | None],
    at_head: Callable[[str], str | None],
) -> dict[str, tuple[list[str], list[str]]]:
    """The `Lists` of a pull request that changes `files`: each entry file under `ledger` (the archive's none) that is
    on the default branch, open or since archived, and whose findings differ at the head. `at_base` and `at_head` read
    a file there (None: absent); an entry archived on the default branch reads as with no list left."""
    out: dict[str, tuple[list[str], list[str]]] = {}
    for f in files:
        folder, _, name = f.rpartition("/")
        m = re.fullmatch(entryid.FILE_FROM_1, name)
        if folder != ledger.rstrip("/") or m is None:
            continue
        was = at_base(f)
        if was is None and at_base(f"{folder}/archive/{name}") is None:
            continue  # a file the pull request adds: a new entry
        now = at_head(f)
        if now is None:
            continue  # taken out by the pull request, which adds nothing to it
        lists = (lines_of(was), lines_of(now))
        if was is None or lists[0] != lists[1]:
            out[m.group(1)] = lists
    return out


def lists_of(pr: Any, facts: Any, ledger: str) -> dict[str, tuple[list[str], list[str]]]:
    """`changed_lists` of the pull request `pr` as the forge holds it now."""
    return changed_lists(pr.files, ledger, lambda f: facts.text_at(f, pr.base), lambda f: facts.text_at(f, pr.head))


def audit_filings(store: Any) -> set[int]:
    """The numbers of the pull requests the repo's audit runs have handed on and the home still holds."""
    out: set[int] = set()
    for run in store.audits().values():
        for n in (run.get("filing"), *(i.get("pr") for i in run.get("handed") or [] if isinstance(i, Mapping))):
            if isinstance(n, int):
                out.add(n)
    return out


def begun_refusal(
    pr: Any, facts: Any, ledger: str, store: Any, claimed: Callable[[], Collection[str]], repo: str = ""
) -> str | None:
    """Why the filing pull request `pr` is not to be merged, or ended, as it stands: an entry it lengthens can no longer
    be added to, or an old line of an open entry is changed or taken out. A read that fails raises."""
    lists = lists_of(pr, facts, ledger)
    longer = grown(lists)
    for tid, (was, now) in lists.items():
        if tid in longer:
            text = facts.text_at(f"{ledger.rstrip('/')}/{tid}.md", pr.base)
            if why := cannot_add(tid, text, store.entry(tid), claimed(), repo):
                return f"#{pr.number} adds findings to an entry that can no longer take them: {why}; {CURE} ({RULE})"
        if not kept(was, now):
            return (
                f"#{pr.number} changes or takes out a line {tid} already had: give the entry back its lines, word for "
                f"word and in order ({RULE})"
            )
    return None


def merge_check(
    store: Any, root: Path | str, claimed: Callable[[], Collection[str]], facts: Any = None
) -> Callable[[int], str | None]:
    """`begun_refusal` for the pull request `number` where it is an audit's filing, for the home's merge: None for any
    other. A pull request or a ledger that cannot be read raises, which the merge takes as no reading."""

    def check(number: int) -> str | None:
        if number not in audit_filings(store):
            return None
        from shiftlead.stage_end import ForgeFacts, Records  # `stage_end` reads the audit's end, which reads this

        reader = facts or ForgeFacts(root)
        pr = reader.pull_request(None, number)
        if pr is None:
            raise RuntimeError(f"pull request #{number} could not be read")
        return begun_refusal(pr, reader, Records.of(root).ledger, store, claimed, Path(root).name)

    return check
