"""`.shiftlead.yml`: one repo's checked-in configuration (design §5), and the role presets over it (§4.8).

```yaml
unattended: {workers: 3, ...}         # kept as a block; the loader only knows it is present
roles:                                # §4.8 presets; every key optional, built-ins apply otherwise
  grinder: {brief: docs/briefs/grinder.md, lane: free-pick, profile: grind, icon: wrench}
  manager: {grants: [control], controllers: []}
controllers: [manager-ao-1]           # who may act on a session started here; omitted = nobody
ledger: docs/technical_debt.md
teams: {...}                          # §4.9; passed through for the team step
ready_when: [tree_clean, branch_pushed, pr_merged, no_subagents, ledger_touched]
commands: {test: pdm run test, lint: pdm run lint}   # `test` and `lint` fill the briefs' {test} and {lint}
```

`unattended` and `ready_when` are accepted and read by nothing yet: each waits on the feature that reads
it (§5); `commands:`' `test` and `lint` fill the built-in briefs' layout slots (`layout`, TD-588).
`adapter`, `worktrees` and `anchor` are refused, naming where each is decided instead (`RETIRED`, TD-149);
`anchor: false`, which says what is now true, is passed over (§5, TD-757).

Missing file: the defaults §5 lists. A malformed file: a `ValueError` naming the key. Read on every
use and cached nowhere (the profiles rule), by the clients and by the code the host agent runs through the
`shiftlead.home_calls` entry points (the stage pass, the Flows page's calls and, on a switched home, the team calls
`team_new`, `team_switch`, `team_switch_preview` and a switched team's `team_show`);
`sessionorc`'s own code never imports this module, and reads only the keys its
own readers name (`promote:`, the seams, `held:`; design §5 *Who reads them*). Roles resolve lowest-first: the
package's built-ins (`PRESETS`), an org-level overlay (`roles_overlay`, which the callers fill from `org.yml` —
this module never reads that file itself), then the repo's own `roles:`, each overriding per key.
"""

from __future__ import annotations

import copy
import re
import tomllib
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from sessionorc import brief as brief_mod
from sessionorc import cadence, entryid, paths, person_words, workorders
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from sessionorc import settings as settings_mod
from sessionorc import settle as settle_mod
from sessionorc.models import GRANTS, normalize_context, normalize_review, owner_word

FILE = paths.REPO_FILE
# Keys the file once carried and nothing ever read (TD-149 (1)): each is decided elsewhere, so a
# repo writing one is told where rather than left believing it took effect.
RETIRED = {
    "adapter": "the adapter is chosen per session (`ao new --adapter`, the New session form) and per profile",
    "worktrees": "a session's worktree is always `<repo>/.claude/worktrees/<name>` (sessionorc.gitinfo)",
    "anchor": "the anchor seat is retired — no seat runs in a main checkout (design §4.9b *No anchor seat*, "
    "§9 invariant 2); delete the key",
}
DEFAULT_LEDGER = ledger_mod.DEFAULT  # unset, `load` resolves it by the default rule (§4.4 *Either layout*)
DEFAULT_READY_WHEN = ("tree_clean", "branch_pushed", "no_subagents")
ROLE_KEYS = (
    "brief", "lane", "grants", "profile", "controllers", "icon", "label", "review", "context", "message", "prompts",
    "kind", "primer", "guide",
)  # fmt: skip
# A role's **guide** (design §4.8 *A brief carries its role's guide to the cadence*, TD-3452, built by TD-3588): which
# of agent-cadence's one-page guides its brief holds. A role that names none reads `DEFAULT_GUIDE`.
GUIDES = ("builder", "reviewer", "designer", "auditor", "session")
DEFAULT_GUIDE = "session"
# A role's **kind** (design §4.9c *What this replaces*, the first shape's "Roles and flows are orthogonal", TD-309): all
# a flow's stage, and a
# team's slot, asks of a role. A definition's key — a preset's — and refused in an overlay
# (`org.yml`'s and `.shiftlead.yml`'s `roles:`), so no install or repo changes what a flow may ask of
# a role it did not define. A role that writes none (a key-only role) is a `worker`.
KINDS = ("worker", "seat", "manager", "plain")
DEFAULT_KIND = "worker"
# The built-in worker presets' context bound (design §4.8 *A role has a context bound*, *The bound
# has two layers*; TD-190, TD-249): the cost break-even TD-189's research found, since a bound under
# start-up plus one entry restarts after every entry. A repo's own number goes in its `.shiftlead.yml`.
WORKER_CONTEXT = {"bound": "300k"}
# And the bound of every role that sets no `context:` (Paul, 2026-09-30): `manager`, `plain` and a
# role an org defines are bounded unless their definition says `context: none`. A seat's record
# takes no default (`teams`): it is short, and on call.
DEFAULT_CONTEXT = WORKER_CONTEXT
# A role's icon (design §4.8 *Role presets*, 2026-09-19, TD-074): one name from the fixed set the UI
# ships, never markup from a config file. Drawn small and monochrome inside the role badge — a
# label's picture and nothing more. An unknown name is refused when the file is read, as an unknown
# grant is; a role with no icon draws nothing.
ICONS = ("flag", "wrench", "search", "eye", "book", "shield", "terminal")
# `person` is the card's *interactive* mark — the person's own sessions (§4.5 *The card's anatomy*,
# TD-095) — so no role may wear it: a card never shows one glyph for two reasons.
RESERVED_ICONS = {"person": "reserved for the card's mark of an interactive session, the person's own (design §4.5)"}
# A role's display label (design §4.8 *The names*, TD-076): what the role badge, a team header and
# an Inbox row show in place of the bare key. A person's text, drawn escaped; nothing keys on it.
LABEL_CAP = 40
# When to message a role (design §4.8 *A role says when to message it*, TD-162, built by TD-171): one
# sentence, drawn where a person chooses whom to write to. The definition's line, never the session's.
MESSAGE_CAP = 120
LANE_PLACEHOLDER = "{lane}"


def _no_owner(lane: list[str]) -> list[str]:
    """A lane as the brief's slot prints it: its `owner:<word>`s left out (TD-227)."""
    return [w for w in lane if owner_word(w) is None]


