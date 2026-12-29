"""Recognize the rubbing board, plan continuous strokes and verify each action."""
import argparse
import asyncio
import base64
from functools import lru_cache
import io
import json
import os
from pathlib import Path
import re
import sys
import time

import numpy as np
from PIL import Image, ImageDraw

SKILLS = Path(__file__).resolve().parents[2]
ASSETS = Path(__file__).resolve().parents[1]/'assets'
SUBMIT_PROGRESS = 60
PLANNED_COVERAGE = .68
sys.path.insert(0, str(SKILLS))
from _framework.artifacts import save
from _framework.session import load_spec, make_call, open_session, worker_connections
from _framework import vision
from _framework.worker_locks import input_transaction


def candidate(image):
    rgb = np.asarray(image.resize((48, 36)).convert('RGB'), dtype=int)[11:24, 20:30]
    r, g, b = rgb.transpose(2, 0, 1)
    return ((r > 196) & (g > 156) & (r > b+24) & (g > b+7)).mean() > .78


@lru_cache(maxsize=2)
def anchor(name):
    with Image.open(ASSETS/f'{name}.pgm') as image:
        patch = np.asarray(image,dtype=np.float32)
    return patch-patch.mean()


def panel_visual(image):
    gray = np.asarray(image.resize((646,486)).convert('L'),dtype=np.float32)
    for name,(x,y) in (('label',(124,108)),('close',(510,68))):
        patch = anchor(name)
        h,w = patch.shape
        area = gray[y-5:y+h+5,x-5:x+w+5]
        windows = np.lib.stride_tricks.sliding_window_view(area,patch.shape)
        total = windows.sum(axis=(-1,-2))
        energy = np.einsum('abij,abij->ab',windows,windows)-total**2/patch.size
        correlation = np.einsum('abij,ij->ab',windows,patch)/np.sqrt(
            np.maximum(energy,1)*np.sum(patch**2))
        if correlation.max()<.72:
            return False
    return True


def panel_ocr(image, backend):
    if hasattr(vision, 'DEFAULT_OCR_BACKEND'):
        return vision.ocr(image, backend=backend)
    # Older skill installations expose only the environment-selected OCR entry.
    if backend is None and os.environ.get('RUSTDESK_OCR_BACKEND') in ('vision', 'rapidocrlite-metal'):
        try:
            return vision.ocr(image)
        except RuntimeError as exc:
            print(f'OCR unavailable, using RapidOCR: {exc}', file=sys.stderr)
    from _framework.rapid_ocr import ocr
    return ocr(image)


def panel_labels(image, backend=None):
    if not candidate(image):
        return {}
    zoom = 2 if image.height < 530 else 1
    if panel_visual(image):
        w, h = image.size
        x, y = round(.313*w), round(.249*h)
        region = image.crop((x, y, round(.752*w), round(.851*h)))
        rw, rh = region.size
        items = panel_ocr(region.resize((rw*zoom, rh*zoom)), backend=backend)
        labels = {re.sub(r'\s', '', i['text']): dict(
            i, x=(x+i['x']*rw)/w, y=(y+i['y']*rh)/h, w=i['w']*rw/w, h=i['h']*rh/h)
            for i in items}
        if recognize(image, labels):
            return labels
    items = panel_ocr(image.resize((image.width*zoom, image.height*zoom)), backend=backend)
    labels = {re.sub(r'\s', '', i['text']): i for i in items}
    selected = backend or os.environ.get('RUSTDESK_OCR_BACKEND', getattr(vision, 'DEFAULT_OCR_BACKEND', 'rapidocr'))
    if selected == 'vision' and not recognize(image, labels):
        alternate = panel_labels(image, backend='rapidocrlite')
        if recognize(image, alternate) or panel_hint(image, alternate):
            return alternate
    return labels


def panel_hint(image, labels=None):
    if panel_visual(image):
        return True
    if labels is None:
        labels = panel_labels(image)
    return '换纸' in labels and any(
        term in label for label in labels for term in ('失败次数','笔画数','完成度'))


