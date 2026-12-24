"""TD-3382's mockup: the Saved tab with an update on offer and a prompt available, and the offer's dialog, drawn over
the live app.css. The new version's text is made up. `mock.py <out dir>` writes the desktop and phone shots."""

import difflib
import html
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[4]
CSS = (ROOT / "src/shiftlead/ui/static/app.css").read_text()
MINE = """Before closing out this session, run each of these checks. End with one line naming the checks you ran.

1. **Corrections.** Recheck against the source anything you fixed or told me that you had assumed; say what was wrong.
2. **Mail.** Read the whole inbox and act on anything that asks something of you.
3. **PRs.** Every PR this session opened is merged or handed off.
4. **Help that misled.** Name any help text that misled you this session.""".split("\n")
NEW = """Before closing out this session, run each of these checks. End with one line naming the checks you ran.

1. **Corrections.** Recheck against the source anything you fixed or told me that you had assumed; say what was wrong.
2. **Mail.** Read the whole inbox and act on anything that asks something of you, a steer that lapsed among them.
3. **PRs.** Every PR this session opened is merged or handed off.""".split("\n")
OWN = """
.pudlg{width:min(980px,94vw);margin:0 auto;position:static;display:block}
.pucols{display:grid;grid-template-columns:1fr 1fr;border:1px solid var(--line);border-radius:6px;margin:10px 0;
 max-height:60vh;overflow:auto;font-size:var(--t-small);line-height:1.5}
.pucols>div{padding:3px 10px 3px 22px;position:relative;white-space:pre-wrap;overflow-wrap:anywhere;min-height:1.5em}
.pucols>div:nth-child(odd){border-right:1px solid var(--line)}
.pucols .hd{font-weight:600;background:var(--hover);padding-left:10px}
.pucols .m{background:var(--warn-bg)}.pucols .n{background:var(--hover)}
.pucols .m::before,.pucols .n::before{position:absolute;left:8px;color:var(--muted)}
.pucols .m::before{content:"−"}.pucols .n::before{content:"+"}
.pucols b{font-weight:700;text-decoration:underline;text-underline-offset:2px}
.side{width:340px}.avail{margin-top:6px;border-top:1px solid var(--line);padding-top:6px;font-size:var(--t-small)}
.srow{align-items:center!important}
@media(max-width:640px){.pucols{display:block}.pucols>div:nth-child(odd){border-right:0}.pucols .void,.pucols .same2{display:none}}
"""


def words(a: str, b: str) -> tuple[str, str]:
    x, y = (re.findall(r"\s+|\w+|[^\w\s]", s) for s in (a, b))
    out: tuple[list[str], list[str]] = ([], [])
    for op, i, j, k, m in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        for o, t in ((out[0], "".join(x[i:j])), (out[1], "".join(y[k:m]))):
            o.append(html.escape(t) if op == "equal" or not t else f"<b>{html.escape(t)}</b>")
    return "".join(out[0]), "".join(out[1])


def cells() -> str:
    c = '<div class="hd">Yours · version 1</div><div class="hd">New · version 2</div>'
    for op, i, j, k, m in difflib.SequenceMatcher(None, MINE, NEW, autojunk=False).get_opcodes():
        for q in range(max(j - i, m - k)):
            a = MINE[i + q] if i + q < j else None
            b = NEW[k + q] if k + q < m else None
            if op == "equal":
                c += f'<div>{html.escape(a)}</div><div class="same2">{html.escape(b)}</div>'
                continue
            wa, wb = words(a, b) if a is not None and b is not None else (html.escape(a or ""), html.escape(b or ""))
            c += f'<div class="m">{wa}</div>' if a is not None else '<div class="void"></div>'
            c += f'<div class="n">{wb}</div>' if b is not None else '<div class="void"></div>'
    return c


def row(title: str, pin: str, first: str, end: str) -> str:
    return (
        f'<div class="prow srow"><button class="prbtn"><span class="prline"><span class="prtext">{title}</span>{pin}'
        f'</span><span class="prreply">{first}</span></button>{end}</div>'
    )


PIN = '<span class="meta spinned">pinned</span>'
CARD = f"""<details class="card pad side prompts" open><summary class="row gap"><span class="h2">Prompts</span>
<span class="ptabs"><button class="ptab">Sent <span class="ptn">7</span></button><button class="ptab on">Saved
<span class="ptn">2 · 1 update</span></button></span></summary><div class="promptlist savedlist">
{row("Close out", PIN, "Before closing out this session, run each of these checks.",
     '<button class="btn sm">update available</button><a class="sedit">✎</a>')}
{row("Example: a template", "", "Review PR #&lt;n&gt;: read the diff, run the tests, and tell me", '<a class="sedit">✎</a>')}
</div><details class="avail" open><summary>1 more from ShiftLead</summary>
{row("Start a design round", "", "Read the design sections this touches first, then", '<button class="btn sm">Add</button>')}
</details><div class="row gap savedfoot"><button class="btn sm">+ New</button><a class="btn sm">Open folder</a></div></details>"""
DLG = f"""<div class="card pad pudlg"><div class="row gap"><span class="h2">Close out: version 2 is available</span></div>
<div class="pucols">{cells()}</div>
<div class="note">Update replaces your text with the new one: 2 lines that are only in yours go. Your title and pin stay.
To keep some of both, edit your file (✎), then press Keep mine.</div>
<div class="row gap wrap" style="margin-top:10px"><button class="btn primary">Update</button><button class="btn">Keep mine</button>
<span class="grow"></span><button class="btn sm">Copy new text</button><a class="btn sm">✎ Edit mine</a>
<button class="btn sm">Close</button></div></div>"""

with sync_playwright() as p:
    b = p.chromium.launch()
    for name, w, theme in (("desk", 1420, "light"), ("desk-dark", 1420, "dark"), ("phone", 400, "light")):
        pg = b.new_page(viewport={"width": w, "height": 560})
        lay = "display:flex;gap:24px;align-items:flex-start" if w > 640 else "display:grid;gap:16px"
        pg.set_content(
            f'<html data-theme="{theme}" class="{theme}"><style>{CSS}{OWN}</style>'
            f'<body style="padding:16px"><div style="{lay}">{CARD}{DLG}</div></body></html>'
        )
        pg.screenshot(path=str(Path(sys.argv[1]) / f"2026-12-24-td3382-{name}.png"), full_page=True)
    b.close()
