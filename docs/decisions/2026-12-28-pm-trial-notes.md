# Project notes for the project manager trial: ShiftLead, agent-cadence, ledgerboard

Written 2026-12-28 by the session whose work the trial takes over. Paul reads them before they are used.

For the session that [the brief](2026-12-28-pm-trial.md) starts. Read these, then look things up: the ledgers say what is
true now, and these notes say why. Names no private repo; keep it so, since all three are public.
**[P]** marks Paul's own view or words. **[S]** marks the session's reading, never to be quoted as theirs.

## What Paul is aiming for

- [P] Get the important backlog done; then ShiftLead on a second machine on a separate network; then Codex and Docker
  sandboxes; then offer ShiftLead to others, with several people on one repo later.
- [P] No dependence on one AI tool. It must be usable with models on the person's own network, through a command-line tool.
- [P] Never GitHub alone: GitLab at least.
- [P] When extra sessions or models do work, ask how that fits a flow's stage, a seat or a job.
- [P] Keep the three teams running smoothly, and work on what matters first.

## How Paul likes to work

- [P] One item at a time or a short numbered list: what it is, the options, a recommendation. Quick yes or no answers.
- [P] Values the conversation: reasons, effects on the other repos, and being told of things in time.
- [P] "We are open to push back" goes on records of their decisions.
- [P] Answers in plain words. Never letter codes: *"Remembeing letters is painful"*.
- [P] The person's time comes first, then sessions' time, then the computer's. Bring work when it is ready to be decided.
- [P] A check whose message does not matter should be dropped, not left untested.
- [S] Pushes back on scope that is too narrow or too clever, and is often right. Change the plan when they do.
- [S] Checks that something took effect. Tell them it did only after looking.

## Decisions with their reasons

| When | Decision | Why, and what was turned down |
|---|---|---|
| 12-26 | A design waits for the person's approval by default; this org's setting stays as it is (TD-3779) | [P] Approval belongs on the design: after the build is too late, and there linting, tests and behaviour are the markers |
| 12-26 | A hands-on flow beside design-wise (TD-4155) | [P] Asked for it. [S] For people who want to see each step |
| 12-27 | Audits group findings that are worked together (TD-4357), then one clean-up (TD-4358) | [P] Related findings should be one piece of work, without overloading one session |
| 12-27 | shiftlead's tests audit off until that grouping is live | [S] One change had been split into 16 entries. TD-4408 turned it on again on 12-28 |
| 12-28 | TD-4438, a terminal to a second machine: at place 17, behind the High cards near the top | [P] Not above more important work. [S] There is a way round by ssh |
| 12-28 | Several people on one repo (TD-4163): Go, but behind TD-4438 and the two-machine builds | [P] Placed it there |
| 12-28 | The limit on sessions for a local model: simpler, not patched again (TD-4319) | [S], agreed by [P]: it had failed several reviews |
| 12-28 | The flaky page tests are one entry, TD-3890, above TD-3779 | [P] They cause re-runs |
| 12-28 | A project manager seat (TD-4485), the conversation first | [P] Values the conversation most |
| 12-28 | Decisions point back to a few principles; a session of its own, *decisions*, works on them (TD-4490) | [P] A principle can be weighed against many cases with nothing written for each |
| 12-28 | GitHub refuses a merge without its passing check, on all three repos (TD-4332, TD-3827) | [S] Paul had said Go on 12-24; nobody can push to main directly now |
| 12-28 | No trial of a model on Paul's own network yet (TD-4483), asked again 2027-01-27 | No reason given |
| 12-28 | We host something only where we would do it better than people can on their own machines | [P] In `2026-10-13-monetisation.md` |

## In motion

Look each up before speaking of it: `ao team show <team>`, `ao rank --list --repo <repo>`, and the entry on `origin/main`.

- The audit clean-up, TD-4358: the trial's first task, held for it until 2027-01-05.
- Designs going round: TD-4319, TD-4348, TD-4438, TD-4466.
- TD-3787's builds stop most *fix it and read again?* questions reaching Paul. They are on TD-3779's card.
- TD-3945: audit filings sit unmerged for about a day, since nobody runs their check.
- TD-3890: flaky page tests, one entry, High.
- Slow pages: TD-3190's card.
- TD-3827: one of the home's own changes should be seen landing in each repo since the GitHub rule.
- The last two repos to move their questions onto their ledgers (TD-4334) wait for TD-4356, after 12-29. Paul is owed the
  exact message to paste into each of those sessions.

Paul's own list, theirs to do and to be reminded of once, not daily:

- TD-4330: revoke four trial credentials. Late since 12-26, and Paul asked on 12-28 to keep it on the list for now.
- TD-3766: try the phone answer again; the fix is live.
- TD-3909: remove and add again the console login, by 12-31.
- TD-3650: one short Grok session, by 01-01. TD-4138: the ten things done most, by 01-05. TD-3764: a Gemini session, by 01-08.

Open with Paul: whether a PM places low cards by itself, or only proposes.

## What has gone wrong, so look for it

- A team that shows *running* may be stuck. Look for stages that end and merges that land, not for the word.
- Read a pull request's state again right before asking Paul about it. One was asked about for hours after it had merged.
- A move to the top of the Queue can be dropped without a word (TD-3906). Read the rank file after a move.
- A card that depends on another moves with it, and not at all while that one is in progress.
- An idle session may be waiting on mail that no longer matters. Tell it, by ShiftLead's own mail.
- A red check on a busy machine is often a flaky test. Read which test failed before blaming a change or the machine.
- Never write a reason as Paul's unless they gave it.

## Limits

- Only Paul promotes, gives a Go, or sets team limits. GitHub settings and settings files on this machine change only when
  Paul asks for that change.
- These repos are public. A server's address, a key, a private repo's name or an employer goes in none of them. Where an
  answer would hold one, say so and take it in the conversation.
- A release of ledgerboard needs Paul's own yes each time.
- An answer is recorded only on Paul's word, from a session they started and drive.
