"""版本号单一来源：helper/__init__.py 与打包元数据必须一致。

0.7.2 发布时踩过：setup_app.py 手写 VERSION=0.7.1，setup 里找 0.7.1 的载荷
zip，装的是 0.7.2 的包 → 找不到文件 → 窗口版 exe 弹错误框，CI 冒烟测试挂死。
"""

import os
import unittest

from helper import __version__

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class VersionSyncTest(unittest.TestCase):
    def test_version_looks_sane(self):
        parts = __version__.split(".")
        self.assertEqual(len(parts), 3, "版本号要三段式：%r" % __version__)
        self.assertTrue(all(p.isdigit() for p in parts))

    def test_packaging_metadata_matches(self):
        for name in ("version_info.txt", "setup_version_info.txt"):
            with open(os.path.join(ROOT, "packaging", name),
                      encoding="utf-8") as f:
                text = f.read()
            self.assertIn("StringStruct('FileVersion', '%s')" % __version__,
                          text, "%s 的 FileVersion 落后于 helper/__init__.py" % name)
            self.assertIn("StringStruct('ProductVersion', '%s')" % __version__,
                          text, "%s 的 ProductVersion 落后于 helper/__init__.py" % name)

    def test_setup_payload_follows_version(self):
        with open(os.path.join(ROOT, "packaging", "setup_app.py"),
                  encoding="utf-8") as f:
            text = f.read()
        self.assertIn('PAYLOAD = "DanmuDock-%s-win64.zip" % VERSION', text)
        self.assertNotIn('VERSION = "0.', text, "setup_app.py 不要再手写版本号")