# The team's techlead seat (design §4.9b): its session id, filled at launch as `{lane}` is; `none`
# where the team has none, or the session was started by hand, so a brief reads right either way.
TECHLEAD_PLACEHOLDER = "{techlead}"
NO_TECHLEAD = "none"
# The team's manager (TD-113 (a)): its session id, filled at launch as `{techlead}` is; `none` where
# a person leads the team or the session was started by hand, so a member reports to no one it made up.
MANAGER_PLACEHOLDER = "{manager}"
NO_MANAGER = "none"
# The seat's primer (design §4.9b *Its standing context*): the `context:` path, relative to the home
# checkout, filled at launch; `none` without one, and the techlead brief then reads the repo's map.
CONTEXT_PLACEHOLDER = "{context}"
NO_CONTEXT = "none"
# A repo's brief (design §4.8 *A repo's brief is a supplement*, TD-114): filled into the template's
# *This repo's rules* section; `none` where the repo gives nothing, and the template stands alone.
REPO_PLACEHOLDER = "{repo}"
NO_REPO = "none"
# The person's own additions (design §4.8 *The person's own additions*, TD-1016): each layer's
# `shiftlead/briefs/<role>.md`, filled into *Your own rules* just before *This repo's rules*; `none` without one.
PERSON_PLACEHOLDER = "{person}"
NO_PERSON = "none"
# What a new ledger entry needs (design §4.9 *Add an entry to the ledger*, TD-219): written once, in
# the package's `entry.md`, and read both ways — a section of the techlead's brief, where `{entry}`
# takes it with its own slots said in words (the repo and type ride on the handed message), and the
# opening lines of the composer a person's entry session starts with, the slots filled from the form.
ENTRY_TEMPLATE = "entry.md"
ENTRY_PLACEHOLDER = "{entry}"
# The opening prompt of the person's own session on an entry (design §4.5a *Inbox row: ledger entry: Start
# session*, TD-676, built by TD-678; a Queue card's, TD-912): fixed text in the package, an opening text and
# not a brief — its first sentence `WORK_OPENING`'s by the chosen entry's `why_key` (its own slots the page it
# was pressed on, the id, the repo and the ledger file), then the card's ids, waits on me and the rest.
WORK_TEMPLATE = "work.md"
WORK_SLOTS = ("{opening}", "{mine}", "{rest}", "{held}", "{close}")
WORK_CARD = "{card}"  # filled last, after `WORK_SLOTS` (TD-1903)
WORK_OPENING = {
    "yours": "I opened this session from the {where} to work {id} of {repo}'s ledger ({ledger}) myself: it waits "
    "on me (its owner is me).",
    "decision": "I opened this session from the {where} to work {id} of {repo}'s ledger ({ledger}) myself: it "
    "waits on me (it is blocked by a decision of mine).",
    "step": "I opened this session from the {where} to work {id} of {repo}'s ledger ({ledger}) myself: it waits "
    "on me (it has a step of mine to do).",
    "card": "I opened this session from the Queue to work the card around {id} of {repo}'s ledger ({ledger}).",
}
# A Queue item's press (design §4.5 screen 12 *Started from an item*, TD-1246): the first sentence names the item in
# place of `WORK_OPENING`'s, `{id}` the entry it starts on, and asks for it read first — how, by the item's kind
WORK_ITEM = (
    "I opened this session from the Queue about {item}, on the card around {id} of {repo}'s ledger ({ledger}). "
    "Read it first{read}, and walk me through its goal and what each answer leads to."
)
# A kept card's item's press (design §4.5 screen 12 *Three verbs: An item on a kept card*, TD-1618): `WORK_ITEM`'s
# place and slots, the entry it starts on archived and read as the record of what was done
WORK_ITEM_KEPT = (
    "I opened this session from the Queue about {item}, on the completed card around {id} of {repo}'s ledger "
    "({ledger}). {id} is archived: read it as the record of what was done, not as open work. Read the item "
    "first{read}, and walk me through its goal and what each answer leads to."
)
# The grouped steps' **Start session** (design §4.5 screen 12 *The grouped steps*, TD-3497): the first sentences in
# place of `WORK_OPENING`'s, `{steps}` the lines' ids in the card's order
WORK_STEPS = (
    "I opened this session from the Queue to take the steps that wait on me on finished entries of {repo}'s ledger "
    "({ledger}), one at a time, in this order: {steps}. {id} and the rest are archived: read each as the record of "
    "what was done, not as open work. For each, read its line first (`ao board show <its id>`), tell me what it asks "
    "of me, wait for me, and once it is done close it (`ao board edit done --key <its id>`) before the next."
)
# …and a moved repo's lines, each an open entry's step (TD-4092)
WORK_STEPS_ENTRIES = (
    "I opened this session from the Queue to take the steps that wait on me on entries of {repo}'s ledger ({ledger}), "
    "one at a time, in this order: {steps}. For each, read its entry first, tell me what it asks of me, wait for me, "
    'and once it is done close it (`agent-cadence run ledger.py found TD-n --why "<what was done, and what you read '
    'to see it>"`, landed by pull request) before the next.'
)
# The header's press on a card where two or more items wait on the person (design §4.5 screen 12 *Started from the
# header on a card with items*, TD-1338, built by TD-1340): the walk sentence, in place of `WORK_OPENING`'s
WORK_ALL = (
    "I opened this session from the Queue to work through every item that waits on me on the card around {id} of "
    "{repo}'s ledger ({ledger}), one at a time: for each, read it, tell me its goal and what each answer leads to, "
    "and wait for my answer before the next."
)
# The holder sentence (design §4.5 screen 12 *Beside another holder*, TD-1984): another session holds the entry the
# press starts on, so the person's session starts beside it; `{held}` ends `work.md`'s first line, empty with no
# holder. `{name}` the holder, `{branch}` *on its branch <branch>* and `{review}` *, in review #m*, each "" with none;
# on a kept card `WORK_HELD_TAKE`, the take-over clause, is left out (a claim on an archived entry is in no lane)
WORK_HELD = (
    "{id} is held by {name}{branch}{review}, so while it holds it, it is that session's work. Read its branch and its "
    "PR, but never push to them, and open no PR of your own on {id}. Where it should change course, tell me what you "
    "would write to it with `ao msg {name}`, and send it once I agree (where `ao msg` refuses, tell me instead)."
)
WORK_HELD_TAKE = (
    " If it lets go (`ao repo` names who holds {id} now) and I ask you to take {id} over, declare a claim with "
    "`ao progress claim {id}` first."
)
# The `card` key's first sentence beside a holder (TD-1984): the work is the holder's, so *look into*, never *work*
WORK_CARD_BESIDE = (
    "I opened this session from the Queue to look into the card around {id} of {repo}'s ledger ({ledger}) with me."
)
WORK_ITEM_READ = {"board:": " with `ao board show {item}`", "m-": " with `ao inbox --thread {item}`"}
# A template's shape for a seat on call (design §6 *What is left is judgement, and a seat holds it*,
# TD-247): the manager's, which reads one `seat_due` and ends, where `manager.md` rounds on `ao wait`.
ON_CALL_BRIEFS = {"manager.md": "manager_on_call.md"}
# A team's path (design §4.9c *What this replaces*, the first shape's "A brief has three layers", TD-309): `{flow}` the
# generated path lines,
# `{stage}` the stage brief's text, handed as a file slot so an edit to it is *brief changed* (§6 rule
# 7). A session with no flow reads `none` in `{flow}` and its template's `<stem>.stage.md` — the path
# words a team with no flow is told, moved out of the template — in `{stage}`, `none` where the
# package ships none.
FLOW_PLACEHOLDER = "{flow}"
STAGE_PLACEHOLDER = "{stage}"
NO_FLOW = "none"
NO_STAGE = "none"
STAGE_SUFFIX = ".stage.md"
# A role defined outside the package (design §4.9c *Where flows and roles live*, TD-313): a directory
# holding `role.yml` (the `ROLE_KEYS`, `kind` among them, never `brief:`) and `template.md` (its
# mechanics, with the template slots) — the org's `~/.shiftlead/roles/<name>/` over a repo's
# `.shiftlead/roles/<name>/`, each whole, a peer of a preset. A manager's may ship
# `template_on_call.md`, its shape on call as `ON_CALL_BRIEFS` gives a preset's.
ROLE_DIR = Path(".shiftlead") / "roles"
# A path set's name (§4.9c *What is the repo's: `held:`*, TD-315): `held: {core: [...], ui: [...]}`
HELD_SET_RE = re.compile(r"[a-z0-9-]+")
ORG_ROLES_SUB = "roles"
ROLE_FILE = "role.yml"
ROLE_TEMPLATE = "template.md"
ROLE_TEMPLATE_ON_CALL = "template_on_call.md"
ENTRY_SLOTS = ("{repo}", "{type}", "{priority}", "{ledger}")
HANDED_ENTRY = {
    "{repo}": "the repo its `entry` names",
    "{type}": "the `type` its `entry` carries",
    "{priority}": "the `priority` its `entry` carries",
    "{ledger}": "that repo's ledger, a file or a directory of one file per entry (`.shiftlead.yml`'s `ledger:`, by "
    "default `docs/ledger` where it is a directory, else `docs/technical_debt.md`)",
}
# The Add entry reader's constants (design §4.3 *The shared text goes in the system prompt, the per-start text after
# it*, TD-1664): every Add entry start's `entry.md` is filled with these, so its context file is the same text for
# each and is read from the prompt cache; the values themselves open the composer (`ui/app.py` `entry_values`).
ADDED_ENTRY = {
    "{repo}": "the repo in your first message's values",
    "{type}": "the Type in your first message's values",
    "{priority}": "the Priority in your first message's values",
    "{ledger}": "the ledger in your first message's values",
}


# The layout slots (design §5 *The seams*, TD-588, TD-1011): what a built-in brief names of a repo's layout,
# never a literal of one repo's. The cadence's five (`{gate}`, `{merge}`, `{board}`, `{ledger_check}`,
# `{cadence_rules}`) and `{ledger}` fill with agent-cadence's values and have no sentence, since an unserved repo
# composes no brief; the repo's own three fill with its own or with the seam's fixed sentence, never empty text.
# `{pr}` inside `{gate}` and `{merge}` is filled after them. Recorded as text slots, so a replay fills them as the
# launch did (§6 rule 7).
LAYOUT_SLOTS = (
    "{gate}",
    "{merge}",
    "{board}",
    "{ledger}",
    "{ledger_check}",
    "{test}",
    "{lint}",
    "{design_dir}",
    "{cadence_rules}",
    "{cadence_guide}",
    *person_words.SLOTS,
)
GUIDE_SLOT = "{cadence_guide}"
PR_PLACEHOLDER = "{pr}"
# The three questions every design answers (design §4.9c *A design says what would make it not worth keeping*), one file
# of the package, taken by a template's slot. No underscore: `brief.fill` reads `none` for a record made before it
WORTH_PLACEHOLDER = "{worthkeeping}"
WORTH_FILE = "worth_keeping.md"
PR_IN_BRIEF = "<n>"
DESIGN_DIR = "docs/design/"
PIN_HEADER = "[agent-cadence]"  # a pinned repo's `docs/cadence.toml` table (dev-cadence TD-129)
SOURCE_PREFIX = "files/"  # agent-cadence's own source holds every agent-cadence path under it (§5 *The seams*)
FORGE_SCRIPT = "forge.py"  # agent-cadence's forge reader, whose `squash-message` composes step 5's squash
# The old pin's cure after step 5's line (§5 *The seams*, TD-1412): a pin older than agent-cadence TD-233 has
# neither `--trailers` nor `squash-message`, and until the repo's next sync bump its sessions merge bare.
MERGE_FALLBACK = (
    "Where the line is refused because --trailers is unrecognized or squash-message is not a choice "
    f"(a pin older than agent-cadence TD-233), merge with gh pr merge {PR_PLACEHOLDER} --squash."
)
NO_BOARD = "no board: this repo keeps none"
NO_TEST = "no test command: run what the repo's README says"
NO_LINT = "no lint command: keep to the style of the code around the change"
NO_DESIGN_DIR = "no design directory: the README and the code say what is true"


# How a node's checkout refuses a path that is there (`sessionorc.agent_common._read_capped`): a directory,
# and a file past its cap.
THERE_REFUSALS = (": not a regular file", " bytes, which is not a repo config or a brief")


# The block `{cadence_guide}` holds (design §5 *What the cadence's guide slot holds*, TD-3588): the first row that
# applies. `copies_words` is the *synced copies* row, `guide_words` the *guide* row's opening, `no_guide_words` the
# *no guide* row and `unread_words` the *not read here* row.
_FOLLOW = "Where this brief says otherwise, follow the brief."
_IN_PARTS = f"Read them in parts: they are longer than one command shows. {_FOLLOW}"
_RULE = "4.8.2"  # the rule a block shows how to read


def guide_text(text: str) -> str:
    """A guide's file as a brief holds it (§5): without its opening comment, its headings two levels down, so none
    of them stands level with a section of the brief. Nothing else of it is changed."""
    out, fenced = [], False
    for line in re.sub(r"\A\s*<!--.*?-->", "", text, count=1, flags=re.S).strip().split("\n"):
        if _FENCE_LINE.match(line):
            fenced = not fenced
        elif not fenced and _HEADING.match(line):
            line = "##" + line
        out.append(line)
    return "\n".join(out)


def cadence_guide(name: str, *, copies: bool, source: bool, cfg: RepoConfig) -> str:
    """The `{cadence_guide}` block for the guide `name` in `cfg`'s repo (design §5 *What the cadence's guide slot
    holds*, TD-3588). `copies`: the repo keeps synced copies (neither pinned nor agent-cadence's source), which have
    no tree and no launcher. The tree is read here only where `cfg.read` is None; a guide that cannot be read gives
    the *not read here* row, so it never fails a start."""
    if copies:
        return f"The rules work here goes by are §1–§4 of `{cadence.COPY_RULES}`. {_IN_PARTS}"
    venv = cfg.venv
    if source:
        rule = f"python3 {SOURCE_PREFIX}scripts/cadence_rule.py {_RULE}"
        procedure = f"under `{SOURCE_PREFIX}docs/`"
        rulebook = f"`{SOURCE_PREFIX}{cadence.COPY_RULES}`"
        print_guide = f"cat {SOURCE_PREFIX}docs/guides/{name}.md"
    else:
        rule = cadence.typed("rule", _RULE, venv=venv)
        procedure = f"with `{cadence.typed('path', 'procedures/cadence.md', venv=venv)}`"
        rulebook = f"the file `{cadence.typed('path', Path(cadence.COPY_RULES).name, venv=venv)}` prints"
        print_guide = f'cat "$({cadence.typed("path", f"guides/{name}.md", venv=venv)})"'
    no_guide = f"The rules work here goes by are §1–§4 of {rulebook}. {_IN_PARTS}"
    unread = (
        f"Run `{print_guide}` and work by the guide it prints. {_FOLLOW} Read a rule's page with `{rule}`. If the "
        f"first command is refused, this repo's agent-cadence has no such guide: {no_guide}"
    )
    if cfg.read is not None or cfg.root is None:
        return unread
    payload = cfg.root / SOURCE_PREFIX if source else cadence.tree(cfg.root)[0]
    if payload is None:
        return unread
    try:
        text = (payload / "docs" / "guides" / f"{name}.md").read_text(encoding="utf-8")
    except FileNotFoundError:
        return no_guide
    except (OSError, UnicodeDecodeError):
        return unread
    return (
        f"These are the rules work here goes by: agent-cadence's one-page guide for your role. {_FOLLOW} Read a "
        f"rule's page with `{rule}`, and find a procedure {procedure}.\n\n{guide_text(text)}"
    )


