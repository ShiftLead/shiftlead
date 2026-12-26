"""An id that comes in, turned into its entry's own spelling (design §4.4 *An entry's id carries its repo's short
name*; TD-3604): by an RPC, a CLI argument, a mail's `about` or a claim. Pure: what the repos hold is passed in.

Two readings, never one with a guess at which it was handed: an id **typed as an id** reaches past its own repo
(`typed`); one **in prose** does not (`entryid.read` with the text's repo's prefixes)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from sessionorc import entryid


@dataclass(frozen=True)
class Repo:
    """What the home knows of one repo's ids: its ledger's prefixes (the current one first, `TD` last) and, for a
    repo that has a name of its own, the ids its ledger holds, open and archived. `given` are the ids the home gave
    it (`ids.json`), read only for a number the ledger does not hold."""

    name: str
    prefixes: tuple[str, ...] = entryid.PREFIXES
    ids: tuple[str, ...] = ()
    given: Callable[[], Iterable[str]] = field(default=lambda: (), compare=False)


def repos_of(
    facts: Mapping[str, Mapping[str, object]], given: Callable[[str, str], Callable[[], Iterable[str]]] | None = None
) -> dict[str, Repo]:
    """The `Repo` of each of the home's repo facts (`{root: reading}`, as the `repos` RPC serves them), by name.
    `given` makes a repo's `Repo.given` from its root and remote; the home alone holds those."""
    out: dict[str, Repo] = {}
    for root, reading in facts.items():
        led = reading.get("ledger")
        led = led if isinstance(led, Mapping) else {}
        name = root.rstrip("/").rpartition("/")[2]
        out[name] = Repo(
            name,
            tuple(led.get("prefixes") or entryid.PREFIXES),
            tuple(led.get("ids") or ()),
            given(root, str(reading.get("remote") or "")) if given else lambda: (),
        )
    return out


def named(repos: Iterable[Repo]) -> bool:
    """Whether any repo has a short name. Where none does, every id is read as it was before there were any."""
    return any(len(r.prefixes) > 1 for r in repos)


def spelling(tid: str, repo: Repo) -> str:
    """`tid`, a typed id of `repo`, as its entry is spelled: by number from the ledger, else from the ids the home
    gave, else as typed, in capitals. ValueError for a prefix the repo does not list. A repo with no name of its own
    takes the id as typed."""
    if len(repo.prefixes) == 1:
        return entryid.norm(tid)
    if entryid.prefix_of(tid) not in repo.prefixes:
        raise ValueError(f"{tid}: {entryid.prefix_of(tid)} is no prefix of {repo.name}, which has "
                         f"{', '.join(repo.prefixes)}")  # fmt: skip
    held = entryid.spelled(tid, repo.ids)
    if held != entryid.norm(tid) or held in {entryid.norm(i) for i in repo.ids}:
        return held
    return entryid.spelled(tid, repo.given())


def typed(ref: str, here: str, repos: Mapping[str, Repo]) -> str:
    """`ref`, typed as an id in a call made in (or naming) the repo `here`, as it is stored: the entry's own spelling,
    qualified `<repo>#<id>` where it is another repo's. Anything that is no id is `ref` unchanged.

    A bare id is `here`'s where it lists the prefix, `TD` always; else the one repo the home reads that lists it, and
    two such repos or none are refused, naming the two, or the prefixes there are."""
    repo_name, hash_, tid = ref.rpartition("#")
    if not entryid.is_id(tid) or not named(repos.values()):
        return ref
    if hash_:
        other = repos.get(repo_name.rpartition("/")[2])
        return f"{repo_name}#{spelling(tid, other)}" if other else ref
    prefix = entryid.prefix_of(tid)
    own = repos.get(here)
    if own and prefix in own.prefixes:
        return spelling(tid, own)
    if prefix == entryid.PREFIX:
        return entryid.norm(tid)
    listing = sorted(n for n, r in repos.items() if prefix in r.prefixes)
    if len(listing) == 1:
        return f"{listing[0]}#{spelling(tid, repos[listing[0]])}"
    if listing:
        raise ValueError(f"{tid}: {' and '.join(listing)} both list {prefix}: say which, as <repo>#{entryid.norm(tid)}")
    there = sorted({p for r in repos.values() for p in r.prefixes})
    raise ValueError(f"{tid}: no repo lists the prefix {prefix}; there are {', '.join(there)}")
