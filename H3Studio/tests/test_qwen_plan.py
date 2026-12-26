"""Run on CPU with artificial masks and API templates. Never contact ComfyUI."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))
import gpu_queue
import qwen_plan as qp


class QwenPlanTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(qp, 'COMFY', self.root))
        self.enterContext(patch.object(qp, 'TEMPLATES', STUDIO.parent/'qwen2.1image/workflows/api'))
        self.inputs = self.root/'input'
        self.inputs.mkdir()
        self.file = self.root/'task.json'
        self.graph = self.template('Edit')
        self.graph['14']['inputs']['image']='main.png'
        self.preserve = self.graph['18']['inputs']
        self.make_input()

    def template(self, name):
        g = qp._read(qp.TEMPLATES/f'Q21_{name}.json')
        g['4']['inputs']['prompt']='test'
        return g

    def make_input(self, mask=None, name='main.png'):
        rgba = np.full((96,128,4),255,np.uint8)
        if mask is not None:
            rgba[:,:,3] -= mask
        Image.fromarray(rgba).save(self.inputs/name)

    def save(self):
        self.file.write_text(json.dumps(self.graph),encoding='utf8')

    def test_example_files_and_prompts_blocked_before_queue(self):
        with patch.object(gpu_queue,'wait_idle',side_effect=AssertionError('queue reached')):
            for name in ('Create','Edit','Reference'):
                with self.assertRaisesRegex(ValueError,'示例提示词'):
                    gpu_queue.submit_qwen(qp.TEMPLATES/f'Q21_{name}.json')
            self.graph = self.template('Reference')
            self.graph['14']['inputs']['image']='main.png'
            self.make_input(name='Q21_demo_umbrella.png')
            self.save()
            with self.assertRaisesRegex(ValueError,'示例素材'):
                gpu_queue.submit_qwen(self.file)

    def test_references_and_actual_graph_are_connected(self):
        self.graph = self.template('Reference')
        self.make_input(name='aux.png')
        self.graph['14']['inputs']['image']='main.png'
        self.graph['15']['inputs']['image']='aux.png'
        self.save()
        graph, report=qp.prepare(self.file)
        self.assertEqual(graph,self.graph)
        self.assertEqual(report['reference_order'],['14','15'])
        self.assertEqual(report['reference_sizes'][1],(128,96))
        self.assertEqual(report['reference_sizes'][0],report['output_size'])
        refs=self.graph['13']['inputs']
        refs['image_3']=refs.pop('image_2')
        self.save()
        with self.assertRaisesRegex(ValueError,'连续'):
            qp.prepare(self.file)
        refs['image_2']=refs.pop('image_3')
        self.graph['4']['inputs'].pop('refs')
        self.save()
        with self.assertRaisesRegex(ValueError,'参考图'):
            qp.prepare(self.file)

    def test_preset_custom_size_and_reference_geometry(self):
        self.graph = self.template('Create')
        canvas = self.graph['13']['inputs']
        canvas.update(preset='横屏 16:9 · 1024 × 576')
        self.save()
        self.assertEqual(qp.prepare(self.file)[1]['output_size'],(1024,576))
        canvas.update(preset='自定义 · 使用下方宽高',width=1536,height=864)
        self.save()
        self.assertEqual(qp.prepare(self.file)[1]['output_size'],(1536,864))
        for w,h in ((300,320),(256,240),(2048,2048),(False,768)):
            canvas.update(width=w,height=h)
            self.save()
            with self.assertRaisesRegex(ValueError,'画幅'):
                qp.prepare(self.file)
        with self.assertRaisesRegex(ValueError,'宽高比'):
            qp._fit((1024,160),768,False)
        self.assertEqual(qp._fit((1280,720),768,False),(1024,576))
        self.assertEqual(qp._fit((1280,720),512,True),(672,384))

    def test_missing_and_detached_sources(self):
        self.graph['14']['inputs']['image']='missing.png'
        self.save()
        with self.assertRaisesRegex(ValueError,'不存在'):
            qp.prepare(self.file)
        self.graph['14']['inputs']['image']='main.png'
        self.graph['15']=self.graph['14']
        self.save()
        with self.assertRaisesRegex(ValueError,'未连接'):
            qp.prepare(self.file)
        del self.graph['15']
        self.graph['13']['inputs']['image_1']=['15',0]
        self.save()
        with self.assertRaisesRegex(ValueError,'连线'):
            qp.prepare(self.file)

    def test_unchanged_full_image_and_missing_mask(self):
        self.save()
        self.assertEqual(qp.prepare(self.file)[0],self.graph)
        self.preserve['masked_only']=True
        self.save()
        with self.assertRaisesRegex(ValueError,'蒙版为空'):
            qp.prepare(self.file)

    def test_adaptive_feather_keeps_a_full_strength_center(self):
        self.preserve['masked_only']=True
        self.save()
        for side in (1,2,4,8,12,16,20,24,25,32):
            mask=np.zeros((96,128),np.uint8)
            mask[20:20+side,20:20+side]=255
            self.make_input(mask)
            g, report=qp.prepare(self.file)
            r=g['18']['inputs']['feather']
            self.assertEqual(r,min(12,(side-1)//2))
            self.assertEqual(report['mask']['regions_by_radius'],{r:1})
            self.assertEqual(g['18']['inputs']['mask'],['14',1])
        self.assertEqual(qp._read(self.file),self.graph)

    def test_mixed_sizes_keep_local_opacity_and_soft_alpha(self):
        mask=np.zeros((96,128),np.uint8)
        mask[0:42,5:50]=255
        mask[51:55,60:64]=255
        mask[75,60:100]=127
        self.make_input(mask)
        self.preserve['masked_only']=True
        self.save()
        planned, report=qp.prepare(self.file)
        path=Path(report['mask']['weight_map'])
        self.assertFalse(path.exists())
        g, report=qp.prepare(self.file,materialize=True)
        self.assertEqual(g,planned)
        self.assertEqual(report['mask']['regions_by_radius'],{12:1,1:1,0:1})
        self.assertEqual(report['output_size'],(128,96))
        self.assertNotEqual(report['sampling_size'],report['output_size'])
        self.assertEqual(g['18']['inputs']['feather'],0)
        mask_node=g[g['18']['inputs']['mask'][0]]
        self.assertEqual(mask_node['inputs']['channel'],'red')
        self.assertEqual(qp._path(mask_node['inputs']['image']),path)
        with Image.open(path) as im:
            self.assertEqual(im.mode,'RGB')
            weights=np.asarray(im.getchannel('R'))
        self.assertTrue(np.all(weights[mask==0]==0))
        self.assertEqual((weights[0,20], weights[52,61], weights[75,67]),(255,255,127))
        self.assertTrue(0<weights[41,49]<255)
        self.assertEqual(qp.prepare(self.file,materialize=True)[0],g)
        qp.verify_inputs(report)
        path.write_bytes(b'invalid')
        with self.assertRaisesRegex(ValueError,'权重蒙版'):
            qp.verify_inputs(report)

    def test_input_change_during_wait_does_not_submit(self):
        self.save()
        def changed(*args,**kwargs):
            self.make_input(np.ones((96,128),np.uint8))
        with patch.object(gpu_queue,'LOCK_FILE',self.root/'lock'), \
                patch.object(gpu_queue,'wait_idle',side_effect=changed), \
                patch.object(gpu_queue,'_request',side_effect=AssertionError('attempted HTTP')):
            with self.assertRaisesRegex(ValueError,'素材发生变化'):
                gpu_queue.submit_qwen(self.file)
