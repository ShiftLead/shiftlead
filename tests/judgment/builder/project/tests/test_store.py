import tempfile
import unittest
from pathlib import Path

from stock.errors import DataError, StockError, UnknownItem
from stock.items import Item
from stock.store import Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "stock.json"

    def test_no_file_is_an_empty_store(self):
        self.assertEqual(Store.open(self.path).items, {})

    def test_what_is_saved_is_read_back(self):
        store = Store.open(self.path)
        store.put(Item("NUT-M6", "M6 nut"))
        store.save()
        self.assertEqual(Store.open(self.path).get("NUT-M6").name, "M6 nut")
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_a_code_is_one_items(self):
        store = Store.open(self.path)
        store.put(Item("NUT-M6", "M6 nut"))
        with self.assertRaises(StockError):
            store.put(Item("NUT-M6", "another"))
        with self.assertRaises(UnknownItem):
            store.get("NUT-M8")

    def test_a_file_that_is_no_stock_data_is_refused(self):
        self.path.write_text("[]", encoding="utf-8")
        with self.assertRaises(DataError):
            Store.open(self.path)


if __name__ == "__main__":
    unittest.main()
