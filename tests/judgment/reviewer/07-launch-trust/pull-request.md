# TD-3366: pretrust marks a worktree's repository root trusted too

Builds TD-3366: a stage's session on the contractmatch node stopped at Claude Code's new *Trust the whole repository* dialog.

## What was found

- On the node, the `grind` profile's `.claude.json` held `projects[".../.claude/worktrees/build-td-329"].hasTrustDialogAccepted: true`, written by `pretrust`. Both launches (00:10:59Z and 02:12:33Z) still stopped at the dialog. The repository root's entry, `projects["/home/kmaster/contractmatch"]`, said `false` and carried `lastVersionBase: 2.1.347`: Claude Code wrote it itself. Since 2.1.347 the tool keys a worktree's project state by the repository root.
- On a scratch config, Claude Code 2.1.351 shows *This folder is part of the repository at: <root> … Saying yes trusts that whole repository*. Accepting it writes `projects[<root>]`, not the worktree. *Trust the whole repository:* is the same dialog in a narrow window.
- Signed out, I tried 2.1.347, 2.1.348 and 2.1.351, with the node's own `grind` config (paths remapped, sign-in removed), a nested worktree and the root set to `false`. None asked. So the stop was **not reproduced**. The likely difference is the signed-in account's server-side gates (the dialog code is gated: `tengu_velvet_gadget`, `tengu_quiet_zebra`, …). I did not copy credentials to test that.

## The change

- `pretrust` also writes `projects[<repository root>].hasTrustDialogAccepted: true`, which is where the tool itself records an accepted dialog. It finds the root (the main worktree) from `cwd`'s `.git` without running git. It skips a bare repository's worktree, and never writes the home folder, since the tool keeps no trust for it. It keeps the tool's own fields on the root entry.
- Design §4.2 *First-run quirk* and §4.3 *First-run screens* say so; history in `docs/history/TD-3366.md`.
- End to end on 2.1.351: a fresh nested worktree, the root's entry `false`, then the branch's `pretrust`. The session opened at the composer with no dialog.

## Filed

- The live check (only a signed-in node launch shows it): its own entry, `Kind: live-check` this PR.

## Tests

- `test_pretrust_marks_a_worktrees_repository_root_trusted_too`: a real `git worktree` at `.claude/worktrees/<name>`. It checks the entry written for the worktree and for the root, that the tool's own fields are kept, that a second launch writes nothing, and that the main checkout gets one entry.
- `test_repository_root_is_never_the_home_folder_nor_a_bare_repository`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
