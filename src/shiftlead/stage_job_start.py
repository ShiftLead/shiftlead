"""A session started for one job of a built-in seat, and what it is told (design §4.9d *How each one runs*, TD-2053).

A job's session is a stage's session in all but its work (`stage_start`): the same mechanics and the same `ao stage
end`, the repo's rules, and a brief — the seat's work order's words (`briefs/job/<seat>.md`), a pull request's by its
order's kind, the record's (`briefs/job/pr/<kind>.md`, TD-2165). It is
started on the seat's model, given by the built-in set the repo uses (`builtinstore.seat`), in the build stage's role,
with the work order's reference as its one lane (`board:<8 hex>`, `pr:<n>`), and names no `controllers`. Its outcomes
are `work-pushed` and `other`, and a pull request's job's also `closed-unmerged`. After the cut-over it is
launched on the set's first usable login offering that model (TD-2068), and `stage_start.start` starts nothing before
the team's started mark (TD-2065).

A job whose record stands at one of its flow's review stages is read by that stage's own fresh session
(`review_launch`, §4.9d *Its pull request is reviewed and merged by the team's flow*): a review stage's session as an
entry's would be (`stage_start.launch`: the reviewer role, the stage's model and brief), holding the job's work order
and named `<stage>-job-<key>`, so no entry's session takes its name. Its outcomes are the review stage's. An audit's fix
job (`kind: fix`) has no entry and no *Done when*, so its review session is told the fix's own words after the stage's
brief (`briefs/job/review/fix.md`, §4.9c *What the review stage reads*, TD-3039); its rework, at the job's own stage,
the fix kind's (`briefs/job/pr/fix.md`).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sessionorc import workorders
from shiftlead import flow3, repoconfig, teams
from shiftlead import org as orgmod
from shiftlead.stage_job import CARRY, EXPLAINER, FIX, PR_KINDS, SEATS, is_answer, key_of
from shiftlead.stage_start import READ_BY_REVIEW, ROLE_OF, RUN_THE_REVIEW, StageLaunch, Work
from shiftlead.stage_start import launch as stage_launch

JOB_TEMPLATE = Path(__file__).resolve().parent / "briefs" / "job.md"
JOB_BRIEFS = Path(__file__).resolve().parent / "briefs" / "job"
REVIEW_BRIEFS = JOB_BRIEFS / "review"  # a review stage's own words for a job of a kind, after its brief (TD-3039)
KIND_MARK = "<!-- kind -->"  # where a pull request's brief takes its kind's section
EXPLAIN = "explain"  # the explainer's brief, `briefs/job/explain.md` (§4.9i)
EXPLAIN_PREFIX = "explain:"  # the reference its session holds: never the entry, which it must not hold
ANSWER = "answer"  # a moved repo's answered entry's brief, `briefs/job/answer.md` (§4.4b)
SEAT_WORDS = {"board-answers": "board answers", "unheld-pull-requests": "pull requests nobody holds"}


def lane_of(record: Mapping[str, Any]) -> str:
    """The work order's reference a job's session holds: `board:<8 hex>` for a board answer, `TD-n` for a moved
    repo's answered entry, which the session claims (§4.4b), `pr:<n>` for a pull request nobody holds."""
    seat, obj = str(record.get("seat")), str(record.get("object"))
    key_of(seat, obj)  # refuses an object that is no seat's
    if seat == EXPLAINER:
        return f"{EXPLAIN_PREFIX}{obj}"
    if seat == "board-answers" and is_answer(obj):
        return obj
    return f"{workorders.PREFIX}{obj}" if seat == "board-answers" else f"{workorders.PR_PREFIX}{int(obj)}"


def name_of(record: Mapping[str, Any]) -> str:
    """The session's name, which no stage's takes: `job-` and the record's key (`job-board-1a2b3c4d`, `job-pr-12`,
    `job-answer-td-42`)."""
    return f"job-{key_of(str(record.get('seat')), str(record.get('object'))).lower()}"


