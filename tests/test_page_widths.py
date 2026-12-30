"""`scripts/page_widths.py`, every page read at a phone's, a tablet's and a desk's width (design §4.5 *Widths*, *How it
is checked*; TD-3170): its reading functions on what a page measures, and the whole script in a real browser on pages
broken on purpose, where the smoke venv (`scripts/smoke.py --setup`) has one."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "page_widths.py"


def _load():
    spec = importlib.util.spec_from_file_location("page_widths", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    path = list(sys.path)
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path[:] = path
    return mod


pw = _load()


def _unit(tmp_path: Path, args: str) -> Path:
    unit = tmp_path / "shiftlead-ui.service"
    unit.write_text(f"[Service]\nExecStart=/x/shiftlead-ui {args}\n")
    return unit


@pytest.mark.unit
def test_the_windows_are_the_designs():
    """design §4.5 *Widths*: four windows in both themes, and the narrowest of each shape with touch."""
    assert pw.WINDOWS == ((390, 844, True), (844, 390, True), (820, 1180, True), (1440, 900, False))
    assert pw.NARROWEST == ((360, 800, True), (721, 800, True), (1101, 800, True))
    assert pw.THEMES == ("light", "dark")
    widths = sorted({w for w, *_ in pw.WINDOWS + pw.NARROWEST} - {844})  # a phone on its side is not the smoke's
    assert widths == sorted(pw.smoke.WIDTHS)


@pytest.mark.unit
def test_a_page_wider_than_its_window_is_found_with_by_how_much_and_what():
    assert pw.wide({"doc": 390, "what": None}, 390) == []
    (f,) = pw.wide({"doc": 775, "what": "div.grid"}, 721)
    assert (f["rule"], f["said"], f["key"]) == (pw.WIDER, "by 54 px", "div.grid")


@pytest.mark.unit
def test_a_squeezed_column_is_over_twelve_characters_under_three_wide():
    box = {"key": "td.path", "text": "/home/someone", "chars": 13, "room": 23.9, "ch": 8}
    assert [f["said"] for f in pw.squeezed([box])] == ["24 px wide"]
    assert pw.squeezed([box | {"chars": 12}]) == []  # a short word may stand in a narrow column
    assert pw.squeezed([box | {"room": 24}]) == []
    assert [f["said"] for f in pw.squeezed([box | {"room": -16}])] == ["0 px wide"]


@pytest.mark.unit
def test_a_small_field_is_by_its_type_and_by_its_height_where_it_holds_one_line():
    ok = {"key": "input.input", "text": "name", "type": 16, "height": 40, "several": False}
    got = pw.small_fields([ok, ok | {"type": 15}, ok | {"height": 26}, ok | {"height": 26, "several": True}])
    assert [f["said"] for f in got] == ["15 px type", "26 px high"]
    assert pw.small_fields([ok | {"type": 12, "several": True}])[0]["said"] == "12 px type"


def _press(key: str, box: list[float], height: int | None = 40, layer: int = 0, inside: int = -1) -> dict:
    return {"over": False} | {
        "key": key,
        "text": key,
        "height": height,
        "layer": layer,
        "inside": inside,
        "boxes": [box],
    }


@pytest.mark.unit
def test_a_small_button_is_a_press_area_under_forty_of_those_probed():
    all_of = [_press("a", [0, 0, 9, 9], 26), _press("b", [0, 0, 9, 9], 40), _press("c", [0, 0, 9, 9], None)]
    assert [(f["key"], f["said"]) for f in pw.small_presses(all_of)] == [("a", "26 px high")]


@pytest.mark.unit
def test_the_press_areas_passed_over_are_counted_by_class():
    seen, over = _press("a", [0, 0, 9, 9]), _press("a", [0, 0, 9, 9], None) | {"over": True}
    assert pw.unprobed([seen, _press("b", [0, 0, 9, 9], None)]) == []  # covered by something else, not passed over
    (f,) = pw.unprobed([seen, over, over])
    assert (f["rule"], f["key"], f["said"]) == (pw.UNPROBED, "a", "2 past the first 40")


@pytest.mark.unit
def test_a_request_loses_its_watching_and_nothing_else():
    """A count read that says the page is visible holds the person's notes back (§4.10 *Looking*)."""
    at = "http://127.0.0.1:1/api/person/inbox"
    assert pw.unwatched(f"{at}?counts=1&since=3&watching=1") == f"{at}?counts=1&since=3"
    assert pw.unwatched(f"{at}?watching=1") == at
    assert pw.unwatched(f"{at}?q=a%20b&watching=1&x=") == f"{at}?q=a%20b&x="
    assert pw.unwatched(f"{at}?at=watching") == f"{at}?at=watching"


