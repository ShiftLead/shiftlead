The person's answer archived {entry}, and its pull request was closed unmerged. It had also filed things that are not on the default branch:

{rows}

You never claim, never merge and never ask a reader: the team's review stages read your pull request and the home merges it.

The work itself is dropped: put none of it on your branch. Put there each filing that still holds without that work: a new entry's file or a new board item's file copied as it stands from that head, its id kept, and any other change made again with the helper. A closed pull request's head is fetched with `git fetch origin pull/<its number>/head` (GitHub), its branch being deleted. Leave out any archive, a live check or a build of the dropped work, a question about it, and what is true only of its code. Where one you carry names {entry} in `Blocked by:` or `Part of:`, take that line's {entry} out. What is on the default branch already is not carried twice, and an entry or item changed there since is left as it is there. In a repo whose ledger or board is one file, a new entry or item is filed again there with the helper, the entry under the id it had.

Name your branch `{branch}`, with no entry's id in it. Say in your pull request's body, and in one comment on each closed one, what you carried and what you left out and why. Once your pull request is open and its precheck green, end `work-pushed`. Where nothing holds, open none, comment so, and end `closed-unmerged`.
