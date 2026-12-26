"""Versioned edit decisions. A candidate must never rewire downstream generation."""
from copy import deepcopy
from core import PLAN, child, read, write, sign, parse, status, check, current, leaf, stamp, store
from director import ancestors, link
from backends import needs


def save_plan(p,before,after):
    parse(p,after)
    filename=child(p,PLAN)
    check(read(filename)==before,'方案已改变，请重新核对')
    snapshot=child(p,'01_创作方案','history',sign(before)+'.json')
    if not snapshot.exists():write(snapshot,before)
    check(read(snapshot)==before,'方案历史有变动')
    write(filename,after)
    return str(snapshot)


def alternate(p,m,base,key,changes,pin_edges=False):
    leaf(key)
    before=read(child(p,PLAN))
    plan,ids=parse(p,before)
    check(base in ids and base in plan['deliver'],'请指定正在使用的交付项')
    check(key.casefold() not in {k.casefold() for k in [*ids,*m['takes']]},'候选名称已存在')
    patch=read(changes)
    check(isinstance(patch,dict) and not {'type','id','gate','seconds'}.intersection(patch),
          '用 JSON 对象提供变化项，保留类型、审核门槛和时长')
    after=deepcopy(before)
    source=next(s for s in before['steps'] if s['id']==base)
    take=deepcopy(source)
    for k,v in patch.items():
        if v is None:take.pop(k,None)
        else:take[k]=v
    take['id']=key
    if pin_edges:
        check(source['type']=='video' and plan['deliver'].count(base)==1,'需选择时间线上唯一的视频镜头')
        check('assets' not in patch and 'mode' not in patch and not ids[base].get('assets',{}).get('ref1'),
              '锁定边界不能另传素材、改模式或混用主体参考')
        check(status(p,m)[2][base]=='done' and not needs(m,ids[base]),'锁定边界需要已检查的有效原镜头')
        # Preserve real links if originally supplied by the neighbour. For the
        # opposite dependency use the same physical image the neighbour saw.
        edit=plan['deliver']
        i=edit.index(base)
        assets=take.setdefault('assets',{})
        for role,neighbour,other in [('first',i-1,'last'),('last',i+1,'first')]:
            ref='@'+base+'.'+role
            if 0<=neighbour<len(edit):
                neighbour_id=edit[neighbour]
                bound=ids[base].get('assets',{}).get(role)
                adjacent=ids[neighbour_id].get('assets',{}).get(other)
                if bound and (bound=='@'+neighbour_id+'.'+other or bound==adjacent):
                    continue
            assets[role]=ref
        take['mode']='pair'
    after['steps'].append(take)
    if base in after.get('direction',{}):
        after['direction'][key]=deepcopy(after['direction'][base])
    groups=after.setdefault('alternates',{})
    groups[key]=groups.get(base,base)
    _,updated=parse(p,after)
    recipe=lambda s:{k:v for k,v in s.items() if k not in ('id','note','gate')}
    check(recipe(updated[key])!=recipe(ids[base]),'配方相同，无需重拍')
    snapshot=save_plan(p,before,after)
    return dict(candidate=key,unchanged_edit=plan['deliver'],snapshot=snapshot,
                next='先核对新配方，再用 run --only '+key+' 单独制作，审看后再决定是否选用')


def choose(p,m,old,new,note,cut=False):
    check(note.strip(),'需记录选用原因')
    before=read(child(p,PLAN))
    plan,ids,st=status(p,m)
    groups=plan.get('alternates',{})
    edit=plan['deliver']
    check(old in ids and new in ids and old!=new and groups.get(old,old)==groups.get(new,new),'请在同一组内选版本')
    check(edit.count(old)==1 and new not in edit,'原镜头须在时间线上唯一，候选尚未入剪')
    for k in ancestors(ids,[new]):
        check(st[k]=='done' and not needs(m,ids[k]),'候选或上游尚未完成所需审核 '+k)
    after=deepcopy(before)
    i=edit.index(old)
    newedit=after['deliver']
    newedit[i]=new
    edges=[]
    if ids[new]['type']=='video':
        for index in (i-1,i):
            if not 0<=index<len(edit)-1:continue
            a,b=newedit[index:index+2]
            previous=link(ids[edit[index]],ids[edit[index+1]])
            now=link(ids[a],ids[b])
            if previous!='cut' and now=='cut':
                check(cut,f'{a} → {b} 失去原有接帧，先核对接缝，再用 --cut 明确保留邻镜')
                after.setdefault('direction',{}).setdefault(b,{}).update(link='cut',reason=note)
            edges.append(dict(pair=[a,b],before=previous,after=now))
    check(parse(p,before)[0]==plan,'所选方案已经改变')
    snapshot=save_plan(p,before,after)
    m['notes'].append(dict(at=stamp(),old=old,new=new,version=current(m,new)['version'],
                           note=note,snapshot=snapshot,cuts=edges))
    store(p,m)
    return dict(deliver=newedit,inspect=edges,snapshot=snapshot,check_mix=bool(plan.get('post',{}).get('tracks')))
