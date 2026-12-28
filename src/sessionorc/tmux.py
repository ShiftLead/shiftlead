"""Thin, synchronous wrapper over the tmux CLI. The host agent is its only caller (design §9.1).

Every call takes the socket into account so tests can run against a private server (`-L`).
"""

from __future__ import annotations

import contextlib
import itertools
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from sessionorc import naming, paths

HISTORY_LIMIT = 50000
# the grid a window is pinned at when nothing is set (§4.6, TD-1919): `settings.TERMINAL_GRID_DEFAULT`, held here
# too since settings' imports reach back to this module
GRID_DEFAULT = (120, 40)
_FMT = (
    "#{session_name}\t#{session_created}\t#{pane_current_command}\t#{pane_pid}\t#{pane_dead}\t#{pane_dead_status}"
    "\t#{window_index}\t#{pane_index}\t#{pane_tty}\t#{pane_id}\t#{pane_pipe}\t#{window_activity}"
    "\t#{pane_dead_signal}\t#{pane_dead_time}\t#{pane_title}"
)
_FIELDS = 15  # fields in `_FMT`; the title is last, so a tab inside it cannot shift the ones before
ARG_LIMIT = 120_000  # bytes in one argument: under the kernel's 128 KB (MAX_ARG_STRLEN), with room to spare
LONG_COMMAND = 8192  # bytes of argv past which `new_session` launches through a script (tmux's limit is ~16 KB)
MIN_VERSION = (3, 2)  # `new-session -e` and `paste-buffer -p`
_PASTE_SEQ = itertools.count()  # with the pid, makes each paste buffer name unique on a shared server (TD-043)


def attach_argv(
    session: str, *, socket_name: str | None = None, binary: str = "tmux", features: tuple[str, ...] = ()
) -> list[str]:
    """The client command that attaches a terminal to a session: what the UI's pty bridge runs and
    what `ao focus` execs. Attaching writes nothing to the session's pane (design §9 invariant 1),
    and sets no option on the session: **the mouse is the browser's** (design §4.6, TD-164, built by
    TD-174), so tmux asks for no mouse tracking and a plain drag selects in xterm.js. The wheel
    reaches tmux's history as a scroll message instead (`scroll_argv` in `terminal.py`, the pty bridge).
    `features` are the client's terminal features (`-T`): the bridge asks for `hyperlinks`, so an
    OSC 8 run in the pane reaches xterm.js with its target (design §4.6, TD-847); `ao focus` asks
    for none, and the person's own terminal says what it supports."""
    argv = [binary]
    if socket_name:
        argv += ["-L", socket_name]
    if features:
        argv += ["-T", ",".join(features)]
    return argv + ["attach", "-t", f"={session}:"]


_ENV_LINE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")  # a `show-environment` line's start


class TmuxError(RuntimeError):
    pass


class DuplicateSession(TmuxError):
    pass


# What a tmux client prints when it finds no server, or loses the one it reached mid-command: under load a server
# that ends between `_ensure_server` and a `-N` create is worded *server exited unexpectedly* or *lost server* as
# often as *no server running* (TD-3072). Each means the same: no server answers, and the create made nothing.
SERVER_GONE = ("no server running", "error connecting", "server exited unexpectedly", "lost server")


class ServerRefused(TmuxError):
    """No server is started outside the installed home's tmux unit, and none outside it is used (design §4.1,
    TD-2514): the message says which, and what starts the unit."""


