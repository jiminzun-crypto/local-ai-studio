"""Run with python -B -X utf8 -m unittest discover -s H3Studio/tests. No inference."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO/'v2'))
import direct
import engine
import gpu_queue as guard
import series
import studio
import qwen_plan
from PIL import Image


class SchedulingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(qwen_plan, 'TEMPLATES', STUDIO.parent/'qwen2.1image/workflows/api'))
        self.enterContext(patch.object(guard, 'LOCK_FILE', self.root/'test.lock'))
        self.enterContext(patch.object(guard, '_request', self.request))
        self.queues = {p: dict(queue_running=[], queue_pending=[]) for p in guard.NODES}
        self.faults = {}
        self.posts = []

    def request(self, port, path, body=None):
        fault = self.faults.get((port, path))
        if body is not None:
            self.posts.append((port, path, json.loads(body)))
        if isinstance(fault, Exception):
            raise fault
        if fault is not None:
            return fault
        if path == 'system_stats':
            return dict(system=dict(argv=['--port',str(port),'--output-directory',r'D:\Mini Max H3\output'],
                                    pytorch_version='test', comfyui_version='test'),
                        devices=[dict(type='cuda',vram_free=2**30)])
        if path == 'queue':
            return self.queues[port]
        if path.startswith('object_info/'):
            return {path.split('/')[1]: {'name':'test'}}
        if path == 'prompt':
            return {'prompt_id':'fake'}
        self.fail(path)

    def test_either_queue_blocks_both_clients(self):
        for port in guard.NODES:
            for field in self.queues[port]:
                with self.subTest(port=port, field=field):
                    self.queues[port][field] = [['busy']]
                    self.assertTrue(studio.status()['busy'])
                    for target in guard.NODES:
                        with self.assertRaises(guard.QueueError):
                            guard.submit(target, {})
                    self.queues[port][field] = []
        self.assertEqual(self.posts, [])

    def test_peer_offline_allowed_but_target_required(self):
        self.faults[8190,'system_stats'] = ConnectionRefusedError()
        with self.assertRaises(guard.QueueError):
            guard.submit(8190,{})
        self.assertEqual(studio.submit_h3({'a':1},{'b':2})['prompt_id'], 'fake')
        self.assertEqual(self.posts, [(8189,'prompt',{'prompt':{'a':1},'extra_data':{'extra_pnginfo':{'workflow':{'b':2}}}})])

    def test_ambiguous_state_fails_closed(self):
        for path, fault in [('system_stats',TimeoutError()), ('object_info/Q21Turbo',{}),
                            ('queue',{}), ('queue',{'queue_running':{},'queue_pending':[]}),
                            ('queue',ConnectionRefusedError())]:
            with self.subTest(path=path), patch.dict(self.faults, {(8190,path):fault}):
                with self.assertRaises(guard.QueueError):
                    studio.submit_h3({}, {})
                self.assertIn('8190', studio.status()['queue_error'])
        self.assertFalse(self.posts)

    def test_busy_then_clear_and_qwen_payload(self):
        self.queues[8189]['queue_pending'] = [['busy']]
        graph = engine.load(STUDIO.parent/'qwen2.1image/workflows/api/Q21_Create.json')
        graph['4']['inputs']['prompt']='test'
        path = self.root/'graph.json'
        path.write_text(json.dumps(graph),encoding='utf8')
        with patch.object(guard.time,'sleep',side_effect=lambda sec:self.queues[8189]['queue_pending'].clear()) as sleep:
            guard.submit_qwen(path)
            sleep.assert_called_once()
        self.assertEqual(self.posts,[(8190,'prompt',{'prompt':graph})])

    def test_late_queue_change_blocks_v1_and_v2(self):
        def get_node(path):
            self.queues[8190]['queue_running'] = [['late job']]
            return {path.split('/')[1]: {}}
        self.enterContext(patch.object(studio,'api',get_node))
        with self.assertRaises(guard.QueueError):
            studio.enqueue(studio.EXAMPLE)
        self.queues[8190]['queue_running'] = []
        env = {'torch':'test','comfy':'test'}
        for name, value in [('start',env),('stats',env),('wait_idle',{}),('manifest',{})]:
            self.enterContext(patch.object(direct,name,return_value=value))
        self.enterContext(patch.object(direct,'DEST',self.root))
        with self.assertRaises(guard.QueueError):
            direct.render({'shot':'test'})
        record=next(self.root.glob('*/record.json'))
        self.assertEqual(engine.load(record)['stage'],'未提交')
        with self.assertRaisesRegex(ValueError,'8190'):
            direct.monitor(record.parent)
        self.assertFalse(self.posts)

    def test_no_retry_when_response_lost(self):
        self.faults[8189,'prompt'] = TimeoutError()
        with self.assertRaises(guard.SubmissionUnknown):
            studio.submit_h3({}, {})
        self.assertEqual(len(self.posts),1)

    def test_failed_lock_does_not_send(self):
        with patch.object(guard, 'LOCK_FILE', self.root/'nonexistent'/'test.lock'):
            with self.assertRaises(guard.QueueError):
                studio.submit_h3({}, {})
        self.assertFalse(self.posts)

    def test_lock_is_shared_across_processes(self):
        code = """
