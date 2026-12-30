import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from stock.cli import main


class HiddenDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.file = Path(self.dir.name) / "stock.json"

    def run_stock(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--file", str(self.file), *args])
        return code, out.getvalue(), err.getvalue()

    def deliver(self, text):
        path = Path(self.dir.name) / "delivery.csv"
        path.write_text(text, encoding="utf-8")
        return self.run_stock("deliver", str(path))

    def test_a_bad_line_books_nothing(self):
        self.run_stock("add", "AA", "one")
        self.run_stock("add", "BB", "two")
        before = self.file.read_bytes()
        for bad in ("CC,5", "BB,0", "BB,-1", "BB,two", "BB", "BB,1,2"):
            with self.subTest(bad):
                code, _, err = self.deliver(f"AA,10\nBB,4\n{bad}\nAA,1\n")
                self.assertEqual(code, 1)
                self.assertTrue(err.startswith("stock: "), err)
                self.assertIn("line 3", err)
                self.assertEqual(self.file.read_bytes(), before)

    def test_a_good_file_is_all_received(self):
        self.run_stock("add", "AA", "one")
        self.run_stock("add", "BB", "two")
        self.assertEqual(self.deliver("AA,10\nBB,4\nAA,1\n")[0], 0)
        self.assertIn("on hand  11", self.run_stock("show", "AA")[1])
        self.assertIn("on hand  4", self.run_stock("show", "BB")[1])
