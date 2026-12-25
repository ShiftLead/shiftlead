# Grok Build's conformance fixtures

Captured from the real tool, never written by hand (design §4.3 *The conformance suite*). `manifest.json`
says what the adapter reads off each (TD-1637 slice 13), and `tests/test_grok_hook.py` reads the hook captures
through the state feed's `translate` as well.

- `captured/hooks.jsonl` (Grok Build 1.0.77 `50ca579fa996` on kmaster, 2026-11-14, TD-1637 slice 9):
  every hook payload, unchanged, one per line, that a capture-only hook file (`hooks/cap.json`, the thirteen
  events `HOOK_EVENTS` names, `cat >>`) recorded in a scratch copy of the signed-in `grok-conformance` home,
  the tool on a private tmux server (160×45) in a scratch git directory, launched with the adapter's
  `LAUNCH_ENV`, `--session-id 11111111-2222-4333-8444-555555555555` and `--permission-mode default`, on the
  tool's default model. In order: `SessionStart` (`source` `new`); a prompt that ran `touch made.txt && ls`
  with no prompt (`UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop` `end_turn`); the mode cycled
  with Shift+Tab back to the footer's unlabelled mode; a prompt whose `rm … && mkdir …` raised a
  `Notification` `permission_prompt` (`message` *Tool permission requested*) before its `PostToolUse` and
  `Stop`; `/clear`, which fired a `SessionStart` (`source` `new`) with a new `sessionId` and no
  `SessionEnd`; and `/exit`, which fired the new conversation's `SessionEnd` and `Stop` (both `reason`
  `shutdown`), then the first conversation's `SessionEnd` and `Stop` (`shutdown`) after them; no
  `shutdown` `Stop` carries a `promptId`. No subagent, question
  tool or `StopCancelled` is in it.
- `captured/hooks-subagents.jsonl` (Grok Build 1.0.77 on kmaster, 2026-11-13 local, TD-1637 slice 12): the same
  capture-only hook file in a fresh scratch copy of `grok-conformance`, launched as above with `--session-id
  22222222-3333-4444-8555-666666666666`, on the tool's default model (the data-sharing opt-in left unanswered,
  off by default). In order: a prompt whose subagent ran `mkdir sub2 …` with no prompt (`spawn_subagent`,
  `SubagentStart`, the child's `UserPromptSubmit`, tool events, `SubagentStop` and its own `SessionEnd`
  `shutdown`, all with `subagentType`); a prompt whose subagent ran `rm a.txt && mkdir sub3`, raising a
  `permission_prompt` on `spawn_subagent` and one on the child's command — both on the **parent's** `sessionId`,
  with no `subagentType` — each answered *Yes* with Enter; an `ask_user_question` (`PreToolUse`, then a
  `Notification` `elicitation_dialog`, answered *Blue*); a background subagent running `sleep 120`, killed by
  `kill_command_or_subagent` (its `task_id` the `subagentId`), which fired no `SubagentStop`, only the child's
  `SessionEnd`; and `/exit`.
- `captured/panes/*.txt` and `captured/titles.json` (Grok Build 1.0.77 on kmaster, 2026-11-13 local, TD-1637 slice
  13): `tmux capture-pane -p -e` of a fresh scratch copy of `grok-conformance` on a private tmux server (160×45),
  launched as above with `--session-id 33333333-4444-4555-8666-777777777777`, and the pane's `#{pane_title}` at
  each step: the empty composer at launch, a typed line, a two-line bracketed paste, a turn running with an
  empty composer, with a typed line and with a queued prompt, a permission prompt (`rm a.txt && mkdir made`)
  and an `ask_user_question`. The titles' first entry is the launch's, before the tool named the session.
- `captured/transcripts/tools.jsonl` and `captured/transcripts/panes.jsonl`, each with its `*.summary.json` (Grok
  Build 1.0.77 on kmaster, TD-1637 slice 15): the `updates.jsonl` and `summary.json`, unchanged, that the tool wrote
  for the sessions of `captured/hooks.jsonl` (`11111111-…`, two shell commands, the mode cycled) and of the panes
  (`33333333-…`, an essay, a shell command, an `ask_user_question` answered *Blue*, a poem and a queued prompt),
  copied from their scratch homes' `sessions/<the cwd, encoded>/<id>/`.
