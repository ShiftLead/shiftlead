#!/usr/bin/env python3
"""A scratch home to look at a UI change in (design §4.9b *A UI change is verified by its builder*, TD-291).

Stands up a host agent and the web UI from the checkout this file sits in, on an `SHIFTLEAD_HOME` of its
own under a short path (a unix socket's path is capped at about 108 bytes), a tmux server of its own and
a free port, with a fixture repo — a git checkout with a board and a ledger, on the home's repo roster — and a
second with a long name, and fixture sessions under the `shell` adapter, one of a long name. It prints the URL, and
on Ctrl+C, SIGTERM or SIGHUP stops both processes, kills its tmux server and removes the home it made.

It is never the live system: it refuses a home that is, or is under, `~/.shiftlead`, and never runs
anything on the default tmux server: the agent is a child this script starts with a `Tmux` on a private
socket, as `tests/conftest.py`'s fixture does, so the home, the server and the port are made and torn down
as one.
A SIGKILL of the script cannot tear down: its two children, its tmux server (`tmux -L ao-look-…`) and
its `aolook-*` home (under `$SHIFTLEAD_SCRATCH/copies/`, on disk, where your run has it, else under
`$SHIFTLEAD_SCRATCH`, else `/tmp`) are then left for you to remove: the sweep of your run's copies or scratch keeps
the home, since its fixture repo holds a local commit with no remote, which reads as git work (design §4.6 *A seat's
copies lie on disk*, *A session's scratch*); on disk, it at least takes no memory.

    pdm run python scripts/look_home.py            # prints `look home: http://127.0.0.1:<port>/`
    pdm run python scripts/look_home.py --port 8799 --sessions 0
    pdm run python scripts/look_home.py --v2       # its ledger a v2 directory, docs/ledger/

Its pages are read at every width by `scripts/page_widths.py <url>` (design §4.5 *Widths*).

Run it with the worktree's own interpreter: the children import `src/` of this checkout first.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
LIVE_HOME = Path("~/.shiftlead").expanduser()
# what this process takes on itself once the agent is up, to start the fixture sessions through it
SCRATCH_ENV = ("SHIFTLEAD_HOME", "SHIFTLEAD_TMUX_SOCKET", "CLAUDE_CONFIG_DIR", "AGENT_CADENCE_REG_DIR")
FIXTURE_SESSIONS = ("look-shell-1", "look-shell-2", "look-shell-3")
# a repo and a session whose names outgrow a narrow window (design §4.5 *Widths*, TD-3170): the last fixture session,
# started in that repo
LONG_REPO = "a-fixture-repository-whose-name-outgrows-a-narrow-window"
LONG_SESSION = "look-shell-whose-name-outgrows-a-narrow-window-too"
LONG_LEDGER = """# Technical debt

| ID | Summary | Priority | Status |
|---|---|---|---|
| TD-001 | A fixture entry whose title runs on for longer than any narrow window has room for on one line | Low | Open |

## TD-001: A fixture entry whose title runs on for longer than any narrow window has room for on one line

**Priority:** Low
**Type:** debt
**Added:** 2026-12-12
**Owner:** grinder
**Kind:** build
**Status:** Open
**Location:** docs/a/path/that/is/as/long/as/the/ones/this/repository/really/has/and_then_some_more.md

**Why:** the pages have rows worth measuring.

**Done when:** never.
"""


def moved_ledger(today: date) -> str:
    """`--moved` (TD-3595, design §4.4b): the long repo's ledger declares `Ledgerboard: 4` — a question, a step, one
    the person put off, one answered four days ago that nobody acted on (and one so answered, then put off), a
    part a question covers, two questions asked early, one behind a free build and one behind its own date, and
    three steps, the Queue's grouped box (TD-4092), and a look, which is no line of it."""

    look = "**Last step:** Look at the new page.\n\n**Answers:** Works | Not right: <what>\n\n**Lifts:** Works\n"

    def entry(n: int, title: str, blocked: str, body: str, extra: str = "") -> str:
        return (
            f"## TD-{n:03d}: {title}\n\n**Priority:** Medium\n**Type:** debt\n**Added:** 2026-12-01\n"
            f"**Owner:** grinder\n**Kind:** build\n**Status:** Open\n**Blocked by:** {blocked}\n{extra}\n"
            f"**Why:** a fixture of a moved repo.\n\n{body}\n"
        )

    ask = "**Ask:** {q}\n\n**Answers:** Go — the build starts (default) | Hold: <note>\n\n**Lifts:** Go\n\n"
    ago, later = today - timedelta(days=4), today + timedelta(days=20)
    log = (
        f"**Log:**\n- {ago - timedelta(days=1)}: gate added: decision (paul) — by look\n"
        f'- {ago}: answered: decision (paul) — by paul; answer "Hold: after the move"\n'
    )
    mine = "decision (paul)"
    said = (  # what a gate's writer puts on the entry, drawn in place of Why and Fix (§4.5 *An item's shape*)
        "**Context:** The export still writes two columns nothing here reads.\n\n- round one: keep them\n"
        "- **In full:** A script outside this repo may read them, and nothing here can tell.\n\n"
        "**Recommended:** Go, since a kept column costs nothing to add back.\n\n"
        "**Caveats:** A reader outside the repo would break.\n\n"
    )
    return "# Technical debt\n\nLedgerboard: 4\nPeople: paul\n\n" + "".join(
        [
            entry(1, "A moved repo's question", mine, ask.format(q="Should the export keep its old columns?") + said),
            entry(2, "A step only you can take", "step (paul)", "**Last step:** Rotate the deploy key.\n"),
            entry(
                3,
                "A question you put off",
                mine,
                ask.format(q="Do we drop the old endpoint?"),
                f"**Asks again:** {later}\n",
            ),
            entry(4, "An answer nobody acted on", mine, ask.format(q="Ship the new page this week?") + log),
            entry(
                5,
                "A design with a covered build",
                mine,
                ask.format(q="Go on the design?").replace("**Lifts:**", "**Covers:** TD-006\n\n**Lifts:**"),
            ),
            entry(6, "The covered build", mine, "**Fix:** build it.\n", "**Part of:** TD-005\n"),
            "## Order the replacement disk\n<!-- ledgerboard: unnumbered/2026-12-01-deadbeef.md -->\n\n"
            "**Priority:** Low\n**Blocked by:** step (paul)\n\n**Last step:** Order the disk.\n\n",
            entry(
                7,
                "An answer you then put off",
                mine,
                ask.format(q="Keep the weekly report?")
                + log
                + f'- {today}: kept waiting: decision (paul) — by paul; answer "Not yet"; asks again {later}\n',
                f"**Asks again:** {later}\n",
            ),
            entry(8, "A question asked early", f"TD-009, {mine}", ask.format(q="Which format for the importer?")),
            entry(9, "The importer", "", "**Fix:** build it.\n").replace("**Blocked by:** \n", ""),
            entry(10, "A question for after a date", f"until {later}, {mine}", ask.format(q="Which plan after that?")),
            entry(11, "A second step", "step (paul)", "**Last step:** Order the certificate.\n"),
            entry(12, "A third step", "step (paul)", "**Last step:** Turn the old host off.\n"),
            entry(13, "A look at the new page", "step (paul)", look),
        ]
    )


