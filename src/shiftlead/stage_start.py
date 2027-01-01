"""A session started for one stage of a format-3 flow, and what it is told (design §4.9c *A stage is one kind of work,
one model, one fresh session*, *What a stage's session is told*; §4.8 *Under a format-3 flow*; TD-2049).

Its opening prompt is, in order: the mechanics, how the stage is ended, the repo's rules, and the stage's brief with
its `also`. `start` creates one only while its team is started, the home's started mark read just before the
create (TD-2065), and no team is marked before the cut-over. On the home's own host a stage's or an audit's session
is launched on the first usable login of the team's list that offers its model (§4.9e *The launch on a login*,
TD-2068), as the team's `team_show` reading names it, and a job's on its repo's built-in set's (`on_login` reading
`builtins_show`); a team or a job on a node is launched as before.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from sessionorc import builtinstore, entryid, logins, naming, teamstore
from sessionorc.client import AgentError, AgentUnavailable
from sessionorc.models import is_ended
from shiftlead import flow3, flow_added, repoconfig, stage_waits, teams
from shiftlead import org as orgmod
from shiftlead.stage_fetch import idle_stamp
from shiftlead.stagerecord import OTHER

log = logging.getLogger(__name__)

ROLE_OF = {"design": "designer", "build": "grinder", "review": "reviewer"}  # `grinder` until the removal build (§4.8)
STAGE_TEMPLATE = Path(__file__).resolve().parent / "briefs" / "stage.md"
FACTS = {
    "work-pushed": "the entry's branch is pushed and its pull request is open; its precheck is green unless the next "
    "stage is another build; where a build's next is `merge` or a review, the pull request {archivefact}",
    "ship": "the pull request's head is the commit you read; give `--findings <n>`, every finding you raised, "
    "0 where it is omitted",
    "changes-wanted": "a reason is given, which is the review, with `--findings <n> --blocking <m>`: every finding "
    "you raised, and of those the ones you would not ship with, at least 1",
    "no-design-needed": "a reason is given",
    "not-needed": "a reason is given",
    "design-needs-changing": "a reason is given",
    flow3.OTHER: "a reason is given; the last choice, when no other outcome fits",
}
CHECK_WAITS = "check-waits"  # a live check's fixed move to merge, written by no flow (§4.9c *A live check …*)
CHECK_WAITS_FACT = (
    "a reason is given; the entry is a live check; its branch is pushed, its pull request open and its precheck green; "
    "the pull request changes only the ledger and the board and does not archive the entry; "
    "and at its head the entry's `Blocked by` adds at least one blocker that holds: an open entry's id, "
    "an `until` after today, an `event (<name>)` whose section is in the entry, or {waitsgate}"
)
LAST_STEP = "{laststep}"
BUILD_WAITS_FACT = (
    "where the entry cannot be built yet, since it waits for a day, an event or another entry: a reason is given; its "
    "branch is pushed, its pull request open and its precheck green; the pull request changes only the ledger and the "
    "board, does not archive the entry, and adds to its Log a note whose words start `build waits: ` "
    '(`agent-cadence run ledger.py note {id} "build waits: <what it waits for, and why nothing in it can be done '
    "before then>\"`); and its `Blocked by` adds no person's gate and at least one blocker that holds: an open "
    "entry's id, of this ledger or `<repo>#TD-n`, that does not itself wait for {id}; an `until` after today; or an "
    "`event (<name>)` whose section holds a `check:` line. In place of that blocker it may file open entries with "
    "`Part of: {id}`, which hold {id} open."
)
WAIT_NOT_PART = (
    "\n**`build-waits` is for a wait, not for a part of the work.** Where some of the entry can be built now, build "
    "that, file the rest as an entry of its own, and archive this one as superseded by it. A pull request with code in "
    "it is refused: code already on the branch that is worth keeping is pushed to another branch, named in the "
    "`build waits:` line, and taken out. What waits on the person's answer is asked with `other`, and their last step "
    "is left by `work-pushed`. An entry that only reads something at a later day is a live check: set its `Kind:` to "
    "`live-check` in the same pull request."
)
LIVE_CHECK = (
    "\n**This entry is a live check** (`Kind: live-check`): this replaces any building the brief below asks for. You "
    "write no code. You read the live copy and never press it: `ao status -v`, a record's fields, `ao promote status`, "
    "a transcript, a headless GET of a page; a check that needs a press is made on a scratch home (design §4.9b *What "
    "the grinder does*). A build you find not live takes a fresh `event` gate by §4.9b's naming rule (*A live check "
    "waits on a gate*), and the check waits on it. A new entry takes its id from `ao td reserve` and is filed with "
    "`ledger.py new --id TD-n`; a note, a gate and an archive are `ledger.py note`, `set` and `archive`; "
    "{livewrite}. The check ends one of four ways, each "
    "in a pull request of ledger and board files alone:\n"
    "- **It holds**: what you read is written on the entry and the entry is archived; end with `work-pushed`.\n"
    "- **It does not**: a new entry says what is wrong and the check is `Blocked by` it; end with `check-waits`.\n"
    "- **It waits for an event nobody can cause**, its build not being live among them: what you read is noted and the "
    "entry gains its `event` or `until` gate; end with `check-waits`.\n"
    "- **It is the person's to judge**: {livejudge}\n"
    "{merges} A later check of this entry starts "
    "a new branch, its name holding the entry's id and not already on origin, and reads the entry's Log first."
)
CHECK_MERGES = (
    "`check-waits` goes to merge past any review stage, so before it run the cadence's fact-check of the pull request "
    "(a fresh subagent on the cadence's review model) and post its `cadence-review:` comment."
)
# where the record holds a review stage's verdict, said in place of the fact-check (§4.9c *A pull request a review
# stage has read is not merged past it*): the first where a review stage reads it again, the second where none does on
# every route and the session runs the review itself
CHECK_READ_AGAIN = (
    "A review stage has given this pull request a verdict, which is never merged past: `check-waits` goes to the "
    "review again, as `work-pushed` does, and you run no fact-check of your own for it."
)
CHECK_READ_BEFORE = (
    "A review stage has given this pull request a verdict, so `check-waits` goes where `work-pushed` does. No review "
    "stage reads every pull request on that road, so run the cadence's review first, as said below."
)

PRESSED_ON = (  # §4.4c *A wait each home answers from its own log*: the check is run on a home without the record
    "\nThe press this check waited on was made on {name}, which you cannot read: read what you can here, and ask the "
    "person for the rest."
)

DESIGN_PR = (
    "\n**A design's pull request is recorded on its entry and carries its synopsis**, whatever the brief below says "
    "(design §4.9c *The designer records its PR* and *The designer writes the synopsis*):\n"
    "- Title the pull request with the entry's id and the word *design*: *{id} design: …*. Once it is open, its "
    "number being the forge's, append that number to the entry's `Design PR:` section, "
    '`agent-cadence run ledger.py edit {id} --section "Design PR" --from <file>`, the file the old list with '
    "`, #<n>` after it (`#<n>` alone for the first), committed in that pull request. A number already on the list is "
    "not appended again.\n"
    "- Write the design's synopsis, `docs/synopses/{id}.md`, last, after the design's text: the design in plain words "
    "for the person, in the present tense, a `# {id}: <the entry's title>` heading, the title with its backticks "
    "dropped, and then five `##` sections in this order, *What it does*, *The key choices, and why*, *What it rules "
    "out*, *What it assumes* and *What you will see*, at most 40 non-blank lines wrapped at 120 columns. *What it "
    "assumes* holds only what you took as true without being told it or able to check it, and that would change the "
    "design if it were wrong: one bullet each, the assumption and what changes if it is wrong, about five at most, "
    "and with none, one line saying so; nothing you could have looked up, and no choice already under *The key "
    "choices, and why*. Every design writes it. Its writing rule: plain words, "
    "no finding id, function, file, path, line reference or backtick, and a ledger id only where it names other work "
    "the person knows by it. A pass sent back by a review rewrites it whole, so it says what the design says at the "
    "pull request's head. Where the repo has `docs/synopses/README.md`, its shape and rule are the ones to follow. A "
    "design that ends `no-design-needed` writes neither."
)

# The three questions and their section's shape, in this one file of the package (design §4.9c *A design says what would
# make it not worth keeping*); each place that tells them has its own opening line
WORTH_KEEPING = Path(__file__).resolve().parent / "briefs" / "worth_keeping.md"
ANSWER_WORTH = (
    "\n**A design says what would make it not worth keeping**, whatever the brief below says: answer them.\n\n{words}"
)
CHECK_WORTH = (
    "\n**This pull request is a design's, which says what would make it not worth keeping**: check the answers against "
    "the repo. A missing answer, a store or a step the design adds and does not name, and a third answer nobody could "
    "look up are findings; a design that stores again what is already stored, with no reason that holds, is a blocking "
    "one.\n\n{words}"
)


TO_PERSON = (
    "\n**An end that goes to the person is refused once**, where its outcome goes to them or a limit on a move is "
    "spent: you write the question they will read, since only you know what is being decided. The refusal says why it "
    "goes to them, the shape of the question's file, the moves its answers may make, those one answer at least must "
    "make, and each round to account for. Write the file in your scratch directory, for someone who has read nothing "
    "of the work, and run the same command again with `--question <file>`. You need not foresee it."
)


# after words the person typed as *Something else* (§4.9c *Every question can be told to wait*): no code reads them, so
# the session is told what to do with words that only ask to wait
ONLY_WAIT = (
    "If these words only ask that the work wait, change nothing: end the stage with `other`, saying what it waits for "
    "and until when, and make *Not yet* the recommended answer of its question."
)


def _typed(answer: str) -> bool:
    """Whether `answer` opens with the head of *Something else*, in any case (`stagerecord.answer_move`'s own test)."""
    head, colon, _ = answer.partition(":")
    return bool(colon) and head.strip().casefold() == OTHER.partition(":")[0].casefold()


# Where the flow does a step the cadence gives the session, the mechanics say so (design §4.9c, TD-3588): the words name
# the cadence and never a guide, so they read the same for a session whose brief holds none
READ_BY_REVIEW = (
    "\nA review stage reads this work after you, and that is the independent review the cadence asks for: run none of "
    "your own{but}. The home merges."
)
BUT_CHECK_WAITS = ", but for the fact-check a `check-waits` end asks for"
REVIEW_A_WAIT = (
    "\n**Before `build-waits` run that review too**, and give its reviewer these words whole, with the `build waits:` "
    "lines of the entry's Log:\n\n> {words}\n\nWhere it finds work that can be done now, do it and do not end "
    "`build-waits`."
)
REVIEW_A_CHECK = (
    "\n**Before `check-waits` run that review too**, and give its reviewer these words whole, with the `build waits:` "
    "lines of the entry's Log:\n\n> {words}\n\nWhere it finds work that can be done now, do it and do not end "
    "`check-waits`."
)
REVIEW_THE_WAIT = "\n**This pull request makes its entry wait.** {words}{lines}{added}"
RUN_THE_REVIEW = (
    "\n**Before `work-pushed`, run the cadence's independent review** of your work (a fresh subagent on the "
    "cadence's review model), fix what it finds, and post its `cadence-review:` comment on the pull request: "
    "no review stage reads this work on every route to merge. The home merges."
)
DESIGN_ROUNDS = (
    "\nThis design's rounds are the flow's: its review stages' passes over the pull request, as many as it takes, and "
    "they are over when it merges. So of the cadence's steps for a design's rounds, take none: no round of your own, "
    "none of a round's readings (its fact-checks, the closing read, the judge), no verdict from `review_stats.py` and "
    "no `next:` step of its, no end-of-rounds item, and no Go asked for because the rounds ended. What is yours is the "
    "design, the head of its review record (its class and its reach, with `Verdict:`, `Decided:` and `Go by:` left "
    "`pending`), its synopsis and its builds. Where the entry or this repo's rules hold the design for the person, you "
    "write that gate and its question."
)
REVIEW_LINE = (
    "\nThe home posts the cadence's `cadence-review:` line, from your outcome: post none. A finding the cadence calls "
    "`build-changing` is one that `--blocking` counts."
)


# An entry with a `Group:` is a list its build ends line by line (§4.9c *A build ends each finding, and may leave the
# rest*); its review reads each end
WHEN_TO_STOP = (
    "\n**This entry is a list of findings that are worked together.** Work down it, with a commit for each finding or "
    "for a few alike, and write each one's end on its line. You need not finish it. Stop after a finding, never inside "
    "one, once the pull request changes about 500 lines, once your conversation has been summarised or you are told it "
    "is long, or once one finding took most of your run. Then file the rest as one new entry, end those lines `left "
    "to` it, and end `work-pushed` as usual."
)
FINDING_ENDS = (
    "\n**Each finding gets its end on its own line**, after the closing bracket:\n\n"
    "| The line ends | When |\n"
    "|---|---|\n"
    "| ` → tested — <the test>` | a test now holds it; one test may be named by several lines |\n"
    "| ` → removed — <why that is safe>` | the check or the code is taken out |\n"
    "| ` → excused — <why no test can reach it>` | only the live system runs it |\n"
    "| ` → fixed` | the wording, the code or a weak test is put right |\n"
    "| ` → gone — <why>` | it no longer holds on the default branch |\n"
    "| ` → filed as TD-n` | it is another kind of work: it changes behaviour, needs a design, has to wait, or is far "
    "larger than its line said |\n"
    "| ` → left to TD-n` | you stopped before it |\n\n"
    "Write the ends with `agent-cadence run ledger.py edit {id} --section Findings --from <file>` before you archive "
    "{id}: the archive closes the entry to edits. `work-pushed` is refused for a line with no end, and for a line the "
    "default branch has that yours lacks or has reworded."
)
LEFT_FILED = (
    "\n**What is left goes on one new entry**, filed in this pull request: the same `Group:`, Priority and header "
    "fields, the lines left copied word for word without an end, and in its Why the entry it came from. Take its id "
    "with `ao td reserve`, file it with `agent-cadence run ledger.py new --id TD-n`, and write its `Group:` and "
    "`Findings:` with `agent-cadence run ledger.py edit TD-n --section Group --from <file>` and `--section Findings`. "
    "At least one line is ended otherwise than `left to`. An entry that waits for {id} and needs what is left is made "
    "to wait for the new one."
)
READ_THE_ENDS = (
    "\n**This entry is a list.** Read each line's end against the change. A line `left to` another entry is not a "
    "fault. A line ended `removed`, `excused` or `gone` is a claim: check it as it was made. The *Done when* is "
    "judged on the lines that are not left or filed apart."
)
THREE_WAYS = (
    "\n**A line no test runs ends in one of three ways**: **tested**, where the line protects something (one test may "
    "cover a group of like refusals); **removed**, where nothing can reach it, or another check already covers it, and "
    "the line says why that is safe: every caller searched and what keeps the case from arising, or the other check by "
    "its path and line (the reviewer makes the same search and refuses a claim it cannot repeat, since a check can "
    "look pointless until it is needed); **excused**, only where no test can reach the line and the live system does, "
    "its reason on the line. **A check on what comes from outside is never removed as unreachable**: what a person "
    "typed, a file, the network, another process or tool, a record an older version wrote. Our own callers say nothing "
    "about those."
)


# what the sessions around a build set aside are told (design §4.9c *A design begun after a build starts clean*)
BEFORE_CHANGING = (
    "\n**Before `design-needs-changing`**, push what is worth keeping to an open pull request, its branch named with "
    "this entry's id alone, the entries and board items you filed included, and open one for those even where you "
    "wrote no code. The design starts without the code, its session carries what you filed, and what is on no pull "
    "request is not kept. Say in the reason what the design has wrong and what you found."
)
SET_ASIDE_DESIGN = (
    "\nA build of this entry was set aside. {prs} what it wrote: read it for what it found, and put none of its code "
    "on your branch. File the work as builds, and where one should start from that code, name the pull request in its "
    "Fix. Where this entry is itself a part of a design, change that design's text, and in the same pull request "
    "change each open part of it that your change touches."
)
CARRY_FILED = (
    "\nThat build also filed things that are not on the default branch: {files}. Put on your branch each that still "
    "holds: a new entry's file or a new board item's file copied as it stands from that pull request's head, its id "
    "kept, and any other change made again with the helper. Leave out any archive, a live check of the closed pull "
    "request, and what is true only of its code. Say in your pull request's body which you carried, and which you left "
    "out and why. In a repo whose ledger or board is one file, file a new entry or item there again with the helper, "
    "the entry under the id it had. What the default branch already has is not carried twice."
)
CARRY_OWN = (
    "\nCarry over what that build changed in this entry's own file that still holds, the lines it added to the Log "
    "among them."
)
CHECK_FILED = (
    "\nA build of this entry was set aside, and what it filed is to be carried here: {files}, from {prs}. Each is on "
    "this pull request or the default branch, or the body says why not; one that is neither is a finding."
)
LEFT_OPEN = "\nPull request #{pr} names this entry and is {whose}. It stays open and is not yours: write nothing on it."
EARLIER_BUILD = (
    "\nAn earlier build of this entry was set aside.{pr} This worktree may still be on its branch, with its files. "
    "Commit anything uncommitted there to that branch, then start a new branch from the default branch, under a new "
    "name with this entry's id in it. Take from the earlier code only what still holds."
)


def _prs(numbers: list[int], keeps: str) -> str:
    """`Pull request #5163, closed, keeps`, or the same of several."""
    if len(numbers) == 1:
        return f"Pull request #{numbers[0]}, closed, {keeps}"
    return f"Pull requests {', '.join(f'#{n}' for n in numbers)}, closed, {keeps.removesuffix('s')}"


def _set_aside_lines(kind: str, work: Work, aside: bool, check: bool) -> list[str]:
    """What a session is told of a build set aside: the builder's before it ends, the design's, a later build's, and
    each review's check of what was filed. `aside`: the flow has a design stage whose design merges by itself."""
    closed = [x for x in work.set_aside if "left" not in x]
    numbers = [x["pr"] for x in closed]
    files = ", ".join(sorted({str(f) for x in closed for f in x.get("filed") or []}))
    out: list[str] = []
    if kind == "design":
        if numbers:
            out.append(SET_ASIDE_DESIGN.format(prs=_prs(numbers, "keeps")))
        out += [LEFT_OPEN.format(pr=x["pr"], whose=x["left"]) for x in work.set_aside if "left" in x]
    elif kind == "review":
        if files:
            listed = ", ".join(f"#{n}" for n in numbers)
            out.append(CHECK_FILED.format(files=files, prs=f"pull request{'s' if len(numbers) > 1 else ''} {listed}"))
        return out
    elif aside and not check:
        out.append(BEFORE_CHANGING)
        if work.branch or work.pr or not work.rebuilt:
            return out
        pr = f" {_prs(numbers, 'keeps')} what it wrote." if numbers else ""
        out.append(EARLIER_BUILD.format(pr=pr))
    else:
        return out
    if numbers:
        if files:
            out.append(CARRY_FILED.format(files=files))
        out.append(CARRY_OWN)
    return out


@dataclass(frozen=True)
class Work:
    """The entry a stage's session is started for, with the branch and pull request its record already carries, and
    the last move that brought it to this stage (`came`: a review's changes, a refused merge's failing row) and the
    person's own words where their answer sent it here (`answer`)."""

    entry: str
    branch: str | None = None
    pr: int | None = None
    came: str | None = None
    answer: str | None = None
    live_check: bool = False  # the entry's `Kind:` is `live-check`, as the offer read it from the ledger
    group: str | None = None  # the kind of the entry's `Group:`, as the offer read it (§4.9c *A build ends each …*)
    # the record's `set_aside` list, and whether an earlier build stage of the entry is in its history (§4.9c *A design
    # begun after a build starts clean*)
    set_aside: tuple[Mapping[str, Any], ...] = ()
    rebuilt: bool = False
    design_read: bool = False  # the entry's latest `work-pushed` row is a design stage's: a review here reads a design
    # what a review is told where the record marks its pull request as a wait (§4.9c *A build whose entry has to
    # wait*): `build` or `check`, the Log's `build waits:` lines on the default branch, and whether one is added
    wait_mark: str = ""
    wait_lines: int = 0
    wait_promised: bool = False
    verdict_given: bool = False  # a review stage has given the record's pull request a verdict
    job: bool = False  # a built-in seat's job's review, whose `entry` may be a moved repo's `TD-n` (§4.4b)
    pressed_on: str = ""  # a live check: the home whose log holds the press it waited on, where this one's does not


@dataclass(frozen=True)
class StageLaunch:
    """A stage's session as it would be created, with the model its stage names. `pick` says where the team's
    `team_show` reading names the login it starts on: `("stages", <stage key>)` or `("audits", <audit key>)`, or where
    the home's `builtins_show` reading of the set `on_set` names it: `("builtins", <seat key>)`, a job's (§4.9d *The
    login a seat starts on*); None for a launch that reads no list."""

    launch: teams.Launch
    model: str
    pick: tuple[str, str] | None = None
    on_set: str | None = None
    # the kind of work the launch makes a session for (§4.10 *A build stage's look is read by a job*, TD-2562): a flow
    # stage's `does` (`build`, `design`, `review`), `job` for a job's own session, `audit` for an audit's run
    kind: str = ""
    # the stage's or audit's `prompts`, where it is `ask` or `all` (§4.9c, §4.9e *A stage's `prompts` rides the record
    # and its launch record*, TD-2973): given to a create on a login, the login's or the node's; None launches as `skip`
    prompts: str | None = None

    def create_params(self, controllers: list[str]) -> dict[str, Any]:
        """The `create` RPC's arguments: a team session's, supervised, so a permission prompt pending on it fills
        the director or the repo's prompts seat (§6 rule 3), it has a launch record, which a move down its login list
        (§4.9e) and a person's Restart (§6 rule 2) replay, and the home never reads it as one the person started
        (`by_person`); `stage`, the launch's kind, which the record keeps and for which its create reads its tool's
        version (§4.3, TD-2158, TD-2562)."""
        return {**self.launch.create_params(controllers), "stage": self.kind or True}


def team_started(marks: Mapping[str, Any] | None, team: str) -> bool:
    """Whether the team is started, from the home's team marks (the `host` record's `teams`, or the `host` read's
    `team_marks`): its started mark and nothing else (§4.9d *Started is a mark the home keeps*)."""
    return teamstore.started(marks, team)


def stage_of(doc: dict[str, Any], key: str) -> dict[str, Any]:
    """The stage of `doc` whose key is `key`."""
    for st in doc.get("stages") or []:
        if isinstance(st, dict) and flow3.key_of(st.get("name")) == key:
            return st
    raise teams.TeamError(f"this flow has no stage {key!r}")


def _body(text: str) -> str:
    """A brief's text without its front matter."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                return "\n".join(lines[i + 1 :]).strip()
    return text.strip()


def brief_for(
    stage: dict[str, Any],
    place: str,
    flow_dir: Path | None,
    read: repoconfig.Reader | None = None,
    checkout: Path | None = None,
) -> str:
    """The stage's brief, its `also` appended (§4.9c): no `brief:` is its kind's standard one; a name is a standard
    brief, one in the flow's own directory, or, for a flow that is not a repo's, one of the org's. In a built-in any
    other name is the brief of an audit the repo adds, a path in the team's `checkout` (TD-4124)."""
    name = stage.get("brief") or stage["does"]
    if name in flow3.STANDARD:
        text = (flow3.STANDARD_DIR / f"{name}.md").read_text(encoding="utf-8")
    else:
        reader = read or flow3._read
        try:
            if place == "package":
                text = _repo_brief(str(name), checkout, read)
            else:
                text = reader(flow_dir / "briefs" / f"{name}.md") if flow_dir is not None else None
        except (OSError, ValueError) as e:
            raise teams.TeamError(f"{stage.get('name')}: brief {name!r} cannot be read ({e})") from None
        if text is None and place not in ("repo", "package"):
            text = flow3._read(flow3.org_briefs() / f"{name}.md")
        if text is None:
            raise teams.TeamError(f"{stage.get('name')}: brief {name!r} cannot be read")
        if place == "package" and not _body(text):  # an added audit's, emptied in the checkout
            raise teams.TeamError(f"{stage.get('name')}: brief {name!r} has no text")
    also = stage.get("also")
    return _body(text) + (f"\n\n{also.strip()}" if isinstance(also, str) and also.strip() else "")


def _repo_brief(name: str, checkout: Path | None, read: repoconfig.Reader | None) -> str | None:
    """The brief `name`, a path in the repo, from the team's `checkout`: this host's disk with no `read`."""
    if checkout is None or flow_added.paths_problem(name) is not None:
        return None
    return flow_added.read_checkout(checkout, name) if read is None else read(checkout / name)


def briefs(
    org: orgmod.Org,
    team: orgmod.TeamDef,
    doc: Mapping[str, Any],
    *,
    host: str,
    here: str,
    place: str = "package",
    flow_dir: Path | None = None,
    files: teams.Files | None = None,
) -> list[dict[str, str]]:
    """Each stage's brief as a session's start would read it now, in the stages' order, by the checkout and reader
    `launch` uses (§4.9c *The flow's content hash*). Raises what `launch` would: `TeamError`, or a read's error."""
    _, read = teams._checkout(org, team, team.repo, host, here, files, f"team {team.name}: the flow's briefs")
    return [
        {"stage": flow3.key_of(st.get("name")), "text": brief_for(st, place, flow_dir, read)}
        for st in doc.get("stages") or []
        if isinstance(st, dict)
    ]


def _worth_keeping() -> str:
    return WORTH_KEEPING.read_text(encoding="utf-8").strip()


def _group_lines(kind: str, work: Work) -> list[str]:
    """What the build and the review of an entry with a `Group:` are told; no other session is told it."""
    if not work.group or work.job or kind not in ("build", "review"):
        return []
    out = [WHEN_TO_STOP, FINDING_ENDS, LEFT_FILED] if kind == "build" else [READ_THE_ENDS]
    out = [x.format(id=work.entry) if x in (FINDING_ENDS, LEFT_FILED) else x for x in out]
    return [*out, THREE_WAYS] if work.group == "tests" else out


def _wait_told(work: Work) -> str:
    """The wait's words to a review stage whose pull request the record marks (§4.9c *A build whose entry has to
    wait*), with the count of the entry's waits and whether this one adds a line."""
    check = work.wait_mark == "check"
    count, added = "", ""
    if work.wait_lines:
        count = f"\n\nThe entry's Log on the default branch holds {work.wait_lines} `build waits:` lines: read them."
    if not check:
        added = (
            "\n\nThis pull request adds one, which gives the reason."
            if work.wait_promised
            else "\n\nThe session left the wait as a question, and no `build waits:` line is promised: judge it by "
            "the gate, the entry and the person's answer."
        )
    return REVIEW_THE_WAIT.format(words=stage_waits.words(check=check), lines=count, added=added)


def told(stage: dict[str, Any], key: str, work: Work, *, adds_review: bool, aside: bool = False) -> str:  # noqa: C901 — TD-3724
    """How this stage is taken and ended: the `{flow}` of its session's prompt."""
    kind = stage["does"]
    lines = [f"You hold **{work.entry}** in the stage **{stage['name']}** (`{key}`, a {kind} stage)."]
    if work.branch or work.pr:
        where = " and ".join(
            x
            for x in (f"branch `{work.branch}`" if work.branch else "", f"pull request #{work.pr}" if work.pr else "")
            if x
        )
        lines.append(f"Its record already carries {where}: read what is there and work on that branch.")
    elif kind != "review":
        lines.append("It has no branch yet: branch off the default branch and open its one pull request.")
    if work.came:
        lines.append(f"It came to this stage by a move whose reason was: {work.came}")
    if work.answer:
        lines.append(f"The person's answer that sent it here, in their own words: {work.answer}")
        if _typed(work.answer):
            lines.append(ONLY_WAIT)
    lines.append(
        '\nEnd the stage with one command, run in your worktree: **`ao stage end <outcome> [--reason "…"]`**. Until '
        "you run it you are working, and a red check or a failing test is no outcome. The home checks each outcome's "
        "fact and refuses one the facts contradict, saying which, and you carry on. Every outcome but `work-pushed` "
        "and `ship` needs `--reason`. The outcomes, and what each is checked on:"
    )
    if kind == "review":
        lines[-1] = lines[-1].replace('[--reason "…"]', '[--reason "…"] [--findings <n> [--blocking <m>]]')
    check = work.live_check and kind in flow3.WRITES
    lines += [f"- `{o}`: {FACTS[o]}" for o in (*flow3.OUTCOMES[kind], flow3.OTHER)]
    if check:
        lines.append(f"- `{CHECK_WAITS}`: {CHECK_WAITS_FACT}")
        read = CHECK_READ_BEFORE if adds_review else CHECK_READ_AGAIN
        lines.append(LIVE_CHECK.replace("{merges}", read if work.verdict_given else CHECK_MERGES))
        if work.pressed_on:
            lines.append(PRESSED_ON.format(name=work.pressed_on))
    elif kind == "build":
        lines.insert(-1, f"- `{stage_waits.BUILD_WAITS}`: {BUILD_WAITS_FACT.format(id=work.entry)}")
        lines[-1] += LAST_STEP  # nothing in a repo that has not moved (§4.4b *What finishes an entry's work …*)
        lines.append(WAIT_NOT_PART)
    elif kind == "design":
        lines.append(DESIGN_PR.format(id=work.entry))
        lines.append(ANSWER_WORTH.format(words=_worth_keeping()))
    elif kind == "review" and work.design_read and not work.live_check:
        lines.append(CHECK_WORTH.format(words=_worth_keeping()))
    if not work.live_check:
        lines += _group_lines(kind, work)
    lines += _set_aside_lines(kind, work, aside, check)
    if entryid.is_id(work.entry) and not work.job:  # a job's end to the person is a notice, and takes no question
        lines.append(TO_PERSON)
    if kind == "review":
        if work.wait_mark:
            lines.append(_wait_told(work))
        lines.append(REVIEW_LINE)
    elif adds_review:
        lines.append(RUN_THE_REVIEW)
        if kind == "build" and not work.live_check:
            lines.append(REVIEW_A_WAIT.format(words=stage_waits.words()))
        elif check and work.verdict_given:
            lines.append(REVIEW_A_CHECK.format(words=stage_waits.words(check=True)))
    else:
        lines.append(READ_BY_REVIEW.format(but=BUT_CHECK_WAITS if check and not work.verdict_given else ""))
    if kind == "design" and not check:
        lines.append(DESIGN_ROUNDS)
    return "\n".join(lines)


def launch(
    org: orgmod.Org,
    team: orgmod.TeamDef,
    doc: dict[str, Any],
    key: str,
    work: Work,
    *,
    host: str,
    here: str,
    place: str = "package",
    flow_dir: Path | None = None,
    files: teams.Files | None = None,
    name: str | None = None,
    extra: str | None = None,
    person: list[dict[str, Any]] | None = None,
    template: Path | None = None,
) -> StageLaunch:
    """The session for `key` on `work`, nothing created: the role of the stage's kind, its lane the one entry (or a
    job's work order, `name` then the session's name, `stage_job_start.review_launch`). `extra` is a section told after
    the stage's brief: a fix job's words, in place of an entry's (§4.9c *What the review stage reads*, TD-3039).
    `person` given is taken as the person's own additions in place of the layers' (`[]`: none), and `template` in place
    of the stage template: the builder's set composes a stage's prompt with both (§4.9b *A builder's fitness*)."""
    stage = stage_of(doc, key)
    kind, name = stage["does"], name or f"{key}-{work.entry.lower()}"
    where = f"team {team.name}: {name}"
    checkout, read = teams._checkout(org, team, team.repo, host, here, files, where)
    try:
        cfg = repoconfig.load(checkout, read=read)
        cfg.venv = teams.node_venv(host, here)
        role = repoconfig.resolve_role(cfg, ROLE_OF[kind], org.roles)
    except (KeyError, ValueError, OSError) as e:
        raise teams.TeamError(f"{where}: {str(e).strip(chr(34))}") from None
    line = next((m for m in team.members if m.role == role.name), None)
    person, unlisted = teams._person(org, team.repo, role, here, where) if person is None else (person, False)
    brief = brief_for(stage, place, flow_dir, read)
    under = repoconfig.UnderFlow(
        told(
            stage,
            key,
            work,
            adds_review=key in flow3.independent_review(doc),
            aside=any(flow3.merges_alone(doc, flow3.key_of(s.get("name"))) for s in doc.get("stages") or []),
        ),
        brief=f"{brief}\n\n{extra.strip()}" if extra and extra.strip() else brief,
    )
    try:
        prompt, made = role.compose(
            [work.entry],
            read=read,
            supplement=line.brief if line is not None and line.brief else None,
            flow=under,
            template_file=template or (None if kind == "review" else STAGE_TEMPLATE),
            person=person,
        )
    except ValueError as e:
        raise teams.TeamError(f"{where}: {e}") from None
    profile = (line.profile if line is not None else None) or role.profile or ""
    adapter = teams.profiles.DEFAULT_ADAPTER
    if profile:
        try:
            adapter = teams.profiles.get(profile).adapter
        except (KeyError, ValueError) as e:
            raise teams.TeamError(f"{where}: {str(e).strip(chr(34))}") from None
        if adapter == teams.profiles.SHELL_ADAPTER:
            raise teams.TeamError(f"{where}: profile {profile!r} runs a shell, and a stage's session is an agent's")
    x = teams.Launch(
        name=name,
        role=role.name,
        home=team.repo,
        dir=checkout,
        team=team.name,
        project=org.project_of(team.repo),
        profile=profile,
        adapter=adapter,
        prompt=prompt,
        grants=list(role.grants),
        lane=[work.entry],
        ledger=cfg.ledger,
        host=host if host != here else "",
        context_bound=role.context_bound,
        prompt_from=made,
        unlisted=unlisted,
    )
    return StageLaunch(x, str(stage["model"]), ("stages", key), kind=str(kind), prompts=flow3.prompts_of(stage))


def on_login(call: Any, team: str, got: StageLaunch) -> dict[str, Any] | None:
    """The `create` arguments that put the launch on its login (§4.9e *The launch on a login*): `{}` for a launch
    as before (a launch with no `pick`; a team the home's reading does not show switched; a job's before the
    cut-over), the list as names for a launch on a node (`on_node`, `on_set_node`), else the login the reading
    picks with the model and the list — the team's, or for a job the built-in set's (`on_set`, §4.9d *The login a
    seat starts on*, no team's reserve added) — or None when nothing is to start: no login of the list usable (the
    usage gate holds it) or none offering the model (*cannot run*)."""
    if got.pick is None:
        return {}
    kind, key = got.pick
    if got.launch.host:
        return on_set_node(call, got, key) if kind == "builtins" else on_node(call, team, got)
    if kind == "builtins":
        # a pick's read of the logins (fresh=True, §4.2b *A launch's pick reads the logins*, TD-2734)
        shown = call("builtins_show", set=got.on_set or builtinstore.DEFAULT, fresh=True) or {}
        if not shown.get("cut_over"):
            return {}
        rows, listed = shown.get("seats"), [str(lk) for lk in shown.get("order") or ()]
        where = f"built-in set {got.on_set or builtinstore.DEFAULT}"
    else:
        shown = call("team_show", team=team, entries=False, fresh=True) or {}
        if not shown.get("switched"):
            return {}
        rows = (shown.get("flow") or {}).get("stages") if kind == "stages" else shown.get("audits")
        listed = [str(r["login"]) for r in shown.get("logins") or () if r.get("login")]
        where = f"team {team}"
    row = next(
        (r for r in rows or () if (flow3.key_of(r.get("name")) if kind == "audits" else r.get("key")) == key), None
    )
    if row is None:  # the home's reading names no such stage, audit or seat: nothing to pick from
        log.warning("%s: its reading names no %s %r, so no login is picked and nothing starts", where, kind, key)
        return None
    now = row.get("now") or {}
    if now.get("state") != "usable" or not now.get("login"):
        return None
    login = str(now["login"])
    return {
        "login": login,
        "adapter": logins.split(login)[0],
        "profile": "",
        "seat_model": got.model,
        "login_list": listed,
    }


def on_node(call: Any, team: str, got: StageLaunch) -> dict[str, Any] | None:
    """A team on a node (§4.9e *A team on a node*, TD-2068): the launch goes with the team's list as names and the
    model, and the node's own pick takes the login (`create` with no login). `{}` for a team the home's reading does
    not show switched, None for one whose list is empty or where the node's report offers the stage's or the audit's
    model on no login of it, as `on_login` starts nothing on the home's own host (TD-2769); a reading that waits, or
    none held, is sent, the node's refusal being the wait or the check. The team's *cannot run* mark
    is the page's alone, and holds back no launch: a model the node refused is held back in the home's memory instead
    (`NODE_HOLDS`, TD-2582)."""
    shown = call("team_show", team=team, entries=False) or {}
    if not shown.get("switched"):
        return {}
    listed = [str(r["login"]) for r in shown.get("logins") or () if r.get("login")]
    if not listed:
        log.info("team %s: nothing starts on its node — its list is empty", team)
        return None
    kind, key = got.pick or ("", "")
    rows = (shown.get("flow") or {}).get("stages") if kind == "stages" else shown.get("audits")
    row = next(
        (r for r in rows or () if (flow3.key_of(r.get("name")) if kind == "audits" else r.get("key")) == key), None
    )
    if ((row or {}).get("now") or {}).get("state") == "none":
        log.info("team %s: nothing starts on %s — no login in its list offers %s", team, got.launch.host, got.model)
        return None
    return {"profile": "", "seat_model": got.model, "login_list": listed}


def on_set_node(call: Any, got: StageLaunch, seat: str) -> dict[str, Any] | None:
    """A job's session on a node (§4.9e *A team on a node*, §4.9d *Where a seat's session launches*, TD-2068): the
    launch goes with the built-in set's list as names and the seat's model, and the node's own pick takes the login.
    `{}` before the cut-over, None where the set's list is empty, its reading names no such seat, or the node's report
    offers the seat's model on no login of the list (TD-2769). The set's mark
    for the seat on that node is the page's alone (`builtins_node_cannot`): a refused model is held back in the
    home's memory (`NODE_HOLDS`, TD-2582)."""
    name = got.on_set or builtinstore.DEFAULT
    shown = call("builtins_show", set=name) or {}
    if not shown.get("cut_over"):
        return {}
    host = got.launch.host
    row = next((r for r in shown.get("seats") or () if r.get("key") == seat), None)
    listed = [str(lk) for lk in shown.get("order") or ()]
    if row is None or not listed:
        why = "its list is empty" if row is not None else f"its reading names no seat {seat!r}"
        log.info("built-in set %s: nothing starts for %s on %s — %s", name, seat, host, why)
        return None
    if ((row.get("node_now") or {}).get(host) or {}).get("state") == "none":
        log.info("built-in set %s: nothing starts for %s on %s — no login offers %s", name, seat, host, got.model)
        return None
    return {"profile": "", "seat_model": got.model, "login_list": listed}


class NotStarted(Exception):  # noqa: N818 — a reason, not an error: the pass's refusal names it
    """No session was started, for the reason it carries, which the act's refusal names and so the note of a refusal
    that stands (§4.9c *A refusal that stands*, TD-2582)."""


def node_hold(got: StageLaunch, team: str) -> tuple[str, str, str] | None:
    """Where a launch sent to a node as a list is held back after the node's *no login offers* (`NODE_HOLDS`): the
    owner (the team, or the built-in set's seat), the node and the model. None for a launch that reads no list or
    goes to the home's own host."""
    if not got.launch.host or got.pick is None or not got.model:
        return None
    kind, key = got.pick
    owner = teamstore.seat_owner(got.on_set or builtinstore.DEFAULT, key) if kind == "builtins" else None
    return owner or teamstore.team_owner(team), got.launch.host, got.model


def _who(got: StageLaunch, team: str) -> str:
    """What cannot run, in the note's words: the team, or the built-in set's seat."""
    if got.pick is not None and got.pick[0] == "builtins":
        return f"built-in set {got.on_set or builtinstore.DEFAULT}'s {got.pick[1]}"
    return team


def _node_refused(call: Any, team: str, got: StageLaunch, sent: Mapping[str, Any], e: AgentError) -> None:
    """A node's `create` refused for its list (§4.9e *A team on a node*) raises `NotStarted` with its reason: *no login
    usable* is a wait; *no login offers <model>* holds that model back for the team, or the built-in set's seat, on
    that node with a back-off (`NODE_HOLDS`, TD-2582), and writes the mark the page draws — a mark not written leaves
    the hold. Anything else is not one, and returns for the caller to raise it."""
    words, host = str(e), got.launch.host
    if teamstore.NO_LOGIN_USABLE in words:
        log.info("team %s: its node holds the launch waiting — %s", team, words)
        raise NotStarted(f"{host} holds the launch waiting: {words}")
    if teamstore.NO_LOGIN_OFFERS not in words:
        return
    held = node_hold(got, team)
    because = f"{_who(got, team)} cannot run {got.model} on {host}: no login in its list offers {got.model}"
    if held is not None:
        hold = teamstore.NODE_HOLDS.refuse(*held, because)
        log.warning("%s; asked again after %s (refusal %d in a row)", because, hold.until.isoformat(), hold.refusals)
    try:
        if got.pick is not None and got.pick[0] == "builtins":
            name, seat = got.on_set or builtinstore.DEFAULT, got.pick[1]
            call(
                "builtins_node_cannot", set=name, seat=seat, host=host, model=got.model, logins=list(sent["login_list"])
            )
        else:
            shown = call("team_show", team=team, entries=False) or {}
            flow = str((shown.get("flow") or {}).get("name") or "")
            call("team_node_cannot", team=team, model=got.model, logins=list(sent["login_list"]), flow=flow)
    except AgentUnavailable:
        raise
    except AgentError as err:  # the page's mark alone is lost: the hold stands all the same
        log.warning("%s: the page's mark was not written: %s", because, err)
    raise NotStarted(because)


def _node_took(call: Any, team: str, got: StageLaunch) -> None:
    """The node took a launch sent as a list: the hold on its model ends, and so does the page's mark naming that
    model (TD-2582). A mark the home would not remove is logged, and the launch stands."""
    held = node_hold(got, team)
    if held is None:
        return
    if teamstore.NODE_HOLDS.clear(*held):
        log.info("%s: %s took a launch on %s, so the model is no longer held back", _who(got, team), held[1], held[2])
    try:
        if got.pick is not None and got.pick[0] == "builtins":
            name, seat = got.on_set or builtinstore.DEFAULT, got.pick[1]
            call("builtins_node_cannot", set=name, seat=seat, host=held[1], model=got.model, clear=True)
        else:
            call("team_node_cannot", team=team, model=got.model, clear=True)
    except AgentError as err:  # the launch is made: a failure here, the home's link among them, never undoes it
        log.warning("%s: the page's mark on %s was not removed: %s", _who(got, team), held[1], err)


class NoRoom(Exception):  # noqa: N818 — a start held, not a failure: the name the design gives it
    """A start held for want of room on its host (§4.9 *Room on a host*, TD-2512): its create refused it as `no-room`,
    or an earlier start of the same pass was refused on that host (`room_out`). `room` is the refusal's
    `{host, why, live, cap, share_free}`, with `free_bytes` where a
    full disk is short of bytes."""

    def __init__(self, room: Mapping[str, Any]):
        self.room = dict(room)
        super().__init__(f"no room on {self.room.get('host')}: {self.room.get('why')}")


def room_of(e: AgentError) -> dict[str, Any] | None:
    """The `room` a create's refusal carries in its data, else None: a refusal for room is told by its data alone,
    never by its words."""
    room = e.data.get("room") if isinstance(e.data, dict) else None
    return dict(room) if isinstance(room, dict) else None


def start(  # noqa: C901 — TD-3724
    call: Any,
    org: orgmod.Org,
    team: orgmod.TeamDef,
    got: StageLaunch,
    *,
    room_out: dict[str, dict[str, Any]] | None = None,
    freed: bool = False,
) -> dict[str, Any] | None:
    """Create the stage's session, or None: the team is not started, a live session holds the name, or no login of
    the team's list can start it now (`on_login`). The started mark is read from the home just before the create, so
    a Wind down during the pass starts nothing after it. A create that does not answer (`AgentUnavailable`) may have
    brought the session up, so the session its name claims is ended before the error is raised (§4.9c act 5); one
    that came up after that close is the stranded close's. A launch to a node whose model the node refused raises
    `NotStarted` with the node's words while the hold stands, asking nothing past the started mark (TD-2582), and so
    does the node's own refusal of the list.

    The create waits for room (§4.9 *Room on a host*, TD-2512): refused for want of it, `NoRoom` is raised and the
    host's `room` written in `room_out`, the pass's hosts that refused it; a later start of the pass whose launch is
    on such a host is held the same way just before its create — after the started mark, the name and the login are
    read, so a start given up for those is given up as now — unless it follows an end that freed a live holder's
    place (`freed`), whose create tests afresh."""
    host = call("host") or {}
    if not team_started(host.get("team_marks"), team.name):
        return None
    held = node_hold(got, team.name)
    if held is not None and (words := teamstore.NODE_HOLDS.held(*held)):
        raise NotStarted(words)
    x = got.launch
    on = {"host": x.host} if x.host else {}
    if call("name_check", dir=str(x.dir), name=x.name, repo=str(x.dir), **on).get("verdict") in ("live", "suspended"):
        return None
    if (login := on_login(call, team.name, got)) is None:
        return None
    where = str(x.host or host.get("host") or "")
    if room_out is not None and not freed and where in room_out:
        raise NoRoom(room_out[where])
    if login and got.prompts:  # a switched team's launch alone: a host not switched over refuses the word (§4.9e)
        login = {**login, "permission_prompts": got.prompts}
    listed = bool(x.host and login.get("login_list") and not login.get("login"))
    try:
        made = call("create", **{**got.create_params([]), **login, "wait_for_room": True})
    except AgentUnavailable:
        _end_unanswered(call, got)
        raise
    except AgentError as e:
        if (room := room_of(e)) is not None:
            if room_out is not None:
                room_out[where] = room
            raise NoRoom(room) from None
        if listed:
            _node_refused(call, team.name, got, login, e)
        raise
    if listed:
        _node_took(call, team.name, got)
    return made


UNANSWERED = "its create did not answer"
CLAIM_REFUSED = "its claim was refused: "  # the closer of a session whose claim was refused begins so (`ending`)


def _end_unanswered(call: Any, got: StageLaunch) -> None:
    """End the session a create that did not answer may have made: the id its name claims (`naming.base_id`, the
    create's `dir` and `repo`), on its node in the home's form. Its failure is logged, never raised over the
    create's."""
    x = got.launch
    sid = naming.base_id(x.dir, str(x.dir), x.name)
    address = f"{sid}@{x.host}" if x.host else sid
    try:
        end(call, address, UNANSWERED)
    except Exception:  # noqa: BLE001 — the create's own error is the one raised
        log.warning("%s: the session of a create that did not answer could not be ended", address, exc_info=True)


def holder_of(got: StageLaunch, created: dict[str, Any]) -> str:
    """The created session as its record's holder: on a node, the home's `id@node` form (§4.4a)."""
    sid, host = str(created["id"]), got.launch.host
    return sid if not host or "@" in sid else f"{sid}@{host}"


def claim(call: Any, holder: str, tid: str) -> str | None:
    """Write the holder's claim on the entry (§4.9c act 5): None, or why it was refused. A home that did not answer
    refused nothing: `AgentUnavailable` is raised, so no refused start rests on it (TD-4130)."""
    try:
        call("progress", id=holder, ref=tid, status="claimed")
    except AgentUnavailable:
        raise
    except AgentError as e:
        return str(e)
    return None


def end(call: Any, holder: str, why: str = "its stage record no longer names it", *, ask: bool = False) -> bool:
    """Close a session an act took its record from, as the tick closes one. A session of this host already gone is no
    failure. Anything else is, so the caller reports the session as left running: above all a node's `no session`,
    which the home answers from its copy of that node's records, and that copy can lag a session still running.

    With `ask` (a job's and an audit's reach), whether the holder was live before the close — its record read first,
    neither `exited` nor `closed`, the host count's own rule — so an offer again knows its end freed a place
    (`start`'s `freed`, §4.9 *Room on a host*, TD-2512); a holder already gone (`no session`) frees nothing. A
    holder that already reads `closed` is sent no close: a job's record names it until a start is taken (TD-3546).
    Without `ask`, whether a close was made."""
    live = True
    if ask:
        try:
            was = call("get", id=holder)
        except AgentUnavailable:
            raise
        except AgentError:
            was = None  # no record: the close below says whether that is a failure
        if isinstance(was, dict) and was.get("state") == "closed":
            return False
        live = isinstance(was, dict) and not is_ended(was)
    try:
        call("close", id=holder, closer={"by": "tick", "why": why})
    except AgentUnavailable:
        raise
    except AgentError as e:
        if "@" in holder or str(e) != f"no session {holder}":
            raise
        return False
    log.info("%s: closed, %s", holder, why)
    return live


FINISHED = "its part is over"
NO_HOLDER = "no open record names it"  # an ended session the pass started that nothing names (§4.9c act 5, TD-2679)


def finish(call: Any, holder: str, stamp: str) -> bool:
    """Close a session that reported its part over and has rested at `stamp` since the pass before (§4.9c act 5). The
    pass reads a copy of the records, so the session is read again first, and left alone where it has taken a turn,
    runs a subagent or a background shell, was taken over, or reads anything but `idle` (TD-2574). Whether it was
    closed."""
    try:
        now = call("get", id=holder)
    except AgentUnavailable:
        raise
    except AgentError as e:
        if str(e) == f"no session {holder}":
            return False
        raise
    if now.get("state") != "idle" or now.get("shells_live") or now.get("subagents_live") or not now.get("unattended"):
        return False
    if idle_stamp(now) != stamp:
        return False
    end(call, holder, FINISHED)
    return True


def close_ended(call: Any, holder: str, why: str) -> bool:
    """Close an ended session no open record names (§4.9c act 5, TD-2679), with no `get` first: the close carries its
    condition (`if_ended`), so the record's own host closes it only where it still reads `exited`, unattended,
    unsuspended and not `moving`, and otherwise answers `left` and changes nothing; a node at another build is skipped
    by the home (`skipped: build`). A `no session` answer is no failure. Whether it was closed; any other error raises,
    and the pass tries again next time."""
    try:
        got = call("close", id=holder, closer={"by": "tick", "why": why}, if_ended=True)
    except AgentUnavailable:
        raise
    except AgentError as e:
        if str(e).startswith(f"no session {holder.split('@', 1)[0]}"):
            return False
        raise
    if isinstance(got, Mapping) and got.get("left"):
        return False
    log.info("%s: closed, %s", holder, why)
    return True


NudgeKind = Literal["stage", "job", "audit"]


def nudge_line(kind: NudgeKind, ref: str, minutes: int, stage: str | None = None, *, disk: bool = False) -> str:
    """The one line a holder at rest is sent (design §4.9c act 4 *Nudged before it is replaced*, TD-3459): a stage's
    session names its entry `ref` and `stage`, a job's its key, an audit's its key. `minutes` are its rest's. Nothing in
    it is a session's words. `disk`: a holder a full temporary disk stopped, sent the second line once the disk has
    space (*A full temporary disk holds the act*, TD-3461)."""
    if disk:
        named = f"`{ref}`, stage `{stage}`" if kind == "stage" else f"`{ref}`"
        return (
            "[shiftlead] this machine's temporary disk was full or nearly full and has space again. Carry on from "
            f"where you stopped with {named}, and run `ao stage end` when its work is done."
        )
    what = {
        "stage": f"your stage is not ended: `{ref}`, stage `{stage}`",
        "job": f"your job is not ended: `{ref}`",
        "audit": f"your audit is not ended: `{ref}`",
    }[kind]
    return (
        f"[shiftlead] you have been idle {minutes} minutes and {what}. Carry on from where you stopped, and run "
        "`ao stage end` when its work is done. If only a person can clear what stops you, ask them with "
        "`ao msg person`."
    )


def nudge(call: Any, holder: str, rest: datetime, line: str) -> dict[str, Any]:
    """Ask the host of `holder` to type `line` to it for the rest begun at `rest` (§4.9c act 4 *How it is sent*,
    TD-3459), with none of the repo's locks held: the answer is `{answer: left|later|tried|sent}`, and `skipped:
    build` where its node is at another build, so no line can reach it. A record gone answers `left`."""
    try:
        got = call("stage_nudge", id=holder, rest=rest.isoformat(), line=line)
    except AgentUnavailable:
        raise
    except AgentError as e:
        if str(e).startswith(f"no session {holder.split('@', 1)[0]}"):
            return {"answer": "left"}
        raise
    return dict(got) if isinstance(got, Mapping) else {"answer": "left"}


Nudge = Callable[[str, datetime, str], Mapping[str, Any]]


def nudge_holder(
    send: Nudge | None, holder: str, rest: datetime | None, minutes: timedelta, kind: NudgeKind, ref: str,
    stage: str | None = None, *, disk: bool = False,
) -> Mapping[str, Any]:  # fmt: skip
    """A pass's nudge act (§4.9c act 4, TD-3459) on the holder `holder` at rest since `rest` for `minutes`, through
    `send` (a reach's `nudge`): the host's answer. With no `send` or no rest, nothing is asked and the answer is
    `left`; a failure is logged and answered `left`, so the next pass asks again."""
    if send is None or rest is None:
        return {"answer": "left"}
    line = nudge_line(kind, ref, int(minutes.total_seconds() // 60), stage, disk=disk)
    try:
        return send(holder, rest, line)
    except Exception:  # noqa: BLE001 — one nudge's failure is the next pass's to try again
        log.exception("the nudge of %s for %s failed", holder, ref)
        return {"answer": "left"}
