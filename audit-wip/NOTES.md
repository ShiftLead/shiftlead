# Tests audit run, paused by the usage gate (not for merge: drop before filing)

Base ac85db97843a. Nothing filed, no id reserved.

Done: all 184 uncovered lines assigned to 12 entries in data.py (check.py confirms: none missing, none extra).
Mutation: mut.jsonl (60 guards), mut2.jsonl (survivors on wider tests); mut3.jsonl (round 2, stopped part way).
pytest exit 2 here means killed (-x with xdist). Use -n 3 (no suite slot) and this worktree's .venv.

Confirmed survivors so far, to add to the entries:
- src/sessionorc/agent_promote.py:118 (_live_ref_leave ask): `_does_shared_work(root) is not True` -> False, 196 tests pass.
- src/sessionorc/agent_tick.py:6995 (_queue_due): the counts comparison -> False, 970 tests pass (#7156).
Looked at and equivalent, not findings: agent_homes.py:189, agent_promote.py:155, entryid.py:229, transcript.py:207.
Killed on wider tests: agent.py:6195, agent_homes.py:186 and 351, agent_tick.py:3163 and 8355, paths.py:36, cli.py:2349.

Next: read mut3.jsonl, finish the remaining guards (rerun mut3.py), blame each survivor, then reserve ids,
file the entries with ledger.py new/edit on a tdNNN branch off origin/main, fact-check, ao stage end.
