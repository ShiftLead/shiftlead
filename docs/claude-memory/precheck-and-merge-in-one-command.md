---
name: precheck-and-merge-in-one-command
description: "The precheck takes minutes and main moves the ledger under it: run precheck, the cadence check and the merge as one background command, so a green run merges before main moves again"
metadata:
  type: feedback
---

Since TD-1035, PRs are gated on `cadence/precheck`, which the session records with `agent-cadence run precheck.py --pr N`. It runs the suite on eight workers (`pdm run test` is `pytest -n 8`, TD-1068) and still takes minutes; a docs-only PR runs the narrower `[precheck-paths]` command (TD-1483). On 2026-10-26 a ledger-only PR (#2408) was prechecked six times:
- two flaky failures of TD-1050's container test, and one of `test_a_restart_is_written_afresh`, which passes alone;
- two green runs, after each of which main had moved the ledger, so the PR conflicted and every rebase needed a new precheck.
The sixth merged because precheck, gate and merge ran in one command:

```bash
agent-cadence run precheck.py --pr N > pre.txt 2>&1; echo "precheck $?"
m=$(mktemp -d); agent-cadence run check_cadence.py --pr N --trailers "$m/gate"; agent-cadence run forge.py squash-message N --gate "$m/gate" --out "$m" && gh pr merge N --squash --match-head-commit "$(cat "$m/sha")" --subject "$(cat "$m/subject")" --body-file "$m/body"; r=$?; rm -rf "$m"; (exit $r)
gh pr view N --json state -q .state
```

The second line is cadence step 5's line (TD-233): the gate hands its reading to `forge.py squash-message`, which refuses a gate that did not pass, so its `&&` is the gate and the squash ends in `Merged-by:`.

Run it in the background, after the PR's `headRefOid` matches the pushed head.

**Why:** separate steps leave minutes between green and merge, and main moves every few minutes (before TD-1195's split, the ledger's Summary table with it).

**How to apply:** fold review evidence and the fact-check in before the precheck, so it runs on the final head. Never run two prechecks at once (TD-1052 fills `/tmp`). A flake in a test the PR does not touch is rerun, and named in the ledger if it is new. See [[gate-a-merge-on-the-checks-exit-code]], [[summary-table-conflicts-resolve-row-wise]].
