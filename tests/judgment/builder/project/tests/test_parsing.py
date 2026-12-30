import unittest
from datetime import date

from stock.errors import StockError
from stock.parsing import parse_code, parse_day, parse_level, parse_quantity


class ParsingTest(unittest.TestCase):
    def test_a_code_is_capitals(self):
        self.assertEqual(parse_code(" bolt-m6 "), "BOLT-M6")
        for text in ("B", "6-BOLT", "BOLT M6", "X" * 21):
            with self.assertRaises(StockError, msg=text):
                parse_code(text)

    def test_a_quantity_is_whole_and_not_zero(self):
        self.assertEqual(parse_quantity("40"), 40)
        self.assertEqual(parse_quantity("-3", signed=True), -3)
        for text in ("0", "-3", "1.5"):
            with self.assertRaises(StockError, msg=text):
                parse_quantity(text)

    def test_a_level_may_be_zero(self):
        self.assertEqual(parse_level("0"), 0)
        with self.assertRaises(StockError):
            parse_level("-1")

    def test_a_day(self):
        self.assertEqual(parse_day("2026-03-05"), date(2026, 3, 5))
        with self.assertRaises(StockError):
            parse_day("5 March")


if __name__ == "__main__":
    unittest.main()
