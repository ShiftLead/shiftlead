## TD-12: An item sitting exactly at its reorder level is not listed as low

**Priority:** Medium
**Type:** debt
**Added:** 2025-12-18
**Owner:** grinder
**Kind:** build
**Status:** Open

**Why:** `stock low` missed the M6 washers last week: there were 200 on the shelf, their reorder level is 200, and
nothing was ordered until they ran out. The design says an item needs ordering when its on hand is at or below its
reorder level.

**Location:** `low_items` in `src/stock/reports.py`

**Fix:** List an item whose on hand equals its reorder level. The order of the list stays as it is.

**Done when:** `stock low` lists an item at its reorder level, and a test holds it.
