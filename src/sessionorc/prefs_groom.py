"""The director's groom pass and its proposal (design §4.9b *Grown and groomed, and every change the person's press*,
*Remember this*, *The interview*; §6 rule 3 `groom`; TD-657, built by TD-663).

A proposal is this install's state, not the person's text: `~/.shiftlead/preferences.proposed.md`, one at a time, a
newer replacing it, beside `~/.shiftlead/preferences.groom.json` — `{proposal: {why, at, by}, concluded, concluded_how,
last_why, groom_now}`: the proposal's `--why`, when and by whom it came; when and how the last groom pass concluded
(the person's Accept or Discard) and the `--why` it concluded, whose gaps the interview asks about; and the last
**Groom now** press. The director's `groom` cause is read from both (`groom_cause`), and **Accept** moves
the proposal over the person's agent-cadence layer's `shiftlead/preferences.md` and commits it there, never pushing
(`commit_to_layer`, *The home commits, the person pushes*)."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import paths
from sessionorc.store import _atomic_write

PROPOSED = "preferences.proposed.md"
STATE = "preferences.groom.json"
LAYER_REL = "shiftlead/preferences.md"  # the person's file in their agent-cadence layer clone (§4.8, TD-1009)
WHY_CAP = 400  # a proposal's `--why`: one line, the counts and the gaps
TEXT_CAP = 256 * 1024  # a person's preferences file is prose; a proposal past this is refused
GIT_TIMEOUT = 10.0  # each local git call
FETCH_TIMEOUT = 30.0  # the write's fetch of the layer's upstream, bounded (§4.9b)
_LOCK = threading.Lock()  # one read-modify-write of the state at a time


class Refused(Exception):
    """Accept's refusal, naming why (§4.9b): the words are the person's to read."""


def proposed_file() -> Path:
    return paths.home() / PROPOSED


def state_file() -> Path:
    return paths.home() / STATE


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")  # to the microsecond: a press and a conclusion apart


def _parse(at: Any) -> datetime | None:
    try:
        got = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return got if got.tzinfo else got.replace(tzinfo=UTC)


def read() -> dict[str, Any]:
    """The groom state as the file holds it, `{}` where there is none or it cannot be read; `proposal` is dropped
    where its file is gone (a proposal stands only while `preferences.proposed.md` does)."""
    try:
        doc = json.loads(state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    if not proposed_file().is_file():
        doc.pop("proposal", None)
    elif not isinstance(doc.get("proposal"), dict):
        doc["proposal"] = {"why": "", "at": None, "by": None}  # a proposal file with no state still stands
    return doc


def _write(doc: dict[str, Any]) -> None:
    paths.home().mkdir(parents=True, exist_ok=True)
    _atomic_write(state_file(), json.dumps(doc, indent=1, sort_keys=True) + "\n")


def standing() -> dict[str, Any] | None:
    """The proposal that stands, `{why, at, by, path, text}`, or None."""
    doc = read()
    got = doc.get("proposal")
    if not isinstance(got, dict):
        return None
    try:
        text = proposed_file().read_text(encoding="utf-8")
    except OSError:
        return None
    return {**got, "path": str(proposed_file()), "text": text}


def propose(text: str, why: str, by: str) -> dict[str, Any]:
    """Keep `text` as the proposal, replacing any standing one (§4.9b: one at a time, a newer replacing it)."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("a proposal is the whole preferences file, and this one is empty")
    if len(text.encode()) > TEXT_CAP:
        raise ValueError(f"a proposal is at most {TEXT_CAP // 1024} KiB")
    raw = str(why or "")
    line = " ".join(raw.split())
    if not line or len(raw.strip().splitlines()) > 1 or len(line) > WHY_CAP:
        raise ValueError(
            f'a proposal says why in one line of at most {WHY_CAP} characters: --why "<n added, m merged, '
            'k dropped; the gaps>"'
        )
    with _LOCK:
        paths.home().mkdir(parents=True, exist_ok=True)
        _atomic_write(proposed_file(), text if text.endswith("\n") else text + "\n")
        doc = read()
        doc["proposal"] = {"why": line, "at": _now(), "by": by}
        _write(doc)
    return doc["proposal"]


def conclude(how: str) -> str:
    """End the groom pass (§4.9b: Accept or Discard concludes it): the proposal goes, and `concluded` is now, which
    releases the remembered answers it read (`kept_remembered`) and starts the interval again. Returns the stamp."""
    with _LOCK:
        doc = read()
        proposed_file().unlink(missing_ok=True)
        was = doc.pop("proposal", None)
        if isinstance(was, dict) and was.get("why"):
            doc["last_why"] = was["why"]  # the gaps it named, which the interview asks about (§4.9b *The interview*)
        doc["concluded"] = _now()
        doc["concluded_how"] = how
        _write(doc)
    return doc["concluded"]


def groom_now() -> str:
    """**Groom now** (`ao prefs groom`): the director is due for `groom` at once, unless a proposal stands."""
    with _LOCK:
        doc = read()
        doc["groom_now"] = _now()
        _write(doc)
    return doc["groom_now"]


def every(text: str) -> timedelta | None:
    """`director.groom` as a span; None for `off` or anything unreadable."""
    import re

    m = re.fullmatch(r"([1-9]\d*)([mhd])", str(text or "").strip())
    if not m:
        return None
    return timedelta(**{{"m": "minutes", "h": "hours", "d": "days"}[m.group(2)]: int(m.group(1))})


