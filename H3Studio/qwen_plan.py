"""Prepare the local Q21 API templates without running or reconfiguring ComfyUI."""
from collections import Counter
import hashlib
import io
import json
import math
from pathlib import Path
import re

from PIL import Image, ImageOps


PORTABLE = Path(r'D:\qwen2.1image\ComfyUI_windows_portable')
COMFY = PORTABLE / 'ComfyUI'
TEMPLATES = PORTABLE / 'workflows/Q21_Local'


def _canvas(inputs):
    preset = inputs.get('preset')
    if not isinstance(preset, str):
        raise ValueError('请指定 Q21Canvas 预设')
    if preset == '自定义 · 使用下方宽高':
        w, h = inputs.get('width'), inputs.get('height')
    else:
        # The deployed presets include their actual width and height in the name.
        match = re.search(r' · (\d+) × (\d+)$', preset)
        if not match:
            raise ValueError('不能识别 Q21Canvas 画幅预设')
        w, h = map(int, match.groups())
    if (not all(type(v) is int and 256 <= v <= 2048 and v % 32 == 0 for v in (w, h))
            or w*h > 2097152):
        raise ValueError('画幅每边须为 256 至 2048 之间的 32 倍数，总像素不超过 2097152')
    return w, h


def _fit(size, side, aux):
    """Follow Q21References._fit before any VAE encoding takes place."""
    w, h = size
    if max(size) > 5*min(size):
        raise ValueError('参考图宽高比须在 1:5 至 5:1 之间')
    lo, hi = (256, 768) if aux else (384, 1216)
    if type(side) is not int or not lo <= side <= hi:
        raise ValueError(f'参考图 side 须在 {lo} 至 {hi} 之间')
    scale = side/math.sqrt(w*h)
    if aux:
        scale = min(scale, 1.0)
    return tuple(max(32, round(v*scale/32)*32) for v in size)


def _read(path):
    graph = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(graph, dict) or not all(
        isinstance(n, dict) and isinstance(n.get('class_type'), str)
        and isinstance(n.get('inputs'), dict) for n in graph.values()
    ):
        raise ValueError('请提供 Q21_Local API 节点图')
    return graph


def _examples():
    prompts, images = set(), set()
    for name in ('Create', 'Edit', 'Reference'):
        for node in _read(TEMPLATES / f'Q21_{name}.json').values():
            if node['class_type'] == 'Q21Prompt':
                prompts.add(node['inputs']['prompt'].strip())
            if node['class_type'] == 'LoadImage':
                images.add(Path(node['inputs']['image']).name.casefold())
    return prompts, images


def _path(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError('图片路径为空')
    match = re.search(r' \[(input|output|temp)\]$', name)
    root = (COMFY / (match[1] if match else 'input')).resolve()
    relative = Path(name[:match.start()] if match else name)
    path = (root / relative).resolve()
    if relative.anchor or not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f'素材不存在或超出对应目录 {name}')
    return path


def _digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify_inputs(report):
    for item in report['images']:
        path = Path(item['path'])
        if not path.is_file() or _digest(path) != item['sha256']:
            raise ValueError(f'等待期间素材发生变化，未提交 {path}')
    weights = report.get('mask', {}).get('weight_map')
    if weights and _digest(Path(weights)) != Path(weights).stem:
        raise ValueError('权重蒙版发生变化，未提交')


def adaptive_mask(mask, feather):
    """Match Q21Preserve's inward box filter, capping its size per connected region.

    For a common radius the installed node performs the blend at full precision.
    A mixed mask needs individual radii, so supply the effective weights directly.
    """
    import numpy as np
    from scipy import ndimage

    if type(feather) is not int or not 0 <= feather <= 64:
        raise ValueError('feather 须为 0 至 64 的整数')
    support = mask > 0
    if not support.any():
        raise ValueError('局部替换的蒙版为空，未提交')
    if support.all():
        return {feather: 1}, None
    labels, count = ndimage.label(support, structure=np.ones((3, 3), dtype=bool))
    if not feather:
        return {0: count}, None
    # Chessboard distance is the half-width of the largest fully supported
    # square plus one. The installed filter excludes padding at the image edge.
    distance = ndimage.distance_transform_cdt(support, metric='chessboard')
    peaks = np.zeros(count + 1, dtype=np.int32)
    np.maximum.at(peaks, labels, distance)
    radii = np.clip(peaks - 1, 0, feather)
    sizes = dict(Counter(map(int, radii[1:])))
    if len(sizes) == 1:
        return sizes, None

    # One summed-area table handles different radii without blurring the whole
    # image for every small island. Only original mask pixels can change.
    integral = np.pad(support, ((1, 0), (1, 0))).cumsum(0, dtype=np.int32).cumsum(1, dtype=np.int32)
    h, w = mask.shape
    out = np.zeros_like(mask, dtype=np.uint8)
    for start in range(0, h, 256):
        y, x = np.nonzero(support[start:start+256])
        y += start
        r = radii[labels[y, x]]
        top, left = np.maximum(0, y-r), np.maximum(0, x-r)
        bottom, right = np.minimum(h, y+r+1), np.minimum(w, x+r+1)
        pixels = integral[bottom, right] - integral[top, right] - integral[bottom, left] + integral[top, left]
        fraction = pixels / ((bottom-top)*(right-left))
        out[y, x] = np.rint(mask[y, x] * fraction**2)
    return sizes, out


