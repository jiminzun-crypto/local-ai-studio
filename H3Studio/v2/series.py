"""Longer internal drafts by explicit shot list. Never presents a cut as a single model pass."""
from direct import *
import uuid
def join(items,folder):
    require(len(items)>1,'至少两段')
    require(all(r['stage']=='待审核' for r in items),'有未通过技术检查的分段')
    ratio=items[0]['settings']['ratio']
    require(all(r['settings']['ratio']==ratio for r in items),'跨段画幅不一致')
    total=sum(r['goal'] for r in items)
    args=[];filters=[];labels=[]
    for i,r in enumerate(items):
        require(sha(r['output'])==r.get('exact',r['source'])['sha256'],'分段文件已改变')
        args.extend(['-i',r['output']])
        duration=r['goal']/24
        filters.append(f'[{i}:v]setsar=1,setpts=PTS-STARTPTS[v{i}]')
        filters.append(f'[{i}:a]aresample=32000,apad,atrim=end_sample={round(duration*32000)},asetpts=PTS-STARTPTS,afade=t=in:d=0.015,afade=t=out:st={duration-.025:.6f}:d=0.025[a{i}]')
        labels.append(f'[v{i}][a{i}]')
    filters.append(''.join(labels)+f'concat=n={len(items)}:v=1:a=1[v][a]')
    file=folder/'分镜合成_仅限内部研究_待审核.mp4'
    ff('ffmpeg','-n',*args,'-filter_complex',';'.join(filters),'-map','[v]','-map','[a]','-r','24','-c:v','libx264','-preset','fast','-crf','13','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',file)
    check=qc(file,ratio,total)
    info=dict(usage='仅限内部研究 · 待审核',method='按镜头顺序硬切，音轨切点短淡入淡出',parts=[r['id'] for r in items],frames=total,seconds=total/24,qc=check)
    save(folder/'series.json',info)
    return info
def sequence(spec,root,dry=False):
    # Catch a broken later shot before spending GPU time on the first one.
    preview=_sequence(spec,root,True)
    if dry:return preview
    return _sequence(spec,root,False)

def _sequence(spec,root,dry):
    require(2<=len(spec['shots'])<=24,'一次分镜清单请列 2–24 段')
    require(spec.get('ratio','16:9') in CANVAS,'未知比例')
    items=[];ratio=spec.get('ratio','16:9')
    for i,part in enumerate(spec['shots']):
        if 'record' in part:
            require(len(part)==1,'已有记录不能附加新参数')
            r=load(folder_of(part['record'])/'record.json')
            require(r['id']==part['record'] and r['stage']=='待审核' and r['settings']['ratio']==ratio,'已选片段不可用')
            require(Path(r['output']).is_file() and sha(r['output'])==r.get('exact',r['source'])['sha256'],'已选片段丢失或文件已改变')
            items.append(r);continue
        d=dict(part)
        require(d.get('ratio',ratio)==ratio,'分镜比例必须统一')
        d['ratio']=ratio
        chain=d.pop('continue',False)
        require(type(chain) is bool,'continue 必须为布尔值')
        pending_first=False
        if chain:
            require(i>0 and 'first' not in d.get('assets',{}) and d.get('mode','first') in ('first','pair'),'续接只能使用前一镜头的尾帧作为开场')
            d['assets']=dict(d.get('assets',{}))
            pending_first=dry and 'record' not in spec['shots'][i-1]
            if not pending_first:
                tail=folder_of(items[-1]['id'])/'last.png'
                require(tail.is_file(),'找不到上一镜尾帧 '+str(tail))
                d['assets']['first']=str(tail)
            d['mode']='pair' if 'last' in d['assets'] else d.get('mode','first')
        d.setdefault('seed',630271+i)
        if dry:
            p=plan(d,root,pending_first=pending_first)
            items.append(dict(id='plan',goal=p['goal'],settings=p['settings']))
        else:items.append(render(d,root))
    if dry:return {'frames':sum(i['goal'] for i in items),'seconds':sum(i['goal'] for i in items)/24,'modes':[i['settings']['mode'] for i in items]}
    folder=DEST/'series'/studio.timestamp()
    folder.mkdir(parents=True)
    save(folder/'recipe.json',spec)
    return join(items,folder)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['plan','run'])
    parser.add_argument('spec',type=Path)
    a=parser.parse_args()
    if a.action=='plan':
        report(sequence(load(a.spec),a.spec.resolve().parent,dry=True))
    else:
        with exclusive():report(sequence(load(a.spec),a.spec.resolve().parent))