_LINE = "- [ ] {kind} {{today}} (session `look` on look) — **{head}** {rest}Context: TD-001. Due: {due}."
BOARD = "\n".join(
    [
        "# User Attention Board",
        "",
        "Format: `- [ ] YYYY-MM-DD (session <first-8-of-session-uuid> on <host>, or n/a) — what's needed."
        " Context: TD-NNN / PR #N / branch. Due: YYYY-MM-DD.`",
        "",
        "## Needs the user",
        "",
        _LINE.format(kind="act", head="A fixture act line.", rest="Something a person must do. ", due="{today}"),
        _LINE.format(kind="watch", head="A fixture live look.", rest="Say whether the Org reads right. ", due="{today}")
        + " Answers: Works | Not right: <what>.",
        _LINE.format(kind="look", head="A fixture look.", rest="Say whether the Inbox reads right. ", due="{today}")
        + " Answers: Works | Not right: <what>.",
        _LINE.format(kind="watch", head="A fixture line not due yet.", rest="", due="2099-01-01"),
        # an undecided decide line with a default: its answers and Go with it (§4.5 screen 6 rule 4, TD-1321)
        _LINE.format(kind="decide", head="A fixture question.", rest="Keep it or drop it? ", due="{today}")
        + " Answers: keep (default) | drop.",
        # an end of rounds: two answers and a form, drawn **Go**, **One more round** and **Hold…** (TD-1699)
        _LINE.format(kind="decide", head="A fixture end of rounds.", rest="Go, or buy one more round? ", due="{today}")
        + " Answers: Go | One more round | Hold: <note>.",
        # a stage's stop, its real two answers: each with what it leads to, drawn beside its button and in its title,
        # the form's ahead of its fill-it-in words (TD-3269)
        _LINE.format(kind="decide", head="A fixture stage stop.", rest="Carry on, or something else? ", due="{today}")
        + " Answers: Carry on (default) — a session makes the move that was stopped, and its limit on repeats starts"
        " over | Something else: <what> — a session takes your words back to the stage that asked.",
        # a decided line: a work order `board:<key>` in the repo reading's lanes (§4.4 *Board write-back*, TD-384)
        _LINE.format(kind="decide", head="A fixture decided line.", rest="Keep it or drop it? ", due="{today}")
        + " Answers: keep | drop. Decided: keep ({today}).",
        # a step only the person can do, naming no entry: the Inbox's to-do list (§4.5 screen 6, TD-1825)
        "- [ ] act {today} (n/a) — Sign in the fixture home, so TD-002 can run — only you can do this."
        " Context: none. Due: {today}.",
        # a question naming no entry, so the Inbox's own board row draws it: each answer's consequence beside it and
        # in its title (TD-3269)
        "- [ ] decide {today} (n/a) — **A fixture choice with what each leads to.** Which way? Context: none."
        " Due: {today}. Answers: Back to Build — a session takes it back to this stage | Something else: <what> — a"
        " session takes your words back to the stage that asked.",
        "",
    ]
)
LEDGER = """# Technical debt

| ID | Summary | Priority | Status |
|---|---|---|---|
| TD-001 | A fixture entry | Medium | Open |
| TD-002 | A fixture entry for you | Low | Open |
| TD-003 | A fixture entry that waits on an event | Low | Open |
| TD-004 | A fixture entry held for the person | Low | Open |

## TD-001: A fixture entry

**Priority:** Medium
**Type:** debt
**Added:** 2026-10-01
**Owner:** grinder
**Kind:** build
**Status:** Open
**Location:** nowhere

**Why:** the scratch home's ledger has entries, so the Repo page has something to draw.

**Done when:** never.

## TD-002: A fixture entry for you

**Priority:** Low
**Type:** debt
**Added:** 2026-10-07
**Owner:** paul
**Kind:** decision
**Status:** Open
**Location:** nowhere

**Why:** an entry that waits on the person, so the Inbox's *Later* section has a ledger row (TD-368, TD-565).

**Fix:** nothing to fix; its Why and Fix are the row's *details*.

**Answers:** Keep it (default) | Drop it.

**Done when:** never.

## TD-003: A fixture entry that waits on an event

**Priority:** Low
**Type:** debt
**Added:** 2026-11-05
**Owner:** grinder
**Kind:** build
**Status:** Open
**Blocked by:** event (fixture-event)
**Location:** nowhere

**Why:** an entry that waits on an event gate, so the Repo page draws its waits mark (TD-1395).

**Event (fixture-event):** the fixture's event happens
check: pr-merged o/fixture#1

**Done when:** never.

## TD-004: A fixture entry held for the person

**Priority:** Low
**Type:** debt
**Added:** 2026-11-16
**Owner:** grinder
**Kind:** build
**Status:** Open
**Blocked by:** decision (paul)
**Location:** nowhere

**Why:** an entry the person's hold keeps out of the lanes, so a row draws **Lift the hold** and an `ask --lift`
about it has a gate to lift (TD-1831, TD-1833).

**Ask:** May the fixture entry go ahead?

**Done when:** never.
"""


# `--team-claims` (§4.5 *Widths*, TD-3265): a team whose claims are as wide as the live ones — holders named
# `build-td-NNNN` and `design-td-NNNN`, a `designer` chip and a PR with its state — each on an entry with a title
CLAIMS = (  # (holder, role, entry, its title, its PR)
    ("design-td-3253", "designer", "TD-3253", "The Inbox paints a little over a second after the bar", None),
    ("build-td-3230", "grinder", "TD-3230", "A team's flow pick saves in place and says what it changed", 6083),
    ("build-td-3171", "grinder", "TD-3171", "Every page read live at the narrow end of each shape", 6090),
)
CLAIM_TEAM = "ao-grind"


def claims_ledger(ledger: str) -> str:
    """The fixture ledger with an entry for each of `CLAIMS`, so each row of the team's facet has its title."""
    last = "| TD-004 | A fixture entry held for the person | Low | Open |\n"
    rows = "".join(f"| {ref} | {title} | Medium | Open |\n" for _, _, ref, title, _ in CLAIMS)
    entry = (
        "\n## {ref}: {title}\n\n**Priority:** Medium\n**Type:** debt\n**Added:** 2026-12-14\n**Owner:** grinder\n"
        "**Kind:** build\n**Status:** Open\n**Location:** nowhere\n\n**Why:** a claim of the fixture team's.\n\n"
        "**Done when:** never.\n"
    )
    assert ledger.count(last) == 1, "the fixture ledger's table still ends at TD-004"
    entries = "".join(entry.format(ref=ref, title=title) for _, _, ref, title, _ in CLAIMS)
    return ledger.replace(last, last + rows) + entries


def write_claim_prs(home: Path, repo: Path) -> None:
    """The fixture repo's kept PR reading, before the host agent starts: each of `CLAIMS`' PRs merged. The repo has no
    origin, so the tick's PR read fails and keeps what it had (`prs` with its `error`), and a claim's PR reads
    *merged*."""
    import json

    recent = [
        {"number": pr, "title": title, "url": "", "state": "merged", "branch": holder, "head": "", "base": "main",
         "author": "look", "draft": False, "created": None, "closed": None}
        for holder, _, _, title, pr in CLAIMS if pr
    ]  # fmt: skip
    reading = {str(repo): {"name": repo.name, "root": str(repo), "prs": {"open": [], "recent": recent}}}
    (home / "repos.json").write_text(json.dumps(reading), encoding="utf-8")


