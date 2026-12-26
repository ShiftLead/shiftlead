# ledgerboard v4.2 sha256:54df1ba37a654f12a9ba142bd3514c54ff896a19cbaac04c720cfa4c3f83d838
# SYNCED FILE — canonical copy: ShiftLead/ledgerboard ledgerboard/ledger.py (vendored by agent-cadence as files/scripts/ledgerboard/ledger.py)
# Edit it there and release; an edit made in a consumer's copy is overwritten by the next vendor or sync.
"""The ledger writer: the module's ledger edits, read from and written to files (SPEC *The ledger writer*).

    python3 -m ledgerboard.ledger --pickable | --list | --counts F[,F] | --fields | --summary | --check
                                  [--ledger PATH] [--archive PATH] [--base PATH] [--where F=V]...
                                  [--type T] [--owner O] [--kind K] [--pickable yes|no]
    python3 -m ledgerboard.ledger fmt  [TD-n ...] [--check] [--plan]
    python3 -m ledgerboard.ledger migrate-body [TD-n ...] [--check] [--plan] [--id TD-n [NONCE]]... [--moved-from COMMIT]
                                         [--board DIR]
    python3 -m ledgerboard.ledger take-board --board DIR [--id TD-n [NONCE]]... [--own ITEM]... [--person P]
                                       [--repo NAME] [--also FILE...]
    python3 -m ledgerboard.ledger take-board --put-back --then DIR --now DIR --moved-from COMMIT [--board DIR]
                                       [--repo NAME] [--also FILE...]
    python3 -m ledgerboard.ledger new  --id TD-n --title T --priority P --why FILE|- [--ask FILE|-] [--context FILE|-]
                                       [--fix FILE|-] [--done-when FILE|-] [--type ...] [--added D] [--owner O] [--kind K]
                                       [--status S] [--blocked-by B] [--part-of TD-n] [--location L]
                                       [--field NAME=VALUE]... [--take NONCE]
                                       [--by WHO --session S --words W [--while ID]]
    python3 -m ledgerboard.ledger set  TD-n [--title T] --FIELD VALUE ... [--field NAME=VALUE]... [--ask FILE|-]
                                       [--context FILE|-]
                                       [--by WHO [--answer L] [--board R | --no-board-item | --shared-item]
                                        [--delegate D --scope S]   (a delegated answer, v3.4)
                                        | --by WHO --override WHY | --by WHO --why W]
    python3 -m ledgerboard.ledger split [--archive FILE] [--to DIR] [--also FILE...] [--plan]
    python3 -m ledgerboard.ledger relink FILE... [--was FILE] [--plan]
    python3 -m ledgerboard.ledger lift TD-n --gate G --by WHO [--answer L] [--evidence E]
                                       [--board R | --no-board-item | --shared-item] [--people P,...]
                                       [--answered-by owner|any]
    python3 -m ledgerboard.ledger note TD-n "words"
    python3 -m ledgerboard.ledger edit TD-n --section NAME (--from FILE|- | --remove)
    python3 -m ledgerboard.ledger archive TD-n --why W [--pr N] [--pointer P] [--as-is]
                                          [--superseded-by ID | --dropped] [--also FILE...]
        (a moved ledger gates the live checks that waited, by its Live ref: line)
    python3 -m ledgerboard.ledger reopen TD-n --why W [--also FILE...]
    python3 -m ledgerboard.ledger renumber TD-n --id TD-m [--take NONCE] [--also FILE...]
    python3 -m ledgerboard.ledger prefix NAME
  In a moved ledger (SPEC *Asking, stepping and answering*):
    python3 -m ledgerboard.ledger ask  TD-n --file FILE|- [--person P] [--scope S] [--due D] [--session S] [--release TD-m ...] [--mark NONCE]
    python3 -m ledgerboard.ledger step TD-n (--step S | --last-step S) [--look] [--context FILE|-] [--due D]
                                       [--doer D] [--person P] [--session S]
    python3 -m ledgerboard.ledger answer TD-n "words" [--by P] [--gate G] [--until D] [--delegate D] [--also FILE...]
    python3 -m ledgerboard.ledger applied TD-n --why W --session S [--gate G]
    python3 -m ledgerboard.ledger found TD-n --why W --session S [--gate G] [--also FILE...]
    python3 -m ledgerboard.ledger left-answer --person P --file FILE|- --answer "words" [--about TD-n]
                                       [--id TD-m --title T [--take NONCE] [--owner O]]
    python3 -m ledgerboard.ledger done   TD-n (--by P | --session S) [--words W] [--also FILE...]
    python3 -m ledgerboard.ledger design TD-n (--by P | --session S) [--words W] [--pr N]
    python3 -m ledgerboard.ledger new  --id TD-n --title T --why FILE|- (--last-step S [--look] | --step S |
                                       --question FILE|-) [--person P] [--due D] [--doer D] [--scope S] ...
    python3 -m ledgerboard.ledger new  --unnumbered [--nonce HEX] --title T ...   (as new --id, but no --take)
    python3 -m ledgerboard.ledger number --give FILE TD-n [NONCE] [--give FILE TD-n [NONCE]]... [--also FILE...]
    python3 -m ledgerboard.ledger check-build TD-n --gate "event (x)" --wrong broken|impossible|waited|unwritten
                                       --by HOST --id TD-m [--evidence E] [--take NONCE] [--owner O]
        every command: [--ledger PATH] [--resolved FILE] [--today D] [--json]; every write: [--plan];
        a gated write (every write but fmt, migrate-body, split and relink): [--base PATH]

A report reads a v1 ledger file or a v2 directory through ``load()``; a write takes a v2 directory and
refuses a v1 file (*split first*). Every write reads the files, applies the module's edit
(``entry_text()``, ``edit_entry()``, ``canonical()``) and writes the files back, both or neither, then
prints the paths it changed (``--json``: one object; a ledger edit has no commit subject of its own, so
``subject`` is null). ``--plan`` prints the changes as JSON (a removed file's text null) and writes nothing.
A move (``archive``, ``reopen``, ``renumber``) writes the new file and removes the old, its relative links
rewritten for its new directory and every link to it, in the ledger and in ``--also``'s files, repointed.

A gated write is refused when the ledger after it has a ``check()`` error the ledger before it does not, both
checked against one base: ``--base`` (the ledger where the change started, a v1 file or a v2 directory,
as the caller reads it from its default branch), else the ledger as it stands. So a fault already there
never blocks an unrelated write. ``cross-repo`` and every ℹ the write brings, on an entry it changed or on
another, are notes, never refusals.
``fmt``, ``migrate-body``, ``split`` and ``relink`` run no ``gate()``, so they take no ``--base``.

An id is ``<PREFIX>-<n>`` (v4.0, SPEC *An entry's id*), written ``TD-n`` here: typed in any case, with any prefix
the ledger lists, and written as its entry's heading spells it.

It never runs git, the network or anything of a consumer's. The caller passes what lies outside the
files: the entry's id (``new --id``, taken from its counter), who filed it (``--by``, ``--session``), the
date (``--today``, else the UTC clock) and the state of other repos' entries (``--resolved``, a JSON object
from ``<repo>#TD-n`` to ``{"state": "open" | "archived" | "unresolved", "status", "successor", "why"}``).
An id the run needs that the file does not hold stops it: exit 3, ``needs: <ids>`` (``--json``: ``needs``),
nothing written — resolve them and run again with ``--resolved``.

Exit: 0 written, or nothing to change (``--check``: no error stands); 1 refused (``--check``: an error
stands; ``fmt`` and ``migrate-body``: an entry refused, or under ``--check`` one would change); 2 usage, or the ledger or an id
in it cannot be used as asked; 3 ``needs``; 4 a write failed, every file restored.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from . import (
    ARCHIVED_WORDS,
    ASK_NOTE,
    BOARD_ARCHIVE,
    BOARD_DIR,
    BOARD_README,
    CADENCE_FIELDS,
    CHECK_WRONG,
    COMMENT_RE,
    ENTRY_FILE_RE,
    FIELD_RE,
    GATE_FIELDS,
    ID_ITEM_RE,
    LEDGER_ARCHIVE,
    LEDGER_README,
    MOVED_MAJOR,
    NOTE_DAYS,
    PREFIX_SHAPE,
    REFUSED_PREFIXES,
    SWEEP_DECISION_ANSWERS,
    TD_PREFIX,
    UNNUMBERED_DIR,
    UNNUMBERED_FILE_RE,
    XREPO_ITEM_RE,
    BoardItem,
    Refused,
    Resolve,
    _answers_nothing,
    _blocked_items,
    _entry_parts,
    _entry_sections,
    _fold_words,
    _keep_blocked_comments,
    _keyed,
    _left_with_open_parts,
    _line_of,
    _listed_parts,
    _new_log,
    _num,
    _placeheld,
    _prefix_line,
    _real_day,
    _render,
    _repoint,
    _sections_of,
    _stand_in,
    _sweep_lifts,
    _verdict_day,
    answer_entry,
    answer_standing,
    applied_gate,
    archive_path,
    archive_plan,
    ask_entry,
    asks_again_given,
    board_people,
    canonical,
    check,
    check_build,
    covered_parts,
    covered_writes,
    declared,
    design_entry,
    done_entry,
    edit_entry,
    edit_item,
    entries,
    entry_answers,
    entry_path,
    entry_text,
    field_key,
    first_word,
    format_major,
    found_gate,
    gate_items,
    heading_nums,
    is_form,
    item_path,
    ledger_not_answers,
    ledger_people,
    lift_gate,
    live_checks,
    live_gate_entry,
    live_ref,
    load,
    log_check_filed,
    log_line,
    log_lines,
    migrate_body,
    move_preamble,
    moved_from,
    one_run,
    open_check_entry,
    parse_answers_value,
    parse_gates,
    parse_item,
    parse_part_of,
    part_gates,
    person_subject_parts,
    pickable,
    prefixed,
    prefixes,
    put_back,
    question_sections,
    rank,
    rank_path,
    reassign_gate,
    relink_item,
    set_rank,
    split,
    split_answer,
    status_problem,
    step_entry,
    sweep_subject_parts,
    take_board,
    unnumbered_problem,
    unread_board_files,
    utc_day,
    v2_problems,
    version_problem,
    waiting_only,
    write_moved_from,
)
from . import relink as _relink
from .board import Plan, _board_files, fs_ls, fs_read, load_v3, write

LEDGER_DIR, LEDGER_FILE = "docs/ledger", "docs/technical_debt.md"  # the defaults, relative to the working directory
ALIASES = ("type", "owner", "kind")  # --type X is --where type=X, and so on
WRITES = ("fmt", "migrate-body", "take-board", "new", "set", "note", "edit", "archive", "reopen", "renumber", "lift", "split", "relink", "prefix",
          "ask", "step", "answer", "applied", "found", "left-answer", "number",
          "done", "design", "check-build")
# `new`'s and `set`'s header flags, in the canonical order: (option dest, field name)
FIELDS = (("priority", "Priority"), ("type", "Type"), ("added", "Added"), ("owner", "Owner"), ("kind", "Kind"),
          ("status", "Status"), ("blocked_by", "Blocked by"), ("part_of", "Part of"), ("location", "Location"))


class Unusable(Refused):
    """The ledger, or an id in it, cannot be used as asked (exit 2): a v1 file for a write, an id in neither
    directory, an archived entry, a ledger that cannot be read or declares a newer major."""


class Needs(Exception):
    """The run needs other repos' entries the caller has not resolved (exit 3)."""

    def __init__(self, ids: Sequence[str]) -> None:
        super().__init__(", ".join(ids))
        self.ids = list(ids)


# -- files --------------------------------------------------------------------------------------------

def _join(path: str, name: str) -> str:
    return f"{path.rstrip('/')}/{name}" if path else name


