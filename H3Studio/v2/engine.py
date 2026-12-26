"""Local H3 agent engine. All video synthesis goes to 127.0.0.1:8189."""
import sys, os, json, time, subprocess, hashlib, shutil, re, math, base64, socket
from pathlib import Path
from contextlib import contextmanager
from fractions import Fraction
from datetime import datetime
from timeline import plan_frames, video_filter
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
import graph,studio
from graph import ROOT, INPUT, CANVAS, load, save, require
from studio import api, ff
import motion_reference

DEST=ROOT/'output'/'H3StudioV2'/'仅限内部研究_待审核'
DEST.mkdir(parents=True,exist_ok=True)
RUNTIME=ROOT/'runtime'/'studio_cu130'
FLAG=HERE/'runtime.json'
def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def signature(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False).encode('utf8')).hexdigest()
def gpu():
    try:
        vals=subprocess.check_output(['nvidia-smi','--query-gpu=memory.free,utilization.gpu,temperature.gpu,power.draw','--format=csv,noheader,nounits','-i','0'],creationflags=subprocess.CREATE_NO_WINDOW,timeout=5).decode().split(',')
        return dict(zip(['free_mib','busy_pct','temp_c','power_w'],map(float,vals)))
    except Exception:return {}
def stats():
    st=api('system_stats')
    args=st['system']['argv']
    require('--output-directory' in args and Path(args[args.index('--output-directory')+1]).resolve()==(ROOT/'output').resolve(),'8189 非项目 H3 服务，拒绝提交')
    require('MiniMaxH3ImageToVideo' in api('object_info/MiniMaxH3ImageToVideo'),'缺少 H3 节点')
    return dict(torch=st['system']['pytorch_version'],comfy=st['system']['comfyui_version'],ram_free_gib=round(st['system']['ram_free']/2**30,2),gpu=gpu(),queue={k:len(v) for k,v in api('queue').items()})
def start(flavor=None):
    try:return stats()
    except studio.requests.ConnectionError:pass
    with socket.socket() as s:
        if s.connect_ex(('127.0.0.1',8189))!=0:
            flavor=flavor or (load(FLAG)['preferred'] if FLAG.exists() else 'cu128')
            env=os.environ.copy()
            if flavor=='cu130':
                require((RUNTIME/'torch/version.py').exists(),'cu130 尚未完成安装')
                env['PYTHONPATH']=str(RUNTIME)
            log=ROOT/'logs'/datetime.now().strftime('agent_v2_%Y%m%d_%H%M%S.log')
            with log.open('wb') as out:
                p=subprocess.Popen(['powershell.exe','-NoProfile','-File',str(ROOT/'Start-MiniMax-H3.ps1')],env=env,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=out,stderr=out,creationflags=subprocess.CREATE_NO_WINDOW)
            save(HERE/'service.json',dict(pid=p.pid,log=str(log),flavor=flavor))
    for _ in range(90):
        time.sleep(2)
        try:return stats()
        except studio.requests.RequestException:pass
    raise RuntimeError('H3 启动超时，检查项目 logs')
@contextmanager
def exclusive():
    import msvcrt
    with (DEST/'agent.lock').open('a+b') as f:
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise RuntimeError('另一条 H3 任务正在执行')
        try:yield
        finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
def snap(t):
    require(type(t) in (int,float) and math.isfinite(t) and 3<=t<=15,'单镜头范围 3–15 秒，3 秒为短测')
    goal=math.floor(t*24+.5)
    return goal,goal+(5-goal)%17
def asset(f,k,base):
    path=Path(f)
    if not path.is_absolute():path=base/path
    if not path.is_file() and re.fullmatch(r'H3Studio/[0-9a-f]{64}\.(png|jpg|webp|wav)',f):path=INPUT/f
    require(path.is_file() and path.stat().st_size<=18*1024**2,'输入不存在或超过 18 MB '+str(path))
    if k=='audio':
        require(path.suffix.lower()=='.wav','声音引导须为 WAV')
        duration=float(ff('ffprobe','-show_entries','format=duration','-of','csv=p=0',path))
        require(.25<=duration<=15.1,'WAV 超出单镜头长度')
        target=studio.MEDIA/(sha(path)+'.wav')
        if not target.exists():shutil.copy2(path,target)
        return target.relative_to(INPUT).as_posix()
    return studio.put('data:image/png;base64,'+base64.b64encode(path.read_bytes()).decode())