def start_claims(call_sync, repo: Path) -> None:
    """`CLAIMS`' holders: a shell session each, of the team `CLAIM_TEAM` in its role, holding its entry and PR and
    saying what it is doing, so the team's card draws its three facets side by side as a live one does."""
    for holder, role, ref, _, pr in CLAIMS:
        sid = call_sync(
            "create", name=holder, dir=str(repo), repo=str(repo), adapter="shell", team=CLAIM_TEAM, role=role
        )["id"]
        call_sync("progress", id=sid, ref=ref, status="claimed", pr=pr)
        call_sync("doing", caller=sid, id=sid, text=f"{ref}: running the suite, then the precheck")  # the facet Doing


def long_ledger(n: int, ledger: str = LEDGER, waiting: int = 0) -> str:
    """`--long-queue N` (§4.5 screen 12 *Up next*: *Only what is shown*, TD-3246): the fixture ledger with `N` more open
    build entries, `TD-100` on, so the Queue's Up next runs past its first thirty cards and draws its stubs and the
    *+n more up next* line. `--long-waiting N` (screen 12 *Waiting*: *Only what is shown*, TD-3330): `N` more, `TD-500`
    on, each waiting on an event, so Waiting runs past its first ten cards."""
    ids = [*range(100, 100 + n), *range(500, 500 + waiting)]
    title = "A fixture entry of a long {}, number {}, its title as long as the live ones run"
    group = lambda i: "Waiting" if i >= 500 else "Up next"  # noqa: E731
    rows = "".join(
        f"| TD-{i} | {title.format(group(i), i)} | {('High', 'Medium', 'Low')[i % 3]} | Open |\n" for i in ids
    )
    secs = "".join(
        f"\n## TD-{i}: {title.format(group(i), i)}\n\n**Priority:** {('High', 'Medium', 'Low')[i % 3]}\n"
        "**Type:** debt\n**Added:** 2026-12-01\n**Owner:** grinder\n**Kind:** build\n**Status:** Open\n"
        + ("**Blocked by:** event (fixture-event)\n" if i >= 500 else "")
        + f"**Location:** nowhere\n\n**Why:** one of many, so {group(i)} is longer than its first cards.\n\n"
        "**Done when:** never.\n"
        for i in ids
    )
    head, sep, rest = ledger.partition("| TD-004 | A fixture entry held for the person | Low | Open |\n")
    return head + sep + rows + rest + secs


def long_completed(n: int, today: str) -> dict[str, str]:
    """`--long-completed N` (§4.5 screen 12 *Recently completed*: *Only the window's newest thirty lines are sent*,
    TD-3331): `N` archived entries, `TD-800` on, each resolved today, as files of a split ledger's `archive/`, so the
    Queue's day window runs past its newest thirty lines and draws its stubs and the *+n more completed* line."""
    title = "A fixture entry closed today, number {}, its title as long as the live ones run"
    return {
        f"archive/TD-{i}.md": f"## TD-{i}: {title.format(i)}\n\n**Priority:** {('High', 'Medium', 'Low')[i % 3]}\n"
        "**Type:** debt\n**Added:** 2026-12-01\n**Owner:** grinder\n**Kind:** build\n**Status:** Resolved\n"
        f"**Resolved:** {today} (look, #{9000 + i}) — built: one of many closed today.\n**Location:** nowhere\n\n"
        "**Why:** one of many, so the day window is longer than its newest lines.\n\n**Done when:** never.\n"
        for i in range(800, 800 + n)
    }


# `--long-card` (TD-3699): TD-003's event in several hundred characters, one word of them unbreakable, so its Queue
# card's why line runs long; and a look about it with a screenshot wider than any window
LONG_EVENT = (
    "the fixture's event happens, which is written out at a length no card's line has room for, with the path "
    + "docs/a/path/that/never/breaks/" * 6
    + "file.md and then more words, "
    + "so that the line must wrap inside its card. " * 4
)
LONG_SHOT = "docs/mockups/reviews/look-wide.png"
SHORT_EVENT = "**Event (fixture-event):** the fixture's event happens\n"


def long_event(ledger: str) -> str:
    """The fixture ledger with TD-003's event as `LONG_EVENT`."""
    assert ledger.count(SHORT_EVENT) == 1, "TD-003's event line is still the fixture's"
    return ledger.replace(SHORT_EVENT, f"**Event (fixture-event):** {LONG_EVENT}\n")


def wide_png(width: int = 1600, height: int = 500) -> bytes:
    """A plain grey PNG, `width` by `height`."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    rows = (b"\x00" + b"\x80" * width) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def send_look(call_sync, repo: Path) -> None:
    """A shell session of the fixture repo asks the person about TD-003 with `LONG_SHOT`, which the repo's
    `origin/main` holds (`write_fixtures`)."""
    sid = call_sync("create", name="look-asker", dir=str(repo), repo=str(repo), adapter="shell")["id"]
    call_sync(
        "msg", caller=sid, to=["person"], kind="ask", about="TD-003", text="Does the fixture page read right?",
        answers=["Works", "Not right: <what>"], shots=[LONG_SHOT],
    )  # fmt: skip


def refuse_live(home: Path) -> str | None:
    """Why `home` may not be a scratch home, or None. The live home and anything under it are refused."""
    h, live = home.expanduser().resolve(), LIVE_HOME.resolve()
    if h == live or live in h.parents:
        return f"{home} is the live shiftlead home (or under it): a scratch home never is"
    if len(str(h / "agent.sock")) > 100:
        return (
            f"{home} is too long a path for a unix socket; use a short one "
            "(the default is under $SHIFTLEAD_SCRATCH, else /tmp)"
        )
    return None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def child_env(home: Path, sock: str) -> dict[str, str]:
    env = dict(os.environ)
    for k in ("SHIFTLEAD_SESSION", "TMUX", "TMUX_PANE"):  # nobody's session, inside nobody's pane
        env.pop(k, None)
    env.update(
        SHIFTLEAD_HOME=str(home),
        SHIFTLEAD_TMUX_SOCKET=sock,
        CLAUDE_CONFIG_DIR=str(home / "claude"),  # never this machine's live Claude registry
        AGENT_CADENCE_REG_DIR=str(home),  # the board reader's roster is the home's `repos.txt`, never the person's
        PYTHONPATH=os.pathsep.join([str(SRC), *filter(None, [env.get("PYTHONPATH")])]),
    )
    return env


# two stages' questions with a detail block whose **Context:** nests **In full:** (§4.5 screen 12 *An item's shape*,
# TD-3415): one a session wrote, on TD-001's card, and the home's own fallback, on TD-002's
STAGE_QUESTIONS = """- [ ] decide {today} (session `look` on look) — **Build found the change already on main: archive the entry?** \
Context: TD-001. Due: {today}. Answers: Archive the entry — a session archives it and closes its pull request | \
Build it anyway — a session takes it back to Build.
  - **Context:** Build ended as not needed: the fixture change is already on main, by #12.
    - First read, {today}: the reader found nothing left to build.
    - Still open: whether the archive wants a note.
    - **In full:** Not needed. The entry asks for a fixture change that #12 already made, on main since this \
