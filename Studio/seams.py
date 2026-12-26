"""只读检查当前交付。frame 是从 0 开始的后镜首帧，提示不改变审核结论。"""
from fractions import Fraction
from itertools import accumulate
import json
import math
from pathlib import Path
import subprocess

import numpy as np

import core
import delivery


FPS = 24
SIDE = 4                   # 每侧 4 帧，得到 6 个镜内差值和 1 个跨镜差值
EDGE = 128
AUDIO_SIDE = 6             # 6 / 24 秒
LINKS = {                  # 与工作室分镜表的 connection 枚举一致
    "tail": "后镜首帧取自前镜实际尾帧",
    "reverse": "前镜尾帧取自后镜实际首帧（反向）",
    "shared": "前尾与后首共用引导图",
    "cut": "未发现直接首尾接续",
}


def _verified(p, m):
    # 与 deliver 使用同一选择规则。verify 还会整片解码，此处只需签名和摘要。
    plan, ids, pending, signature = delivery.selected(p, m)
    d = m["deliveries"][-1]
    core.check(not pending and signature and signature == d["signature"],
               "当前镜头、审核或后期与最近交付不符，无法定位接缝")
    files = d["files"]
    core.check(files and set(files + [d["manifest"]]) <= d["hashes"].keys(),
               "交付文件或清单缺少摘要")
    for name, digest in d["hashes"].items():
        path = core.child(p, name)
        core.check(path.is_file() and core.sha(path) == digest, "交付摘要不符或缺失 " + path.name)

    snapshot = core.read(core.child(p, d["manifest"]))
    keys = plan["deliver"]
    core.check(snapshot["files"] == files and snapshot["video"] == d["video"]
               and snapshot["plan"]["deliver"] == keys
               and snapshot["plan"].get("post", {}) == plan.get("post", {}),
               "交付清单与成片或剪辑顺序不符")
    for k in set(keys):
        take, saved = core.current(m, k), snapshot["takes"][k]
        core.check(all(take[f] == saved[f] for f in ("version", "hashes", "signature")),
                   "镜头与交付清单不符 " + k)
    return d, keys, ids


def _run(*args):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()[-240:]
        raise ValueError(f"{args[0]} 读取失败 {detail}")
    return result.stdout


def _probe(path):
    # Studio 的固定帧率 MP4 自带帧计数，无须 -count_frames 重新解码分镜。
    raw = _run("ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_entries",
               "stream=codec_type,avg_frame_rate,r_frame_rate,nb_frames,start_time,duration,sample_rate",
               "-of", "json", str(path))
    streams = json.loads(raw)["streams"]
    videos = [s for s in streams if s["codec_type"] == "video"]
    core.check(len(videos) == 1 and str(videos[0].get("nb_frames", "")).isdigit(),
               "缺少唯一视频流或可靠帧数 " + Path(path).name)
    v = videos[0]
    n = int(v["nb_frames"])
    core.check(n > 0 and Fraction(v["avg_frame_rate"]) == Fraction(v["r_frame_rate"]) == FPS
               and abs(float(v["duration"]) - n / FPS) < .01 and abs(float(v["start_time"])) < .001,
               "仅支持从零开始的 24 fps 定帧率视频 " + Path(path).name)
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    rate = int(audio["sample_rate"]) if audio else None
    core.check(rate is None or rate > 0, "音频采样率无效")
    return n, rate


def _windows(movie, cuts, rate=None):
    # 两个流各批量筛选一次，按帧号取样，避免逐切点从片头解码或浮点秒数偏一帧。
    if rate:
        # 按原采样率对齐时间零点。32 kHz 不能整除 24，逐切点取整以免累积偏移。
        side = AUDIO_SIDE
        half = round(rate * side / FPS)
        centers = [round(n * rate / FPS) for n in cuts]
        split = f"aresample={rate}:first_pts=0,asplit={len(cuts)}"
        split += "".join(f"[a{i}]" for i in range(len(cuts)))
        clips = [f"[a{i}]atrim=start_sample={n-half}:end_sample={n+half},asetpts=PTS-STARTPTS[s{i}]"
                 for i, n in enumerate(centers)]
        join = "".join(f"[s{i}]" for i in range(len(cuts))) + f"concat=n={len(cuts)}:v=0:a=1"
        filters = ";".join([split, *clips, join])
        opts = ("-map", "0:a:0", "-af", filters, "-ac", "2", "-f", "f32le")
        shape, dtype = (len(cuts), 2, half, 2), np.dtype("<f4")
    else:
        side = SIDE
        ranges = "+".join(f"between(n,{n-side},{n+side-1})" for n in cuts)
        filters = f"select='{ranges}',scale={EDGE}:{EDGE}:flags=area"
        opts = ("-map", "0:v:0", "-vf", filters, "-vsync", "0", "-pix_fmt", "rgb24",
                "-f", "rawvideo")
        shape, dtype = (len(cuts), side * 2, EDGE, EDGE, 3), np.dtype("u1")
    raw = _run("ffmpeg", "-v", "error", "-nostdin", "-xerror", "-protocol_whitelist", "file",
               "-t", str((cuts[-1] + side) / FPS + 1), "-i", str(movie), *opts, "pipe:1")
    core.check(len(raw) == math.prod(shape) * dtype.itemsize, "成片切点采样长度不符")
    return np.frombuffer(raw, dtype).reshape(shape)


