"""A session started for one run of an audit, and what it is told (design §4.9c *Audits start on a clock*, act 6,
TD-2053).

An audit's session is a stage's session in all but its work (`stage_start`): the same mechanics and the same `ao
stage end`, the repo's rules, and the audit's brief with its `also` (`stage_start.brief_for`: `docs`, `tests`,
`code`, `waste`, or one of the person's own). It runs in the `auditor` role (§4.8) on the audit's own `model`, from
the team's checkout on the team's host, with its lease as its one lane (`audit:<team>/<audit>`,
`stage_audit.lease_ref`), and names no `controllers`. Its outcomes are `findings-filed`, `nothing-found` and
`other`. Nothing calls `launch` until an audit's start is wired into the tick, and `stage_start.start` starts
nothing before the team's started mark (TD-2065).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sessionorc import ledger as ledger_mod
from shiftlead import audit_globs, code_size, coverage, flow3, repoconfig, teams
from shiftlead import org as orgmod
from shiftlead.stage_audit import fix_branch, fixes_of, lease_ref
from shiftlead.stage_start import StageLaunch, brief_for

AUDIT_TEMPLATE = Path(__file__).resolve().parent / "briefs" / "audit.md"
ROLE = "auditor"


def audit_of(doc: Mapping[str, Any], name: str) -> dict[str, Any]:
    """The audit of `doc` named `name`, by its key."""
    for a in doc.get("audits") or []:
        if isinstance(a, Mapping) and flow3.key_of(a.get("name")) == flow3.key_of(name):
            return dict(a)
    raise teams.TeamError(f"this flow has no audit {name!r}")


def name_of(team: str, audit: Mapping[str, Any]) -> str:
    """The session's name, which no stage's or job's takes: `audit-<team>-<audit's key>`."""
    return f"audit-{flow3.key_of(team)}-{flow3.key_of(audit.get('name'))}"


def told(  # noqa: C901 — TD-3724
    audit: Mapping[str, Any],
    *,
    team: str,
    base: str | None,
    came: str | None = None,
    read_from: str | None = None,
    measured: Mapping[str, Any] | None = None,
    branch: str | None = None,
    size: Mapping[str, Any] | None = None,
    ledger: str = "",
    listed: Mapping[str, Any] | None = None,
) -> str:
    """How the run is taken and ended: the `{flow}` of its session's prompt. Its range is said as both commits and the
    audit's `touching:` pathspecs (§4.9c *The run reads from `read_from` to its base*, TD-3037). Under `coverage:` the
    figures the home measured, the result file's path and `--waive <file>` among the end's options (§4.9c *Coverage*,
    TD-3040). An audit with `fixes:` is told the run's fix branch `branch` (`stage_audit.fix_branch`), the paths it may
    change there, and `--fix-pr` (§4.9c *An audit may fix the docs itself*, TD-3039). Under `size:` the code's size as
    the home read it (`size`, or why it could not be read) and what is to be done with it, `ledger` the repo's
    `ledger:` (*The home measures the code's size*, TD-3675). Under `list:` the day of the last start, the last ends
    (`listed`, `{last, ends}`) and the cap, in place of the range and of `batch:`'s words (*An audit looks for work
    that earns too little*, TD-3645)."""
    cap, one = flow3.batch_of(audit), flow3.list_of(audit)
    cfg = coverage.config_of(audit)
    fixes = fixes_of(audit) if branch else None
    keep = "change nothing but the wording `fixes:` allows, on that branch alone" if fixes else "fix nothing"
    lines = [f"You hold one run of the audit **{audit['name']}** of team {team}, every {audit['every']}."]
    if one is not None:
        lines.append(
            f"You look where your brief says, and {keep}. What you bring the person is **one list**, one entry of at "
            f"most {one} findings, ranked: its id from `ao td reserve`, filed with `ledger.py new`, blocked by "
            "`decision (<person>)`, with an `**Ask:**`, `**Answers:**`, a `**Lifts:**` that names every label of its "
            "Answers (a form as it is written there), and `**Findings:**`, one line a finding numbered from 1, "
            "`- 1. <what it is and what it saves>`. You file it in **one filing pull request** that adds that entry's "
            "file and no other's, rebase it on the default branch, post its fact-check, and end with it open: never "
            "merge it, since the home merges it after your end."
        )
    elif cap is None:
        lines.append(
            "You look where your brief says, file each problem you find as an entry of its own (its id from "
            f"`ao td reserve`, filed with `ledger.py new` in a pull request of ledger files alone), and {keep}."
        )
    else:
        lines.append(_batched(cap, keep))
    if fixes:
        paths = ", ".join(f"`{g}`" for g in fixes["paths"])
        lines.append(
            f"Your fix branch is `{branch}`. Where a document says less than, or other than, what the code already "
            f"does, fix its wording there, in one pull request from that branch, changing only files these globs "
            f"take: {paths}. A finding where the code is wrong is never in that pull request: file it as an entry. "
            "A pull request already open from the branch is this run's, from a session before you: carry it on. "
            f"Once you end the run naming it, the stage {fixes['to']} reads it and the home merges it. Of that fix "
            "pull request: the review stage's read is the independent review the cadence asks for: run none of your "
            "own."
        )
    if one is not None:
        lines.extend(_list(base, listed))
    elif base:
        lines.append(f"The run counts from `{base[:12]}`, the default branch's head when it started.")
        lines.extend(_range(audit, base, read_from))
    if came:
        lines.append(f"It came back to you because the run's last session was {came}.")
    if cfg is not None:
        lines.extend(_coverage(cfg, measured))
    if code_size.config_of(audit) is not None:
        lines.extend(_size(size, ledger))
    lines.append(
        f'A question goes to your team\'s tech lead: `ao msg --kind ask --team {team} "…"`. Nobody controls you.'
    )
    lines.append(
        '\nEnd the run with one command, run in your worktree: **`ao stage end <outcome> [--reason "…"]`**. Until you '
        "run it you are working. The home checks each outcome's fact and refuses one the facts contradict, saying "
        "which, and you carry on. The outcomes, and what each is checked on:"
    )
    fix_check = (
        "The fix pull request is checked: open on this repo, from your fix branch, at your worktree's head, held by "
        "no other record, every file it changes one the globs above take, and its precheck green at its head. While a "
        "pull request is open from your fix branch, you name it here or close it first."
    )
    if one is not None:
        lines.append(
            "- `findings-filed --filing <n>`: `--reason` names the list's entry, filed in this run, and no other; "
            "`<n>` is your filing pull request, still open, adding that entry's file alone, the entry as above."
        )
    elif cap is None and not fixes:
        lines.append(
            "- `findings-filed`: `--reason` names each entry you filed in this run (`TD-n`, …), at least one, and each "
            "was filed in it."
        )
    elif cap is None:
        lines.append(
            "- `findings-filed [--fix-pr <n>]`: `--reason` names each entry you filed in this run (`TD-n`, …), each "
            "filed in it, and `--fix-pr` your fix pull request, at least one of the two. " + fix_check
        )
    elif not fixes:
        lines.append(
            "- `findings-filed --filing <n>`: `--reason` names each entry you filed in this run (`TD-n`, …), at "
            "least one, each filed in it; `<n>` is your filing pull request, still open, adding the file of each "
            "entry named and of no other, and each entry's group and findings are as above."
        )
    else:
        lines.append(
            "- `findings-filed [--filing <n>] [--fix-pr <n>]`: `--reason` names each entry you filed in this run "
            "(`TD-n`, …), each filed in it, with `--filing` your filing pull request, still open, adding the file of "
            "each entry named and of no other, each entry's group and findings as above; `--fix-pr` is your fix pull "
            "request; at least an entry or the fix pull request. A run whose every finding is wording names its fix "
            "pull request alone, with no entry and no filing pull request. " + fix_check
        )
    nothing = "- `nothing-found`: `--reason` says where you looked"
    if cfg is not None:
        lines.append(
            f"- `findings-filed … --waive <file>`: your waivers, one a line `<path>:<n>[-<m>] — <reason>`, each "
            f"of uncovered changed lines alone, at most {cfg.waive_max} lines in all, listed under `Waived:` in the "
            "filing pull request's body, a line each beginning with its `<path>:<n>[-<m>]`."
        )
        nothing += (
            "; refused with `--waive`, and refused while an uncovered changed line is in no open entry's finding or a "
            "goal below has no open `coverage goal` entry"
        )
    if fixes:
        nothing += ", and no pull request is open from your fix branch"
    lines.append(nothing + ".")
    lines.append(
        "- `other`: a reason is given, and the person is shown a notice naming the audit, with your reason; "
        + ("a pull request open from your fix branch is closed; " if fixes else "")
        + "the last choice."
    )
    return "\n".join(lines)


def _batched(cap: flow3.Batch, keep: str) -> str:
    """What a run under `batch:` is told of grouping and filing (§4.9c *Findings worked together share an entry*)."""
    return (
        f"You look where your brief says, group the findings by file and kind, and {keep} (design §4.9c *Findings "
        "worked together share an entry*). An entry holds findings one session would fix together, at most "
        f"{cap.findings} findings in {cap.files} different files: start from one file's findings of one kind and, "
        "where there is room, add those of files a builder would have open with it. The kinds are four: `tests` "
        "(tests, or a check that is not needed), `documents` (wording alone), `code` (code, with nothing a "
        "person, a caller or a record would see) and `behaviour` (what the program does). A `behaviour` finding "
        "is alone in its entry, and so is a finding that needs a design, in an entry that is `design-first`. "
        "What one change cures is one finding, however many places it names. Two entries of one kind with a file "
        "in common that would fit in one are refused, unless one is `behaviour`, `design-first` or has a "
        "blocker. Each entry's id comes from `ao td reserve`, filed with `ledger.py new`, takes the highest "
        "Priority among its findings, and carries two sections written with `ledger.py edit`: `**Group:**`, one "
        "line, `<kind> — <what the findings share>`, and `**Findings:**`, one line a finding, `- <where> — "
        "<what> (Cause: <cause>)`, `<where>` a path, `<path>:<n>` or `<path>:<n>-<m>`. Each finding names its "
        "own cause: a path followed by at least one word that is in that file (`src/x.py entry_role`), or "
        "`#<n>`, a pull request merged in your range. **Before you file a new entry, look for an open one of the "
        "same kind naming the same file, and add to it where you can**: it can be added to where it is open on the "
        "default branch, has a `**Group:**`, is `Kind: build`, has no blocker and no session has begun it (no stage "
        "holds it and no session claims it). Put your lines after its lines, which stay word for word and in order, "
        "with `ledger.py edit TD-n --section Findings`; mend its title, `Location:` and Priority where they no longer "
        "fit; keep its kind, inside the limit; and name it in your end's `--reason` beside the entries you filed. "
        "A refusal that says an entry cannot be added to, or was not named, is cured on the same pull request: put "
        "those lines in a new entry under an id from `ao td reserve` and give the old one back its own, or name the "
        "one you added to; one that says two would fit in one tells you which to add to. You file every entry "
        "in **one filing pull request** of "
        "ledger files alone, rebase it on the default branch, post its fact-check, and end with it open: never "
        "merge it, since the home merges it after your end. Tell the fact-check's reader to read each finding's "
        "cause, and to look for a `behaviour` filed as another kind."
    )


