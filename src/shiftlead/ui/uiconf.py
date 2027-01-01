"""The person's own UI configuration (design §5 *The person's own*, TD-095, TD-146): `person:` in the
home's `settings.yml`, which the UI reads **through the host agent's `settings` read** — never the
file, since the UI need not run on the home — and keeps here between reads (`set_read`). No session
and no policy reads it, and nothing here reaches a host agent.

Its first key is **`open_in:`**, the editor button of the card and the Focus header:

- `vscode` — the default, and what a missing key, or no read yet, means: today's two forms;
- `none` — no button anywhere;
- `{label: "…", url: "…", file: "…"}` — a template of the person's own, which is how any other editor
  is reached. `{path}` is the directory, percent-encoded (TD-011); `{remote}` is the host's
  `vscode_host` from `hosts.yml`. A template must be `scheme://…`, and `javascript`, `data`,
  `vbscript` and `file` are refused as schemes — the scheme parsed, never a substring. `file`,
  optional, is the file link's own form under the same check (TD-536).

Beside it, **`file_link:`** says what a file link sends (§4.6; TD-536): `{folder_first, wait}`.

A value that does not parse, or is refused, is **named on the page** and the default button drawn:
the file is the person's own, and a pasted bad line must still not become a link that runs.

**`ui.yml` is retired** (TD-146): it is no longer read, and one still on disk is named — the agent's
`settings` read carries the line (`migrate`), drawn where a refused value is.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from sessionorc import adapters
from sessionorc.instants import instant
from sessionorc.models import stop_note
from sessionorc.settings import (
    ANSWER_UNDO_DEFAULT,
    BOARD_SHOW_DEFAULT,
    ON_WORK,
    ON_WORK_DEFAULT,
    parse_answer_undo,
    parse_board_show,
    parse_file_link,
)

REFUSED_SCHEMES = ("javascript", "data", "vbscript", "file")
_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*)://")
# Cursor's own documentation (cursor.com/docs/reference/deeplinks, read 2026-09-21) documents only
# its `anysphere.cursor-deeplink` links, not a file or a remote-folder form, so §5's condition for
# the preset is not met: a Cursor user writes the form as a template (the message says which).
CURSOR_HINT = (
    "cursor is not a preset: Cursor's own documentation does not document a link that opens a folder "
    "(design §5) — write it as a template, {label: Cursor, url: "
    "'cursor://vscode-remote/ssh-remote+{remote}{path}?windowId=_blank'}"
)


@dataclass(frozen=True)
class OpenIn:
    """What the editor button is: `kind` is `vscode`, `none` or `template`; `error` names a value
    that was refused, in which case `kind` is the default."""

    kind: str = "vscode"
    label: str = "VS Code"
    url: str = ""
    file: str = ""
    error: str = ""


def parse_open_in(raw: object) -> OpenIn:
    """One `open_in:` value, read as §5 says. Never raises: a refusal is the default with a reason."""
    if raw is None or raw == "vscode":
        return OpenIn()
    if raw == "none":
        return OpenIn(kind="none", label="")
    if raw == "cursor":
        return OpenIn(error=CURSOR_HINT)
    if isinstance(raw, dict):
        label, url = raw.get("label"), raw.get("url")
        if not isinstance(label, str) or not label.strip():
            return OpenIn(error="open_in: a template needs a label, the button's words")
        file = raw.get("file")
        for what, form in (("url", url), ("file", file)):
            if what == "file" and file is None:
                continue
            if not isinstance(form, str) or not (m := _SCHEME.match(form.strip())):
                return OpenIn(error=f"open_in: {what} {form!r} is not scheme://… — a template must name its scheme")
            if m.group(1).lower() in REFUSED_SCHEMES:
                return OpenIn(error=f"open_in: {what}'s {m.group(1).lower()} scheme is refused (design §5)")
        return OpenIn(kind="template", label=label.strip(), url=url.strip(), file=(file or "").strip())
    return OpenIn(error=f"open_in: {raw!r} is not vscode, none or {{label, url, file}}")


WHERE = "settings.yml person.open_in"
# the last `settings` answer's parts
_read: dict[str, Any] = {
    "person": {},
    "migrate": [],
    "teams": {},
    "switched": {},
    "switched_hosts": {},
    "switched_logins": {},
    "director_work": False,
}


_listeners: list[Callable[[], None]] = []
_had = False  # a `settings` answer was kept: before it, nothing was drawn from one


def listen(fn: Callable[[], None]) -> None:
    """`fn()` after every `set_read` that changes what the last read held (TD-2500): the events run redraws what
    it drew from the settings, whoever read them — the run, a page, the team save, the Settings page."""
    _listeners.append(fn)


def set_read(answer: dict[str, Any] | None) -> None:
    """Keep the agent's `settings` answer (design §5): its `person` and its `migrate` lines. None —
    the agent down, or too old to answer — keeps the last one, so a blip never flips the button."""
    global _had
    if not isinstance(answer, dict):
        return
    before = {k: v for k, v in _read.items()}
    person = answer.get("person")
    migrate = answer.get("migrate")
    teams = answer.get("teams")
    _read["person"] = dict(person) if isinstance(person, dict) else {}
    _read["migrate"] = [str(m) for m in migrate] if isinstance(migrate, list) else []
    teams = teams if isinstance(teams, dict) else {}
    _read["teams"] = {str(k): dict(v) for k, v in teams.items() if isinstance(v, dict)}
    held = answer.get("switched_teams") if answer.get("cut_over") else None
    _read["switched"] = {str(k): str(v) for k, v in held.items()} if isinstance(held, dict) else {}
    hosts = answer.get("switched_hosts") if answer.get("cut_over") else None
    _read["switched_hosts"] = {str(k): str(v or "") for k, v in hosts.items()} if isinstance(hosts, dict) else {}
    lists = answer.get("switched_logins") if answer.get("cut_over") else None
    lists = lists if isinstance(lists, dict) else {}
    _read["switched_logins"] = {str(k): [str(x) for x in v] for k, v in lists.items() if isinstance(v, list)}
    director = answer.get("director")
    _read["director_work"] = isinstance(director, dict) and director.get("work") == "on"
    had, _had = _had, True
    if had and _read != before:
        for fn in list(_listeners):
            fn()


def had_read() -> bool:
    """A `settings` answer has been kept, before which nothing is drawn from one: a first read tells no listener."""
    return _had


def switched_teams() -> dict[str, str]:
    """The switched teams by name, each to its repo, as last read: those `settings.yml` holds after the cut-over
    (design §4.9d *Before and after the cut-over*), `{}` before it."""
    return dict(_read["switched"])


def director_work() -> bool:
    """`director.work` is on (design §5, §4.9b *On by the person's choice*), as last read: the Queue's **Director**
    chip and the Inbox rail's **Director** line are drawn while it is (§4.9b *The Director filter*, TD-1935)."""
    return bool(_read["director_work"])


def switched_host(team: str) -> str:
    """A switched team's host as its setting holds it (`teams.<team>.host`, which **+ New team** writes and may name a
    node), as last read: "" for a team not switched, or one whose setting names no host (§4.9d, TD-2584)."""
    return str((_read.get("switched_hosts") or {}).get(team) or "")


def switched_logins(team: str) -> list[str]:
    """A switched team's login list in order (`teams.<team>.logins`), as last read: empty for a team not switched
    (design §4.9e *A session the person starts*, TD-3418)."""
    return list((_read.get("switched_logins") or {}).get(team) or [])


def team_until(team: str) -> str:
    """A team's own stop time, `teams.<team>.until` (design §5, §6 *Team stop time*), as last read:
    the instant as written, or "" when it is absent, cleared or passed — the team header's **stops**
    note and a compact card's *differs* both read it (§4.5a *team card: stops note*, TD-337)."""
    t = _read["teams"].get(team) or {}
    until = t.get("until")
    if not isinstance(until, str) or not until or t.get("passed"):
        return ""
    at = instant(until)
    return until if at is not None and at > datetime.now(UTC) else ""


def team_starts(team: str) -> str:
    """The team card's **starts** note (design §4.5a *team card: starts note*, §6 *Schedule*, TD-133): for a
    team whose `teams.<team>.schedule` the last `settings` read carried, *starts at the reset · Thu 07:00* —
    the read's `starts` instant (the tick's `schedule_next`, else the reading's reset ahead) by the *stops*
    note's formatter, in the reader's clock; *· held for a node's link* while a passed reset waits for one, *· held
    for the tmux server's unit* while it waits for the server to be the unit's (TD-2514), *· held for a tool's
    adapter* while a member's is one its host does not have (TD-3443), *· held for the shiftlead/state branch* while
    the homes' branch is not read or written and *· held for the check of another machine* during its ten minutes
    (§4.4c); *· no
    reading yet* with no instant to name. "" for a team with no schedule."""
    t = _read["teams"].get(team) or {}
    if not isinstance(t.get("schedule"), dict):
        return ""
    starts = t.get("starts") if isinstance(t.get("starts"), dict) else {}
    when = stop_note({"run_until": starts.get("at")}).removeprefix("stops ") if starts.get("at") else ""
    if not when:
        return "starts at the reset · no reading yet"
    return f"starts at the reset · {when}" + (
        f" · {held_words(starts['held'], str(starts.get('adapter') or ''))}" if starts.get("held") else ""
    )


def held_words(held: object, tool: str = "") -> str:
    """A held reset's why in words (design §6 *Schedule*, TD-2514), for the starts note and `ao schedule`: `tmux`
    while the tmux server would refuse the team's starts here, `adapter` while a member's adapter is one its host does
    not have (TD-3443), `branch` and `check` for the homes' files (§4.4c), else (`link`, or an older reading's `true`)
    a node's link."""
    if held == "branch":
        return "held for the shiftlead/state branch"
    if held == "check":
        return "held for the check of another machine"
    if held == "adapter":
        return "held for a tool's adapter"
    if held == "ok":
        return f"held for your OK on {adapters.tool_label(tool) if tool else 'a tool'}"
    return "held for the tmux server's unit" if held == "tmux" else "held for a node's link"


def team_on_work(team: str) -> str:
    """A team's `teams.<team>.on_work` (design §5, §6 rule 8) as last read: `ask`, `start` or `off`, and
    `start` (`ON_WORK_DEFAULT`) where the key is absent or not one of the three — the *team start* row's
    *not started* clause for a stopped team reads it (§4.5a *Inbox row: team start*, TD-781)."""
    got = (_read["teams"].get(team) or {}).get("on_work")
    return got if got in ON_WORK else ON_WORK_DEFAULT


def open_in() -> OpenIn:
    """The person's `open_in:` as last read. None read yet, or no key, is the default; a value
    that does not parse is named, and the default drawn."""
    got = parse_open_in(_read["person"].get("open_in"))
    return OpenIn(error=f"{WHERE}: {got.error}") if got.error else got


FILE_LINK_DEFAULT = {"folder_first": True, "wait": 1}


def file_link() -> dict[str, Any]:
    """The person's `file_link` as last read (design §5 `person.file_link`, §4.6; TD-536): `{folder_first,
    wait}`, each the default — the folder first, one second — where unset or out of its bounds."""
    try:
        got = parse_file_link(_read["person"].get("file_link"), drop=True)
    except ValueError:
        got = {}
    return {**FILE_LINK_DEFAULT, **got}


def answer_undo() -> int:
    """The person's `answer_undo` as last read (design §5 `person.answer_undo`, §4.5 screen 12 *After an answer*;
    TD-3496): the default where unset or out of its bounds."""
    try:
        return parse_answer_undo(_read["person"].get("answer_undo"))
    except ValueError:
        return ANSWER_UNDO_DEFAULT


def copy_on_select() -> bool:
    """The person's `terminal.copy_on_select` as last read (design §4.5a *Focus: copy on select*, §5
    `person:`, TD-174): on unless they turned it off — a pane that is mostly read is where a line is
    lifted out, and the selection is the lift."""
    term = _read["person"].get("terminal")
    got = term.get("copy_on_select") if isinstance(term, dict) else None
    return got if isinstance(got, bool) else True


def composer() -> str:
    """The person's `composer` as last read (design §4.5a *Focus composer* **the bar**, §5 `person:`,
    TD-500): `folded`, the bar under the terminal, unless they picked `open`."""
    return "open" if _read["person"].get("composer") == "open" else "folded"


def terminal() -> dict[str, Any]:
    """The person's terminal face and size as last read (design goal 12, §5 `person.terminal`, the
    Settings page; TD-148): `{size, face}`, each None where they set none — the pane's own default
    (13 px, JetBrains Mono) stands. `monospace` is appended by the page whatever the face is."""
    term = _read["person"].get("terminal")
    term = term if isinstance(term, dict) else {}
    size, face = term.get("size"), term.get("face")
    return {
        "size": size if isinstance(size, int) and not isinstance(size, bool) else None,
        "face": face.strip() if isinstance(face, str) and face.strip() else None,
    }


def board_show() -> str:
    """The person's `inbox.board_show` as last read (design §5 `person:`, §4.5 screen 6 *The board's
    horizon*; TD-220): which board items the Inbox lists before they are due. Unset, or a value that
    does not parse, is the default `next:10`."""
    inbox = _read["person"].get("inbox")
    try:
        return parse_board_show(inbox.get("board_show") if isinstance(inbox, dict) else None)
    except ValueError:
        return BOARD_SHOW_DEFAULT


def migrate_note() -> str:
    """The line naming a retired `ui.yml` still on disk, or ""."""
    return _read["migrate"][0] if _read["migrate"] else ""


def editor_link(directory: str, *, local: bool, remote: str, reach: str = "") -> dict[str, str] | None:
    """The editor button for one directory, or None for no button. `local` is whether the UI runs
    on the machine the person sits at (`hosts.yml`'s `local`), `remote` the host's `vscode_host`,
    and `reach` the link a container node's record carries (§4.4a), which only the VS Code default
    knows how to follow: a template names no container, so a container's record draws none."""
    o = open_in()
    if o.kind == "none":
        return None
    if reach:
        return {"label": "VS Code", "url": reach} if o.kind == "vscode" else None
    if not directory:
        return None
    # percent-encoded, `/` kept so the path reads as a path (TD-011)
    path = quote(directory, safe="/")
    if o.kind == "template":
        # `{line}` is the file form's: a folder drops it with the one `:` before it (§5, TD-528)
        url = o.url.replace(":{line}", "").replace("{line}", "")
        return {"label": o.label, "url": url.replace("{path}", path).replace("{remote}", remote)}
    return {"label": "VS Code", "url": vscode_link(directory, local=local, remote=remote)}


def editor_file(*, local: bool, remote: str, reach: str = "") -> str | None:
    """The editor button's file form (design §4.6 *A path in the pane is a link*, TD-501): the same
    template with `{path}` left for the page to fill with a path the host resolved, or None — no
    file links — wherever the button is not drawn. The `vscode` default's three forms — local,
    ssh-remote, and a container's (the reach link's own prefix with the file in place of its folder)
    — end at `{path}`, the page putting the line after it, and carry no `windowId=_blank`: a file
    lands in the window used last, where the button's folder opens a new one (TD-524, TD-526). A
    template of the person's own serves its `file` form when it has one (TD-536), else its `url`, keeping
    `{path}` and filling `{remote}`; a form without `{path}` names no file, so it links none."""
    o = open_in()
    if o.kind == "none":
        return None
    if reach:
        m = re.match(r"(vscode://vscode-remote/attached-container\+[^/?]+)[^?]*(\?.*)?$", reach)
        return f"{m.group(1)}{{path}}" if o.kind == "vscode" and m else None
    if o.kind == "template":
        form = o.file or o.url
        return form.replace("{remote}", remote) if "{path}" in form else None
    if local:
        return "vscode://file{path}"
    return f"vscode://vscode-remote/ssh-remote+{remote}{{path}}"


def editor_file_link(
    path: str, *, local: bool, remote: str, reach: str = "", folder_url: str | None = None, line: int = 1
) -> dict[str, Any] | None:
    """A file button's link (design §4.6 *A file button is a file link*, TD-688, built by TD-689):
    `{label, url, folder, wait}`, or None where no file button is drawn — `open_in: none`, no path, or
    an editor form that names no file. `url` is `editor_file`'s form filled with the path, percent-encoded
    with `/` kept, and `:<line>` after it on every `vscode` form (a remote path opens as a file only when
    it ends in `:digits`, TD-524), a template's `{line}` taking the line — `AO.fileUrl`'s shape. `folder`
    is `folder_url`, the checkout's folder link the caller found, sent first; None when there is none
    or the person turned `file_link.folder_first` off, so the press is one launch. `wait` is in seconds."""
    form = editor_file(local=local, remote=remote, reach=reach) if path else None
    if not form:
        return None
    at = f":{line}" if form.startswith("vscode://") and form.endswith("{path}") else ""
    url = form.replace("{path}", quote(path, safe="/") + at).replace("{line}", str(line))
    fl = file_link()
    return {
        "label": open_in().label,
        "url": url,
        "folder": folder_url if folder_url and fl["folder_first"] else None,
        "wait": fl["wait"],
    }


def vscode_link(directory: str, *, local: bool, remote: str) -> str:
    """The default's two forms (design §4.5): `vscode://vscode-remote/ssh-remote+<alias><path>` — the
    alias must be in the person's own ~/.ssh/config — or `vscode://file/…` when the UI runs where
    the person sits. The path is percent-encoded: a space or `?` in a directory name would otherwise
    produce a URI the browser silently drops (TD-011); `/` stays, so the path reads as a path."""
    path = quote(directory, safe="/")
    if local:
        return f"vscode://file{path}?windowId=_blank"
    # windowId=_blank: a new VS Code window. Without it the handler reuses the current window and
    # replaces whatever it was showing (first-use finding 2026-09-06).
    return f"vscode://vscode-remote/ssh-remote+{remote}{path}?windowId=_blank"
