"""TD-3575's New session mockups: A in the house style, B the frontend-design skill's own pick, C B's layout in the app's colours.

Reads the live form once (a GET) for the top bar and app.css, then draws each state over a script-free copy.
Run: PYTHONPATH=~/ao-shots/pwlib ~/.local/share/shiftlead-venv/bin/python shots.py <out dir>
"""
import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

URL = "http://127.0.0.1:8765"
OUT = Path(sys.argv[1])
STRIP = """()=>{const d=document.documentElement.cloneNode(true);d.querySelectorAll('script').forEach(s=>s.remove());
const b=document.createElement('base');b.href='%s/';d.querySelector('head').prepend(b);
return '<!DOCTYPE html>'+d.outerHTML}""" % URL

# name, repo, host, team, teams (a selector only above one), note under the name, carried line, start's word
STATES = {
    "1-start": dict(name="", repo="shiftlead", host="kmaster", team="ao-grind"),
    "2-typed": dict(name="quieter-inbox", repo="shiftlead", host="kmaster", team="ao-grind"),
    "3-two-teams": dict(name="pricing", repo="samscrape", host="kmaster", team="samscrape-grind",
                        teams=["samscrape-grind", "samscrape-web"]),
    "4-name-taken": dict(name="td-1302", repo="shiftlead", host="kmaster", team="ao-grind", taken=True),
    "5-resume": dict(name="grokbuilds", repo="shiftlead", host="kmaster", team="ao-grind", resume=True),
}
# drawn for C alone, the shape agreed
C_STATES = {
    "6-folder": dict(name="notes", repo="", host="kmaster", team="", folder="/home/kmaster/notes"),
    "7-start-landing": dict(name="td-3534", repo="shiftlead", host="kmaster", team="ao-grind", landing=True, taken=True),
}
REPOS = [("shiftlead", "ao-grind", ""), ("samscrape", "samscrape-grind", ""), ("agent-cadence", "ac-grind", ""),
         ("contractmatch", "cm-grind", "on contractmatch"), ("ledgerboard", "lb-grind", ""),
         ("guardians-devenv", "gd-grind", ""), ("pneuma-ops", "no team", "")]