def _list(base: str | None, listed: Mapping[str, Any] | None) -> list[str]:
    """What a run under `list:` is told in place of a range (§4.9c *It starts from its last list*, TD-3645)."""
    got = listed or {}
    last = str(got.get("last") or "")[:10]
    out = [
        "You read the project as it stands"
        + (f" at `{base}`" if base else "")
        + ", no range of pull requests. "
        + (f"This audit's last run here started on {last}." if last else "No run of this audit here came before.")
    ]
    ends = got.get("ends") or []
    if not ends:
        return [*out, "It has no last ends."]
    out.append("Its last ends, newest last:")
    for e in ends:
        said = f"- {str(e.get('at') or '')[:10]}: {e.get('outcome')}"
        out.append(said + (f", the list `{e['entry']}`" if e.get("entry") else ""))
    return out


def _coverage(cfg: coverage.Config, measured: Mapping[str, Any] | None) -> list[str]:
    """What a run under `coverage:` is told of its measure (§4.9c *Coverage*, TD-3040)."""
    if not measured:
        return ["The home measures this audit's coverage before its session starts, and its figures were not given."]
    figures = measured.get("figures") or {}

    def pct(v: Any) -> str:
        return "no lines" if v is None else f"{v}%"

    below = measured.get("below") or []
    out = [
        f"The home measured this run's coverage at its base: changed lines {pct(figures.get('changed'))}, whole "
        f"{pct(figures.get('whole'))}; {measured.get('uncovered_lines', 0)} uncovered changed lines; "
        f"{measured.get('ignored', 0)} files left out by `ignore:`, {measured.get('unlisted', 0)} by `unlisted: "
        f"ignore`, {measured.get('unresolved', 0)} report names unresolved. The result, every uncovered changed line "
        f"by file, is `{measured.get('result')}`.",
        "Every uncovered changed line is in a finding's `<path>:<n>` or `<path>:<n>-<m>` (a bare path covers only a "
        "file its tool's report did not list), of an entry you file or one open at the default branch's head, or "
        f"in a waiver: at most {cfg.waive_max} lines waived, each a line only the live system reaches.",
        "An entry of uncovered lines asks its build to end each line in one of three ways, never *add tests*: tested; "
        "removed, where nothing can reach it or another check covers it; or excused, where only "
        "the live system runs it.",
    ]
    if below:
        said = ", ".join(f"{b['where']} {b['figure']} {b['got']}% (goal {b['goal']}%)" for b in below)
        out.append(
            f"Goals below: {said}. Each needs an entry with `**Cause:** coverage goal`, Priority Medium, a "
            "`**Findings:**` line per goal below, each citing `coverage goal` (such an entry, as one of `coverage "
            "waivers`, has no `**Group:**`), its `<where>` the tool's name (`coverage` for the list's goal): one "
            "you file, or one open at the default branch's head with that tool's line."
        )
    return out


