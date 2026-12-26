"""H3 Studio • 本机原生 ComfyUI 节点图与 API 图共用同一份连接定义。"""
import copy, json, uuid
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=Path(r'D:\Mini Max H3')
OUTPUT=ROOT/'output'/'H3Studio'/'仅限内部研究_待审核'
INPUT=ROOT/'ComfyUI'/'input'
CANVAS={'16:9':(512,288),'9:16':(288,512),'1:1':(384,384),'4:3':(512,384),'3:4':(384,512)}
MODES={'text':[], 'first':['first'], 'last':['last'], 'pair':['first','last'], 'ref':['ref1']}
def read(p):
    return Path(p).read_text(encoding='utf-8-sig')
def load(p):
    return json.loads(read(p))
def save(p,obj):
    p=Path(p)
    temp=p.with_name(p.name+'.tmp')
    temp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf8')
    temp.replace(p)
TEMPLATES=load(HERE/'nodes.json')
BASE=load(ROOT/'workflows'/'h3-640x352-api.json')
EXAMPLE=load(HERE/'example.json')
def require(ok,reason):
    if not ok: raise ValueError(reason)
def prompt(d):
    mode=d['mode']
    duration=f"{d['frames']/24:.2f}"
    shot=d['shot'].strip()
    require(0<len(shot)<=6000,'请填写镜头描述，最多 6000 字符')
    start={'text':'','first':'For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.',
           'last':f'How the reference pictures align with the target video — <Picture 1> (from [Shot 1]) aligns with the {duration}-second mark of the target video.',
           'pair':f'How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; Picture 2 (from Shot 1) aligns with the {duration}-second mark of the target video.'}
    if mode=='ref':
        refs=[d.get('subject','').strip()]
        if 'ref2' in d.get('assets',{}): refs.append(d.get('subject2','').strip())
        require(all(refs),'请说明每张参考图要保留的特征')
        defs='\n'.join(f'<Subject {i}>: {r} from <Picture {i}>.' for i,r in enumerate(refs,1))
        keep='\n'.join(f'<Subject {i}> (appears in [Shot 1]): fully_preserved - {r}.' for i,r in enumerate(refs,1))
        labels=' and '.join(f'<Subject {i}>' for i in range(1,len(refs)+1))
        head=f'subject_definitions:\n{defs}\n\nsummary:\n[reference generation] A single {duration}-second shot featuring {labels}.\n\nretention_analysis:\n{keep}\n\ndetailed_description:\n[Shot 1] Preserve {labels} throughout. '
        if 'motion' in d.get('assets',{}):
            motion='<Video 1> supplies the full-body choreography and its timing for <Subject 1>.'
            rule=('<Video 1> (appears in [Shot 1]): motion only. Transfer the performer’s '
                  'weight shifts, limb trajectories, ground contacts and tempo to <Subject 1>. '
                  'Keep the proportions and appearance of <Picture 1>. Omit the source performer and set.')
            head=(f'subject_definitions:\n{defs}\n{motion}\n\nsummary:\n[reference generation] '
                  f'A single {duration}-second shot. <Subject 1> performs the motion in <Video 1>.'
                  f'\n\nretention_analysis:\n{keep}\n{rule}\n\ndetailed_description:\n'
                  f'[Shot 1] Preserve {labels} throughout. Match the action in <Video 1> from the first frame. ')
    else:
        head=(start[mode]+'\n\n' if start[mode] else '')+'integrated_multimodal_description: [Shot 1] '
    return head+shot+'\n\noverall_soundscape: '+(d.get('sound','').strip() or 'Quiet room tone.')+'\n\nnon_diegetic_music: '+(d.get('music','').strip() or 'None.')
