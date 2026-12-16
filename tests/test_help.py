"""The help text (design §4.5a *The help text*, §4.5 screen 10 *Help*; TD-157, built by TD-167).

The design's list is the one place the text is written: `help.py` must equal it word for word and
key for key, every mark and every titled control of the set in the templates must name a key in
`help.py`, and the Help page must carry every paragraph once. This test is what makes that so."""

from __future__ import annotations

import pathlib
import re

import pytest
from design_doc import section
from markupsafe import escape

ROOT = pathlib.Path(__file__).parents[1]
UI = ROOT / "src" / "shiftlead" / "ui"

pytestmark = pytest.mark.unit


def design_help() -> list[tuple[str, str, str]]:
    """`(name, where, paragraph)` for each bullet under *The help text* in design §4.5a."""
    s = section("4.5a")
    block = s[s.index("**The help text (TD-157).**") :]
    block = block[: block.index("\n\n", block.index("\n- **"))]  # the list ends at its blank line
    items = re.findall(r"^- \*\*(.+?)\*\* \((.+?)\) — (.*?)(?=^- \*\*|\Z)", block, re.S | re.M)
    return [(n, w, " ".join(p.split())) for n, w, p in items]


def test_help_py_is_the_designs_list_word_for_word():
    from shiftlead.ui.help import HELP

    assert [(h.name, h.where, h.text) for h in HELP] == design_help()
    assert len({h.key for h in HELP}) == len(HELP)


def test_every_mark_and_titled_control_names_a_key():
    from shiftlead.ui.help import BY_KEY, GROUPS, SCREENS

    text = "".join(p.read_text(encoding="utf-8") for p in (UI / "templates").glob("*.html"))
    titled = set(re.findall(r"help_(?:attr|whole)\('([\w-]+)'", text)) | set(re.findall(r'data-tip="([\w-]+)"', text))
    marks = set(re.findall(r"\bhm2?\.(?:mark|panel)\('([\w-]+)'", text))
    assert titled and titled <= set(BY_KEY), titled - set(BY_KEY)
    assert marks == set(GROUPS), marks
    for keys in GROUPS.values():
        assert set(keys) <= set(BY_KEY)
    assert sorted(k for _, _, ks in SCREENS for k in ks) == sorted(BY_KEY)  # each paragraph on the page once
    # the set whose titles §4.5a names: the team card's controls, the card's foot, the Focus header
    for key in (
        "start",
        "wind-down",
        "stop-now",
        "forget-all",
        "fold",
        "forget",
        "close",
        "kill",
        "wrap-up",
        "message",
    ):
        assert key in titled, key


def test_a_title_is_its_paragraphs_first_sentence():
    from shiftlead.ui.help import BY_KEY, first_sentence

    assert first_sentence("forget") == "Drops this session's record: the card, its report line and its mail."
    for h in BY_KEY.values():
        assert h.text.startswith(first_sentence(h.key)) and first_sentence(h.key).endswith((".", "!", "?"))


def test_the_marks_draw_the_inbox_shape_and_the_panel_ends_in_help(monkeypatch, tmp_path):
    """§4.5a the ***i*** mark: a `<button>` labelled *About these controls* with `aria-expanded`,
    `aria-controls` and `aria-describedby` on a panel always in the page and `hidden`, one paragraph
    per control of the group, then *every control → Help* to the group's screen."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead.ui.app import templates

    mod = templates.get_template("help_mark.html").module
    mark, panel = str(mod.mark("focus", "focus")), str(mod.panel("focus", "focus"))
    assert 'aria-label="About these controls"' in mark and 'aria-controls="help-focus"' in mark
    assert 'aria-expanded="false"' in mark and 'aria-describedby="help-focus"' in mark
    assert 'id="help-focus"' in panel and " hidden>" in panel and panel.count("<p><b>") == 4
    assert '<a href="/help#focus">every control → Help</a>' in panel


def test_the_help_page_carries_every_paragraph_once(subprocess_agent):
    from fastapi.testclient import TestClient

    from shiftlead.ui.app import create_app
    from shiftlead.ui.help import HELP

    with TestClient(create_app()) as c:
        page = c.get("/help")
    assert page.status_code == 200
    for h in HELP:
        assert page.text.count(str(escape(h.text))) == 1, h.key  # escaped as all help text is: `<placeholder>`
        assert f'id="{h.key}"' in page.text
    assert 'id="org"' in page.text and 'id="focus"' in page.text
    body = page.text.split('class="page helppage"')[1]
    assert "<button" not in body and "data-act" not in body  # nothing on it is a control
    team = body.split('id="team-page"')[1]
    settings = body.split('id="settings"')[1].split("</section>")[0]
    for key in ("schedule", "balance", "on-work"):  # TD-2759: drawn on the team page since TD-2059
        assert f'id="{key}"' in team.split("</section>")[0] and f'id="{key}"' not in settings, key


def test_the_team_pages_when_it_runs_controls_are_placed_there():
    """TD-2759: *when work appears*, *balance* and *schedule* are drawn on the team page's *When it runs*
    (row *Team page: When it runs*), so the help list and `help.py` place them there, not on Settings."""
    from shiftlead.ui.help import BY_KEY, SCREENS

    screens = {sid: keys for sid, _, keys in SCREENS}
    for key in ("schedule", "balance", "on-work"):
        assert BY_KEY[key].where.startswith("Team page: When it runs"), key
        assert key in screens["team-page"] and key not in screens["settings"], key
    assert "a team not switched" in BY_KEY["on-work"].where


def test_no_paragraph_tells_the_person_to_press_an_unbuilt_control():
    """TD-2542: a control §4.5a's table marks *designed, not built* in its own row has no help paragraph, so
    neither the Help page nor a mark's panel tells the person to press a button no page draws. Its build
    adds the row's paragraph to the list and `help.py` together (§4.5a *The help text*)."""
    from shiftlead.ui.help import HELP

    unbuilt = {
        name
        for name, rest in re.findall(r"^\| [^|]+ \| \*\*([^*|]+)\*\* \| (.*)$", section("4.5a"), re.M)
        if rest.startswith("(*designed, not built*")
    }
    assert not {"Switch profile…", "Wait"} & unbuilt, unbuilt  # built by TD-2841
    assert "Switch profile…" in {h.name for h in HELP}
    assert not unbuilt & {h.name for h in HELP}, unbuilt & {h.name for h in HELP}


