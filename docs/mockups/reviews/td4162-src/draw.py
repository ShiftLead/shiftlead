import json,re,html,sys,os
from playwright.sync_api import sync_playwright
R=os.environ['ROOT'];cards={c['id']:c for c in json.load(open('cards.json'))}
css=re.search(r'<style>(.*?)</style>',open(R+'/docs/mockups/reviews/td3492-src/queue-card.html').read(),re.S)[1]
e=lambda s:re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',html.escape(str(s),quote=False))
T={'TD-3595':('The home reads what needs the person from the board, and cannot read it from the entries','High'),'TD-3633':('The work order for a single lifted gate stays in the code, the briefs and the pages after nothing makes one','Low'),'TD-3779':('Designs do not wait for the person unless a team changes its flow, and then every design waits or none does','High'),'TD-3963':('A defect that a build or its review let through does not say which one missed it','Medium'),'TD-3907':('What misled an unattended session is written down at its end, and nothing reads it','Medium'),'TD-4153':('Two things the project keeps up give little back: old screenshots and a long notice of rule changes','Medium'),'TD-3956':('Nothing says which home a team and its entries belong to when two homes work one repo','High')}
PR={'TD-3595':'#6999','TD-3779':'#7009','TD-3963':'#7026','TD-3907':'#7023'}
SYN={'TD-3595','TD-3779','TD-3963','TD-3907','TD-3956'}
def frame(t,body):
    ti,p=T[t];return f'<div class="k you"><div class="stub">You</div><div class="in"><div class="top"><div class="txt"><div class="t">{e(ti)}</div><div class="st">shiftlead {t} <span class="p-{p}">{p}</span></div></div><div class="side"><div class="more"><span class="b">⋯</span></div></div></div>{body}</div></div>'
sh=lambda l:'Something else…' if l.startswith('Something else') else re.sub(r': <.*','…',l)
def old(c):
    a=c['ans'];b=''.join(f'<span class="b{" main" if i==0 else ""}">{e(sh(x[0]))}</span>' for i,x in enumerate(a))
    o=''.join((f'<p>{e(l)}</p>' if i==0 else f'<li>{e(l)}</li>') for i,l in enumerate(c['ctx']))
    return frame(c['id'],f'<div class="ask"><p class="qq">{e(c["q"])}</p><p class="why">{e(a[0][0])}: {e(a[0][1])}</p><div class="acts">{b}<span class="b">Start session</span></div></div><div class="ab"><h4>About the question <small>on the page behind Details</small></h4>{o}<p>Recommended: {e(c["rec"])}</p></div>')
def new(c):
    n=c['new'];a=c['ans']
    w=''.join(f'<li>{e(x)}</li>' for x in n['weigh'])
    note=f'<div class="sn"><span>Suggested note: “{e(n["note"])}”</span><span class="b">Use it</span></div>' if n.get('note') else ''
    rows=''.join(f'<span class="b{" main" if i==0 else ""}">{e(sh(x[0]))}</span><span>{e(x[1]) if not x[0].startswith("Something else") else "In your own words."}</span>' for i,x in enumerate(a))
    links=' · '.join(['How it got here']+(['Synopsis'] if c['id'] in SYN else [])+([PR[c['id']]] if c['id'] in PR else []))
    return frame(c['id'],f'<div class="ask"><p class="qq">{e(c["q"])}</p><div class="ex"><p>{e(n["is"])}</p><p>{e(n["decide"])}</p>{"<ul>"+w+"</ul>" if w else ""}<p><b>Recommended: {e(a[0][0])}.</b> {e(n["because"])}</p>{note}<p class="mu">If you wait: {e(n["wait"][0].lower()+n["wait"][1:] if not re.match(r"(Five|Nothing|Until|If|The)",n["wait"]) else n["wait"])}</p></div><div class="exp">{rows}</div><div class="acts"><span class="b">Add a note</span><span class="b">Tell me more</span><span class="lk">{links}</span></div></div>')
extra='''body{font-size:15px}#g{display:grid;grid-template-columns:1fr 1fr;gap:14px 20px;padding:18px;width:1640px;align-items:start}.k{margin:0;grid-template-columns:84px minmax(0,1fr)}h2{margin:0!important}.ab{margin-top:14px;padding-top:10px;border-top:1px solid var(--line);font-size:14px}.ab h4{margin:0 0 6px;font-size:14px}.ab small{font-weight:400;color:var(--muted)}.ab p{margin:0 0 6px}.ab li{margin:0 0 4px 18px}.ex{margin-top:8px}.ex p{margin:0 0 9px}.ex ul{margin:0 0 9px;padding-left:20px}.mu{color:var(--muted)}.b{display:inline-block;text-align:center}.exp{grid-template-columns:minmax(120px,max-content) minmax(0,1fr)}.sn{display:flex;gap:12px;align-items:center;justify-content:space-between;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 12px;margin:0 0 10px;font-size:14px}.sn .b{white-space:nowrap;flex:none;min-width:max-content}.exp .b{color:var(--fg)}.exp .b.main{color:var(--prifg)}.lk{color:var(--link);font-size:14px;margin-left:auto}'''
G=[('1',['TD-3907','TD-3595']),('2',['TD-3779','TD-3963']),('3',['TD-3633','TD-4153']),('4',['TD-3956'])]
with sync_playwright() as p:
    b=p.chromium.launch();
    for n,ids in G:
        h='<div id="g"><h2>Today</h2><h2>Proposed</h2>'+''.join(old(cards[i])+new(cards[i]) for i in ids)+'</div>'
        pg=b.new_page(viewport={'width':1640,'height':900});pg.set_content(f'<html data-theme="dark"><style>{css}{extra}</style><body>{h}</body></html>')
        pg.locator('#g').screenshot(path=f'2026-12-26-td4162-cards-{n}.png');pg.close()
    pg=b.new_page(viewport={'width':400,'height':900});pg.set_content(f'<html data-theme="dark"><meta name=viewport content="width=device-width"><style>{css}{extra}#q{{padding:12px}}.k{{grid-template-columns:1fr!important}}.exp{{grid-template-columns:1fr!important}}</style><body><div id=q>{new(cards["TD-3907"])}</div></body></html>');pg.locator('#q').screenshot(path='phone.png')