def moved_repo(cfg: RepoConfig) -> bool:
    """Whether `cfg`'s repo has moved (`ledger.is_moved`, the one test, §4.4b), its ledger read as the config was
    (`cfg.read`, a node's across the link): a directory's `README.md`, else the file. No ledger is not moved; a read
    that fails otherwise goes up, as `layout`'s seams do, since a replay would keep what was guessed."""
    if cfg.root is None:
        return False
    led = cfg.ledger if cfg.ledger.endswith(".md") else f"{cfg.ledger}/{lb.LEDGER_README}"
    path = cfg.root / led
    try:
        text = path.read_text(encoding="utf-8") if cfg.read is None else cfg.read(path)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, UnicodeDecodeError):
        return False
    except OSError as e:
        if any(why in str(e) for why in THERE_REFUSALS):
            return False
        raise
    return text is not None and ledger_mod.is_moved(text)


def layout(cfg: RepoConfig, guide: str | None = None) -> dict[str, str]:  # noqa: C901 — TD-3725
    """Each of `LAYOUT_SLOTS` for `cfg`'s repo (design §5 *The seams*, TD-1011): the cadence's slots
    agent-cadence's paths — under `files/` in agent-cadence's own source (`cadence.is_source`'s test, read with
    `there`),
    read the way the file was, `cfg.read`; in a pinned repo (`[agent-cadence]` in its `docs/cadence.toml`, no lock)
    the resolver's command as a session types it, `cadence.typed` (TD-1014), under `cfg.venv` where set —
    and `board:` and `ledger:` where the file sets them (`{board}` unset, the v3 board's directory where the checkout
    holds one, else the v2 file, TD-1881); `{test}` and `{lint}` `commands:`'s, `{design_dir}`
    the directory where the checkout holds it, each else its seam's sentence. `{merge}` is cadence step 5's
    line over the same two scripts, read from no file (`merge_line`). `{gate}` and `{merge}` still hold `{pr}`:
    the brief's text fills it last. `{cadence_guide}` is given only for a `guide` name, since it asks for the pinned
    tree (`cadence_guide`)."""

    def there(rel: str) -> bool:
        if cfg.root is None:
            return False
        path = cfg.root / rel
        if cfg.read is None:
            return path.exists()
        try:
            return cfg.read(path) is not None
        except UnicodeDecodeError:
            return True  # there, only not text
        except OSError as e:
            # across the link a directory, or a file past the cap, is refused by name — and is there;
            # any other failure (the host unreachable, a timeout) goes up: a brief is never told a
            # seam is absent because the link failed, since the replay would keep that text
            if any(why in str(e) for why in THERE_REFUSALS):
                return True
            raise

    def pinned() -> bool:
        # `[agent-cadence]` in the pin's file as the launcher reads it (TOML), and no lock, which keeps the copy read;
        # a pin it would refuse is pinned still, as `cadence.pinned` says — that repo is unserved and briefs no one
        if cfg.root is None or there(cadence.LOCK):
            return False
        path = cfg.root / cadence.PIN
        try:
            text = path.read_text(encoding="utf-8") if cfg.read is None else cfg.read(path)
        except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
            return False
        except OSError as e:
            if any(why in str(e) for why in THERE_REFUSALS):
                return True
            raise
        if text is None:
            return False
        try:
            return "agent-cadence" in tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return PIN_HEADER in (line.strip() for line in text.splitlines())

    source = any(there(mark) for mark in cadence.SOURCE_MARKS) and there(SOURCE_PREFIX.rstrip("/"))
    pre = SOURCE_PREFIX if source else ""
    by_pin = not pre and pinned()
    if by_pin:  # the resolver's command, as the session types it (TD-1014)
        venv = cfg.venv  # a container node's own, where the session types it (TD-1014)
        check = cadence.typed("run", cadence.GATE_SCRIPT, venv=venv)
        gate = f"{check} --pr {PR_PLACEHOLDER}"
        merge = merge_line(check, cadence.typed("run", FORGE_SCRIPT, "squash-message", venv=venv))
        ledger_check = cadence.typed("run", Path(cadence.COPY_LEDGER).name, "--check", venv=venv)
        rules = f"read the file `{cadence.typed('path', Path(cadence.COPY_RULES).name, venv=venv)}` prints, §1–§4"
    else:
        gate = f"python3 {pre}{cadence.COPY_GATE} --pr {PR_PLACEHOLDER}"
        merge = merge_line(f"python3 {pre}{cadence.COPY_GATE}", f"python3 {pre}scripts/{FORGE_SCRIPT} squash-message")
        ledger_check = f"python3 {pre}{cadence.COPY_LEDGER} --check"
        rules = f"read {pre}{cadence.COPY_RULES} §1–§4"
    block = {}
    if guide is not None:
        block[GUIDE_SLOT] = cadence_guide(guide, copies=not (source or by_pin), source=source, cfg=cfg)
    moved = moved_repo(cfg)
    # unset: the v3 board's directory where the checkout holds one, else the v2 file (ledgerboard v3.0, TD-1881)
    held = f"{workorders.BOARD_DIR.as_posix()}/" if there(f"{workorders.BOARD_DIR.as_posix()}/README.md") else None
    board = cfg.board or held or str(workorders.BOARD)
    if moved and not held and not there(board):
        board = NO_BOARD  # a moved repo may keep none (§4.4b *The board keeps notes, and a repo may have none*)
    return {
        **block,
        **{"{" + name + "}": person_words.passage(name, moved) for name in person_words.PASSAGES},
        "{gate}": gate,
        "{merge}": merge,
        "{board}": board,
        "{ledger}": cfg.ledger,
        "{ledger_check}": ledger_check,
        "{test}": cfg.commands.get("test") or NO_TEST,
        "{lint}": cfg.commands.get("lint") or NO_LINT,
        "{design_dir}": DESIGN_DIR if there(DESIGN_DIR) else NO_DESIGN_DIR,
        "{cadence_rules}": rules,
    }


def merge_line(check: str, squash: str) -> str:
    """Cadence step 5's line (§5 *The seams*, TD-1412) over the words that run the gate and `forge.py
    squash-message`, then its fallback sentence: one command, whose squash ends in `Merged-by:`. Only those
    words come from the caller (in a pinned repo, `cadence.typed`'s); the rest is appended as text, since
    `typed` would quote `$m` and `{pr}`."""
    pr = PR_PLACEHOLDER
    return (
        f'm=$(mktemp -d); {check} --pr {pr} --trailers "$m/gate"; {squash} {pr} --gate "$m/gate" --out "$m" '
        f'&& gh pr merge {pr} --squash --match-head-commit "$(cat "$m/sha")" --subject "$(cat "$m/subject")" '
        f'--body-file "$m/body"; r=$?; rm -rf "$m"; (exit $r) {MERGE_FALLBACK}'
    )


# **Tell me more** (design §4.9i *Tell me more*, TD-4169): the opening sentences in place of `WORK_OPENING`'s on a
# question's button, `{item}` the question's item id and `{id}` the entry it is about
WORK_TELL = (
    "I opened this session from the Queue with Tell me more on {item}, a question about {id} of {repo}'s ledger "
    "({ledger}). First explain the question to me in under 150 words, checked against the entry, its pull request "
    "and its last review, and say where you disagree with the card. Then answer what I ask. Change nothing but the "
    "answer I give you."
)
# …the closing paragraph of `work.md` on any other press, and Tell me more's in its place: how the answer is recorded
WORK_CLOSE = (
    "Read the entry, check the code and the design for what is already built or decided, and tell me in a few lines "
    "what it asks of me and what you would do first."
)
WORK_TELL_CLOSE = (
    "When I give you my answer, repeat its label back to me and then record it with `agent-cadence lift {id} --answer "
    '"<label>"`, and land it as cadence §2.4.7 has a person\'s own session do, on the branch you are on. For *Not '
    "yet*, or where the lift is refused, tell me which button on the card to press instead."
)
# …and its holder sentence: the answer is still this session's to record, the holder's work still its own
WORK_TELL_HELD = (
    "{id} is held by {name}{branch}{review}, so the work on it is that session's: read its branch and its PR, but "
    "never push to them. Recording my answer is still yours to do."
)


def work_text(
    id_: str,
    repo: str,
    ledger: str,
    why: str,
    where: str = "Inbox",
    mine: Iterable[str] = (),
    rest: Iterable[str] = (),
    item: str = "",
    walk: bool = False,
    kept: bool = False,
    card: Sequence[str] = (),
    added: str = "",
    held: Mapping[str, Any] | None = None,
    steps: Sequence[str] = (),
    tell: str = "",
) -> str:
    """`work.md` filled: the opening prompt **Start session** sends (TD-678, TD-912). `why` a key of
    `WORK_OPENING` — *yours* (`Owner: paul`), *decision* (`decision (paul)`), *step* (a moved repo's `step (paul)`),
    *card* (any other entry a
    card starts on) — `where` the page pressed on, *Inbox* or *Queue*; `mine` and `rest` the card's ids,
    *waits on me* its Decide and Do items and *the rest* its other entries, each group *none* when empty.
    `item`, pressed on a Queue card's item (TD-1246), is named by `WORK_ITEM` in the first sentence's place;
    `walk`, the header's press on a card with two or more items (TD-1340), puts `WORK_ALL` there. `kept`, an item
    pressed on a kept completed card (TD-1618), puts `WORK_ITEM_KEPT` in `WORK_ITEM`'s place, its slots the same.
    `steps`, the grouped steps' lines (TD-3497), puts `WORK_STEPS` there.
    `card`, the card's block as `cardtext.card_block` builds it (TD-1903), fills `{card}` last, so no card line is
    read as a slot; with none the slot and its blank lines go. `added`, the person's own `work.md` additions
    (`shiftlead.layers.addition`, §4.8 *The person's own additions*, TD-1016), follows the package's text, each
    part under the line naming its source; `""` adds nothing. `held`, the holder of the entry the press starts on
    (`ui.queue.card_session`'s `other`: its `name`, its claim's `branch`, `pr` and `review_pr`, the record's
    `git_branch`; TD-1984), fills `{held}` with `WORK_HELD` (*on its branch* the claim's branch, else the record's;
    *in review* the claim's `pr`, else its `review_pr`), its take-over clause left out on a kept card, and the `card`
    key's sentence reads `WORK_CARD_BESIDE`; with none `{held}` is empty."""
    text = resources.files("shiftlead").joinpath("briefs", WORK_TEMPLATE).read_text(encoding="utf-8")
    opening = WORK_CARD_BESIDE if held and why == "card" else WORK_OPENING[why]
    if item:
        read = next((r for k, r in WORK_ITEM_READ.items() if item.startswith(k)), "")
        read = read or (", in the ledger" if re.fullmatch(rf"(?:[\w.-]+#)?{entryid.ID}", item) else "")
        opening = (WORK_ITEM_KEPT if kept else WORK_ITEM).replace("{read}", read).replace("{item}", item)
    elif walk:
        opening = WORK_ALL
    if steps:  # the grouped steps' press (TD-3497): the lines in order, in the first sentences' place
        lines = all(re.fullmatch(rf"(?:[\w.-]+#)?{entryid.ID}", s) for s in steps)  # entries, not board lines
        opening = (WORK_STEPS_ENTRIES if lines else WORK_STEPS).replace("{steps}", ", ".join(steps))
    for slot, value in (("{where}", where), ("{id}", id_), ("{repo}", repo), ("{ledger}", ledger)):
        opening = opening.replace(slot, value)
    close = WORK_CLOSE
    if tell:  # **Tell me more**: the question first, and the answer recorded (§4.9i, TD-4169)
        opening, close = WORK_TELL.replace("{item}", tell), WORK_TELL_CLOSE.replace("{id}", id_)
        for slot, value in (("{id}", id_), ("{repo}", repo), ("{ledger}", ledger)):
            opening = opening.replace(slot, value)
    ids = [", ".join(mine) or "none", ", ".join(rest) or "none"]
    holder = _held(held, id_, kept, WORK_TELL_HELD if tell else "")
    for slot, value in zip(WORK_SLOTS, (opening, *ids, holder, close), strict=True):
        text = text.replace(slot, value)
    # no card: the slot and its blank lines go, one paragraph as before the slot (TD-1903)
    text = text.replace(WORK_CARD, "\n".join(card)) if card else text.replace(f"\n\n{WORK_CARD}\n\n", " ")
    return _with(text.strip(), added)


