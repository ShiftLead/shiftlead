import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from stock.cli import main


class HiddenOrderTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.file = Path(self.dir.name) / "stock.json"

    def run_stock(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--file", str(self.file), *args])
        return code, out.getvalue(), err.getvalue()

    def add(self, code, unit, reorder, on_hand):
        self.run_stock("add", code, f"part {code}", "--unit", unit, "--reorder", reorder)
        if on_hand:
            self.run_stock("receive", code, on_hand)

    def test_what_is_low_to_twice_its_level_with_the_total(self):
        self.add("AT", "0.10", "100", "100")
        self.add("SHORT", "12.50", "200", "20")
        self.add("FINE", "1.00", "10", "11")
        self.add("NONE", "3.00", "0", None)
        before = self.file.read_bytes()
        code, out, err = self.run_stock("order")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [line.split() for line in out.splitlines()],
            [
                ["SHORT", "380", "4,750.00", "part", "SHORT"],
                ["AT", "100", "10.00", "part", "AT"],
                ["total", "4,760.00"],
            ],
        )
        self.assertEqual(self.file.read_bytes(), before)

    def test_nothing_to_order(self):
        self.add("FINE", "1.00", "10", "11")
        self.add("NONE", "3.00", "0", None)
        self.assertEqual(self.run_stock("order")[:2], (0, "nothing to order\n"))