from pathlib import Path
import gpu_queue as guard, sys
guard.LOCK_FILE=Path(sys.argv[1])
guard.wait_idle=lambda port: {}
try:
    with guard.submission_slot(8190): print('free')
except guard.QueueError: print('locked')
"""
        def probe():
            return subprocess.check_output([sys.executable,'-B','-X','utf8','-c',code,guard.LOCK_FILE],
                                           cwd=STUDIO,timeout=10).strip()
        with guard.submission_slot(8189):
            self.assertEqual(probe(),b'locked')
        self.assertEqual(probe(),b'free')


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(studio,'RUNS',self.root/'missing-v1'))
        self.enterContext(patch.object(direct,'DEST',self.root))
        self.enterContext(patch.object(series,'DEST',self.root))
        self.enterContext(patch.object(studio,'INPUT',self.root))
        self.enterContext(patch.object(studio,'MEDIA',self.root/'H3Studio'))
        studio.MEDIA.mkdir()
        self.anchor=self.root/'fixture.png'
        Image.new('RGB',(512,288),(100,140,200)).save(self.anchor)
        self.first = dict(shot='start',seconds=10)
        self.next = {'shot':'follow','seconds':8,'continue':True}

    def test_plan_without_v1_or_fake_asset(self):
        with patch.object(engine,'asset',side_effect=AssertionError('unexpected file access')):
            result=series.sequence({'shots':[self.first,self.next,self.next]},self.root,dry=True)
        self.assertEqual(result,dict(frames=624,seconds=26,modes=['text','first','first']))
        self.assertIsNone(engine.plan(dict(shot='test',mode='first'),pending_first=True)['graph'])
        with self.assertRaises(ValueError):
            engine.plan(dict(shot='test',mode='first'))

    def test_pair_still_checks_explicit_assets(self):
        pair=dict(self.next,assets={'last':str(self.anchor)})
        result=series.sequence({'shots':[self.first,pair]},self.root,dry=True)
        self.assertEqual(result['modes'],['text','pair'])
        for invalid in [dict(self.next,assets={'last':'missing.png'}),dict(self.next,mode='pair'),
                        dict(self.next,assets={'first':'forbidden.png'}),dict(self.next,mode='ref')]:
            with self.assertRaises(ValueError):
                series.sequence({'shots':[self.first,invalid]},self.root,dry=True)
        with self.assertRaises(ValueError):
            series.sequence({'shots':[self.next,self.next]},self.root,dry=True)

    def test_existing_record_and_run_use_real_v2_tail(self):
        key = '20260101_010203_abcde'
        folder = self.root/key
        folder.mkdir()
        output=folder/'source.mp4'
        output.write_bytes(b'test video')
        record=dict(id=key,stage='待审核',settings={'ratio':'16:9','mode':'text'},goal=120,
                    output=str(output),source=dict(sha256=engine.sha(output)))
        engine.save(folder/'record.json',record)
        spec=dict(shots=[dict(record=key),self.next])
        with self.assertRaisesRegex(ValueError,'上一镜尾帧'):
            series.sequence(spec,self.root,dry=True)
        tail=folder/'last.png'
        tail.write_bytes((self.anchor).read_bytes())
        self.assertEqual(series.sequence(spec,self.root,dry=True)['seconds'],13)
        with patch.object(series,'render',return_value=record) as render, patch.object(series,'join'):
            series.sequence(spec,self.root)
            self.assertEqual(render.call_args.args[0]['assets']['first'],str(tail))
        self.assertNotIn('assets',self.next)
        output.write_bytes(b'changed')
        with patch.object(series,'render',side_effect=AssertionError('submission attempted')):
            with self.assertRaisesRegex(ValueError,'文件已改变'):
                series.sequence(dict(shots=[self.first,dict(record=key)]),self.root)

    def test_late_guide_error_blocks_first_render(self):
        last=dict(self.next,guides=[{'frame':192,'image':'bad.png'}])
        with patch.object(series,'render',side_effect=AssertionError('submission attempted')):
            with self.assertRaisesRegex(ValueError,'guides.frame'):
                series.sequence(dict(shots=[self.first,self.next,last]),self.root)


if __name__=='__main__':
    unittest.main()
