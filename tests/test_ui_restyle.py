"""TD-4848, design §4.5 *Responsiveness* (*What a late groups message costs a page*, items 1 and 2): no rule of the
stylesheet has a neighbour, or a `:has()` holder, that can be any element, so an element that arrives restyles its own
place and not the page; and *read* and *oldest* on the Repo facet and the repo's line are clock words, so a minute
turning sends and draws nothing."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from conftest import scratch_dir
from test_ui_keys import PROBE, UI

from shiftlead.ui.common import _age, part_etag

pytestmark = pytest.mark.unit

CSS = (UI / "static" / "app.css").read_text(encoding="utf-8")
TEMPLATES = pathlib.Path(UI) / "templates"


# ---- item 1: the stylesheet ----


def _split(text: str, seps: str) -> list[tuple[str, str]]:
    """`text` cut at any of `seps` outside brackets: each piece with the separator before it."""
    out, depth, start, before = [], 0, 0, ""
    for i, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif not depth and ch in seps:
            out.append((before, text[start:i]))
            before, start = ch, i + 1
    return [*out, (before, text[start:])]


def _functions(compound: str) -> list[tuple[str, str, int, int]]:
    """Each outermost `:name(…)` of a compound: its name, its argument, and where it starts and ends."""
    out, at = [], 0
    while m := re.compile(r":([a-z-]+)\(").search(compound, at):
        depth, i = 1, m.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(compound[i], 0)
            i += 1
        out.append((m[1], compound[m.end() : i - 1], m.start(), i))
        at = i
    return out


def _named(compound: str) -> bool:
    """Whether the compound names a class or an id outside any `:not()` or `:has()`, however deep."""
    while found := next((f for f in _functions(compound) if f[0] in ("not", "has")), None):
        compound = compound[: found[2]] + compound[found[3] :]
    for name, arg, start, end in reversed(_functions(compound)):
        # any of the alternatives may be the one that matches, so the list names one only where each does
        arg = ".named" if all(_named(inner) for _, inner in _split(arg, ",")) else ""
        compound = compound[:start] + arg + compound[end:]
    return re.search(r"[.#][A-Za-z_-]", re.sub(r"\[[^\]]*\]", "", compound)) is not None


def _faults(selector: str, anchor: str = "") -> list[str]:
    """What is wrong with one selector, `anchor` the compound a relative selector inside `:has()` hangs from."""
    parts: list[tuple[str, str]] = []  # each compound with the combinator before it
    comb = ""
    for sep, piece in _split(selector.strip(), " >+~"):
        comb = sep if sep.strip() or not comb.strip() else comb
        if piece:
            parts.append((comb if parts or anchor else comb.strip(), piece))
            comb = ""
    out = []
    for n, (comb, compound) in enumerate(parts):
        left = parts[n - 1][1] if n else anchor
        if comb in ("+", "~") and not (_named(left) and _named(compound)):
            out.append(f"a side of `{comb}` names no class or id: {selector}")
        holds = any(name == "has" or ":has(" in arg for name, arg, _, _ in _functions(compound))
        if not anchor and holds and not _named(compound) and not re.match(r"html(?![\w-])", compound):
            out.append(f"a part holding :has() names no class or id: {selector}")
        for arg in (a for name, a, _, _ in _functions(compound) if name in ("is", "where", "not", "has")):
            for _, inner in _split(arg, ","):
                out += _faults(inner, compound)
    return out


def _stylesheet_faults(css: str) -> list[str]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [
        fault
        for head in re.findall(r"([^{}]+)\{[^{}]*\}", css)
        for _, selector in _split(head.split(";")[-1], ",")
        if not selector.strip().startswith("@")
        for fault in _faults(selector)
    ]


def test_no_rule_has_a_neighbour_or_a_has_holder_that_can_be_any_element():
    assert _stylesheet_faults(CSS) == []


@pytest.mark.parametrize(
    "rule",
    [
        # the four that restyled the page
        ".readings > * + *",
        "#usagechip:not(:has([data-account])) + *, #usagechip:not(:has([data-account])) + .hidden + *",
        ".toolspage .tlwhere > div + div",
        "#queuelists.qdg > :not(.qmate):not(:has(.qmate))",
        # and the five others
        ".kv dd:has(> details.toldfold[open]) + dd.told",
        ".spendpage .sptable tr:not(:has(.spfig)) td:first-child",
        ".flfields label:has(> .fltouch)",
        'label:has(> input:is([type="checkbox"], [type="radio"])):where(:not(.setarea *, .radio))',
        "#queuelists.qdg :has(.qmate) > :not(.qmate):not(:has(.qmate))",
        # and shapes no rule has had
        ".a ~ p",
        ".b + :is(.a, input)",
        ".a:has(+ p)",
        "@media (x) { .b { c: d } div + .a",
    ],
)
def test_the_check_fails_on_each_rule_as_it_was(rule):
    assert _stylesheet_faults(f"{rule} {{ color: red; }}")


@pytest.mark.parametrize(
    "rule",
    [
        "html:has(body.popped)",
        ".a > .b + .c:not(:empty)",
        ":is(.mrow, .drow):has(a, button)",
        "#x:not(:has([data-account])) + .hidden + .reading",
        ".brepo:nth-child(-n+3)",
        '.a[data-x="1 + 2"] > p',
    ],
)
def test_the_check_passes_a_rule_that_names_its_sides(rule):
    assert _stylesheet_faults(f"{rule} {{ color: red; }}") == []


# ---- item 1: the classes the rules now name are on what they are for ----


def test_every_row_of_a_spend_table_carries_the_class_the_narrow_rule_names():
    for name in ("spend_part.html", "shape_part.html"):
        bodies = re.findall(r"<tbody>.*?</tbody>", (TEMPLATES / name).read_text(), flags=re.S)
        rows = [r for body in bodies for r in re.findall(r"<tr[^\n]{0,60}", body)]
        assert rows and all(r.startswith('<tr class="sprow') for r in rows), (name, rows)


def test_every_line_under_a_logins_folder_carries_the_class_that_spaces_them():
    tools = (TEMPLATES / "tools.html").read_text()
    start = tools.index('<div class="tlwhere"><div')
    block = tools[start + len('<div class="tlwhere">') : tools.index('<div class="tlstate">', start)]
    lines = re.findall(r"<div [^>]*>", block)
    assert len(lines) == 6 and all("tlline" in line for line in lines), lines


def test_every_child_of_the_bars_readings_carries_the_class_its_divider_names():
    base = (TEMPLATES / "base.html").read_text()
    for chip in ('id="usagechip"', 'id="buildchip"', 'id="hostchip"'):
        tags = [t for t in re.findall(r"<(?:a|span) [^\n]*", base) if chip in t]
        assert tags and all(re.search(r'class="[^"]*\breading\b', t) for t in tags), (chip, tags)
    # the script rewrites the build chip's classes, and keeps it
    assert "el.className = `mono reading ${" in (UI / "static" / "app.js").read_text()


def test_every_checkboxs_label_outside_settings_carries_the_class_its_press_height_names():
    found = []
    for path in TEMPLATES.glob("*.html"):
        if path.name in ("settings.html", "team.html"):  # under `.setarea`, which the rule leaves out
            continue
        for tag, inner in re.findall(r"<label([^>]*)>(.*?)</label>", path.read_text(), flags=re.S):
            if re.search(r'<input type="(checkbox|radio)"', inner):
                found.append(path.name)
                assert re.search(r'class="[^"]*\b(ticklabel|radio)\b', tag), (path.name, tag)
    assert {"base.html", "new.html", "focus.html"} <= set(found)


# ---- item 2: the two ages are clock words ----

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


def _reading(at: datetime = NOW - timedelta(seconds=20)) -> dict:
    return {
        "name": "main",
        "root": "/r/main",
        "ledger": {"entries": [], "by_priority": {"high": 1}, "by_kind": {"pickable": 1}},
        "prs": {"open": [{"number": 7, "checks": "green", "created": "2026-12-25T08:00:00Z"}]},
        "at": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _drawn(reading: dict, now: datetime) -> dict[str, str]:
    from shiftlead.ui.app import templates
    from shiftlead.ui.org import repo_facet

    facet = repo_facet(reading, now)
    line = {"key": "repo:main", "heading": False, "repo": "main", "project": "main", "url": "/repo/main"}
    return {
        "facet": templates.get_template("repo_facet.html").render(m={"repo": facet}),
        "line": templates.get_template("repo_line.html").render(g={**line, "facet": facet}),
    }


def test_a_facet_and_a_line_over_one_reading_hold_one_digest_as_the_minutes_turn(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    first = _drawn(_reading(), NOW)
    assert 'data-since="2026-12-25T08:00:00Z">7d</span>' in first["facet"]
    for part, html in first.items():
        assert f'data-since="{_reading()["at"]}">20s</span> ago' in html, part
        for ahead in (timedelta(minutes=1), timedelta(hours=1)):
            later = _drawn(_reading(), NOW + ahead)[part]
            assert later != html and part_etag(later.encode()) == part_etag(html.encode()), (part, ahead)
        newer = _drawn(_reading(NOW), NOW)[part]
        assert part_etag(newer.encode()) != part_etag(html.encode()), part


TICK = (
    PROBE[: PROBE.index("console.log(")].replace(
        "global.setInterval = noop;", "const ticks = []; global.setInterval = (f, ms) => ticks.push([ms, f]);"
    )
    + """
