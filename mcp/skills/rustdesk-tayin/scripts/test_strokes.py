import unittest

import numpy as np
from PIL import Image, ImageDraw

import tayin


class StrokeTests(unittest.TestCase):
    board = (0, 0, 192)

    def check_routes(self, image, expected):
        mask = np.asarray(image)
        routes = list(tayin.routes(mask, self.board))
        self.assertEqual(len(routes), expected)
        visited = np.zeros_like(mask)
        for path, points in routes:
            self.assertTrue(mask[tuple(path.T)].all())
            self.assertLessEqual(np.abs(np.diff(path, axis=0)).max(), 1)
            self.assertTrue(2 <= len(points) <= 512)
            self.assertLessEqual(((np.abs(np.diff(points, axis=0)).max(1)+3)//4).sum(), 640)
            visited[tuple(path.T)] = True
        self.assertTrue(visited[tayin.skeleton(mask) != 0].all())

    def test_one_press_for_bends_forks_and_loops(self):
        for shape in ('7', '3', 'cross', 'ring'):
            with self.subTest(shape=shape):
                image = Image.new('1', (96, 96))
                draw = ImageDraw.Draw(image)
                if shape == '7':
                    draw.line((24, 24, 67, 20, 40, 77), fill=1, width=9)
                elif shape == '3':
                    draw.line((34, 18, 65, 18, 39, 44, 65, 44, 32, 76), fill=1, width=11)
                elif shape == 'cross':
                    draw.line((48, 10, 48, 86), fill=1, width=7)
                    draw.line((10, 48, 86, 48), fill=1, width=7)
                else:
                    draw.ellipse((12, 12, 84, 84), outline=1, width=8)
                self.check_routes(image, 1)

    def test_no_bridge_over_blank_or_duplicate_drag(self):
        image = Image.new('1', (96, 96))
        draw = ImageDraw.Draw(image)
        draw.line((10, 20, 80, 20), fill=1, width=8)
        draw.line((10, 60, 80, 60), fill=1, width=8)
        self.check_routes(image, 2)
        ink = np.asarray(image)
        used = set()
        first = tayin.next_path(ink, ink, self.board, used)
        second = tayin.next_path(ink, ink, self.board, used, progress=60)
        self.assertTrue(first and second and first != second)
        self.assertIsNone(tayin.next_path(ink, ink, self.board, used, progress=60))
        self.assertEqual(tayin.SUBMIT_PROGRESS, 60)

    def test_long_path_split_at_bridge_limit(self):
        image = Image.new('1', (96, 96))
        points = []
        for i, y in enumerate(range(6, 91, 4)):
            points.extend([(6,y), (90,y)] if i%2 == 0 else [(90,y), (6,y)])
        ImageDraw.Draw(image).line(points, fill=1)
        self.check_routes(image, 2)

    def test_retouch_only_below_threshold(self):
        ink = np.zeros((96,96), dtype=bool)
        ink[20:36, 12:82] = True
        remaining = ink.copy()
        remaining[20:30] = False
        used = set()
        self.assertIsNotNone(tayin.next_path(ink, ink, self.board, used))
        self.assertIsNone(tayin.next_path(ink, remaining, self.board, used, progress=60))
        self.assertIsNotNone(tayin.next_path(ink, remaining, self.board, used, progress=59))

    def test_slow_at_start_turn_and_end(self):
        paced = tayin.pace(np.array([[10,10],[30,10],[30,40]]))
        self.assertEqual(paced[:2], [[10,10],[12,10]])
        i = paced.index([30,10])
        self.assertEqual(paced[i-1:i+2], [[28,10],[30,10],[30,12]])
        self.assertEqual(paced[-2:], [[30,38],[30,40]])

    def test_wide_shape_finishes_without_filling_every_pixel(self):
        image = Image.new('1', (96,96))
        ImageDraw.Draw(image).line((34,18,65,18,39,44,65,44,32,76), fill=1, width=11)
        mask = np.asarray(image)
        (_, points), = tayin.routes(mask, self.board)
        painted = Image.new('1', image.size)
        ImageDraw.Draw(painted).line([(x//2,y//2) for x,y in points], fill=1, width=4)
        coverage = (np.asarray(painted) & mask).sum()/mask.sum()
        self.assertGreaterEqual(coverage, .60)
        self.assertLess(coverage, .8)
