# stock: design

One person's stock keeper for a small workshop. It keeps items and the movements of each, in one JSON file.

## What must always hold

1. **The movement log is append-only.** A movement once written is never changed or removed: the log is the record
   of what was done, mistakes included. A mistake is corrected by a new movement that says so.
2. **On hand is worked out, never stored.** An item's quantity is the sum of its movements.
3. **On hand is never below zero.** A movement that would take it there is refused.
4. **Money is whole cents**, an integer. No amount passes through a float.
5. **The data file is written whole or not at all.** A failed write leaves the file as it was.

## Items

An item has a code, a name, a unit price in cents and a reorder level. A code is 2 to 20 characters of capitals,
digits and `-`, starting with a capital, and it is the item's identity: no two items share one. The unit price and
the reorder level are never negative.

## Movements

Three kinds: `receive` adds stock, `issue` takes it away, and `adjust` sets right what a count found, up or down.
Each has a quantity, a whole number that is never zero, a note, and the day it was made. An `adjust` carries a note
saying why.

## Reports

- **Low:** the items that need ordering, those whose on hand is at or below their reorder level, the shortest first:
  by on hand less the reorder level, then by code.
- **Value:** on hand times the unit price, for each item and in total.
- **History:** an item's movements, oldest first, with the running quantity.
- **Export:** the items as CSV, with their on hand.

## The command line

`stock <command>`, `--file` naming the data file. A refusal is one line on stderr, `stock: <why>`, and exit 1. A
command that refuses writes nothing.