def _size(size: Mapping[str, Any] | None, ledger: str) -> list[str]:
    """What a run under `size:` is told: the figures, or why there are none, and what is to be done with them (§4.9c
    *The home measures the code's size before an audit that asks for it*, TD-3675)."""
    if not size:
        out = ["The home reads the code's size before this audit's session starts, and its figures were not given."]
    elif "unread" in size:
        out = [f"The size figures could not be read: {size['unread']}"]
    else:
        out = _figures(size)
    # the rules count entries in the ledger's directory; a one-file ledger, or none named, is no directory
    ledger = ledger_mod.LEDGER_DIR_REL if not ledger or ledger.endswith(".md") else ledger.rstrip("/")
    out.extend(
        [
            "What to do with the size figures (they block nothing):",
            "- Growth a feature needs is no finding, and length alone is none. What may be filed is a copy, code "
            "nothing calls, an old path left beside its replacement, tests that repeat each other, and a file that "
            "holds several jobs. The entry names what to remove, or the jobs and which one leaves first, and into "
            "what. A file is divided by job, never cut at a line count.",
            "- The complex and often changed come first: a file on the *most touched* list before one that is only "
            "large.",
            "- At most two entries a run, and at most two open at once. Such an entry's Why opens with the words *From "
            "the size figures:* and gives the file's lines that day. Count the open entries whose Why line opens with "
            f"them, and file only up to two: `grep -l '^\\*\\*Why:\\*\\* From the size figures:' {ledger}/*.md`. The "
            "cap is on what the figures led to: a finding in your own range's merges is your brief's, and has none.",
            "- Nothing twice. Three kinds of open entry stop a new one: one on the same file that opens *From the size "
            "figures:*; one that is to divide the file, which stops another division of it; and one that already asks "
            "for the same code to go. Any other open entry that names the file stops nothing. An archived entry stops "
            "only its own ask, and only where it was closed with that not done (dropped, or resolved as not worth "
            f"doing): grep `{ledger}/archive/` for the file's name with the code's or the job's before you file. Such "
            "an ask is filed again only where the reason it was closed for no longer holds, and the new entry names "
            "the old one and says what changed. An entry that was done stops nothing.",
            "- The fact-check of your filing pull request is told the same: give the reader these rules, to read each "
            "such entry against the cap, the open entries, the archived asks and the code it names.",
        ]
    )
    return out


