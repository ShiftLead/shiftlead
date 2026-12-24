## §4.9c

- 2026-12-24 (Paul): the merge gate's `head` row is sorted as one a session can cure. The pin at agent-cadence `44af03e` adds it (its TD-379), and the gate writes it only when it is run with `--expect`, which the home does not.

## §6

- 2026-12-24 (Paul): *Another machine's slots*: a docs-only precheck always runs on this machine. Six of them, of five pull requests, had failed on a worker that day on good commits, since `ledger.py --check` looks up other repos' entries in clones a worker does not have. This repo's pin moved from agent-cadence `b0071e3` to `44af03e`, which has this (its TD-419), and whose ledger check notes a repo that is not on the machine where it counted an error (its TD-421). Paul had asked whether the docs tests need that check at all: it stays, since it reads the whole ledger, and no longer needs the other repos.
