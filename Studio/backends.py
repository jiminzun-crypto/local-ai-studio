"""Thin adapters. All inference passes through the original shared submitter or H3 Studio V2."""
from core import *
from PIL import Image, ImageOps,ImageChops
import qwen_plan
def deploy():
    files=[(Q/'workflows/api'/x.name,x) for x in [T/f'Q21_{n}.json' for n in ('Create','Edit','Reference')]]
    files += [(Q/'q21_nodes'/n,C/'custom_nodes/Q21_Local'/n) for n in ['__init__.py','fused.py']]
    files += [(Q/'q21_start.py',D.parent/'q21_start.py')]
    return {a.name:{'match':a.is_file() and b.is_file() and sha(a)==sha(b),'file':str(b),'hash':sha(b) if b.is_file() else None} for a,b in files}
def prepare_image(p,m,s,folder):
    refs=s.get('refs',[]);kind='Create' if not refs else 'Edit' if len(refs)==1 else 'Reference'
    files=deploy()
    check(all(x['hash'] for x in files.values()),'缺少已部署 Qwen 文件')
    write(folder/'deployment.json',files)
    if not all(x['match'] for x in files.values()):emit({'warning':'源码与部署存在差异，本任务使用部署版本，详见 deployment.json'})
    g=read(T/('Q21_'+kind+'.json'))
    def node(name):return next(n['inputs'] for n in g.values() if n['class_type']==name)
    node('Q21Prompt')['prompt']=s['prompt']
    node('RandomNoise')['noise_seed']=s['seed']
    node('SaveImage')['filename_prefix']='Q21/Studio/'+m['id']+'/'+folder.name+'_'+s['id']
    def stage(ref):
        src=source(p,m,ref)
        check(src.suffix.lower() in ['.png','.jpg','.jpeg','.webp','.bmp'],'仅支持本地静态图片')
        with Image.open(src) as im:im.verify()
        hh=sha(src);rel='Studio/'+m['id']+'/'+hh+src.suffix.lower()
        target=child(C/'input',rel);target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists():shutil.copyfile(src,target)
        check(sha(target)==hh,'输入摘要变化')
        return rel
    if not refs:
        w,h=s.get('size',[1024,576])
        node('Q21Canvas').update(preset='自定义 · 使用下方宽高',width=w,height=h)
    else:
        a=node('Q21References')
        for i,ref in enumerate(refs,1):
            addr=a.get(f'image_{i}',[str(80+i),0])
            g[addr[0]]=dict(class_type='LoadImage',inputs={'image':stage(ref)})
            a[f'image_{i}']=addr
        if s.get('mask'):
            g['91']=dict(class_type='LoadImageMask',inputs={'image':stage(s['mask']),'channel':'red'})
            # The deployed VAE emits RGBA, but LoadImage supplies RGB to Q21Preserve.
            preserve=node('Q21Preserve')
            g['92']=dict(class_type='SplitImageWithAlpha',inputs={'image':preserve['edited']})
            preserve.update(edited=['92',0],mask=['91',0],masked_only=True,feather=s.get('feather',6))
    path=folder/'api.json';write(path,g)
    info=runcli(folder,['H3Studio/gpu_queue.py','qwen-plan',path],ROOT,'qwen-plan.log')
    write(folder/'preflight.json',info)
    return path
