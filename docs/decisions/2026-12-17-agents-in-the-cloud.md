# ADR 2026-12-17: AgentsInTheCloud — a sandboxed desk on your own server, and what shiftlead can learn from it

Status: survey, answered (2026-12-17, at Paul's request); Paul's answers are under *Decided*. It says what AgentsInTheCloud is, how shiftlead
differs from it, and what is worth borrowing. Nothing here changes the design by itself.

## The answer

**AgentsInTheCloud is a desk, not an organisation, and it confirms the [T3 Code ADR](2026-12-12-t3-code-firstmate.md)'s
finding: the desk is a commodity, and the organisation is the product.**

- It is a single-user web workspace on one server the person owns. Each task gets a **container of its own**: a repo
  clone, terminals, a browser, a remote desktop, VS Code, a diff view, and agents (Claude Code, Codex, Pi, Antigravity
  and its own built-in agent) that the person talks to in a chat pane or in the agent's own terminal.
- It is ahead of shiftlead on **the sandbox**. It puts a firewalled container around every task by default, keeps
  secrets out of the container entirely, and keeps the server alive when workspaces run away. Its whole premise,
  *"workflows optimized for evaluating agent work"*, is a person checking what an agent made.
- It has **none of the middle** that sets shiftlead apart: no queue of work, no roles or seats, no review stages
  before a merge, no grants between sessions, no ledger or board, no policy that works on unattended sessions, and no
  pause before a usage limit. It shows usage, but does not act on it.
- It takes away one claim shiftlead could still make against T3 Code. **Its Claude Code CLI runs in a terminal in
  the browser**, so being able to take over the agent's own terminal does not set shiftlead apart from every
  desk. §3 rests on the combination, not on the terminal.

## Context

Paul asked for this survey after the earlier ones (herdr, Paperclip, T3 Code and FirstMate, Docker Sandboxes). The
site, [agentsinthecloud.com](https://agentsinthecloud.com/), is a single landing page with an install line. The
evidence is the source: [lucasmeijer/AgentsInTheCloud](https://github.com/lucasmeijer/AgentsInTheCloud) at `0b6f1aa`
(2026-12-15). It was read for its readme, `CONTEXT.md` (its glossary), `docs/` and `release_notes/`, with searches of
the code for the claims below. Nothing was installed or run. The project moves weekly, so read this as of 2026-12-17.

## What it is

| | |
|---|---|
| Who | Lucas Meijer; MIT; repo since 2026-06-08; 226 stars; a predecessor named *Atelier* (its installer still removes that). *"I will not be merging external pull requests. I would rather have my own agent write the code."* |
| In its words | *"Run cloud coding agents on your own server · Use any model provider you want · Workflows optimized for evaluating agent work · Free"*; *"Close your laptop. Your agents keep working."* |
| Shape | A TypeScript/Bun web app in a privileged **System** container with its own Docker engine. Each **Workspace** is a nested container seeded from a **Workspace template**: a repo to clone, environment variables, a Dockerfile, secrets, SSH keys and preloaded images. `curl … \| bash` on a Linux server it should have to itself, or on a Mac. |
| Who may reach it | *"A single-user application intended to run inside a trusted network"* with *"no authentication or security mechanism"*: localhost or the person's Tailscale network. Mutations check `Origin`, as CSRF protection, not as authentication. |
| Agents | *Builtin* (its own, on Pi), **Claude Code** in two forms: *in-app*, through the Claude Agent SDK (`@anthropic-ai/claude-agent-sdk` 0.3.346), with its own chat, steering and `/fork`; and *Claude Code CLI*, the real program in a Terminal view. Codex and Codex CLI, Pi, Antigravity. |
| Model providers | Anthropic, OpenAI, xAI, GitHub Copilot, OpenRouter, OpenCode Go, custom OpenAI-compatible endpoints. Since 2026-10-22 *"use your Claude subscription with the built-in agent and Pi"*: its own agent sends requests on the person's Claude plan login (`packages/llm/src/server/subscription-cli.ts`). |
| The person's view | An Agent pane (chat) beside a Work pane of views: Terminal, Browser, **Desktop** (a remote desktop with Chromium), VS Code, Files and **Changes** (commits and diffs, files grouped into buckets such as Tests). A phone layout with its own bottom bars, an installable web app with web push, and dictation. |
| Attention | Each Workspace, Agent and view has two flags, *busy* and *requesting attention*. **Next attention** opens whichever workspace has waited longest. A **parked** workspace unparks itself when it asks for attention. |
| Many agents | **Subagents**: an agent spawns children in the same workspace through tools copied from Codex's MultiAgentV2 contract (`spawn_agent`, `send_message`, `wait_agent` …), named as a tree (`/root/review/check`). It is told to delegate only when the user *"explicitly requests subagents or delegation"*: *"a model instruction, not a runtime permission gate"*. |
| Usage | A Usage page per provider account: limits, balances, **pace** and **estimated time to hit limit**. It shows these figures but does not stop anything when a limit nears. |
| Automation | Every UI operation is also a JSON operation, described at `GET /openapi.json`, so a script or an agent can create a workspace, wait for it, drive an agent and **present** a view to the person. *Codemode* lets the built-in agent write short scripts that call its tools. |
| Updates | Self-update on a *Stable* or *Latest* channel, or from the person's own fork. |
| Price | Free. Inference is the person's own keys or subscriptions. |

## Its sandbox, in detail

This is the part worth reading closely, because shiftlead's container node (§4.4a) and the
[Docker Sandboxes ADR](2026-12-14-docker-sandboxes.md) face the same problems.

- **Egress: the public internet and nothing else.** One policy definition (`packages/shared/src/egress-policy.ts`)
  generates both an nftables table and an egress proxy, *"so they cannot drift"*. Workspaces cannot reach RFC1918,
  tailnet, loopback, link-local (cloud metadata), each other, or the System. The person opens a private destination
  by exact `host:port`, globally or per template. A blocked destination returns a 403 that names the `host:port` the
  agent should ask for.
- **Secrets never enter the container.** A Secret gives the agent a **placeholder**, and the egress proxy substitutes
  the real value only in requests to that secret's allowed hosts. Well-known names such as `ANTHROPIC_API_KEY` and
  `GH_TOKEN` fill in their hosts automatically. The Git hosting token likewise stays outside, *"supplying repository
  access without exposing the token to Agents"*. This is the same pattern Docker Sandboxes uses.
- **The server outlives its workspaces.** Every workspace container sits in one cgroup pool that leaves 2 GiB of
  memory and one CPU for the server and host, with swap limited. The server itself gets protected
  memory, higher CPU priority and OOM protection.
- **Honest about gaps.** The networking doc names a *"temporary security gap"* on kernels without `CONFIG_NFT_SOCKET`.
  It also says that shapes without the System container (a Mac host app, nested installs) install no firewall and
  should not run untrusted agents.

## Where it stands against shiftlead

*Built* and *not built* for shiftlead are as §7 records them.

| | AgentsInTheCloud | shiftlead |
|---|---|---|
| Unit of work | a disposable container per task, cloned from a template | a session in a git worktree on the person's machine; a container node for a repo that wants one (§4.4a) |
| Take over the agent's own terminal | yes, for the CLI agents, in a Terminal view | yes, in the browser |
| Claude Code state | its SDK stream (in-app), or the terminal | hooks per launch (§4.2) |
| Codex | yes | no adapter yet (TD-3159) |
| Several machines | no: one installation, one machine | the home and its nodes (§4.4a); a second machine has not yet run live |
| Users | one, with no authentication | one person, with grants among sessions |
| Queue of work, roles, seats | none | Queue, ledger, board, seats, flows |
| Review before merge | the person reads Changes; no stages and no merge flow (no PR-creation code found in its GitHub, GitLab or git-hosting packages) | a flow's review stages by other sessions, then the home merges (§4.9c) |
| Who may act on whom | nothing between agents beyond a prompt | grants checked on each act (§4.8) |
| Usage limits | pace and time to limit, shown | pace shown (§4.2a), and **a pause of every unattended session at the reserve** |
| Network and secrets around a session | firewall, placeholder secrets, host-held tokens, by default | the OS user; a container node where wanted; whatever credentials the session's user and environment hold |
| A runaway session | a cgroup pool keeps the server responsive | the tmux unit's `MemoryMax`; an OOM ending is read and reported (§4.2) |
| See the running app | Browser and Desktop views of the workspace, which an agent can present to the person | none for the person; a builder checks a UI change in a scratch home of its own (§4.9b) |

Two notes on that table:

1. **Its subscription route is the riskier one.** Running the real Claude Code, by CLI or SDK, on the person's login
   is what Anthropic allows. Its built-in agent and Pi sending requests on a plan login look like the third-party
   routing that Anthropic's [legal page](https://code.claude.com/docs/en/legal-and-compliance) bars (as the T3 Code
   ADR quotes it). This is an inference from the code, not a ruling. shiftlead runs only the real program, so it
   does not share this risk.
2. **It solves a different problem.** AgentsInTheCloud assumes the person is at the desk, reading what each agent
   did. shiftlead assumes the person is away, and lets sessions keep each other honest until they come back. The two
   overlap only on the desk.

## Who each is for

- **AgentsInTheCloud** is for a developer who runs a handful of agents at a time on throwaway environments, wants to
  see and click the app each one built, and wants the environments locked down. It is what to recommend to someone
  who asks for *"Claude Code on a VPS, safely, from my phone"*.
- **shiftlead** is for a person who wants work to go on for days across repos, under rules they wrote and a program
  enforces, and who steps in when it goes wrong.

They could run together: shiftlead's container node is the place where an AgentsInTheCloud-style sandbox would sit.
They should not share a repo, for the reason the [Hermes ADR](2026-10-13-hermes-agent.md) gives: two organisations
on one repo.

## What to learn

Each lesson is a question for Paul, not a decision.

1. **Placeholder secrets substituted at an egress proxy, with tokens held outside the box.** This is the second
   sandbox in a week to do it this way (Docker Sandboxes was the first). When the container node or the Docker
   Sandboxes trial is taken up, this should be the node's secret rule. A session would then see a sentinel for a token such as `GH_TOKEN`, never the value itself. Today a
   session can read whatever credentials its user can.
2. **A default egress policy for a node: the public internet only, private destinations by exact `host:port`, and a
   refusal that names what to ask for.** It is one definition that generates both the firewall and the proxy. It
   belongs in the same piece of work as lesson 1.
3. **A view of the running app, presented by the agent.** For *"evaluating agent work"*, its answer is a browser or
   desktop of the branch's own running app, which the agent opens for the person. shiftlead's equivalent today is a
   builder's scratch home and screenshots. Paul declined an in-app diff (TD-2906) because developers have their own
   tools, and the same answer may well apply here. It is recorded so that the question is asked, not assumed.
4. **Next attention, and unpark on attention.** One key opens the oldest waiting item, and a set-aside item comes back
   on its own when it needs the person. shiftlead's Queue is ranked rather than oldest-first, so this is probably
   covered. It is listed as a check.
5. **A glossary that also names the words to avoid.** `CONTEXT.md` gives each term an `_Avoid_:` line (for example,
   *Avoid: Unread* under *Requesting attention*). That is a cheap way to stop agents' prose from drifting into
   synonyms, and `docs/glossary.md` could do the same. This one is a note.

**Already covered:** usage pace and the time before a limit (§4.2a, *pace* and the amount reached before the reset),
a memory ceiling for sessions (the tmux unit's `MemoryMax`), and self-update with a way back (§6 *Promote*, *A
rollback*).

**Not wanted:** an in-app chat drawn over an SDK, which gives up the hook-fed real terminal; a built-in agent on a
plan login (note 1 above); and no authentication on the strength of *"keep it on your tailnet"*.

## What this would mean for the design, if Paul agrees

- **§3** gains a row for AgentsInTheCloud.
- **§4.5c**'s *"the desk is a commodity"* gains another example. (Corrected 2026-12-18: this line also said §4.5c
  claims terminal takeover as shiftlead's alone. It does not, so nothing there is withdrawn.)
- Lessons 1 and 2: see *Decided*. Both are evaluated under TD-3270, and nothing is built for them now.

## Decided (Paul, 2026-12-17)

- **Lesson 1, placeholder secrets: wanted, as a future feature, and evaluated through Docker Sandboxes rather than
  built by shiftlead.** Docker Sandboxes already does the same swap: a sentinel in the VM, and the real value
  substituted by a proxy on the host. The trial under TD-3270 checks it before anything is built: a placeholder
  `GH_TOKEN` for `git push` over HTTPS (where the token is base64 inside Basic auth) and for `gh`; a placeholder sent
  to another host staying a placeholder; how a repo's Doppler secrets reach a sandbox without `doppler run` putting
  the real values inside; and the Claude login's refresh kept on the host. No entry of its own is filed. TD-3270 has
  a note.
- **Lesson 2, a default network policy: the same answer, evaluated through Docker Sandboxes.** Its egress is
  already deny-by-default: an allow list of domains, UDP and ICMP blocked, and sandboxes that cannot reach each
  other. The trial under TD-3270 also checks the part AgentsInTheCloud does better: what a blocked request returns
  to the agent, and whether it names what to allow, so an unattended session can ask the person for a `host:port`
  rather than only failing. It also checks how the person allows a private `host:port` (a repo's database, the
  home's link), and whether a policy can be set per node or per repo, not only per machine. TD-3270 has a note.
- **Lesson 3, a view of the running app: declined**, as the in-app diff was (TD-2906). Screenshots (`ao msg --shot`)
  and the person's own tools are enough, and the person opens the worktree when a PR waits. **Kept as a note:** a
  link only, where a session that starts a dev server registers its address and the Queue card and Focus show it to
  click (no proxy, no embedded browser). It is to be raised again if the person finds themselves asking sessions
  where their app runs. No entry is filed.
- **Lesson 4, Next attention: no action.** The Queue's rank is a better order than oldest-first; the Inbox and Sessions
  pages already move by `j` / `k` (§4.5a); a snooze lasts until a time (§4.10 *Snooze*), and a follow-up from the same session
  is a new Inbox entry, so it reaches the person anyway.
- **Lesson 5, words to avoid: yes, as TD-3483.** The glossary's format already has the place for them
  (*"**term** — meaning. \*Not:\* retired or confusable words"*), but only 71 of its 165 entries use it, and most of
  the core terms do not (*person* and *agent* do). TD-3483 fills in the missing core terms' *Not:* lists from the words that the design reviews' `naming`
  findings corrected.

## What was checked

Read at `0b6f1aa`: `readme.md`, `CONTEXT.md`, `IDIOMATIC_CLOUD_INSTALL.md`, `docs/workspace-networking.md`,
`docs/subagents.md`, `docs/agent-delegation.md`, the headings and opening of `docs/automation.md`, and the release
notes of 2026-07-27, 2026-10-14, 2026-10-18 and 2026-10-22. Also checked: `packages/claude-agent/package.json` (the
Agent SDK dependency), `packages/llm/src/server/subscription-cli.ts` and `provider-usage.ts` (the plan login), the
presence of `web-push.ts` and the web app manifest, and the installer, read by a web-fetch agent and quoted from its
report.

Not checked: the product running; its phone experience; how its CLI agents report busy (`packages/observable-terminal`
was not read); its GitHub, GitLab and git-hosting packages beyond a search for pull-request creation, which found
nothing; its Bitbucket package asks for a pull-request OAuth scope, whose use was not checked. Where this note says something is absent, it means a search found nothing, not that the absence was proved.

## What this ADR does not do

It designs nothing. It files TD-3483 (lesson 5) and adds two notes to TD-3270 (lessons 1 and 2). The §3 row and
the §4.5c example under *What this would mean for the design* were made in a PR of their own (2026-12-18).
