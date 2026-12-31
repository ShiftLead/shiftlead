# TD-2774: a Claude Code folder holding only an API key reads signed in

TD-2774: design §4.2b *A login's state* draws a login with no identity whose `credentials_ok` answers True as *signed in*, an account of its own, and names an `ANTHROPIC_API_KEY` in the folder's `settings.json` as an example. The Claude Code adapter's `credentials_ok` read only `claudeAiOauth`, so such a folder answered None and drew *not signed in*, and no pick used it.

- `credentials_ok` now answers True where there is no OAuth record and the folder's own `settings.json` sets a non-empty `ANTHROPIC_API_KEY` in its `env` (`_folder_key`). Only the folder, as the design's example says: the host agent's environment and `apiKeyHelper`, which `_key_set` counts for a metered profile, are not taken. An OAuth record, where there is one, still answers (a dead one stays False).
- No design change: the code now does what §4.2b says.
- Test: `tests/test_claude_adapter.py::test_a_folder_holding_only_an_api_key_reads_signed_in_an_account_of_its_own`, through `logins.state`.
- The entry is archived here.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