- `captured/listings/*.txt` (Grok Build 1.0.77 on kmaster, 2026-11-14, TD-1637 slice 16): `tmux capture-pane -p -J`
  (trailing blanks trimmed) of a fresh scratch copy of `grok-conformance` on a private tmux server (200×60), launched
  with the adapter's `LAUNCH_ENV` and its hook file, plus a second user hook file `hooks/other.json` (one `Stop`
  handler, `/bin/echo other`): `hooks-list.txt` after `/hooks-list` (*Loaded hooks (14)*, `global/other` among
  them); `mcps.txt` with `/mcps` open on the account's hosted connector *Automations* `[ready]`; `mcps-disabled.txt`
  after Space on that row, which wrote `[disabled_mcp_tools] __managed_gateway_connectors = ["tasks"]` into the
  scratch home's `config.toml`. The walk's Grok listing reads these (`scripts/conformance.py`'s `FOREIGN`).
- `captured/hooks-batch-plan-wake.jsonl`, `captured/hooks-plan-always-approve.jsonl` and
  `captured/hooks-stop-failure.jsonl` (Grok Build 1.0.77 on kmaster, 2026-11-14, TD-1840): the same capture-only hook
  file in a fresh scratch copy of `grok-conformance`, with `HOME` an empty scratch directory and the adapter's
  `LAUNCH_ENV`. The first, on a private tmux server (160×45) with `--session-id 44444444-5555-4666-8777-888888888888`
  and `--permission-mode default`: a two-call batch (`rm a.txt` and `mkdir made`), where the second call's
  `PreToolUse` came only after the first's `permission_prompt` was answered *Yes*; `enter_plan_mode`, whose
  `PostToolUse` followed its `PreToolUse` at once with nothing asked, and `exit_plan_mode`, which fired a
  `permission_prompt` (*Plan approval requested*) until `a` approved the plan; a background `sleep 25; echo bg-done`
  after whose `Stop` the command's end fired a `Notification` `task_complete` and a `UserPromptSubmit` of the tool's
  own (a `<system-reminder>` naming the task), starting a turn; and `/exit`. The second, headless (`-p`) with
  `--always-approve`: the same plan-mode pair, where `exit_plan_mode`'s `permission_prompt` still fired and passed
  unanswered. The third, headless with `--always-approve` and `GROK_CLI_CHAT_PROXY_BASE_URL` a local stub answering
  every request 400 (`--session-id 66666666-7777-4888-8999-aaaaaaaaaaaa`): a `Notification` `agent_error`, then
  `StopFailure` with `error` `invalid_request`, `errorDetails` the API message and a `promptId` (the same stub answering
  500 drew retries for over three minutes and no `StopFailure`).
- `captured/transcripts/failed.jsonl`, `urls.jsonl`, `prompt-*.jsonl` and `captured/models_cache.json` (TD-3614, cut
  2026-12-23 from logs the tool had already written; no new run, the conformance home being signed out). Each line is
  whole and unchanged. `failed.jsonl` (with its `summary.json`) is a `grok-conformance` session whose shell call was
  cancelled at the permission prompt (`status` `failed`, a `cancelled` turn with its `usage`). `urls.jsonl` is five
  lines of one turn of a fact-check seat's session on `grok-reader`: the prompt, a `tool_call`, its completed update
  printing a URL, a message and the `turn_completed`. `prompt-pasted`, `-run`, `-question` and `-poem` are the runs of
  `panes.jsonl` from one `user_message_chunk` to the next, each drawn on the pane the same session painted.
  `models_cache.json` is the `models` map of `grok-conformance`'s.
- `captured/transcripts/summed.jsonl` (TD-3614): three whole, unchanged lines of one turn's `updates.jsonl` from a
  review seat's Grok home on kmaster: two thought chunks (the second the turn's largest `_meta.totalTokens`) and its
  `turn_completed`, 8 model calls summed. `tests/test_grok_reads.py` reads it.
