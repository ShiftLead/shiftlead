"""The director's groom pass and its proposal (design §4.9b *Grown and groomed, and every change the person's press*,
*Remember this*, *The interview*; §6 rule 3 `groom`; TD-657, built by TD-663).

A proposal is this install's state, not the person's text: `~/.shiftlead/preferences.proposed.md`, one at a time, a
newer replacing it, beside `~/.shiftlead/preferences.groom.json` — `{proposal: {why, at, by, director, base}, concluded,
concluded_how, last_why, groomed, read_before, groom_now, filled, interview}`: the proposal's `--why`, when and by whom
it came, and whether the director seat made it; when and how the last proposal concluded (the person's Accept or
Discard), and the `--why` of the last of the director's own proposals concluded, whose gaps the interview asks about
(an interview's proposal names none); when the last of the director's own passes concluded
(`groomed`, which the interval and the seed are read from — an interview's proposal concludes no groom pass) and when
that pass proposed (`read_before`: the remembered answers it could have read are the ones the director read before
it); the last **Groom now** press; and the last groom fill (`filled`, from which a fill that proposed nothing comes
again). The director's `groom` cause is read from them (`groom_cause`), and **Accept** moves the proposal over the
person's agent-cadence layer's `shiftlead/preferences.md` and commits it there, never pushing (`commit_to_layer`,
*The home commits, the person pushes*) — only while that file is still the one the proposal was written from: each
proposal carries `base`, the digest of the person's file as its writer read it (`digest`; the director's groom fill's
`filled.base`, the interview's `interview.base`, else the file at the propose)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import paths
from sessionorc.instants import instant
from sessionorc.store import _atomic_write
from sessionorc.workorders import _git as _bounded_git  # SIGTERM first, so a git past its bound drops its lock

PROPOSED = "preferences.proposed.md"
STATE = "preferences.groom.json"
LAYER_REL = "shiftlead/preferences.md"  # the person's file in their agent-cadence layer clone (§4.8, TD-1009)
WHY_CAP = 400  # a proposal's `--why`: one line, the counts and the gaps
TEXT_CAP = 256 * 1024  # a person's preferences file is prose; a proposal past this is refused
GIT_TIMEOUT = 10.0  # each local git call
COMMIT_TIMEOUT = 60.0  # Accept's commit runs the person's hooks and signing, which take longer than a read
FETCH_TIMEOUT = 30.0  # the write's fetch of the layer's upstream, bounded (§4.9b)
GROOM_RETRY = timedelta(days=1)  # a groom fill that proposed nothing is filled again this long after (review of #5163)
_LOCK = threading.Lock()  # one read-modify-write of the state at a time


class Refused(Exception):
    """Accept's refusal, naming why (§4.9b): the words are the person's to read."""


class Stale(Refused):
    """Accept refused because the person's file is not the one the proposal was written from."""


ABSENT = "absent"  # the digest of a person's file that is not written yet


def _digest(data: bytes | None) -> str:
    return ABSENT if data is None else hashlib.sha256(data).hexdigest()


def digest(path: str | Path | None) -> str | None:
    """The digest of the person's file at `path` as it stands, `ABSENT` where it is not written, None where no path is
    known or it cannot be read."""
    if not path:
        return None
    try:
        return _digest(Path(path).expanduser().read_bytes())
    except FileNotFoundError:
        return ABSENT
    except OSError:
        return None


def proposed_file() -> Path:
    return paths.home() / PROPOSED


def state_file() -> Path:
    return paths.home() / STATE


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")  # to the microsecond: a press and a conclusion apart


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


def _base(doc: dict[str, Any], by: str, director: bool, now_base: str | None) -> str | None:
    """What a proposal by `by` was written from (§4.9b): the director's, the file as its groom fill read it, while
    no director pass has concluded since that fill — so an interview accepted meanwhile is not written over; the
    interview's, the file as it started, or its last accepted proposal; anyone else's, and either where that reading
    is unknown, `now_base`."""
    if director:
        fill = doc.get("filled") if isinstance(doc.get("filled"), dict) else {}
        at, groomed = instant(fill.get("at")), instant(doc.get("groomed"))
        if fill.get("base") and at is not None and (groomed is None or at > groomed):
            return str(fill["base"])
    else:
        talk = doc.get("interview")
        if isinstance(talk, dict) and talk.get("by") == by and talk.get("base"):
            return str(talk["base"])
    return now_base


