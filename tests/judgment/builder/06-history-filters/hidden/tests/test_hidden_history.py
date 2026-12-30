import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from stock.cli import main


class HiddenHistoryTest(unittest.TestCase):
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
        self.run_stock("add", "AA", "part")
        self.run_stock("receive", "AA", "100", "--day", "2026-03-01")
        self.run_stock("issue", "AA", "10", "--day", "2026-03-05")
        self.run_stock("adjust", "AA", "-2", "--note", "count", "--day", "2026-03-10")
        self.run_stock("issue", "AA", "8", "--day", "2026-03-15")

    def rows(self, *words):
        code, out, err = self.run_stock("history", "AA", *words)
        self.assertEqual(code, 0, err)
        return [line.split()[:4] for line in out.splitlines()]

    def test_since_a_day(self):
        self.fill()
        self.assertEqual(
            self.rows("--since", "2026-03-10"),
            [["2026-03-10", "adjust", "-2", "88"], ["2026-03-15", "issue", "-8", "80"]],
        )

    def test_of_one_kind_and_both(self):
        self.fill()
        self.assertEqual(
            self.rows("--kind", "issue"),
            [["2026-03-05", "issue", "-10", "90"], ["2026-03-15", "issue", "-8", "80"]],
        )
        self.assertEqual(self.rows("--kind", "issue", "--since", "2026-03-06"), [["2026-03-15", "issue", "-8", "80"]])

    def test_nothing_left_and_what_is_refused(self):
        self.fill()
        for words in (("--since", "2026-04-01"), ("--kind", "receive", "--since", "2026-03-02")):
            self.assertEqual(self.run_stock("history", "AA", *words)[:2], (0, "AA: no movements\n"))
        for words in (("--since", "March"), ("--kind", "sell")):
            code, _, err = self.run_stock("history", "AA", *words)
            self.assertEqual(code, 1, words)
            self.assertTrue(err.startswith("stock: "), err)