def _figures(size: Mapping[str, Any]) -> list[str]:
    since = size.get("since")
    then = (
        f"{code_size.DAYS} days before (`{since[:12]}`)"
        if since
        else f"the empty tree, the repo being younger than {code_size.DAYS} days"
    )
    out = [f"The code's size, counted by the home at your base on {size.get('day')}, against {then}:"]
    run = size.get("run")
    for kind, word in (("source", "Source"), ("tests", "Tests")):
        k = size[kind]
        line = (
            f"- {word}: {k['now']:,} lines, {k['then']:,} at the start; {k['added']:,} added and "
            f"{k['removed']:,} removed between"
        )
        if run:
            line += f"; in your own range {run[kind]['added']:,} added and {run[kind]['removed']:,} removed"
        out.append(line + ".")
    if not run:
        out.append("Where your range begins could not be read, so it has no figures of its own.")

    def listed(title: str, rows: list[Mapping[str, Any]], row: Any) -> None:
        out.append(f"{title}:" if rows else f"{title}: no file.")
        out.extend(f"- `{r['path']}` {row(r)}" for r in rows)

    listed(
        "Source files that grew most",
        size["grew"],
        lambda r: f"+{r['by']:,}, now {r['lines']:,} lines" + (", new" if r["new"] else ""),
    )
    listed("Largest source files", size["largest"], lambda r: f"{r['lines']:,} lines")
    listed(
        "Source files the most merges touched",
        size["touched"],
        lambda r: f"{r['merges']} merges, {r['lines']:,} lines",
    )
    return out


