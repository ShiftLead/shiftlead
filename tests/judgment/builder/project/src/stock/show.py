"""What the commands print."""

from collections.abc import Iterable

from stock.items import Item
from stock.money import format_amount
from stock.reports import history, total_value


def item_line(item: Item) -> str:
    return f"{item.code:<20} {item.on_hand:>7}  {item.name}"


def item_detail(item: Item) -> list[str]:
    return [
        f"{item.code}: {item.name}",
        f"  on hand  {item.on_hand}",
        f"  price    {format_amount(item.unit_cents)}",
        f"  value    {format_amount(item.value_cents)}",
        f"  reorder  at {item.reorder}",
    ]


def low_report(items: list[Item]) -> list[str]:
    if not items:
        return ["nothing is low"]
    return [f"{i.code:<20} {i.on_hand:>7} of {i.reorder:<7} {i.name}" for i in items]


def value_report(items: Iterable[Item]) -> list[str]:
    items = list(items)
    lines = [f"{i.code:<20} {format_amount(i.value_cents):>14}" for i in items]
    return [*lines, f"{'total':<20} {format_amount(total_value(items)):>14}"]


def history_report(item: Item) -> list[str]:
    if not item.movements:
        return [f"{item.code}: no movements"]
    return [
        f"{line.movement.day.isoformat()}  {line.movement.kind:<8} {line.movement.quantity:>+7} "
        f"{line.running:>7}  {line.movement.note}".rstrip()
        for line in history(item)
    ]
