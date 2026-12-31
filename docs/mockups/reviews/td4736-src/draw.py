"""The three cards of TD-4736, today's beside the proposed (design §4.9i *What a card is for*).

Run from the repo's root: PYTHONPATH=~/ao-shots/pwlib ~/.local/share/shiftlead-venv/bin/python <this file> <out dir>.
Cards 1 and 3 are this repo's as they stood on 2026-12-30. Card 2 is another project's, its counts real and every word
of it made up. The look is td3492-src/queue-card.html's own style sheet."""
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
CSS = re.search(r"<style>(.*?)</style>", Path("docs/mockups/reviews/td3492-src/queue-card.html").read_text(), re.S)[1]
EXTRA = """body{font-size:15px}#g{display:grid;grid-template-columns:1fr 1fr;gap:12px 24px;padding:20px;width:1680px;align-items:start}
.k{margin:0;grid-template-columns:104px minmax(0,1fr)}h2{margin:0!important}h3.w{margin:10px 0 -4px;font-size:14px;color:var(--muted);font-weight:500;grid-column:1/-1}
.col>*{margin-bottom:10px}.for{max-width:72ch;margin:8px 0 0}.nx{font-size:14px;margin:8px 0 0}.nx b{font-weight:600}.mu{color:var(--muted)}
.ear{font-size:14px;color:var(--muted);margin:10px 0 0;padding-top:8px;border-top:1px solid var(--line)}.ear::before{content:"▸ "}.ear.o::before{content:"▾ "}
.sec h4{margin:4px 0;font-size:15px}.sec p{margin:4px 0 8px;font-size:14px}.b{display:inline-block}.id{white-space:nowrap}.lnk{color:var(--link);font-size:13px}
.bear{font-size:14px;color:var(--muted);margin:0 0 8px!important}"""


def b(*names, main=None):
    return "".join(f'<span class="b{" main" if n == main else ""}">{n}</span>' for n in names)


def card(css, block, small, title, meta, body, side=""):
    return (
        f'<div class="k {css}"><div class="stub">{block}<small>{small}</small></div><div class="in"><div class="top">'
        f'<div class="txt"><div class="t">{title}</div><div class="st">{meta}</div></div>'
        f'<div class="side">{side}<span class="b">⋯</span></div></div>{body}</div></div>'
    )


def sec(title, rows, small=""):
    return f'<div class="sec"><h4>{title} <small class="mu">{small}</small></h4>{rows}</div>'


def row(i, p, t, s, d=0, css=""):
    return f'<div class="r" style="--d:{d}"><span class="id">{i}</span><span class="pr">{p}</span><span>{t}</span><span class="rs {css}">{s}</span></div>'


M = '<span>shiftlead</span> <span>{}</span> <span>{}</span> <span>{}</span>'.format
FLOWS = "The Flows design does not say whether a stage's session still reads the person's own briefs and texts from their cadence layer"
TESTS = "A built-in tests-first flow: one stage writes failing tests, the next makes them pass on the same pull request"
OLD = "After the switch-over: the first shape's code and text are removed"
Q1 = "Once the cut-over to the new flows has run, should a tests-first flow be added to the built-in flows?"
EARLY = '<p class="ask mu">Asked early: your answer acts once TD-2056 closes</p>'
WHY = "Paul, 2026-11-21, on the trial flow two lesser models wrote from the description alone: “I like the test driven development flow - we should consider adding it as a builtin”. TD-1954 names three built-in flows; tests-first is not among them."
# proposed: the top entry does not head the page, so it is the list's first row, its part under it
LEFT_NEW = (
    row("TD-2215", "Medium", FLOWS, "waiting · 1 part open")
    + row("TD-2219", "Low", "After the rename to builder, a person's old grinder brief addition is said to be unread", "waiting · after TD-2056", 1)
    + row("TD-2056", "Medium", OLD, "ready", css="w")
    + row("TD-2042", "Low", TESTS, "asked early · after TD-2056")
    + '<p class="mu">… 66 more, indented under the entry each is part of</p>'
)
LEFT = (
    row("TD-2219", "Low", "After the rename to builder, a person's old grinder brief addition is said to be unread", "waiting · after TD-2056")
    + row("TD-2056", "Medium", OLD, "ready", css="w")
    + row("TD-2042", "Low", TESTS, "asked early · after TD-2056")
    + '<p class="mu">… 66 more, indented under the entry each is part of</p>'
)


