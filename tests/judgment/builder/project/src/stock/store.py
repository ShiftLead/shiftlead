"""The data file: read, and written whole or not at all."""

import json
import os
import tempfile
from pathlib import Path

from stock.errors import DataError, StockError, UnknownItem
from stock.items import Item

VERSION = 1


class Store:
    """The items by code, as the data file holds them."""

    def __init__(self, path: Path, items: dict[str, Item] | None = None):
        self.path = path
        self.items = items or {}

    @classmethod
    def open(cls, path: Path) -> "Store":
        """The store at `path`; an empty one where there is no file yet."""
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls(path)
        except OSError as e:
            raise DataError(f"{path} cannot be read: {e.strerror}") from None
        try:
            raw = json.loads(text)
            if raw["version"] != VERSION:
                raise DataError(f"{path} is of version {raw['version']}, not {VERSION}")
            items = [Item.from_dict(i) for i in raw["items"]]
        except (ValueError, KeyError, TypeError) as e:
            raise DataError(f"{path} is not stock data: {e}") from None
        return cls(path, {i.code: i for i in items})

    def save(self) -> None:
        """Write a temporary file beside the data file and move it into place."""
        data = {"version": VERSION, "items": [i.as_dict() for i in self.sorted()]}
        handle, name = tempfile.mkstemp(dir=self.path.parent, suffix=".json.tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(data, out, indent=1)
                out.write("\n")
            os.replace(name, self.path)
        except OSError as e:
            Path(name).unlink(missing_ok=True)
            raise DataError(f"{self.path} cannot be written: {e.strerror}") from None

    def get(self, code: str) -> Item:
        try:
            return self.items[code]
        except KeyError:
            raise UnknownItem(code) from None

    def put(self, item: Item) -> None:
        """Add a new item."""
        if item.code in self.items:
            raise StockError(f"there is an item {item.code} already")
        self.items[item.code] = item

    def sorted(self) -> list[Item]:
        return [self.items[code] for code in sorted(self.items)]
