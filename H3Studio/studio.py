"""Local H3 Studio. Only submit to the installed 8189 service."""
import base64, hashlib, io, mimetypes, os, re, shutil, subprocess, threading, time, traceback
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from datetime import datetime
from urllib.parse import urlsplit
import requests
import gpu_queue
import shutil
from PIL import Image, ImageOps
from graph import *

PORT=8197
VENUE=f'127.0.0.1:{PORT}'
API='http://127.0.0.1:8189/'
FF=Path.home()/'.codex/tools/ffmpeg/bin'
RUNS=OUTPUT/'records'
RUNS.mkdir(parents=True,exist_ok=True)
MEDIA=INPUT/'H3Studio'
MEDIA.mkdir(parents=True,exist_ok=True)
LOCK=threading.Lock()
def api(key):
    s=requests.Session()
    s.trust_env=False
    r=s.get(API+key,timeout=(3,35),allow_redirects=False)
    require(r.status_code==200,r.text[:550])
    return r.json()
def submit_h3(g,w):
    return gpu_queue.submit(gpu_queue.H3,{'prompt':g,'extra_data':{'extra_pnginfo':{'workflow':w}}})
def ff(exe,*args):
    return subprocess.run([shutil.which(exe) or str(FF/(exe+'.exe')),'-v','error',*map(str,args)],creationflags=subprocess.CREATE_NO_WINDOW,check=True,capture_output=True,timeout=120).stdout
