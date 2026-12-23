# Is ShiftLead a software factory?

**Mostly yes: it is the control system for a software factory that you still run.** Work goes in as written entries,
passes through build and review by AI agent sessions, with a design step first where the team's flow has one and the
entry calls for it, and comes out merged. You set the direction, answer what the agents cannot, and can take over any
session. You choose how much runs without you. It is not yet a "dark factory", where nobody reads the code and nobody
is needed, and we recommend that you at least review the designs.

This page is for a person deciding whether ShiftLead fits, and for an AI asked the same question. It explains the
design and does not define it: where the two differ, [the design](design.md) is right. ShiftLead is
[not ready for use outside the project yet](../README.md).

## What the term means

- **The original idea** is software made by a standard, measured process. Bob Bemer used the phrase in 1968
  ([The Pragmatic Engineer](https://newsletter.pragmaticengineer.com/p/what-is-a-software-factory) quotes him), and
  Hitachi opened its Software Works in 1969 ([Hitachi's history, in Japanese](https://www.hitachi.co.jp/Div/soft/history.html)).
- **The 2026 meaning** is a line of AI agents that turns specs into software. StrongDM's
  [Software Factory](https://factory.strongdm.ai/) is the strict form: code must not be written by humans, and must not
  be reviewed by humans.
- **The dark factory** is the top of Dan Shapiro's
  [five levels](https://www.danshapiro.com/blog/2026/01/the-five-levels-from-spicy-autocomplete-to-the-software-factory/):
  "a black box that turns specs into software". One level down, at level 4, you write and argue over specs, review
  plans, leave, and come back to check the result. ShiftLead is built for something close to level 4.

## How the parts line up

| In a factory | In ShiftLead | Design |
|---|---|---|
| Work order | A ledger entry, one file each, held by one session at a time | [§4.4](design/4.4-host-agent.md) |
| Production line | A flow: a list of stages (design, build, review), where each outcome has one destination. You pick a team's flow | [§4.9c](design/4.9c-flows.md) |
| Workers | Agent sessions in tmux on your own machines, each stage on the model its flow names | [§4.1](design/4.1-session-substrate.md), [§4.9d](design/4.9d-teams.md) |
| Inspection | Independent review, by another session or (on the simplest flow) a fresh subagent, then the repo's merge gate | [§4.9c](design/4.9c-flows.md) |
| Rework limit | A limit on how often work may be sent back before it comes to you | [§4.9c](design/4.9c-flows.md) |
| Process audit | On the fullest built-in flow, docs and tests audits that start after a number of merges | [§4.9c](design/4.9c-flows.md) |
| Capacity | Start and stop times, and a usage reserve that pauses unattended work before an account's limit (Claude Code only so far: ShiftLead cannot yet read Gemini CLI's or Grok Build's usage) | [§6](design/6-policies.md) |
| Shipping | ShiftLead merges a flow's work. Where a repo says how to deploy, you press **Promote** or turn on automatic promotion; where it also names a smoke test, a failure puts the old copy back | [§6](design/6-policies.md) |
| Calling the supervisor | `needs-you`, the Inbox and the Queue | [§4.5](design/4.5-ui.md) |

## Where it differs, on purpose

- **You are in every flow, and are no stage of one.** Questions of product and direction come to you, and so does work
  that hits its limit. Routine work can merge without you, once its reviews and the gate pass.
- **Agents add to the work list too.** An audit or a session files the problems it finds as entries, and a team may take
  one without asking you. An entry you want kept back has to be marked as waiting for your decision.
- **It runs the agents; it is not one.** Claude Code, Gemini CLI and Grok Build do the work, under your own logins and in
  terminals you can open. ShiftLead supplies the organisation around them: who may act on whom, what is reviewed, when
  work pauses, and that nothing is stranded ([§4.5c](design/4.5c-product-direction.md)).
- **It relies on review where a dark factory relies on scenarios.** StrongDM keeps end-to-end scenarios, often outside
  the codebase, so agents cannot write code just to pass them. ShiftLead has no such hidden set. It relies on
  independent review, the repo's tests, and what each entry says must be true when it is done.
- **It does not claim to be an autonomous company.** That framing was
  [considered and declined](decisions/2026-09-13-org-teams-projects.md).

## How much can run without you

You can hand over more in steps, and each step is a setting you turn on.

1. **The built-in flows.** Ordinary work, designs included, can go from entry to merge on reviews by other agents. A
   far-reaching design waits for your Go: one that changes what every session reads, who decides for you or what waits
   for you, or that cannot be undone ([§4.9c](design/4.9c-flows.md)).
2. **The director seat, answering for you.** One agent session for the whole organisation answers permission prompts,
   and questions a team could not settle, from preferences you have written. You set how far it may stretch them:
   *conservative*, *extrapolate* or *liberal*. It tells you what it answered, and some prompts always reach you.
3. **The director seat, working for you.** Off by default. It watches your repos, brings you what needs you with a
   recommendation, and asks whether to file the gaps it finds. You can also let it merge low-risk pull requests, send
   sessions instructions on your behalf, and make the kinds of decision you name ([§4.9b](design/4.9b-techlead.md)).

**A black box is where this can go, and we expect it to be possible soon.** It is not a finished feature today:
far-reaching designs, some permission prompts and acts kept for you still stop and wait.

**Even then, we recommend you review the designs.** A design is short, comes before the cost of building, and is where a
wrong premise is cheapest to fix. Each one has a one-screen summary in plain words ([synopses](synopses/README.md)). To
make every design wait for you, use a flow of your own whose last design review sends it to you instead of to merge.

## Where a person still makes the difference

ShiftLead is built with ShiftLead, and its designs are written and reviewed by leading models. These are cases from
November and December 2026 where the person running it changed a design. The models were Claude Fable 5.2 and Claude
Opus 5.5.

| The person asked | What the models had | What changed |
|---|---|---|
| **Is it really ready?** | After six review rounds, a design was offered for merge, with a note that its last fixes and build plan were unreviewed | "If that's true lets run another review round." It found five serious problems, including work items that waited on each other ([record](claude-memory/review-what-is-written-after-the-last-round.md)) |
| **Can someone else use this?** | A format for writing flows, about to be written up and reviewed | Smaller models were asked to write flows from the description alone. The first trial exposed gaps; after fixes, all six attempts worked ([record](history/TD-1954.md)) |
| **How will I run this?** | Rules for which team's settings the shared support sessions should follow | "I will likely use the same set of logins/models for the built-in seats across all of my teams". They got a page of their own, and the rules went ([record](history/TD-1153.md)) |
| **Can I still see the rest?** | A new card layout, through many mock-ups with the person and four review rounds | On 8 of 10 cards in progress that day, it would have hidden the work still under way. An *Under way* line was added ([record](history/TD-3492.md)) |
| **Does anyone use it?** | A fix to a team setting, through four review rounds, with a recommendation to approve | No team here had set it. The plan is now to remove the setting; that is decided, not built ([record](ledger/TD-2544.md)) |

**The pattern:** the models were good at making a design consistent and complete. The person asked whether it was
needed, what using it would be like, and whether "ready" meant ready. Once asked, the models usually worked out the
answer themselves. That takes experience of running the thing more than it takes reading code.

**What this does not show.** It is one person on one project, picked from their messages for cases that helped, so it is
no measure of how often a person helps. A second agent tried to refute each case, and about half of the first list
proved overstated and was corrected or dropped. The person was also wrong at times: they asked for a pull request for
every step of work, then dropped the idea the same day. And the card layout's reviews found many defects the person had
not. Both were needed.

## Is it what you want?

**It may fit** if you have more agent work than you can watch, want it to go on for days under rules you wrote, and want
to keep the decisions.

**Look elsewhere** if you want:

- specs in and software out today, with nobody deciding or looking;
- a hosted service, since ShiftLead runs on a machine of yours;
- help inside one session, which a coding agent already gives you;
- to keep your repo's process as it is, since every repo ShiftLead serves must run
  [agent-cadence](https://github.com/ShiftLead/agent-cadence), its ledger and its merge gate.

**What it costs you is attention.** A factory that waits for your decisions goes only as fast as you make them.
