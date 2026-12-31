---
name: ao-team
description: How to stand up an shiftlead team — on a switched home a repo, a flow and its logins made on the Teams page and started with Start; on a home not yet switched the definition, the roles and `ao team start` — for a person at a terminal and for an agent told to do it.
---

# Stand up a team

One recipe, for a person at a terminal and for an agent session told *stand up a build team for
repo X*. It is the same text either way: `ao team --skill` prints this file, so a session serves
itself from the tool rather than from a memory of the design.

Every command below is one you can run. Nothing here explains why — design §4.9d (a team after the
switch-over), §4.9e (the switch-over), §4.9 (a team before it), §4.8 (roles), §4.4a (nodes) and §5 (a
repo's own file) do that, and this points at them where it helps.

**Which shape this home runs.** A home runs one shape of team at a time, chosen by one marker (design §4.9e
*What decides which shape runs*). Once the switch-over window has run, the home's `settings.yml` holds
`cut_over:` and the home is **switched**: a team is a repo, a flow and a list of logins, made on the
**Teams** page and started with **Start** — **Part A**. Before the window a team is a definition of a
manager and members in `org.yml` or a repo's `.shiftlead.yml`, started by `ao team start` — **Part B**.
Neither recipe works on the other's home: on a switched home a repo's `.shiftlead.yml` `teams:` block is
not read, an `org.yml` team defines no team (`ao team start` on a name only `org.yml` holds
answers *no switched team*), and an `org.yml` team that shares a switched team's name lends it only
its member lines' `brief` (A6); on a home not yet switched the Teams page's **+ New team** is drawn disabled, *after the switch-over*,
and `ao team show <team>` says the rest of the team comes *after the switch-over*. That is how to tell
which you are on: the gear, then **Teams** — **+ New team** enabled means switched.

Steps 0 to 0d hold on either home; what each home refuses differs, and each step says so.

---

## 0. Before anything: is there a host agent?

```
ao status
```

`no sessions` (or a list) means the agent is up. **Exit 3 means the command could not reach one**,
and the line says which of two things happened: *the host agent restarted under this command — run
it again* (it is up; run it again and nothing else), or *host agent not reachable*, which is the
one a person answers with the line's own hint: `systemctl --user start shiftlead-agent` on a home with the
units installed (never a second agent by hand beside the unit's), `shiftlead-agent serve` on one without, or
`ao service install` for the units. A session
that gets exit 3 stops there and says so: **it never starts one** (`ao --skill`).

## 0b. Is the repo ready?

```
ao doctor repos
```

One line per registered repo: whether it is served — agent-cadence's tree, its gate and its ledger,
each lack named with its cure — and the warnings (a missing board, no worktree setup, agent-cadence's
per-clone setup not run). **Before the switch-over** an unserved repo gets no team:
`ao team start` refuses it, and a flow with a `merge` destination is not usable in a repo the gate
does not serve. **On a switched home it is made but not started**: **+ New team** makes the team and
warns that the repo is unserved, naming the lack; **Start** (the page's, `ao team start`) and the
schedule's start at a reset are refused for it, naming the lack; and a team started before the repo
turned unserved starts no work and merges nothing while the repo reads so — its seats are filled only
to answer a session still finishing (design §4.9d *A team whose repo is unserved is not started*). Run
`ao doctor repos` before **+ New team**, so the repo is served before the person's Start. Its ledger and gate come from agent-cadence's adoption, which is the person's to run, not yours (design §5 *The seams*).
A repo the doctor does not list is not registered on this host; that is the person's to fix, not yours.

**What the repo needs before a team can take anything.** A team takes an entry by its header lines,
never its prose (design §6 rule 6), so the ledger's entries carry them first:

- **`**Blocked by:**`** — *pickable* is derived from it and never written: an entry with none, or
  whose every blocker is archived, is pickable. `decision (paul)` there keeps the entry from every
  team until the person decides.
- **`**Kind:**`** — `build`, or none, is taken as ready to build (a switched team's build stage, a
  first-shape `free-pick` lane; a `live-check` once its `event (live…)` gate lifts, its build live);
  `design-first` needs a design first (a flow's design stage, a first-shape designer).
- **`**Owner:**`** — on a switched home `paul` and `person` (the person's two owner words,
  `ledger.is_person_owner` in `sessionorc/ledger.py`) and `anchor` keep an entry from every team, and no other
  Owner word is read. Before the switch-over
  it is the word a lane's `owner:` matches (*What a lane takes*, step B3). **To keep an entry from
  every session, on either home**, block it: `**Blocked by:** decision (paul)`.
- **`**Team:**`** — only in a repo with two or more teams, whose ledger declares them on its
  `Fields:` line (`Team = a | b`); an entry then names its team there (design §4.4 *An entry names its
  team*). A repo with one team declares nothing and its entries carry no `Team:` line.
- **The rules a PR lands by**, written down — agent-cadence's review and merge rules (its §4) where the repo
  uses them (branch → PR → independent review → the gate → merge), else in the repo's briefs (*A
  repo's brief*, step B4). A team merges its own PRs by what is written, never by a person's habit.
- **`.claude/worktrees/` ignored** in the repo's `.gitignore`, on either home, before the first start:
  every team session works in `<repo>/.claude/worktrees/<name>` (a switched team's stage sessions too),
  and a repo that does not ignore it leaves nested checkouts that a `git add -A` in the main checkout
  stages as gitlinks. Land it by the repo's pull request: each session's worktree is cut from
  `origin/HEAD` after a fetch, so a line only in the main checkout's working tree reaches none of them.

## 0c. What the repo's own file takes

A repo's `.shiftlead.yml` is read on either home, by one loader. `.shiftlead.yml` takes these keys and refuses any other: `ledger`, `roles`, `controllers`,
`teams` and `promote` (read by the home's promote, design §6), `worktree_setup` (a command run in each new worktree; unset, agent-cadence's `hydrate_worktree.sh` where
the checkout holds it, or the pinned tree's in a pinned repo, design §5 *The seams*), `board` (the person's board, from the repo's root; unset,
agent-cadence's `user_attention.md` where the checkout holds it, design §5 *The seams*), `settle` (how long a new
ledger entry of each Kind waits before a lane may take it, `{design-first: 10m}`, design §4.4), `held` (the paths a flow's review stage waits for, design §4.9c),
`flows` (the paths and tools of a built-in flow's audits, set without copying the flow; `ao flow check <flow> --repo <dir>` checks it, design §4.9c),
`about` (what the repo is, in a line, for the seats that work across repos, design §5),
`commands` (a mapping, `test: …` and `lint: …` filling the briefs' `{test}` and `{lint}`, design §5 *The seams*), and
`unattended` and `ready_when`, which nothing reads yet — **never `projects`**, which is the org's (design §5).
**Never `gate`**: the merge gate is agent-cadence's `check_cadence.py`, no key, and a repo's own extra check is
agent-cadence's precheck; a `gate:` left in the file is read by nothing, and `ao org check` names it (design §5 *The seams*).

On a switched home its `teams` block is not read (*Which shape this home runs*); every other key is,
`roles` for a stage's supplement (A6), `held` by a flow's review stage, and `worktree_setup`,
`board`, `ledger`, `settle` and `commands` as their seams say. Change it by the repo's own pull request.

## 0d. A team on a node

A team runs on the home unless it is placed on a **node** (§4.4a): on a switched home the **host** of
**+ New team** (A3); before it a definition's `host:`, or `org.yml`'s `place:` (B1). A node is set up the
same way on either home, by the person, before the team that runs there starts.

For a container node, in `~/.shiftlead/hosts.yml`:

```yaml
nodes:
  contractmatch: {container: {devcontainer: ~/contractmatch}, person: false}   # person: is required
```

then bring it up and check it:

```
ao host up contractmatch
ao host status contractmatch
```

`ao host` takes `up`, `rebuild`, `forget` and `status`, and the name must be a `nodes:` entry with
a `container:` block. A node whose link is down runs nothing.

**The one-time human steps are not `ao`'s**, and all come before the first start:

- **The node's `env` file**, `~/.shiftlead/nodes/<name>/env`, mode `0600`, one `KEY=value` a line
  and **unquoted** (`docker --env-file` keeps quotes as part of the value): `GH_TOKEN`, a
  fine-grained GitHub token (`gh auth setup-git` at provisioning makes `git push` use it);
  `GIT_AUTHOR_NAME` and `GIT_AUTHOR_EMAIL`; and whatever the repo's own briefs say a worker needs
  (contractmatch's is a Doppler service token). Never the person's own token.
- **The token is the fence.** It names the repos the team pushes to and nothing else: a repo the
  node can see but the team must not change (a sibling clone, a symlink's target) is left out of
  it, so a push there fails whatever a brief says.
- **The node's logins, each signed in once inside it.** On a switched home the node has its own
  `logins.yml`: `ao host up <name>` adds to it each login the node's teams' lists name (A4), and those
  of the built-in set their repo uses, that it lacks — copied from the home's login of the same name,
  its folder `/shiftlead/profiles/<login's name>`, not signed in — and passes over, with a line, one the
  home does not hold. So make the team and give it its logins first, then run `ao host up <name>`
  (again, on a node already up: it adds what is missing and removes nothing), then sign each new
  `claude-code` login in: `docker exec -u <the image's user> -it <container> env
  ANTHROPIC_CONFIG_DIR=/shiftlead/profiles/<login's name>/anthropic
  CLAUDE_CONFIG_DIR=/shiftlead/profiles/<login's name> claude`, the container's id from `ao host status
  <name>`. Before the switch-over the node runs the home's profiles instead (step B1).

**What a node does to the repo's devcontainer** (design §4.4a): the image, its `features`,
`remoteUser` and the lifecycle commands are kept; `mounts`, `customizations` and `containerEnv` are
dropped, each dropped mount an empty tmpfs at its target; and the checkout is mounted at **its host
path**, never `/workspaces/<x>`. A lifecycle script written for `/workspaces/<x>` does nothing
there, or fails `ao host up`, which names the cause: point it at the checkout's path, and pin the image user's uid to the
person's (`useradd --uid 1000`), before `ao host up`.

---

# Part A — a switched home

**What a team is here** (design §4.9d *What a team is*). **A team is a repo, a flow and a list of
logins.** It has no members, no seat names and no brief of its own: the home starts a session for one
entry in one stage of the flow, and the session ends with that stage; the flow's audits start on their
own clocks; and six of the seven built-in seats — the tech lead, the prompts seat, board answers, pull requests
nobody holds, the sweeper and the explainer — take their models and logins from the built-in set the team's repo uses
(the gear, then **Built-in seats**; `ao builtins show`); the seventh, the sorter, acts for no repo and takes its own
from the `default` set. All of a team is in the home's `settings.yml`
under `teams.<team>`, written by the Teams page: **nothing of a team goes in `org.yml` or a repo's
file.** The switch-over window removes `org.yml`'s `teams:` block; a team of the same name left there, or
written there by hand, still lends its member lines' `brief` to its stages (A6). Every step that writes is **the person's own act** — the page's controls, and `ao login` and
`ao team start|stop` from the person's own shell, each refused to every session. An agent session
reads, readies the repo and says what is left (*For an agent session told to do this*, below).

## A1. Have a login that offers the flow's models

A team runs its sessions on **logins** of its host, each `<tool>:<name>` (design §4.2b). A login is made
on the **Tools** page (the gear, then **Tools**): **+ Add login** for a tool, then **Sign in** — or, from
the person's own shell, `ao login add <tool> [--name <name>]` and `ao login shell <login>`. The sign-in is
the person's one-time step. Read what a host has with:

```
ao --json tools              # tools[].logins: each login's name, account and state;
                             # tools[].accounts: each account's key and models (models.families)
```

**Read the logins from the JSON, or on the Tools page.** Plain `ao tools` prints each tool's version,
binary and the folders found signed in, then *Not ready to run here*, and no login. A login's name in a
team's list is `<adapter>:<name>` — `tools[].adapter`, then `tools[].logins[].name`, as in
`claude-code:default` — and its `account` is the key of one of the tool's `accounts`, whose `models`
say which models it offers.

A stage's session starts on the first **usable** login of the team's list that offers the stage's
model (signed in, not at its reserve, not `limited`); a team whose list offers no model a stage names
cannot run that stage, and its page says so.

## A2. Pick its flow

A flow is the stages a team runs and each stage's model (design §4.9c). The Flows page (the gear, then
**Flows**) shows the built-ins — **`build`** (one build stage; its builder runs the cadence's
independent review), **`build-review`** (a build stage then a review stage) and **`design-wise`** (a
design stage and its reviews, a build stage and its review) — and the org's own flows; a repo's own
flow lives in the repo and changes by its pull request (§4.9c *A repo's flow changes by a pull
request*). Each stage's brief is picked there too: a standard brief, or one of the person's own written
on the **Briefs** page, with `also:` added to it.

## A3. Make the team: **+ New team**

On the Teams page (the gear, then **Teams**), **+ New team** asks for:

- a **name** — fixed once made: at most 24 characters, letters, digits, `-` and `_`, the first a letter
  or digit, unique in the org compared case-folded. It is the word an entry's `Team:` line carries;
- an optional **label**, what the pages show (✎ changes it later);
- the **repo**, a registered checkout (step 0b);
- the **host**, the home or a node that has the repo (step 0d, §4.4a);
- the **flow**, the built-in `build` chosen.

The team is made **stopped, with an empty login list**, and its page says it cannot run until a login
is added. **A repo's second team needs one pull request** to that repo's own ledger, declaring both
teams on its `Fields:` line (`docs/ledger/README.md` in the repo the teams work; design §4.4 *The move
from one team to two*); the form shows the line to write. Until it is merged the page marks the team
*undeclared in `<repo>`'s ledger* and **its Start is refused**: the page draws **Start** disabled, and
**Start** or `ao team start` answers *undeclared in `<repo>`'s ledger, so its Start is refused*, naming the
line to write (design §4.9d *New team*). Merge the ledger's pull request before pressing **Start**. A repo's
first team needs no pull request.

## A4. Give it its logins, in order

On the team's page, under **Logins, in the order they are tried**: **Add a login** picks one of the
host's logins not yet in the list; ▲ and ▼ reorder, × removes. Every launch takes the first usable login
of the list that offers its stage's model, and a session whose login stops being usable moves down
the list (design §4.9d *The logins, in order*). A login marked *spends money* is metered. A change
applies at each next launch and moves no running session. **For a team on a node** the page reads
the node's logins from its last report to the home: **Add a login** picks one of them, or takes a typed
`<tool>:<name>`, and the page says the team *cannot run* where none offers a stage's model. Until the node
has reported, the page says *not checked* and only the typed one is taken. The
node gets each one by `ao host up` and its sign-in inside it (step 0d). The person may also give the list
from their own shell, `ao team set <team> --logins <tool>:<name>,…`, the whole list in its order (design §4.7
*`ao team set`*).

## A5. Say how much, and when (optional)

On the same page: **sessions at once** for each stage (− and +), and a whole-team limit (**Set one**), or
from the person's own shell `ao team set <team> --at-once <stage>=<n>` and `--most <n>|none`;
and **When it runs** — **Starts** (a checkbox, **start at a reset**, unticked by default: unticked, the
team starts when you press **Start**; ticked, it starts at a reset of the **login** picked beside it, on
the **window** picked beside that; `ao schedule`), **Stops** (*never*, the default, or at a time), **Reserve
priority** and **Holds new work** (design §4.9d *When it runs*, §6). A new team needs none of them: it
runs once started and stops when it is wound down.

## A6. The repo's own rules

A stage's session is told ShiftLead's mechanics, the person's own rules, **the repo's rules**, and the
stage's brief (design §4.9c *What a stage's session is told*). The repo's rules are the brief its
`.shiftlead.yml` names for the role the stage runs as — `designer` for a design stage, `grinder` for a
build stage (`builder` once the first shape is removed), `reviewer` for a review stage, and `techlead`
for the built-in tech lead:

```yaml
roles:
  grinder:  {brief: docs/briefs/builder.md}
  reviewer: {brief: docs/briefs/reviewer.md}
```

What goes in one is *A repo's brief* (step B4); it is a supplement, never the whole brief. Change it by
the repo's own pull request. **A stage reads the files of the team's registered checkout as they stand on
its host's disk** (a node's across the link), at each launch — never the default branch on the forge — so
a merged `.shiftlead.yml` or brief reaches no session until that checkout holds it (pull it there).
**An `org.yml` team of the same name overrides this**: where `org.yml` still defines a team by the
switched team's name, a member line of the stage's role gives its `brief:` as the supplement in place
of `roles.<role>.brief`. Its `profile:` reaches no session — a switched team's session starts on the
login its list picks, never on a profile — but it is still checked, so a `profile:` there that
`~/.shiftlead/profiles.yml` does not declare, or one that runs a shell, stops the stage's start. The
switch-over window removes that block; a leftover or hand-written one is the only way this bites. The tech lead of a switched home is given no primer (`{context}` reads
*none*; TD-2522).

## A7. Start it, and read it

**Start** — on the team's page, or on the team's card on the Sessions page — or, from the person's own
shell:

```
ao team start <team>         # sets the team's started mark; refused to a session
ao team show <team>          # what the page shows: the head, each stage's model, login and entries
```

Start sets the team's **started mark** at the home and starts no session itself (design §4.9d *Started
is a mark the home keeps*): while the mark is set the home starts a stage's session for each pickable
entry the flow takes, up to the stage's number, on the first usable login. A started team with nothing
pickable holds no session and takes an entry the moment one is. A Start on a started team writes
nothing and says so. **The team is started when `ao team show <team>`'s head reads *running*.**

Then, per session, `ao status -v`: its team, its stage's entry, its report line and its `doing` line.

## A8. Wind it down

**Wind down** on the page, or `ao team stop <team>` from the person's own shell, clears the mark: the
home starts no new session, each running one ends its stage, and the entries wait where they are for
the next Start. `ao team stop --now` is refused; a stop time (A5) is the harder stop. **Delete** on the
page removes a team, refused while it is started, while any session of it is live and while it has
entries in a stage.

---

# Part B — a home not yet switched: the first shape

**This part holds only while the home's `settings.yml` has no `cut_over:`.** The switch-over window
(design §4.9e) moves every team defined below to a switched team (Part A), and after it nothing here
is read: no definition, member, lane or profile. The removal of the first shape (TD-2056) takes this
part out with its code.

**What a team is here.** A named definition of sessions to start together: a **manager** and its
**members**, each under a **role**, all of them on **one repo** (a repo has any number of teams; a
**project** is a heading over repos, design §4.9 *Projects*). `ao team start` reads the definition, checks
everything first, then creates the manager and each member with the manager as its controller. Nothing
about a team is stored on a session's record but two strings, `team` and `project`, and nothing
keys on them (§9 invariant 9) — the definition is the whole of it. **One exception, for mail
alone:** the mail gate keys on both badges — its *sideways* edge on `team`, so on a team with no
manager session (the `manager: {role: person}` case below) the badge is the only edge between
members there is, and its *across teams* edge on `project`, so two teams on one project may settle
things by mail (§4.10). Everywhere else the badges are labels.

## B1. Decide where the team runs

A team runs on the machine you start it from, unless its definition carries `host:` — then every
session lands on that **node** (§4.4a). Skip to step B2 if it runs here.

Set the node up by step 0d — its `hosts.yml` entry, `ao host up`, its `env` file and token, and what it
does to the repo's devcontainer hold on either home — with **one `claude` login per profile** the team's
roles name, inside the node:
`docker exec -u <the image's user> -it <container> env ANTHROPIC_CONFIG_DIR=/shiftlead/profiles/<profile>/anthropic CLAUDE_CONFIG_DIR=/shiftlead/profiles/<profile> claude`.
A node whose link is down is not a team you can start — `ao team start` refuses before it creates anything.

## B2. Say where the repo is

A repo is its checkout's directory name, and a checkout registered on this host (a line in
`repos.txt` under the home, design §5 *Repos*) is all a team on this host needs. A **project** is optional: a heading over
repos in `~/.shiftlead/org.yml`, with an optional `title`, which also says where a repo is checked
out on a host the registry does not cover:

```yaml
projects:
  contractmatch:
    title: ContractMatch
    repos:
      contractmatch: {kmaster: ~/contractmatch, contractmatch: /home/kmaster/contractmatch}
      samscrape:     {kmaster: ~/samscrape}
```

The key under a repo is a **host name**, and the value that host's checkout. This machine's
name is `local: {name: …}` in `~/.shiftlead/hosts.yml`, else its short hostname (`hostname -s`). **A repo
sits in at most one project**; a repo in none is a heading of its own. A team's sessions are started
in its repo's checkout, so a repo with no checkout on the host the team runs on is what `ao team
start` refuses on.

## B3. Say what the team is

**A repo's own team goes in its `.shiftlead.yml`** (*Which file*, below), the same keys with no
`repo:` and no `host:`:

```yaml
teams:
  cm-grind:
    manager: {role: manager, name: manager-cm}
    members:
      - {role: grinder, count: 2, name: grinder-cm, lane: [free-pick, owner:grinder]}
```

and `org.yml` places it on a node with `place: {cm-grind: contractmatch}`. The `org.yml` form,
beside `projects:`, takes `repo:` and `host:` as well:

```yaml
teams:
  cm-grind:
    repo: contractmatch          # the one repo the team works: required in org.yml
    host: contractmatch          # omit to run on the machine you start it from
    manager: {role: manager, name: manager-cm}
    members:
      - {role: grinder, count: 2, name: grinder-cm, lane: free-pick}
```

- **`manager:`** — always a mapping. `role` (default `manager`), `name` (default `<team>-lead`), and
  optionally `profile`, `lane`, `brief`, `grants`, `unattended`, `on_call`. **A `manager`-role
  manager is on call by default** (design §6 *A manager on call*): no manager session stands while
  the team runs; the home starts one when a member needs a reading no policy makes (a question to
  it, a permission, a `stalled?` member, one idle with open work) and it is closed once it has acted. `ao team list` marks it
  *manager: <name> (on call)*. `on_call: false` keeps a standing manager instead. **`manager: {role: person}`**
  means *the person manages*: no manager session is started. (`manager: person`, the bare string, is
  refused — *teams.<name>.manager must be a mapping, not str*.) `lead:`, its name until
  2026-09-20 (TD-076), is refused as an unknown key.
- **`techlead:`** — optional, one per team: the go-between that answers teammates' questions
  before they reach you (design §4.9b). `name` (default `<team>-techlead`), and optionally
  `profile`, `brief`, `context`; no `role` and no `grants`. It is started after the manager, under
  it, and every brief in the team names it as `{techlead}`. Without one, questions come to you as
  now. **`context:`** is the seat's **primer** — a path in the team's checkout that its brief reads
  first (`{context}`); `ao team start` says so, and starts anyway, when it is missing. See
  *A techlead's primer* below before the first start with a seat.
- **`members:`** — each is a role and a `count`; `name` is the **prefix**, and above one member the
  sessions are `<name>-1`, `<name>-2`, … Each also takes, as the manager does, `profile`,
  `lane`, `brief`, `grants` and `unattended` — so a member's `profile:` goes on its line, not in a
  `roles:` overlay; any other key is refused.
  **`{team: other-team}` is refused when the file is read**, naming the key: no team holds another
  (design §4.9 *Teams*) — teams that work together are teams on one repo, or on repos under one
  heading, and settle things by mail. Write each team on its own and start each on its own.
- Both take `lane:` and `unattended:` (default true). **`lane:` is one word or a list.**
  `free-pick` means *choose from the ledger by priority*; anything else is a named lane, the
  references that member works — `lane: [TD-041, TD-054]`, or `lane: TD-041,TD-054` — which its
  brief reads as `TD-041, TD-054` (`{lane}`) and works **in that order, stopping at its end**
  rather than free-picking past it. A member with a named lane is out of work when every item
  on it is `done` or `dropped`.
- **A repo with little or no work** (`ao doctor repos` reads its ledger's count): a start whose every
  member's lane holds nothing to pick is refused (step B5), so a `free-pick` team on an empty ledger
  does not start. Run an on-call manager alone (leave `members:` out) or one member, and start it with
  `ao team start <name> --anyway` where a lane it starts is empty.

A team can live in **its repo's** `.shiftlead.yml` under `teams:` instead, and travels with the
checkout. The org file wins a name collision. **Which file:** the repo's, when the team works that
repo from its checkout on the machine you start it from — its `repo:` is unsaid there (the repo
itself; one naming another repo is refused), and its project is the `org.yml` heading that lists
the repo, else none; `org.yml`, when the team nests another, because only `org.yml` says how teams
relate. **`projects:` on a team and `home:` on its sessions**, written before TD-722, are read for
one release with a warning that names the fix (`write repo: <repo>`) where they name one repo, and
the team is refused by name where they name two (design §4.9 *A definition written before TD-722*). A repo's team that should run on a node stays in the repo: `org.yml` places
it with `place: {<team>: <host>}`, and its checkout there is that host's registry entry of the
repo's name (a repo's file never names a host). **A public repo's team goes in `org.yml`**, whatever its
shape and wherever it runs: the repo's file is published with the repo, and with it the definition's
profile and session names.

The keys `.shiftlead.yml` takes are step 0c's, and the `.gitignore` line step 0b's.

**Commit and push the file and that line before the start.** The definition is read from the checkout as it is on
disk, but each session's worktree is cut from `origin/HEAD` after a fetch, so a `.shiftlead.yml`,
a `.gitignore` line or a brief that is only in the main checkout's working tree is missing from
every member's worktree.

**Check a definition on its branch.** `ao team list` and `ao org check` read each registered
checkout as it stands, so a `.shiftlead.yml` written on a branch — where a repo's review rules want
it — is invisible to both until it merges. Run `ao org check --root <worktree>` in the worktree
before the PR: it reads the repo file, and the briefs, primer and role directories it names, at
`<worktree>` in place of the registered checkout, and every other repo as it stands. Fix what it
names on the branch.

### What a lane takes

One function reads the lane words against each entry's header lines (`lane_matches` in
`sessionorc/ledger.py`, design §6 rule 6). What it does, and what it leaves to a brief:

- **`free-pick`** takes a pickable entry whose `Kind:` is `build` or unwritten; **`design-first`**
  a pickable `Kind: design-first` entry (a decision owed to the designer is that `Kind:`).
- **`owner:<word>` narrows the other words** and matches nothing alone: under
  `[free-pick, owner:grinder]` an entry's `Owner:` must be `grinder` **or absent** — an entry with
  no `Owner:` passes. To keep one out, give it an Owner the lane does not name: `paul` (step 0b),
  or any word of the repo's own. **A bare `free-pick` reads no Owner at all**, `paul`'s included:
  only a `Blocked by:` keeps an entry from it.
- **A named lane** (`lane: [TD-041, TD-054]`) matches nothing in code: the member's brief reads it
  as `{lane}` and works it in order, and nothing else holds the member to it.
- **Work orders are in every `free-pick` lane, whatever its `owner:` words**: every open
  **decided** line on the board that is not `fyi` (`board:<key>`) and every red, sync or filing PR
  nobody holds (`pr:<n>`; a filing PR once open a day, §4.4 *A filing PR nobody holds is a work order*). `fyi` is the board's one mark that keeps a line from a team, and it is not a
  decision; nothing marks a decided line *not for a team*, so where a repo has work a team must never
  touch (a private repo, a person's own area), **the briefs are the only fence** for those lines:
  say so under *The lane* in the worker's brief.
- **An entry can sit in a lane and still not be taken**: one **settling** (new, inside its Kind's
  `settle:` window — by default only `design-first`, 5m; a Kind no layer lists settles not at all;
  design §4.4 *A new entry settles before it is pickable*), one **waiting** (an `until <date>` or `event (<name>)` gate in its `**Blocked by:**`, and
  nothing else holding it, §4.4 *An entry says what it waits for*; the retired `**Waits:**` line is not
  read), and one that **needs a team** (`needs_team`: its `Team:` names no team the
  ledger's `Fields:` line declares, or it names none where that line declares two or more, §4.4
  *An entry names its team*) match no lane. `ao repo` says each, so a first start whose lane reads
  empty is read there first.
- **The team's sums leave the person's entries out; a lane does not.** The team card's lane
  lists, the Repo page and `ao repo` count an entry blocked by `decision (paul)` as the
  person's (an `Owner: paul` alone holds nothing) and in none of the team's kinds — but a bare `free-pick`
  member's own pick, and its own count on the card, still take an `Owner: paul` build that is
  pickable. What the pages show is not the fence: block the entry (step 0b).

### A repo over sibling repos

A team is on **one repo**, and every reading of a PR is that repo's: `ao progress done --pr <n>` is
read with `gh` in the team's checkout, `held:` globs match that repo's paths, and the red-PR and
sync-PR work orders and the PR and Doing facets read that repo alone. An umbrella whose work lands
in sibling repos with their own remotes (agent-cadence's `docs/nested-repos.txt`) gives each member
its own worktree or link of each sibling, as `hydrate_worktree.sh` sets them up — and **none of
the siblings' PRs is seen**: a sibling's PR number given to `--pr` is read as the umbrella's PR of
that number. ShiftLead does not read them, by design (§4.9 *Teams*: what spans repos is a project
heading over teams, never one team): a sibling that needs its own gate — its own tests, its own
`held:` — becomes a cadence repo with a team of its own under the umbrella's project. Where a
sibling stays without one, a team lands a sibling change as **paired PRs**, written into its
briefs: the sibling PR carries the change and its review, then an umbrella PR moves the ledger
entry and links the sibling PR by its URL, and the umbrella PR is the one `--pr` names and the
flow reads. The siblings have no gate there but the review the brief asks for.

## B4. Say what the roles are

A role is a preset: a brief, a lane, grants, a profile, an icon. Some of the built-in ones (`ao roles`, below, lists
every role the repo resolves) are —

| role | brief | grants |
|---|---|---|
| `manager` | the package's `manager.md` | `control` |
| `grinder` | the package's `grinder.md` | none |
| `hunter` | the package's `hunter.md` | none |
| `techlead` | the package's `techlead.md` | none |
| `auditor` | the package's `auditor.md` | none |
| `designer` | the package's `designer.md` | none |
| `plain` | none | none |

(`lead` and `orchestrator`, the manager's old names, are unknown roles.)

— and a repo overrides any key in its `.shiftlead.yml`:

```yaml
roles:
  grinder: {brief: docs/briefs/grinder.md, lane: free-pick, profile: grind, icon: wrench}
  manager: {brief: docs/briefs/manager.md, grants: [control]}
controllers: [manager-cm]
ledger: notes/ledger.md          # unset: agent-cadence's ledger path
commands: {test: make test, lint: make lint}
```

Resolution is lowest first: the package's built-ins, then an org-wide `roles:` overlay in
`org.yml`, then the repo's own — each overriding **per key**, so a repo that sets only `brief`
keeps the built-in's grants. A `brief:` path is relative to the repo root. **A repo's brief is a
supplement, never a replacement** (design §4.8): the package's template is always the brief, and
the repo's file is filled into its *This repo's rules* section — see *A repo's brief*, below. At
the start a brief's placeholders are filled: `{lane}` with the member's lane,
`{techlead}` and `{manager}` with the ids those sessions take, `{context}` with the seat's primer —
each `none` where there is nothing to name (an empty lane reads `(none given)`).

**A `profile:` must already exist**, in `~/.shiftlead/profiles.yml` — it is an account of a tool,
not a word you may invent, and `ao team start` refuses a name that is not declared:

```yaml
default: paul
profiles:
  paul:  {adapter: claude-code, account: paul,  model: opus,   config_dir: ~/.claude}
  grind: {adapter: claude-code, account: grind, model: sonnet, config_dir: ~/.claude-grind}
```

With no file at all there is one implicit profile, `default`, on the tool's own config directory —
so a team that names none works, and a team that names `grind` needs the block above **and** a
`claude` login inside that `config_dir`, which is a person's one-time step and nobody else's.
**`ao team start` does not check that login**: a profile with none starts every session on the
tool's first-run screen, each `needs-you`. Check it before the first start — `claude` run with
`CLAUDE_CONFIG_DIR` set to that `config_dir` opens signed in, or on the login screen.

Check what resolves, from inside the repo:

```
ao roles
```

### A repo's brief

The built-in templates hold every shiftlead mechanic — the lane loop, claims and leases, the
cadence review and merge, asking and outcomes, the declarations a run ends with, the usage gate's
pause, the never-list of `ao` verbs — and move with the package on every promote. They name no
repo's layout: where a brief needs one it holds a slot — `{gate}`, `{merge}`, `{board}`, `{ledger}`,
`{ledger_check}`, `{test}`, `{lint}`, `{design_dir}`, `{cadence_rules}` — filled at the start: the cadence's
(`{gate}`, `{merge}` (cadence step 5's line), `{board}`, `{ledger}`, `{ledger_check}`, `{cadence_rules}`) with agent-cadence's paths and the
repo's `.shiftlead.yml` `board` and `ledger`, the repo's own (`{test}`, `{lint}`, `{design_dir}`) from its
`commands` or its checkout, else the seam's own sentence (*no test command: run what the repo's README
says*), never empty (design §5 *The seams*). The cadence's rules have two slots: `{cadence_rules}` is a phrase that
fits inside a sentence (where to read the rulebook's §1–§4), and `{cadence_guide}` a block holding agent-cadence's one-page
guide for the role's `guide:` (`builder`, `reviewer`, `designer`, `auditor` or `session`), or the words that say where
to read it. A supplement needs neither, since the template around it holds the block already; a role directory's template
that wants the guide puts `{cadence_guide}` on a line of its own under a heading of its own. **A repo whose standing rules, scratch tools or reviewers differ says so in its own
brief**, and only that. Wherever it is given — a member's or manager's
`brief:` in the team definition (which takes the slot in place of the role's), a repo's
`roles.<name>.brief`, or `ao new --role <r> --brief <path>` — it is filled under *This repo's
rules*, and **where it and the template disagree, the repo's wins**, except that it may add to the
never-list and never take from it. What the host agent enforces (the usage gate, the restart
ceiling, the permission gate) no brief moves. A role the package ships no template for takes its
brief whole.

A skeleton — one short section each, and nothing the template already says:

- **First reads** — the files to read before anything, beyond `CLAUDE.md` and the cadence rules.
- **Where it works** — the branch naming, the default branch, anything about worktrees the repo
  does differently.
- **The gate** — what a PR needs beyond `commands:` and agent-cadence's gate: who reviews and who merges which
  PRs (e.g. *anything under `src/core/` waits for the techlead*).
- **Standing rules** — what is never done here: deploys, destructive data operations, files with
  their own line endings, what waits on the person, whole areas the team leaves alone.
- **The lane** — what a `free-pick` excludes in this repo, or the context a named list needs.
- **Asking** — only if it differs from the template's (a techlead, else the person).

`ao team start` and `ao new` say, and start anyway, when a repo's brief repeats one of the
template's headings — the sign of a whole brief not yet cut down to the repo's own rules — and
`ao team start` says the same of a clock time or a run number in it: a brief describes the job,
not the run (design §4.8), because the start is also the restart.

### A techlead's primer

A techlead starts cold, for one batch of questions, and sees only the asker's framing; a design
of any size cannot be read per fill. So the seat reads a primer first — this repo's is
`docs/briefs/techlead-context.md`, a model for another's (design §4.9b *Its standing context*).

- **It is an index, never a source.** An answer cites the document the primer pointed to, read
  there; the primer itself is never cited, so a stale one can misdirect a search and cannot
  become an authority.
- **What goes in:** what the project is, in a page; its parts and which depends on which; who may
  do what; how a change lands (review, merge rights, what is never touched); the questions already
  decided, each with **where it is written**; and what always goes up. Two to three thousand
  words — it is read on every fill.
- **What stays out:** anything that would be quoted as the answer itself; anything that changes
  weekly (the ledger's contents, who is working on what); secrets.
- **When:** before the first `ao team start` with a techlead seat; and again in the PR that
  changes the architecture, a standing decision or the merge rules — that PR updates the primer,
  and its fact-check reads the primer against the change.
- **Who:** a session of **that** repo with its design in front of it, or the person — never a
  session reaching across from another repo, which knows neither its decisions nor its never-list.
- **Held to its pointers by a test** where the repo can — shiftlead's `tests/test_primer.py` holds
  four pointer checks, each a few lines in any language: every design section the primer names is a
  heading in the design; every invariant it names is in the design's invariant list; every path
  it names exists in the repo; every ledger id it names is an entry in the ledger or its archive.
  Its other tests hold this repo's primer to its own wording on rules that moved (where a team and
  the protected files are defined, what starts and ends a stage's session); another repo's primer
  copies the four, and adds such a test only for a rule of its own.

## B5. Start it, and read it

```
ao team list                 # every definition, its source file, and whether it is live
ao team start cm-grind       # every check first, then the manager, then each member
ao team status cm-grind      # each member with its state, lane and report line
```

`ao team start` is **all or nothing**: every check runs before any session is created, so a bad
definition costs you nothing. A name a **live** session already holds refuses the whole start; a
name an exited or closed session holds is **superseded**, which is what makes `start` the restart
too. `-p/--profile` overrides the profile for every session in the team. A start whose every
member's lane holds nothing to pick is refused, saying so; `--anyway` starts it all the same.

Then, per session:

```
ao status -v                 # grants, team, project, under (its controllers), members, stop time,
                             # the tool's title, the model, its report line, findings, out of work,
                             # its `doing` line and unread mail — whichever of those it has
```

For what a **role** resolved to, read `ao roles` in the repo; `ao status -v` shows what a session
*is*, not the preset it came from.

## B6. Stop it

```
ao team stop cm-grind                 # wrap up the members, then the manager; the home closes each member once it settles
ao team stop cm-grind --now           # kill instead of asking
ao team stop cm-grind --close         # the command also closes each member that settled clean and pushed
```

The stop asks each member to finish what it holds, waits for each to go idle (`--timeout`, default
300 s), then sends the manager its wrap-up. A wrapped-up Claude Code worker sits idle rather than
leaving, so the stop marks each member it wrapped up, and **the home closes each marked member once it
settles**, with or without `--close` (design §4.9a *A wind-down closes its members*). Each close is
held to the same check: a member with uncommitted or unpushed work, or whose git state is not known
yet, is left open as an Inbox row and closed the tick its work reads pushed; one on a dialog is left
for you. The manager is closed after its last member.

`--close` adds the close inside the command: each member that settled clean and pushed within the
wait is closed at once, and any it left open is named, so `ao team start` can run again under the
same names straight away rather than after the home's close.

**One member back** (design §4.9a *One member back, today*). Mail to an exited member waits in its
inbox and starts nothing: only a seat is filled by a question. To bring one member back into a
running team: **Restart** — on its restart row, in its card's *more ▾*, or `ao restart <id>` —
which puts it back in the team's run as its launch record started it, unattended and on a fresh
prompt, with its mail kept (a person's alone: a session is refused); for a record with no launch
record, **Resume with changes…** on its card with *Unattended* ticked — **Resume** alone
starts it attended — which supersedes the record in place and keeps its mail; or the team's
**Start**, which brings the whole definition; or **Members…** on the team card → **Add member** of
the same role, which edits `org.yml` and creates it fresh under the manager.

---

## For an agent session told to do this

You are reading this because someone ran `ao team --skill`. The rules of `ao --skill` still apply —
they are about behaving inside a session; these are about setting one up.

1. **Tell the shape first** (*Which shape this home runs*, above), and follow that part alone. A
   definition written for Part B on a switched home is read by nothing, and Part A's page is disabled
   before the switch-over.
2. **Read before you write.** `ao team list`, on either home, lists the teams there are; on a switched
   home `ao team show <team>` reads one of them, `ao builtins show` the built-in seats and `ao --json
   tools` (its `tools[].logins`, A1) the logins; before it, `ao roles` the roles. A team that already
   exists is changed, not made again under a second name.
3. **On a switched home every write is the person's.** **+ New team**, Start and Wind down are the
   page's controls; the login list and the numbers are the page's controls or the person's own `ao team
   set`; and `ao login …`, `ao team start|stop` and `ao team set` are refused to a session, as the page's
   writes are. What is yours: the repo's readiness (step 0b, a ledger entry's header lines by its
   own pull request), the ledger's `Fields:` line for a repo's second team (A3), and the repo's
   supplement in its `.shiftlead.yml` (A6) — each by the repo's pull request, each merged before the
   Start. Until the `Fields:` line declares a repo's second team, that team's Start is refused (A3);
   **nothing refuses a Start** for a missing supplement or header line, so check those two yourself. Pull
   each into the team's registered checkout too, since a stage reads that checkout's files on disk, not
   the merge (A6). Before **+ New team**
   check that the repo is served (step 0b): a switched home makes a team on an unserved repo but
   refuses its Start until the repo is served. Then tell the person, in one list, what is left for them to press (A1–A5, A7), and end your
   turn. Once they say it is started, read `ao team show <team>`.
4. **Before the switch-over: write the definition, then check it, then start it.** `ao org check
   --root <worktree>` before the PR, `ao team list` after the merge (*Check a definition on its branch*,
   step B3): each fails loudly on a malformed file and names the key; fix it there rather than at
   `start`.
5. **Never invent a host, a repo path, a login or a profile.** A repo with no checkout on the host the
   team runs on — in its registry or under its `projects:` heading — is a refusal, not a guess — ask
   the person for the path. A login is one `ao --json tools` lists under `tools[].logins`, named
   `<adapter>:<name>` (A1); before the switch-over a `profile:` in a
   role or a member must be a key in `~/.shiftlead/profiles.yml`, and `ao team start` refuses one
   that is not.
6. **The one-time human steps are not yours**: a login's sign-in, a profile's `claude` login, a node's
   `env` file, anything that needs a credential. Say which are outstanding and stop.
7. **Report what you did with the tool's own words**: paste `ao team show <name>` (before the
   switch-over, `ao team status <name>`). Do not summarise a state you did not read.
8. **`ao --json` on every call** when you are parsing, never prose (`ao --skill`).

## Where this leaves the older documents

`docs/briefs/README.md` covers the one case this does not: a **single** worker launched by hand
with `ao new`, and the membership pitfall that comes with it. Design §4.9 is the spec this recipe
is a path through; read it when a key here is not enough.
