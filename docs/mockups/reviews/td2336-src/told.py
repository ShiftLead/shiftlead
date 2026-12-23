"""TD-2336's two mockups, drawn on the live stylesheet: `PYTHONPATH=~/ao-shots/pwlib <python> told.py <out dir>`."""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[4]
CSS = (ROOT / "src/shiftlead/ui/static/app.css").read_text(encoding="utf-8")
NEW = """
body{padding:20px}
.told{display:flex;flex-direction:column;font-size:var(--t-btn)}
.toldhead{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}.toldhead b{font-size:var(--t-body)}
.toldwins{color:var(--muted);margin:4px 0 8px;max-width:84ch}
.tpart{border-top:1px solid var(--line)}
.tpart>summary,.tline{display:grid;grid-template-columns:14px 200px minmax(0,1fr) max-content;gap:0 12px;padding:7px 4px;align-items:baseline;list-style:none}
.tpart>summary::before{content:"▸";color:var(--muted)}.tpart[open]>summary::before{content:"▾"}.tline::before{content:""}
.tpart .src,.tline .src{color:var(--muted);overflow-wrap:anywhere}.tpart .w{color:var(--muted);font-size:var(--t-small)}
.tnm{font-weight:600}.twarn{color:var(--warn-fg);padding:0 4px 7px 30px}
.tbody{padding:0 4px 10px 30px}.tbody pre{white-space:pre-wrap;margin:6px 0;max-height:240px;overflow:auto;max-width:84ch;font-size:var(--t-mono);line-height:1.55}
.tbody textarea{width:100%;min-height:54px;box-sizing:border-box}
.arow{display:grid;grid-template-columns:110px minmax(0,1fr) max-content;gap:0 14px;padding:9px 8px;border-bottom:1px solid var(--line);align-items:baseline}
.arow small{color:var(--muted)}.arow .src{overflow-wrap:anywhere}
.where{margin:0;padding-left:18px;color:var(--muted);font-size:var(--t-btn)}
@media(max-width:720px){.tpart>summary,.tline{grid-template-columns:14px minmax(0,1fr) max-content}.tpart .src,.tline .src{grid-column:2/-1;grid-row:2}
.arow{grid-template-columns:minmax(0,1fr) max-content}.arow .src{grid-column:1/-1;grid-row:2}}
"""


def part(name, src, words, body="", is_open=False, warn=""):
    w = f'<div class="twarn">{warn}</div>' if warn else ""
    return (
        f'<details class="tpart"{" open" if is_open else ""}><summary><span class="tnm">{name}</span>'
        f'<span class="src">{src}</span><span class="w mono">{words}</span></summary>{w}<div class="tbody">{body}</div></details>'
    )


def line(name, src):
    return f'<div class="tpart"><div class="tline"><span class="tnm">{name}</span><span class="src">{src}</span></div></div>'


WINS = (
    '<p class="toldwins">Where two parts disagree, the repo\'s rules win over yours, and both win over everything else, '
    "the brief included; either may add to what a session is told never to do, and neither can take from it.</p>"
)
FOR = '<span class="grow"></span><label>for <select class="input"><option>contractmatch · contractmatch</option></select></label>'
OPEN = '<button class="btn sm ghost">Open file</button>'
LAYER = "your layer ~/cadence-layer @ 3f2a1c9, shiftlead/briefs/designer.md"
MECH = part("ShiftLead's mechanics", "ships with ShiftLead", "1,020 words")
MINE = part(
    "Your own rules", LAYER, "38 words",
    f"{OPEN}<pre class=mono>Prefer the tool's own check over one of ours. Say in the pull request what you left out.</pre>", True,
)
REPO = part("This repo's rules", "contractmatch, docs/briefs/designer.md · changed by a pull request to contractmatch", "412 words")
FLOWS = f"""<h2 class="h2">Design <span class="mono muted">design</span></h2>
<div class="flbrief"><div class="told"><div class="toldhead"><b>What the session is told</b>{FOR}</div>{WINS}
{MECH}{part("This stage, and how it ends", "from this flow · shown for a new entry; a session is also told its branch, its pull request and why it came here", "430 words")}
{MINE}{REPO}
{part("Brief", '<select class="input"><option>design</option></select> standard, design', "96 words", "<pre class=mono>Write the design this entry needs. Read the entry, its pull request and any review of it, and the sections of the design it names. State what will be true in the design's own files, in the present tense.</pre>", True)}
{part("Also", "added by this stage", "", '<textarea class="input">Keep the changelog in the same pull request.</textarea>', True)}
</div></div>"""


def kind(k, role, src, words):
    return f'<div class="arow"><span>{k}<br><small>runs as {role}</small></span><span class="src">{src}</span><span class="mono muted">{words}</span></div>'


BRIEFS = f"""<div class="page inboxpage briefspage"><section class="isec bband"><div class="row gap sechead"><h2 class="h2">Standard briefs</h2><span class="note">ship with ShiftLead · read-only</span></div>
<div class="blist"><details class="bitem" open><summary class="brow"><span class="bname mono">design</span><span class="bkind">◆ design</span><span class="bopens"></span><span class="bwords mono">96 words</span></summary>
<div class="bcard"><pre class="mono briefbody">Write the design this entry needs. Read the entry, its pull request and any review of it.</pre>
<details class="tpart" open style="margin-top:12px"><summary><span class="tnm" style="white-space:nowrap">Everything the session is told</span></summary><div class="told"><div class="toldhead">{FOR}</div>{WINS}
{MECH}{line("This stage, and how it ends", "each stage says its own: open its brief on the Flows page")}
{MINE.replace(" open>", ">", 1)}{REPO}{line("Brief", "the text above")}</div></details></div></details></div></section>
<section class="isec bband"><div class="row gap sechead"><h2 class="h2">Added to every brief</h2><span class="note">by your agent-cadence layer</span></div>
<ul class="where"><li>For every repo and every machine: your layer, below.</li><li>For one repo: that repo's own file, by a pull request.</li><li>For one flow: a brief of your own.</li><li>For one stage: its Also box on the Flows page.</li></ul>
<div>{kind("◆ design", "designer", f"~/cadence-layer @ 3f2a1c9, shiftlead/briefs/designer.md {OPEN}", "38 words")}
{kind("■ build", "builder", '~/cadence-layer @ 3f2a1c9<div style="color:var(--warn-fg)">shiftlead/briefs/grinder.md is read by nothing: grinder is now builder, and it applies once renamed builder.md</div>', "")}
{kind("◎ review", "reviewer", "none: it would be ~/cadence-layer/shiftlead/briefs/reviewer.md", "")}
{kind("◔ audit", "auditor", "none: it would be ~/cadence-layer/shiftlead/briefs/auditor.md", "")}</div></section></div>"""

out = Path(sys.argv[1])
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, body in (("flows-brief", FLOWS), ("briefs", BRIEFS)):
        for suffix, width in (("", 980), ("-420", 420)):
            page = b.new_page(viewport={"width": width, "height": 700})
            page.set_content(f'<html data-theme="dark"><style>{CSS}{NEW}</style><body><div class="setarea" style="display:block"><div class="page" style="max-width:900px">{body}</div></div></body></html>')
            page.screenshot(path=out / f"2026-12-22-td2336-{name}{suffix}.png", full_page=True)
            print(name, width, page.evaluate("document.documentElement.scrollWidth"))
    b.close()
