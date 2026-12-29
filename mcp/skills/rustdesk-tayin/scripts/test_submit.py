"""Submission may remain on the same board while the game uploads the ink."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image

import tayin


class SubmitTests(unittest.IsolatedAsyncioTestCase):
    async def run_attempt(self, states, expected, actions=None):
        click = AsyncMock()
        board = Image.new('RGB',(646,486))
        layout = dict(device='mock',native_resolution=list(board.size))
        window = dict(name='w1',rect=[0,0,*board.size])
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(tayin,'capture',AsyncMock(return_value=board)), \
                patch.object(tayin,'recognize',side_effect=states), \
                patch.object(tayin,'panel_hint',return_value=False), \
                patch.object(asyncio,'sleep',AsyncMock()):
            status = await tayin.attempt(click,layout,window,Path(directory),states[0])
            self.assertEqual(status,expected)
        self.assertEqual([call.args[0] for call in click.await_args_list], actions or ['click'])

    async def test_counter_recheck_does_not_repeat_drag(self):
        initial = dict(failures=5, strokes=1, progress=45, finish=(417,377), board=(245,146,187))
        ready = dict(initial, strokes=0, progress=65)
        ink = tayin.np.zeros((96, 96), dtype=bool)
        ink[20:32, 20:70] = True
        with patch.object(tayin, 'shadow', return_value=ink):
            for count in (1, 11):
                await self.run_attempt([initial, dict(initial, strokes=count), ready, None],
                                       'panel_gone_check_result', ['drag_path', 'click'])
            await self.run_attempt([initial]*3, 'review_stroke', ['drag_path'])

    async def test_upload_does_not_resubmit_or_release_early(self):
        ready = dict(failures=5,strokes=12,progress=95,paper=(264,377),finish=(417,377),board=(245,146,187))
        await self.run_attempt([ready,ready,ready,None],'panel_gone_check_result')

    async def test_failed_submission_cannot_resubmit(self):
        ready = dict(failures=5,strokes=12,progress=95,paper=(264,377),finish=(417,377),board=(245,146,187))
        await self.run_attempt([ready,dict(ready,failures=4,progress=0,strokes=15)],'review_submission_failed')


if __name__=='__main__':
    unittest.main()
