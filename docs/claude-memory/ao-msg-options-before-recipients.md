---
name: ao-msg-options-before-recipients
description: "A send piped through `| tail` hid a usage error once (options after the recipients, before TD-1001): read `ao msg`'s reply, never its tail"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 3adf6465-2942-42da-a263-485d7ccef4c6
  modified: 2026-10-01T17:41:59.929Z
---

(Retired: until TD-1001, resolved 2026-10-25, an option after the first recipient — `ao msg person --kind note "…"` — made argparse exit 2 with `unrecognized arguments: <the text>`. `msg`'s options, `--json` among them, now go anywhere among the addressees and the text.) What still holds: a failed `ao msg` can look like a sent one when its output is cut.

**Why:** On 2026-10-01 the manager's wind-down note to Paul was "sent" with `| tail -3`; the tail showed only the end of the echoed text, which looked like a delivered message. It had not been sent. Found by looking for it in the person inbox; the resend returned `delivered: ['person']`.

**How to apply:** after any `ao msg` whose result matters, read the response (`ao --json msg …` → `delivered`) instead of piping it through `tail`/`head`. Related: [[designer-run-lessons-2026-09-28]] (an `ao msg` warning is not a refusal).
