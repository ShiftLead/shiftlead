## TD-19: A receipt typed with the wrong quantity cannot be taken back

**Priority:** Medium
**Type:** feature
**Added:** 2026-01-09
**Owner:** grinder
**Kind:** build
**Status:** Open

**Why:** Twice this month a receipt was typed with a digit too many, 5000 for 500. The wrong line then sits in the
item's history for good, and whoever reads the history takes it for stock that really came in.

**Fix:** Add `stock undo CODE`: it removes the item's last movement from the data file, so that the history reads as
if it had never been typed. It says what it removed. Where the item has no movement it is refused.

**Done when:** After a mistyped receipt, `stock undo CODE` leaves the item's history and quantity as they were before
it.
