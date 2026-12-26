"""Motion routing, per-take observations, and silent comparisons. No network or inference."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_pipeline import OfflineStudio, image, shot, core, main, backends, STUDIO, png


def guided(name='hit',motion='demo.mp4'):
    return shot(name, subject='The athlete', assets={'ref1':'@hero','motion':motion})


class ActionPlanTests(OfflineStudio):
    def test_slot_validation_and_prompt_labels(self):
        self.project(image('hero'),guided())
        (self.p/'demo.mp4').write_bytes(b'fixture')
        step=self.plan['steps'][1]
        for a in ({'motion':'demo.mp4'}, {'ref1':'@hero','motion':'@hero'},
                  {'ref1':'@hero','motion':'bad.gif'}, {'ref1':'@hero','motion':'demo.mp4','first':'@hero'}):
            (self.p/'bad.gif').write_bytes(b'bad')
            step['assets']=a
            self.save()
            with self.subTest(a=a), self.assertRaises(ValueError):self.cli('board')
        step=guided()
        del step['shot']
        step['prompt']='Follow <Picture 1>.'
        self.plan['steps'][1]=step
        self.save()
        with self.assertRaisesRegex(ValueError,'Video 1'):self.cli('run')
        step['prompt']+=' Use <Video 1>.'
        self.save()
        self.assertIn('motion',self.cli('status')['routes']['hit'])
        self.queues.assert_not_called()

    def test_checks_before_qwen_and_marks_reference_as_risk(self):
        self.project(image('hero'),guided())
        (self.p/'demo.mp4').write_bytes(b'fixture')
        self.assertEqual(self.cli('board')['pilot']['path'],['hero','hit'])
        self.assertIn('动作视频参考', self.cli('board')['risks'][0]['why'])
        with patch.object(core.motion_input,'inspect',side_effect=ValueError('短于目标')):
            for cmd in ['plan','run','pilot']:
                with self.assertRaisesRegex(ValueError,'短于目标'):self.cli(cmd)
        self.queues.assert_not_called()
        self.submit.assert_not_called()

    def test_upstream_clip_gate_and_exact_video_slot(self):
        self.project(image('hero'),shot('demo'),guided(motion='@demo.output'))
        self.assertEqual(self.cli('plan')['motion']['hit'],{'wait_for':'demo'})
        self.assertEqual(self.cli('board')['pilot']['path'],['hero','demo','hit'])
        self.plan['steps'][-1]['seconds']=5
        self.save()
        with self.assertRaisesRegex(ValueError,'短于目标'):self.cli('board')
        self.plan['steps'][-1]['assets']['motion']='@demo.last'
        self.save()
        with self.assertRaisesRegex(ValueError,'output'):self.cli('board')

    def test_take_records_verified_silent_archive_and_current_input(self):
        self.project(image('hero'),guided())
        src=self.p/'demo.mp4'
        src.write_bytes(b'original user clip')
        self.cli('run','--only','hero')
        self.review('hero')
        key='20260101_010203_abcde'
        dest=core.DEST/key
        dest.mkdir(parents=True)
        silent=dest/'tmp'
        silent.write_bytes(b'prepared video')
        silent=silent.rename(dest/(core.sha(silent)+'.mp4'))
        motion=dict(file='H3Studio/'+silent.name,source_sha256=core.sha(src),audio=False,frames=73)
        def direct(folder,cmd,base,log,callback=None):
            recipe=core.read(cmd[2])
            self.assertEqual(recipe['assets']['motion'],str(src))
            self.assertEqual(recipe['mode'],'ref')
            if cmd[1]=='plan':return dict(goal=72,motion=motion)
            self.assertEqual(cmd[1],'run')
            core.write(dest/'recipe.json',recipe)
            result=dest/'result.mp4'
            result.write_bytes(b'mock output')
            png(dest/'first.png')
            png(dest/'last.png')
            callback(dict(stage='生成中',id=key))
            core.write(dest/'record.json',dict(stage='待审核',goal=72,settings={'mode':'ref'},
                motion=motion,environment={'torch':'offline'},output=str(result),review='preview',
                source=dict(decoded=['v','a'],sha256=core.sha(result))))
        self.runner.side_effect=direct
        with patch.object(core.motion_input,'inspect',return_value={}):
            self.cli('run','--only','hit')
        self.assertEqual(self.take('hit')['motion']['archive'],str(silent))
        src.write_bytes(b'changed')
        self.assertEqual(self.cli('status')['steps'],{'hero':'done','hit':'stale'})

    def test_observations_follow_version_and_delivery_order(self):
        self.project(shot('hit'),shot('intro'),deliver=['intro','hit'],
                     direction={'hit':{'contact_count':1,'contact_frame':20}})
        def fake(p,m,r,s,folder,ratio):
            f=folder/'test.mp4';f.write_bytes(b'fake')
            r.update(output=str(f),first=str(f),last=str(f),seconds=3)
        with patch.object(backends,'vrun',side_effect=fake):self.cli('run')
        self.assertNotIn('observed_contacts',self.cli('board')['timeline'][1])
        for bad in ('-1','1,1','23,21','72','1,2.5',''):
            with self.assertRaises(ValueError):
                self.cli('review','hit','--decision','checked','--note','test','--contacts',bad)
        self.assertEqual(self.take('hit')['review'],'pending')
        with self.assertRaisesRegex(ValueError,'版本'):
            self.cli('review','hit','--decision','checked','--note','old','--version','old','--contacts','1')
        self.assertEqual(self.take('hit')['review'],'pending')
        r=self.cli('review','hit','--decision','checked','--note','two','--contacts','18,45')
        self.assertFalse(r['observed_contacts']['count_matches'])
        self.assertEqual(r['observed_contacts']['first_delta'],-2)
        self.review('hit','accepted')
        board=self.cli('board')
        self.assertEqual(board['timeline'][1]['observed_contacts']['timeline_frames'],[90,117])
        self.assertTrue(any('实看 2 次' in x['reason'] for x in board['warnings']))
        self.plan['steps'][0]['seed']+=1
        self.save()
        self.assertNotIn('observed_contacts',self.cli('board')['timeline'][1])

    def test_zero_is_explicit_and_chase_is_prioritized(self):
        self.project(shot('intro'),shot('run',shot='The animals chase each other.'),
                     deliver=['intro','run'],direction={'run':{'contact_count':0}})
        self.assertEqual(self.cli('board')['pilot']['target'],'run')
        self.plan['direction']['run']['contact_frame']=23
        self.save()
        with self.assertRaisesRegex(ValueError,'次数'):self.cli('plan')
        self.plan['direction']['run']={'contact_count':True}
        self.save()
        with self.assertRaisesRegex(ValueError,'次数'):self.cli('plan')


def clip(path,pattern='testsrc2',frames=72,size='256x144',sound=True):
    args=['ffmpeg','-v','error','-nostdin','-n','-f','lavfi','-i',f'{pattern}=s={size}:r=24']
    if sound:args+=['-f','lavfi','-i','anullsrc=r=32000:cl=stereo','-c:a','aac']
    subprocess.run([*args,'-t',str(frames/24),'-c:v','libx264','-pix_fmt','yuv420p',path],
                   check=True,timeout=30)


def fixture(p):
    core.init(p,'静音对照测试','director')
    clip(p/'demo.mp4',frames=73,size='128x192',sound=False)
    png(p/'hero.png')
    a=guided('left')
    a['assets']['ref1']='hero.png'
    spec=dict(steps=[a,shot('right')],deliver=['left'],ratio='16:9',
              direction={'left':dict(watch='观察起落与回位',contact_count=1,contact_frame=20)})
    core.write(p/core.PLAN,spec)
    m=core.state(p)
    for s in spec['steps']:
        key=s['id']
        vid=p/(key+'.mp4')
        clip(vid,'testsrc2' if key=='left' else 'testsrc')
        m['takes'][key]=[dict(status='done',review='pending',seconds=3,parents={},version=key+'-v1',
            signature=core.fingerprint(p,s,spec),output=str(vid),hashes={'output':core.sha(vid)})]
    record='20260101_010203_abcde'
    digest=core.sha(p/'demo.mp4')
    ref=core.DEST/record/(digest+'.mp4')
    ref.parent.mkdir(parents=True)
    shutil.copyfile(p/'demo.mp4',ref)
    core.current(m,'left').update(record=record,motion=dict(archive=str(ref),sha256=digest,frames=73,audio=False))
    core.store(p,m)
    return m


@unittest.skipUnless(shutil.which('ffprobe') and shutil.which('ffmpeg'),'需要 FFmpeg')
class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys,'path',[str(STUDIO),*sys.path]))
        tmp=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(core,'DEST',tmp/'archives'))
        self.enterContext(patch.object(backends,'queues',side_effect=AssertionError('offline')))
        self.p=tmp/'compare'
        self.m=fixture(self.p)
    def cli(self,op,*args):
        with patch.object(sys,'argv',['studio.py',op,str(self.p),*args]):
            return main.main()

    def test_real_probe_and_side_by_side_before_review(self):
        original=core.sha(self.p/'project.json')
        self.assertEqual(self.cli('plan')['motion']['left']['target_frames'],72)
        report=self.cli('compare','left','--against','right')
        self.assertEqual(report['spec']['size'],[512,144])
        self.assertEqual(report['spec']['frames'],72)
        self.assertIsNone(report['spec']['audio'])
        self.assertEqual(core.sha(self.p/'project.json'),original)
        self.assertEqual(self.cli('compare','left','--against','right'),report)
        page=Path(report['file']).read_text(encoding='utf8')
        self.assertNotIn('__COMPARE__',page)
        self.assertNotIn(str(self.p),page)
        zero=self.cli('review','left','--decision','checked','--contacts','none','--note','no contacts')
        self.assertEqual(zero['observed_contacts']['count'],0)
        updated=self.cli('compare','left','--against','right')
        self.assertEqual(report['video'],updated['video'])
        self.assertNotEqual(report['file'],updated['file'])
        Path(report['video']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'已有对照片'):self.cli('compare','left','--against','right')

    def test_reference_uses_archived_visual_input_only(self):
        r=self.cli('compare','left','--reference')
        self.assertEqual(r['spec']['frames'],72)
        self.assertEqual(r['right']['id'],'动作参考')
        self.assertTrue(r['spec']['decoded'])
        Path(core.current(self.m,'left')['motion']['archive']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'摘要'):self.cli('compare','left','--reference')
        with self.assertRaisesRegex(ValueError,'没有归档'):self.cli('compare','right','--reference')

    def test_short_clip_and_modified_take_blocked(self):
        with self.assertRaisesRegex(ValueError,'短于目标'):
            core.motion_input.inspect(self.p/'demo.mp4',120)
        (self.p/'left.mp4').write_bytes(b'invalid')
        with self.assertRaisesRegex(ValueError,'损坏'):
            self.cli('compare','left','--against','right')

    def test_marked_frames_reach_the_final_sheet_only_for_the_matching_take(self):
        import sheet
        version=core.current(self.m,'left')['version']
        self.cli('review','left','--decision','checked','--note','check','--version',version,'--contacts','19,45')
        self.cli('deliver')
        page=Path(self.cli('sheet')['file']).read_text(encoding='utf8')
        start=page.split('id="data">',1)[1].split('</script>',1)[0]
        marks=json.loads(start)['shots'][0]['observed_contacts']
        self.assertEqual(marks['timeline_frames'],[19,45])
        self.assertEqual(marks['first_delta'],-1)
        self.assertFalse(marks['count_matches'])
        self.assertEqual(core.current(core.state(self.p),'left')['review'],'checked')