def interviewed(by: str, base: str | None) -> None:
    """The interview `by` started on the person's file at digest `base` (§4.9b *The interview*)."""
    with _LOCK:
        doc = read()
        doc["interview"] = {"by": by, "base": base}
        _write(doc)


def accepted(by: str, text: str) -> None:
    """Accept wrote `text`, proposed by `by`, to the person's file: where `by` is the interview, its next proposal is
    written from that text, so it is the interview's `base` from here (§4.9b) — else a second proposal of the same
    session would be refused as though someone else had changed the file."""
    with _LOCK:
        doc = read()
        talk = doc.get("interview")
        if isinstance(talk, dict) and talk.get("by") == by:
            talk["base"] = _digest(_file_text(text).encode("utf-8"))
            _write(doc)


def _file_text(text: str) -> str:
    """A proposal's text as it is written to a file: ending in one newline where it ended in none."""
    return text if text.endswith("\n") else text + "\n"


def stale(at: str) -> None:
    """Accept found the person's file changed since the proposal at `at` was written: marked, so its Discard releases
    no remembered answer (`conclude`) — what it read was never accepted or refused."""
    with _LOCK:
        doc = read()
        was = doc.get("proposal")
        if isinstance(was, dict) and str(was.get("at") or "") == at:
            was["stale"] = True
            _write(doc)


def propose(text: str, why: str, by: str, director: bool = False, base: str | None = None) -> dict[str, Any]:
    """Keep `text` as the proposal, replacing any standing one (§4.9b: one at a time, a newer replacing it); `director`
    when the director seat made it, so its conclusion is a groom pass's. `base` is the person's file's digest now,
    kept unless an earlier reading of the writer's stands (`_base`)."""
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
        _atomic_write(proposed_file(), _file_text(text))
        doc = read()
        doc["proposal"] = {
            "why": line,
            "at": _now(),
            "by": by,
            "director": bool(director),
            "base": _base(doc, by, director, base),
        }
        _write(doc)
    return doc["proposal"]


class Moved(Exception):
    """The proposal a press named is no longer the one standing: a newer replaced it, or it is gone."""


def conclude(how: str, at: str | None = None) -> str:
    """Conclude the proposal (§4.9b: Accept or Discard concludes it) — the one proposed at `at`, where the press named
    it, and never a newer one that replaced it meanwhile (`Moved`, which leaves the newer standing): its file goes,
    and `concluded` is now. Where the director seat made it, that ends a groom pass: `groomed` is now, which starts
    the interval again, and `read_before` is when it proposed, which releases the remembered answers the director
    read before it — the ones the pass could have read (`kept_remembered`) — and `last_why` its `--why`, the gaps it
    named. An interview's proposal ends no groom pass, releases nothing and leaves the gaps as they were. Returns the
    stamp."""
    with _LOCK:
        doc = read()
        was = doc.get("proposal")
        if at is not None and (not isinstance(was, dict) or str(was.get("at") or "") != str(at)):
            raise Moved("a newer proposal replaced the one you pressed on: read it, then Accept or Discard it")
        proposed_file().unlink(missing_ok=True)
        doc.pop("proposal", None)
        stamp = _now()
        if isinstance(was, dict) and was.get("director"):
            if was.get("why"):  # the gaps the pass named, which the interview asks about (§4.9b *The interview*)
                doc["last_why"] = was["why"]
            doc["groomed"] = stamp
            if was.get("at") and not was.get("stale"):
                doc["read_before"] = str(was["at"])
        doc["concluded"] = stamp
        doc["concluded_how"] = how
        _write(doc)
    return stamp


