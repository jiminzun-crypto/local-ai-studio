"""Read-only constraints shared by the Studio planner and H3 V2 converter."""
import json
import math
import subprocess

LIMIT = 18 * 1024**2


def check_file(path):
    if (not path.is_file() or path.suffix.lower() not in ('.mp4', '.mov', '.m4v')
            or not 0 < path.stat().st_size <= LIMIT):
        raise ValueError('动作参考应为 18 MiB 内的 MP4、MOV 或 M4V')


def video_stream(streams):
    video = [v for v in streams if v['codec_type'] == 'video'
             and not v.get('disposition', {}).get('attached_pic')]
    if len(video) != 1:
        raise ValueError('动作参考需要单路视频')
    return video[0], len(streams) == 1


def duration(v, goal):
    try:
        secs = float(v.get('duration', 0))
    except (ValueError, TypeError):
        raise ValueError('无法读取动作参考时长，请先转成标准 MP4') from None
    if not math.isfinite(secs) or not 2 <= secs <= 15.1:
        raise ValueError('请将动作参考剪至 2 至 15 秒')
    if round(secs * 24) < goal - 1:
        raise ValueError('动作视频短于目标时长，请缩短镜头或提供完整参考')
    w, h = v['width'], v['height']
    if not (0 < w*h <= 4096**2 and max(w, h) <= 8192):
        raise ValueError('动作参考尺寸异常')
    return secs


def inspect(path, goal):
    """No H3 imports, staging, server calls or queue changes."""
    check_file(path)
    try:
        raw = subprocess.check_output(
            ['ffprobe', '-v', 'error', '-protocol_whitelist', 'file', '-show_streams',
             '-of', 'json', str(path)], stderr=subprocess.PIPE, timeout=20)
    except (subprocess.SubprocessError, OSError) as e:
        raise ValueError(f'无法读取动作视频 {path.name}，请检查 ffprobe 和视频文件') from e
    streams = json.loads(raw)['streams']
    v, _ = video_stream(streams)
    seconds = duration(v, goal)
    return dict(source_seconds=seconds, target_frames=goal, source_size=[v['width'], v['height']],
                source_has_audio=any(s['codec_type'] == 'audio' for s in streams),
                reference_audio=False, fps=24)
