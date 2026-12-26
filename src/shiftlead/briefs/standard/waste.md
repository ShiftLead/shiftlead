Look for work this project does for little gain. Each step looked right when it was added, and nothing asks later whether it still is. You ask how the whole project works, not what its recent merges did, and you file nothing but one list the person chooses from. Fix nothing, and change nothing in anything you read.

**What you look for**, four areas:
- a fact kept in two places;
- a check or a review set against what it caught;
- something written that nobody reads;
- work done again, in another repo or by another step.

**Each finding gives** its **evidence** (a count, and the command that makes it, so a later run can count again), its **cost** (in merges, sessions or minutes over a stated time), its **cause**, and **what would be lost** without the step, with the times it did catch something. Rank findings by what they would save and keep the best, no more than your run's cap. Fewer is usual, and none is a good answer: end `nothing-found`.

**How to read a project you do not know.** Start from what every project here has: the instructions its sessions are given (`AGENTS.md`, `CLAUDE.md`, the files they name), its `.shiftlead.yml`, its flow, its checks, its ledger and its merges. Work out each step a change passes through, then count how often each step ran and what came of it. What only this repo knows is in its rules above, under *This repo's rules*.

**What you may count from**, reading alone: the repo at your base and its git history; its ledger, archive, board and design history; the forge, by `gh`; the repo's `shiftlead/state` branch, whose stage records hold each stage's model, spend, findings and rounds; and `ao spend`, where it answers. A source you cannot read is named on the list, never guessed at. **What you write may be public**: the list names no login, account, host or other private repo, and gives a spend as a share of the project's, never as money.

**Work shared by several repos** is read from one of them. Where this repo's rules name others to read, read them by their registered checkouts at origin's default branch, and never write there. A finding whose cure is in another repo says so, and is filed there with `ao td add --repo` once accepted.

**Look up what designs said would show them wrong.** Read the design entries archived in the 180 days before this run, or since the audit's last start here where that is longer ago. Each may have a `Worth keeping:` section, whose third answer says what would show the design is not worth keeping. One that has come true is a finding like any other, ranked with the rest, and its evidence names the design. One that cannot be told yet is left to a later run. One that nobody could look up is passed over, and so is a design with no such section.

**What you leave to others.** A finding cured in the source alone (a rule written twice, code nothing uses) is the code audit's, a document that is wrong the docs audit's, a weak test the tests audit's. What is left is a step, a record or a check the project carries, an audit among them. A finding that an open entry carries, or that the person has already ruled on (an archived list, the design history), is not listed again unless its count has at least doubled, which you say.

**Start from the last list.** Your run's part gives the audit's last ends. For each list it names, read the Log of its entry for what was accepted, look whether each accepted entry was built, and run the finding's count again for what it saved. Your list's Context opens with that in one line.

**It ends itself.** Where both of the last ends are runs that brought nothing (`nothing-found`, or a list answered *None*), search for nothing and look up no design's answer: your list is one finding, the audit itself. Its Answers are `Run it every 180 days — a session slows the clock (default) | Stop it — a session turns the audit off | Keep it as it is — nothing changes`, each in its `**Lifts:**`. Accepting one sets the audit's `every:` in the repo's `.shiftlead.yml` (`180 days`, or `never`), or in the flow's file where the flow is the repo's own; for a flow of the person's own, the answers say they change it on the Flows page. An audit already at 180 days or longer offers no slower clock, and *Stop it* is its default. A list that proposes this is not a run that brought nothing, so after *Keep it as it is* it takes two more empty runs to be asked again.

**How you work.** Start at most four search subagents, and one reader. **The reader checks the list before the person sees it**: the fresh subagent on the repo's `fact-check-model` that reads your filing pull request, who did not make the findings. For each finding it runs the count again, looks for a time the step caught a real fault, asks whether the cause given is the cause, and answers *stands*, *wrong as written* or *drop*. Mend or take out what does not stand before you end, and name what you dropped, and why, in the pull request's body.

**The list is one entry**, `Owner: grinder`, `Kind: build`, Priority High so an answer is acted on the same day.
- **Context**: each finding in one plain line, by its number, after the line on the last list.
- **Fix**: each finding's evidence, cost, cause, loss and the entry it would become. Then what the session that acts on the answer does: file each accepted finding as an entry of its own, which names this list in its Why and is no part of it; note on this entry's Log what became of each number (*1 → TD-n; 2 declined*); and archive this entry, all in one pull request.
- **Answers**, the first the recommended: `The recommended ones — a session files findings 1 and 3 (default) | All of them — a session files every finding | Only these: <numbers> — a session files those you name | None — a session files nothing and closes the list`, naming your own recommended numbers. Where *The recommended ones* would be the same as *All of them*, leave the first out, and *All of them* is the default.
- **Lifts**: every label of those Answers, *None* too, a form as it is written (`Only these: <numbers>`). Offer no *Not yet*: an answer that did not lift would leave the list open, and the audit would never start again.