def job_stage(doc: Mapping[str, Any]) -> str | None:
    """The key of the stage a job's record stands in after `work-pushed`: the one that takes `other` entries (§4.9d)."""
    for st in doc.get("stages") or []:
        if isinstance(st, Mapping) and st.get("takes") in ("other", "any"):
            return flow3.key_of(st.get("name"))
    return None


def carry_rows(record: Mapping[str, Any]) -> str:
    """A `carry` job's closed pull requests, a line each: number, head and the files it filed."""
    return "\n".join(
        f"- #{x.get('pr')}, head `{x.get('head')}`: " + ", ".join(f"`{f}`" for f in x.get("files") or [])
        for x in record.get("carries") or []
    )


def _carry_words(path: Path, record: Mapping[str, Any]) -> str:
    text = path.read_text(encoding="utf-8").strip()
    return (
        text.replace("{entry}", str(record.get("entry") or "the entry"))
        .replace("{rows}", carry_rows(record))
        .replace("{branch}", f"carry-pr-{record.get('object')}")
    )


def _asked_lines(record: Mapping[str, Any]) -> str:
    """The question or step and the person's words, as the latest offer read them from the entry (`asked`)."""
    asked = record.get("asked") or {}
    answered = asked.get("answered") or {}
    what = "step" if asked.get("kind") == "step" else "question"
    who = str(answered.get("delegate") or answered.get("by") or "the person")
    lines = [f"- The entry: **{record.get('object')}** {asked.get('title') or ''}".rstrip()]
    lines.append(f"- The {what}{' (a last step)' if asked.get('last') else ''}: {asked.get('sentence') or ''}")
    lines.append(f"- What was answered, by {who} on {answered.get('date')}: {answered.get('words') or ''}")
    if doer := asked.get("doer"):  # `ledgerboard.doer_value`'s pair, a list once the record is read back
        kind, name = doer
        lines.append(f"- The step's `Doer:`: {f'team {name}' if kind == 'team' else name}")
    if covers := asked.get("covers"):
        lines.append(f"- The open parts it covers: {', '.join(str(c) for c in covers)}")
    return "\n".join(lines)


def _answer_words(record: Mapping[str, Any]) -> str:
    text = (JOB_BRIEFS / f"{ANSWER}.md").read_text(encoding="utf-8").strip()
    return text.replace("{entry}", str(record.get("object"))).replace("{asked}", _asked_lines(record))


def _explain_words(record: Mapping[str, Any]) -> str:
    """The explainer's brief, filled from what the offer kept of the question (`asked`, §4.9i *It is told*)."""
    asked = record.get("asked") or {}
    entry = str(record.get("object"))
    lines = [f"- The entry: **{entry}** {asked.get('title') or ''}".rstrip()]
    if asked.get("parent"):
        lines.append(f"- It is part of **{asked['parent']}** {asked.get('parent_title') or ''}".rstrip())
    pr = asked.get("pr") or asked.get("design_pr") or []
    numbers = [f"#{str(n).lstrip('#')}" for n in (pr if isinstance(pr, list) else [pr])]
    if numbers:
        label = "Its pull requests, oldest first" if len(numbers) > 1 else "Its pull request"
        lines.append(f"- {label}: {', '.join(numbers)}")
    synopsis = f"`docs/synopses/{entry}.md`"  # a design's own comes first, as `StageStore.links` has it
    if parent := asked.get("parent"):
        synopsis += f"; where it has none, that of the entry it is part of, `docs/synopses/{parent}.md`"
    head = "the newest pull request's head" if len(numbers) > 1 else "that pull request's head"
    lines.append(f"- Its synopsis, where there is one, at {head if numbers else 'the default branch'}: {synopsis}")
    lines += ["", f"**The question:** {asked.get('ask') or ''}", "", "**The answers offered**, counted from 1:"]
    lines += [f"{n}. {a}" for n, a in enumerate(asked.get("answers") or (), 1)]
    said = asked.get("recommend") or "none"
    lines += ["", f"**The session that asked recommends:** {said}. {asked.get('because') or ''}".rstrip()]
    for name, title in (("context", "Its context and full reason"), ("caveats", "Its caveats")):
        if asked.get(name):
            lines += ["", f"**{title}:**", str(asked[name])]
    for name, title in (("waiting", "Open entries that wait on this one"), ("given", "What the person has answered")):
        if asked.get(name):
            lines += ["", f"**{title}:**", *(f"- {x}" for x in asked[name])]
    if was := asked.get("unclear"):
        lines += ["", "**An earlier question here was marked Not clear.** These are the words they could not follow:"]
        lines += [str(was.get("ask") or ""), *(f"- {a}" for a in was.get("answers") or ())]
    text = (JOB_BRIEFS / f"{EXPLAIN}.md").read_text(encoding="utf-8").strip()
    return text.replace("{entry}", entry).replace("{asked}", "\n".join(lines))


