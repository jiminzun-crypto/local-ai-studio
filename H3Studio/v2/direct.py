"""Submit only to local H3 after checking both local ComfyUI queues."""
from engine import *
import gpu_queue
import argparse,traceback

def report(msg):
    print(json.dumps(msg,ensure_ascii=False),flush=True)
def artifact(r):
    return {k:r[k] for k in ['id','stage','elapsed','cached','source_reuse','output','review','error','profile','goal','frames','gpu_min_free_mib','wall'] if k in r}
def folder_of(key):
    require(re.fullmatch(r'\d{8}_\d{6}_[0-9a-f]{5}',key),'记录编号不合法')
    return DEST/key
def room():
    """Measure VRAM used by other Python compute jobs, excluding this H3 server and its cached weights."""
    cmd=r"""
    $owner=(Get-NetTCPConnection -State Listen -LocalPort 8189 -ErrorAction Stop).OwningProcess
    $ids=@(Get-Process python,pythonw -ErrorAction SilentlyContinue|Where-Object {$_.Id -ne $owner}|ForEach-Object {$_.Id})
    $used=0
    Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory -ErrorAction SilentlyContinue |
        ForEach-Object { if ($_.Name -match '^pid_(\d+)_' -and $ids -contains [int]$Matches[1]){$used+=$_.DedicatedUsage} }
    $os=Get-CimInstance Win32_OperatingSystem
    [int]($used / 1MB)
    [int]($os.FreeVirtualMemory / 1024)
    """
    try:
        other,commit=map(int,subprocess.check_output(['powershell.exe','-NoProfile','-Command',cmd],creationflags=subprocess.CREATE_NO_WINDOW,timeout=12).split())
    except (ValueError,subprocess.SubprocessError):
        other,commit=None,None
    return dict(other_python_mib=other,commit_free_mib=commit,**gpu())
def wait_idle(seconds=900):
    begin=time.monotonic()
    calm=0
    while True:
        p=room()
        commit=p['commit_free_mib']
        busy=p.get('busy_pct',0)
        calm=calm+1 if busy<25 and p.get('free_mib',0)>4850 else 0
        clear=(p['other_python_mib'] or 0)<1500 and busy<60
        if (clear or calm>=5) and (commit is None or commit>5500):
            return p
        report(dict(wait='共享 GPU 或系统内存紧张，暂缓提交',**p))
        require(time.monotonic()-begin<seconds,'等待其他计算负载结束超时，未提交')
        time.sleep(12)
def finalize(source,folder,r):
    r.update(finish(source,folder,r))
    from quality import analyze
    r['signals']=analyze(r['output'],folder)
    r.update(stage='待复核' if r.get('approval') else '待审核',review=str(folder/'review.jpg'),wall=round(time.time()-r['start'],2))
    save(folder/'record.json',r)
    return r

def failed(folder,r,exc):
    r.update(stage='未通过',error=str(exc)[:800])
    (folder/'error.log').write_text(traceback.format_exc(),encoding='utf8')
    save(folder/'record.json',r)

def monitor(folder):
    r=load(folder/'record.json')
    if r['stage'] in ('待审核','待复核'):return r
    require(r.get('pid'),r.get('error') or '尚无任务编号，请先核对队列和历史记录')
    pid=r['pid']
    points=[];missed=0;prev=0
    try:
        while True:
            try:
                h=api('history/'+pid).get(pid)
                if h:break
                queue=api('queue')
                missed=0 if any(item[1]==pid for jobs in queue.values() for item in jobs) else missed+1
            except studio.requests.RequestException:missed+=1
            require(missed<12,'任务已不在服务队列，检查日志及输出目录')
            secs=round(time.time()-r['start'],1)
            if secs-prev>=6 or not points:
                point=dict(seconds=secs,**gpu())
                points.append(point);prev=secs
                with (folder/'gpu.jsonl').open('a',encoding='utf8') as log:log.write(json.dumps(point)+'\n')
                if len(points)%6==0:report(dict(id=r['id'],**point))
            time.sleep(1.5)
        status=h['status'];messages=status['messages']
        save(folder/'events.json',messages)
        require(status.get('completed') and status['status_str']=='success',next((v.get('exception_message','任务中断') for t,v in messages if t=='execution_error'),'生成中止'))
        out=h['outputs']['15']['images'][0]
        source=ROOT/'output'/out['subfolder']/out['filename']
        r.update(cached=next((v['nodes'] for t,v in messages if t=='execution_cached'),[]),
                 elapsed=round((messages[-1][1]['timestamp']-messages[0][1]['timestamp'])/1000,3),
                 gpu_min_free_mib=min((pt['free_mib'] for pt in points if 'free_mib' in pt),default=None),
                 stage='核验中')
        save(folder/'record.json',r)
        return finalize(source,folder,r)
    except Exception as exc:
        failed(folder,r,exc)
        raise

