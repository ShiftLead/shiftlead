## 2. Goals

1. **One view** of every session across hosts and repos with a trustworthy state:
   `working` / `needs-you` (waiting on a prompt, permission, or question) / `limited` (hit a
   usage or token cap, waiting on a reset) / `stalled?` / `idle` / `exited` / `closed` /
   `unreachable` / `scheduled` (created with a start time, not started yet), plus last-activity age and the pending question or reset time when there is one.
2. **Read and drive a session in place**: full conversation in an embedded terminal, type
   prompts, answer menus in the terminal, attach files from the laptop (drag and drop, a picker,
   or a pasted screenshot) — effortless, because it is how briefs and specs reach a session.
3. **Lifecycle from the UI**: start a new session (fresh or resumed), close one out, kill one.
4. **Repo awareness**: git status per checkout/worktree, one-anchor-per-checkout enforcement,
   dirty-or-unpushed flags on idle/exited sessions.
5. **Configurable buttons**: per-repo commands (cmdorc-style specs) that run as sessions of
   kind `command` — same substrate, own tab (§4.5).
6. **Jump out**: "open in VS Code" for the session's directory on its host.
7. **Survive the laptop closing**: sessions live on the host (kmaster today, a VPS next), never on
   the client.
8. **Unattended supervision**: run windows, usage caps, wrap-up-then-kill, credential-lapse
   detection — `tdgrind` generalized per repo.
9. **Framework, not a Claude tool**: the core knows sessions, hosts, repos, and adapters. Claude
   Code is the first adapter; Gemini CLI, Codex CLI, and on-prem harnesses are later adapters.
   Share with other devs once it proves useful.
   A model on the person's own network is reached through a tool that runs it, never directly (§4.3 *A tool always
   stands between ShiftLead and a model*), and a design that gives work to a model says what that work needs of a tool
   (§4.9c *A design that gives work to a model says where it runs*).
10. **Phone triage**: the Sessions page works on a phone over a private network or an authenticated
    tunnel (§4.5) — state, pending question, one-tap answers — so a blocked session can be
    unblocked from anywhere. The embedded terminal is a desktop feature.
11. **Ready to close, decided by the person**: a checklist (agent not working, tree clean, branch
    pushed, no subagents or background shells running, outcomes reported, mail read, no live members;
    §4.2) says when a session is *ready* to close — a merged PR and an updated ledger/attention board
    among its rows, and each repo picking its own rows, are *designed, not built* (TD-2740: today every
    session reads the same fixed rows); only the person closes it (**Close** kills the session,
    reaps the worktree when nothing in it would be lost, and moves the card to `closed`;
    §4.1 *A close reaps the worktree*). An exit that fails the checklist is
    shown as `exited` with the failing items. The tool never declares work done.
12. **Dark mode**: CSS tokens, `prefers-color-scheme` default plus a manual toggle. The terminal
    panes are dark regardless, so light chrome is the jarring case at night. The Focus pane
    carries VS Code's Dark Modern terminal palette (the sixteen ANSI colours, foreground, cursor
    and selection) as literals, not tokens, because the pane must not follow the page; the same
    output is the same colour in Focus as in the editor's terminal beside it. Its face
    is bundled (JetBrains Mono, OFL) with ligatures off, because it is a pane you type into — the
    person may set the face and size (§5 `person.terminal`, the Settings page), ligatures off and
    `monospace` the fallback whatever they choose; it
    draws through xterm.js's WebGL renderer where the browser has WebGL, the DOM renderer
    otherwise, and measures character widths by Unicode 15 with grapheme clusters (xterm.js's
    unicode-graphemes addon, the release paired with the vendored `@xterm/xterm`), so an emoji, a wide
    symbol, a ZWJ sequence or an emoji presentation selector takes the cells tmux gives it.
13. **Local and volatile hosts**: the person's own laptop is a host too, the home itself or a
    node that dials it (§4.4a). A host marked `volatile: true` sleeps with the lid: its sessions
    show `unreachable` (not `stalled?`) when its host agent stops answering, and that card sorts
    with `idle` rather than as an alert (§4.5); on a container node it also means one the person
    stops, which the supervisor leaves as it was left (§4.4a). VS Code links for the UI host's
    own directories take the local `vscode://file/<path>` form where that host is marked
    `local: true` (§5), whatever `volatile` says. Nothing refuses an unattended worker on a
    volatile host: a team runs on the host the person picks for it at **+ New team**, never
    changed after (§4.9d), so a laptop holds a team's workers only by the person's own choice.
14. **A session is a tmux session, with or without a repo, with or without an agent.** A plain
    shell on `vpnmaster` or `host1` (proxmox) is a first-class card: it has a directory, a run
    log, a state, and Focus, just no hooks and no worktrees. A repo is optional; an adapter is
    just what decides where state comes from.

Non-goals (for now): multi-user access control, a kanban/task-board model of work (see §3 prior
art), replacing Claude Code's own `/resume`, mobile-first UI. A hosted service is **not** a
non-goal: it is the `relay` transport in §4.5b — a route that forwards ciphertext only — kept
compatible from phase 1 and scheduled after phase 5.