def recognize(image, labels=None):
    if labels is None:
        labels = panel_labels(image)
    text = ' '.join(labels)
    counts = [re.search(pattern, text) for pattern in
              (r'失败次数[:：]?(\d+)次', r'笔画数[:：]?(\d+)', r'完成度[:：]?(\d+)%')]
    if not all(counts) or not {'换纸', '完成'} <= labels.keys():
        return None
    failures, strokes, progress = [int(m[1]) for m in counts]
    if not (0 < failures <= 10 and strokes <= 30 and progress <= 100):
        return None
    def center(key):
        item = labels[key]
        return (round((item['x']+item['w']/2)*image.width),
                round((item['y']+item['h']/2)*image.height))
    paper, finish = center('换纸'), center('完成')
    scale = (finish[0]-paper[0])/219
    if scale <= 0 or abs(finish[1]-paper[1]) > 10*scale:
        return None
    left, top = round(paper[0]-27*scale), round(paper[1]-330*scale)
    size = round(267*scale)
    if not (0 <= left < left+size <= image.width and 0 <= top < top+size <= image.height):
        return None
    if not .25*image.height < size < .65*image.height:
        return None
    return dict(failures=failures, strokes=strokes, progress=progress, paper=paper,
                finish=finish, board=(left, top, size))


def shadow(image, board):
    left, top, size = board
    grid = image.crop((left, top, left+size, top+size)).resize((96, 96)).convert('RGB')
    r, g, b = np.asarray(grid, dtype=int).transpose(2, 0, 1)
    ink = (r > 185) & (r < 240) & (g < 207) & (b < 171) & (r-b > 60)
    ink[:5] = ink[-5:] = False
    ink[:, :5] = ink[:, -5:] = False
    # Reject isolated one-pixel board rules before tracing.
    padded = np.pad(ink.astype(np.uint8), 1)
    density = sum(padded[y:y+96, x:x+96] for y in range(3) for x in range(3))
    return ink & (density >= 4)


def skeleton(mask):
    """Zhang-Suen thinning preserves junctions and closed contours."""
    grid = np.pad(mask.astype(np.uint8), 1)
    center = grid[1:-1, 1:-1]
    ring = [grid[1+dy:1+dy+mask.shape[0], 1+dx:1+dx+mask.shape[1]]
            for dy, dx in ((-1,0),(-1,1),(0,1),(1,1),(1,0),(1,-1),(0,-1),(-1,-1))]
    north, east, south, west = ring[::2]
    while True:
        changed = False
        for phase in (0, 1):
            count = sum(ring)
            transitions = sum((a == 0) & (b == 1) for a, b in zip(ring, ring[1:]+ring[:1]))
            blocked = (north*west*(east+south) if phase else east*south*(north+west))
            remove = ((center == 1) & (count >= 2) & (count <= 6) &
                      (transitions == 1) & (blocked == 0))
            if remove.any():
                center[remove] = 0
                changed = True
        if not changed:
            return center


def components(mask):
    nodes = set(map(tuple, np.argwhere(skeleton(mask)).tolist()))
    graph = {}
    for y, x in sorted(nodes):
        edges = []
        for dy, dx in ((-1,0),(0,-1),(0,1),(1,0),(-1,-1),(-1,1),(1,-1),(1,1)):
            if dy and dx and ((y+dy,x) in nodes or (y,x+dx) in nodes):
                continue
            if (y+dy,x+dx) in nodes:
                edges.append((y+dy,x+dx))
        graph[y,x] = edges
    while graph:
        pending = [next(iter(graph))]
        part = {}
        while pending:
            point = pending.pop()
            if point in graph:
                part[point] = graph.pop(point)
                pending.extend(part[point])
        if len(part) >= 6:
            yield part


def trace(graph):
    # Duplicate existing edges until an Euler trail is possible, never jump a gap.
    odd = {p for p, edges in graph.items() if len(edges) % 2}
    while len(odd) > 2:
        start = max(odd)
        odd.remove(start)
        queue = [start]
        parent = {start: None}
        for point in queue:
            if point in odd:
                break
            for neighbor in graph[point]:
                if neighbor not in parent:
                    parent[neighbor] = point
                    queue.append(neighbor)
        odd.remove(point)
        while point != start:
            prev = parent[point]
            graph[prev].append(point)
            graph[point].append(prev)
            point = prev
    stack = [min(odd or graph)]
    path = []
    while stack:
        point = stack[-1]
        if graph[point]:
            neighbor = graph[point].pop()
            graph[neighbor].remove(point)
            stack.append(neighbor)
        else:
            path.append(stack.pop())
    return path[::-1]