def _mask(graph, inputs, main, files, report, *, materialize):
    import numpy as np

    if inputs.get('source') != [main, 0]:
        raise ValueError('局部替换的原图须与主图一致')
    link = inputs.get('mask')
    if link == [main, 1]:
        key, channel = main, 'alpha'
    elif (isinstance(link, list) and len(link) == 2 and link[1] == 0
          and graph[link[0]]['class_type'] == 'LoadImageMask'):
        key = link[0]
        channel = graph[key]['inputs'].get('channel')
    else:
        raise ValueError('局部替换需要主图透明通道或 LoadImageMask')
    with Image.open(files[key]['path']) as source:
        pic = ImageOps.exif_transpose(source)
        if channel == 'alpha':
            mask = 255 - np.asarray(pic.convert('RGBA').getchannel('A'))
        elif channel in ('red', 'green', 'blue'):
            mask = np.asarray(pic.convert('RGB').getchannel(channel[0].upper()))
        else:
            raise ValueError('蒙版通道不正确')
    if pic.size != files[main]['size']:
        raise ValueError('蒙版尺寸与原图不一致')
    requested = inputs.get('feather', 12)
    sizes, weights = adaptive_mask(mask, requested)
    report['mask'] = dict(requested=requested, regions_by_radius=sizes)
    if weights is None:
        inputs['feather'] = next(iter(sizes))
        return
    buf = io.BytesIO()
    # The installed video reader scales gray8 to 65280/65535 at white.
    # RGB red preserves all 256 mask values, including full opacity.
    Image.fromarray(weights).convert('RGB').save(buf, format='PNG')
    data = buf.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    relative = f'Q21_masks/{digest}.png'
    path = COMFY/'input'/relative
    if materialize:
        path.parent.mkdir(exist_ok=True)
        try:
            with path.open('xb') as dst:
                dst.write(data)
        except FileExistsError:
            if _digest(path) != digest:
                raise ValueError('已有权重蒙版损坏，未覆盖')
    report['mask']['weight_map'] = str(path)
    new_id = str(1+max((int(k) for k in graph if k.isdecimal()), default=0))
    graph[new_id] = dict(class_type='LoadImageMask', inputs=dict(image=relative, channel='red'))
    inputs.update(mask=[new_id, 0], feather=0)


