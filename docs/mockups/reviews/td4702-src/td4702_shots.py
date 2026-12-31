# ruff: noqa: E501
"""TD-4702 mockups: the Push and Telegram cards on a home that names no secret store.

Loads /settings from a scratch home (`scripts/look_home.py`; pass its URL), rewrites the two cards in the browser and
shoots them. Nothing is pressed or saved.  td4702_shots.py <url> <out dir>
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2])

EDIT = r"""
() => {
  const $ = (s, r = document) => r.querySelector(s);
  const row = (name, body, note) => `<div class="setrow"><span class="setlabel">${name}</span>${body}<span class="note">${note}</span></div>`;
  const btn = (t) => `<button class="btn sm" type="button">${t}</button>`;
  const fold = (t, open, body) => `<details${open ? ' open' : ''} style="margin-top:8px"><summary class="note">${t}</summary><div style="padding:8px 0 0 14px">${body}</div></details>`;
  const head = (t, b) => `<div class="row gap wrap"><span class="h2">${t}</span><span class="badge">${b}</span></div>`;
  const push = $('#setpush'), tg = $('#settelegram');
  push.innerHTML = head('on this device', 'Push')
    + row('tell me on this device', '<input type="checkbox">', 'one notification when a session or a team is stopped until you answer')
    + row('on all devices', '<input type="checkbox" checked>', 'off stops every push and keeps the devices')
    + row('with Telegram', '<select class="input setin"><option>both</option></select>', 'both: each row on every channel that is on')
    + fold('Where the key is kept', true,
      `<div class="row gap wrap"><span class="note">ShiftLead made this key and keeps it on kmaster.</span>${btn('Make a new key')}</div>`
      + '<div class="note" style="margin-top:8px"><a href="#">Keep it in Doppler instead</a></div>');
  tg.innerHTML = head('when you are not looking', 'Telegram')
    + row('bot token', `<span class="row gap"><span class="note">saved Dec 30, kept on kmaster</span>${btn('Replace')}${btn('Remove')}</span>`, 'never shown again')
    + row('chat', '<input class="input setin mono" placeholder="for example 123456789">', 'where the bot writes to you')
    + '<div class="note">To find it, open <code>https://api.telegram.org/bot&lt;token&gt;/getUpdates</code> in a private window, so that your browser does not keep the token, with your token in place of <code>&lt;token&gt;</code>: it is the number after <code>"chat":{"id":</code>. If the answer is empty, send the bot another message and load it again.</div>'
    + row('tell me on Telegram', '<input type="checkbox" disabled>', 'save the bot’s token and its chat first')
    + row('link', '<input class="input setin mono" placeholder="http://localhost:8765">', 'how your phone reaches this page')
    + '<div class="note">Make a bot for ShiftLead alone with Telegram’s BotFather, which gives the token, then send your bot any message.</div>'
    + fold('Keep them in Doppler instead', false, '');
  const box = document.createElement('div'); box.className = $('#setpage').className; box.id = 'mk'; box.style.cssText = 'display:grid;grid-template-columns:minmax(0,1fr);overflow-wrap:anywhere;box-sizing:border-box;gap:14px;padding:14px;max-width:900px';
  box.append(push, tg); document.body.replaceChildren(box);
}
"""

with sync_playwright() as p:
    b = p.chromium.launch()
    for width in (1000, 420):
        pg = b.new_page(viewport={"width": width, "height": 700}, color_scheme="dark")
        pg.goto(f"{URL}/settings", wait_until="load")
        pg.evaluate(EDIT)
        pg.locator("#mk").screenshot(path=str(OUT / f"2026-12-30-td4702-cards-{width}.png"))
    b.close()