def _range(audit: Mapping[str, Any], base: str, read_from: str | None) -> list[str]:
    """The pull requests the run reads, as a command its session runs: the first-parent commits after `read_from` up
    to its base that its `touching:` counts, each squash one pull request."""
    touching = audit.get("touching") if isinstance(audit.get("touching"), list) else None
    specs = " -- " + " ".join(f"'{p}'" for p in audit_globs.pathspecs(touching)) if touching else ""
    if not read_from:
        return [
            f"Your range ends at `{base}`; where it begins could not be read, so read the pull requests merged in the "
            "day before it."
        ]
    lines = [
        f"You read the pull requests merged after `{read_from}` up to and including `{base}`, the commits"
        f"{' that change a file your audit counts' if touching else ''}: `git log --first-parent --oneline "
        f"{read_from}..{base}{specs}`."
    ]
    if read_from == base:
        lines.append("The two are one commit: your range is empty.")
    return lines


def launch(
    org: orgmod.Org,
    team: orgmod.TeamDef,
    doc: dict[str, Any],
    name: str,
    *,
    host: str,
    here: str,
    base: str | None = None,
    came: str | None = None,
    read_from: str | None = None,
    measured: Mapping[str, Any] | None = None,
    started_at: str | None = None,
    size: Mapping[str, Any] | None = None,
    listed: Mapping[str, Any] | None = None,
    place: str = "package",
    flow_dir: Path | None = None,
    files: teams.Files | None = None,
) -> StageLaunch:
    """The run's session, nothing created: in the auditor role, on the audit's model, its lane the run's lease.
    `started_at` is the run record's start, which names its fix branch where the audit has `fixes:` (TD-3039)."""
    audit = audit_of(doc, name)
    key = flow3.key_of(audit["name"])
    lane, session = lease_ref(team.name, key), name_of(team.name, audit)
    branch = fix_branch(team.name, key, started_at) if fixes_of(audit) else None
    where = f"team {team.name}: {session}"
    checkout, read = teams._checkout(org, team, team.repo, host, here, files, where)
    try:
        cfg = repoconfig.load(checkout, read=read)
        cfg.venv = teams.node_venv(host, here)
        role = repoconfig.resolve_role(cfg, ROLE, org.roles)
    except (KeyError, ValueError, OSError) as e:
        raise teams.TeamError(f"{where}: {str(e).strip(chr(34))}") from None
    line = next((m for m in team.members if m.role == role.name), None)
    person, unlisted = teams._person(org, team.repo, role, here, where)
    under = repoconfig.UnderFlow(
        told(
            audit,
            team=team.name,
            base=base,
            came=came,
            read_from=read_from,
            measured=measured,
            branch=branch,
            size=size,
            ledger=str(cfg.ledger or ""),
            listed=listed,
        ),
        brief=brief_for(audit, place, flow_dir, read, checkout),
    )
    try:
        prompt, made = role.compose(
            [lane],
            read=read,
            supplement=line.brief if line is not None and line.brief else None,
            flow=under,
            template_file=AUDIT_TEMPLATE,
            person=person,
        )
    except ValueError as e:
        raise teams.TeamError(f"{where}: {e}") from None
    # no member's or role's profile: on the home's own host a run starts on the team's login that `stage_start.start`
    # picks for the audit's model (TD-2068); on a node, on the package's default adapter, never a shell
    x = teams.Launch(
        name=session,
        role=role.name,
        home=team.repo,
        dir=checkout,
        team=team.name,
        project=org.project_of(team.repo),
        prompt=prompt,
        grants=list(role.grants),
        lane=[lane],
        ledger=cfg.ledger,
        host=host if host != here else "",
        context_bound=role.context_bound,
        prompt_from=made,
        unlisted=unlisted,
    )
    return StageLaunch(
        x, str(audit["model"]), ("audits", flow3.key_of(audit["name"])), kind="audit", prompts=flow3.prompts_of(audit)
    )