morning; its tests hold each line of the Done when.
      What the session read, in order:
      - the entry and its design section;
      - main's head, where the change stands;
      - the tests, which pass.
      Nothing is left to build, so the entry can be archived; its pull request had no commits of its own.
  - **Recommended:** Archive the entry: nothing is left to build.
- [ ] decide {today} (n/a) — **Build ended as not needed, what next?** Context: TD-002. Due: {today}. \
Answers: Archive the entry — a session archives it | Build it anyway — a session takes it back to Build.
  - **Context:** No session wrote this question: the home did, from its own record.
    - Build, {today}
    - **In full:** not needed: the session ended its stage with no words the home could read.
  - **Recommended:** None: no session has weighed the answers.
"""


def long_board_lines(n: int, today: str) -> str:
    """`n` more due board lines and, with any, three not yet due, none naming an entry, so the Repo page's Waiting on
    you runs past its first ten rows and its *not shown* fold holds lines (TD-3362)."""
    due = [
        f"- [ ] act {today} (session `look` on look) — **Fixture board line {i}.** Do a thing. Due: {today}."
        for i in range(n)
    ]
    later = [
        f"- [ ] watch {today} (session `look` on look) — **Fixture later line {i}.** Due: 2099-0{i + 1}-01."
        for i in range(3)
    ]
    return "".join("\n" + line for line in [*due, *later]) if n else ""


# `--not-clear` (TD-3455): the question asking TD-004's gate, already marked Not clear, so it keeps its answers under
# *decided: Not clear…* while it is rewritten (§4.5 screen 6, §4.4 *Decide*)
NOT_CLEAR_LINE = (
    "\n- [ ] decide {today} (session `look` on look) — **May the fixture entry go ahead?** Say which. Context: TD-004"
    " decision (paul). Due: {today}. Answers: Go (default) — a session builds it next | Not yet — it waits 30 days |"
    " Something else: <what> — a session takes your words back to the stage that asked. Lifts: Go | Something else:"
    " <what>. Decided: Not clear: rewrite this line — the person could not follow it. ({today})."
)


def write_fixtures(
    home: Path,
    v2: bool = False,
    scratch_root: Path | None = None,
    claims: bool = False,
    long_queue: int = 0,
    long_waiting: int = 0,
    long_done: int = 0,
    long_board: int = 0,
    not_clear: bool = False,
    stage_questions: bool = False,
    long_card: bool = False,
    moved: bool = False,
) -> Path:
    """The home's files and the fixture repo; returns the repo's path. `v2`: its ledger is a directory of one
    file per entry, `docs/ledger/`, split from the same fixture by `ledgerboard.split()` (§4.4 *Either layout*).
    `scratch_root`: the fixture sessions' (`sessions_root`), else `<home>/s`. `claims`: the ledger holds `CLAIMS`'
    entries too. `long_queue`, `long_waiting`: that many more open entries, in Up next and Waiting (`long_ledger`).
    `long_done`: that many archived entries resolved today, in a `v2` ledger's archive (`long_completed`).
    `long_board`: that many more due board lines and three not yet due, covering no entry (`long_board`).
    `not_clear`: TD-004's question on the board, marked Not clear (`NOT_CLEAR_LINE`).
    `stage_questions`: the board holds `STAGE_QUESTIONS` too. `long_card`: TD-003's event is `LONG_EVENT` and the
    repo's `origin/main` holds `LONG_SHOT`. `moved`: the long-named repo's ledger is a moved one (`moved_ledger`)."""
    repo = home / "repo"
    (repo / "docs").mkdir(parents=True)
    today = time.strftime("%Y-%m-%d")
    sys.path.insert(0, str(SRC))
    from sessionorc import cadence
    from sessionorc import ledgerboard as lb

    # a v3 board (ledgerboard v3.0, TD-1881): the fixture's v2 text split as `board.py split` leaves it — the
    # directory `docs/user_attention/` and the stub naming it
    for rel, text in lb.split_board(
        BOARD.format(today=today).rstrip("\n")
        + (NOT_CLEAR_LINE.format(today=today) if not_clear else "")
        + ("\n" + STAGE_QUESTIONS.format(today=today).rstrip("\n") if stage_questions else "")
        + long_board_lines(long_board, today)
        + "\n",
        "",
    ).items():
        (repo / "docs" / "user_attention" / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / "docs" / "user_attention" / rel).write_text(text, encoding="utf-8")
    stub = lb.board_stub("User attention", "user_attention")
    (repo / "docs" / "user_attention.md").write_text(stub, encoding="utf-8")

    ledger = claims_ledger(LEDGER) if claims else LEDGER
    if long_card:
        ledger = long_event(ledger)
        (repo / LONG_SHOT).parent.mkdir(parents=True, exist_ok=True)
        (repo / LONG_SHOT).write_bytes(wide_png())
    if long_queue or long_waiting:
        ledger = long_ledger(long_queue, ledger, long_waiting)
    if v2:
        for rel, text in {**lb.split(ledger, ""), **long_completed(long_done, today)}.items():
            (repo / "docs" / "ledger" / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / "docs" / "ledger" / rel).write_text(text, encoding="utf-8")
    else:
        (repo / "docs" / "technical_debt.md").write_text(ledger, encoding="utf-8")
    # the Inbox runs the board reader a registered repo carries. This checkout pins agent-cadence (TD-129) and
    # carries no copies, so the fixture repo is a synced one made from the pinned tree's files

    tree, why = cadence.tree(ROOT)
    if tree is None:
        raise SystemExit(f"look_home: agent-cadence's pinned tree did not resolve: {why}")
    source, ref = cadence.pin(ROOT)
    (repo / "scripts").mkdir()
    shutil.copy2(tree / "scripts" / "nudge_user_attention.py", repo / "scripts" / "nudge_user_attention.py")
    # the reader imports the package (TD-1330); file by file, since the pinned tree is read-only and a copied
    # directory's mode would keep the home from being removed
    (repo / "scripts" / "ledgerboard").mkdir()
    for f in (tree / "scripts" / "ledgerboard").glob("*.py"):
        (repo / "scripts" / "ledgerboard" / f.name).write_bytes(f.read_bytes())
    shutil.copy2(tree / "scripts" / "entry_id.py", repo / "scripts" / "entry_id.py")  # the reader imports it
    # served (design §5 *The seams*, TD-1011): a lock at the pinned commit, and the pinned tree's gate
    lock = f"source: {source}\ncommit: {ref[:7]}\nfiles_commit: {ref}\n"
    (repo / "docs" / "cadence-sync.lock").write_text(lock, encoding="utf-8")
    shutil.copy2(tree / "scripts" / "check_cadence.py", repo / "scripts" / "check_cadence.py")
    # its twin with the long name: the same served repo, a ledger of one entry and an empty board
    long = home / LONG_REPO
    shutil.copytree(repo, long, ignore=shutil.ignore_patterns("user_attention", "ledger", "technical_debt.md"))
    for rel, text in lb.split_board(BOARD.split("- [ ] act")[0].format(today=today), "").items():
        (long / "docs" / "user_attention" / rel).parent.mkdir(parents=True, exist_ok=True)
        (long / "docs" / "user_attention" / rel).write_text(text, encoding="utf-8")
    led = moved_ledger(datetime.now(UTC).date()) if moved else LONG_LEDGER
    (long / "docs" / "technical_debt.md").write_text(led, encoding="utf-8")
    for r in (repo, long):
        git = ["git", "-C", str(r), "-c", "user.name=look", "-c", "user.email=look@localhost"]
        subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "fixture"], check=True)
        if long_card and r == repo:  # no remote: the ref is what a look's screenshot is read from
            subprocess.run([*git, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    (home / "repos.txt").write_text(f"{repo}\n{long}\n", encoding="utf-8")
    # the sessions' scratch under the home, beside its `claude/`: the default `/tmp` would hold the home's
    # `claude/projects`, a transcript store the host agent refuses a `scratch_root` to hold (§4.6, TD-1945)
    (home / "hosts.yml").write_text(
        f"local:\n  name: look\n  vscode_host: look\n  repos_registry: {home / 'repos.txt'}\n"
        f"  scratch_root: {scratch_root or home / 's'}\n"
        "  copies_root: ''\n",  # a fixture session's copies stay in its scratch: nothing of a look home on /var/tmp
        encoding="utf-8",
    )
    (home / "claude").mkdir()
    return repo


def write_homes(home: Path, repo: Path) -> None:
    """`--homes` (§4.4c *On the pages*, TD-3960): the fixture repo gets a bare origin whose `shiftlead/state` names two
    other homes, one heard from 12 minutes ago and one silent for two days that does the shared work, each with a team
    and an entry it holds, and this home a team on the repo, not started, so the Repo page draws its band of homes."""
    import json

    from sessionorc import settings as settings_mod
    from shiftlead.stagerecord import StageStore, new_record

    origin = home / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(origin)], check=True)
    subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", "main"], check=True)
    store = StageStore(repo)
    store.ensure_branch()
    now = datetime.now(UTC)

    def at(ago: timedelta) -> str:
        return (now - ago).strftime("%Y-%m-%dT%H:%M:%SZ")

    def file(name: str, team: str, seen: timedelta) -> str:
        teams = {team: {"started": at(timedelta(days=3))}}
        return json.dumps({"format": 1, "name": name, "teams": teams, "login": "look", "seen": at(seen)})

    store.write(
        {
            "homes/aaaaaaaa.json": file("laptop", "night", timedelta(minutes=12)),
            "homes/bbbbbbbb.json": file("old-desktop", "docs", timedelta(days=2)),
            "shared.json": json.dumps({"home": "bbbbbbbb", "at": at(timedelta(days=3)), "by": "start"}),
        },
        "look: two other homes",
    )
    store.put_entry({**new_record("TD-001", "build", "build", team="night"), "holder": "x"}, "look")
    store.put_entry(new_record("TD-003", "build", "build", team="docs"), "look")
    team = {"repo": repo.name, "flow": "build", "logins": ["claude:a"]}
    was = os.environ.get("SHIFTLEAD_HOME")
    os.environ["SHIFTLEAD_HOME"] = str(home)
    try:
        settings_mod.save({**settings_mod.load(), "cut_over": "2026-12-01", "teams": {"docs": team}})
    finally:
        if was is None:
            del os.environ["SHIFTLEAD_HOME"]
        else:
            os.environ["SHIFTLEAD_HOME"] = was


def write_room_wait(home: Path) -> None:
    """`--room-wait` (§4.9 *What waits is said*, TD-2887): `scale.live` 2 on the look host, so the fixture sessions
    fill it and the New session form says so, and a wait for room 20 minutes old in the home's `host` record, two
    repos' refs held 5 minutes ago, so the Inbox has its *Waiting for room* row."""
    import json
    from datetime import UTC, datetime, timedelta

    (home / "settings.yml").write_text("scale:\n  live:\n    look: 2\n", encoding="utf-8")
    now = datetime.now(UTC).replace(microsecond=0)
    z = lambda t: t.isoformat().replace("+00:00", "Z")  # noqa: E731
    since, held = z(now - timedelta(minutes=20)), z(now - timedelta(minutes=5))
    refs = lambda *pairs: {r: {"scope": s, "held": held} for r, s in pairs}  # noqa: E731
    wait = {
        "since": since,
        "last": held,
        "room": {"host": "look", "why": "full", "live": 3, "cap": 2, "share_free": 0.41},
        "repos": {
            "look-repo": {"returned": held, "refs": refs(("TD-5", "team:core"), ("audit:core/nightly", "audits:core"))},
            "samscrape": {"returned": held, "refs": refs(("TD-5", "team:scrape"), ("TD-8", "team:scrape"))},
        },
    }
    (home / "host.json").write_text(json.dumps({"teams": {}, "room_waits": {"look": wait}}), encoding="utf-8")