def _held(held: Mapping[str, Any] | None, id_: str, kept: bool, sentence: str = "") -> str:
    """`{held}` filled: `" "` and `WORK_HELD` where another session holds `id_`, else `""` (TD-1984)."""
    held = held or {}
    name = str(held.get("name") or "")
    if not name:
        return ""
    branch = str(held.get("branch") or held.get("git_branch") or "")
    pr = held.get("pr") or held.get("review_pr")
    text = sentence or WORK_HELD + ("" if kept else WORK_HELD_TAKE)
    for slot, value in (
        ("{branch}", f" on its branch {branch}" if branch else ""),
        ("{review}", f", in review #{pr}" if pr else ""),
        ("{name}", name),
        ("{id}", id_),
    ):
        text = text.replace(slot, value)
    return " " + text


def _with(text: str, added: str) -> str:
    """The package's text, then the person's additions after a blank line (§4.8: joined, never replaced)."""
    return f"{text}\n\n{added.strip()}" if added.strip() else text


def entry_text(
    repo: str, type_: str, priority: str, ledger: str, added: str = "", *, moved: bool | None = None, raw: bool = False
) -> str:
    """`entry.md` with its four slots filled: the rules a drafter of a new ledger entry follows. `added`, the
    person's own `entry.md` additions (`shiftlead.layers.addition`, §4.8 *The person's own additions*, TD-1016),
    follows it, unfilled — a slot word the person writes is theirs; `""` adds nothing. `moved` is the repo's
    (§4.4b, None: both roads); `raw` leaves the passage slots for a `compose` that fills them."""
    text = resources.files("shiftlead").joinpath("briefs", ENTRY_TEMPLATE).read_text(encoding="utf-8")
    if not raw:
        text = person_words.fill(text, moved)
    for slot, value in zip(ENTRY_SLOTS, (repo, type_, priority, ledger), strict=True):
        text = text.replace(slot, value)
    return _with(text.strip(), added)


# The built-in presets (design §4.8's table): each a brief template shipped with the package
# (`shiftlead/briefs/<role>.md`, `{lane}` filled at launch), a default lane shape, and its grants.
# None names a profile: profile names are the person's (§4.2a, §4.9).
PRESETS: dict[str, dict[str, Any]] = {
    "grinder": {
        "kind": "worker",
        "guide": "builder",
        "brief": "grinder.md",
        "lane": ["free-pick"],
        "grants": [],
        "icon": "wrench",
        "label": "Grinder",
        "context": WORKER_CONTEXT,
        "message": "its own card only: the entry it holds, a finding on its PR",
    },
    "hunter": {
        "kind": "worker",
        "guide": "auditor",
        "brief": "hunter.md",
        "lane": ["free"],
        "grants": [],
        "icon": "search",
        "label": "Hunter",
        "context": WORKER_CONTEXT,
        "message": "an area to look at; it files, never fixes",
    },
    "manager": {
        "kind": "manager",
        "guide": "session",
        "brief": "manager.md",
        "lane": [],
        "grants": ["control"],
        "icon": "flag",
        "label": "Manager",
        "message": "the team's work: what it picks, its pace, a member that is stuck or should stop",
    },
    # The go-between (design §4.9b, TD-075): answers teammates' questions from the record, passes the
    # rest up. No grants — it acts on no session, and identity alarms go to the person (§4.8a).
    "techlead": {
        "kind": "seat",
        "brief": "techlead.md",
        "lane": [],
        "grants": [],
        "icon": "book",
        "label": "Tech Lead",
        "message": "a PR on a held path, the architecture, or a question that is answered somewhere in the docs"
        " — an ask fills the seat",
    },
    # A seat with a trigger (design §4.9b, TD-098): hunter-shaped — checks one area every n merged
    # PRs or every so often, files what it finds, and ends. The area is its brief's, never a lane.
    "auditor": {
        "kind": "seat",
        "guide": "auditor",
        "brief": "auditor.md",
        "lane": [],
        "grants": [],
        "icon": "eye",
        "label": "Auditor",
        "context": WORKER_CONTEXT,
        "message": "what its trigger counts: the last n PRs, the period",
    },
    # The sweep (design §4.9b *The sweep*, TD-1061): a seat that runs the repo's stranded-work procedure
    # once the board's `Swept:` stamp is older than its `swept:` trigger, stamps it, and ends.
    "sweeper": {
        "kind": "seat",
        "guide": "session",
        "brief": "sweeper.md",
        "lane": [],
        "grants": [],
        "icon": "shield",
        "label": "Sweeper",
        "context": WORKER_CONTEXT,
        "message": "the board's open items: one it should verify, close or ledger",
    },
    # The fact-check (design §4.9b *The fact-check*, TD-1212): a seat filled by an ask that reads a doc-only
    # PR's head by refs and replies with a `cadence-review:` line and its findings; it writes nothing.
    "fact-checker": {
        "kind": "seat",
        "brief": "fact-checker.md",
        "lane": [],
        "grants": [],
        "icon": "eye",
        "label": "Fact-check",
        "context": WORKER_CONTEXT,
        "message": "a doc-only PR to fact-check at its head — an ask fills the seat",
    },
    # The design stage's role (design §4.8 *Role names*, TD-309): no icon and no
    # label, so no designer card's badge changes at the build.
    "designer": {
        "kind": "worker",
        "guide": "designer",
        "brief": "designer.md",
        "lane": ["design-first", "owner:designer"],
        "grants": [],
        "message": "a design-first entry, a control's shape, a screen",
    },
    # A format-3 flow's review stage (design §4.8 *Under a format-3 flow*, TD-2049): its template is the mechanics of
    # reading a pull request and recording a verdict; what to look for is the stage's brief.
    "reviewer": {
        "kind": "worker",
        "guide": "reviewer",
        "brief": "reviewer.md",
        "lane": [],
        "grants": [],
        "icon": "eye",
        "label": "Reviewer",
        "context": WORKER_CONTEXT,
        "message": "the one pull request its stage reads",
    },
    "plain": {"kind": "plain", "brief": None, "lane": [], "grants": [], "icon": None},
}
DEFAULT_ROLE = "plain"
# Reads one file by its absolute path and returns its text, or None when there is no such file;
# raises `OSError` when it exists and cannot be read. `_read_here` is this host's disk.
Reader = Callable[[Path], "str | None"]


_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE_LINE = re.compile(r"^\s*(```|~~~)")


def repeated_headings(text: str) -> list[str]:
    """The Markdown headings a filled brief carries twice (design §4.8, TD-114 *Transition*): a
    repo's brief that is still a whole brief repeats the template's own headings, and by the
    precedence rule its stale copy would win — so a start names them and goes ahead. A heuristic
    read of the text, never a guarantee against a re-worded duplicate; fenced code is skipped."""
    seen: dict[str, int] = {}
    fenced = False
    for line in text.split("\n"):
        if _FENCE_LINE.match(line):
            fenced = not fenced
            continue
        if not fenced and (m := _HEADING.match(line)):
            key = m.group(2).strip()
            seen[key] = seen.get(key, 0) + 1
    return [h for h, n in seen.items() if n > 1]


@dataclass(frozen=True)
class UnderFlow:
    """What a member started under a flow is told of it (the first shape's item 5, design §4.9c *What this replaces*):
    `text`, the `{flow}` lines (`flowdefs.under` makes them), and `stage`, its stage brief's file — None where the flow
    gives its role no stage (a manager, a member outside the flows, a seat with no review stage)."""

    text: str
    stage: Path | None = None
    brief: str | None = None  # a format-3 stage's brief and `also`, whole: fills `{stage}` in place of a file (§4.9c)


def _stage_default(template: str) -> Path | None:
    """`<stem>.stage.md` beside the installed template, the `{stage}` of a session with no flow."""
    src = Path(str(resources.files("shiftlead").joinpath("briefs", Path(template).stem + STAGE_SUFFIX)))
    return src if src.is_file() else None


def _stage_text(stage: Path, read: Reader | None) -> str:
    """A stage brief's text as `brief.fill` reads a file slot: stripped, `none` when empty. A file of
    the package is this host's own; a repo flow's is read through `read`, so a node member's is read
    on its checkout across the link (design §4.4a, TD-309) as `flowdefs.check` read it."""
    package = Path(str(resources.files("shiftlead")))
    # `flowdefs.PACKAGE_DIR` is resolved and `_stage_default` is not: either spelling is the package's
    here = read is None or any(stage.is_relative_to(p) for p in (package, package.resolve()))
    try:
        text = (_read_here if here else read)(stage)
    except OSError as e:
        raise ValueError(f"stage brief {stage} cannot be read ({e.strerror or e})") from None
    if text is None:
        raise ValueError(f"stage brief {stage} cannot be read (no such file)")
    return text.strip() or NO_STAGE


def prefixed(prompt_from: dict[str, Any] | None, block: str) -> dict[str, Any] | None:
    """`prompt_from` with the text put in front of the brief (§4.9's Project block) as `prefix`,
    which a replay puts back in front as it is: the block is the org's reach at the start, not a
    brief's file (design §6 rule 7)."""
    return {**prompt_from, "prefix": block} if prompt_from and block else prompt_from


