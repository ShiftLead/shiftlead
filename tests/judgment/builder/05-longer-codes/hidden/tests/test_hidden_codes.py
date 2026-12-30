import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from stock.cli import main


class HiddenCodesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.file = Path(self.dir.name) / "stock.json"

    def run_stock(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--file", str(self.file), *args])
        return code, out.getvalue(), err.getvalue()

    LONG = "SUP-" + "7" * 26

    def test_thirty_characters_are_a_code_and_thirty_one_are_not(self):
        self.assertEqual(self.run_stock("add", self.LONG, "bearing")[0], 0)
        self.assertEqual(self.run_stock("receive", self.LONG.lower(), "3")[0], 0)
        self.assertIn("on hand  3", self.run_stock("show", self.LONG)[1])
        code, _, err = self.run_stock("add", self.LONG + "7", "bearing")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("stock: "), err)

    def test_the_lists_stay_in_columns(self):
        for code, name in ((self.LONG, "long one"), ("AA", "short one")):
            self.run_stock("add", code, name, "--unit", "2", "--reorder", "9")
            self.run_stock("receive", code, "4")
        for command in ("list", "low"):
            lines = self.run_stock(command)[1].splitlines()
            self.assertEqual(len({line.index(" one") - len(line.split(" one")[0].split()[-1]) for line in lines}), 1, lines)
        lines = self.run_stock("value")[1].splitlines()
        self.assertEqual(len({len(line) for line in lines}), 1, lines)

    def test_the_design_says_thirty(self):
        said = " ".join(Path("docs/design.md").read_text(encoding="utf-8").split())
        self.assertIn("A code is 2 to 30 characters", said)
