import re,yaml,json,os
R=os.environ['ROOT'];A=R+'/docs/user_attention/archive/2026-12/2026-12-25-'
src={'TD-3595':A+'19ca2cbc','TD-3633':A+'40eb8040','TD-3779':A+'7d4a88de','TD-3963':A+'47e65b99','TD-3907':A+'e716d36d','TD-4153':A+'70437454','TD-3956':R+'/docs/user_attention/2026-12-25-cf5fa7a9'}
new=yaml.safe_load(open('new.yaml'));cards=[];o='';n=''
for i,(t,f) in enumerate(src.items(),1):
    x=open(f+'.md').read()
    q=re.search(r'^## (.*)',x,re.M)[1];ans=[a.replace(' (default)','').split(' — ',1) for a in re.search(r'\*\*Answers:\*\* (.*)',x)[1].split(' | ')]
    ctx=re.search(r'^- \*\*Context:\*\* (.*?)(?=^- \*\*Question)',x,re.M|re.S)[1]
    ctx=[l.strip().lstrip('- ') for l in ctx.splitlines() if l.strip() and 'In full:' not in l and 'Pull request #' not in l]
    rec=re.search(r'\*\*Recommended:\*\* (.*)',x)[1]
    e=new[t];e['words']=sum(len(str(v).split()) for k,v in e.items() if k!='weigh')+sum(len(w.split()) for w in e['weigh'])
    print(t,'new',e['words'],'old ctx',sum(len(l.split()) for l in ctx))
    cards.append(dict(id=t,q=q,ans=ans,ctx=ctx,rec=rec,new=e))
    A_='\n'.join(f'- {a[0]}: {a[1]}' for a in ans)
    o+=f'# Card {i}\n{q}\n\nAnswers:\n{A_}\n\nContext:\n'+'\n'.join('- '+l for l in ctx)+f'\n\nRecommended: {rec}\n\n'
    n+=f'# Card {i}\n{q}\n\n{e["is"]}\n\n{e["decide"]}\n'+''.join(f'- {w}\n' for w in e['weigh'])+f'\nRecommended: {ans[0][0]}'+(f', with the note "{e["note"]}"' if e.get('note') else '')+f'. {e["because"]}\n\nIf you wait: {e["wait"]}\n\nAnswers:\n{A_}\n\n'
json.dump(cards,open('cards.json','w'));os.makedirs('a',exist_ok=True);os.makedirs('b',exist_ok=True)
open('a/cards.md','w').write(o);open('b/cards.md','w').write(n)