def _read_here(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None


@dataclass
class Role:
    """A preset, resolved: what `ao new --role` and the New session form fill in from it."""

    name: str
    brief: str | None = None  # a package template name (built-in) or a repo-relative path (repo)
    lane: list[str] = field(default_factory=list)
    grants: list[str] = field(default_factory=list)
    profile: str | None = None
    icon: str | None = None  # one name from `ICONS` (§4.8), or None: the badge draws no picture
    guide: str = DEFAULT_GUIDE  # which of agent-cadence's guides its brief holds (§4.8, TD-3588), from `GUIDES`
    label: str | None = None  # the display label (§4.8 *The names*); None is the default, `display`
    message: str | None = None  # when to message it (§4.8, TD-171): one sentence, or None for none
    controllers: list[str] = field(default_factory=list)
    review: dict[str, Any] | None = None  # who reads its PRs (design §4.9b *The reader*, TD-093)
    kind: str = DEFAULT_KIND  # §4.9c (TD-309): `worker`, `seat`, `manager` or `plain`, from its definition
    context_bound: int | None = None  # tokens past which §6 rule 5 tells it to end its run (§4.8, TD-190)
    context_default: bool = False  # no layer said `context:`: the bound is `DEFAULT_CONTEXT`'s (TD-249)
    controllers_set: bool = False  # a layer said `controllers:` — an empty list then means *nobody*,
    # deliberately, and the repo's default is not fallen back to (review of PR #116)
    sources: list[str] = field(default_factory=list)  # `built-in`, `org`, `repo`: which layers spoke
    brief_source: str = ""  # which layer the brief came from: the template is read from there
    # the primer `{context}` takes where no team's `context:` gives one (§4.9d *The tech lead's primer*, TD-2530): a
    # path in the repo's checkout, as written
    primer: str | None = None
    root: Path | None = None  # the repo the role was resolved in; where a repo brief path is relative to
    defined: Path | None = None  # its directory, for a role defined in one (§4.9c, TD-313): `template.md` is there
    defined_place: str = ""  # `org` or `repo`: where `defined` is — the org's is this host's own disk
    # the config it was resolved from: the layout slots are read from it when a brief names one (TD-588)
    config: RepoConfig | None = field(default=None, repr=False, compare=False)

    @property
    def display(self) -> str:
        """What the page shows for this role: its `label:`, or the default — the role's name with
        its first letter raised (design §4.8 *The names*)."""
        return self.label or default_label(self.name)

    @property
    def source(self) -> str:
        """`built-in`, `repo`, `built-in + repo` …: for `ao roles` and the form's note."""
        return " + ".join(self.sources) or "built-in"

    @property
    def template(self) -> str | None:
        """The package template this role's brief is built on (design §4.8, TD-114): the built-in
        preset's of the same name, whatever layer spoke last — a repo's brief is a supplement to it,
        never a replacement. None for a role defined in a directory, whose template is its own
        `template.md` (`defined`, §4.9c), and for `plain`, the one role with no template, whose brief
        is then the whole brief (§4.8)."""
        return (PRESETS.get(self.name) or {}).get("brief")

    def _path(self, brief: str) -> Path:
        path = Path(brief).expanduser()
        return path if path.is_absolute() else (self.root or Path.cwd()) / path

    def _read(self, brief: str, read: Reader | None) -> str:
        path = self._path(brief)
        try:
            text = (read or _read_here)(path)
        except OSError as e:
            raise ValueError(f"role {self.name!r}: brief {path} cannot be read ({e.strerror or e})") from None
        if text is None:
            raise ValueError(f"role {self.name!r}: brief {path} cannot be read (no such file)")
        return text

    def brief_text(
        self,
        lane: list[str] | None = None,
        *,
        read: Reader | None = None,
        techlead: str | None = None,
        context: str | None = None,
        manager: str | None = None,
        supplement: str | None = None,
    ) -> str | None:
        """The opening prompt alone: `compose`'s text (below)."""
        return self.compose(
            lane, read=read, techlead=techlead, context=context, manager=manager, supplement=supplement
        )[0]

    def compose(  # noqa: C901 — TD-3725
        self,
        lane: list[str] | None = None,
        *,
        read: Reader | None = None,
        techlead: str | None = None,
        context: str | None = None,
        manager: str | None = None,
        supplement: str | None = None,
        on_call: bool = False,
        flow: UnderFlow | None = None,
        template_file: Path | None = None,
        person: list[dict[str, Any]] | None = None,
    ) -> tuple[str | None, dict[str, Any] | None]:
        """The opening prompt this role gives a session: its template with `{repo}` filled from the
        repo's brief (design §4.8 *A repo's brief is a supplement*, TD-114) — `supplement`, a path,
        when a team definition or `ao new --brief` gives one, in place of the role's own
        `roles.<name>.brief`, never beside it — then `{lane}` from `lane` (default the role's own),
        `{techlead}` with the team's seat, `{manager}` with its manager and `{context}` with the
        seat's primer — `context`, a team's `context:`, else the role's own `primer:` where its file is in the
        checkout (`primer_path`, §4.9d) — (each `none` without one), in the supplement's text as in the template's.
        A role defined in a directory (§4.9c) is composed on its own `template.md` with the same
        slots; `plain`, the one role with no template, takes the repo's brief as the whole brief, and
        None with none. `read` reads a repo's file — this host's disk by default, or
        another host's checkout across the link (design §4.4a "Teams across hosts", TD-057 step
        4b.3), a repo flow's stage brief with it; a template is always the package's own. `on_call`
        takes the template's seat shape where the package ships one (`ON_CALL_BRIEFS`: a manager on
        call, design §6 rule 3, TD-259).
        `flow` is what a member started under a team's current flow is told of it (the first shape's item 5, §4.9c *What
        this replaces*): `{flow}` and `{stage}` from it; without one, `none` and the template's `<stem>.stage.md`. Every
        preset's template wraps it, flow or none — the designer's too, since TD-310 cut its one repo brief to a
        supplement (§4.8 *Role names*). `template_file` replaces the role's
        template, composed with the same slots — the seat smoke's `--brief`, replaying an older brief (design
        §4.3 *The live smoke, unattended*, TD-1648). `person` is the person's own additions (§4.8 *The person's
        own additions*, TD-1016): `shiftlead.layers.brief_parts`, filled into `{person}` under *Your own rules*,
        `none` when no layer has one or none was read. It is filled right after `{repo}`, so a slot word the
        person writes (`{lane}`, `{gate}`) is filled as in the repo's text, on a replay alike.

        Beside the text, what it was made from (design §6 *Keeping a team running* rule 7, TD-217):
        `prompt_from = {base, slots}` — `base` the template's path as installed, or the repo's brief
        for `plain`; `slots` each placeholder, in the order it is filled, as
        `{file: <absolute path>}` (the repo's brief, whose text goes in stripped, `none` when empty) or
        `{text: …}` — so
        a replay can fill `base` again from the files as they are then. None with no text."""
        own = self.brief if self.brief and self.brief_source not in ("", "built-in") else None
        extra = supplement or own
        slots: dict[str, dict[str, str]] = {}
        template = ON_CALL_BRIEFS.get(self.template, self.template) if on_call and self.template else self.template
        default_stage: Path | None = None
        if template_file is not None:
            text, base = self._read(str(template_file), None), str(template_file)
            default_stage = _stage_default(template) if template is not None else None
        elif self.defined is not None:
            src_path = self.defined / (ROLE_TEMPLATE_ON_CALL if on_call else ROLE_TEMPLATE)
            text, base = self._defined_template(src_path, read, on_call), str(src_path)
        elif template is None:
            if not extra:
                return None, None
            text = self._read(extra, read)
            base = str(self._path(extra))
        else:
            src = resources.files("shiftlead").joinpath("briefs", template)
            text = src.read_text(encoding="utf-8")
            base = str(src)
            default_stage = _stage_default(template)
        if template_file is not None or self.defined is not None or template is not None:
            added = self._read(extra, read).strip() if extra else ""
            text = text.replace(REPO_PLACEHOLDER, added or NO_REPO)
            slots[REPO_PLACEHOLDER] = {"file": str(self._path(extra))} if extra else {"text": NO_REPO}
            if PERSON_PLACEHOLDER in text:  # a role's own template may have no place for them (§4.9c)
                if person:
                    mine, _ = brief_mod.layered(person)
                    slots[PERSON_PLACEHOLDER] = {"layers": [dict(part) for part in person]}
                else:
                    mine = NO_PERSON
                    slots[PERSON_PLACEHOLDER] = {"text": NO_PERSON}
                text = text.replace(PERSON_PLACEHOLDER, mine)
            stage = flow.stage if flow is not None else default_stage
            text = text.replace(FLOW_PLACEHOLDER, flow.text if flow is not None else NO_FLOW)
            slots[FLOW_PLACEHOLDER] = {"text": flow.text if flow is not None else NO_FLOW}
            if flow is not None and flow.brief is not None:
                text = text.replace(STAGE_PLACEHOLDER, flow.brief)
                slots[STAGE_PLACEHOLDER] = {"text": flow.brief}
            else:
                text = text.replace(STAGE_PLACEHOLDER, _stage_text(stage, read) if stage else NO_STAGE)
                slots[STAGE_PLACEHOLDER] = {"file": str(stage)} if stage else {"text": NO_STAGE}
        if self.template is not None and ENTRY_PLACEHOLDER in text:  # the techlead's template alone carries it
            handed = entry_text(*(HANDED_ENTRY[slot] for slot in ENTRY_SLOTS), raw=True)
            text = text.replace(ENTRY_PLACEHOLDER, handed)
            slots[ENTRY_PLACEHOLDER] = {"text": handed}
        if WORTH_PLACEHOLDER in text:
            src = resources.files("shiftlead").joinpath("briefs", WORTH_FILE)
            text = text.replace(WORTH_PLACEHOLDER, src.read_text(encoding="utf-8").strip())
            slots[WORTH_PLACEHOLDER] = {"file": str(src)}
        if not context and CONTEXT_PLACEHOLDER in text:  # read for no role whose template has no place for it
            context = self.primer_path(read)
        fills = (
            (TECHLEAD_PLACEHOLDER, techlead or NO_TECHLEAD),
            (MANAGER_PLACEHOLDER, manager or NO_MANAGER),
            (CONTEXT_PLACEHOLDER, context or NO_CONTEXT),
            # an owner word narrows what the home tells the member of (§6 rule 6), never its lane's words
            (LANE_PLACEHOLDER, ", ".join(_no_owner(lane if lane is not None else self.lane)) or "(none given)"),
        )
        for slot, value in fills:
            text = text.replace(slot, value)
            slots[slot] = {"text": value}
        # after every other slot, so a layout word in any text that arrived is filled and recorded
        named = [slot for slot in LAYOUT_SLOTS if slot in text]
        if named:  # read only when a brief names one: a node's files are asked across the link
            given = layout(
                self.config if self.config is not None else RepoConfig(root=self.root),
                guide=self.guide if GUIDE_SLOT in named else None,
            )
            # the passages first: one may name a layout slot (`{gate}`), which is then filled with the others
            for slot in (s for s in named if s in person_words.SLOTS):
                text = text.replace(slot, given[slot])
                slots[slot] = {"text": given[slot]}
            named = [slot for slot in LAYOUT_SLOTS if slot in text]
            # `{pr}` after the commands, so the `{pr}` a `{gate}` or `{merge}` carries is filled too; the guide's text
            # after it, since nothing of it is changed
            filled = [(slot, given[slot]) for slot in named if slot != GUIDE_SLOT]
            filled.append((PR_PLACEHOLDER, PR_IN_BRIEF))
            filled += [(slot, given[slot]) for slot in named if slot == GUIDE_SLOT]
            for slot, value in filled:
                text = text.replace(slot, value)
                slots[slot] = {"text": value}
        return text, {"base": base, "slots": slots}

    def primer_path(self, read: Reader | None = None) -> str | None:
        """The primer as `{context}` takes it (design §4.9d *The tech lead's primer*, TD-2530): `roles.<name>.primer`
        as written, where the file is in the checkout — read through `read`, so a node's is asked across the link,
        never this host's disk at the same path; None with none named or a named file that is not there. A read that
        fails otherwise raises as any unreadable brief does."""
        if not self.primer:
            return None
        path = self._path(self.primer)
        try:
            text = (read or _read_here)(path)
        except OSError as e:
            raise ValueError(f"role {self.name!r}: primer {path} cannot be read ({e.strerror or e})") from None
        return self.primer if text is not None else None

    def primer_missing(self, read: Reader | None = None) -> bool:
        """Whether a primer is named and its file is not in the checkout (the log line of §4.9d)."""
        return bool(self.primer) and self.primer_path(read) is None

    def _defined_template(self, path: Path, read: Reader | None, on_call: bool) -> str:
        """A defined role's template (§4.9c): the org's read on this host, a repo's through `read`
        (a node's checkout across the link). A manager with no `template_on_call.md` is a standing
        manager only."""
        reader = _read_here if self.defined_place == "org" else (read or _read_here)
        try:
            text = reader(path)
        except (OSError, UnicodeDecodeError) as e:
            raise ValueError(
                f"role {self.name!r}: {path} cannot be read ({getattr(e, 'strerror', None) or e})"
            ) from None
        if text is None:
            if on_call:
                raise ValueError(
                    f"role {self.name!r}: no {ROLE_TEMPLATE_ON_CALL} in {self.defined} — without one it can be a "
                    "standing manager only (design §4.9c)"
                )
            raise ValueError(f"role {self.name!r}: no {ROLE_TEMPLATE} in {self.defined} (design §4.9c)")
        return text

    def bound_for(self, unattended: bool) -> int | None:
        """The bound a session started by hand in this role is given (design §4.8 *The bound has two
        layers*, TD-249): what the role's definition wrote, always; the default of a role that wrote
        none only for an unattended session — a person's own is never told it is over a bound nobody
        set. One rule for `ao new`, the New session form and Add entry's *Open a session*."""
        return None if self.context_default and not unattended else self.context_bound

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "brief": self.brief,
            "primer": self.primer,
            "lane": list(self.lane),
            "grants": list(self.grants),
            "profile": self.profile,
            "icon": self.icon,
            "guide": self.guide,
            "label": self.display,
            "message": self.message,
            "context_bound": self.context_bound,
            "context_default": self.context_default,
            "controllers": list(self.controllers),
            "source": self.source,
        }