const [now, ats] = JSON.parse(process.argv[3]);
Date.now = () => now;
const written = [];
const ages = ats.map(([at, was], i) => {
  let words = was;
  return { dataset: { since: at }, get textContent() { return words; },
    set textContent(v) { words = v; written.push(i); } };
});
document.querySelectorAll = (s) => (s === ".age[data-since]" ? ages : []);
ticks.filter(([ms]) => ms === 1000).forEach(([, f]) => f());
console.log(JSON.stringify([ages.map((a) => a.textContent), written]));
"""
)


def test_the_tick_moves_both_ages_in_the_servers_words_and_writes_none_that_are_the_same():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the tick is JavaScript, and nothing else runs it")
    probe = scratch_dir() / "age_tick_probe.js"
    probe.write_text(TICK)
    read, oldest = "2027-01-01T11:59:40Z", "2026-12-25T08:00:00Z"
    later = NOW + timedelta(minutes=2)
    want = [_age(read, later), _age(oldest, later)]
    assert want == ["2m", "7d"]
    arg = json.dumps([later.timestamp() * 1000, [[read, _age(read, NOW)], [oldest, _age(oldest, NOW)]]])
    out = subprocess.run(
        [node, str(probe), str(UI / "static" / "app.js"), arg], capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [want, [0]]  # *7d* was drawn already, so it is left alone
