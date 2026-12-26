"""Offline prompt expansion, shot continuity and risk-first production planning."""
from copy import deepcopy
import re
from core import check, dep, sources, current, leaf

TOKEN = re.compile(r"\[\[([\w-]+)\]\]")
CONTACT = re.compile(r'击中|爪击|碰撞|撞上|撞角|踢靶|击打|抓住|交接|缠绕|拥抱|递给|触碰|挥拳|'
                     r'\b(?:slaps?|collid\w*|slam\w*|grabs?|strik\w*|punch\w*|swipe\w*|'
                     r'kick\w*|clash\w*|impacts?|collisions?|hands? over|embrace\w*)\b', re.I)
CHASE = re.compile(r'追逐|追赶|追猎|追上|追捕|\b(?:chas(?:e|es|ing)|pursu\w*|gallop\w*)\b', re.I)
MOTION = re.compile(r'环绕|跟拍|跟随|快速推进|手持|甩镜|推近|急拉|拉远|'
                    r'\b(?:track(?:ing)?|orbit\w*|handheld|whip.pan|push(?:es)? in|pulls? back|crane)\b',re.I)
COUNT = re.compile(r'九尾|九条|四旋翼|逐一|一一对应|精确数量|'
                   r'\b(?:nine|four|six|eight|twelve|each of the|exactly \d+)\b',re.I)
LIGHT = re.compile(r'亮起|点亮|熄灭|亮灯|\b(?:switch\w* on|lights? up|turns? on|illuminat\w*|glows?)\b',re.I)


def expand(raw):
    """Resolve explicit bilingual phrases and reference slots in memory, never rewrite the plan."""
    plan=deepcopy(raw)
    anchors=plan.get('anchors',{})
    check(isinstance(anchors,dict),'anchors 需要按名称列出设定')
    for name,fields in anchors.items():
        leaf(name)
        check(isinstance(fields,dict) and fields and set(fields)<={'image','video','source'},'设定字段错误 '+name)
        check(all(isinstance(v,str) and v.strip() and '[[' not in v for v in fields.values()),'设定不能为空或嵌套 '+name)

    def fill(value,kind):
        if not isinstance(value,str) or '[[' not in value:return value
        if kind=='source':check(TOKEN.fullmatch(value),'素材设定必须占用完整的一个输入槽')
        def lookup(match):
            key=match[1]
            check(kind in anchors.get(key,{}),f'设定 {key} 缺少 {kind}')
            return anchors[key][kind]
        resolved=TOKEN.sub(lookup,value)
        check('[[' not in resolved,'设定占位符格式错误')
        return resolved

    for s in plan['steps']:
        for field in ('prompt','shot','subject','subject2'):
            if field in s:s[field]=fill(s[field],s['type'])
        if 'refs' in s:s['refs']=[fill(x,'source') for x in s['refs']]
        if 'assets' in s:s['assets']={k:fill(x,'source') for k,x in s['assets'].items()}
        for g in s.get('guides',[]):g['image']=fill(g['image'],'source')
    return plan


def ancestors(ids,keys):
    required=set(keys)
    for k,s in reversed(list(ids.items())):
        if k in required:required.update(dep(x) for x in sources(s) if dep(x))
    return [k for k in ids if k in required]


def active(plan,ids):
    # Independent concept art remains part of normal runs. Only unselected alternatives are parked.
    groups=plan.get('alternates',{})
    if not groups:return list(ids)
    return ancestors(ids,set(plan['deliver']) | (set(ids)-set(groups)-set(groups.values())))


def link(left,right):
    a=left.get('assets',{}).get('last')
    b=right.get('assets',{}).get('first')
    if b=='@'+left['id']+'.last':return 'tail'
    if a=='@'+right['id']+'.first':return 'reverse'
    if a and a==b:return 'shared'
    return 'cut'


