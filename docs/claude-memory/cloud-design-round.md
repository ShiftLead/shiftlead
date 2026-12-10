---
name: cloud-design-round
description: How a design round runs from a claude.ai/code cloud session — ask Paul for a park on the board and wait for it to merge, propose in chat, Sonnet rounds to READY, builds listed in the PR for its reader to file, one branch
metadata:
  type: feedback
---

# How a design round runs from a cloud session

**Written 2026-09-25** after four rounds in one session (TD-129, TD-127, TD-126, TD-130, TD-100 (4)),
so the next cloud session starts without the lessons costing again. Everything below is what
Paul settled; the repo's own rules (CLAUDE.md, the designer brief) still apply.

**Before designing anything**: list the repo's open PRs for the entry's id (GitHub search) — the
designer on kmaster works a stack of design PRs that can sit open for hours. If one exists,
compare and reconcile; never design twice ([[check-open-prs-before-a-design-round]]).

**Ask for the park first.** A cloud session cannot claim a lease (`ao progress claim` needs a session on
kmaster), so the designer would pick the same entry. Nor does it write the board: the board is written only
through the helpers, and a cloud session's one signal is its PR (AGENTS.md, *If you are a cloud session*). So
ask Paul in chat, before designing, to park the entry from kmaster: a board item saying *TD-NNN is being designed
in a cloud session at Paul's ask — not by the designer*, with a `Due:` three days out, written by
`agent-cadence run board_edit.py add` and merged by its PR. Where `agent-cadence` runs in the container, add a
Log line on the entry naming the park (`agent-cadence run ledger.py note TD-NNN "…"`; an open entry's Status is
`Open` alone), else leave that to the park too. **Check that the park merged before proposing anything**: the
designer reads the board on `main`, so an open park PR parks nothing ([[a-park-is-a-merged-pr]]; TD-128 was
designed twice on 2026-09-25 this way). The design PR's body asks its reader to close the park item
(`board_edit.py done`). The designer's brief honours a board park; a mail from Paul to the designer covers the
current run only.

**The round.** Read the entry, the design sections it names and the code it names (entries lag
reality). Propose in chat first — Paul pushes back fast and decides fast; his answers are the
design's dated decisions and go into the history verbatim. Then write: design §s in the present
tense, every control in §4.5a, glossary if a word changes, `docs/mockups/gen.py` regenerated with
the artboards rendered (headless Chromium: `/opt/pw-browsers/chromium --headless=new
--screenshot` on the `<x-dc>` body pulled out of the artboard; see the session that built
`InboxRail`), history lines in `docs/history/TD-<n>.md`, and the entry's Log saying *Designed* (`ledger.py note`, where
`agent-cadence` runs in the container). A cloud session writes no new entry: the PR's body lists the builds, each
with its title, `Owner: grinder / Kind: build / Part of: TD-NNN` and a *Done when*, and the PR's reader files them
under ids from `ao td reserve` (AGENTS.md; design §4.4 *A session writes the ledger and the board only through the
helpers*).
`PYTHONPATH=src python3 -m pytest -q tests/test_ledger.py tests/test_primer.py` (pytest via
`pip install pytest pyyaml`; pdm is absent) before every push.

**Ids are the reader's.** A cloud session takes no TD id of its own: it has no `ao td reserve`, and its
harness pushes only its own branch, so the counter cannot reserve one for it. Name a build in the design by its
title until the reader files it and tells you the id; then cite that id. When citing an existing entry, check
`docs/ledger/archive/` as well as the open entries, and never renumber by hand (a regex renumber once flipped an
archived TD-145 to TD-146).

**Review.** For a plan or a design with decisions in it, run Sonnet rounds (a fresh agent each
round, told what earlier rounds verified) until READY, recording each round in the ADR or the
entry ([[design-review-loop-with-sonnet]]); round 1 usually finds the one hole that matters.
For every PR, run a Sonnet fact-check against the repo and post it on the PR as the evidence
comment, first line `cadence-review: SHIP|FIXED|BLOCK · claude-sonnet · docs · n findings`, the
findings verbatim with what was done. A kmaster session runs the cadence check and merges; a protected
change as AGENTS.md (*Session Hygiene*) says.

**One branch.** The session pushes only its own `claude/*` branch; after a merge, restart it from
`origin/main` (`git checkout -B <branch> origin/main`). A new round on the same branch joins the
open PR — say so in the PR body, or wait for the merge.

**Paul's standing preferences from these rounds**: show options with mockups before building
(TD-129's rule); every count on a page is a count of rows on the page now; a message to him is
read cold, first paragraph the whole of it (TD-127); the reserves are what he moves weekly.
