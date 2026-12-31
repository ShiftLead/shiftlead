# TD-4101: the team page never calls a held one-list audit due

A `list:` audit's next round on the team page was read from the team's own run record and its clock alone, so it could read *due now* for a start the home will not make.

It is now read from the repo's newest run under the audit's key, by the same rules the pass uses (`repo_newest`, `list_open`), and says what holds it: *running now*, *waits for <team>'s run*, the time left in a young repo, or *waits for the last list*. The read writes nothing; a list closed unmerged is still the pass's to drop. `rpc_team_show` hands over the started marks, the sessions and the snapshotted nodes.

Design changed: §4.9d *The page* and the §4.5a route-map row. Nothing under `src/shiftlead/ui/` changes.

Tests in `tests/test_team_show.py` hold each hold; with the `list:` branch turned off, four of them fail.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
