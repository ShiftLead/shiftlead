# ADR 2026-12-12: T3 Code and FirstMate — how much of shiftlead they now cover, and what is left

Status: survey, answered (2026-12-12, at Paul's request). It says what each tool is, whether shiftlead is still
different from it, and what is worth borrowing. Paul's answers are under *Decided*.

## The answer

**shiftlead is still different, but by less than its design said.**

- **T3 Code** covers the *desk*: many vendors' agents, on several of the person's machines, in one view, from a
  phone, on their own subscriptions. It does that part more broadly than shiftlead, and with about 98k stars.
  §4.5c said, until this survey, that nobody sells *"one neutral view across tools … on machines you own"*. T3 Code now gives that away.
- **FirstMate** covers the *crew*: one agent that hands out work, watches it, and brings back pull requests, with
  the mechanics in scripts. It is the nearest thing yet to shiftlead's unattended side.
- **FirstMate can already run its crew as T3 Code threads** (experimental). The pair is closer to shiftlead than
  either one is.
- **What neither has** is the middle: a standing organisation whose rules are enforced by a program and not by a
  prompt. That means who may act on whom, stages that different sessions must read before a merge, and a
  subscription reserve that pauses every unattended session before the limit. T3 Code also has no way into the
  agent's own terminal.

## Context

Paul heard of both and asked whether shiftlead is differentiated or only overlapping. A Sonnet agent surveyed each
from its code, docs and issues; a third read Anthropic's pages on subscriptions. The session then re-read in the
code the claims the comparison rests on (*What was checked*). Nothing was installed or run. Both projects move
daily, so read this as of 2026-12-12.

## What they are

| | [T3 Code](https://github.com/pingdotgg/t3code) (`e9eb84cf3f`) | [FirstMate](https://github.com/kunchenguid/firstmate) (`5091e53005`) |
|---|---|---|
| Who | T3 Tools Inc.; MIT source, trademarked name; since 2026-02-08; 97,760 stars; v0.1.16 on 2026-12-12 | Kun Chen; MIT; since 2026-06-12; 9,549 stars; no releases, a clone that updates itself |
| In its words | *"The best way to control Claude Code, Codex and more from any computer or phone"* (its GitHub description) | *"Talk to one agent. Ship with a crew."* |
| Shape | a server on each machine; desktop, web, iOS and Android clients | an *"agent distro"*: an `AGENTS.md`, skills and about 150k lines of shell that the person's own agent runs inside. *"There is no app to install"* |
| Runs the agents by | their programmatic interfaces, drawing its own chat: the Claude Agent SDK, Codex's app-server, ACP | their ordinary terminal programs, in tmux (the default), Herdr, or an experimental backend, T3 Code among them |
| Agents | Claude Code, Codex, Grok Build, OpenCode, Antigravity, Kiro, Pi, Muse Code, fx, any ACP agent | nine can lead, Claude Code, Codex and Grok among them; more can be crew |
| Machines | several in one client, over LAN, Tailscale, ssh or its relay; a thread can move between machines | one, plus whole *secondmate* homes over ssh; *"does not support placing an individual worker remotely"* |
| The person's view | threads: Pinned, Active, Working, Snoozed, Settled | one chat with the first mate, and on request a browser board (`/bearings`) whose cards take the person's decisions; the crew's windows are there to watch |
| Many agents | subagents handed to another model or machine; scheduled tasks; **Workflows** (Labs): durable TypeScript with agent steps, triggers and questions to the person | one first mate over many workers, with a backlog, dependencies and capacity caps; a deliberately flat tree |
| Price | free; its relay takes 3 machines, more with a paid T3 Chat plan; telemetry on by default | free; no telemetry found |

## Where each stands against shiftlead

*Built* and *not built* are shiftlead's as §7 records them.

| | T3 Code | FirstMate | shiftlead |
|---|---|---|---|
| Take over the agent's live terminal | **no**: a chat and approval cards; its terminals are the person's own shells | yes, in tmux | yes, in the browser; **not** on a machine node |
| Runs on the person's subscription | yes | yes | yes |
| Codex | yes | yes | **no adapter** (Claude Code, Gemini CLI and Grok Build are built) |
| Several machines, live | yes | through secondmates | **not yet**: the one node in use is a container on the home's own machine; a second machine has never run live |
| Phone | native apps with push | none: *"there is no phone channel"* | phone layout, home-screen push, Telegram |
| Usage limits | after a limit: **Resume at reset**, opt-in as a default; pooled quota across machines | before a task: picks by quota left; optional wake below 10% | before a limit: **pauses every unattended session at the account's reserve**, resumes after |
| Permission prompts | four modes, default **Full access**; cards on any device | workers skip prompts by default | unattended sessions skip by default; otherwise written rules, a director seat, the browser |
| Who may act on whom | a subagent never exceeds its parent's mode; a linked machine has an access level | a captain, a first mate, workers; mostly by instruction | grants checked by the home on each act (§4.8) |
| Review before merge | a merge button, auto-merge, a PR watch; a Workflow could script more | a separate pipeline (`no-mistakes`); the merge script refuses a red or moved head | a flow's review stages by other sessions, then the home merges (§4.9c) |
| Survives a server restart | starts the turn again, on by default | the session does, in tmux; the lead reconciles from disk | the session does, in tmux |
| See the change | per-turn diffs, inline comments, revert | on the forge, or in other tools | changed files by name; **no diff view** (TD-2906) |

Three things in that table correct what is easy to assume:

1. **Subscriptions no longer set shiftlead apart.** Paul named them a big differentiator on 2026-10-13
   ([lessons ADR](2026-10-13-agent-product-lessons.md)), and against Grok Bot, Muse and Hermes they were. Both of
   these tools run on them. Anthropic announced separate billing for the Agent SDK, to start on 2026-06-15
   ([Zed's account](https://zed.dev/blog/anthropic-subscription-changes)), and paused it that day: *"For now, nothing
   has changed: Claude Agent SDK, `claude -p`, and third-party app usage still draw from your subscription limits"*
   ([help page](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)).
   Its update of 2026-10-07 adds API credits for use with a Console key and says nothing changes for a plan login.
   The plan is paused, not withdrawn, and Anthropic's
   [legal page](https://code.claude.com/docs/en/legal-and-compliance) bars third-party developers from routing
   requests through plan credentials while allowing a person to sign in to the unmodified Claude Code. So
   shiftlead's route, the real program in a terminal, is the **safer** one if that changes. That is an inference,
   and a hedge rather than a feature.
2. **Skipping prompts is not a difference.** All three do it by default for unattended work (§4.2a). The difference
   is what stands behind the prompts when they are on.
3. **Taking control still sets shiftlead apart from T3 Code, and not from FirstMate.**

## Who each is for

- **T3 Code** is for a developer who steers several agents directly and wants the best place to do it from. Its
  closing line, *"Your agents deserve better than a terminal"*, is a direct argument against shiftlead's
  substrate. For someone with that need it is the better choice today.
- **FirstMate** is for one person who would rather talk to one agent than watch many. Its
  [vision](https://github.com/kunchenguid/firstmate/blob/main/VISION.md) says dashboards solve the wrong problem:
  they *"make it easier to see those sessions and jump between them, but the context switch remains the captain's
  burden"*. shiftlead's Queue answers the same complaint with ranked cards that are always there, where
  FirstMate builds its board when asked.
- **shiftlead** is for a person who wants work to go on for days without them, across repos, under rules they wrote
  and can check, and who wants to step into any session when it goes wrong.

## Can they run together?

- **shiftlead over T3 Code:** possible through its MCP endpoint or `t3 thread`, but it gives up the terminal and
  the hook-fed state. Not wanted.
- **FirstMate inside shiftlead:** an ordinary Claude Code session started in its clone would work, but its workers
  would be tmux sessions shiftlead did not start. Two organisations on one repo is the problem the
  [Hermes ADR](2026-10-13-hermes-agent.md) names: pick one per repo.

## What to learn

Lesson 1 is taken and lesson 2 declined (*Decided*); 3 to 5 are notes.

1. **A Codex adapter.** Both tools treat Codex as a first-class agent and shiftlead has none. This is the widest
   gap in the neutrality claim. T3 Code shows a structured source, Codex's app-server; FirstMate shows the
   terminal program working as both lead and worker, which is the shape §4.3 wants.
2. **See the diff where you read the question.** T3 Code's per-turn diff, with comments that go back to the agent,
   is the clearest thing a person gets there and not here. §4.5a lists *diff / log / PRs* on Focus and the page
   draws none. TD-2906 asks whether to mark them unbuilt or drop them. *Declined.*
3. **A supervisor cannot end its turn blind.** FirstMate's Stop hook blocks a turn that ends with work under way and
   nothing watching it. shiftlead's home tick covers its own stages. The case left is a session that starts
   background work and stops.
4. **Pick the login by quota left.** FirstMate ranks harnesses and accounts by remaining quota when it hands out a
   task. shiftlead takes a team's logins in the person's order (§4.9d). Ranking by what would otherwise expire
   fits *unused weekly tokens are lost velocity*. T3 Code declines automatic account switching *"to avoid risking
   provider TOS bans"*, so this is for logins of different vendors first.
5. **The away instruction in the person's own words.** FirstMate's `/afk` records one sentence as the mandate,
   holds anything it is unsure of, and gives a brief on return. shiftlead has the stop time and Wind down but
   nowhere to say *"merge the green ones, leave the migration"* for one evening.

**Not wanted:** driving agents headless and drawing our own chat (T3 Code), which gives up the one thing it cannot
copy cheaply; one agent as the person's only view, and authority held mostly in a prompt (FirstMate). FirstMate's
open issues include repeated lock and watcher faults, which is what supervision in shell scripts costs.

## What this means for the design

- **§4.5c's moat needs another sentence.** *"One neutral view across tools"* is now common and free. What is not is
  the second half of the same sentence, *"with policies and a working cadence that never strands work"*. The
  evidence here says to lead with that: **the desk is a commodity; the organisation is the product.**
- **Competing on the desk looks like a losing race.** T3 Code has native apps, ten or so agents and a release every
  few days. Desk work in shiftlead earns its place when it serves supervising unattended work.
- **The lead can close.** T3 Code's Workflows already has stages, triggers and a *Needs you* list. Nobody has
  shipped grants or an enforced independent review on top of it, as far as was found, but the parts are there.

## Decided (Paul, 2026-12-12)

- **§4.5c leads with the organisation**, and neutrality is what it stands on rather than the moat: **yes**.
- **Lesson 1, a Codex adapter: yes**, filed as TD-3159. *"We definitely need a codex adapter and I have a plan (in
  my head) to do that later"*, so it waits for that plan.
- **Lesson 2, the diff: declined**, after a closer look. *"Right now if I want a diff I open the worktree in vscode and
  then get the git diff with whatever commit I want to see. I do not see enough value in showing a diff directly when
  devs will have their own tools they are used to using."* TD-2906 carries the answer.

## What was checked

Re-read in the code or docs at the commits above, by the session:

- **T3 Code:** the FAQ (subscriptions, accounts, price, telemetry), `permission-modes.md`, `workflows.md`,
  `subagents.md`, `outside-agents.md`, `terminal.md`, `usageLimitRecovery.ts` and the setting behind it (off by
  default), restart continuation, `source-control.md`'s merge lines. That no agent terminal is offered rests on a
  search of the docs and the terminal manager's use of provider logins, which the welcome page opens for setup.
- **FirstMate:** `README.md`, `VISION.md`, the permission defaults in `configuration.md`, `t3code-backend.md`,
  `remote-secondmates.md`, the `afk` skill, the quota watch, and the merge script's header, which refuses red, missing
  or moved checks and any task still held for the captain. The survey had that as enforced by prompt only; in part it
  is code.
- **Anthropic:** its help, legal and Agent SDK pages, read by a Sonnet agent and quoted from its report.

Not checked: either tool running; T3 Code's managed policy and guest links; FirstMate's `no-mistakes` pipeline,
which is a separate repository; whether a T3 Code thread can be resumed in plain Claude Code. An absence here means
a search found nothing, not that it was proved.

## What this ADR does not do

It designs nothing. The §3 table gains two rows and a corrected opening sentence, and §4.5c is reworded as decided.
