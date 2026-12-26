"""design §4.5 screen 16 *Find a setting*, §4.5a *Settings area: find* (TD-4127): one find box on the six pages behind
the gear, over one catalogue of their settings (`ui/find.py`). Held here: **a setting on any of the pages that is
missing from the search fails** (every field and button their templates and `flows.js` write, in every state, is stood
for by an entry) and everyday words find the entry."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from shiftlead.ui import find
from shiftlead.ui import help as helpmod

pytestmark = pytest.mark.unit

UI = pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "ui"
ROOTS = {
    "/settings": "settings.html",
    "/tools": "tools.html",
    "/flows": "flows.html",
    "/briefs": "briefs.html",
    "/teams": "team.html",
    "/builtins": "builtins.html",
}
CONTROLS = ("input", "select", "textarea", "button")
# what writes no setting of its own: a card's Save and Cancel, an *i* mark, a panel's Cancel
EXEMPT = (".setsave", ".setcancel", ".imark", "[data-cancel]")


def _source(name: str, seen: set[str]) -> str:
    """A template with what it includes or imports standing where it says so, its Jinja read away: every branch's
    markup at once."""
    if name in seen:
        return ""
    seen.add(name)
    text = re.sub(r"{#.*?#}", " ", (UI / "templates" / name).read_text(encoding="utf-8"), flags=re.S)
    text = re.sub(r'{%-?\s*(?:include|from)\s+"([^"]+)".*?%}', lambda m: _source(m[1], seen), text, flags=re.S)
    text = re.sub(r"{%.*?%}|{{\s*help_attr\(.*?}}", " ", text, flags=re.S)
    return re.sub(r"{{.*?}}", "X", text, flags=re.S)


VOID = ("br", "hr", "img", "input", "link", "meta", "source", "wbr")
Element = tuple[str, dict[str, str]]
Node = tuple[str, dict[str, str], tuple[Element, ...]]  # a tag, its attributes, the elements it is inside


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[Node] = []
        self.open: list[Element] = []

    def handle_starttag(self, tag, attrs):
        got = {k: v or "" for k, v in attrs}
        self.tags.append((tag, got, tuple(self.open)))
        if tag not in VOID:
            self.open.append((tag, got))

    def handle_endtag(self, tag):
        for i in range(len(self.open) - 1, -1, -1):
            if self.open[i][0] == tag:
                del self.open[i:]
                return


def _tags(page: str) -> list[Node]:
    p = _Tags()
    p.feed(_source(ROOTS[page], set()))
    tags = p.tags
    if page == "/flows":  # drawn in the browser: each control it writes carries `data-fl`
        js = (UI / "static" / "flows.js").read_text(encoding="utf-8")
        names = set(re.findall(r'data-fl="([a-z0-9]+)"', js)) | {"del", "del2"}
        tags += [("button", {"data-fl": n}, ()) for n in sorted(names)]
        tags += [("button", {"data-fl": "tab", "data-k": "walk"}, ())]
    return tags


def _compound(part: str, tag: str, attrs: dict[str, str]) -> bool:
    """One compound of a selector against one element: `tag#id.class[attr="v"]`."""
    if (m := re.match(r"[a-z]+", part)) and m[0] != tag:
        return False
    classes = attrs.get("class", "").split()
    for kind, name in re.findall(r"([#.])([\w-]+)", re.sub(r"\[[^\]]*\]", "", part)):
        if (kind == "#" and attrs.get("id") != name) or (kind == "." and name not in classes):
            return False
    for name, value in re.findall(r"\[([\w-]+)(?:=[\"']?([^\"'\]]*))?", part):
        if name not in attrs or (value and attrs[name] != value):
            return False
    return True


def _matches(sel: str, node: Node) -> bool:
    """A selector of compounds and descendant spaces, the only forms the catalogue writes, against one element."""
    parts = [p.replace("\0", " ") for p in re.sub(r"\[[^\]]*\]", lambda m: m[0].replace(" ", "\0"), sel).split()]
    tag, attrs, above = node
    if not _compound(parts.pop(), tag, attrs):
        return False
    for t, a in reversed(above):
        if parts and _compound(parts[-1], t, a):
            parts.pop()
    return not parts


def _stands_for(page: str, node: Node) -> bool:
    covers = [c for s in find.CATALOGUE if s.page == page for c in s.covers]
    return any(_matches(c, node) for c in (*covers, *EXEMPT))


@pytest.mark.parametrize("page", ROOTS)
def test_no_setting_on_a_page_is_missing_from_the_search(page):
    missing = [
        (tag, attrs)
        for tag, attrs, above in _tags(page)
        if (tag in CONTROLS or (tag == "button" and "data-fl" in attrs))
        and attrs.get("type") != "hidden"
        and "findin" not in attrs.get("class", "")
        and not _stands_for(page, (tag, attrs, above))
    ]
    assert not missing, f"{page}: add each to `ui/find.py`'s CATALOGUE"


@pytest.mark.parametrize("page", ROOTS)
def test_a_control_added_anywhere_on_a_page_and_not_to_the_catalogue_is_caught(page):
    """A new field or button, styled as its neighbours are, inside every element the page writes: an entry's
    `covers` name the controls it is for, never whatever stands in a form or wears a class."""
    holders = [(*above, (tag, attrs)) for tag, attrs, above in _tags(page) if tag not in VOID]
    places = list({repr(p): p for p in [(), *holders]}.values())
    added = [
        ("input", {"class": "input setin mono", "name": "brand_new"}),
        ("select", {"class": "input setin", "name": "brand_new"}),
        ("textarea", {"class": "mono", "name": "brand_new"}),
        ("button", {"class": "btn sm ghost", "type": "button", "id": "brand_new_press"}),
        ("button", {"class": "btn sm", "type": "submit", "id": "brand_new_send"}),
    ]
    passed = [
        (tag, attrs["name" if "name" in attrs else "id"], [a.get("id") or a.get("class") or t for t, a in place])
        for place in places
        for tag, attrs in added
        # a form's own submit press is its one Save: `form [type="submit"]` stands for it
        if not (attrs.get("type") == "submit" and any(t == "form" for t, _ in place))
        and _stands_for(page, (tag, attrs, place))
    ]
    assert not passed, f"{page}: an entry's `covers` is too wide"


def test_every_entry_lands_on_something_its_page_writes():
    assert len({s.key for s in find.CATALOGUE}) == len(find.CATALOGUE)
    for s in find.CATALOGUE:
        assert s.page in find.PAGES and s.label and s.keywords, s.key
        tags = _tags(s.page)
        for sel in (*s.covers, *s.fallback):
            # an id or class built by the template (`sec-{{ id }}`) cannot be read from the source: none is
            assert any(_matches(sel, n) for n in tags), f"{s.key}: nothing on {s.page} is {sel}"


def test_an_entry_that_can_land_beside_its_setting_says_what_draws_it():
    assert [s.key for s in find.CATALOGUE if s.fallback and not s.when] == []


def test_every_section_and_every_help_text_on_the_pages_is_searched():
    settings = _source("settings.html", set())
    sections = set(re.findall(r'id="sec-([a-z]+)"', settings))
    assert len(sections) == 11  # both states' sections
    held = {s.section for s in find.CATALOGUE if s.page == "/settings"}
    names = {"settingsfile": "Settings file"}
    assert {names.get(x, x.capitalize()) for x in sections} <= held
    used = set()
    for name in (p.name for p in (UI / "templates").glob("*.html")):
        text = (UI / "templates" / name).read_text(encoding="utf-8")
        if any(name in _seen(r) for r in ROOTS.values()):
            used |= set(re.findall(r"help_attr\('([a-z-]+)'", text))
    used |= set(re.findall(r'AO\.help\("([a-z-]+)"\)', (UI / "static" / "flows.js").read_text(encoding="utf-8")))
    searched = {h for s in find.CATALOGUE for h in s.helps}
    assert used - searched - {"start", "wind-down"} == set()  # the two an unswitched team's press shares
    assert searched <= set(helpmod.BY_KEY)


def _seen(root: str) -> set[str]:
    seen: set[str] = set()
    _source(root, seen)
    return seen


def test_the_six_pages_carry_the_box_and_the_whole_catalogue(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "nohome"))
    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        for page in ROOTS:
            got = c.get(page).text
            assert 'id="findin"' in got and f'<script src="{find.script_url()}"></script>' in got, page
        served = c.get(find.script_url())
    assert served.status_code == 200 and served.headers["content-type"].startswith("text/javascript")
    assert json.loads(served.text.removeprefix("window.AO_FIND = ").removesuffix(";\n")) == find.entries()


def search(*queries: str) -> list[list[str]]:
    """`AO.findSettings` itself, run in node over the catalogue a page carries."""
    js = (UI / "static" / "app.js").read_text(encoding="utf-8")
    start = js.index("  AO.findSettings = function")
    fn = js[start : js.index("\n  };\n", start) + 5]
    probe = (
        "const AO = {};\n" + fn + f"const entries = {json.dumps(find.entries())};\n"
        f"console.log(JSON.stringify({json.dumps(queries)}.map((q) => AO.findSettings(entries, q).map((e) => e.k))));"
    )
    out = subprocess.run(["node", "-e", probe], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's search")
def test_everyday_words_part_of_a_label_and_a_word_of_the_help_find_the_setting():
    signin, alerts, part, helped, both, none, empty = search(
        "sign in", "alerts", "keep ended", "forgotten", "ATTACH bound", "zebra", "  "
    )
    model, past_due, week, phone = search("+ model", "only what is past due", "due this week", "how your phone reaches")
    assert model[0] == "weights" and past_due == week == ["board-shown"] and "telegram" in phone
    assert signin[0] == "sign-in" and "add-login" in signin
    assert {"push", "telegram"} <= set(alerts)
    assert part[0] == "keep-ended"  # part of its label
    assert "keep-ended" in helped  # a word of its help alone
    assert both == ["attach"]  # every word, in any case
    assert none == [] and empty == []


@pytest.mark.parametrize("entry", [e for e in find.entries()], ids=lambda e: e["k"])
def test_each_entry_names_its_page_and_section(entry):
    assert entry["page"] == find.PAGES[entry["url"]] and entry["section"] and 0 < entry["own"] <= len(entry["sel"])
