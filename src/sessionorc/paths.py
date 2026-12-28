"""Where the host agent keeps its state. One root, overridable for tests and throwaway installs."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

DEFAULT_HOME = Path("~/.shiftlead")
# A repo's own file (design §4.9).
REPO_FILE = ".shiftlead.yml"


def repo_file(root: Path | str) -> Path:
    """`<root>/.shiftlead.yml`."""
    return Path(root).expanduser() / REPO_FILE


# How long a path's real one is kept (design §4.4 *Where a path really is, is kept for a minute*).
REAL_KEPT = 60.0
# Each absolute path as written: its real one, and the monotonic time the disk was asked.
_real: dict[str, tuple[str, float]] = {}
_clock = time.monotonic


def real(path: str | os.PathLike[str]) -> str:
    """`os.path.realpath(path)`, kept by the path as written for `REAL_KEPT` from when the disk was asked, so a link
    pointed elsewhere reads as it was for up to that long: never for a guard of a folder or a write of a login's
    files. A relative path, which hangs on the working directory, and one whose resolving raised are never kept, and
    what is past its time is dropped as a new path is kept. Safe on any thread: two that ask at once both ask the
    disk."""
    key = os.fspath(path)
    now = _clock()
    got = _real.get(key)
    if got is not None and now - got[1] < REAL_KEPT:
        return got[0]
    found = os.path.realpath(key)
    if os.path.isabs(key):
        for k, (_, at) in list(_real.items()):  # a copy: another thread may be writing
            if now - at >= REAL_KEPT:
                _real.pop(k, None)
        _real[key] = (found, now)
    return found


def forget_real() -> None:
    """Drop every kept path."""
    _real.clear()


def home() -> Path:
    return Path(os.environ.get("SHIFTLEAD_HOME", str(DEFAULT_HOME))).expanduser()


def merges_dir() -> Path:
    """The host agent's own trees for the director's merges (design §4.9b *Acting by delegation*, TD-1936): the
    home's data directory's `merges/`, `~/.local/share/shiftlead/merges` (`$XDG_DATA_HOME` where set); under a
    `SHIFTLEAD_HOME` of its own (a scratch home, the suite) its `merges/`, so a scratch home never shares the live
    one's trees."""
    if os.environ.get("SHIFTLEAD_HOME"):
        return home() / "merges"
    data = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return Path(data).expanduser() / "shiftlead" / "merges"


def sessions_dir() -> Path:
    return home() / "sessions"


def events_dir() -> Path:
    return home() / "events"


def runs_dir() -> Path:
    return home() / "runs"


def rounds_log(key: str) -> Path:
    """A session's round log (design §4.8 *A session's round log*, §4.6, TD-191): beside the run
    logs, keyed by the record's name in its repo — its base id — so a start under the name
    continues it."""
    return runs_dir() / f"{key}.rounds.log"


def sorter_dir() -> Path:
    """The sorter's own directory, empty and outside every repo (design §4.9f *It can do nothing but propose*)."""
    return home() / "sorter"


def attachments_dir() -> Path:
    return home() / "attachments"


# A Focus attachment travels to the host agent in pieces (design §4.4 *Attachment drop*, TD-478), each
# base64 on the RPC's one line, and a line is 8 MiB (`client.LINE_LIMIT`).
ATTACH_PIECE_BYTES = 2 * 1024 * 1024
# A `.part` nothing has written to for this long goes on the hourly sweep (§4.6 *Run-log retention*).
ATTACH_PART_IDLE_S = 3600
# An Add entry draft nothing claimed goes once nothing in it was written for this long (§4.4 *The Add entry form's
# draft*): the form keeps its words in the browser, and a person comes back to them the same day.
DRAFT_IDLE_S = 86400
# An upload's `.part`, `<safe name>.<upload>.part`, the upload id `secrets.token_hex(8)`.
UPLOAD_PART = re.compile(r".+\.[0-9a-f]{16}\.part")
# The Add entry form's draft folder, `attachments/<draft>/` (§4.4 *The Add entry form's draft*, TD-630):
# its token `draft-<8 hex>`, and the claim a way out writes in it, `{by, at}`.
DRAFT = re.compile(r"draft-[0-9a-f]{8}")
DRAFT_CLAIM = "claimed.json"


def attachment_name(name: str) -> str:
    """A file name as the composer inserts it into a prompt: its last component, every character
    but letters, digits, `.`, `-` and `_` made `_` (so the path needs no quoting), no leading dot,
    at most 100 characters, `attachment` where nothing is left."""
    base = re.sub(r"[^A-Za-z0-9._-]", "_", Path(str(name).replace("\\", "/")).name).lstrip(".")
    if len(base) > 100:
        stem, dot, ext = base.rpartition(".")
        base = (stem[: 100 - len(ext) - 1] + dot + ext) if dot and len(ext) <= 10 else base[:100]
    return base or "attachment"


def launch_dir() -> Path:
    """Launch scripts for commands too long for tmux's own command line (`Tmux.new_session`)."""
    return home() / "launch"


