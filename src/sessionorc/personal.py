"""The Personal repo (design §4.9f *The Personal repo*, TD-3640): the one private repo that keeps what is no
project's. This module holds the setting's refusals, **Make one for me**, and the one writer that files, closes,
re-prioritises and ranks its entries. Every write is planned by ledgerboard in the home's own tree (the board's,
`board._tree`), committed straight to the default branch and pushed: never a pull request, and never the person's
checkout. All of it blocks (git, the forge): a thread's work."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote as url_quote

from sessionorc import board, cadence, gatesweep, intake, ledgerboard, paths
from sessionorc import ledger as ledger_mod
from sessionorc.ledgerboard import ledger as lb_ledger

SECTION = "§4.9f *The Personal repo*"
TRIES = 5  # a push refused because origin moved is planned again this many times in all
RETRY_MINUTES = (1, 5, 15, 60)  # a part not filed is tried again after these, the last for ever after
FILE_MAX = 10 * 1024 * 1024  # a file over this stays on the home
PREFIX = "ME"  # the letters of a repo made for the person, where the installed ledgerboard takes a name
FOLDER = "~/personal"
WHERES = ("github", "local")
ZWSP = "\u200b"
MAKE_TIMEOUT = 60.0


class Refused(Exception):
    """A write that did not land, or a setting refused, in words the person reads."""


class EntryRefused(Refused):
    """ledgerboard refused the entry itself: the same words would be refused again, so the clock does not try it."""


def bare_origin() -> Path:
    return paths.home() / "personal.git"


# -- the words ------------------------------------------------------------------------------------


def unread(text: str) -> str:
    """`text` with a zero-width space after the `<` of each `<!--`, so no comment of it is read as the ledger's."""
    return text.replace("<!--", f"<{ZWSP}!--")


def quoted(words: str) -> str:
    """The part's words as the entry's Why: every line behind `> `, so nothing typed or pasted is read as the
    ledger's own (§4.9f *What it writes*)."""
    lines = unread(words.replace("\x00", "")).splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(["*In your own words:*", "", *(f"> {x}" if x.strip() else ">" for x in lines)])


def _link_text(name: str) -> str:
    return name.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


# -- the home's tree --------------------------------------------------------------------------------


def _git(at: Path, *args: str, timeout: float = board.GIT_TIMEOUT) -> subprocess.CompletedProcess[str]:
    try:
        return board._git(at, *args, timeout=timeout, c_locale=True)
    except board.Refused as e:
        raise Refused(str(e)) from None


def _why(cp: subprocess.CompletedProcess[str], what: str) -> str:
    return board._why(cp, what)


@dataclass
class _At:
    """One try's place: the home's tree at origin's head and the ledger read there."""

    tree: Path
    want: str
    led: lb_ledger.Ledger
    rel: str  # the ledger's directory, relative to the tree


def _tree(root: Path) -> tuple[Path, str]:
    """The home's tree at origin's head, holding nothing of an earlier try: a file that the repo or the person ignores
    outlives `board`'s clean, and an ignored entry left there would be read as one already at origin."""
    try:
        t, want = board._tree(root, board._Clock())  # a fetch that fails plans nothing
    except board.Refused as e:
        raise Refused(str(e)) from None
    cp = _git(t, "clean", "-fdxq")
    if cp.returncode != 0:
        raise Refused(f"the home's tree could not be cleaned: {_why(cp, 'git clean')}")
    return t, want


def _ledger(t: Path, rel: str) -> lb_ledger.Ledger:
    """The ledger at `rel` in the home's tree; `Refused` where it cannot be read or is not one entry a file."""
    try:
        led = lb_ledger.Ledger.open(str(t / rel))
    except (ledgerboard.Refused, OSError, UnicodeError) as e:
        why = str(e).replace(f"{t}{os.sep}", "")
        raise Refused(f"Personal's ledger ({rel}) cannot be read: {why}") from None
    if not led.v2:
        raise Refused(f"Personal's ledger ({rel}) is one file: it takes a directory of one entry a file")
    return led


def _open(root: Path) -> _At:
    t, want = _tree(root)
    rel = ledger_mod.ledger_path(t)
    return _At(t, want, _ledger(t, rel), rel)


