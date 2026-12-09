"""design §4.5 screen 16 *The settings area's look*, *The parts every page draws* (TD-2894, built by TD-2899): the six
pages behind the gear draw one rail, one page head, one tab strip and one delete row, and the five defects the review
of 2026-12-01 found are gone — the sans face bundled, every control inheriting it, the rail held under the top bar, the
team and set wrappers keeping the page's gap, and the gauge's words under it."""

from __future__ import annotations

import pathlib
import re

import pytest
from fastapi.testclient import TestClient

STATIC = pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "ui" / "static"
TEMPLATES = STATIC.parent / "templates"
CSS = (STATIC / "app.css").read_text(encoding="utf-8")

HEADS = {
    "/settings": ("Settings", "What you set for this install, and what it reads from files."),
    "/tools": (
        "Tools",
        "The coding tools found on this host: each account, how much of it is used, and the logins sessions"
        " start from.",
    ),
    "/flows": ("Flows", "The paths an entry takes from filed to merged, stage by stage."),
    "/briefs": ("Briefs", "What a stage&#39;s session is told, by kind."),
    "/teams": ("Teams", "Each team: the flow it runs, its logins in the order they are tried, and when it runs."),
    "/builtins": ("Built-in seats", "The seats outside every flow, and the logins they start on."),
}


def _rule(sel: str) -> str:
    m = re.search(r"(?m)^" + re.escape(sel) + r" \{([^}]*)\}", CSS)
    assert m, f"no rule {sel}"
    return m.group(1)


@pytest.fixture
def pages(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "nohome"))
    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        yield {path: c.get(path).text for path in HEADS}


def test_every_settings_page_draws_the_rail_and_its_page_head(pages):
    for path, (name, sentence) in HEADS.items():
        page = pages[path]
        rail = page.split('<nav class="setrail"')[1].split("</nav>")[0]
        assert rail.count('class="raillabel"') == 2 and "This install" in rail and "How work runs" in rail, path
        assert rail.index(">Tools<") < rail.index("How work runs") < rail.index(">Flows<"), path
        assert rail.count('aria-current="page"') == 1 and f'class="on" aria-current="page">{name}<' in rail, path
        head = page.split('<header class="sethead">')[1].split("</header>")[0]
        assert f'<h1 class="setname">{name}' in head and f'<p class="setsentence">{sentence}</p>' in head, path
        # the readings and buttons at the head's right are Tools' alone
        assert ('class="setheadright"' in head) == (path == "/tools"), path


def test_the_five_defects_are_gone():
    # (1) IBM Plex Sans is bundled: a face for every weight the CSS sets, each file shipped
    faces = re.findall(
        r'@font-face \{ font-family: "IBM Plex Sans"; font-style: (\w+); font-weight: (\d+);'
        r'[^}]*url\("/static/vendor/(fonts/[^"]+)"\)',
        CSS,
    )
    assert {w for style, w, _ in faces if style == "normal"} >= {"400", "500", "600", "700"}
    assert all((STATIC / "vendor" / f).is_file() for _, _, f in faces)
    assert (STATIC / "vendor" / "fonts" / "OFL-ibm-plex-sans.txt").is_file()
    # (2) the rail sticks under the held top bar, not at 0
    assert "top: calc(var(--barh) + 12px)" in _rule(".setrail") and "top: 0" not in _rule(".setrail")
    # (3) the team's and the set's wrappers keep the page's gap
    assert "display: contents" in _rule("#teamset, #bset")
    # (4) the gauge's label is under the bar, never inside it
    assert "height: 10px" in _rule(".toolspage .gauge") and "height: 10px" in _rule(".teampage .gauge")
    assert ".gauge .room" not in CSS
    tools = (TEMPLATES / "tools.html").read_text(encoding="utf-8")
    gauge = tools.split('<div class="gauge')[1].split("</div>\n")[0]
    assert "room for unattended work" not in gauge
    # (5) buttons, picks and text boxes take the page's face
    assert "font-family: inherit" in _rule("button, select, textarea, input")


def test_a_kind_has_one_hue_and_never_amber():
    for kind, hue in (("design", "indigo"), ("build", "blue"), ("review", "teal"), ("audit", "pink")):
        assert re.search(rf"\.k-{kind}, \.kind-{kind} \{{ --k: var\(--hue-{hue}\); \}}", CSS), kind
    shapes = (TEMPLATES / "kind_shape.html").read_text(encoding="utf-8")
    assert '{"design": "◆", "build": "■", "review": "◎", "audit": "◔"}' in shapes
    assert 'const SHAPE = { design: "◆", build: "■", review: "◎", audit: "◔" };' in (STATIC / "flows.js").read_text()
    assert "--needs" not in CSS.split(".flowspage .toolshead")[1].split("/* a switched team's page")[0]


def test_the_audit_shape_is_drawn_not_set():
    """TD-3063: the bundled face has no ◔, so a fallback drew a faint tick; .ks-audit draws a ring, a quarter filled."""
    assert 'class="kshape ks-{{ kind }}"' in (TEMPLATES / "kind_shape.html").read_text(encoding="utf-8")
    js = (STATIC / "flows.js").read_text()
    assert 'class="kshape ks-${k}"' in js and 'class="kshape ks-audit k-audit"' in js
    rule = _rule(".kshape.ks-audit")
    for part in ("border-radius: 50%", "conic-gradient(var(--k) 0 90deg, transparent 90deg)", "color: transparent"):
        assert part in rule, part
    assert "align-self: center" in _rule(".flstrip .ks-audit")


def test_small_print_holds_four_and_a_half_to_one():
    def lum(h: str) -> float:
        c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    def ratio(a: str, b: str) -> float:
        x, y = sorted((lum(a), lum(b)), reverse=True)
        return (x + 0.05) / (y + 0.05)

    for block in (CSS.split(":root {")[1].split("}")[0], CSS.split('html[data-theme="dark"] {')[1].split("}")[0]):
        tok = {
            k: v if len(v) == 7 else "#" + "".join(c * 2 for c in v[1:])
            for k, v in re.findall(r"(--[\w-]+): (#[0-9a-f]{6}|#[0-9a-f]{3})\b", block)
        }
        for ground in ("--bg", "--card", "--hover"):
            assert ratio(tok["--muted"], tok[ground]) >= 4.5, ground


def test_delete_is_the_last_row_disabled_with_its_reason_where_the_read_shows_a_refusal():
    team = (TEMPLATES / "team.html").read_text(encoding="utf-8")
    assert '"Refused while the team is started. Wind it down first." if sw.running' in team
    for f, btn in (("team.html", 'id="teamdelete"'), ("builtins.html", 'id="bdelete"')):
        t = (TEMPLATES / f).read_text(encoding="utf-8")
        row = t.split('<section class="isec setdelete">')[1].split("</section>")[0]
        assert btn in row and 'class="btn sm danger"' in row and '<span class="note">' in row, f