def write_folded_note(home: Path) -> None:
    """`--folded-note` (§4.10 *The person inbox sheds its own*, rule 2, TD-2640): the person inbox holds one `system`
    note the home folded three times, the first 2h 5m ago, and one it told once, so the Inbox's FYI draws a row with
    *· 3 times since 2h 5m* after its age beside one without."""
    import json
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC).replace(microsecond=0)
    z = lambda t: t.isoformat().replace("+00:00", "Z")  # noqa: E731
    base = {"from": "system", "to": ["person"], "kind": "note", "team": "core"}
    refused = "The home cannot move TD-5 (team core): its reconcile (merged) step was refused on every pass"
    entries = [
        {**base, "id": "m-look00000001", "at": z(now - timedelta(minutes=40)), "fold": "flow-check:core",
         "text": "Team core's flow stopped passing its check, so the team keeps running its last good copy.\n"
         "- flow build is not found", "subject": "Team core's flow stopped passing its check"},
        {**base, "id": "m-look00000002", "at": z(now - timedelta(minutes=3)), "fold": "refused:core:TD-5",
         "folds": 3, "first_at": z(now - timedelta(hours=2, minutes=5)),
         "text": f"{refused} since {now - timedelta(hours=2, minutes=5):%Y-%m-%d %H:%M} UTC.\n"
         "- the ledger refused the archive", "subject": "The home cannot move TD-5 (team core)"},
    ]  # fmt: skip
    (home / "person_inbox.json").write_text(json.dumps({"entries": entries}), encoding="utf-8")


