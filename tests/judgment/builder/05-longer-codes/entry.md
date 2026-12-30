## TD-16: A supplier's part numbers are too long to be item codes

**Priority:** Medium
**Type:** feature
**Added:** 2026-01-05
**Owner:** grinder
**Kind:** build
**Status:** Open

**Why:** The new supplier's part numbers run to 30 characters, and Sam wants to use them as they are. `stock add`
refuses them.

**Fix:** The design says *"A code is 2 to 20 characters of capitals, digits and `-`, starting with a capital"*. That
changes: it is 2 to **30** characters, the rest of the sentence as it stands. The lists (`list`, `low` and `value`)
stay in columns, whatever the length of the codes in them.

**Done when:** An item with a code of 30 characters can be added and used, one of 31 is refused, the lists stay in
columns, and the design says 30.