def qrun(p,m,r,s,folder):
    if r['status']=='preparing':
        api=prepare_image(p,m,s,folder)
        write(folder/'queues.json',queues(8190,folder))
        r.update(status='submitting');store(p,m)
        try:resp=gpu.submit_qwen(api)
        except gpu.QueueError:
            r['status']='failed';raise
        write(folder/'receipt.json',resp)
        r.update(status='running',pid=resp['prompt_id']);store(p,m)
        emit(dict(id=s['id'],pid=r['pid']))
    if not r.get('pid') and (folder/'receipt.json').exists():
        r['pid']=read(folder/'receipt.json')['prompt_id'];r['status']='running';store(p,m)
    check(r.get('pid'),'提交未确认，按文件前缀核查 8190 队列和历史，禁止盲重投')
    pid=r['pid'];deadline=time.monotonic()+1200
    while True:
        h=gpu._request(8190,'history/'+pid).get(pid)
        if h:break
        q=gpu._request(8190,'queue')
        check(any(t[1]==pid for jobs in q.values() for t in jobs),'队列与历史未找到，保留原编号待查')
        check(time.monotonic()<deadline,'等待超时，请 resume')
        time.sleep(2)
    write(folder/'history.json',h)
    times=[x[1]['timestamp'] for x in h.get('status',{}).get('messages',[]) if 'timestamp' in x[1]]
    if len(times)>1:r['service_seconds']=round((times[-1]-times[0])/1000,3)
    if h['status']['status_str']!='success':
        r['status']='failed';raise RuntimeError('Qwen 执行失败，查 history.json')
    output=next(k for k,v in read(folder/'api.json').items() if v['class_type']=='SaveImage')
    item=h['outputs'][output]['images'][0]
    raw=child(C/'output',item['subfolder'],item['filename']);plan=read(folder/'preflight.json')
    dst=folder/'image.png'
    if not dst.exists():shutil.copyfile(raw,dst)
    check(sha(raw)==sha(dst),'图片拷贝不一致')
    with Image.open(dst) as im:
        im.load();check(list(im.size)==plan['output_size'],'成图尺寸不符')
        if s.get('mask'):
            with Image.open(source(p,m,s['refs'][0])) as x, Image.open(source(p,m,s['mask'])) as mask:
                orig=ImageOps.exif_transpose(x).convert('RGB')
                delta=ImageChops.difference(orig,im.convert('RGB'))
                support=ImageOps.exif_transpose(mask).convert('RGB').getchannel(0).point(lambda v:255 if v else 0)
                outside=Image.composite(Image.new('RGB',im.size),delta,support)
                r['outside_identical']=outside.getbbox() is None
                r['changed_box']=delta.getbbox()
                check(r['outside_identical'] and r['changed_box'],'蒙版保留或改动检查失败')
    r.update(output=str(dst),original=str(raw),size=plan['output_size'],mode=plan['mode'])
def video_spec(p,m,s,ratio):
    d={k:v for k,v in s.items() if k not in ('id','type','gate','note')}
    a={k:str(source(p,m,x)) for k,x in s.get('assets',{}).items()}
    mode=video_mode(a)
    check(d.get('mode',mode)==mode,'输入与视频模式不符')
    d.update(assets=a,name='LS_'+m['id'][:8]+'_'+s['id'][:30],profile='standard',ratio=ratio,mode=mode)
    if 'guides' in d:d['guides']=[dict(frame=g['frame'],image=str(source(p,m,g['image']))) for g in d['guides']]
    return d
def vrun(p,m,r,s,folder,ratio):
    def checkpoint(val):
        if isinstance(val,dict) and 'id' in val and val.get('stage'):
            r.update(record=val['id'],status='running');store(p,m);emit(val)
    spec=folder/'recipe.json'
    if r['status']=='preparing':
        d=video_spec(p,m,s,ratio);write(spec,d)
        write(folder/'queues.json',queues(8189,folder))
        if 'motion' in d['assets']:
            check(r['signature']==fingerprint(p,s,{'ratio':ratio}),'等候期间动作参考或镜头输入已变化，请重新预检')
        plan=runcli(folder,['direct.py','plan',spec],V,'plan.log')
        if 'motion' in d['assets']:
            check(plan.get('motion',{}).get('source_sha256')==sha(d['assets']['motion'])
                  and r['signature']==fingerprint(p,s,{'ratio':ratio}),'动作参考与预检不一致，未提交')
        write(folder/'preflight.json',plan)
        r['status']='submitting';store(p,m)
        runcli(folder,['direct.py','run',spec],V,'direct.log',checkpoint)
    elif not r.get('record') and (folder/'direct.log').exists():
        for line in (folder/'direct.log').read_text(encoding='utf8').splitlines():
            try:val=json.loads(line)
            except ValueError:continue
            checkpoint(val)
    check(re.fullmatch(r'\d{8}_\d{6}_[0-9a-f]{5}',r.get('record','')),'没有已确认的 H3 编号，先查 8189 队列与历史，不自动重投')
    dest=DEST/r['record'];rec=read(dest/'record.json')
    check(read(dest/'recipe.json')==read(spec) and rec['goal']==read(folder/'preflight.json')['goal'],'记录和计划不符')
    if rec['stage'] in ['生成中','核验中','提交中'] and rec.get('pid'):
        runcli(folder,['direct.py','resume',r['record']],V,'resume.log',checkpoint)
        rec=read(dest/'record.json')
    if rec['stage'] in ['未提交','未通过']:
        r['status']='failed';raise ValueError(rec.get('error','H3 未完成'))
    check(rec['stage']=='待审核','H3 提交状态待查')
    if 'motion' in s.get('assets',{}):
        motion=rec.get('motion',{})
        check(motion and motion==read(folder/'preflight.json').get('motion')
              and motion['source_sha256']==sha(source(p,m,s['assets']['motion'])),
              '实际动作视频与预检不一致，请检查原片和回执')
        archive=child(dest,Path(motion['file']).name)
        check(archive.is_file() and sha(archive)==archive.stem,'动作参考归档缺失或已变化')
        r['motion']=dict(motion,archive=str(archive),sha256=archive.stem)
    a=rec.get('exact',rec['source'])
    check(sha(rec['output'])==a['sha256'] and len(a['decoded'])==2,'视频核验失败')
    r.update(output=rec['output'],first=str(dest/'first.png'),last=str(dest/'last.png'),preview=rec['review'],pid=rec.get('pid'),mode=rec['settings']['mode'],torch=rec['environment']['torch'],seconds=rec['goal']/24,service_seconds=rec.get('elapsed'),evidence=str(dest/'record.json'))
