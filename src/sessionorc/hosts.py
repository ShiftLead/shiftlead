"""`~/.shiftlead/hosts.yml` — the hosts shiftlead knows about (design §5). Every host has its own.
It is read for the `local:` entry, this host itself, and for three top-level keys, `home:`, `nodes:` and `link:`,
which join hosts into one org (below). The UI, `ao` and the host agent all read it through this module.

Every key of `local:`, each with its default (the value shown, unless the comment names another):

```yaml
local:
  name: kmaster            # what the UI shows; unset: the machine's short hostname
  vscode_host: kmaster     # the ssh alias VS Code Remote-SSH resolves (your ~/.ssh/config); unset: `name`
  local: false             # true → vscode://file/… links (the UI runs on the machine you sit at)
  volatile: false          # true → a laptop: an unreachable agent is expected (asleep), not an alert
  identity: observe        # off | observe | enforce: whether the host agent checks who is calling it, and whether it
                           # refuses a call that fails the check; a value YAML reads as false (an unquoted
                           # off, false or no) is off, and any other value is observe (§4.8a)
  person: true             # false → a node that carries agents only: no call on it is taken as the person's; any
                           # value that is no true or false is false (§4.4a *A node that carries no person*)
  repos_registry: ~/my-repos.txt   # one main-checkout path per line, `#` comments, in place of both rosters;
                                   # unset: `repos.txt` under the home, then agent-cadence's
                                   # ~/.config/agent-cadence/repos.txt imported on the default home (§5)
  runs_keep_days: 30       # run logs of exited/closed sessions older than this are deleted; 0 turns the age rule off
  runs_keep_mb: 2000       # past this, ended runs' logs and attachment folders go oldest first (§4.6); 0 no bound
  scratch_root: /var/tmp   # runs' scratch under <this>/shiftlead-<uid>/ (§4.6); /tmp with no /var/tmp; ≤ 48 bytes
  seat_root: /aot          # unattended runs' scratch goes here instead (§4.6 Temporary space); unset: scratch_root
  copies_root: /var/tmp    # a run's twin on disk (§4.6), where named or scratch is a tmpfs; '': off
  scratch_keep_hours: 24   # an ended record's scratch is removed this long after it ended (§4.6 The disk sweep)
  work_keep_days: 30       # an ended run's saved git work, under the home's kept-work/, is removed this long after
                           # it was saved; 0 keeps it for good (§4.6 An ended run's git work is saved)
  worktree_keep_days: 7    # a landed, clean, idle worktree untouched this long is removed, and a landed local
                           # branch unmoved this long is deleted (§4.6 The disk sweep)
  cache_keep_days: 14      # an agent-cadence tree no repo pins, fetched this long ago, is removed (§4.6)
```

A top-level **`home: <host name>`** (design §4.4a, TD-057 step 2) makes this host agent a *node* of
that home; without it, or naming this host itself, the agent is the home. The link between them
(step 3a) reads the other two top-level keys:

```yaml
# on the home: who may dial in. A list of names, or a mapping when a node has flags.
nodes:
  laptop: {volatile: true}
  contractmatch: {container: {devcontainer: ~/contractmatch}, person: false}   # a container node the home runs
                                                               # (§4.4a, `sessionorc.containers`); person: required
# on a node: how to dial — one `link:` key, of one of these shapes. Default: `ssh -T <home>`
# with the home's name as the ssh alias.
link: {ssh: kmaster}                        # or {command: [...]}, run as given (tests; any other transport)
# link: {socket: /shiftlead/link/link.sock}  # a container node on the home's own machine (step 3c):
#                                           # the home's per-node socket, its directory mounted in
```

Without the file the machine's short hostname stands in for `name` and `vscode_host`, and every
other field takes its default. A malformed file is the same as no file: never a crash.
"""

from __future__ import annotations

import functools
import logging
import os
import socket
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from sessionorc import paths, reading, yamltext

log = logging.getLogger(__name__)

