## TD-15: The purchase list is worked out by hand

**Priority:** Medium
**Type:** feature
**Added:** 2026-01-03
**Owner:** grinder
**Kind:** build
**Status:** Open

**Why:** On Fridays Sam copies what is low onto paper, works out how many of each to buy and what it comes to, and
gets the sums wrong.

**Fix:** Add `stock order`. It lists what needs ordering, the items and their order as `stock low` has them. For each:
the code, how many to buy to bring its on hand to twice its reorder level, what that many cost at the unit price
(written as amounts are elsewhere), then the name. An item there is nothing to buy of (its reorder level is 0) is
left off. There is no heading. A last line reads `total` and the sum of the costs. Where
there is nothing to buy it prints `nothing to order` and no total. The command writes nothing. Say it in the design's *Reports* list and in the
README's examples.

**Done when:** `stock order` prints that list, and a test holds it.
