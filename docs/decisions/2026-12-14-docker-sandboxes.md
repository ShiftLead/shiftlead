# ADR 2026-12-14: Docker Sandboxes — a microVM for an unattended agent, and what it would take to run shiftlead's sessions in one

Status: decided 2026-12-14 as a future feature; **tried 2026-12-22, and it goes to a design round** (Paul; *Decision*, *Addition, 2026-12-22* and *Outcome* below). **Nothing here changes the design by itself.** It says what
Docker Sandboxes is, which of shiftlead's problems it touches, where it does not fit, and what a first
trial would be. The research of 2026-12-14 was read-only: nothing was installed or run then, and no docker, tmux or `ao`
command was issued. Every fact about Docker is from the vendor's own pages (read 2026-12-14) and is
a vendor claim until a trial shows it. What could not be confirmed is marked **unconfirmed**.

## Context

shiftlead runs many Claude Code sessions unattended (workers, reviewers, stage sessions), most with
`--dangerously-skip-permissions` (§4.3, the adapter's skip flag), each in a git worktree on the
person's machine. Today the only walls around such a session are the OS user, the identity check
(§4.8a: *tamper-evidence, not a wall*) and, for a repo that wants one, a **container node**
(§4.4a): the home brings up a devcontainer, installs its own agent in it, and the node dials the
home over a per-node link socket. Docker Sandboxes ([product page](https://www.docker.com/products/docker-sandboxes/))
is Docker's answer to the same worry: run an agent unattended with the permission prompts off,
because the box, not the prompt, is the safety.

## What it is

| | |
|---|---|
| Shape | The `sbx` CLI. **A microVM per sandbox**, with its own kernel and its own private Docker Engine; *"No, these aren't containers"* ([product page](https://www.docker.com/products/docker-sandboxes/)). Docker's own VMM over each OS's hypervisor: Hypervisor.framework (macOS), Windows Hypervisor Platform, **KVM on Linux** ([why microVMs](https://www.docker.com/blog/why-microvms-the-architecture-behind-docker-sandboxes/)). Firecracker was rejected there as having no macOS or Windows support; gVisor is not discussed. |
| Where it runs | Locally on macOS, Windows and Linux, and as Cloud Sandboxes on Docker's infrastructure (`sbx move <name> --to cloud`). Docker Desktop is not required; `sbx` installs as its own CLI ([product page](https://www.docker.com/products/docker-sandboxes/)). The older Desktop-integrated `docker sandbox` commands are **deprecated** for `sbx` (its docs page, read 2026-12-14, is gone). Linux install is an apt package (`docker-sbx`) from Docker's repo ([one-pager](https://www.docker.com/guide/Docker-Sandboxes-OnePager/), via search result; not opened). |
| Headless Linux | The [FAQ](https://docs.docker.com/ai/sandboxes/faq/) says secrets are kept in a permission-protected file where no Secret Service runs. Whether a headless server needs `/dev/kvm` and nested virtualization where the host is itself a VM: the 0.56.0 release notes add a `/dev/kvm` error message, the requirements page was not found. **Unconfirmed.** |
| Agents | Claude Code, Codex, Copilot, Cursor, Devin, Docker Agent, Droid, Kiro, OpenCode, and a bare `shell` sandbox ([agents](https://docs.docker.com/ai/sandboxes/agents/)). Gemini and Grok are not on that list; the product page names Gemini, Warp and NanoClaw. The two pages disagree. |
| Launch | `sbx run claude [path] [-- args]` starts the VM and attaches the agent to the terminal. With no args it runs `claude --dangerously-skip-permissions`; args after `--` are passed to Claude, and one starting with `-` goes after the default flag ([Claude Code page](https://docs.docker.com/ai/sandboxes/agents/claude-code/)). `sbx create` makes one without running it; `sbx ls`, `stop`, `rm`. |
| Attach and exec | `sbx exec [-it] <sandbox> <cmd>` runs a command inside; with no `-i`/`-t` it is non-interactive. **Exec sessions cannot detach** and `--detach-keys` is unsupported ([exec](https://docs.docker.com/reference/cli/sbx/exec/)). A running agent can be detached with Ctrl+\ ([product page](https://www.docker.com/products/docker-sandboxes/)). Whether `sbx run` works from a pane with no controlling terminal, or from a script: **unconfirmed**. |
| Workspace | Default is a **direct mount**: a filesystem passthrough, not a sync, read-write, appearing **at the same absolute path as on the host**. Other modes: *mountless* (no host files) and **clone mode** (the repo read-only at `/run/sandbox/source`, the agent in a private clone, a `sandbox-<name>` git remote added to the host repo) ([architecture](https://docs.docker.com/ai/sandboxes/architecture/)). Git worktrees as a mounted directory are not described; the Claude page says parallel tasks each need their own worktree or clone. |
| Credentials | The agent sees a sentinel; a host-side proxy swaps in the real key in HTTP headers, so the secret never enters the VM. `sbx secret set anthropic` for an API key; a subscription logs in with `/login` inside and the token stays on the host ([architecture](https://docs.docker.com/ai/sandboxes/architecture/), [get started](https://docs.docker.com/ai/sandboxes/get-started/)). The sandbox **reads no `~/.claude`** from the host: only project-level config in the working directory ([Claude Code page](https://docs.docker.com/ai/sandboxes/agents/claude-code/)). |
| Network | All outbound TCP goes through a proxy on the host with a **deny-by-default policy**, presets chosen on first run (*Balanced*); UDP and ICMP blocked; the default allow list holds broad wildcards such as `*.googleapis.com`. Sandboxes cannot reach each other ([security](https://docs.docker.com/ai/sandboxes/security/)). Central policy for an organisation is a separate paid tier. |
| What is not isolated | A direct mount is read-write, so git hooks and `package.json` scripts run by the agent land on the host tree; local stdio MCP servers run on the host, outside the VM ([security](https://docs.docker.com/ai/sandboxes/security/)). |
| Persistence | A sandbox keeps its images, packages and agent state until `sbx rm`; stopping the agent keeps the VM. Files in a direct mount stay on the host ([architecture](https://docs.docker.com/ai/sandboxes/architecture/)). Behaviour across a host reboot: **unconfirmed**. |
| Price | The CLI and local compute are **free, including for commercial work**; cloud is metered by the second ($0.07/h micro to $1.12/h XL); model inference is the person's own key; organisation policy management is paid ([docs](https://docs.docker.com/ai/sandboxes/), [product page](https://www.docker.com/products/docker-sandboxes/)). Sign-in to Docker is expected: it gives each sandbox a verified identity, and the account id goes into telemetry unless turned off with `sbx settings set telemetry.disabled true` and then `sbx daemon restart` ([FAQ](https://docs.docker.com/ai/sandboxes/faq/)). Whether a local sandbox runs with no sign-in at all: **unconfirmed**. |
| Maturity | Young and moving fast: release notes begin at 0.54.0 (2026-11-16) and reach 0.56.0 (2026-12-09), with **breaking changes in 0.54 and 0.55** (credential substitution, rm refusing a running sandbox, clone-mode remote transport) ([release notes](https://docs.docker.com/sandboxes-cli/release-notes/)). The product page shows `sbx v0.53.0` and a *New* badge. No stability promise was found. Independent write-ups and security reviews: none credible found; this is vendor material only. |

**Alternatives, in one paragraph.** A devcontainer or plain `docker run` is a shared-kernel container: cheap and what shiftlead's
container node already is, but the agent has no engine of its own without mounting the socket or running
privileged. Claude Code's own sandbox mode confines Bash with the OS (bubblewrap on Linux, Seatbelt on macOS)
inside one session and leaves the rest of the machine to the permission rules; it is the adapter's to wire,
not a node. gVisor and Firecracker are what a self-built microVM or user-space-kernel path would use; both
mean building the launch, credential and network layers Docker ships. A VM per host (the ssh node kind) is the heaviest and
already works.

## What problem it solves for shiftlead

- **A safer `--dangerously-skip-permissions`.** Real, and the one reason to look. Today an unattended
  worker with the skip flag has the person's uid on the home. A container node cuts that to a mount set the
  home chose, but shares the host kernel and has the home's link directory in it. A microVM with a
  deny-by-default network and no real secret inside is a materially smaller blast radius. It also helps the
  existing worry in §4.4a that a repo's mount can carry the person's credentials.
- **Network egress control.** shiftlead has none today; a worker can reach any host. The proxy and policy
  are the one feature a container node cannot give without building it.
- **Secrets kept out of the agent.** The header-substitution proxy is better than the node's
  `nodes/<name>/env` file (a token inside the container). It covers HTTP headers only; a `gh` token used by `git push`
  over HTTPS fits, SSH and non-header secrets do not.
- **Per-session environments with a private Docker engine.** A worker that runs `docker compose` in tests
  needs no host socket. shiftlead has no such need stated today.
- **Remote hosts.** Cloud Sandboxes would put a session where no machine of the person's is, but then the
  home cannot reach it: the link dials from inside, and Cloud's network is Docker's. Not a problem shiftlead has now (§7 phase 2 is the person's own hosts).

It does **not** solve: a person's interactive session (they want their own `~/.claude`, MCP servers and no
wall); or the identity problem (§4.8a still proves nothing against code the agent writes).

## Where it does not fit

Each is a fit problem with the way out, or the plain fact that there is none.

1. **The session is a tmux session; `sbx run` is the agent's terminal.** shiftlead owns tmux (§4.1): the
   host agent makes the session, sends keys, captures the pane, and the Focus terminal attaches to it.
   Under `sbx` the agent is the VM's foreground process. Way out, using what exists: **the container node's
   shape, with `sbx` in the place of `docker`.** tmux and `shiftlead-agent` run *inside* the sandbox
   (`sbx exec`, non-interactive, starts the agent as `docker exec -d` does today), the sandbox is a host, and
   the session is a tmux session in it. The `shell` sandbox (no agent) is the right base. Reaching it for
   Focus is `sbx exec -it <name> tmux attach`, which cannot detach, as `docker exec -it … tmux attach` can't
   either; tmux's own detach key still leaves the pane. **Unconfirmed:** that `sbx exec` can start a
   long-lived background process that outlives the exec, as `docker exec -d` does (`exec` has no `-d`;
   `nohup`/`setsid` inside would be the test).
2. **Hooks reach the host agent over a unix socket.** The per-launch `--settings` layer (§4.2) runs a hook command
   that talks to `SHIFTLEAD_HOME`'s socket. A microVM has no unix-socket path to the host; its only door is the
   proxied outbound TCP. The container node avoids this by running its **own** host agent inside and dialing
   *out* over a bind-mounted link directory. A microVM has no bind of a host directory but the workspace.
   Way out: the same as item 1 — the agent in the sandbox is a full node, hooks talk to it locally, and the
   link to the home is one more outbound TCP connection through the proxy. That needs a **TCP link transport**
   (the design's `link:` takes `{socket: …}` or ssh today, §4.4a line 568) and a policy rule allowing the home's
   host and port. A TCP listener on the home is a new thing to authenticate (the link socket's rule — *the
   connection is the node* — has no counterpart over TCP), so it needs a per-node token or key. This is the
   largest piece of design work. Alternative with no new transport: mount the home's link directory as the
   *workspace* of a second mount. **Unconfirmed** whether `sbx` takes more than one mount or passes a unix
   socket through virtiofs; a socket file on a passthrough mount would not carry connections anyway (virtiofs does not forward them).
3. **Same absolute path, one checkout (invariant 2, §4.4a).** Good news: direct mounts appear at the same
   absolute path, which is the rule the container node was built around, so `occupants()` and `git worktree`
   behave. But the agent writes the person's real tree read-write, including `.git/hooks`. Clone mode
   avoids that and breaks the rule instead: a private clone has its own path and shiftlead's worktrees are
   then not the person's. Way out for an unattended worker: **a worktree the home made under the checkout**,
   mounted, with the `.git` pointer resolving because the main repo's path is also mounted read-write for the
   objects. That puts the main repo's `.git` writable in the VM anyway. Honest answer: a sandbox does not
   protect the repo from the agent's commits, only the host from the agent's processes; protection of the repo is the
   existing branch → PR flow and the pre-push hook.
4. **The tool's config.** The sandbox reads no host `~/.claude`; shiftlead's adapter launches Claude with a
   `CLAUDE_CONFIG_DIR` per profile (§4.2a) and `--settings <layer>`. In a node that is a path under
   `/shiftlead/profiles/…` on the node's volume, so the same arrangement works if the node's volume is
   reachable — it is, as the workspace is the only mount `sbx` takes by default, so the volume has to be a
   second mount or live inside the workspace (outside git; a hole in the idea of a clean workspace).
   **Unconfirmed:** whether `sbx run claude` can be made to take `CLAUDE_CONFIG_DIR` (`-e` exists on `exec`/`run`) and the
   `--settings` flag (args after `--` are passed through), the two things the adapter needs.
5. **Login.** shiftlead's logins are the person's own folders (§4.2b), signed in by hand once. `sbx`'s own
   login keeps the OAuth token on the host and injects it, which is better than a copy in the node, but it is a
   second credential store beside `logins.yml`, and it covers Claude, not a shiftlead profile's account choice.
   Way out: one `sbx secret set anthropic` per account and a profile option naming it; usage polling
   (the adapter reads the account's usage) would need the key in the home, not the VM. Not solved here.
6. **Gemini and Grok adapters.** Not on Docker's agents page. A `shell` sandbox runs any CLI by hand, so
   the node shape works for them; the secret proxy would not know their hosts or headers.
7. **Cost of a VM per session.** Each sandbox is a VM plus its own daemon; Docker states the overhead itself.
   shiftlead runs tens of sessions. One sandbox **per node** (many sessions in it, each a tmux session) is the
   cheap shape and gives up per-session isolation: the sessions in it share the VM, as they share a container node
   today. One per session is possible only for the few worth the cost (an audit of a stranger's code).
8. **A moving target.** Three minor releases in about four weeks, two with breaking changes, a deprecated predecessor command
   and a CLI that the product page shows at 0.53. shiftlead pins agent-cadence for the same reason
   (TD-129); the equivalent here is to pin an `sbx` version in the node's entry and to not build a surface on `sbx`'s
   exact flags until it settles.
9. **Sign-in and telemetry.** A Docker account tied to a self-hosted tool whose design goal is *non-intrusive*
   (§2). Telemetry can be turned off; whether the sandbox then runs signed out is **unconfirmed**.

## Options

| | What | Cost | Verdict |
|---|---|---|---|
| A. Don't take | Keep the container node as the only box | none | Leaves the egress and secret problems |
| B. Watch | Re-read at 1.0 or at the next breaking-change-free month | none | Cheap, safe |
| C. **Trial**, one node, by hand | A `shell` sandbox as a host by hand, nothing wired into shiftlead | an afternoon | Answers the unconfirmed items |
| D. A new node kind | `nodes: x: {sandbox: {…}}` beside `container:`, with `ao host up` using `sbx` | a design round plus a TCP link transport | Only after C passes |
| E. A launch wrapper in the adapter | `claude` becomes `sbx run claude -- …` under the host agent's tmux | small | Rejected below |

**E is rejected.** It puts the VM *between* tmux and the tool's pane, but the hooks (item 2) then have no
socket, the adapter's `--settings` layer and `CLAUDE_CONFIG_DIR` may not pass, and core would name a tool's
runtime outside the adapter (§4.3: core never imports tool-specific names). A sandbox is a **place** a host
runs, which is what a node already is; it is not a way to start one tool.

## Recommendation: trial (C), then consider D only if it passes. Do not integrate yet.

Docker Sandboxes touches a real gap — egress control and a secret kept out of an agent that runs with
every prompt off — and it fits the architecture in the one shape the design already has: **a node**, not a
wrapper and not a profile option. It does not fit as it stands, because the hooks' unix socket has no path
out of a microVM and `sbx exec` cannot detach, and the tool is three releases old with breaking changes
in two of them. The right move is a measured trial that answers the unconfirmed items, then a design
round if, and only if, they come out well. Nothing in the design or the code changes now.

### The minimal trial

On a scratch machine or a scratch home (`scripts/look_home.py`, a throwaway profile config dir; never the
live ones), by hand, with a repo copy:

1. Install `sbx` (pinned version), set `telemetry.disabled`, run signed out if it allows. Record: needs
   `/dev/kvm`? works on kmaster as it is (kmaster is a bare machine or a VM)?
2. `sbx create` a `shell` sandbox on a scratch worktree; `sbx exec` a script that installs tmux and runs
   `setsid tmux new -d` — does the tmux server outlive the exec, and survive `sbx stop` / `sbx run`
   (the persistence question)?
3. `sbx exec -it … tmux attach` from a pty — does the Focus bridge's key pump (`app.py`'s `docker exec`
   path) work with it in place of `docker exec`, scroll commands included?
4. Run `claude --settings <a hook layer> ` with `CLAUDE_CONFIG_DIR` set, via `sbx exec -e`, and a hook
   command that writes a line to a TCP listener on the host. Does the policy allow a named host and port?
   Does the line arrive?
5. Run the existing smoke of a scratch home against that node by hand-writing a `link: {tcp: …}` stub.
   (Only if 4 passes.)
6. Measure: the VM's start time, memory per idle sandbox, and what the agent can still reach (`curl` to an
   unlisted host, a write to `.git/hooks` of the mounted tree).
7. (Added 2026-12-18.) The secret guard, with a throwaway token: `git push` over HTTPS and `gh` work while the
   sandbox holds only a placeholder; the placeholder sent to another host stays one; a secret read from Doppler by
   `--command` works; a search of the sandbox's environment and files finds no real value, the Claude login's
   included, before and after a refresh.
8. (Added 2026-12-18.) The image: load an existing container node's built image with `sbx template load` and start from
   it. Record what had to change.
9. (Added 2026-12-18.) The policy: what the agent sees when a host is refused, whether a private `host:port` can be
   allowed, and whether a rule holds for one sandbox only.

The trial is ended by a short note appended to this document, as the gortex trial's was, with the numbers.
A pass is items 2, 3 and 4 working; any one failing closes D. Item 7 decides whether a sandbox is also the secret guard.

### If it passes: where it plugs in

- **§4.4a.** A node's entry gains a runtime beside `container:`; the generated definition, provisioning, supervision
  (the tick's check/start/version loop), `reach` and `forget` are the container node's with `docker` replaced by
  `sbx`. Written as a table of the runtime's calls (create, exec-detached, exec-it, inspect, remove) so a third
  runtime is a column, not a copy.
- **§4.4a link.** A TCP transport for the link, with a per-node secret, and a rule in the node's network
  policy generated by the home from the home's own address.
- **§4.5b.** One more row in the reachability table.
- **§4.3, §4.2a.** No change: the adapter stays ignorant; a profile says which node it runs on, as now.
- **§9.** Invariant 2 (one agent per directory) holds if the mount path is the same; say in the design that a
  sandbox protects the host from the agent's processes and not the repo from its commits.
- **§10.** The questions below, dated.

## Decision (Paul, 2026-12-14)

Docker Sandboxes is a good way to give **additional isolation to a person who wants it**. To shiftlead a
VM or microVM is **just another node, controlled by the person**: a person who wants the security posture
chooses to run sessions in a sandbox, and one who does not is unaffected. That choice is a win if the work
to integrate it is not prohibitive. It is a **future feature**: `sbx` gets time to mature first, and it does
not slow the release. The trial (C) and the node runtime (D) wait under the ledger entry this PR files.
The decision answers two questions below in part: question 1, in that the isolation is wanted as a choice for
the person who wants it (which of its protections matter most stays open); question 3, in that a sandbox is a
node, so the sessions in it share it (whether such a node holds one session or many stays open). The rest stay
open for that entry's design round.

## Addition, 2026-12-18: the secret guard, and bringing our own image

Paul, after the [AgentsInTheCloud survey](2026-12-17-agents-in-the-cloud.md): hiding secrets from the agents is wanted, and
*"I definitely don't want to reinvent when we can use sandbox tools that make sense"*. So shiftlead builds no
secret proxy of its own; this section says what `sbx` offers and what the trial has to show. From Docker's docs,
read 2026-12-18 through a summarising fetch; nothing was run.

**The secret guard.**

- **Any secret, bound to chosen hosts.** A [custom secret](https://docs.docker.com/sandboxes-cli/configuration/credentials/custom-secrets/)
  names its hosts (`--host`, repeatable) and may belong to one sandbox (`--sandbox`). The process inside sees a placeholder;
  the proxy on the host puts the real value in, in **request headers only**, and a local sandbox's
  proxy masks the secret in responses. The command is marked experimental.
- **The value can come from a command on the host**, run when it is needed (`--command 'gh auth token'` is the docs'
  example; local sandboxes only). `doppler secrets get <NAME> --plain` should fit the same slot, which would keep Doppler the one store and
  `doppler run` out of the box. The docs do not name Doppler: **unconfirmed**.
- **GitHub** is a [built-in service](https://docs.docker.com/ai/sandboxes/security/credentials/). How `git push` over HTTPS
  gets its token is not described; an example in the [older kit format](https://docs.docker.com/ai/sandboxes/customize/kits/) injects it with the username `x-access-token`
  for *"Git over HTTPS"*, so the base64 case looks handled. **Unconfirmed.** SSH keys stay on the host, through a
  forwarded agent that is [on by default](https://docs.docker.com/sandboxes-cli/workflows/git/).
- **A blocked host** is refused at once and recorded as an [approval request](https://docs.docker.com/ai-governance/local/approvals/).
  The sandbox gets a message naming the destination (*"Approval required for api.example.com"*), and the person answers with
  `sbx policy approval respond`, for that sandbox and that destination, port included. A host a deny rule names is refused with no
  request to approve. Rules can be scoped to one sandbox, so to one node.
- **Not covered:** a secret that does not travel in an HTTP header (a database password), and how a Claude
  subscription login's refresh is kept on the host, which the pages read do not say.

**Our own image.** Yes, from a Dockerfile, and most of what a container node has now carries over.

- `sbx` takes [an image of ours](https://docs.docker.com/ai/sandboxes/customize/templates/): Docker's base or any Linux image with
  curl, git, CA certificates, bash, a non-root user `agent` at uid 1000 that the image runs as, and an `ENTRYPOINT` or `CMD`. No registry is needed:
  `docker image save`, [`sbx template load`](https://docs.docker.com/sandboxes-cli/usage/), then `--template`.
- The container node already ends in a built image: the repo's own (`devcontainer build`), then a generated
  Dockerfile that adds tmux and the `ao` links (§4.4a). That image is what would be loaded, with the `agent` user added.
- **What does not carry over is the rest of `devcontainer.json`.** The docs do not mention the file. Its features are in the image
  once built; its lifecycle commands and `remoteUser`, which the node's
  generated definition keeps today, are not, so the home would run or translate them. The repo's own mounts are dropped
  already, on purpose (§4.4a); shiftlead's two would need a sandbox's equivalent.

## Addition, 2026-12-22: the trial is on, and the guard has to work for every CLI

Paul: the trial runs now, for the secrets protection above all. The wait for the release and the wait for `sbx` to
settle are both dropped; the trial pins a version (0.57.0). Better secret guards are considered too, and the one taken
has to cover every CLI shiftlead runs or is to run (Codex, Grok Build, Gemini CLI), so it sits outside the CLI. From the vendors'
docs, read 2026-12-22; nothing had been run:

| Tool | Verdict |
|---|---|
| **Docker Sandboxes** | The main candidate. Any CLI runs in its `shell` sandbox. |
| **[`srt`](https://github.com/anthropics/sandbox-runtime)** (Anthropic's sandbox runtime, Apache-2.0) | Tried beside it. It wraps any command with bubblewrap on Linux and swaps placeholders in environment variables and files for hosts it is given. Same kernel, so a weaker wall; a *beta research preview*, and the TLS termination the swap needs is experimental. It would wrap a launch, with no new node type. |
| **[Infisical Agent Vault](https://infisical.com/docs/documentation/platform/agent-vault/overview)** | The fallback. Not tied to one agent, but a proxy to run and a second secret store beside Doppler. Its standalone open-source version is no longer recommended by its makers. |
| **Claude Code's own [`sandbox.credentials`](https://code.claude.com/docs/en/settings-reference.md)** | Out. It covers Claude Code's shell commands alone: no other CLI, and not its hooks or MCP servers ([what runs outside](https://code.claude.com/docs/en/sandbox-reference.md)). |

### Trial, first results (2026-12-22, kmaster, made-up secrets only)

**`sbx` 0.57.0, unpacked from its release archive under a scratch home: not started yet.** `sbx ls` refuses without a
Docker sign-in, so it does not run signed out. Local sandboxes need `/dev/kvm`, which exists on kmaster (a KVM guest),
but the session's user is not in the `kvm` group, and Docker's package brings an AppArmor profile. Both need root.

**`srt` 0.0.84**, with `socat` and `ripgrep` unpacked beside it. Its unix-socket filter does not start on Ubuntu 25.04 while
`kernel.apparmor_restrict_unprivileged_userns` is 1; changing that, or adding a profile, needs root. So everything
below ran with the filter off (`allowAllUnixSockets`):

| Check | Result |
|---|---|
| Placeholder in the environment and in a masked file | Yes, both |
| `Authorization: Bearer <placeholder>` to a chosen host | Swapped for the real value |
| The same to another allowed host | Stays a placeholder |
| `Authorization: Basic`, the form a token in a git URL takes | **Not swapped**: the placeholder is base64 inside it. `git push` with a real token was not tried |
| The real value found inside | **Yes: `/proc/1/environ` holds every masked variable's real value**, readable by any command in the sandbox. The filter's own process namespace may close this; not tested |
| A host that echoes a request | The real value comes back in the response, unmasked |
| A refused host | `403 host is not on the allow list`, with `X-Proxy-Error: blocked-by-allowlist` |
| tmux | A server starts on a socket under a writable path; `/tmp` is read-only |
| Claude Code, Codex 0.180.0, Gemini CLI 0.74.1 with a made-up API key | Each starts and gets an invalid-key answer; Codex's shows the swapped value reached OpenAI |
| Grok Build with a made-up `XAI_API_KEY` | *Not signed in*, the same outside `srt`, so nothing learned |

Not tried on either: a real login and its refresh, hooks, `ao`, the Focus terminal, Doppler.

### Trial, `sbx` signed in (2026-12-22, a plain `shell` sandbox, made-up secrets only)

A Docker account is needed; telemetry was off throughout. `/dev/kvm` has to be opened by the `kvm` group: a one-off
`setfacl` was reset within minutes, since Ubuntu's `uaccess` rule rewrites the device's permissions, and the
sandbox then could not start again.

| Check | Result |
|---|---|
| Placeholder in the environment, and as `sudo` root a search of every process's environment, `/home`, `/etc`, `/run`, `/var`, `/tmp` and the workspace | No real value found |
| `Basic`, the form git uses, against a server that checks the password | **Swapped**: 200 with the right value, 401 for the control |
| A secret from a host command (`--command`), the slot Doppler would take | Swapped, the same check |
| The placeholder to another allowed host | Not swapped |
| A host that echoes the request | The real value is put back to the placeholder in the response |
| A stored GitHub secret | `gh` sends the made-up token (*Bad credentials*). A bare `git` in the shell sandbox asked for a username, so it needs a credential helper or a token in the URL |
| A refused host | `403`, *Approval required for example.com:443*, naming the command that answers it |
| A port on the host's loopback | Refused until allowed for that one sandbox, then reached by plain HTTP at `host.docker.internal` |
| tmux | The server outlives the `sbx exec` that started it, and `sbx exec -it … tmux attach` draws |
| Lifetime | The daemon defers an automatic stop by 30 s once the last session disconnects, and the sandbox was found stopped |
| Cost | 45 s for the first create, a 233 MB image download included; about 1.3 GB resident for one sandbox soon after |

The four CLIs, with the user in the `kvm` group and the sandbox started by `sbx run -d` (10 s to restart it stopped):

| Check | Result |
|---|---|
| Claude Code 2.1.356, Gemini CLI 0.74.1, made-up API key | Each starts and gets its service's invalid-key answer |
| Codex 0.180.0, the same | OpenAI's refusal quotes the real (made-up) value, so the swap reached it |
| Grok Build 1.0.116, made-up `XAI_API_KEY` | Starts, says *Not signed in*, as it does outside any sandbox: its network path is untested |
| A Claude Code `SessionStart` hook, from `--settings`, with `CLAUDE_CONFIG_DIR` set in the sandbox's shell | Its JSON reached a listener on the host's loopback, by `curl` through the policy |
| The Focus terminal's path (`sbx exec -it … tmux`, from a pty) | Typing echoed within 0.1 s, a resize was seen, tmux's detach key ended the exec. The Focus page itself was not used |
| tmux across a stop | Gone: after the sandbox stopped and `sbx run -d` started it, the old session was not there |
| Background mode with nothing connected for 40 s | Still running, the tmux sessions alive |

**Real logins, from the docs and `sbx`'s help alone.** Claude Code: `/login` inside, the token kept outside the sandbox.
Codex: `sbx secret set openai --oauth` on the host, stored globally only. Gemini and Grok: `google` and `xai` are API-key
services, and no login flow for either was found, so a subscription login there would probably leave its token inside the
sandbox. How several logins of one service (shiftlead's profiles) live beside each other is open (tried 2026-12-23, *Second pass*).

**A real push works with only a placeholder inside.** With a throwaway fine-grained token stored as the `github` secret, in the
`codex` sandbox: `gh api`, `gh repo clone` and `git push` over HTTPS (`gh auth git-credential` as the credential helper) to a
private scratch repo all worked. A root search of the sandbox's files and process environments found no token.
The balanced policy refuses Grok's hosts (`*.x.ai`, `*.grok.com`) and `accounts.google.com`; each was allowed for the one
sandbox that needs it.

**Real logins** (Paul signed in; a refresh was forced by back-dating the stored expiry; no token was printed):

| CLI | Answers a prompt | Where the credential is | After a forced refresh |
|---|---|---|---|
| Claude Code, subscription | Yes | On the host. The sandbox's `.credentials.json` holds placeholders, and a root search for a real token found none | Answers; new expiry, the same placeholders |
| Grok Build, subscription | Yes | **Inside the sandbox**: the real access and refresh tokens, in `~/.grok/auth.json` | Answers; both tokens changed, inside |
| Gemini CLI | Yes, on `gemini-3.5-flash-lite`; `gemini-3.8-flash` got Google's 503 *high demand* | It ended on an **API key**, not the Google login, kept in a file **inside the sandbox**. `sbx`'s `google` secret is made for an API key and would keep it out (tried 2026-12-23, *Second pass*: it does) | An API key has none |
| Codex, subscription | Yes, in a sandbox created after the sign-in; one created before it said *Not logged in* | On the host. The sandbox has a placeholder in `OPENAI_API_KEY`, and a root search for a real token found none | Not tested: the host holds the expiry |

So the guard covers Claude's and Codex's subscriptions, GitHub, and an API key sent in a header; a Grok subscription login is not covered.
Codex's sign-in answers on the host's `localhost:1455`, which a browser on another machine cannot reach; the address was carried over by hand.

**The rest.**

- **The link.** A raw two-way connection from the sandbox to a port on the host's loopback, by `CONNECT` through the sandbox's
  proxy, stayed open across 40 s of silence and carried data both ways after it. That is the shape a TCP link needs. `ao` itself
  was not run: it needs that transport, which is not built.
- **Our own image.** A small image built here (Debian, tmux, a user `agent` at uid 1000) loaded with `sbx template load`, started,
  ran tmux and had the network and the GitHub placeholder. A container node's real image, 3.6 GB, was not tried.
- **One login per service.** A second Claude sandbox answered at once on the first one's login, with no sign-in. `sbx`'s help
  offers a login (OAuth) for the whole install only, never for one sandbox. shiftlead keeps several logins of one service,
  each its own folder (§4.2b), so **this does not fit as it stands**; a separate `sbx` home for each login is the way out, tried in *Second pass* below.

**Second pass, 2026-12-23: several logins, and Gemini's key** (`sbx` 0.57.0, on kmaster, itself a KVM guest).

- **Two homes side by side: yes.** Two `HOME`s, each with its own daemon, Docker sign-in and Claude login (one a Max
  subscription, one a Console organisation on prepaid credit; the same Anthropic account, two organisations), answered at the same moment. Each sandbox named its own organisation,
  a search of each found no real token or key (a 26-character placeholder in the subscription's credentials file, and in the Console one's `.claude.json`), and a secret stored in one home was not listed in the other. A forced
  token refresh in the subscription login worked while the other answered. Each daemon held about 150 MB.
  Not shown: two subscription logins at once (the Console login has no token to refresh).
- **A home's path must be short.** With a long one `sbx` falls back to one shared socket under `/tmp`, and the second home
  silently used the first's daemon. A design has to check which daemon it reached.
- **Gemini's key as the `google` secret: works.** Gemini CLI 0.74.0 answered on `gemini-3.5-flash-lite` with `GEMINI_API_KEY=proxy-managed`
  inside, and a search for a Google-key-shaped string found none. The key is withheld until a person approves the kit's binding, asked only
  interactively, or written in `~/.config/sbx/credentials.yaml`: an unattended launch has to have it there first. Docker calls its
  Gemini kit deprecated, in favour of Antigravity.
- **Hosts.** Docker's install page names Ubuntu 24.04 or later as the only Linux it supports, and asks for nested virtualization inside a VM. The pages
  read describe no client on one machine driving a local daemon on another.

**Outcome.** The pass conditions this record set (items 2, 3 and 4) are met as far as tried: tmux outlives the exec that
started it (not a stop of the sandbox, after which the session is gone), the attach works from a pty (not through the Focus bridge, its scroll commands not tried), and a `--settings` hook
reaches the host. Item 7, the secret guard, held for Claude's and Codex's subscriptions, GitHub, and a value read by a host
command. It held for Gemini's API key too, once stored as the `google` secret. It does not cover a Grok subscription. `srt` as tried leaks the real values and does not swap git's token.
Two Claude logins, a subscription and a Console one, work side by side with a home and a daemon for each. Open for a design round: how shiftlead runs those homes, Grok, the memory a sandbox takes, and the TCP link.
Not tried: two subscription logins of one service at once, Codex's refresh, Doppler's own command, the Focus page, a variable passed by
`sbx exec -e`, and item 6's write to the mounted tree's `.git/hooks`.

## Addition, 2026-12-24: the design

The design round has run (TD-3270): §4.4a *A sandbox node*. Where it leaves this record's sketch: the link runs over `sbx
exec` in place of a TCP listener, so question 4 falls away; the checkout is the sandbox's own clone, not a mount of the
person's; and each node has an `sbx` home of its own. Of the questions below: 1, both, the secrets first; 2, accepted by
whoever writes such an entry, with telemetry turned off; 3, one for each node; 5, the person's, by which repo they give an
entry; 6, on the home's machine. Read from `sbx` 0.57.0's own help and the kit specification it names (v3.0.0-m.13),
and not run: a kit may declare several credentials, each with its credentials file's path; a kit's block volume outlives
its sandbox; secrets go to the desktop's keyring where one answers, so two homes in one login session would share it. The
walk (TD-3874) runs these.

## Questions for Paul

1. Is the goal a **safer skip flag for unattended workers** or **egress control** or both? If neither is felt
   today, option B (watch) is the answer, and the trial can wait.
2. Is a **Docker account and telemetry** acceptable on kmaster, given the non-intrusive goal, if the trial shows
   the CLI will not run signed out?
3. One sandbox **per node** (cheap, as the container node) or **per session** (strong, a VM each)?
4. Does a **TCP link transport** into the home belong in the design? It is the first listener on a network
   interface the home would open; today every path to the home is a `0600` unix socket or ssh.
5. Which work is worth the wall first: audits of other people's code and fork PRs (which a session never
   prechecks, AGENTS.md), or the ordinary grind?
6. May the trial run on kmaster itself (it takes `/dev/kvm` and installs an apt repo), or on a separate machine? (It ran on kmaster, 2026-12-22.)

## What was checked

[Product page](https://www.docker.com/products/docker-sandboxes/) · [docs home](https://docs.docker.com/ai/sandboxes/) ·
[get started](https://docs.docker.com/ai/sandboxes/get-started/) · [architecture](https://docs.docker.com/ai/sandboxes/architecture/) ·
[security](https://docs.docker.com/ai/sandboxes/security/) · [agents](https://docs.docker.com/ai/sandboxes/agents/) ·
[Claude Code](https://docs.docker.com/ai/sandboxes/agents/claude-code/) · [FAQ](https://docs.docker.com/ai/sandboxes/faq/) ·
[sbx exec](https://docs.docker.com/reference/cli/sbx/exec/) · [release notes](https://docs.docker.com/sandboxes-cli/release-notes/) ·
[why microVMs](https://www.docker.com/blog/why-microvms-the-architecture-behind-docker-sandboxes/). Each was read through a
summarising fetch, not in full, so a figure that matters (a price, a flag) is read again at the vendor before it is acted on.
The January 2026 launch post and Docker's KVM/Linux requirements page were found but not read; independent
write-ups were not found. On shiftlead's side: §4.4a *A container node* and *Reach*, §4.2, §4.8a and
`src/sessionorc/containers.py` (every docker call it makes sits in that module).