def concluded_only(how: str, at: str) -> str | None:
    """`conclude` for the proposal proposed at `at` alone, None (concluding nothing) where a newer one replaced it —
    Accept's end, after a commit that took a while: the newer stays for the person's press (§4.9b)."""
    try:
        return conclude(how, at)
    except Moved:
        return None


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
    """The director's `groom` cause (§6 rule 3), `{by: groom, groom: <key>, due: <since>}` keyed by when it came due
    (`due`), so a fill is once per due and a press of **Groom now** is a new cause; None while a proposal stands (a
    pass that proposed is not filled again until Accept or Discard concludes it). Read from the director's own passes
    (`groomed`), never an interview's: due at a press made after the last pass concluded; with none ever concluded,
    at once (`first`, the seed); else once `groom` has passed since the last pass concluded — never with `groom: off`
    but on a press. A fill that ended without proposing leaves the due standing, so `GROOM_RETRY` after it was filled
    (`filled`, which the tick writes) the cause comes again under a new key, *<due>, again after <fill>*, and the
    director is filled once more (review of #5163): a pass that proposed nothing never stops grooming for good."""
    doc = read() if doc is None else doc
    if isinstance(doc.get("proposal"), dict):
        return None
    groomed = instant(doc.get("groomed"))
    pressed = instant(doc.get("groom_now"))
    due: str | None = None
    if pressed is not None and (groomed is None or pressed > groomed):
        due = str(doc["groom_now"])
    else:
        span = every(groom)
        if span is None:
            return None
        if groomed is None:
            due = "first"
        elif now - groomed >= span:
            due = str(doc["groomed"])
    if due is None:
        return None
    key = due
    fill = doc.get("filled")
    if isinstance(fill, dict) and fill.get("due") == due and (at := instant(fill.get("at"))) is not None:
        key = str(fill.get("key") or due)
        if now - at >= GROOM_RETRY:
            key = f"{due}, again after {fill['at']}"
    return {"by": "groom", "groom": key, "due": due}


def filled(cause: dict[str, Any], base: str | None = None) -> None:
    """The tick filled the director for `cause` (a `groom_cause`): kept as `filled: {due, key, at, base}` (`base` the
    digest of the person's file the fill reads), from which the
    cause comes again `GROOM_RETRY` later where the fill proposed nothing (`groom_cause`), and the Director card says
    a fill proposed nothing yet."""
    with _LOCK:
        doc = read()
        due, key = str(cause.get("due") or cause.get("groom") or ""), str(cause.get("groom") or "")
        doc["filled"] = {"due": due, "key": key, "at": _now(), "base": base}
        _write(doc)


def read_before(doc: dict[str, Any] | None = None) -> datetime | None:
    """When the director's last concluded pass proposed, None before the first: a remembered copy the director read
    before it is one that pass could have read."""
    return instant((read() if doc is None else doc).get("read_before"))


def kept_remembered(read_at: str | None, before: datetime | None) -> bool:
    """A remembered copy is kept in the director's inbox until a groom pass that could have read it concludes (§4.9b
    *Remember this*): kept unless the director read it before the proposal of its last concluded pass — one unread, or
    read after that proposal (an answer that came while the pass was writing, read by a later fill), waits for the next
    pass. `read_at` is the director's own copy's, which only its own `ao inbox` sets. Compared to the second, as mail
    is stamped, so one read in the proposal's own second is kept for the next pass."""
    when = instant(read_at) if read_at else None
    return before is None or when is None or when >= before.replace(microsecond=0)


# -- the layer clone: the home commits, the person pushes (§4.9b, TD-1009 Q2b) -------------------------------------


