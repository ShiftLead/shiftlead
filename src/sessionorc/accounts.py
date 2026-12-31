"""The accounts: what each project is (design §4.9f *The accounts*, TD-3634).

`repo_accounts()` writes, once for every seat that works across projects, a short account of each registered checkout
and of Personal: `about`, the teams that service it, and its open entries' ids and titles in rank order. The director's
Org block takes `about` and `teams` from it (`sessionorc.brief.org_block`), the Repo page draws the line, and the
sorter (TD-3636) takes all of it.

A repo's own line is read at origin's default branch with the repo's other facts (`repo_about`, kept on the repo
reading); the person's, `repos.<repo>.about` in `settings.yml`, is read here at each call and wins. No model writes one.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from sessionorc import entryid, hosts, paths, store, teamstore, yamltext
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from sessionorc import settings as settings_mod

log = logging.getLogger(__name__)

TITLES_MAX = 300
PARAGRAPH_MAX = 4000  # as much of a paragraph as is read for links: unclosed brackets cost the square of its length
README = "README.md"
PERSONAL = "Personal"
PERSONAL_ABOUT = "What is no project's: the person's own errands."


_FENCE = re.compile(r"(`{3,}|~{3,})")
_HEADING = re.compile(r"#{1,6}(\s|$)")
_UNDERLINE = re.compile(r"(=+|-+)\s*$")  # a setext heading's, under the line it makes a heading
_RULE = re.compile(r"([-*_])(\s*\1){2,}$")
_LIST = re.compile(r"([-*+]|\d{1,9}[.)])\s")
# what ends a paragraph with no blank line before it: a bullet, a list numbered from 1 (another number is prose that
# wrapped there), a quote, a table's row, a block of HTML
_INTERRUPTS = re.compile(r"([-*+]|1[.)])\s|[>|]|</?(div|dl|h[1-6]|ol|p|table|ul|details)\b", re.IGNORECASE)
# the line under a table's head. A cell's spaces can be split one way only: it runs on any README, inside the host
# agent, and `re` holds the GIL while it backtracks
_TABLE_RULE = re.compile(r"\|?\s*:?-+:?\s*(\|\s*(:?-+:?\s*|:{1,2}\s*)?)+$")
# a tag that opens a sentence, not a block of HTML
_INLINE_OPEN = re.compile(r"<(a|abbr|b|code|em|i|img|kbd|q|small|span|strong|sub|sup|u)(?=[\s/>])", re.IGNORECASE)
_DEFINITION = re.compile(r"\[[^\]]+\]:\s")
_COMMENT = re.compile(r"<!--.*?(-->|\Z)", re.DOTALL)
_TARGET = r"(\((?:[^()]|\([^()]*\))*\)|\[[^\]]*\])"  # a link's (url), one pair of brackets in it, or its [label]
_IMAGE = re.compile(r"!\[[^\]]*\]" + _TARGET)
_LINK = re.compile(r"\[([^\]]*)\]" + _TARGET)
_AUTOLINK = re.compile(r"<([A-Za-z][A-Za-z0-9+.-]+:[^<>\s]*|[^<>\s@]+@[^<>\s@]+)>")
_TAG = re.compile(r"</?[A-Za-z][^<>]*>")


def _plain(text: str) -> str:
    """Inline markdown read as its words: images and tags gone, a link its text, no emphasis or code marks."""
    text = _LINK.sub(r"\1", _IMAGE.sub("", text))
    text = _TAG.sub("", _AUTOLINK.sub(r"\1", text))
    return " ".join(re.sub(r"\*\*|__|`|(?<!\w)[*_]|[*_](?!\w)", "", text).split())


def readme_paragraph(text: str) -> str:  # noqa: C901 — TD-3722
    """The first paragraph of prose of a README, as one plain line; "" where it has none. Headings, badges, images,
    tables, lists, quotes, code, blocks of HTML and front matter are not prose."""
    lines = _COMMENT.sub("\n", text.replace("\r\n", "\n")).split("\n")
    if lines and lines[0].strip() == "---":  # front matter
        end = next((i for i, x in enumerate(lines[1:], 1) if x.strip() in ("---", "...")), None)
        lines = lines[end + 1 :] if end is not None else lines
    blocks: list[list[str]] = [[]]
    fence = ""
    listed = False  # a list is open: what is indented under it is its items', not prose
    for raw in lines:
        line = raw.strip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = ""
            continue
        indented = raw.startswith(("  ", "\t"))
        if line and (not blocks[-1] or _INTERRUPTS.match(line) or (_HEADING.match(line) and not indented)):
            if _LIST.match(line):
                listed = True
            elif not indented:
                listed = False
            elif listed:
                line = f"- {line}"  # an item's further paragraph: passed over with its list
        if m := _FENCE.match(line):
            fence = m.group(1)
            blocks.append([])
        elif not line or _HEADING.match(line):
            blocks.append([])
        elif _UNDERLINE.match(line) and blocks[-1]:
            blocks[-1] = []  # what stood above was a heading
        elif _RULE.match(line) or (not blocks[-1] and raw.startswith(("    ", "\t"))):
            blocks.append([])
        elif _INTERRUPTS.match(line):
            blocks.append([line])
        elif blocks[-1] and _TABLE_RULE.match(line):
            header = blocks[-1].pop()  # the line above is the table's head, not the paragraph's end
            blocks.append([header, line])
        else:
            blocks[-1].append(line)
    for block in blocks:
        if not block or _LIST.match(block[0]):
            continue
        if block[0].startswith(("|", ">")):
            continue
        if block[0].startswith("<") and not (_AUTOLINK.match(block[0]) or _INLINE_OPEN.match(block[0])):
            continue
        if len(block) > 1 and _TABLE_RULE.match(block[1]):
            continue
        words = _plain(" ".join(x for x in block if not _DEFINITION.match(x))[:PARAGRAPH_MAX])
        if any(c.isalnum() for c in words):
            return words
    return ""


def yml_about(text: str) -> str:
    """The `about:` of a `.shiftlead.yml`'s text; "" where it has none, or none that is a string. A value of another
    kind is refused by name where the file is loaded (`shiftlead.repoconfig`), not here."""
    try:
        doc = yamltext.load(text)
    except yaml.YAMLError:
        return ""
    about = doc.get("about") if isinstance(doc, dict) else None
    return " ".join(about.split()) if isinstance(about, str) else ""


def repo_about(root: str | Path) -> str | None:
    """The repo's own line, cut: `about:` in its `.shiftlead.yml`, else its README's first paragraph of prose, both at
    origin's default branch (the working tree where there is none, as the ledger is read). "" where it has neither;
    None where git could not be asked, so the caller keeps what it had."""
    ref = ledger_mod.default_ref(root)
    name = paths.repo_file(root).name
    if ref is None:
        io = ledger_mod.fs_io(root)
    else:
        got = ledger_mod.git_io(root, ref)
        if got is None:
            return None
        io = got
    ls, read = io
    there = ls("") or []
    text = read(name)
    if text is None and name in there:
        return None  # listed and not read: git or the disk failed, which is not a file that is absent
    if text is not None and (about := yml_about(text)):
        return settings_mod.clip_about(about)
    readme = read(README)
    if readme is None:
        return None if README in there else ""
    return settings_mod.clip_about(readme_paragraph(readme))


def person_about(doc: Mapping[str, Any], name: str) -> str:
    """The person's own line for the repo of that directory name, "" where they wrote none."""
    return str(settings_mod.repos(dict(doc)).get(name, {}).get("about") or "")


