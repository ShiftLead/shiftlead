# User Attention Board

Ledgerboard: 3
Items that need the user to act or decide, plus in-flight work parked by a session. Sessions add entries **the moment they arise** and close them when handled, through the writer (`board_edit.py done`), which moves the item into `archive/` and deletes nothing. Keep this file small — durable debt belongs in the ledger, [docs/ledger/](../ledger/README.md); this board is only "a human must act or decide."

All conventions — entry format and the `<host>` semantics, `Due:` dates and snoozing, the `Swept:`/`Swept-deep:` sweep stamps — live in `docs/cadence.md` §3 — the pinned agent-cadence's (`agent-cadence path cadence.md`; this repo pins it in `docs/cadence.toml`). That file is agent-cadence's (improvements reach this repo with a bump of the pin); this skeleton is SEED (yours, never overwritten), which is why the explanations do not live here (dev-cadence TD-17).

People: paul
Not answers: Not clear: rewrite this line — the person could not follow it. | Not clear: rewrite it — the person could not follow it.
