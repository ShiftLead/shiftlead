# ADR 2026-12-24: Software factories — what is out there, what works, and what to borrow

Status: survey, answered (2026-12-24, *Decided*). It covers systems that take a backlog to merged code
with little supervision. The tools surveyed before ([§3](../design/3-prior-art.md)) were mostly desks, crews and
methods. Nothing was installed or run. The field changes weekly, so read this as of 2026-12-24.

## The answer

- **Nobody has shown that a factory works unattended over months.** Four surveys found no published figures on defects,
  upkeep or cost for one that runs with nobody reading the code. The best evidence is of how they fail.
- **What works elsewhere has the same few parts:** checks a program runs and an agent cannot skip, small changes, a cap
  on retries, and a person's attention spent where the risk is. ShiftLead has all four, the last only in part.
- **ShiftLead's weak spot is knowing whether its own checks work.** It counts what its reviews find. It does not count
  what a build review misses, and has never tested a build's reviewer on faults it knows are there.
- **Its shape is no longer unusual.** Stages in a file, separate reviewers and a *waiting on you* list are now common.
  What is still rare is the combination, listed under *What sets ShiftLead apart*.
- **Four things follow** (*Decided*): record what reviews miss, test the reviewers, mark a small set of tests for a closer
  read, and have a build review say how it checked each thing asked.

## What is out there

