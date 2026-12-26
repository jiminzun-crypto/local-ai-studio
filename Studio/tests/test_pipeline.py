"""Windows 离线验收。项目根目录运行
python -B -X utf8 -m unittest discover -s Studio/tests -p test_pipeline.py -v

保留真实的命令解析、Windows 文件锁、状态落盘、摘要和图片预检。
所有工程、部署目录、回执和素材都在临时目录，禁止 HTTP 和子进程。
"""
from contextlib import chdir
from copy import deepcopy
import json
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image


STUDIO = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(STUDIO), *sys.path]):
    import core
    import backends
    import delivery
    import main
    import qwen_plan


def image(key="A", **fields):
    return {"id": key, "type": "image", "prompt": "离线测试图", "seed": 1, **fields}


def shot(key="V", **fields):
    return {"id": key, "type": "video", "shot": "测试镜头", "seed": 2, "seconds": 3, **fields}


def png(path, color="navy", size=(32, 32)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)


def template(kind):
    """最小的自包含 Q21 节点图。不读取机器上部署的模板或示例图片。"""
    def node(name, **inputs):
        return {"class_type": name, "inputs": inputs}

    graph = {
        "model": node("Q21LocalModels"),
        "vae": node("VAELoader"),
        "prompt": node("Q21Prompt", clip=["model", 1], prompt="模板占位"),
        "noise": node("RandomNoise", noise_seed=0),
        "sample": node("Q21Turbo", model=["model", 0], positive=["prompt", 0],
                       noise=["noise", 0], latent=["canvas", 0]),
        "decode": node("VAEDecode", samples=["sample", 0], vae=["vae", 0]),
        "save": node("SaveImage", images=["decode", 0], filename_prefix="demo"),
    }
    if kind == "Create":
        graph["canvas"] = node("Q21Canvas")
    else:
        graph["81"] = node("LoadImage", image="demo.png")
        graph["refs"] = node("Q21References", image_1=["81", 0], vae=["vae", 0],
                             main_side=384, aux_side=256)
        graph["prompt"]["inputs"]["refs"] = ["refs", 0]
        graph["sample"]["inputs"]["latent"] = ["refs", 1]
        if kind == "Edit":
            graph["keep"] = node("Q21Preserve", edited=["decode", 0], source=["81", 0],
                                 mask=["81", 1], masked_only=False)
            graph["save"]["inputs"]["images"] = ["keep", 0]
        else:
            graph["82"] = node("LoadImage", image="aux-demo.png")
            graph["refs"]["inputs"]["image_2"] = ["82", 0]
    return graph


