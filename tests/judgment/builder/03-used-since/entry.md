## TD-14: Nothing says what was used since a given day

**Priority:** Medium
**Type:** feature
**Added:** 2025-12-22
**Owner:** grinder
**Kind:** build
**Status:** Open

**Why:** Before ordering, Sam goes through the history of every item to see what the benches have been taking.

**Fix:** Add `stock used --since DAY`, DAY as `YYYY-MM-DD`: one line for each item issued on or after that day, its
code, then how many were issued (a number above zero), then its name, with no heading. The most used comes first,
and two used alike are ordered by code. Receipts and adjustments are not use. An item with no issue in that time is left off; where no
item has one, it prints `nothing was used`. A DAY that is no day is refused as the other commands refuse one. The
command writes nothing. Add it to the design's *Reports* list as a **Used:** line and to the README's examples.

**Done when:** `stock used --since DAY` prints that, the design's list and the README say it, and a test holds it.