def plan(raw,base=HERE,*,pending_first=False):
    allowed={'mode','name','frames','seconds','ratio','seed','engine','profile','shot','sound','music','subject','subject2','assets','prompt','mid_frame','crf','guides'}
    require(not raw.keys()-allowed,'未知字段 '+str(raw.keys()-allowed))
    d=dict(mode='text',name='新镜头',ratio='16:9',seed=630271,shot='',music='None.',sound='Quiet natural ambience.',assets={})
    d.update(raw)
    if 'frames' in d:
        require('seconds' not in d and type(d['frames']) is int and d['frames'] in range(73,363,17),'frames 须为 17k+5 格点，不能同时设置 seconds')
        goal=frames=d['frames']
    else:goal,frames=snap(d.get('seconds',5))
    d.pop('seconds',None)
    d['frames']=frames
    profile=d.pop('profile','quality' if d.get('engine')=='base' else 'standard')
    require(profile in ('standard','fast','quality'),'未知采样方案')
    engine='base' if profile=='quality' else 'turbo'
    require(d.get('engine',engine)==engine,'engine 与 profile 冲突')
    d['engine']=engine
    require(d['ratio'] in CANVAS and d['mode'] in graph.MODES,'未支持的比例或模式')
    require(1<=len(d['name'].strip())<=44,'镜头名须为 1 至 44 字符')
    # Keep V1 image validation unchanged. Only V2 ref can use a motion clip.
    require(isinstance(d['assets'],dict),'assets 须为素材名称与路径对应的对象')
    d['assets']=dict(d['assets'])
    motion=None
    if 'motion' in d['assets']:
        ref=d['assets'].get('ref1')
        require(d['mode']=='ref' and isinstance(ref,str) and ref.strip(),'动作视频需要 ref 模式及 ref1 主体图')
        motion=motion_reference.prepare(d['assets'].pop('motion'),base,goal,frames)
    guides=d.pop('guides',[])
    require(isinstance(guides,list) and all(isinstance(x,dict) and set(x)=={'frame','image'}
            and isinstance(x['image'],str) and x['image'].strip() for x in guides),
            'guides 请逐项填写 frame 和 image')
    mid=d.pop('mid_frame',frames//2)
    require('mid_frame' not in raw or ('mid' in d['assets'] and type(mid) is int),'mid_frame 须为整数且有 mid 素材')
    timeline=plan_frames(frames,goal,'last' in d['assets'],mid=mid if 'mid' in d['assets'] else None,
                         guides=[item['frame'] for item in guides])
    d['assets']={k:asset(v,k,base) for k,v in d['assets'].items()}
    crf=d.pop('crf',14)
    require(type(crf) is int and 10<=crf<=20,'CRF 允许 10–20')
    full=d.pop('prompt','').strip()
    if full:
        require('shot' not in raw,'完整 prompt 与分栏 shot 二选一')
        d['shot']='Full prompt in prompt.txt'
        require(len(full)<=16000,'完整提示词过长')
    for k in ['shot','sound','music']:
        d[k]=d[k].replace('{duration}',f'{frames/24:.2f}').replace('{end}',f'{goal/24:.2f}')
    if d['mode']=='ref' and full:
        d.setdefault('subject','Defined in prompt');d.setdefault('subject2','Defined in prompt')
    d=studio.clean(d)
    if pending_first:
        # Only series.py's dry run can request a frame that does not exist yet.
        require(d['mode'] in ('first','pair') and 'first' not in d['assets'],'续接首帧冲突')
        d['assets']['first']='<上一镜尾帧>'
    # Reuse the proven V1 connections. Rebind ALL time-dependent fields after building.
    g=graph.build(dict(d,frames=124),'H3StudioV2/仅限内部研究_待审核/单镜')
    g['6']['inputs']['length']=frames
    if motion:
        motion_reference.attach(g,motion)
        d['assets']['motion']=motion['file']
        if full:
            require('<Video 1>' in full and '<Picture 1>' in full,'完整动作提示词需同时定义 <Picture 1> 和 <Video 1>')
    g['16']['inputs']['value']=full or graph.prompt(d)
    if '30' in g:g['30']['inputs']['frame_idx']=mid
    if guides:
        # Keep any audio guide downstream of the entire image conditioning chain.
        target=g['31']['inputs'] if '31' in g else g['8']['inputs']
        field='positive' if '31' in g else 'conditioning'
        for i,(item,anchor) in enumerate(zip(guides,timeline['anchors'])):
            image_id,guide_id=str(40+2*i),str(41+2*i)
            path=asset(item['image'],'mid',base)
            d['assets'][f'guide_{i}']=path
            g[image_id]=dict(class_type='LoadImage',inputs=dict(image=path))
            g[guide_id]=dict(class_type='MiniMaxH3AddGuide',inputs=dict(positive=target[field],
                latent=['6',1],image=[image_id,0],vae=['4',0],frame_idx=anchor['native']))
            target[field]=[guide_id,0]
    if profile=='fast':g['9']['inputs']['steps']=3
    if crf!=18:
        s=g['15']['inputs']
        s.update({'format':'mp4','format.codec':'h264','format.codec.encoding':'re-encode','format.codec.encoding.crf':crf})
    # A plan with an unresolved frame must never produce a submittable graph.
    return dict(settings=d,profile=profile,frames=frames,goal=goal,crf=crf,timeline=timeline,
                graph=None if pending_first else g,**({'motion':motion} if motion else {}))
def workflow(g):
    w=graph.native(g)
    for n in w['nodes']:
        if n['id']==2 and g['9']['inputs']['steps']==3:
            n['title']='Turbo · 3 步实验'
        if n['id']==30:
            n['title']='画面引导 · 第 %d 帧（从 0 计）'%g['30']['inputs']['frame_idx']
    n=next(n for n in w['nodes'] if n['id']==15)
    conf=g['15']['inputs']
    if 'format.codec.encoding.crf' in conf:
        # Native v3 DynamicCombo widgets are instantiated in the selected branch order.
        vals={k:conf[k] for k in ('filename_prefix','format','format.codec','format.codec.encoding','format.codec.encoding.crf','codec')}
        n['widgets_values_named']=vals
        n['widgets_values']=list(vals.values())
    return w
def manifest(g):
    weights={}
    for n in g.values():
        for k,subdir in [('unet_name','diffusion_models'),('clip_name','text_encoders'),('vae_name','vae'),('lora_name','loras')]:
            if k in n['inputs']:
                p=ROOT/'models'/subdir/n['inputs'][k]
                s=p.stat()
                weights[p.name]=[s.st_size,s.st_mtime_ns]
    return weights
def qc(path,ratio,frames,canvas=None):
    z=json.loads(ff('ffprobe','-show_format','-show_streams','-of','json',path))
    v,a=[next(x for x in z['streams'] if x['codec_type']==kind) for kind in ['video','audio']]
    require('mp4' in z['format']['format_name'] and (v['width'],v['height'])==tuple(canvas or CANVAS[ratio]) and int(v['nb_frames'])==frames and Fraction(v['avg_frame_rate'])==24,'容器、比例、帧数或帧率异常')
    require(v['codec_name']=='h264' and a['codec_name']=='aac' and a['channels']==2 and a['sample_rate']=='32000','编码或音轨异常')
    require(abs(float(v['duration'])-frames/24)<.003 and abs(float(a['duration'])-frames/24)<.1,'音画时长异常')
    hashes=[ff('ffmpeg','-xerror','-i',path,'-map','0:'+t+':0','-f','hash','-').decode().strip() for t in ['v','a']]
    require(len(hashes)==2 and all(h.startswith('SHA256=') for h in hashes),'音画解码失败')
    return dict(file=str(path),sha256=sha(path),video=[v[k] for k in ('codec_name','width','height','nb_frames','avg_frame_rate','duration')],audio=[a[k] for k in ('codec_name','sample_rate','channels','duration')],format=z['format']['format_name'],decoded=hashes)
def finish(source,folder,info):
    raw=info['frames'];goal=info['goal'];d=info['settings']
    source=source.resolve()
    require(source.parent==folder.resolve() and source.is_file(),'输出路径异常')
    canvas=info.get('approval',{}).get('canvas')
    timeline=info.get('timeline')
    if timeline is None:
        # A resumed pre-upgrade job only recorded its guide in the submitted graph.
        mid=load(folder/'api.json')['30']['inputs']['frame_idx'] if 'mid' in d['assets'] else None
        timeline=plan_frames(raw,goal,'last' in d['assets'],mid=mid)
    results={'source':qc(source,d['ratio'],raw,canvas),'timeline':timeline}
    path=source
    if goal!=raw:
        path=folder/('定长_仅限内部研究_待复核.mp4' if canvas else '定长_仅限内部研究_待审核.mp4')
        # For a mandatory last frame keep both endpoints. Otherwise leave motion and audio untouched.
        end='last' in d['assets']
        video=video_filter(timeline) if end else f'trim=end_frame={goal},setpts=PTS-STARTPTS'
        audio=(f'atempo={raw/goal:.10f},' if end else '')+f'apad,atrim=end_sample={round(goal*32000/24)},asetpts=PTS-STARTPTS'
        ff('ffmpeg','-n','-i',source,'-vf',video,'-af',audio,'-c:v','libx264','-preset','fast','-crf','13','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',path)
        results['exact']=qc(path,d['ratio'],goal,canvas)
        results['timing']='保留首尾及引导帧，分段减帧并调整音频节奏' if end else '保留原速，裁去结尾多余帧'
    for name,i in [('first',0),('last',goal-1)]:
        ff('ffmpeg','-n','-i',path,'-vf',rf'select=eq(n\,{i})','-frames:v',1,folder/(name+'.png'))
    marks=[round(i*(goal-1)/11) for i in range(12)]
    protected={0,goal-1}
    for anchor in timeline['anchors']:
        slot=anchor['output']
        if slot not in marks and len(protected)<len(marks):
            nearest=min((i for i in marks if i not in protected),key=lambda i:abs(i-slot))
            marks[marks.index(nearest)]=slot
        protected.add(slot)
    marks.sort()
    filt="select='"+'+'.join(f'eq(n,{i})' for i in marks)+"',scale=320:180:force_original_aspect_ratio=decrease,pad=320:180:(ow-iw)/2:(oh-ih)/2,tile=4x3"
    ff('ffmpeg','-n','-i',path,'-vf',filt,'-frames:v',1,'-q:v',2,folder/'review.jpg')
    results.update(output=str(path),review_frames=marks)
    return results