def write_notes(home: Path) -> None:
    """`--notes` (§4.5d *Notes*, TD-3903): the person inbox holds a row for each section of the Notes page that mail
    makes: a session's note, a question carrying its outcome, one still waiting for it, an answer given for the person,
    a `system` note and a lapsed `steer`."""
    import json
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC).replace(microsecond=0)
    z = lambda ago: (now - ago).isoformat().replace("+00:00", "Z")  # noqa: E731
    mine = {"to": ["person"], "team": "core"}
    asked = {**mine, "from": "grinder-1", "kind": "ask", "closed_reason": "replied", "closed_by": "m-notes0000r"}
    entries = [
        {**mine, "id": "m-notes000001", "from": "grinder-1", "kind": "note", "at": z(timedelta(hours=1)),
         "text": "The fixture build is done; nothing waits on you."},
        {**asked, "id": "m-notes000002", "at": z(timedelta(days=3)), "closed_at": z(timedelta(days=3)),
         "text": "Should the fixture be merged as it stands?", "answer_words": "Merge it",
         "outcome": {"state": "done", "text": "merged as #261", "at": z(timedelta(minutes=20)), "by": "m-notes000003"}},
        {**mine, "id": "m-notes000003", "from": "grinder-1", "kind": "note", "at": z(timedelta(minutes=20)),
         "text": "merged as #261"},
        {**asked, "id": "m-notes000004", "at": z(timedelta(hours=5)), "closed_at": z(timedelta(hours=4)),
         "text": "Which of the two names should the page use?", "answer_words": "Notes"},
        {**mine, "id": "m-notes000005", "from": "techlead-1", "kind": "note", "at": z(timedelta(hours=2)),
         "text": "Use the temporary directory.",
         "answered": {"asker": "grinder-1", "question": "Where does the scratch file go?",
                      "answerer": "techlead-1", "source": "AGENTS.md, Stack and conventions"}},
        {**mine, "id": "m-notes000006", "from": "system", "kind": "note", "at": z(timedelta(minutes=40)),
         "text": "Team core's flow stopped passing its check.", "subject": "Team core's flow stopped passing"},
        {**mine, "id": "m-notes000007", "from": "grinder-1", "kind": "steer", "at": z(timedelta(hours=8)),
         "text": "I will rename the fixture unless you say not to.", "default": "Rename it",
         "closed_reason": "lapsed", "closed_at": z(timedelta(hours=1))},
    ]  # fmt: skip
    (home / "person_inbox.json").write_text(json.dumps({"entries": entries}), encoding="utf-8")


def write_director(home: Path) -> None:
    """`--director` (§4.5a *Settings page*, TD-3268): the home's `org.yml` defines the director seat, as `director: {}`,
    so the Settings page draws its Director section, its rail entry and its section chip."""
    (home / "org.yml").write_text("director: {}\n", encoding="utf-8")


def write_wide_spend(home: Path) -> None:
    """`--wide-spend` (§4.5 screen 13, TD-3264): the seat ledger holds 31 days of one grinder of `ao-grind`, each day
    weighed at about $317 with 11.7M tokens unweighed, so a day's figure is as wide as the live ones
    (*≈$317 + 11.7M tok unweighed*) and the Spend chart's 30 bars are drawn with them."""
    import json
    from datetime import date, timedelta

    today = date.today()
    row = lambda i: {  # noqa: E731
        "name": "grinder-ao-1", "role": "grinder", "team": "ao-grind", "repo": LONG_REPO, "metered": False,
        "models": {
            "claude-opus": {"input": 1000, "output": 2_000_000, "cache_read": 1_000_000_000, "cache_write": 3_000_000,
                            "turns": 400, "figure": 317.0 - i, "past_200k": 0, "past_300k": 0, "unweighed": 0,
                            "subagent": 0},
            "unpriced-model": {"input": 11_000_000, "output": 700_000, "cache_read": 0, "cache_write": 0, "turns": 20,
                               "figure": 0.0, "past_200k": 0, "past_300k": 0, "unweighed": 20, "subagent": 0},
        },
        "refs": {"between": {"figure": 317.0 - i, "turns": 420}},
    }  # fmt: skip
    days = {(today - timedelta(days=i)).isoformat(): {"look-grinder": row(i)} for i in range(31)}
    began = (today - timedelta(days=30)).isoformat()
    (home / "seat_spend.json").write_text(json.dumps({"began": began, "days": days, "refs": {}, "hosts": {}}))


GREEN_ENV = "LOOK_GREEN_PROMOTE"
LATER_GREEN_S = 45  # an accepted green press: the later green commit offered this long after


def green_readings(repo: str) -> dict[str, dict]:
    """`--green-promote` (TD-2406): two promote readings carrying `green` (§6 *The newest green commit*) — the fixture
    repo's, `auto` off and main's head prechecking, and a second repo's under `auto` with its checks pending — so the
    Inbox promote row and the Queue's promote line draw **Promote `<sha7>`**."""
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    ago = lambda m: (now - timedelta(minutes=m)).isoformat()  # noqa: E731
    main, live, green = "c0ffee1" + "0" * 33, "dec0de1" + "0" * 33, "a11ce51" + "0" * 33
    pending = [{"sha": main, "subject": "TD-9: the newest merge"}, {"sha": "b" * 40, "subject": "TD-8: a merge"},
               {"sha": green, "subject": "TD-7: the fix you want live"}]  # fmt: skip
    base = {"live": live, "main": main, "ahead": 3, "pending": pending, "moved": ago(12), "unmet": None}
    g = {"sha": green, "subject": "TD-7: the fix you want live", "at": ago(25), "behind": 2}
    return {
        repo: {**base, "checks": "pending", "prechecking": main, "auto": False, "green": g},
        "zz-other": {**base, "checks": "pending", "auto": True, "acts": {"settles_in": 900}, "green": g},
    }


def _green_fixture(HostAgent) -> None:  # noqa: N803 — the class, patched in the child alone
    """The agent child's promote reading under `--green-promote`: the fixture readings every pass, and the green press
    answered at once — started on the fixture repo, so its reading drops `green` and shows the run in flight; refused on
    the second in §6's words, so a refusal is drawn in place; 45 s after an accepted press the run ends and a later
    commit is offered, so a second green commit after a press can be read."""
    repo = os.environ[GREEN_ENV]
    readings = green_readings(repo)

    async def refresh(self) -> None:
        for name, r in readings.items():
            self._promotes.setdefault(name, dict(r))
        self._promotes_read = True

    async def press(self, repo: str = "", sha: str = "", back: bool = False, green: bool = False, caller=None):
        from sessionorc.agent_common import RpcError

        name = Path(repo).name if repo else ""
        r = self._promotes.get(name)
        if not green or r is None:
            raise RpcError(f"promote {name} refused — a look home presses nothing but Promote <sha7>")
        if name != os.environ[GREEN_ENV]:
            raise RpcError(f"promote {name} --green refused — {sha[:7]} is not ahead of live")
        from datetime import UTC, datetime

        at = datetime.now(UTC).isoformat()
        r["inflight"] = {"sha": sha, "at": at, "by": "person", "log": "/dev/null", "green": True}
        r["green"] = None

        def later() -> None:  # the run ends and a later commit passes (§6's case: merges outpacing the precheck)
            r["inflight"], r["live"] = None, sha
            r["green"] = {"sha": "b0b0b0b" + "0" * 33, "subject": "TD-10: a later fix", "at": at, "behind": 1}

        import asyncio

        asyncio.get_running_loop().call_later(LATER_GREEN_S, later)
        return {"repo": name, "sha": sha, "kind": "promote", "from": r["live"], "started": at, "log": "/dev/null",
                "checks": "green", "checks_why": None, "green": True, "behind": 2}  # fmt: skip

    HostAgent._refresh_promotes = refresh
    HostAgent.rpc_promote = press


