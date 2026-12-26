"""Read-only scope, time and resumption queries. Do not use these queries to submit jobs."""
from core import *

def discover(root):
    root=root.resolve()
    folders=[root] if (root/'project.json').is_file() and (root/PLAN).is_file() else []
    base=child(root,'影像作品') if root.name!='影像作品' else root
    if base.is_dir():folders.extend(x for x in base.iterdir() if x.is_dir() and (x/'project.json').is_file())
    results=[]
    for folder in folders:
        try:
            p=child(root,folder)
            m=state(p);s=summary(p,m)
            results.append(dict(title=m['title'],path=str(p),updated=m.get('updated',m['created']),
                                next_action=s['next_action'],last_export=(s['latest_delivery'] or {}).get('files')))
        except (ValueError,KeyError,OSError,TypeError) as e:results.append(dict(path=str(folder),problem=str(e)))
    return sorted(results,key=lambda d:d.get('updated',''),reverse=True)

def impact(p,key):
    plan,ids=parse(p)
    check(key in ids,'找不到该步骤')
    affected={key}
    for k,s in ids.items():
        if any(dep(x) in affected for x in sources(s)):affected.add(k)
    edit=plan['deliver']
    return dict(changed=key,downstream=[k for k in ids if k in affected and k!=key],
                unchanged=[k for k in ids if k not in affected],reassemble=any(k in affected for k in edit),
                check_cuts=[[a,b] for a,b in zip(edit,edit[1:]) if a in affected or b in affected],
                check_mix=bool(plan.get('post',{}).get('tracks') and affected.intersection(edit)))

def audit(p,m):
    _,ids,st=status(p,m)
    runs=[];times={'Qwen':0,'H3':0}
    for k,takes in m['takes'].items():
        for r in takes:
            folder=child(p,r['directory'])
            engine='H3' if 'record' in r or (folder/'recipe.json').is_file() else 'Qwen'
            secs=r.get('service_seconds')
            if (folder/'history.json').is_file() and secs is None:
                events=read(folder/'history.json')['status'].get('messages',[])
                ts=[x[1]['timestamp'] for x in events if 'timestamp' in x[1]]
                if len(ts)>1:secs=round((ts[-1]-ts[0])/1000,3)
            if secs is not None:times[engine]+=secs
            runs.append(dict(id=k,version=r['version'],backend=engine,submitted=bool(r.get('pid')),elapsed=r.get('elapsed'),
                             service_seconds=secs,status=r['status'],review=r.get('review'),current=k in ids and st[k]=='done' and r is takes[-1],
                             issue=r.get('error'),notes=[x['note'] for x in r.get('reviews',[])]))
    return dict(service_seconds={k:round(v,3) for k,v in times.items()},submitted=sum(x['submitted'] for x in runs),
                rejected=sum(x['review']=='rejected' for x in runs),failed=sum(x['status']=='failed' for x in runs),
                scope='按本作品后端有记录的执行时长累加，包含废弃和失败，未计入排队及人工检查',runs=runs)
