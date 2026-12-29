import json,os,sys
S=os.environ['SHIFTLEAD_SCRATCH']; exec(open(S+'/data.py').read())
d=json.load(open('/home/kmaster/.shiftlead/audits/ao-grind/tests-audit/coverage.json'))
cov={}
files=[]
for k,(t,w,p,F) in E.items():
    fs={f[0] for f in F}; files+=list(fs)
    print(k,len(F),len(fs))
    for path,r,what,c in F:
        a,_,b=r.partition('-'); s=set(range(int(a),int(b or a)+1)); cov.setdefault(path,set()).update(s)
        extra=s-set(d['uncovered'][path])
        if extra: print('  extra',path,r,extra)
for p,v in d['uncovered'].items():
    if set(v)-cov.get(p,set()): print('MISSING',p,set(v)-cov.get(p,set()))
import collections
print([f for f,n in collections.Counter(files).items() if n>1])