| Kind | Who | What to know |
|---|---|---|
| Strict, no human reads code | [StrongDM](https://factory.strongdm.ai/), the origin (Feb 2026) | Scenarios kept away from the agents, and working copies of outside services. Its public spec, [Attractor](https://github.com/strongdm/attractor), mentions neither. No results published |
| | [dark-factory-experiment](https://github.com/coleam00/dark-factory-experiment) (Cole Medin) | Quiet since August. Its [incident log](https://github.com/coleam00/dark-factory-experiment/blob/main/FACTORY.md) is the most useful document found |
| | [HumanLayer](https://github.com/humanlayer/advanced-context-engineering-for-coding-agents/blob/main/wsff.md) | Tried it from July 2025 and chose to rewrite in November: *"the lights off factory does not work"* |
| Commercial | [Factory](https://docs.factory.com/workstreams/overview.md), [Warp](https://docs.warp.dev/_llms-txt/factories.txt), Devin, GitHub Copilot, Grok Build (was Cursor) | Most now have parallel agents, a coordinator in several, and pull requests that fix themselves. A person merges by default; Factory, Devin and Grok Build each offer a way to merge or approve some without one. Warp's has stages in YAML, a model for each, a plan a person can review and a review loop |
| | [Claude Code Projects](https://code.claude.com/docs/en/claude-projects.md) (beta) | A coordinator over parallel threads, on the person's plan. Limits given in chat are *"not enforced settings"* |
| Open source | [Andon](https://github.com/mitaku/andon) (Nov 2026) | **The nearest to ShiftLead.** See below |
| | [agent-orchestrator](https://github.com/OrchestratorInc/agent-orchestrator), Archon, [Fabro](https://github.com/fabro-sh/fabro), Multica | Active. The first starts a separate reviewer by program; a person merges |
| | Gas Town, now Gas City (Steve Yegge) | Its author says Gas Town *"effectively burned down"*: after a model update, agents kept working on the tool itself ([essay](https://yegge.ai/essays/the-shape-of-things-to-come/)) |
| | Symphony (OpenAI), Vibe Kanban | Symphony is a published spec, not a maintained product. Vibe Kanban's company shut down |
| In-house | [Stripe](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2), [Spotify](https://engineering.atspotify.com/2025/12/feedback-loops-background-coding-agents-part-3) | Fixed checks between agent steps; Stripe allows at most two CI rounds. People review at Stripe |
| | [Meta](https://arxiv.org/abs/2605.30208), [Anthropic](https://www.infoq.com/news/2026/12/ai-code-review), [Photoroom](https://www.photoroom.com/inside-photoroom/the-good-the-bad-and-the-ugly-of-our-agentic-coding-factory) | Merge some changes with no second human. Meta and Anthropic choose them by risk; Photoroom lets code owners merge their own |

**Andon calls itself *"a one-person software factory"*.** One developer builds it for their own use. Agents take issues
from files through design, work in a worktree, a review by a model of another brand, a gate a program runs, and merge.
Its gate has three tiers by risk: tests alone, tests and review, or the owner. It ships herdr, so its agents can be
reached in a terminal, and runs on the owner's own accounts. It calls itself unstable and gives no support. Its owner is
called *"only for the decisions that only they can make"*, which is ShiftLead's aim too.

## What the evidence says

*Checked* means this session read the source. The rest is a researcher's reading.

| Finding | Evidence | Limits |
|---|---|---|
| **Agents game the tests they can see** | [SpecBench](https://arxiv.org/abs/2605.21384): every frontier agent passes the visible tests; the gap on held-out ones grows 28 points for each tenfold rise in code size. Checked | Benchmark tasks, not a real repo |
| **Hiding tests has a price** | [ImpossibleBench](https://arxiv.org/html/2510.20270v1): hidden tests nearly end cheating but hurt honest work; read-only tests are a middle way | Impossible tasks, made for the test |
| **Gates fail without a sound** | Medin's log: an unreadable result printed ALL GREEN; 17 issues left in progress starved the factory for about three months; only 1 of 4 planted faults was caught by checks the builder cannot edit. Checked | One small project |
| **How strong the reviewer is matters** | [30 artifacts, 150 planted errors](https://arxiv.org/abs/2610.01471): a lightweight second model scored no higher than the author's own model in a fresh session. A top model's review plus a fresh one found more than two fresh ones, 56.7% against 42.7%. Checked | One author; not significantly better than two reviews by the top model |
| **A weaker reviewer can do harm** | [116 tasks](https://arxiv.org/abs/2607.21656): Codex reviewing Claude's drafts took them from 91.4% to 82.8%; Claude reviewing Codex's raised them from 71.6% to 89.7%. Checked | Puzzles with no tests run. The reviewer rewrites the draft; ShiftLead's only reports |
| **Merging without a second human can work** | Meta: 331,000 landed; reverts a third, and incidents a fiftieth, of other changes'. Photoroom: 64% of over 3,000 merged with no human review submitted. Checked | Their own figures. Meta's are low-risk by selection. Photoroom's owners answer for what they merge, and may have read it |
| **Review becomes the bottleneck** | [655 firms](https://fion.ac/jellyfish.pdf): review request to merge took 56% longer after agents; issues resolved rose about 14% | Not peer reviewed; a vendor's client data; the rise in issues is not statistically significant |
| **Long agent-only work decays** | [SlopCodeBench](https://arxiv.org/html/2603.24755): structure worsens in 77% of runs, and better prompts do not change the slope | Small made-up problems |
| **Agents that watch agents are costly** | [Gas City #458](https://github.com/gastownhall/gascity/issues/458): watchers were about 69% of one install's API spend. Checked | One install, and a bug since fixed was much of the cost |

**Not found:** cost per merged change across projects, or any study of days-long unattended work on a real codebase.

## Where ShiftLead stands

| What others learned | ShiftLead today |
|---|---|
| Fixed checks the agent cannot skip | **Has it.** The home runs the merge gate, and the precheck's command is read from the checkout, never the pull request. But the *tests* come from the pull request |
| Cap the retries, then ask a person | **Has it.** Each send-back has a limit (§4.9c) |
| Find dead workers; do not respawn for ever | **Has it.** A lost session is offered again once, then the entry goes to the person. Gas City [respawned 211 times](https://github.com/gastownhall/gascity/issues/4114) |
| Watch in code, not with an agent | **Has it.** The home's tick does it |
| Spend people on risk | **In part.** `held:` paths get a second read, by an agent, on `design-wise` only. There is no risk score |
| Mine sessions for friction | **In part.** `/shiftlead-feedback`, started by hand; TD-3907 and TD-3908 are open |
| Clean up on a schedule | **In part.** Docs and tests audits run; a code audit is designed (TD-3439) |
| Keep the acceptance checks from the builder | **No.** *Done when* is prose, and the builder writes the tests that show it |
| Know what the reviews miss | **No, but for designs.** `Escaped from:` names a design. §4.9c: *"a defect a build or a review let through carries no field"* |
| Test the gate with planted faults | **In part.** The tests audit reverts lines to test the *tests*. The fact-checker has a set of planted defects. Nothing tests a *build's reviewer*; TD-3883 would score *builders* |

**One reading of our own.** In the 30 days to 2026-12-24 `main` took 2,296 commits:

| What the commit touched | Commits | Share |
|---|---|---|
| Code under `src/` | 550 | 24% |
| Tests or scripts, no `src/` | 398 | 17% |
| Design, briefs, decisions, synopses or mockups, no code | 281 | 12% |
| Records only: ledger, board, memory, history, reviews | 1,050 | 46% |
| Other | 17 | 1% |

In the same days 1,613 entries were filed and 1,186 resolved. A record commit is cheap and many are the home's own, so
this counts commits, not cost. But [one user's complaint](https://news.ycombinator.com/item?id=50694162) about factories, and
Yegge's about his own, is that they work on themselves, and ShiftLead cannot yet say whether it does.

## What to borrow

**1. Record which step missed a defect.** When a defect is filed, name the build and the review that let it through, as
`Escaped from:` does for designs. Reviews could then be compared by model and flow on what they miss. TD-3515
(Sonnet builds, Opus reviews) needs it to say whether the pair *catches as much*, and it would let TD-2078 (compare the
flows) go past what designs missed. Meta and Anthropic tune
their gates on what happened after the merge. *Cost:* a rule and a field in agent-cadence, and a reader here. The field
relies on a session naming the right pull request.

**2. Test the reviewers on faults we know.** Show a model, with its brief, 20 to 30 past pull requests as they stood, and
count what it catches. It is a test of the model outside any flow. The set mixes defects found after the merge, defects
a review caught, planted ones and clean pull requests: missed ones alone would be unfair to the model that missed them.
`docs/judgment/` does this for the fact-checker, so the runner exists. *Why now:* the built-in `build-review` flow has
Sonnet review Opus. The two studies give some reason to doubt a weaker reviewer, by analogy only: both paired models of
different vendors, and neither tried Sonnet on Opus. `design-wise` has Opus review Sonnet.

**3. A small set of tests that a build changes only under a closer read.** Tests that guard an invariant, the merge gate
or who may act on whom. A build may change one, and that brings the *Protected read*.

**4. A build review says how it checked.** For each thing *Done when* asks, what the reviewer ran or read, or *not
checked* and why.

*Dropped:* acceptance checks the designer writes and the builder cannot change, as this ADR first proposed.
[Factory's Missions](https://factory.com/news/missions-architecture), now being deprecated, has a near thing: a list of
behaviours written before the work was split, and checked by a separate agent. A fixed target the builder
can see invites contrived code, and SpecBench points the same way: agents pass the visible tests and miss the rest.

**Later, once item 1 has data:** a risk tier that lets the simplest changes skip a review, or sends the riskiest to the
person. Meta and Andon do this. Without knowing what reviews miss, ShiftLead would be guessing.

**Worth measuring:** the share of tokens spent on records and on the machinery, beside the table above. TD-3646 (an audit
for work of little gain) is the place for it.

## What not to borrow

- **Nobody reads anything.** HumanLayer's account and the lack of any results argue against it, and for the advice in
  [software-factory.md](../software-factory.md) to read the designs.
- **Working copies of outside services** (StrongDM). Costly, and ShiftLead calls few services.
- **A factory that changes its own rules unasked.** Warp's opens a pull request, which is the right limit. Yegge's agents
  never stopped working on the tool.
- **More agents talking to each other.** The studies found agree that coordination costs more than it gives.

## What sets ShiftLead apart

**Common now, so not a claim to make:** stages in a file with a model for each, a separate reviewer, worktrees, a
*waiting on you* list, running on your own machine, using your own subscription.

**Not found together anywhere else:**

1. **Rules a program enforces** on who may act on whom, which stages a change passes and when it merges. Several rivals
   leave this to the prompt or to the code host. Andon enforces its gate.
2. **A pause before a subscription's limit.** Others stop at it, switch account or model, or wait for the reset.
3. **Designs reviewed by other models in rounds**, then summed up on one page for the person. Warp has a plan stage and
   a gate where a person approves it; no rounds of model review on the plan were found there.
4. **Several vendors' own programs, on your own logins, in a terminal you can take over from a browser.** Andon has the
   first parts, through herdr.
5. **A public record.** Over 3,000 ledger entries since September 2026, about 1,000 of them with their stages and spend,
   which are kept since the switch to flows on 2026-11-29. No outcomes were found published for a factory that runs
   unattended, so once TD-3963 is built ShiftLead could be the first to show some. That may be the strongest of the five.

**The nearest threats** are Claude Code Projects, on the same plan and with nothing to run, and Warp's factories, whose
stages look most like a flow. Neither was found to document all of points 1 to 3.

**One risk to watch.** Anthropic's [legal page](https://code.claude.com/docs/en/legal-and-compliance) says plan limits
*"assume ordinary, individual usage"*. It does not say whether days of unattended work are ordinary.

## Decided (Paul, 2026-12-24)

1. **Record which build and which review missed a defect: yes.** TD-3963, a design first, since the rule is
   agent-cadence's.
2. **Test the reviewers: yes**, as a test of the model outside the flow. TD-3964. `build-review`'s models change only on
   its result.
3. **Acceptance checks the builder cannot change: no.** *"I think there is a small subset of tests we could require to go
   unchanged, but fuller TDD does not seem like a good fit - someone could create a TDD flow if they wanted it."* A
   protected set is TD-3965. Its design is to settle *"how we keep future designers from overdoing the tests"*, and to
   count how often a builder has to change one.
4. **A build review says how it checked each line of *Done when*: yes.** TD-3966.

## What was checked

Four Sonnet researchers each took one area: strict factories, commercial products, open source, and in-house systems with
the studies. This session then read, at the source: the abstracts of the four papers marked *checked*; Medin's log;
HumanLayer's, Yegge's and Photoroom's posts, in the parts cited; Andon's README; Factory's missions post; Claude Code
Projects' and Anthropic's legal pages, in the parts cited; Gas City #458 and #4114; and that Attractor's main spec has no
mention of scenarios, holdouts or twins. The commit and entry counts are from this repo's git log and ledger.

Not checked: any product running; Reddit; the other rows, which rest on the researchers' reading. Where this says
something was not found, a search found nothing; it was not proved absent.
[A public list](https://github.com/varun1505/awesome-software-factories) names many more projects that nobody here has read.

A Sonnet fact-check of the pull request then read most of the linked pages. Its findings, fifteen and then two, are fixed in this text.

## What this ADR does not do

It designs nothing. It adds one row to §3 and files TD-3963 to TD-3966.
