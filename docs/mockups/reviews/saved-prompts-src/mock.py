"""Saved prompts mockup: a static copy of the live Focus page, the Prompts card given Sent/Saved tabs and the
composer bar given the pinned prompts. A: the Saved tab; B: after picking Review PR, the composer holds its text."""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright
D = Path(sys.argv[1]); OUT = Path(sys.argv[2])
P = [
 ("10-close-out.md","Close out",True,"Is there anything else we should do here before closing out this session?"),
 ("20-waiting-on-me.md","Waiting on me",True,"What is waiting on me across this repo's board and my inbox?"),
 ("30-review-pr.md","Review PR",False,"Review PR #<n> as the cadence says: read the diff against its TD entry, run the tests, and post your verdict as a comment."),
 ("40-design-round.md","Start a design round",False,"We're designing <feature>. Read the design sections it touches first, then propose the shape in chat — no files until I agree it."),
 ("50-bug-triage.md","Bug triage",False,"Here is a bug: <what happened, where>. Reproduce it first and show me the failing run before changing any code."),
]
CSS = """
.sp-tabs{display:inline-flex;border:1px solid var(--line);border-radius:6px;overflow:hidden;margin-left:6px}
.sp-tabs button{background:none;border:none;font:inherit;font-size:var(--t-small);padding:2px 10px;color:var(--muted);cursor:pointer}
.sp-tabs button[aria-pressed=true]{background:var(--hover);color:var(--strong);font-weight:600}
.sp-tabs .sp-n{font-family:var(--mono,monospace);margin-left:4px;opacity:.75}
.sp-row{border-top:1px solid var(--line);display:flex;align-items:flex-start;gap:6px;padding:5px 2px}
.sp-row:first-child{border-top:none}
.sp-row:hover{background:var(--hover)}
.sp-row.sp-picked{background:var(--hover);box-shadow:inset 3px 0 0 var(--strong)}
.sp-main{flex:1;min-width:0;cursor:pointer}
.sp-title{font-size:var(--t-small);font-weight:600;color:var(--strong);display:flex;gap:6px;align-items:center}
.sp-pin{font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:0 6px}
.sp-prev{font-size:var(--t-small);color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sp-edit{font-size:var(--t-small);color:var(--muted);text-decoration:none;padding:0 4px;opacity:.55}
.sp-row:hover .sp-edit{opacity:1}
.sp-foot{display:flex;gap:8px;align-items:center;margin-top:8px;padding-top:6px;border-top:1px solid var(--line)}
.sp-foot .sp-path{font-family:var(--mono,monospace);font-size:11px;color:var(--muted);margin-left:auto}
.sp-pinned{display:inline-flex;gap:6px;align-items:center}
.sp-chip{border-radius:999px !important}
.sp-composer{padding:10px 12px}
.sp-composer textarea{width:100%;min-height:96px;font:inherit;font-size:14px;border:1px solid var(--line);border-radius:6px;padding:8px;background:var(--bg,#fff);color:inherit;resize:vertical}
.sp-sel{background:#cfe3ff}
.sp-note{font-size:var(--t-small);color:var(--muted)}
"""
EDIT = r"""
([shape, P, css]) => {
  const st = document.createElement('style'); st.textContent = css; document.head.append(st);
  const card = document.getElementById('promptscard'); card.open = true;
  const sum = card.querySelector('summary');
  sum.querySelector('#promptscount').remove();
  sum.querySelector('.h2').insertAdjacentHTML('afterend',
    `<span class="sp-tabs"><button aria-pressed="false">Sent<span class="sp-n">7</span></button><button aria-pressed="true">Saved<span class="sp-n">${P.length}</span></button></span>`);
  const list = card.querySelector('#promptlist');
  list.innerHTML = P.map(([f,t,pin,body],i) => `<div class="sp-row${shape==='B'&&i===2?' sp-picked':''}" title="${f}">
    <div class="sp-main"><div class="sp-title">${t}${pin?'<span class="sp-pin">pinned</span>':''}</div><div class="sp-prev">${body.replace(/</g,'&lt;')}</div></div>
    <a class="sp-edit" href="#" title="open ${f} in VS Code">✎</a></div>`).join('') +
    `<div class="sp-foot"><button class="btn sm" type="button">+ New</button><a class="link sp-note" href="#">Open folder</a><span class="sp-path">~/.shiftlead/prompts</span></div>`;
  const tw = document.getElementById('termwrap'); if (shape==='B') { tw.style.height='440px'; tw.style.flex='none'; tw.style.overflow='hidden'; tw.querySelectorAll('*').forEach(e=>{if(e.offsetHeight>440)e.style.height='440px'}); }
  const bar = document.getElementById('composerbar');
  const chips = `<span class="sp-pinned">${P.filter(p=>p[2]).map(p=>`<button class="btn sm chip sp-chip" type="button" title="sends: ${p[3]}">${p[1]}</button>`).join('')}</span>`;
  if (shape === 'A') {
    bar.querySelector('#cbattach').insertAdjacentHTML('beforebegin', chips);
  } else {
    const body = P[2][3];
    const pre = body.slice(0, body.indexOf('<n>')), post = body.slice(body.indexOf('<n>') + 3);
    bar.outerHTML = `<div class="card sp-composer" style="margin-top:12px">
      <div style="border:1px solid var(--line);border-radius:6px;padding:8px;min-height:96px;font-size:14px;line-height:1.5;white-space:pre-wrap">${pre.replace(/</g,'&lt;')}<span class="sp-sel">&lt;n&gt;</span>${post}</div>
      <div class="row gap" style="margin-top:8px;align-items:center"><button class="btn sm" type="button">Attach</button>
      <span class="sp-note">Review PR pasted · nothing sent · Ctrl+Enter sends</span><span class="grow"></span>${chips}<button class="btn primary" type="button">→ Steer</button></div></div>`;
  }
}
"""
with sync_playwright() as p:
    b = p.chromium.launch()
    for shape in "AB":
        pg = b.new_page(viewport={"width": 1600, "height": 1000})
        pg.set_content((D / "focus.html").read_text(), wait_until="networkidle")
        pg.evaluate(EDIT, [shape, P, CSS]); pg.wait_for_timeout(300)
        pg.screenshot(path=str(OUT / f"saved-{shape}.png"))
    b.close()