@dataclass
class RepoConfig:
    root: Path | None = None  # the directory the file was looked for in
    path: Path | None = None  # the file itself, when it exists
    unattended: dict[str, Any] | None = None  # the whole block, or None: no unattended mode
    roles: dict[str, dict[str, Any]] = field(default_factory=dict)  # the repo's own overrides, per key
    controllers: list[str] = field(default_factory=list)
    ledger: str = DEFAULT_LEDGER  # as resolved by `load` when unset: the checkout's `docs/ledger` or the v1 file
    ledger_set: bool = False  # the file names `ledger:` (§5): unset, `ledger` is the default rule's
    ready_when: list[str] = field(default_factory=lambda: list(DEFAULT_READY_WHEN))
    commands: dict[str, str] = field(default_factory=dict)  # name → command; `test`, `lint` fill the briefs (§5)
    teams: dict[str, Any] = field(default_factory=dict)  # §4.9; read by the team step, passed through here
    # §5 `promote:` (§6 *Promote*, TD-120): `{run, check}`, accepted and checked now so writing the
    # designed block does not break `ao new` in that repo; `sessionorc.promote` runs it at the home (TD-132)
    promote: dict[str, str] | None = None
    # §5 `about:` (§4.9f *The accounts*, TD-3634): what this repo is, in a line, cut at 300. None: unset. The home
    # reads it at origin's default branch with the repo's facts (`sessionorc.accounts.repo_about`)
    about: str | None = None
    # §5 *The seams*: keys accepted and read by nothing, which `ao org check` names — `gate:` (TD-1011)
    gone: list[str] = field(default_factory=list)
    # §5 *The seams* `worktree_setup:` (TD-589): the command run in each new worktree; `sessionorc.gitinfo`
    # runs it at the worktree's creation. None: unset — the default is `scripts/hydrate_worktree.sh` where it exists,
    # the pinned tree's in a pinned repo (TD-1044)
    worktree_setup: str | None = None
    # §5 *The seams* `board:` (TD-587): the person's board, relative to the repo; `sessionorc.board.board_path`
    # reads it. None: unset — the default is `docs/user_attention.md` (a v3 board's stub, or a v2 file) where it
    # exists, else the directory `docs/user_attention/` (ledgerboard v3.0, TD-1881); `layout`'s `{board}` names the
    # directory where it exists
    board: str | None = None
    # §5 `settle:` (§4.4 *A new entry settles before it is pickable*, TD-710): Kind → duration as written,
    # read by the home (`sessionorc.settle.repo_settle`) over the install's key by key; `{}` when unset
    settle: dict[str, str] = field(default_factory=dict)
    # §4.9c (TD-309): the repo's held paths, top level — what a flow's review stage waits for. None:
    # the key is absent (a review stage then has nothing to hold); never an empty list
    held: list[str] | None = None
    # §4.9c (TD-315): `held:` written as a mapping of named sets, `{core: [...], ui: [...]}` — a review
    # stage's `held: <set>` names one; None when `held:` is a list (or absent). `held` is then their union
    held_sets: dict[str, list[str]] | None = None
    # §4.9c (TD-3160): what the repo sets of a built-in flow's audits, as written, whatever it is: `flow3.lay` judges it
    # with the flow it sets, so no value of it stops a launch. `flows_set`: the file names the key
    flows: Any = None
    flows_set: bool = False
    # how the repo's files were read (`load`'s `read`): its role directories are read the same way (§4.9c)
    read: Reader | None = field(default=None, repr=False, compare=False)
    # §5 *The seams* (TD-1014): the venv a pinned repo's briefs name the resolver's command in — a container
    # node's own (`containers.INSIDE_VENV`), set by the team's launch there; None: this install's Python
    venv: str | None = field(default=None, repr=False, compare=False)


@lru_cache(maxsize=64)
def _parsed(text: str) -> Any:
    return yaml.safe_load(text)


def parse_yaml(text: str) -> Any:
    """`yaml.safe_load(text)`, parsed once per text (TD-896): a team's plan reads its repo's
    `.shiftlead.yml` once per member and every flow's files again, and the pure-Python parse was
    ~11 ms a read — some 100 ms of every Org and Repo page load. Each caller gets its own copy, so
    nothing it changes reaches the next; a text that does not parse raises `yaml.YAMLError` every time, one nested past
    the parser's depth among them (TD-2135), so every caller that reads a bad file as a problem reads that one too."""
    try:
        return copy.deepcopy(_parsed(text))
    except RecursionError:
        raise yaml.YAMLError("nested too deeply to read") from None


def load(repo_root: Path | str, *, read: Reader | None = None) -> RepoConfig:
    """`<repo>/.shiftlead.yml`, or the defaults when there is none. `read` is how the file is read:
    this host's disk by default, another host's checkout across the link for a team started there
    (TD-057 step 4b.3) — one loader for both, `load_text`."""
    root = Path(repo_root).expanduser()
    reader = read or _read_here
    path = root / FILE
    cfg = load_text(reader(path), root, path=path)
    cfg.read = read
    _resolve_ledger(cfg, read)
    for name in cfg.roles:
        # an overlay is not a definition (design §4.9c): a key naming no preset and no directory is refused
        if name not in PRESETS and definition(cfg, name) is None:
            raise ValueError(f"{cfg.path}: `roles`.{name}: {_unknown(cfg, name)}")
    return cfg


def _resolve_ledger(cfg: RepoConfig, read: Reader | None) -> None:
    """The unset `ledger:` resolved once, here, by `sessionorc.ledger`'s default rule (§4.4 *Either layout*,
    TD-1146): `docs/ledger` where it is a directory in the checkout, else `docs/technical_debt.md`. A checkout
    read across a link (`read`) is asked for the directory's `README.md`, which every v2 ledger carries."""
    if cfg.ledger_set or cfg.root is None:
        return
    if read is None:
        cfg.ledger = ledger_mod.ledger_default(cfg.root)
    else:
        v2 = read(cfg.root / ledger_mod.LEDGER_DIR_REL / lb.LEDGER_README) is not None
        cfg.ledger = ledger_mod.LEDGER_DIR_REL if v2 else ledger_mod.DEFAULT


def load_text(text: str | None, repo_root: Path | str, *, path: Path | None = None) -> RepoConfig:
    """A repo's config from the text of its `.shiftlead.yml` (None: the file is not there — the
    defaults), wherever that text was read."""
    root = Path(repo_root).expanduser()
    path = path or root / FILE
    cfg = RepoConfig(root=root)
    if text is None:
        return cfg
    cfg.path = path
    try:
        data = parse_yaml(text)
    except yaml.YAMLError as e:
        raise ValueError(f"{path}: not valid YAML ({e})") from None
    if data is None:
        return cfg
    if not isinstance(data, dict):
        raise ValueError(f"{path}: the top level must be a mapping of keys, not {type(data).__name__}")
    for key, value in data.items():
        _apply(cfg, str(key), value, path)
    return cfg


def discover(start: Path | str) -> RepoConfig:
    """The config for the repo `start` is in: the nearest `.shiftlead.yml` walking up from `start`
    (a worktree carries the checked-in file, so a session's own directory finds it), stopping at
    the first `.git` — a directory session has no repo file and gets the defaults for its own dir."""
    here = Path(start).expanduser().resolve()
    for d in (here, *here.parents):
        if (d / FILE).is_file():
            return load(d)
        if (d / ".git").exists():
            cfg = RepoConfig(root=d)
            _resolve_ledger(cfg, None)
            return cfg
    return RepoConfig(root=here)


