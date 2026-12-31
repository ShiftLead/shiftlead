"""TD-4700 mockups: the Settings page as two tabs, each setting saved as it is changed.

Loads /settings from a scratch home (`scripts/look_home.py`; pass its URL), rearranges the page in the browser and
shoots it. Nothing is pressed or saved.  td4700_shots.py <url> <out dir>
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2])

CSS = """
.mk-tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);margin:4px 0 14px}
.mk-tab{padding:8px 14px;font-weight:500;color:var(--muted);border-bottom:2px solid transparent;margin-bottom:-1px}
.mk-tab.mk-on{color:var(--fg);border-color:var(--link)} .mk-tab small{color:var(--muted);font-weight:400}
.mk-said{font-size:var(--t-small);color:var(--fg)} .mk-said a{color:var(--link);text-decoration:underline}
.mk-bad{font-size:var(--t-small);color:#e5534b}
.mk-chg{font-size:var(--t-small);color:var(--muted)} .mk-chg b{color:var(--fg);font-weight:600}
.mk-foot{border-top:1px solid var(--line);padding-top:12px;margin-top:22px;color:var(--muted)}
.mk-rowsave{display:flex;gap:8px;justify-content:flex-end;align-items:center;padding:4px 0 8px}
.mk-gone{display:none !important}
"""

EDIT = r"""
(tab) => {
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const el = (h) => { const t = document.createElement('template'); t.innerHTML = h.trim(); return t.content.firstChild; };
  const hide = (n) => { if (n) n.classList.add('mk-gone'); };
  const page = $('#setpage'), row = (n) => { const f = $(`[name="${n}"]`); return f && f.closest('.setrow'); };
  const head = (name, note) => el(`<section class="isec"><div class="row gap sechead"><h2 class="h2">${name}</h2><span class="note">${note || ''}</span></div></section>`);
  const card = (rows) => { const c = el('<div class="card pad setcard"></div>'); rows.filter(Boolean).forEach((r) => c.append(r)); return c; };
  const hint = (r) => $$('.note', r).at(-1);
  const add = (r, html) => { const h = r && hint(r); if (h) h.append(el(`<span> · ${html}</span>`)); };
  const saved = '<span class="mk-said">Saved · <a>Undo</a></span>';
  const changed = (d) => `<span class="mk-chg"><b>changed</b>, built-in ${d}</span>`;
  // no card has a Save row; a card's own test button stays
  $$('.setsave').forEach((b) => {
    const r = b.parentElement, test = $('.settgtest', r);
    [...r.children].forEach((c) => { if (c !== test) hide(c); });
    if (test) test.disabled = false; else hide(r);
  });
  $$('.setband, .setchips').forEach(hide);
  const common = document.createElement('div'), adv = document.createElement('div');
  page.append(common, adv);  // on the page while they fill, so a moved row is still found
  const note = head('Notifications', 'when a session or a team waits on you and no page is open');
  common.append(note); note.append($('#setpush'), $('#settelegram'));
  row('tg_on').before(row('tg_secrets'));
  $('[name=tg_secrets]').value = 'home/prd'; add(row('tg_secrets'), saved);
  const ed = head('Editor and terminal');
  common.append(ed); ed.append(card([row('open_in'), row('size'), row('face')]));
  $('[name=size]').value = '15'; add(row('size'), changed('13'));
  const ans = head('Answers'); common.append(ans); ans.append(card([row('answer_undo')]));
  $('[name=answer_undo]').value = '45';
  hint(row('answer_undo')).replaceWith(el('<span class="mk-bad">Not saved: 0 to 30 seconds. It is still 5. <a style="color:var(--link);text-decoration:underline">Put back</a></span>'));
  common.append(note, ed, ans, el('<div class="mk-foot">Everything else is under <a style="color:var(--link)">Advanced</a>. 2 settings there are changed from their built-in values.</div>'));
  $('#sec-you .sechead h2').textContent = 'Page details';
  hide($('#settemplate'));
  $$('#setyou .h2').forEach(hide);
  adv.append(...['repos', 'prices', 'sweep', 'director', 'you', 'hosts', 'org', 'settingsfile'].map((i) => $(`#sec-${i}`)).filter(Boolean));
  $('[name=unattended_keep]').value = '60'; add(row('unattended_keep'), `${changed('30')} · ${saved}`);
  const pull = $('.setpull');
  if (pull) { pull.checked = false; const w = pull.parentElement.querySelector('.setword'); w.textContent = ''; w.append(el(`<span>off: left to you · ${changed('on')}</span>`)); }
  const wr = $('#setweights .setwrows .setweight');
  if (wr) {
    const p = $$('.setprice', wr).slice(0, 2); p[0].value = '6'; p[1].value = '30';
    p.forEach((x) => { x.style.borderColor = 'var(--warn-line)'; });
    wr.after(el('<div class="mk-rowsave"><span class="note" style="color:var(--warn)">2 changes not saved</span><button class="btn sm ghost">Cancel</button><button class="btn sm primary">Save</button></div>'));
  }
  hide(tab === 'common' ? adv : common);
  const on = (t) => (t === tab ? ' mk-on' : '');
  $$('#setpage > .isec').forEach(hide);
  page.append(el(`<nav class="mk-tabs"><a class="mk-tab${on('common')}">Common</a><a class="mk-tab${on('advanced')}">Advanced <small>2 changed</small></a></nav>`), tab === 'common' ? common : adv);
  const secs = $('.railsecs');
  if (secs) secs.innerHTML = '<div class="railsecgroup"><a>Notifications</a><a>Editor and terminal</a><a>Answers</a></div><div class="railsecgroup"><a>Repos</a><a>Prices</a><a>Sweep</a><a>Director</a><a>Page details</a><a>Hosts</a><a>Org</a><a>Settings file</a></div>';
}
"""

VIEWS = (("common-1440", "common", 1440), ("advanced-1440", "advanced", 1440), ("common-420", "common", 420))

with sync_playwright() as p:
    b = p.chromium.launch()
    for name, tab, width in VIEWS:
        pg = b.new_page(viewport={"width": width, "height": 900}, color_scheme="dark")
        pg.goto(f"{URL}/settings", wait_until="load")
        pg.add_style_tag(content=CSS)
        pg.evaluate(EDIT, tab)
        pg.screenshot(path=str(OUT / f"2026-12-30-td4700-{name}.png"), full_page=True)
    b.close()