A_CSS = """<style>
.nsa{max-width:520px!important;gap:16px!important}
.nsa .input{width:100%;box-sizing:border-box}
.nsa-pair{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,2fr);gap:12px}
.nsa-says{border-top:1px solid var(--line);padding-top:14px;color:var(--strong);line-height:1.5}
.nsa-says b{font-weight:600;color:var(--fg)}
.nsa-foot{display:flex;justify-content:flex-end;gap:8px}
.nsa-taken{color:var(--warn-fg)}
.nsa button.link{border:0;background:none;padding:0;font:inherit;color:var(--link);text-decoration:underline;cursor:pointer}
@media(max-width:520px){.nsa-pair{grid-template-columns:1fr}.nsa-foot .btn{flex:1;justify-content:center;height:40px}}
</style>"""
B_CSS = """<style>
.nsb{--ink:#16243a;--paper:#e9eef4;--sheet:#fff;--rule:#b9c6d6;--mark:#0b6e6e;--soft:#54657c;
 max-width:none!important;padding:0!important;gap:0!important;background:var(--paper);color:var(--ink);
 display:grid!important;grid-template-columns:270px minmax(0,1fr);min-height:640px;font-family:"IBM Plex Sans",sans-serif}
.nsb *{box-sizing:border-box}
.nsb-list{padding:28px 0 28px 20px}
.nsb-list h2{font-size:15px;font-weight:600;margin:0 0 10px 14px}
.nsb-repo{display:block;width:100%;text-align:left;border:0;background:none;color:inherit;font:inherit;padding:9px 14px;
 border-radius:6px 0 0 6px;cursor:pointer}
.nsb-repo span{display:block;font-size:13px;color:var(--soft)}
.nsb-repo.on{background:var(--sheet);font-weight:600}.nsb-repo.on span{font-weight:400}
.nsb-sheet{background:var(--sheet);padding:72px 56px 40px;display:flex;flex-direction:column;gap:34px}
.nsb-path{display:flex;flex-direction:column;gap:2px;font-family:"IBM Plex Mono",monospace;letter-spacing:-.02em}
.nsb-path label{font-size:26px;color:var(--soft)}
.nsb-path input{font:inherit;font-size:46px;line-height:1.25;color:var(--ink);border:0;border-bottom:3px solid var(--mark);
 padding:0 0 6px;width:100%;max-width:640px;background:none;outline:0;border-radius:0}
.nsb-path input::placeholder{color:var(--rule)}
.nsb-line{font-size:17px;line-height:1.9;max-width:62ch}
.nsb-line select,.nsb-line .pick{font:inherit;color:var(--mark);font-weight:600;border:0;border-bottom:1px solid var(--mark);
 background:none;padding:0 2px}
.nsb-go{display:flex;gap:22px;align-items:center}
.nsb-go button{font:inherit;font-size:17px;font-weight:600;background:var(--mark);color:#fff;border:0;border-radius:6px;padding:13px 26px}
.nsb-go a{color:var(--soft)}
.nsb-say{font-size:15px;color:#8a3b12;margin-top:10px;font-family:"IBM Plex Sans",sans-serif;letter-spacing:0}
.nsb-say button{border:0;background:none;padding:0;font:inherit;color:var(--mark);text-decoration:underline}
.nsb-list select{display:none}
@media(max-width:700px){.nsb{grid-template-columns:1fr;min-height:0}.nsb-list{padding:16px}.nsb-repo{display:none}
 .nsb-list h2{margin:0 0 6px}.nsb-list select{display:block;width:100%;font:inherit;font-size:16px;padding:10px;border:1px solid var(--rule);border-radius:6px;background:var(--sheet)}
 .nsb-sheet{padding:32px 16px;gap:26px}.nsb-path label{font-size:19px}.nsb-path input{font-size:30px!important}.nsb-go button{flex:1}}
</style>"""

C_CSS = """<style>
.nsb.nsc{--ink:var(--fg);--paper:var(--bg);--sheet:var(--card);--rule:var(--border);--mark:var(--link);--soft:var(--muted);
 font-family:inherit;min-height:calc(100vh - var(--barh))}
.nsc .nsb-list{border-right:1px solid var(--line)}
.nsc .nsb-list h2{font-size:var(--t-title)}
.nsc .nsb-repo{border-radius:4px 0 0 4px;margin-right:-1px;width:calc(100% + 1px);border:1px solid transparent;border-right:0}
.nsc .nsb-repo:hover{background:var(--hover)}
.nsc .nsb-repo.on{background:var(--sheet);border-color:var(--line)}
.nsc .nsb-path,.nsc .nsb-path input{font-family:"IBM Plex Mono",ui-monospace,monospace}
.nsc .nsb-path input{border-bottom:2px solid var(--fg)}
.nsc .nsb-path input::placeholder{color:var(--ended)}
.nsc .nsb-say{color:var(--warn-fg);font-family:"IBM Plex Sans","Segoe UI",system-ui,sans-serif}
.nsc .nsb-line select option{background:var(--card);color:var(--fg)}
.nsc-off{opacity:.4;cursor:default}
.nsc .nsc-folder{font-size:17px;color:var(--soft);display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;letter-spacing:0}
.nsc .nsc-folder input{font-size:22px!important;color:var(--fg);border-bottom:1px solid var(--border);max-width:440px;height:auto}
.nsc .nsc-folder select{font:inherit;color:var(--mark);font-weight:600;border:0;border-bottom:1px solid var(--mark);background:none}
.nsc-first{display:inline-block;color:var(--mark)}
.nsc .nsb-go button{background:var(--primary);color:var(--primary-fg);border-radius:4px;font-size:15px;padding:10px 18px}
.nsc .nsb-list select{color:var(--fg);background:var(--input);border-radius:4px}
@media(max-width:700px){.nsb.nsc{min-height:0}.nsc .nsb-list{border-right:0;border-bottom:1px solid var(--line)}}
</style>"""