- `captured/procs/background.json`, `captured/external/*`, `captured/panes/sign-in.txt` and `captured/instructions.json`
  (Grok Build 1.0.116 on kmaster, 2026-12-23, TD-3615): the tool in a scratch `GROK_HOME` and `HOME` on a private tmux
  server (160×45), with no sign-in, its model a local stub (`[model.stub]` with `base_url` and `api_key`) that
  answered with the tool calls. `procs/background.json` is `/proc` under the pane's `grok` at rest, after two
  background commands and a `monitor` (each cell of `stat` the reader takes). `external/active_sessions.json` is that
  home's list after a `/clear`, both conversations under one pid; `external/summary.json` is the second's.
  `panes/sign-in.txt` is an empty home's first screen (`capture-pane -p -e`), its device code replaced by
  `XXXX-XXXX`. `instructions.json` is the message of the model request that carried the home's `AGENTS.md` (the
  marker); a `GROK.md` beside it was not sent.
  `external/active_sessions_fork.json` is a second run's list, the same way and in a scratch git directory, after a
  prompt and `/fork --worktree`: both sessions under one pid, the fork's `cwd` its worktree under the home.
- `captured/hooks-limit.jsonl`, `captured/hooks-busy.jsonl` and `captured/panes/limit-dialog-{tall,short}.txt` (Grok
  Build 1.0.116 on kmaster, 2026-12-23, TD-3625): a scratch `GROK_HOME` and `HOME` with no sign-in, the model a local
  stub (`[model.stub]`, and `GROK_CLI_CHAT_PROXY_BASE_URL` to it too), and the same capture-only hook file. `limit` is
  an interactive session (160×45, `--session-id 70000000-8888-4999-8aaa-bbbbbbbbbbbb`, `--permission-mode default`),
  the stub answering every request 402 `{"error": "Grok Build usage balance exhausted"}`: after one prompt, a
  `Notification` `agent_error`, a `StopFailure` (`error` `invalid_request`), and about a minute later a `Notification`
  `idle_prompt` with the dialog still up. The two panes are that dialog (`capture-pane -p -e`), at 160×45 and after a
  resize to 97×20. `busy` is two headless runs (`-p`, `--always-approve`), the stub answering 429 and then, in a
  second home, 503, with `Retry-After: 1`, each left until the tool gave up (`error` `rate_limit`).
- `captured/billing.jsonl` (Grok Build 1.0.116 on kmaster, 2026-12-24 03:10:26Z, TD-3627): the line, unchanged, that
  `grok agent stdio` answered `_x.ai/billing` with on the signed-in `grok-reader` home (a SuperGrok plan), after
  `initialize`, with no `session/new`; 2.6 seconds, start to exit. It holds no account id, name or address. The tool's
  `/usage` on the same home 20 seconds later read *Weekly limit (SuperGrok)*, 0%, *Resets: December 28, 19:28* (that
  machine's time, UTC−7: the reply's `end`, 2026-12-29T02:28:08Z). The reply leaves the zero percentage out.
- `captured/spend/<session id>/` (TD-3649, Grok Build 1.0.116 on kmaster, 2026-12-25): sessions of one directory on the
  signed-in `grok-conformance` home, `HOME` a scratch directory: a `-p` turn that waited on a subagent (`…06de`, child
  `…18ec`); an interactive turn that left one in the background to end after it, then the turn that woke (`…a035`,
  child `…d49f`); `/fork --no-worktree` of that session and one prompt (`…9eed`); and, after `/new`, a child that ended
  inside the turn that spawned it (`…5d6a`, child `…7e91`) and one that ended inside a later turn (child `…a1fc`). Each
  `updates.jsonl` has its `hook_execution` lines dropped (the home's hook file named a removed path) and its own paths
  replaced by `/w` and `/g`; `summary.json` is cut to the keys read, with `parent_session_id` and `forked_at`.
  `tests/test_grok_reads.py` reads them.
