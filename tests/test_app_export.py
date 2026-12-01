"""helper.app 导出 ASS / 打开目录兜底（0.7.2，全部离线）。"""

import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.disable(logging.CRITICAL)

import helper.app as app_module  # noqa: E402
from core.config import Config  # noqa: E402
from core.danmaku import Danmaku  # noqa: E402
from helper.app import HelperApp, HelperError, safe_filename  # noqa: E402


class SafeFilenameTest(unittest.TestCase):
    def test_illegal_chars_removed(self):
        self.assertEqual(safe_filename('a/b\\c:d*e?f"g<h>i|j'), "abcdefghij")

    def test_control_chars_removed(self):
        self.assertEqual(safe_filename("a\x00\x1fb\x7f"), "ab")

    def test_empty_falls_back(self):
        self.assertEqual(safe_filename(""), "danmaku")
        self.assertEqual(safe_filename(None), "danmaku")
        self.assertEqual(safe_filename(" ... "), "danmaku")

    def test_trimmed_and_truncated(self):
        self.assertEqual(safe_filename("  标题 . "), "标题")
        self.assertLessEqual(len(safe_filename("长" * 300)), 80)


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = Config(setting_dir=str(self.dir / "cfg"),
                          state_dir=str(self.dir / "state"))
        self.cfg.http_enabled = False
        self.app = HelperApp(self.cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def _load(self, title="测试视频", body="[Script Info]\n"):
        ass = Path(self.app._ass_path())
        ass.parent.mkdir(parents=True, exist_ok=True)
        ass.write_text(body, encoding="utf-8")
        self.app._last_danmakus = [Danmaku(1.0, 1, 25, 0xFFFFFF, "早", "1", "u1")]
        self.app._last_title = title
        return ass, str(ass.parent)

    def test_ass_dir_without_danmaku(self):
        with self.assertRaises(HelperError):
            self.app.ass_dir()

    def test_ass_dir_missing_file(self):
        self.app._last_danmakus = [Danmaku(1.0, 1, 25, 0xFFFFFF, "早")]
        with self.assertRaises(HelperError):
            self.app.ass_dir()

    def test_ass_dir_points_to_ass_folder(self):
        _ass, folder = self._load()
        self.assertEqual(self.app.ass_dir(), folder)

    def test_export_copies_content(self):
        _ass, _folder = self._load(body="[Script Info]\nDialogue: 0,0:00:01.00\n")
        out = self.app.export_ass(str(self.dir / "out"))
        self.assertTrue(out.endswith("测试视频.ass"))
        self.assertEqual(Path(out).read_text(encoding="utf-8"),
                         "[Script Info]\nDialogue: 0,0:00:01.00\n")

    def test_export_sanitizes_title(self):
        self._load(title='a/b:c*?"<>|d')
        out = self.app.export_ass(str(self.dir / "out"))
        self.assertEqual(os.path.basename(out), "abcd.ass")

    def test_export_overwrites_existing(self):
        _ass, _folder = self._load(body="new")
        dest = self.dir / "out"
        dest.mkdir()
        target = dest / "测试视频.ass"
        target.write_text("old", encoding="utf-8")
        out = self.app.export_ass(str(dest))
        self.assertEqual(Path(out).read_text(encoding="utf-8"), "new")

    def test_export_creates_dest_dir(self):
        self._load()
        nested = self.dir / "a" / "b"
        out = self.app.export_ass(str(nested))
        self.assertTrue(Path(out).is_file())

    def test_export_without_danmaku(self):
        with self.assertRaises(HelperError):
            self.app.export_ass(str(self.dir / "out"))

    def test_export_source_missing(self):
        self.app._last_danmakus = [Danmaku(1.0, 1, 25, 0xFFFFFF, "早")]
        self.app._last_title = "测试视频"
        with self.assertRaises(HelperError):
            self.app.export_ass(str(self.dir / "out"))

    def test_export_empty_dest(self):
        self._load()
        with self.assertRaises(HelperError):
            self.app.export_ass("")

    def test_open_ass_dir_windows(self):
        _ass, folder = self._load()
        with mock.patch.object(app_module.os, "name", "nt"), \
                mock.patch.object(app_module.os, "startfile",
                                  create=True) as startfile:
            self.assertEqual(self.app.open_ass_dir(), folder)
        startfile.assert_called_once_with(folder)

    def test_open_ass_dir_posix(self):
        _ass, folder = self._load()
        with mock.patch.object(app_module.os, "name", "posix"), \
                mock.patch.object(app_module.sys, "platform", "linux"), \
                mock.patch.object(app_module.subprocess, "Popen") as popen:
            self.assertEqual(self.app.open_ass_dir(), folder)
        self.assertEqual(popen.call_args[0][0], ["xdg-open", folder])

    def test_open_ass_dir_failure(self):
        self._load()
        with mock.patch.object(app_module.os, "name", "nt"), \
                mock.patch.object(app_module.os, "startfile", create=True,
                                  side_effect=OSError("boom")):
            with self.assertRaises(HelperError) as cm:
                self.app.open_ass_dir()
        self.assertIn("打开目录失败", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
