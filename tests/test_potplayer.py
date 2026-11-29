"""core.potplayer 单测：查找顺序、启动参数、seek、进程存活、ASS 写入。"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.potplayer import (  # noqa: E402
    find_potplayer, format_seek, launch_argv, process_alive, write_ass,
    write_empty_ass,
)


class PotPlayerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def exe(self, name="PotPlayerMini64.exe"):
        path = self.dir / name
        path.write_bytes(b"")
        return str(path)

    def test_find_explicit_wins(self):
        exe = self.exe()
        self.assertEqual(find_potplayer(exe, candidates=[]), exe)

    def test_find_registry_then_candidates(self):
        reg = self.exe("reg.exe")
        cand = self.exe("cand.exe")
        self.assertEqual(find_potplayer(None, candidates=[cand], registry_reader=lambda: [reg]),
                         reg)
        self.assertEqual(find_potplayer(None, candidates=[cand], registry_reader=lambda: []),
                         cand)

    def test_find_skips_bad_paths(self):
        cand = self.exe()
        self.assertEqual(find_potplayer(str(self.dir / "missing.exe"),
                                        candidates=[str(self.dir / "nope.exe"), cand],
                                        registry_reader=lambda: ["/nope"]), cand)

    def test_find_missing(self):
        self.assertIsNone(find_potplayer(None, candidates=[], registry_reader=lambda: []))

    def test_format_seek(self):
        self.assertEqual(format_seek(0), "00:00:00.000")
        self.assertEqual(format_seek(3723.5), "01:02:03.500")
        self.assertEqual(format_seek(-5), "00:00:00.000")

    def test_launch_argv(self):
        argv = launch_argv("P.exe", "http://x/v.mkv", r"C:\a\macast.ass",
                           title="标题", start=65)
        self.assertEqual(argv, ["P.exe", "http://x/v.mkv", "/sub=C:\\a\\macast.ass",
                                "/autoplay", "/seek=00:01:05.000", "/title=标题"])

    def test_launch_argv_minimal(self):
        self.assertEqual(launch_argv("P.exe", "u"), ["P.exe", "u", "/autoplay"])

    def test_launch_argv_requires_exe_url(self):
        with self.assertRaises(ValueError):
            launch_argv("", "u")
        with self.assertRaises(ValueError):
            launch_argv("P.exe", "")

    def test_process_alive(self):
        self.assertTrue(process_alive(os.getpid()))
        self.assertFalse(process_alive(0))
        self.assertFalse(process_alive(None))
        self.assertFalse(process_alive(2 ** 31 - 1))

    def test_write_ass_and_empty(self):
        target = self.dir / "sub" / "macast.ass"
        write_ass(str(target), "[Script Info]\n")
        self.assertEqual(target.read_text(encoding="utf-8"), "[Script Info]\n")
        write_empty_ass(str(target))
        text = target.read_text(encoding="utf-8")
        self.assertIn("[Events]", text)
        self.assertNotIn("Dialogue:", text)


if __name__ == "__main__":
    unittest.main()
