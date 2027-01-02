## 5. Configuration

- Hosts: `~/.shiftlead/hosts.yml` on every host — the UI host's copy lists the hosts; each host
  agent's copy carries its own `local` entry and, on a node, `home:` (§4.4a). The `local` entry's
  fields: `name`, `vscode_host`, `local: true|false` (`vscode://file` links, for a UI on the machine
  you sit at), `volatile: true|false`, `repos_registry` path (unset: the home's own roster, `repos.txt` under the home, into which agent-cadence's `~/.config/agent-cadence/repos.txt` is imported when it exists, on the default home alone — *Repos*, below; TD-584), `runs_keep_days`, the disk sweep's `runs_keep_mb`, `scratch_root` (`/var/tmp` by default, `/tmp` where that cannot be written to; §4.6 *Scratch lies on disk*), `seat_root` (§4.6 *Temporary space is a pool of its own*, TD-2080; unset by default), `copies_root` (§4.6 *A seat's copies lie on disk*, TD-2626; `''` off; unset, `/var/tmp` for a run whose scratch is on a `tmpfs` and none otherwise, §4.6 *Scratch lies on disk*), `scratch_keep_hours`,
  `work_keep_days` (30 by default, `0` for good: how long an ended run's saved git work is kept, §4.6 *An ended run's git work is saved*, TD-3856), `worktree_keep_days` (also the age the disk sweep's *branches* rule reads, TD-2104) and `cache_keep_days` (§4.6 *A session's scratch*, *The disk sweep*, TD-1921; each
  shown read-only on the Settings page's Hosts card as `runs_keep_days` is, `settings_page.host_card`), `identity` (§4.8a)
  and `person` (§4.4a); the top-level keys are `home:`, `nodes:` and `link:` (§4.4a). There are
  no per-host `transport:` or `ssh` target entries: the hub-and-spoke ssh transport they were for
  was replaced by the home and node split (§4.4a, §7 phase 2), where a node dials the home with its
  `link:` and the home lists it under `nodes:` with its flags (`volatile` among them, which sorts
  that host's *unreachable* card with *idle*, §4.5; `container:` for one the home makes, whose `runtime: sbx` and the
  keys beside it are §4.4a *A sandbox node*'s, as is what such an entry takes from its repo: a container node there, the promote, unattended
  sessions on the home, and being served with a pin, a deploy script or a git setting the home may not run, *designed, not built*, TD-3270). The UI process may run on a
  laptop; only the session hosts need to stay awake. The parser is `sessionorc.hosts`, shared by the UI and the host agent (there are
  no env-var overrides). A field the *agent* acts on (`runs_keep_days` and the disk sweep's) is read on the session host
  from its own file's `local` entry, so every session host carries its own copy. `local.name`, `home:` and `local.identity`
  are read by the host agent **once, at its start**, and by the UI on every request, so a hand edit
  of one leaves the two disagreeing until the agent restarts: the Sessions page then says so in one line
  under the node banner — *hosts.yml changed: name kmaster → box — restart pending* — naming each
  value that moved, the agent's (from its `host` and `identity` answers) against the file's.
  A node's `link:`
  key is the node→home link of §4.4a (built for a container node, and for a machine node, whose ssh link has run live since 2026-12-27, §7 phase 2). **`home:`** names the host whose agent holds the org's graph
  and mail; an agent whose file names no `home:`, or names itself, is the home. On Paul's machines
  it is `home: kmaster`.
- **The settings a person moves** (the ADR [settings
  audit](../decisions/2026-09-25-settings-audit.md)): **`settings.yml`**, beside `hosts.yml` in the shiftlead home **of the home** — home-
  owned, one file for the org — read by the home's agent on every tick (`sessionorc.settings`). Every call
  below rewrites it whole, comments dropped; a new home's first start adds the marker's line and keeps the rest where
  the file takes one (§4.9e *A new home, and one of the old shape*). Its writers, and the keys each writes:
  - **`set_settings`**, a person's own, refused to a session as `inbox_pause` is: `usage_gate`, `usage`,
    `settle`, `unattended_keep` (TD-3025), `unattended_ok` (TD-3522), `credits` (TD-4633, *designed, not built*, TD-4662), `spend`, `sweep`, `person`, `notify` (`telegram` and `push`), `director`'s `level` and `groom`,
    `scale.suites` (TD-2591), `repos.<repo>`'s `promote`, `promote_at` (TD-4809, *designed, not built*, TD-4814), `pull`, `sync`, `sweep` and `director` (its `level`), and a team's running
    settings under `teams.<team>` (`schedule`, `until`, `balance`, and before the cut-over
    `flow`, `size` and `max`). `ao gate`, `ao schedule`,
    `ao team until` (§4.7) and the Settings page (§4.5 screen 8) all write through it. An **Undo** on a page sends `was`
    beside the change, a mapping in the change's own shape, and the write is refused where a key it names no longer holds
    what it says, null being a key not set (*designed, not built*, TD-4709; §4.5 screen 16 *One way to save*). A null
    `unattended_keep` reads as one not sent, so an **empty text clears it** and the built-in 30 holds (*designed, not
    built*, TD-4709). `spend` is replaced whole today; *designed, not built* (TD-4709): the call **lays the `weights` it is
    given on those held**, key by key, in its own load, edit and save. A model named is written with all its prices, null takes
    that model or `as_of` out so that the built-in one holds, and one not named stays as it is; with nothing named the
    call is refused. `was` compares the keys it names alone.
  - **`personal_set`** (built by TD-3640), the Settings page's *Personal repo* row, a person's own: `personal`,
    after the checks of §4.9f *The Personal repo*. **`repo_about`** (TD-3634), the Repo page's **✎**, the
    same: `repos.<repo>.about`, a line of at most 300 characters, emptied to remove the key; `set_settings` refuses it.
  - **`set_reach`**, through `ao connect` (§4.7): `reach`, which `set_settings` refuses.
  - **`setup_set`** and **`setup_keep`** (*designed, not built*, TD-3999), a person's own: `setup`. **`setup_use`**, and the
    home's taking of `person` keys by itself (TD-3999): the keys §4.9g says follow the person, `permissions`,
    `builtins.default.models` and `usage_gate` among them (TD-4000).
  - **The team page's and the Built-in seats page's own calls** (`team_new`, `team_set`, `team_delete`,
    `team_switch`, `builtins_new`, `builtins_set`, `builtins_delete` and `repo_builtins`, §4.9d): the rest of
    `teams.<team>` after the cut-over, `builtins` and `repos.<repo>.builtins`.
  - **The Flows page's Save** (`flow_save`, §4.9c *A switch or a rename re-keys the records*): a renamed stage's
    key in `teams.<team>.at_once`, for each switched team on that flow.
  - **A new home's first start** (§4.9e *A new home, and one of the old shape*): `cut_over`, and
    `builtins.default` where it writes the file whole.
  - **The host agent's two migrations**: its one-time td-max write of `max: off` under `teams` and of
    `scale.migrated` (§4.9 *On by default*), and its move of a per-profile `usage_gate:` key to its account
    (§6 *A reserve is the account's*, TD-1581).
  - **`login_account`**, and a `tools` read whose pass joins a login, when an account's last login joins another
    account (§4.2b *A login changes account*): the account it left's `usage_gate` reserve, moved to the account
    joined, kept or dropped, and its `credits` day with it (TD-4633, *designed, not built*, TD-4662).
  - **The person's hand**: `scale.live`, and `director`'s fields but `level` and
    `groom` (`work` and `watch`, TD-1934; `delegate`, `merge_paths`, `review`, `digest_at`, TD-1936, `delegate`'s `direct`
    TD-1938), which no call writes; `director.answers` (§4.9j; *designed, not built*, TD-4179), which `prefs_kind` writes, one
    kind at a time, and nothing else but the person's hand, whose edit the home dates when it first reads it; `permissions`, which no call writes but the person's **Use here** (`setup_use`, above;
    *designed, not built*, TD-4000), one role at a time, so that the person goes on writing it by hand too; and
    `reach`, which `set_reach` writes too but the person may write by hand (§4.5b *The setting*): no call walks a
    person to every route (`ao connect cloudflare` is not built, TD-656). A hand
    edit of any key is read on the next tick, each key as written: a plain `on:` or `off:` is the key `on` or `off`,
    never YAML 1.1's boolean, so the switches below read as they are typed (TD-2739); and a call's write keeps a hand edit that parses, reading the file
    before it rewrites it; a file a hand left unparseable reads as empty to `set_settings` and `set_reach`, so
    their next write replaces it and the hand's keys are lost (the `setup_*` calls write nothing to such a file, §4.9g). A key a call writes, `reach` aside, and `permissions` with it, is changed
    through that call while the agent runs, so the two never cross.

  A node holds a replica the home sends it (*Nodes*, below), never a writer of its own. **The line it
  draws**: a *definition* — what a team, a repo, a host or a profile *is* — stays in its own file above
  and below this bullet; a *setting* is a value the person turns without redefining anything, and every
  such value lives here:

```yaml
usage_gate:                                   # §6 *Usage gate* — per account (its usage key, §4.2a; TD-1581), per window label as the adapter names it
  "claude-code:paul": {"5h": 30, week: {per_day: 10}}   # every profile on the account reads it: line 70% on the session window; 100 − 10 × days left on the weekly
  "claude-code:grind-api": {day: "$5", week: "$20"}     # a metered account's reserve is an amount (§4.2a): the window's 100; or "2M tok"
unattended_keep: 30                           # TD-3025 (the Settings page's field, TD-3026); §4.4 *An ended unattended record goes by how it ended* (TD-2868): minutes an unattended session that ended badly is kept, 5 to 1440, 30 when absent; a clean end is forgotten at once; set_settings and the Settings page's **keep ended sessions**
unattended_ok: {grok: {usage: 2026-12-22, limited: 2026-12-22}}   # TD-3522; §4.3 *Unattended work needs a usage reading and a limit*: per tool, what it may run unattended without, each with the day the person allowed it; absent, nothing
settle: {design-first: 5m}                    # §4.4 *A new entry settles before it is pickable* (TD-707): per Kind, how long a new ledger entry waits, holdable, before a lane may take it; a repo's .shiftlead.yml settle: wins key by key, and both lie over the built-in {design-first: 5m}, so a map that lists another Kind alone still settles design-first 5m; a Kind no layer lists settles 0; set_settings and the Settings page's field
spend:                                        # §4.4 *Spend per seat* (TD-818): what a turn with no cost of its own is weighed at; read by the seat pass, and by a metered account's (§4.2a, TD-4615), set by set_settings and the Settings page
  weights: {as_of: "2026-12-25",              # the date the defaults were taken from the API's list prices; shown beside them
            claude-fable: {input: 8, output: 40, cache_read: 0.2, cache_write: 16},
            claude-opus: {input: 4, output: 20, cache_read: 0.2, cache_write: 8},
            claude-sonnet: {input: 2, output: 10, cache_read: 0.1, cache_write: 4},
            claude-haiku: {input: 0.1, output: 0.5, cache_read: 0.01, cache_write: 0.2},
            claude-fable-5-1: {input: 10, output: 50, cache_read: 0.25, cache_write: 20},      # the older models, each at its own price
            claude-fable-5: {input: 10, output: 50, cache_read: 1, cache_write: 20},
            claude-opus-5: {input: 5, output: 25, cache_read: 0.5, cache_write: 10},
            claude-opus-4-8: {input: 5, output: 25, cache_read: 0.5, cache_write: 10},
            claude-opus-4-7: {input: 5, output: 25, cache_read: 0.5, cache_write: 10},
            claude-opus-4-6: {input: 5, output: 25, cache_read: 0.5, cache_write: 10},
            claude-opus-4-5: {input: 5, output: 25, cache_read: 0.5, cache_write: 10},
            claude-opus-4-1: {input: 15, output: 75, cache_read: 1.5, cache_write: 30},
            claude-opus-4: {input: 15, output: 75, cache_read: 1.5, cache_write: 30},
            claude-sonnet-5: {input: 2, output: 10, cache_read: 0.2, cache_write: 4},
            claude-sonnet-4-6: {input: 3, output: 15, cache_read: 0.3, cache_write: 6},
            claude-sonnet-4-5: {input: 3, output: 15, cache_read: 0.3, cache_write: 6},
            claude-sonnet-4: {input: 3, output: 15, cache_read: 0.3, cache_write: 6},
            claude-haiku-4-5: {input: 1, output: 5, cache_read: 0.1, cache_write: 2},
            gemini-3.1-pro: {input: 2, output: 12, cache_read: 0.2},
            gemini-3-pro: {input: 2, output: 12, cache_read: 0.2},
            gemini-3.8-flash: {input: 0.75, output: 3.75, cache_read: 0.075},
            gemini-3.7-flash: {input: 0.75, output: 3.75, cache_read: 0.075},
            gemini-3.6-flash: {input: 0.75, output: 3.75, cache_read: 0.075},
            gemini-3.5-flash: {input: 0.75, output: 3.75, cache_read: 0.075},
            gemini-3-flash: {input: 0.5, output: 3, cache_read: 0.05},
            gemini-3.5-flash-lite: {input: 0.3, output: 2.5, cache_read: 0.03},
            gemini-3.1-flash-lite: {input: 0.25, output: 1.5, cache_read: 0.025},
            gemini-2.5-pro: {input: 0.75, output: 3.75, cache_read: 0.075},
            gemini-2.5-flash: {input: 0.3, output: 2.5, cache_read: 0.03},
            gemini-2.5-flash-lite: {input: 0.1, output: 0.4, cache_read: 0.01},
            grok: {input: 2, output: 6, cache_read: 0.5},
            grok-4.7-build-fast: {input: 4, output: 12, cache_read: 1},
            grok-4.5: {input: 2, output: 6, cache_read: 0.3},
            grok-4.3: {input: 1.25, output: 2.5, cache_read: 0.2},
            grok-4.20: {input: 1.25, output: 2.5, cache_read: 0.2}}                     # $ per million tokens per kind, by model prefix (longest wins; a key ending in a version number is that version's alone); a model none matches is drawn unweighed
usage: {max_age: 1h}                          # §6 *A reading the gate can no longer trust* (read by the gate, set by set_settings, ao gate --max-age and the Settings page's field before the switch, the Tools page's head after it): past it the gate projects; `off` never. A key of its own: every key under usage_gate is an account's usage key, `<adapter>:<account>`
credits:                                      # §4.2b *A credit that refreshes each month* (TD-4633, *designed, not built*, TD-4662): per account, by its usage key, the day of the month its vendor's credit refreshes
  "claude-code:console": {day: 5}
teams:                                        # per team, by the name org.yml or a repo's teams: defines
  ao-grind:
    schedule: {start: reset, profile: grind, window: week}   # §6 *Schedule* (TD-133)
    until: "2026-09-26T06:00:00-06:00"        # §6 *Team stop time*: every member and seat stops here
    on_work: start                            # accepted and not read (TD-4749; TD-4759 removes the key)
    flow: build-review                        # §4.9c: which of the team's flows it runs now; absent, the first
    balance: {prs: 10, oldest: 2d, review: true}   # §6 *Balance*: over any of these the team's members take no new claim; absent, no rule
    size: {grinder-ao: 3}                     # §4.9 *A team's size* (TD-1149): sessions per member line, by its name:, over its count:; a line absent runs its count
    max: {grinder-ao: 6, techlead-ao-1: 3}    # §4.9 *Scaling with the work* (td-max, TD-1529): the most sessions a worker line or an asks seat runs, by its name: (the size the floor, drawn as a range, grinder-ao 3–6); absent, the default ceilings (a worker line's size + 2, a seat's 3, each its size + 2); `off` none for the team (written once for every team defined before td-max); past the size, extras written held and filled by §6 rules 3 and 14; refused on the manager, plain roles, seats on other triggers, pools and stageless lanes
permissions:                                  # TD-636, §4.9b *The director seat*: per role, the adapter's rule syntax; a deny wins
  grinder: {allow: ["Bash(pdm run test:*)", "Bash(gh pr view:*)"], deny: ["Bash(rm -rf:*)"]}
scale: {live: {kmaster: 30}}                 # TD-1529, §4.9 *The bounds*: per host, the most live sessions of every kind on it, past which no td-max extra starts and an idle extra seat is closed for a start that needs the room; absent, the machine's (half its memory at ~0.5 GB a session, capped at twice its cores); `scale.migrated: <date>`, home-owned, stamped by the one-time write of `max: off` for the teams defined before td-max, so it never runs twice; `scale.suites: {<host>: <n>}` (TD-2511, §6 *Suites at once*): per host, the most full test suites at a time, 1 or more; absent, the smaller of half the sessions' unit's memory limit over 3 GB and its cores over 4, never below one
sweep: {on: false, every: 7d, profile: grind}   # TD-1061, §4.9b *The sweep*: on, ao team start gives every team it starts a sweeper seat, one filled per repo, due once its board's Swept: stamp is `every` old (read each tick); profile from the next start, absent the role's precedence; a team's own sweeper seat wins
director: {level: conservative, groom: 7d, work: off, watch: 1h, delegate: [], merge_paths: docs, review: none, digest_at: "08:00"}    # TD-657, §4.9b *The director answers what is passed up to it*: conservative | extrapolate | liberal; groom every <duration> | off (how long after the director's last concluded groom pass the next is due, §6 rule 3 `groom`; printed by `ao prefs` and drawn by the Director card). TD-1910, §4.9b *The director works for the person* (`work` and `watch` built by TD-1934, `direct` by TD-1938, `decide` by TD-3131, the rest by TD-1936): work on | off (off, the default, answers only); watch every <duration>; delegate a list of merge | direct | decide (`decide` answers only what a board's own `Delegates:` line grants the director seat); merge_paths `docs` (each repo's own `[precheck-paths]` docs globs less `docs/design.md`, `docs/design/**`, `docs/briefs/**`, `docs/decisions/**`, `**/AGENTS.md`, `**/CLAUDE.md`, `**/GEMINI.md`, `docs/claude-memory/**` and the repo's `held:`, the default) or a list of globs, the host agent's bound on what `merge` may merge; review none | digest | each; digest_at a local time, read only under digest; `answers: [scope, style]` (§4.9j; *designed, not built*, TD-4179) the kinds of question the director answers by itself, of scope | risk | spending | style | permissions, none by default
repos:                                        # per registered checkout, by its directory name; `about: <line>` (TD-3634) is the person's description of a repo, over `about:` in its .shiftlead.yml, §4.9f *The accounts*
  shiftlead: {promote: {auto: false}, pull: true, sync: {auto: true}, director: {level: extrapolate}, sweep: on, explain: on}   # §6 *Promote*: the one switch a person flips (run and check stay in .shiftlead.yml); §6 *Pull*: the checkout follows origin, on when absent; §6 *Sync*: a mechanical sync PR merged at the home, on when absent; §4.9b *The sweep*: off leaves the repo out of the sweep switch, on when absent; `prompts: answers | recommends | off` (designed, not built, TD-4875), §4.9k *The seat's word, and the repo's setting*: `answers` when absent; `explain` (designed, not built, TD-4467), §4.9i *Turning it off*: off starts no explainer for the repo's questions, on when absent; `promote_at: 10` (designed, not built, TD-4814), §6 *A number of entries sets off a promote*: with `auto` on, how many completed entries ready to go live start a promote of the newest commit that passed, a whole number from 1 to 999, none when absent
personal: {repo: ~/personal}                  # TD-3500 (built by TD-3640): the private repo that keeps what is no project's, §4.9f *The Personal repo*; absent, there is none
setup: {on: true, apart: [permissions/builder]}   # §4.9g (TD-3503, designed, not built, TD-3999): whether this home shares the person's setup through their layer, and the items kept different here; absent, off
person:                                       # the person's own — nothing here reaches a policy, but `name`
  name: paul                                  # TD-4163 (designed, not built, TD-4410), §4.4d *Whose home it is*: who this home's person is on each repo's `People:` line; absent, the checkout's git user.name where the line lists it, else that line's one name, either given up where another home on another account has as good a claim; on a repo whose ledger names nobody, git's name as it is, never given up. `repos.<repo>.person` (the same) is the name on that repo alone, read there in place of this one
  open_in: vscode                             # the editor button, below
  file_link: {folder_first: true, wait: 1}    # what a file link sends (§4.6): the folder first, and how long before the file, 0–4 s; below
  answer_undo: 5                              # TD-3492, TD-3496: seconds an answer pressed on the Queue waits before it is sent, with Undo, 0–30; 0 sends at once; below
  doing_reminder: 5                           # TD-3526 (designed, not built, TD-3527): your prompts since a session's last `ao doing` before it is reminded, 0–50; 0 never; below
  terminal: {size: 13, face: "JetBrains Mono",   # goal 12: ligatures off regardless, monospace always the fallback
             copy_on_select: true,             # a selection in the Focus pane copies itself (§4.5a; default on)
             grid: [120, 40]}                  # columns and rows a new session's pinned window starts at (§4.6, TD-1919); written by a wide Focus's Fit to window; absent, 120 × 40
  inbox: {board_show: "next:10"}              # which board items the Inbox lists before they are due: next:<n> per repo | due | <n>d | all (drawn by the Inbox and the Repo page, picked on the Settings page's You)
  composer: folded                            # §4.5a *Focus composer* **the bar**: folded (the default) | open — whether Focus draws the composer as one bar under the terminal or open under it (TD-491)
  attach: {max: "256M"}                       # §4.4 *Attachment drop*: the most a Focus attachment may be, 1M to 4G (TD-473; built by TD-478); read by the attach RPC on each call
notify:                                       # §4.10 *Told on Telegram when nobody is looking*: read by the home's tick, and by the watch (§4.10 *When the home itself is down*)
  telegram: {on: false,                       # the one switch; absent or false, nothing is sent
             secrets: "samscrape/prd",        # the Doppler project/config holding TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID — a name, never a value; absent, ShiftLead keeps the two itself (TD-4702, designed, not built, TD-4720), §4.10 *Kept without Doppler*
             link: "http://kmaster:8765"}     # how the person's phone reaches the UI (§4.5b); the row's address is appended; absent, reach.url
  push: {on: true,                            # §4.10 *Told on the home-screen app too* (TD-1302): off stops every device's push and keeps the subscriptions; absent, on
         telegram: both,                      # both (default) | fallback — Telegram sends a row only when no device took it; gone with TD-4880 (designed, not built), when every home does the second
         secrets: "samscrape/prd"}            # the Doppler project/config holding VAPID_PRIVATE_KEY; absent, telegram.secrets (once TD-4720 is built, the place push.json records: ShiftLead's own key, or the config a home was already sending from). The devices are ~/.shiftlead/push.json, never here
  daily: "08:00"                              # §4.10 *The day's summary* (TD-4871; designed, not built, TD-4881): when the one summary is sent, the home's local time; off sends none; absent, 08:00
reach:                                        # §4.5b *The setting*: the person's route to the UI's route port; written by `ao connect` (`set_reach`; `set_settings` refuses the key) or by hand in this file, absent until then
  route: tailscale                            # tailscale | cloudflare (TD-656, built when asked)
  url: "https://kmaster.tail1234.ts.net"      # what a phone opens
  allow: ["paul@example.com"]                 # the logins the route port lets in: Tailscale-User-Login, or the Access token's email; compared without case; empty lets nobody in
  # team: myteam                              # cloudflare only: <team>.cloudflareaccess.com, whose certs sign the token
  # aud: "4f1c…"                              # cloudflare only: the Access application's audience tag
```

  `spend.weights` holds the API's list prices of 2026-12-25 as its default, a key per model family Claude Code reports, at its current model's price, and one per older model whose price differs; and, for Gemini CLI, a key per model id its families stand for, that is each id Google serves or routes to another model (Google's prices, read 2026-12-23; Claude's were read 2026-12-21); and, for Grok Build, a `grok` family key at Grok 4.7's price with a key for each model priced otherwise (xAI's prices, read 2026-12-25) — the values above, the design's own, `as_of` the date they were taken (a newer list price, or a new model's, is put right here and in the code by a pull request that moves `as_of`; the person's own price is a settings change and replaces its key's), a key matched as a prefix, the longest first, where **a key that ends in a version number is that version's alone**, its dated ids included (`claude-opus-5` is not `claude-opus-5-6`'s), so a family's price, the shipped one or the person's, covers its current models and any newer one no key names, `cache_write` at twice `input` (the one-hour write a Claude Code session makes, §4.2a) and Haiku's `cache_read` at a tenth of its input; Haiku's dearer rate past a 100k prompt is not modelled, so its figure there reads low; a Gemini key has no `cache_write` (the adapter reports none), a Gemini id carries its version before its family so no key covers a whole family and a model none names is drawn unweighed (so are Gemma 4, which Google serves on a free tier only, and `gemini-4-carbon`, `gemini-4-neon`, `gemini-4-hydrogen` and `gemini-helium`, which Google prices and no Gemini CLI release read, up to 0.76's nightly, offers: none is in a family either); `gemini-3.1-pro`'s and `gemini-3-pro`'s rate is 3.1 Pro's lower tier (prompts of 200k tokens or less), so a figure past that reads low; `gemini-3-pro`, `gemini-2.5-pro`, `gemini-2.5-flash`, `gemini-3.7-flash` and `gemini-3.5-flash` are priced at the model Google now routes each to (3.1 Pro, 3.8 Flash, 3.5 Flash-Lite, 3.8 Flash, 3.6 Flash); the 3.8 and 3.6 Flash prices are those of the last days of 2026, which Google doubles on 2027-01-01; a Grok turn is weighed only where the tool put no cost on it (§4.3 *What the log gives*), at xAI's rate for prompts under 200k tokens, which doubles past that (Fast's by half as much again), so such a figure reads low; a Grok key has no `cache_write` (xAI names no write price); `grok-4.7-build-fast` is Grok 4.7 Fast's id as the tool lists it; the person's own values replace them whole per key, and a key with a kind missing weighs that kind at its `input`, the safe side, as `prices:` does (§4.2a). On a subscription the figure is *API-equivalent* (§4.4 *Spend per seat*); on a metered login with no prices of its own it is what its account is charged, and counts towards the amount it pauses at (§4.2a *What a metered turn costs*; *designed, not built*, TD-4615), so where a rate above reads low the amount is passed by that much. A weight changed applies from then on: what was already counted at a price does not move, in the seat ledger or an account's. In an account's, tokens whose model had no price are counted at the new one once it has a row (§4.2a; *designed, not built*, TD-4615); the seat ledger's stay unweighed.
  `usage_gate:` is keyed by **account**, the usage key `<adapter>:<account>` the reading is kept under (§4.2a, §6 *A reserve is the account's*, TD-1581), never by profile. A metered account's reserve is an amount per window (§6 *Usage gate*) — `"claude-code:grind-api": {day: "$5", week: "$20"}` or `{day: "2M tok"}` — read against the account's spend (§4.2a), where a subscription account's is a percent; the unit says which, and one that does not fit the account's billing is refused, naming it. An account absent under `usage_gate:` has no line on any window; a team absent under `teams:` has no schedule and no stop time; a repo absent under `repos:` promotes by hand, is pulled (§6 *Pull*: `pull: false` is the opt-out), and has its mechanical sync PRs merged at the home (§6 *Sync*: `sync: {auto: false}` is the opt-out).
  **A `reserve` under a team is not read** (§6 *A team has no reserve of its own*, TD-2544; *designed, not built*, TD-4293): a file that still
  holds one works as if it did not, the host agent's `settings` read names it (`migrate`, as it names a `ui.yml`), and
  `ao settings`, the Settings page and the Sessions page's teams line say *migrate: teams.<team>.reserve is no longer
  read — a team has no reserve of its own; take the line out of settings.yml*, until the person does. Each of the three
  draws every line of `migrate`, each in the line's own words, so a leftover `reserve` is never told as a `ui.yml`, and
  a file with both is told of both. Nothing else takes the key out, but for the
  cut-over's move, which writes a team without it, and `set_settings` refuses one sent to it as a key it does not know.
  **A team after the cut-over** (§4.9d, TD-1153): written by the team page's own
  calls (below), and read by the stage pass, the team page and `ao team`, `teams.<team>` is the whole of a switched
  team, and gains `repo` (a registered checkout's name),
  `host`, `logins` (logins as `<tool>:<name>` in the order they are tried, §4.2b), `at_once` (the most sessions per stage,
  by stage key; absent, 1), `most` (the most stage and audit sessions for the team; absent, no team limit)
  and `label` (what the person reads in place of the name), and `approvals` (which work comes to the person at an
  approval step, by stage key: `every`, `far-reaching` or `never`; absent, as the flow says; §4.9h *The team's setting*;
  *designed, not built*, TD-4109);
  `stand_ins` maps a model a flow names to the model the team runs in its place (absent, the flow's own; §4.9d *A team may run
  another model in place of one its flow names*; *designed, not built*, TD-4451);
  `flow` names the one format-3 flow the team runs, by its name (§4.9c has no flow id); `schedule` names a
  `login:` of the list, as `<tool>:<name>`, where it named a `profile:`; `balance` keeps `prs` and `oldest` and loses `review`; `size`, `max` and `on_work` go (a started team takes
  work as it appears, §4.9d *When it runs*).
  **`builtins.<set>`** holds a built-in set — `label`, `models` (a model under `tech-lead`, `prompts`,
  `board-answers`, `unheld-pull-requests`, `sweeper`, and `explainer`) and `logins` in order — and `repos.<repo>.builtins` names the
  set a repo uses, `default` where absent; `builtins.default` always exists (§4.9d *The built-in seats and
  their page*). They are written by the Built-in seats page's own calls and, for `builtins.default`, by a new
  home's first start where it writes the file whole (§4.9e *A new home, and one of the old shape*); absent,
  `default` reads as the package's models and an empty list. `cut_over: <date>`, at the top of the file, is
  written once, by a new home's first start (an older home's was written by the switch-over, §4.9e), and gates
  the team page's writes. **`sweep:` after the cut-over** keeps `on`, `every` and each
  repo's `repos.<repo>.sweep` switch; **`profile` goes**, the sweeper being a built-in seat that runs
  on the model and a login of the built-in set its repo uses. Whether a team is
  started is not here: it is a mark on the home's `host` record, with when and by whom it was stopped, a
  flow switch under way (§4.9d *When it runs*), and, for a team on a node, `node_cannot_run: {model, logins, flow,
  at}`, the node's word that no login of the list offers a model, drawn by the page and read by no launch, removed by
  a launch the node takes on that model, left unread while the list, the flow or the flow's ask for that model
  differs from what it names, and read again once they are put back, and left unread by a later report of the
  node's in which a login of the list offers the model (§4.9d *A team on a node*, TD-2582, TD-2621);
  beside the teams, under `builtins`, each set's `node_cannot_run: {<seat>: {<node>: {model, logins, at}}}`, a node's
  word that no login of the set's list offers that seat's model, drawn by the page and read by no launch, removed by
  a launch the node takes on that model, left unread while the list or the seat's model differs from what it names,
  and read again once they are put back, and left unread by a later report of the node's in which a login of the
  list offers the model (§4.9d *Where a seat's session launches*, TD-2275, TD-2582, TD-2621). All but the running settings are written by the team page's own calls
  (`team_new`, `team_delete`, `team_switch`, `team_set`), never by `set_settings`.
  **Nodes** (§4.4a *Settings, replicated*): the home sends the whole file to every node whose link
  is up after each write, and to a node on its `hello`; the node writes its replica and its gate
  reads that, offline included — *policies that stop run on the node, from its replica* — so the
  last settings a node was sent stay in force until its next dial; `set_settings` at a node is
  forwarded while the link is up and refused offline in the words the home-owned edits use.
  **`ui.yml` is retired**: its one key, `open_in:`, lives under `person:`; a `ui.yml` still on disk
  is not read: the agent's `settings` read names it (`migrate`), and the Sessions page's teams line and the
  Settings page say *migrate: ui.yml is no longer read*. The UI reads
  `person:` through that read, at most every five seconds, before it serves a request, and keeps the
  last answer when a read fails. What `person.open_in` takes is what `ui.yml` took, the editor button of the card and of the
  Focus Session card, the Commands page's *edit yml* (designed, not built: §4.5 screen 5), the Settings page's **Open file**, the Focus pane's file link and the Session
  card's recent files (§4.6 *A path in the pane is a link*: the same template with the file's path, served to the page as `editor.file`):
  - **`vscode`** — the default, and what a missing file means:
    `vscode://vscode-remote/ssh-remote+{remote}{path}?windowId=_blank` and, where the UI runs on
    the machine the person sits at, `vscode://file{path}?windowId=_blank`. The file form is each
    without `?windowId=_blank` and with `:line` after the path (§4.6; TD-524), and a file link sends the
    folder form before it, as `person.file_link` says (§4.6; TD-532, TD-536).
  - **`cursor`** — **no preset**. A preset's form must be confirmed against the editor's own
    documentation before it ships; Cursor's (`cursor.com/docs/reference/deeplinks`) documents
    only its `cursor://anysphere.cursor-deeplink/…` prompt, command and rule links, not a form
    that opens a folder, and community write-ups are not the editor's documentation. `open_in:
    cursor` is refused and named like any bad value; a Cursor user writes the form as a template,
    `{label: Cursor, url: "cursor://vscode-remote/ssh-remote+{remote}{path}?windowId=_blank"}`,
    which is theirs to trust.
  - **`{label: "…", url: "…", file: "…"}`** — a template of the person's own, which is how any other editor
    is reached (Zed, a JetBrains Gateway link: their remote forms are not the same shape, so they
    are not presets). `file` is optional (TD-536): the file link's own form, for an editor whose file
    link is not its folder link with `:{line}` after it; absent, the file form is `url` filled, as below.
    It takes the same three words, must be `scheme://…` under the same refusals, and `{path}` in it is
    the file; a `file` without `{path}` names no file, so it links none, as a `url` without one does.
  - **`none`** — removes the button everywhere.

  A template takes `{path}` (percent-encoded), `{line}` and `{remote}`, the host's `vscode_host`
  — `{line}` is the file form's (the printed line, else `1`; TD-524), and **a folder form drops it with the one
  `:` before it**, so `zed://ssh/{remote}{path}:{line}` opens the directory as `zed://ssh/host/dir` from the
  editor button, *edit yml* (not built) and Settings' **Open file** (TD-528: filling `1` would hand the handler a
  *file*, and refusing the template would take the button from the one person who wrote a file link);
  the Settings page's note under *url* names the three —
  from `hosts.yml` — an ssh alias in the person's own `~/.ssh/config`, whatever editor reads it;
  with no `{remote}` in it, a template is used as it stands on every host. **`person.file_link`** is what
  a file link sends, whatever the editor (§4.6 *A path in the pane is a link*; TD-536): **`folder_first`**,
  on when absent — the session's folder link goes first, so the file lands in the worktree's window;
  off, the file form alone, into the window holding its folder or else the last-used one — and
  **`wait`**, the seconds between the two, `1` when absent, `0` to `4` (the browser's activation window
  is five; a value outside is refused by `set_settings` as a terminal size outside its bounds is, and
  the file read keeps the default). The Settings page's **You** card draws both under the editor pick
  (§4.5a *Settings page: You, file link*). **`person.answer_undo`** (TD-3492, built by TD-3496) is how
  many seconds an answer pressed on the Queue or a card's page is held before it is sent (§4.5 screen 12 *After an
  answer*): a whole number from `0` to `30`, `5` when absent, `0` for no hold and no **Undo**; a value outside, or
  not whole, is refused by `set_settings`, and the file read keeps the default, as for `wait`. It is a key of `person`
  itself, beside `open_in`, not one inside a table. **`person.doing_reminder`** (TD-3526, *designed, not built*, TD-3527) is how many of the
  person's prompts an attended session takes with no new `ao doing` before it is reminded (§4.8 *A person's session says
  its topic*): a whole number from `0` to `50`, `5` when absent, `0` for never, refused and defaulted as `answer_undo` is.
  The host the pane is on reads it, a node from its replica, at each prompt, so a change needs no restart. A command is not a setting: the page sends URLs and runs
  nothing (§4.6). **A template must be
  `scheme://…`, and `javascript`, `data`, `vbscript` and `file` are refused as schemes** — the
  scheme being the part before `://`, parsed, never a substring (`vscode://file…` is scheme
  `vscode`). One that does not parse, or is refused, is named on the page when it is served and
  the default button is drawn: a pasted bad line must not become a link that runs. The label is
  text the person wrote, escaped. Nothing under `person:` reaches a policy: the gate and the tick
  read the file by key and never this one.
- Repos: **ShiftLead's own roster**, `repos.txt` under the home (one main-checkout path per line, `#`
  comments), read first; **agent-cadence's `~/.config/agent-cadence/repos.txt` is imported** into the
  reading when it exists, so a host that runs the cadence lists both and one without it lists what
  ShiftLead was given. The import is the default home's alone (`~/.shiftlead`, or a link to it): any other
  `SHIFTLEAD_HOME`, a scratch home or a test's, reads its own roster only, and so never reads, pulls or promotes the
  machine's real checkouts unasked (`hosts.default_repos_import`, TD-298). The roster is a list of what to serve, not
  a dependency: what a served repo requires of agent-cadence is *The seams*, below; `hosts.yml`'s `repos_registry` names one file in place of both
  ([ADR 2026-10-12](../decisions/2026-10-12-ledgerboard-dev-cadence-shiftlead.md), *Its own roster*; TD-584, built by TD-590). A repo is
  registered with `ao repo add` (§4.7, TD-1010), which offers agent-cadence's adoption as a PR for a repo
  without it, and a registered repo that lacks what *The seams*, below, require is unserved until it has
  it ([ADR 2026-10-25](../decisions/2026-10-25-shiftlead-requires-dev-cadence.md), TD-1009). The Personal repo is the
  exception: `personal_set` puts its checkout on the roster itself, and it is asked for no seam (§4.9f *The Personal
  repo*). Directories that are not
  repos are not registered anywhere: New session takes a path, and the host agent remembers recent
  ones per host in `~/.shiftlead/recent_dirs`, and the login the person last started a session on, per tool, in
  `~/.shiftlead/last_login` (§4.9e *The launch on a login*).
- The person's saved prompts: `~/.shiftlead/prompts/*.md` on the home (`$SHIFTLEAD_HOME/prompts/`), one prompt a file, written in the person's
  editor and read by the home on each ask (§4.5 *Saved prompts*, TD-3247, built by TD-3248). ShiftLead
  writes nothing there but the two prompts it makes with the folder where there is none, **+ New**'s empty file, and,
  on the person's press alone, a default prompt's new version or a default they do not have (§4.5 *An update is offered,
  never made*, TD-3382; *designed, not built*, TD-3876). ShiftLead keeps no history of the folder; a person who wants one keeps it in git, or shares their setup (§4.9g), which writes here what another machine changed (*designed, not built*, TD-3999).
- Per repo: `.shiftlead.yml` (checked in). A repo's `.agentorc.yml`, its name while the project was
  `agentorc`, is read by nothing; `ao org check` names a registered checkout that holds only it (TD-553):

```yaml
unattended:                           # read by nothing yet (below)
  workers: 3
  brief: ~/.tdgrind/{name}-prompt.md
  window: {weekday: "20:00-06:00", weekend: all}
  # no usage gate here: its reserves are the person's, per account, in settings.yml (TD-100, TD-1581)
  wrapup_minutes: 15
  creds_min_hours: 0.25
roles:                                # §4.8 presets; every key optional, built-ins apply otherwise; `guide:` (§4.8 *A brief carries its role's guide*, TD-3588) is builder, reviewer, designer, auditor or session
  grinder: {brief: docs/briefs/grinder.md, lane: free-pick, profile: grind,   # profile: §4.9
            review: {reader: techlead}}   # §4.9b *The reader*: its PRs wait for the techlead; `held:` defaults to every PR
  hunter: {brief: docs/briefs/hunter.md, icon: search}   # icon: §4.8, one name from the fixed set
  manager: {brief: docs/briefs/manager.md, grants: [control]}
  techlead: {primer: docs/briefs/techlead-context.md}   # §4.9d: the built-in tech lead's first read (TD-2522's build)
  # no prompts: here — a role carries none (§4.8); saved prompts are files in ~/.shiftlead/prompts/ (§4.5, TD-3247)
controllers: [manager-ao-1]           # §4.8: who may act on a session started here (a preset may
                                      # override it with its own `controllers:`); omitted = nobody
# ledger:                             # unset: docs/ledger where that is a directory, else docs/technical_debt.md (§4.4 *Either layout*) — what a TD-NNN reference resolves to: a ledger in ledgerboard format (*The seams*)
board: docs/user_attention.md         # the person's board (*The seams*); unset: docs/user_attention.md, else docs/user_attention/; missing: a warning, the Inbox the channel
# worktree_setup: scripts/hydrate_worktree.sh   # run in every new worktree (*The seams*); unset, the default is
                                      # `hydrate_command`'s: a pinned repo's pinned tree's, else the checkout's own
                                      # executable copy. Set it only to a command the checkout holds: in a pinned
                                      # repo with no copy, this line as written fails every create
# worktree_disposable: [frontend/build]   # ignored paths a build or an install makes again, which a finished worktree
                                      # may be removed with (*The seams*; designed, not built, TD-3783)
held: ["src/sessionorc/**"]           # §4.9c: the paths a review stage holds (the `build` flow holds nothing), a repo's protected tests among them (*Protected tests*)

about: Runs and watches coding-agent sessions   # what this repo is, in a line, for the seats that work across repos; one
                                      # line of text, cut at 300 characters; the person's `repos.<repo>.about` in
                                      # settings.yml wins (§4.9f *The accounts*)
settle: {design-first: 10m}           # §4.4 *A new entry settles*: wins over settings.yml's settle:, key by key
                                      # this repo's own flows and roles are directories in .shiftlead/, not keys (§4.9c)
flows:                                # §4.9c *A repo sets a built-in flow's audits without copying it* (TD-3160):
  design-wise:                        # a built-in flow; a team running it runs it with these, read at origin's default branch
    audits: {docs-audit: {touching: [src/**, docs/**]}}   # `every:`, `touching:`, `fixes:`, `coverage:` and `size:` (and `mutation:`, designed, TD-3918), each replacing the flow's whole
teams:                                # §4.9: the repo's own teams, aggregated into the org; org.yml wins a name
  grind: {flows: [build], manager: {role: manager, name: manager}, members: [{role: grinder, count: 2, name: grinder}]}
ready_when: [tree_clean, branch_pushed, pr_merged, no_subagents, ledger_touched]   # read by nothing yet
commands:                             # `test` and `lint` fill the briefs' {test} and {lint} (*The seams*); the rest the Commands page's (read by nothing yet)
  test: pdm run test
  lint: pdm run lint
  cluster: ./scripts/cluster-status.sh
promote:                              # §6 *Promote*: how a merge to `main` becomes the live copy
  run: scripts/promote.sh             # makes the tree it is started in live; run at the home
  check: scripts/live_sha.sh          # prints the commit that is live now, or fails saying why
  smoke: scripts/smoke.sh             # optional: exits 0 when what is live works; run after check reads the commit
                                      # or, where only the person can deploy, `typed` in place of `run` and `smoke`
                                      # (`promote.typed`, below; designed, not built, TD-4725)
```

  **Read by nothing yet** (TD-149): `unattended:` (once the New session switch's precondition; the Role pick that replaced it does not check it, §4.5
  screen 3; its `window` and `wrapup_minutes` set nothing: the run window is not built, §6 and §7, and a stop time is a
  team's `settings.yml` `teams.<team>.until` or a session's `ao until`, §6 *Team stop time*), `ready_when:` (§4.2's
  checks, which are fixed today and not chosen per repo) and the names of `commands:` other than
  `test` and `lint` (the Commands page, §4.5 screen 5, phase 4) are accepted and checked, so a file
  written ahead of its feature does not break `ao new`, and nothing acts on them until that feature
  is built. **Not keys**: `adapter:` and
  `worktrees:` are refused, the error naming where each is decided — the adapter per session and per
  profile, and a session's worktree always `<repo>/.claude/worktrees/<name>` (the host agent creates it
  there, and no key of this file moves it). **`anchor:`** is retired (§4.9b *No anchor seat*): `anchor: false` is read and passed over, any other value refused as retired, since no seat runs in a main checkout (§9 invariant 2).

  **`flows:`** is checked with the flow it sets, not as this file loads: a wrong one is a problem of that flow, whose team
  keeps its last good copy, and never stops a launch (§4.9c). A live copy older than
  TD-3177 does not know the key and refuses the whole file, so a repo writes it only once the live copy carries that. An
  audit's `every:` is among the keys a repo may set, `never` turning the audit off (TD-3644). A block there that writes
  `name:` adds an audit of the repo's own, its `brief:` a path in the repo (§4.9c *A repo adds an
  audit of its own to a built-in flow*). With no `hands-on:` under it, that flow reads the `design-wise:` block
  (*designed, not built*, TD-4286).

  **`about:`** (TD-3634) is a string, read as one line and cut at 300 characters; any other value is refused by name. Unset or empty, the README's first
  paragraph stands in (§4.9f *The accounts*). A live copy older than TD-3634 does not know the key and refuses the whole
  file, so a repo writes it only once the live copy that serves it carries that build, on its node as well as on the home.

  **`promote.each_home`** (read from TD-3958; acted on from TD-3971) is `true` or `false`, any other
  value refused by name. `true` says that `run` installs a copy of the home it runs on, so with several homes on the repo
  each promotes its own; absent or `false`, the live copy is one for all of them and one home promotes it (§4.4c *Work that
  belongs to no team*). With one home it changes nothing. A live copy older than TD-3958 does not know the key and refuses
  the whole file, so a repo writes it only once the live copy of every home that has the repo
  registered carries that build. This repo's is `true`, set by TD-3971.

  **`promote.typed`** (*designed, not built*, TD-4725) is the command the person types to deploy, in place of `run`, for
  a deploy the home cannot start: one that wants the person's own sign-in, or `sudo`. The home shows it and never runs
  it (§6 *A deploy only the person can run*).

  ```yaml
  promote:
    typed: ./deploy.sh                # shown, never run
    where: on your laptop, in the checkout   # optional; absent, the checkout's path on the home
    check: scripts/live_sha.sh        # as ever: run by the home, prints the commit that is live
    paths: [workers-api/**]           # optional; absent, every change is one that waits
  ```

  A repo with more than one live part names each, and then has none of those keys beside `parts`:

  ```yaml
  promote:
    parts:
      worker: {typed: npx wrangler deploy, check: scripts/live_worker.sh, paths: [workers-api/**]}
      site: {typed: ./deploy_site.sh, check: scripts/live_site.sh, paths: [frontend/**]}
  ```

  A library that is released, not deployed, says so with `what`:

  ```yaml
  promote:
    what: release                     # optional: `live` (absent) or `release`, which changes the words alone
    typed: ./release.sh
    check: git fetch -q --tags origin && git rev-list -n1 "$(git describe --tags --abbrev=0 --match 'v*' origin/main)"
  ```

  - **`typed`** and **`check`** are required, in the block or in each part. `typed` is one line of at most 300
    characters with no control character, since it is copied into a terminal; a longer deploy is a script the line
    names. `where` is one line of at most 80.
  - **`check`** has nobody at a terminal, so it reads what is live without the person's sign-in. One that cannot says
    why on stderr, and the line shows that. The home fetches main and no tags, so a release's `check` fetches them
    itself.
  - **`paths`** is a list of globs in `held:`'s form: a change waits for a part when it touches one of them. Each of two
    or more parts must have it (`["**"]` is every change). It names all the part is built from, a shared folder under
    each part that uses it: a change that no part's `paths` match never waits, and reads as live at once (§6).
  - **A part's name** is 1 to 20 of `a-z`, `0-9` and `-`. A block has at most eight parts, since their checks run one
    after another in the pass that reads every repo.
  - **`each_home`** stands beside `typed` or `parts` and means what it does beside `run`: with it each home has a copy
    of its own and draws its own line, and without it the home that does the repo's shared work alone draws one.
  - **Refused by name**, and the repo then has no promote: `typed` or `parts` beside `run` or `smoke`; `typed`, `where`,
    `check`, `paths` or `what` beside `parts`; `run`, `smoke` or `each_home` in a part; `where`, `paths` or `what`
    beside `run`; an empty `parts`; a value of any other form.
  - A live copy older than TD-4725 refuses the whole file over these keys, so a repo writes them only once the live copy
    of every host that has it registered, a node's too, carries that build.
  - A repo that turns from `run` to `typed` takes the `Live ref:` line off its ledger in the same pull request (§6 *A
    deploy only the person can run*).

  **Which code host a repo is on** is no key of this file: it is agent-cadence's `forge`, in `docs/cadence.toml` or the
  machine's agent-cadence file (§4.10 *Which code host a repo is on*; *designed, not built*, TD-4114). The same word picks how its pull requests are read (§4.4
  *Which code hosts are read*; *designed, not built*, TD-4463), and the sign-in is the host's own tool's, never a key here.

  **`promote:`** (`run` and `check`, both required, but for a block with `typed`, above; `smoke` optional; `auto`
  refused as `settings.yml`'s) is the repo's own
  answer to *how does `main` become what is running*, and nothing in shiftlead names pip, a venv,
  systemd, skaffold or wrangler: this repo's `run` is the pip pair of `docs/promote.md` and its `check`
  prints the installed build's commit (`sessionorc.build.info()`); samscrape's would be its
  skaffold run and the deployed image's tag; contractmatch's a wrangler deploy and the deployment's
  commit; agent-cadence's its sync. Both are commands run **at the home** (§6
  *Promote* says when), `check` in the checkout and `run` in the tree it is to make live: a
  detached worktree at the commit, for a promote (main's head) and a rollback alike (§6 *A rollback*,
  *How it reaches `run`*; TD-2314). So **`run` makes live the tree it is started in**, names no path to
  the checkout, and finds the checkout in `SHIFTLEAD_PROMOTE_ROOT` when it needs what no commit
  holds. It is judged by what `check` says
  afterwards, never by its exit code; `check` prints one full commit on stdout and exits 0, or
  exits non-zero with the reason on stderr (*not deployed*, *no cluster*), which the row shows as
  *live: unknown — <reason>*. **`smoke`** (TD-804) is run once `check` reads the new commit, in the
  tree `run` was started in, and judged by its exit code. 0 means what is live works, and 75 that the smoke cannot judge it (a failure standing, nothing
  rolled back; TD-2513, TD-2918). Any other failure puts
  back what was live before, never after a rollback (§6 *The smoke*): this repo's loads the pages
  and reads `ao`, and samscrape's would hit the deployed service. A block without one concludes on
  `check` alone. `auto` lives in `settings.yml` (`repos.<repo>.promote.auto`, the Settings page's switch) and is `false` when absent: the row offers a press. So does the number of entries that sets one off, `repos.<repo>.promote_at` (TD-4809; *designed, not built*, TD-4814), refused in this block as `auto` is. It is a key beside `promote` and not in it, since a write lays each key of a repo down whole, so the switch and the number never overwrite each other. A repo with no
  block has no promote, no row and no `ao promote`; nor has one whose agents run in a sandbox node (§4.4a *A sandbox
  node*; *designed, not built*, TD-3886). It is read **by the host agent**
  (`sessionorc.promote`, the key alone, from main's head of each checkout in the home's registry —
  `git show origin/main:.shiftlead.yml`, never the checkout's file, TD-2314 — `smoke:` from the
  run's tree when a run starts, §6 *The smoke* — the agent
  resolves no role and no brief), because a policy that acts needs its declaration where the policy
  runs; the seams below and `held:` are read there for the same reason, and the rest of the file through `repoconfig`
  alone, by the clients and by the `shiftlead.home_calls` code the host agent runs (*Who reads them*, below).
  `ledger:` travels on the record as well, because it is a session's.

  **The seams** ([ADR 2026-10-25](../decisions/2026-10-25-shiftlead-requires-dev-cadence.md), *Decision* 2–6, superseding [ADR 2026-10-12](../decisions/2026-10-12-ledgerboard-dev-cadence-shiftlead.md)'s *What ShiftLead requires of a repo, and what it only uses*; TD-584, TD-1009).
  ShiftLead **requires agent-cadence** in every repo it serves, and agent-cadence stays usable alone: the
  dependency runs one way. Of a repo it requires the three things it cannot supply itself, each read
  through agent-cadence:
  - **agent-cadence's tree** — today the synced files and their lock, `docs/cadence-sync.lock`, whose
    `files_commit` is at or after the oldest agent-cadence commit this build reads (*Which agent-cadence*,
    below); under dev-cadence TD-129, the pin in `docs/cadence.toml`, resolved (*How the readers find
    agent-cadence*, below);
  - **the gate**, agent-cadence's `check_cadence.py` (*The gate is no key*, below);
  - **the ledger**, in ledgerboard format at `ledger:` — a file, or a v2 directory of one file per entry
    (§4.4 *Either layout*; default `docs/ledger` where that is a directory, else `docs/technical_debt.md`) — the format
    `ShiftLead/ledgerboard`'s `SPEC.md` defines and its package reads — the one parser,
    vendored as `src/sessionorc/ledgerboard/` (TD-1415) at the release the pinned tree's
    `scripts/ledgerboard/` names, which each file's first line says (§8 *Which side a thing lives on*).

  **agent-cadence's own repo is its source**, not a consumer: a checkout whose root holds `files/` and `sync.sh` or, once
  `sync.sh` retires, `launcher/INTERFACE` (TD-1024) carries no lock and is at its own head, so its tree is itself (no lock, no `OLDEST` check)
  and its gate is its own `files/scripts/check_cadence.py --pr {pr} --json`; every rule below that
  counts registered repos' locks (*Which agent-cadence*'s raise, TD-1016's) passes over it. **In the
  source every agent-cadence path a reader names is under `files/`** — `files/docs/cadence.md`,
  `files/scripts/check_cadence.py`, `ledger.py`, `cadence_changes.py`, `ledgerboard.py`,
  `cadence_layer.py` — and every copy-era reader (the slots, the ledgerboard header,
  the layer listing) and the resolver prefix it there, as §4.4's id counter reads
  `files/scripts/ledger_next_id.py`.

  A registered repo that lacks any of the three is **unserved** (TD-1011): the Repo page and `ao doctor`
  say which, each in its fixed words with its cure, the page and `ao doctor` sharing them:
  *unserved: no agent-cadence (no pin in docs/cadence.toml, no docs/cadence-sync.lock) — `ao repo add <path>
  --adopt`*, *unserved: agent-cadence's lock does not parse — <the reader's reason> — `ao repo add <path>
  --adopt`*, *unserved: agent-cadence's pin does not parse — <the launcher's reason> — `ao repo add <path>
  --adopt`*, *unserved: agent-cadence's pin does not resolve — <the launcher's reason>* (a pin needing a newer
  launcher interface reads *it needs launcher interface <n>, this build carries <m> — a newer ShiftLead*),
  *unserved: no gate (no scripts/check_cadence.py) — `ao repo add <path> --adopt`*, *unserved: no gate (no
  check_cadence.py in the pinned tree) — bump the pin*, *unserved: no ledger at
  <ledger> — `ao repo add <path> --adopt`*, *unserved: the ledger at
  <ledger> does not parse — <the reader's reason>* (no adopt cures it; `<ledger>` the resolved path, §4.4
  *Either layout*), *unserved:
  agent-cadence at <commit> is older than this build reads (<oldest>) — sync it*, *unserved: the ledger is a
  directory and agent-cadence at <commit> predates its v2 reader (b9236c8) — sync it* (a pinned repo's: *— bump
  the pin*; the seams' ledger state `predates`, and `ao td reserve` refuses in the same words) (`sync.sh`; for a pinned
  repo, whose pin's `ref` is the commit, *— bump the pin*, a bump PR); where an adoption PR is open (the repo's PR reading's open PR whose
  head is `cadence-adopt`, §4.4), its cure reads *adoption PR #n open* — and the home runs nothing of it but its readings (the repo facts, §4.4: the seams that name the lack,
  the PRs that show an adoption PR) and **the two passes that make it served**:
  *Pull* (§6), which fast-forwards the checkout once an adoption or a sync has merged, and, for a repo
  whose one lack is an older tree, *Sync* (§6), whose gate is there. No gate run of any other PR, no
  promote, no lane, no write-back, no settle — though its reading's waits are marked, since a wait needs no clock (§4.4
  *What a wait does*), so a gated entry is counted waiting on every page. `ao team start` refuses a team of an unserved repo,
  naming the lack (§4.7 *Teams*); on a switched home so do **Start** and the schedule's start at a reset, though
  **+ New team** makes the team and says the lack (§4.9d *A team whose repo is unserved is not started*, TD-2671).
  A team already running there is not stopped (a stop is the person's): its lanes read
  empty, `ao repo`'s first line and each member's lane note say *unserved: <the lack>* (§4.7 `ao repo`,
  `--json` `serve` on the repo), so each declares out of
  work as on any empty lane, and the person gets one `system` note when a served repo turns unserved,
  *<repo> is unserved: <the lack> — team <t> has no lane until it is cured* (a started switched team: its stage
  pass starts no session of it, audits included, and runs no gate of its records at merge; its built-in seats
  are filled only to answer a session of it that is finishing, never its sweeper and no tagging; and its note
  ends *starts no work until it is cured*, §4.9d). A plain session in its directory starts
  as in any directory (New session takes a path). A repo whose agents run in a sandbox node has three lacks more, a pin whose
  source is not the one its entry names, a deploy script the merge check would run on the home, and a git setting that could run the repo's code there (§4.4a *A sandbox node*, which
  has their words; *designed, not built*, TD-3886). No reader degrades silently and no slot has a
  sentence for agent-cadence's absence. An external tracker is mapped *into* the ledger by an importer,
  never read in its place. What the code itself lacks (lint rules, a precheck, tests) leaves no repo unserved and is
  said apart (§4.7 *The state of a repo's code*; *designed, not built*, TD-3993). The rest are keys of this file, each with a default:
  - **`board:`** — the person's board, relative to the repo. Unset, it has two defaults, agent-cadence's seeds:
    the file `docs/user_attention.md` (a ledgerboard v3 board's stub, or a v2 board file) where it is there,
    else the directory `docs/user_attention/` (ledgerboard v3.0, TD-1881) where only that is; the file wins
    where both are, as in a split repo, whose stub names the directory (`workorders.board_path`). A brief's
    `{board}` reads the other way: the directory wherever the checkout holds its `README.md`, even beside the
    stub, else the file (`repoconfig.layout`). The Inbox reads it in-process through `sessionorc.ledgerboard`
    — the checkout's board and `origin/<default>`'s after the host's own fetch, the origin note derived from
    the two (§4.5 screen 6 *Boards are read against origin*) — and runs no agent-cadence script. A board
    missing at its path is a warning, never a lack (*no board at <the set path>*, or *no board at
    docs/user_attention.md* when the key is unset and neither default is there, on the Repo page and in `ao doctor`),
    and the Inbox is then that repo's one channel to the person (`workorders.board_path`, built by
    TD-587). A session's own edit of a line is `ao board edit` on its branch (§4.7); the person's
    presses are the write-back (§4.4).
  - **The gate is no key** (TD-1011): it is agent-cadence's `check_cadence.py --pr {pr} --json`, run in
    the checkout and judged by its exit code — in a repo that pins agent-cadence the pinned tree's, through the
    resolver (said *agent-cadence run check_cadence.py*, *How the readers find agent-cadence*), in agent-cadence's
    own source its `files/` copy, and only in a repo that keeps synced copies `python3 scripts/check_cadence.py`
    (`cadence.check`).
    A repo's own extra check is agent-cadence's precheck (cadence §4.12), which the gate reads. A `gate:`
    left in a `.shiftlead.yml` is read by nothing, and `ao org check` names it (*gate: is gone — a
    repo's extra check is agent-cadence's precheck*).
  - **`commands:`** — a mapping; `test` and `lint` fill `{test}` and `{lint}` in the built-in briefs and
    flows (§4.8 *A repo's brief*), each unset one filling with its seam's sentence (*no test command:
    run what the repo's README says*): they are the repo's commands, not the cadence's. This repo's own
    `pdm run …` lives here and in its own brief, not in the built-ins, which name no repo's layout
    ([ADR 2026-10-12](../decisions/2026-10-12-ledgerboard-dev-cadence-shiftlead.md), *Briefs and flows
    name no repo's layout*; TD-588).
  - **`worktree_setup:`** — a command run by the shell in each new worktree, its path `$1`, after it is created
    (`sessionorc.gitinfo.ensure_worktree`; a worktree reused is not set up again), default
    `scripts/hydrate_worktree.sh` when present and executable, given the worktree's path — in a pinned
    repo the pinned tree's whether or not the checkout holds a copy (`gitinfo.hydrate_command`, the same
    script the worktree reap runs, §4.1), run through the resolver (`cadence.command(repo, "run", "hydrate_worktree.sh",
    <path>)`, said *agent-cadence run hydrate_worktree.sh*), as the reaper's `--check` and `--dehydrate` are
    (TD-1044), and a pin the launcher refuses fails the create in its words; unset and
    absent, nothing runs and the Repo page says *no worktree setup* (TD-589). A setup that fails
    leaves the worktree and fails the create with its own words.
  - **`worktree_disposable:`** (TD-3548; *designed, not built*, TD-3783) — a list of the ignored paths a build or an
    install makes again, so a finished worktree is removed with them inside (§4.1 *What a repo says a build makes
    again*, which says how it is matched and read). Unset, nothing is listed and the reap is as it was. An entry is a
    directory or a file as a path from the repo's root, `/` between its parts, a trailing `/` dropped. Refused, by
    name: a value that is not a list; an entry that is not a string, or is empty; one that starts with `/` or has a
    `.`, `..`, `.git` or empty part; one whose first part is `.claude`, where a session's own settings and worktrees
    lie; and one that holds `*`, `?`, `[` or a backslash, since an entry is a path and never a pattern. One function
    in `sessionorc` checks an entry, and both readers call it: `repoconfig` refuses the file with its words, as for any other bad
    key, and the host agent's own read takes a list with a refused entry as no list.
    **What belongs in it**: only what a command in the repo makes again from tracked files or a download. A file
    somebody wrote or filled in (a `.env`, a `.dev.vars`, notes) never does, since the reap deletes what is listed
    without asking and nothing brings it back. The pull request that changes the list is where that is judged.
    **When a repo may write it**: a live copy older than TD-3783 does not know the key and refuses the whole file, so a
    repo writes it only once the live copy that serves it carries that build, on its node as well as on the home.
  - **`ledger:`** carries, beside the ledger, the `{ledger_check}` the briefs name: agent-cadence's `ledger.py
    --check`, which every tree at or after `OLDEST` ships — in a pinned repo the resolver's command as the session
    types it (`cadence.typed`, said *agent-cadence run ledger.py --check*), and only in a repo that keeps synced
    copies `python3 scripts/ledger.py --check` (under `files/` in agent-cadence's source; `repoconfig.layout`).
  **The layout slots** a built-in brief names (`repoconfig.layout`, TD-588) are `{gate}` (the gate,
  `<check> --pr {pr}`, the `{pr}` filled as `<n>` after the rest), `{merge}`
  (cadence step 5's line, TD-1412: `m=$(mktemp -d); <check> --pr {pr} --trailers
  "$m/gate"; <forge> squash-message {pr} --gate "$m/gate" --out "$m" && gh pr merge {pr}
  --squash --match-head-commit "$(cat "$m/sha")" --subject "$(cat "$m/subject")" --body-file "$m/body"; r=$?;
  rm -rf "$m"; (exit $r)`,
  where `<check>` and `<forge>` are agent-cadence's `check_cadence.py` and `forge.py` as the session types them:
  in a repo that pins agent-cadence the resolver's commands (`cadence.typed`, said *agent-cadence run
  check_cadence.py* and *agent-cadence run forge.py*, under a container node's own venv there, TD-1014), and only
  in a repo that keeps synced copies `python3 scripts/check_cadence.py` and `python3 scripts/forge.py` (under
  `files/` in agent-cadence's source);
  one command whose squash ends in the `Merged-by:` trailer, and whose ending removes `$m` and keeps the merge's
  exit status (agent-cadence TD-298). The slot is filled without reading the tree,
  so it adds no read to a brief's composition, a container node's included. Its text carries the old pin's
  cure in one sentence after the line: *where the line is refused because `--trailers` is unrecognized or `squash-message` is not
  a choice (a pin older than agent-cadence TD-233), merge with `gh pr merge {pr} --squash`*. That fallback lasts only until the repo's
  next sync bump. That is GitHub's line; on GitLab the slot is `glab`'s (*What a brief says of a code host's tool*, below). The sync's own merge reads its tree instead (§6 *Sync*, `cadence.composes`). Every built-in brief or flow stage
  that has a session merge a PR names `{merge}`, never a bare `gh pr merge`, and says it is typed whole as
  one command, since `$m` does not survive a tool's separate calls: a line split at its `;` fails at
  `squash-message`, which finds no gate file, and nothing merges. That is never a cue to fall back to
  the bare merge. The merge stays the literal `gh pr merge` (`glab mr merge` on GitLab) before the line's ending, which a guard on that
  command still sees), `{board}`
  (the board's path, whether or not it is there: a set `board:`, else `docs/user_attention/` where the checkout
  holds its `README.md`, else `docs/user_attention.md`, *`board:`* below; a missing board is the Repo page's warning,
  and the board's own reader says the Inbox is then the channel; in a repo that has moved to `Ledgerboard: 4`, §4.4b *What a session is told follows its repo* says what it and the passages on writing to the person read, each a slot of its own), `{ledger}` (the resolved ledger, a file or a
  v2 directory, §4.4 *Either layout*), `{ledger_check}`, `{cadence_rules}` (a phrase: *read docs/cadence.md §1–§4*), `{cadence_guide}` (a block: *What the cadence's guide slot holds*, below) —
  the cadence's, with no sentence for an absent one, since an unserved repo composes no brief —
  and the repo's own, each with its sentence: `{test}` (*no test command: run what the repo's README
  says*), `{lint}` (*no lint command: keep to the style of the code around the change*) and
  `{design_dir}` (`docs/design/` where the checkout holds it, else *no design directory: the README and
  the code say what is true*). In a pinned repo (below) `{gate}`, `{merge}` (its two scripts), `{ledger_check}`,
  `{cadence_rules}` and `{cadence_guide}` name what the resolver gives, as a session types it (`cadence.typed`): the vendored
  launcher under the host agent's own Python, its argv without `-C`, so the session's own checkout
  resolves — a worktree's ledger is the one checked, a bump branch runs its own pin — as
  `<python> <launcher> run check_cadence.py --pr {pr}`, `… run forge.py squash-message {pr} …` (only the launcher's words through `cadence.typed`; `{pr}`, `$m` and the rest of the line are appended as text, as `{gate}` appends ` --pr {pr}`, since `typed` quotes what it is given), `… run ledger.py --check`, *read the file `… path cadence.md` prints, §1–§4* and, in the guide's block, `… rule <number>` and `… path <file>`. A session started on a container node, a team's member or the New
  session form's, is told the node's own launcher instead, `/shiftlead/venv/bin/agent-cadence` (the console script over the same launcher in the
  node's venv, §4.4a), since the home's paths are not the node's; a lock beside the pin keeps the copy's paths, and agent-cadence's own source its `files/` ones. They are read only when the brief
  being composed names one — a node's files are asked across the link, where a directory or a file
  past the cap is refused by name and is there, and any other failure stops the start rather than tell
  the brief a seam is absent — after every other slot, and fill a supplement's text as they fill the
  template's. `commands:` is also read in its older list form, `[{name, run}]`.
  **What a brief says of a code host's tool** (TD-4466; *designed, not built*, TD-4484; until then every brief names `gh`, on any host). A session
  works a merge request with `glab` where it works a pull request with `gh`, so no built-in text names either by itself. Each command is a slot, filled by the kind of code host
  the repo is on, and on GitHub it gives the command it gives today.

  *The kind* is `codehost.of`'s answer (§4.10 *Which code host a repo is on*) for **the home's own checkout of the repo**, whatever host the session runs on and
  however that host's files are read: the repo is the same one, and the home's checkout can be asked without the link. So no start reads the origin on a node, and none needs the home's reading handed to it; both come
  from the same origin and setting. `gitlab` takes the GitLab column. Any other kind, and none known, takes GitHub's, as today: no team starts on those hosts (§4.9d). On a GitHub
  Enterprise host the `gh api` commands carry `--hostname <host>`, which `gh api` does not find by itself.

  *Every start has it, by one road.* `teams.placed(cfg, org, repo, host, here)` puts on the config both what a start on another host needs: the node's venv, and the home's checkout of the repo
  (`org.checkout(repo, here)`). Six starts name a node's venv, and each goes through it: a stage's, an audit's, a job's, a built-in seat's, a team's (its manager, tech lead, members and seats, and a member added
  later), and the New session form's on another host, which finds the repo by its directory there, as its Project block does (`teams.repo_here`). A test refuses a venv set on a config anywhere else, so a new start cannot have the one
  without the other. `ao new --host` finds the home's checkout the same way. A start with none put on it (`ao new` and the form on this host, or a node's own `ao new`) asks about the checkout it reads on this disk. A repo
  checked out on a node alone has no checkout to ask about, so its kind is not known; no flow works one, since the home ends and merges a stage's work from its own checkout.

  | slot | on GitHub | on GitLab |
  |---|---|---|
  | `{merge}` | the line above | `m=$(mktemp -d); <check> --pr {pr} --trailers "$m/gate"; <forge> squash-message {pr} --gate "$m/gate" --out "$m" && t="$(cat "$m/subject"; printf '\n\n'; cat "$m/body")" && glab mr merge {pr} --yes --auto-merge=false --squash --sha "$(cat "$m/sha")" --squash-message "$t" --message "$t"; r=$?; rm -rf "$m"; (exit $r)`, then the two sentences below |
  | `{forge_cli}` | `gh` | `glab` |
  | `{forge_pr}`, the commands on one | `gh pr` | `glab mr` |
  | `{pr_merged}`, the last ten merged | `gh pr list --state merged --limit 10` | `glab mr list --merged --order merged_at --sort desc --per-page 10` |
  | `{pr_merged_since}` | `gh pr list --state merged --search "merged:>=<that time, UTC>"` | `glab api --paginate "projects/:fullpath/merge_requests?state=merged&merged_after=<that time, UTC>&per_page=100"` |
  | `{pr_merged_named}`, the merged ones whose title names an entry | `gh pr list --state merged --search "TD-n in:title"` | `glab api "projects/:fullpath/merge_requests?state=merged&in=title&search=TD-n"` |
  | `{pr_diff}` | `gh pr diff <n>` | `git fetch origin && git fetch origin refs/merge-requests/<n>/head && git diff origin/<target>...FETCH_HEAD`, `<target>` the `target_branch` that `glab mr view <n> -F json` gives |
  | `{pr_conflict}`, how a conflict reads | `gh pr view <n> --json mergeable` must not say `CONFLICTING` | `glab mr view <n> -F json` must not say `"has_conflicts":true` |
  | `{pr_branch}` | `gh pr view <n> --json headRefName` | `glab mr view <n> -F json`, its `source_branch` |
  | `{pr_retarget}` | `gh api -X PATCH repos/<owner>/<repo>/pulls/<n> -f base=<default>` | `glab mr update <n> --target-branch <default>` |
  | `{pr_edit}`, a title or a body | `gh api -X PATCH repos/<owner>/<repo>/pulls/<n>`, with `-f title=…` or `-F body=@<file>` | `glab mr update <n>`, with `--title "…"` or `--description-file <file>` |
  | `{pr_ready}` | `gh pr ready <n>` | `glab mr update <n> --ready` |
  | `{pr_closed_head}` | `git fetch origin pull/<n>/head` | `git fetch origin refs/merge-requests/<n>/head` |

  - *The merge on GitLab* is agent-cadence's own GitLab line (its procedure `cadence.md`, step 5) with `--auto-merge=false`, and with the message given to the merge commit too, as the home gives it (§4.9c *The merge on GitLab*). Without that, `glab` asks GitLab to merge later wherever the head has a pipeline
    still running, a job that may fail among them, and exits 0 with nothing merged. Two sentences follow the line: *It merged only where `glab mr view <n> -F json` then says `"state":"merged"`: `glab` can exit 0
    on one that did not.* And the old pin's cure, as on GitHub, its merge `glab mr merge {pr} --yes --auto-merge=false --squash`. The message goes on the command line, so one past
    128 KB fails there and merges nothing.
  - *GitLab's diff is git's*, since GitLab cuts a long one short. It is taken against the merge request's own target branch, as `gh pr diff` takes the pull request's base, so one stacked on another branch shows its own
    commits alone.
  - *Who has it.* Every built-in text that names a command of either tool: the seats' templates (the sweeper, the auditor, the hunter, the tech lead, the grinder, the designer, the manager in both its forms), the
    flows' own stage texts, the jobs' and the standard audits'. A repo's supplement may name the slots too, and what it writes out itself is its own. So **a GitLab team has every seat a GitHub team has**: its stages never merge, and the seats that land
    a pull request of their own, the sweeper's and the tech lead's entry among them, merge by `{merge}`.
  - *Two texts name both tools* and take no slot, since they act on many repos: the director's brief and `team_skill.md`. The feedback run's (`feedback.md`) is about ShiftLead's own repo, on github.com, and keeps `gh`.
  - *A test* fails on any other built-in text of a brief, a flow, a job or a standard audit that holds a `gh` or `glab` command, `refs/merge-requests` or `pull/<n>/head` outside a slot.
  - *The slots are layout slots* in every other way: recorded at the launch and replayed as recorded.

  **What the cadence's guide slot holds** (TD-3452, built by TD-3588). `{cadence_guide}` is a block with a section of its own, **The cadence's
  rules**, in each of those ten: in the stage, audit, job and reviewer templates just before how the work ends, in the
  others just before *Your own rules*. Their first sentence no longer names the rules, and no built-in template carries
  `{cadence_rules}`. `<launcher>` below is the resolver as the session types it, a container node's own
  there. The block is the first of these that applies:

  | Where | The block |
  |---|---|
  | **synced copies**: the repo keeps agent-cadence's files in its own checkout (a lock, or no pin; agent-cadence's own source is not one), read here or across the link | *The rules work here goes by are §1–§4 of `docs/cadence.md`. Read them in parts: they are longer than one command shows. Where this brief says otherwise, follow the brief.* |
  | **the guide**: the checkout's agent-cadence tree is read here and holds the role's guide | *These are the rules work here goes by: agent-cadence's one-page guide for your role. Where this brief says otherwise, follow the brief. Read a rule's page with `<launcher> rule 4.8.2`, and find a procedure with `<launcher> path procedures/cadence.md`.* Then the guide's text |
  | **no guide**: the tree is read here and holds no such guide (an older pin) | *The rules work here goes by are §1–§4 of the file `<launcher> path cadence.md` prints. Read them in parts: they are longer than one command shows. Where this brief says otherwise, follow the brief.* |
  | **not read here**: the tree cannot be read here (a checkout read across the link, a pin that does not resolve) | *Run `cat "$(<launcher> path guides/<name>.md)"` and work by the guide it prints. Where this brief says otherwise, follow the brief. Read a rule's page with `<launcher> rule 4.8.2`. If the first command is refused, this repo's agent-cadence has no such guide:* and then the *no guide* row's words |

  - **Outside the built-ins.** `{cadence_rules}` keeps the meaning it has: a phrase that fits inside a sentence. A
    repo's supplement or a role directory's template that names it reads as before, and never receives the block. A role
    directory's template that wants the guide puts `{cadence_guide}` on a line of its own under a heading of its own;
    its role's `guide:` picks which, and does nothing in a template without the slot. A supplement has no use for
    `{cadence_guide}`, since the template around it holds the block already and it would stand there twice:
    `team_skill.md` says so of both slots.
  - **Synced copies have no tree and no launcher**: the launcher refuses a checkout with no pin, so that row names the
    file alone. They hold no guide, since agent-cadence stopped syncing copies before it wrote one. Which repo is one
    is decided as the slot's other commands decide it, by the lock and the pin (`{gate}`, above).
  - **The tree** is the one the pin in the team's checkout resolves to, as every other reader gets it
    (`cadence.tree`, answered from the launcher's cache). In agent-cadence's own source it is the checkout's `files/`,
    and its rows name files where the others name the launcher: a rule's page is
    `python3 files/scripts/cadence_rule.py 4.8.2`, a procedure is under `files/docs/`, the rulebook is
    `files/docs/cadence.md`, and across the link the guide is `cat files/docs/guides/<name>.md`. The session's
    worktree may hold a newer pin than the checkout; it then has the guide of the older one until the checkout is
    pulled, and every page it reads is its own pin's.
  - **The guide's text** is the file without its opening comment, its headings moved two levels down (`#` to `###`),
    so that no heading of the guide's stands level with a section of the brief. Nothing else of it is changed.
  - **It never fails a start.** A guide that cannot be read falls to the *not read here* row.
  - **A replay** (§6 rule 7) gives a session the block its launch recorded, as for any layout slot, so a pin that moves changes no running session and reaches the next session started. A record launched before the slot existed does not
    name it, so its replay is the prompt it was started with, as for any layout slot a brief gained since.
  - **How long the older words stay**: until `OLDEST` (*Which agent-cadence*, below) is raised to a commit that holds
    all five guides. The pull request that raises it takes out the *no guide* row and the *not read here* row's last
    sentence. The *synced copies* row goes when a repo that keeps copies is no longer served. Once both have gone every
    session is given a guide, and the later of the two changes also takes out the words of a brief that only repeat one:
    in the standard `build` brief, *since an entry can lag it*; in the grinder's template, *(entries lag reality — grep
    before building)*. The step each belongs to, checking the code first, stays. A comment beside
    `OLDEST` in the code keeps this list. The other templates and standard briefs hold no such words: the designer's,
    auditor's, hunter's, manager's and sweeper's templates, the stage and audit templates and the standard `design`,
    `docs`, `code` and `tests` briefs were read against their guides, and what they share with one is a step in the
    brief's own order, or reaches further than the guide's line.
  The SessionStart line (§4.3) is carried by
  ShiftLead's launch for every session it starts (`CADENCE_HOOK_LINE`), so a repo whose own
  `.claude/settings.json` lacks it gets a warning on the Repo page, *no SessionStart line: a session
  started outside ShiftLead misses the cadence's nudge*, and nothing more. The line has **vintages**, each
  agent-cadence's seed of its day: the adapter knows the current one (`CADENCE_HOOK_LINE`) and the ones before it
  that a repo may still carry (`CADENCE_HOOK_LINES_PAST`, newest first: the current line under the tool's old name, dev-cadence, then the
  2026-09-25 main-checkout line, then the 2026-09-11 `$CLAUDE_PROJECT_DIR` line — agent-cadence's seed since it became one line), and any of them reads as present — a repo not yet synced is not warned for an older seed. Two more words read the line
  (TD-1024): where no SessionStart command is a vintage this build knows but one names agent-cadence's runner or
  launcher (`cadence_hooks.sh`, `agent-cadence hook`), it warns *SessionStart line is not one this build knows:
  agent-cadence's seed may be newer than ShiftLead's copy — or copy the line from agent-cadence's
  files/.claude/settings.json* (a hand-written line beside a known vintage warns nothing, and a line warned so is not also warned *no SessionStart
  line*, which stays the word for a repo with no agent-cadence line at all) — the drift TD-1022 found, said where it shows — and in a
  **pinned** repo (§4.2: the main checkout's `docs/cadence.toml` has the `[agent-cadence]` header, the hooks' view; the reading's
  `hook_pinned`; a reading from an older host agent, without the key, reads unpinned) a line of a pre-pin vintage, with no command the current line, warns
  *SessionStart line predates the pin: a session started outside ShiftLead runs no cadence hook — copy the line from
  `agent-cadence -C <checkout> path .claude/settings.json`* (the pinned tree's seed; agent-cadence seeds only a missing
  file and never rewrites this one, `adopt` included, so the copy is the person's; a hand-written pin older than
  dev-cadence ddd2f99, the seed's pinned mode, holds a pre-pin seed and is bumped first, `agent-cadence bump`). Two more
  warnings come from agent-cadence's per-clone setup: a checkout without its hook shim and one missing from
  agent-cadence's own roster. Their cure is the era's (§4.7 `ao repo add`): a repo still on the copy (a
  lock, no pin) is one agent-cadence no longer syncs — its #429 (2026-10-28) retired the copy and `sync-all.sh`, and
  `sync.sh` with a target alone refuses — and `adopt` refuses a repo that carries synced copies, so the cure of both
  is the move to a pin, the person's `<agent-cadence>/sync.sh --pin <checkout>` (agent-cadence's migration: it writes
  the pin, removes the copies still matching the lock and the lock, installs the shims and registers the checkout,
  and commits nothing, so what it wrote is the person's PR), words *agent-cadence's per-clone setup not run in this
  checkout — `<agent-cadence>/sync.sh --pin <checkout>`* and *not on agent-cadence's roster: the copy is retired, so
  move it to a pin — `<agent-cadence>/sync.sh --pin <checkout>`* (TD-1188); in a pinned repo the shim warning reads *agent-cadence's
  per-clone setup not run in this checkout — `agent-cadence -C <checkout> run install_git_hooks.sh`* (the pinned
  tree's own installer), and also fires for a shim that predates the pin (its text has no `agent-cadence hook "`, the launcher call only the TD-129 shim
  makes — the bare `agent-cadence hook` is in every shim's TD-055 marker, so it runs a copied hook that is gone); the roster warning stays, since agent-cadence's `adopt` and `gc` still read the
  roster (`~/.config/agent-cadence/repos.txt`), and reads *not on agent-cadence's roster: its gc may remove the tree
  this repo pins — `agent-cadence -C <agent-cadence> adopt <checkout>`* (`adopt` on a pinned repo keeps its pin and
  every file it would seed that is already there, installs the shims and registers it, so it cures both; a repo moved by agent-cadence's migration, `sync.sh --pin`, has no lock
  left and `adopt` warns past an edited copy it kept and registers it (dev-cadence #341, merged 2026-10-26); for a
  repo pinned by hand with its lock still there `adopt` refuses, and the roster line is the person's to append by
  hand; `adopt` also refuses from a dirty agent-cadence clone or one whose HEAD is not on origin's default branch, and says so). The roster's loss is small — a tree `gc` removed is fetched again on the next run — but a node or an
  offline machine cannot fetch it, so it is said. The host agent reads the
  file's SessionStart commands into the repo facts as text (§4.4), and `hook_pinned` beside them, so a client on another machine sees
  them, and the clients (`shiftlead.doctor`, the Repo page) compare them with each adapter's own
  vintages — its `cadence_hook_line` and `cadence_hook_lines_past` (a tuple, `()` where an adapter has none), so
  core names no tool — which the host agent never imports. **Who reads them**: the host
  agent, at the home, reads `ledger:`, `board:`, `worktree_setup:`, `settle:` and `held:` (and `worktree_disposable:`,
  *designed, not built*, TD-3783, which a node's host agent reads too, for the closes it runs) and the three
  requirements as it reads `promote:` (`sessionorc`'s own readers, each its key alone) — for the repo facts (§4.4: the
  seam state and the lacks the Repo page and `ao doctor` draw), the gate run (the home's), the
  write-back (§4.4: the board's path), a worktree's creation, the repo's held key (`sessionorc.held.repo_key`, §4.4
  *A held PR nobody asked is marked, never ordered*) and the Sync policy's held paths (`sessionorc.sync.held_globs`,
  §4.9c *What is the repo's*). The `shiftlead` code the host agent runs in its own process
  through the `shiftlead.home_calls` entry points loads the whole file through `repoconfig`: the stage pass on a
  switched home (`sessionorc.agent_stage` and the tick, §4.9c *The home acts only where no session will*), which
  resolves the roles and their supplements that compose a stage's, an audit's and a built-in seat's launch; switched
  or not, the Flows page's calls (`flows`, `flow_save`: each registered checkout's flows, and the teams that run a
  flow, §4.9c *The Flows page*); and, on a switched home, the team calls `team_new`, `team_switch`,
  `team_switch_preview` (the team page's flow pick, through `flow_save.listing`) and `team_show` of a switched team
  (§4.9d *Controls and verbs*), each for the flows of the checkouts. Before the switch-over `team_new` and
  `team_switch` are refused before they read, and `team_show` of a team not switched answers without reading;
  `team_delete` reads neither file on any home (it reads the state branch alone). `org.yml` (below) has readers of
  its own among these calls. The clients (`repoconfig.py`) read every key for the briefs and `ao board edit`; `commands:`
  and the rest of the file are read only through `repoconfig`, by the clients and that `shiftlead.home_calls` code.

  **How the readers find agent-cadence** (*Decision* 3, TD-1014). While the copy stands, each reader
  reads its path in the checkout (`scripts/check_cadence.py`, `docs/cadence.md`, the lock). Under
  dev-cadence TD-129 every reader asks **one resolver**, `sessionorc.cadence.command(repo, word,
  *args)`, for **the command to run** — its argv and environment, `CADENCE_REPO_ROOT` included — so no
  reader sets that up itself. The resolver calls agent-cadence's launcher, a dependency of ShiftLead's
  install: the wheel vendors it frozen (`sessionorc/agent_cadence.py`, from agent-cadence's
  `launcher/agent_cadence.py` at the commit `cadence.LAUNCHER_COMMIT` names) and the host agent runs it under
  its own venv's Python, never one on a login `PATH`, so a rollback of the live copy covers it. A repo is
  **pinned** when its `docs/cadence.toml` holds `[agent-cadence]` and it has no lock; while it still has the
  lock, its copy is read. A pinned repo holds agent-cadence by its pin (read as the launcher reads it), its
  gate is the pinned tree's `check_cadence.py` run as `agent-cadence run check_cadence.py --pr <n> --json`,
  and its ledgerboard release is the pinned tree's, so a pin with no copy is warned of for no absent file.
  The tree is the launcher's `path` (its cache, local after the first fetch), asked once a minute at most. A container node has no network path to a private agent-cadence
  and no lasting cache, so the home ships the pinned trees a node needs with the wheel (`ao host up`,
  §4.4a). A pin that cannot be resolved — one that needs a newer launcher interface than this build's
  included, which a ShiftLead release cures — makes the repo unserved by name, never skipped.
  **Which agent-cadence** (*Decision* 4, TD-1012): the build names the oldest agent-cadence commit it reads
  (`sessionorc.cadence.OLDEST`) and, under TD-129, the launcher interface it needs; a lock's
  `files_commit` (or a pin) that does not descend from `OLDEST` is the lack above. A v2 ledger (§4.4 *Either layout*, TD-1143) asks
  more: one that does not descend from `OLDEST_V2` (`b9236c8`, dev-cadence #405, where its `ledger_next_id.py` first reads a
  directory and `ledger.py` gains `layout_at`; `ledger.py` has read one since `d92d663`, #403) is the lack *the ledger is a directory and agent-cadence at <commit> predates its v2 reader*. A commit that descends from agent-cadence's seed
  (`SEED`, `35b4b4a`, the first commit of `ShiftLead/agent-cadence`: a snapshot of agent-cadence at `0ad7b2f` with no
  parents, so newer than both on a history that holds neither, TD-1208) is at or after `OLDEST` and `OLDEST_V2`
  alike. Ancestry is read in
  each of the roster's agent-cadence checkouts after its fetch (`git merge-base --is-ancestor`), the first that
  holds both commits of a pair answering, against the oldest point and then the seed, else through the
  forge's compare of each pair in turn on the pin's own `source`; an age that cannot be read is a warning, *agent-cadence's age not
  read: <why>*, never a lack, so a missing clone unserves nothing. The newer side is
  agent-cadence's promise: the `--json` shapes and fields ShiftLead reads, which cadence §7's parity
  table names, change only additively, and a breaking change waits for a ShiftLead release that reads
  it. **ledgerboard by its header** (*Decision* 6, TD-1013): each vendored `ledgerboard.py` opens with
  `# ledgerboard v<release> sha256:<hash>`, the tagged release it was vendored from; the Repo page and
  `ao doctor` warn when a served repo's copy names a release other than the wheel's (*ledgerboard v1.2
  here, v1.3 in this build*; a copy with no such first line, *ledgerboard has no release header*), so
  parity no longer rests on a copy in the repo.

- Org (§4.9): the teams each registered repo defines in its own `.shiftlead.yml`, aggregated with
  the org file, which holds what no one repo can: the project headings over repos, a team kept out of its repo's file, `place:`
  and the install's `roles:` overlay; `org.yml`, `profiles.yml` (where a home still has one), `logins.yml` (§4.2b)
  and `settings.yml` are tracked by a git work tree in `~/.shiftlead/` at the home (§4.9 *The org is an aggregate*,
  *What is
  left at the home has a history*).
  The org file: `~/.shiftlead/org.yml` on the UI host — projects, teams, and an org-wide `roles:`
  roster that sits between the package's built-ins and a repo's own, each preset checked key by key
  exactly as a repo's `roles:` is. Read by the clients on every use, and by the `shiftlead.home_calls` code the host
  agent runs (*Who reads them*, above), which loads it whole: the stage pass for the teams and the `roles:` overlay
  its launches resolve; the Flows page's calls, for the teams that run a flow; switched or not, `builtins_show`
  (`ao builtins show` and the Built-in seats page, §4.9d), for whether the org has a director; and, on a switched
  home, `team_show` of a switched team, for the director too, and `team_switch` and `team_switch_preview` of a team
  on a node, for where its repo is checked out there (`team_show.node_checkout`). `team_new` reads no `org.yml`. `sessionorc`'s own code
  never reads it: the director's fill reads the director's record, which after the cut-over the stage pass writes from
  the file's `director:` and `projects:` (§4.9b), and `director:` holds `model` and `logins` in
  place of `profile` (§4.9d *How each one runs*, §4.9e):

```yaml
projects:                                    # §4.9: headings on repos (TD-722); a repo in at most one, a repo in none its own heading
  contractmatch: {title: ContractMatch, repos: {samscrape: {kmaster: ~/samscrape}, contractmatch: {kmaster: ~/contractmatch}}}
  guardians: {repos: {guardians: {devenv: /workspaces/guardians}, guardians-api: {devenv: /workspaces/guardians/api}}}
teams:
  ao-grind:
    repo: shiftlead                            # one repo per team (TD-722); unsaid in a repo's own .shiftlead.yml
    manager: {role: manager, name: manager-ao-1}
    members:
      - {role: grinder, count: 2, name: grinder-ao, lane: free-pick}
roles:
  grinder: {profile: grind}
director: {profile: grind, brief: briefs/director.md}   # TD-636, §4.9b *The director seat*: the org's one seat of no team, trigger `prompt` (with `asks` and `groom`, TD-657; `watch`, TD-1934; and `brief`, *designed, not built*, TD-4033); absent, none. `brief`: a file that replaces the package's director.md, a relative path read beside this file (~/.shiftlead/briefs/director.md under the default home, TD-2025); absent, the package's. After the cut-over `profile:` gives way to `model:` and an ordered `logins:` (§4.9e *The launch on a login*, TD-2068)
```

A repo without the file gets defaults: `adapter: claude-code`, worktrees under
`.claude/worktrees`, `ready_when: [tree_clean, branch_pushed, no_subagents]` (read by nothing yet, like the key
itself: §4.2's checklist is one fixed list for every session), no commands, no
unattended mode, the built-in presets (§4.8's table of presets, `PRESETS` in `repoconfig.py`) with the package's brief templates, and
the ledger by the default rule (§4.4 *Either layout*). No window or stop time is read from `.shiftlead.yml`: a
team's stop time is `settings.yml`'s `teams.<team>.until` (or `ao team until`), a session's is `ao until`, kept on
its own record outside both files (§6 *Team stop time*), and the schedule and the usage gate's reserves are the
person's, in `settings.yml`. The run window is not built (§6, §7), and the `unattended:` block, time keys and all, is
accepted and read by nothing (*Read by nothing yet*, above). The repo file's durations are its own: a
team seat's `trigger: {every: 6h}` (§4.9b) and a role's `review:` bound (§4.9b *The reader*, default 2h); the one
that overrides a `settings.yml` key is `settle:`, which wins over `settings.yml`'s key by key (above). A `roles:` preset never carries a schedule, and a
grant never carries one either. A directory session (no repo) is to reduce to `ready_when:
[no_subagents]` — *designed, not built* (TD-2740): today it reads §4.2's fixed rows, the git rows left out
for want of a checkout.

- **Test knobs, not settings**: `SHIFTLEAD_TICK` — the host agent's tick in seconds (default 2),
  read once at its start — exists for the test suite, which runs agents on a faster clock; nothing a
  person sets, and no page shows it.

