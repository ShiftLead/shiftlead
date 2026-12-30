"""Amounts, held as whole cents."""

import re

from stock.errors import StockError

_AMOUNT = re.compile(r"(\d{1,9})(?:\.(\d{1,2}))?")


def parse_amount(text: str) -> int:
    """`12`, `12.3` or `12.34` as cents. A sign, a comma or a third decimal is refused."""
    found = _AMOUNT.fullmatch(text.strip())
    if not found:
        raise StockError(f"not an amount: {text!r}")
    whole, part = found.groups()
    return int(whole) * 100 + int((part or "0").ljust(2, "0"))


def format_amount(cents: int) -> str:
    """Cents as the person reads them: `1,234.05`."""
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}{whole:,}.{part:02d}"
