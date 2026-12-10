---
name: unattended-workers-run-inside-shiftlead
description: Paul wants hand-launched workers for ShiftLead run as ShiftLead sessions (ao new --unattended --role grinder --lane TD-n), never from a laptop-bound terminal
metadata:
  type: feedback
---

Launch an unattended worker for this repo by hand as a ShiftLead session with
`ao new -w <name> --unattended --role grinder --lane TD-n <name>` (`docs/briefs/README.md`), not via the
samscrape `tdgrind.sh` supervisor or a terminal on Paul's laptop. `--role` fills the package's template with
the role's file that `.shiftlead.yml`'s `roles:` names; never hand a repo's file over whole with `--prompt`,
since it is a supplement with no lane loop or never-list of its own (TD-2777). First one: `tdgrind-ao-1`,
2026-09-09.

**Why:** Paul said on 2026-09-09 "our tdgrind sessions should be in agentorc so we can close
this laptop". An ao session lives in tmux on kmaster and shows on the Team; a VS Code terminal
dies with the laptop. Also: in auto mode the permission classifier blocks writes outside the
repo (`~/.tdgrind-agentorc`, crontab), so the supervisor route could not be set up anyway.

**How to apply:** each role's file is in `docs/briefs/` (see its README). A brief names no stop
time (TD-042): `ao new --until <time>` sets one, and the usage gate is the host agent's. The worker
avoids live `ao`/service commands: it runs inside the ShiftLead it would be poking.
