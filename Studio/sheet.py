"""Build a small, local-only HTML review sheet. No media copies, servers or approvals."""
import base64
import json
import os
from pathlib import Path
from urllib.parse import quote
import subprocess
import core
import director
import seams


def thumbnails(movie,frames):
    # One pass extracts only the chapter thumbnails, all from the delivered file.
    selector='+'.join(f'eq(n\\,{i})' for i in frames)
    filt=f'select={selector},scale=208:118:force_original_aspect_ratio=decrease,pad=208:118:(ow-iw)/2:(oh-ih)/2'
    raw=subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(movie),'-an','-vf',filt,
                                 '-vsync','0','-c:v','mjpeg','-q:v','3','-f','image2pipe','-'],timeout=180)
    parts=raw.split(b'\xff\xd9')
    core.check(len(parts)==len(frames)+1 and parts[-1]==b'' and all(x.startswith(b'\xff\xd8') for x in parts[:-1]),'缩略图帧数不符')
    return ['data:image/jpeg;base64,'+base64.b64encode(x+b'\xff\xd9').decode() for x in parts[:-1]]


def render(data):
    # Never insert project text into HTML markup. Script payload cannot close the tag.
    payload=json.dumps(data,ensure_ascii=False).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    return Path(__file__).with_name('sheet.html').read_text(encoding='utf8').replace('__STUDIO_PAYLOAD__',payload)


def make(p,m):
    d,keys,ids=seams._verified(p,m)
    core.check(d.get('video'),'审片页适用于已合成的视频')
    info=seams.inspect_cuts(p,m)
    core.check(info['status']!='unavailable',info.get('reason','接缝检查失败'))
    plan,ids,st=core.status(p,m)
    rows=director.describe(plan,ids,st,m)['timeline']
    meta=d['video']
    core.check(rows[-1]['end_exclusive']==meta['frames'] and
               [r['start'] for r in rows[1:]]==[c['frame'] for c in info['cuts']],'当前时间线与交付记录不符')
    movie=core.child(p,d['files'][0])
    folder=core.child(p,'06_审核',core.leaf(d['version']))
    shots=[]
    for r in rows:
        k=r['id'];take=core.current(m,k)
        reviews=take.get('reviews',[])
        shots.append(dict(**r,review=reviews[-1]['note'] if reviews else ids[k].get('note',''),
                          take=take['version'],approved=take.get('review')=='accepted'))
    images=thumbnails(movie,[(s['start']+s['end_exclusive'])//2 for s in shots])
    data=dict(title=m['title'],version=d['version'],movie=quote(Path(os.path.relpath(movie,folder)).as_posix()),
              meta=meta,shots=shots,cuts=info['cuts'],images=images)
    text=render(data)
    out=core.child(folder,'审片_仅限内部研究_待审核_'+core.sign(text)[:10]+'.html')
    if not out.exists():
        with out.open('x',encoding='utf8',newline='\n') as f:f.write(text)
    core.check(out.read_text(encoding='utf8')==text,'已有的审片页被修改')
    return dict(file=str(out),version=d['version'],cuts=len(info['cuts']),recheck=[c['time_s'] for c in info['cuts'] if c['hints']])