def _land(root: Path, at: _At, subject: str, add: Sequence[str]) -> bool:
    """The changed paths `add` committed, whatever the ignore rules say of them, and pushed as a fast-forward of
    origin's head, never forced. False
    where origin moved, so the caller plans again; `Refused` for any other failure, the tree reset either way."""
    t, want = at.tree, at.want
    base = _git(t, "rev-parse", "HEAD").stdout.strip()
    try:
        cp = _git(t, "add", "-A", "-f", "--", *add)  # an ignored file is skipped in silence without -f
        if cp.returncode == 0:
            cp = _git(t, *board._identity(root), *_who(root), "commit", "--quiet", "-m", subject, "--", *add)
        if cp.returncode != 0:
            raise Refused(f"the commit failed: {_why(cp, 'git commit')}")
        cp = _git(t, "push", "-q", "origin", f"HEAD:refs/heads/{want}")
        if cp.returncode != 0:
            reason = board._push_refusal(cp)
            moved = board._fetch(root, t, want, board.GIT_TIMEOUT)
            if moved.returncode == 0 and _git(t, "rev-parse", f"origin/{want}").stdout.strip() != base:
                return False
            if reason is None:
                raise Refused(f"origin could not be reached ({_why(cp, 'git push')})")
            raise Refused(f"origin refused the push ({reason})")
        board._fetch(root, t, want, board.GIT_TIMEOUT)
        return True
    except board.Refused as e:
        raise Refused(str(e)) from None
    finally:
        board._reset(t, want)


def _write(root: Path, plan: Callable[[_At], tuple[str, list[str]] | None]) -> None:
    """The one road of every change: `plan` writes the tree at origin's head and names its commit and paths, or says
    None where what it would make is there already. Planned again, on the new head, each time origin moved."""
    with board.tree_lock(root):
        for _ in range(TRIES):
            at = _open(root)
            try:
                got = plan(at)
            except ledgerboard.Refused as e:
                board._reset(at.tree, at.want)
                raise EntryRefused(str(e)) from None
            except OSError as e:
                board._reset(at.tree, at.want)
                raise Refused(f"the entry could not be written: {e}") from None
            except BaseException:
                board._reset(at.tree, at.want)
                raise
            if got is None:
                return
            if _land(root, at, got[0], got[1]):
                return
        raise Refused(f"origin moved under {TRIES} tries in a row")


# -- the writer -------------------------------------------------------------------------------------


def _ids(led: lb_ledger.Ledger) -> Mapping[str, str]:
    """Every entry at this head, open and archived: id → its text."""
    out: dict[str, str] = {}
    for p, text in led.files.items():
        if ledgerboard.ENTRY_FILE_RE.match(os.path.basename(p)):
            for e in ledgerboard.entries(text):
                out[e["id"]] = text
    return out


def _with_take(led: lb_ledger.Ledger, take: str) -> str:
    for tid, text in _ids(led).items():
        for e in ledgerboard.entries(text):
            if str(e["fields"].get("id take") or "").strip() == take:
                return tid
    return ""


def find(root: Path, take: str) -> str:
    """The id of the entry at origin's head carrying `take`, "" where there is none; `Refused` where origin cannot be
    reached, so that *not there* is never said of a repo not looked at."""
    with board.tree_lock(root):
        return _with_take(_open(root).led, take)


def _next_id(led: lb_ledger.Ledger) -> str:
    text, arch = led.texts()
    files = {int(m.group(1)) for p in led.files if (m := ledgerboard.ENTRY_FILE_RE.match(os.path.basename(p)))}
    nums = ledgerboard.heading_nums(text) | ledgerboard.heading_nums(arch) | files
    names = ledgerboard.prefixes(text)
    return lb_ledger.tid_of(f"{names[0]}-{max(nums, default=0) + 1}", names)  # at the ledger's width


@dataclass
class File:
    """One of the part's files: its name, where the home has it, and for one too large to commit the path the entry
    names (the home's copy)."""

    name: str
    src: Path
    kept: Path | None = None


def file_part(
    root: Path,
    *,
    take: str,
    title: str,
    priority: str,
    words: str,
    files: Sequence[File] = (),
    before_push: Callable[[], None] = lambda: None,
) -> str:
    """File one part as an entry and return its id. It looks before it files: an entry at origin's head with `take`
    is this part, so an earlier push whose answer was lost is one entry (§4.9f *It looks before it files*).
    `before_push` is called before the first push, to mark that one was sent."""
    said: list[str] = []

    def plan(at: _At) -> tuple[str, list[str]] | None:
        said.clear()
        if found := _with_take(at.led, take):
            said.append(found)
            return None
        tid = _next_id(at.led)
        body = words
        links: list[str] = []
        for f in files:
            link = f"`{f.kept}`" if f.kept is not None else f"[{_link_text(f.name)}](files/{tid}/{url_quote(f.name)})"
            mark = intake.mark(f.name)
            if mark in body:
                body = body.replace(mark, link)
            else:
                links.append(link)
        why = quoted(intake.drawn(body))
        if links:
            why += "\n\n" + "\n".join(f"- {x}" for x in links)
        plan_ = lb_ledger.plan_new(
            at.led,
            tid,
            unread(" ".join(title.split())),
            [("Priority", priority.capitalize()), ("Type", "feature")],
            [("Why", why)],
            take=take,
        )
        tid = str(plan_.info["id"])
        add = list(plan_.changes)
        for f in files:
            if f.kept is None:
                dst = at.tree / at.rel / "files" / tid / f.name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f.src, dst)
                add.append(str(dst))
        lb_ledger.write(plan_.changes)
        before_push()
        said.append(tid)
        return f"shiftlead: file {tid}", add

    _write(root, plan)
    return said[0]


