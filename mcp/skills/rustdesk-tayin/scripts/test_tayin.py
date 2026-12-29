"""Run with the supplied reference JPEG. All inputs go to the local mock."""
import asyncio
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
from mcp.server.mcpserver import MCPServer, Image as MCPImage

import tayin


def mock_server(image):
    server = MCPServer(name='tayin-test', version='0.1.0')
    info = tayin.recognize(image)
    left, top, size = info['board']
    data = io.BytesIO()
    image.save(data, format='PNG')

    @server.tool()
    def screenshot(device: str, format: str, max_width: int, wait_for_new_frame: bool):
        return MCPImage(data=data.getvalue(), format='png')

    @server.tool()
    def drag_path(device: str, points: list[list[int]]):
        assert 2 <= len(points) <= 512
        assert all(left <= x < left+size and top <= y < top+size for x, y in points)
        return 'ok'

    @server.tool()
    def click(device: str, x: int, y: int, humanize: bool):
        assert (x,y) in (info['paper'], info['finish'])
        return 'ok'

    server.run()


async def test(image, source):
    info = tayin.recognize(image)
    assert (info['failures'], info['strokes'], info['progress']) == (5, 15, 0)
    assert 0 < len(tayin.plan(image, info['board'], 15)) <= 15
    assert not tayin.recognize(Image.new('RGB', image.size))
    for width, height in [(651,490), (653,492), (610,464)]:
        frame = image.crop((278,0,1002,545)) if image.width == 1280 else image
        small = frame.resize((width,height))
        current = tayin.recognize(small)
        assert current and current['strokes'] == 15, (width, current)
        assert tayin.plan(small, current['board'], 15)
    spec = dict(command=sys.executable, args=[str(Path(__file__).resolve()), source, 'mock'])
    layout = dict(device='mock', native_resolution=list(image.size))
    window = dict(name='test', rect=[0,0,*image.size])
    async with tayin.open_session(spec, Path.cwd()) as session:
        call = tayin.make_call(session, lambda: False)
        last = dict(info, strokes=1)
        empty = dict(info, strokes=0, progress=42)
        ready = dict(info, strokes=0, progress=60)
        for states, expected in [
            ([info, dict(info, strokes=14, progress=75), None], 'panel_gone_check_result'),
            ([info, info, info], 'review_stroke'),
            ([last, empty, dict(last, failures=4), dict(ready, failures=4), None], 'panel_gone_check_result'),
            ([dict(empty, failures=1)], 'review_limit'),
        ]:
            with TemporaryDirectory() as directory, patch.object(tayin, 'recognize', side_effect=states), patch.object(tayin,'panel_hint',return_value=False):
                result = await tayin.attempt(call, layout, window, Path(directory), states[0])
                assert result == expected, result
    print('PASS')


if __name__ == '__main__':
    source = str(Path(sys.argv[1]).resolve())
    image = Image.open(source).convert('RGB')
    if sys.argv[2:] == ['mock']:
        mock_server(image)
    else:
        asyncio.run(test(image, source))
