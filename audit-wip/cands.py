import ast,json,subprocess,re,collections
base='ac85db97843a1c041994644c861d7a7f8b29718c'; frm='0afc46309b7abd29bb252a9270ccd7eefffac09a'
d=json.load(open('/home/kmaster/.shiftlead/audits/ao-grind/tests-audit/coverage.json'))
diff=subprocess.check_output(['git','diff','-U0',frm,base,'--','src/*.py'],text=True)
added=collections.defaultdict(set);f=None
for l in diff.split('\n'):
    if l.startswith('+++ '): f=l[6:]
    m=re.match(r'@@ .* \+(\d+)(?:,(\d+))? @@',l)
    if m and f:
        a=int(m.group(1));n=int(m.group(2) or 1); added[f].update(range(a,a+n))
out=[]
for p,ls in added.items():
    if 'vendor' in p or 'ledgerboard/' in p or p.endswith('agent_cadence.py'): continue
    try: src=subprocess.check_output(['git','show',f'{base}:{p}'],text=True)
    except Exception: continue
    tree=ast.parse(src)
    funcs=[n for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]
    unc=set(d['uncovered'].get(p,[]))
    for n in ast.walk(tree):
        if not isinstance(n,ast.If): continue
        t=n.test
        if not set(range(t.lineno,t.end_lineno+1))&ls: continue
        body0=n.body[0]
        if body0.lineno in unc: continue
        early=isinstance(body0,(ast.Return,ast.Raise,ast.Continue,ast.Break)) or (isinstance(n.body[-1],(ast.Return,ast.Raise,ast.Continue)))
        fn=min((x for x in funcs if x.lineno<=n.lineno<=x.end_lineno),key=lambda x:x.end_lineno-x.lineno,default=None)
        out.append(dict(p=p,l=t.lineno,c=t.col_offset,el=t.end_lineno,ec=t.end_col_offset,fn=fn.name if fn else '',early=early,src=ast.get_source_segment(src,t).replace('\n',' ')[:120]))
json.dump(out,open(__import__('os').environ['SHIFTLEAD_SCRATCH']+'/cands.json','w'))
print(len(out),sum(o['early'] for o in out))
c=collections.Counter(o['p'] for o in out if o['early']);print(c)
