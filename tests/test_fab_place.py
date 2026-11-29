"""悬浮“弹”标签定位的纯函数测试。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helper.fab_place import FabSpot, place_edge_tab  # noqa: E402

TAB = (22, 48)
SCREEN = (1707, 1067)


class PlaceEdgeTabTest(unittest.TestCase):
    def test_right_side_outside(self):
        # 窗口 (361,228)-(1345,731)：x=1347，y=228+(503-48)//2=455
        self.assertEqual(place_edge_tab((361, 228, 1345, 731), TAB, SCREEN),
                         FabSpot(1347, 455, True))

    def test_right_edge_falls_inside(self):
        # 右边只剩 17px：收进窗口内 x=1690-22-2=1666
        self.assertEqual(place_edge_tab((600, 200, 1690, 900), TAB, SCREEN),
                         FabSpot(1666, 526, False))

    def test_fullscreen_hidden(self):
        self.assertIsNone(place_edge_tab((0, 0, 1707, 1067), TAB, SCREEN))

    def test_none_hidden(self):
        self.assertIsNone(place_edge_tab(None, TAB, SCREEN))

    def test_bad_input(self):
        self.assertIsNone(place_edge_tab((10, 10, 10, 10), TAB, SCREEN))
        self.assertIsNone(place_edge_tab(("a", 0, 1, 1), TAB, SCREEN))

    def test_clamped_inside_screen(self):
        spot = place_edge_tab((-100, 200, 200, 600), TAB, SCREEN)
        self.assertEqual(spot.x, 202)
        self.assertEqual(spot.y, 200 + (400 - 48) // 2)


if __name__ == "__main__":
    unittest.main()