def _explain_told(record: Mapping[str, Any], team: str) -> str:
    return "\n".join(
        [
            f"You hold the job **{lane_of(record)}** of the built-in seat **explainer**, for team {team}.",
            "It has no branch and opens no pull request: you read, you change nothing, and you push nothing.",
            "\nEnd the job with one command: **`ao stage end explained --explanation <file>`**, the file your brief "
            "describes, written in your scratch directory. The home checks it and refuses it with every problem at "
            "once; you cure them and end again. Where you cannot explain the question, end `ao stage end other "
            '--reason "…"`, which leaves it as it is and is told to nobody. No other outcome is yours.',
        ]
    )


def brief_of(seat: str, kind: str | None = None, record: Mapping[str, Any] | None = None) -> str:
    """The seat's brief, the package's own. A pull request's is its order's words by `kind`, the record's (TD-2165):
    the seat's opening and close around its kind's section (`briefs/job/pr/<kind>.md`); a record that keeps no kind
    (one written before kinds were kept) is a red or a filing one's, and is told both. A `carry` job's is whole, filled
    from `record`: the seat's close, *the pull request you were given and no other*, is none of its. A moved repo's
    answered entry's is `briefs/job/answer.md`, filled from `record` (§4.4b)."""
    if seat == EXPLAINER:
        return _explain_words(record or {})
    if seat not in SEATS:
        raise ValueError(f"a job's seat is one of {SEATS}, not {seat!r}")
    if kind == CARRY:
        return _carry_words(JOB_BRIEFS / "pr" / f"{CARRY}.md", record or {})
    if seat == "board-answers" and record is not None and is_answer(record.get("object")):
        return _answer_words(record)
    text = (JOB_BRIEFS / f"{seat}.md").read_text(encoding="utf-8").strip()
    if KIND_MARK not in text:
        return text
    kinds = (kind,) if kind else ("red", "filing")
    if any(k not in PR_KINDS for k in kinds):
        raise ValueError(f"a pull request's job's kind is one of {', '.join(PR_KINDS)}, not {kind!r}")
    parts = [(JOB_BRIEFS / "pr" / f"{k}.md").read_text(encoding="utf-8").strip() for k in kinds]
    return text.replace(KIND_MARK, "\n\n".join(parts))


