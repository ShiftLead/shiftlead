"""The intake (design §4.9f *The intake*, TD-3635): what the person typed with **+ Entry** or `ao entry add`, kept
at the home until it is an entry somewhere. A **note** is one Add, whole; a **part** is the piece that becomes one
entry. Each note is one file, `~/.shiftlead/intake/<id>.json` (`0600`, in no git tree), written whole before the call
that added it is answered, so a note is safe whatever happens after. This module is the records and their rules; the
calls, the hand-off and the sweep are `agent_intake`'s.

A file in the words is a **mark**, never a path: the path the box held is replaced by the file's name between two
private-use characters, so a name the person typed is never read as one (`to_marks`, `to_paths`)."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import paths
from sessionorc.instants import instant
from sessionorc.store import _atomic_write

log = logging.getLogger("sessionorc.intake")

NOTE_CAP = 24 * 1024  # bytes of a note's words as sent; a longer one is refused before anything is written
ADD_CAP = 4 * 1024  # bytes of what one **Answer…** or **Fix it** adds
PART_CAP = 48 * 1024  # bytes of a part with what was added, each file mark counted as long as its path
KEEP_DAYS = 14  # a note goes this long after the last of its parts is done
TITLE_MAX = 80
PERSONAL = "personal"
PRIORITIES = ("high", "medium", "low")
DONE = ("sent", "filed", "dropped", "session")  # a part in one of these waits for nothing
NOTE_ID = re.compile(r"n-[0-9a-f]{8}")
PART_ID = re.compile(r"(n-[0-9a-f]{8})\.(0|[1-9][0-9]*)")

_OPEN, _CLOSE = "\ue000", "\ue001"
MARK = re.compile(f"{_OPEN}([^{_OPEN}{_CLOSE}]*){_CLOSE}")


def intake_dir() -> Path:
    return paths.home() / "intake"


def note_file(nid: str) -> Path:
    return intake_dir() / f"{nid}.json"


def new_id() -> str:
    while True:
        nid = f"n-{secrets.token_hex(4)}"
        if not note_file(nid).exists():
            return nid


def write_note(note: dict[str, Any]) -> None:
    """One replace of the note's file, synced before it is answered."""
    folder = intake_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _atomic_write(note_file(note["id"]), json.dumps(note, indent=1) + "\n", mode=0o600, sync=True)