AGENT_CADENCE_ROSTER = "~/.config/agent-cadence/repos.txt"
DEFAULT_RUNS_KEEP_DAYS = 30
# the disk sweep's bounds (design §4.6 *The disk sweep*, §5, TD-1945)
DEFAULT_RUNS_KEEP_MB = 2000
DEFAULT_SCRATCH_KEEP_HOURS = 24
DEFAULT_WORK_KEEP_DAYS = 30  # §4.6 *An ended run's git work is saved* (TD-3856)
DEFAULT_WORKTREE_KEEP_DAYS = 7
DEFAULT_CACHE_KEEP_DAYS = 14
# §4.6 *Scratch lies on disk* (TD-3857): where each run's scratch directory is made when a host names none
SCRATCH_ROOT_WANTED = "/var/tmp"  # on disk, so a session's work takes nothing of the `/tmp` the machine shares
SCRATCH_ROOT_FALLBACK = "/tmp"  # where the wanted one is no directory this process can write to
FORMER_SCRATCH_ROOT = "/tmp"  # the former default, walked while runs made under it are still there
DEFAULT_SCRATCH_ROOT = ""  # '' until `default_scratch_root` settles it, once
DEFAULT_COPIES_ROOT = "/var/tmp"  # §4.6 *A seat's copies lie on disk* (TD-2626): each run's twin, on disk


def default_scratch_root() -> str:
    """The `scratch_root` of a host that names none (design §4.6 *Scratch lies on disk*, TD-3857), settled at the
    process's first read, which for the host agent is its start: `SCRATCH_ROOT_WANTED` where that is a directory
    it can write to, else `SCRATCH_ROOT_FALLBACK`, so a machine with no `/var/tmp` still starts sessions."""
    global DEFAULT_SCRATCH_ROOT
    if not DEFAULT_SCRATCH_ROOT:
        wanted = SCRATCH_ROOT_WANTED
        usable = os.path.isdir(wanted) and os.access(wanted, os.W_OK | os.X_OK)
        DEFAULT_SCRATCH_ROOT = wanted if usable else SCRATCH_ROOT_FALLBACK
    return DEFAULT_SCRATCH_ROOT


def default_repos_registry() -> Path:
    """Where a host with no `repos_registry:` reads its repos first (design §5 *Repos*, TD-590):
    ShiftLead's own roster, `repos.txt` under the home."""
    return paths.home() / "repos.txt"


def default_repos_import() -> Path | None:
    """The roster imported after the home's own when no `repos_registry:` is set (design §5 *Repos*,
    TD-590): agent-cadence's machine roster, on the default home only — any other home (a look, a
    test) never reads, pulls or promotes this machine's real checkouts by default (TD-298)."""
    if paths.home().resolve() == paths.DEFAULT_HOME.expanduser().resolve():  # a symlink to it is the default
        return Path(AGENT_CADENCE_ROSTER).expanduser()
    return None


@dataclass
class Host:
    name: str
    vscode_host: str
    local: bool = False
    volatile: bool = False
    repos_registry: Path = field(default_factory=default_repos_registry)
    # read after `repos_registry`, a missing file adding nothing; None when `repos_registry:` is set
    repos_import: Path | None = field(default_factory=default_repos_import)
    runs_keep_days: int = DEFAULT_RUNS_KEEP_DAYS
    runs_keep_mb: int = DEFAULT_RUNS_KEEP_MB  # §4.6 *The disk sweep* (TD-1945): 0 no bound
    scratch_keep_hours: int = DEFAULT_SCRATCH_KEEP_HOURS
    work_keep_days: int = DEFAULT_WORK_KEEP_DAYS
    worktree_keep_days: int = DEFAULT_WORKTREE_KEEP_DAYS
    cache_keep_days: int = DEFAULT_CACHE_KEEP_DAYS
    # §4.6 *A session's scratch* (TD-1944): read at each create, so a test may patch the default
    scratch_root: str = field(default_factory=default_scratch_root)
    scratch_root_named: bool = False  # the file names a `scratch_root`; the former default is walked only if not
    # §4.6 *Temporary space is a pool of its own* (TD-2082): '' = unset, every run under `scratch_root`
    seat_root: str = ""
    # §4.6 *A seat's copies lie on disk* (TD-2626): '' = off, a seat's `copies/` a directory in its scratch
    copies_root: str = field(default_factory=lambda: DEFAULT_COPIES_ROOT)
    # the file names a `copies_root`; unnamed, only a run on a `tmpfs` (or carried there) has a twin (TD-3857)
    copies_root_named: bool = False
    # design §4.8a: `off | observe | enforce`, read by `sessionorc.identity.mode_of` ('' = the default)
    identity: str = ""
    # design §4.4a *A node that carries no person*: false on an agents-only node
    person: bool = True

    @property
    def former_scratch_root(self) -> str:
        """The former default to walk beside `scratch_root` (§4.6 *Scratch lies on disk*, TD-3857), '' for none: a
        host that names no `scratch_root` and settled on `SCRATCH_ROOT_WANTED`. Whether a directory is there is
        `scratch.former_root`'s to say."""
        if self.scratch_root_named or self.scratch_root != SCRATCH_ROOT_WANTED:
            return ""
        return FORMER_SCRATCH_ROOT

    def repos(self) -> list[str]:
        """The main-checkout paths of the registry and then the imported roster, in file order, each
        once; a missing file adds nothing."""
        out: list[str] = []
        for f in (self.repos_registry, self.repos_import):
            try:
                lines = f.read_text(encoding="utf-8").splitlines() if f else []
            except OSError:
                continue
            for line in lines:
                line = line.strip()
                if line and not line.startswith("#") and line not in out:
                    out.append(line)
        return out


