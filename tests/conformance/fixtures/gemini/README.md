# Gemini CLI's conformance fixtures

Captured from the real tool (Gemini CLI 0.64.0 on kmaster, 2026-10-21, TD-785), never written by hand
(design §4.3 *The conformance suite*). The tool ran on a private tmux server (120×40) in a scratch
directory, on the `gemini-conformance` home, with the machine's layer and `CLI_TITLE=probe`, so no
person's session is in them. `manifest.json` names each fixture with what the adapter read from it.

- `panes/`: `capture-pane -p -J -e -S -12` as `capture_tail(…, 12, raw=True)` keeps it (trailing blank
  rows dropped, the last twelve kept), the colours kept so the composer's reader is tested as it runs:
  `idle-empty` (the placeholder), `idle-typed` (*hello there* typed, not submitted), `idle-pasted` (three
  lines pasted, not submitted), `working-empty` (mid-turn), `working-typed` (a prompt typed mid-turn) and
  `working-queued` (that prompt submitted mid-turn: the tool queues it in faint *Queued* lines above an
  empty composer). Their `state` is `null`: the adapter's state is its title's, never the tail's.
- `captured/`: what the live walk's `--capture` recorded (`pdm run conformance gemini --profile
  gemini-conformance --capture`, 0.65.0, 2026-10-29, TD-786, on the tool's default model), unshortened:
  `hooks.jsonl`, each hook payload the tool handed `shiftlead-hook --adapter gemini` (the state mapping and
  `pending`), the permission and the doorbell's `ao inbox` each a `ToolPermission` notification and the
  resume a second `SessionStart`; `titles.json`, the pane titles on the walk's tmux server at its end
  (`title`); and `panes/<n>-<step>.txt`, each step's pane (`capture-pane -e`, the title on its first line).
  The walk held all seven steps. `6-a-doorbell-needs-you.txt` was taken as the hook landed, before the
  confirmation painted, so its composer reads empty. `6-a-doorbell.txt` is the earlier walk's (0.64.0,
  2026-10-21, TD-785 slice 5), kept for the tool's own *Usage limit reached for gemini-3.8-flash* dialog,
  read as `limited`.

- `transcripts/`: two chats the live walks wrote on the `gemini-conformance` home (0.64.0, TD-786 slice 1),
  copied unchanged from its `.gemini/tmp/<slug>/chats/` (`read_transcript`, `context`, `links`, `spend`):
  `walk-limit` (2026-10-21, the walk that met the quota at the doorbell: a prompt, a shell call, the
  doorbell) and `walk-resume` (2026-10-22, the same steps, then resumed: the tool's `$patch` at the
  resume, and each call's response written again as `<id>_response`). The harness puts each where the
  adapter looks, its session id replaced by the test's. Neither printed a link.

- `procs/two-tasks.json`: `/proc` as `identity.LinuxProc` read it under the pane's process (0.64.0, 2026-10-22,
  TD-786 slice 3), the tool on a private tmux server in a scratch directory on the `gemini-conformance` home
  with two shell-mode commands (`!timeout 300 sleep 290`, `!python3 -c …`) each moved to the background with
  Ctrl+B: the pane's `node`, the `node` it relaunches itself as, and each command's `bash -c` wrapper under
  that; each `cmdline` value cut to 160 characters (`background`).

- `transcripts/failed-read.jsonl` and `transcripts/refused-shell.jsonl` (TD-1719, `read_transcript`'s `error` and
  `marks_errors`, the manifest's `failed_calls`): two headless chats (`gemini --skip-trust -m gemini-2.5-flash -p
  …`, 0.66.0, 2026-11-13) in scratch directories on the `gemini-conformance` home, copied unchanged. `failed-read`
  (`--approval-mode yolo`): `ls` of a path that does not exist, which ran, exited 2 and is recorded `success`, then
  `read_file` of a missing file, recorded `error`; `refused-shell` (default approval): a shell call the headless run
  does not offer, recorded `error`. A call declined in the pane (`cancelled`) is not captured here.

- `conversations` (TD-1716) reads the two `transcripts/` chats placed unchanged in one project whose
  `.project_root` names the cwd; the harness puts a copy of each in another project and under a subagent's
  `chats/<parent id>/`, both of which the read leaves out.

- `transcripts/prompts.jsonl` with `panes/prompts.txt` (TD-3616, `prompts`): one interactive conversation (0.66.0,
  2026-12-23, `gemini-3.5-flash-lite`, 120×40) on the `gemini-conformance` home and its whole scrollback
  (`capture-pane -p -J -e -S -`), with a project hook returning `additionalContext` at `SessionStart` and
  `BeforeAgent` so the tool's `<hook_context>` records are in it: a short, a wrapped and a two-paragraph prompt,
  an `@file`, a `!` shell line, a custom slash command, a message typed mid-turn (the steering wrapper), a
  `/compress` (not written by the tool; its summary and kept history are) and a prompt after it.
