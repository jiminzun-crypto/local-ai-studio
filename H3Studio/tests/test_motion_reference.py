"""Offline H3 reference-video planning, graph and archive round trip."""
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

V2 = Path(__file__).resolve().parents[1] / 'v2'
sys.path.insert(0, str(V2))
import approved
import engine
import motion_reference
import studio


class MotionReference(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        media = self.base / 'H3Studio'
        media.mkdir()
        self.enterContext(patch.object(studio, 'INPUT', self.base))
        self.enterContext(patch.object(studio, 'MEDIA', media))
        self.enterContext(patch.object(engine, 'INPUT', self.base))
        self.enterContext(patch.object(studio, 'submit_h3', side_effect=AssertionError('offline')))
        from PIL import Image
        Image.new('RGB', (512, 288), (40, 75, 90)).save(self.base / 'ref.png')
        self.raw = dict(mode='ref', seconds=3, shot='A clear movement.', subject='character',
                        assets=dict(ref1='ref.png', motion='动作.mp4'))

    def make_clip(self, size='320x180', fps=30, seconds=3):
        studio.ff('ffmpeg', '-f', 'lavfi', '-i', f'testsrc2=s={size}:r={fps}',
                  '-f', 'lavfi', '-i', 'anullsrc=r=32000:cl=stereo', '-t', seconds,
                  '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', self.base/'动作.mp4')

    def test_motion_video_is_silent_exact_length_and_wired_in_both_formats(self):
        self.make_clip()
        p = engine.plan(self.raw, self.base)
        self.assertEqual(self.raw['assets']['motion'], '动作.mp4')
        self.assertEqual((p['goal'], p['frames'], p['motion']['hold']), (72, 73, 1))
        clip = self.base / p['motion']['file']
        self.assertTrue(motion_reference.native(*motion_reference.probe(clip), 73))
        self.assertEqual(engine.sha(clip), clip.stem)
        g = p['graph']
        self.assertEqual(g['6']['inputs']['ref_videos.ref_video_0'], ['33', 0])
        self.assertEqual(g['33']['inputs']['video'], ['32', 0])
        self.assertEqual(g['32']['inputs']['file'], p['settings']['assets']['motion'])
        self.assertFalse(any('ref_video_audio' in k for k in g['6']['inputs']))
        self.assertIn('<Video 1>', g['16']['inputs']['value'])
        w = engine.workflow(g)
        self.assertEqual(len(w['nodes']), len(g))
        self.assertTrue(any(a[1:4] == [33, 0, 6] and a[-1]=='IMAGE' for a in w['links']))

    def test_archived_copy_rebuilds_same_graph_without_source(self):
        self.make_clip(seconds=4)
        self.raw['guides'] = [dict(frame=36, image='ref.png')]
        record = engine.plan(self.raw, self.base)
        self.assertEqual(record['motion']['trim'], 23)
        archive = self.base / 'record'
        archive.mkdir()
        for asset in record['settings']['assets'].values():
            shutil.copy2(self.base / asset, archive / Path(asset).name)
        engine.save(archive/'recipe.json', self.raw)
        (self.base / '动作.mp4').unlink()
        _, restored = approved.archived_plan(archive, record)
        self.assertEqual(restored, record['graph'])

    def test_rejects_unsupported_slot_and_short_video(self):
        with self.assertRaisesRegex(ValueError, 'ref 模式'):
            engine.plan(dict(self.raw, mode='first'), self.base)
        self.make_clip(seconds=2.5)
        with self.assertRaisesRegex(ValueError, '短于目标'):
            engine.plan(self.raw, self.base)

    def test_plain_reference_unaffected(self):
        self.raw['assets'].pop('motion')
        p = engine.plan(self.raw, self.base)
        self.assertNotIn('motion', p)
        self.assertNotIn('32', p['graph'])
        self.assertNotIn('<Video 1>', p['graph']['16']['inputs']['value'])

    def test_phone_canvas_and_nonstandard_aspect_stay_on_grid(self):
        for dims in ((1080, 1920), (1920, 1080), (1000, 1000), (1334, 750), (640, 480)):
            w, h = motion_reference.canvas(*dims)
            self.assertEqual((w % 32, h % 32), (0, 0))
            self.assertLessEqual(w * h, motion_reference.AREA)
            self.assertGreater(min(w, h), 0)

    def test_phone_rotation_and_anamorphic_fit(self):
        rotated = dict(width=1920, height=1080, side_data_list=[{'rotation': -90}])
        box_w, box_h, iw, ih = motion_reference.fit(rotated)
        self.assertLess(box_w, box_h)
        self.assertLessEqual(iw, box_w)
        self.assertLessEqual(ih, box_h)
        self.assertAlmostEqual(iw / ih, 9 / 16, places=2)
        _, _, iw, ih = motion_reference.fit(dict(width=720, height=576, sample_aspect_ratio='16:15'))
        self.assertAlmostEqual(iw / ih, 4 / 3, places=2)

    def test_phone_video_rotation_is_applied_only_once(self):
        self.make_clip(fps=25)
        studio.ff('ffmpeg', '-i', self.base/'动作.mp4', '-map', '0:v:0', '-c', 'copy',
                  '-metadata:s:v:0', 'rotate=90', self.base/'portrait.mov')
        self.raw['assets']['motion'] = 'portrait.mov'
        p = engine.plan(self.raw, self.base)
        w, h = p['motion']['canvas']
        self.assertLess(w, h)
        self.assertTrue(motion_reference.native(*motion_reference.probe(self.base/p['motion']['file']), 73))

    def test_malformed_assets_are_rejected_before_conversion(self):
        with self.assertRaisesRegex(ValueError, 'assets'):
            engine.plan(dict(self.raw, assets=None), self.base)
        with self.assertRaisesRegex(ValueError, 'ref1'):
            engine.plan(dict(self.raw, assets={'ref1':'', 'motion':'none.mp4'}), self.base)

    def test_native_source_is_byte_preserved_and_corrupt_staging_refused(self):
        self.make_clip()
        first = engine.plan(self.raw, self.base)
        slot = first['motion']['file']
        archived = self.base / slot
        self.raw['assets']['motion'] = slot
        again = engine.plan(self.raw, self.base)
        self.assertEqual(first['graph'], again['graph'])
        self.assertEqual(again['motion']['source_sha256'], archived.stem)
        archived.write_bytes(b'corrupt')
        self.raw['assets']['motion'] = '动作.mp4'
        with self.assertRaisesRegex(ValueError, '摘要不一致'):
            engine.plan(self.raw, self.base)
        self.assertEqual(archived.read_bytes(), b'corrupt')

    def test_explicit_prompt_requires_both_labels(self):
        self.make_clip()
        self.raw.pop('shot')
        self.raw['prompt'] = 'Follow <Picture 1>.'
        with self.assertRaisesRegex(ValueError, 'Video 1'):
            engine.plan(self.raw, self.base)
        self.raw['prompt'] += ' Copy the motion in <Video 1>.'
        g = engine.plan(self.raw, self.base)['graph']
        self.assertEqual(g['16']['inputs']['value'], self.raw['prompt'])