def old1():
    return card("ready", "2", "next in shiftlead", FLOWS, M("TD-2215", "Medium", "5 of 75 done"),
        f'<div class="ask"><p class="qq">{Q1}</p>{EARLY}<div class="acts">{b("Go", "Not yet", "Start session")}</div></div>'
    ) + sec("About the question", f"<p>{WHY}</p>") + sec("What’s left", LEFT, "70 open")


def new1():
    return card("ready", "2", "next in shiftlead", "Take out the old team design's code, then divide the largest files",
        "<span>shiftlead</span> <span>Medium</span> <span>5 of 75 done</span>",
        '<p class="for">ShiftLead still carries the code of the team design it replaced in November, beside the new one. This work takes that code out, then divides the largest files and simplifies what is left, so later changes are quicker to make and safer to check. The pages stay as they are.</p>'
        f'<p class="nx"><b>Next:</b> <a>TD-2056</a>, {OLD}. Ready for a team; 61 other entries wait on it.</p>'
        f'<p class="ear">Asked early, about TD-2042: your answer does nothing until TD-2056 closes</p>', b("Start session")
    ) + sec("What’s left", LEFT_NEW, "70 open")


def opened():
    return card("ready", "2", "next in shiftlead", "Take out the old team design's code, then divide the largest files",
        "<span>shiftlead</span> <span>Medium</span> <span>5 of 75 done</span>",
        '<p class="ear o">Asked early, about TD-2042: your answer does nothing until TD-2056 closes</p>'
        f'<div class="sub"><div class="t">TD-2042, {TESTS}</div><p class="bear">Nothing else on this card waits on it.</p><div class="ask"><p class="qq">{Q1}</p>'
        '<p class="for">A tests-first flow has one session write tests that fail, and a second, on another model, make them pass. You liked the one two smaller models wrote in November. It would sit beside the built-in flows for any team to pick.</p>'
        '<p class="for"><b>Recommended: Not yet.</b> It is built on the flow code that TD-2056 is about to rewrite, so nothing is lost by deciding afterwards.</p>'
        f'<p class="for mu">If you wait: nothing is held up.</p><div class="acts">{b("Not yet", "Go", "Tell me more", main="Not yet")}</div></div></div>', b("Start session"))


def unwritten():
    return card("ready", "2", "next in shiftlead", OLD, M("TD-2056", "Medium", "5 of 75 done"),
        f'<p class="nx"><b>Next:</b> <a>TD-2056</a>. Ready for a team; 61 other entries wait on it.</p>'
        '<p class="ear">Asked early, about TD-2042: your answer does nothing until TD-2056 closes</p>', b("Start session"))


CK = "The self-checkout screen has no design of its own, and most of the first version depends on it"
Q2 = "How long may a branch keep the record of what a reader borrowed?"
CTX2 = "The website's design needs it before its account pages can be drawn. Two branches asked for a year; the privacy notice says as short as we can."
ROWS2 = row("TD-n01", "High", CK, "waiting", css="") + row("TD-n12", "High", "Nobody has said how long a borrowing record is kept", "Needs you", 1, "y") + '<p class="mu">… 119 more</p>'
M2 = '<span>a library app</span> {}<span>High</span> <span>69 of 190 done</span>'.format


def old2():
    return card("you", "You", "No. 16", CK, M2("<span>TD-n01</span> "),
        f'<div class="ask"><p class="qq">{Q2}</p><p class="why">Ninety days: the design goes on with ninety days.</p><div class="acts">{b("Ninety days", "A year", "Something else…", "Start session", main="Ninety days")}</div></div>'
    ) + sec("About the question", f"<p>{CTX2}</p>") + sec("What’s left", ROWS2, "121 open")