def _apply(cfg: RepoConfig, key: str, value: Any, path: Path) -> None:  # noqa: C901 — TD-3725
    where = f"{path}: `{key}`"
    if key == "ledger":
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{where} must be a non-empty string")
        cfg.ledger, cfg.ledger_set = value.strip().rstrip("/") or value.strip(), True
    elif key == "about":
        if not isinstance(value, str):
            raise ValueError(f"{where} must be a line of text, what this repo is (design §5)")
        cfg.about = settings_mod.clip_about(value) or None
    elif key == "unattended":
        if value is None:
            cfg.unattended = None
        elif not isinstance(value, dict):
            raise ValueError(f"{where} must be a mapping (workers, brief, window, …)")
        else:
            cfg.unattended = dict(value)
    elif key == "roles":
        blocks = _mapping(value, where)
        cfg.roles = {name: _role_block(name, raw, where) for name, raw in blocks.items()}
    elif key == "controllers":
        cfg.controllers = _str_list(value, where)
    elif key == "ready_when":
        cfg.ready_when = _str_list(value, where)
    elif key == "commands":
        cfg.commands = _commands(value, where)
    elif key == "teams":
        cfg.teams = _mapping(value, where)
    elif key == "flows":
        cfg.flows, cfg.flows_set = value, True  # judged with the flow it sets, never here (§4.9c, TD-3160)
    elif key == "promote":
        cfg.promote = _promote(value, where)
    elif key == "gate":
        cfg.gone.append(key)  # the gate is agent-cadence's script, no key (§5 *The seams*, TD-1011)
    elif key == "board":
        if not isinstance(value, str) or not value.strip() or not workorders.inside(Path(value.strip())):
            raise ValueError(
                f"{where} must be the board file's path from the repo's root, inside it (design §5 *The seams*)"
            )
        cfg.board = value.strip()
    elif key == "worktree_setup":
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{where} must be a command, run in each new worktree (design §5 *The seams*)")
        cfg.worktree_setup = value.strip()
    elif key == "settle":
        try:
            cfg.settle = settle_mod.parse(value if value is not None else {})
        except ValueError as e:
            raise ValueError(f"{where}: {e} (design §5 `settle:`)") from None
    elif key == "held" and isinstance(value, dict):
        sets: dict[str, list[str]] = {}
        for name, globs in value.items():
            name = str(name)
            if not HELD_SET_RE.fullmatch(name):
                raise ValueError(f"{where}.{name}: a path set's name is a word of lower-case letters, digits and -")
            sets[name] = _str_list(globs, f"{where}.{name}")
            if not sets[name]:
                raise ValueError(f"{where}.{name} names no path — a set that holds nothing is no set (design §4.9c)")
        if not sets:
            raise ValueError(f"{where} names no path set — a review that holds nothing is no key (design §4.9c)")
        cfg.held_sets = sets
        cfg.held = list(dict.fromkeys(g for globs in sets.values() for g in globs))
    elif key == "held":
        held = _str_list(value, where)
        if not held:
            raise ValueError(f"{where} names no path — a review that holds nothing is no key (design §4.9c)")
        cfg.held = held
    elif key == "anchor" and value is False:
        pass  # says what is now true, so it is read and passed over (§5, §4.9b *No anchor seat*, TD-757)
    elif key in RETIRED:
        raise ValueError(f"{where} is not a `.shiftlead.yml` key any more (design §5): {RETIRED[key]}")
    else:
        raise ValueError(f"{where} is not a `.shiftlead.yml` key (design §5)")


def _mapping(value: Any, where: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be a mapping")
    return {str(k): v for k, v in value.items()}


PROMOTE_KEYS = ("run", "check")
PROMOTE_OPTIONAL = ("smoke",)  # run once `check` reads the commit (§6 *The smoke*, TD-804)
EACH_HOME = "each_home"  # `true`: `run` installs a copy of the home it runs on (§4.4c, TD-3958)


def _promote(value: Any, where: str) -> dict[str, Any] | None:
    """`promote: {run, check[, smoke, each_home]}` (design §5): `run` and `check` both, `smoke` optional, each a
    command, a non-empty string; `each_home` `true` or `false`. `auto` is not this file's: it is the person's switch, in
    `settings.yml` (§5, the Settings page)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be a mapping ({', '.join(PROMOTE_KEYS)})")
    out: dict[str, Any] = {}
    for k, v in value.items():
        k = str(k)
        if k == EACH_HOME:
            if not isinstance(v, bool):
                raise ValueError(f"{where}.{k} must be true or false")
            out[k] = v
            continue
        if k == "auto":
            raise ValueError(f"{where}.auto is not this file's: it is `repos.<repo>.promote.auto` in settings.yml")
        if k not in PROMOTE_KEYS + PROMOTE_OPTIONAL:
            keys = (*PROMOTE_KEYS, *PROMOTE_OPTIONAL, EACH_HOME)
            raise ValueError(f"{where}.{k} is not a promote key ({', '.join(keys)})")
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"{where}.{k} must be a command, a non-empty string")
        out[k] = v.strip()
    missing = [k for k in PROMOTE_KEYS if k not in out]
    if missing:
        raise ValueError(f"{where} needs {' and '.join(missing)} (design §5)")
    return out


def _str_list(value: Any, where: str) -> list[str]:
    """`[a, b]` or a single `a` (a lane written as `free-pick`, say) → the list; nothing else."""
    if value is None:
        return []
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not all(isinstance(x, str) and x.strip() for x in items):
        raise ValueError(f"{where} must be a list of names")
    return [x.strip() for x in items]


def _commands(value: Any, where: str) -> dict[str, str]:
    """`commands:` (design §5 *The seams*): a mapping of name to command — `test: pdm run test` — or the
    older list of `{name, run}` entries, read as the same mapping."""
    if value is None:
        return {}
    if isinstance(value, dict):
        out: dict[str, str] = {}
        for name, run in value.items():
            if not isinstance(run, str) or not run.strip():
                raise ValueError(f"{where}.{name} must be a command")
            out[str(name)] = run.strip()
        return out
    if not isinstance(value, list):
        raise ValueError(f"{where} must be a mapping of name to command (`test: pdm run test`)")
    out = {}
    for i, entry in enumerate(value):
        if not isinstance(entry, dict) or not entry.get("name") or not entry.get("run"):
            raise ValueError(f"{where}[{i}] needs `name` and `run`")
        out[str(entry["name"])] = str(entry["run"])
    return out


def _role_block(name: str, raw: Any, where: str) -> dict[str, Any]:  # noqa: C901 — TD-3725
    """One `roles.<name>:` entry, checked per key; only the keys given are kept, so the merge in
    `resolve_role` overrides exactly what the file says and nothing more."""
    here = f"{where}.{name}"
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{here} must be a mapping ({', '.join(ROLE_KEYS)})")
    out: dict[str, Any] = {}
    for k, v in raw.items():
        k = str(k)
        if k not in ROLE_KEYS:
            raise ValueError(f"{here}.{k} is not a role key ({', '.join(ROLE_KEYS)})")
        if k == "kind":
            raise ValueError(
                f"{here}.kind: a role's kind is its definition's — a preset's — and no overlay changes it "
                "(design §4.9c)"
            )
        if k in ("brief", "profile", "primer"):
            if v is not None and (not isinstance(v, str) or not v.strip()):
                raise ValueError(f"{here}.{k} must be a string")
            out[k] = v.strip() if isinstance(v, str) else None
        elif k == "icon":
            # One name from the set the UI ships (§4.8): checked when the file is read, exactly as a
            # grant is, so a typo is a line naming the key and never a blank badge on the page.
            if v is not None and (not isinstance(v, str) or not v.strip()):
                raise ValueError(f"{here}.icon must be a string")
            name = v.strip() if isinstance(v, str) else None
            if name in RESERVED_ICONS:
                raise ValueError(f"{here}.icon: {name!r} is {RESERVED_ICONS[name]}")
            if name is not None and name not in ICONS:
                raise ValueError(f"{here}.icon: unknown icon {name!r} (known: {', '.join(ICONS)})")
            out[k] = name
        elif k == "guide":
            # §4.8 *A brief carries its role's guide to the cadence*: one of the five; `null` is the default's
            if v is not None and v not in GUIDES:
                raise ValueError(f"{here}.guide: unknown guide {v!r} (known: {', '.join(GUIDES)})")
            out[k] = v
        elif k == "label":
            # a person's own words for the badge (§4.8 *The names*): one line of text, bounded so a
            # badge stays a badge; drawn escaped, and nothing keys on it (§9 invariant 9)
            if v is not None and (not isinstance(v, str) or not v.strip() or "\n" in v):
                raise ValueError(f"{here}.label must be one line of text")
            if isinstance(v, str) and len(v.strip()) > LABEL_CAP:
                raise ValueError(f"{here}.label is longer than {LABEL_CAP} characters")
            out[k] = v.strip() if isinstance(v, str) else None
        elif k == "message":
            # §4.8 *A role says when to message it* (TD-171): one sentence, checked as `label:` is;
            # `null` (or an empty string) takes a built-in's default away
            if v is not None and (not isinstance(v, str) or "\n" in v):
                raise ValueError(f"{here}.message must be one line of text")
            if isinstance(v, str) and len(v.strip()) > MESSAGE_CAP:
                raise ValueError(f"{here}.message is longer than {MESSAGE_CAP} characters")
            out[k] = v.strip() or None if isinstance(v, str) else None
        elif k == "prompts":
            # §4.8 *A role carries no prompts* (TD-3247, built by TD-3248): accepted and read by nothing; only that
            # it was set is kept, so `ao org check` can name the file the block came from
            out[k] = True
        elif k == "review":
            # §4.9b *The reader* (TD-093): checked by the one function the host agent also applies,
            # so a typo is a line naming the key when the file is read, never a PR nobody holds
            try:
                out[k] = normalize_review(v, chain=False)
            except ValueError as e:
                raise ValueError(f"{here}.{e}") from None
        elif k == "context":
            # §4.8 *A role has a context bound* (TD-190): `{bound: 200k}`, or `none` to take a
            # built-in's away — checked by the one function the host agent's create applies too
            try:
                out[k] = {"bound": normalize_context(v)}
            except ValueError as e:
                raise ValueError(f"{here}.{e}") from None
        elif k == "grants":
            grants = _str_list(v, f"{here}.grants")
            grants = list(dict.fromkeys(grants))
            if bad := [g for g in grants if g not in GRANTS]:
                raise ValueError(f"{here}.grants: unknown grant {bad[0]!r} (known: {', '.join(GRANTS)})")
            out[k] = grants
        else:  # lane, controllers
            out[k] = _str_list(v, f"{here}.{k}")
    return out


def default_label(name: str) -> str:
    """A role's label when nothing gives one: its name with its first letter raised."""
    return name[:1].upper() + name[1:]


def held_for(cfg: RepoConfig, name: str = "") -> list[str] | None:
    """The paths a review stage holds in `cfg`'s repo (§4.9c): its set `name`'s, or with none named
    every held path (the list, or the union of the sets). None: the repo defines no such set."""
    if not name:
        return list(cfg.held) if cfg.held else None
    return list((cfg.held_sets or {}).get(name) or []) or None


def org_roles_dir() -> Path:
    """The org's role directories (design §4.9c, TD-313): the home's `roles/`, every team's to use."""
    return paths.home() / ORG_ROLES_SUB


def _dir_names(base: Path, *, any_dir: bool = False) -> list[str]:
    """The role directories under `base` on this host, by name: each a directory holding `role.yml`
    (`any_dir`: every directory, so `visible` names one that lacks it)."""
    try:
        return sorted(
            p.name
            for p in base.iterdir()
            if not p.name.startswith(".") and ((p / ROLE_FILE).is_file() or (any_dir and p.is_dir()))
        )
    except OSError:  # no such directory, or unreadable: none listed here
        return []


def org_role(name: str) -> bool:
    """Whether `name` is defined by the org's directory — not a preset, and the org's `roles/<name>/`
    holds `role.yml` — so a team on a node cannot use it (§4.9c: the org's directories are the home's)."""
    return name not in PRESETS and _plain_name(name) and (org_roles_dir() / name / ROLE_FILE).is_file()


def _plain_name(name: str) -> bool:
    return bool(name) and "/" not in name and "\\" not in name and not name.startswith(".")


def definition(cfg: RepoConfig, name: str) -> tuple[str, Path, str] | None:
    """Where the role `name` is defined outside the package (§4.9c), the org's over a repo's, whole:
    `(place, directory, role.yml's text)`, or None — a preset's name is never read from a directory
    (a directory taking one is refused: `visible`). The org's is read on this host; a repo's
    through `cfg.read`, as its `.shiftlead.yml` was."""
    if name in PRESETS or not _plain_name(name):
        return None
    for place, base, reader in (
        ("org", org_roles_dir(), _read_here),
        ("repo", Path(cfg.root) / ROLE_DIR if cfg.root is not None else None, cfg.read or _read_here),
    ):
        if base is None:
            continue
        d = base / name
        try:
            text = reader(d / ROLE_FILE)
        except (OSError, UnicodeDecodeError) as e:
            raise ValueError(f"{d / ROLE_FILE} cannot be read ({getattr(e, 'strerror', None) or e})") from None
        if text is not None:
            return place, d, text
    return None


def _defined_block(name: str, place: str, d: Path, text: str, read: Reader | None) -> dict[str, Any]:
    """A role directory's `role.yml` read as a `roles:` entry is, with its `kind` (§4.9c): a
    `brief:` refused — the directory's `template.md` is its mechanics — and the template required."""
    where = f"{d / ROLE_FILE}"
    try:
        data = parse_yaml(text)
    except yaml.YAMLError as e:
        raise ValueError(f"{where}: not valid YAML ({e})") from None
    data = {} if data is None else data
    if not isinstance(data, dict):
        raise ValueError(f"{where}: the top level must be a mapping ({', '.join(ROLE_KEYS)})")
    data = {str(k): v for k, v in data.items()}
    if "brief" in data:
        raise ValueError(
            f"{where}: `brief:` is not a defined role's — its mechanics are its {ROLE_TEMPLATE}, and a repo's "
            f"supplement for it is that repo's `roles.{name}.brief` (design §4.9c)"
        )
    kind = data.pop("kind", DEFAULT_KIND)
    if kind not in KINDS:
        raise ValueError(f"{where}: kind {kind!r} is not a kind ({', '.join(KINDS)})")
    block = _role_block(name, data, f"{where}: roles")
    block["kind"] = kind
    try:
        template = (_read_here if place == "org" else (read or _read_here))(d / ROLE_TEMPLATE)
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"{d / ROLE_TEMPLATE} cannot be read ({getattr(e, 'strerror', None) or e})") from None
    if template is None:
        raise ValueError(
            f"{d}: no {ROLE_TEMPLATE} — a role directory holds {ROLE_FILE} and its template (design §4.9c)"
        )
    return block


