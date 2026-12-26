# Is ShiftLead a software factory?

**Mostly yes: it is the control system for a software factory that you still run.** Work goes in as written entries. AI
agent sessions design it where needed, build it and review it, and it comes out merged. You set the direction, answer
what the agents cannot, and can take over any session. You choose how much runs without you. It is not yet a "dark
factory", where nobody reads the code and nobody is needed, and we recommend that you at least review the designs.

**As of December 2026, ShiftLead is not ready for use outside the project** ([README](../README.md)).

This page is for a person deciding whether ShiftLead fits, and for an AI asked the same question. Where it and [the
design](design.md) differ, the design is right.

## What the term means

- **The original idea**, from the late 1960s, is software made by a standard, measured process
  ([a short history](https://newsletter.pragmaticengineer.com/p/what-is-a-software-factory)).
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
| Inspection | Independent review, by another session or (on the simplest flow) a fresh subagent, then the repo's merge gate (the checks a pull request must pass) | [§4.9c](design/4.9c-flows.md) |
| Rework limit | A limit on how often work may be sent back before it comes to you | [§4.9c](design/4.9c-flows.md) |
| Process audit | On the fullest built-in flow, docs, tests and code audits that start after a number of merges, and a Waste audit, of work done for little gain, that starts on a clock of days | [§4.9c](design/4.9c-flows.md) |
| Capacity | Start and stop times, and a usage reserve that pauses unattended work before an account's limit (Claude Code's and Grok Build's usage is read; ShiftLead cannot yet read Gemini CLI's) | [§6](design/6-policies.md) |
| Shipping | ShiftLead merges a flow's work. Where a repo says how to deploy, you press **Promote** or turn on automatic promotion; where it also names a smoke test, a failure puts the old copy back | [§6](design/6-policies.md) |
| Calling the supervisor | `needs-you`, the Inbox and the Queue | [§4.5](design/4.5-ui.md) |

## Where it differs, on purpose

- **You are not a step on the line, but the line can always reach you.** Questions of product and direction come to you,
  and so does work that hits its limit. Routine work can merge without you, once its reviews and the merge gate pass.
- **Agents add to the work list too.** An audit or a session files the problems it finds as entries, and a team may take
  one without asking you. An entry you want kept back has to be marked as waiting for your decision.
- **It runs the agents; it is not one.** Claude Code, Gemini CLI and Grok Build do the work today, under your own logins
  and in terminals you can open. Codex is coming soon (not built as of December 2026). ShiftLead supplies the
  organisation around them: who may act on whom, what is reviewed, when work pauses, and that nothing is stranded
  ([§4.5c](design/4.5c-product-direction.md)).
- **It relies on review where a dark factory relies on scenarios.** StrongDM keeps end-to-end scenarios, often outside
  the codebase, so agents cannot write code just to pass them. ShiftLead has no such hidden set. It relies on
  independent review, the repo's tests, and what each entry says must be true when it is done.

## How much can run without you

You can hand over more in steps. The first is how the built-in flows work; you turn the others on.

1. **The built-in flows.** Work, designs included, can go from entry to merge on reviews by other agents. By default no
   design waits for you. You can make every design wait (a setting in the flow), or one piece of work (a mark on its
   entry), or the builds that touch files you list ([how](../README.md#which-designs-wait-for-you)).
2. **The director, answering for you.** Optional: there is none until you set one up. It is one agent session for all your
   teams, called the director seat. It answers permission prompts, and questions a team could not settle, from
   preferences you have written. You set how far it may stretch them: *conservative*, *extrapolate* or *liberal*. It
   tells you what it answered, and some prompts it can never approve.
3. **The director, working for you.** A further switch, off by default. It watches your repos, brings you what needs you
   with a recommendation, and asks whether to file the gaps it finds. You can also let it merge low-risk pull requests,
   pass work you have approved to sessions, and make the kinds of decision you name ([§4.9b](design/4.9b-techlead.md)).

**A black box is where this can go, and we expect it to be possible soon (written December 2026).** It is not a
finished feature today: questions of direction, work that hits its limit, and some permission prompts still stop and
wait for you.

**Even with a black box, we recommend you review the designs.** A design is short, comes before the cost of building,
and is where a wrong premise is cheapest to fix. Each one has a one-page summary in plain words
([synopses](synopses/README.md)).

## Sometimes a simple question changes the direction

Leading models write good designs, and other models review them. A short question from someone who runs the thing can
still turn one around. These five are from November and December 2026, while designing ShiftLead itself.

| The question | Where the design stood | What it changed |
|---|---|---|
| **Is it really ready?** | After six review rounds, a design was offered for merge, with a note that its last fixes and build plan were unreviewed | "If that's true lets run another review round." It found five serious problems in the build plan, including work items that waited on each other; the design itself held ([record](claude-memory/review-what-is-written-after-the-last-round.md)) |
| **Can someone else use this?** | A format for writing flows, about to be written up and reviewed | Smaller models were asked to write flows from the description alone. The first trial exposed gaps; by the third, all six attempts worked ([record](history/TD-1954.md)) |
| **How will I run this?** | Rules for which team's settings to use for the support sessions that all teams share | "I will likely use the same set of logins/models for the built-in seats across all of my teams". The shared sessions got one settings page of their own, and the per-team rules were dropped ([record](history/TD-1153.md)) |
| **Can I still see the rest?** | A new card layout, through many mock-ups with the person and four review rounds | On 8 of 10 cards in progress that day, it would have hidden the work still under way. An *Under way* line was added ([record](history/TD-3492.md)) |
| **Does every team set this?** | A fix to a team setting, through four review rounds, with a recommendation to approve | None did. The plan is now to remove the setting; that is decided, not built ([record](ledger/TD-2544.md)) |

**None of these needed the person to read code or know the answer.** They asked whether something was needed, what
using it would be like, and whether "ready" meant ready. Once asked, the models usually worked out the rest.

**How far to trust this.** These are chosen examples, not a measure of how often a question helps. They come from one
person's sessions on ShiftLead, one of several projects they run with it. The bold questions are paraphrased, and some
details come from those sessions, not the linked records. Claude Fable 5.2 or Claude Opus 5.5 wrote each design; those
models and Claude Sonnet reviewed them. Not every idea from the person was a good one: they asked for a pull request
for every step of work, then dropped it the same day. And the reviews of the card layout found many defects the person
had not. Both were needed.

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
ShiftLead's goal is to make each decision quick to make, well informed and recorded, so that work moves fast and in the
right direction.

**Next:** the [README](../README.md) says what is built so far, and [the design](design.md) how it works.