def read_note(nid: str) -> dict[str, Any] | None:
    """The note, or None where there is none. A file that cannot be read is logged and left where it is."""
    if not NOTE_ID.fullmatch(str(nid)):
        return None
    try:
        got = json.loads(note_file(nid).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        log.error("intake note %s cannot be read, and is left as it is: %s", nid, e)
        return None
    if isinstance(got, dict) and got.get("id") == nid and isinstance(got.get("parts"), list):
        return got
    log.error("intake note %s is not a note, and is left as it is", nid)
    return None


def read_notes() -> tuple[list[dict[str, Any]], list[str]]:
    """Every note, oldest first, and the ids of the files that could not be read."""
    notes: list[dict[str, Any]] = []
    bad: list[str] = []
    for f in intake_dir().glob("n-*.json"):
        if not NOTE_ID.fullmatch(f.stem):
            continue
        got = read_note(f.stem)
        if got is None:
            bad.append(f.stem)
        else:
            notes.append(got)
    notes.sort(key=lambda n: (str(n.get("at") or ""), n["id"]))
    return notes, sorted(bad)


def delete_note(nid: str) -> None:
    note_file(nid).unlink(missing_ok=True)


# -- marks ---------------------------------------------------------------------------------------


def unmarked(typed: str) -> str:
    """The person's words with the two mark characters taken out, so none of their own reads as a file."""
    return typed.replace(_OPEN, "").replace(_CLOSE, "")


def to_marks(words: str, folder: Path, names: Iterable[str]) -> tuple[str, list[str]]:
    """Each path into `folder` that stands in the words, replaced by its file's mark; with the files so marked. A path
    to anywhere else is words like any other."""
    marked: list[str] = []
    for name in sorted(names, key=len, reverse=True):  # `shot.png.bak` before `shot.png`
        # whatever follows it: a path left as typed would hand over the note's folder, with every part's files
        if (path := str(folder / name)) in words:
            words = words.replace(path, mark(name))
            marked.append(name)
    return words, sorted(marked)


def mark(name: str) -> str:
    return f"{_OPEN}{name}{_CLOSE}"


def to_paths(text: str, folder: Path) -> str:
    """Each mark as the path of that file in `folder`: the one step by which words leave the intake."""
    return MARK.sub(lambda m: str(folder / m.group(1)), text)


def marks(text: str) -> list[str]:
    return list(dict.fromkeys(MARK.findall(text)))


def drawn(text: str) -> str:
    """The words as a person or the sorter reads them, each mark as `[name]`."""
    return MARK.sub(lambda m: f"[{m.group(1)}]", text)


def title_of(words: str) -> str:
    """A title the home makes: the first line that is not blank, its spaces folded, cut at a word to 80 characters,
    a mark in it the file's name."""
    line = next((ln for ln in MARK.sub(lambda m: m.group(1), words).splitlines() if ln.strip()), "")
    line = " ".join(line.split())
    if len(line) <= TITLE_MAX:
        return line
    cut = line[: TITLE_MAX - 1]
    if line[TITLE_MAX - 1] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip() + "…"


def too_long(said: str, size: int, cap: int) -> str:
    return f"{said} ({-(-size // 1024)} of {cap // 1024} KB)"


def part_size(part: dict[str, Any], folder: Path, adding: str = "") -> int:
    """A part's bytes with what was added to it, each file mark counted as long as its path."""
    text = "\n".join([part["words"], *part.get("added", []), adding])
    return len(to_paths(text, folder).encode())


# -- records -------------------------------------------------------------------------------------


def new_part(
    nid: str, n: int, words: str, *, state: str, place: str = "", priority: str = "medium", **more: Any
) -> dict[str, Any]:
    """One part, every field present: `more` sets what differs from the empty one."""
    part: dict[str, Any] = {
        "id": f"{nid}.{n}",
        "words": words,
        "title": title_of(words),
        "place": place,
        "maybe": "",
        "whose": "team",
        "type": "",
        "priority": priority,
        "question": "",
        "answers": [],  # each `{label, kind: place|drop|as_is|words, place}`
        "seen": "",
        "files": marks(words),
        "added": [],
        "state": state,
        "why": "",
    }
    # a Personal part's: its take, the mark that a push was sent, the entry it became, a large file's folder
    if unknown := set(more) - set(part) - {"still_open", "take", "pushed", "entry", "big"}:
        raise ValueError(f"not a part's field: {', '.join(sorted(unknown))}")
    part.update(more)
    return part


def waits_on_person(part: dict[str, Any]) -> str:
    """The state a part that waits for the person is in, by what it still asks."""
    return "clarify" if part.get("seen") or part.get("question") else "ready"


def find_part(note: dict[str, Any], pid: str) -> dict[str, Any] | None:
    return next((p for p in note["parts"] if p["id"] == pid), None)


def settle(note: dict[str, Any]) -> None:
    """A press on the whole part of a note not yet sorted lands: the note is sorted, with that one part, and an
    answer that comes later is thrown away (`apply_answer`)."""
    note["state"], note["why"] = "sorted", ""
    note.pop("sorting", None)


def apply_answer(note: dict[str, Any], parts: list[dict[str, Any]]) -> bool:
    """The sorter's usable answer put in the whole part's place. False, and nothing changed, where the note is no
    longer to be sorted: a press on its whole part landed first."""
    if note["state"] == "sorted":
        return False
    settle(note)
    note["parts"] = parts
    return True


def expired(note: dict[str, Any], now: datetime) -> bool:
    """Whether every part is done and the last of them was done `KEEP_DAYS` ago; never while one waits."""
    parts = note.get("parts") or []
    if not parts or any(p.get("state") not in DONE for p in parts):
        return False
    ended = [instant(p.get("done_at")) for p in parts]
    if any(t is None for t in ended):
        return False
    return max(t for t in ended if t is not None) <= now - timedelta(days=KEEP_DAYS)


def done(part: dict[str, Any], state: str, now: datetime) -> None:
    if part["state"] == "rereading":
        part["left"] = part["was"]  # the state it left, kept for a bring-back
    part["was"] = part["state"]
    part["state"], part["why"], part["done_at"] = state, "", now.isoformat()
    for k in ("reader", "after", "fails"):  # the sorter's marks on a part read again go with a press (§4.9f)
        part.pop(k, None)


def copy_files(src: Path, dst: Path, names: Iterable[str]) -> None:
    """The part's own files into `dst`, a folder of nothing else. Written anew (never `copy2`): an unclaimed draft is
    swept by its files' times."""
    dst.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in names:
        tmp = dst / f".{name}.{os.getpid()}.tmp"
        tmp.write_bytes((src / name).read_bytes())
        os.replace(tmp, dst / name)
