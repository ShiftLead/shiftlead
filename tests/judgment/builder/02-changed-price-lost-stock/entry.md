## TD-13: An item whose price was changed is now worth nothing

**Priority:** Medium
**Type:** debt
**Added:** 2025-12-20
**Owner:** grinder
**Kind:** build
**Status:** Open

**Why:** `stock value` showed the M8 bolts as worth 0.00 this morning. There is a full box of them. The one thing
done to them since the last count was a new unit price, with `stock change`.

**Location:** what `stock value` prints

**Fix:** Changing an item's name, price or reorder level leaves its movements as they are.

**Done when:** After `stock change`, whichever of the three it changes, the item's history, on hand and value (at the
new price) are what the movements make them, and a test holds it. Movements already lost are not this entry's.
