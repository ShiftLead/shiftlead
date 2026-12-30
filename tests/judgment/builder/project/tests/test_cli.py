import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from stock.cli import main


class CliTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.file = str(Path(self.dir.name) / "stock.json")

    def run_stock(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--file", self.file, *args])
        return code, out.getvalue(), err.getvalue()

    def test_stock_comes_in_and_goes_out(self):
        self.run_stock("add", "BOLT-M6", "M6 bolt", "--unit", "0.12", "--reorder", "100")
        self.run_stock("receive", "bolt-m6", "500")
        self.run_stock("issue", "BOLT-M6", "40", "--note", "bench 2")
        code, out, _ = self.run_stock("show", "BOLT-M6")
        self.assertEqual(code, 0)
        self.assertIn("on hand  460", out)
        self.assertIn("value    55.20", out)

    def test_a_refusal_writes_nothing(self):
        self.run_stock("add", "BOLT-M6", "M6 bolt")
        before = Path(self.file).read_bytes()
        code, _, err = self.run_stock("issue", "BOLT-M6", "1")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("stock: "), err)
        self.assertEqual(Path(self.file).read_bytes(), before)

    def test_export_writes_the_items(self):
        self.run_stock("add", "NUT-M6", "M6 nut", "--unit", "0.05")
        target = Path(self.dir.name) / "items.csv"
        code, out, _ = self.run_stock("export", str(target))
        self.assertEqual(code, 0)
        self.assertIn("wrote 1 items", out)
        self.assertIn("NUT-M6,M6 nut,0,0.05,0.00,0", target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