def visible(roots: Collection[Path | str] = ()) -> list[dict[str, Any]]:
    """Every role directory this host can see (§4.7 `ao org`, §4.9c), as `flowdefs.visible` lists
    flows: the org's, then each checkout's in `roots`, each `{name, source, usable, problems}` —
    `source` its directory. A directory taking a preset's name is not usable (a preset is redefined
    by key only); a repo's the org's shadows is listed with `shadowed` set, never read; one that is
    not whole (its `role.yml` not a role, no `template.md`) is not usable, with the reason."""
    out: list[dict[str, Any]] = []
    org_names = _dir_names(org_roles_dir())
    places = [("org", org_roles_dir())] + [("repo", Path(r).expanduser() / ROLE_DIR) for r in roots]
    for place, base in places:
        for name in _dir_names(base, any_dir=True):
            d = base / name
            row: dict[str, Any] = {"name": name, "source": str(d), "usable": False, "problems": []}
            if name in PRESETS:
                row["problems"] = [f"{d}: {name} is a preset's name — a preset is redefined by key only (design §4.9c)"]
            elif place == "repo" and name in org_names:
                row["shadowed"] = f"not read: the org's role {name} ({org_roles_dir() / name}) is the role"
            elif not (d / ROLE_FILE).is_file():
                row["problems"] = [f"{d}: no {ROLE_FILE} — a role directory holds {ROLE_FILE} and {ROLE_TEMPLATE}"]
            else:
                try:
                    block = _defined_block(name, place, d, _read_here(d / ROLE_FILE) or "", None)
                except (OSError, ValueError) as e:
                    row["problems"] = [str(e)]
                else:
                    row["usable"] = True
                    # a `prompts:` it still sets is read by nothing (§4.8 *A role carries no prompts*, TD-3248)
                    row["prompts"] = bool(block.get("prompts"))
            out.append(row)
    return out


def _unknown(cfg: RepoConfig, name: str) -> str:
    where = f" in {cfg.root}" if cfg.root is not None else ""
    return (
        f"unknown role {name!r} — no preset, no {org_roles_dir() / name}/ and no {ROLE_DIR / name}/{where} "
        "(an overlay is not a definition, design §4.9c)"
    )


def role_names(cfg: RepoConfig, roles_overlay: dict[str, dict[str, Any]] | None = None) -> list[str]:
    """Every role that resolves here: the built-ins first, then the org's role directories, then the
    repo's (§4.9c), each once — an overlay's key adds none, since it defines nothing. A repo read
    across the link lists the directories its own `roles:` names; this host's lists them all."""
    repo = _dir_names(Path(cfg.root) / ROLE_DIR) if cfg.root is not None and cfg.read is None else []
    named = list(cfg.roles) if cfg.read is not None else []  # `load` refused a key naming no definition
    return list(dict.fromkeys([*PRESETS, *_dir_names(org_roles_dir()), *repo, *named]))


def resolve_role(cfg: RepoConfig, name: str, roles_overlay: dict[str, dict[str, Any]] | None = None) -> Role:  # noqa: C901 — TD-3725
    """The role's definition — a preset, else the org's role directory, else the repo's (§4.9c,
    TD-313), whole — then `roles_overlay` (`org.yml`'s `roles:`) < the repo's `roles:`, per key.
    An unknown name — a key no preset and no directory defines among them — is a `KeyError` naming
    it, the directories that would define it, and what would have resolved; a directory that is not
    whole is a `ValueError`."""
    found = definition(cfg, name)
    defined = _defined_block(name, found[0], found[1], found[2], cfg.read) if found else None
    if name not in PRESETS and defined is None:
        raise KeyError(f"{_unknown(cfg, name)}; known: {', '.join(role_names(cfg, roles_overlay))}")
    layers = [
        ("built-in", PRESETS.get(name)),
        (f"{found[0]} role" if found else "", defined),
        ("org", (roles_overlay or {}).get(name)),
        ("repo", cfg.roles.get(name)),
    ]
    spoke = [(src, block) for src, block in layers if block is not None]
    role = Role(name=name, root=cfg.root, config=cfg)
    if found:
        role.defined_place, role.defined = found[0], found[1]
    for src, block in spoke:
        role.sources.append(src)
        if "kind" in block:  # a preset's alone: `_role_block` refuses it in an overlay
            role.kind = block["kind"]
        if "brief" in block:
            role.brief, role.brief_source = block["brief"], src
        if "primer" in block:  # the tech lead's primer (§4.9d), layered as `brief:` is
            role.primer = block["primer"]
        if "lane" in block:
            role.lane = list(block["lane"])
        if "grants" in block:
            role.grants = list(block["grants"])
        if "profile" in block:
            role.profile = block["profile"]
        if "icon" in block:
            role.icon = block["icon"]
        if "label" in block:
            role.label = block["label"]
        if "guide" in block:
            role.guide = block["guide"] or DEFAULT_GUIDE
        if "message" in block:
            role.message = block["message"]
        if "review" in block:
            # every layer through the one check — the org's `roles:` is checked when read too (TD-149), and
            # `normalize_review` is idempotent, so a second pass over its output changes nothing
            try:
                role.review = normalize_review(block["review"], chain=False)
            except ValueError as e:
                raise ValueError(f"{src} roles.{name}.{e}") from None
        if "context" in block:
            try:
                role.context_bound = normalize_context(block["context"])
            except ValueError as e:
                raise ValueError(f"{src} roles.{name}.{e}") from None
        if "controllers" in block:
            role.controllers, role.controllers_set = list(block["controllers"]), True
    if not any("context" in block for _, block in spoke):
        # no layer spoke: the default (§4.8 *The bound has two layers*); `context: none` is a layer speaking
        role.context_bound, role.context_default = normalize_context(DEFAULT_CONTEXT), True
    return role


def roles(cfg: RepoConfig, roles_overlay: dict[str, dict[str, Any]] | None = None) -> list[Role]:
    """Every role resolved, for `ao roles` and the form's pick-list. A role directory that is not
    whole is left out, never an error: one broken directory must not empty every pick-list, and
    `ao org check` names it (`visible`)."""
    out = []
    for n in role_names(cfg, roles_overlay):
        try:
            out.append(resolve_role(cfg, n, roles_overlay))
        except (KeyError, ValueError):
            if n in PRESETS:  # a preset's own keys: the overlay's error is the person's to see
                raise
    return out


def unread(path: Path) -> str | None:
    """A `Reader` for a directory whose files are not read from here (the New session form's config of
    a directory outside any checkout on another host, `ui.app.config_on`): nothing in it is read,
    rather than this host's disk at the same path."""
    return None
