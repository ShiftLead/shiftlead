# TD-3604: the home and ao read and write entry IDs with a repo's short name

Builds TD-3604: the home and `ao` read, key and write entry IDs that carry a repo's short name (`SL-004`), per design §4.4 *An entry's id carries its repo's short name*, the screens excepted (TD-3605). In a repo with no `Prefix:` line nothing is meant to change. #7040, the agent-cadence pin it needs, is merged.

- `sessionorc.entryid` reads an ID by its shape where only an ID can stand, and by the text's own repo's prefixes in prose.
- `sessionorc.entryref` turns a typed ID into its entry's spelling: `progress`, `finding`, slice, mail `about`, `--lane`, `ao rank`, `ao stage show`, `ao card`, `ao td done`/`design`, **Lift the hold** and `--carried-to`.
- Claims and leases compare by repo, then by number.
- Board items' `Context:`, branches, the text check, the history and synopsis file names, the feedback scrub and `docs/promote.md` follow.

## UI check
The changes under `src/shiftlead/ui/` are in how rows and cards are found, with nothing meant to look different, so no screenshot is committed. On a scratch home:
- `page_widths.py` on `/queue`, `/inbox` and `/`, at 390×844, 844×390, 820×1180 and 1440×900 in both themes and at 360, 721 and 1101 px: nothing found on any of the three.
- Queue find for `TD-002`: the drawn IDs narrowed from TD-001..004 to TD-002; no page errors.


🤖 Generated with [Claude Code](https://claude.com/claude-code)
