# The live copy is promoted, not edited (TD-062, 2026-09-17)

The systemd units and every session's `ao` run a **non-editable** install in
`~/.local/share/shiftlead-venv`, so a merge, or a branch checked out here, changes nothing that is
running. Until 2026-09-17 the install was editable: one merged RPC change broke `ao progress` for
every worker for 31 minutes, and any branch checked out in this checkout was live at once.
**The home promotes** (design §6 *Promote*, TD-132): it reads `.shiftlead.yml`'s `promote:` block and makes
main's head live on the person's press — **Promote** on the Queue (the promote line, or the promote row under **Also for you**), or `ao promote shiftlead` from
the person's own shell (refused to every session but that shell; an agent started by hand in it passes the gate, and
presses it no more than any other agent) — or by its own policy when `auto` is on (the Settings page),
once main's head reads green. It installs from a detached worktree at main's head (TD-2314), so neither the install
nor a person's press asks what branch or changes this checkout holds. `auto` can wait on them: the home starts its
precheck on main only where this checkout is on main's head with no tracked file changed, so while main's head has no
`cadence/precheck` status yet, a branch or a changed tracked file here (a memory edit among them) holds the policy
(design §6 *The precheck on main*).
Once `check` reads the commit, the home runs `.shiftlead.yml`'s `smoke:` (`scripts/smoke.py`: five pages — Sessions,
Inbox, Queue, the shiftlead Repo page and Settings, as design §6 *This repo's smoke* lists them — and `ao`'s reads),
and a failed smoke puts back what was live (design §6 *The smoke*); its browser half wants
`~/.local/share/shiftlead-venv/bin/python scripts/smoke.py --setup`, run once by hand.

**The pair by hand** is for a first install, before the host agent runs, and for when the home cannot promote
because no press can run: the host agent does not answer, or neither the Queue's **Promote** nor `ao promote` runs (an `ao`
or a host agent gone while a promote replaces it is no such case until 20 minutes have passed since that promote
started); the person types it themselves, in a terminal outside ShiftLead or a shell pane of theirs (Open shell
here needs a host agent that answers); a `!` line in a ShiftLead-run session runs as that session, where
`ao promote` is refused but the pair runs (`ao service install` finds the user's manager itself, TD-2420). It
installs from this checkout, so only with `main` clean and current. Never promote from a feature branch. No agent
promotes — not a lead, a worker or a seat, and not the anchor session, whoever asks it: it presses no `ao promote` and runs no pair, and answers a request to promote with the
line for the person to type (design §6 *Who runs the pair by hand*).

```bash
V=~/.local/share/shiftlead-venv/bin
$V/pip install --upgrade '/home/kmaster/shiftlead[ui]' && $V/ao service install
```

`pip` rebuilds a local directory even at an unchanged version and picks up a new dependency; the
pair replaces client and host agent together and restarts both units (sessions live in tmux and
survive it), and writes the wheel of what it installed to `~/.shiftlead/wheels/`, which is what a
container node is provisioned from (`ao host up`, design §4.4a). A session's `PATH` carries no live interpreter:
`~/.shiftlead/bin` holds `ao`, `agent-cadence` and `shiftlead-hook` alone and `python3` is the machine's own, so
`pdm use` names a Python by its own path, and the venv's tools (`pytest`, `ruff`, `pip`, …) are run through a repo's
own environment or the person's `PATH`, never found by name in the venv (design §4.1, TD-3344). One thing
is still read from a checkout: a role's file under `docs/briefs/` (`.shiftlead.yml`'s `roles:`), which a stage's, an
audit's or a job's session gets from the team's checkout as it stands at the launch, and a seat's fill or a restart
on the home gets as merged, at origin's default branch (design §4.9d *Where a switched team's repo rules are named*).

**Before a repo takes a short name** for its entry ids (design §4.4 *An entry's id carries its repo's short name*),
the home and **every node** are promoted to a build that reads such ids: an older one reads `SL-1` as no entry.

**Going back** (design §6 *A rollback*, TD-226): `ao promote shiftlead --back`, or `--sha <commit>` for a
commit of `origin/main`, makes that commit live from a detached worktree and leaves this checkout as
it is; the policy then promotes nothing for the repo until a Promote concludes, which ends the hold.
A rollback to a commit older than `8841800` (#757) is concluded by code that knows no hold, so turn
`auto` off first on the Settings page. **When the live copy does not
start**, or `ao` does not run, so that no press can go back (the page presses none), the person goes back by hand —
the same tree, then the pair with its path, typed the same way. It writes no hold, and the pair restarts the host agent, so turn `auto` off first
(`settings.yml`, or the Settings page once it answers) and on again once main holds the cure:

```bash
R=/home/kmaster/shiftlead T=~/.shiftlead/promotes/shiftlead/tree V=~/.local/share/shiftlead-venv/bin
git -C $R fetch -q origin && git -C $R worktree remove --force $T; git -C $R worktree add --detach $T <commit>
$V/pip install --upgrade "$T[ui]" && XDG_RUNTIME_DIR=/run/user/$(id -u) $V/ao service install
```

The going back may install a commit older than TD-2420, whose `ao service install` cannot find the user's manager
where the environment has no `XDG_RUNTIME_DIR`, as a shell pane or a `!` line may have none.

## A second machine on one repo

Before a second home's first **Start** on a repo, promote **both** machines past TD-3960's build (design §4.4c *An older
build*). A home on a build before it lets no second home in, and one older than TD-3956 reads no homes' file at all, so
it starts teams whatever the other has done.
