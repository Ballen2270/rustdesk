"""Replay screenshot OCR through the same interface used by the skills."""

import argparse
import itertools
import json
import time
from pathlib import Path

from PIL import Image

from _framework.vision import ocr


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--calls', type=int, default=10)
    parser.add_argument('images', nargs='+', type=Path)
    args = parser.parse_args()
    if args.calls < 1:
        parser.error('--calls must be positive')

    samples = []
    for path in args.images:
        with Image.open(path) as image:
            samples.append((path, image.convert('RGB')))
    failed = False
    for index, (path, image) in enumerate(itertools.islice(itertools.cycle(samples), args.calls), 1):
        started = time.monotonic()
        record = dict(call=index, image=str(path))
        try:
            record['items'] = ocr(image)
        except Exception as error:
            failed = True
            record['error'] = repr(error)
        record['seconds'] = time.monotonic() - started
        print(json.dumps(record, ensure_ascii=False), flush=True)
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