def close(root: Path, tid: str, why: str, *, dropped: bool = False) -> None:
    """**Done**, or with `dropped` **Done…**: the entry archived at origin's head. Archived already is done."""

    def plan(at: _At) -> tuple[str, list[str]] | None:
        path, archived = at.led.entry_file(tid)
        if archived:
            return None
        got = lb_ledger.plan_archive(at.led, tid, why, as_is=not dropped, dropped=dropped)
        lb_ledger.write(got.changes)
        return f"shiftlead: {'drop' if dropped else 'done'} {tid}", list(got.changes)

    _write(root, plan)


def set_priority(root: Path, tid: str, priority: str) -> None:
    """The entry's **Priority** at origin's head; one that says it already has landed."""

    def plan(at: _At) -> tuple[str, list[str]] | None:
        got = lb_ledger.plan_edit(at.led, "set", tid, fields={"Priority": priority.capitalize()})
        if not got.changes:
            return None
        lb_ledger.write(got.changes)
        return f"shiftlead: priority {tid}", list(got.changes)

    _write(root, plan)


def land_rank(root: Path, rel: str, lines: Mapping[str, str | None], msg: str) -> dict[str, Any] | None:
    """The rank file's lines, as `board.land_rank` sets them, committed and pushed with no pull request."""
    wrote: list[bool] = []

    def plan(at: _At) -> tuple[str, list[str]] | None:
        wrote.clear()
        path = at.tree / rel
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        have = ledgerboard.rank(text)[0]
        if all(k is None or have.get(t) == k for t, k in lines.items()):
            return None
        new = ledgerboard.set_rank(text, lines)
        if new == text:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new, encoding="utf-8")
        wrote.append(True)
        return msg, [rel]

    _write(root, plan)
    return {"message": msg} if wrote else None


# -- the setting ------------------------------------------------------------------------------------


def _origin(root: Path) -> str:
    cp = _git(root, "remote", "get-url", "origin")
    return cp.stdout.strip() if cp.returncode == 0 else ""


def check(path: str, services: Callable[[Path], str]) -> Path:
    """**Use a repo I have**: the main checkout `path` is in, or `Refused` in the design's words. `services` names a
    team that services it, "" for none."""
    from sessionorc import gitinfo

    try:
        here = gitinfo.main_checkout(Path(path).expanduser()).resolve()
    except gitinfo.WorktreeError:
        raise Refused(f"{path} is not in a git checkout") from None
    if not (here / ".git").exists():
        raise Refused(f"{path} is not in a checkout with a work tree")
    if cadence.holds(here):
        raise Refused("it takes its changes by pull request: pick a plain one")
    if team := services(here):
        raise Refused(f"the team {team} services it: pick one no team works")
    url = _origin(here)
    if not url:
        raise Refused("it has no origin: pick one with an origin, or use Make one for me")
    if gatesweep.forge_visibility(here, url) == "public":
        raise Refused("its forge says it is public: Personal is a private repo")
    return here


def _readme(prefix: str) -> str:
    named = f"Prefix: {prefix}\n" if prefix else ""
    return (
        f"# Personal\n\nLedgerboard: 4\n{named}\n"
        "What is no project's: your own errands, one `<id>.md` each. ShiftLead files, closes and ranks them.\n"
    )


def _start_ledger(top: Path, prefix: str) -> None:
    """A new ledger's folder and its README, the header alone, where there is none: no entry is written by it, and
    ledgerboard has no writer that starts a ledger (`tests/test_ledger_writes.py` names this one)."""
    at = top / ledger_mod.LEDGER_DIR_REL
    (at / "archive").mkdir(parents=True, exist_ok=True)
    (at / "README.md").write_text(_readme(prefix), encoding="utf-8")