def connect(mask, start, targets):
    queue = [start]
    parent = {start: None}
    for point in queue:
        if point in targets:
            link = [point]
            while point != start:
                point = parent[point]
                link.append(point)
            return link[::-1]
        y, x = point
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                neighbor = y+dy, x+dx
                if (neighbor not in parent and 0 <= neighbor[0] < mask.shape[0] and
                        0 <= neighbor[1] < mask.shape[1] and mask[neighbor]):
                    parent[neighbor] = point
                    queue.append(neighbor)
    return None


def waypoints(path, mask):
    # Smooth one-cell staircases while keeping every chord inside the glyph.
    indices = [0]
    while indices[-1] < len(path)-1:
        start = indices[-1]
        end = start+1
        for j in range(start+2, min(len(path), start+25)):
            delta = path[j]-path[start]
            span = int(np.max(np.abs(delta)))
            if not span:
                break
            chord = path[start]+np.arange(1,j-start)[:,None]*delta/(j-start)
            if np.abs(path[start+1:j]-chord).max() > 1.25:
                break
            cells = np.rint(path[start]+np.arange(span)[:,None]*delta/span).astype(int)
            if not mask[tuple(cells.T)].all():
                break
            end = j
        indices.append(end)
    return np.array(indices)


def trim_retouch(path, indices, main_end, mask, target):
    # Always finish the centerline. Stop the extra pass at the estimated coverage.
    first = int(np.searchsorted(indices, main_end))
    last = len(indices)-1
    while first < last:
        mid = (first+last)//2
        brush = Image.new('1', mask.shape[::-1])
        ImageDraw.Draw(brush).line(path[indices[:mid+1], ::-1].flatten().tolist(), fill=1, width=4)
        if (np.asarray(brush) & mask).sum() >= target:
            last = mid
        else:
            first = mid+1
    return indices[:last+1]