def told(record: Mapping[str, Any], *, team: str, adds_review: bool, came: str | None = None) -> str:  # noqa: C901 — TD-3724
    """How the job is taken and ended: the `{flow}` of its session's prompt."""
    seat, lane = str(record["seat"]), lane_of(record)
    if seat == EXPLAINER:
        return _explain_told(record, team)
    lines = [f"You hold the job **{lane}** of the built-in seat **{SEAT_WORDS[seat]}**, for team {team}."]
    branch, pr = record.get("branch"), record.get("pr")
    carry = record.get("kind") == CARRY
    if carry:
        lines.append(
            f"It carries what the closed pull requests of {record.get('entry')} had filed; your brief lists them."
        )
        if branch or pr:
            where = " and ".join(
                x for x in (f"branch `{branch}`" if branch else "", f"pull request #{pr}" if pr else "") if x
            )
            lines.append(f"Its record already carries {where}: read what is there and work on that branch.")
        else:
            lines.append("It has no branch yet: branch off the default branch and open its one pull request.")
    elif seat == "unheld-pull-requests":
        kind = record.get("kind")
        lines.append(
            f"Its pull request is #{int(record['object'])}"
            + (f", a **{kind}** one" if kind else "")
            + ": work on its own branch."
        )
        if kind == "sync" and record.get("reason"):
            lines.append(f"Its order's reason, as the first offer read it: {record['reason']}")
        if kind == FIX and record.get("paths"):
            globs = ", ".join(f"`{g}`" for g in record["paths"])
            lines.append(
                f"It is the fix pull request of the audit `{record.get('audit')}`: every file you change is one these "
                f"globs take, {globs}, or a new entry's file under an id `ao td reserve` gave you."
            )
    elif branch or pr:
        where = " and ".join(
            x for x in (f"branch `{branch}`" if branch else "", f"pull request #{pr}" if pr else "") if x
        )
        lines.append(f"Its record already carries {where}: read what is there and work on that branch.")
    else:
        lines.append("It has no branch yet: branch off the default branch and open its one pull request.")
    if came:
        lines.append(f"It came back to you by a move whose reason was: {came}")
    lines.append(
        f'A question goes to your team\'s tech lead: `ao msg --kind ask --team {team} "…"`. Nobody controls you.'
    )
    if seat == "board-answers" and is_answer(record.get("object")):
        closes = (
            "no gate of the person's on the entry still holds an answer (it is taken off or asked again), or the "
            "entry is archived, at the pull request's head, and no covered part keeps a gate nothing covers"
        )
    elif seat == "board-answers":
        closes = "the pull request closes the decided line"
    elif carry:
        closes = "every file it changes is one of the ledger or the board"
    else:
        closes = f"the pull request is #{int(record['object'])}, the one you were given"
    lines.append(
        '\nEnd the job with one command, run in your worktree: **`ao stage end <outcome> [--reason "…"]`**. Until you '
        "run it you are working, and a red check or a failing test is no outcome. The home checks each outcome's fact "
        "and refuses one the facts contradict, saying which, and you carry on. The outcomes, and what each is checked "
        "on:"
    )
    answers = seat == "board-answers" and is_answer(record.get("object"))
    archives = "" if answers else "; no entry is archived, a job having none"
    lines.append(
        f"- `work-pushed`: the branch is pushed and its pull request is open, its precheck green, and {closes}"
        f"{archives}. The team's flow then reviews it and the home merges it."
    )
    if carry:
        lines.append(
            "- `closed-unmerged`: a reason is given, nothing the closed pull requests filed still holds, or the "
            "default branch has it all: every one named in your brief is closed and not merged, and so is your own "
            "where you opened one."
        )
    elif seat == "unheld-pull-requests" and record.get("kind") != "handed":  # another person's: never closed (TD-3162)
        lines.append(
            "- `closed-unmerged`: a reason is given, and the pull request is closed and not merged: where the cure is "
            "to close it (its work done elsewhere, its filing already landed, or what its order's words say to close "
            "it on), close it with a comment saying why, then end so; the job closes."
        )
    lines.append("- `other`: a reason is given, and the job goes to the person with it; the last choice.")
    lines.append(RUN_THE_REVIEW if adds_review else READ_BY_REVIEW.format(but=""))
    return "\n".join(lines)


