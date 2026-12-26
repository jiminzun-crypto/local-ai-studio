"""Project files, dependency resolution and immutable local takes. No GPU side effects on import."""
from pathlib import Path
from contextlib import contextmanager
import json,os,time,sys,hashlib,uuid,re,subprocess,shutil,msvcrt,datetime
ROOT=Path(__file__).resolve().parents[1]
H=ROOT/'H3Studio'
V=H/'v2'
Q=ROOT/'qwen2.1image'
D=Path('D:/qwen2.1image/ComfyUI_windows_portable')
C=D/'ComfyUI'
T=D/'workflows/Q21_Local'
DEST=Path('D:/Mini Max H3/output/H3StudioV2/仅限内部研究_待审核')
sys.path.insert(0,str(H))
import gpu_queue as gpu
import motion_input
VERSION=1
PLAN='01_创作方案/plan.json'
LABEL='仅限内部研究_待审核'
def check(v,msg):
    if not v: raise ValueError(msg)
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(p,data):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_name(p.name+'.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    tmp.replace(p)
def sha(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def sign(o):return hashlib.sha256(json.dumps(o,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def stamp():return datetime.datetime.now().astimezone().isoformat(timespec='seconds')
def tag():return time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]
def emit(o):print(json.dumps(o,ensure_ascii=False),flush=True)
def child(root,*parts):
    p=root.joinpath(*parts).resolve()
    check(p.is_relative_to(root.resolve()),'写入路径越界')
    return p
def leaf(k):
    check(isinstance(k,str) and re.fullmatch(r'[\w-]{1,58}',k) and not Path(k).is_reserved(),f'名称用中英文、数字、下划线或连字符，不能是保留名 {k}')
    return k
@contextmanager
def lock(p):
    with child(p,'.studio.lock').open('a+b') as f:
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise ValueError('该作品正在处理，先查 status，不要重复提交')
        try:yield
        finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
def init(p,brief,mode):
    check(brief.strip(),'需要作品说明')
    check(not p.exists() or (p.is_dir() and not any(p.iterdir())),'使用空的独立作品目录，不能覆盖现有项目')
    p.mkdir(parents=True,exist_ok=True)
    write(p/PLAN,dict(steps=[],deliver=[],ratio='16:9'))
    write(p/'project.json',dict(schema=VERSION,id=uuid.uuid4().hex,title=p.name,created=stamp(),brief=brief,mode=mode,takes={},deliveries=[],notes=[],retry_limit=2))
    return {'root':str(p),'plan':str(p/PLAN),'mode':mode}
def state(p):
    m=read(child(p,'project.json'))
    check(m.get('schema')==VERSION and re.fullmatch('[a-f0-9]{32}',m['id']) and m['mode'] in ['auto','director','step'],'工程信息不符')
    return m
def store(p,m):m['updated']=stamp();write(child(p,'project.json'),m)
def current(m,k):return m['takes'].get(k,[None])[-1]
def sources(s):
    if s['type']=='image':return s.get('refs',[])+([s['mask']] if s.get('mask') else [])
    return list(s.get('assets',{}).values())+[g['image'] for g in s.get('guides',[])]
def dep(x):return x[1:].split('.')[0] if x.startswith('@') else None
def source(p,m,x):
    if dep(x):
        r=current(m,dep(x));check(r and r['status']=='done','上游未完成 '+x)
        a=x.split('.')[1] if '.' in x else 'output'
        out=Path(r[a]);check(out.is_file() and sha(out)==r['hashes'][a],'素材已更改 '+x)
        return out
    return (p/x).resolve()
def post_files(post):
    return [x['file'] for x in post.get('tracks',[])]+([post['subtitles']] if post.get('subtitles') else [])
def validate_post(p,post):
    check(type(post)==dict and not set(post)-{'tracks','silent','original_gain','subtitles'},'未知后期参数')
    check(type(post.get('silent',False))==bool and not (post.get('silent') and post.get('tracks')),'无声版不能添加声音')
    check(0<=post.get('original_gain',1)<=4,'原声增益无效')
    for x in post.get('tracks',[]):
        check(not set(x)-{'file','gain','start'} and 0<=x.get('gain',1)<=4 and 0<=x.get('start',0)<86400,'音轨参数错误')
    for x in post_files(post):check((p/x).is_file(),'后期文件不存在 '+x)
    if 'subtitles' in post:check(Path(post['subtitles']).suffix.lower()=='.srt','字幕须为 UTF-8 SRT')
def video_mode(a):
    if 'ref1' in a:return 'ref'
    if 'first' in a:return 'pair' if 'last' in a else 'first'
    return 'last' if 'last' in a else 'text'
def parse(p,raw=None):
    from director import expand,validate
    plan=expand(read(child(p,PLAN)) if raw is None else raw)
    steps=plan['steps'];ids={}
    check(plan.get('ratio','16:9') in ['16:9','9:16','1:1','4:3','3:4'],'H3 画幅未支持，特殊画幅需另定同画幅裁切方案')
    for s in steps:
        k=leaf(s['id']);t=s['type']
        check(k.lower() not in [i.lower() for i in ids] and t in ['image','video'],'重复步骤或类型错误 '+k)
        check(type(s['seed'])==int and 0<=s['seed']<2**63,'seed 错误')
        if t=='image':
            check(not set(s)-set('id type seed prompt size refs mask feather gate note'.split()),'图片参数无效 '+k)
            check(s['prompt'].strip() and len(s.get('refs',[]))<=4,'图片提示或参考图数量错误')
            if s.get('mask'):check(len(s.get('refs',[]))==1,'蒙版需要一张参考图')
            if 'size' in s:
                check(not s.get('refs') and len(s['size'])==2 and all(type(i)==int and 256<=i<=2048 and i%32==0 for i in s['size']) and s['size'][0]*s['size'][1]<=2097152,'文生图尺寸不合法，编辑时用原图比例')
        else:
            check(not set(s)-set('id type seed shot sound music seconds mode subject subject2 mid_frame guides assets gate note prompt'.split()),'视频参数无效 '+k)
            check(3<=s['seconds']<=15 and (s.get('shot') or s.get('prompt')),'视频需要 3–15 秒和镜头描述')
            check(not ('prompt' in s and 'shot' in s),'使用完整提示或分栏提示之一')
            check(not set(s.get('assets',{}))-{'first','last','ref1','ref2','audio','mid','motion'},'未知视频输入')
            assets=s.get('assets',{})
            mode=video_mode(assets)
            if 'motion' in assets:
                check(mode=='ref' and s.get('mode','ref')=='ref' and assets.get('ref1'),
                      k+' 动作视频需要 ref 模式及 ref1 主体图')
                if 'prompt' in s:
                    check(all(tag in s['prompt'] for tag in ('<Video 1>','<Picture 1>')),
                          k+' 完整动作提示词需同时定义 <Picture 1> 和 <Video 1>')
                if 'ref2' in assets:check(s.get('subject2') or s.get('prompt'),k+' 请说明第二张主体图')
            check(s.get('mode',mode)==mode and ('ref2' not in assets or 'ref1' in assets),'视频输入和模式不符')
            check(mode!='ref' or (not {'first','last'}.intersection(assets) and (s.get('subject') or s.get('prompt'))),'参考模式需单独使用，写明主体')
            check(not s.get('guides') or not ('mid' in assets or 'mid_frame' in s),'不能混用 mid 和 guides')
            g=[x['frame'] for x in s.get('guides',[])]
            check(g==sorted(set(g)) and all(type(i)==int and 0<i<int(s['seconds']*24+.5)-1 for i in g),'引导序列无效')
        for a in sources(s):
            check(isinstance(a,str) and a,'素材路径为空')
            if dep(a):
                u=dep(a);check(u in ids,'依赖须列在前面 '+a)
                if t=='video' and a==assets.get('motion'):
                    check(ids[u]['type']=='video' and a=='@'+u+'.output' and sources(s).count(a)==1,
                          k+' 动作参考请使用上游视频 @镜头名.output')
                    check(int(ids[u]['seconds']*24+.5)>=int(s['seconds']*24+.5)-1,k+' 上游动作视频短于目标时长')
                    continue
                check(a in (['@'+u] if ids[u]['type']=='image' else ['@'+u+'.last','@'+u+'.first']),'请指定图片或视频帧 '+a)
            else:check((p/a).is_file(),'素材不存在 '+a)
        if t=='video' and 'motion' in assets and not dep(assets['motion']):
            motion_input.check_file(p/assets['motion'])
        ids[k]=s
    items=plan['deliver']
    if plan.get('post'):
        check(items and ids[items[0]]['type']=='video','后期参数只用于视频')
        validate_post(p,plan['post'])
    check(all(x in ids for x in items) and len({ids[x]['type'] for x in items})<=1,'交付列表需同类型且引用有效步骤')
    if items and ids[items[0]]['type']=='video':
        check(len(items)<=24,'当前合片批次最多 24 镜，请分卷')
        n=sum(int(ids[x]['seconds']*24+.5) for x in items)
        if 'seconds' in plan:check(n==int(plan['seconds']*24+.5),'视频总长度与目标不一致')
    validate(plan,ids)
    return plan,ids
def fingerprint(p,s,plan):
    return sign([s,plan.get('ratio') if s['type']=='video' else None,[(x,sha(p/x)) for x in sources(s) if not dep(x)]])
def status(p,m):
    plan,ids=parse(p);states={}
    for k,s in ids.items():
        r=current(m,k);deps=[dep(x) for x in sources(s) if dep(x)]
        if any(states[u]!='done' for u in deps):v='blocked'
        elif not r:v='new'
        elif r['signature']!=fingerprint(p,s,plan) or r['parents']!={u:current(m,u)['version'] for u in deps}:v='stale'
        elif r['status']=='done' and any(not Path(r[a]).is_file() or sha(r[a])!=d for a,d in r['hashes'].items()):v='damaged'
        elif r.get('review')=='rejected':v='rejected'
        else:v=r['status']
        states[k]=v
    return plan,ids,states
def motion_checks(p,m,ids,st,keys):
    reports={}
    for k in keys:
        s=ids[k]
        ref=s.get('assets',{}).get('motion')
        if not ref:continue
        if dep(ref) and st[dep(ref)]!='done':
            reports[k]=dict(wait_for=dep(ref))
        else:
            reports[k]=motion_input.inspect(source(p,m,ref),int(s['seconds']*24+.5))
    return reports

def summary(p,m,preflight=False):
    from director import describe,active
    plan,ids,st=status(p,m)
    order=active(plan,ids)
    todo=[ids[k] for k in order if st[k] in ('stale','new','blocked','rejected','failed')]
    imgs=sum(s['type']=='image' for s in todo);seconds=sum(float(s.get('seconds',0)) for s in todo)
    from statistics import median
    observed={'image':[],'video':[]}
    for versions in m['takes'].values():
        for r in versions:
            if r['status']=='done' and r.get('service_seconds'):
                t='video' if 'seconds' in r else 'image'
                observed[t].append(r['service_seconds']/r.get('seconds',1))
    rate={k:round(median(v),2) if v else default for k,v,default in [('image',observed['image'],23),('video',observed['video'],14)]}
    costs={x['id']:round(x.get('seconds',1)*rate[x['type']],1) for x in todo}
    a=sum(costs.values())
    routes={}
    for k,s in ids.items():
        if s['type']=='image':
            refs=len(s.get('refs',[]))
            mode='mask' if s.get('mask') else 'reference' if refs>1 else 'edit' if refs else 'create'
            routes[k]='Qwen 2.1 / '+mode
        else:
            mode=video_mode(s.get('assets',{}))
            routes[k]='H3 / '+mode+(' + motion' if 'motion' in s.get('assets',{}) else '')+(' + guides' if s.get('guides') else '')
    pending=[k for k in order if st[k]=='done' and current(m,k).get('review') not in (['accepted'] if m['mode']=='step' or ids[k].get('gate') else ['accepted','checked'])]
    unfinished=[k for k in order if st[k]!='done']
    if not ids:next_action='完善创作方案'
    elif pending:
        name=pending[0]
        wait=m['mode']=='step' or ids[name].get('gate')
        next_action=('等待用户审核 ' if wait else '检查成品 ')+name
    elif unfinished:next_action=st[unfinished[0]]+' '+unfinished[0]
    elif not plan['deliver']:next_action='选择交付步骤'
    elif m['deliveries']:
        from delivery import selected
        d=m['deliveries'][-1]
        if d['signature']!=selected(p,m)[3]:next_action='重新交付并核验'
        elif any(not Path(x).is_file() or sha(x)!=h for x,h in d['hashes'].items()):next_action='交付文件有变化，先核查'
        else:next_action='已有交付，查看用户反馈及各项审核记录'
    else:next_action='合成并检查交付'
    board=describe(plan,ids,st,m)
    risks={k:s.get('note','') for k,s in ids.items() if s.get('guides') or s.get('gate') or len(sources(s))>1}
    extra={}
    if preflight:
        motions=motion_checks(p,m,ids,st,order)
        if motions:extra['motion']=motions
    return dict(project=str(p),brief=m['brief'],mode=m['mode'],steps=st,routes=routes,next_action=next_action,pending_review=pending,risks=risks,pilot=board['pilot'],continuity=board['warnings'],parked=board['inactive'],budget_retries=m['retry_limit'],estimated_attempt_seconds=costs,remaining_shots=len(todo)-imgs,review={k:current(m,k).get('review') for k in ids if current(m,k)},remaining_images=imgs,remaining_video_seconds=seconds,estimate_local_minutes=[round(a*.7/60,1),round(a*1.65/60,1)],estimate_scope='同档串行推理粗估，不含排队、重试、讨论及剪辑',latest_delivery=m['deliveries'][-1] if m['deliveries'] else None,notes=m['notes'][-3:],**extra)
def runcli(folder,cmd,base,log,callback=None):
    last=None
    with (folder/log).open('a',encoding='utf8') as f:
        proc=subprocess.Popen([sys.executable,'-B','-X','utf8',*map(str,cmd)],cwd=base,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf8',errors='replace')
        for line in proc.stdout:
            f.write(line);f.flush()
            try:value=json.loads(line)
            except ValueError:continue
            if isinstance(value,dict):
                last=value
                if callback:callback(value)
        if proc.wait():raise RuntimeError(str(folder/log)+'\n'+(folder/log).read_text(encoding='utf8')[-550:])
    check(last is not None,'未读到回执 '+str(folder/log))
    return last
def release_idle_h3():
    from http.client import HTTPConnection
    conn=HTTPConnection('127.0.0.1',8189,timeout=30)
    try:
        conn.request('POST','/free',b'{"unload_models":true,"free_memory":true}',{'Content-Type':'application/json'})
        response=conn.getresponse()
        check(response.status==200,'未能释放空闲 H3 缓存')
        response.read()
    finally:conn.close()
def queues(target,folder):
    stats=gpu.snapshot()
    if target==8190 and not stats[target]['online']:
        subprocess.run([sys.executable,'-B','-X','utf8',str(D.parent/'q21_start.py'),'--check'],check=True,timeout=240)
    if target==8189:runcli(folder,['direct.py','start'],V,'start.log')
    state=gpu.wait_idle(target,timeout=900)
    other=8189 if target==8190 else 8190
    if state[other]['online'] and state[other]['free_gib']<8:
        with gpu.submission_slot(target):
            if other==8189:
                release_idle_h3()
            else:
                subprocess.run([sys.executable,'-B','-X','utf8',str(D.parent/'q21_start.py'),'5'],check=True,timeout=60)
        time.sleep(2)
    if target==8189 and state[target]['free_gib']<4:
        # Avoid the V2 commit guard stalling on previously cached, idle H3 weights.
        import ctypes
        stats=(ctypes.c_ulonglong*8)()
        ctypes.cast(stats,ctypes.POINTER(ctypes.c_ulong))[0]=ctypes.sizeof(stats)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stats)) and stats[4] < 6500*1024**2:
            with gpu.submission_slot(target):release_idle_h3()
            time.sleep(3)
    return gpu.wait_idle(target,timeout=900)
