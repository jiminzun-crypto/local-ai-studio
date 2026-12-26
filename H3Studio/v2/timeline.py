"""Map 24 fps output slots to native H3 frames before sampling or encoding."""


def _nearest(n, d):
    return (2*n+d)//(2*d)


def plan_frames(raw, goal, keep_last, *, mid=None, guides=()):
    """mid uses the legacy native index. New guides use output indices."""
    if not 3 <= goal <= raw:
        raise ValueError('目标帧数超出原片范围')
    if mid is not None and guides:
        raise ValueError('guides 与原生 mid 引导只能选一种')
    last = raw-1 if keep_last else goal-1
    anchors = []
    if mid is not None:
        if type(mid) is not int or not 0 < mid < raw-1:
            raise ValueError('原生 mid_frame 须在首尾之间')
        if not keep_last:
            if mid >= goal:
                raise ValueError('原速裁尾会删掉 mid_frame，请将其移入目标时长')
            slot = mid
        elif mid == raw//2:
            slot = goal//2
        else:
            slot = max(1, min(goal-2, _nearest(mid*(goal-1), last)))
        anchors.append({'native': mid, 'output': slot})
    for slot in guides:
        if type(slot) is not int or not 0 < slot < goal-1:
            raise ValueError('guides.frame 须在成片首尾之间，从 0 计数')
        if anchors and slot <= anchors[-1]['output']:
            raise ValueError('引导帧须按成片帧号严格递增')
        native = _nearest(slot*last, goal-1)
        anchors.append({'native': native, 'output': slot})

    # Distribute the small number of skipped frames independently on each side
    # of a protected frame. Every output slot gets a unique native frame.
    points = [(0, 0)] + [(a['output'], a['native']) for a in anchors if a['output'] < goal-1]
    points.append((goal-1, last))
    keep = []
    for (start, left), (stop, right) in zip(points, points[1:]):
        if right-left < stop-start:
            raise ValueError('引导帧之间没有足够的原生帧')
        keep.extend(left + _nearest(i*(right-left), stop-start) for i in range(stop-start))
    keep.append(last)
    if any(keep[a['output']] != a['native'] for a in anchors):
        raise ValueError('无法保留指定的引导帧')
    dropped = sorted(set(range(raw)).difference(keep))
    return dict(anchors=anchors, dropped=dropped, audio_tempo=raw/goal if keep_last else 1.0)


def video_filter(timeline):
    if not timeline['dropped']:
        return 'null'
    reject = '+'.join(f'eq(n,{i})' for i in timeline['dropped'])
    return f"select='not({reject})',setpts=N/(24*TB)"
