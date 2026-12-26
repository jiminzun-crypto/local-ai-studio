"""Assemble existing verified takes only. Never queue inference or grant approval."""
from core import *
from backends import needs,gate
from PIL import Image
from fractions import Fraction

def selected(p,m):
    from director import active
    plan,ids,st=status(p,m)
    scope=set(active(plan,ids))
    keys=plan['deliver']
    check(keys,'尚无交付步骤')
    required=set(keys)
    for k,s in reversed(list(ids.items())):
        if k in required or (k in scope and gate(m,s)):
            required.add(k)
            required.update(dep(x) for x in sources(s) if dep(x))
    pending={k:(v if v!='done' else 'review') for k,v in st.items()
             if k in required and (v!='done' or needs(m,ids[k]))}
    if pending:return plan,ids,pending,None
    post=plan.get('post',{})
    sig=sign([[(k,current(m,k)['version'],current(m,k)['hashes']) for k in keys],
              post,[(x,sha(p/x)) for x in post_files(post)]])
    return plan,ids,{},sig

def inspect_video(file,n,ratio,audio=True):
    z=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',file]))
    v=next(i for i in z['streams'] if i['codec_type']=='video')
    a=next((i for i in z['streams'] if i['codec_type']=='audio'),None)
    check('mp4' in z['format']['format_name'] and v['codec_name']=='h264','视频编码或容器错误')
    check(Fraction(v['avg_frame_rate'])==24 and int(v['nb_frames'])==n and abs(float(v['duration'])-n/24)<0.01,'视频帧率或长度错误')
    w,h=v['width'],v['height']
    check(abs(w/h-float(Fraction(ratio.replace(':','/'))))<0.035,'成片画幅不符')
    check(bool(a)==audio,'音轨数量不符')
    if a:check(a['codec_name']=='aac' and abs(float(a['duration'])-n/24)<0.08,'音轨编码或时长不符')
    subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',file,'-map','0:v:0','-map','0:a:0?','-f','null','-'],check=True)
    return dict(container=z['format']['format_name'],video=v['codec_name'],size=[w,h],fps=24,frames=n,seconds=n/24,
                audio=[a['codec_name'],a['sample_rate'],a['channels'],a['duration']] if a else None,decoded=True)

def verify(p,m):
    plan,ids,st=status(p,m)
    if not plan['deliver']:return dict(steps=st,ready=False,reason='无交付项')
    _,_,pending,sig=selected(p,m)
    d=m['deliveries'][-1] if m['deliveries'] else None
    report=dict(steps=st,ready=not pending,pending=pending,delivery_current=bool(d and sig==d['signature']))
    if d:
        for path,digest in d['hashes'].items():
            check(sha(child(p,path))==digest,'交付文件已更改 '+path)
        report['verified_files']=len(d['hashes'])
        if d.get('video'):
            report['video']=inspect_video(d['files'][0],d['video']['frames'],d['ratio'],bool(d['video']['audio']))
    return report

def assemble(p,m,plan,folder):
    keys=plan['deliver'];ratio=plan.get('ratio','16:9')
    records=[current(m,k) for k in keys]
    if len(keys)==1:return Path(records[0]['output'])
    spec=folder/'series.json'
    write(spec,dict(ratio=ratio,shots=[dict(record=r['record']) for r in records]))
    preview=runcli(folder,['series.py','plan',spec],V,'plan.log')
    seq=runcli(folder,['series.py','run',spec],V,'join.log')
    check(seq['frames']==preview['frames'] and seq['parts']==[r['record'] for r in records],'合片记录不符')
    return Path(seq['qc']['file'])

def deliver(p,m):
    plan,ids,pending,sig=selected(p,m)
    check(not pending,'交付前须先完成并检查 '+str(pending))
    keys=plan['deliver'];video=ids[keys[0]]['type']=='video'
    if m['deliveries'] and m['deliveries'][-1]['signature']==sig:
        verify(p,m)
        return m['deliveries'][-1]
    version=tag()
    folder=child(p,'07_交付',version)
    audit=child(p,'06_审核',version)
    audit.mkdir(parents=True);folder.mkdir(parents=True)
    paths=[];meta=None
    if video:
        base=assemble(p,m,plan,audit)
        path=child(folder,p.name+'_'+LABEL+'.mp4')
        n=sum(round(current(m,k)['seconds']*24) for k in keys)
        post=plan.get('post',{})
        if post:
            from post import finish
            finish(p,base,path,post,n,audit)
        else:
            shutil.copyfile(base,path)
            check(sha(base)==sha(path),'合片拷贝不符')
        meta=inspect_video(path,n,plan.get('ratio','16:9'),not post.get('silent'))
        paths.append(str(path))
    else:
        for i,k in enumerate(keys,1):
            r=current(m,k);dst=child(folder,f'{i:02}_{k}.png')
            shutil.copyfile(r['output'],dst)
            check(sha(dst)==r['hashes']['output'],'成图拷贝不符')
            with Image.open(dst) as im:im.load()
            paths.append(str(dst))
    check(selected(p,m)[3]==sig,'制作时输入或计划改变，请复核')
    snapshot=audit/'manifest.json'
    write(snapshot,dict(brief=m['brief'],plan=plan,notes=m['notes'],takes={k:current(m,k) for k in ids},
                        files=paths,video=meta,usage=LABEL if video else '图片待审'))
    item=dict(version=version,at=stamp(),signature=sig,files=paths,manifest=str(snapshot),
              hashes={f:sha(f) for f in paths+[str(snapshot)]},video=meta,ratio=plan.get('ratio','16:9') if video else None)
    m['deliveries'].append(item);store(p,m)
    return item

def archive(p,m,apply):
    _,ids,states=status(p,m)
    items=[]
    for k,takes in m['takes'].items():
        for r in takes:
            if k in ids and r is takes[-1] and states[k] not in ('failed','rejected'):continue
            folder=child(p,r['directory'])
            items.append(dict(id=k,version=r['version'],review=r['review'],status=r['status'],directory=str(folder),
                         bytes=sum(x.stat().st_size for x in folder.rglob('*') if x.is_file()),hashes=r.get('hashes')))
    info=dict(project=m['id'],versions=items,past_deliveries=m['deliveries'][:-1])
    result=dict(history_count=len(items),local_bytes=sum(x['bytes'] for x in items),action='索引历史版本，保留全部原文件')
    if apply:
        target=child(p,'archive','index_'+sign(info)[:16]+'.json')
        if not target.exists():write(target,info)
        check(sign(read(target))==sign(info),'历史索引损坏，保留原件，需核对')
        result['index']=str(target)
    return result
