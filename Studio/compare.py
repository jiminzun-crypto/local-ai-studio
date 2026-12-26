"""Silent comparison of two existing clips before selection. Never grants approval."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import re
import subprocess

import core
from core import check
from delivery import inspect_video
from director import contact_report
from seams import _probe


def _take(plan, ids, states, m, key):
    check(key in ids and ids[key]['type']=='video', '请选择视频镜头 '+key)
    check(states[key] in ('done','rejected'), '镜头未完成、已变动或已损坏 '+key)
    take=core.current(m,key)
    path=Path(take['output']).resolve()
    check(take['hashes'].get('output')==core.sha(path), '镜头摘要不匹配 '+key)
    n=_probe(path)[0]
    check(n==int(ids[key]['seconds']*24+.5), '镜头帧数与方案不符 '+key)
    d=plan.get('direction',{}).get(key,{})
    info=dict(id=key,version=take['version'],target=d.get('contact_frame'),
              count=d.get('contact_count'),watch=d.get('watch',''),review=take.get('review'),
              observed=contact_report(d,take))
    return path,n,info


def _reference(take, n):
    info=take.get('motion')
    check(info and info.get('audio') is False,'此镜头没有归档的静音动作参考')
    digest=info['sha256']
    check(re.fullmatch('[a-f0-9]{64}',digest) and
          re.fullmatch(r'\d{8}_\d{6}_[a-f0-9]{5}',take['record']),'动作归档编号或摘要无效')
    path=core.child(core.DEST,take['record'],digest+'.mp4')
    check(path==Path(info['archive']).resolve() and path.is_file()
          and core.sha(path)==digest,'动作参考归档缺失或摘要不一致')
    frames,rate=_probe(path)
    check(not rate and frames==info['frames'] and frames>=n,'动作参考帧数或静音检查失败')
    return path,dict(id='动作参考',version=digest[:12],watch='仅对照动作节奏与支撑，原始声音不参与。')


def _render(left,right,n,target):
    meta=json.loads(subprocess.check_output([
        'ffprobe','-v','error','-protocol_whitelist','file','-select_streams','v:0',
        '-show_entries','stream=width,height','-of','json',left],timeout=30))['streams'][0]
    w,h=meta['width'],meta['height']
    check(w>0 and h>0 and w*h<=1344*768 and not (w%2 or h%2),'镜头尺寸超出审核范围')
    # The comparison always uses frame zero of both streams. H3 ref mode
    # preserves source speed and discards the tail beyond the requested length.
    filt=';'.join(
        f'[{i}:v:0]trim=end_frame={n},settb=1/24,setpts=N,'
        f'scale={w}:{h}:force_original_aspect_ratio=decrease,'
        f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x0b1016,setsar=1[s{i}]'
        for i in (0,1))
    filt+=';[s0][s1]hstack=inputs=2:shortest=1[v]'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-n',
                    '-protocol_whitelist','file','-i',left,'-protocol_whitelist','file','-i',right,
                    '-filter_complex',filt,'-map','[v]','-map_metadata','-1','-map_chapters','-1',
                    '-an','-c:v','libx264','-pix_fmt','yuv420p','-crf','14','-preset','fast',
                    '-metadata','title=静音动作对照 · 仅限内部研究 · 待审核','-movflags','+faststart',
                    target],check=True,timeout=180)
    spec=inspect_video(target,n,f'{2*w}:{h}',False)
    check(spec['size']==[2*w,h],'对照画面尺寸不符')
    return spec


def make(p,m,key,against=None):
    plan,ids,states=core.status(p,m)
    left,n,a=_take(plan,ids,states,m,key)
    if against is None:
        right,b=_reference(core.current(m,key),n)
    else:
        check(key!=against,'请选择两个不同的镜头')
        right,rn,b=_take(plan,ids,states,m,against)
        check(n==rn,'对照需要相同的帧数，不能默默变速或裁短候选镜头')
    digests=[core.sha(left),core.sha(right)]
    # A change to comments or observed frames only creates a new HTML page.
    folder=core.child(p,'06_审核','动作对照',core.sign(['v1',digests,n])[:20])
    folder.mkdir(parents=True,exist_ok=True)
    movie=core.child(folder,'静音对照_'+core.LABEL+'.mp4')
    manifest=core.child(folder,'comparison.json')
    if manifest.exists():
        saved=core.read(manifest)
        check(saved['inputs']==digests and movie.is_file() and core.sha(movie)==saved['sha256'],
              '已有对照片已变化，保留文件，请核对')
        spec=saved['spec']
        check(spec['frames']==n and spec['decoded'] and spec['audio'] is None,'对照记录异常')
    else:
        check(not movie.exists(),'已有对照片缺少核验记录，请核对')
        with TemporaryDirectory(dir=folder) as stage:
            out=Path(stage)/movie.name
            spec=_render(left,right,n,out)
            check([core.sha(left),core.sha(right)]==digests,'对照生成期间输入发生变化')
            out.rename(movie)
        core.write(manifest,dict(inputs=digests,sha256=core.sha(movie),spec=spec))
    data=dict(title=m['title'],shots=[a,b],movie=movie.name,frames=n,fps=24)
    template=Path(__file__).with_name('compare.html').read_text(encoding='utf8')
    payload=json.dumps(data,ensure_ascii=False).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    html=template.replace('__COMPARE__',payload)
    page=core.child(folder,'动作对照_'+core.LABEL+'_'+core.sign(html)[:12]+'.html')
    if not page.exists():
        with page.open('x',encoding='utf8',newline='\n') as f:
            f.write(html)
    check(page.read_text(encoding='utf8')==html,'已有对照页被修改')
    return dict(file=str(page),video=str(movie),spec=spec,left=a,right=b,usage=core.LABEL)
