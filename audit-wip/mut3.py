import json,os,re,subprocess,glob,time,sys
S=os.environ['SHIFTLEAD_SCRATCH']; C=S+'/copies/mut'
os.chdir(C)
cands=[o for o in json.load(open(S+'/cands.json')) if o['early']]
def trivial(s): return bool(re.fullmatch(r'(not isinstance\(.*\))|([\w\.\[\]\'"]+ is None)|([\w\.]+ is None or not isinstance\(.*\))',s))
cands=[o for o in cands if not trivial(o['src'])]
M={'homes':'homes two_homes claims_across_homes agent_homes one_home_promotes home_sweep',
'stage_audit_filing':'stage_audit_filing audit_add stage_audit_end audit_list','stage_audit_add':'audit_add stage_audit_filing stage_job_merge stage_end',
'findings':'findings stage_end audit_add','statebranch':'homes two_homes stagerecord claims_across_homes','friction':'friction',
'flow_added':'flow_added flow3 repo_flow','flow3':'flow3 flow_added stage_audit','stagerecord':'stagerecord two_homes stage_job',
'agent_homes':'agent_homes claims_across_homes two_homes','entryid':'entryid entryid_screens','queuereader':'queue_reader',
'promote':'promote one_home_promotes ui_promote promote_green','agent_promote':'promote one_home_promotes ui_promote',
'agent_friction':'friction','agent_tick':''}
allt={os.path.basename(f):open(f).read() for f in glob.glob('tests/test_*.py')}
M.update({'stage_audit_filing':'stage_audit_filing audit_add stage_audit_end audit_list','stage_end':'stage_end audit_add','stage_tick':'stage_tick two_homes','stage_job_tick':'stage_job_tick two_homes','render':'entryid_screens ui_queue_cards','entryid':'entryid entryid_screens entryid_one_place'})
def tests_for(o):
    stem=os.path.basename(o['p'])[:-3]
    if stem=='__init__': stem=o['p'].split('/')[-2]
    got=[f'test_{x}.py' for x in M.get(stem,stem).split() if f'test_{x}.py' in allt]
    if not got or stem in ('agent_tick','app'):
        got+=sorted((n for n,t in allt.items() if o['fn'] and re.search(r'\b'+o['fn']+r'\b',t)),key=lambda n:-len(re.findall(r'\b'+o['fn']+r'\b',allt[n])))[:5]
    return sorted({'tests/'+g for g in got if 'browser' not in g})
done={(r['p'],r['l']) for r in map(json.loads,open(S+'/mut.jsonl'))}
res=S+'/mut3.jsonl'
if os.path.exists(res):
    for l in open(res): r=json.loads(l); done.add((r['p'],r['l']))
PRI=['findings.py', 'homes.py', 'stage_audit_filing.py', 'stage_audit_add.py', 'statebranch.py', 'stagerecord.py', 'friction.py', 'flow_added.py', 'flow3.py', 'stage_end.py', 'stage_audit_pass.py', 'stage_job_merge.py', 'stage_job_tick.py', 'stage_tick.py', 'promote.py']
end=time.time()+3500
for i,o in enumerate(sorted(cands,key=lambda o:(PRI.index(os.path.basename(o['p'])) if os.path.basename(o['p']) in PRI else 99,o['p'],o['l']))):
    if (o['p'],o['l']) in done: continue
    if time.time()>end: break
    ts=tests_for(o)
    if not ts: r=dict(o,result='no-tests')
    else:
        L=open(o['p'],'rb').read().split(b'\n')
        orig=b'\n'.join(L)
        a,b=o['l']-1,o['el']-1
        new=L[a][:o['c']]+b'False'+L[b][o['ec']:]
        L[a:b+1]=[new]
        open(o['p'],'wb').write(b'\n'.join(L))
        t0=time.time()
        try:
            cp=subprocess.run(['timeout','600','/home/kmaster/shiftlead/.claude/worktrees/audit-ao-grind-tests-audit/.venv/bin/python','-m','pytest','-x','-q','-n','3','-p','no:cacheprovider',*ts],env=dict(os.environ,PYTHONPATH=C+'/src'),capture_output=True,text=True)
        finally:
            open(o['p'],'wb').write(orig)
        tail=cp.stdout.strip().split('\n')[-1] if cp.stdout.strip() else cp.stderr[-300:]
        r=dict(o,result={0:'SURVIVED',1:'killed'}.get(cp.returncode,f'rc{cp.returncode}'),tail=tail,tests=ts,secs=int(time.time()-t0))
    open(res,'a').write(json.dumps(r)+'\n')
    time.sleep(6)
print('done',len(cands))
