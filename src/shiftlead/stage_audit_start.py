"""A session started for one run of an audit, and what it is told (design §4.9c *Audits start on a clock*, act 6,
TD-2053).

An audit's session is a stage's session in all but its work (`stage_start`): the same mechanics and the same `ao stage
end`, the repo's rules, and the audit's brief with its `also` (`stage_start.brief_for`: `docs`, `tests`, `code`, or one
of the person's own). It runs in the `auditor` role (§4.8) on the audit's own `model`, from the team's checkout on the
team's host, with its lease as its one lane (`audit:<team>/<audit>`, `stage_audit.lease_ref`), and names no
`controllers`. Its outcomes are `findings-filed`, `nothing-found` and `other`. Nothing calls `launch` until an audit's
start is wired into the tick, and `stage_start.start` starts nothing before the team's started mark (TD-2065).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from shiftlead import audit_globs, coverage, flow3, repoconfig, teams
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


def told(
    audit: Mapping[str, Any],
    *,
    team: str,
    base: str | None,
    came: str | None = None,
    read_from: str | None = None,
    measured: Mapping[str, Any] | None = None,
    branch: str | None = None,
) -> str:
    """How the run is taken and ended: the `{flow}` of its session's prompt. Its range is said as both commits and the
    audit's `touching:` pathspecs (§4.9c *The run reads from `read_from` to its base*, TD-3037). Under `coverage:` the
    figures the home measured, the result file's path and `--waive <file>` among the end's options (§4.9c *Coverage*,
    TD-3040). An audit with `fixes:` is told the run's fix branch `branch` (`stage_audit.fix_branch`), the paths it may
    change there, and `--fix-pr` (§4.9c *An audit may fix the docs itself*, TD-3039)."""
    cap = flow3.batch_of(audit)
    cfg = coverage.config_of(audit)
    fixes = fixes_of(audit) if branch else None
    keep = "change nothing but the wording `fixes:` allows, on that branch alone" if fixes else "fix nothing"
    lines = [f"You hold one run of the audit **{audit['name']}** of team {team}, every {audit['every']}."]
    if cap is None:
        lines.append(
            "You look where your brief says, file each problem you find as an entry of its own (its id from "
            f"`ao td reserve`, filed with `ledger.py new` in a pull request of ledger files alone), and {keep}."
        )
    else:
        lines.append(
            f"You look where your brief says, group the findings by cause, at most {cap} an entry, and {keep} "
            "(design §4.9c *Findings that share a cause share an entry*). Each entry's id comes from `ao td reserve`, "
            "filed with `ledger.py new`, and carries two sections written with `ledger.py edit`: `**Cause:**`, one "
            "line, a path followed by the words in it the findings share (`src/x.py entry_role`), or `#<n>`, a "
            "pull request merged in your range; and `**Findings:**`, one line a finding, "
            "`- <where> — <what> (Cause: <cause>)`, `<where>` a path, `<path>:<n>` or `<path>:<n>-<m>`. Findings with "
            f"different causes are never in one entry, and a cause's entries are as few as {cap} a piece allows. You "
            "file every entry in **one filing pull request** of ledger files alone, rebase it on the default branch, "
            "post its fact-check, and end with it open: never merge it, since the home merges it after your end."
        )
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
    if base:
        lines.append(f"The run counts from `{base[:12]}`, the default branch's head when it started.")
        lines.extend(_range(audit, base, read_from))
    if came:
        lines.append(f"It came back to you because the run's last session was {came}.")
    if cfg is not None:
        lines.extend(_coverage(cfg, measured))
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
    if cap is None and not fixes:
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
            "entry named and of no other, and each entry's cause and findings are as above."
        )
    else:
        lines.append(
            "- `findings-filed [--filing <n>] [--fix-pr <n>]`: `--reason` names each entry you filed in this run "
            "(`TD-n`, …), each filed in it, with `--filing` your filing pull request, still open, adding the file of "
            "each entry named and of no other, each entry's cause and findings as above; `--fix-pr` is your fix pull "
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
        "- `other`: a reason is given, and the home puts one plain line on the board naming the audit and the run; "
        + ("a pull request open from your fix branch is closed; " if fixes else "")
        + "the last choice."
    )
    return "\n".join(lines)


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
    ]
    if below:
        said = ", ".join(f"{b['where']} {b['figure']} {b['got']}% (goal {b['goal']}%)" for b in below)
        out.append(
            f"Goals below: {said}. Each needs an entry with `**Cause:** coverage goal`, Priority Medium, a "
            "`**Findings:**` line per goal below, its `<where>` the tool's name (`coverage` for the list's goal): one "
            "you file, or one open at the default branch's head with that tool's line."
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
        told(audit, team=team.name, base=base, came=came, read_from=read_from, measured=measured, branch=branch),
        brief=brief_for(audit, place, flow_dir, read),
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
