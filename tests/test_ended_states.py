"""TD-3425: whether a session has ended is written once in Python (`sessionorc.models.DEAD`, read by `is_ended` and
`is_live`) and once in `app.js` (`AO.DEAD`, read by `AO.ended`). A new end state is then one line in each, and these
tests hold the two equal and refuse a copy anywhere else in `src` or `scripts`. A wider set (`scheduled` beside the
two, `idle` beside them) asks something else and is nobody's copy."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import get_args

import pytest

from sessionorc.models import DEAD, Session, State, is_ended, is_live

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src" / "shiftlead" / "ui"
APP = UI / "static" / "app.js"
HOME = "src/sessionorc/models.py"  # the one Python module that writes the pair
Q = r"""["']"""
# the pair as a list or a tuple of its own, in either order; and as two comparisons joined by `or` / `||`, `and` / `&&`
LISTED = re.compile(rf"[\[(]\s*{Q}(?:exited{Q}\s*,\s*{Q}closed|closed{Q}\s*,\s*{Q}exited){Q}\s*,?\s*[\])]")
COMPARED = re.compile(
    rf"[!=]=+\s*{Q}(exited|closed){Q}\s*(?:\|\||&&|or|and)\s*[\w.]+\s*[!=]=+\s*{Q}(?!\1)(?:exited|closed){Q}"
)


def _python_pairs(source: str) -> list[int]:
    """The lines of `source` that write the pair: a sequence or set of the two, or one name compared with each."""
    out = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, (ast.Tuple, ast.Set, ast.List)):
            said = [e.value if isinstance(e, ast.Constant) else None for e in n.elts]
        elif isinstance(n, ast.BoolOp):
            by_name: dict[str, list] = {}
            for c in n.values:
                if (
                    isinstance(c, ast.Compare)
                    and len(c.ops) == 1
                    and isinstance(c.ops[0], (ast.Eq, ast.NotEq))
                    and isinstance(c.comparators[0], ast.Constant)
                ):
                    by_name.setdefault(ast.dump(c.left), []).append(c.comparators[0].value)
            said = next((v for v in by_name.values() if set(v) == set(DEAD)), [])
        else:
            continue
        if len(said) == 2 and set(said) == set(DEAD):
            out.append(n.lineno)
    return sorted(out)


def _page_pairs(source: str) -> list[int]:
    """The same in a template or a script."""
    return sorted(source.count("\n", 0, m.start()) + 1 for rx in (LISTED, COMPARED) for m in rx.finditer(source))


def test_the_pair_is_written_once_in_python():
    found = {
        str(p.relative_to(ROOT)): lines
        for top in ("src", "scripts")
        for p in sorted((ROOT / top).rglob("*.py"))
        if (lines := _python_pairs(p.read_text()))
    }
    assert len(found.pop(HOME, [])) == 1, f"{HOME} writes it, once"
    assert not found, f"ask sessionorc.models.is_ended or is_live, or read its DEAD, instead of the pair at {found}"


def test_the_pair_is_written_once_in_the_pages():
    pages = [*sorted((UI / "static").glob("*.js")), *sorted((UI / "templates").rglob("*.html"))]
    found = {str(p.relative_to(UI)): lines for p in pages if (lines := _page_pairs(p.read_text()))}
    assert len(found.pop("static/app.js", [])) == 1, "app.js writes it, once, as AO.DEAD"
    assert not found, f"a script asks AO.ended(v), a template `is ended`, instead of the pair at {found}"


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        ('x = s.state in ("exited", "closed")', True),
        ('x = s.state not in {"closed", "exited"}', True),
        ('x = s.state == "exited" or s.state == "closed"', True),
        ('x = s.state != "exited" and s.state != "closed"', True),
        ('x = s.state in ("exited", "closed", "scheduled")', False),
        ('x = s.state in ("idle", "exited", "closed")', False),
        ('x = s.state == "exited" or t.state == "closed"', False),
        ('x = s.state == "closed"', False),
    ],
)
def test_the_python_guard_reads_each_form(text, hit):
    assert bool(_python_pairs(text)) is hit


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        ('["exited", "closed"].includes(v.state)', True),
        ("{% if s.state not in ('closed', 'exited') %}", True),
        ('v.state === "exited" || v.state === "closed"', True),
        ('v.state !== "closed" && v.state !== "exited"', True),
        ("{% if s.state == 'exited' or s.state == 'closed' %}", True),
        ('["exited", "closed", "scheduled"].includes(v.state)', False),
        ('["exited", ["exited"]], ["closed", ["closed"]]', False),
        ('v.state === "closed"', False),
    ],
)
def test_the_page_guard_reads_each_form(text, hit):
    assert bool(_page_pairs(text)) is hit


@pytest.mark.parametrize("state", get_args(State))
def test_a_record_and_its_view_answer_alike(state):
    record = Session(id="ao-x", name="x", kind="interactive", adapter="claude-code", dir="/x", state=state)
    view = {"state": state}
    assert is_ended(record) is is_ended(view) is (state in ("exited", "closed"))
    assert is_live(record) is is_live(view) is (state not in ("exited", "closed"))
    record.superseded_by = view["superseded_by"] = "ao-x-2"
    assert is_ended(record) is is_ended(view) is (state in ("exited", "closed")), "ended reads the state alone"
    assert is_live(record) is is_live(view) is False, "a superseded record is never live"


def test_nothing_read_has_not_ended():
    assert not is_ended({}) and not is_ended(None)


PROBE = """
const noop = () => {};
const el = () => ({ dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [], contains: () => false });
global.window = {};
global.document = { documentElement: el(), body: el(), activeElement: null,
  querySelector: () => null, querySelectorAll: () => [], addEventListener: noop, createElement: el };
global.localStorage = { getItem: () => null, setItem: noop };
global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.setTimeout = noop; global.clearTimeout = noop;
global.location = { pathname: "/", protocol: "http:", host: "x" };
global.fetch = () => Promise.reject(new Error("the probe makes no calls"));
eval(require("fs").readFileSync(process.argv[2], "utf8"));
const AO = window.AO, ended = {};
for (const s of JSON.parse(process.argv[3])) ended[s] = AO.ended({ state: s });
console.log(JSON.stringify({ dead: AO.DEAD, ended, none: [AO.ended(null), AO.ended({})] }));
"""


def test_app_js_holds_the_same_states_as_python(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript too, and nothing else runs it")
    probe = tmp_path / "probe.js"
    probe.write_text(PROBE)
    states = list(get_args(State))
    out = subprocess.run([node, str(probe), str(APP), json.dumps(states)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["dead"] == list(DEAD)
    assert got["ended"] == {s: is_ended({"state": s}) for s in states}
    assert got["none"] == [False, False]