def test_no_paragraph_sends_the_person_to_the_unbuilt_resumable_list():
    """TD-2543: the Resumable page is not built (§4.5 screen 4), so no help paragraph names it as a place a
    conversation is found or resumed from, and each of its §4.5a rows says it is not built."""
    from shiftlead.ui.help import HELP

    assert not [h.name for h in HELP if "Resumable" in h.where or "Resumable" in h.text]
    rows = re.findall(r"^\| Resumable \| (.*)$", section("4.5a"), re.M)
    assert len(rows) == 4, rows
    assert all("designed, not built*" in r for r in rows), rows
    assert "phases 1–3 ship the plain list" not in section("4.5a")


# §4.5 *Page loads*: *Each fixed text once a page* (TD-3294, built by TD-3298): a help sentence joined to live words
# is sent whole, and these are the only such titles — a new one fails here until it is named
WHOLE = {
    ("card.html", "message"): 2,
    ("focus.html", "message"): 1,
    ("group_head.html", "forget-all"): 1,
    ("tools.html", "tools-kept-clear"): 1,
    ("focus.html", "side-panel"): 1,
}


def test_no_template_calls_help_title_and_the_whole_titles_are_the_six():
    whole: dict[tuple[str, str], int] = {}
    for p in sorted((UI / "templates").glob("*.html")):
        text = p.read_text(encoding="utf-8")
        assert "help_title" not in text, p.name
        assert "data-title-" not in text and "data-help-new" not in text, p.name
        for key in re.findall(r"help_whole\('([\w-]+)'\)", text):
            whole[(p.name, key)] = whole.get((p.name, key), 0) + 1
        # a help mark keeps its group in `data-help` and never carries `data-tip`
        if p.name == "help_mark.html":
            assert "data-tip" not in text and "data-help=" in text
    assert whole == WHOLE


def test_help_attr_is_the_key_or_this_renders_words():
    from shiftlead.ui.common import help_attr

    assert help_attr("forget") == ' data-tip="forget"'
    assert help_attr("schedule", "") == ' data-tip="schedule"'
    assert help_attr("schedule", 'no <seat> "here"') == ' title="no &lt;seat&gt; &#34;here&#34;"'
    with pytest.raises(KeyError):
        help_attr("no-such-key")


def test_helps_js_carries_each_first_sentence_and_the_listener():
    import json

    from shiftlead.ui.help import BY_KEY, first_sentence, helps_js

    js = helps_js().decode()
    table = json.loads(js.split("const H = ", 1)[1].split(";\n", 1)[0])
    assert table == {k: first_sentence(k) for k in BY_KEY}
    # added to the `window.AO` that `app.js` made, never a new one; one listener for each road, where no title is
    assert "const AO = window.AO || (window.AO = {})" in js and "AO.help = " in js
    assert '"pointerover", tip' in js and '"focusin", tip' in js and '!el.hasAttribute("title")' in js
    # nothing in `app.js`'s own run calls it: `helps.js` loads after `app.js`, before the page's scripts
    base = (UI / "templates" / "base.html").read_text(encoding="utf-8")
    at = base.index("static_url('app.js')")
    assert at < base.index("static_url('helps.js')") < base.index("{% block scripts %}")


def test_helps_js_is_served_cached_immutable_and_gzipped(monkeypatch, tmp_path):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from fastapi.testclient import TestClient

    from shiftlead.ui.app import create_app, static_url
    from shiftlead.ui.help import helps_js

    url = static_url("helps.js")
    assert url.startswith("/static/helps.js?v=") and len(url.split("?v=")[1]) == 12
    with TestClient(create_app()) as c:
        r = c.get(url, headers={"Accept-Encoding": "gzip"})
        bare = c.get("/static/helps.js")
    assert r.status_code == 200 and r.content == helps_js()
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert r.headers["content-encoding"] == "gzip" and "javascript" in r.headers["content-type"]
    assert bare.headers["cache-control"] == "no-cache"