def build(d,prefix):
    mode=d['mode']
    require(mode in MODES and d['ratio'] in CANVAS,'无效模式或比例')
    require(d['frames'] in (73,107,124) and d['engine'] in ('turbo','base'),'请使用草稿档位')
    require(type(d['seed']) is int and 0<=d['seed']<=2**32-1,'种子须为 0 至 4294967295 的整数')
    files=d.get('assets',{})
    require(set(MODES[mode])<=files.keys(),'请补齐本模式所需的图片')
    require(files.keys()<=set(MODES[mode]+(['ref2'] if mode=='ref' else [])+['audio','mid']),'素材与当前模式不匹配')
    w,h=CANVAS[d['ratio']]
    g=copy.deepcopy(BASE)
    def node(i,kind,**kw):
        g[str(i)]={'class_type':kind,'inputs':kw}
        return [str(i),0]
    def ins(i): return g[str(i)]['inputs']
    ins(6).update(width=w,height=h,length=d['frames'],prompt=node(16,'PrimitiveStringMultiline',value=prompt(d)))
    ins(7)['noise_seed']=d['seed']
    ins(15)['filename_prefix']=prefix
    if mode=='ref':
        ins(1)['unet_name']='minimax_h3_ref2va_pruned_int8_convrot.safetensors'
        ins(2)['lora_name']='minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors'
        g['6']['class_type']='MiniMaxH3ReferenceToVideo'
        ins(6).update(audio_vae=['5',0],ref_image_size='match')
    if d['engine']=='base':
        del g['2']
        ins(8)['model']=ins(9)['model']=['1',0]
        ins(9)['steps']=20
    for i,k in enumerate(['first','last','ref1','ref2','mid']):
        if k not in files: continue
        pic=node(20+i,'LoadImage',image=files[k])
        if k.startswith('ref'):
            ins(6)['ref_images.ref_image_'+str(i-2)]=pic
        elif k=='mid':
            ins(8)['conditioning']=node(30,'MiniMaxH3AddGuide',positive=['6',0],latent=['6',1],image=pic,vae=['4',0],frame_idx=d['frames']//2)
        else:
            ins(6)[k+'_frame']=node(26+i,'ImageScale',image=pic,width=w,height=h,upscale_method='lanczos',crop='center')
    if 'audio' in files:
        audio=node(25,'LoadAudio',audio=files['audio'])
        ins(8)['conditioning']=node(31,'MiniMaxH3AddGuide',positive=ins(8)['conditioning'],latent=['6',1],audio=audio,audio_vae=['5',0],frame_idx=0)
    return g

# 位置按条件、模型、采样、解码分列，便于在画布上追线。
LAYOUT={
1:(620,0,460,'主模型'),2:(1160,0,460,'Turbo · 4 步'),3:(0,0,530,'文本编码器'),4:(0,180,530,'视频 VAE'),5:(0,310,530,'音频 VAE'),
16:(0,480,530,'01   镜头与声音  /  Prompt'),6:(620,480,460,'02   画幅与帧数  /  24 fps'),7:(1700,0,320,'03   固定种子'),8:(1700,465,320,'条件引导'),9:(1700,175,320,'采样计划'),10:(1700,630,320,'采样器'),11:(2110,370,320,'04   音画联合采样'),12:(2520,340,300,'视频解码'),13:(2520,520,300,'音频解码'),14:(2910,365,330,'05   音画合成'),15:(3320,350,480,'06   仅限内部研究 · 待审核'),
20:(0,980,360,'首帧'),21:(0,1510,360,'尾帧'),22:(0,980,360,'参考图 1'),23:(0,1510,360,'参考图 2'),24:(620,1010,380,'中间帧'),25:(620,1620,380,'声音引导'),26:(440,990,330,'首帧 · 等比居中裁切'),27:(440,1530,330,'尾帧 · 等比居中裁切'),30:(1160,1020,410,'中点约束'),31:(1160,1450,410,'声音起点约束')}
LAYOUT.update({
    32:(0,2110,380,'动作参考 · 24 fps'),
    33:(620,2110,380,'动作参考 · 只取画面'),
})
def native(g):
    nodes={}
    for j,(key,api) in enumerate(g.items()):
        i=int(key)
        if i>=40 and api['class_type'] in ('LoadImage','MiniMaxH3AddGuide'):
            row=(i-40)//2
            y=3280+row*550
            if api['class_type']=='LoadImage':
                x,w,title=620,380,f'引导图 {row+1}'
            else:
                x,w,title=1160,410,'画面引导 · 原生第 %d 帧'%api['inputs']['frame_idx']
        else:
            x,y,w,title=LAYOUT[i]
        if i in (24,25) and ('26' in g or '27' in g): y+=1120
        n=copy.deepcopy(TEMPLATES[api['class_type']])
        n.update(id=i,title=title,pos=[x,y],size=[w,max(n['size'][1],{6:420,16:390,15:395}.get(i,110))],order=j,
                 color='#174943' if i in (16,6,7,15) else '#293747',bgcolor='#182329')
        if i==6 and 'ref_images.ref_image_1' in api['inputs']:
            a=copy.deepcopy(n['inputs'][3]);a['name']='ref_images.ref_image_1';n['inputs'].insert(4,a)
        for slot,name in enumerate(n.get('widgets_values_named',{})):
            v=api['inputs'].get(name)
            if i==7 and name=='control_after_generate': v='fixed'
            if v is not None and not isinstance(v,list):
                n['widgets_values'][slot]=n['widgets_values_named'][name]=v
        nodes[key]=n
    links=[]
    for dst,api in g.items():
        for k,v in api['inputs'].items():
            if not isinstance(v,list):continue
            src,o=v
            a=nodes[src]['outputs'][o]
            index=next(j for j,b in enumerate(nodes[dst]['inputs']) if b['name']==k)
            lid=len(links)+1
            a['links']=(a.get('links') or [])+[lid]
            nodes[dst]['inputs'][index]['link']=lid
            links.append([lid,int(src),o,int(dst),index,a['type']])
    return dict(id=str(uuid.uuid4()),revision=0,last_node_id=max(map(int,g)),last_link_id=len(links),nodes=list(nodes.values()),links=links,groups=[],config={},extra={'ds':{'scale':0.62,'offset':[64,100]}},version=0.4)
