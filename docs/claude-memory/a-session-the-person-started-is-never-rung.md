---
name: a-session-the-person-started-is-never-rung
description: after an ask from a session the person started, watch for the reply in the background; no doorbell comes
metadata:
  type: reference
---

The home never types the *you have n unread* line into a session the person started (design §4.10 *Never into a pane a person drives*; `_bell_blocked` in `src/sessionorc/agent_wake.py`), though its first context says it will (TD-3620). On 2026-12-22 a techlead's reply lay unread for 2 h 38 min while the session waited to be rung.

**How to apply:** after an `ao td add --repo` or an `ao msg` ask whose answer you need, run one bounded background command that loops on `ao inbox --json` until an entry's `reply_to` is your message's id, and ends at a limit. Its end starts your turn. Several entries for one repo can go in one message; a second ask is refused while the first is open (TD-3608). Related: [[work-open-asks-before-idle]].
