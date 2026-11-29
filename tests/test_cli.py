"""CLI 冒烟：bili_danmaku.py 离线路径（不联网）。"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bili_danmaku.py"
XML = ROOT / "tests" / "fixtures" / "danmaku" / "xml_ugc_p3.xml"


def run(*args):
    # Windows 管道下 Python 默认用 cp1252，中文会被 stderr 的 backslashreplace
    # 写成 \uXXXX；子进程和父进程都钉成 UTF-8，断言才与 console 输出一致。
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, encoding="utf-8",
                          env=env, cwd=ROOT)


class CliTest(unittest.TestCase):
    def test_offline_xml(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out.ass"
            r = run("--xml", str(XML), "--out", str(out))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("弹幕 83 条，写入 83 条", r.stderr)
            text = out.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("[Script Info]"))
            self.assertEqual(text.count("Dialogue: "), 83)

    def test_no_args(self):
        r = run()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--xml", r.stderr)

    def test_bad_res(self):
        r = run("--xml", str(XML), "--res", "abc")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--res", r.stderr)


if __name__ == "__main__":
    unittest.main()
