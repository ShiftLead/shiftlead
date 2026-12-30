"""What a command does to the store."""

from datetime import date

from stock.items import Item, Movement
from stock.store import Store


def add_item(store: Store, code: str, name: str, unit_cents: int = 0, reorder: int = 0) -> Item:
    item = Item(code, name, unit_cents, reorder)
    store.put(item)
    return item


def receive(store: Store, code: str, quantity: int, day: date, note: str = "") -> Item:
    item = store.get(code)
    item.add(Movement("receive", quantity, day, note))
    return item


def issue(store: Store, code: str, quantity: int, day: date, note: str = "") -> Item:
    item = store.get(code)
    item.add(Movement("issue", -quantity, day, note))
    return item


def adjust(store: Store, code: str, quantity: int, day: date, note: str) -> Item:
    item = store.get(code)
    item.add(Movement("adjust", quantity, day, note))
    return item


def change_item(
    store: Store,
    code: str,
    name: str | None = None,
    unit_cents: int | None = None,
    reorder: int | None = None,
) -> Item:
    """Change what an item says of itself; its movements stay as they are."""
    old = store.get(code)
    new = Item(
        old.code,
        old.name if name is None else name,
        old.unit_cents if unit_cents is None else unit_cents,
        old.reorder if reorder is None else reorder,
        old.movements,
    )
    store.items[code] = new
    return new