class OfflineStudio(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(chdir(self.root))
        self.enterContext(patch.object(sys, "path", [str(STUDIO), *sys.path]))
        self.p = self.root / "作品 A"
        self.gpu = core.gpu
        for obj, name in ((socket.socket, "connect"), (socket, "create_connection"),
                          (subprocess, "Popen"), (core.time, "sleep"),
                          (self.gpu, "snapshot"), (self.gpu, "wait_idle"),
                          (self.gpu, "submit"), (core, "queues"), (core, "runcli"),
                          (delivery, "runcli")):
            self.mock(obj, name, side_effect=AssertionError(f"禁止外部调用 {name}"))

        # core 的路径常量由各模块通过 import * 复制，逐个重定向。
        paths = dict(ROOT=self.root, H=self.root/"H", V=self.root/"V", Q=self.root/"Q",
                     D=self.root/"D"/"portable", C=self.root/"C", T=self.root/"T",
                     DEST=self.root/"H3")
        for module in (core, backends, delivery, main):
            self.enterContext(patch.multiple(module, **paths))
        self.enterContext(patch.object(self.gpu, "LOCK_FILE", self.root/"gpu.lock"))
        self.enterContext(patch.multiple(qwen_plan, COMFY=core.C, PORTABLE=core.D,
                                         TEMPLATES=core.T))
        for kind in ("Create", "Edit", "Reference"):
            core.write(core.T/f"Q21_{kind}.json", template(kind))
        self.mock(backends, "deploy", return_value={"fake": {"match": True, "hash": "ok"}})
        self.mock(backends, "emit")
        self.queues = self.mock(backends, "queues", return_value={})
        self.runner = self.mock(backends, "runcli", side_effect=self.preflight)
        self.submit = self.mock(self.gpu, "submit_qwen", side_effect=self.fake_submit)
        self.request = self.mock(self.gpu, "_request", side_effect=self.history)
        self.jobs = {}

    def mock(self, obj, name, **kwargs):
        return self.enterContext(patch.object(obj, name, **kwargs))

    def cli(self, op, *args, project=None):
        argv = ["main.py", op, str(project or self.p), *args]
        with patch.object(sys, "argv", argv):
            return main.main()

    def project(self, *steps, mode="auto", deliver=None, **options):
        self.cli("init", "--brief", "临时作品", "--mode", mode)
        self.plan = core.read(self.p/core.PLAN)
        self.plan.update(steps=list(steps), deliver=deliver if deliver is not None
                         else [steps[-1]["id"]], **options)
        self.save()

    def save(self):
        core.write(self.p/core.PLAN, self.plan)

    def take(self, key="A"):
        return core.current(core.state(self.p), key)

    def review(self, key="A", decision="checked", note="已核对"):
        return self.cli("review", key, "--decision", decision, "--note", note)

    def preflight(self, folder, cmd, base, log):
        self.assertEqual(cmd[1], "qwen-plan")
        self.assertEqual(cmd[2], folder/"api.json")
        return qwen_plan.prepare(cmd[2])[1]

    def fake_submit(self, api):
        # 回执与历史分离，模拟已提交但调用方丢失响应的窗口。
        pid = f"q-{len(self.jobs) + 1}"
        size = core.read(api.parent/"preflight.json")["output_size"]
        item = {"subfolder": "synthetic", "filename": pid + ".png"}
        png(core.C/"output"/item["subfolder"]/item["filename"], (len(self.jobs), 0, 0), size)
        self.jobs[pid] = {"status": {"status_str": "success"},
                          "outputs": {"save": {"images": [item]}}}
        return {"prompt_id": pid}

    def history(self, port, route):
        self.assertEqual(port, 8190)
        self.assertTrue(route.startswith("history/"))
        pid = route.split("/")[1]
        return {pid: self.jobs[pid]}


class WorkspaceTests(OfflineStudio):
    def test_scope_audit_config_and_list(self):
        self.project(image(),shot("a1",assets={"first":"@A"}),shot("a2",assets={"first":"@a1.last"}),shot("b"))
        self.assertEqual(self.cli('impact','A')['downstream'],['a1','a2'])
        self.assertEqual(self.cli('impact','a2')['unchanged'],['A','a1','b'])
        self.assertEqual(self.cli('audit')['submitted'],0)
        self.assertEqual(self.cli('list')[0]['path'],str(self.p))
        self.cli('configure','--mode','step','--retries','1','--note','本测试要求逐项确认')
        self.assertEqual(self.cli('plan')['mode'],'step')
        self.assertEqual(self.cli('plan')['budget_retries'],1)
        with self.assertRaises(ValueError):self.cli('configure','--retries','-1','--note','bad')
    def test_non_project_never_creates_lock(self):
        with self.assertRaises(ValueError):
            self.cli("check",project=self.root)
        self.assertFalse((self.root/".studio.lock").exists())

    def test_plan_and_status_are_read_only_from_an_unrelated_cwd(self):
        self.project(image(), shot(assets={"first": "@A"}))
        before = {f: f.read_bytes() for f in self.p.rglob("*") if f.is_file()}
        for op in ("plan", "status"):
            info = self.cli(op)
            self.assertEqual(Path(info["project"]), self.p)
            self.assertEqual(info["steps"], {"A": "new", "V": "blocked"})
            self.assertEqual(info["remaining_images"], 1)
            self.assertEqual(info["remaining_video_seconds"], 3)
        self.assertEqual({f: f.read_bytes() for f in self.p.rglob("*") if f.is_file()}, before)
        self.assertFalse((self.root/"project.json").exists())
        self.queues.assert_not_called()
        self.runner.assert_not_called()
        self.submit.assert_not_called()
        self.request.assert_not_called()

    def test_independent_projects_lock_and_nonempty_init(self):
        self.project(image())
        other = self.root/"作品 B"
        self.cli("init", "--brief", "另一作品", project=other)
        before = (other/"project.json").read_bytes()
        self.assertNotEqual(core.state(self.p)["id"], core.state(other)["id"])
        with self.assertRaises(ValueError):
            self.cli("init", "--brief", "覆盖", project=other)
        with core.lock(self.p):
            with self.assertRaisesRegex(ValueError, "正在处理"):
                self.cli("run")
            with core.lock(other):
                self.assertEqual(self.cli("status", project=other)["steps"], {})
        self.submit.assert_not_called()
        self.cli("run")
        self.assertTrue(Path(self.take()["output"]).is_relative_to(self.p))
        self.assertEqual((other/"project.json").read_bytes(), before)

    def test_reject_sibling_traversal_and_windows_aliases_before_submission(self):
        self.project(image())
        sibling = self.root/"作品 A-副本"
        for part in (sibling, Path("..")/sibling.name, Path("nested/../../outside")):
            with self.subTest(path=part), self.assertRaisesRegex(ValueError, "越界"):
                core.child(self.p, part)
        for key in ("../outside", r"..\outside", "a:b", "NUL", "com1", "A."):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.plan.update(steps=[image(key)], deliver=[key])
                self.save()
                self.cli("run")
        self.plan.update(steps=[image("Shot"), image("shot")], deliver=["Shot"])
        self.save()
        with self.assertRaisesRegex(ValueError, "重复"):
            self.cli("run")
        self.assertFalse(sibling.exists())
        self.queues.assert_not_called()
        self.submit.assert_not_called()

    def test_invalid_dependencies_never_reach_backend(self):
        self.project(image())
        for steps in ([image(refs=["@B"]), image("B")], [image(refs=["@A"])],
                      [image(), image("B", refs=["@A.last"])],
                      [shot(), image(refs=["@V"])], [shot(), image(refs=["@V.output"])]):
            with self.subTest(steps=steps), self.assertRaises(ValueError):
                self.plan.update(steps=steps, deliver=[steps[-1]["id"]])
                self.save()
                self.cli("run")
        self.runner.assert_not_called()
        self.queues.assert_not_called()
        self.assertEqual(core.state(self.p)["takes"], {})

    def test_archive_rejects_out_of_project_take_directory(self):
        self.project(image())
        self.cli("run")
        self.review(decision="rejected")
        m = core.state(self.p)
        core.current(m, "A")["directory"] = "../outside"
        core.store(self.p, m)
        with self.assertRaisesRegex(ValueError, "越界"):
            self.cli("archive", "--apply")
        self.assertFalse((self.p/"archive").exists())


class DependencyTests(OfflineStudio):
    def test_only_changed_asset_and_descendants_get_new_versions(self):
        external = self.root/"素材.png"
        png(external)
        original = external.read_bytes()
        self.project(image(refs=[str(external)]), image("B", refs=["@A"]),
                     image("C", refs=["@B"]), image("X"), deliver=["C", "X"])
        for key in "ABCX":
            self.cli("run", "--only", key)
            self.review(key)
        old = {k: self.take(k) for k in "ABCX"}
        self.assertEqual(external.read_bytes(), original)
        staged = core.C/"input"/"Studio"/core.state(self.p)["id"]/(core.sha(external) + ".png")
        self.assertEqual(staged.read_bytes(), original)
        png(external, "white")  # 同一路径，只有内容变化
        self.assertEqual(staged.read_bytes(), original)
        self.assertEqual(self.cli("status")["steps"],
                         {"A": "stale", "B": "blocked", "C": "blocked", "X": "done"})
        for key, downstream in (("A", "B"), ("B", "C"), ("C", None)):
            self.cli("run", "--only", key)
            self.assertNotEqual(self.take(key)["version"], old[key]["version"])
            self.assertEqual(self.take(key)["review"], "pending")
            if downstream:
                self.assertEqual(self.cli("status")["steps"][downstream], "stale")
            self.review(key)
        self.cli("run")
        self.assertEqual(self.submit.call_count, 7)
        self.assertEqual(self.take("X"), old["X"])
        self.assertEqual(self.take("C")["parents"], {"B": self.take("B")["version"]})
        for take in old.values():
            self.assertEqual(core.sha(take["output"]), take["hashes"]["output"])

    def test_changed_child_leaves_parents_and_siblings_current(self):
        self.project(image(), image("B", refs=["@A"]), image("X", refs=["@A"]))
        self.cli("run", "--only", "A")
        self.review()
        self.cli("run")
        self.plan["steps"][1]["seed"] += 1
        self.save()
        self.assertEqual(self.cli("status")["steps"], {"A": "done", "B": "stale", "X": "done"})
        with self.assertRaises(ValueError):
            self.review("B")
        self.cli("run")
        self.assertEqual(self.submit.call_count, 4)
        Path(self.take()["output"]).write_bytes(b"damaged")
        self.assertEqual(self.cli("status")["steps"],
                         {"A": "damaged", "B": "blocked", "X": "blocked"})
        with self.assertRaises(ValueError):
            self.cli("run")
        self.assertEqual(self.submit.call_count, 4)


class ReviewTests(OfflineStudio):
    def test_only_reviews_one_version_and_blocks_video_until_all_images_checked(self):
        self.project(image(), image("B"), shot(assets={"first": "@A"}))
        with self.assertRaises(ValueError):
            self.review()
        self.assertEqual(self.cli("run"), {"inspect": "A", "before": "V"})
        with self.assertRaises(ValueError):
            self.review(note="   ")
        result = self.review(note="构图符合要求")
        self.assertEqual(result["version"], self.take()["version"])
        self.assertEqual(self.take()["reviews"][0]["note"], "构图符合要求")
        self.assertEqual(self.take("B")["review"], "pending")
        self.assertEqual(self.cli("run", "--only", "V"), {"inspect": ["B"], "before": "V"})
        self.assertEqual(self.submit.call_count, 2)
        self.assertIsNone(self.take("V"))

    def test_checked_does_not_unlock_explicit_user_gate_or_allow_delivery(self):
        self.project(image(gate=True), image("B"), deliver=["A"])
        wait = {"wait_for_user": "A"}
        self.assertEqual(self.cli("run"), wait)
        self.review()
        self.assertEqual(self.cli("run", "--only", "B"), wait)
        self.assertEqual(self.cli("resume"), wait)
        self.assertEqual(self.cli("check")["pending"], {"A": "review"})
        with self.assertRaises(ValueError):
            self.cli("deliver")
        self.assertEqual(self.submit.call_count, 1)
        self.review(decision="accepted", note="用户确认通过")
        with self.assertRaises(ValueError):
            self.review(decision="checked")
        self.assertEqual([r["decision"] for r in self.take()["reviews"]], ["checked", "accepted"])
        self.assertTrue(self.cli("check")["ready"])
        self.cli("run", "--only", "B")
        self.assertEqual(self.submit.call_count, 2)
        self.plan["steps"][0]["seed"] += 1
        self.save()
        self.assertEqual(self.cli("run"), wait)
        self.assertEqual(self.take()["review"], "pending")
        self.assertFalse(self.cli("check")["ready"])
        self.assertEqual(core.state(self.p)["takes"]["A"][0]["review"], "accepted")

    def test_step_mode_requires_acceptance_for_each_item(self):
        self.project(image(), image("B"), mode="step")
        self.assertEqual(self.cli("run", "--only", "B"), {"wait_for_user": "A"})
        self.submit.assert_not_called()
        self.assertEqual(self.cli("run"), {"wait_for_user": "A"})
        self.review(decision="accepted")
        self.assertEqual(self.cli("run"), {"wait_for_user": "B"})
        self.review("B")
        self.assertFalse(self.cli("check")["ready"])
        self.review("B", "accepted")
        self.assertTrue(self.cli("check")["ready"])
        self.assertEqual(self.submit.call_count, 2)

    def test_retries_require_edits_and_count_failures_and_rejections_per_item(self):
        self.project(image(), image("B"))
        self.assertEqual(core.state(self.p)["retry_limit"], 2)
        self.submit.side_effect = self.gpu.QueueError("模拟提交前失败")
        with self.assertRaises(self.gpu.QueueError):
            self.cli("run", "--only", "A")
        self.assertEqual(self.take()["status"], "failed")
        self.submit.side_effect = self.fake_submit
        with self.assertRaisesRegex(ValueError, "原样重投"):
            self.cli("resume", "--only", "A")
        for seed in (2, 3):
            self.plan["steps"][0]["seed"] = seed
            self.save()
            self.cli("run", "--only", "A")
            self.review(decision="rejected", note="需修改")
            with self.assertRaisesRegex(ValueError, "原样重投"):
                self.cli("run", "--only", "A")
        self.plan["steps"][0]["seed"] = 4
        self.save()
        with self.assertRaisesRegex(ValueError, "重试预算"):
            self.cli("run", "--only", "A")
        self.assertEqual(self.submit.call_count, 3)
        self.assertEqual(len(core.state(self.p)["takes"]["A"]), 3)
        self.cli("run", "--only", "B")
        self.assertEqual(self.take("B")["status"], "done")

    def test_checked_version_resets_previous_failures(self):
        self.project(image())
        m = core.state(self.p)
        m["retry_limit"] = 1
        core.store(self.p, m)
        for seed, decision in enumerate(("rejected", "checked", "rejected", "accepted"), 1):
            self.plan["steps"][0]["seed"] = seed
            self.save()
            self.cli("run")
            self.review(decision=decision)
        self.assertEqual(self.submit.call_count, 4)


class QwenRecoveryTests(OfflineStudio):
    def test_receipt_on_disk_before_pid_checkpoint_recovers_once(self):
        self.project(image())

        def interrupt(path, data):
            core.write(path, data)
            if path.name == "receipt.json":
                self.assertEqual(self.take()["status"], "submitting")
                raise OSError("回执落盘后中断")

        with patch.object(backends, "write", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "回执落盘"):
                self.cli("run")
        old = self.take()
        self.assertNotIn("pid", old)
        self.request.assert_not_called()
        with self.assertRaises(ValueError):
            self.cli("run")
        self.cli("resume")
        self.cli("resume")
        self.cli("run")
        self.submit.assert_called_once()
        self.queues.assert_called_once()
        self.request.assert_called_once_with(8190, "history/q-1")
        self.assertEqual(self.take()["version"], old["version"])
        self.assertEqual(self.take()["pid"], "q-1")
        self.assertEqual(self.take()["status"], "done")
        self.assertNotIn("error", self.take())
        self.assertEqual(len(core.state(self.p)["takes"]["A"]), 1)

    def test_missing_history_keeps_pid_and_resume_requires_original_request(self):
        self.project(image())
        self.request.side_effect = [{}, {"queue_running": [], "queue_pending": []}]
        with self.assertRaisesRegex(ValueError, "队列与历史"):
            self.cli("run")
        self.assertEqual(self.take()["status"], "running")
        self.assertEqual(self.take()["pid"], "q-1")
        self.plan["steps"][0]["seed"] += 1
        self.save()
        with self.assertRaisesRegex(ValueError, "原配方"):
            self.cli("resume")
        self.assertEqual(self.request.call_count, 2)
        self.plan["steps"][0]["seed"] -= 1
        self.save()
        self.request.side_effect = self.history
        self.cli("resume", "--only", "A")
        self.assertEqual(self.take()["status"], "done")
        self.submit.assert_called_once()
        self.queues.assert_called_once()

    def test_unknown_submission_without_receipt_is_never_retried(self):
        self.project(image())
        self.submit.side_effect = self.gpu.SubmissionUnknown("模拟丢失响应")
        with self.assertRaises(self.gpu.SubmissionUnknown):
            self.cli("run")
        for op in ("run", "resume", "resume"):
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.cli(op)
        self.assertEqual(self.take()["status"], "submitting")
        self.submit.assert_called_once()
        self.request.assert_not_called()
        self.assertEqual(len(core.state(self.p)["takes"]["A"]), 1)

    def test_refuse_escaped_resume_directory_and_history_output(self):
        self.project(image())
        self.request.side_effect = ConnectionError("模拟断线")
        with self.assertRaises(ConnectionError):
            self.cli("run")
        m = core.state(self.p)
        take = core.current(m, "A")
        folder = take["directory"]
        take["directory"] = "../other"
        core.store(self.p, m)
        with self.assertRaisesRegex(ValueError, "越界"):
            self.cli("resume")
        self.request.assert_called_once()
        take["directory"] = folder
        core.store(self.p, m)
        self.jobs["q-1"]["outputs"]["save"]["images"][0]["subfolder"] = "../input"
        self.request.side_effect = self.history
        with self.assertRaisesRegex(ValueError, "越界"):
            self.cli("resume")
        self.assertFalse((self.p/folder/"image.png").exists())
        self.submit.assert_called_once()


class H3RecoveryTests(OfflineStudio):
    record = "20261201_123456_abcde"

    def interrupt_video(self, checkpoint):
        """模拟 direct.py 已接收任务，父进程在不同落盘时机与它失联。"""
        self.project(shot())
        self.dest = core.DEST/self.record

        def direct(folder, cmd, base, log, callback=None):
            self.assertEqual(cmd[0], "direct.py")
            if cmd[1] == "plan":
                return {"goal": 72}
            self.assertEqual(cmd[1], "run")
            self.assertEqual(self.take("V")["status"], "submitting")
            event = {"id": self.record, "stage": "生成中"}
            core.write(self.dest/"recipe.json", core.read(cmd[2]))
            core.write(self.dest/"record.json", dict(event, goal=72, pid="h3-1"))
            if checkpoint == "callback":
                callback(event)
                self.assertEqual(self.take("V")["record"], self.record)
            if checkpoint == "log":
                (folder/log).write_text("progress\n" + json.dumps(event) + "\n{", encoding="utf8")
            raise ConnectionError("模拟 H3 中断")

        self.runner.side_effect = direct
        with self.assertRaisesRegex(ConnectionError, "H3 中断"):
            self.cli("run")
        self.runner.side_effect = self.resume_video

    def resume_video(self, folder, cmd, base, log, callback=None):
        self.assertEqual(cmd, ["direct.py", "resume", self.record])
        self.assertEqual(self.take("V")["record"], self.record)
        rec = core.read(self.dest/"record.json")
        output = self.dest/(core.LABEL + ".mp4")
        output.write_bytes(b"synthetic video fixture")
        png(self.dest/"first.png")
        png(self.dest/"last.png", "white")
        rec.update(stage="待审核", output=str(output), review=str(self.dest/"review.jpg"),
                   settings={"mode": "text"}, environment={"torch": "offline"},
                   source={"sha256": core.sha(output), "decoded": ["video", "audio"]})
        core.write(self.dest/"record.json", rec)
        return rec

    def assert_single_run(self, resumed):
        actions = [c.args[1][1] for c in self.runner.call_args_list]
        self.assertEqual(actions, ["plan", "run"] + (["resume"] if resumed else []))
        self.queues.assert_called_once()
        self.submit.assert_not_called()

    def test_running_checkpoint_resumes_record_and_protects_tail_frame(self):
        self.interrupt_video("callback")
        old = self.take("V")
        self.assertEqual(old["status"], "running")
        with self.assertRaises(ValueError):
            self.cli("run")
        self.cli("resume")
        self.cli("resume")
        self.assert_single_run(True)
        take = self.take("V")
        self.assertEqual(take["version"], old["version"])
        self.assertEqual(take["status"], "done")
        self.assertEqual(take["pid"], "h3-1")
        self.assertEqual(set(take["hashes"]), {"output", "first", "last"})
        self.review("V")
        nxt = shot("W", assets={"first": "@V.last"}, guides=[{"frame": 24, "image": "@V.first"}])
        self.plan["steps"].append(nxt)
        self.save()
        spec = backends.video_spec(self.p, core.state(self.p), nxt, "16:9")
        self.assertEqual(spec["assets"]["first"], take["last"])
        self.assertEqual(spec["guides"][0]["image"], take["first"])
        Path(take["last"]).write_bytes(b"corrupt")
        self.assertEqual(self.cli("status")["steps"], {"V": "damaged", "W": "blocked"})

    def test_recover_record_from_partial_log_without_rerunning(self):
        self.interrupt_video("log")
        path=self.p/self.take("V")["directory"]/"direct.log"
        path.write_text("42\nnull\n"+path.read_text(encoding="utf8"),encoding="utf8")
        self.assertNotIn("record", self.take("V"))
        self.cli("resume", "--only", "V")
        self.assertEqual(self.take("V")["record"], self.record)
        self.assertEqual(self.take("V")["status"], "done")
        self.assert_single_run(True)

    def test_no_record_means_no_automatic_resubmission(self):
        self.interrupt_video("none")
        for op in ("run", "resume", "resume"):
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.cli(op)
        self.assert_single_run(False)
        self.assertEqual(self.take("V")["status"], "submitting")

    def test_mismatched_h3_recipe_cannot_be_adopted(self):
        self.interrupt_video("callback")
        recipe = core.read(self.dest/"recipe.json")
        recipe["seed"] += 1
        core.write(self.dest/"recipe.json", recipe)
        with self.assertRaisesRegex(ValueError, "记录和计划"):
            self.cli("resume")
        self.assert_single_run(False)

    def test_video_delivery_uses_existing_take_and_verifies_internal_draft(self):
        self.interrupt_video("callback")
        self.cli("resume")
        self.review("V")
        # 这里只检验对探测结果的判断和解码命令，不把假字节当作实际解码。
        streams = [{"codec_type": "video", "codec_name": "h264", "avg_frame_rate": "24/1",
                    "nb_frames": "72", "duration": "3", "width": 1024, "height": 576},
                   {"codec_type": "audio", "codec_name": "aac", "duration": "3",
                    "sample_rate": "32000", "channels": 2}]
        probe = {"format": {"format_name": "mov,mp4"}, "streams": streams}
        self.mock(subprocess, "check_output", return_value=json.dumps(probe).encode())
        decode = self.mock(subprocess, "run")
        item = self.cli("deliver")
        self.assertIn(core.LABEL, Path(item["files"][0]).name)
        self.assertEqual(core.read(item["manifest"])["usage"], core.LABEL)
        self.assertEqual(item["video"]["frames"], 72)
        self.assertTrue(self.cli("check")["delivery_current"])
        self.assertEqual(decode.call_count, 2)
        for invocation in decode.call_args_list:
            self.assertIn("-xerror", invocation.args[0])
            self.assertTrue(invocation.kwargs["check"])
        self.assert_single_run(True)


class DeliveryTests(OfflineStudio):
    def test_corrupt_archive_is_not_treated_as_valid(self):
        self.project(image())
        self.deliver_seed(1)
        self.deliver_seed(2)
        index=Path(self.cli("archive","--apply")["index"])
        core.write(index, {})
        with self.assertRaises(ValueError):
            self.cli("archive","--apply")
        self.assertEqual(core.read(index),{})
    def deliver_seed(self, seed):
        self.plan["steps"][0]["seed"] = seed
        self.save()
        self.cli("run")
        self.review()
        return self.cli("deliver")

    def test_idempotent_delivery_then_new_version_preserves_previous_files(self):
        self.project(image())
        first = self.deliver_seed(1)
        self.assertEqual(self.cli("deliver"), first)
        self.assertEqual(len(core.state(self.p)["deliveries"]), 1)
        self.assertEqual(self.cli("check")["verified_files"], 2)
        self.assertEqual(core.read(first["manifest"])["plan"], self.plan)
        self.assertTrue(Path(first["manifest"]).is_relative_to(self.p/"06_审核"))
        self.assertTrue(Path(first["files"][0]).is_relative_to(self.p/"07_交付"))
        second = self.deliver_seed(2)
        self.assertNotEqual(first["version"], second["version"])
        self.assertTrue(set(first["hashes"]).isdisjoint(second["hashes"]))
        self.assertEqual(core.state(self.p)["deliveries"], [first, second])
        for item in (first, second):
            for file, digest in item["hashes"].items():
                self.assertEqual(core.sha(file), digest)
        self.assertEqual(self.submit.call_count, 2)

    def test_existing_delivery_or_manifest_tampering_fails_without_repair(self):
        self.project(image())
        item = self.deliver_seed(1)
        for file in map(Path, item["hashes"]):
            with self.subTest(file=file.name):
                original = file.read_bytes()
                file.write_bytes(b"modified")
                for op in ("check", "deliver"):
                    with self.assertRaisesRegex(ValueError, "交付文件已更改"):
                        self.cli(op)
                    self.assertEqual(file.read_bytes(), b"modified")
                file.write_bytes(original)
        self.assertEqual(core.state(self.p)["deliveries"], [item])
        self.submit.assert_called_once()

    def test_delivery_version_collision_does_not_replace_old_content(self):
        self.project(image())
        first = self.deliver_seed(1)
        self.plan["steps"][0]["seed"] = 2
        self.save()
        self.cli("run")
        self.review()
        with patch.object(delivery, "tag", return_value=first["version"]):
            with self.assertRaises((FileExistsError, ValueError)):
                self.cli("deliver")
        self.assertEqual(core.state(self.p)["deliveries"], [first])
        for file, digest in first["hashes"].items():
            self.assertEqual(core.sha(file), digest)

    def test_archive_is_read_only_by_default_and_indexes_without_overwriting(self):
        self.project(image())
        first = self.deliver_seed(1)
        old = self.take()
        self.deliver_seed(2)
        before = {f: f.read_bytes() for f in self.p.rglob("*") if f.is_file()}
        preview = self.cli("archive")
        self.assertEqual(preview["history_count"], 1)
        self.assertGreater(preview["local_bytes"], 0)
        self.assertFalse((self.p/"archive").exists())
        index = Path(self.cli("archive", "--apply")["index"])
        self.assertTrue(index.is_relative_to(self.p/"archive"))
        data = core.read(index)
        self.assertEqual(data["past_deliveries"], [first])
        self.assertEqual([r["version"] for r in data["versions"]], [old["version"]])
        self.assertEqual(data["versions"][0]["hashes"], old["hashes"])
        with patch.object(delivery, "write", side_effect=AssertionError("重复写索引")):
            self.assertEqual(self.cli("archive", "--apply")["index"], str(index))
        for file, previous in before.items():
            self.assertEqual(file.read_bytes(), previous, file)
        self.deliver_seed(3)
        latest = Path(self.cli("archive", "--apply")["index"])
        self.assertNotEqual(latest, index)
        self.assertEqual(len(core.read(latest)["versions"]), 2)
        self.assertEqual(core.read(index), data)
        self.assertEqual(core.sha(old["output"]), old["hashes"]["output"])


class RGBWiringTests(OfflineStudio):
    def test_masked_edit_uses_decoder_rgb_and_rejects_bypasses(self):
        step = image(refs=["source.png"], mask="mask.png", feather=0)
        self.project(step)
        png(self.p/"source.png")
        png(self.p/"mask.png", "white")
        folder = self.p/"预检"
        api = backends.prepare_image(self.p, core.state(self.p), step, folder)
        graph, report = qwen_plan.prepare(api)
        self.assertEqual(report["output_size"], (32, 32))
        self.assertIn("mask", report)
        split = next(k for k, v in graph.items() if v["class_type"] == "SplitImageWithAlpha")
        self.assertEqual(graph[split]["inputs"], {"image": ["decode", 0]})
        self.assertEqual(graph["keep"]["inputs"]["edited"], [split, 0])
        self.assertEqual(graph["save"]["inputs"]["images"], ["keep", 0])
        for node, slot, wrong in ((split, "image", ["81", 0]), (split, "image", ["decode", 1]),
                                  ("keep", "edited", [split, 1]), ("keep", "edited", ["decode", 0]),
                                  ("save", "images", [split, 0])):
            with self.subTest(node=node, slot=slot, wrong=wrong):
                bad = deepcopy(graph)
                bad[node]["inputs"][slot] = wrong
                core.write(api, bad)
                with self.assertRaisesRegex(ValueError, "RGB|连线"):
                    qwen_plan.prepare(api)
        self.queues.assert_not_called()
        self.submit.assert_not_called()

    def test_split_without_preserve_is_invalid(self):
        self.project(image())
        api = backends.prepare_image(self.p, core.state(self.p), image(), self.p/"预检")
        graph = core.read(api)
        graph["split"] = {"class_type": "SplitImageWithAlpha", "inputs": {"image": ["decode", 0]}}
        core.write(api, graph)
        with self.assertRaisesRegex(ValueError, "RGB"):
            qwen_plan.prepare(api)
        self.submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