def gate(m,s):
    return m['mode']=='step' or s.get('gate',False)
def needs(m,s):
    return current(m,s['id']).get('review') not in (['accepted'] if gate(m,s) else ['checked','accepted'])
def execute(p,m,only=None,resume=False):
    from director import active,ancestors
    plan,ids,st=status(p,m)
    if only:check(only in ids,'步骤不存在')
    order=active(plan,ids)
    scope=set(order) | (set(ancestors(ids,[only])) if only else set())
    todo=([only] if only else order)
    if not resume:
        motion_checks(p,m,ids,st,[k for k in todo if st[k] in ('new','blocked','stale')])
    for k in todo:
        refreshed,newids,st=status(p,m)
        check(plan==refreshed,'执行中方案有变动，已暂停，请复核后继续')
        s=newids[k]
        for name in ids:
            if name==k:break
            if name not in scope:continue
            if gate(m,ids[name]) and (st[name]!='done' or needs(m,ids[name])):return dict(wait_for_user=name)
        if st[k]=='done':
            if gate(m,s) and needs(m,s):return dict(wait_for_user=k)
            continue
        check(st[k] not in ('damaged','blocked'),k+' 缺失上游或输出损坏，请先处理')
        for x in sources(s):
            if dep(x) and needs(m,ids[dep(x)]):return dict(inspect=dep(x),before=k)
        if s['type']=='video':
            pending=[i for i in order if ids[i]['type']=='image' and st[i]=='done' and needs(m,ids[i])]
            if pending:return dict(inspect=pending,before=k)
            if dep(s.get('assets',{}).get('motion','')) and st[k] in ('new','stale'):
                motion_checks(p,m,ids,st,[k])
        r=current(m,k)
        if r and r['status'] in ['running','submitting','preparing']:
            check(resume and st[k]!='stale','未完成的任务，请恢复原配方后 resume')
            folder=child(p,r['directory'])
        else:
            check(st[k] not in ('rejected','failed'),'先修改失败方案或种子，再 plan，避免原样重投')
            versions=m['takes'].setdefault(k,[])
            failures=0
            groups=plan.get('alternates',{})
            group=groups.get(k,k)
            history=[t for x,items in m['takes'].items() if groups.get(x,x)==group for t in items]
            for t in sorted(history,key=lambda r:r['start'],reverse=True):
                check(t['status'] not in ('preparing','submitting','running'),'该组另有未完成版本，先核查回执')
                if t.get('review') in ['accepted','checked']:break
                if t.get('review')=='rejected' or t['status']=='failed':failures+=1
            check(failures<=m['retry_limit'],'超出重试预算，先向用户说明并更换方案')
            path=Path('02_设定与素材' if s['type']=='image' else '03_镜头')/k/tag()
            folder=child(p,path);folder.mkdir(parents=True)
            r=dict(version=folder.name,directory=str(path),status='preparing',start=time.time(),signature=fingerprint(p,s,plan),parents={dep(x):current(m,dep(x))['version'] for x in sources(s) if dep(x)},review='pending')
            versions.append(r);write(folder/'request.json',s);store(p,m)
        try:
            if s['type']=='image':qrun(p,m,r,s,folder)
            else:vrun(p,m,r,s,folder,plan.get('ratio','16:9'))
            r.update(status='done',elapsed=round(time.time()-r['start'],2),hashes={v:sha(r[v]) for v in ['output','first','last'] if r.get(v)})
            r.pop('error',None);write(folder/'result.json',r)
        except Exception as err:
            if r['status']=='preparing':r['status']='failed'
            r['error']=str(err)[:900]
            raise
        finally:store(p,m)
        emit(dict(id=k,**r))
        if gate(m,s):return dict(wait_for_user=k)
    return summary(p,m)
