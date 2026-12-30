import unittest
from datetime import date

from stock.items import Item, Movement
from stock.reports import history, low_items, total_value

DAY = date(2026, 1, 5)


def item(code: str, on_hand: int, reorder: int, cents: int = 0) -> Item:
    made = Item(code, code.lower(), cents, reorder)
    if on_hand:
        made.add(Movement("receive", on_hand, DAY))
    return made


class ReportsTest(unittest.TestCase):
    def test_low_is_the_shortest_first(self):
        items = [item("AA", 9, 10), item("BB", 0, 10), item("CC", 40, 10)]
        self.assertEqual([i.code for i in low_items(items)], ["BB", "AA"])

    def test_the_total_is_every_items_value(self):
        self.assertEqual(total_value([item("AA", 3, 0, 25), item("BB", 2, 0, 100)]), 275)

    def test_history_runs_the_quantity(self):
        made = item("AA", 10, 0)
        made.add(Movement("issue", -4, DAY))
        self.assertEqual([line.running for line in history(made)], [10, 6])


if __name__ == "__main__":
    unittest.main()
