---
name: work-open-asks-before-idle
description: a session never ends a turn listing asks it has not acted on — the doorbell never rings a read ask again
metadata:
  type: feedback
---

Before ending a turn, work every open ask in the inbox (`ao inbox`, entries marked *open*) to an answer, a hand-off, or a filed entry; never end on a list of asks "still open, not acted on".

**Why:** the doorbell rings only on mail past the `mail_decided` watermark, so an ask already read is never rung again; the idle line that names waiting questions is a nudge, not a substitute for settling them. On 2026-11-06 the techlead seat ended a turn listing seven open asks and slept on them until Paul noticed and asked "why do you go idle with asks still open?" (TD-1435 closed the gap). Several of those asks turned out to be already fixed or already filed — a five-minute check settles them.

**How to apply:** after the asked-for work, re-read `ao inbox` and settle each open ask: a reply with `--verdict` for a PR's ask, `--outcome` for the person's, a reply naming the entry for a filing request. Any record, a seat or not, may reply to an ask it holds (TD-1435). Related: [[never-count-the-unread-inbox]], [[read-inbox-before-merging]].
