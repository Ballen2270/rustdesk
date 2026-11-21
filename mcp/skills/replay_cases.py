"""Replay labeled screenshots with the activity's production recognizer."""
import argparse
import importlib
import json
from pathlib import Path
import sys

from PIL import Image

ROOT = Path(__file__).resolve().parent


def replay(case, base):
    allowed = {'skill', 'image', 'expect', 'rect', 'size', 'active'}
    allowed.update({'jianhui': {'slots', 'keyword'}, 'fuben': {'card_x', 'window_state'}}
                   .get(case['skill'], set()))
    extra = case.keys() - allowed
    if extra:
        raise ValueError(f'unknown fields: {sorted(extra)}')
    name = case['skill']
    if name not in ('fuben', 'zhuagui', 'jianhui'):
        raise ValueError(f'unknown skill {name}')
    scripts = str(ROOT / f'rustdesk-{name}' / 'scripts')
    sys.path.insert(0, scripts)
    try:
        skill = importlib.import_module(name)
    finally:
        sys.path.remove(scripts)
    with Image.open(base / case['image']) as original:
        image = original.convert('RGB')
    if 'rect' in case:
        x, y, width, height = case['rect']
        image = image.crop((x, y, x + width, y + height))
    if 'size' in case:
        image = image.resize(case['size'], Image.Resampling.LANCZOS)
    options = dict(active=case.get('active', False))
    if name == 'jianhui':
        obs, _ = skill.recognize(image, keyword=case.get('keyword', ''),
                                 slots=case.get('slots', skill.SLOTS), **options)
    else:
        wf = skill.build_workflow(dict(activity_list_scroll=[.65, .25, .22, .32]))
        obs, items = skill.recognize(image, wf, anchors=skill.BattleAnchors(), **options)
        if name == 'fuben' and 'card_x' in case:
            if obs.get('dungeon_tab') != 'normal':
                raise ValueError('ordinary dungeon tab not confirmed')
            card = skill.normal_card(image, items, case.get('window_state', {'normal': 0}))
            center = card[0]['x'] + card[0]['w']/2 if card else None
            low, high = case['card_x']
            if center is None or not low <= center <= high:
                raise ValueError(f'expected card center in {low}..{high}, got {center}')
    for key, expected in case['expect'].items():
        if key not in obs or obs[key] != expected:
            raise ValueError(f'{key}: expected {expected!r}, got {obs.get(key)!r}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path, nargs='?', default=ROOT/'replay-cases/cases.json')
    args = parser.parse_args()
    cases = json.loads(args.manifest.read_text())
    if not cases:
        parser.error('empty manifest')
    failures = 0
    for case in cases:
        try:
            if 'state' not in case['expect']:
                raise ValueError('expect.state required')
            replay(case, args.manifest.parent)
        except Exception as exc:
            print('FAIL', case['image'], exc)
            failures += 1
        else:
            print('PASS', case['image'])
    return int(bool(failures))


if __name__ == '__main__':
    sys.exit(main())
