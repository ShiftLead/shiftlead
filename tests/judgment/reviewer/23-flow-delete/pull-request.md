# TD-2583: a flow a switched team picks or an open record uses cannot be deleted

## TD-2583: a flow a live team runs can no longer be deleted

`flow_save.running` read teams through `with_home_settings`, which only applies a setting to a team the org file or a repo defines, so a switched team that only `settings.yml` holds was missed, and nothing looked at open stage records.

- `running` now also reads `settings.yml`'s every `teams.<team>.flow` (`picked`), and refuses when the file is there but cannot be read.
- `delete` takes `held`, the entry ids of open records written under the flow in any registered repo (`held`), and refuses naming them.
- Design §4.5a's Flows page **Delete** row says both; the dated line is `docs/history/TD-2583.md`.
- Tests: a team only the setting holds refuses the delete (and another team's pick does not); a broken `settings.yml` refuses it; an open record refuses it, a closed one or one under another flow does not.
- The entry is archived in this PR.

No page under `src/shiftlead/ui/` changes (the refusal is the RPC's words, which the page already shows), so there is no UI check.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
