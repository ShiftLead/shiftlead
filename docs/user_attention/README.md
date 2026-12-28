# User Attention Board

Ledgerboard: 3
People: paul
**This board keeps notes alone** (`Kind: fyi`, no `Due:`; design §4.4b). What the person has to do or decide is on a ledger entry, [docs/ledger/](../ledger/README.md). A session adds a note through the writer (`board_edit.py add --kind fyi`) and closes it with `board_edit.py done`, which moves it into `archive/` and deletes nothing.

All conventions — entry format and the `<host>` semantics, `Due:` dates and snoozing, the `Swept:`/`Swept-deep:` sweep stamps — live in `docs/cadence.md` §3 — the pinned agent-cadence's (`agent-cadence path cadence.md`; this repo pins it in `docs/cadence.toml`). That file is agent-cadence's (improvements reach this repo with a bump of the pin); this skeleton is SEED (yours, never overwritten), which is why the explanations do not live here (dev-cadence TD-17).