def context_file(conversation: str) -> Path:
    """A conversation's start context, by file rather than in the argv (design §4.1 *No prose in the
    argv*, TD-339): written by the adapter at each launch, removed with the last record holding it,
    or by the disk sweep past `runs_keep_days` once no record names it (§4.6 *home files*, TD-2115).
    The id is the tool's, or a resume's as given: one that is not a plain file name is refused."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", conversation):
        raise ValueError(f"conversation id {conversation!r} cannot name a file")
    return launch_dir() / f"{conversation}.context.md"


def remote_dir(host: str) -> Path:
    """Where the home keeps another host's records (design §4.4a "A node's records at the home"):
    apart from its own `sessions/`, one directory per node, so two hosts may hold one id."""
    return home() / "remote" / host


def person_inbox_file() -> Path:
    """The org's person inbox (design §4.10 "A session reaches a person"): one per org, held by the
    home host agent and belonging to no session record, so it is its own file beside `sessions/`."""
    return home() / "person_inbox.json"


def person_archive_dir() -> Path:
    """The person inbox's archive (design §4.10 *The person inbox sheds its own*, TD-2593): one `<YYYY-MM>.jsonl` a
    month, beside the person inbox's file, holding the FYIs that left it by age, the cap or a fold."""
    return home() / "person_archive"


def identity_alarms_file() -> Path:
    """The host agent's **own** identity alarms (design §4.8a, TD-077 step 2): the ones about no
    record, which no record's file can hold. Mode `0600`, beside `person_inbox.json`."""
    return home() / "identity_alarms.json"


def pane_cgroups_file() -> Path:
    """Each pane cgroup directory's verdict, `{"<dir>": {"ends": bool}}` (design §4.1 *What a session started ends
    with its pane*, TD-2932): whether what the pane left is ended once it is gone."""
    return home() / "pane-cgroups.json"


def hook_errors_file() -> Path:
    """What `shiftlead-hook` could not import (design §4.1 *The hook keeps its traceback*, TD-720 slice 3):
    appended by `shiftlead.hook_entry`, which finds the same file without this module, its last 256 KB kept."""
    return home() / "hook-errors.log"


def attention_file() -> Path:
    """The home's **attention trail** and the state rows' snoozes (design §4.10 *The Inbox is a
    queue*, TD-079): a state row is a view of a record and leaves no entry behind, so what became
    of it — and a person's *not now* on it — have nowhere else to live. Beside
    `person_inbox.json`, one file, written whole."""
    return home() / "attention.json"


def usage_file() -> Path:
    """The last good usage reading per profile (TD-087). It survives a restart on purpose: the
    readings lived in memory, so each promote forgot them and polled at once — eight promotes in
    one day, against an endpoint that answers 429."""
    return home() / "usage.json"


def host_file() -> Path:
    """The home's own `host` record (design §6 *Balance*, TD-239): what the home's tick writes about a
    team rather than a session — `{teams: {<team>: {balance?}}}` — kept across a restart, so a mark
    and its `since` outlive a promote."""
    return home() / "host.json"


def repos_file() -> Path:
    """The home's repo facts (design §4.4 *Repo facts*, TD-176): the last reading of each registered
    checkout's PRs and ledger, kept across a restart so the page has numbers before the first read,
    and an outage keeps saying *could not look* with the last reading beside it."""
    return home() / "repos.json"


def shape_file() -> Path:
    """The teams' shape (design §4.4 *Team shape*, TD-834): each running team's members by class and its
    stages' queues, sampled once a minute and kept per day (`sessionorc.shape`)."""
    return home() / "shape.json"


def ids_file() -> Path:
    """The ledger ids the home gave (design §4.4 *A ledger entry's id is handed out by the home*, TD-696):
    `{<origin>: {last, given: [{id, by, at}]}}`, the newest 200 given kept per repo."""
    return home() / "ids.json"


def no_lane_noted_file() -> Path:
    """The note to the taker of an entry no lane takes (design §4.4 *An entry no lane takes is marked*, TD-1686):
    `{<origin>: {roots: {<checkout>: {from, marked: {<id>: {why, since}}}}, ids: [..]}}`, keyed as `ids.json` is."""
    return home() / "no_lane_noted.json"


def ledger_seen_file() -> Path:
    """The settle clock (design §4.4 *A new entry settles before it is pickable*, TD-707, built by TD-710):
    `{<origin>: {<id>: {at, sig, held?}}}`, keyed by origin as `ids.json` is (`sessionorc.settle`)."""
    return home() / "ledger_seen.json"


def doing_log_file() -> Path:
    """The home's doing log (design §4.8 *the doing log*, TD-176 slice 2): every `ao doing` call of a
    team's sessions, one JSON line each, the last fifty per team and each doer's newest five kept when it
    is compacted."""
    return home() / "doing.jsonl"


def socket_path() -> Path:
    return home() / "agent.sock"


def links_dir() -> Path:
    """The home's per-node link sockets (design §4.4a "A container node", TD-057 step 3c): one
    directory per `nodes:` entry, `links/<name>/link.sock`. A container node gets the *directory*
    bind-mounted, never the file — the home unlinks and re-binds its sockets on every start, and a
    mounted file would keep the dead inode."""
    return home() / "links"


def link_socket(name: str) -> Path:
    return links_dir() / name / "link.sock"


def waits_dir() -> Path:
    """One cursor file per waiter (`ao wait`, design §4.8 "Waking a manager", TD-049): what that
    caller had already seen when it last looked, so an event that arrives while it is busy is
    still there when it comes back."""
    return home() / "waits"


def backups_dir() -> Path:
    """The home's nightly tarballs of its store (design §4.4a "When the home is lost", TD-057 step
    4b.3): `store-<date>.tar.gz`, the newest seven kept."""
    return home() / "backups"


def recent_dirs_file() -> Path:
    return home() / "recent_dirs"


def last_login_file() -> Path:
    """The login last used on this host for each tool (design §4.9e *The launch on a login*, TD-2068): written on a
    create the person makes, read as `ao new`'s and the + New form's default."""
    return home() / "last_login"


def ensure_layout() -> None:
    for d in (sessions_dir(), events_dir(), runs_dir(), attachments_dir(), waits_dir()):
        d.mkdir(parents=True, exist_ok=True)
