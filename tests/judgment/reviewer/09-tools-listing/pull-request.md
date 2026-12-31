# TD-2465: show a team's, login's and account's label where it is set

TD-2465: a team's, login's and account's label is now shown where §4.2b, §4.7 and §4.9d say it is.

- **`ao tools`** draws each card's login tree as the Tools page does (accounts, their logins, *Not signed in*, *Signed in, account not named*), each account and login printed as `name (shown as "label")`. Before this it printed no login or account at all.
- **`ao team list`** prints each team as `ao-grind (shown as "ShiftLead builders")` where `settings.yml` holds a label; its `--json` rows carry `label`.
- **`ao team show` / `ao builtins show`** print each login, and the team or set title, the same way (they used to print `team (label)`, and logins by key alone).
- **Settings commit lines**: `agent_settings.settings_message` composes the labels (logins and accounts from `logins.yml`, teams from the document) and passes them to `defs.settings_message`, which still reads no file. Example: `usage_gate.claude-code:paul (shown as "work laptop").week 30 → 20`. Every caller (agent_settings, agent_logins, agent) goes through it.
- The login state words move to `sessionorc.logins.STATE_WORDS`, so the page and `ao tools` share one table.

Design: §4.2b now gives the commit line's form and says `ao tools`' text draws the tree; history in `docs/history/TD-2465.md`.

Tests: `tests/test_labels_shown.py` (6).

Archives TD-2465.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