def hosts_file() -> Path:
    return paths.home() / "hosts.yml"


@functools.lru_cache(maxsize=8)
def _read_local_cached(path: str, mtime_ns: int) -> dict:
    """Parsed `local:` mapping, cached per (path, mtime) so a render loop does not re-parse YAML."""
    try:
        doc = yamltext.load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    local = doc.get("local") if isinstance(doc, dict) else None
    return local if isinstance(local, dict) else {}  # `local: true` / a list: not a mapping → ignore


@functools.lru_cache(maxsize=8)
def _read_home_cached(path: str, mtime_ns: int) -> str:
    try:
        doc = yamltext.load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return ""
    v = doc.get("home") if isinstance(doc, dict) else None
    return v.strip() if isinstance(v, str) else ""  # `home: true` / a mapping: not a name → ignored


def home_name() -> str:
    """The host that holds the org's session graph (design §4.4a): the file's top-level `home:`,
    else this host. A malformed value is the same as none — never a crash, and never a node by
    accident."""
    p = hosts_file()
    try:
        named = _read_home_cached(str(p), p.stat().st_mtime_ns)
    except OSError:
        named = ""
    return named or local_host().name


@functools.lru_cache(maxsize=8)
def _read_top_cached(path: str, mtime_ns: int) -> dict:
    try:
        doc = yamltext.load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _top() -> dict:
    p = hosts_file()
    try:
        return _read_top_cached(str(p), p.stat().st_mtime_ns)
    except OSError:
        return {}


def nodes() -> dict[str, dict]:
    """The hosts authorised to link to this home (design §4.4a "Who may connect"): `nodes:` as a
    list of names or a mapping of name → flags. Anything else is nobody — a malformed list never
    authorises a host by accident."""
    raw = _top().get("nodes")
    if isinstance(raw, list):
        return {n.strip(): {} for n in raw if isinstance(n, str) and n.strip()}
    if isinstance(raw, dict):
        return {
            n.strip(): (v if isinstance(v, dict) else {}) for n, v in raw.items() if isinstance(n, str) and n.strip()
        }
    return {}


NO_PERSON = "no person is at {host}: this node carries agents only (design §4.4a)"


def person_flag(value: Any, where: str) -> bool:
    """A `person:` key's value (design §4.4a *A node that carries no person*): absent or `true` carries the person,
    `false` does not, and anything else — a quoted `'false'`, a word, a number — carries none, with a warning: a value
    that is no YAML boolean never hands a node the person (review of #5262)."""
    if value is None or value is True:
        return True
    if value is not False:
        log.warning("%s: person: %r is no true or false — read as false, no person (design §4.4a)", where, value)
    return False


def node_person(name: str) -> bool:
    """Whether the home takes a caller-less request from `name`'s link as the person (design §4.4a *A node that
    carries no person*, TD-2537): false where the home's own `nodes:` entry says `person: false` — the flag is the
    home's, so a node cannot grant itself a person — and false where the home's file names no entry for `name` at
    all: a file that does not parse or cannot be read, or an entry removed while its link is up, never makes a
    `person: false` node the person (review of #5262). A container entry that says neither is refused by `ao host
    up`; read here, as every other entry with no `person:` key, it is true."""
    flags = nodes().get(name)
    return flags is not None and person_flag(flags.get("person"), f"nodes: {name}")


