"""What a person types, checked."""

import re
from datetime import date

from stock.errors import StockError

_CODE = re.compile(r"[A-Z][A-Z0-9-]{1,19}")


def parse_code(text: str) -> str:
    """An item's code, in capitals whatever was typed."""
    code = text.strip().upper()
    if not _CODE.fullmatch(code):
        raise StockError(f"not an item code: {text!r}")
    return code


def parse_quantity(text: str, signed: bool = False) -> int:
    """A whole number of units, never zero; negative only where `signed`."""
    try:
        quantity = int(text.strip())
    except ValueError:
        raise StockError(f"not a whole number: {text!r}") from None
    if quantity == 0:
        raise StockError("a quantity of zero moves nothing")
    if quantity < 0 and not signed:
        raise StockError(f"a quantity to move is above zero, not {quantity}")
    return quantity


def parse_level(text: str) -> int:
    """A reorder level: a whole number, zero or more."""
    try:
        level = int(text.strip())
    except ValueError:
        raise StockError(f"not a whole number: {text!r}") from None
    if level < 0:
        raise StockError("a reorder level is never negative")
    return level


def parse_day(text: str) -> date:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise StockError(f"not a day (YYYY-MM-DD): {text!r}") from None