def prepare(path, *, materialize=False):
    graph = _read(path)
    kinds = {}
    for key, node in graph.items():
        kind = node['class_type']
        kinds.setdefault(kind, []).append(key)
        for name, value in node['inputs'].items():
            if isinstance(value, list) and (len(value) != 2 or not isinstance(value[0], str)
                    or value[0] not in graph or type(value[1]) is not int or value[1] < 0):
                raise ValueError(f'节点 {key} 的 {name} 连线缺失或无效')

    def single(kind):
        if len(kinds.get(kind, [])) != 1:
            raise ValueError(f'需要一个 {kind} 节点，请检查 Q21_Local 模板')
        return kinds[kind][0]

    model_id = single('Q21LocalModels')
    prompt_id, turbo_id = single('Q21Prompt'), single('Q21Turbo')
    prompt, turbo = graph[prompt_id]['inputs'], graph[turbo_id]['inputs']
    output = graph[single('SaveImage')]['inputs']
    demos, demo_images = _examples()
    if not isinstance(prompt.get('prompt'), str) or not prompt['prompt'].strip() or prompt['prompt'].strip() in demos:
        raise ValueError('请替换空白或示例提示词')
    if turbo.get('positive') != [prompt_id, 0]:
        raise ValueError('采样未接入 Q21Prompt')
    noise_id = single('RandomNoise')
    if (turbo.get('noise') != [noise_id, 0] or turbo.get('model') != [model_id, 0]
            or prompt.get('clip') != [model_id, 1]):
        raise ValueError('模型、文本编码器或随机种子的接线与优化模板不符')
    seed = graph[noise_id]['inputs'].get('noise_seed')
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError('种子须为有效的非负整数')
    prefix = output.get('filename_prefix')
    if not isinstance(prefix, str) or not prefix.strip() or Path(prefix).anchor or '..' in Path(prefix).parts:
        raise ValueError('请设置有效的相对输出前缀')
    decoder = single('VAEDecode')
    vae = single('VAELoader')
    preserve = single('Q21Preserve') if 'Q21Preserve' in kinds else None
    edited = [decoder, 0]
    if 'SplitImageWithAlpha' in kinds:
        split = single('SplitImageWithAlpha')
        if not preserve or graph[split]['inputs'] != {'image': edited}:
            raise ValueError('RGB 转换必须直接接入本次解码结果')
        edited = [split, 0]
    if (graph[decoder]['inputs'].get('samples') != [turbo_id, 0]
            or graph[decoder]['inputs'].get('vae') != [vae, 0]
            or output.get('images') != [preserve or decoder, 0]
            or (preserve and graph[preserve]['inputs'].get('edited') != edited)):
        raise ValueError('请核对采样、解码、局部替换和保存节点的连线')
    report = dict(seed=seed, output_prefix=prefix, images=[])
    files = {}
    for key in kinds.get('LoadImage', []) + kinds.get('LoadImageMask', []):
        file = _path(graph[key]['inputs'].get('image'))
        if file.name.casefold() in demo_images:
            raise ValueError(f'节点 {key} 仍在使用示例素材 {file.name}')
        digest = _digest(file)
        with Image.open(file) as im:
            im.load()
            size = ImageOps.exif_transpose(im).size
        item = dict(node=key, path=str(file), size=size, sha256=digest)
        files[key] = item
        report['images'].append(item)

    if 'Q21References' not in kinds:
        canvas = single('Q21Canvas')
        if files or 'refs' in prompt or 'Q21Preserve' in kinds or turbo.get('latent') != [canvas, 0]:
            raise ValueError('文生图模板中有残留参考或画幅连线不完整')
        size = _canvas(graph[canvas]['inputs'])
        report.update(mode='create', sampling_size=size, output_size=size)
        return graph, report

    ref_id = single('Q21References')
    refs = graph[ref_id]['inputs']
    if (prompt.get('refs') != [ref_id, 0] or turbo.get('latent') != [ref_id, 1]
            or refs.get('vae') != [vae, 0]):
        raise ValueError('参考图未正确连接到提示词、采样尺寸或 VAE')
    slots = sorted(k for k in refs if k.startswith('image_'))
    if not 1 <= len(slots) <= 4 or slots != [f'image_{i+1}' for i in range(len(slots))]:
        raise ValueError('参考图须从 image_1 起连续连接，最多四张')
    ordered = []
    for name in slots:
        link = refs[name]
        if not isinstance(link, list) or link[0] not in kinds.get('LoadImage', []) or link[1] != 0:
            raise ValueError(f'{name} 需要 LoadImage 的图像输出')
        ordered.append(link[0])
    if set(ordered) != set(kinds.get('LoadImage', [])):
        raise ValueError('有未连接的 LoadImage，请核对全部参考图')
    sizes = [_fit(files[key]['size'], refs.get('aux_side' if i else 'main_side'), i > 0)
             for i, key in enumerate(ordered)]
    report.update(mode='edit' if len(ordered)==1 else 'reference', reference_order=ordered,
                  reference_sizes=sizes, sampling_size=sizes[0], output_size=sizes[0])
    if preserve:
        inputs = graph[preserve]['inputs']
        if type(inputs.get('masked_only')) is not bool:
            raise ValueError('masked_only 须为布尔值')
        if inputs.get('masked_only'):
            _mask(graph, inputs, ordered[0], files, report, materialize=materialize)
            report['output_size'] = files[ordered[0]]['size']
    return graph, report