def pace(points):
    # The bridge ticks at 10 ms. Shorter steps slow the pen at sharp turns.
    delta = np.diff(points, axis=0)
    length = np.max(np.abs(delta), axis=1)
    unit = delta / np.maximum(np.linalg.norm(delta, axis=1, keepdims=True), 1)
    slow = np.r_[True, (unit[:-1]*unit[1:]).sum(axis=1) < .65, True]
    result = [points[0]]
    for i, distance in enumerate(length):
        if distance >= 10:
            offsets = [2, 4] if slow[i] else []
            if slow[i+1]:
                offsets.extend([distance-4, distance-2])
            for offset in offsets:
                result.append(points[i]+np.rint(delta[i]*offset/distance).astype(int))
        result.append(points[i+1])
    paced = np.asarray(result)
    cost = ((np.abs(np.diff(paced, axis=0)).max(axis=1)+3)//4).sum()
    return (paced if len(paced) <= 512 and cost <= 640 else points).tolist()


def routes(mask, board, coverage=PLANNED_COVERAGE):
    left, top, size = board
    # Attach the broad strokes' unpainted margins without lifting the brush.
    rest = Image.fromarray(mask)
    draw = ImageDraw.Draw(rest)
    paths = [trace(part) for part in components(mask)]
    for path in paths:
        for y, x in path:
            draw.ellipse((x-2, y-2, x+2, y+2), fill=0)
    rims = [trace(part) for part in components(np.asarray(rest))]
    total_length = sum(map(len, paths))
    for path in sorted(paths, key=len, reverse=True):
        main_end = len(path)-1
        target = mask.sum()*coverage*len(path)/total_length
        while rims:
            ends = {end: rim for rim in rims for end in (rim[0], rim[-1])}
            link = connect(mask, path[-1], ends)
            if not link:
                break
            rim = ends[link[-1]]
            rims.remove(rim)
            if rim[0] != link[-1]:
                rim.reverse()
            path.extend(link[1:])
            path.extend(rim[1:])
        path = np.array(path)
        indices = trim_retouch(path, waypoints(path, mask), main_end, mask, target)
        points = np.rint((path[indices, ::-1]+.5)*size/96 + [left, top]).astype(int)
        # Split only at the bridge's point or interpolated move limit.
        steps = (np.abs(np.diff(points, axis=0)).max(axis=1)+3)//4
        first = total = 0
        for i, cost in enumerate(steps):
            if i-first >= 511 or total+cost > 640:
                yield path[indices[first]:indices[i]+1], pace(points[first:i+1])
                first, total = i, 0
            total += cost
        yield path[indices[first]:], pace(points[first:])


def next_path(ink, remaining, board, used, progress=0):
    if remaining.sum() < 8 or progress == 100:
        return None
    coverage = PLANNED_COVERAGE
    for mask in (ink, remaining):
        for path, points in routes(mask, board, coverage):
            key = tuple(map(tuple, points))
            if key in used or remaining[tuple(path.T)].sum() < 6:
                continue
            used.add(key)
            return points
        if progress >= SUBMIT_PROGRESS or np.array_equal(ink, remaining):
            break
        coverage = (100*PLANNED_COVERAGE-progress)/(100-progress)
    return None


def plan(image, board, budget):
    ink = shadow(image, board)
    if not .025 < ink.mean() < .55:
        return []
    return [points for _, points in routes(ink, board)][:budget]


async def capture(call, layout):
    blocks = await call('screenshot', layout['device'], format='png', max_width=2560,
                        wait_for_new_frame=True)
    note = ' '.join(block.text for block in blocks if block.type=='text')
    if 'stale=True' in note:
        raise RuntimeError('stale rubbing screenshot')
    raw = next(block.data for block in blocks if block.type == 'image')
    image = Image.open(io.BytesIO(base64.b64decode(raw))).convert('RGB')
    if list(image.size) != layout['native_resolution']:
        raise ValueError('desktop size changed')
    return image


def crop(frame, window):
    x, y, w, h = window['rect']
    return frame.crop((x, y, x+w, y+h))


async def attempt(call, layout, window, output, initial):
    device = layout['device']
    x, y, _, _ = window['rect']
    previous = initial
    ink = None
    used = set()
    replaced = False
    pending = None
    finish_at = None
    if initial['failures'] <= 1:
        return 'review_limit'
    for index in range(66):
        image = crop(await capture(call, layout), window)
        image.save(output/f'{index}.png')
        current = recognize(image)
        if pending == 'drag' and (not current or current['strokes'] != previous['strokes']-1):
            # The counter can be partially rendered on the first post-drag frame.
            image = crop(await capture(call, layout), window)
            image.save(output/f'{index}-recheck.png')
            current = recognize(image)
        print(device, window['name'], index, current, flush=True)
        if pending == 'finish':
            if not current and not panel_hint(image):
                return 'panel_gone_check_result'
            if current and (current['failures'] < previous['failures'] or current['progress'] < previous['progress']):
                return 'review_submission_failed'
            if time.monotonic()-finish_at >= 20:
                return 'review_submission_timeout'
            await asyncio.sleep(.6)
            continue
        if not current:
            return 'review'
        if any(abs(a-b) > 6 for a, b in zip(current['board'], previous['board'])):
            return 'layout_changed'
        if pending == 'drag':
            if (current['strokes'] != previous['strokes']-1 or
                    current['progress'] < previous['progress'] or
                    current['failures'] != previous['failures']):
                return 'review_stroke'
        elif pending == 'paper':
            if current['progress'] or current['strokes'] <= previous['strokes']:
                return 'review_paper'
        elif any(current[field] != initial[field] for field in ('failures','strokes','progress')):
            return 'changed'
        enough = current['progress'] >= SUBMIT_PROGRESS
        choice = None
        if current['strokes']:
            if ink is None:
                board = current['board']
                ink = shadow(image, board)
                if not enough and not .025 < ink.mean() < .55:
                    return 'review_mask'
            choice = next_path(ink, ink & shadow(image, board), board, used, current['progress'])
        if enough and not choice:
            pending = 'finish'
        elif not current['strokes']:
            if replaced or current['failures'] <= 1:
                return 'review_limit'
            replaced = True
            ink = None
            used.clear()
            pending = 'paper'
        else:
            if not choice:
                return 'review_mask'
            points = choice
            pending = 'drag'
        previous = current
        with (output/'events.jsonl').open('a') as log:
            print(json.dumps(dict(index=index, state=current, pending=pending,
                                  points=points if pending=='drag' else None)), file=log)
        if pending == 'drag':
            await call('drag_path', device, points=[[x+a, y+b] for a, b in points])
        else:
            a, b = current[pending]
            await call('click', device, x=x+a, y=y+b, humanize=True)
            if pending == 'finish':
                finish_at = time.monotonic()
        await asyncio.sleep(.4)
    return 'review_limit'


async def wait_clear(call, layout, window, output, stopping):
    quiet = 0
    while not stopping():
        image = crop(await capture(call, layout), window)
        if await asyncio.to_thread(panel_hint, image):
            quiet = 0
        else:
            quiet += 1
            if quiet >= 2:
                image.save(output/'cleared.png')
                return
        await asyncio.sleep(1)
    raise InterruptedError('stop requested during rubbing')


async def watch(args):
    root = args.run
    output = root/'tayin'
    output.mkdir(exist_ok=True)
    layouts = [json.loads((root/f'{dev}-all.json').read_text()) for dev in ('pc1', 'pc3')]
    report = output/'result.json'
    reviews = json.loads(report.read_text()) if report.exists() else {}
    visible = set()
    def stop():
        return any(p.exists() for p in (root/'STOP-ALL', output/'STOP', root/'result.json',
                                        root/'leave-pc1', root/'leave-pc3'))
    repo = SKILLS.parents[1]
    spec = load_spec(None, repo)
    async with worker_connections(spec, repo, [layout['device'] for layout in layouts]), open_session(
            spec, repo, {'RUSTDESK_SCREENSHOT_DIR': ''}) as session:
        call = make_call(session, stop)
        while not stop():
            scanned = {}
            save(output/'scan-status.json',dict(updated_at=time.time(),execute=args.execute,devices=scanned))
            for layout in layouts:
                if stop():
                    return
                device = layout['device']
                frame = await capture(call, layout)
                scanned[device] = dict(windows=len(layout['windows']), candidates=[])
                for window in layout['windows']:
                    image = crop(frame, window)
                    identity = f"{device}-{window['name']}"
                    labels = panel_labels(image)
                    info = recognize(image,labels)
                    hint = panel_hint(image,labels)
                    if not info and not hint:
                        if candidate(image):
                            scanned[device]['candidates'].append(dict(window=window['name'], recognised=False))
                        visible.discard(identity)
                        continue
                    scanned[device]['candidates'].append(dict(window=window['name'], recognised=info is not None))
                    if identity in visible:
                        continue
                    with input_transaction(device, True) as acquired:
                        if not acquired:
                            continue
                        visible.add(identity)
                        key = output/f'{identity}-{time.time_ns()}'
                        key.mkdir()
                        image.save(key/'detected.png')
                        print('detected', key, info, flush=True)
                        status = 'observe'
                        if args.execute:
                            reviews[key.name] = dict(status='waiting',reason='attempt_in_progress',screen='拓印',
                                                     device=device,window=window['name'],evidence=str(key/'detected.png'))
                            save(report,reviews)
                            fresh = crop(await capture(call,layout),window)
                            current = recognize(fresh)
                            try:
                                status = await attempt(call,layout,window,key,current) if current else (
                                    'review_recognition' if panel_hint(fresh) else 'panel_changed')
                            except (RuntimeError, TimeoutError, ValueError) as exc:
                                status = f'review_attempt: {exc}'
                        save(key/'result.json', dict(status=status))
                        if args.execute:
                            reviews[key.name] = dict(status='waiting' if status in ('panel_gone_check_result','panel_changed') else 'review',
                                                     reason=status, screen='拓印', device=device,
                                                     window=window['name'], evidence=str(key/'detected.png'))
                            save(report, reviews)
                            await wait_clear(call,layout,window,key,stop)
                            save(key/'result.json',dict(status='cleared',attempt=status))
                            reviews[key.name] = dict(status='cleared',reason=status,screen='拓印')
                            save(report,reviews)
                            visible.discard(identity)
                        print(key, status, flush=True)
                save(output/'scan-status.json',dict(updated_at=time.time(),execute=args.execute,devices=scanned))
            await asyncio.sleep(4)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--image', type=Path)
    source.add_argument('--run', type=Path)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if args.image:
        image = Image.open(args.image).convert('RGB')
        info = recognize(image)
        print(info, plan(image, info['board'], info['strokes']) if info else [])
    else:
        if args.execute:
            try:
                from _framework.supervision import supervise_cli
            except ModuleNotFoundError as exc:
                parser.error(f'Live input requires the activity supervision package: {exc}')
            supervised = supervise_cli(args, output=args.run/'tayin', existing=True)
            if supervised is not None:
                raise SystemExit(supervised)
        asyncio.run(watch(args))