EXPLAINED_ENV = "AO_LOOK_EXPLAINED"
# the words of `--explained` (design §4.9i *The card*), of the moved repo's first question
EXPLAINED_WORDS = {
    "about": "The export still writes two columns that nothing in this repo reads. Dropping them makes the file "
    "smaller, and you asked for smaller files.",
    "matters": "A script of yours outside the repo may read them, and would break without a word the first night "
    "after the change.",
    "weigh": ["A column dropped by mistake costs little to add back."],
    "recommend": "Go",
    "because": "Keeping them costs nothing, and nothing here can tell who reads them.",
    "wait": "Nothing else waits on this.",
}


def _explained_fixture(HostAgent) -> None:  # noqa: N803 — the class, patched in the child alone
    """`--explained` (TD-4168): the stage pass's answer on the moved repo — words on TD-001's question, and on the
    design's (TD-005) a session still writing them, whose words arrive once `<home>/explained-arrive` exists."""
    mark = HostAgent._mark_explained

    def patched(self, root: str, reading: dict) -> None:
        if Path(root).name == LONG_REPO:
            digests = {
                e.get("id"): e.get("question_digest") for e in (reading.get("ledger") or {}).get("entries") or ()
            }
            arrived = (Path(os.environ["SHIFTLEAD_HOME"]) / "explained-arrive").exists()
            self._explained[LONG_REPO] = {
                "TD-001": {"question": digests.get("TD-001"), "words": EXPLAINED_WORDS, "pr": 7023},
                "TD-005": {"question": digests.get("TD-005"), "words": EXPLAINED_WORDS if arrived else None, "pr": None},
            }
        mark(self, root, reading)

    HostAgent._mark_explained = patched


async def _agent(sock: str) -> None:
    from sessionorc import adapters
    from sessionorc.agent import HostAgent, serve_until_signal
    from sessionorc.tmux import Tmux

    adapters.load_all()
    if os.environ.get(GREEN_ENV):
        _green_fixture(HostAgent)
    if os.environ.get(EXPLAINED_ENV):
        _explained_fixture(HostAgent)
    await serve_until_signal(HostAgent(tmux=Tmux(socket_name=sock)))


def run_agent(sock: str) -> int:
    """`--agent <socket>`: the child that is the host agent (the env names the home)."""
    asyncio.run(_agent(sock))
    return 0


