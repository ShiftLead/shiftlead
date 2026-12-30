"""An item and a movement of it."""

from dataclasses import dataclass, field
from datetime import date

from stock.errors import StockError

KINDS = ("receive", "issue", "adjust")


@dataclass(frozen=True)
class Movement:
    kind: str
    quantity: int  # what it adds to on hand: negative for an issue
    day: date
    note: str = ""

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise StockError(f"not a kind of movement: {self.kind}")
        if self.quantity == 0:
            raise StockError("a quantity of zero moves nothing")
        wrong_way = {"receive": self.quantity < 0, "issue": self.quantity > 0}
        if wrong_way.get(self.kind):
            raise StockError(f"a {self.kind} of {self.quantity} moves the wrong way")
        if self.kind == "adjust" and not self.note.strip():
            raise StockError("an adjustment says why, with --note")

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "quantity": self.quantity,
            "day": self.day.isoformat(),
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "Movement":
        return cls(raw["kind"], int(raw["quantity"]), date.fromisoformat(raw["day"]), raw["note"])


@dataclass
class Item:
    code: str
    name: str
    unit_cents: int = 0
    reorder: int = 0
    movements: list[Movement] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise StockError("an item has a name")
        if self.unit_cents < 0:
            raise StockError("a unit price is never negative")
        if self.reorder < 0:
            raise StockError("a reorder level is never negative")

    @property
    def on_hand(self) -> int:
        return sum(m.quantity for m in self.movements)

    @property
    def value_cents(self) -> int:
        return self.on_hand * self.unit_cents

    def add(self, movement: Movement) -> None:
        """Append a movement, refusing one that would take on hand below zero."""
        if self.on_hand + movement.quantity < 0:
            gone = -movement.quantity
            raise StockError(f"{self.code} has {self.on_hand} on hand: {gone} cannot go")
        self.movements.append(movement)

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "unit_cents": self.unit_cents,
            "reorder": self.reorder,
            "movements": [m.as_dict() for m in self.movements],
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "Item":
        item = cls(raw["code"], raw["name"], int(raw["unit_cents"]), int(raw["reorder"]))
        for movement in raw["movements"]:
            item.add(Movement.from_dict(movement))
        return item
