"""V2 visual motion references for the installed H3 Ref2VA node."""
import hashlib
import json
import math
import re
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

import studio
from graph import require

LIMIT = 18 * 1024**2
AREA = 512 * 384


def canvas(width, height):
    """Bound total latent area and preserve the input aspect ratio with padding."""
    scale = min(1., math.sqrt(AREA / (width * height)))
    w, h = [max(32, round(x * scale / 32) * 32) for x in (width, height)]
    # Independent rounding can take 16:9 and portrait inputs over the budget.
    while w*h > AREA:
        if (w/width >= h/height and w > 32) or h == 32:
            w -= 32
        else:
            h -= 32
    return w, h


def fit(v):
    """Use display dimensions even for anamorphic or rotated phone clips."""
    width, height = v['width'], v['height']
    sar = v.get('sample_aspect_ratio', '1:1')
    if sar not in ('N/A', '0:1'):
        width *= float(Fraction(sar.replace(':', '/')))
    require(width > 0 and height > 0, '动作参考像素比例异常')
    if any(abs(d.get('rotation', 0)) % 180 == 90 for d in v.get('side_data_list', [])):
        width, height = height, width
    w, h = canvas(width, height)
    ratio = min(w / width, h / height)
    # Use even dimensions for 4:2:0, including on older FFmpeg builds.
    iw, ih = (max(2, round(x*ratio/2)*2) for x in (width, height))
    return w, h, iw, ih


def probe(path):
    meta = json.loads(studio.ff('ffprobe', '-show_streams', '-of', 'json', path))
    video = [s for s in meta['streams'] if s['codec_type'] == 'video'
             and not s.get('disposition', {}).get('attached_pic')]
    require(len(video) == 1, '动作参考需要单路视频')
    return video[0], len(meta['streams']) == 1


def native(v, single, frames):
    return (single and v.get('codec_name') == 'h264' and v.get('pix_fmt') == 'yuv420p'
            and v.get('sample_aspect_ratio', '1:1') in ('1:1', 'N/A')
            and not any(d.get('rotation') for d in v.get('side_data_list', []))
            and v['width'] * v['height'] <= AREA
            and v['width'] % 32 == v['height'] % 32 == 0
            and v.get('nb_frames') == str(frames)
            and v.get('avg_frame_rate') != '0/0' and v.get('r_frame_rate') != '0/0'
            and Fraction(v.get('avg_frame_rate','0')) == Fraction(v.get('r_frame_rate','0')) == 24)


def prepare(source, base, goal, frames):
    """H3 treats video as 24 fps and otherwise drops down to a 17k+5 prefix.

    Preserve the source speed. For a non-native delivery length extend only
    the unused tail with the last frame, so all requested beats reach H3.
    Store only the silent, content-addressed motion clip on the H3 server.
    """
    require(isinstance(source, str) and source.strip(), '请提供动作视频路径')
    path = (Path(base) / source).resolve()
    if not path.exists() and re.fullmatch(r'H3Studio/[0-9a-f]{64}\.mp4', source):
        path = studio.INPUT / source
    require(path.is_file() and path.suffix.lower() in ('.mp4', '.mov', '.m4v')
            and 0 < path.stat().st_size <= LIMIT, '动作参考应为 18 MiB 内的 MP4、MOV 或 M4V')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    v, single = probe(path)
    try:
        secs = float(v.get('duration', 0))
    except (ValueError, TypeError):
        raise ValueError('无法读取动作参考时长，请先转成标准 MP4') from None
    require(math.isfinite(secs) and 2 <= secs <= 15.1, '请将动作参考剪至 2 至 15 秒')
    available = round(secs * 24)
    require(available >= goal - 1, '动作视频短于目标时长，请缩短镜头或提供完整参考')
    width, height = v['width'], v['height']
    require(0 < width * height <= 4096 * 4096 and max(width, height) <= 8192, '动作参考尺寸异常')
    with TemporaryDirectory(dir=studio.MEDIA) as tmp:
        clip = path
        if not native(v, single, frames) or path.suffix.lower() != '.mp4':
            w, h, iw, ih = fit(v)
            clip = Path(tmp) / 'motion.mp4'
            filters = (f'setpts=PTS-STARTPTS,fps=24,scale={iw}:{ih}:flags=lanczos,'
                       f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,'
                       f'tpad=stop_mode=clone:stop={frames-goal+1},trim=end_frame={frames}')
            studio.ff('ffmpeg', '-xerror', '-i', path, '-map', '0:V:0', '-an', '-sn', '-dn',
                      '-vf', filters, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '14',
                      '-map_metadata', '-1', '-movflags', '+faststart', clip)
            v, single = probe(clip)
        require(native(v, single, frames) and clip.stat().st_size <= LIMIT,
                '动作参考转换后帧数、尺寸或编码异常')
        studio.ff('ffmpeg', '-xerror', '-i', clip, '-map', '0:v:0', '-f', 'null', '-')
        data = clip.read_bytes()
        key = hashlib.sha256(data).hexdigest()
        require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, '动作参考在预检期间发生变化')
        target = studio.MEDIA / (key + '.mp4')
        if not target.exists():
            staged = Path(tmp) / 'checked.mp4'
            staged.write_bytes(data)
            try:
                staged.rename(target)
            except FileExistsError:
                pass  # A concurrent preflight published the same content.
        require(hashlib.sha256(target.read_bytes()).hexdigest() == key, '动作参考副本摘要不一致')
    return dict(file=target.relative_to(studio.INPUT).as_posix(), source_sha256=digest,
                source_seconds=secs, canvas=[v['width'], v['height']], fps=24,
                frames=frames, hold=max(0, frames-available), trim=max(0, available-frames),
                audio=False)


def attach(g, motion):
    g['32'] = dict(class_type='LoadVideo', inputs=dict(file=motion['file']))
    g['33'] = dict(class_type='GetVideoComponents', inputs=dict(video=['32', 0]))
    g['6']['inputs']['ref_videos.ref_video_0'] = ['33', 0]