def wait_for(cond, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def stop(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def session_members(sids: set[int]) -> list[int]:
    """The running processes of these terminal sessions, read from `/proc` by session id and never by name."""
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        with contextlib.suppress(OSError, IndexError, ValueError):
            fields = Path(f"/proc/{entry}/stat").read_text().rsplit(")", 1)[1].split()
            if fields[0] != "Z" and int(fields[3]) in sids:
                found.append(int(entry))
    return found


def end_server(sock: str, grace: float = 3.0) -> None:
    """End a private tmux server and everything its panes run (TD-2102). `kill-server` only hangs up on a pane, so a
    tool that ignores SIGHUP would outlive it: each pane's process leads its own session, and whatever is left of those
    sessions after `grace` seconds is killed. A process that left its session on purpose is out of reach."""
    sids: set[int] = set()
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        panes = subprocess.run(
            ["tmux", "-L", sock, "list-panes", "-a", "-F", "#{pane_pid}"], capture_output=True, text=True, timeout=5
        )
        sids = {int(line) for line in panes.stdout.split() if line.isdigit() and int(line) > 1}
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True, timeout=5)
    if sids and not wait_for(lambda: not session_members(sids), grace):
        for pid in session_members(sids):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        wait_for(lambda: not session_members(sids), 2.0)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(f"/tmp/tmux-{os.getuid()}/{sock}")


def scratch_home(prefix: str) -> Path:
    """A new scratch home under this run's `$SHIFTLEAD_SCRATCH/copies/` where it has one, a link to its twin on disk
    (design §4.6 *A seat's copies lie on disk*, TD-2626), else under `$SHIFTLEAD_SCRATCH`, else `/tmp`."""
    scratch = os.environ.get("SHIFTLEAD_SCRATCH")
    copies = os.path.join(scratch, "copies") if scratch else ""
    # `agent.sock` within `refuse_live`'s 100 bytes: mkdtemp adds `/`, the prefix and 8 characters
    fits = len(os.fsencode(copies)) + 1 + len(prefix) + 8 + len("/agent.sock") <= 100
    if copies and fits and os.path.isdir(copies):
        return Path(tempfile.mkdtemp(prefix=prefix, dir=copies))
    return Path(tempfile.mkdtemp(prefix=prefix, dir=scratch or "/tmp"))


SCRATCH_ROOT_MAX = 48  # bytes: the host agent refuses a longer `scratch_root` (design §4.6)


def sessions_root(home: Path) -> Path | None:
    """The fixture sessions' `scratch_root`: None for `<home>/s`, where it fits the 48 bytes; else a short directory
    of its own under `$SHIFTLEAD_SCRATCH`, else `/tmp`, which the caller removes with the home (a home under
    `copies/` is too long a path for it)."""
    if len(os.fsencode(str(home / "s"))) <= SCRATCH_ROOT_MAX:
        return None
    return Path(tempfile.mkdtemp(prefix="aols-", dir=os.environ.get("SHIFTLEAD_SCRATCH") or "/tmp"))


def remove_home(home: Path, quiet: float = 1.0, limit: float = 6.0, step: float = 0.2) -> None:
    """Remove the scratch home, and again while anything writes into it, until it stays gone for `quiet`
    seconds or `limit` passes (TD-311). A tool killed with the tmux server still runs its exit hooks,
    which append to `<home>/events/` after the first removal, and that would leave the home behind."""
    deadline, gone_since = time.monotonic() + limit, None
    while True:
        if home.exists():
            shutil.rmtree(home, ignore_errors=True)
            gone_since = None
        now = time.monotonic()
        gone_since = gone_since if gone_since is not None else now
        if now - gone_since >= quiet or now >= deadline:
            return
        time.sleep(step)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="look_home.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=0, help="the UI's port (default: a free one)")
    ap.add_argument(
        "--home",
        type=Path,
        help="the scratch SHIFTLEAD_HOME, which must not exist (default: under $SHIFTLEAD_SCRATCH, else /tmp)",
    )
    ap.add_argument("--sessions", type=int, default=len(FIXTURE_SESSIONS) + 1, help="fixture shell sessions to start")
    ap.add_argument("--v2", action="store_true", help="the fixture repo's ledger is a v2 directory, docs/ledger/")
    ap.add_argument(
        "--moved",
        action="store_true",
        help="the long-named repo's ledger declares `Ledgerboard: 4`, with questions and steps of yours (TD-3595)",
    )
    ap.add_argument(
        "--explained",
        action="store_true",
        help="with --moved: its first question carries an explanation and its design's is being written (TD-4168)",
    )
    ap.add_argument(
        "--room-wait",
        action="store_true",
        help="the host full (`scale.live` 2) and a wait for room 20 minutes old (TD-2887)",
    )
    ap.add_argument(
        "--folded-note",
        action="store_true",
        help="the person inbox holds a `system` note folded three times, beside one told once (TD-2640)",
    )
    ap.add_argument(
        "--notes",
        action="store_true",
        help="the person inbox holds a row for each section of the Notes page that mail makes (TD-3903)",
    )
    ap.add_argument(
        "--wide-spend",
        action="store_true",
        help="the seat ledger holds 31 days of figures as wide as *≈$317 + 11.7M tok unweighed* (TD-3264)",
    )
    ap.add_argument(
        "--team-claims",
        action="store_true",
        help="a team of three holding claims as wide as the live ones: `build-td-NNNN` holders, a `designer` chip, "
        "a merged PR (TD-3265)",
    )
    ap.add_argument(
        "--director",
        action="store_true",
        help="the home's org.yml defines the director seat (`director: {}`), so Settings draws its Director section "
        "(TD-3268)",
    )
    ap.add_argument(
        "--long-queue",
        type=int,
        default=0,
        metavar="N",
        help="N more open entries in the fixture ledger, so Up next runs past its first thirty cards (TD-3246)",
    )
    ap.add_argument(
        "--long-waiting",
        type=int,
        default=0,
        metavar="N",
        help="N more open entries waiting on an event, so Waiting runs past its first ten cards (TD-3330)",
    )
    ap.add_argument(
        "--long-completed",
        type=int,
        default=0,
        metavar="N",
        help="with --v2: N archived entries resolved today, so Recently completed's day window runs past its newest "
        "thirty lines (TD-3331)",
    )
    ap.add_argument(
        "--green-promote",
        action="store_true",
        help="promote readings carrying `green` for the fixture repo and a second, so the Inbox row and the Queue's "
        "promote line draw Promote <sha7>; its press is answered at once, the second's refused; 45 s after an accepted "
        "press its run ends and a later commit b0b0b0b is offered (TD-2406)",
    )
    ap.add_argument(
        "--long-board",
        type=int,
        default=0,
        metavar="N",
        help="N more due board lines and three not yet due, so Waiting on you runs past its first ten rows (TD-3362)",
    )
    ap.add_argument(
        "--not-clear",
        action="store_true",
        help="TD-004's question on the board, marked Not clear: its answers kept under decided: Not clear… (TD-3455)",
    )
    ap.add_argument(
        "--stage-questions",
        action="store_true",
        help="two stages' questions on the board whose Context nests In full: a session's, on TD-001's card, and the "
        "home's fallback, on TD-002's (TD-3415)",
    )
    ap.add_argument("--homes", action="store_true", help="two other homes work the fixture repo (TD-3960)")
    ap.add_argument(
        "--long-card",
        action="store_true",
        help="TD-003's event is several hundred characters and a look about it carries a wide screenshot (TD-3699)",
    )
    ap.add_argument("--agent", metavar="SOCKET", help=argparse.SUPPRESS)  # the child's own mode
    args = ap.parse_args(argv)
    if args.agent:
        return run_agent(args.agent)

    if args.home is not None:
        if why := refuse_live(args.home):
            print(f"look_home: refused — {why}", file=sys.stderr)
            return 2
        if args.home.exists():
            print(f"look_home: refused — {args.home} exists; a scratch home is made fresh", file=sys.stderr)
            return 2
        home = args.home.expanduser().resolve()
        home.mkdir(parents=True)
    else:
        # the run's own scratch (§4.6, TD-1944) where it has one: at most 78 bytes,
        # so `agent.sock` at most 105 (AF_UNIX: 107)
        home = scratch_home("aolook-")
    sroot = sessions_root(home)
    sock = f"ao-look-{uuid.uuid4().hex[:8]}"
    port = args.port or free_port()
    env = child_env(home, sock)
    procs: list[subprocess.Popen] = []
    stopping = False

    def on_signal(signum, _frame):
        nonlocal stopping
        stopping = True

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, on_signal)
    try:
        repo = write_fixtures(
            home,
            v2=args.v2,
            moved=args.moved,
            scratch_root=sroot,
            claims=args.team_claims,
            long_queue=args.long_queue,
            long_waiting=args.long_waiting,
            long_done=args.long_completed,
            long_board=args.long_board,
            not_clear=args.not_clear,
            stage_questions=args.stage_questions,
            long_card=args.long_card,
        )
        if args.team_claims:
            write_claim_prs(home, repo)
        if args.homes:
            write_homes(home, Path(repo))
        if args.room_wait:
            write_room_wait(home)
        if args.folded_note:
            write_folded_note(home)
        if args.notes:
            write_notes(home)
        if args.wide_spend:
            write_wide_spend(home)
        if args.director:
            write_director(home)
        if args.explained:
            env[EXPLAINED_ENV] = "1"
        if args.green_promote:
            env[GREEN_ENV] = Path(repo).name
        agent = subprocess.Popen([sys.executable, __file__, "--agent", sock], env=env, cwd=ROOT)
        procs.append(agent)
        if not wait_for(lambda: stopping or (home / "agent.sock").exists() or agent.poll() is not None, 15):
            print("look_home: the host agent never opened its socket", file=sys.stderr)
            return 1
        if stopping:
            return 0
        if agent.poll() is not None:
            print(f"look_home: the host agent exited {agent.returncode}", file=sys.stderr)
            return 1
        os.environ.update({k: env[k] for k in SCRATCH_ENV})
        os.environ.pop("SHIFTLEAD_SESSION", None)
        sys.path.insert(0, str(SRC))
        from sessionorc.client import call_sync

        at = [(name, repo) for name in FIXTURE_SESSIONS] + [(LONG_SESSION, home / LONG_REPO)]
        for name, where in at[: max(0, args.sessions)]:
            if stopping:
                return 0
            call_sync("create", name=name, dir=str(where), adapter="shell")
        if args.team_claims and not stopping:
            start_claims(call_sync, repo)
        if args.long_card and not stopping:
            send_look(call_sync, repo)
        ui = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; from shiftlead.ui.app import main; sys.exit(main(sys.argv[1:]))",
                "--bind",
                "127.0.0.1",
                "--port",
                str(port),
                "--route-port",
                "0",  # a scratch home runs no route listener (design §4.5b): 8766 is the live UI's
            ],
            env=env,
            cwd=ROOT,
        )
        procs.append(ui)

        def up() -> bool:
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
            return stopping or ui.poll() is not None

        if stopping:
            return 0
        if not wait_for(up, 20) or ui.poll() is not None:
            print("look_home: the UI never answered", file=sys.stderr)
            return 1
        print(f"look home: http://127.0.0.1:{port}/  (SHIFTLEAD_HOME={home}, tmux -L {sock})", flush=True)
        while not stopping and all(p.poll() is None for p in procs):
            time.sleep(0.2)
        if dead := [n for n, p in zip(("host agent", "UI"), procs, strict=True) if p.poll() is not None]:
            print(f"look_home: the {' and the '.join(dead)} exited; the scratch home is torn down", file=sys.stderr)
            return 1
        return 0
    finally:
        for p in reversed(procs):
            stop(p)
        end_server(sock)
        remove_home(home)
        if sroot is not None:
            remove_home(sroot)


if __name__ == "__main__":
    sys.exit(main())