def _git(root: Path, *args: str, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """One git call, bounded (`workorders._git`: past the bound its process group, git with its hooks, is sent SIGTERM
    before any SIGKILL, so git removes its own `index.lock`), its output as text."""
    cp = _bounded_git(root, list(args), GIT_TIMEOUT if timeout is None else timeout)
    out, err = (b.decode("utf-8", errors="replace") for b in (cp.stdout, cp.stderr))
    return subprocess.CompletedProcess(cp.args, cp.returncode, out, err)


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


def commit_to_layer(target: Path, text: str, why: str, base: str | None) -> str:  # noqa: C901 — TD-3719
    """Write `text` over the person's file `target` (`<clone>/shiftlead/preferences.md`) and commit it there as
    *preferences: <why>*, never pushing; the commit's sha. Refused, naming why, with no upstream, a detached HEAD,
    a merge, rebase or cherry-pick in progress, a fetch that fails, a clone behind its upstream, or the file holding
    edits not committed — so it never writes over an edit made on another machine — and, `Stale`, where the file is
    no longer the one of digest `base` the proposal was written from, so it never writes over an edit committed since
    (§4.9b)."""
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
    try:
        before: bytes | None = target.read_bytes()
    except FileNotFoundError:
        before = None
    except OSError as e:
        raise Refused(f"could not read {_tilde(target)}: {e}") from None
    new = _file_text(text)
    if before != new.encode("utf-8") and base != _digest(before):
        why_stale = (
            "has changed since this proposal was written"
            if base is not None
            else "was not read when this proposal was written"
        )
        raise Stale(
            f"preferences.md in {name} {why_stale}, and accepting would write over it: Discard this proposal, then "
            "press Groom now (or Interview) for one written from the file as it stands"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    message = f"preferences: {why}" if why else "preferences: groomed"
    head = _ok(root, "rev-parse", "HEAD")
    try:
        try:
            target.write_text(new, encoding="utf-8")
        except OSError as e:
            raise Refused(f"could not write {_tilde(target)}: {e}") from None
        _step(root, name, "add", "--", rel)
        try:
            same = _git(root, "diff", "--cached", "--quiet", "--", rel).returncode == 0
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Refused(f"could not commit in {name}: {e}") from None
        if not same:  # else the proposal was the file as it stood: nothing to commit, HEAD is the answer
            _step(root, name, "commit", "-q", "-m", message, "--only", "--", rel, timeout=COMMIT_TIMEOUT)
    except BaseException as e:
        if sha := _landed(root, rel, head):
            return sha  # the commit was made and something after it failed or ran long (a post-commit hook)
        # a failed Accept leaves the person's file and index as they were, and says so where it could not
        if (left := _put_back(root, rel, target, before)) and isinstance(e, Refused):
            raise Refused(
                f"{e}. Your file could not be put back as it was ({left}): run git status in {name}"
            ) from None
        raise
    return _ok(root, "rev-parse", "HEAD") or ""


def _step(root: Path, name: str, *args: str, timeout: float | None = None) -> None:
    """One git write of Accept's, refused naming git's last line where it fails, or the bound it ran past."""
    try:
        cp = _git(root, *args, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise Refused(
            f"could not commit in {name}: git {args[0]} ran past {e.timeout:g}s (a hook or a signing that waits)"
        ) from None
    except OSError as e:
        raise Refused(f"could not commit in {name}: {e}") from None
    if cp.returncode != 0:
        words = (cp.stderr.strip() or cp.stdout.strip()).splitlines()
        raise Refused(f"could not commit in {name}: {(words or ['git ' + args[0] + ' failed'])[-1]}")


def _landed(root: Path, rel: str, head: str | None) -> str | None:
    """The new head where Accept's commit was made after all: HEAD moved from `head` and the file as written is what
    it holds. None where not, or where that cannot be read."""
    now = _ok(root, "rev-parse", "HEAD")
    if head is None or now is None or now == head or _ok(root, "diff", "--quiet", "HEAD", "--", rel) is None:
        return None
    return now


def _put_back(root: Path, rel: str, target: Path, before: bytes | None) -> str | None:
    """Undo Accept's write after a failure (a hook, a missing identity, a signing that failed or ran long): the index
    entry back to HEAD's — the file was clean before the write, so HEAD's is what it held — and the file to its bytes,
    or gone where Accept created it. None where both were done, else what was not."""
    left: list[str] = []
    try:
        cp = _git(root, "reset", "-q", "--", rel)
        if cp.returncode != 0:
            left.append((cp.stderr.strip().splitlines() or ["git reset failed"])[0])  # git names the lock first
    except (OSError, subprocess.TimeoutExpired) as e:
        left.append(f"git reset: {e}")
    try:
        if before is None:
            target.unlink(missing_ok=True)
        else:
            target.write_bytes(before)
    except OSError as e:
        left.append(str(e))
    return "; ".join(left) or None
