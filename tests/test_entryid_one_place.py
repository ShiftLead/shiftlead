"""No place in `src/` but `sessionorc.entryid`, the page's one reader and the vendored ledgerboard knows the form of
an entry's id (design §4.4 *An entry's id carries its repo's short name*, *One place knows the form*; TD-3603)."""

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
MODULE = SRC / "sessionorc" / "entryid.py"
VENDORED = SRC / "sessionorc" / "ledgerboard"
JS_READER = "AO.entryIds = "  # the one function, its closing line `  };`

# The prefix where a pattern or a half-built id has it: `TD-` followed by what a regex, a format or nothing at all
# would put there; the same for the name forms without a hyphen; a shape for any prefix.
ID_PATTERN = re.compile(
    r"(?:(?<![A-Za-z<])|(?<=\\b))[Tt][Dd](?:\\?-\??(?=\\[dw]|\(|\[|\{|%|\|)|-(?=$|['\"])|(?=\\d))"
    r"|\[[Tt]{2}\]\[[Dd]{2}\]"
    r"|\[(?:A-Z|a-z|A-Za-z)\](?:\{2,6\}|\+)-"
)
ENDS_IN_A_PREFIX = re.compile(r"-[Tt][Dd]$")  # `live-td{n}`: a format's constant part
BARE_PREFIX = ("TD",)  # `"td"` alone is a flow's name


def _docstrings(tree: ast.AST) -> set[int]:
    out = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        holds = isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        if holds and body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            out.add(id(body[0].value))
    return out


def _slices_from_3(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Subscript)
        and isinstance(node.slice, ast.Slice)
        and isinstance(node.slice.lower, ast.Constant)
        and node.slice.lower.value == 3
        and node.slice.upper is None
    )


def knows(value: str) -> bool:
    return bool(ID_PATTERN.search(value) or value in BARE_PREFIX or ENDS_IN_A_PREFIX.search(value))


def python_faults(text: str) -> list[tuple[int, str]]:
    tree = ast.parse(text)
    prose = _docstrings(tree)
    out = []
    for node in ast.walk(tree):
        literal = isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in prose
        if literal and knows(node.value):
            out.append((node.lineno, node.value))
        # an id's number cut out of it: `int(x[3:])`, or the slice written into a name
        inside = []
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "int":
            inside = node.args[:1]
        elif isinstance(node, ast.FormattedValue):
            inside = [node.value]
        out += [(node.lineno, "[3:]") for n in inside if _slices_from_3(n)]
    return sorted(set(out))


def script_faults(text: str) -> list[tuple[int, str]]:
    lines = text.splitlines()
    out, reading = [], False
    for n, line in enumerate(lines, 1):
        if line.strip().startswith(JS_READER):
            reading = True
        if reading:
            reading = line != "  };"
            continue
        code = re.sub(r"(?:^|(?<=\s))//.*$", "", line)
        if not code.lstrip().startswith(("*", "/*")) and ID_PATTERN.search(code):
            out.append((n, line.strip()))
    return out


def _sources(suffixes: tuple[str, ...]):
    for path in sorted(SRC.rglob("*")):
        if path.suffix not in suffixes or path == MODULE or VENDORED in path.parents or "vendor" in path.parts:
            continue
        yield path


def test_no_python_outside_the_module_knows_the_form():
    found = [
        f"{p.relative_to(SRC)}:{n}: {what!r}" for p in _sources((".py",)) for n, what in python_faults(p.read_text())
    ]
    assert not found, "an entry id's form belongs in sessionorc/entryid.py:\n" + "\n".join(found)


def test_no_script_or_page_outside_the_one_reader_knows_the_form():
    found = [
        f"{p.relative_to(SRC)}:{n}: {what}"
        for p in _sources((".js", ".html", ".sh"))
        for n, what in script_faults(p.read_text())
    ]
    assert not found, "an entry id's form belongs in app.js's AO.entryIds:\n" + "\n".join(found)


def test_the_test_sees_each_kind_of_fault():
    faults = [
        r're.compile(r"TD-\d+")',
        r're.fullmatch(r"(?i)TD-(\d+)", t)',
        r're.compile(r"^td-?(\d{1,4})")',
        r're.compile(r"(?i)[a-z]{2,6}-\d{1,4}")',
        'ref.startswith("TD-")',
        'f"TD-{n:03d}"',
        'f"{where}/TD-{n}.md"',
        'f"live-td{n}"',
        "int(tid[3:])",
        'f"live-{tid[3:]}"',
    ]
    assert [f for f in faults if not python_faults(f)] == []
    fine = ['"""`TD-\\\\d+` in a docstring."""', '"file it as TD-n"', '"TD-3606"', "entry[3:]", '"<td>"', 'f"<td{a}>"']
    assert [f for f in fine if python_faults(f)] == []
    script = ["  if (/TD-\\d+$/.test(q)) return;", '  const r = "TD-" + n;', "  w = /^[A-Za-z]+-\\d+$/;"]
    assert [s for s in script if not script_faults(s)] == []
    assert script_faults('  // matches /TD-\\d+/\n  const a = "<td>";') == []
