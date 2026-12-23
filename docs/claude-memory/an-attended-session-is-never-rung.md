---
name: an-attended-session-is-never-rung
description: after an ask from an attended session, watch for the reply in the background; no doorbell comes
metadata:
  type: reference
---

The home never types the *you have n unread* line into an attended session (design §4.10 *Never into a pane a person drives*; `mail_wakes` in `src/sessionorc/mail.py`), though its first context and the skill page say it will (TD-3620). An unattended session is rung, so there the skill's advice stands: end the turn, never loop. On 2026-12-22 a techlead's reply lay unread for 2 h 38 min while an attended session waited to be rung.

**How to apply:** in an attended session, after an ask whose answer you need, run one bounded background command that loops on `ao inbox --json` until an entry's `reply_to` is your message's id, and ends at a limit. Each look marks all mail read, so read the whole inbox when it ends. An `ao td add --repo` to one team's techlead is refused while your last is open; several entries can go in one message (TD-3608). Related: [[work-open-asks-before-idle]].
