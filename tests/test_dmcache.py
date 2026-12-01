"""0.6.2 弹幕缓存单测：TTL、损坏回退、原子替换、分P 隔离。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import dmcache  # noqa: E402
from core.danmaku import Collected, Danmaku  # noqa: E402


def sample(text="早", dmid="1"):
    return Collected([Danmaku(1.5, 1, 25, 0xFFFFFF, text, dmid, "u1")], 1, 0)


class DmCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip(self):
        got = sample()
        dmcache.write(self.dir, 123, None, got)
        hit = dmcache.read(self.dir, 123)
        self.assertIsNotNone(hit)
        collected, saved_at = hit
        self.assertEqual(len(collected.danmakus), 1)
        self.assertEqual(collected.danmakus[0].text, "早")
        self.assertEqual(collected.danmakus[0].dmid, "1")
        self.assertEqual(collected.xml_count, 1)
        self.assertGreater(saved_at, 0)

    def test_write_leaves_no_tmp(self):
        dmcache.write(self.dir, 1, None, sample())
        root = Path(dmcache.cache_root(self.dir))
        self.assertEqual([p.name for p in root.glob("*.tmp")], [])
        self.assertEqual([p.name for p in root.glob("*.json")], ["1.json"])

    def test_ttl_expiry(self):
        dmcache.write(self.dir, 1, None, sample())
        payload = json.loads(Path(dmcache.path_for(self.dir, 1)).read_text(encoding="utf-8"))
        saved = payload["saved_at"]
        later = saved + 25 * 3600          # 超过 24h TTL
        self.assertIsNone(dmcache.read(self.dir, 1, now=later))
        # 用 STALE_TTL 时同样的文件仍可读（断网回退）
        stale = dmcache.read(self.dir, 1, ttl=dmcache.STALE_TTL, now=later)
        self.assertIsNotNone(stale)

    def test_part_isolation(self):
        dmcache.write(self.dir, 7, 1, sample("p1", "11"))
        dmcache.write(self.dir, 7, 2, sample("p2", "22"))
        self.assertEqual(dmcache.read(self.dir, 7, 1)[0].danmakus[0].text, "p1")
        self.assertEqual(dmcache.read(self.dir, 7, 2)[0].danmakus[0].text, "p2")
        self.assertIsNone(dmcache.read(self.dir, 7))

    def test_broken_json_returns_none(self):
        dmcache.write(self.dir, 1, None, sample())
        Path(dmcache.path_for(self.dir, 1)).write_text("{not json", encoding="utf-8")
        self.assertIsNone(dmcache.read(self.dir, 1))

    def test_schema_mismatch_returns_none(self):
        path = Path(dmcache.path_for(self.dir, 1, None))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema": 1, "saved_at": 0,
                                    "danmakus": [["1", 1, 25, 0, "x", "1", "u"]]}),
                        encoding="utf-8")
        self.assertIsNone(dmcache.read(self.dir, 1))

    def test_bad_row_shape_returns_none(self):
        path = Path(dmcache.path_for(self.dir, 1))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema": dmcache.SCHEMA, "saved_at": 1e18,
                                    "danmakus": [["oops"]]}), encoding="utf-8")
        self.assertIsNone(dmcache.read(self.dir, 1))

    def test_bad_scalar_counts_return_none(self):
        """合法 JSON + xml_count="abc"：int() 不能穿出 read()。"""
        path = Path(dmcache.path_for(self.dir, 1))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema": dmcache.SCHEMA, "saved_at": 1e18,
                                    "xml_count": "abc", "seg_count": 0,
                                    "danmakus": [[1.0, 1, 25, 0, "x", "1", "u"]]}),
                        encoding="utf-8")
        self.assertIsNone(dmcache.read(self.dir, 1))

    def test_bad_seg_count_returns_none(self):
        path = Path(dmcache.path_for(self.dir, 1))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema": dmcache.SCHEMA, "saved_at": 1e18,
                                    "xml_count": 1, "seg_count": None,
                                    "danmakus": [[1.0, 1, 25, 0, "x", "1", "u"]]}),
                        encoding="utf-8")
        # seg_count 为 None 时按 0 处理（or 0），不抛异常
        hit = dmcache.read(self.dir, 1)
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0].seg_count, 0)

    def test_missing_file(self):
        self.assertIsNone(dmcache.read(self.dir, 999))

    def test_entries_lists_without_touching(self):
        dmcache.write(self.dir, 1, None, sample())
        got = dmcache.entries(self.dir)
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["fresh"])
        self.assertTrue(Path(got[0]["path"]).exists())

    def test_age_note(self):
        self.assertIn("分钟", dmcache.age_note(1000, now=1000 + 120))
        self.assertIn("小时", dmcache.age_note(1000, now=1000 + 5 * 3600))
        self.assertIn("天", dmcache.age_note(1000, now=1000 + 50 * 3600))


if __name__ == "__main__":
    unittest.main()