@pytest.mark.unit
def test_two_press_areas_overlap_unless_one_holds_the_other_or_a_held_bar_lies_over_the_page():
    a, b = _press("a", [0, 0, 50, 40]), _press("b", [10, 30, 60, 70])
    (f,) = pw.overlapping([a, b])
    assert (f["key"], f["said"]) == ("a and b", "by 40 x 10 px")
    assert pw.overlapping([a, _press("c", [0, 40, 50, 80])]) == []  # they touch, no more
    assert pw.overlapping([a, b | {"layer": 1}]) == []
    # a button in a link in a row: each inside the next, however far out
    row, link, button = a, _press("l", [0, 0, 50, 40], inside=0), _press("x", [5, 5, 9, 9], inside=1)
    assert pw.overlapping([row, link, button]) == []


@pytest.mark.unit
def test_like_findings_are_one_line_with_each_windows_reading():
    f = {"rule": "small press area", "key": "button.btn", "text": "Save", "said": "26 px high"}
    wider = {"rule": pw.WIDER, "key": "div.grid", "said": "by 54 px"}
    found = [
        ("390x844 light", f),
        ("390x844 light", f),
        ("390x844 dark", f),
        ("820x1180 light", f | {"said": "30 px high"}),
    ]
    assert pw.lines_of([*found, ("721x800", wider), ("1101x800", wider | {"key": "nav", "said": "by 2 px"})]) == [
        "small press area button.btn “Save” (1 of 2): 26 px high at 390x844; 30 px high at 820x1180 light",
        "wider than its window: by 54 px (div.grid) at 721x800; by 2 px (nav) at 1101x800",
    ]


@pytest.mark.unit
def test_focus_is_read_on_a_scratch_homes_port_alone(tmp_path):
    """A Focus that is looked at marks its session seen (§4.2), so the live copy's address leaves it out."""
    unit = _unit(tmp_path, "--bind 127.0.0.1 --port 8771")
    assert pw.reads_focus("http://127.0.0.1:52000/", unit) and pw.reads_focus("http://localhost:52000", unit)
    for live in ("http://127.0.0.1:8771", "http://localhost:8771/", "http://127.0.0.1:8766", "http://127.0.0.1"):
        assert not pw.reads_focus(live, unit), live
    assert not pw.reads_focus("https://home.example.ts.net", unit)  # perhaps the live copy's, by its route
    assert not pw.reads_focus("http://127.0.0.1:8765", tmp_path / "absent")  # no unit: its default port


@pytest.mark.unit
def test_one_page_of_each_kind_is_found_from_the_links():
    links = [
        "/",
        "/teams",
        "/builtins",
        "/teams/-",
        "/repo/alpha#TD-1",
        "/repo/beta",
        "/inbox?row=m-1",
        "/card/a%23TD-1",
    ]
    got = pw.of_kinds(links)
    assert got == {
        "a repo's page": "/repo/alpha",
        "a team's page": "/teams",  # no team is linked by name: the rail's own link, which opens the first
        "a built-in set's page": "/builtins",
        "a card's page": "/card/a%23TD-1",
    }
    assert pw.of_kinds([*links, "/teams/core"])["a team's page"] == "/teams/core"


