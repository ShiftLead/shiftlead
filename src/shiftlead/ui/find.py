"""The settings pages' find box (design §4.5 screen 16 *Find a setting*, §4.5a *Settings area: find*; TD-4127).

One catalogue of every setting and control on the six pages behind the gear, each with its page, its section, its label,
the words of its help and a short list of keywords, so that everyday words find it. Every page loads it as one script
(`script`, never its own HTML), and the box answers from that copy as the person types (`AO.findSettings`): no call to
the host agent, none to a model.

`tests/test_settings_find.py` reads the six pages' templates and `flows.js` and fails on a control no entry here
stands for, so a new setting is added here with its control.

**A selector** is what a press lands on and what an entry stands for. `covers` are the controls the entry is for, the
first the one landed on; `fallback` are tried where none is drawn on the page as it stands (a section of another state,
a form not yet opened). A selector is compounds and descendant spaces. `covers` name the controls themselves, never
whatever a form holds or a class dresses, so that a control added beside them is missed by the search and fails."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache

from shiftlead.ui import help as helpmod

PAGES = {
    "/settings": "Settings",
    "/tools": "Tools",
    "/flows": "Flows",
    "/briefs": "Briefs",
    "/teams": "Teams",
    "/builtins": "Built-in seats",
}

# the Settings page's *i* panels, written once: `settings.html` draws them and the find box searches them
INFO = {
    "usage": (
        "The reserves the usage gate pauses a profile's unattended sessions at: what you keep back of each window for "
        "your own work, per profile, per window as the tool names it. Grouped by account, since the reading is the "
        "account's. Each field takes what ao gate takes — 30, 10/day, empty to clear — and the line beside it is what "
        "the chip will show. A change applies on the next tick. Written to settings.yml through set_settings; never "
        "by hand while the agent runs."
    ),
    "teams": (
        "Which flow each team follows: a pick of the team's flows, written to settings.yml's teams: on Save and "
        "nothing more — the running team moves on its card's Apply. What you move for a running team — when it starts "
        "and stops, what happens when work appears, its reserve priority and what holds new work — is on its team "
        "page. The team itself is org.yml's, by hand."
    ),
    "repos": (
        "A row per registered checkout: its .shiftlead.yml values, read-only and folded under it, and for a repo "
        "whose .shiftlead.yml at main's head carries promote:, the one setting you flip — auto. That block is read at "
        "main's head, as the home reads it, so a branch checked out here hides no switch; its promote.run and "
        "promote.check lines are main's head's, the other values this checkout's. Off: the Inbox row offers the press "
        "when main is ahead of live. On: the home promotes ten minutes after main stops moving. On every row, pull: "
        "on, the home fast-forwards the checkout to origin when git allows and no session in it is mid-turn, and the "
        "last pass's reading sits beside it; off leaves the checkout to you. And sync: on, the home merges an "
        "agent-cadence sync PR it finds mechanical (its files are agent-cadence's, the gate passes), and the last "
        "verdict sits beside it; off, every sync PR is the team's. And swept: off, no sweeper seat reads its board. "
        "The switches write settings.yml's repos: through set_settings; the file itself changes by PR."
    ),
    "keep": (
        "How long an unattended session that ended badly is kept after its end, and until nothing names it: its card, "
        "Resume and its transcript stay readable that long. A clean end is forgotten at once. Your own sessions keep "
        "a day after their close."
    ),
    "you": (
        "Yours everywhere: the editor button (open_in), what a file link sends (file_link) and the terminal's size "
        "and face, in settings.yml's person: through set_settings — every browser reads them. Telegram: whether the "
        "home tells you on Telegram what stops a session or a team while no page is open, in settings.yml's notify:. "
        "This browser: what this browser remembers — the theme and the folds — each set by its own control, and "
        "Reset this browser, which clears them all here and nothing anywhere else."
    ),
    "board": (
        'which board items the Inbox shows before they are due; they are listed under "Not due yet" and are not '
        'counted; what this hides is under "not shown"'
    ),
    "hosts": (
        "This host as hosts.yml sets it. name, home: and identity are read once, when the host agent starts — restart "
        "the host agent to apply a change to them; the rest are read on use. A value the file leaves out shows its "
        "default. Edited by hand. On the home's card, suites at once: the most full test suites the host runs at a "
        "time, saved to settings.yml and read by every suite's holder at once; empty is the host's own number, from "
        "the sessions' unit's memory and cores."
    ),
    "profiles": (
        "Each profile as profiles.yml declares it: the tool, the account whose quota it draws on, the model, its "
        "config directory and how it is billed. Read on every use; edited by hand."
    ),
    "org": (
        "What org.yml holds: its projects with their titles, repos and checkouts, the roles: overlay on every role, "
        "place: (where a repo's team lands), the director seat, and the teams it defines — their repo, manager, "
        "techlead seat, members and host. Read by the clients on every use, and by the host agent's stage pass, Flows, "
        "built-in seats and team calls; edited by hand, or with the team card's Members dialog. A definition is never "
        "written from this page."
    ),
    "org_cut_over": (
        "What org.yml holds: its projects with their titles, repos and checkouts, the roles: overlay on every role, "
        "place: (where a repo's team lands) and the director seat. Read by the clients on every use, and by the host "
        "agent's stage pass, Flows, built-in seats and team calls; edited by hand. A definition is never written from "
        "this page."
    ),
    "settingsfile": (
        "The home's settings.yml itself: everything above that you can change lives here, and it is written only "
        "through set_settings — this page, ao gate, ao team until, ao team reserve. Shown here for Open file; nobody "
        "edits it by hand while the agent runs."
    ),
}


@dataclass(frozen=True)
class Setting:
    key: str  # its id, and what the address after `#find=` names
    page: str  # one of `PAGES`
    section: str
    label: str
    covers: tuple[str, ...]
    keywords: str = ""
    words: str = ""  # what the page says of it, beside `helps`' paragraphs
    helps: tuple[str, ...] = ()  # keys of the help table (`help.HELP`)
    fallback: tuple[str, ...] = ()
    when: str = ""  # which state draws it, said where it is not drawn


def _s(key, page, section, label, *covers, **kw) -> Setting:
    return Setting(key, page, section, label, tuple(covers), **kw)


def _named(*names: str) -> tuple[str, ...]:
    return tuple(f'[name="{n}"]' for n in names)


SWITCHED = "Drawn for a team that runs under a flow."
BEFORE = "Drawn before the switch-over."
DIRECTOR = "Drawn where org.yml defines a director."
ONE_TEAM = "Drawn on a team's page."
AFTER = "Drawn after the switch-over."

CATALOGUE: tuple[Setting, ...] = (
    # ---- Settings
    _s(
        "usage-reserve",
        "/settings",
        "Usage",
        "reserve or amount for each usage window",
        ".setcard[data-section='usage'] .setin[data-resets]",
        ".setcard[data-section='usage'] .setin[data-metered]",
        fallback=("#sec-usage",),
        keywords="quota limit budget keep back gate pause spend money tokens cap percent weekly daily",
        words=INFO["usage"],
        when="On a switched host the reserves are on the Tools page.",
    ),
    _s(
        "max-age",
        "/settings",
        "Usage",
        "trust a reading for",
        '#setmaxage [name="max_age"]',
        fallback=("#sec-usage",),
        keywords="stale old usage reading expiry gauge age refresh",
        words="past it, the gate projects each account's reading while unattended sessions work; off never projects",
        when="On a switched host it is in the Tools page's head.",
    ),
    _s(
        "weights",
        "/settings",
        "Prices",
        "model prices: input, output, cache read, cache write, as of",
        "#setweights .setin.mono[name='model']",
        "#setweights .setprice",
        "#setweights .setwadd",
        "#setweights .setwx",
        '[name="as_of"]',
        fallback=("#sec-prices",),
        keywords="cost dollars money weights rate per million tokens pricing spend add model remove row",
        words=(
            "$ per million tokens, by model prefix; one ending in a version prices that version alone. What a "
            "turn with no cost of its own and no login price is priced at. + model"
        ),
        when="Drawn for each model row of the Prices section.",
    ),
    _s(
        "team-flow",
        "/settings",
        "Teams",
        "a team's flow",
        '#sec-teams [name="flow"]',
        fallback=("#sec-teams",),
        keywords="pipeline process workflow route stages",
        words=INFO["teams"],
        when=BEFORE,
    ),
    _s(
        "settle",
        "/settings",
        "Repos",
        "settle",
        '[name="settle"]',
        keywords="delay wait hold new entry ledger pickup cooling off",
        words="how long a new ledger entry of each Kind waits, holdable, before a lane may take it",
    ),
    _s(
        "keep-ended",
        "/settings",
        "Repos",
        "keep ended sessions",
        '[name="unattended_keep"]',
        keywords="retention history cleanup delete forget closed exited crashed cards minutes",
        words=INFO["keep"],
    ),
    _s(
        "promote-auto",
        "/settings",
        "Repos",
        "Promote auto",
        ".setauto",
        fallback=("#sec-repos",),
        keywords="deploy release ship go live automatic update publish",
        words=INFO["repos"],
        when="Drawn for a checkout whose .shiftlead.yml at main's head carries promote:.",
    ),
    _s(
        "pull",
        "/settings",
        "Repos",
        "Pull",
        ".setpull",
        fallback=("#sec-repos",),
        keywords="git fetch fast-forward update checkout origin",
        words="fast-forwards the checkout when git allows and no session in it is mid-turn",
        when="Drawn for each registered checkout whose .shiftlead.yml reads.",
    ),
    _s(
        "sync",
        "/settings",
        "Repos",
        "Sync",
        ".setsync",
        fallback=("#sec-repos",),
        keywords="agent-cadence update merge automatic pull request",
        words="merges a mechanical agent-cadence sync PR",
        when="Drawn for each registered checkout whose .shiftlead.yml reads.",
    ),
    _s(
        "swept",
        "/settings",
        "Repos",
        "Swept",
        ".setsweep",
        fallback=("#sec-repos",),
        keywords="sweeper board cleanup stale items per repo",
        words="a sweeper seat reads its board when the stamp is old",
        when="Drawn where this host has a sweep to set.",
    ),
    _s(
        "repo-file",
        "/settings",
        "Repos",
        ".shiftlead.yml values of a checkout",
        "#sec-repos .setfold summary",
        fallback=("#sec-repos",),
        keywords="repository config file roles teams ledger open file",
        words="This checkout's .shiftlead.yml, read-only here. It changes by PR.",
        when="Drawn for each registered checkout.",
    ),
    _s(
        "sweep",
        "/settings",
        "Sweep",
        "sweep on, every, profile",
        *_named("sweep_on", "sweep_every", "sweep_profile"),
        fallback=("#sec-sweep",),
        keywords="sweeper seat board cleanup stale schedule weekly housekeeping",
        words="a sweeper seat on every team, one filled per repo, when its board's Swept: stamp is old",
        when="Drawn where this host has a sweep to set.",
    ),
    _s(
        "director-level",
        "/settings",
        "Director",
        "level, and each repo's level",
        '[name="director_level"]',
        ".setdirlevel",
        fallback=("#sec-director",),
        keywords="autonomy trust how much it decides techlead questions answers per repo",
        words="answers what techleads pass up, from your preferences, at the level you set",
        when=DIRECTOR,
    ),
    _s(
        "director-groom",
        "/settings",
        "Director",
        "groom every, Groom now, Interview",
        '[name="director_groom"]',
        '[data-act="prefs_groom"]',
        '[data-act="prefs_interview"]',
        fallback=("#sec-director",),
        keywords="preferences learn questions tidy remember layers",
        words="the director grooms your preferences and proposes them on your Inbox",
        when=DIRECTOR,
    ),
    _s(
        "director-work",
        "/settings",
        "Director",
        "work, watch every, Brief me",
        '[name="director_work"]',
        '[name="director_watch"]',
        ".setdirbrief",
        fallback=("#sec-director",),
        keywords="assistant watch repos tell me recommendation talk",
        words="works for you: watches every repo and tells you what needs you, with its recommendation",
        when=DIRECTOR,
    ),
    _s(
        "director-delegate",
        "/settings",
        "Director",
        "delegate: merge, direct, decide, merge paths",
        *_named("director_merge", "director_direct", "director_decide", "director_merge_paths"),
        fallback=('[name="director_work"]', "#sec-director"),
        keywords="permission allow on my behalf merge for me answer board decisions automatically",
        words=(
            "merges in your merge line what waits on your merge; mails your seats about work you answered; "
            "answers your questions where a board or a moved ledger grants it"
        ),
        when="Drawn while the director's work is on.",
    ),
    _s(
        "director-review",
        "/settings",
        "Director",
        "review, digest at",
        '[name="director_review"]',
        '[name="director_digest_at"]',
        fallback=("#sec-director",),
        keywords="summary daily report digest how I see what it did",
        words="how you see what the director did for you",
        when=DIRECTOR,
    ),
    _s(
        "editor",
        "/settings",
        "You",
        "editor, and a template of mine: label, url, file",
        '[name="open_in"]',
        '#settemplate [name="label"]',
        '#settemplate [name="url"]',
        '#settemplate [name="file"]',
        keywords="vscode vs code cursor zed ide open in button",
        words="the card's and Focus's button; none removes it",
    ),
    _s(
        "file-link",
        "/settings",
        "You",
        "file link, wait",
        '[name="folder_first"]',
        '[name="wait"]',
        fallback=('[name="open_in"]',),
        keywords="open folder first window editor worktree delay",
        helps=("file-link",),
        when="Drawn while an editor is picked.",
    ),
    _s(
        "personal-repo",
        "/settings",
        "You",
        "Personal repo: use a repo I have, make one for me, clear",
        '#setpersonal [name="repo"]',
        '#setpersonal [name="folder"]',
        '#setpersonal [name="make"]',
        "#setpersonal .setpersclear",
        '.setpersuse [type="submit"]',
        '.setpersmake [type="submit"]',
        fallback=("#setpersonal",),
        when="Clear is drawn while a repo is set.",
        keywords="errands own private notes folder todo not a project github this machine",
        words="keeps what is no project's: a private repo, or a copy on this machine alone",
    ),
    _s(
        "undo",
        "/settings",
        "You",
        "undo an answer for",
        '[name="answer_undo"]',
        keywords="mistake take back delay seconds queue send",
        words="s an answer pressed on the Queue waits before it is sent; 0 sends at once, with no Undo",
    ),
    _s(
        "terminal",
        "/settings",
        "You",
        "terminal size, terminal face",
        '#setyou [name="size"]',
        '#setyou [name="face"]',
        keywords="font text bigger smaller zoom typeface monospace appearance",
        words="px; monospace always the fallback; ligatures off",
    ),
    _s(
        "copy-select",
        "/settings",
        "You",
        "copy on select",
        '[name="copy_on_select"]',
        keywords="clipboard highlight mouse",
        words="a selection in Focus copies itself",
    ),
    _s(
        "attach",
        "/settings",
        "You",
        "attachment bound",
        '[name="attach_max"]',
        keywords="upload file size limit maximum screenshot drop",
        words="the most a Focus attachment may be",
    ),
    _s(
        "composer",
        "/settings",
        "You",
        "composer",
        '[name="composer"]',
        keywords="prompt box input text field typing message bar",
        words="Focus's prompt box: one bar under the terminal until you open it, or always open under it",
    ),
    _s(
        "board-shown",
        "/settings",
        "You",
        "board items shown",
        '[name="board_show"]',
        '[name="board_next"]',
        '[name="board_days"]',
        keywords="inbox due date upcoming deadline filter horizon",
        words=f"{INFO['board']}; only what is past due; due this week",
    ),
    _s(
        "telegram",
        "/settings",
        "You",
        "tell me on Telegram, secrets, link, Send a test",
        '[name="tg_on"]',
        '[name="tg_secrets"]',
        '[name="tg_link"]',
        ".settgtest",
        keywords="alerts notifications notify phone message ping doppler bot away",
        helps=("telegram", "telegram-test"),
        words="when you are not looking; how your phone reaches this page",
    ),
    _s(
        "push",
        "/settings",
        "You",
        "Push: tell me on this device, on all devices, with Telegram, secrets, Make key, Remove, Send a test",
        ".setpushme",
        ".setpushmake",
        ".setpushrm",
        ".setpushtest",
        *_named("push_on", "push_tg", "push_secrets"),
        fallback=("#setpush",),
        keywords="alerts notifications notify phone browser mobile app home screen sound ping vapid subscribe",
        words="on this device: a tap opens the row in the app",
        when="Set on the home's own page.",
    ),
    _s(
        "browser",
        "/settings",
        "You",
        "Reset this browser",
        "#setreset",
        keywords="theme dark light folds local storage clear forget appearance",
        words="what this browser remembers: the theme and the folds",
    ),
    _s(
        "suites",
        "/settings",
        "Hosts",
        "suites at once",
        '[name="suites"]',
        fallback=("#sec-hosts",),
        keywords="tests parallel concurrency pytest load memory cores cpu",
        words="the most full test suites this host runs at a time",
        when="Drawn on the home's own card.",
    ),
    _s(
        "hosts",
        "/settings",
        "Hosts",
        "hosts.yml",
        "#sec-hosts",
        keywords="machine computer node home identity name remote ssh server",
        words=INFO["hosts"],
    ),
    _s(
        "profiles",
        "/settings",
        "Profiles",
        "profiles.yml",
        "#sec-profiles",
        keywords="account model billing login config directory tool",
        words=INFO["profiles"],
        when="A switched host has no profiles: its logins are on the Tools page.",
    ),
    _s(
        "org",
        "/settings",
        "Org",
        "org.yml",
        "#sec-org",
        keywords="organization projects repos teams members roles director place",
        words=INFO["org"],
    ),
    _s(
        "settings-file",
        "/settings",
        "Settings file",
        "settings.yml",
        "#sec-settingsfile",
        keywords="config raw yaml open file permissions rules",
        words=INFO["settingsfile"],
    ),
    # ---- Tools
    _s(
        "tools-check",
        "/tools",
        "Tools",
        "Check again",
        "#toolscheck",
        ".toolsnodecheck",
        keywords="refresh reread version detect scan installed",
        helps=("tools-check",),
    ),
    _s(
        "tools-max-age",
        "/tools",
        "Tools",
        "trust a reading for",
        "#toolsmaxage",
        keywords="stale old usage reading expiry gauge age",
        words="an age, 90m or 2h; off never projects",
        when=AFTER,
    ),
    _s(
        "add-login",
        "/tools",
        "Logins",
        "+ Add login: name, account, billing, folder, prices, pause at",
        ".tooladd",
        *(f'.tooladdform [name="{n}"]' for n in ("name", "account", "billing", "path", "prices", "amount", "window")),
        '.tooladdform [type="submit"]',
        keywords="sign in log in account auth authenticate api key subscription new claude codex grok",
        helps=("tools-add-login",),
        when=AFTER,
    ),
    _s(
        "add-found",
        "/tools",
        "Logins",
        "Add a folder found here, signed in",
        ".tooladdfound",
        keywords="sign in login existing account import",
        helps=("tools-add-found",),
        when="Drawn where a signed-in folder was found.",
    ),
    _s(
        "sign-in",
        "/tools",
        "Logins",
        "Sign in, Sign in again, Open a shell here",
        '[data-tool-act="shell"]',
        fallback=(".toolsec",),
        keywords="login log in auth authenticate expired credentials password token",
        helps=("tools-sign-in", "tools-login-shell"),
        when=AFTER,
    ),
    _s(
        "name-account",
        "/tools",
        "Logins",
        "Name its account",
        '[data-tool-act="account"]',
        fallback=(".toolsec",),
        keywords="email identity who is signed in",
        helps=("tools-name-account",),
        when="Drawn for a login whose account is to be named.",
    ),
    _s(
        "login-label",
        "/tools",
        "Logins",
        "label of a login or an account",
        ".toolpen",
        keywords="rename name nickname",
        helps=("tools-label",),
        when=AFTER,
    ),
    _s(
        "login-settings",
        "/tools",
        "Logins",
        "a login's Settings: billing, pin, permission_wait, prices, extra_args, unattended_args",
        '[data-tool-act="settings"]',
        *(
            f'.toolsettings [name="{n}"]'
            for n in ("billing", "pin", "permission_wait", "prices", "extra_args", "unattended_args")
        ),
        '.toolsettings [type="submit"]',
        keywords="model version flags arguments permission timeout cost metered subscription",
        helps=("tools-settings",),
        when=AFTER,
    ),
    _s(
        "login-note",
        "/tools",
        "Logins",
        "Edit note",
        '[data-tool-act="note"]',
        keywords="comment describe reminder",
        helps=("tools-note",),
        when=AFTER,
    ),
    _s(
        "login-forget",
        "/tools",
        "Logins",
        "Forget this login",
        '[data-tool-act="forget"]',
        keywords="remove delete sign out log out logout",
        helps=("tools-forget",),
        when=AFTER,
    ),
    _s(
        "keep-back",
        "/tools",
        "Usage",
        "keep back (reserve) or amount of an account",
        ".toolkeep",
        ".toolkeepgone",
        fallback=(".toolgauges", ".toolsec"),
        keywords="quota limit budget gate pause spend money percent weekly cap",
        helps=("tools-keep-back", "tools-credit"),
        when=AFTER,
    ),
    _s(
        "kept-reserves",
        "/tools",
        "Kept reserves",
        "Clear a kept reserve",
        ".toolkeptclear",
        fallback=("#toolskept",),
        keywords="quota leftover orphan account remove",
        helps=("tools-kept-clear",),
        when="Drawn where a reserve is on an account no gauge shows.",
    ),
    _s(
        "allow",
        "/tools",
        "Tools",
        "Allow or Withdraw what a tool lacks for unattended work",
        ".toolokpress",
        fallback=(".toolsec",),
        keywords="permission trust consent unattended autonomous bypass",
        helps=("tools-allow", "tools-withdraw"),
        when="Drawn where a tool lacks something.",
    ),
    _s(
        "install",
        "/tools",
        "Not ready to run here",
        "Install",
        ".toolinstall",
        fallback=(".toolsnotready",),
        keywords="download set up add tool cli claude codex grok",
        helps=("tools-install",),
        when="Drawn where a supported tool is not installed.",
    ),
    # ---- Flows
    _s(
        "flow-new",
        "/flows",
        "Flows",
        "+ New flow, and the list of flows",
        '[data-fl="new"]',
        '[data-fl="pick"]',
        '[data-fl="pickopt"]',
        keywords="create pipeline workflow process add",
        helps=("flows-new",),
    ),
    _s(
        "flow-manage",
        "/flows",
        "Flows",
        "Copy, Delete, Save, flow name",
        '[data-fl="copy"]',
        '[data-fl="del"]',
        '[data-fl="del2"]',
        '[data-fl="save"]',
        '[data-fl="fname"]',
        fallback=('[data-fl="new"]',),
        keywords="duplicate remove rename edit pipeline workflow",
        helps=("flows-copy", "flows-delete", "flows-save"),
        when="A built-in flow is read-only: Copy it to change it.",
    ),
    _s(
        "flow-tabs",
        "/flows",
        "Flows",
        "Stages, Walk an entry, The file",
        '[data-fl="tab"]',
        keywords="simulate try test yaml flow.yml view",
        words="Walk an entry is a simulation in the page, writing nothing",
    ),
    _s(
        "flow-cap",
        "/flows",
        "Flows",
        "moves before an entry comes to you",
        '[data-fl="maxm"]',
        fallback=('[data-fl="copy"]',),
        keywords="total cap limit loop escalate maximum",
        when="A built-in flow is read-only: Copy it to change it.",
    ),
    _s(
        "flow-stage",
        "/flows",
        "Stages",
        "a stage: add, name, kind of work, model, takes, runs, prompts, move, remove",
        '[data-fl="addstage"]',
        *(f'[data-fl="{n}"]' for n in ("palette", "sname", "kind", "model", "takes", "only", "prompts", "up", "down")),
        '[data-fl="delstage"]',
        fallback=('[data-fl="copy"]',),
        keywords="step phase build design review opus sonnet permissions order",
        when="A built-in flow is read-only: Copy it to change it.",
    ),
    _s(
        "flow-outcomes",
        "/flows",
        "Stages",
        "where a stage's outcomes go next: limit, answers",
        '[data-fl="dest"]',
        *(f'[data-fl="{n}"]' for n in ("limit", "anslabel", "ansto", "ansdel", "ansadd")),
        fallback=('[data-fl="copy"]',),
        keywords="next route retry merge refused ask me question loop",
        when="A built-in flow is read-only: Copy it to change it.",
    ),
    _s(
        "flow-brief",
        "/flows",
        "Stages",
        "a stage's brief, and Also",
        '[data-fl="brief"]',
        '[data-fl="bpick"]',
        '[data-fl="also"]',
        keywords="instructions prompt told what the session reads",
        words="added after the brief, for this stage alone",
    ),
    _s(
        "flow-audits",
        "/flows",
        "Audits",
        "an audit: add, name, model, starts every, touching, remove",
        '[data-fl="addaudit"]',
        *(f'[data-fl="{n}"]' for n in ("aname", "every", "unit", "touching", "delaudit")),
        fallback=('[data-fl="copy"]',),
        keywords="periodic schedule clock docs tests code waste check",
        words="Each starts on its own clock, looks where its brief says, and files what it finds as new entries",
        when="A built-in flow is read-only: Copy it to change it.",
    ),
    _s(
        "flow-walk",
        "/flows",
        "Walk an entry",
        "Start a new entry, outcomes, Answer, I merged the pull request",
        *(f'[data-fl="{n}"]' for n in ("wstart", "wclock", "wout", "wpick", "wanswer", "wmerge", "wmerged")),
        fallback=('[data-k="walk"]', '[data-fl="copy"]'),
        keywords="simulate simulation try test dry run",
        words="a simulation in the page, writing nothing",
        when="Drawn on a flow's Walk an entry tab.",
    ),
    # ---- Briefs
    _s(
        "brief-new",
        "/briefs",
        "Your briefs",
        "+ New brief",
        "#briefnew",
        keywords="create instructions prompt write add",
        helps=("briefs-new",),
    ),
    _s(
        "brief-edit",
        "/briefs",
        "Your briefs",
        "a brief: name, kind, text, Save, Delete",
        '.briefform [name="name"]',
        '.briefform [name="kind"]',
        '.briefform [name="text"]',
        ".briefform [data-brief-delete]",
        '.briefform [type="submit"]',
        fallback=("#briefsown",),
        keywords="instructions prompt what a session is told edit remove design build review audit",
        helps=("briefs-delete",),
        when="Drawn once you have written a brief: + New brief starts one.",
    ),
    _s(
        "brief-standard",
        "/briefs",
        "Standard briefs",
        "the standard briefs",
        "#briefsstandard",
        keywords="built in default instructions prompt read only",
        words="ship with ShiftLead, read-only",
    ),
    # ---- Teams
    _s(
        "team-new",
        "/teams",
        "Teams",
        "+ New team: name, label, repo, host, flow",
        "#teamnewopen",
        ".tabnew button[disabled]",
        *(f'#teamnew [name="{n}"]' for n in ("name", "label", "repo", "host", "flow")),
        '#teamnew [type="submit"]',
        "#teamnewcancel",
        fallback=(".teamtabs",),
        keywords="create add crew squad",
        words="Make the team",
        when=AFTER,
    ),
    _s(
        "team-label",
        "/teams",
        "Teams",
        "the team's label",
        "#teamlabel",
        fallback=("#teamhead",),
        keywords="rename name title nickname",
        when=SWITCHED,
    ),
    _s(
        "team-run",
        "/teams",
        "Teams",
        "Start, Wind down",
        "#teamhead [data-team-act]",
        "#teamhead button.start",
        fallback=("#teamhead",),
        keywords="run stop pause shut down halt on off launch",
        helps=("start-mark", "wind-down-mark"),
        when=ONE_TEAM,
    ),
    _s(
        "team-pick-flow",
        "/teams",
        "The flow it runs",
        "the team's flow, Edit on Flows",
        "#teamflow",
        fallback=("#teamhead",),
        keywords="pipeline process workflow switch stages",
        when=SWITCHED,
    ),
    _s(
        "team-numbers",
        "/teams",
        "The flow it runs",
        "sessions at once, per stage and for the whole team",
        ".teamnum [data-number]",
        "[data-remove-number]",
        "[data-most-step]",
        "[data-most-clear]",
        "[data-most-set]",
        fallback=(".teammapcard", "#teamhead"),
        keywords="parallel concurrency workers how many limit maximum capacity",
        words="at most this many stage and audit sessions at once",
        when=SWITCHED,
    ),
    _s(
        "team-logins",
        "/teams",
        "Logins, in the order they are tried",
        "add, move and remove a login",
        "#teamaddpick",
        "#teamaddtyped",
        "#teamadd",
        ".teamlogin [data-move]",
        ".teamlogin [data-drop]",
        "[data-cure]",
        fallback=(".teamlogincard", "#teamhead"),
        keywords="account auth sign in order priority fallback usage quota",
        words="if not usable, then",
        when=SWITCHED,
        helps=("clear-pin",),
    ),
    _s(
        "team-schedule",
        "/teams",
        "When it runs",
        "Starts: start at a reset",
        *_named("schedule_on", "schedule_profile", "schedule_window"),
        fallback=("#teamhead",),
        keywords="schedule timer automatic when week window quota reset time",
        helps=("schedule",),
        when=ONE_TEAM,
    ),
    _s(
        "team-stops",
        "/teams",
        "When it runs",
        "Stops",
        '[name="stops"]',
        '[name="until"]',
        '[data-clear="until"]',
        fallback=("#teamhead",),
        keywords="until end time deadline schedule off hours night",
        when=ONE_TEAM,
    ),
    _s(
        "team-onwork",
        "/teams",
        "When it runs",
        "When work appears",
        '[name="on_work"]',
        fallback=("#teamhead",),
        keywords="auto start ask wake new entries",
        helps=("on-work",),
        when=BEFORE,
    ),
    _s(
        "team-reserve",
        "/teams",
        "When it runs",
        "Reserve priority",
        '[name="reserve"]',
        fallback=("#teamhead",),
        keywords="quota keep back usage gate who goes first",
        when=ONE_TEAM,
    ),
    _s(
        "team-balance",
        "/teams",
        "When it runs",
        "Holds new work: open PRs above, oldest open longer than",
        *_named("balance_on", "balance_prs", "balance_oldest", "balance_review"),
        fallback=("#teamhead",),
        keywords="backlog pull requests review queue throttle balance wip limit",
        helps=("balance",),
        when=ONE_TEAM,
    ),
    _s(
        "team-delete",
        "/teams",
        "Delete",
        "Delete the team",
        "#teamdelete",
        fallback=("#teamhead",),
        keywords="remove destroy",
        when=SWITCHED,
    ),
    # ---- Built-in seats
    _s(
        "set-new",
        "/builtins",
        "Sets",
        "+ New set: name, label",
        "#bnewopen",
        ".tabnew button[disabled]",
        *(f'#bnew [name="{n}"]' for n in ("name", "label")),
        '#bnew [type="submit"]',
        "#bnewcancel",
        fallback=(".teamtabs",),
        keywords="create add built-in seats",
        words="Make the set",
        when=AFTER,
    ),
    _s(
        "set-label",
        "/builtins",
        "Sets",
        "the set's label",
        "#blabel",
        keywords="rename name title",
        when=AFTER,
    ),
    _s(
        "set-seats",
        "/builtins",
        "The seats",
        "a seat's model",
        "[data-seat]",
        "[data-cure]",
        fallback=(".bseats", "#bbefore"),
        keywords="opus sonnet haiku techlead director question sweeper prompts gate which model",
        words="seats stand outside every flow; a set gives each one a model",
        when=AFTER,
        helps=("clear-pin",),
    ),
    _s(
        "set-logins",
        "/builtins",
        "Logins, in the order they are tried",
        "add, move and remove a login",
        "#baddpick",
        "#baddtyped",
        "#badd",
        ".teamlogin [data-move]",
        ".teamlogin [data-drop]",
        fallback=(".teamlogincard", "#bbefore"),
        keywords="account auth sign in order priority fallback usage quota",
        words="A built-in seat starts on the first login that offers its model and is usable right now",
        when=AFTER,
    ),
    _s(
        "set-repos",
        "/builtins",
        "Repos",
        "which set each repo uses",
        ".brepos [data-repo]",
        fallback=(".brepos", "#bbefore"),
        keywords="repository assign built-in seats",
        when=AFTER,
    ),
    _s(
        "set-delete",
        "/builtins",
        "Sets",
        "Delete the set",
        "#bdelete",
        keywords="remove destroy",
        when=AFTER,
    ),
)


@lru_cache(maxsize=1)
def entries() -> list[dict]:
    """The catalogue as a page holds it: its help keys spelled out, and the selectors a press tries in order."""
    return [
        {
            "k": s.key,
            "url": s.page,
            "page": PAGES[s.page],
            "section": s.section,
            "label": s.label,
            "kw": s.keywords,
            "text": " ".join([s.words, *(helpmod.BY_KEY[h].text for h in s.helps)]).strip(),
            "sel": [*s.covers, *s.fallback],
            "own": len(s.covers),  # how many of `sel` are the setting itself, the rest what stands in for it
            "when": s.when,
        }
        for s in CATALOGUE
    ]


@lru_cache(maxsize=1)
def script() -> str:
    """The catalogue as the pages load it, `/find-settings.js`."""
    return f"window.AO_FIND = {json.dumps(entries())};\n"


def script_url() -> str:
    """Its address, versioned by its content so a browser never searches an old one."""
    return f"/find-settings.js?v={hashlib.sha256(script().encode()).hexdigest()[:12]}"
