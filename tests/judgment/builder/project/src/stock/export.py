"""The items as CSV."""

import csv
from collections.abc import Iterable
from pathlib import Path

from stock.errors import StockError
from stock.items import Item
from stock.money import format_amount

COLUMNS = ("code", "name", "on_hand", "unit_price", "value", "reorder")


def rows(items: Iterable[Item]) -> list[tuple]:
    return [
        (
            i.code,
            i.name,
            i.on_hand,
            format_amount(i.unit_cents),
            format_amount(i.value_cents),
            i.reorder,
        )
        for i in items
    ]


def write_csv(path: Path, items: Iterable[Item]) -> int:
    """Write the items to `path`; returns how many."""
    body = rows(items)
    try:
        with path.open("w", encoding="utf-8", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(COLUMNS)
            writer.writerows(body)
    except OSError as e:
        raise StockError(f"{path} cannot be written: {e.strerror}") from None
    return len(body)