# What keeps an unattended dialer from hanging on a prompt, and notices a dead peer within a minute.
SSH_OPTIONS = ("-T", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3")


def link_command() -> list[str]:
    """How this node dials its home (design §4.4a "Where to dial"): `link: {command: [...]}` as
    given, else `ssh -T <target> shiftlead-agent link` with `link: {ssh: <target>}` or the home's
    name as the target. The remote command is decoration — the key's forced command replaces it."""
    raw = _top().get("link")
    cfg = raw if isinstance(raw, dict) else {}
    command = cfg.get("command")
    if isinstance(command, list) and command and all(isinstance(c, str) for c in command):
        return list(command)
    target = cfg.get("ssh")
    target = target.strip() if isinstance(target, str) and target.strip() else home_name()
    return ["ssh", *SSH_OPTIONS, target, "shiftlead-agent", "link"]


def link_socket() -> Path | None:
    """A container node's way to its home (design §4.4a "A container node", TD-057 step 3c): the
    per-node link socket the home binds, reached through the mounted directory — no ssh, no key,
    no network. `link: {socket: <path>}`; None when the node dials by command."""
    raw = _top().get("link")
    cfg = raw if isinstance(raw, dict) else {}
    s = cfg.get("socket")
    return Path(s.strip()).expanduser() if isinstance(s, str) and s.strip() else None


def is_node() -> bool:
    """This host agent dials a home that is not itself."""
    return home_name() != local_host().name


def _read_local(p: Path) -> dict:
    try:
        return _read_local_cached(str(p), p.stat().st_mtime_ns)
    except OSError:
        return {}


def _flag(v: object) -> bool:
    """A YAML boolean; anything else (`"false"` is a string, and truthy) is False."""
    return v is True


def _identity(v: object) -> str:
    """`identity:` as `sessionorc.identity.mode_of` reads it, here and in a `nodes:` entry (§4.8a): YAML reads an
    unquoted `off` as False, so False is the word `off`; absent or empty is '' (the default)."""
    return "off" if v is False else str(v or "").strip().lower()


def _days(v: object, default: int = DEFAULT_RUNS_KEEP_DAYS) -> int:
    """`runs_keep_days` and the disk sweep's bounds (§4.6, TD-1945): a non-negative int, else the default (a
    string, a float, a negative)."""
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        return default
    return v


def _root(v: object) -> str:
    """`scratch_root`: a non-empty string, `~` expanded and made absolute, else the default; its length is the
    host agent's to refuse at start (§4.6), never silently replaced here."""
    if not isinstance(v, str) or not v.strip():
        return default_scratch_root()
    return os.path.abspath(os.path.expanduser(v.strip()))  # a relative root would give a relative TMPDIR


def _seat_root(v: object) -> str:
    """`seat_root` (§4.6, TD-2082): as `_root` reads a path, but empty or not a string is unset (''), never the
    default, since unset means no pool of its own."""
    return _root(v) if isinstance(v, str) and v.strip() else ""


def _copies_root(data: Mapping[str, Any]) -> str:
    """`copies_root` (§4.6, TD-2626): left out, the default (read now, so a test may patch it); given, as `_root` reads
    a path, but empty, `null` or not a string is off ('')."""
    if "copies_root" not in data:
        return DEFAULT_COPIES_ROOT
    v = data["copies_root"]
    return _root(v) if isinstance(v, str) and v.strip() else ""


def local_host() -> Host:
    """The host this process runs on, from the file's `local` entry; with no file, the machine's
    short hostname stands in for both name fields. Inside `reading.one_reading()` it is read once per reading
    (TD-3372), under one key, since the key itself would resolve the home's path at each ask (TD-3410)."""
    return reading.once(("hosts.local_host",), _local_host)


def _local_host() -> Host:
    data = _read_local(hosts_file())
    fallback = socket.gethostname().split(".")[0]
    name = str(data.get("name") or fallback)
    registry = data.get("repos_registry")
    return Host(
        name=name,
        vscode_host=str(data.get("vscode_host") or name),
        local=_flag(data.get("local")),
        volatile=_flag(data.get("volatile")),
        repos_registry=Path(str(registry)).expanduser() if registry else default_repos_registry(),
        repos_import=None if registry else default_repos_import(),
        runs_keep_days=_days(data.get("runs_keep_days", DEFAULT_RUNS_KEEP_DAYS)),
        runs_keep_mb=_days(data.get("runs_keep_mb"), DEFAULT_RUNS_KEEP_MB),
        scratch_root=_root(data.get("scratch_root")),
        scratch_root_named=isinstance(data.get("scratch_root"), str) and bool(data["scratch_root"].strip()),
        seat_root=_seat_root(data.get("seat_root")),
        copies_root=_copies_root(data),
        copies_root_named="copies_root" in data,
        scratch_keep_hours=_days(data.get("scratch_keep_hours"), DEFAULT_SCRATCH_KEEP_HOURS),
        work_keep_days=_days(data.get("work_keep_days"), DEFAULT_WORK_KEEP_DAYS),
        worktree_keep_days=_days(data.get("worktree_keep_days"), DEFAULT_WORKTREE_KEEP_DAYS),
        cache_keep_days=_days(data.get("cache_keep_days"), DEFAULT_CACHE_KEEP_DAYS),
        identity=_identity(data.get("identity")),
        person=person_flag(data.get("person"), "local"),
    )