def find_draft(parent,fingerprint,sig):
    """Prefer an exact output, then a verified native take with the same inference graph."""
    take=None
    g=fingerprint['graph']
    for rec in sorted(parent.glob('*/record.json'),reverse=True):
        try:
            r=load(rec)
            if r['stage']!='待审核' or r['id']!=rec.parent.name or r.get('approval'):continue
            if (r['signature']==sig and Path(r['review']).is_file() and Path(r['output']).is_file()
                    and all((rec.parent/name).is_file() for name in ('first.png','last.png'))):
                if sha(r['output'])==r.get('exact',r['source'])['sha256']:
                    return r,None
            if take or r['frames']!=g['6']['inputs']['length'] or r['weights']!=fingerprint['weights']:continue
            if any(r['environment'][k]!=fingerprint[k] for k in ('torch','comfy')):continue
            # Reconstruct the archived signature with its own post-processing
            # settings. A pre-timeline record has no selection in its signature.
            original=dict(fingerprint,goal=r['goal'])
            original.pop('timeline',None)
            if 'timeline' in r and 'last' in r['settings']['assets'] and r['frames']!=r['goal']:
                original['timeline']=r['timeline']
            if signature(original)!=r['signature']:continue
            old=load(rec.parent/'api.json')
            old['15']['inputs']['filename_prefix']=g['15']['inputs']['filename_prefix']
            if old!=g:continue
            info=r['source']
            src=Path(info['file']).resolve()
            if (src.parent==rec.parent.resolve() and src.is_file() and len(info['decoded'])==2
                    and sha(src)==info['sha256']):
                take=(r['id'],src,info['sha256'])
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            continue  # Missing or damaged records are never cache hits.
    return None,take

def render(raw,base=HERE,force=False,approved=None):
    p=plan(raw,base)
    g=p.pop('graph')
    parent=DEST
    if approved:
        p['approval']=approved
        parent=DEST.parent/'仅限内部研究_已审方案_待复核'
        parent.mkdir(exist_ok=True)
        w,h=approved['canvas']
        for i in ('6','26','27'):
            if i in g:g[i]['inputs'].update(width=w,height=h)
    st=start()
    weights=manifest(g)
    fingerprint=dict(version=2,graph=g,goal=p['goal'],weights=weights,torch=st['torch'],comfy=st['comfy'])
    if 'last' in p['settings']['assets'] and p['goal']!=p['frames']:
        fingerprint['timeline']=p['timeline']
    sig=signature(fingerprint)
    take=None
    if not force and not approved:
        saved,take=find_draft(parent,fingerprint,sig)
        if saved:
            report({'reuse':saved['id'],'note':'复用已核验视频，未提交新任务'})
            return saved
    if not take:
        gpu_queue.wait_idle(gpu_queue.H3,timeout=900)
        st['headroom']=wait_idle()
        current=stats()
        require(all(current[k]==st[k] for k in ('torch','comfy')),'服务版本已变化，请重新提交')
        st.update(current)
    key=studio.timestamp();folder=parent/key
    label='待复核' if approved else '待审核'
    g['15']['inputs']['filename_prefix']='H3StudioV2/'+parent.name+'/'+key+'/H3_'+key+'_'+label
    if not take:studio.preflight(g)
    w=workflow(g)
    folder.mkdir(exist_ok=False)
    for tag,value in [('api',g),('workflow',w),('recipe',raw)]:save(folder/(tag+'.json'),value)
    (folder/'prompt.txt').write_text(g['16']['inputs']['value'],encoding='utf8')
    for f in p['settings']['assets'].values():
        src=INPUT/f
        require(sha(src)==src.stem,'本机输入与哈希不符')
        shutil.copy2(src,folder/src.name)
    r=dict(**p,id=key,start=time.time(),stage='提交中',signature=sig,environment=st,weights=weights,usage='仅限内部研究 · '+label)
    if take:
        old_id,src,digest=take
        r.update(stage='核验中',source_reuse=old_id)
        save(folder/'record.json',r)
        report(dict(id=key,source_reuse=old_id,note='复用原生源片，重新定长和核验，未提交新任务'))
        try:
            copy=folder/f'H3_{key}_复用_待审核.mp4'
            shutil.copy2(src,copy)
            require(sha(copy)==digest,'原生源片在复制时发生变化')
            return finalize(copy,folder,r)
        except Exception as exc:
            failed(folder,r,exc)
            raise
    save(folder/'record.json',r)
    try:
        result=studio.submit_h3(g,w)
    except (gpu_queue.QueueError,gpu_queue.SubmissionUnknown) as exc:
        r.update(stage='未提交' if isinstance(exc,gpu_queue.QueueError) else '提交状态待确认',error=str(exc))
        save(folder/'record.json',r)
        raise
    r.update(stage='生成中',pid=result['prompt_id'])
    save(folder/'record.json',r)
    report(artifact(r))
    return monitor(folder)
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['plan','run','status','resume','history','start'])
    parser.add_argument('inputs',nargs='*')
    parser.add_argument('--rerender',action='store_true',help='另存为新任务，ComfyUI 仍可能使用部分缓存')
    args=parser.parse_args()
    if args.action=='status':return report(dict(**stats(),qwen=gpu_queue.inspect_service(gpu_queue.QWEN)))
    if args.action=='start':return report(start())
    if args.action=='history':
        for f in sorted(DEST.glob('*/record.json'),reverse=True)[:25]:report(artifact(load(f)))
        return
    require(args.inputs,'缺少配方或记录编号')
    if args.action=='plan':
        for f in args.inputs:
            p=plan(load(f),Path(f).resolve().parent)
            g=p.pop('graph')
            report(dict(**p,seconds=p['goal']/24,canvas=CANVAS[p['settings']['ratio']],steps=g['9']['inputs']['steps'],prompt=g['16']['inputs']['value']))
        return
    with exclusive():
        for f in args.inputs:
            if args.action=='resume':r=monitor(folder_of(f))
            else:r=render(load(f),Path(f).resolve().parent,args.rerender)
            report(artifact(r))
if __name__=='__main__':main()
