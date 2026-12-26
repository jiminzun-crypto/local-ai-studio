"""Lightweight frame-level diagnostics, not a measure of creative quality."""
from engine import *
import numpy as np
def analyze(file,folder):
    x=np.frombuffer(ff('ffmpeg','-i',file,'-vf','scale=160:90','-pix_fmt','rgb24','-an','-f','rawvideo','-'),np.uint8).reshape(-1,90,160,3)
    mono=np.mean(x,axis=3,dtype=np.float32)
    diff=np.mean(np.abs(np.diff(mono,axis=0)),axis=(1,2))
    black=np.flatnonzero(mono.mean(axis=(1,2))<1).tolist()
    # rank localized short transients; a high score is a request for inspection, never a reason to discard
    prev=x[:-4].astype(np.int16);nxt=x[4:].astype(np.int16)
    cur=x[2:-2].astype(np.int16)
    excursion=np.maximum(np.minimum(prev,nxt)-cur,cur-np.maximum(prev,nxt)).clip(min=0)
    blocks=excursion.max(axis=-1).reshape(-1,9,10,16,10).mean(axis=(2,4))
    scores=blocks.max(axis=(1,2))
    picks=[]
    for i in np.argsort(-scores):
        if len(picks)==6:break
        index=int(i)+2
        if all(abs(index-j)>=10 for j in picks):picks.append(index)
    filt="select='"+'+'.join(f'eq(n,{i})' for i in sorted(picks))+"',scale=400:225:force_original_aspect_ratio=decrease,pad=400:226:(ow-iw)/2:(oh-ih)/2,tile=3x2"
    ff('ffmpeg','-y','-i',file,'-vf',filt,'-frames:v',1,'-q:v',2,folder/'motion.jpg')
    audio=np.frombuffer(ff('ffmpeg','-i',file,'-vn','-ar','16000','-ac','1','-f','f32le','-'),dtype='<f4')
    summary=dict(note='优先复查局部变化较大的画面。真实浪花、水滴、运镜也可能触发，须人工查看。',black_frames=black,change_mean=round(float(diff.mean()),3),change_max=round(float(diff.max()),3),
        focus=[dict(frame=i,seconds=round(i/24,3),local_delta=round(float(scores[i-2]),1)) for i in sorted(picks)],
        contact=str(folder/'motion.jpg'),audio_peak=round(float(np.abs(audio).max()),5),audio_rms=round(float(np.sqrt(np.mean(audio**2))),5))
    save(folder/'signals.json',summary)
    return summary
if __name__=='__main__':
    for rec in DEST.glob('*/record.json'):
        r=load(rec)
        if r['stage']=='待审核' and not (rec.parent/'signals.json').exists():
            print(r['id'],analyze(r['output'],rec.parent)['focus'])