def launch(
    org: orgmod.Org,
    team: orgmod.TeamDef,
    doc: dict[str, Any],
    record: Mapping[str, Any],
    model: str,
    *,
    host: str,
    here: str,
    came: str | None = None,
    files: teams.Files | None = None,
    on_set: str | None = None,
) -> StageLaunch:
    """The job's session, nothing created: in the build stage's role, on `model` (the seat's, from the built-in set the
    repo uses), its lane the job's work order. `team` is the record's, whose host and flow the job runs under. With
    `on_set`, the set's name, `stage_start.start` puts it on the set's first usable login offering the model after the
    cut-over (§4.9d *The login a seat starts on*)."""
    seat, lane, name = str(record.get("seat")), lane_of(record), name_of(record)
    where = f"team {team.name}: {name}"
    checkout, read = teams._checkout(org, team, team.repo, host, here, files, where)
    try:
        cfg = repoconfig.load(checkout, read=read)
        cfg.venv = teams.node_venv(host, here)
        role = repoconfig.resolve_role(cfg, ROLE_OF["build"], org.roles)
    except (KeyError, ValueError, OSError) as e:
        raise teams.TeamError(f"{where}: {str(e).strip(chr(34))}") from None
    line = next((m for m in team.members if m.role == role.name), None)
    person, unlisted = teams._person(org, team.repo, role, here, where)
    stage = job_stage(doc)
    try:
        under = repoconfig.UnderFlow(
            told(record, team=team.name, adds_review=stage in flow3.independent_review(doc), came=came),
            brief=brief_of(seat, record.get("kind") if seat == "unheld-pull-requests" else None, record),
        )
        prompt, made = role.compose(
            [lane],
            read=read,
            supplement=line.brief if line is not None and line.brief else None,
            flow=under,
            template_file=JOB_TEMPLATE,
            person=person,
        )
    except ValueError as e:
        raise teams.TeamError(f"{where}: {e}") from None
    # no member's or role's profile: a job runs on the seat's model and the set's login (§4.9d *The login a seat
    # starts on*); before the cut-over, and on a node until its half, the package's default adapter, never a shell
    x = teams.Launch(
        name=name,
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
    return StageLaunch(x, model, pick=("builtins", seat) if on_set else None, on_set=on_set, kind="job")


def review_words(record: Mapping[str, Any]) -> str | None:
    """What a review stage's session on the job is told after its stage's brief, in place of an entry's *Done when*:
    for an audit's fix job, `briefs/job/review/fix.md`; for a `carry` job, `briefs/job/review/carry.md` with its rows;
    else None."""
    if record.get("kind") == CARRY:
        return _carry_words(REVIEW_BRIEFS / f"{CARRY}.md", record)
    if record.get("kind") != FIX:
        return None
    return (REVIEW_BRIEFS / f"{FIX}.md").read_text(encoding="utf-8").strip()


def review_name(record: Mapping[str, Any]) -> str:
    """The name of a review stage's session on the job: the stage's key, `-job-` and the record's key
    (`review-job-pr-12`), which no entry's stage session (`<stage>-td-<n>`) and no job session (`job-<key>`) takes."""
    return f"{record.get('stage')}-{name_of(record)}"


def review_launch(
    org: orgmod.Org,
    team: orgmod.TeamDef,
    doc: dict[str, Any],
    record: Mapping[str, Any],
    *,
    host: str,
    here: str,
    came: str | None = None,
    place: str = "package",
    flow_dir: Path | None = None,
    files: teams.Files | None = None,
) -> StageLaunch:
    """The session of the review stage the job's record stands at, nothing created: that stage's as an entry's would
    be, on the stage's model, its lane the job's work order, told the job's branch and pull request and the reason of
    the move that brought it there (`came`)."""
    stage = str(record.get("stage") or "")
    st = next(
        (s for s in doc.get("stages") or [] if isinstance(s, Mapping) and flow3.key_of(s.get("name")) == stage), None
    )
    if st is None or st.get("does") != "review":
        raise teams.TeamError(f"team {team.name}: {lane_of(record)} stands at {stage!r}, which is no review stage")
    pr = record.get("pr")
    work = Work(
        entry=lane_of(record),
        branch=str(record["branch"]) if record.get("branch") else None,
        pr=pr if isinstance(pr, int) and not isinstance(pr, bool) else None,
        came=came,
        job=True,
    )
    return stage_launch(
        org,
        team,
        doc,
        stage,
        work,
        host=host,
        here=here,
        place=place,
        flow_dir=flow_dir,
        files=files,
        name=review_name(record),
        extra=review_words(record),
    )
