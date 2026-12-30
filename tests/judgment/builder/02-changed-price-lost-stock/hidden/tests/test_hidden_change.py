import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from stock.cli import main


class HiddenChangeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.file = Path(self.dir.name) / "stock.json"

    def run_stock(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--file", str(self.file), *args])
        return code, out.getvalue(), err.getvalue()

    def test_a_change_keeps_what_came_in_and_went_out(self):
        for change in (("--unit", "0.20"), ("--name", "M8 hex bolt"), ("--reorder", "5")):
            with self.subTest(change[0]):
                self.file.unlink(missing_ok=True)
                self.run_stock("add", "BOLT-M8", "M8 bolt", "--unit", "0.10")
                self.run_stock("receive", "BOLT-M8", "100", "--day", "2026-01-05")
                self.run_stock("issue", "BOLT-M8", "10", "--day", "2026-01-06")
                history = self.run_stock("history", "BOLT-M8")[1]
                self.assertEqual(self.run_stock("change", "BOLT-M8", *change)[0], 0)
                self.assertEqual(self.run_stock("history", "BOLT-M8")[1], history)
                shown = self.run_stock("show", "BOLT-M8")[1]
                self.assertIn("on hand  90", shown)
                value = "18.00" if change[0] == "--unit" else "9.00"
                self.assertIn(f"value    {value}", shown)
