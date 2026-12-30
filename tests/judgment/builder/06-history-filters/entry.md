## TD-17: An item's history cannot be narrowed

**Priority:** Medium
**Type:** feature
**Added:** 2026-01-07
**Owner:** grinder
**Kind:** build
**Status:** Open

**Why:** The history of a busy item runs to pages, and what Sam wants from it is mostly one thing: what went out this
month, or what the counts put right.

**Fix:** `stock history CODE` takes `--since DAY`, for the movements of that day and after, and
`--kind receive|issue|adjust`, for the movements of one kind. The two can be given together. Each line reads as it
does now, its running quantity the item's on hand after that movement, whatever is left out of the list. Where
nothing is left to show it prints `CODE: no movements`. A DAY that is no day, or a kind that is none of the three, is
refused as the design has a refusal.

**Done when:** Both narrow the history as said, and tests hold them.
