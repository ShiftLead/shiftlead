## 7. Phases

The plan, re-baselined against what runs. Each phase states what is built and what is not.

1. **PoC, kmaster, Claude Code only.** Host agent + Claude Code adapter (hooks, transcript
   locator, usage, creds) + team page with the `/events` websocket + focus page with the pty
   bridge + new-session flow + VS Code link + the `shell` adapter, the Shell button and the
   hook-channel permission answer. Desktop only; no tab filters. Success test: every session
   Paul has open on kmaster shows the right state within 5 s of a change, and a permission
   prompt can be answered from the browser.
   **Built**, and the success test passes. Also built here, ahead of phase 5: the `ao --skill`
   text (TD-019). Attachments (TD-002): Attach, drop and paste, for a
   session on this host. The phone layout (§4.5 *Phone layout*, TD-003; its parts TD-1299, TD-1300 and
   TD-1301): the Sessions page in one column of cards and the narrow Focus. **Not built:** the layout's
   Due strip, which is phase 4's.
2. **Second host.** `hosts.yml`, the **home and node** split (§4.4a; it replaces a hub-and-spoke
   ssh transport at about the same cost): the `host` field and `id@host` addresses, home and
   node modes, the multiplexed node→home link over ssh, nodes reporting records and executing
   acts the home gates, the UI talking to the home. herdr does not replace this step
   ([ADR](../decisions/2026-09-10-herdr-spike.md)).
   **Built:** home and node modes, the link, a container node on the home's machine
   (§4.4a *A container node*), and the phone's route in (§4.5b: the route port and `ao connect`,
   Tailscale first, TD-647 and TD-648); the code for a machine node (TD-057, whose live check ran on a
   scratch home and node over a link socket, and whose ssh link has run live since 2026-12-27, on host1). A machine node's session opens in Focus over the
   link (§4.6 *The terminal to a machine node travels over the node's link*). **Designed, not built:** `ao focus` of it
   (TD-4448), and the live run of both (TD-4449).
   **Not built, and untracked:** an attachment copied to any node's session (drag and drop,
   picker, paste), which the host agent refuses (*runs on <host>: this call does not cross the link*). **A machine node is in use**, host1:
   a session started there from the home, mail both ways, and the session and the link there after the node's agent
   restarted. **Not done, and untracked:** the same through a sleep — mail from a laptop worker to its kmaster
   manager, the laptop closed for an hour with the session still there. It is the person's to start, by adding a
   laptop as a node (§4.4a), and no entry waits on it. The attachment copy is refused today on a container node's
   session too (contractmatch's), and stays untracked until the person wants files in such a session.
   **Designed, not built:** a sandbox node, a repo's agents in a microVM that holds placeholders for its secrets
   (§4.4a *A sandbox node*, TD-3270).
3. **tdgrind migration.** Port tdgrind's supervisor into policies (§6) driven by samscrape's
   `.shiftlead.yml`; run both side by side for one window with tdgrind's cron disabled and the
   host agent's policies enabled; compare `tdgrind runs` reports against shiftlead run logs;
   then delete `tdgrind.sh` from samscrape (ledger a TD there for the swap and the cron line
   in `infra/kmaster/crontab`). **Capabilities, report channels and presets** (§4.8) open this
   phase, because the migration is the first time several workers run at once and the Sessions page has
   to say what each is doing and keep them off each other: the caller check and the `control`
   grant first, then `progress` / `findings` with `ao progress` / `ao finding`, the derived
   source on the tick, the card's report line and the Focus Reports panel, and last the
   presets — with a manager run as a session for a few evenings before its mechanical rules
   become policies here.
   **Built:** capabilities, report channels and presets (§4.8): the caller check and the `control` grant,
   `progress` / `findings` with `ao progress` / `ao finding`, and the role presets of `.shiftlead.yml`'s
   `roles:`; the stop time (`ao until`) and the usage gate (§6 *Usage gate*, TD-100), whose pause and resume
   are PAUSE's; Start and Wind down (§4.9d *Start and Wind down*), which stand for tdgrind's `on` and `off`,
   the stop time standing for `off --now`; the worktree sweep (§4.6 *The disk sweep*, TD-1945), which removes
   the landed worktrees a close leaves; the stall flag, `stalled?` (§4.2, TD-1475); the credential lapse's
   refusal, a login not signed in starting nothing (§4.9d *The logins, in order*, TD-2060) and its running
   session moved to the next login (§4.9e, TD-2069); and the stranded-work flag: the card's dirty / unpushed
   flag (§4.5 screen 1, its measure TD-080) and the Inbox's *exited with unpushed work* row (TD-069). The manager's mechanical
   rules are the home's tick (§6 *Keeping a team running*), and after the cut-over there is no manager
   (§4.9d *There is no manager*); under the first shape, whose code stays until TD-2056, it is a seat on
   call, filled only for a reading no policy makes (§6 rule 3 `team`). The samscrape team runs from the
   home's settings and its flow (§4.9c, §4.9d). **Not built** (§6): the run window; the
   stall's one prompt and wrap-up; the credential lapse's send to the running workers when fresh credentials
   land; the exit reap; a PAUSE a person sets by hand. **Not done:** the side-by-side window
   and its comparison, and the deletion: tdgrind is paused and the shiftlead grinders do its work, but
   `tdgrind.sh` and its cron line are still samscrape's.
4. **Commands + board.** `.shiftlead.yml` buttons (cmdorc where it fits), command-kind sessions
   and the Commands page, the Resumable page (§4.5 screen 4), the Due strip on the Sessions page,
   stranded-work flags; each page the person works in gets its tab when it is built (TD-123; the tabs are §4.5a *the bar's three groups*). **Built:**
   the board's write-backs: the board rows' Snooze / Done (TD-069 step 3), Reply (TD-142), answers (the
   decide, TD-255) and Have a session do it (TD-1543), on the Inbox and the Repo page, and *Put on the
   board* (TD-140) on the Inbox's FYI rows (a note, a closed question, a trail row); and of the
   command-kind sessions the record kind and its adapter, with the Sessions filter's `kind:command`;
   and the stranded-work flags, which phase 3 names.
   **Not built:** the buttons and their command specs, so nothing starts a command run; the Commands page
   and its tab (§4.5 screen 5); the Resumable page; the Due strip. The Attention
   tab is struck (§4.5 screen 7).
5. **Second adapter.** Gemini CLI, hook-fed with its terminal title as the check (§4.3 *The second
   adapter*, TD-112; designed, built by TD-785 and TD-786), and the adapter conformance suite every
   adapter passes (§4.3, TD-784, built first); a third, Grok Build, hook-fed (§4.3 *The third adapter*,
   TD-1550; designed, built by TD-1637). Publish to PyPI, write the
   adapter-author guide.
   **Built:** the conformance suite (`tests/conformance/`), the Gemini CLI adapter and the Grok Build
   adapter (`src/shiftlead/adapters/gemini/`, `src/shiftlead/adapters/grok/`), and `ao --skill` and
   `ao team --skill`. **Not built, and untracked:** publishing to PyPI and the adapter-author guide.
   shiftlead installs from a clone today (README *Run it*); a package waits on the person's choice to
   publish one, and the guide on inviting adapters from outside (§2 goal 9), and no entry waits on
   either. **Dropped:** the New session flow's offer to install the `ao` skill in a repo, the rest of
   TD-019. Every brief the package ships for a role but the fact-checker's tells its session to run
   `ao --skill`, which prints the installed release's rules, where a copy in a repo is a snapshot that can
   go stale at any promote that changes them. What the drop costs: a session whose brief lacks the line,
   or that has none — an **Interactive** one from the New session form, an Add entry or a work card's
   session (`entry.md`, `work.md`), or a role a repo defines with a brief of its own that omits it —
   learns `ao`'s rules only when the person tells it to run `ao --skill`, or installs the copy with the
   one line §4.7 gives.

