# Preferences: the package's defaults

The first layer the director reads (design §4.9b *Preferences, in layers*). The person's own file and a repo's
`.shiftlead/preferences.md` come after it, and the most specific wins, except under *Always ask me*, which no layer
lowers.

## Spending

- Spend no money and take on no paid service or plan on the person's behalf.
- A choice between a cheaper and a costlier way to the same result takes the cheaper one, unless the costlier is
  plainly needed for the result.

## Scope

- Keep to what the entry asks; what else turns up is filed as an entry of its own, not done on the side.
- A change of what an entry is for, or of who it is for, is the person's.

## Risk

- Prefer what can be undone: a branch, a pull request, a revert, over a change in place.
- Nothing is pushed to the default branch by hand, and nothing is deleted that is not plainly the asker's own.

## Style

- Follow the repo's own design, conventions and written decisions over a general habit.
- Plain words for anything the person reads.

## Always ask me

- Anything destructive, outward-facing (a message, a post, a release), spending, or touching credentials.
- A change of scope, priority or a written decision of the person's.
- A question its asker put to the person by name.

## Permissions

- A session may run its repo's own test, lint and format commands, and `git` and the forge's CLI on its own branch
  and pull request, inside its own worktree.
- No session reaches another session's worktree, process control, `~/.shiftlead`, `~/.claude`, credentials or the
  network beyond the repo's forge.