def service_teams(doc: Mapping[str, Any], defined: Mapping[str, Any] | None = None) -> dict[str, list[str]]:
    """`{repo: its teams}`, by name: each switched team of `settings.yml` by its `repo`, and `defined`
    (`{repo: [teams]}`, the definitions a client read), a switched team's setting standing over its definition."""
    switched = teamstore.switched_by_repo(doc)
    held = {team for names in switched.values() for team in names}
    out: dict[str, set[str]] = {}
    for repo, names in (defined or {}).items():
        out.setdefault(str(repo), set()).update(str(n) for n in names if str(n) not in held)
    for repo, names in switched.items():
        out.setdefault(Path(repo).name, set()).update(names)
    return {repo: sorted(names, key=str.casefold) for repo, names in out.items() if names}


def _entries(reading: Mapping[str, Any]) -> list[dict[str, str]]:
    """The reading's open entries as `{id, title}`, in rank order (§4.4 *The rank is the pick order*)."""
    got = (reading.get("ledger") or {}).get("entries")
    entries = [e for e in got if isinstance(e, dict) and e.get("id")] if isinstance(got, list) else []
    entries.sort(key=lambda e: (lb.key_order(str(e.get("key") or "")), entryid.number(str(e["id"]))))
    return [{"id": str(e["id"]), "title": str(e.get("title") or "")} for e in entries]


def repo_accounts(
    roots: list[str] | None = None,
    readings: Mapping[str, Any] | None = None,
    doc: Mapping[str, Any] | None = None,
    defined: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """`[{repo, root, about, teams, entries, more}]`, one per registered checkout (`roots`, the registry's), in its
    order, then Personal. `about` is the person's line, else the repo's own as its reading holds it, else "" (the name
    stands alone). `entries` are the open ones' `{id, title}` in rank order, at most `TITLES_MAX`, `more` the number
    left out. `readings` are the home's repo facts, the saved ones where not given."""
    if roots is None:
        try:
            roots = hosts.local_host().repos()
        except (OSError, ValueError):
            roots = []
    if readings is None:
        readings = store.RepoStore().load()
    if doc is None:
        doc = settings_mod.load()
    teams = service_teams(doc, defined)
    mine = settings_mod.personal(dict(doc))
    mine = str(Path(mine).expanduser()) if mine else ""

    def is_mine(root: str) -> bool:
        return bool(mine) and settings_mod.same_checkout(root, mine)

    out: list[dict[str, Any]] = []
    for root in roots:
        if is_mine(root):
            continue  # it is called Personal, below, whatever its folder is called
        name = Path(root).name
        reading = readings.get(root) or {}
        entries = _entries(reading)
        out.append(
            {
                "repo": name,
                "root": root,
                "about": person_about(doc, name) or str(reading.get("about_repo") or ""),
                "teams": teams.get(name, []),
                "entries": entries[:TITLES_MAX],
                "more": max(len(entries) - TITLES_MAX, 0),
            }
        )
    # Personal, set or not (§4.9f *The accounts*), with its entries' titles where one is
    entries = _entries(next((v for r, v in readings.items() if is_mine(r)), {}))
    out.append(
        {
            "repo": PERSONAL,
            "root": mine,
            "about": PERSONAL_ABOUT,
            "teams": [],
            "entries": entries[:TITLES_MAX],
            "more": max(len(entries) - TITLES_MAX, 0),
        }
    )
    return out
