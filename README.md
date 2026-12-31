# ShiftLead

> **Not ready for use yet.** ShiftLead is under active development and is not yet meant for anyone
> outside the project to install or run: interfaces, names and on-disk state still change without
> notice, and there is no support. Please hold off on sharing it until a release is announced.

*The project is **ShiftLead** ([shiftlead.dev](https://shiftlead.dev)), decided 2026-09-21; the command is `ao`.
The distribution, the product package, the state directory, the units and the config file carry the name since
2026-10-10 (TD-060; `ao migrate` moves a machine from the old names once; `sessionorc` keeps its own), and the repo is `ShiftLead/shiftlead` since 2026-10-11.
Was `sessionherd` for the first day of design, and `agentorc` from 2026-09-04 to 2026-10-10, to sit beside [cmdorc](https://github.com/eyecantell/textual-cmdorc).*

A self-hosted web dashboard that orchestrates interactive AI coding-agent sessions (Claude Code first;
Gemini CLI and Grok Build through adapters of their own; Codex coming soon) — and plain shells — running in tmux across one or more
hosts. One view of every session and whether it is **working**, **needs you**, **idle**, or
**exited**; read and drive any of them in an embedded terminal; start, resume, and close them;
see git status per checkout; jump to VS Code; and supervise unattended workers with usage caps.
Sessions live on the host, so closing the laptop changes nothing. Command buttons and run windows
are planned, not built (design §7).

**Status: past phase 1.** The host agent, the Claude Code adapter, the Sessions, Focus, Inbox and New
session pages, the CLI, teams, mail between sessions, a home/node split with one container node, and
identity on one host are built, each with the parts still open under its ledger entry.
[`docs/design.md`](docs/design.md) §7 lists what each phase still lacks, and what is deferred is in
[`docs/ledger/`](docs/ledger/README.md).

Grew out of [samscrape](https://github.com/eyecantell/samscrape)'s `tdgrind` worker supervisor
and the [agent-cadence](https://github.com/ShiftLead/agent-cadence) working-cadence system, which every repo it
serves must run (*Requirements*).

Is it a "software factory"? Mostly, with you still running it:
[`docs/software-factory.md`](docs/software-factory.md) says how the parts line up and when to look elsewhere.

## Sessions outside tmux

A session started outside tmux (a Claude Code session in a VS Code terminal, say) is not shown on the
Sessions page, by design (design §4.1).

## Mockups

The mockups: https://claude.ai/code/artifact/0e14af3a-5e5a-4d9c-88b2-74205c394c04 (sources and
regeneration notes in [`docs/mockups/`](docs/mockups/)). The app's stylesheet tokens
(`src/shiftlead/ui/static/app.css`) were seeded from the CSS block at the top of
`docs/mockups/gen.py`; in both, dark mode is a swap of the light one's colours.

## Layout

One repo, one distribution (`shiftlead`, with an `[ui]` extra for the host that serves the web
UI), two import packages: `sessionorc` (the host agent: tmux, hosts, ssh, run logs, the shell
adapter, the tick's policies, the board's reader and writer, the terminal's pty bridge) and `shiftlead` (the `ao` command, hook
adapters, profiles, the stage pass, the web pages, Ready to close) on
top of it. `sessionorc` never imports `shiftlead`; it becomes its own repo only when a second
consumer appears (docs/design.md §10).

## Requirements

Python 3.12+, tmux 3.2+ (`new-session -e`, bracketed `paste-buffer -p`; kmaster has 3.5a), and
on each session host a user systemd session with `loginctl enable-linger`, so the host agent and the UI
survive logout and reboot.

**ShiftLead itself installs and runs as an ordinary user, without root.** Your system may want root to install
Python or tmux. One optional step does too, worth taking on an always-on machine (*Optional, as root* below),
and so do a Gemini profile and the Tailscale setup for reaching it from your phone.

Every repo ShiftLead serves runs [agent-cadence](https://github.com/ShiftLead/agent-cadence): its tree
(synced, or pinned in `docs/cadence.toml`), its merge gate and a ledger in ledgerboard format (design §5
*The seams*). `ao repo add` offers the adoption as a pull request to a repo without it, and a registered repo that
lacks one of the three is not served until it has it.

## Run it (one host)

```bash
pdm install -G ui                      # or: pipx install 'shiftlead[ui]' once published
pdm run shiftlead-agent serve           # the host agent: tmux, sessions, hooks, run logs
pdm run ao ui                          # the web UI on http://127.0.0.1:8765 (localhost by default; see below)
pdm run ao new td-302 -d ~/samscrape   # or the New session form; `ao shell` for a plain shell
pdm run ao service install             # instead of the two `serve`/`ui` terminals: systemd user units
                                       # (`ao service status` shows them)
loginctl enable-linger                 # keeps those units running after logout and across a reboot
```

That is the whole install. With the units installed and the step below not taken, `ao service status` and `ao doctor`
may warn that tmux runs *under the user manager* and that there is no watch timer. Both are expected, and everything
works.

A new home starts on logins and flows with no command: add a login, then make a team (below).

**Upgrading from a ShiftLead of before profiles gave way to logins** (release note, TD-4748): the one-time move,
`ao switch-over`, is gone. A home that never ran it (it holds a `profiles.yml`, or teams or a director in `org.yml`)
does not start: the host agent says so and changes nothing. Run `ao switch-over check --answers` and
`ao switch-over move` on a ShiftLead from before TD-4748 first, then upgrade (design §4.9e).

### Optional, as root: protect sessions on an always-on machine

Without this step the tmux server runs under your user's systemd manager, so whatever stops that manager
(`systemd --user`) ends every session. Linger does not prevent it. For a trial, or a machine where that is a
nuisance and no more, skip this step. On a machine that runs unattended sessions around the clock, take it. It installs:

- `shiftlead-tmux.service`, which runs the tmux server outside the user manager. The server and its sessions still
  run as you, never as root; root is needed only to write the unit.
- `shiftlead-watch.timer`, which tells you when the home itself is down (design §4.1, §4.10).

Where these system units are missing or out of date, `ao service install` stages them under
`~/.shiftlead/systemd/` for you to read and prints the line to run, `sudo /full/path/to/ao service install --system`
(it names `ao` by its full path, since root's `PATH` has no venv). That line is **refused while a tmux server not
the unit's answers on your default socket**, and the host agent starts one at its own startup — under `serve` or
the installed user unit — even with no session. So close any sessions first, stop that server, then run the printed line:

```bash
tmux kill-server                       # ends every session on your default socket
sudo /full/path/to/ao service install --system   # the line `ao service install` printed, as it printed it
```

`ao service status` and `ao doctor tmux` then say *system unit*.

### Work on ShiftLead with ShiftLead

To work on ShiftLead *with* ShiftLead, keep the running copy separate from the checkout: install
a stable, non-editable copy and point the units at it, then promote a merge deliberately.

```bash
python3 -m virtualenv ~/.local/share/shiftlead-venv          # (pipx works the same way, if you have it)
~/.local/share/shiftlead-venv/bin/pip install '/path/to/shiftlead[ui]'
~/.local/share/shiftlead-venv/bin/ao service install          # units now run the stable copy; restarts them
# optional, first time only: close sessions, `tmux kill-server`, then the sudo line it printed (above):
# sudo ~/.local/share/shiftlead-venv/bin/ao service install --system
# only where no Promote press runs (the host agent does not answer, or neither the Inbox row nor `ao promote` runs):
~/.local/share/shiftlead-venv/bin/pip install --upgrade '/path/to/shiftlead[ui]' && ~/.local/share/shiftlead-venv/bin/ao service install
```

**A machine with a Gemini profile** (an `adapter: gemini` entry in `profiles.yml`) needs one more line,
run once by you with `sudo`. Gemini CLI reads its hooks only from a settings file that root owns, so
ShiftLead writes the file it wants to `~/.shiftlead/gemini-settings/layer.json` and you install it.
Until you do, a Gemini launch is refused (design §4.3 *The second adapter*). `ao doctor hooks` prints
the same line, and prints it again whenever the installed copy is stale:

```bash
sudo install -d -o root -g root -m 0755 /etc/shiftlead && sudo install -o root -g root -m 0644 ~/.shiftlead/gemini-settings/layer.json /etc/shiftlead/gemini-settings.json
```

**A machine with a Grok profile** (an `adapter: grok` entry in `profiles.yml`) needs xAI's Grok Build
CLI installed by you, by hand, once per machine; ShiftLead never installs it (design §4.3 *The third
adapter: Grok Build*). Know what its install script does before you run it: it downloads the binary from
`x.ai` (or a Google Cloud Storage bucket) into `~/.grok/downloads/` and **checks no checksum or
signature**, only that the file is not empty and that `--version` runs; it links `grok` and `agent` in
`~/.grok/bin`, and in `~/.local/bin` or `/usr/local/bin` where one is on `PATH` and writable; it adds
`~/.grok/bin` to `PATH` in your shell's rc file between `# >>> grok installer >>>` markers; and it writes
shell completions and `~/.grok/config.toml`. It needs no `sudo`. A launch runs the binary at
`~/.grok/bin/grok` and is refused while it is missing.

```bash
curl -fsSL https://x.ai/cli/install.sh | bash
```

Each Grok profile names a home of its own as its `config_dir` (never `~/.grok`, which the load refuses),
signed in once by you with your SuperGrok account in a browser (`--device-auth` where no browser opens);
`ao doctor profiles` names a home that is not signed in:

```bash
GROK_HOME=~/.config/grok-reader ~/.grok/bin/grok login
```

### Reach it from your phone

Never a bare public port (design §4.5). The UI listens on two loopback ports: the **plain port**
8765, for a browser on this machine and an `ssh -L`, and the **route port** 8766, for a proxy that
proves who you are on every request. Tailscale is that proxy here. Nothing below hands shiftlead a
key, and `ao connect` never runs `sudo` (design §4.5b, §4.7).

1. A **Tailscale account** (sign in with Google, GitHub or Microsoft) with a **second factor** on
   that login: whoever holds it reaches your sessions.
2. The **client** on this machine (<https://tailscale.com/download>), then `tailscale up` and open
   the link it prints.
3. On Linux, let your user run `tailscale serve` without root: `sudo tailscale set --operator=$USER`.
4. In the admin console's DNS page (<https://login.tailscale.com/admin/dns>), turn on **MagicDNS**
   and **HTTPS Certificates**; `tailscale serve` needs them for its certificate.
5. Turn on **Tailnet Lock**, so a device nobody you trust signed cannot join the tailnet.
6. In the tailnet's **access rules**, grant your login this machine's ports **443** (the UI) and
   **22** (an ssh from the phone, for the case below).
7. `ao connect tailscale`. It checks each step above and names the first one missing. It writes
   `reach:` in `settings.yml`, serves 443 at the route port, and probes the result; a probe that
   fails is undone. On the first run the probe can wait a minute or two while Tailscale fetches the
   machine's first HTTPS certificate. `--allow <login>` names the login to let in (a tagged machine needs it).
   `ao connect` alone shows the route; `ao doctor route` checks it.
8. On the phone: the **Tailscale app**, signed in as the same login, then open the URL
   `ao connect` printed.
9. On each computer you code from: the **client**, signed in as the same login. Point the ssh alias
   your editor uses (VS Code Remote-SSH, and the UI's VS Code links through `vscode_host`) at this
   machine's tailnet name or address, not its LAN address:

   ```
   Host kmaster
     HostName 100.x.y.z        # `tailscale ip -4` on this machine, or kmaster.<tailnet>.ts.net
     User you
   ```

   The alias goes in the ssh config of the program that runs ssh: on Windows, VS Code reads
   `C:\Users\<you>\.ssh\config` by default, not WSL's `~/.ssh/config`; and when `HostName` is a
   name, a line for it in `C:\Windows\System32\drivers\etc\hosts` decides where it goes. The first connect asks you to accept the
   host key again, because ssh files it under the new address. Port 22 is already granted (step 6).

**If 443 already serves the plain port** (set up before the route port of design §4.5b
existed), the UI refuses what that proxy sends, and the phone shows a page saying so. Run
`tailscale serve --https=443 off`, then `ao connect tailscale`. From the phone, do it over an ssh
to this machine's tailnet name, so keep an ssh app on the phone while that serve is in use.

**A lost phone**: remove the device from the tailnet in the admin console's Machines page; it
reaches nothing from then on. `ao connect off` removes the route and turns off only the serve it
added.

`ssh -L 8765:127.0.0.1:8765 <this machine>` always works as the fallback. A script that POSTs to
the UI over HTTP sends an `Origin` naming the UI's own address, as a browser does; one without it is
refused (design §4.5b). A private network you run yourself (WireGuard) can reach the plain port bound
to its address with `ao ui --bind <addr>` (and `--allow-host <name>` for a name it is reached by).

**Do not start the agent or the UI from a VS Code Remote-SSH terminal.** VS Code auto-forwards
any port a process in its terminal starts listening on, so `127.0.0.1:8765` on your laptop ends
up served by VS Code's forwarder instead of your `ssh -L`, and the terminal websockets never
arrive (pages still load, which makes it hard to spot; found 2026-09-06). Start both from a plain
ssh session, or set `remote.autoForwardPorts` to false for that remote.

State lives under `~/.shiftlead/` (`SHIFTLEAD_HOME` overrides it — every session the agent creates
carries it, so hooks inside find the right agent). Profiles: `~/.shiftlead/profiles.yml`
(design §4.2a). Host identity: `~/.shiftlead/hosts.yml`, e.g. `local: {name: kmaster, vscode_host: kmaster}` —
`vscode_host` is the ssh alias VS Code links use and must be in your own `~/.ssh/config`; add
`local: true` when the UI runs on the machine you sit at (`vscode://file/…` links). Without the
file the machine's hostname is used, which is rarely what VS Code can resolve. The same entry
takes `volatile: true` (a laptop: an unreachable agent is asleep, not an alert), `repos_registry`
(one file in place of the default: ShiftLead's own roster, `repos.txt` under the home, then agent-cadence's
`~/.config/agent-cadence/repos.txt` when it exists, imported on the default home `~/.shiftlead` alone, never under
another `SHIFTLEAD_HOME`; their repos head the New session directory list) and
`runs_keep_days` (default 30; run logs of exited/closed sessions older than that are deleted on
the agent's tick; `0` turns off the age rule alone, and `runs_keep_mb`, default 2000, still deletes the oldest ended runs'
logs and attachments past it, `0` for no bound) — the full shape is in `sessionorc/hosts.py`. A top-level `home: <host>` makes this
host agent a *node* of that home (design §4.4a); leave it out on a single machine.

**Linking a second machine to the home** (design §4.4a). Once the link is up the home holds the org: its
UI and `ao` list and act on the node's sessions as `<id>@<name>`, gated at the home and run on the node,
and what a node cannot answer alone (mail, `inbox`, `wait`, `progress`, the home-owned edits, and a
session's create and its acts on another session) is forwarded to the home. While the link is down the
node serves only its own host's sessions, labelled *offline*. A node's own `list` and UI stay its host's sessions even with the link up,
and a machine node's session opens from the home over the link, in its Focus terminal or with `ao focus <id>@<name>`
(§4.4a, §4.6):

```bash
# on the node (say `laptop`): a key used for nothing else
ssh-keygen -t ed25519 -N '' -f ~/.ssh/shiftlead-link
# on the home (kmaster), one line in ~/.ssh/authorized_keys — the name after --host is the node's
# name as far as the home is concerned, and it is set HERE, never by the node:
command="shiftlead-agent link --host laptop",restrict ssh-ed25519 AAAA… laptop-link
# on the home, ~/.shiftlead/hosts.yml:      nodes: [laptop]
# on the node, ~/.shiftlead/hosts.yml:      home: kmaster
#                                          local: {name: laptop}
#                                          link: {ssh: kmaster-link}   # an alias in ~/.ssh/config using that key
```

`ao`'s `host` RPC (`shiftlead-agent rpc` → `{"method": "host"}`) shows the link's state at both ends,
with the reason when it is down: *ssh failed*, *agent down on the home*, or *refused: …*.

## CLI

The package installs `shiftlead` and an `ao` alias. Reading: `ao status [-v]`, `ao tail`,
`ao explain`. Acting on a session: `ao new`, `ao shell`, `ao send`, `ao keys`, `ao allow` /
`ao deny`, `ao mode`, `ao kill`, `ao close`, `ao forget`. Capabilities and reports (design §4.8):
`ao grant` / `ao revoke`, `ao progress claim|done|drop`, `ao finding`, `ao doing "<one line>"` (what
this session is doing now — its card shows it with its age; `--clear` empties it). Who is calling
(design §4.8a): `ao whoami` (what the host agent takes this process to be, from its connection),
`ao identity` (this host's mode — `local: {identity: off | observe | enforce}` in `hosts.yml`,
`observe` by default — its tally of connections, and its identity alarms, which the Inbox also lists,
one row a session (and one for the host), ended by one of two answers: **Dismiss**, or **Log TD** where a
session answers for the record — the row's **Open** and **Suspend** act on the session and leave the row
standing; `ao status -v` prints the mode and whether the detached-process check is on). Serving: `ao ui`,
`ao service`. A container node (design §4.4a): `ao host up|rebuild|forget|status <name>`; `ao new
--host <name>` starts a session on it, every act on the `<id>@<name>` it prints is gated here
and run there, and `ao focus <id>@<name>` attaches through `docker exec`. `ao new
--attach` (or `ao shell --attach`) starts the session and attaches your terminal to it — type it
where you would have typed `claude`, and the session is a first-class card; `ao focus <id>`
attaches to an existing one. Every
subcommand takes `--json` (before or after the subcommand) and then prints only the RPC result —
the session dict, the tail lines, `{"ok": true, "id": …}` for calls that return nothing — or
`{"error": …}` with the same exit codes, so a script or an agent driving `ao` parses ids instead
of prose (design §4.7). `ao --skill` prints the rules an agent driving `ao` from inside a session must
follow; `ao --skill > .claude/skills/ao/SKILL.md` installs them in a repo (TD-019).

## Stand up a team

One command is the whole of it, and it is the same text for a person and for an agent:

```
ao team --skill
```

It prints the recipe, each step a control or a command and what it does. On a switched home (one the
switch-over window has run on, design §4.9e) a team is a repo, a flow and a list of logins: the person
makes it on the Teams page with **+ New team**, adds its logins in order, and presses **Start** (or runs
`ao team start <team>`); **Wind down** or `ao team stop` stops it. Its second part is the recipe for a home
not yet switched — the project, and the team defined as a manager and members in `~/.shiftlead/org.yml` or
a repo's own `.shiftlead.yml` `teams:`, with their profiles and lanes, started by `ao team start` — which no
switched home reads, and which goes with the first shape's code (TD-2056). The steps both shapes need come
before either part: the repo's readiness and its `.gitignore`, the keys of its own `.shiftlead.yml`, and a
node for a team that runs on one. It needs no host
agent and no checkout of this repo, so it works inside a container node too. That is the source;
this section is the pointer (TD-067). `ao --skill` is the other document and answers the other
question: how to behave *inside* a session, once one is running.

## Which flow to use

[docs/flows.md](docs/flows.md) says what each built-in flow is for, who would use which, and what each asks of you.

## Which designs wait for you

**By default, none.** A team's design merges once its flow's reviews pass, and its builds can start straight away. You
choose what waits, in any of three ways:

| To hold | Do this | What waits |
|---|---|---|
| Every design | On the Flows page, press **Copy** on `design-wise`, and on its last stage before a design merges (*Fact-check*) set **Next** for *ship* to *you*. Then have the team use your copy | The design, before it merges |
| One piece of work | Mark its ledger entry as waiting for your decision (`Blocked by: decision (<you>)`), or ask a session to | The entry: no team takes it until you answer |
| Any design that touches certain files | List them in `docs/cadence.toml`, below | Each build of a design that changes a listed file, before it merges |

```toml
[far-reaching]
paths = ["docs/briefs/**", "docs/glossary.md"]
```

**With no `[far-reaching]` table, that step is skipped.** With one, the design still merges on its reviews, and a build
from it that changes a listed file comes to you to read and merge, unless your Go is already recorded. A designer also
marks each design *routine* or *far-reaching* in its review record. The mark stops nothing, with the table or without:
only the listed files do.

**A Go counts once it is written down.** Where an entry waits on your decision, the card's button writes it for you. If
you say "go" to a session instead, ask it to record your answer. For a `[far-reaching]` build, the Go is the design's
review record (`docs/reviews/`) naming you on its `Go by:` line, as your board's `People:` line spells you; a build
already open then has to be rebased.

## Review seats' transcripts for friction

`ao feedback --skill` prints `/shiftlead-feedback`, the procedure a person runs from a session they drive: it
reads chosen seats' transcripts over a window through `ao feedback digest`, finds where shiftlead, the cadence
or ledgerboard got in their way (in file mode, with the `FRICTION:` lines the window's sessions wrote of what misled
them, `ao feedback friction`), files what is new to shiftlead's ledger, and lists for the person what is new
to another repo's (design §4.7 *Feedback*). Like `ao team --skill`, it needs no host agent; that is the
source, and the repo's `/shiftlead-feedback` skill points at it.

At shiftlead's own home it files into the ledger and reads the feedback reports other installs submitted (file
mode); at an install whose person cannot push to shiftlead, it writes a feedback report, with the names the scrub
knows taken out, which you read whole and submit yourself as an issue (report mode). To start a run, ask a session
you drive at the home to run `ao feedback --skill` and follow it, or start the session in your clone of this repo,
where its `/shiftlead-feedback` skill is.

## License

MIT — see [LICENSE](LICENSE).
