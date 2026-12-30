import unittest

from stock.errors import StockError
from stock.money import format_amount, parse_amount


class AmountTest(unittest.TestCase):
    def test_amounts_are_cents(self):
        for text, cents in (("12", 1200), ("12.3", 1230), ("0.05", 5), (" 7.25 ", 725)):
            self.assertEqual(parse_amount(text), cents, text)

    def test_what_is_no_amount_is_refused(self):
        for text in ("", "-1", "1,000", "1.234", "a"):
            with self.assertRaises(StockError, msg=text):
                parse_amount(text)

    def test_an_amount_is_read_with_its_thousands(self):
        self.assertEqual(format_amount(123405), "1,234.05")
        self.assertEqual(format_amount(-5), "-0.05")


if __name__ == "__main__":
    unittest.main()