def opts(items, on):
    return "".join(f"<option{' selected' if i == on else ''}>{i}</option>" for i in items)


def shape_a(s):
    name, taken, resume = s["name"], s.get("taken"), s.get("resume")
    under = ""
    if taken:
        under = ("<span class='note nsa-taken'>shiftlead already has a worktree td-1302, with older code in it. "
                 "<button class='link'>Use td-1302-2</button></span>")
    team = (f"<div class='field'><label>Team</label><select class='input'>{opts(s['teams'], s['team'])}</select></div>"
            if s.get("teams") else "")
    if resume:
        says = ("Picks up <b>grokbuilds</b>'s conversation in its own worktree. It keeps its role, its lane and who may "
                "act on it.")
    elif taken:
        says = "Pick another name to start."
    else:
        says = (f"Starts in a new worktree of <b>{s['repo']}</b>" + (f", on branch <b>{name}</b>" if name else "")
                + f", with team <b>{s['team']}</b>.")
    repos = [f"{r} ({h})" if h else r for r, _t, h in REPOS] + ["another directory…"]
    return A_CSS + f"""<div class="page narrow nsa"><div class="h1">{'Resume with changes' if resume else 'New session'}</div>
<div class="field"><label>Name</label><input class="input mono" value="{name}" placeholder="quieter-inbox">{under}</div>
<div class="field"><label>Repo</label><select class="input"{' disabled' if resume else ''}>{opts(repos, s['repo'])}</select></div>{team}
<div class="nsa-pair"><div class="field"><label>Login</label><select class="input"><option>claude-code:default</option></select></div>
<div class="field"><label>Model</label><select class="input"><option>the login's default</option></select></div></div>
<div class="nsa-says">{says}</div>
<div class="nsa-foot"><a class="btn">Cancel</a><button class="btn primary"{' disabled' if taken or not name else ''}>{'Resume session' if resume else 'Start session'}</button></div></div>"""


def shape_b(s):
    name, taken, resume = s["name"], s.get("taken"), s.get("resume")
    rows = "".join(f"<button class='nsb-repo{' on' if r == s['repo'] else ''}'>{r}<span>{t}{', ' + h if h else ''}</span></button>"
                   for r, t, h in REPOS)
    team = (f"<select>{opts(s['teams'], s['team'])}</select>" if s.get("teams") else f"<b>{s['team']}</b>")
    say = (f"<div class='nsb-say'>{'This worktree exists, with older code in it.' if not s.get('landing') else 'That name is taken.'} <button>Use {name}-2</button></div>" if taken else "")
    line = ("Picks up its conversation in its own worktree, keeping its role, its lane and who may act on it. "
            if resume else f"A new worktree, with team {team}")
    return B_CSS + f"""<div class="page nsb"><nav class="nsb-list"><h2>Start in</h2>{rows}
<button class="nsb-repo">Another directory…</button><select>{opts([r[0] for r in REPOS], s['repo'])}</select></nav>
<main class="nsb-sheet"><div class="nsb-path"><label>{s['repo']}/</label><input value="{name}" placeholder="name-it">{say}</div>
<div class="nsb-line">{line}<br>Runs on <select><option>claude-code:default</option></select> with <select><option>its default model</option></select></div>
<div class="nsb-go"><button{' style="opacity:.4"' if taken or not name else ''}>{'Resume session' if resume else 'Start session'}</button><a>Cancel</a></div></main></div>"""