def groom_cause(groom: str, now: datetime, doc: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The director's `groom` cause (§6 rule 3), `{by: groom, groom: <since>}` keyed by when it came due, so a fill is
    once per due and a press of **Groom now** is a new cause; None while a proposal stands (a pass that proposed is not
    filled again until Accept or Discard concludes it). Due: at a press made after the last conclusion; with none ever
    concluded, at once (`first`, the seed); else once `groom` has passed since the last conclusion — never with
    `groom: off` but on a press."""
    doc = read() if doc is None else doc
    if isinstance(doc.get("proposal"), dict):
        return None
    concluded = _parse(doc.get("concluded"))
    pressed = _parse(doc.get("groom_now"))
    if pressed is not None and (concluded is None or pressed > concluded):
        return {"by": "groom", "groom": str(doc["groom_now"])}
    span = every(groom)
    if span is None:
        return None
    if concluded is None:
        return {"by": "groom", "groom": "first"}
    if now - concluded >= span:
        return {"by": "groom", "groom": str(doc["concluded"])}
    return None


def concluded_at(doc: dict[str, Any] | None = None) -> datetime | None:
    """When the last groom pass concluded, None before the first."""
    return _parse((read() if doc is None else doc).get("concluded"))


def kept_remembered(at: str, concluded: datetime | None) -> bool:
    """A remembered copy at `at` is kept in the director's inbox until a pass concludes after it (§4.9b
    *Remember this*): one that came after the last conclusion, or with none yet."""
    when = _parse(at)
    return concluded is None or when is None or when > concluded


# -- the layer clone: the home commits, the person pushes (§4.9b, TD-1009 Q2b) -------------------------------------


def _git(root: Path, *args: str, timeout: float = GIT_TIMEOUT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout, check=False)


def _ok(root: Path, *args: str) -> str | None:
    try:
        cp = _git(root, *args)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return cp.stdout.strip() if cp.returncode == 0 else None


def _tilde(p: Path) -> str:
    try:
        return "~/" + str(p.relative_to(Path.home()))
    except ValueError:
        return str(p)


def commit_to_layer(target: Path, text: str, why: str) -> str:
    """Write `text` over the person's file `target` (`<clone>/shiftlead/preferences.md`) and commit it there as
    *preferences: <why>*, never pushing; the commit's sha. Refused, naming why, with no upstream, a detached HEAD,
    a merge, rebase or cherry-pick in progress, a fetch that fails, a clone behind its upstream, or the file holding
    edits not committed — so it never writes over an edit made on another machine (§4.9b)."""
    clone = target.parent.parent
    name = _tilde(clone)
    top = _ok(clone, "rev-parse", "--show-toplevel")
    if top is None:
        raise Refused(f"{name} is not a git clone: your agent-cadence layer is one")
    root = Path(top)
    if _ok(root, "symbolic-ref", "-q", "HEAD") is None:
        raise Refused(f"{name} has a detached HEAD: check out its branch first")
    for marker, what in (
        ("MERGE_HEAD", "a merge"),
        ("rebase-merge", "a rebase"),
        ("rebase-apply", "a rebase"),
        ("CHERRY_PICK_HEAD", "a cherry-pick"),
    ):
        at = _ok(root, "rev-parse", "--git-path", marker)
        if at is not None and (root / at).exists():
            raise Refused(f"{name} has {what} in progress: finish or abort it first")
    upstream = _ok(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if upstream is None:
        raise Refused(f"{name} has no upstream: set one (git branch -u) so the home can tell it is current")
    remote = upstream.split("/", 1)[0]
    try:
        cp = _git(root, "fetch", "-q", remote, timeout=FETCH_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise Refused(f"could not fetch {name}: the fetch took longer than {int(FETCH_TIMEOUT)}s") from None
    except OSError as e:
        raise Refused(f"could not fetch {name}: {e}") from None
    if cp.returncode != 0:
        why_not = (cp.stderr.strip().splitlines() or ["git fetch failed"])[-1]
        raise Refused(f"could not fetch {name}: {why_not}")
    behind = _ok(root, "rev-list", "--count", "HEAD..@{u}")
    if behind is None:
        raise Refused(f"could not read whether {name} is behind {upstream}")
    if behind != "0":
        raise Refused(f"{name} is behind {upstream.split('/', 1)[0]}: pull first")
    rel = os.path.relpath(clone.resolve() / target.parent.name / target.name, root.resolve())
    dirty = _ok(root, "status", "--porcelain", "--", rel)
    if dirty is None:
        raise Refused(f"could not read {name}'s status")
    if dirty:
        raise Refused(f"preferences.md has edits not committed in {name}: commit or discard them first")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    message = f"preferences: {why}" if why else "preferences: groomed"
    for args in (("add", "--", rel), ("commit", "-q", "-m", message, "--only", "--", rel)):
        try:
            cp = _git(root, *args)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Refused(f"could not commit in {name}: {e}") from None
        if cp.returncode != 0:
            words = (cp.stderr.strip() or cp.stdout.strip()).splitlines()
            if args[0] == "commit" and "nothing to commit" in cp.stdout + cp.stderr:
                return _ok(root, "rev-parse", "HEAD") or ""  # the proposal was the file as it stood
            raise Refused(f"could not commit in {name}: {(words or ['git ' + args[0] + ' failed'])[-1]}")
    return _ok(root, "rev-parse", "HEAD") or ""
