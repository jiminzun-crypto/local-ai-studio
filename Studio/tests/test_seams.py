"""离线接缝回归。工程和摘要只存在于内存，FFmpeg 集成用例使用 lavfi 管道。"""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

import numpy as np

STUDIO = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(STUDIO), *sys.path]):
    import core
    import delivery
    import seams


def shot(key, **assets):
    return dict(id=key, type="video", shot="离线测试", seed=1, seconds=3, assets=assets)


def image(key):
    return dict(id=key, type="image", prompt="引导图", seed=1)


class Seams(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, "path", [str(STUDIO), *sys.path]))
        self.p = STUDIO / "内存作品"
        self.hashes = {}
        self.documents = {}
        self.enterContext(patch.object(Path, "is_file", lambda path: str(path) in self.hashes))
        self.enterContext(patch.object(core, "read", lambda path: self.documents[str(path)]))
        for module in (core, delivery):
            self.enterContext(patch.object(module, "sha", lambda path: self.hashes[str(path)]))
        self.enterContext(patch.object(core, "write", side_effect=AssertionError("禁止写盘")))
        self.probe = self.enterContext(patch.object(seams, "_probe"))
        self.windows = self.enterContext(patch.object(seams, "_windows"))

    def file(self, name):
        path = str(self.p / name)
        self.hashes[path] = core.sign(name)
        return path

    def project(self, steps, keys, counts=None, audio=True, post=None):
        self.plan = dict(steps=steps, deliver=keys, ratio="16:9", post=post or {})
        self.documents[str(self.p / core.PLAN)] = self.plan
        self.m = dict(takes={}, deliveries=[], mode="auto")
        self.streams = {}
        for s in steps:
            k = s["id"]
            video = s["type"] == "video"
            take = dict(version=k+"-v1", status="done", review="checked",
                        signature=core.fingerprint(self.p, s, self.plan),
                        parents={core.dep(x): core.current(self.m, core.dep(x))["version"]
                                 for x in core.sources(s) if core.dep(x)})
            take["output"] = self.file(k + (".mp4" if video else ".png"))
            if video:
                n = (counts or {}).get(k, 72)
                self.streams[take["output"]] = (n, 32000)
                take.update(seconds=n/24, first=self.file(k+"-first.png"), last=self.file(k+"-last.png"))
            take["hashes"] = {a: self.hashes[take[a]] for a in ("output", "first", "last") if a in take}
            self.m["takes"][k] = [take]
        _, ids, pending, sig = delivery.selected(self.p, self.m)
        self.assertFalse(pending)
        meta = None
        if ids[keys[0]]["type"] == "video":
            total = sum(self.streams[core.current(self.m, k)["output"]][0] for k in keys)
            self.movie = self.file("07_交付/整片_仅限内部研究_待审核.mp4")
            self.streams[self.movie] = (total, 32000 if audio else None)
            meta = dict(frames=total, fps=24, audio=["aac"] if audio else None)
            files = [self.movie]
        else:
            files = [self.file(f"07_交付/{k}.png") for k in keys]
        manifest = self.file("06_审核/manifest.json")
        self.documents[manifest] = deepcopy(dict(plan=self.plan, files=files, video=meta,
                                               takes={k: v[-1] for k, v in self.m["takes"].items()}))
        self.d = dict(files=files, manifest=manifest, signature=sig, version="v1", video=meta,
                      hashes={x: self.hashes[x] for x in files + [manifest]})
        self.m["deliveries"].append(self.d)
        self.probe.side_effect = lambda path: self.streams[str(path)]

        def blank(movie, cuts, rate=None):
            self.assertEqual(str(movie), self.movie)
            if rate:
                return np.zeros((len(cuts), 2, rate // 4, 2), dtype=np.float32)
            return np.zeros((len(cuts), 8, 2, 2, 3), dtype=np.uint8)

        self.windows.side_effect = blank

    def inspect(self, status):
        before = deepcopy((self.m, self.documents, self.hashes))
        result = seams.inspect_cuts(self.p, self.m)
        self.assertEqual((self.m, self.documents, self.hashes), before)
        self.assertEqual(result["status"], status, result)
        json.dumps(result, ensure_ascii=False, allow_nan=False)
        return result["cuts"]

    def test_edit_order_reverse_forward_repeat_and_batch_sampling(self):
        self.project([shot("B"), shot("A", last="@B.first"), shot("C", first="@B.last")],
                     ["A", "B", "C", "A"], counts={"A": 73, "B": 95})
        rows = self.inspect("checked")
        self.assertEqual([r["frame"] for r in rows], [73, 168, 240])
        self.assertEqual([r["connection"] for r in rows], ["reverse", "tail", "cut"])
        self.assertEqual(rows[0]["time_s"], 3.041667)
        self.assertIn("反向", rows[0]["link"])
        self.assertIn("前镜实际尾帧", rows[1]["link"])
        self.assertIn("未发现", rows[2]["link"])
        self.assertEqual(rows[0]["audio"]["delta_db"], 0)
        self.assertTrue(all(not r["hints"] for r in rows))
        self.assertEqual(self.probe.call_count, 4)
        self.assertEqual(self.windows.call_count, 2)
        for call in self.windows.call_args_list:
            self.assertEqual(call.args, (Path(self.movie), [73, 168, 240]))

    def test_shared_image_no_audio_and_unrelated_middle_guide(self):
        self.project([image("K"), shot("A", last="@K"), shot("B", first="@K"),
                      dict(shot("C", first="@B.first"), guides=[dict(frame=32, image="@B.last")])],
                     ["A", "B", "C"], audio=False, post={"silent": True})
        a, b = self.inspect("checked")
        self.assertIn("共用引导图", a["link"])
        self.assertEqual(a["connection"], "shared")
        self.assertIn("未发现", b["link"])
        self.assertIsNone(a["audio"])
        self.windows.assert_called_once()

    def test_shared_content_at_different_paths(self):
        src, copy = self.file("a.png"), self.file("b.png")
        self.hashes[copy] = self.hashes[src]
        self.project([shot("A", last=src), shot("B", first=copy)], ["A", "B"])
        self.assertIn("共用引导图", self.inspect("checked")[0]["link"])

    def test_absolute_endpoint_paths_and_not_every_dependency_is_a_join(self):
        self.project([shot("A"), shot("B", first=str(self.p / "A-last.png")),
                      shot("C", last="@B.last")], ["A", "B", "C"])
        a, b = self.inspect("checked")
        self.assertEqual(a["connection"], "tail")
        self.assertEqual(b["connection"], "cut")

    def test_empty_image_and_single_shot_do_not_decode(self):
        self.m = {"deliveries": []}
        self.assertEqual(self.inspect("skipped"), [])
        self.project([image("K"), image("L")], ["K", "L"])
        self.assertEqual(self.inspect("skipped"), [])
        self.project([shot("A")], ["A"])
        self.assertEqual(self.inspect("skipped"), [])
        self.probe.assert_not_called()
        self.windows.assert_not_called()

    def test_stale_signature_review_post_and_digests_precede_any_media_read(self):
        for case in ("signature", "pending", "post", "movie", "manifest", "missing", "order", "escape"):
            with self.subTest(case=case):
                track = self.file("mix.wav")
                self.project([shot("A"), shot("B")], ["A", "B"], post={"tracks": [{"file": track}]})
                if case == "signature":
                    self.d["signature"] = "旧版"
                elif case == "pending":
                    core.current(self.m, "A")["review"] = "pending"
                elif case == "post":
                    self.hashes[track] = "新混音"
                elif case in ("movie", "manifest"):
                    self.hashes[self.movie if case == "movie" else self.d["manifest"]] = "内容变化"
                elif case == "missing":
                    del self.d["hashes"][self.movie]
                elif case == "order":
                    self.documents[self.d["manifest"]]["plan"]["deliver"].reverse()
                else:
                    self.d["hashes"][self.file("../越界.mp4")] = "x"
                self.assertEqual(self.inspect("unavailable"), [])
        self.probe.assert_not_called()
        self.windows.assert_not_called()

    def test_bad_timeline_or_incomplete_samples_never_give_partial_results(self):
        self.project([shot("A"), shot("B")], ["A", "B"])
        self.streams[self.movie] = (142, 32000)
        self.assertEqual(self.inspect("unavailable"), [])
        self.d["video"]["frames"] = 142
        self.documents[self.d["manifest"]]["video"]["frames"] = 142
        self.assertEqual(self.inspect("unavailable"), [])
        self.windows.assert_not_called()
        self.project([shot("A"), shot("B")], ["A", "B"])
        self.windows.side_effect = ValueError("采样缺帧")
        self.assertEqual(self.inspect("unavailable"), [])

    def test_consistent_fast_motion_and_near_silence(self):
        pixels = (np.arange(8, dtype=np.uint8) * 32).reshape(8, 1, 1, 1)
        sound = np.zeros((2, 6000, 2), dtype=np.float32)
        sound[1] = .0001
        row = seams._measure("A", "B", 72, "tail", pixels, sound)
        self.assertEqual(row["video"]["ratio"], 1)
        self.assertEqual(row["hints"], [])


class Metadata(unittest.TestCase):
    def test_require_frame_counts_and_studio_timing_without_full_decode(self):
        video = dict(codec_type="video", nb_frames="73", avg_frame_rate="24/1",
                     r_frame_rate="24/1", start_time="0.000000", duration="3.041667")
        with patch.object(seams, "_run") as run:
            run.return_value = json.dumps(dict(streams=[video]))
            self.assertEqual(seams._probe("分镜.mp4"), (73, None))
            self.assertNotIn("-count_frames", run.call_args.args)
            run.return_value = json.dumps(dict(streams=[video, dict(codec_type="audio", sample_rate="32000")]))
            self.assertEqual(seams._probe("交付.mp4"), (73, 32000))
            for invalid in (dict(nb_frames="N/A"), dict(r_frame_rate="30/1"), dict(start_time="0.5")):
                run.return_value = json.dumps(dict(streams=[video | invalid]))
                with self.assertRaises(ValueError):
                    seams._probe("分镜.mp4")


@unittest.skipUnless(shutil.which("ffmpeg"), "本机没有 FFmpeg")
class OfflineFilters(unittest.TestCase):
    def test_frame_accurate_cut_opposite_stereo_and_intentional_hard_cut(self):
        # 用本地信号源替换 -i，不生成磁盘素材。第 73 帧变白，左右反相的声音同时下降 20 dB。
        run = seams._run

        def source(*args):
            i = args.index("-i")
            self.assertEqual(args[i+1], "交付.mp4")
            if "-af" in args:
                tone = "if(lt(n,97333),0.1,0.01)*sin(2*PI*14000*t)"
                signal = f"aevalsrc='{tone}|-{tone}':s=32000:d=73"
            else:
                signal = "color=black:s=64x64:r=24:d=73,drawbox=color=white:t=fill:enable='gte(n,73)'"
            return run(*args[:i], "-f", "lavfi", "-i", signal, *args[i+2:])

        cuts = [73 + 72*i for i in range(23)]  # 一批 24 镜，只调用两次 FFmpeg
        with patch.object(seams, "_run", side_effect=source) as ffmpeg:
            v = seams._windows("交付.mp4", cuts)
            s = seams._windows("交付.mp4", cuts, rate=32000)
            self.assertEqual(ffmpeg.call_count, 2)
        first = seams._measure("A", "B", 73, "cut", v[0], s[0])
        self.assertGreater(first["video"]["mae"], 240)
        self.assertEqual(first["audio"]["left_dbfs"], -23.01)
        self.assertEqual(first["audio"]["delta_db"], -20)
        self.assertEqual(len(first["hints"]), 2)
        self.assertEqual(seams._measure("Y", "Z", cuts[-1], "cut", v[-1], s[-1])["hints"], [])
        with patch.object(seams, "_run", return_value=b""):
            with self.assertRaisesRegex(ValueError, "采样长度"):
                seams._windows("交付.mp4", [73])


if __name__ == "__main__":
    unittest.main()
