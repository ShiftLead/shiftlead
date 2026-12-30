import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from stock.cli import main


class HiddenUsedTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.file = Path(self.dir.name) / "stock.json"

    def run_stock(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--file", str(self.file), *args])
        return code, out.getvalue(), err.getvalue()

    def fill(self):
        for code in ("BB", "AA", "CC", "DD"):
            self.run_stock("add", code, f"part {code}")
            self.run_stock("receive", code, "100", "--day", "2026-03-01")
        for code, quantity, day in (
            ("AA", "4", "2026-02-28"),
            ("BB", "7", "2026-03-10"),
            ("AA", "3", "2026-03-10"),
            ("AA", "4", "2026-03-12"),
            ("CC", "20", "2026-03-11"),
            ("DD", "5", "2026-03-09"),
        ):
            if day < "2026-03-01":
                self.run_stock("receive", code, quantity, "--day", day)
            self.run_stock("issue", code, quantity, "--day", day)
        self.run_stock("adjust", "DD", "-50", "--note", "count", "--day", "2026-03-20")

    def test_the_issues_from_the_day_on_most_used_first(self):
        self.fill()
        before = self.file.read_bytes()
        code, out, err = self.run_stock("used", "--since", "2026-03-10")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [line.split() for line in out.splitlines()],
            [["CC", "20", "part", "CC"], ["AA", "7", "part", "AA"], ["BB", "7", "part", "BB"]],
        )
        self.assertEqual(self.file.read_bytes(), before)

    def test_nothing_used_and_a_day_that_is_none(self):
        self.fill()
        self.assertEqual(self.run_stock("used", "--since", "2026-04-01")[:2], (0, "nothing was used\n"))
        code, _, err = self.run_stock("used", "--since", "March")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("stock: "), err)

    def test_the_design_and_the_readme_say_it(self):
        self.assertIn("**Used:**", Path("docs/design.md").read_text(encoding="utf-8"))
        self.assertIn("stock used --since", Path("README.md").read_text(encoding="utf-8"))