def validate(plan,ids):
    groups=plan.get('alternates',{})
    check(isinstance(groups,dict),'alternates 须为候选映射')
    for k,root in groups.items():
        check(k in ids and root in ids and root not in groups and ids[k]['type']==ids[root]['type'],'候选分组错误 '+k)
        check(ids[k].get('seconds')==ids[root].get('seconds'),'候选替换须保持同样时长')
    direction=plan.get('direction',{})
    check(isinstance(direction,dict),'direction 需要按镜头名填写')
    for k,d in direction.items():
        check(k in ids and isinstance(d,dict),'导演记录缺少对应步骤 '+k)
        check(not set(d)-{'scene','framing','move','in','out','link','priority','reason','watch','contact_frame','contact_count'},'未知导演字段 '+k)
        for side in ['in','out']:
            obj=d.get(side,{})
            check(isinstance(obj,dict) and all(isinstance(v,str) and v.strip() for v in obj.values()),'入出状态请填写键与文字 '+k)
        for name in ('scene','framing','move','reason','watch'):
            check(name not in d or isinstance(d[name],str),'导演字段须为文字 '+k)
        check(d.get('link','auto') in ('auto','continue','match','cut'),'未知切镜方式 '+k)
        check(type(d.get('priority',False)) is bool,'priority 需要布尔值')
        f=d.get('contact_frame')
        if 'contact_frame' in d:
            check(ids[k]['type']=='video' and type(f) is int and 0<=f<int(ids[k]['seconds']*24+.5),'接触帧越界 '+k)
        if 'contact_count' in d:
            n=d['contact_count']
            check(ids[k]['type']=='video' and type(n) is int and 0<=n<=int(ids[k]['seconds']*24+.5)
                  and (n or f is None),'接触次数无效或与计划帧冲突 '+k)
    if plan['deliver'] and ids[plan['deliver'][0]]['type']=='video':
        for a,b in zip(plan['deliver'],plan['deliver'][1:]):
            left,right=direction.get(a,{}),direction.get(b,{})
            if right.get('link')!='continue':continue
            check(link(ids[a],ids[b])!='cut',f'{a} → {b} 声明连续却无共用帧，请接真实帧或明确切镜')
            conflicts=state_diff(left,right)
            check(not conflicts,f'{a} → {b} 连续状态冲突 {conflicts}，补动作或改成明确切镜')


def state_diff(left,right):
    a,b=left.get('out',{}),right.get('in',{})
    return {key:[a[key],b[key]] for key in sorted(a.keys() & b.keys()) if a[key]!=b[key]}


def contact_report(direction, take):
    """Only explicit observations of this take. No annotation means unknown, not zero."""
    observed=next((r['contacts'] for r in reversed((take or {}).get('reviews',[])) if 'contacts' in r),None)
    if observed is None:return None
    result=dict(frames=observed,count=len(observed))
    if 'contact_count' in direction:
        result['expected']=direction['contact_count']
        result['count_matches']=len(observed)==result['expected']
    if observed and 'contact_frame' in direction:
        result['first_delta']=observed[0]-direction['contact_frame']
    return result


def assess(s,d,depth):
    txt=' '.join(str(s.get(x,'')) for x in ('shot','prompt','note'))+' '+d.get('move','')
    reasons=[]
    def flag(weight,why,review):
        reasons.append((weight,why,review))
    if 'contact_frame' in d or d.get('contact_count') or CONTACT.search(txt):
        flag(4,'近身接触或物体交互','先核对分离、接触、受力后姿势和声效时刻')
    if COUNT.search(txt):flag(2,'数量或重复结构','在无遮挡帧核对数量，遮挡重现后再数')
    if s['type']=='video':
        if 'motion' in s.get('assets',{}):
            flag(4,'动作视频参考','静音对照示范和成图，逐帧核对动作次数、支撑脚、节奏与回位')
        if CHASE.search(txt):
            flag(4,'追逐或疾跑','对比起止间距与前后顺序，检查腾空、蹬地、滑步和肢体粘连')
        if MOTION.search(txt):flag(2,'移动机位','检查出画、遮挡和左右方向')
        if LIGHT.search(txt):flag(2,'光源变化','核对先后顺序及光源位置')
        if s.get('guides') or 'mid' in s.get('assets',{}):flag(2,'中间引导','检查引导点两侧是否突变')
        if depth>=3:flag(2,'连续多镜接力','与母图核对身份和比例，必要时重新构图')
        if s['seconds']>=10:flag(1,'长镜头','另看中后段漂移')
    else:
        if s.get('mask'):flag(2,'局部编辑','核对蒙版之外的像素及透明度')
        if len(s.get('refs',[]))>1:flag(2,'多图合成','核对主图画幅和其余参考的用途')
    return dict(score=sum(x[0] for x in reasons),why=[x[1] for x in reasons],
                watch=([d['watch']] if d.get('watch') else [])+[x[2] for x in reasons])


