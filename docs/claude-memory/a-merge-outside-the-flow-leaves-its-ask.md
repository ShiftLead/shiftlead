---
name: a-merge-outside-the-flow-leaves-its-ask
description: A PR a person's session merges outside the stage flow leaves the stage's "what next?" question open on its entry; it is Paul's to answer, so ask him in the same close-out
metadata:
  type: feedback
---

When a session that holds no stage rebases and merges a grinder's PR through the full gate (as the tds session did for nine PRs on 2026-12-09), the home's stage record still holds its last ask: *Build ended as other, what next?* or *The merge of this entry needs you, what next?*. The card sits on the Queue's Recently completed list, held, until it is answered.
- The answer is Paul's: tell him in the same close-out which entries now ask it, so he answers on the Queue (design §4.4b). In his own session, `ledger.py answer TD-n "<words>"` records it.
- A merge PR's title names a TD id only where it touches that entry's ledger file, or the gate's `ledger` row fails it (#5771).

**Why:** five such asks stayed on the Queue after the 2026-12-09 rebases.
**How to apply:** after merging a stage's PR by hand, name its open question to Paul before you end.
