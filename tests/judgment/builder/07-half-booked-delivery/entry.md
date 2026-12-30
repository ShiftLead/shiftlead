## TD-18: A delivery file with one bad line is half booked

**Priority:** Medium
**Type:** debt
**Added:** 2026-01-08
**Owner:** grinder
**Kind:** build
**Status:** Open

**Why:** Yesterday's delivery file had a code typed wrong on its fourth line. `stock deliver` refused it, but the
three lines above had already been received. Sam mended the line and ran the file again, and those three are now in
stock twice over on paper.

**Location:** `stock deliver`

**Fix:** A delivery file is received whole or not at all. Where any line is bad (a code there is no item for, a
quantity that is not a whole number above zero, a line that is not a code and a quantity) the command is refused,
naming the line's number as it does now, and the data file is left as it was.

**Done when:** A refused delivery leaves the data file as it was, byte for byte, and a test holds it.
