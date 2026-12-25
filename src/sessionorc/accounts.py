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

ABOUT_MAX = 300
TITLES_MAX = 300
README = "README.md"
PERSONAL = "Personal"
PERSONAL_ABOUT = "What is no project's: the person's own errands."


def clip(text: str) -> str:
    """`text` as one line, at most `ABOUT_MAX` characters, an ellipsis where it was cut."""
    line = " ".join(text.split())
    return line if len(line) <= ABOUT_MAX else line[: ABOUT_MAX - 1].rstrip() + "…"


_FENCE = re.compile(r"(`{3,}|~{3,})")
_HEADING = re.compile(r"#{1,6}(\s|$)")
_UNDERLINE = re.compile(r"(=+|-+)\s*$")  # a setext heading's, under the line it makes a heading
_RULE = re.compile(r"([-*_])(\s*\1){2,}$")
_LIST = re.compile(r"([-*+]|\d{1,9}[.)])\s")
_TABLE_RULE = re.compile(r"\|?\s*:?-+:?\s*(\|\s*:?-*:?\s*)+$")
_DEFINITION = re.compile(r"\[[^\]]+\]:\s")
_COMMENT = re.compile(r"<!--.*?(-->|\Z)", re.DOTALL)
_IMAGE = re.compile(r"!\[[^\]]*\](\([^)]*\)|\[[^\]]*\])")
_LINK = re.compile(r"\[([^\]]*)\](\([^)]*\)|\[[^\]]*\])")
_TAG = re.compile(r"</?[A-Za-z][^<>]*>")


def _plain(text: str) -> str:
    """Inline markdown read as its words: images and tags gone, a link its text, no emphasis or code marks."""
    text = _LINK.sub(r"\1", _IMAGE.sub("", text))
    text = _TAG.sub("", text)
    return " ".join(re.sub(r"\*\*|__|`|(?<!\w)[*_]|[*_](?!\w)", "", text).split())


def readme_paragraph(text: str) -> str:
    """The first paragraph of prose of a README, as one plain line; "" where it has none. Headings, badges, images,
    tables, lists, quotes, code, HTML and front matter are not prose."""
    lines = _COMMENT.sub("\n", text.replace("\r\n", "\n")).split("\n")
    if lines and lines[0].strip() == "---":  # front matter
        end = next((i for i, x in enumerate(lines[1:], 1) if x.strip() in ("---", "...")), None)
        lines = lines[end + 1 :] if end is not None else lines
    blocks: list[list[str]] = [[]]
    fence = ""
    for raw in lines:
        line = raw.strip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = ""
            continue
        if m := _FENCE.match(line):
            fence = m.group(1)
            blocks.append([])
        elif not line or _HEADING.match(line):
            blocks.append([])
        elif _UNDERLINE.match(line) and blocks[-1]:
            blocks[-1] = []  # what stood above was a heading
        elif _RULE.match(line) or (not blocks[-1] and raw.startswith(("    ", "\t"))):
            blocks.append([])
        else:
            blocks[-1].append(line)
    for block in blocks:
        if not block or block[0].startswith(("|", ">", "<")) or _LIST.match(block[0]):
            continue
        if len(block) > 1 and _TABLE_RULE.match(block[1]):
            continue
        words = _plain(" ".join(x for x in block if not _DEFINITION.match(x)))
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
    read = io[1]
    text = read(name)
    if text is not None and (about := yml_about(text)):
        return clip(about)
    readme = read(README)
    return clip(readme_paragraph(readme)) if readme is not None else ""


def person_about(doc: Mapping[str, Any], name: str) -> str:
    """The person's own line for the repo of that directory name, "" where they wrote none."""
    return str(settings_mod.repos(dict(doc)).get(name, {}).get("about") or "")


def service_teams(doc: Mapping[str, Any], defined: Mapping[str, Any] | None = None) -> dict[str, list[str]]:
    """`{repo: its teams}`, by name: each switched team of `settings.yml` by its `repo`, and `defined`
    (`{repo: [teams]}`, the definitions a client read), a switched team's setting standing over its definition."""
    held: dict[str, str] = {}
    teams = doc.get("teams")
    for team, entry in teams.items() if isinstance(teams, Mapping) else ():
        if isinstance(entry, Mapping) and teamstore.switched(doc, str(team)):
            held[str(team)] = Path(str(entry.get("repo")).strip()).name
    out: dict[str, set[str]] = {}
    for repo, names in (defined or {}).items():
        out.setdefault(str(repo), set()).update(str(n) for n in names if str(n) not in held)
    for team, repo in held.items():
        out.setdefault(repo, set()).add(team)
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
    out: list[dict[str, Any]] = []
    for root in roots:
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
    # Personal, set or not (§4.9f *The accounts*). Its repo, and so its entries, come with TD-3640.
    out.append({"repo": PERSONAL, "root": "", "about": PERSONAL_ABOUT, "teams": [], "entries": [], "more": 0})
    return out