def new2():
    return card("you", "You", "No. 16", "Design and build the first version of the library app", M2(""),
        '<p class="for">Everything the app needs before real branches use it: borrowing from a phone, the self-checkout screen, the website, the staff’s own pages, and how it is run safely. Most of it is being designed, one part at a time, and built as each design is agreed.</p>'
        '<p class="nx"><b>Next:</b> <a>TD-n31</a>, Nobody has tried a branch’s old tablet with the app on it. Ready for a team; 27 other entries wait on it.</p>'
        f'<div class="sub"><div class="t">TD-n12, Nobody has said how long a borrowing record is kept</div><p class="bear">98 of the 120 other open entries here wait on it.</p>'
        f'<div class="ask"><p class="qq">{Q2}</p><p class="why">Ninety days: the design goes on with ninety days.</p><div class="acts">{b("Ninety days", "A year", "Something else…", "Start session", main="Ninety days")}</div></div></div>'
    ) + sec("About the question", f"<p>{CTX2}</p>", "TD-n12") + sec("What’s left", ROWS2, "121 open")


SM = "Smoke passes: show that a model on a login can do a stage's work before a flow relies on it"
GR = "Whether Grok can build ledger entries is not known"
Q3 = "Once the Flows design is built, will you run the design round on smoke passes, the check that a model can do a stage's job?"
ROWS3 = row("TD-3516", "Medium", GR, "ready", css="w")


def old3():
    return card("you", "You", "", SM, M("TD-2046", "Medium", "1 of 3 done"),
        f'<div class="ask"><p class="qq">{Q3}</p><p class="ask mu">Asked early: your answer acts once TD-3516 closes</p><div class="acts">{b("Go", "Not yet", "Start session")}</div></div>'
    ) + sec("What’s left", ROWS3, "1 open")


def new3():
    return card("wait", "Blocked", "no lane takes it", SM, M("TD-2046", "Medium", "1 of 3 done"),
        f'<p class="nx"><b>Next:</b> <a>TD-3516</a>, {GR}. No team takes it; 1 other entry waits on it.</p>'
        '<p class="ear">Asked early: your answer does nothing until TD-3516 closes</p>', b("Start session")
    ) + sec("What’s left", ROWS3, "1 open")


SHOTS = {
    "1-many": ("The card of 75 entries, on its own page", old1, new1),
    "2-another-project": ("Another project’s largest card, on its own page (made-up words, real counts)", old2, new2),
    "3-small": ("A card of three entries: too small to need a name of its own", old3, new3),
}
with sync_playwright() as p:
    br = p.chromium.launch()

    def shoot(name, html, width, theme="dark", extra=""):
        pg = br.new_page(viewport={"width": width, "height": 900})
        pg.set_content(f'<html data-theme="{theme}"><meta name=viewport content="width=device-width"><style>{CSS}{EXTRA}{extra}</style><body>{html}</body></html>')
        pg.locator("#g").screenshot(path=str(OUT / f"2026-12-30-td4736-{name}.png"))
        pg.close()

    for name, (what, old, new) in SHOTS.items():
        shoot(name, f'<div id="g"><h3 class="w">{what}</h3><h2>Today</h2><h2>Proposed</h2><div class="col">{old()}</div><div class="col">{new()}</div></div>', 1680)
    one = "#g{grid-template-columns:1fr;width:900px}"
    shoot("4-early-opened", f'<div id="g"><h3 class="w">The early question, once you open it</h3>{opened()}</div>', 900, extra=one)
    shoot("6-unwritten", f'<div id="g"><h3 class="w">Until a session has named it, or with explanations turned off</h3>{unwritten()}</div>', 900, extra=one)
    shoot("5-phone", f'<div id="g"><div class="col">{new1()}</div></div>', 400, "light", "#g{grid-template-columns:1fr;width:400px;padding:12px}.k{grid-template-columns:1fr!important}")
