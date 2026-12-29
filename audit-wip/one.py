import json,os,subprocess,sys
S=os.environ['SHIFTLEAD_SCRATCH']; os.chdir(S+'/copies/mut')
c={(o['p'],o['l']):o for o in json.load(open(S+'/cands.json'))}
PY=sys.argv[1]
def run(p,l,ts):
    o=c[(p,l)]; L=open(p,'rb').read().split(b'\n'); orig=b'\n'.join(L); a,b=o['l']-1,o['el']-1
    L[a:b+1]=[L[a][:o['c']]+b'False'+L[b][o['ec']:]]; open(p,'wb').write(b'\n'.join(L))
    try: cp=subprocess.run(['timeout','500',PY,'-m','pytest','-x','-q','-n','3','-p','no:cacheprovider']+['tests/test_%s.py'%t for t in ts],env=dict(os.environ,PYTHONPATH=os.getcwd()+'/src'),capture_output=True,text=True)
    finally: open(p,'wb').write(orig)
    print(p,l,cp.returncode,cp.stdout.strip().split('\n')[-1][-100:],[x for x in cp.stdout.split('\n') if x.startswith('FAILED')][:2],flush=True)
run('src/sessionorc/agent_tick.py',8355,['friction'])
run('src/sessionorc/agent_promote.py',118,['promote','one_home_promotes','two_homes','agent_homes'])
run('src/sessionorc/agent_promote.py',155,['promote','one_home_promotes','two_homes','agent_homes','ui_promote'])
run('src/sessionorc/agent.py',6195,['claims_across_homes'])
