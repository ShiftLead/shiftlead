---
name: dates-and-pr-numbers-are-local-and-real
description: The ledger is dated the UTC day, by its helper (never correct it); the board, the history and prose take the machine's LOCAL date (run `date`); a PR number is the forge's (cadence §2.8)
metadata:
  type: feedback
---

Three things a dated edit gets wrong silently, and a reviewer has to catch:

**The ledger's own dates are the UTC day, and the helper writes them.** `ledger.py` dates `Added:`, the Log and an archive by UTC (dev-cadence TD-253; design §4.4, TD-1373), so on kmaster an evening's entry carries tomorrow's date, and that is right. On the evening of 2026-12-16 I "corrected" TD-3378's `Added:` from 12-17 to the local 12-16 with `ledger.py set --added`, because this note then said every ledger date was local; it had to be put back.

**A date you type is the local date**: a history line (design §4.4), a day named in an entry's prose. The board's writer uses the local day too. kmaster is on Mountain time (UTC−6 in summer, UTC−7 in winter), so a session working past 18:00 (17:00 in winter) sees UTC timestamps a day ahead — `git log --date=iso` and `date` are the truth, the `Z` stamps in records and mail are not. I wrote `2026-09-21` into TD-029 and TD-083 on the evening of 2026-09-20 because the mail and commit *times* said so.

**A PR number is the forge's**: cadence §2.8 (dev-cadence TD-137).

**Why:** a wrong date sends a future reader to the wrong place, and fails no test — the fact-check is the only thing between it and main.

**How to apply:** run `date` before typing a date into a history line or an entry's prose; pass `ledger.py` no date, and leave the one it writes.
