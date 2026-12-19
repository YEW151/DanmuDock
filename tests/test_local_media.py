"""本地播放识别单测：窗口标题 → 片名/集号（纯字符串，不碰 Win32）。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helper.app import clean_search_title, title_episode  # noqa: E402
from helper.local_media import (clean_media_name, is_player_title,  # noqa: E402
                                media_name, parse_window_title, search_keyword)


class LocalMediaTest(unittest.TestCase):
    def test_player_title(self):
        self.assertTrue(is_player_title("a.mkv - PotPlayer"))
        self.assertTrue(is_player_title("a.mkv - PotPlayer64"))
        self.assertTrue(is_player_title("a.mkv - PotPlayerMini64"))
        self.assertFalse(is_player_title("PotPlayer"))
        self.assertFalse(is_player_title("DanmuDock"))
        self.assertFalse(is_player_title(""))

    def test_media_name(self):
        self.assertEqual(media_name("a.MP4 - PotPlayer"), "a.MP4")
        # Macast 投的网络流：不是本地文件，别抢
        self.assertIsNone(media_name("13.m3u8 - PotPlayer"))
        self.assertIsNone(media_name("http://x/a.mp4 - PotPlayer"))
        self.assertIsNone(media_name("PotPlayer"))

    def test_clean_media_name(self):
        self.assertEqual(
            clean_media_name("[Nekomoe kissaten] 葬送的芙莉莲 - 01 [1080p][CHT].mkv"),
            "葬送的芙莉莲 - 01")
        self.assertEqual(
            clean_media_name("The.Matrix.1999.1080p.BluRay.x264.mkv"),
            "The Matrix 1999")
        self.assertEqual(clean_media_name("[Group] 进击的巨人 第05集.mkv"),
                         "进击的巨人 第05集")
        self.assertEqual(clean_media_name("【喵萌】孤独摇滚 第3集[简繁].mp4"),
                         "孤独摇滚 第3集")

    def test_parse_window_title(self):
        media = parse_window_title(4242, 99, "葬送的芙莉莲 - 01.mkv - PotPlayer")
        self.assertIsNotNone(media)
        self.assertEqual(media.pid, 4242)
        self.assertEqual(media.hwnd, 99)
        self.assertEqual(media.stem, "葬送的芙莉莲 - 01")
        self.assertEqual(media.key, "local:4242:葬送的芙莉莲 - 01.mkv")
        self.assertIsNone(parse_window_title(1, 2, "PotPlayer"))

    def test_filename_becomes_search_keyword(self):
        """片名清洗后交给站内搜索：去集号 + 取集号。"""
        stem = clean_media_name("[VCB-Studio] 葬送的芙莉莲 - 01 [1080p].mkv")
        self.assertEqual(clean_search_title(stem), "葬送的芙莉莲")
        self.assertEqual(title_episode(stem), 1)
        self.assertEqual(clean_search_title("进击的巨人 第05集"), "进击的巨人")
        self.assertEqual(title_episode("进击的巨人 第05集"), 5)
        # 电影名里的年份不能被当集号
        self.assertEqual(title_episode(clean_media_name("The.Matrix.1999.mkv")), 0)

    def test_search_keyword_shortens_long_titles(self):
        self.assertEqual(
            search_keyword("2026-11-11不抵抗是谁的责任？蒋介石为何坚持攘外必先安内？"),
            "不抵抗是谁的责任")
        self.assertEqual(search_keyword("葬送的芙莉莲 - 01"), "葬送的芙莉莲 - 01")
        self.assertEqual(search_keyword("a" * 40), "a" * 30)
        self.assertEqual(search_keyword(""), "")

    def test_bracket_only_filename_is_recognized(self):
        """整个文件名都在括号里时不能把片名删空（2026-12-19 实机窗口标题）。"""
        title = "【2026-12-11】【历史调研室112】.mp4 - PotPlayer"
        media = parse_window_title(4300, 1183054, title)
        self.assertIsNotNone(media)
        self.assertEqual(media.stem, "2026-12-11 历史调研室112")
        self.assertEqual(search_keyword(media.stem), "历史调研室112")

    def test_real_local_file_end_to_end(self):
        """22:20 用户机器上真实在放的文件（窗口标题实测）。"""
        title = ("2026-11-11不抵抗是谁的责任？蒋介石为何坚持攘外必先安内？"
                 "【历史调研室110】.mp4 - PotPlayer")
        media = parse_window_title(41660, 1577064, title)
        self.assertEqual(media.stem, "2026-11-11不抵抗是谁的责任？蒋介石为何坚持攘外必先安内？")
        keyword = clean_search_title(search_keyword(media.stem))
        self.assertEqual(keyword, "不抵抗是谁的责任")


if __name__ == "__main__":
    unittest.main()
