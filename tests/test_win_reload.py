"""helper.win_reload 的纯字节布局单测；Win32 调用只在 Windows 实机验证。"""

import os
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helper.win_reload import (  # noqa: E402
    DROPFILES_HEADER_SIZE, drop_ass, drop_ass_for_pid, find_window_for_pid,
    pack_dropfiles,
)


class DropFilesTest(unittest.TestCase):
    def test_layout(self):
        path = os.path.abspath("macast.ass")
        data = pack_dropfiles(path)
        p_files, x, y, f_nc, f_wide = struct.unpack("<IiiII",
                                                   data[:DROPFILES_HEADER_SIZE])
        self.assertEqual(p_files, 20)
        self.assertEqual((x, y), (0, 0))
        self.assertEqual(f_nc, 0)
        self.assertEqual(f_wide, 1)
        text = data[DROPFILES_HEADER_SIZE:].decode("utf-16-le")
        self.assertEqual(text.rstrip("\x00"), path)
        self.assertTrue(text.endswith("\x00\x00"))

    def test_non_windows_is_noop(self):
        if os.name == "nt":
            self.skipTest("只在 Linux 上验证降级")
        self.assertIsNone(find_window_for_pid(os.getpid()))
        self.assertFalse(drop_ass(123, os.path.abspath("x.ass")))
        self.assertFalse(drop_ass_for_pid(os.getpid(), os.path.abspath("x.ass")))


if __name__ == "__main__":
    unittest.main()