@pytest.mark.unit
def test_a_page_never_laid_out_whole_is_told_as_not_read(tmp_path):
    """TD-4495: the wait for the Queue's mark running out is no reading of the page."""
    closed = []

    class Page:
        def goto(self, *a, **kw):
            return None

        def wait_for_load_state(self, *a, **kw):
            pass

        def wait_for_function(self, *a, **kw):
            raise RuntimeError("Timeout 30000ms exceeded.")

        def close(self):
            closed.append(True)

    reader = pw.Reader(None, "http://x", tmp_path)
    reader.context = lambda window, theme: type("Ctx", (), {"new_page": lambda self: Page()})()
    with pytest.raises(OSError, match="not read whole"):
        reader.open("/queue", pw.WINDOWS[0], "light")
    assert closed == [True]


@pytest.mark.unit
def test_with_no_playwright_it_says_how_to_get_one_and_exits_2(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    assert pw.main(["http://127.0.0.1:1"]) == 2
    assert "scripts/smoke.py --setup" in capsys.readouterr().err


HEAD = "<!doctype html><html><head><style>body{margin:0}%s</style></head><body>"
BROKEN = {
    # wide from 721 to 774 px alone, and from 721 to 1139: each is under its window at 390 and at 1440
    "/to774": HEAD % "@media (min-width: 721px) { .grid { min-width: 775px; } }" + "<div class=grid>words</div>",
    "/to1139": HEAD % "@media (min-width: 721px) { .grid { min-width: 1140px; } }" + "<div class=grid>words</div>",
    "/faults": HEAD % (
        ".wide { width: 2000px; height: 9px; } .row { display: flex; } .path { width: 12px; overflow-wrap: anywhere; }"
        " .tiny { font-size: 12px; height: 24px; box-sizing: border-box; }"
        " .short { display: block; height: 24px; padding: 0; }"
        " .one, .two { display: block; height: 44px; width: 90px; } .two { margin-top: -14px; }"
    )
    + "<div class=wide></div><div class=row><div class=path>/home/someone/place</div><div>beside it</div></div>"
    "<input class=tiny placeholder=words><p></p><button class=short>Press</button><p></p>"
    "<button class=one>One</button><button class=two>Two</button>"
    # a link that stands by itself in a row that takes focus: the row's words elsewhere make no sentence of it
    "<div tabindex=0><div>words of the row</div><div><a href=/sound>Alone</a></div></div>",
    # nothing wrong: a link in a sentence, a button drawn small whose ::after takes the press, a field among a radio's
    # words, words for a screen reader alone; and a page whose scripts post, dial the event stream and say it is visible
    "/sound": HEAD % (
        ".s { position: relative; height: 24px; padding: 0; }"
        " .s::after { content: ''; position: absolute; inset: -11px 0; }"
        " input { font-size: 16px; height: 42px; } label { display: block; }"
        " .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }"
    )
    + "<p>Read it in <a href='/to774'>the words</a> of the page itself.</p><p><button class=s>Small</button></p>"
    "<label><input type=radio name=r> every <input size=3 value=3> days</label>"
    "<span class=sr>words that only a screen reader says</span>"
    # and a link in a sentence of a row that takes focus, as an Inbox row does (TD-4044)
    "<div tabindex=0 style='padding: 20px 0'><p>Sign in here, so <a href='/to774'>that one</a> can run.</p></div>"
    "<script>fetch('/api/x', { method: 'POST' }).catch(() => 0); new WebSocket(`ws://${location.host}/events?at=/`);"
    "if (document.visibilityState === 'visible') fetch('/api/person/inbox?counts=1&watching=1').catch(() => 0);"
    "</script>",
    # marked `data-soon` as the Queue is (TD-4495), and wide only once the mark is gone, well after the network is idle
    "/late": HEAD % ".wide { width: 2000px; height: 9px; }"
    + "<script>document.documentElement.dataset.soon = '1'; setTimeout(() => { delete document.documentElement.dataset.soon;"
    " document.body.insertAdjacentHTML('beforeend', '<div class=wide></div>'); }, 1500);</script>",
    # forty-two of a class: two are passed over, and that is no fault
    "/many": HEAD % ".b { display: block; height: 44px; }" + "<button class=b>One of many</button>" * 42,
}  # fmt: skip


@pytest.fixture
def broken():
    """A server of the `BROKEN` pages; yields its address and every request it was sent."""
    asked: list[str] = []

    class H(BaseHTTPRequestHandler):
        def answer(self):
            asked.append(f"{self.command} {self.path}")
            page = BROKEN.get(self.path, "").encode()
            self.send_response(200 if page else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        do_GET = do_POST = answer  # noqa: N815

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", asked
    srv.shutdown()
    srv.server_close()


@pytest.mark.integration
def test_a_page_is_read_once_its_mark_is_gone(broken, tmp_path, monkeypatch, browser_python):
    """TD-4495: the Queue at load has not laid out what is out of the window, so a reading then would pass."""
    url, _ = broken
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(tmp_path))
    p = subprocess.run(
        [browser_python, str(SCRIPT), url, "--page", "/late"], capture_output=True, text=True, timeout=110
    )
    assert p.returncode == 1, p.stdout + p.stderr
    assert "wider than its window: by 1610 px (div.wide) at 390x844" in p.stdout


@pytest.mark.integration
def test_pages_broken_on_purpose_are_found_in_a_real_browser(broken, tmp_path, monkeypatch, browser_python):
    url, asked = broken
    python = browser_python
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(tmp_path))
    pages = [a for p in BROKEN if p != "/late" for a in ("--page", p)]  # `/late` has a case of its own
    p = subprocess.run([python, str(SCRIPT), url, *pages], capture_output=True, text=True, timeout=240)
    assert p.returncode == 1, p.stdout + p.stderr
    got: dict[str, list[str]] = {}
    for ln in p.stdout.splitlines():
        if ln.startswith("/"):
            page = ln.split(":", 1)[0]
        elif ln.startswith("  "):
            got.setdefault(page, []).append(ln.strip())
    assert got["/to774"] == ["wider than its window: by 54 px (div.grid) at 721x800"]
    (wide,) = got["/to1139"]
    assert re.findall(r"at (\d+x\d+)", wide) == ["844x390", "820x1180", "721x800", "1101x800"]
    faults = "\n".join(got["/faults"])
    assert (
        "wider than its window: by 1610 px (div.wide) at 390x844" in faults
        and "560 px (div.wide) at 1440x900" in faults
    )
    assert re.search(r"squeezed div\.path “/home/someone/place”: 12 px wide at 390x844, .*1440x900", faults)
    touch = "at 390x844, 844x390, 820x1180"  # never at the desk's mouse, nor at the narrowest windows
    assert f"small field input.tiny “words”: 12 px type, 24 px high {touch}" in faults
    assert f"small press area button.short “Press”: 24 px high {touch}" in faults
    assert f"press areas overlap button.one and button.two “One / Two”: by 90 x 14 px {touch}" in faults
    assert re.search(r"small press area a “Alone”", faults)
    # `.one`'s own area is what `.two` leaves of it
    assert re.search(r"small press area button\.one “One”: 30 px high", faults)
    assert "/sound" not in got, got["/sound"]
    assert got["/many"] == ["not probed button.b: 2 past the first 40 at 390x844, 844x390, 820x1180"]
    assert "/many: nothing found" in p.stdout.splitlines()
    # GETs alone, the event stream never dialled, and no read that says the page is looked at (§4.10 *Looking*)
    assert not [a for a in asked if not a.startswith("GET ") or "/events" in a or "watching" in a]
    assert asked.count("GET /api/person/inbox?counts=1") == 11  # the page did ask, at each of its loads
    (shots,) = (tmp_path / "shots").iterdir()
    assert len(list(shots.iterdir())) == (len(BROKEN) - 1) * 11  # four windows in two themes, and three narrow ones
    # a page that does not load: exit 2, named
    p = subprocess.run([python, str(SCRIPT), url, "--page", "/gone"], capture_output=True, text=True, timeout=60)
    assert p.returncode == 2 and "/gone: could not be read: status 404" in p.stdout