def shape_c(s):
    out = C_CSS + shape_b(s).replace('class="page nsb"', 'class="page nsb nsc"')
    if s.get("resume"):  # the conversation is where it was: the other repos are not offered
        for r, _t, _h in REPOS[1:]:
            out = out.replace(f"<button class='nsb-repo'>{r}<", f"<button class='nsb-repo nsc-off'>{r}<")
        out = out.replace('<button class="nsb-repo">Another', '<button class="nsb-repo nsc-off">Another')
    if s.get("folder"):
        out = out.replace('<button class="nsb-repo">Another', '<button class="nsb-repo on">Another')
        out = out.replace("<label>/</label>", f"<div class='nsc-folder'><input value='{s['folder']}'> on <select><option>kmaster</option></select></div>")
        out = out.replace("A new worktree, with team <b></b>", "Runs in that folder, which is no git repo")
    if s.get("landing"):
        out = out.replace('<main class="nsb-sheet">', '<main class="nsb-sheet"><div class="warn">⚠ Start session could not be one press: '
                          "td-3534 names an exited session — pick another name</div>")
        out = out.replace("A new worktree, with team <b>ao-grind</b>", "A new worktree, with team <b>ao-grind</b>, on TD-3534. "
                          "<details class='nsc-first'><summary>Its first message is written</summary></details>")
    return out


SHAPES = (("a", shape_a), ("b", shape_b), ("c", shape_c))


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page()
        await pg.goto(f"{URL}/new?team=ao-grind", wait_until="load", timeout=30000)
        base = await pg.evaluate(STRIP)
        gate = asyncio.Semaphore(4)

        async def shoot(shape, draw, key, s, size, w, h, theme="light"):
            async with gate:
                q = await b.new_page(viewport={"width": w, "height": h})
                await q.set_content(base, wait_until="load")
                await q.evaluate("h=>{document.querySelector('.page').outerHTML=h}", draw(s))
                await q.evaluate("t=>{document.documentElement.dataset.theme=t}", theme)
                await q.evaluate("document.fonts.ready")
                over = await q.evaluate("document.documentElement.scrollWidth-innerWidth")
                await q.screenshot(path=str(OUT / f"{shape}-{key}-{size}.png"))
                print(shape, key, size, "overflow", over)
                await q.close()

        jobs = [shoot("c", shape_c, "2-typed", STATES["2-typed"], "dark", 1280, 720, "dark")]
        jobs += [shoot(n, d, k, s, "desk", 1280, 720) for n, d in SHAPES for k, s in STATES.items()]
        jobs += [shoot("c", shape_c, k, s, "desk", 1280, 720) for k, s in C_STATES.items()]
        jobs += [shoot(n, d, "3-two-teams", STATES["3-two-teams"], "phone", 390, 760) for n, d in SHAPES]
        await asyncio.gather(*jobs)
        # one sheet per shape
        for n in "abc":
            q = await b.new_page(viewport={"width": 1320, "height": 800})
            imgs = "".join(f"<figure><figcaption>{k[2:].replace('-', ' ')}</figcaption><img src='data:image/png;base64,{enc(OUT / f'{n}-{k}-desk.png')}'></figure>" for k in (*STATES, *(C_STATES if n == 'c' else ())))
            imgs += f"<figure><figcaption>phone</figcaption><img style='width:auto;height:360px' src='data:image/png;base64,{enc(OUT / f'{n}-3-two-teams-phone.png')}'></figure>"
            if n == "c":
                imgs += f"<figure><figcaption>dark</figcaption><img src='data:image/png;base64,{enc(OUT / 'c-2-typed-dark.png')}'></figure>"
            await q.set_content("<style>body{margin:16px;display:grid;grid-template-columns:1fr 1fr;gap:16px;font:16px sans-serif}figure{margin:0}img{width:100%;border:1px solid #999}</style>" + imgs)
            await q.screenshot(path=str(OUT / f"{n}-sheet.png"), full_page=True)
        await b.close()


def enc(path):
    import base64

    return base64.b64encode(path.read_bytes()).decode()


asyncio.run(main())