def ensure_ledger(root: Path, prefix: str = "") -> None:
    """A repo with no ledger is given one in its first commit of the home's, on origin. One the writer would refuse
    at every entry is `Refused` here: unreadable, one file, or named by `.shiftlead.yml` and not there."""
    with board.tree_lock(root):
        t, want = _tree(root)
        rel = ledger_mod.ledger_path(t)
        if (t / rel).exists():
            _ledger(t, rel)
            return
        named = ledger_mod.ledger_set(t)
        if named not in (None, ledger_mod.LEDGER_DIR_REL):
            raise Refused(f"its .shiftlead.yml names a ledger at {named}, which is not there")
        rel = ledger_mod.LEDGER_DIR_REL
        _start_ledger(t, prefix)
        add = [f"{rel}/README.md"]
        if not _land(root, _At(t, want, None, rel), "shiftlead: add the ledger", add):  # type: ignore[arg-type]
            raise Refused("origin moved while its ledger was added: try again")


def _run(argv: Sequence[str], cwd: Path | None = None) -> None:
    try:
        cp = subprocess.run(list(argv), cwd=cwd, capture_output=True, text=True, timeout=MAKE_TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(f"{argv[0]} could not be run: {e}") from None
    if cp.returncode != 0:
        raise Refused(_why(cp, " ".join(argv[:3])))


def gh_holds_sign_in() -> bool:
    """Whether the Settings page offers a private repo on GitHub: `gh` holds a sign-in on this machine. No network is
    asked, since the page waits on this answer (§4.5 *Page loads*); the press asks GitHub (`gh_signed_in`)."""
    return _gh_says("token", timeout=2)


def gh_signed_in() -> bool:
    """Whether GitHub takes `gh`'s sign-in, asked at the press of **Make one for me**."""
    return _gh_says("status", timeout=10)


def _gh_says(what: str, timeout: float) -> bool:
    """Whether `gh auth <what>` succeeds. What it prints is thrown away unread: `token`'s is the secret itself."""
    gh = shutil.which("gh")
    if gh is None:
        return False
    null = subprocess.DEVNULL
    try:
        cp = subprocess.run([gh, "auth", what], stdout=null, stderr=null, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return cp.returncode == 0


def make(folder: str, where: str) -> Path:
    """**Make one for me**: a folder with an `origin`, a private GitHub repo or a bare repo on this machine, and its
    ledger in the first commit. A folder that holds anything is refused."""
    if where not in WHERES:
        raise Refused(f"its copy is kept on {' or '.join(WHERES)}, not {where!r}")
    here = Path(folder or FOLDER).expanduser()
    if not here.is_absolute():
        raise Refused(f"the folder is a whole path, not {folder!r}")
    if here.exists() and (not here.is_dir() or any(here.iterdir())):
        raise Refused(f"{here} is there already: name a new folder, or use Use a repo I have")
    bare = bare_origin()
    if where == "local" and bare.exists():
        raise Refused(f"{bare} is there already from before: use Use a repo I have on its checkout")
    if where == "github" and not gh_signed_in():
        raise Refused("gh is not signed in: choose on this machine only")
    had_folder = here.exists()
    here.mkdir(parents=True, exist_ok=True)
    made_on_github = False
    try:
        git = shutil.which("git") or "git"
        _run([git, "init", "-q", "-b", "main", str(here)])
        _start_ledger(here, PREFIX if ledgerboard.MOVED_MAJOR >= 4 else "")
        _run([git, "-C", str(here), "add", "-A", "-f"])  # whatever their own ignore file says
        _run([git, "-C", str(here), *_who(here), "commit", "-q", "-m", "shiftlead: add the ledger"])
        if where == "local":
            _run([git, "init", "-q", "--bare", "-b", "main", str(bare)])
            _run([git, "-C", str(here), "remote", "add", "origin", str(bare)])
        else:
            gh = shutil.which("gh") or "gh"
            _run([gh, "repo", "create", here.name, "--private", "--source", str(here), "--remote", "origin"], cwd=here)
            made_on_github = True
        _run([git, "-C", str(here), "push", "-q", "-u", "origin", "main"])
        _run([git, "-C", str(here), "remote", "set-head", "origin", "main"])
    except (Refused, OSError) as e:
        _take_back(here, had_folder, bare if where == "local" else None)
        left = f" (the private repo {here.name} was made on GitHub and is left there)" if made_on_github else ""
        raise Refused(f"{e}{left}") from None
    return here.resolve()


def _take_back(here: Path, had_folder: bool, bare: Path | None) -> None:
    """What a failed **Make one for me** made on this machine, removed, so the same press can be made again: the
    folder was new or empty, and `bare` was not there. A repo made on GitHub is never deleted."""
    made = [*here.iterdir()] if had_folder else [here]
    for p in [*made, *([bare] if bare is not None and bare.exists() else [])]:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)


def _who(root: Path) -> list[str]:
    """`-c` options giving a commit an author where git's own settings name none."""
    out: list[str] = []
    for key, default in (("user.name", "ShiftLead"), ("user.email", "shiftlead@localhost")):
        if _git(root, "config", key).returncode != 0:
            out += ["-c", f"{key}={default}"]
    return out
