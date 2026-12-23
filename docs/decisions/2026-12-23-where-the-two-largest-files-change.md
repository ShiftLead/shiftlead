# Where the changes to the two largest Python files fall (2026-12-23)

**Status:** a measurement, for TD-3442. TD-3698 repeats it thirty days after the last slice.

**The answer.** In the 30 days to 2026-12-23, 581 merges touched `src`: 116 of them `ui/app.py` and 92 `agent_tick.py`. About half of
each touched one part alone (58 and 57), so a file for each part would have kept them apart. More than half of `ui/app.py`'s touched its
imports, mostly the names it re-exports, and 16 touched nothing else.

`src/shiftlead/ui/app.py`, 9,332 lines:

| part | merges | lines |
|---|---|---|
| imports and re-exports | 61 | 660 |
| the readings the pages share | 32 | 1,198 |
| Sessions, Focus, transcripts | 23 | 924 |
| Settings | 18 | 519 |
| Inbox | 14 | 1,030 |
| what stays (`create_app`'s middleware, compression, `main`) | 13 | 306 |
| the Repo page | 11 | 345 |
| teams and built-in sets | 11 | 456 |
| what the route modules share | 9 | 404 |
| New session | 9 | 742 |
| Queue | 8 | 224 |
| events, terminal, Help | 7 | 465 |
| Tools, Briefs, Flows | 7 | 355 |
| entries | 6 | 730 |

`src/sessionorc/agent_tick.py`, 10,576 lines:

| part | merges | lines |
|---|---|---|
| what stays, the first shape's passes among it | 56 | 5,724 |
| seats | 30 | 1,049 |
| imports | 22 | 145 |
| the disk sweep | 22 | 968 |
| the tick's own list | 9 | 211 |
| stuck work | 8 | 467 |
| the repos' reading | 7 | 446 |
| the usage gate and stop times | 5 | 332 |
| the usage readings | 4 | 334 |
| memory | 2 | 78 |
| the tools' readings | 1 | 229 |
| run logs | 1 | 105 |

**How it is counted.** A merge counts once for each part whose lines it changed; lines it only removed count at the place they stood.
A part is a list of function names, in the script, so *what stays* also holds any function the list misses.

**What it cannot say.** Whether a merge that touched two parts would still touch two files: a rule and the step that writes its answer
will often change together. So the count of merges on `agent_tick.py` should fall by less than the parts' own counts suggest.

**The other large files, the same day**: `ui/static/app.js` 13,901 lines and 82 merges, `cli.py` 8,613 and 109, `agent.py` 6,664 and 103.

**The script** is [`where_changes_fall.py`](2026-12-23-where-the-two-largest-files-change/where_changes_fall.py), run by hand from a checkout
with `origin/main` fetched, in about 15 seconds. What sessions read of these files is TD-3441's measurement, in
`2026-12-23-what-reading-source-costs.md`.