def _link(p, m, ids, left, right):
    """只认剪辑边界的输入。主体参考、镜中引导、同镜其它端点都不代表接续。"""
    tail = ids[left].get("assets", {}).get("last")
    head = ids[right].get("assets", {}).get("first")

    def points_to(ref, key, end):
        if not ref or core.dep(ref):
            return ref == f"@{key}.{end}"
        frame = core.current(m, key).get(end)
        return frame and (p / ref).resolve() == Path(frame).resolve()

    def digest(ref):
        key = core.dep(ref)
        if key:
            return core.current(m, key)["hashes"][ref.partition(".")[2] or "output"]
        return core.sha(p / ref)

    if points_to(head, left, "last"):
        return "tail"
    if points_to(tail, right, "first"):
        return "reverse"
    if tail and head and (tail == head or digest(tail) == digest(head)):
        return "shared"
    return "cut"


def _measure(left, right, frame, link, video, sound):
    diffs = np.abs(np.diff(video.astype(np.float32), axis=0)).mean(axis=(1, 2, 3))
    jump = float(diffs[SIDE - 1])
    nearby = float(np.median(np.delete(diffs, SIDE - 1)))
    ratio = jump / max(nearby, .5)  # 近静止画面用半个色阶作分母下限
    hints = []
    if jump >= 2 and ratio >= 3:
        hints.append("跨镜像素变化较大，可回看切点动作与构图")
    levels = None
    if sound is not None:
        core.check(np.isfinite(sound).all(), "音频采样值异常")
        power = np.mean(np.square(sound, dtype=np.float64), axis=(1, 2))
        a, b = (float(x) for x in 10 * np.log10(np.maximum(power, 1e-10)))
        levels = dict(left_dbfs=round(a, 2), right_dbfs=round(b, 2), delta_db=round(b - a, 2))
        if abs(b - a) >= 8 and max(a, b) > -55:
            hints.append("切点两侧音量相差较大，可复听声音过渡")
    return dict(left=left, right=right, frame=frame, time_s=round(frame / FPS, 6),
                connection=link, link=LINKS[link],
                video=dict(mae=round(jump, 3), nearby_mae=round(nearby, 3), ratio=round(ratio, 2)),
                audio=levels, hints=hints)


def inspect_cuts(p, m):
    """返回 checked / skipped / unavailable。仅定位复查位置，不判定硬切或审美。"""
    if not m.get("deliveries"):
        return dict(status="skipped", reason="尚无交付", cuts=[])
    try:
        d, keys, ids = _verified(p, m)
        if ids[keys[0]]["type"] == "image":
            return dict(status="skipped", reason="纯图片交付，无视频接缝", cuts=[])
        core.check(len(d["files"]) == 1 and d["video"], "找不到唯一交付整片")
        movie = core.child(p, d["files"][0])
        info = dict(version=d["version"], file=str(movie), usage=core.LABEL)
        if len(keys) == 1:
            return dict(**info, status="skipped", reason="单镜头，无接缝", cuts=[])

        total, rate = _probe(movie)
        core.check(total == d["video"]["frames"] and bool(rate) == bool(d["video"]["audio"]),
                   "成片帧数或音轨与交付记录不符")
        counts = {k: _probe(core.current(m, k)["output"])[0] for k in dict.fromkeys(keys)}
        ends = list(accumulate(counts[k] for k in keys))
        core.check(ends[-1] == total, "分镜实际帧数之和与整片不符，无法定位切点")
        span = max(SIDE, AUDIO_SIDE) if rate else SIDE
        core.check(min(counts.values()) >= 2 * span, "镜头太短，采样窗口重叠")
        cuts = ends[:-1]
        pictures = _windows(movie, cuts)
        sounds = _windows(movie, cuts, rate=rate) if rate else [None] * len(cuts)
        rows = [_measure(a, b, n, _link(p, m, ids, a, b), v, s)
                for a, b, n, v, s in zip(keys[:-1], keys[1:], cuts, pictures, sounds, strict=True)]
        return dict(**info, status="checked", fps=FPS, frames=total, audio=bool(rate), cuts=rows,
                    scope="帧号从 0 起，标在后镜首帧。首尾关系指输入来源。左右各取 4 帧，有声时各取 250 毫秒。提示仅供复查，硬切由人工判断")
    except subprocess.TimeoutExpired:
        reason = "读取成片或分镜超时"
    except (ValueError, OSError) as exc:
        reason = str(exc)
    except (KeyError, IndexError, TypeError, AttributeError, ZeroDivisionError) as exc:
        reason = f"交付记录或媒体字段不完整 {exc}"
    return dict(status="unavailable", reason=reason, cuts=[])
