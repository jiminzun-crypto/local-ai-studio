"""Only after explicit user approval of aspect, composition and motion for this specific draft."""
from direct import *
def archived_plan(folder,r):
    raw=load(folder/'recipe.json')
    archived={k:str(folder/Path(v).name) for k,v in r['settings']['assets'].items()}
    for i,item in enumerate(raw.get('guides',[])):
        item['image']=archived.pop(f'guide_{i}')
    raw['assets']=archived
    planned=plan(raw)
    # Different delivery lengths may share one native graph.
    require(planned['goal']==r['goal'] and ('timeline' not in r or planned['timeline']==r['timeline']),
            '成片时长或引导帧位置与审核稿不一致，请重新试片')
    return raw,planned['graph']

def validate(key,canvas,note):
    require(note.strip(),'缺少用户审核记录')
    folder=folder_of(key)
    r=load(folder/'record.json')
    require(r['stage']=='待审核' and r['id']==key and sha(r['output'])==r.get('exact',r['source'])['sha256'],'草稿未完成或文件有变动')
    w,h=canvas
    dw,dh=CANVAS[r['settings']['ratio']]
    require(w*dh==h*dw and w>dw and w%32==h%32==0 and w*h<=1344*768 and min(w,h)<=768,'要求同画幅、32 像素格点和本地 H3 面积范围')
    raw,g=archived_plan(folder,r)
    old=load(folder/'api.json')
    g['15']['inputs']['filename_prefix']=old['15']['inputs']['filename_prefix']
    require(old==g and manifest(g)==r['weights'],'模型、素材或配方发生变化，请重新试片')
    require(start()['torch']==r['environment']['torch'],'与审核稿的运行环境不一致')
    return raw,dict(source=key,canvas=canvas,user_message=note,sha256=sha(r['output']))
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('id')
    p.add_argument('--canvas',type=int,nargs=2,required=True)
    p.add_argument('--user-confirmed-aspect-composition-motion',action='store_true',required=True)
    p.add_argument('--approval-note',required=True)
    a=p.parse_args()
    with exclusive():
        raw,approval=validate(a.id,a.canvas,a.approval_note)
        report(artifact(render(raw,force=True,approved=approval)))