def describe(plan,ids,st,m):
    director=plan.get('direction',{})
    order=active(plan,ids)
    edits=plan['deliver']
    timeline=[];warnings=[];depths={};cursor=0;prev=None
    # Follow the production DAG, not playback order. A reverse-anchored
    # prologue depends on the action shot; it cannot make that shot drift.
    for name,step in ids.items():
        if step['type']=='video':
            bases=[dep(ref) for role,ref in step.get('assets',{}).items()
                   if role in ('first','last') and dep(ref) in depths]
            depths[name]=1+max((depths[x] for x in bases),default=0)
    for k in edits:
        s=ids[k]
        if s['type']!='video':continue
        d=director.get(k,{})
        how=link(ids[prev],s) if prev else 'open'
        depth=depths[k]
        if prev:
            a=director.get(prev,{})
            diff=state_diff(a,d)
            if diff and d.get('link')!='cut':warnings.append(dict(pair=[prev,k],state_changes=diff,reason=d.get('reason','请确认是否漏拍动作')))
            if a.get('scene') and d.get('scene') and a['scene']!=d['scene'] and how in ('tail','reverse'):
                warnings.append(dict(pair=[prev,k],reason='换场仍继承相邻帧，检查是否需要新机位'))
            if how=='cut' and d.get('link','auto')=='auto':
                warnings.append(dict(pair=[prev,k],reason='无共用帧，确认切镜动机及动作方向'))
        n=int(s['seconds']*24+.5)
        row=dict(id=k,start=cursor,end_exclusive=cursor+n,chain=depth,connection=how,
                 guide_frames=[cursor+x['frame'] for x in s.get('guides',[])])
        if 'contact_frame' in d:row['contact_frame']=cursor+d['contact_frame']
        if st.get(k)=='done':
            observed=contact_report(d,current(m,k))
            if observed is not None:
                row['observed_contacts']=dict(observed,timeline_frames=[cursor+f for f in observed['frames']])
                if observed.get('count_matches') is False:
                    warnings.append(dict(id=k,start=cursor,reason=f"计划接触 {observed['expected']} 次，实看 {observed['count']} 次，请核对动作"))
        if d:row['direction']=d
        timeline.append(row);cursor+=n;prev=k

    ranked=[]
    for k in order:
        s=ids[k];d=director.get(k,{})
        r=assess(s,d,depths.get(k,1))
        ranked.append(dict(id=k,priority=d.get('priority',False),**r))
    # Prefer delivered shots to their stills. Their prerequisites stay in path order.
    ranked.sort(key=lambda r:(not r['priority'],r['id'] not in edits,-r['score']))
    return dict(timeline=timeline,warnings=warnings,risks=ranked,
                pilot=pilot_path(ids,ranked,st,m),inactive=[k for k in ids if k not in order])


def pilot_path(ids,ranked,st,m):
    """Find the smallest prerequisite path. Never auto-approve or replace an input."""
    def gated(k):return m['mode']=='step' or ids[k].get('gate')
    def reviewed(k):
        r=current(m,k)
        return st[k]=='done' and r.get('review') in (['accepted'] if gated(k) else ['checked','accepted'])
    todo=[r for r in ranked if not reviewed(r['id'])]
    if not todo:return None
    focus=todo[0]['id']
    path=ancestors(ids,[focus])
    active_keys={r['id'] for r in ranked}
    for k in ids:
        if k not in active_keys:continue
        if k==focus:break
        if gated(k) and not reviewed(k):
            if k not in path:path=ancestors(ids,[k])
            break
    k=next(x for x in path if not reviewed(x))
    if st[k]=='done':action='wait_for_user' if gated(k) else 'inspect'
    elif st[k] in ('running','preparing','submitting'):action='resume'
    elif st[k] in ('new','stale'):action='run'
    else:action='fix'
    return dict(target=focus,path=path,next=k,action=action)