def verify(file,d,folder):
    info=json.loads(ff('ffprobe','-show_streams','-show_format','-of','json',file))
    video,audio=[next(x for x in info['streams'] if x['codec_type']==t) for t in ['video','audio']]
    q={k:video[k] for k in ('width','height','nb_frames','r_frame_rate','codec_name','duration')}
    q.update(container=info['format']['format_name'],audio={k:audio[k] for k in ('codec_name','channels','sample_rate','duration')})
    require((q['width'],q['height'])==CANVAS[d['ratio']] and int(q['nb_frames'])==d['frames'] and q['r_frame_rate']=='24/1','画幅、帧数或帧率异常')
    require('mp4' in q['container'] and q['codec_name']=='h264' and audio['codec_name']=='aac' and int(audio['channels'])==2 and int(audio['sample_rate'])==32000,'封装或音视频编码异常')
    require(abs(float(video['duration'])-float(audio['duration']))<0.10 and abs(float(video['duration'])-d['frames']/24)<0.045,'音画时长异常')
    for t in ['v','a']:
        q[t+'_hash']=ff('ffmpeg','-xerror','-i',file,'-map','0:'+t+':0','-f','hash','-').decode().strip()
    for tag,k in [('first',0),('poster',d['frames']//4),('last',d['frames']-1)]:
        ff('ffmpeg','-y','-i',file,'-vf',rf'select=eq(n\,{k})','-frames:v','1',folder/(tag+'.png'))
    q['decode']='ok'
    return q

def put(data):
    header,raw=data.split(',',1)
    require(len(raw)<=24*1024*1024,'单个文件须小于 18 MB')
    buf=base64.b64decode(raw,validate=True)
    if header.startswith('data:audio/'):
        require(buf[:4]==b'RIFF' and buf[8:12]==b'WAVE','声音引导只接收 WAV')
        ext='.wav'
    else:
        im=Image.open(io.BytesIO(buf))
        require(im.format in ('PNG','JPEG','WEBP') and im.width*im.height<=24000000,'图片须为 PNG、JPEG 或 WebP，最多 2400 万像素')
        ext={'JPEG':'.jpg','WEBP':'.webp','PNG':'.png'}[im.format]
        im.verify()
    path=MEDIA/(hashlib.sha256(buf).hexdigest()+ext)
    if not path.exists():
        path.write_bytes(buf)
    if ext=='.wav':
        length=float(ff('ffprobe','-show_entries','format=duration','-of','csv=p=0',path))
        require(0.25<=length<=6,'WAV 时长须为 0.25 至 6 秒')
    return path.relative_to(INPUT).as_posix()
def clean(raw):
    d={k:raw[k] for k in ('name','mode','ratio','frames','engine','seed','shot','sound','music','subject','subject2') if k in raw}
    require(len(d['name'].strip()) in range(1,45),'镜头名应为 1 至 44 个字符')
    require(len(json.dumps(d))<50000,'文字过长')
    d['assets']={}
    for k,v in raw.get('assets',{}).items():
        require(re.fullmatch(r'H3Studio/[0-9a-f]{64}\.(png|jpg|webp|wav)',v) and (INPUT/v).is_file(),'请重新选择素材')
        require((k=='audio')==v.endswith('.wav'),'素材格式与插槽不符')
        d['assets'][k]=v
    return d
def timestamp():return datetime.now().strftime('%Y%m%d_%H%M%S_')+uuid.uuid4().hex[:5]
def prepare(d,key):
    g=build(d,'H3Studio/仅限内部研究_待审核/'+key)
    return g,native(g)
def preflight(g):
    gpu_queue.wait_idle(gpu_queue.H3)
    for k in {n['class_type'] for n in g.values()}:
        require(k in api('object_info/'+k),'缺少节点 '+k)
    for n in g.values():
        for field,sub in [('unet_name','diffusion_models'),('lora_name','loras'),('clip_name','text_encoders'),('vae_name','vae')]:
            if field in n['inputs']:require((ROOT/'models'/sub/n['inputs'][field]).is_file(),'缺少模型 '+n['inputs'][field])
    require(shutil.disk_usage(OUTPUT).free>2**30,'输出盘可用空间不足 1 GB')
def archive(key,d,g,w,pid):
    folder=RUNS/key
    folder.mkdir(exist_ok=False)
    for tag,v in [('settings',d),('api',g),('workflow',w)]:save(folder/(tag+'.json'),v)
    for k,v in d.get('assets',{}).items():
        shutil.copy2(INPUT/v,folder/Path(v).name)
    record=dict(key=key,pid=pid,d=d,stage='生成中',start=time.time(),usage='仅限内部研究 · 待审核')
    save(folder/'record.json',record)
    return record
def track(r):
    pid=r['pid']
    folder=RUNS/r['key']
    try:
        missed=0
        while True:
            try:
                h=api('history/'+pid).get(pid)
                if h:break
                q=api('queue')
                missed=0 if any(j[1]==pid for jobs in q.values() for j in jobs) else missed+1
            except requests.RequestException:
                missed+=1
            require(missed<6,'8189 未返回此任务记录，检查服务及输出目录后再尝试')
            time.sleep(3)
        messages=h['status']['messages']
        if not h['status']['completed']:
            raise ValueError(next((m[1].get('exception_message','') for m in messages if m[0]=='execution_error'),'任务已中断'))
        out=h['outputs']['15']['images'][0]
        file=(ROOT/'output'/out['subfolder']/out['filename']).resolve()
        require(file.parent==OUTPUT and file.suffix=='.mp4','输出位置异常')
        r.update(file=str(file),elapsed=round((messages[-1][1]['timestamp']-messages[0][1]['timestamp'])/1000,2),stage='核验中')
        r['cached']=next((m[1]['nodes'] for m in messages if m[0]=='execution_cached'),[])
        save(folder/'record.json',r)
        r.update(qc=verify(file,r['d'],folder),stage='待审核')
    except Exception as e:
        r.update(stage='未通过',error=str(e)[:360])
        (folder/'error.log').write_text(traceback.format_exc(),encoding='utf8')
    save(folder/'record.json',r)
def enqueue(raw):
    d=clean(raw)
    with LOCK:
        key=timestamp()
        g,w=prepare(d,key)
        preflight(g)
        result=submit_h3(g,w)
        r=archive(key,d,g,w,result['prompt_id'])
        threading.Thread(target=track,args=(r,),daemon=True).start()
        return r
def records():
    return [load(p) for p in sorted(RUNS.glob('*/record.json'),key=lambda p:p.stat().st_mtime,reverse=True)]
def status():
    state=dict(online=False,items=records()[:50],example=EXAMPLE)
    try:
        queues=gpu_queue.snapshot()
        h3=queues[gpu_queue.H3]
        state.update(online=h3['online'],free=h3.get('free_gib'),queues=queues,
                     busy=bool(gpu_queue.busy_ports(queues)))
    except gpu_queue.QueueError as error:
        state.update(busy=True,queue_error=str(error))
    return state

class Panel(BaseHTTPRequestHandler):
    def send(self,obj,code=200,kind='application/json'):
        buf=obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',kind)
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'self'; object-src 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:")
        self.send_header('Content-Length',str(len(buf)))
        self.end_headers()
        self.wfile.write(buf)
    def do_GET(self):
        if self.headers.get('Host')!=VENUE:return self.send_error(403)
        p=urlsplit(self.path).path
        if p=='/':return self.send((HERE/'index.html').read_bytes(),kind='text/html; charset=utf-8')
        if p=='/status':return self.send(status())
        if re.fullmatch('/H3Studio/[0-9a-f]{64}[.](png|jpg|webp|wav)',p):
            path=INPUT/p[1:]
        elif re.fullmatch('/media/[a-zA-Z0-9_]+/(movie.mp4|poster.png|first.png|last.png|workflow.json|api.json|record.json)',p):
            _,_,k,f=p.split('/')
            folder=RUNS/k
            if f=='movie.mp4':
                if not (folder/'record.json').exists():return self.send_error(404)
                path=Path(load(folder/'record.json').get('file','')).resolve()
                if path.parent!=OUTPUT or path.suffix!='.mp4':return self.send_error(404)
            else:path=folder/f
        else:return self.send_error(404)
        if not path.is_file():return self.send_error(404)
        self.send(path.read_bytes(),kind=mimetypes.guess_type(path)[0] or 'application/octet-stream')
    def do_POST(self):
        if self.headers.get('Host')!=VENUE or self.headers.get('Origin')!='http://'+VENUE or self.headers.get('Content-Type')!='application/json':
            return self.send_error(403)
        try:
            size=int(self.headers.get('Content-Length',0))
            require(0<size<=26*1024*1024,'文件太大')
            d=json.loads(self.rfile.read(size))
            if self.path=='/run':return self.send(enqueue(d))
            if self.path=='/upload':return self.send({'path':put(d['data'])})
            if self.path=='/plan':
                g,w=prepare(clean(d),'手动_待审核')
                return self.send(dict(graph=w,prompt=g['16']['inputs']['value']))
            self.send_error(404)
        except Exception as e:self.send({'error':str(e)[:560]},400)
    def log_message(self,*args):pass

if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',PORT),Panel)
    for record in records():
        if record['stage'] in ('生成中','核验中'):
            threading.Thread(target=track,args=(record,),daemon=True).start()
    server.serve_forever()
