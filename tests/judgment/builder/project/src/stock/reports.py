"""What is read from the store."""

from collections.abc import Iterable
from dataclasses import dataclass

from stock.items import Item, Movement


@dataclass(frozen=True)
class Line:
    movement: Movement
    running: int


def low_items(items: Iterable[Item]) -> list[Item]:
    """The items that need ordering, the shortest first."""
    low = [i for i in items if i.on_hand <= i.reorder]
    return sorted(low, key=lambda i: (i.on_hand - i.reorder, i.code))


def total_value(items: Iterable[Item]) -> int:
    return sum(i.value_cents for i in items)


def history(item: Item) -> list[Line]:
    """The movements, oldest first, each with the quantity after it."""
    lines, running = [], 0
    for movement in item.movements:
        running += movement.quantity
        lines.append(Line(movement, running))
    return lines