def _read_raw(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
            return f.read()
    except OSError as e:
        raise Unusable(f"{path}: cannot be read: {e}") from None


class Ledger:
    """A ledger's files in memory, keyed by path: a v2 directory's ``README.md``, entry files, ``archive/``
    entry files and ``rank.yml``, or a v1 file, its archive and its rank file. ``ls``/``read`` serve
    ``load()``; ``overlay()`` is the same ledger with some files written (a text) or removed (None)."""

    def __init__(self, path: str, files: Mapping[str, str], v2: bool, archive: str | None = None) -> None:
        self.path, self.files, self.v2, self.archive = path, dict(files), v2, archive

    @classmethod
    def open(cls, path: str, archive: str | None = None) -> Ledger:
        """The ledger at ``path``: a v2 directory, or a v1 file with ``archive`` (default: the one beside it)."""
        if os.path.isdir(path):
            if archive is not None:
                raise Unusable("--archive is a v1 ledger's; a v2 directory holds its archive/")
            files = {}
            for d in (path, _join(path, LEDGER_ARCHIVE), _join(path, UNNUMBERED_DIR)):
                # unnumbered/ is a moved ledger's: below 4 it is nothing of the ledger's (the README is read first)
                if d.endswith(UNNUMBERED_DIR) and format_major(files.get(_join(path, LEDGER_README), "")) < MOVED_MAJOR:
                    continue
                if os.path.isdir(d):
                    try:
                        names = sorted(os.listdir(d))
                    except OSError as e:
                        raise Unusable(f"{d}: cannot be listed: {e}") from None
                    for n in names:
                        p = _join(d, n)
                        if os.path.isfile(p):
                            files[p] = _read_raw(p)
            led = cls(path, files, True)
            why = "; ".join(v2_problems(path, led.ls, led.read))
            if why:
                raise Unusable(f"{path}: not read — {why}")
        elif os.path.isfile(path):
            arch = archive or (path[:-3] + "_archive.md" if path.endswith(".md") else path + "_archive.md")
            files = {path: _read_raw(path)}
            for p in (arch, rank_path(path)):
                if os.path.isfile(p):
                    files[p] = _read_raw(p)
            led = cls(path, files, False, arch)
        else:
            raise Unusable(f"{path}: no such ledger")
        # no version is read from a file of unnumbered/: with no id heading to end a preamble, any line would be one
        unnumbered = os.path.normpath(_join(path, UNNUMBERED_DIR))
        for p, why in ((p, version_problem(t)) for p, t in led.files.items()
                       if os.path.normpath(os.path.dirname(p)) != unnumbered):
            if why:
                raise Unusable(f"{p}: not read — {why}")
        return led

    def ls(self, path: str) -> list[str] | None:
        d = os.path.normpath(path)
        names = sorted(os.path.basename(p) for p in self.files if os.path.normpath(os.path.dirname(p)) == d)
        if not self.v2:
            return None
        if names or d == os.path.normpath(self.path):
            return names
        return None

    def read(self, path: str) -> str | None:
        text = self.files.get(path)
        if text is None:
            text = next((t for p, t in self.files.items() if os.path.normpath(p) == os.path.normpath(path)), None)
        return None if text is None else text.replace("\r\n", "\n").replace("\r", "\n")

    def texts(self) -> tuple[str, str]:
        """(ledger text, archive text), as ``load()`` reads them."""
        if self.v2:
            return load(self.path, self.ls, self.read)
        return self.read(self.path) or "", self.read(self.archive) or ""

    def rank(self) -> str | None:
        return self.read(rank_path(self.path))

    def overlay(self, changes: Mapping[str, str | None]) -> Ledger:
        files = dict(self.files)
        for p, t in changes.items():
            if t is None:
                files.pop(p, None)
            else:
                files[p] = t
        return Ledger(self.path, files, self.v2, self.archive)

    def entry_file(self, tid: str) -> tuple[str, bool]:
        """(the file holding ``tid``, whether it is archived); Unusable when it is in neither directory."""
        tid = tid_of(tid, prefixes(self.texts()[0]))  # typed: any case, this ledger's prefix (v4.0)
        found = entry_path(self.path, tid, self.ls)
        if found is None:
            raise Unusable(f"{tid} is in neither {self.path} nor its archive")
        arch = os.path.normpath(os.path.dirname(found)) == os.path.normpath(_join(self.path, LEDGER_ARCHIVE))
        return found, arch


def _today(today: str | date | datetime | None) -> str:
    """A ledger date (the UTC date): ``today`` as given, else the UTC clock's."""
    if today is None:
        return datetime.now(timezone.utc).date().isoformat()
    try:
        return utc_day(today, "--today")
    except Refused as e:
        raise Unusable(str(e)) from None


def tid_of(tid: str, names: Sequence[str] = (TD_PREFIX,)) -> str:
    """A typed id (any case, v4.0) at the ledger's width: its prefix, one of ``names`` (``prefixes()``), and at
    least three digits (``td-3`` is ``TD-003``)."""
    got = str(tid or "").upper() if str(tid or "").isascii() else ""
    if not ID_ITEM_RE.match(got) or _num(got) < 1:
        raise Unusable(f"an entry's id is TD-n, n from 1, not {tid!r}")
    name = got.split("-", 1)[0]
    if name not in names:
        raise Unusable(f"{tid}: {name} is no prefix of this ledger, which has {', '.join(names)}")
    return f"{name}-{_num(got):03d}"


def _names(led: Ledger) -> tuple[str, ...]:
    return prefixes(led.texts()[0])


def _spelled(led: Ledger) -> dict[int, str]:
    """Each number's id as its entry's heading spells it, open before archived."""
    out: dict[int, str] = {}
    for text in led.texts():
        for e in entries(text):
            out.setdefault(_num(e["id"]), e["id"])
    return out


TYPED_ID_RE = re.compile(r"^(?P<repo>.*#)?(?P<prefix>[A-Za-z]{2,6})-(?P<num>\d+)$")


def _respell(led: Ledger, ref: str, spelled: Mapping[int, str] | None = None) -> str:
    """A typed id as a writer writes it (v4.0): a local one whose case or prefix differs from its entry's heading
    takes the heading's spelling, one the ledger holds no entry of its capitals; another repo's its capitals; and
    anything else, an id spelled with its heading's prefix among it, as given."""
    m = TYPED_ID_RE.match(ref) if ref.isascii() else None
    if not m:
        return ref
    name, num = m["prefix"].upper(), int(m["num"])
    if name not in _names(led):
        return ref if m["repo"] is None else f"{m['repo']}{name}-{m['num']}"
    held = None if m["repo"] else (spelled if spelled is not None else _spelled(led)).get(num)
    if held is not None and held.split("-", 1)[0] != m["prefix"]:
        return held
    return f"{m['repo'] or ''}{name}-{m['num']}"


def _respell_fields(led: Ledger, fields: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """``fields`` with each id a Blocked by or a Part of names spelled by ``_respell()``."""
    spelled = _spelled(led)
    out = []
    for name, value in fields:
        key = field_key(name)
        if key == "blocked by" and value:
            parts = re.split(r"(,)", value)
            value = "".join(x.replace(x.strip(), _respell(led, x.strip(), spelled)) if x.strip() else x
                            for x in parts)
        elif key == "part of" and value:
            value = re.sub(r"^(\s*)([^\s,;.:]+)", lambda m: m[1] + _respell(led, m[2], spelled), value)
        out.append((name, value))
    return out


# -- links ---------------------------------------------------------------------------------------------

def relink(text: str, src: str, dst: str, moved: Mapping[str, str] | None = None, *,
           gone: Mapping[str, str] | None = None, targets: Mapping[int, str] | None = None,
           here: str | None = None, warns: list[str] | None = None) -> str:
    """The module's ``relink()`` over absolute paths, so the ledger's paths and ``--also``'s may mix the relative
    and the absolute forms (v4.0: the module holds it, for the board writer's close too)."""
    def a(p: str) -> str:
        return os.path.abspath(p or ".").replace(os.sep, "/")
    return _relink(text, a(src), a(dst), {a(k): a(v) for k, v in (moved or {}).items()},
                   gone={a(k): a(v) for k, v in (gone or {}).items()},
                   targets={n: a(v) for n, v in (targets or {}).items()}, here=a(here) if here else None, warns=warns)


# -- the resolver --------------------------------------------------------------------------------------

class Resolved:
    """A resolver over the caller's answers (``--resolved``): an id it holds is answered; one it does not is
    recorded in ``needs`` and read as unresolved for this run, which then stops with exit 3."""

    def __init__(self, answers: Mapping[str, Mapping] | None = None) -> None:
        self.answers = {k.lower(): v for k, v in (answers or {}).items()}
        self.needs: list[str] = []

    def __call__(self, item: str) -> dict:
        got = self.answers.get(item.lower())
        if got is not None:
            return dict(got)
        if item not in self.needs:
            self.needs.append(item)
        return {"state": "unresolved", "why": "not resolved yet"}

    @classmethod
    def from_file(cls, path: str | None) -> Resolved:
        if path is None:
            return cls()
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise Unusable(f"--resolved {path}: not a JSON file: {e}") from None
        if not isinstance(data, dict) or not all(
                isinstance(k, str) and XREPO_ITEM_RE.match(k) and isinstance(v, dict) and isinstance(v.get("state"), str)
                for k, v in data.items()):
            raise Unusable(f"--resolved {path}: an object from <repo>#TD-n to {{\"state\": …}}")
        return cls(data)


# -- the gate ------------------------------------------------------------------------------------------

def _flags(led: Ledger, old: str | None, resolve: Resolve | None, today: str) -> list[dict]:
    text, arch = led.texts()
    return check(text, arch, old, resolve, led.rank(), today=today)


def _same(r: dict) -> tuple:
    """A flag as the gate compares it: its kind, entry and words, without its ⚠ or ℹ mark, which ``check()``
    sets by whether the entry changed — so a fault already on the entry a write edits is the same fault."""
    return r["kind"], r["id"], r["text"].lstrip("⚠ℹ ")


def gate(led: Ledger, changes: Mapping[str, str | None], *, base: Ledger | None = None,
         resolve: Resolve | None = None, today: str | None = None,
         renamed: Mapping[str, str] | None = None) -> list[str]:
    """The two-level refusal: Refused naming each ``check()`` error the ledger after ``changes`` has that the
    ledger before them does not (``cross-repo`` aside), both checked against one ``old``, ``base``'s ledger
    text, else the ledger before the write. The notes the write brings (each new ℹ, and ``cross-repo``)
    are returned, those on entries the write did not change among them (v4.0): ``check()`` marks such a flag
    standing, by its entry, though the write made it. ``renamed`` maps a file the write numbers to its new id, so a
    fault it had is the same fault."""
    day = _today(today)
    with one_run():  # the two judgements read mostly the same entries
        old = (base or led).texts()[0]
        before = set()
        for r in _flags(led, old, resolve, day):
            kind, tid, words = _same(r)
            for file, new_id in (renamed or {}).items():
                tid, words = new_id if tid == file else tid, words.replace(file, new_id)
            before.add((kind, tid, words))
        after = _flags(led.overlay(changes), old, resolve, day)
    new = [r for r in after if _same(r) not in before]
    refuse = [r for r in new if r["level"] == "error" and r["kind"] != "cross-repo"]
    if refuse:
        raise Refused("; ".join(r["text"] for r in refuse))
    return [r["text"] for r in new if r not in refuse]


def _writable(led: Ledger) -> None:
    if not led.v2:
        raise Unusable(f"{led.path} is a v1 ledger: the writers write a v2 directory — split it first")


# -- the writes, each a Plan ---------------------------------------------------------------------------

def _unnumbered_name(led: Ledger, day: str, nonce: str | None) -> str:
    """The new file's name, ``<day>-<8 hex>.md``: ``nonce``'s, else one drawn that no file holds."""
    held = {os.path.basename(p) for p in led.files}
    if nonce is not None:
        name = f"{day}-{nonce}.md"
        if not UNNUMBERED_FILE_RE.fullmatch(name):
            raise Unusable(f"a file's nonce is eight lower-case hex digits, not {nonce!r}")
        if name in held:
            raise Unusable(f"{UNNUMBERED_DIR}/{name} exists already")
        return name
    name = f"{day}-{secrets.token_hex(4)}.md"
    while name in held:
        name = f"{day}-{secrets.token_hex(4)}.md"
    return name


def _referrers(led: Ledger) -> list[str]:
    """The files that can name another entry and are rewritten when its id changes: the entry files, open and
    archived, and those with no number yet."""
    d = os.path.normpath(_join(led.path, UNNUMBERED_DIR))
    return [p for p in sorted(led.files) if ENTRY_FILE_RE.match(os.path.basename(p))
            or os.path.normpath(os.path.dirname(p)) == d and UNNUMBERED_FILE_RE.fullmatch(os.path.basename(p))]


def _as_entry(path: str, text: str) -> str:
    """``text`` of the file at ``path`` as one entry ``edit_entry()`` reads: a file with no number is headed by its
    stand-in id."""
    name = os.path.basename(path)
    if not UNNUMBERED_FILE_RE.fullmatch(name):
        return text
    head, _, rest = text.replace("\r\n", "\n").partition("\n")
    return f"## {_stand_in(name)}: {head[3:].strip()}\n{rest}"


def _as_file(path: str, entry: str) -> str:
    """``_as_entry()`` undone: a file with no number is headed by its title alone again."""
    name = os.path.basename(path)
    if not UNNUMBERED_FILE_RE.fullmatch(name):
        return entry
    head, _, rest = entry.partition("\n")
    return f"## {head.removeprefix(f'## {_stand_in(name)}: ')}\n{rest}"


def _with_take(entry: str, take: str) -> str:
    """``entry`` with ``**Id take:** <take>`` the first line of the paragraph below its heading, in place of any that
    paragraph holds, and nothing else rewritten: for an entry too faulty to be rendered."""
    lines = entry.split("\n")
    i = 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    j = i
    while j < len(lines) and lines[j].strip():
        j += 1
    kept = [x for x in lines[i:j] if not ((m := FIELD_RE.match(x)) and field_key(m.group(1)) == "id take")]
    return "\n".join([*lines[:i], f"**Id take:** {take}", *kept, *lines[j:]])


def plan_new(led: Ledger, tid: str | None, title: str, fields: Sequence[tuple[str, str]],
             sections: Sequence[tuple[str, str]], *, take: str | None = None, filed: Mapping | None = None,
             step: Mapping | None = None, question: Mapping | None = None, person: str | None = None,
             nonce: str | None = None, base: Ledger | None = None, resolve: Resolve | None = None,
             today: str | None = None) -> Plan:
    """A new entry, ``<ledger>/TD-NNN.md`` (``entry_text()``): ``fields`` as (name, value) pairs, ``take`` the
    counter take's nonce (``Id take``), ``filed`` the Log's first line ({who, session, words, while}). The
    id is the caller's, from its counter, and is refused when the ledger or its archive holds it. Added
    defaults to today, Status to Open. A ``Location`` among ``fields`` is written as the ``**Location:**``
    body section after the Why (v2.7), never as a header field.

    In a moved ledger (v4.0) ``step`` ({sentence, last, look, context, due, doer}) files a step of ``person``'s with
    the entry, and ``question`` ({sections, scope, due}) a question: ``step_entry()`` and ``ask_entry()`` over the new
    entry. An entry with work (all but a last step) then needs its Fix and Done when.

    With ``tid`` None (a moved ledger) the entry has no number yet: ``<ledger>/unnumbered/<day>-<8 hex>.md``, headed
    by its title alone, with no ``take``; ``nonce`` is the eight hex digits, drawn here when not given. ``Plan.info``'s
    ``id`` is then the file, as ``person_needs()`` names it."""
    _writable(led)
    text, arch = led.texts()
    file = None
    if tid is None:
        if format_major(text) < MOVED_MAJOR:
            raise Refused(f"the ledger does not declare Ledgerboard: {MOVED_MAJOR} — only a moved ledger holds an "
                          "entry with no number")
        if take is not None or any(field_key(n) == "id take" for n, _ in fields):
            raise Unusable("an entry with no number has taken none: give no take")
        name = _unnumbered_name(led, _today(today), nonce)
        file = f"{UNNUMBERED_DIR}/{name}"
        tid = _stand_in(name)  # built under a stand-in the heading then loses
    tid = tid_of(tid, prefixes(text))
    files = {int(m.group(1)) for p in led.files if (m := ENTRY_FILE_RE.match(os.path.basename(p)))}
    if _num(tid) in heading_nums(text) | heading_nums(arch) | files:
        raise Unusable(f"{tid} is in the ledger or its archive already")
    day = _today(today)
    if sum(field_key(n) == "location" for n, _ in fields) > 1:
        raise Unusable("a field is given twice: location")
    loc = [v for n, v in fields if field_key(n) == "location" and str(v or "").strip()]
    fields = [(n, v) for n, v in fields if field_key(n) != "location"]  # v2.7: a body section, not a header field
    fields = _respell_fields(led, fields)
    if step is not None and question is not None:
        raise Unusable("an entry is filed with a step or a question, one of them")
    if step is not None or question is not None:
        blocked = next((v for n, v in fields if field_key(n) == "blocked by"), None)
        g = parse_gates(blocked, moved=True)
        if g["decisions"] or g["steps"]:
            raise Unusable("the step or question writes its own gate: leave it out of --blocked-by")
        named = {n for n, words in sections if str(words or "").strip()}
        if (question is not None or not step.get("last")) and not {"Fix", "Done when"} <= named:
            raise Refused("an entry with work needs its Fix and its Done when (a last step alone needs neither)")
        if step is not None and step.get("last"):
            have = {field_key(n) for n, _ in fields}
            fields = [*fields, *((n, v) for n, v in (("Priority", "Medium"), ("Type", "debt")) if n.lower() not in have)]
    given = {field_key(n) for n, _ in fields}
    out = list(fields)
    if "added" not in given:
        out.insert(0, ("Added", day))
    if "status" not in given:
        out.append(("Status", "Open"))
    if take is not None:
        if "id take" in given:
            raise Unusable("the take's nonce is given twice: --take and --field 'Id take=…'")
        out.append(("Id take", take))
    keys = [field_key(n) for n, _ in out]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise Unusable(f"a field is given twice: {', '.join(dup)}")
    if not sections or sections[0][0] != "Why" or not str(sections[0][1]).strip():
        raise Refused("an entry needs its Why: the Why is the point of an entry")
    if loc:  # after the Why and before every other section, where edit --section puts it; a Context with no Ask
        # section (v4.0: a header Ask's) was added so too, and the Location after it
        at = 2 if len(sections) > 1 and sections[1][0] == "Context" else 1
        sections = [*sections[:at], ("Location", str(loc[0]).strip()), *sections[at:]]
    if filed is not None and filed.get("while"):
        typed = TYPED_ID_RE.match(filed["while"]) if filed["while"].isascii() else None
        if typed and typed["repo"] is None:
            tid_of(filed["while"], _names(led))  # v4.0: a prefix the ledger never had is refused, as elsewhere
        filed = dict(filed, **{"while": _respell(led, filed["while"])})
    entry = entry_text(tid, title, out, sections, filed=dict(filed, today=day) if filed is not None else None,
                       declared_fields=tuple(declared(text)[0]))  # v2.8: a section never named as a header field
    if step is not None:
        entry = step_entry(entry, text, _person(led, person), step.get("sentence"), today=day,
                           **{k: step.get(k) for k in ("context", "due", "doer")},
                           last=bool(step.get("last")), look=bool(step.get("look")))
    if question is not None:
        if question["sections"].get("covers"):
            raise Refused("a new entry has no parts yet, so its question takes no **Covers:**")
        entry = ask_entry(entry, text, _person(led, person), question["sections"], today=day,
                          scope=question.get("scope"), due=question.get("due"))
    if file is not None:
        entry = f"## {title.strip()}\n" + entry.partition("\n")[2]
        if why := unnumbered_problem(entry):
            raise Refused(f"the entry would not read back: {why}")
    path = _join(led.path, file or f"{tid}.md")
    notes = gate(led, {path: entry}, base=base, resolve=resolve, today=day)
    return Plan("new", None, {path: entry}, {"id": file or tid, "notes": notes})


def plan_number(led: Ledger, gives: Sequence[tuple[str, str, str | None]], *, also: Mapping[str, str] | None = None,
                base: Ledger | None = None, resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """Numbers given (v4.0), one write for every file: ``gives`` is (file, id, take) each — a file of
    ``unnumbered/`` (its name, or a path ending in it), the id the caller took and that take's nonce or None. Each
    file moves to ``<ledger>/<id>.md``, headed ``## <id>: <title>``, with ``Id take`` where there is a nonce; its
    relative links are rewritten for there, and every link to it, in the ledger and in ``also``, pointed at its new
    path. The check of a live gate that reads the file itself reads it under its new name. A file that is gone is passed over, its id unused, so a second run writes nothing. A flag the file had with
    no number never refuses the write: one too faulty to be rendered, or with an ``Id take`` of its own, gets the
    take's line and is otherwise left as written. ``Plan.info`` holds ``numbered`` ([{file, id}]) and ``gone`` (files)."""
    _writable(led)
    text, arch = led.texts()
    if format_major(text) < MOVED_MAJOR:
        raise Unusable(f"the ledger does not declare Ledgerboard: {MOVED_MAJOR}: it holds no entry with no number")
    also = _also(also, led)
    day = _today(today)
    names, held = prefixes(text), heading_nums(text) | heading_nums(arch) | {
        int(m.group(1)) for p in led.files if (m := ENTRY_FILE_RE.match(os.path.basename(p)))}
    files_seen: set[str] = set()
    changes: dict[str, str | None] = {}
    moved: dict[str, str] = {}
    numbered, gone, renamed, said = [], [], {}, []
    for given, tid, take in gives:
        name = os.path.basename(given)
        if not UNNUMBERED_FILE_RE.fullmatch(name):
            raise Unusable(f"{given}: not a file of {UNNUMBERED_DIR}/, which is <YYYY-MM-DD>-<8 hex>.md")
        file = f"{UNNUMBERED_DIR}/{name}"
        tid = tid_of(tid, names)
        if file in files_seen:
            raise Unusable(f"{file} is given twice")
        files_seen.add(file)
        src = _join(_join(led.path, UNNUMBERED_DIR), name)
        if src not in led.files:
            gone.append(file)
            continue
        if _num(tid) in held:
            raise Unusable(f"{tid} is in the ledger or its archive already, or given twice")
        held.add(_num(tid))
        entry = led.files[src].replace("\r\n", "\n")
        if why := unnumbered_problem(entry):
            raise Refused(f"{file}: {why}")
        title = entry.partition("\n")[0][3:].strip()
        entry = f"## {tid}: {title}\n" + entry.partition("\n")[2]
        if take is not None:
            if "id take" in entries(entry)[0]["fields"]:
                said.append(f"{file}: the Id take it had is replaced by {tid}'s")
                entry = _with_take(entry, take)
            else:
                try:
                    _, header, body = _entry_parts(entry)
                    entry = _render(tid, title, [*header, ("Id take", take)], body)
                except Refused:  # a fault it had is no reason to leave it, and the others, with no number
                    entry = _with_take(entry, take)
        # a live check gated with no number reads its own file, which moves (``_gate_live()``)
        entry = entry.replace(f' {LEDGER_DIR}/{file} "**Event (live', f' {LEDGER_DIR}/{tid}.md "**Event (live')
        dst = _join(led.path, f"{tid}.md")
        changes[src], changes[dst] = None, entry
        moved[src] = dst
        numbered.append({"file": file, "id": tid})
        renamed[file] = tid
    for src, dst in moved.items():
        changes[dst] = relink(changes[dst], os.path.dirname(src), os.path.dirname(dst), moved)
    changes = _relinked(led, changes, also, moved) if moved else changes
    notes = _gated(led, changes, also, base=base, resolve=resolve, today=day, renamed=renamed) if moved else []
    return Plan("number", None, changes, {"numbered": numbered, "gone": gone, "notes": [*said, *notes]})


def _open_entry(led: Ledger, tid: str, why: str = "it is edited only once reopened") -> tuple[str, str]:
    """(path, raw text) of open entry ``tid``; Unusable for one archived or in neither directory."""
    _writable(led)
    tid = tid_of(tid, _names(led))
    path, archived = led.entry_file(tid)
    if archived:
        raise Unusable(f"{tid} is archived ({path}): {why}")
    return path, led.files[path]


def _noted_entry(led: Ledger, tid: str) -> tuple[str, str]:
    """(path, raw text) of entry ``tid`` for ``note``: an open one, or (v2.8) an archived one whose Status is in
    the closed set, written where it is in ``archive/``; Refused for an archived one whose Status is not, whose
    notes ``note`` would lift into the Log (*The closed Status set*'s cure); Unusable for one in neither directory."""
    _writable(led)
    tid = tid_of(tid, _names(led))
    path, archived = led.entry_file(tid)
    text = led.files[path]
    if archived and (problem := status_problem(text, archived=True)):
        raise Refused(f"{tid} is archived ({path}) with a Status outside the closed set: {problem}")
    return path, text


def _decisions(value: str | None) -> list[str]:
    """The ``decision (<person>)`` gates of a Blocked by value, as written."""
    return [f"decision ({p})" for p in parse_gates(value)["decisions"]]


def _gate_route(text: str, fields: Mapping[str, str], day: str, *, by: str | None, answer: str | None,
                suffix: str | None, override: str | None, why: str | None, delegate: str | None = None,
                scope: str | None = None, moved: bool = False) -> str:
    """``text`` with the decisions ``set``'s Blocked by drops or swaps written as the module writes them, before
    the fields are set (SPEC *The ledger writer*, the set route): a decision removed is lifted (``lift_gate()``,
    ``by`` the gate's person and ``answer``, default ``Go``; or with ``override``, ``by`` anyone), and one
    decision replaced by another is reassigned (``reassign_gate()``, ``by`` and ``why``). Who may do either is
    the caller's to check; the writer records ``by``. ``delegate`` and ``scope`` (v3.4), both or neither, write
    the lift's Log line in the delegated form (``lift_gate(delegate=, scope=)``), only with ``by`` and an explicit
    ``answer`` on a lift; the writer reads no board, so such a ``set`` is reviewed. In a ``moved`` ledger (v4.0)
    ``override`` and the reassign are refused."""
    given = {k for k, v in (("--by", by), ("--answer", answer), ("a board flag", suffix), ("--override", override),
                            ("--why", why), ("--delegate", delegate), ("--scope", scope)) if v is not None}
    if (delegate is None) != (scope is None):
        raise Unusable("--delegate and --scope go together: a delegated answer names its delegate and its scope")
    if delegate is not None and answer is None:
        raise Unusable("--delegate needs an explicit --answer: Go by default is the person's shorthand, not a "
                       "delegate's")
    value = next((v for k, v in fields.items() if field_key(k) == "blocked by"), None)
    if value is None:
        if given:
            raise Unusable(f"{', '.join(sorted(given))}: set takes them only with --blocked-by that drops a decision")
        return text
    raw = entries(text)[0]["blocked_raw"]
    was = _decisions(raw)
    now = {" ".join(g.split()).lower() for g in _decisions(value)}
    gone = [g for g in was if " ".join(g.split()).lower() not in now]
    added = [g for g in _decisions(value) if " ".join(g.split()).lower() not in {" ".join(x.split()).lower() for x in was}]
    if not gone:
        if given:
            raise Unusable(f"{', '.join(sorted(given))}: this Blocked by drops no decision")
        return text
    if moved and (override is not None or added):
        raise Refused(f"set does not {'override' if override is not None else 'reassign'} a decision in a ledger at "
                      f"{MOVED_MAJOR}: the person answers it, or lifts the hold, or says in their own words who should "
                      "be asked, and the session that takes those words asks that person")
    if by is None:
        raise Refused(f"removing {', '.join(gone)} through set needs --by <person>: the gate's person, who answered "
                      "(or --override with its why)")
    if added:
        if len(gone) != 1 or len(added) != 1:
            raise Unusable("a reassign replaces one decision by one other: set them one at a time")
        if answer is not None or suffix is not None or override is not None or delegate is not None:
            raise Unusable("a reassign takes --by and --why, no --answer, board flag, --override or --delegate")
        frm, to = parse_gates(gone[0])["decisions"][0], parse_gates(added[0])["decisions"][0]
        return reassign_gate(text, frm, to, by=by, why=why or "", today=day)
    if why is not None:
        raise Unusable("--why is a reassign's: a lift takes --answer, or --override with its why")
    for g in gone:
        if override is not None:
            if answer is not None or suffix is not None or delegate is not None:
                raise Unusable("an override lift takes --by and its why, no --answer, board flag or --delegate")
            text = lift_gate(text, g, by, override=override, today=day)
        else:
            text = lift_gate(text, g, by, answer=answer or "Go", suffix=suffix, today=day, delegate=delegate,
                             scope=scope)
    return text


def _gate_fields_gone(led: Ledger, before: str, after: str) -> str:
    """``after``, the entry ``set`` or ``lift`` made of ``before``, less the header fields read only beside a
    person's gate (``GATE_FIELDS``) where, in a moved ledger (v4.0), ``before`` carried such a gate and ``after``
    carries none (SPEC *Lifting a gate*)."""
    def carried(text: str) -> bool:
        g = parse_gates(entries(text)[0]["blocked_raw"], moved=True)
        return bool(g["decisions"] or g["steps"])

    if format_major(led.texts()[0]) < MOVED_MAJOR or not carried(before) or carried(after):
        return after
    have = entries(after)[0]["fields"]
    drop = {f: "" for f in GATE_FIELDS if f in have}
    return edit_entry(after, "set", fields=drop) if drop else after


def plan_edit(led: Ledger, action: str, tid: str, *, fields: Mapping[str, str] | None = None,
              words: str | None = None, section: str | None = None, by: str | None = None,
              answer: str | None = None, suffix: str | None = None, override: str | None = None,
              why: str | None = None, base: Ledger | None = None, resolve: Resolve | None = None,
              today: str | None = None, title: str | None = None, remove: bool = False,
              ask: str | None = None, context: str | None = None, delegate: str | None = None,
              scope: str | None = None) -> Plan:
    """One edit of an open entry, or for ``note`` (v2.8) of an archived one too (``_noted_entry()``;
    ``edit_entry()``): ``set`` (``fields``, an empty value removing one, though a lift or a reassign
    keeps the Blocked by's comments; from v2.8
    ``title``, the heading's), ``note`` (``words``, a dated Log line) or ``edit`` (``section`` replaced by
    ``words``, or from v2.8 a misplaced one removed with ``remove``; the ledger's ``Fields:`` names are passed as
    ``declared_fields``). A ``set`` whose Blocked by
    drops a decision lifts it (``by``, ``answer``, ``suffix``, or ``override``) or, swapping it for another,
    reassigns it (``by``, ``why``): ``_gate_route()``. From v3.1 ``edit``'s ``remove`` also takes the ``Ask`` (from
    v3.6 the ``Answers``, ``Lifts`` and ``Context`` too) of an
    entry whose Blocked by names no decision, and ``set`` takes ``ask``, the words of the entry's ``Ask`` section,
    written (replacing it or adding it) after the fields in the same write, so a decision and its Ask arrive
    together: refused when empty, on an entry holding a header ``Ask``, in a ledger whose ``Fields:`` declares
    ``Ask`` (there the Ask is that field, set beside the gate), and — by ``edit_entry()`` — when the Blocked by the
    write leaves names no decision. ``context`` (v3.3), the entry's ``Context``, is refused when empty or when the
    entry the write leaves holds no Ask, a section or (v4.0) a header field."""
    if action not in ("set", "note", "edit"):
        raise Unusable(f"an entry edit is set, note or edit, not {action!r}")
    path, text = _noted_entry(led, tid) if action == "note" else _open_entry(led, tid)
    day = _today(today)
    route = {"by": by, "answer": answer, "suffix": suffix, "override": override, "why": why, "delegate": delegate,
             "scope": scope}
    if action != "set" and any(v is not None for v in route.values()):
        raise Unusable(f"{action} takes no gate route: --by, --answer, --override, --why, --delegate and --scope "
                       "are set's")
    if action != "set" and (ask is not None or context is not None):
        raise Unusable(f"{action} takes no ask or context: --ask and --context are set's")
    if action == "set":
        fields = dict(_respell_fields(led, list((fields or {}).items())))
        _moved_set(led, text, fields, suffix)
        lifted = _gate_route(text, dict(fields or {}), day, **route,
                             moved=format_major(led.texts()[0]) >= MOVED_MAJOR)
        if ask is not None:  # v3.1: the Ask written in the same write as its gate
            tid_ = entries(text)[0]["id"]
            if not str(ask).strip():
                raise Refused("--ask is empty: an Ask with no words asks nothing")
            if "ask" in {field_key(str(k)) for k in declared(led.texts()[0])[0]}:
                raise Refused(f"this ledger's Fields: declares Ask, so {tid_}'s Ask is that header field: set it with "
                              "--field 'Ask=…' beside the gate")
            if any(field_key(str(k)) == "ask" and str(v or "").strip() for k, v in (fields or {}).items()):
                raise Refused(f"{tid_} would hold two Asks: give --ask or --field Ask=…, not both")
            if "ask" in entries(text)[0]["fields"]:
                raise Refused(f"{tid_} holds its Ask in the header: set it with --field Ask=… beside the gate")
        out = lifted if not fields and title is None and context is not None else edit_entry(  # v3.3: a Context alone
            lifted, "set", fields=dict(fields or {}), today=day,  # v2.5: dates a gate it adds
            **({"title": title} if title is not None else {}))  # v2.8: and a retitle
        if lifted is not text:  # v4.0 (TD-385): a lift or a reassign; set wrote the value over the comments it kept
            out = _keep_blocked_comments(out, text)
            out = _gate_fields_gone(led, text, out)
        if ask is not None:
            out = edit_entry(out, "edit", section="Ask", words=ask, today=day,
                             declared_fields=tuple(declared(led.texts()[0])[0]))
        if context is not None:  # v3.3: the Ask's context, right after it
            if not str(context).strip():
                raise Refused("--context is empty: a section is never emptied by set")
            if not _keyed(_entry_sections(_entry_parts(out)[2]), "ask") and not str(
                    entries(out)[0]["fields"].get("ask") or "").strip():  # v4.0: a header Ask is an Ask too
                raise Refused(f"{entries(text)[0]['id']} has no Ask: a Context is its Ask's context (v3.3) — give "
                              + ("--field Ask=… too" if "ask" in {field_key(str(k)) for k in declared(led.texts()[0])[0]}
                                 else "--ask too"))
            out = edit_entry(out, "edit", section="Context", words=context, today=day,
                             declared_fields=tuple(declared(led.texts()[0])[0]))
    else:
        if action != "edit" and (title is not None or remove):
            raise Unusable(f"{action} takes no title or remove")
        kw: dict = {"words": words} if action == "note" else {
            "section": section, "declared_fields": tuple(declared(led.texts()[0])[0]),
            **({"remove": True} if remove else {"words": words})}
        kw["today"] = day  # note's date; edit's (v2.5) only to date a host-log check it makes a new wait
        out = edit_entry(text, action, **kw)
    if action != "note":
        _parts_kept(led, text, out)
        _none_covered_anew(led, text, out)
    if out == text:
        return Plan(action, None, {}, {"id": entries(out)[0]["id"], "notes": []})
    notes = gate(led, {path: out}, base=base, resolve=resolve, today=day)
    return Plan(action, None, {path: out}, {"id": entries(out)[0]["id"], "notes": notes})


def plan_lift(led: Ledger, tid: str, gate_: str, by: str, *, answer: str | None = None, evidence: str | None = None,
              suffix: str | None = None, people: Sequence[str] | None = None, answered_by: str | None = None,
              base: Ledger | None = None, resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """One gate lifted from open entry ``tid`` (``lift_gate()``, SPEC *Lifting a gate*): a decision by its person's
    ``answer`` (``suffix`` at most one of ``board <repo>``, ``no board item``, ``shared board item left open``;
    anyone on ``people`` with ``answered_by`` ``any``), an event by a person's ``answer`` (``by`` on ``people``) or a
    host's ``evidence``, or ``until`` with none of them. Its inputs match one shape exactly; the override and the
    reassign are ``set``'s."""
    path, text = _open_entry(led, tid)
    _moved_set(led, text, {}, suffix)
    if named := re.fullmatch(r"\s*decision\s*\((.*)\)\s*", gate_, re.IGNORECASE):
        _part_gate_kept(led, text, [named[1].strip()])
    day = _today(today)
    out = lift_gate(text, gate_, by, answer=answer, evidence=evidence, suffix=suffix, today=day,
                    people=list(people) if people is not None else None, answered_by=answered_by)
    _parts_kept(led, text, out)
    out = _gate_fields_gone(led, text, out)
    notes = gate(led, {path: out}, base=base, resolve=resolve, today=day)
    return Plan("lift", None, {path: out}, {"id": entries(out)[0]["id"], "notes": notes})


def _part_gate_kept(led: Ledger, text: str, gone: Sequence[str]) -> None:
    """Refused where ``set`` or ``lift`` would take ``gone`` people's decisions off a covered part."""
    above = _open_parent(led, text)
    if above is None or format_major(led.texts()[0]) < MOVED_MAJOR:
        return
    e, top = entries(text)[0], entries(above)[0]
    covering = {p.lower() for p in parse_gates(top["blocked_raw"], moved=True)["decisions"]}
    listed = {_num(x) for x in covered_parts(above, led.texts()[0], [text])}
    if _num(e["id"]) in listed and {p.lower() for p in gone} & covering:
        raise Refused(f"{e['id']} is a covered part of {top['id']}, whose question answers for it — press there")


def _parts_kept(led: Ledger, text: str, out: str) -> None:
    """Refused where ``set``, ``lift`` or ``edit``, which write one entry, would leave a part its question covers
    covered no more: by taking the gate the part carries off it, or the part out of its ``**Covers:**``."""
    ledger_text = led.texts()[0]
    if format_major(ledger_text) < MOVED_MAJOR or not _listed_parts(text):
        return
    parts = list(_open_parts(led, text).values())
    still = set(covered_parts(out, ledger_text, parts))
    if lost := [x for x in covered_parts(text, ledger_text, parts) if x not in still]:
        raise Refused(f"{entries(text)[0]['id']}'s question covers {', '.join(lost)}, which this write would leave "
                      "behind — answer it with `answer`; once an answer stands, `applied` or `ask --release` lets a "
                      "part go")


def _none_covered_anew(led: Ledger, text: str, out: str, *, asked: bool = False) -> None:
    """Refused where a write other than ``ask`` on the covering entry would cover a part: by adding an id to a
    ``**Covers:**``, or leaving a part covered that was not before, by its own entry or the one it is ``Part of``. An
    answer that already stands was not given for it. ``asked``: an ``ask``'s write, judged for its entry as a part
    only, its own parts being ``covered_writes()``'s."""
    ledger_text = led.texts()[0]
    if format_major(ledger_text) < MOVED_MAJOR:
        return
    top = entries(text)[0]["id"]
    listed = {} if asked else _listed_parts(out)
    if added := [listed[n] for n in sorted(listed.keys() - _listed_parts(text).keys())]:
        raise Refused(f"{top}'s **Covers:** would gain {', '.join(added)}: a part is covered by `ask` on {top}, "
                      "which checks it — name it in **Covers:** there")
    gained: list[str] = []
    if listed:  # the written entry as the one that covers
        parts = list(_open_parts(led, text).values())
        was = set(covered_parts(text, ledger_text, parts))
        gained = [x for x in covered_parts(out, ledger_text, parts) if x not in was]
    above = _open_parent(led, out)
    if not gained and above is not None and _num(top) in _listed_parts(above):  # and as a part
        if covered_parts(above, ledger_text, [out]) and not (
                above == _open_parent(led, text) and covered_parts(above, ledger_text, [text])):
            gained, top = [top], entries(above)[0]["id"]
    if gained:
        raise Refused(f"{top}'s question would cover {', '.join(gained)}, which it does not now: a part is covered "
                      f"by `ask` on {top} — name it in **Covers:** there, or first drop it from that list with `edit`")


def _moved_set(led: Ledger, text: str, fields: Mapping[str, str], suffix: str | None) -> None:
    """What ``set`` and ``lift`` no longer do in a moved ledger (v4.0): write a board's ending, or drop a step."""
    if format_major(led.texts()[0]) < MOVED_MAJOR:
        return
    part_of = next((v for k, v in fields.items() if field_key(k) == "part of"), None)
    if part_of is not None:
        was, now = (parse_part_of(x)[0] for x in (entries(text)[0]["part_of_raw"], part_of))
        if was and (not now or _num(now) != _num(was)):
            _part_gate_kept(led, text, parse_gates(entries(text)[0]["blocked_raw"], moved=True)["decisions"])
    if suffix is not None:
        raise Unusable("--board, --no-board-item and --shared-item are not written in a ledger at "
                       f"{MOVED_MAJOR}: there is no board item to name")
    value = next((v for k, v in fields.items() if field_key(k) == "blocked by"), None)
    if value is None:
        return
    kept = {p.lower() for p in parse_gates(value, moved=True)["decisions"]}
    _part_gate_kept(led, text, [p for p in parse_gates(entries(text)[0]["blocked_raw"], moved=True)["decisions"]
                                if p.lower() not in kept])
    now = {p.lower() for p in parse_gates(value, moved=True)["steps"]}
    gone = [p for p in parse_gates(entries(text)[0]["blocked_raw"], moved=True)["steps"] if p.lower() not in now]
    if gone:
        raise Refused(f"set does not drop step ({gone[0]}): it comes off by answer, with the person's words; by "
                      "applied, once their answer was acted on; or, a plain step, by found, once a session has "
                      "verified it done")


# -- asking, stepping and answering (v4.0), each one write to one entry ------------------------------------

def _person(led: Ledger, given: str | None) -> str:
    """``given``, else the one name of a ``People:`` that lists one; Unusable otherwise."""
    if given:
        return given
    people = ledger_people(led.texts()[0]) or []
    if len(people) != 1:
        raise Unusable("say who (--person, or --by): the ledger's People: does not list just one name")
    return people[0]


def _one_write(led: Ledger, action: str, tid: str, path: str, text: str, out: str, *, base: Ledger | None,
               resolve: Resolve | None, day: str, **info) -> Plan:
    notes = gate(led, {path: out}, base=base, resolve=resolve, today=day)
    return Plan(action, None, {path: out}, {"id": entries(out)[0]["id"], "notes": notes, **info})


def _every_entry(led: Ledger) -> tuple[list[dict], dict[str, str]]:
    """(the ledger's open entries, those with no number yet among them, {such a one's stand-in id: its file})."""
    text, files = _placeheld(led.texts()[0])
    return entries(text), files


def _open_parts(led: Ledger, text: str) -> dict[str, str]:
    """{path: text} of the numbered open entries ``Part of`` the entry ``text``."""
    found = entries(text)
    if not found:
        return {}
    num = _num(found[0]["id"])
    out = {}
    for path, archived in _entry_paths(led):
        if archived or os.path.basename(os.path.dirname(path)) == UNNUMBERED_DIR:
            continue
        got = entries(led.files[path])
        if not got or first_word(got[0]["fields"].get("status")) in ARCHIVED_WORDS:  # passed over as archived
            continue
        parent = parse_part_of(got[0]["part_of_raw"])[0]
        if parent and _num(parent) == num:
            out[path] = led.files[path]
    return out


def _open_parent(led: Ledger, text: str) -> str | None:
    """The text of the open entry ``text`` is ``Part of``, or None."""
    _, above, archived = _parent_of(led, text)
    return None if archived else above


def _covering_write(led: Ledger, action: str, path: str, text: str, out: str, parts: Mapping[str, str], *,
                    base: Ledger | None, resolve: Resolve | None, day: str, by: str | None = None,
                    why: str | None = None, release: Sequence[str] = (), **info) -> Plan:
    """``_one_write()`` for a write that carries the entry's covered parts: ``Plan.info`` holds ``released``, the
    ids it lets go, where there are any."""
    ledger_text = led.texts()[0]
    changed, released = covered_writes(text, ledger_text, out, list(parts.values()), today=day, by=by, why=why,
                                       release=release)
    changes = {path: out}
    for p, t in parts.items():
        tid = entries(t)[0]["id"]
        if tid in changed:
            changes[p] = changed[tid]
    notes = gate(led, changes, base=base, resolve=resolve, today=day)
    if released:
        info["released"] = released
    return Plan(action, None, changes, {"id": entries(out)[0]["id"], "notes": notes, **info})


def waiting_on(led: Ledger, tid: str) -> dict:
    """What waits on an entry: the open entries ``Blocked by`` it, the entry it is ``Part of``, and the open entries
    ``Blocked by`` that one — what a session reads before it writes a last step. An entry with no number yet is
    named by its file."""
    every, files = _every_entry(led)
    num = _num(tid)

    def blocked_by(n: int) -> list[str]:
        return [files.get(e["id"], e["id"]) for e in every if _num(e["id"]) != n
                and any("#" not in x and _num(x) == n for x in parse_gates(e["blocked_raw"], moved=True)["ids"])]
    mine = next((e for e in every if _num(e["id"]) == num), None)
    parent = parse_part_of(mine["part_of_raw"])[0] if mine else None
    return {"blocked": blocked_by(num), "parent": parent,
            "parent_blocked": blocked_by(_num(parent)) if parent else []}


def plan_ask(led: Ledger, tid: str, question: str, *, person: str | None = None, scope: str | None = None,
             due: str | None = None, session: str | None = None, release: Sequence[str] = (),
             base: Ledger | None = None, resolve: Resolve | None = None, today: str | None = None,
             mark: str | None = None) -> Plan:
    """A question written on open entry ``tid`` (``ask_entry()``), ``question`` the question file's text, its covered
    parts' gates with it (``covered_writes()``). ``release`` names the covered parts it lets go, and ``mark`` is the
    nonce of the Log note that ends the write (v4.2)."""
    path, text = _open_entry(led, tid)
    day = _today(today)
    ledger_text = led.texts()[0]
    sections = question_sections(question)
    parts = _open_parts(led, text)
    covered = covered_parts(text, ledger_text, list(parts.values()))
    release = [tid_of(x, _names(led)) for x in release]
    if "covers" not in sections:  # those covered stay so, but those let go; a dead question's list goes
        gone = {_num(x) for x in release}
        sections["covers"] = ", ".join(x for x in covered if _num(x) not in gone)
    out = ask_entry(text, ledger_text, _person(led, person), sections, today=day, scope=scope, due=due, by=session,
                    parent=_open_parent(led, text), mark=mark)
    _none_covered_anew(led, text, out, asked=True)
    return _covering_write(led, "ask", path, text, out, parts, by=session, release=release, base=base,
                           resolve=resolve, day=day)


def plan_step(led: Ledger, tid: str, sentence: str, *, person: str | None = None, last: bool = False,
              look: bool = False, context: str | None = None, due: str | None = None, doer: str | None = None,
              session: str | None = None, base: Ledger | None = None, resolve: Resolve | None = None,
              today: str | None = None) -> Plan:
    """A step written on open entry ``tid`` (``step_entry()``); a last step's Plan also says ``waiting_on``."""
    path, text = _open_entry(led, tid)
    day = _today(today)
    out = step_entry(text, led.texts()[0], _person(led, person), sentence, today=day, last=last, look=look,
                     context=context, due=due, doer=doer, by=session, parent=_open_parent(led, text))
    info = {"waiting_on": waiting_on(led, tid)} if last else {}
    return _covering_write(led, "step", path, text, out, _open_parts(led, text), by=session, base=base,
                           resolve=resolve, day=day, **info)


def _part_open(led: Ledger, tid: str) -> bool:
    return any(p and "#" not in p and _num(p) == _num(tid)
               for p in (parse_part_of(e["part_of_raw"])[0] for e in _every_entry(led)[0]))


def _archived_by_step(led: Ledger, action: str, tid: str, path: str, out: str, why: str, *,
                      also: Mapping[str, str] | None, base: Ledger | None, resolve: Resolve | None, day: str,
                      **info) -> Plan:
    """``out``, open entry ``tid`` with its last step's gate off, archived in the same write, ``Resolved`` with its
    ``Fix`` kept."""
    also = _also(also, led)
    moved = plan_archive(led.overlay({path: out}), tid, why, as_is=True, also=also, base=base or led,
                         resolve=resolve, today=day)
    changes = {path: None, **moved.changes}
    notes = _gated(led, changes, also, base=base, resolve=resolve, today=day)
    return Plan(action, None, changes, {"id": tid, "moved": moved.info["moved"], "notes": notes,
                                        **_live_info(moved), **info})


def plan_answer(led: Ledger, tid: str, words: str, by: str | None = None, *, gate_: str | None = None,
                until: str | None = None, delegate: str | None = None, also: Mapping[str, str] | None = None,
                base: Ledger | None = None, resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """The person's answer on open entry ``tid`` (``answer_entry()``), one write to that entry; a last step's lifting
    answer archives it in the same write (``plan_archive()``, its Fix kept), unless an open entry is Part of it or
    another person's gate is left on it.
    ``Plan.info`` holds ``outcome`` (``lifted``, ``waiting``, ``answered``), ``gate`` and ``archived``."""
    path, text = _open_entry(led, tid, "archived already")
    day = _today(today)
    by = _person(led, by)
    out, got = answer_entry(text, led.texts()[0], words, by, today=day, gate=gate_, until=until, delegate=delegate,
                            parent=_open_parent(led, text))
    tid = entries(out)[0]["id"]
    info = {"outcome": got["outcome"], "gate": got["gate"],
            "archived": got["last"] and not _part_open(led, tid) and not _gate_left(out)}
    if not info["archived"]:
        return _covering_write(led, "answer", path, text, out, _open_parts(led, text), base=base, resolve=resolve,
                               day=day, **info)
    return _archived_by_step(led, "answer", tid, path, out, f"last step done — by {by}", also=also, base=base,
                             resolve=resolve, day=day, **info)


def _gate_left(text: str) -> bool:
    """Whether the entry still carries a person's gate."""
    g = parse_gates(entries(text)[0]["blocked_raw"], moved=True)
    return bool(g["decisions"] or g["steps"])


def plan_found(led: Ledger, tid: str, why: str, session: str, *, gate_: str | None = None,
               also: Mapping[str, str] | None = None, base: Ledger | None = None, resolve: Resolve | None = None,
               today: str | None = None) -> Plan:
    """A step a session found done, taken off open entry ``tid`` (``found_gate()``); a last step archives the entry
    in the same write as ``plan_answer()``'s does. ``Plan.info`` holds ``gate`` and ``archived``."""
    path, text = _open_entry(led, tid, "archived already")
    day = _today(today)
    out, got = found_gate(text, led.texts()[0], session, why, today=day, gate=gate_, parent=_open_parent(led, text))
    tid = entries(out)[0]["id"]
    info = {"gate": got["gate"], "archived": got["last"] and not _part_open(led, tid) and not _gate_left(out)}
    if not info["archived"]:
        return _one_write(led, "found", tid, path, text, out, base=base, resolve=resolve, day=day, **info)
    return _archived_by_step(led, "found", tid, path, out, f"last step found done — by {session.strip()}", also=also,
                             base=base, resolve=resolve, day=day, **info)


def plan_applied(led: Ledger, tid: str, why: str, session: str, *, gate_: str | None = None,
                 base: Ledger | None = None, resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """An answered gate taken off open entry ``tid``, its answer acted on (``applied_gate()``)."""
    path, text = _open_entry(led, tid)
    day = _today(today)
    out = applied_gate(text, led.texts()[0], session, why, today=day, gate=gate_, parent=_open_parent(led, text))
    return _covering_write(led, "applied", path, text, out, _open_parts(led, text), by=session, why=why, base=base,
                           resolve=resolve, day=day)


def _parent_of(led: Ledger, text: str) -> tuple[str | None, str | None, bool]:
    """(path, text, archived) of the entry ``text`` is ``Part of``, in this ledger; Nones where there is none."""
    found = entries(text)
    parent = parse_part_of(found[0]["part_of_raw"])[0] if found else None
    if parent is None:
        return None, None, False
    try:
        path, archived = led.entry_file(tid_of(parent, _names(led)))
    except Unusable:
        return None, None, False
    return path, led.files[path], archived


def plan_done(led: Ledger, tid: str, *, by: str | None = None, session: str | None = None, words: str | None = None,
              also: Mapping[str, str] | None = None, base: Ledger | None = None, resolve: Resolve | None = None,
              today: str | None = None) -> Plan:
    """**Done…** (``done_entry()``): open entry ``tid`` closed by hand and archived, its Fix kept, a ``decision`` on
    it lifted in the same write (``plan_archive()``, which refuses an open part)."""
    path, text = _open_entry(led, tid, "archived already")
    day = _today(today)
    _, above, archived = _parent_of(led, text)
    out, closed = done_entry(text, led.texts()[0], today=day, by=by, session=session, words=words,
                             parent=None if archived else above)
    tid = entries(out)[0]["id"]
    also = _also(also, led)
    moved = plan_archive(led.overlay({path: out}), tid, closed, pointer=closed, as_is=True, also=also, base=base or led, resolve=resolve,
                         today=day)
    changes = {path: None, **moved.changes}
    notes = _gated(led, changes, also, base=base, resolve=resolve, today=day)
    return Plan("done", None, changes, {"id": tid, "moved": moved.info["moved"], "notes": notes, **_live_info(moved)})


def plan_design(led: Ledger, tid: str, *, by: str | None = None, session: str | None = None,
                words: str | None = None, pr: int | None = None, base: Ledger | None = None,
                resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """**Back to design…** (``design_entry()``): open entry ``tid`` sent back to its design, and the line on the entry
    it is ``Part of``, in one write."""
    path, text = _open_entry(led, tid)
    day = _today(today)
    ledger_text, arch = led.texts()
    ppath, above, archived = _parent_of(led, text)
    found = entries(text)[0]
    res = pickable(ledger_text, arch, resolve, today=day)
    rec = next(r for r in res["entries"] if r["id"] == found["id"])
    live = {_num(e["id"]) for e in entries(ledger_text)}
    waits = bool(rec["parts_open"]) \
        or any("#" not in b and _num(b) in live for b in parse_gates(found["blocked_raw"], moved=True)["ids"]) \
        or any(x["state"] == "open" for x in rec["cross_repo"])
    out, sent = design_entry(text, ledger_text, today=day, pickable=rec["pickable"], waits=waits, by=by,
                             session=session, words=words, pr=pr, parent=None if archived else above)
    changes = {path: out}
    info = {"id": found["id"], "parent": None}
    if ppath is not None and ppath != path:
        if archived and (problem := status_problem(above, archived=True)):
            raise Refused(f"the entry it is Part of is archived ({ppath}) with a Status outside the closed set, so it "
                          f"takes no Log line: {problem}")
        line = f"{found['id']} {sent}"
        changes[ppath] = edit_entry(above, "note", today=day, words=line)
        info["parent"] = entries(above)[0]["id"]
    notes = gate(led, changes, base=base, resolve=resolve, today=day)
    return Plan("design", None, changes, {**info, "notes": notes})


LEFT_FIX = ("Do what the person answered: the answer is in the Log, and what it means is in the Answers.")
LEFT_DONE = "What the answer asks for is done, or it asks for nothing."
LEFT_WHY = "The person answered a question after whoever asked it had gone."


def _build_owner(led: Ledger) -> str | None:
    """The Owner most of the ledger's ``build`` entries have, open and archived."""
    seen = Counter((e["fields"].get("owner") or "").strip() for t in led.texts() for e in entries(t)
                   if first_word(e["fields"].get("kind")) == "build")
    seen.pop("", None)
    return seen.most_common(1)[0][0] if seen else None


def _offerable(sections: Mapping[str, str], tid: str) -> dict[str, str]:
    """The question as it is written for an answer whose asker is gone: with no ``Lifts``, one of every answer but a
    form and a waiting-only label. Answers that still cannot be offered are left out, since the person's words are
    never refused over them, and a question left with none offers ``SWEEP_DECISION_ANSWERS``, so its ``decision``
    has an answer that lifts it."""
    out = dict(sections)
    out["covers"] = ""  # an answered question holds no part: what it covered is the session's to read
    def lifting(answers: str) -> str:
        labels = [split_answer(x.strip())[0] for x in parse_answers_value(answers)]
        return " | ".join(x for x in labels if x and not is_form(x) and not waiting_only(x))

    if "answers" in out and "lifts" not in out:
        if lifts := lifting(out["answers"]):
            out["lifts"] = lifts
    if "answers" in out or "lifts" in out:
        probe = f"## {tid}: x\n\n**Priority:** Low\n\n" + "\n\n".join(
            f"**{k.capitalize()}:** {out[k]}" for k in ("lifts", "answers") if k in out) + "\n"
        try:
            entry_answers(probe)
        except Refused:
            out.pop("answers", None)
            out.pop("lifts", None)
    if "answers" not in out:
        out["answers"] = " | ".join(SWEEP_DECISION_ANSWERS)
        out["lifts"] = lifting(out["answers"])
    return out


def plan_left_answer(led: Ledger, person: str, question: str, words: str, *, about: str | None = None,
                     tid: str | None = None, title: str | None = None, take: str | None = None,
                     owner: str | None = None, session: str | None = None, base: Ledger | None = None,
                     resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """The person's answer to a question whose asker is gone (v4.0, SPEC *Asking, stepping and answering*): the
    question written already answered on entry ``about``, else, where there is none (none given, or one the ledger
    does not hold), it is archived, or it asks something else already, on a new entry ``tid`` (the caller's id,
    ``title`` its title)."""
    _writable(led)
    day = _today(today)
    ledger_text = led.texts()[0]
    person = _person(led, person)
    sections = question_sections(question)

    def answered(entry: str, ask: bool, asked: Mapping[str, str]) -> str:
        if ask:
            entry = ask_entry(entry, ledger_text, person, asked, today=day, by=session)
        return answer_entry(entry, ledger_text, words, person, today=day, gate=f"decision ({person})",
                            lift=False)[0]
    why_new, found = "it is about no entry", None
    about = " ".join(str(about or "").split()) or None
    if about is not None:
        try:
            about = tid_of(about, _names(led))
            found = led.entry_file(about)
        except Unusable:  # no entry of this ledger (another repo's among them): the words are still written
            why_new = f"{about} is no entry of this ledger"
    if found is not None:
        path, archived = found
        text = led.files[path]
        about = entries(text)[0]["id"]
        g = parse_gates(entries(text)[0]["blocked_raw"], moved=True)
        holds = [("decision", p.lower()) for p in g["decisions"]] + [("step", p.lower()) for p in g["steps"]]
        asks = next((w for w in _sections_of(text).get("ask", [])), None)
        asks = _line_of(asks) if asks is not None else (entries(text)[0]["fields"].get("ask") or "")
        same = holds == [("decision", person.lower())] and _fold_words(asks) == _fold_words(sections["ask"])
        why_new = f"{about} is archived" if archived else f"{about} asks something else already"
        above = None if archived else _open_parent(led, text)
        if above is not None and _num(about) in {_num(x) for x in covered_parts(above, ledger_text, [text])}:
            same, holds, why_new = False, holds or [("decision", person.lower())], f"{about} is a covered part"
        if not archived and (same or not holds):
            out = answered(text, not holds, _offerable(sections, about))
            return _one_write(led, "left-answer", about, path, text, out, base=base, resolve=resolve, day=day,
                              filed=False)
    if tid is None or not title:
        raise Unusable(f"{why_new}: the question takes an entry of its own — give --id, taken from the counter, "
                       "and --title")
    tid = tid_of(tid, prefixes(ledger_text))
    asked = _offerable(sections, tid)
    fields = [("Priority", "Medium"), ("Type", "debt"), ("Kind", "build")]
    if owner or (owner := _build_owner(led)):
        fields.append(("Owner", owner))
    why = LEFT_WHY if about is None else f"{LEFT_WHY} It was about {about}."
    new = plan_new(led, tid, title, fields, [("Why", why), ("Fix", LEFT_FIX), ("Done when", LEFT_DONE)],
                   take=take, base=base, resolve=resolve, today=day)
    path, entry = next(iter(new.changes.items()))
    out = answered(entry, True, asked)
    notes = gate(led, {path: out}, base=base, resolve=resolve, today=day)
    return Plan("left-answer", None, {path: out}, {"id": new.info["id"], "notes": notes, "filed": True})


def plan_check_build(led: Ledger, waiting: str, gate_: str, wrong: str, by: str, tid: str, *,
                     take: str | None = None, evidence: str | None = None, owner: str | None = None,
                     base: Ledger | None = None, resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """The gate sweep's entry about a gate a session has to see to (v4.0, SPEC *A moved ledger's sweep*): the new
    ``Kind: build`` entry ``tid`` (the caller's id, ``check_build()``'s words) and the ``check filed`` line on
    entry ``waiting``, in one write. Refused where ``waiting`` does not carry ``gate_``, where it carries a
    person's gate, or while an entry filed about ``gate_`` is still open."""
    _writable(led)
    text, arch = led.texts()
    if format_major(text) < MOVED_MAJOR:
        raise Unusable(f"the ledger does not declare Ledgerboard: {MOVED_MAJOR}: its sweep files board items")
    path, entry = _open_entry(led, waiting)
    g = parse_gates(entries(entry)[0]["blocked_raw"], moved=True)
    held = next((x for x in gate_items(g) if x.lower() == " ".join(gate_.split()).lower()), None)
    if held is None or not (held.startswith("until ") or held.startswith("event (")):
        raise Refused(f"{waiting} is not Blocked by {gate_}: an until or an event it carries")
    if g["decisions"] or g["steps"]:  # with the person, as the sweep reads it: the Done when would hold at birth
        raise Refused(f"{waiting} waits on a person: nothing is filed about {held} while it does")
    if standing := open_check_entry((text, arch), entry, held):
        raise Refused(f"{standing} was filed about {held} and is still open")
    spec = check_build(entry, held, wrong, evidence=evidence)
    day = _today(today)
    tid = tid_of(tid, prefixes(text))
    fields = [("Priority", "Medium"), ("Type", "debt"), ("Kind", "build")]
    if owner or (owner := _build_owner(led)):
        fields.append(("Owner", owner))
    new = plan_new(led, tid, spec["title"], fields,
                   [("Why", spec["why"]), ("Fix", spec["fix"]), ("Done when", spec["done_when"])],
                   take=take, base=base, resolve=resolve, today=day)
    changes = {**new.changes, path: log_check_filed(entry, held, new.info["id"], by, day)}
    notes = gate(led, changes, base=base, resolve=resolve, today=day)
    return Plan("check-build", None, changes, {"id": new.info["id"], "waiting": spec["id"], "notes": notes})


def _why(why: str | None) -> str:
    if not why or not why.strip():
        raise Unusable("--why is required: one line, why it moves")
    return why


def _also(also: Mapping[str, str] | None, led: Ledger) -> dict[str, str]:
    """The caller's other files (``--also``), each path and its text; one inside the ledger is refused."""
    out = dict(also or {})
    for p in out:
        if os.path.abspath(p) in {os.path.abspath(q) for q in led.files}:
            raise Unusable(f"{p}: a file of the ledger, which the writer reads already — name only files outside it")
    return out


def _relinked(led: Ledger, changes: dict[str, str | None], also: Mapping[str, str], moved: Mapping[str, str]
              ) -> dict[str, str | None]:
    """``changes`` with every other file's links to a moved file pointed at its new path: the ledger's own
    files (as ``changes`` leaves them) and the caller's ``also``. A file whose links do not change is left."""
    out = dict(changes)
    for p, text in [*led.files.items(), *also.items()]:
        if p in moved or (p in out and out[p] is None):
            continue
        cur = out.get(p, text)
        new = relink(cur, os.path.dirname(p), os.path.dirname(p), moved)
        if new != cur:
            out[p] = new
    return out


def _gated(led: Ledger, changes: Mapping[str, str | None], also: Mapping[str, str], **kw) -> list[str]:
    """``gate()`` over the ledger's part of ``changes``: the caller's other files are not the ledger."""
    return gate(led, {p: t for p, t in changes.items() if p not in also}, **kw)


def _parts_left(led: Ledger, changes: Mapping[str, str | None]) -> None:
    """Refused when the write takes an entry out of the ledger while an open entry is still Part of it,
    judged against the ledger as it stands (``check()`` judges it against the base only)."""
    left = _left_with_open_parts(led.texts()[0], led.overlay(changes).texts()[0])
    if left:
        raise Refused("; ".join(r["text"] for r in left))


def plan_archive(led: Ledger, tid: str, why: str, *, pr: int | None = None, pointer: str | None = None,
                 as_is: bool = False, superseded_by: str | None = None, dropped: bool = False,
                 also: Mapping[str, str] | None = None, base: Ledger | None = None, resolve: Resolve | None = None,
                 today: str | None = None) -> Plan:
    """Open entry ``tid`` archived (``edit_entry()``'s archived form, ``archive_plan()`` first): Resolved (``pr``,
    ``pointer``, ``as_is``), Superseded by ``superseded_by`` (followed to the end of its chain, and each
    dependent's Blocked by rewired to it) or ``dropped`` (refused while an entry is Blocked by it). The file
    moves to ``archive/``, its relative links rewritten for there, and every link to it, in the ledger and
    in ``also`` (path → text, the caller's other files), pointed at its new path. In a moved ledger (v4.0) each
    live check that waited is gated in the same write (``_gate_live()``); ``Plan.info`` then holds ``gated``, or,
    with no ``Live ref:`` line, ``let_go``."""
    path, text = _open_entry(led, tid, "archived already")
    tid = entries(text)[0]["id"] if entries(text) else tid
    also = _also(also, led)
    day = _today(today)
    if superseded_by is not None:
        superseded_by = _respell(led, superseded_by)
    if superseded_by is not None and ID_ITEM_RE.match(superseded_by):
        superseded_by = tid_of(superseded_by, _names(led))  # a local successor at the ledger's width
    ledger_text, arch = led.texts()
    plan = archive_plan(ledger_text, arch, tid, superseded_by=superseded_by, dropped=dropped, resolve=resolve)
    kw = {k: v for k, v in (("pr", pr), ("pointer", pointer), ("as_is", as_is or None),
                            ("superseded_by", plan["successor"]), ("dropped", dropped or None)) if v is not None}
    dst = _join(_join(led.path, LEDGER_ARCHIVE), os.path.basename(path))
    if dst in led.files:  # Ledger.open() refuses two files for one id, so only an overlay() reaches this
        raise Unusable(f"{dst} exists already")
    out = relink(edit_entry(text, "archive", today=day, why=_why(why), **kw), os.path.dirname(path),
                 os.path.dirname(dst), {path: dst})
    changes: dict[str, str | None] = {path: None, dst: out}
    for dep in plan["rewire"]:
        p = _join(led.path, dep) if dep.startswith(f"{UNNUMBERED_DIR}/") else led.entry_file(dep)[0]
        with prefixed(_names(led)):  # v4.0: only this ledger's prefixes name the entry
            try:
                got = edit_entry(_as_entry(p, led.files[p]), "rename_ref", old=tid, new=plan["successor"])
            except Refused as e:
                raise Refused(f"{p} names {tid}, and {e}") from None
        changes[p] = _as_file(p, got)
    live = {} if dropped else _gate_live(led, changes, tid, plan["successor"], day)
    changes = _relinked(led, changes, also, {path: dst})
    _parts_left(led, changes)
    notes = _gated(led, changes, also, base=base, resolve=resolve, today=day)
    return Plan("archive", None, changes, {"id": tid, "moved": {"from": path, "to": dst}, "successor": plan["successor"],
                                           "rewired": plan["rewire"], "notes": notes, **live})


def _gate_live(led: Ledger, changes: dict[str, str | None], tid: str, successor: str | None, day: str) -> dict:
    """The live checks of a moved ledger that waited on ``tid``, which is being archived, gated into ``changes``
    (``live_gate_entry()``): ``{gated}``, or with no ``Live ref:`` line ``{let_go}``, or ``{}`` where none waited.
    One that now waits on an open successor, or another repo's, is left to wait on it."""
    ledger_text = led.texts()[0]
    if format_major(ledger_text) < MOVED_MAJOR:
        return {}
    if successor is not None:
        if "#" in successor or not led.entry_file(successor)[1]:
            return {}
    checks = live_checks(ledger_text, tid)
    if not checks:
        return {}
    ref = live_ref(ledger_text)
    if ref is None:
        return {"let_go": checks}
    for name in checks:
        p = _join(led.path, name) if name.startswith(f"{UNNUMBERED_DIR}/") else led.entry_file(name)[0]
        at = name if name.startswith(f"{UNNUMBERED_DIR}/") else os.path.basename(p)
        try:
            with prefixed(_names(led)):
                got = live_gate_entry(_as_entry(p, led.files[p]), ledger_text, tid, ref, f"{LEDGER_DIR}/{at}",
                                      today=day)
        except Refused as e:
            raise Refused(f"{p} waits on {tid}, and {e}") from None
        changes[p] = _as_file(p, got)
    return {"gated": checks}


def _live_info(moved: Plan) -> dict:
    return {k: moved.info[k] for k in ("gated", "let_go") if k in moved.info}


def plan_reopen(led: Ledger, tid: str, why: str, *, also: Mapping[str, str] | None = None,
                base: Ledger | None = None, resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """Archived entry ``tid`` reopened (``edit_entry()``'s reopened form) and moved back into the ledger, its
    links rewritten as ``plan_archive()`` rewrites them."""
    _writable(led)
    tid = tid_of(tid, _names(led))
    path, archived = led.entry_file(tid)
    if not archived:
        raise Unusable(f"{tid} is open ({path}): only an archived entry is reopened")
    text = led.files[path]
    tid = entries(text)[0]["id"] if entries(text) else tid
    also = _also(also, led)
    day = _today(today)
    dst = _join(led.path, os.path.basename(path))  # no file is there: entry_file() finds an open one first
    out = relink(edit_entry(text, "reopen", today=day, why=_why(why)), os.path.dirname(path), os.path.dirname(dst),
                 {path: dst})
    changes = _relinked(led, {path: None, dst: out}, also, {path: dst})
    notes = _gated(led, changes, also, base=base, resolve=resolve, today=day)
    return Plan("reopen", None, changes, {"id": tid, "moved": {"from": path, "to": dst}, "notes": notes})


def _mentions(tid: str, names: Sequence[str], files: Mapping[str, str | None]) -> list[str]:
    """Each line of ``files`` that names ``tid`` in prose (``TD-7`` is ``TD-007``), as ``path:line: text``."""
    rx = re.compile(rf"(?<![A-Za-z0-9_#/.-])(?:{'|'.join(names)})-0*{_num(tid)}(?!\d)")
    return [f"{p}:{n}: {ln.strip()[:200]}" for p, t in sorted(files.items()) if t
            for n, ln in enumerate(t.splitlines(), 1) if rx.search(ln)]


def plan_renumber(led: Ledger, tid: str, new: str, *, take: str | None = None, also: Mapping[str, str] | None = None,
                  base: Ledger | None = None, resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """Open entry ``tid`` given the id ``new`` (the caller's, from its counter; ``take`` its nonce, written as
    ``Id take``): its heading and file, every entry's Blocked by, Part of, ``**Covers:**`` and Log ``while``
    naming it, its rank line, and every link to its file, in the ledger and in ``also``. An entry that names it so but cannot be
    rewritten (``edit_entry()`` refuses it) refuses the renumber. The lines that still name the old id in
    prose are listed (``mentions``), for the caller to judge; prose is never rewritten."""
    path, text = _open_entry(led, tid, "an archived entry is not renumbered")
    old = entries(text)[0]["id"] if entries(text) else tid
    new = tid_of(new, _names(led))
    also = _also(also, led)
    day = _today(today)
    ledger_text, arch = led.texts()
    files = {int(m.group(1)) for p in led.files if (m := ENTRY_FILE_RE.match(os.path.basename(p)))}
    if _num(new) in heading_nums(ledger_text) | heading_nums(arch) | files:
        raise Unusable(f"{new} is in the ledger or its archive already")
    out = edit_entry(text, "renumber", new=new)
    if take is not None:
        out = edit_entry(out, "set", fields={"Id take": take})
    dst = _join(os.path.dirname(path), f"{new}.md")
    out = relink(out, os.path.dirname(path), os.path.dirname(dst), {path: dst})
    changes: dict[str, str | None] = {path: None, dst: out}
    rx = re.compile(rf"(?:{'|'.join(_names(led))})-0*{_num(old)}(?!\d)")
    for p in _referrers(led):
        t = _as_entry(p, led.files[p])
        # a Covers item counts by its number alone (v4.0), so under a prefix ``rx`` does not know too
        if p == path or not (rx.search(t) or _num(old) in _listed_parts(t)):
            continue
        try:
            with prefixed(_names(led)):  # v4.0
                got = edit_entry(t, "rename_ref", old=old, new=new, same_entry=True)
            same = got == canonical(t)
        except Refused as e:
            fields = entries(t)[0]["fields"] if entries(t) else {}
            # its Log read line by line, as log_lines() refuses an entry it cannot split
            recs = (log_line(ln) for ln in COMMENT_RE.sub("", t).splitlines())
            whiles = (r.get("while") or r.get("entry") or "" for r in recs
                      if r and r["kind"] in ("filed", "check-filed"))
            if not (any(rx.search(fields.get(k) or "") for k in ("blocked by", "part of"))
                    or any(rx.fullmatch(w) for w in whiles) or _num(old) in _listed_parts(t)):
                continue  # names it in prose only, which is listed below
            raise Refused(f"{p} names {old}, and {e}") from None
        if not same:
            changes[p] = _as_file(p, got)
    rank_file = rank_path(led.path)
    rank_text = led.read(rank_file)
    key = next((k for t, k in rank(rank_text or "", _names(led))[0].items() if _num(t) == _num(old)), None)
    if key is not None:
        changes[rank_file] = set_rank(led.files.get(rank_file, rank_text), {old: None, new: key})
    changes = _relinked(led, changes, also, {path: dst})
    _parts_left(led, changes)
    notes = _gated(led, changes, also, base=base, resolve=resolve, today=day)
    after = {**{p: t for p, t in led.files.items() if p != path}, **also, **changes}
    return Plan("renumber", None, changes, {"id": new, "was": old, "moved": {"from": path, "to": dst},
                                            "mentions": _mentions(old, _names(led), after), "notes": notes})


def _split_targets(out: str, rels) -> dict[int, str]:
    return {int(m.group(1)): _join(out, r) for r in rels if (m := ENTRY_FILE_RE.match(os.path.basename(r)))}


def plan_split(led: Ledger, to: str | None = None, *, also: Mapping[str, str] | None = None) -> Plan:
    """A v1 ledger split into its v2 directory (``split()``, SPEC *The ledger as a directory*): every file the
    module gives written under ``to`` (default ``ledger/`` beside the v1 file), the v1 file and its archive
    removed and the rank file moved to ``rank.yml``, as one write. Each file's relative links are rewritten
    for where it now lives, and a link into the v1 files, in the new files and in ``also``, points at the
    entry's file (an entry heading's anchor) or the directory (no anchor) — ``relink()``'s split. An anchor
    it cannot place is left and listed in ``warnings``. ``to`` must not exist."""
    if led.v2:
        raise Unusable(f"{led.path} is a v2 directory already")
    out = to or _join(os.path.dirname(led.path), "ledger")
    if os.path.lexists(out):
        raise Unusable(f"{out} exists: split writes a new directory")
    up = os.path.dirname(os.path.abspath(out))
    while not os.path.lexists(up):
        up = os.path.dirname(up)
    if not os.path.isdir(up):
        raise Unusable(f"{out}: {os.path.relpath(up)} is a file, so the directory cannot be made")
    also = _also(also, led)
    text, arch = led.texts()
    files = split(text, arch)
    targets = _split_targets(out, files)
    gone = {led.path: out, led.archive: _join(out, LEDGER_ARCHIVE)}
    warns: list[str] = []
    changes: dict[str, str | None] = {}
    for rel_path, body in files.items():
        came = led.archive if rel_path.startswith(f"{LEDGER_ARCHIVE}/") else led.path
        dst = _join(out, rel_path)
        changes[dst] = relink(body, os.path.dirname(came), os.path.dirname(dst), gone=gone, targets=targets,
                              here=came, warns=warns)
    changes[led.path] = None
    if led.archive in led.files:
        changes[led.archive] = None
    rank_file = rank_path(led.path)
    if rank_file in led.files:
        changes[rank_path(out)] = led.files[rank_file]
        changes[rank_file] = None
    for p, body in also.items():
        new = relink(body, os.path.dirname(p), os.path.dirname(p), gone=gone, targets=targets, warns=warns)
        if new != body:
            changes[p] = new
    n_arch = sum(r.startswith(f"{LEDGER_ARCHIVE}/") for r in files if ENTRY_FILE_RE.match(os.path.basename(r)))
    return Plan("split", None, changes, {"to": out, "open": len(targets) - n_arch, "archived": n_arch,
                                         "warnings": warns})


def plan_relink(led: Ledger, also: Mapping[str, str], was: str | None = None) -> Plan:
    """The caller's files' links into a v1 ledger already split into ``led`` (``was``, default
    ``technical_debt.md`` beside the directory, and its archive) pointed at the entry files, as ``plan_split()``
    points them: for the files a split did not see."""
    _writable(led)
    if not also:
        raise Unusable("relink takes the files to rewrite")
    also = _also(also, led)
    # the directory's parent read through `..`, so a ledger named `.` or `..` has one (TD-284)
    was = was or os.path.normpath(os.path.join(led.path, "..", os.path.basename(LEDGER_FILE))).replace(os.sep, "/")
    gone = {was: led.path, archive_path(was): _join(led.path, LEDGER_ARCHIVE)}
    rels = [os.path.relpath(p, led.path) for p in led.files]
    targets = _split_targets(led.path, rels)
    warns: list[str] = []
    changes: dict[str, str | None] = {}
    for p, body in also.items():
        new = relink(body, os.path.dirname(p), os.path.dirname(p), gone=gone, targets=targets, warns=warns)
        if new != body:
            changes[p] = new
    return Plan("relink", None, changes, {"was": was, "warnings": warns})


def plan_fmt(led: Ledger, ids: Sequence[str] = ()) -> Plan:
    """Each entry named (else every one, open and archived) in canonical form (``canonical()``); an entry it
    refuses is reported with why and left alone. A format pass has no commit subject: the caller names it."""
    _writable(led)
    if ids:
        paths = [led.entry_file(t)[0] for t in ids]
    else:
        paths = [p for d in (led.path, _join(led.path, LEDGER_ARCHIVE)) for p in sorted(
            (p for p in led.files if os.path.normpath(os.path.dirname(p)) == os.path.normpath(d)
             and ENTRY_FILE_RE.match(os.path.basename(p))),
            key=lambda p: int(ENTRY_FILE_RE.match(os.path.basename(p)).group(1)))]
    changes: dict[str, str] = {}
    refused = []
    for p in paths:
        text = led.files[p]
        try:
            if any("\udc80" <= c <= "\udcff" for c in text):
                raise Refused("not UTF-8: fix it by hand")
            out = canonical(text)
        except Refused as e:
            refused.append({"path": p, "why": str(e)})
            continue
        if out != text:
            changes[p] = out
    return Plan("fmt", None, changes, {"entries": len(paths), "formatted": list(changes), "refused": refused})


def plan_migrate_body(led: Ledger, ids: Sequence[str] = (), *, takes: Sequence[tuple[str, str | None]] = (),
                      today: str | None = None, moved_from_commit: str | None = None,
                      board: str | None = None) -> Plan:
    """Each entry named (else every one, open and archived) rewritten so ``check()`` flags none of the body's four
    kinds (``migrate_body()``, v3.3, SPEC *The ledger writer*), in canonical form; an entry it refuses is reported
    with why and left alone, and one with no declared rewrite is already migrated, left as it is. In a ledger that
    declares 4 (v4.0, SPEC *Moving a repo*) an open entry also has two people's gates parted (``part_gates()``, its
    new entries under ``takes``, in order) and a *Not yet* already given written as ``Asks again``. No ``gate()``
    runs: its PR's ``--check --base`` reads it. The caller names the commit. ``moved_from_commit`` is written as the
    ``Moved from:`` line of a ledger that declares less than 4 and has none. ``board`` is the board's directory: in a
    ledger at 4, the lines a move carries over are read from its ``README.md`` as ``move_preamble()`` would leave the
    ledger's, and neither file is written (``take-board`` moves them)."""
    _writable(led)
    paths = [led.entry_file(t)[0] for t in ids] if ids else [p for p, _ in _entry_paths(led)]
    text = led.texts()[0]
    fields = tuple(declared(text)[0])
    moved = format_major(text) >= MOVED_MAJOR
    if moved and board is not None:
        there, readme = os.path.join(board, BOARD_README), _join(led.path, LEDGER_README)
        if not os.path.isfile(there):
            raise Unusable(f"{there}: no board README")
        text = led.overlay({readme: move_preamble(_read_raw(there), led.files[readme])[1]}).texts()[0]
    open_paths = {p for p, archived in _entry_paths(led) if not archived}
    held = heading_nums(text) | heading_nums(led.texts()[1])
    left = [(tid_of(t, prefixes(text)), n) for t, n in takes]
    if len({_num(t) for t, _ in left}) != len(left) or held & {_num(t) for t, _ in left}:
        raise Unusable("--id gives an id the ledger or its archive holds already, or one twice")
    owner = _build_owner(led)
    changes: dict[str, str] = {}
    refused: list[dict] = []
    parted: list[dict] = []
    short = 0
    for p in paths:
        was = led.files[p]
        try:
            if any("\udc80" <= c <= "\udcff" for c in was):
                raise Refused("not UTF-8: fix it by hand")
            out = migrate_body(was, fields)
            if moved and p in open_paths and os.path.basename(os.path.dirname(p)) != UNNUMBERED_DIR:
                out, new, said, wanting = part_gates(out, text, left, today=_today(today), owner=owner)
                short += wanting
                left = left[len(new):]
                changes.update({_join(led.path, f"{t}.md"): entry for t, entry in new.items()})
                parted += said
                out = asks_again_given(out, text, today=_today(today))
        except Refused as e:
            why = str(e)
            if moved and board is None and "no `People:` line" in why:
                why += " — where the line is still on the board, give --board DIR"
            refused.append({"path": p, "why": why})
            continue
        if out != was:
            changes[p] = out
    if short:
        raise Unusable(f"{short} more id{'s' if short > 1 else ''} needed, for the entries that two people's gates are "
                       "parted onto: take them, and give each as --id TD-n [NONCE]")
    info = {"entries": len(paths), "migrated": list(changes), "refused": refused}
    if moved_from_commit is not None and moved_from(text) is None:
        if moved:
            raise Unusable(f"--moved-from: the ledger declares {MOVED_MAJOR} and has no Moved from: line, which is "
                           "written while it declares less: take the declaration off, run this, and declare it again")
        readme = _join(led.path, LEDGER_README)
        changes[readme] = write_moved_from(led.files[readme], moved_from_commit)
        info["moved_from"] = moved_from_commit
    if parted:
        info["parted"] = parted
    return Plan("migrate-body", None, changes, info)


def plan_take_board(led: Ledger, board: str, *, takes: Sequence[tuple[str, str | None]] = (),
                    own: Sequence[str] = (), person: str | None = None, repo: str | None = None,
                    also: Mapping[str, str] | None = None, base: Ledger | None = None,
                    resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """The board at ``board`` moved onto the ledger (``take_board()``, v4.0, SPEC *Moving a repo*): each item it
    moves closed as ``board.py done`` closes one, naming the entry, and its links followed; the entries it writes and
    files, all in one write. Refused, nothing written, where ids are wanting. ``Plan.info`` holds ``rows``,
    ``listed`` (left for the session) and ``unused`` (ids given and not used)."""
    _writable(led)
    text, _ = led.texts()
    day = _today(today)
    also = _also(also, led)
    names = prefixes(text)
    with prefixed(names):
        old = load_v3(board)
    root = os.path.dirname(old.path) if os.path.isfile(old.path) else old.path
    readme, board_readme = _join(led.path, LEDGER_README), os.path.join(root, BOARD_README)
    preamble: dict[str, str | None] = {}
    if format_major(text) >= MOVED_MAJOR:  # the lines first: every gate written names a person People: lists
        was = _read_raw(board_readme), led.files[readme]
        for path, before, after in zip((board_readme, readme), was, move_preamble(*was)):
            if after != before:
                preamble[path] = after
        if readme in preamble:
            text, _ = led.overlay({readme: preamble[readme]}).texts()
    takes = [(tid_of(t, names), n) for t, n in takes]
    open_entries, archived = {}, []
    for p, gone in _entry_paths(led):
        if os.path.basename(os.path.dirname(p)) == UNNUMBERED_DIR or not entries(led.files[p]):
            continue
        if gone:
            archived.append(led.files[p])
        else:
            open_entries[p] = led.files[p]
    items = [_rebased(it, root, led.path) for it in old.items]
    got = take_board(items, old.closed, open_entries, archived, text, today=day, ids=takes, own=own,
                     owner=_build_owner(led), person=person, repo=repo, board_names=board_people(old) or [])
    if pending := _migrate_pending(led, day):
        raise Refused(f"migrate-body still has {', '.join(pending)} to do: run it first, so no entry is left with two "
                      "people's gates or a Not yet unread")
    if got["short"]:
        raise Unusable(f"{got['short']} more id{'s' if got['short'] > 1 else ''} needed, for the entries to file: take "
                       "them, and give each as --id TD-n [NONCE]")
    paths = {_num(entries(t)[0]["id"]): p for p, t in open_entries.items()}
    ledger_changes: dict[str, str | None] = {paths[_num(t)]: new for t, new in got["entries"].items()}
    ledger_changes.update({_join(led.path, f"{t}.md"): new for t, new in got["filed"].items()})
    if readme in preamble:
        ledger_changes[readme] = preamble[readme]
    notes = gate(led, ledger_changes, base=base, resolve=resolve, today=day) if ledger_changes else []
    changes, moved = {**preamble, **ledger_changes}, {}
    for it in old.items:
        if (why := got["close"].get(it.id)) is None:
            continue
        shut = edit_item(it.raw, "done", why=why, today=date.fromisoformat(day))
        there = item_path(it.id, day)
        if os.path.exists(os.path.join(root, there)):
            raise Refused(f"{board}: {there} exists")
        src, dst = os.path.join(root, it.path), os.path.join(root, there)
        changes[dst], changes[src] = relink_item(shut, it.path, there), None
        moved[src] = dst
    if moved:
        others = {p: t for p, t in led.files.items() if p.endswith(".md")}
        others.update({p: _read_raw(p) for p in _board_files(root)})
        others.update(also)
        for p, t in {**others, **changes}.items():
            cur = changes.get(p, t)
            if cur is None:
                continue
            new = relink(cur, os.path.dirname(p), os.path.dirname(p), moved)
            if new != cur:
                changes[p] = new
    # a file the read skipped may be an item still asking: it is listed, never passed over
    skipped = [{"item": p, "why": why} for p, why in unread_board_files(old.path, fs_ls, fs_read)]
    info = {"rows": got["rows"], "listed": got["listed"] + skipped, "unused": got["unused"], "notes": notes}
    return Plan("take-board", None, changes, info)


def _migrate_pending(led: Ledger, today: str) -> list[str]:
    """The entries ``migrate-body`` would still change or refuses, by file name."""
    text, _ = led.texts()
    fields = tuple(declared(text)[0])
    out = []
    for p, archived in _entry_paths(led):
        was = led.files[p]
        try:
            if migrate_body(was, fields) != was:
                out.append(os.path.basename(p))
            elif not archived and (part_gates(was, text, [], today=today)[3]
                                   or asks_again_given(was, text, today=today) != was):
                out.append(os.path.basename(p))
        except Refused:
            out.append(os.path.basename(p))
    return out


def _tree_at(root: str, ledger: str, board: str | None) -> dict[str, str]:
    """A checkout's ledger and board under ``root``, at the paths ``ledger`` and ``board`` are given at here, keyed
    as SPEC reads a tree."""
    there = os.path.join(root, ledger)
    if not os.path.isdir(there):
        raise Unusable(f"{there}: no ledger directory")
    led = Ledger.open(there)
    tree = {f"{LEDGER_DIR}/{os.path.relpath(p, there)}": t for p, t in led.files.items() if p.endswith(".md")}
    if board is not None and os.path.isdir(there := os.path.join(root, board)):
        tree.update({f"{BOARD_DIR}/{os.path.relpath(p, there)}": _read_raw(p) for p in _board_files(there)})
    return tree


def plan_put_back(led: Ledger, board: str | None, *, then: str, now: str, commit: str, repo: str | None = None,
                  also: Mapping[str, str] | None = None) -> Plan:
    """``take-board --put-back`` (``put_back()``, v4.0, SPEC *Moving a repo*): the move undone for what the default
    branch has changed, and ``Moved from:`` written as ``commit``, in one write. ``then`` and ``now`` are directories
    holding the files of the commit ``Moved from:`` names and of ``commit``, the ledger and the board at the same
    relative paths as here. No ``gate()`` runs: what it writes is the default branch's."""
    _writable(led)
    for p in (led.path, board):
        if p is not None and os.path.isabs(p):
            raise Unusable(f"--put-back reads --ledger and --board under --then and --now: give {p} as a relative path")
    also = _also(also, led)
    places = {LEDGER_DIR: led.path, BOARD_DIR: board}
    head = _tree_at(".", led.path, board)
    # a board read as empty where it is only missing would take back everything the move made of it
    if board is not None and not os.path.isdir(there := os.path.join(now, board)):
        raise Unusable(f"{there}: no board directory: --now holds the board as --board gives it")
    logged = re.compile(r"^- \d{4}-\d{2}-\d{2}: moved from board item ", re.MULTILINE)
    if board is None and any(logged.search(led.files[p]) for p, _ in _entry_paths(led)):
        raise Unusable("the move took items from a board: give --board DIR")
    # a board that held no open item left no such line, and its README's lines are still compared
    beside = os.path.join(os.path.dirname(os.path.normpath(led.path)), os.path.basename(BOARD_DIR))
    if board is None and any(os.path.isdir(os.path.join(root, beside)) for root in (then, now)):
        raise Unusable(f"{beside}: the repo has a board: give --board DIR")
    got = put_back(head, _tree_at(then, led.path, board), _tree_at(now, led.path, board), commit=commit, repo=repo)

    def here(path: str) -> str:
        top = next(t for t in places if path.startswith(f"{t}/"))
        if places[top] is None:
            raise Unusable(f"{path} goes back: give --board")
        return os.path.join(places[top], path[len(top) + 1:])

    changes = {here(p): t for p, t in got["changes"].items()}
    moved = {here(a): here(b) for a, b in got["moved"].items()}
    if moved:
        others = {p: t for p, t in led.files.items() if p.endswith(".md")}
        if board is not None:
            others.update({p: _read_raw(p) for p in _board_files(board)})
        others.update(also)
        restored = {here(p) for p in got["changes"] if os.path.basename(p) not in (LEDGER_README, BOARD_README)}
        for p, t in {**others, **changes}.items():
            cur = changes.get(p, t)
            if cur is None or p in restored:
                continue
            new = relink(cur, os.path.dirname(p), os.path.dirname(p), moved)
            if new != cur:
                changes[p] = new
    info = {k: got[k] for k in ("differs", "entries", "items")}
    return Plan("take-board", None, changes, info)


def _rebased(it: BoardItem, board: str, ledger: str) -> BoardItem:
    """An item as its words read from an entry: the relative links in its text, written from the board's directory,
    rewritten for the ledger's."""
    def moved(words: str) -> str:
        return relink(words, board, ledger)
    return replace(it, raw=moved(it.raw), words=moved(it.words), detail=moved("\n".join(it.detail)).split("\n") if it.detail else [],
                   context=None if it.context is None else moved(it.context),
                   consequences=[moved(c) for c in it.consequences],
                   replies=[(who, day, moved(words)) for who, day, words in it.replies],
                   decided=None if it.decided is None else (moved(it.decided[0]), it.decided[1]))


def _entry_paths(led: Ledger) -> list[tuple[str, bool]]:
    """Every entry file, open then archived, each in number order: (path, archived)."""
    return [(p, d != led.path) for d in (led.path, _join(led.path, LEDGER_ARCHIVE)) for p in sorted(
        (p for p in led.files if os.path.normpath(os.path.dirname(p)) == os.path.normpath(d)
         and ENTRY_FILE_RE.match(os.path.basename(p))),
        key=lambda p: int(ENTRY_FILE_RE.match(os.path.basename(p)).group(1)))]


def plan_prefix(led: Ledger, name: str, *, base: Ledger | None = None, resolve: Resolve | None = None, today: str | None = None) -> Plan:
    """The ledger's `Prefix:` line written with ``name`` first and the names it had after it (v4.0, SPEC *An entry's
    id*), and nothing else: never the version, which a ledger declares first — one below 4 is refused."""
    _writable(led)
    path = _join(led.path, LEDGER_README)
    text = led.files.get(path, "")
    if format_major(led.texts()[0]) < 4:
        raise Refused(f"{path} does not declare `Ledgerboard: 4`, which a ledger with a `Prefix:` line must: move "
                      "the ledger to 4 first, in a change of its own, then name it")
    if not re.fullmatch(PREFIX_SHAPE, name) or name == TD_PREFIX or name in REFUSED_PREFIXES:
        raise Refused(f"a prefix is two to six capital letters, not `TD` and not one of "
                      f"{' '.join(sorted(REFUSED_PREFIXES))} — not {name!r}")
    names, bad, written = _prefix_line(led.texts()[0])
    if bad:
        raise Refused(f"{path}: its `Prefix:` line cannot be read ({'; '.join(bad)}) — mend it by hand")
    if names[:1] == (name,):
        return Plan("prefix", None, {}, {"prefixes": list(names), "notes": []})
    line = f"Prefix: {', '.join([name, *[x for x in names if x != name]])}"
    nl = "\r\n" if "\r\n" in text else "\n"
    hidden = [m.span() for m in COMMENT_RE.finditer(text)]

    def shown(rx: str) -> re.Match | None:
        return next((m for m in re.finditer(rx, text, re.MULTILINE)
                     if not any(a <= m.start() < b for a, b in hidden)), None)

    at = shown(r"^Prefix:[^\r\n]*" if written else r"^Ledgerboard:[ \t]*\d+[ \t]*")
    if at is None:
        raise Refused(f"{path}: the line to write beside is not in the README — write the `Prefix:` line by hand")
    out = text[: at.start()] + line + text[at.end():] if written else \
        f"{text[: at.end()]}{nl}{nl}{line}{text[at.end():]}"
    if prefixes(out) != (name, *[x for x in names if x != name], TD_PREFIX):
        raise Refused(f"{path}: the line would not read back as written — write it by hand")
    notes = gate(led, {path: out}, base=base, resolve=resolve, today=_today(today))
    return Plan("prefix", None, {path: out}, {"prefixes": [name, *[x for x in names if x != name]], "notes": notes})


# -- the person's writes, judged (v4.0) ------------------------------------------------------------------

_PERSON_GATE_LINES = ("gate-added", "asked-again", "answered", "kept-waiting", "gate-lifted", "gate-applied",
                      "gate-found-done")
_SENT_PR_RE = re.compile(r"(?:^|; )open pull request #(?P<pr>[1-9][0-9]*)$")
_RESOLVED_LINE_RE = re.compile(r"\*\*Resolved:\*\* [0-9]{4}-[0-9]{2}-[0-9]{2}(?: \(PR #(?P<pr>[0-9]+)\))?"
                               r"(?: — (?P<pointer>.*))?")


class _Review(Exception):
    """A condition person_pr_verdict() fails: the PR takes ordinary review."""

    def __init__(self, kind: str, why: str) -> None:
        super().__init__(why)
        self.kind = kind


def _tree_files(tree: Mapping[str, str]) -> Ledger:
    """The ledger of a tree, as ``Ledger.open()`` would read the directory."""
    pre = LEDGER_DIR + "/"
    led = Ledger(LEDGER_DIR, {p: t for p, t in tree.items() if p.startswith(pre)}, True)
    unnumbered = pre + UNNUMBERED_DIR + "/"
    for p, t in led.files.items():
        if not p.startswith(unnumbered) and (why := version_problem(t)):
            raise _Review("person-unread", f"{p}: not read — {why}")
    return led


def _written_on(led: Ledger, base: Ledger, tid: str) -> tuple[str, list[dict], bool]:
    """(its text at the head, the Log lines it gained, whether it is archived there) of entry ``tid``."""
    path, archived = led.entry_file(tid)
    old = base.files[base.entry_file(tid)[0]]
    return led.files[path], _new_log(old, led.files[path]), archived


def _line(new: Sequence[dict], tid: str, *kinds: str) -> dict:
    """The last of the Log lines ``tid`` gained that is one of ``kinds``."""
    got = next((r for r in reversed(new) if r["kind"] in kinds), None)
    if got is None:
        raise _Review("person-log", f"{tid}'s Log gains no {' or '.join(kinds)} line")
    return got


def _who(words: str) -> dict:
    """A Log line's ``<who>`` as ``done`` and ``design`` take it: ``by``, or a person's own ``session``."""
    head = "the person's session "
    return {"session": words[len(head):]} if words.startswith(head) else {"by": words}


def _head_parts(text: str) -> tuple[dict[str, str], dict[str, str]]:
    """(an entry's header fields by key, its named sections by key, each whole with its lead)."""
    fields = entries(text)[0]["fields"]
    body = _entry_parts(canonical(COMMENT_RE.sub("", text)))[2]
    return fields, {field_key(lead.rstrip(":")): t for lead, t in _entry_sections(body) if lead is not None}


def _words(section: str | None) -> str | None:
    """A section's words, its ``**Name:**`` lead off."""
    return None if section is None else section[section.index("**", 2) + 2:].strip()


def _remake_answer(led: Ledger, head: Ledger, tid: str, day: str, also: dict, resolve: Resolve | None) -> Plan:
    text, new, _ = _written_on(head, led, tid)
    rec = _line(new, tid, "answered", "kept-waiting", "gate-lifted")
    if rec.get("label") is None:
        raise _Review("person-log", f"{tid}'s Log line is no answer: {rec['text']}")
    return plan_answer(led, tid, rec["label"], rec["by"], gate_=rec["gate"], until=rec.get("asks_again"),
                       delegate=rec.get("delegate"), also=also, resolve=resolve, today=day)


def _asked(led: Ledger, head: Ledger, tid: str, kind: str) -> tuple[str, str, str | None]:
    """(the head entry, the person asked, the session a replaced gate is logged by) of a question or a step."""
    text, new, _ = _written_on(head, led, tid)
    gate_ = _line(new, tid, "gate-added", "asked-again")["gate"]
    got = re.fullmatch(rf"{kind} \((?P<who>.+)\)", gate_)
    if got is None:
        raise _Review("person-log", f"{tid}'s Log gains {gate_}, no {kind} gate")
    return text, got["who"], next((r["by"] for r in new if r["kind"] == "gate-applied"), None)


def _stage_mark(old: str, text: str) -> str | None:
    """The nonce of the head entry's last Log line, where that line is new, is ``asked by the stage record:
    <nonce>``, and comes right after a new ``gate added`` or ``asked again`` line; None otherwise."""
    lines, new = log_lines(text), _new_log(old, text)
    if len(lines) < 2 or any(r not in new for r in lines[-2:]) or lines[-2]["kind"] not in ("gate-added", "asked-again"):
        return None
    got = re.fullmatch(rf"{re.escape(ASK_NOTE)}(\S+)", lines[-1]["text"])
    return got[1] if got else None


def _unscoped(tid: str, fields: Mapping[str, str]) -> None:
    if "scope" in fields:
        raise _Review("person-scope", f"{tid}'s question stands under a Scope:, which a delegate may answer — only a "
                      "reviewed pull request gives one")


def _question_file(fields: Mapping[str, str], sections: Mapping[str, str]) -> str:
    """The question file a head entry's question was written from: its sections, and its header ``Ask``."""
    question = [sections[k] for k in ("ask", "context", "recommended", "caveats", "covers", "lifts", "answers")
                if k in sections]
    if "ask" not in sections and fields.get("ask"):
        question.insert(0, f"**Ask:** {fields['ask']}")
    return "\n\n".join(question)


def _remake_ask(led: Ledger, head: Ledger, tid: str, day: str, also: dict, resolve: Resolve | None) -> Plan:
    text, person, session = _asked(led, head, tid, "decision")
    fields, sections = _head_parts(text)
    _unscoped(tid, fields)
    question = _question_file(fields, sections)
    before = led.files[led.entry_file(tid)[0]]
    left = [x for x in covered_parts(before, led.texts()[0], list(_open_parts(led, before).values()))
            if _num(x) not in _listed_parts(text)]
    if left:
        raise _Review("person-release", f"the question leaves out {', '.join(left)}, which {tid}'s question covers: "
                      "a release is a session's work, and takes ordinary review")
    return plan_ask(led, tid, question, person=person, due=fields.get("due"), session=session,
                    resolve=resolve, today=day, mark=_stage_mark(before, text))


def _remake_step(led: Ledger, head: Ledger, tid: str, day: str, also: dict, resolve: Resolve | None) -> Plan:
    text, person, session = _asked(led, head, tid, "step")
    fields, sections = _head_parts(text)
    last = "last step" in sections
    return plan_step(led, tid, _words(sections.get("last step" if last else "step")), person=person, last=last,
                     look="answers" in sections, context=_words(sections.get("context")), due=fields.get("due"),
                     doer=fields.get("doer"), session=session, resolve=resolve, today=day)


def _remake_new(led: Ledger, head: Ledger, tid: str, day: str, also: dict, resolve: Resolve | None) -> Plan:
    """An entry filed with its step or question: the title, the words, the header fields, the number and its take
    are the head's."""
    path, archived = head.entry_file(tid)
    text = head.files[path]
    log = log_lines(text)
    gate_ = next((r["gate"] for r in log if r["kind"] == "gate-added" and r["gate"].startswith(("step ", "decision "))),
                 None)
    if archived or gate_ is None:
        raise _Review("person-log", f"{tid} is not filed with a step or a question of a person's")
    kind, person = gate_[:-1].split(" (", 1)
    found = entries(text)[0]
    fields, sections = _head_parts(text)
    step = question = None
    if kind == "step":
        last = "last step" in sections
        step = {"sentence": _words(sections.get("last step" if last else "step")), "last": last,
                "look": "answers" in sections, "context": _words(sections.get("context")), "due": fields.get("due"),
                "doer": fields.get("doer")}
    else:
        _unscoped(tid, fields)
        question = {"sections": question_sections(_question_file(fields, sections)), "due": fields.get("due")}
    written = {"added", "status", "id take", "due", "doer", "scope", "ask", "blocked by"}  # the writers' own
    header = [(n, v) for n, v in _entry_parts(canonical(COMMENT_RE.sub("", text)))[1] if field_key(n) not in written]
    waits = [x for x in _blocked_items(found["blocked_raw"]) if not x.startswith(("step ", "decision "))]
    if waits:
        header.append(("Blocked by", ", ".join(waits)))
    if "location" in sections:
        header.append(("Location", _words(sections["location"])))
    plain = [(n, _words(sections[k])) for n, k in (("Why", "why"), ("Fix", "fix"), ("Done when", "done when"))
             if k in sections]
    filed = next(({k: r.get(k) for k in ("who", "session", "words", "while")} for r in log if r["kind"] == "filed"),
                 None)
    return plan_new(led, tid, found["title"], header, plain, take=fields.get("id take"), filed=filed, step=step,
                    question=question, person=person, resolve=resolve, today=day)


def _remake_left_answer(led: Ledger, head: Ledger, tid: str, day: str, also: dict, resolve: Resolve | None) -> Plan:
    """An answer whose asker is gone, on the entry it was about or on one of its own, which the base does not hold."""
    path, _ = head.entry_file(tid)
    text = head.files[path]
    try:
        old = led.files[led.entry_file(tid)[0]]
    except Unusable:
        old = None
    rec = _line(_new_log(old or "", text), tid, "answered", "kept-waiting")
    fields, sections = _head_parts(text)
    person = rec["gate"][:-1].split(" (", 1)[1]
    about = title = None
    if old is None:
        title = entries(text)[0]["title"]
        why = _words(sections.get("why")) or ""
        if why.startswith(f"{LEFT_WHY} It was about ") and why.endswith("."):
            about = why[len(f"{LEFT_WHY} It was about "):-1]
    return plan_left_answer(led, person, _question_file(fields, sections), rec["label"], about=about or
                            (None if old is None else tid), tid=tid, title=title, take=fields.get("id take"),
                            owner=fields.get("owner"), resolve=resolve, today=day)


def _remake_done(led: Ledger, head: Ledger, tid: str, day: str, also: dict, resolve: Resolve | None) -> Plan:
    _, new, _ = _written_on(head, led, tid)
    why = _line(new, tid, "archived")["why"]
    if not why.startswith("closed by "):
        raise _Review("person-log", f"{tid} is archived by no Done…: {why}")
    who, _, words = why[len("closed by "):].partition(" — ")
    return plan_done(led, tid, words=words or None, also=also, resolve=resolve, today=day, **_who(who))


def _remake_design(led: Ledger, head: Ledger, tid: str, day: str, also: dict, resolve: Resolve | None) -> Plan:
    _, new, _ = _written_on(head, led, tid)
    rec = _line(new, tid, "sent-back")
    words, pr = rec.get("why") or "", None
    if got := _SENT_PR_RE.search(words):
        words, pr = words[:got.start()], int(got["pr"])
    return plan_design(led, tid, words=words or None, pr=pr, resolve=resolve, today=day, **_who(rec["by"]))


def _answered_for_archive(led: Ledger, tid: str) -> bool:
    """Whether the base entry holds a person's answer to a question the home may archive it for: one that stands on
    every decision it carries, with no step beside them, or, with no gate left, a question's lift by an answer as the
    newest of its gates' Log lines. A step's answer is never one: its work goes on, or its Done archived it."""
    text = led.files[led.entry_file(tid)[0]]
    declared_off = ledger_not_answers(led.texts()[0])
    g = parse_gates(entries(text)[0]["blocked_raw"], moved=True)
    if g["steps"]:
        return False
    if gates := [f"decision ({p})" for p in g["decisions"]]:
        stand = [answer_standing(text, x, declared_off) for x in gates]
        return all(a is not None and not _answers_nothing(a["words"], declared_off) for a in stand)
    last = next((r for r in reversed(log_lines(text)) if r["kind"] in _PERSON_GATE_LINES), None)
    return last is not None and last["kind"] == "gate-lifted" and last.get("via") == "answer" \
        and last["gate"].startswith("decision ")


def _built_design(led: Ledger, tid: str) -> bool:
    """Whether the base entry is a design whose parts are all archived, one at least."""
    text = led.files[led.entry_file(tid)[0]]
    if first_word(entries(text)[0]["fields"].get("kind")) != "design-first":
        return False
    num, parts = _num(tid), [[], []]
    for place, ledger_text in enumerate(led.texts()):
        for e in entries(ledger_text):
            parent = parse_part_of(e["part_of_raw"])[0]
            if parent and "#" not in parent and _num(parent) == num:
                parts[place].append(e["id"])
    return not parts[0] and bool(parts[1])


def _remake_archive(led: Ledger, head: Ledger, tid: str, day: str, also: dict, resolve: Resolve | None) -> Plan:
    text, new, archived = _written_on(head, led, tid)
    if not archived:
        raise _Review("person-log", f"{tid} is not archived at the head")
    rec = _line(new, tid, "archived")
    if not (_answered_for_archive(led, tid) or _built_design(led, tid)):
        raise _Review("person-archive", f"{tid} holds no answer of the person's and is no design whose last part is "
                      "done — the home archives no other entry")
    if rec["word"] == "Dropped":
        return plan_archive(led, tid, rec["why"], dropped=True, also=also, resolve=resolve, today=day)
    sections = _head_parts(text)[1]
    got = _RESOLVED_LINE_RE.fullmatch(sections.get("resolved", "").strip())
    if rec["word"] != "Resolved" or got is None:
        raise _Review("person-log", f"{tid} is not archived Resolved or Dropped")
    return plan_archive(led, tid, rec["why"], pr=int(got["pr"]) if got["pr"] else None, pointer=got["pointer"],
                        as_is="fix" in sections, also=also, resolve=resolve, today=day)


def _remake_number(led: Ledger, head: Ledger, args: Sequence[str], day: str, also: dict,
                   resolve: Resolve | None) -> Plan:
    gives = []
    for arg in args:
        tid, _, stem = arg.partition("=")
        was = led.files.get(_join(_join(led.path, UNNUMBERED_DIR), f"{stem}.md"))
        if was is None:
            raise _Review("person-files", f"the base holds no {UNNUMBERED_DIR}/{stem}.md")
        take = entries(head.files[head.entry_file(tid)[0]])[0]["fields"].get("id take")
        had = re.search(r"^\*\*Id take:\*\* *(\S+)", was, re.MULTILINE)
        gives.append((f"{stem}.md", tid, None if had and had[1] == take else take))
    return plan_number(led, gives, also=also, resolve=resolve, today=day)


def _remake_check_build(led: Ledger, head: Ledger, args: Sequence[str], day: str, also: dict,
                        resolve: Resolve | None) -> Plan:
    waiting, tid = args
    _, new, _ = _written_on(head, led, waiting)
    rec = _line(new, waiting, "check-filed")
    text = head.files[head.entry_file(tid)[0]]
    fields, sections = _head_parts(text)
    title = entries(text)[0]["title"]
    wrong = next((k for k, (t, _) in CHECK_WRONG.items() if t == title), None)
    if wrong is None:
        raise _Review("person-log", f"{tid}'s title is none the gate sweep writes: {title!r}")
    _, marker, evidence = (_words(sections.get("why")) or "").partition(" What the sweep read: ")
    return plan_check_build(led, waiting, rec["gate"], wrong, rec["by"], tid, take=fields.get("id take"),
                            evidence=evidence if marker else None, owner=fields.get("owner"), resolve=resolve,
                            today=day)


_REMAKES = {"answer": _remake_answer, "ask": _remake_ask, "step": _remake_step, "new": _remake_new,
            "left-answer": _remake_left_answer, "done": _remake_done, "design": _remake_design,
            "archive": _remake_archive}


def _closed_notes(base_tree: Mapping[str, str], head_tree: Mapping[str, str], ids: Sequence[str], first: date,
                  last: date) -> dict[str, str]:
    """The tree the sweep's closing of the board notes ``ids`` makes of ``base_tree``: each ``fyi`` item closed by
    the ``done`` edit and moved under ``archive/``, and the links of the head's other changed files pointed at
    them. A note is closed on a day ``NOTE_DAYS`` or more after it was added, as ``sweep()`` lists it."""
    pre = BOARD_DIR + "/"
    closing, moves = [], {}
    for item_id_ in ids:
        src = f"{pre}{item_id_}.md"
        item = parse_item(base_tree.get(src, ""), f"{item_id_}.md")
        if item is None or item.kind != "fyi" or item.closed is not None:
            raise _Review("person-note", f"{src} is no open note (Kind: fyi) at the base")
        heads = [p for p in head_tree if p.startswith(pre + BOARD_ARCHIVE + "/") and p.endswith(f"/{item_id_}.md")]
        got = parse_item(head_tree[heads[0]], heads[0][len(pre):]) if len(heads) == 1 else None
        if got is None or got.closed is None or got.closed[0] is None:
            raise _Review("person-note", f"the head does not hold the note {item_id_} closed, once")
        day, why = got.closed
        if not first <= day <= last:
            raise _Review("person-date", f"the Closed: date {day} is outside {first} .. {last}")
        if item.added is None or (day - item.added).days < NOTE_DAYS:
            raise _Review("person-note", f"{src} was not added {NOTE_DAYS} days or more before {day}")
        want = pre + item_path(item_id_, day.isoformat())
        closing.append((item_id_, src, want, day, why))
        moves[src] = want
    out = dict(base_tree)
    for p, text in base_tree.items():
        if p in head_tree and head_tree[p] != text:
            out[p] = _repoint(text, p, moves)
    for item_id_, src, want, day, why in closing:
        text = relink_item(edit_item(base_tree[src], "done", why=why, today=day), f"{item_id_}.md", want[len(pre):])
        del out[src]
        out[want] = _repoint(text, want, {k: v for k, v in moves.items() if k != src})
    return out


def person_pr_verdict(base_tree: Mapping[str, str], head_tree: Mapping[str, str], subject: str,
                      created_at: date | datetime | str | None = None,
                      merged_at: date | datetime | str | None = None, *, resolve: Resolve | None = None) -> dict:
    """The verdict of a person's write in a moved ledger (v4.0, SPEC *A person's write, judged*): ``{carve_out,
    flags, review, events}``. The write its ``subject`` names (``person_subject()``, or a gate sweep's) is made again
    from the base tree, and ``carve_out`` says the head tree is that, byte for byte, every file of it and no other.
    Otherwise ``review`` names the first condition that fails, as ``[(kind, text)]``. ``events`` is a sweep's lifts'
    checks to run again, as ``sweep_lifts_verdict()`` gives them; ``flags`` is always empty.

    Trees map paths to texts, the ledger and the board at SPEC's paths, and hold **the whole ledger**, ``archive/``
    and ``unnumbered/`` included, and every other path the PR changes: an entry a tree leaves out is not there to the
    writers, so a live check missing from both is never seen to be left ungated.
    ``created_at`` is the PR's opening day (the UTC clock's when None) and ``merged_at`` its merge's, None while
    open: the write's date is within a day of them. ``resolve`` is ``pickable()``'s."""
    created = _verdict_day(_today(None) if created_at is None else created_at, "created_at")
    merged = None if merged_at is None else _verdict_day(merged_at, "merged_at")
    if merged is not None and merged < created:
        raise Refused(f"merged_at {merged} is before created_at {created}")
    one = timedelta(days=1)
    first, last = created - one, min(created + one, merged or created + one)

    def answer(carve_out: bool, review: list, events: list = []) -> dict:  # noqa: B006  # never written to
        return {"carve_out": carve_out, "flags": [], "review": review, "events": list(events)}
    changed = {p for p in {*base_tree, *head_tree} if base_tree.get(p) != head_tree.get(p)}
    try:
        readme = base_tree.get(f"{LEDGER_DIR}/{LEDGER_README}", "")
        if format_major(readme) < MOVED_MAJOR:
            raise _Review("person-not-moved", f"the base ledger does not declare Ledgerboard: {MOVED_MAJOR} — the "
                          "other verdicts judge its pull requests")
        if sweep_subject_parts(subject or "") is not None:
            got = _sweep_lifts(base_tree, head_tree, sorted(changed), subject, 1, created, merged, [])
            return answer(got["carve_out"], got["review"], got["events"])
        parts = person_subject_parts(subject or "")
        if parts is None:
            raise _Review("person-subject", f"the commit's subject is not a person's write: {subject!r}")
        action, args = parts["action"], parts["args"]
        if action == "notes":
            want = _closed_notes(base_tree, head_tree, args, first, last)
        else:
            want = _remade(base_tree, head_tree, action, args, changed, first, last, created, resolve)
        differ = sorted(p for p in {*want, *head_tree} if want.get(p) != head_tree.get(p))
        if differ:
            raise _Review("person-bytes", f"the head is not what the {action} writes, byte for byte: "
                          f"{', '.join(differ)}")
    except _Review as e:
        return answer(False, [(e.kind, str(e))])
    except (Refused, ValueError) as e:
        return answer(False, [("person-refused", f"the writer refuses it: {e}")])
    except (IndexError, KeyError) as e:  # a head file that holds no entry where one is named
        return answer(False, [("person-unread", f"a file the write names cannot be read: {e!r}")])
    return answer(True, [])


def _new_log_dates(old: str | None, head: str) -> set[str]:
    """The dates of the Log lines ``head`` has over ``old``, counted by date and not compared by text: a move
    rewrites the relative links of lines the entry already had."""
    more = Counter(r["date"] for r in log_lines(head)) - Counter(r["date"] for r in (log_lines(old) if old else []))
    return {d for d in more if d}


def _remade(base_tree: Mapping[str, str], head_tree: Mapping[str, str], action: str, args: Sequence[str],
            changed: set[str], first: date, last: date, created: date, resolve: Resolve | None) -> dict[str, str]:
    """``base_tree`` with a ledger write made again on it: the parameters read from the head, the bytes not."""
    led, head = _tree_files(base_tree), _tree_files(head_tree)
    with prefixed(_names(led)):
        was = {}  # a number given: each entry's file at the base, by its number
        if action == "number":
            for tid, _, stem in (a.partition("=") for a in args):
                was[_num(tid)] = _join(_join(led.path, UNNUMBERED_DIR), f"{stem}.md")
        days = set()
        for p in sorted(changed):
            if p.startswith(LEDGER_DIR + "/") and p in head_tree and entries(head_tree[p]):
                tid = entries(head_tree[p])[0]["id"]
                if src := was.get(_num(tid)):  # headed with no id there, which log_lines() does not read
                    old = f"## {tid}: " + led.files.get(src, "")[3:]
                else:
                    try:
                        old = led.files[led.entry_file(tid)[0]]
                    except Unusable:
                        old = None
                days |= _new_log_dates(old, head_tree[p])
        if len(days) > 1:
            raise _Review("person-date", f"the new Log lines carry more than one date: {', '.join(sorted(days))}")
        day = days.pop() if days else created.isoformat()
        if not _real_day(day) or not first <= date.fromisoformat(day) <= last:
            raise _Review("person-date", f"the Log date {day} is outside {first} .. {last}")
        also = {p: t for p, t in base_tree.items() if p in changed and p in head_tree
                and not p.startswith(LEDGER_DIR + "/")}
        if action in _REMAKES:
            plan = _REMAKES[action](led, head, args[0], day, also, resolve)
        else:
            make = _remake_number if action == "number" else _remake_check_build
            plan = make(led, head, args, day, also, resolve)
    if plan.info.get("released") and action in ("ask", "step"):
        raise _Review("person-release", f"the write lets go {', '.join(plan.info['released'])}: a release is a "
                      "session's work, and takes ordinary review")
    if plan.info.get("gone"):
        raise _Review("person-files", f"no file at the base: {', '.join(plan.info['gone'])}")
    want = dict(base_tree)
    for p, text in plan.changes.items():
        if text is None:
            want.pop(p, None)
        else:
            want[p] = text
    return want


def apply(plan: Plan) -> list[str]:
    """Make the plan's writes, both or neither; the paths written."""
    return write(plan.changes) if plan.changes else []


# -- the reports ---------------------------------------------------------------------------------------

def value_of(rec: dict, key: str) -> str:
    """What a filter or a count reads: the derived Type and Priority, else the field's first word."""
    if key == "type":
        return rec["type"]
    if key == "priority":
        return rec["priority"].lower()
    return first_word(rec["fields"].get(key))


def select(recs: list[dict], where: Sequence[tuple[str, str]], want_pickable: bool | None) -> list[dict]:
    return [r for r in recs if (want_pickable is None or r["pickable"] == want_pickable)
            and all(value_of(r, k) == v for k, v in where)]


def counts(recs: list[dict], by: Sequence[str]) -> list[dict]:
    """One row per combination of values of the ``by`` fields, most entries first; an absent field is ``(none)``."""
    c = Counter(tuple(value_of(r, k) or "(none)" for k in by) for r in recs)
    return [dict(zip(by, vals), count=n)
            for vals, n in sorted(c.items(), key=lambda kv: (-kv[1], [(v == "(none)", v) for v in kv[0]]))]


def field_summary(res: dict) -> list[dict]:
    """Every field any entry carries, with how many carry it, the values seen, and its vocabulary."""
    seen: dict[str, Counter] = {}
    for r in res["entries"]:
        for k, v in r["fields"].items():
            seen.setdefault(k, Counter())[first_word(v) or "(empty)"] += 1
    keys = [k for k in CADENCE_FIELDS if k in seen] + sorted(k for k in seen if k not in CADENCE_FIELDS)
    keys += [k for k in res["declared"] if k not in seen]
    return [{"field": k, "defined_by": "cadence" if k in CADENCE_FIELDS else
             ("preamble" if k in res["declared"] else "undeclared"),
             "entries": sum(seen.get(k, Counter()).values()), "declared": res["declared"].get(k),
             "values": dict(sorted(seen.get(k, Counter()).items(), key=lambda kv: (-kv[1], kv[0])))} for k in keys]


def archive_loss(led: Ledger, base: Ledger) -> list[dict]:
    """The archive only grows: an id archived in ``base`` that is now in neither the ledger nor the archive
    is lost (an error, ``archive-loss``); one back in the ledger is reopened (ℹ, ``archive-reopened``)."""
    text, arch = led.texts()
    was = heading_nums(base.texts()[1])
    if not was:
        return []
    now, live = heading_nums(arch), heading_nums(text)
    lost, back = sorted(was - now - live), sorted((was - now) & live)
    spelled = {_num(e["id"]): e["id"] for e in entries(base.texts()[1])}
    ids = lambda ns: ", ".join(f"{spelled[n].split('-')[0]}-{n:03d}" for n in ns)  # noqa: E731
    out = []
    if lost:
        out.append({"level": "error", "id": None, "field": None, "kind": "archive-loss", "standing": False,
                    "text": f"⚠ the archive lost {ids(lost)}: an archived entry is never removed, so restore "
                            "it from the base"})
    if back:
        out.append({"level": "info", "id": None, "field": None, "kind": "archive-reopened", "standing": False,
                    "text": f"ℹ {ids(back)} left the archive for the ledger: reopened, not lost"})
    return out


def not_canonical(led: Ledger, base: Ledger) -> list[dict]:
    """An error for each entry file of a v2 ledger that differs from ``base``'s (or is new) and is not in
    canonical form, naming ``fmt``; a file ``canonical()`` refuses names its hand fix. An entry the change
    did not touch is never judged."""
    if not led.v2:
        return []
    then = {os.path.relpath(p, base.path): t for p, t in base.files.items()} if base.v2 else {}
    out = []
    for p, text in sorted(led.files.items()):
        m = ENTRY_FILE_RE.match(os.path.basename(p))
        if not m or then.get(os.path.relpath(p, led.path)) == text:
            continue
        tid = os.path.basename(p)[:-3]
        try:
            ok, why = canonical(text) == text, ""
        except Refused as e:
            ok, why = False, f"{e}; fix it by hand, then `fmt {tid}`"
        if not ok:
            out.append({"level": "error", "id": tid, "field": None, "kind": "not-canonical", "standing": False,
                        "text": f"⚠ {tid}: " + (why or f"{p} is not in canonical form — `fmt {tid}` writes it")})
    return out


def report_check(led: Ledger, base: Ledger | None, resolve: Resolve | None, today: str) -> list[dict]:
    """``--check``'s flags: ``check()`` (against ``base``'s ledger text when given), and with a base the
    archive's losses and the changed entry files not in canonical form."""
    recs = _flags(led, base.texts()[0] if base else None, resolve, today)
    if base is not None:
        recs += archive_loss(led, base) + not_canonical(led, base)
    return recs


def _held_by(r: dict) -> str:
    why = [", ".join(r["blocked_by"])] if r["blocked_by"] else []
    if r.get("parts_open"):
        why.append(f"parts open: {', '.join(r['parts_open'])}")
    return "; ".join(why)


def _row(r: dict) -> str:
    return f"  {r['id']:<7} {r['priority']:<7} {r['type']:<8} {r['title']}"


# -- the command line -------------------------------------------------------------------------------

def _field_flags(ap: argparse.ArgumentParser, helps: Mapping[str, str]) -> None:
    for dest, name in FIELDS:
        ap.add_argument(f"--{dest.replace('_', '-')}", dest=dest, metavar=name.upper().replace(" ", "_"),
                        help=helps.get(dest, f"the {name} field"))
    ap.add_argument("--field", action="append", default=[], metavar="NAME=VALUE", help="a repo's own field; repeatable")


def _fields_given(a: argparse.Namespace) -> list[tuple[str, str]]:
    out = [(name, getattr(a, dest)) for dest, name in FIELDS if getattr(a, dest) is not None]
    for f in a.field:
        k, eq, v = f.partition("=")
        if not eq or not k.strip():
            raise Unusable(f"--field takes NAME=VALUE, not {f!r}")
        out.append((k.strip(), v))
    keys = [field_key(n) for n, _ in out]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise Unusable(f"a field is given twice: {', '.join(dup)}")
    return out


def _read_src(flag: str, src: str) -> str:
    try:
        if src == "-":
            return sys.stdin.read()
        with open(src, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise Unusable(f"{flag}: cannot read {src} ({e.__class__.__name__})") from None


def _common(ap: argparse.ArgumentParser, write_cmd: bool) -> None:
    ap.add_argument("--ledger", help=f"a v2 directory or a v1 file; default: {LEDGER_DIR} when it is a directory, "
                                     f"else {LEDGER_FILE}")
    ap.add_argument("--resolved", metavar="FILE", help="other repos' entries: a JSON object from <repo>#TD-n to its state")
    ap.add_argument("--today", help="the date the write records and pickable reads, YYYY-MM-DD (default: the UTC clock)")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    if write_cmd:
        ap.add_argument("--base", help="the ledger where the change started (a v2 directory or a v1 file); "
                                       "default: the ledger as it stands")
        ap.add_argument("--plan", action="store_true", help="print the changes as JSON and write nothing")


def _write_parser(cmd: str) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"ledgerboard.ledger {cmd}", description={
        "fmt": "write each entry of a v2 ledger in canonical form",
        "migrate-body": "rewrite each entry of a v2 ledger so check() flags no lead-form, glued-lead or field-lines "
                        "(v3.3)",
        "take-board": "move a board's open items onto the ledger's entries, once, as the repo moves (a moved ledger)",
        "new": "file a new entry in a v2 ledger, in canonical form, under an id the caller took",
        "set": "set an open entry's header fields (an empty value removes one; a lift or a reassign keeps the "
               "Blocked by's comments), or (v2.8) its title",
        "note": "append a dated line to an entry's Log (v2.8: an archived one too, in place)",
        "edit": "replace one section of an open entry (or add it where SPEC puts it), or remove a misplaced one (v2.8) "
                "or the Ask (v3.1), Answers, Lifts or Context (v3.6) of an entry with no decision",
        "archive": "archive an open entry (Resolved, Superseded or Dropped) and move its file to archive/",
        "reopen": "reopen an archived entry and move its file back into the ledger",
        "renumber": "give an open entry the id the caller took: its file, heading, the fields naming it, its rank line",
        "lift": "lift one gate from an open entry and log it in one of the fixed gate lifted shapes",
        "split": "split a v1 ledger file into its v2 directory, its links rewritten",
        "relink": "point the given files' links into a split v1 ledger at its entry files",
        "ask": "ask a person a question on an open entry, in one write (a moved ledger)",
        "step": "give a person a step on an open entry, in one write (a moved ledger)",
        "answer": "the person's own answer on an entry's gate (a moved ledger)",
        "applied": "take off an answered gate whose answer was acted on (a moved ledger)",
        "found": "take off a step a session has found done; a last step archives the entry (a moved ledger)",
        "left-answer": "write an answer whose asker is gone on its entry, or on one of its own (a moved ledger)",
        "number": "give entries with no number the ids the caller took, all in one write (a moved ledger)",
        "done": "Done…: close an open entry by hand and archive it (a moved ledger)",
        "design": "Back to design…: send an open entry back to its design (a moved ledger)",
        "check-build": "file the gate sweep's entry about a gate a session has to see to (a moved ledger)",
        "prefix": "give the ledger's entries a short name of the repo's own, on a ledger at Ledgerboard: 4 (v4.0)"}[cmd])
    if cmd in ("fmt", "migrate-body"):
        ap.add_argument("ids", nargs="*", metavar="TD-n", help="the entries to rewrite; default: every entry")
        ap.add_argument("--check", action="store_true", help="list the entries that would change; write nothing")
        if cmd == "migrate-body":
            ap.add_argument("--id", action="append", nargs="+", default=[], dest="id_takes", metavar=("TD-n", "NONCE"),
                            help="an id the caller took, and optionally that take's nonce, for an entry two people's "
                                 "gates are parted onto; repeat for each (a ledger at 4)")
            ap.add_argument("--moved-from", metavar="COMMIT",
                            help="the default branch's commit this repo's move is made from: written as the Moved "
                                 "from: line of a ledger that declares less than 4 and has none")
            ap.add_argument("--board", metavar="DIR", help="the board's directory, in a ledger at 4 before take-board: "
                                                           "its People: and the other lines a move carries over are "
                                                           "read from it, and it is not written")
    elif cmd == "take-board":
        ap.add_argument("--board", metavar="DIR", help="the board's directory (--put-back: none for a repo with none)")
        ap.add_argument("--put-back", action="store_true",
                        help="undo the move for what the default branch has changed since it was made")
        ap.add_argument("--then", metavar="DIR", help="--put-back: a directory holding the files of the commit that "
                                                      "Moved from: names, at the same relative paths")
        ap.add_argument("--now", metavar="DIR", help="--put-back: the same, of the commit this branch now leaves the "
                                                     "default branch at")
        ap.add_argument("--moved-from", metavar="COMMIT", help="--put-back: --now's commit")
        ap.add_argument("--id", action="append", nargs="+", default=[], dest="id_takes", metavar=("TD-n", "NONCE"),
                        help="an id the caller took, and optionally that take's nonce, for an entry to file; repeat "
                             "for each")
        ap.add_argument("--own", action="append", default=[], metavar="ITEM",
                        help="a listed item that asks something else: file it as an entry of its own; repeat")
        ap.add_argument("--person", help="whom an item is for where nothing names them")
        ap.add_argument("--repo", help="this repo's name, so a Context naming <repo>#TD-n is this ledger's")
        ap.add_argument("--also", nargs="+", action="extend", default=[], metavar="FILE",
                        help="other files whose links to a closed item are rewritten")
    elif cmd == "split":
        ap.add_argument("--archive", help="the v1 ledger's archive; default: <stem>_archive.md beside it")
        ap.add_argument("--to", metavar="DIR", help="the new directory; default: ledger/ beside the v1 file")
        ap.add_argument("--also", nargs="+", action="extend", default=[], metavar="FILE",
                        help="other files whose links into the v1 files are rewritten")
    elif cmd == "relink":
        ap.add_argument("files", nargs="+", metavar="FILE", help="the files whose links into the v1 ledger are rewritten")
        ap.add_argument("--was", metavar="FILE", help="the v1 ledger file it was split from; default: "
                                                      "technical_debt.md beside the directory")
    elif cmd == "prefix":
        ap.add_argument("name", metavar="NAME", help="two to six capital letters; the names the line had are kept")
    elif cmd == "left-answer":
        ap.add_argument("--person", help="who was asked and answered")
        ap.add_argument("--file", required=True, metavar="FILE", help="the question file, or - for stdin")
        ap.add_argument("--answer", required=True, help="the person's words")
        ap.add_argument("--about", metavar="TD-n", help="the entry the question was about")
        ap.add_argument("--id", metavar="TD-n", help="the id of the entry to file, where it takes one of its own")
        ap.add_argument("--title", help="that entry's title")
        ap.add_argument("--take", metavar="NONCE", help="the counter take's nonce, written as Id take")
        ap.add_argument("--owner", help="its Owner; default: the one most build entries have")
        ap.add_argument("--session", help="the session writing it")
    elif cmd == "number":
        ap.add_argument("--give", action="append", nargs="+", required=True, metavar=("FILE TD-n", "NONCE"),
                        help="a file of unnumbered/, the id the caller took for it and, optionally, that take's nonce; "
                             "repeat for each file")
        ap.add_argument("--also", nargs="+", action="extend", default=[], metavar="FILE",
                        help="other files whose links to a numbered file are rewritten")
    elif cmd == "new":
        which = ap.add_mutually_exclusive_group(required=True)
        which.add_argument("--id", metavar="TD-n", help="the entry's id, taken by the caller")
        which.add_argument("--unnumbered", action="store_true",
                           help="file it with no number, under unnumbered/ (a moved ledger)")
        ap.add_argument("--nonce", metavar="HEX", help="with --unnumbered: the file name's eight hex digits; "
                                                       "default: drawn")
        ap.add_argument("--title", required=True)
        _field_flags(ap, {"added": "default: today", "status": "default: Open",
                          "location": "the **Location:** body section, after the Why (v2.7: not a header field)"})
        for s in ("why", "ask", "context", "fix", "done-when"):
            ap.add_argument(f"--{s}", metavar="FILE", help=f"the {s.replace('-', ' ').capitalize()} section from a "
                                                           "file, or - for stdin" + (
                                                               " (v3.1: beside a decision (<person>) gate; never "
                                                               "empty)" if s == "ask" else
                                                               " (v3.3: the Ask's context, written right after it; "
                                                               "only with an Ask: --ask, or v4.0's --field Ask=…)"
                                                               if s == "context" else ""))
        ap.add_argument("--take", metavar="NONCE", help="the counter take's nonce, written as Id take")
        ap.add_argument("--by", help="who filed it: the Log's filed by line (with --session and --words)")
        ap.add_argument("--session", help="the session that filed it")
        ap.add_argument("--words", help="the filed by line's words")
        ap.add_argument("--while", dest="while_", metavar="ID", help="the entry being worked on when this one was found")
        kinds = ap.add_mutually_exclusive_group()
        kinds.add_argument("--step", help="a step of a person's, with work left after it (a moved ledger)")
        kinds.add_argument("--last-step", help="a step after which nothing is left (a moved ledger)")
        kinds.add_argument("--question", metavar="FILE", help="a question file, or - for stdin (a moved ledger)")
        ap.add_argument("--look", action="store_true", help="the step is a look: Works | Not right: <what>")
        for flag, said in (("person", "who the step or question is for"), ("due", "the day it is wanted by"),
                           ("doer", "who could do the step instead: a repo, or `team <team>`"),
                           ("scope", "the scope a delegate may answer the question under")):
            ap.add_argument(f"--{flag}", help=said)
    elif cmd == "check-build":
        ap.add_argument("waiting", metavar="TD-n", help="the entry that waits on the gate")
        ap.add_argument("--gate", required=True, help='the gate: "event (<name>)" or "until D"')
        ap.add_argument("--wrong", required=True, choices=tuple(CHECK_WRONG), help="what is wrong with it")
        ap.add_argument("--evidence", help="what the sweep read, one line")
        ap.add_argument("--by", required=True, help="the host's token")
        ap.add_argument("--id", required=True, metavar="TD-m", help="the new entry's id, taken by the caller")
        ap.add_argument("--take", metavar="NONCE", help="the counter take's nonce, written as Id take")
        ap.add_argument("--owner", help="its Owner; default: the one most build entries have")
    else:
        ap.add_argument("id", metavar="TD-n")
        if cmd == "set":
            _field_flags(ap, {"location": "empty only: removes a header Location (v2.7: write the body section with "
                                          "edit --section Location)"})
            ap.add_argument("--title", help="the heading's title, logged retitled: was \"<old>\" (v2.8)")
            ap.add_argument("--due", help="the Due header field, the day a person's answer or step is wanted by "
                            "(a moved ledger); empty removes it")
            ap.add_argument("--by", help="who lifts or reassigns a decision the new Blocked by drops (the caller has "
                                         "checked who ran it)")
            ap.add_argument("--answer", help="the lifting answer's label (default Go)")
            _board_flags(ap)
            ap.add_argument("--delegate", help="the delegate who answered for --by (v3.4): the Log line names it; "
                                               "with --scope and an explicit --answer")
            ap.add_argument("--scope", help="the scope a delegated answer used (v3.4), with --delegate")
            ap.add_argument("--override", metavar="WHY", help="lift the dropped decision by override: by anyone, with its why")
            ap.add_argument("--why", help="a reassign's why (the new Blocked by swaps one decision for another)")
            ap.add_argument("--ask", metavar="FILE", help="the Ask section's words from a file, or - for stdin, written "
                            "after the fields in the same write: a decision (<person>) and its Ask together (v3.1)")
            ap.add_argument("--context", metavar="FILE", help="the Context section's words from a file, or - for stdin, "
                            "written right after the entry's Ask in the same write (v3.3), or where edit --section adds a section "
                            "when the Ask is a header field (v4.0)")
        elif cmd == "lift":
            ap.add_argument("--gate", required=True, help='the gate: "decision (<person>)", "event (<name>)" or "until D"')
            ap.add_argument("--by", required=True, help="who lifts it: a person, or a host's token with --evidence or until")
            ap.add_argument("--answer", help="a person's lifting answer (a decision, or an event from a sweep item)")
            ap.add_argument("--evidence", help="a host's event lift: <repo>#<n> (pr-merged), <repo>@<sha> (file-contains, ref-includes), "
                                                    "or <source>/<id> or <source>@<YYYYMMDDTHHMMSSZ> (host-log)")
            _board_flags(ap)
            ap.add_argument("--people", help="the board's People:, comma-separated")
            ap.add_argument("--answered-by", choices=("owner", "any"), help="the board's Answered by:")
        elif cmd == "ask":
            ap.add_argument("--file", required=True, metavar="FILE", help="the question file, or - for stdin: **Ask:**, "
                            "and optionally **Context:**, **Recommended:**, **Caveats:**, **Covers:**, **Lifts:**, **Answers:**")
            ap.add_argument("--release", nargs="+", action="extend", default=[], metavar="TD-n",
                            help="covered parts the question lets go, once the person's answer is in")
            ap.add_argument("--person", help="who is asked")
            ap.add_argument("--scope", help="the scope a delegate may answer it under")
            ap.add_argument("--due", help="the day the answer is wanted by")
            ap.add_argument("--session", help="the session asking, needed to take another gate's place")
            ap.add_argument("--mark", metavar="NONCE", help="end the write with the Log note `asked by the stage "
                            "record: <nonce>` (v4.2)")
        elif cmd == "step":
            what = ap.add_mutually_exclusive_group(required=True)
            what.add_argument("--step", help="the step, one sentence; work is left after it")
            what.add_argument("--last-step", help="the step, one sentence; nothing is left after it")
            ap.add_argument("--look", action="store_true", help="a look: Works | Not right: <what>")
            ap.add_argument("--context", metavar="FILE", help="the Context from a file, or - for stdin")
            ap.add_argument("--due", help="the day the step is wanted by")
            ap.add_argument("--doer", help="who could do it instead: a repo, or `team <team>`")
            ap.add_argument("--person", help="whose step it is")
            ap.add_argument("--session", help="the session writing it, needed to take another gate's place")
        elif cmd == "answer":
            ap.add_argument("words", help="the answer's words: a label, a form filled, or the person's own")
            ap.add_argument("--by", help="who answered (the caller has checked it is them)")
            ap.add_argument("--gate", help='the gate, where the entry carries two: "decision (<person>)"')
            ap.add_argument("--until", help="a Not yet's day")
            ap.add_argument("--delegate", help="the delegate who answered for --by")
            ap.add_argument("--also", nargs="+", action="extend", default=[], metavar="FILE",
                            help="other files whose links are rewritten where the answer archives the entry")
        elif cmd == "applied":
            ap.add_argument("--why", required=True, help="one line: what was done with the answer")
            ap.add_argument("--session", required=True, help="the session that did it")
            ap.add_argument("--gate", help="the gate, where the entry carries two")
        elif cmd == "found":
            ap.add_argument("--why", required=True, help="one line: what was done, where, and what was read to see it")
            ap.add_argument("--session", required=True, help="the session that found it done")
            ap.add_argument("--gate", help="the gate, where the entry carries two")
            ap.add_argument("--also", nargs="+", action="extend", default=[], metavar="FILE",
                            help="other files whose links are rewritten where the entry is archived")
        elif cmd in ("done", "design"):
            who = ap.add_mutually_exclusive_group(required=True)
            who.add_argument("--by", help="the person who pressed (the caller has checked it is them)")
            who.add_argument("--session", help="a person's own session that pressed")
            ap.add_argument("--words", help="the press's one line, where there is one")
            if cmd == "done":
                ap.add_argument("--also", nargs="+", action="extend", default=[], metavar="FILE",
                                help="other files whose links are rewritten for the archived entry")
            else:
                ap.add_argument("--pr", type=int, help="the entry's open pull request, which stays open")
        elif cmd == "note":
            ap.add_argument("words", help="the note, one line")
        elif cmd == "edit":
            ap.add_argument("--section", required=True, help="the section's name: Why, Fix, Done when, … The Log is "
                            "not one: edit refuses it, with or without --remove, and only the writers add its lines "
                            "(note, archive and reopen among them; set and edit log some too). For a wrong note not "
                            "merged yet: put the entry's file back to a copy from just before the note (the last commit "
                            "without it, say; not main's copy, which undoes every other unmerged change to the entry, "
                            "and an entry new on the branch has none there), make again any later change to the entry "
                            "that this undid, then run note again. The writers do not commit, so an entry never "
                            "committed before the note has no copy to go back to")
            ap.add_argument("--from", dest="src", metavar="FILE", help="its new text from a file, or - for stdin")
            ap.add_argument("--remove", action="store_true", help="remove the section, in place of --from: only one "
                            "named Title or as a header field (v2.8), or the Ask (v3.1), Answers, Lifts or Context "
                            "(v3.6) of an entry with no decision")
        elif cmd in ("archive", "reopen"):
            ap.add_argument("--why", required=True, help="one line: why it is archived, or open again")
            if cmd == "archive":
                ap.add_argument("--pr", type=int, help="Resolved: the PR that resolved it, as the forge numbered it")
                ap.add_argument("--pointer", help="Resolved: where its lasting content now lives")
                ap.add_argument("--as-is", action="store_true", help="Resolved: keep the Fix, the Resolved line after it")
                how = ap.add_mutually_exclusive_group()
                how.add_argument("--superseded-by", metavar="ID", help="Superseded by that entry (TD-n or <repo>#TD-n), "
                                                                       "its dependents rewired to it")
                how.add_argument("--dropped", action="store_true", help="Dropped: decided not to do it")
        else:
            ap.add_argument("--id", required=True, dest="new", metavar="TD-n", help="the new id, taken by the caller")
            ap.add_argument("--take", metavar="NONCE", help="the counter take's nonce, written as Id take")
        if cmd in ("archive", "reopen", "renumber"):
            ap.add_argument("--also", nargs="+", action="extend", default=[], metavar="FILE",
                            help="other files whose links to the moved file are rewritten")
    _common(ap, write_cmd=cmd not in ("fmt", "migrate-body", "split", "relink"))
    if cmd in ("fmt", "split", "relink", "migrate-body"):
        ap.add_argument("--plan", action="store_true", help="print the changes as JSON and write nothing")
    return ap


def _board_flags(ap: argparse.ArgumentParser) -> None:
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--board", metavar="REPO", help="the covering item is on that repo's board: logs ; board <repo>")
    g.add_argument("--no-board-item", action="store_true", help="no item covers the gate: logs ; no board item")
    g.add_argument("--shared-item", action="store_true", help="the covering item is a parent snapshot left open")


def _suffix(a: argparse.Namespace) -> str | None:
    if a.board is not None:
        return f"board {a.board}"
    return "no board item" if a.no_board_item else "shared board item left open" if a.shared_item else None


def _ledger_arg(a: argparse.Namespace) -> str:
    if a.ledger:
        return a.ledger
    return LEDGER_DIR if os.path.isdir(LEDGER_DIR) else LEDGER_FILE


def _takes(a: argparse.Namespace) -> list[tuple[str, str | None]]:
    """``--id TD-n [NONCE]``, each as (id, nonce or None)."""
    if bad := [g for g in a.id_takes if len(g) > 2]:
        raise Unusable(f"--id takes TD-n [NONCE], not {' '.join(bad[0])!r}")
    return [(g[0], g[1] if len(g) == 2 else None) for g in a.id_takes]


def _build(cmd: str, a: argparse.Namespace, resolve: Resolved) -> Plan:
    if cmd == "split":
        led = Ledger.open(a.ledger or LEDGER_FILE, a.archive)
        return plan_split(led, a.to, also={p: _read_raw(p) for p in dict.fromkeys(a.also)})
    led = Ledger.open(_ledger_arg(a))
    if cmd == "relink":
        return plan_relink(led, {p: _read_raw(p) for p in dict.fromkeys(a.files)}, a.was)
    if cmd == "fmt":
        return plan_fmt(led, a.ids)
    if cmd == "migrate-body":
        return plan_migrate_body(led, a.ids, takes=_takes(a), today=a.today, moved_from_commit=a.moved_from, board=a.board)
    base = Ledger.open(a.base) if a.base else None
    if cmd == "take-board" and a.put_back:
        if a.id_takes or a.own or not (a.then and a.now and a.moved_from):
            raise Unusable("--put-back takes --then DIR, --now DIR and --moved-from COMMIT, and neither --id nor --own")
        return plan_put_back(led, a.board, then=a.then, now=a.now, commit=a.moved_from, repo=a.repo,
                             also={p: _read_raw(p) for p in dict.fromkeys(a.also)})
    if cmd == "take-board":
        if a.board is None or a.then or a.now or a.moved_from:
            raise Unusable("take-board takes --board DIR; --then, --now and --moved-from go with --put-back")
        return plan_take_board(led, a.board, takes=_takes(a), own=a.own, person=a.person, repo=a.repo,
                               also={p: _read_raw(p) for p in dict.fromkeys(a.also)}, base=base, resolve=resolve,
                               today=a.today)
    if cmd == "prefix":
        return plan_prefix(led, a.name, base=base, resolve=resolve, today=a.today)
    if cmd in ("new", "set"):
        loc = [f for f in a.field if field_key(f.partition("=")[0]) == "location"]
        if cmd == "new" and loc:
            raise Unusable("--field Location=… is not a header field from v2.7: give --location, which writes "
                           "the **Location:** body section")
        if cmd == "set" and ((a.location or "").strip() or any(f.partition("=")[2].strip() for f in loc)):
            raise Unusable(f"Location is not a header field from v2.7: write the body section with edit {a.id} "
                           "--section Location (an empty --location still removes the header field)")
    if cmd == "ask":
        return plan_ask(led, a.id, _read_src("--file", a.file), person=a.person, scope=a.scope, due=a.due,
                        release=a.release,
                        session=a.session, base=base, resolve=resolve, today=a.today, mark=a.mark)
    if cmd == "step":
        context = _read_src("--context", a.context) if a.context is not None else None
        return plan_step(led, a.id, a.step or a.last_step, person=a.person, last=a.last_step is not None, look=a.look,
                         context=context, due=a.due, doer=a.doer, session=a.session, base=base, resolve=resolve,
                         today=a.today)
    if cmd == "answer":
        return plan_answer(led, a.id, a.words, a.by, gate_=a.gate, until=a.until, delegate=a.delegate,
                           also={p: _read_raw(p) for p in dict.fromkeys(a.also)}, base=base, resolve=resolve,
                           today=a.today)
    if cmd == "applied":
        return plan_applied(led, a.id, a.why, a.session, gate_=a.gate, base=base, resolve=resolve, today=a.today)
    if cmd == "found":
        return plan_found(led, a.id, a.why, a.session, gate_=a.gate,
                          also={p: _read_raw(p) for p in dict.fromkeys(a.also)}, base=base, resolve=resolve,
                          today=a.today)
    if cmd == "done":
        return plan_done(led, a.id, by=a.by, session=a.session, words=a.words,
                         also={p: _read_raw(p) for p in dict.fromkeys(a.also)}, base=base, resolve=resolve,
                         today=a.today)
    if cmd == "design":
        return plan_design(led, a.id, by=a.by, session=a.session, words=a.words, pr=a.pr, base=base, resolve=resolve,
                           today=a.today)
    if cmd == "left-answer":
        return plan_left_answer(led, a.person, _read_src("--file", a.file), a.answer, about=a.about, tid=a.id,
                                title=a.title, take=a.take, owner=a.owner, session=a.session, base=base,
                                resolve=resolve, today=a.today)
    if cmd == "check-build":
        return plan_check_build(led, a.waiting, a.gate, a.wrong, a.by, a.id, take=a.take, evidence=a.evidence,
                                owner=a.owner, base=base, resolve=resolve, today=a.today)
    if cmd == "number":
        if bad := [g for g in a.give if len(g) not in (2, 3)]:
            raise Unusable(f"--give takes FILE TD-n [NONCE], not {' '.join(bad[0])!r}")
        return plan_number(led, [(g[0], g[1], g[2] if len(g) == 3 else None) for g in a.give],
                           also={p: _read_raw(p) for p in dict.fromkeys(a.also)}, base=base, resolve=resolve,
                           today=a.today)
    if cmd == "new":
        if a.nonce is not None and not a.unnumbered:
            raise Unusable("--nonce names an --unnumbered file")
        stepped = a.step is not None or a.last_step is not None
        if a.look and not stepped:
            raise Unusable("--look is a step's: give --step or --last-step")
        if a.doer is not None and not stepped:
            raise Unusable("--doer is a step's: give --step or --last-step")
        if a.scope is not None and a.question is None:
            raise Unusable("--scope is a question's: give --question")
        if (a.due is not None or a.person is not None) and not stepped and a.question is None:
            raise Unusable("--due and --person go with --step, --last-step or --question")
        if a.question is not None and (a.ask is not None or a.context is not None):
            raise Unusable("the question file holds the Ask and the Context: give no --ask or --context")
        if stepped and a.ask is not None:
            raise Unusable("a step has no Ask")
        if not a.priority and a.last_step is None:
            raise Unusable("--priority is required (High, Medium or Low)")
        if not a.why:
            raise Unusable("--why is required: the Why is the point of an entry")
        if [a.why, a.ask, a.context, a.fix, a.done_when].count("-") > 1:
            raise Unusable("only one section can come from stdin")
        if a.context is not None and a.ask is None and not stepped and not any(  # v4.0: a header Ask is an Ask too
                field_key(n) == "ask" and str(v or "").strip() for n, v in _fields_given(a)):
            raise Unusable("--context is an Ask's context (v3.3): give it with "
                           + ("--field Ask=…" if "ask" in {field_key(str(k)) for k in declared(led.texts()[0])[0]}
                              else "--ask"))
        sections = []
        for name, src in (("Why", a.why), ("Ask", a.ask), ("Context", None if stepped else a.context), ("Fix", a.fix),
                          ("Done when", a.done_when)):
            body = _read_src(f"--{name.lower().replace(' ', '-')}", src).strip() if src is not None else ""
            if name == "Ask" and src is not None and not body:  # v3.1: never skipped as the others are
                raise Refused("--ask is empty: an Ask with no words asks nothing")
            if body:
                sections.append((name, body))
        filed = None
        parts = {"who": a.by, "session": a.session, "words": a.words}
        if any(v is not None for v in parts.values()) or a.while_ is not None:
            missing = [f"--{'by' if k == 'who' else k}" for k, v in parts.items() if v is None]
            if missing:
                raise Unusable(f"the filed by line needs --by, --session and --words: {', '.join(missing)} missing")
            filed = dict(parts, **({"while": a.while_} if a.while_ else {}))
        step = question = None
        if stepped:
            step = {"sentence": a.step or a.last_step, "last": a.last_step is not None, "look": a.look,
                    "due": a.due, "doer": a.doer,
                    "context": _read_src("--context", a.context) if a.context is not None else None}
        if a.question is not None:
            question = {"sections": question_sections(_read_src("--question", a.question)), "scope": a.scope,
                        "due": a.due}
        return plan_new(led, None if a.unnumbered else a.id, a.title, _fields_given(a), sections, take=a.take, filed=filed, step=step,
                        question=question, person=a.person, nonce=a.nonce,
                        base=base, resolve=resolve, today=a.today)
    if cmd == "set":
        fields = dict(_fields_given(a))
        if a.due is not None:
            if any(field_key(n) == "due" for n in fields):
                raise Unusable("a field is given twice: due")
            if a.due.strip() and not _real_day(a.due.strip()):
                raise Refused(f"--due is a date, YYYY-MM-DD, or empty, not {a.due!r}")
            fields["Due"] = a.due.strip()
        if a.title is not None and not a.title.strip():
            raise Unusable("--title is empty: an entry keeps a title")
        if not fields and a.title is None and a.context is None:
            raise Unusable("give at least one field, or --title, to set")
        if a.ask == "-" and a.context == "-":
            raise Unusable("only one section can come from stdin")
        ask = _read_src("--ask", a.ask) if a.ask is not None else None
        context = _read_src("--context", a.context) if a.context is not None else None
        return plan_edit(led, "set", a.id, fields=fields, by=a.by, answer=a.answer, suffix=_suffix(a),
                         override=a.override, why=a.why, base=base, resolve=resolve, today=a.today, title=a.title,
                         ask=ask, context=context, delegate=a.delegate, scope=a.scope)
    if cmd == "lift":
        people = [x.strip() for x in a.people.split(",") if x.strip()] if a.people is not None else None
        return plan_lift(led, a.id, a.gate, a.by, answer=a.answer, evidence=a.evidence, suffix=_suffix(a),
                         people=people, answered_by=a.answered_by, base=base, resolve=resolve, today=a.today)
    if cmd == "note":
        return plan_edit(led, "note", a.id, words=a.words, base=base, resolve=resolve, today=a.today)
    if cmd in ("archive", "reopen", "renumber"):
        also = {p: _read_raw(p) for p in dict.fromkeys(a.also)}
        kw = {"also": also, "base": base, "resolve": resolve, "today": a.today}
        if cmd == "renumber":
            return plan_renumber(led, a.id, a.new, take=a.take, **kw)
        if cmd == "reopen":
            return plan_reopen(led, a.id, a.why, **kw)
        if (a.superseded_by or a.dropped) and (a.pr is not None or a.pointer is not None or a.as_is):
            raise Unusable("--pr, --pointer and --as-is are a Resolved archive's: a superseded or dropped entry "
                           "keeps its Why and Fix")
        return plan_archive(led, a.id, a.why, pr=a.pr, pointer=a.pointer, as_is=a.as_is,
                            superseded_by=a.superseded_by, dropped=a.dropped, **kw)
    if a.remove and a.src is not None:
        raise Unusable("--remove takes no --from: it removes the section")
    if a.remove:
        return plan_edit(led, "edit", a.id, section=a.section, remove=True, base=base, resolve=resolve,
                         today=a.today)
    if a.src is None:
        raise Unusable("give --from FILE|- with the section's text, or --remove")
    words = _read_src("--from", a.src).strip()
    if not words:
        raise Unusable("--from is empty: a section is never emptied by edit")
    return plan_edit(led, "edit", a.id, section=a.section, words=words, base=base, resolve=resolve,
                     today=a.today)


def _say(a: argparse.Namespace, cmd: str, obj: dict, text: str, code: int) -> int:
    if a.json or getattr(a, "plan", False):
        print(json.dumps({"action": cmd, **obj}, ensure_ascii=False))
    else:
        print(f"ledgerboard.ledger: {text}", file=sys.stderr)
    return code


def run_write(cmd: str, argv: list[str]) -> int:
    ap = _write_parser(cmd)
    a = ap.parse_args(argv)
    try:
        resolve = Resolved.from_file(getattr(a, "resolved", None))
        try:
            plan = _build(cmd, a, resolve)
        except Refused:
            if resolve.needs:
                raise Needs(resolve.needs) from None
            raise
        if resolve.needs:
            raise Needs(resolve.needs)
    except Needs as e:
        return _say(a, cmd, {"needs": e.ids}, f"needs: {', '.join(e.ids)}", 3)
    except Unusable as e:
        return _say(a, cmd, {"unusable": str(e)}, f"{cmd}: {e}", 2)
    except Refused as e:
        return _say(a, cmd, {"refused": str(e)}, f"{cmd}: refused, nothing written — {e}", 1)
    check_only = cmd in ("fmt", "migrate-body") and a.check
    if getattr(a, "plan", False) or check_only:
        if check_only and not a.json:
            for p in plan.info["formatted" if cmd == "fmt" else "migrated"]:
                print(f"would change: {p}")
            for r in plan.info["refused"]:
                print(f"{r['path']}: refused, left alone — {r['why']}", file=sys.stderr)
        else:
            print(json.dumps(plan.as_json(), ensure_ascii=False))
        return 1 if cmd in ("fmt", "migrate-body") and (plan.info["refused"] or (check_only and plan.changes)) else 0
    try:
        paths = apply(plan)
    except OSError as e:
        return _say(a, cmd, {"failed": str(e)}, f"{cmd}: the write failed, every file restored: {e}", 4)
    if a.json:
        print(json.dumps({"action": plan.action, "subject": plan.subject, "paths": paths, **plan.info},
                         ensure_ascii=False))
    else:
        for p in paths:
            print(p)
        for t in plan.info.get("let_go", []):
            print(f"check — let go: the live check {t} waited on {plan.info['id']}, and the ledger has no Live ref: "
                  "line to hold it until the build is live", file=sys.stderr)
        for n in plan.info.get("notes", []):
            print(f"note — {n}", file=sys.stderr)
        if on := plan.info.get("waiting_on"):
            for what, got in (("waits on it", on["blocked"]), ("it is Part of", [on["parent"]] if on["parent"] else []),
                              ("waits on that one", on["parent_blocked"])):
                if got:
                    print(f"check — {what}: {', '.join(got)}", file=sys.stderr)
        if let_go := plan.info.get("released"):
            print(f"check — lets go: {', '.join(let_go)} (read each: a session can take it at once)", file=sys.stderr)
        for w in plan.info.get("warnings", []):
            print(f"note — a link left as it was: {w}", file=sys.stderr)
        for m in plan.info.get("mentions", []):
            print(f"check — names {plan.info['was']} in prose: {m}", file=sys.stderr)
        for r in plan.info.get("refused", []):
            print(f"{r['path']}: refused, left alone — {r['why']}", file=sys.stderr)
    if cmd == "take-board" and "differs" in plan.info:
        for d in plan.info["differs"]:
            print(f"check — the default branch {d['change']} {d['what']} {d['id']}", file=sys.stderr)
        return 0
    if cmd == "take-board":
        for r in plan.info["listed"]:
            print(f"{r['item']}: left on the board — {r['why']}", file=sys.stderr)
        return 1 if plan.info["listed"] else 0
    for r in plan.info.get("parted", []):
        print(f"check — {r['id']} was parted from {r['from']} for {r['person']}: read its Ask", file=sys.stderr)
    return 1 if cmd in ("fmt", "migrate-body") and plan.info["refused"] else 0


def report_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ledgerboard.ledger", description=__doc__.split("\n", 1)[0])
    ap.add_argument("--pickable", nargs="?", const=True, default=None, metavar="yes|no",
                    help="alone: the pick order, the blocked entries and the flags; with --list/--counts: keep only "
                         "entries whose derived pickable is yes (or no)")
    ap.add_argument("--list", action="store_true", help="every entry the filters keep, in pick order")
    ap.add_argument("--counts", metavar="FIELD[,FIELD]", help="count the kept entries per value of one or two fields")
    ap.add_argument("--fields", action="store_true", help="every field the entries carry, and each one's vocabulary")
    ap.add_argument("--check", action="store_true", help="only the flags; exit 1 when an error (⚠) stands")
    ap.add_argument("--summary", action="store_true", help="the summary table: one row per entry in pick order")
    ap.add_argument("--base", help="with --check: the ledger where the change started; only what changed since counts")
    ap.add_argument("--where", action="append", default=[], metavar="FIELD=VALUE",
                    help="keep entries whose FIELD's first word is VALUE (FIELD= : absent or empty); repeatable")
    for name in ALIASES:
        ap.add_argument(f"--{name}", metavar=name.upper(), help=f"same as --where {name}=VALUE")
    ap.add_argument("--archive", help="a v1 ledger's archive; default: <stem>_archive.md beside it")
    _common(ap, write_cmd=False)
    return ap


def run_report(argv: list[str]) -> int:
    ap = report_parser()
    a = ap.parse_args(argv)
    modes = [m for m in ("list", "counts", "fields", "check", "summary") if getattr(a, m)]
    if a.pickable is not None and not modes:
        if a.pickable is not True:
            ap.error("--pickable yes|no filters --list or --counts; alone, --pickable takes no value")
        modes = ["pickable"]
    if len(modes) != 1:
        ap.error("give exactly one of --pickable, --list, --counts, --fields, --check, --summary, "
                 f"or an action: {', '.join(WRITES)}")
    mode = modes[0]
    if a.base is not None and mode != "check":
        ap.error("--base applies to --check only")
    want = None
    if mode in ("list", "counts") and a.pickable is not None:
        if a.pickable is True or a.pickable.lower() == "yes":
            want = True
        elif a.pickable.lower() == "no":
            want = False
        else:
            ap.error(f"--pickable takes yes or no, not {a.pickable!r}")
    where = []
    for term in a.where + [f"{n}={getattr(a, n)}" for n in ALIASES if getattr(a, n) is not None]:
        k, eq, v = term.partition("=")
        if not eq or not field_key(k):
            ap.error(f"--where takes FIELD=VALUE, not {term!r}")
        where.append((field_key(k), first_word(v)))
    if (where or want is not None) and mode not in ("list", "counts"):
        ap.error("filters apply to --list and --counts only")
    by = [field_key(x) for x in (a.counts or "").split(",") if x.strip()]
    if mode == "counts" and not 1 <= len(by) <= 2:
        ap.error("--counts takes one or two fields, comma-separated")
    try:
        resolve = Resolved.from_file(a.resolved)
        day = _today(a.today)
        led = Ledger.open(_ledger_arg(a), a.archive)
        if mode == "check":
            recs = report_check(led, Ledger.open(a.base) if a.base else None, resolve, day)
        else:
            text, arch = led.texts()
            res = pickable(text, arch, resolve, rank_text=led.rank(), today=day)
        if resolve.needs:
            raise Needs(resolve.needs)
    except Needs as e:
        return _say(a, mode, {"needs": e.ids}, f"needs: {', '.join(e.ids)}", 3)
    except Refused as e:
        return _say(a, mode, {"unusable": str(e)}, str(e), 2)
    if mode == "check":
        errors = [r for r in recs if r["level"] == "error"]
        if a.json:
            print(json.dumps({"flags": recs, "errors": len(errors)}, ensure_ascii=False))
            return 1 if errors else 0
        for r in recs:
            if not r["standing"]:
                print(r["text"])
        standing = sum(r["standing"] for r in recs)
        print(f"ledger check: {len(errors)} error(s)"
              + (f"; {standing} standing flag(s) on entries unchanged since the base, not shown" if standing else ""))
        return 1 if errors else 0
    if a.json:
        keys = {"summary": ("entries", "flags"), "pickable": ("pickable", "blocked", "flags")}.get(mode)
        if keys:
            obj = {k: res[k] for k in keys}
        elif mode == "list":
            obj = {"entries": select(res["entries"], where, want), "flags": res["flags"]}
        elif mode == "counts":
            obj = {"by": by, "counts": counts(select(res["entries"], where, want), by), "flags": res["flags"]}
        else:
            obj = {"fields": field_summary(res), "flags": res["flags"]}
        print(json.dumps(obj, ensure_ascii=False))
        return 0
    if mode == "summary":
        print("| ID | Title | Priority | Type | State |\n|----|-------|----------|------|-------|")
        for r in res["entries"]:
            state = "pickable" if r["pickable"] else f"blocked by {_held_by(r)}"
            print(f"| {r['id']} | {r['title'].replace('|', '/')} | {r['priority']} | {r['type']} | {state} |")
    elif mode == "pickable":
        print(f"Pickable ({len(res['pickable'])}), in pick order:")
        for r in res["pickable"]:
            print(_row(r))
        if not res["pickable"]:
            print("  (none)")
        if res["blocked"]:
            print(f"Blocked ({len(res['blocked'])}):")
            for r in res["blocked"]:
                print(f"{_row(r)} — by {_held_by(r)}")
    elif mode == "list":
        kept = select(res["entries"], where, want)
        print(f"Entries ({len(kept)}), in pick order:")
        for r in kept:
            print(_row(r) + ("" if r["pickable"] else f" — blocked by {_held_by(r)}"))
        if not kept:
            print("  (none)")
    elif mode == "counts":
        rows = counts(select(res["entries"], where, want), by)
        for row in rows:
            print(f"  {row['count']:>4}  " + "  ".join(f"{k}={row[k]}" for k in by))
        if not rows:
            print("     0")
    else:
        for f in field_summary(res):
            vocab = f" — declared: {' | '.join(f['declared'])}" if f["declared"] else ""
            vals = ", ".join(f"{v} {n}" for v, n in f["values"].items())
            print(f"  {f['field']:<12} {f['defined_by']:<10} {f['entries']:>3} entries  {vals}{vocab}")
    for f in res["flags"]:
        print(f)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] and argv[0] in WRITES:
        return run_write(argv[0], argv[1:])
    return run_report(argv)


if __name__ == "__main__":
    # The output is UTF-8 whatever the locale (TD-261). A byte of a path that is not UTF-8 (a surrogate)
    # goes out on stdout as the byte it was, and on stderr as its backslash escape; a closed stream is None.
    for _stream, _errors in ((sys.stdout, "surrogateescape"), (sys.stderr, "backslashreplace")):
        if _stream is not None:
            _stream.reconfigure(encoding="utf-8", errors=_errors)
    sys.exit(main())
