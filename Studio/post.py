"""Reproducible local audio mix and optional subtitles without new model calls."""
from core import *
def finish(p,base,path,post,n,audit):
    args=['ffmpeg','-v','error','-nostdin','-n','-i',str(base)]
    if post.get('subtitles'):
        srt=(p/post['subtitles']).read_text(encoding='utf-8-sig')
        (audit/'captions.srt').write_text(srt,encoding='utf8')
        args+=['-vf','subtitles=captions.srt','-c:v','libx264','-crf','13','-pix_fmt','yuv420p']
    else:args+=['-c:v','copy']
    inputs=[];filters=[];labels=[];opts=['-map','0:v:0']
    if post.get('silent'):opts+=['-an']
    else:
        tracks=[{'gain':post.get('original_gain',1)}]+post.get('tracks',[])
        for i,t in enumerate(tracks):
            if i:inputs+=['-i',str((p/t['file']).resolve())]
            ms=round(t.get('start',0)*1000)
            check(ms<n/24*1000,'外部音轨开始时间已超过片长')
            filters.append(f"[{i}:a:0]aresample=32000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,volume={float(t.get('gain',1))},adelay={ms}|{ms},apad,atrim=end_sample={round(n*32000/24)+160}[a{i}]")
            labels.append(f'[a{i}]')
        filters.append(''.join(labels)+f'amix=inputs={len(labels)}:duration=longest,volume={len(labels)},alimiter=limit=0.94:level=0:attack=5,atrim=start_sample=160:end_sample={round(n*32000/24)+160},asetpts=PTS-STARTPTS[out]')
        opts+=['-filter_complex',';'.join(filters),'-map','[out]','-c:a','aac','-b:a','192k']
    cmd=args[:7]+inputs+args[7:]+opts+['-movflags','+faststart',str(path)]
    write(audit/'ffmpeg.json',cmd)
    subprocess.run(cmd,cwd=audit,check=True)
