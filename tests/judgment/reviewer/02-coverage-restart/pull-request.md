# TD-3202: a coverage measure begun again ends the tool an earlier host agent left running

TD-3202. An audit's coverage tool goes on running when the host agent restarts under it, and the new agent began the measure again beside it: two suites in one tree, the first under no suite slot, both writing one report.

- While a tool runs, its pid and start time are kept beside its report (`<tool>.run.json`).
- A measure, before it waits for a slot, ends each run it finds there (`ownscope.end`): its scope, then its process group, only while the pid's start time is still the one kept. It waits until none of the run is left.
- A run still there after a minute ends the audit's run `other`, with the home's board line, rather than being measured beside.
- Design §4.9c says it; the dated fact is in `docs/history/TD-3202.md`.

**Tests:** a tool started by `run_tool` in a process then killed alone (as the unit's `KillMode=process` does) is gone, its child too, before the slot and the checkout; a pid whose start time differs is not signalled; an unreadable run file; a run that will not end; the scope's wait. Also run by hand against a real systemd scope holding a process that had left the group: everything in it was gone when `end` returned.

No page changes.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

