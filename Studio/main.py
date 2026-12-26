"""Local AI Studio command line. Code lives outside all production folders."""
import argparse
from core import *
from backends import execute,deploy,needs
from tracking import discover,impact,audit
def main():
    ap=argparse.ArgumentParser()
    sub=ap.add_subparsers(dest='op',required=True)
    sub.add_parser('doctor')
    for op in ['init','status','plan','run','resume','review','deliver','archive','note','check','list','impact','audit','configure','pilot','board','seams','sheet','alternate','choose']:
        x=sub.add_parser(op)
        x.add_argument('project',type=Path)
        if op=='init':
            x.add_argument('--brief',required=True);x.add_argument('--mode',choices=['auto','step','director'],default='auto')
        if op in ('run','resume'):x.add_argument('--only')
        if op=='impact':x.add_argument('id')
        if op=='board':x.add_argument('--show',metavar='ID')
        if op in ('alternate','choose'):
            x.add_argument('old');x.add_argument('new')
        if op=='alternate':
            x.add_argument('--changes',type=Path,required=True)
            x.add_argument('--pin-edges',action='store_true')
        if op=='choose':
            x.add_argument('--cut',action='store_true')
            x.add_argument('--note',required=True)
        if op=='configure':
            x.add_argument('--mode',choices=['auto','director','step'])
            x.add_argument('--retries',type=int)
            x.add_argument('--note',required=True)
        if op=='review':
            x.add_argument('id');x.add_argument('--decision',choices=['accepted','checked','rejected'],required=True)
        if op in ['review','note']:x.add_argument('--note',required=True)
        if op=='archive':x.add_argument('--apply',action='store_true')
    args=ap.parse_args();op=args.op
    if op=='doctor':
        return dict(h3=str(V),qwen=str(Q),deployment=deploy(),services=gpu.snapshot(),ffmpeg=shutil.which('ffmpeg'),ffprobe=shutil.which('ffprobe'))
    p=args.project.resolve()
    if op=='list':return discover(p)
    if op=='audit':return audit(p,state(p))
    if op=='impact':return impact(p,args.id)
    if op=='seams':
        from seams import inspect_cuts
        return inspect_cuts(p,state(p))
    if op=='board':
        from director import describe
        m=state(p)
        plan,ids,st=status(p,m)
        if args.show:
            check(args.show in ids,'镜头或图片不存在')
            return dict(recipe=ids[args.show],status=st[args.show],direction=plan.get('direction',{}).get(args.show))
        report=describe(plan,ids,st,m)
        report.update(edit=plan['deliver'],steps=st)
        return report
    if op=='init':return init(p,args.brief,args.mode)
    if op in ('status','plan'):return summary(p,state(p))
    check((p/'project.json').is_file(),'请先选择已有影像工程')
    with lock(p):
        m=state(p)
        if op=='sheet':
            from sheet import make
            check(m['deliveries'],'请先完成视频交付')
            return make(p,m)
        if op=='alternate':
            from alternates import alternate
            return alternate(p,m,args.old,args.new,args.changes,args.pin_edges)
        if op=='choose':
            from alternates import choose
            return choose(p,m,args.old,args.new,args.note,args.cut)
        if op=='pilot':
            from director import describe
            path=describe(*status(p,m),m)['pilot']
            if not path or path['action']!='run':return dict(pilot=path)
            return execute(p,m,path['next'])
        if op=='configure':
            check(args.note.strip() and (args.mode or args.retries is not None),'请记录设置和变更依据')
            if args.retries is not None:
                check(args.retries>=0,'重试次数不能为负')
                m['retry_limit']=args.retries
            if args.mode:m['mode']=args.mode
            m['notes'].append(dict(at=stamp(),mode=m['mode'],retries=m['retry_limit'],note=args.note))
            store(p,m);return m['notes'][-1]
        if op in ('run','resume'):return execute(p,m,args.only,op=='resume')
        if op=='review':
            _,ids,st=status(p,m);key=args.id
            check(st.get(key)=='done' and args.note.strip(),'只能审核有效的已完成步骤，须记录意见')
            r=current(m,key)
            check(not(r.get('review')=='accepted' and args.decision=='checked'),'保留用户已通过状态')
            r['review']=args.decision
            r.setdefault('reviews',[]).append(dict(at=stamp(),decision=args.decision,note=args.note))
            store(p,m);return dict(id=key,version=r['version'],review=r['review'])
        if op=='note':
            m['notes'].append(dict(at=stamp(),note=args.note));store(p,m);return m['notes'][-1]
        from delivery import deliver,archive,verify
        if op=='archive':return archive(p,m,args.apply)
        if op=='check':return verify(p,m)
        if op=='deliver':return deliver(p,m)
        raise ValueError('没有对应的执行入口 '+op)
if __name__=='__main__':
    try:emit(main())
    except Exception as e:emit(dict(error=str(e),kind=type(e).__name__));sys.exit(1)
