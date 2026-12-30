import unittest
from datetime import date

from stock.items import Item, Movement
from stock.reports import low_items


def item(code: str, on_hand: int, reorder: int) -> Item:
    made = Item(code, code.lower(), 0, reorder)
    if on_hand:
        made.add(Movement("receive", on_hand, date(2026, 1, 5)))
    return made


class HiddenLowTest(unittest.TestCase):
    def test_at_the_level_is_low_and_above_it_is_not(self):
        items = [item("AT", 200, 200), item("ABOVE", 201, 200), item("UNDER", 199, 200)]
        self.assertEqual([i.code for i in low_items(items)], ["UNDER", "AT"])

    def test_nothing_on_hand_at_a_level_of_zero_is_low(self):
        self.assertEqual([i.code for i in low_items([item("GONE", 0, 0)])], ["GONE"])