@dataclass
class PaneInfo:
    session: str
    created: int  # epoch seconds
    current_command: str
    pane_pid: int
    dead: bool
    dead_status: int | None
    window: int = 0
    pane: int = 0
    # The terminal title the program in the pane set (`#{pane_title}`), raw and unread here: a tool
    # writes its own name into it and only that tool's adapter knows how to read it (design §4.3
    # `title()`, §4.5a **title**, TD-074). Read with the pane list, never a second tmux call.
    title: str = ""
    # The pane's pty (`#{pane_tty}`): the controlling terminal of what runs in it, the third signal of
    # design §4.8a's classification. Read with the pane list, like the title.
    tty: str = ""
    # The pane's tmux id (`#{pane_id}`, `%n`), never given to another pane while the server lives; whether it pipes
    # (`#{pane_pipe}`, kept as it was when a pane died); and its window's last output (`#{window_activity}`, epoch
    # seconds): what an adopted session's run log is made from (design §4.1, TD-2855).
    pane_id: str = ""
    piped: bool = False
    activity: int = 0
    # The signal that ended a dead pane's process (`#{pane_dead_signal}`) and when it died (`#{pane_dead_time}`,
    # epoch seconds): None unless the pane is dead and tmux printed digits, as tmux 3.2 prints neither (design
    # §4.2 *A session the machine ended*, TD-2818).
    dead_signal: int | None = None
    dead_time: int | None = None


