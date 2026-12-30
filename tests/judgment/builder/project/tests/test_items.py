import unittest
from datetime import date

from stock.errors import StockError
from stock.items import Item, Movement

DAY = date(2026, 1, 5)


class ItemTest(unittest.TestCase):
    def item(self) -> Item:
        item = Item("BOLT-M6", "M6 bolt", unit_cents=12, reorder=10)
        item.add(Movement("receive", 100, DAY))
        return item

    def test_on_hand_is_the_sum_of_the_movements(self):
        item = self.item()
        item.add(Movement("issue", -30, DAY))
        item.add(Movement("adjust", -2, DAY, "count"))
        self.assertEqual(item.on_hand, 68)
        self.assertEqual(item.value_cents, 68 * 12)

    def test_on_hand_never_goes_below_zero(self):
        item = self.item()
        with self.assertRaises(StockError):
            item.add(Movement("issue", -101, DAY))
        self.assertEqual(item.on_hand, 100)

    def test_a_movement_moves_its_own_way(self):
        for kind, quantity in (("receive", -1), ("issue", 1), ("adjust", 1), ("sell", 1)):
            with self.assertRaises(StockError, msg=kind):
                Movement(kind, quantity, DAY)

    def test_an_item_reads_back_as_written(self):
        item = self.item()
        self.assertEqual(Item.from_dict(item.as_dict()), item)


if __name__ == "__main__":
    unittest.main()
