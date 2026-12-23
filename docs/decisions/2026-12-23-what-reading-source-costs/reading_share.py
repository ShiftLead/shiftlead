import json,re,sys,glob,os,time,collections
P=re.compile(r'(?:\.\.?/|/home/kmaster/shiftlead/(?:\.claude/worktrees/[^/ ]+/)?)?((?:src|tests)/[\w./-]+?\.(?:py|js|html|css))\b')
LP=re.compile(r'^(?:\./)?((?:src|tests)/[\w./-]+?\.(?:py|js|html|css))[:\-]\d+[:\-]')
VENDORED=('src/shiftlead/ui/static/vendor/','src/sessionorc/ledgerboard/','src/sessionorc/agent_cadence.py')
def largest(n):  # the n largest source files of the checkout this script is in, with their lines
    root=os.path.abspath(os.path.join(os.path.dirname(__file__),'../../..')); out=[]
    for d,_,fs in os.walk(os.path.join(root,'src')):
        for f in fs:
            k=os.path.relpath(os.path.join(d,f),root)
            if f.endswith(('.py','.js','.html','.css')) and not k.startswith(VENDORED):
                with open(os.path.join(root,k),'rb') as h: out.append((sum(1 for _ in h),k))
    return sorted(out,reverse=True)[:n]
def role(d):
    m=re.search(r'worktrees-(build|review|design|first-read|second-read|fact-check|protected-read|audit)',d)
    return m and m.group(1)
def text(c):
    if isinstance(c,str): return c
    return ''.join(x.get('text','') for x in c if isinstance(x,dict)) if isinstance(c,list) else ''
def scan(f):
    calls={}; msgs={}; order=[]; adds=[]  # adds: (index of api calls so far, file->chars)
    allres=0
    for line in open(f,errors='replace'):
        try:o=json.loads(line)
        except Exception: continue
        m=o.get('message') or {}
        if o.get('type')=='system' and o.get('subtype')=='compact_boundary': adds.append(('compact',len(order)))
        if o.get('type')=='assistant':
            u=m.get('usage'); i=m.get('id')
            if u and i:
                if i not in msgs: order.append(i)
                msgs[i]=(u.get('input_tokens',0)+0,u.get('cache_read_input_tokens',0),u.get('cache_creation_input_tokens',0),u.get('output_tokens',0))
            for c in m.get('content') or []:
                if isinstance(c,dict) and c.get('type')=='tool_use': calls[c['id']]=(c['name'],c.get('input') or {})
        elif o.get('type')=='user' and isinstance(m.get('content'),list):
            for c in m['content']:
                if not(isinstance(c,dict) and c.get('type')=='tool_result'): continue
                t=text(c.get('content')); allres+=len(t)
                n,i=calls.get(c.get('tool_use_id'),('',{}))
                by=collections.Counter()
                if n=='Read':
                    g=P.search(i.get('file_path','') if i.get('file_path','').startswith('/') else '')
                    if g: by[g.group(1)]+=len(t)
                elif n=='Bash':
                    cmd=i.get('command','')
                    if re.search(r'\b(cat|sed|head|tail|grep|rg|awk|git show|nl|python3?)\b',cmd):
                        rest=0
                        for l in t.splitlines(True):
                            g=LP.match(l)
                            if g: by[g.group(1)]+=len(l)
                            else: rest+=len(l)
                        fs=sorted({x for x in P.findall(cmd)})
                        if fs and not re.search(r'\b(pytest|ruff|precheck)\b',cmd) and re.search(r'\b(cat|sed -n|head|tail|git show|nl|grep|rg|awk)\b',cmd):
                            for x in fs: by[x]+=rest/len(fs)
                if by: adds.append((len(order),by))
    n=len(order)
    tot=[sum(msgs[i][k] for i in order) for k in range(4)]
    comp=sorted(a[1] for a in adds if a[0]=='compact')
    first=collections.Counter(); carried=collections.Counter()
    for a in adds:
        if a[0]=='compact': continue
        at,by=a; end=next((c for c in comp if c>=at),n)
        for k,v in by.items():
            first[k]+=v/4; carried[k]+=v/4*max(0,end-at)
    return n,tot,allres/4,first,carried

from concurrent.futures import ProcessPoolExecutor
def job(a):
    try: return a[0],scan(a[1])
    except Exception as e: return a[0],None
if __name__=='__main__':
    now=time.time(); js=[]
    for r in ['/home/kmaster/.claude/projects']+glob.glob('/home/kmaster/.config/*/projects'):
        for d in os.listdir(r):
            ro=role(d)
            if 'shiftlead' not in d or not ro: continue
            for f in glob.glob(f'{r}/{d}/*.jsonl')+glob.glob(f'{r}/{d}/*/subagents/*.jsonl'):
                if now-os.path.getmtime(f)<=14*86400: js.append((ro,f))
    W=(1,.1,2,5)
    A=collections.defaultdict(lambda:[0,0.0,0.0,0.0,0.0,0.0,0.0])
    F=collections.Counter()
    with ProcessPoolExecutor(4) as ex:
        for ro,x in ex.map(job,js,chunksize=20):
            if not x or x[0]<3: continue
            n,t,ar,fi,ca=x
            cost=sum(a*b for a,b in zip(t,W))
            F.update({a:b for a,b in ca.items() if a.startswith('src/')})
            s1=sum(b for a,b in fi.items() if a.startswith('src/')); s2=sum(b for a,b in ca.items() if a.startswith('src/'))
            s3=sum(b for a,b in ca.items() if a.startswith('tests/'))
            for k in (ro,'ALL'):
                z=A[k]; z[0]+=1; z[1]+=cost; z[2]+=s1*2+s2*.1; z[3]+=t[3]*5; z[4]+=sum(t[:3]); z[5]+=s2; z[6]+=s3
    for k,z in sorted(A.items()): print(f'{k:15} n={z[0]} srccost={z[2]/z[1]:.1%} output share={z[3]/z[1]:.1%} src input share={z[5]/z[4]:.1%} tests input share={z[6]/z[4]:.1%}')
    src=sum(F.values()); inp=A['ALL'][4]
    print('\nfile, share of all source reading, share of all input')
    for k,v in F.most_common(15): print(f'{k:45} {v/src:6.1%} {v/inp:6.2%}')
    big=largest(5); v=sum(F[k] for _,k in big)
    print('\nthe five largest files:',', '.join(f'{k} ({n:,} lines)' for n,k in big))
    print(f'together {v/src:.1%} of all source reading, {v/inp:.2%} of all input')