class Tmux:
    def __init__(self, socket_name: str | None = None, binary: str | None = None):
        self.socket_name = socket_name
        self.binary = binary or shutil.which("tmux") or "tmux"

    # -- plumbing -------------------------------------------------------------------------------

    def _argv(self, *args: str) -> list[str]:
        argv = [self.binary]
        if self.socket_name:
            argv += ["-L", self.socket_name]
        return argv + list(args)

    def run(
        self, *args: str, check: bool = True, input: str | None = None, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        cp = subprocess.run(self._argv(*args), capture_output=True, text=True, input=input, timeout=15, env=env)
        if check and cp.returncode != 0:
            raise TmuxError(f"tmux {' '.join(args)}: {cp.stderr.strip() or cp.stdout.strip()}")
        return cp

    # -- server ----------------------------------------------------------------------------------

    def version(self) -> tuple[int, int]:
        out = self.run("-V", check=False).stdout.strip()  # "tmux 3.5a"
        m = re.search(r"(\d+)\.(\d+)", out)
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)

    def ensure_server(self, *, start: bool = True) -> None:
        """Start the server if needed and keep it alive with no sessions (design §4.1, §4.6). With `start` off the
        server must already run — the installed home's, under its unit (TD-2514) — and only its options are set:
        `set-option` against no server fails and makes none."""
        v = self.version()
        if v < MIN_VERSION:
            raise TmuxError(f"tmux {v[0]}.{v[1]} is too old; need {MIN_VERSION[0]}.{MIN_VERSION[1]}+")
        # One client invocation: a freshly started server with no sessions would exit before a
        # second command could turn exit-empty off. `;` chains commands inside tmux.
        self.run(
            *(("start-server", ";") if start else ()),
            "set-option",
            "-s",
            "exit-empty",
            "off",
            ";",
            "set-option",
            "-g",
            "history-limit",
            str(HISTORY_LIMIT),
        )

    def kill_server(self) -> None:
        self.run("kill-server", check=False)

    # -- sessions --------------------------------------------------------------------------------

    def has_session(self, name: str) -> bool:
        return self.run("has-session", "-t", f"={name}", check=False).returncode == 0

    def new_session(
        self,
        name: str,
        cwd: Path | str,
        argv: list[str] | None,
        env: dict[str, str],
        logfile: Path | None = None,
        grid: tuple[int, int] = GRID_DEFAULT,
        *,
        no_start: bool = False,
    ) -> None:
        """Create a detached session. With `no_start` the call runs under `tmux -N` and starts no server where none
        answers (the installed home's unit's alone, design §4.1, TD-2514): `ServerRefused` then.

        `remain-on-exit` and the run-log `pipe-pane` are chained into
        the same tmux invocation: a command that exits at once still leaves a dead pane (exit status
        readable) and the log has its first byte (design §9 invariant 3) — a second invocation
        would find the pane already gone.

        The window is pinned at `grid`, `(columns, rows)` (design §4.6 *Attach behaviour with another client
        present*, TD-1919): `-x`/`-y` start the tool at it, so it is never resized while it starts, and
        `window-size manual` in the same invocation keeps every client from sizing it after.

        A `PATH` in `env` is this client's own too: tmux gives a new session's first pane the `PATH` of the client
        that asked for it, over the `-e` pair, which only the session's later windows read (design §4.1 *The
        launch's `PATH`*, TD-3345).

        A later step of the chain that fails leaves the session up: `-P` prints the id (`$N`) of the session this
        call made, so that one is killed before the error is raised, and a duplicate session, which made nothing
        and printed nothing, is never touched (design §4.1, TD-2144)."""
        cols, rows = grid
        args = [
            "new-session",
            "-d",
            "-P",
            "-F",
            "#{session_id}",
            "-s",
            name,
            "-c",
            str(cwd),
            "-x",
            str(int(cols)),
            "-y",
            str(int(rows)),
        ]
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        if argv:
            args += ["--", *self._fit(name, argv, around=sum(len(a.encode()) + 1 for a in args))]
        args += [";", "set-option", "-w", "-t", f"={name}:", "remain-on-exit", "on"]
        args += [";", "set-option", "-w", "-t", f"={name}:", "window-size", "manual"]  # the pin (§4.6, TD-1919)
        args += [";", "set-option", "-t", f"={name}:", "status", "off"]  # Focus's header says it (§4.6, TD-1410)
        if logfile is not None:
            logfile.parent.mkdir(parents=True, exist_ok=True)
            args += [";", "pipe-pane", "-t", f"={name}:", f"cat >> '{logfile}'"]
        try:
            client = {"env": {**os.environ, "PATH": env["PATH"]}} if "PATH" in env else {}
            cp = self.run(*(("-N",) if no_start else ()), *args, check=False, **client)
        except subprocess.TimeoutExpired as e:
            # a chain that timed out may have made its session: one `-P` printed before the timeout is this call's
            # and is killed, and with no id printed nothing is, since a session of that name may be another's (TD-2153)
            out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            self._kill_made(out)
            raise TmuxError(f"tmux new-session {name}: timed out after {e.timeout:g}s") from None
        if cp.returncode != 0:
            err = cp.stderr.strip() or cp.stdout.strip()
            if "duplicate session" in err:
                raise DuplicateSession(err)
            if no_start and any(w in err for w in SERVER_GONE):
                raise ServerRefused(f"tmux new-session {name}: {err}")  # nothing made: no server, and none started
            self._kill_made(cp.stdout)
            raise TmuxError(f"tmux new-session {name}: {err}")

    def _kill_made(self, out: str) -> None:
        """Kill the session whose id (`$N`) `new-session -P` printed in `out`, if it printed one (§4.1, TD-2144)."""
        made = [w for w in out.split() if re.fullmatch(r"\$\d+", w)]
        if made:
            with contextlib.suppress(subprocess.TimeoutExpired):  # the start's own error is the one raised
                self.run("kill-session", "-t", made[0], check=False)

    @staticmethod
    def _fit(name: str, argv: list[str], around: int = 0) -> list[str]:
        """`argv` as tmux can take it. tmux refuses a command line past its message size — *command
        too long*, at about 16 KB — and a session's brief rides in its argv: on 2026-09-20 a team
        would not start because a brief had grown to 16,194 bytes. Past `LONG_COMMAND` the argv is
        written to a launch script (mode 0700, under the home) that `exec`s it, so the pane's first
        process is still the command itself and the kernel's far larger limit is the one that
        applies. Short commands are passed as they always were."""
        sizes = [len(a.encode("utf-8", "surrogateescape")) + 1 for a in argv]
        if max(sizes, default=0) > ARG_LIMIT:
            # the kernel refuses one argument past 128 KB, and the refusal would surface as a dead
            # pane with `sh`'s own words in a run log — say it here, where the start is asked for
            raise TmuxError(
                f"tmux new-session {name}: one argument is {max(sizes):,} bytes — past what a process can be "
                f"started with ({ARG_LIMIT:,}); a brief that long belongs in a file the session is told to read"
            )
        # `around` is the rest of the tmux command line (the name, the cwd, every `-e KEY=VALUE`):
        # what tmux limits is the whole line, so a large environment counts against the same room.
        if sum(sizes) + around <= LONG_COMMAND:
            return argv
        script = paths.launch_dir() / f"{name}.sh"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.parent.chmod(0o700)
        fd = os.open(script, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write("#!/bin/sh\nexec " + shlex.join(argv) + "\n")
        os.chmod(script, 0o700)
        return ["/bin/sh", str(script)]

    def kill_session(self, name: str) -> None:
        self.run("kill-session", "-t", f"={name}", check=False)

    def list_panes(self, prefix: str = "ao-") -> list[PaneInfo]:
        cp = self.run("list-panes", "-a", "-F", _FMT, check=False)
        if cp.returncode != 0:
            return []  # no server
        return _parse_panes(cp.stdout, prefix)

    def every_pane(self) -> list[PaneInfo] | None:
        """Every pane of every session, of any name, in any window or split (design §4.1 *What a session started
        ends with its pane*, TD-2932), or None where tmux cannot say. A server with no session left is `[]`: tmux
        3.5a's `list-panes -a` exits 1 there (*no current target*), so on a non-zero exit `list-sessions` is asked,
        and only its exit 0 with no line printed reads as empty; no server, a session listed, or a second failure is
        None, never an empty list (`list_panes`' `[]` on any failure would end a live pane's tree)."""
        cp = self.run("list-panes", "-a", "-F", _FMT, check=False)
        if cp.returncode == 0:
            return _parse_panes(cp.stdout, "")
        ls = self.run("list-sessions", "-F", "#{session_name}", check=False)
        if ls.returncode == 0 and not ls.stdout.strip():
            return []
        return None

    def status_off(self, prefix: str = "ao-") -> list[str]:
        """Turn tmux's status bar off on every session named `prefix…` that has it on, and return their
        names: the host agent's start takes in sessions created before `new_session` set it (design §4.6
        *Attach behaviour with another client present*, TD-1410). Only the sessions themselves are
        touched, never the server's global options, so the person's own sessions keep their bar."""
        cp = self.run("list-sessions", "-F", "#{session_name}\t#{status}", check=False)
        if cp.returncode != 0:
            return []  # no server
        names = [
            n
            for n, _, s in (line.partition("\t") for line in cp.stdout.splitlines())
            if n.startswith(prefix) and s != "off"
        ]
        for n in names:
            self.run("set-option", "-t", f"={n}:", "status", "off", check=False)
        return names

    def pin_windows(self, prefix: str = "ao-") -> list[str]:
        """Set `window-size manual` on the window of every session named `prefix…`, at the size it has, and
        return their names: the host agent's start pins sessions made before `new_session` pinned them (design
        §4.6 *Attach behaviour with another client present*, TD-1919). Unconditional — a window that reads
        `manual` through the server's global option is pinned on its own all the same — and never through the
        server's global options, so the person's own sessions keep following their clients."""
        cp = self.run("list-sessions", "-F", "#{session_name}", check=False)
        if cp.returncode != 0:
            return []  # no server
        names = [n for n in cp.stdout.splitlines() if n.startswith(prefix)]
        for n in names:
            self.run("set-option", "-w", "-t", f"={n}:", "window-size", "manual", check=False)
        return names

    def server_pid(self) -> int | None:
        """The tmux server's pid, or None with no server: what design §4.8a's detached-process check
        compares cgroups against."""
        cp = self.run("display-message", "-p", "#{pid}", check=False)
        out = cp.stdout.strip()
        return int(out) if cp.returncode == 0 and out.isdigit() else None

    def global_environment(self) -> dict[str, str] | None:
        """The server's global environment (`show-environment -g`), which a new session starts from (design
        §4.3 *The repo's start hooks*, TD-1637): its `-NAME` lines (a name tmux removes) dropped. None where
        the read fails."""
        cp = self.run("show-environment", "-g", check=False)
        if cp.returncode != 0:
            return None
        out: dict[str, str] = {}
        for line in cp.stdout.splitlines():
            if line.startswith("-") or not _ENV_LINE.match(line):
                continue  # a removed name, or a later line of a multi-line value
            k, v = line.split("=", 1)
            out[k] = v
        return out

    def update_environment(self) -> list[str] | None:
        """The names the `update-environment` option lists, which `new-session` copies from its client's
        environment (TD-1637). None where the read fails."""
        cp = self.run("show-options", "-gv", "update-environment", check=False)
        return cp.stdout.split() if cp.returncode == 0 else None

    def pane_pid(self, name: str) -> int | None:
        """The pid of a session's first pane's process, or None when tmux cannot say."""
        cp = self.run("display-message", "-p", "-t", f"={name}:", "#{pane_pid}", check=False)
        out = cp.stdout.strip()
        return int(out) if cp.returncode == 0 and out.isdigit() else None

    def main_panes(self, prefix: str = "ao-") -> dict[str, PaneInfo]:
        """One pane per session — the lowest window/pane index, deterministically."""
        best: dict[str, PaneInfo] = {}
        for p in self.list_panes(prefix):
            cur = best.get(p.session)
            if cur is None or (p.window, p.pane) < (cur.window, cur.pane):
                best[p.session] = p
        return best

    # -- I/O -------------------------------------------------------------------------------------

    def pipe_pane(self, name: str, logfile: Path) -> None:
        logfile.parent.mkdir(parents=True, exist_ok=True)
        self.run("pipe-pane", "-t", f"={name}:", f"cat >> '{logfile}'")

    # By the pane's tmux id (`%n`), never the session's name or the pane's indices: an id is never another pane's
    # while the server lives, so a session removed and made again, or indices that shift, while an adoption's log
    # attempt runs leave it failing, never reaching another pane (design §4.1, TD-2855).

    def capture_scrollback(self, pane_id: str) -> bytes:
        """What tmux still holds of a pane, its attributes kept (`capture-pane -p -e -S -`), as bytes."""
        cp = subprocess.run(
            self._argv("capture-pane", "-p", "-e", "-S", "-", "-t", pane_id), capture_output=True, timeout=15
        )
        if cp.returncode != 0:
            raise TmuxError(f"tmux capture-pane -t {pane_id}: {cp.stderr.decode(errors='replace').strip()}")
        return cp.stdout

    def pipe_pane_id(self, pane_id: str, logfile: Path) -> None:
        """Pipe a pane to `logfile`; tmux closes a pipe it had first, and refuses a dead pane."""
        self.run("pipe-pane", "-t", pane_id, f"cat >> '{logfile}'")

    def unpipe_pane_id(self, pane_id: str) -> None:
        """Close a pane's pipe (`pipe-pane` with no command); tmux refuses a dead pane."""
        self.run("pipe-pane", "-t", pane_id)

    def capture_tail(self, name: str, lines: int = 8, raw: bool = False, *, tools: bool = False) -> list[str]:
        """The pane's last `lines` rows. `raw` keeps the SGR attributes (`-e`), for readers that
        must tell painted text from dim placeholder text (an adapter's `composer`, TD-027).

        A tools shell's pane (`naming.is_tools`, design §4.2b *The tools shell*) reads as nothing —
        the tick's capture, a composer read, a wake — unless `tools` says the caller is the person's
        own read (`tail`, `explain`), checked before it is passed: a sign-in prints an email, links and
        codes, and an API key is pasted there."""
        if naming.is_tools(name) and not tools:
            return []
        args = ["capture-pane", "-p", "-J"] + (["-e"] if raw else []) + ["-t", f"={name}:", "-S", f"-{lines}"]
        cp = self.run(*args, check=False)
        if cp.returncode != 0:
            return []
        rows = [r.rstrip() for r in cp.stdout.split("\n")]
        while rows and not rows[-1]:
            rows.pop()
        return rows[-lines:]

    def send_enter(self, name: str) -> None:
        self.run("send-keys", "-t", f"={name}:", "Enter")

    def send_key(self, name: str, key: str) -> None:
        """One tmux key name (`Enter`, `C-m`, `Escape`)."""
        self.run("send-keys", "-t", f"={name}:", key)

    def prompt_drawn(self, name: str) -> bool:
        """Whether the pane's cursor has left the first column, as a shell's prompt leaves it: where the cursor is,
        never what the pane shows, so it is asked of a tools shell too (design §4.2b, TD-3822)."""
        cp = self.run("display-message", "-p", "-t", f"={name}:", "#{cursor_x}", check=False)
        return cp.returncode == 0 and cp.stdout.strip().isdigit() and int(cp.stdout) > 0

    def send_literal(self, name: str, text: str) -> None:
        self.run("send-keys", "-t", f"={name}:", "-l", text)

    def leave_copy_mode(self, name: str) -> None:
        """`copy-mode -q`: a pane a person scrolled back is in copy mode, where a typed Enter is the
        mode's and the prompt would stick (design §4.3 *Prompt injection*, §4.6, TD-667). Nothing
        when the pane is in no mode, so its failure is no error."""
        self.run("copy-mode", "-q", "-t", f"={name}:", check=False)

    def paste(self, name: str, text: str) -> None:
        """Bracketed paste via a named buffer: multi-line text lands as one prompt (design §4.3).

        The buffer name is unique per call (TD-043). tmux buffers are per *server*, so a fixed name
        is shared by every concurrent caller on that server: two `ao send` calls racing on one name
        either lose the buffer (`paste-buffer -d` deletes it, so the second paste fails with
        "no buffer ao-paste") or, worse, silently deliver B's text to A's session when B's
        `load-buffer` lands between A's load and A's paste."""
        buf = f"ao-paste-{os.getpid():d}-{next(_PASTE_SEQ):d}"
        try:
            self.run("load-buffer", "-b", buf, "-", input=text)
            self.run("paste-buffer", "-p", "-d", "-b", buf, "-t", f"={name}:")
        except BaseException:
            # `-d` deletes it on a successful paste, so the cleanup is for the failure path alone:
            # a load that succeeded and a paste that did not would otherwise leave a buffer behind.
            self.run("delete-buffer", "-b", buf, check=False)
            raise

    def send_prompt(self, name: str, text: str) -> None:
        """Paste + Enter, unconfirmed. The host agent's `send` confirms the submit when the adapter
        can read its composer (`HostAgent._submit`, TD-027); this is the blind form."""
        self.leave_copy_mode(name)
        self.paste(name, text)
        self.send_enter(name)


def _parse_panes(text: str, prefix: str) -> list[PaneInfo]:
    out: list[PaneInfo] = []
    for line in text.splitlines():
        # The title is the last field and may itself hold a tab, so the split is bounded: the
        # fields before it keep their places and whatever is left is the title.
        parts = line.split("\t", _FIELDS - 1)
        if len(parts) != _FIELDS or not parts[0].startswith(prefix):
            continue
        name, created, cmd, pid, dead, dead_status, win, pane, tty, pane_id, piped, activity, sig, died, title = parts
        out.append(
            PaneInfo(
                session=name,
                created=int(created or 0),
                current_command=cmd,
                pane_pid=int(pid or 0),
                dead=dead == "1",
                dead_status=int(dead_status) if dead == "1" and dead_status.lstrip("-").isdigit() else None,
                window=int(win or 0),
                pane=int(pane or 0),
                title=title,
                tty=tty,
                pane_id=pane_id,
                piped=piped == "1",
                activity=int(activity or 0),
                dead_signal=int(sig) if dead == "1" and sig.isdigit() else None,
                dead_time=int(died) if dead == "1" and died.isdigit() else None,
            )
        )
    return out
