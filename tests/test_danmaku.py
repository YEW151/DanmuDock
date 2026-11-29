"""core.danmaku 单测：用调研抓到的 XML / seg 二进制当 fixture。"""

import gzip
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.danmaku import (  # noqa: E402
    Collected, Danmaku, DanmakuError, collect, fetch_seg, fetch_xml,
    merge, parse_seg, parse_xml,
)
from core.resolver import HttpClient, Response  # noqa: E402

# 调研原始响应裁成的 fixture（见 tests/fixtures/danmaku/README.md），
# 不直接依赖 docs/research：公开分支不含调研数据。
D = ROOT / "tests" / "fixtures" / "danmaku"
XML_URL = "https://comment.bilibili.com/1.xml"
SEG1 = ("https://api.bilibili.com/x/v2/dm/web/seg.so"
        "?type=1&oid=1&segment_index=1")
SEG2 = ("https://api.bilibili.com/x/v2/dm/web/seg.so"
        "?type=1&oid=1&segment_index=2")


class FakeHttp(HttpClient):
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def request(self, method, url, follow=True):
        self.calls.append((method.upper(), url))
        if (method.upper(), url) not in self.routes:
            raise AssertionError("未预期请求：%s %s" % (method.upper(), url))
        return self.routes[(method.upper(), url)]


def resp(body, status=200, headers=None):
    return Response(status, headers or {}, body)


class XmlTest(unittest.TestCase):
    def test_p3_83(self):
        items = parse_xml((D / "xml_ugc_p3.xml").read_bytes())
        self.assertEqual(len(items), 83)
        self.assertTrue(all(d.text for d in items))
        self.assertEqual(items[0].time, 556.087)
        self.assertEqual(items[0].text, "嘻嘻")
        self.assertEqual(items[0].mode, 1)
        self.assertEqual(items[0].user, "26e6e398")   # p[6] 用户哈希
        self.assertTrue(all(d.user for d in items))

    def test_3600(self):
        self.assertEqual(len(parse_xml((D / "xml_126445964.xml").read_bytes())), 3600)

    def test_gzip(self):
        raw = gzip.compress((D / "xml_ugc_p3.xml").read_bytes())
        self.assertEqual(len(parse_xml(raw)), 83)

    def test_risk_html(self):
        with self.assertRaises(DanmakuError) as cm:
            parse_xml("<html><body>出错啦</body></html>".encode("utf-8"))
        self.assertIn("风控", str(cm.exception))

    def test_broken_xml(self):
        with self.assertRaises(DanmakuError):
            parse_xml(b"<i><d p='1,1,25'>x</d>")

    def test_short_p_skipped(self):
        self.assertEqual(parse_xml(b"<i><d p='1,1'>x</d><d p='2,1,25,0'>y</d></i>")[0].text, "y")


class SegTest(unittest.TestCase):
    def test_seg1_1215(self):
        items = parse_seg((D / "seg_idx1.bin").read_bytes())
        self.assertEqual(len(items), 1215)
        self.assertEqual(items[0].time, 0.723)
        self.assertEqual(items[0].mode, 5)
        self.assertEqual(items[0].color, 16740868)
        self.assertEqual(items[0].text, "恭喜你打开了宝藏！")
        self.assertEqual(items[0].dmid, "29039224491081731")
        self.assertEqual(items[0].user, "be5316d0")   # seg 字段 6 midHash
        self.assertTrue(all(d.user for d in items))

    def test_seg2_1101(self):
        self.assertEqual(len(parse_seg((D / "seg_idx2.bin").read_bytes())), 1101)

    def test_empty(self):
        self.assertEqual(parse_seg(b""), [])

    def test_json_error(self):
        with self.assertRaises(DanmakuError) as cm:
            parse_seg(b'{"code":-400,"message":"\xe8\xaf\xb7\xe6\xb1\x82\xe9\x94\x99\xe8\xaf\xaf"}')
        self.assertIn("-400", str(cm.exception))

    def test_truncated(self):
        with self.assertRaises(DanmakuError):
            parse_seg(b"\x0a\x05abc")


class FetchTest(unittest.TestCase):
    def test_fetch_xml(self):
        http = FakeHttp({("GET", XML_URL): resp((D / "xml_ugc_p3.xml").read_bytes())})
        self.assertEqual(len(fetch_xml(1, http)), 83)

    def test_fetch_xml_http_error(self):
        http = FakeHttp({("GET", XML_URL): resp(b"", status=412)})
        with self.assertRaises(DanmakuError):
            fetch_xml(1, http)

    def test_fetch_seg_stops_on_304(self):
        http = FakeHttp({
            ("GET", SEG1): resp((D / "seg_idx1.bin").read_bytes()),
            ("GET", SEG2): resp(b"", status=304),
        })
        self.assertEqual(len(fetch_seg(1, http)), 1215)
        self.assertEqual([c[1] for c in http.calls], [SEG1, SEG2])

    def test_collect(self):
        http = FakeHttp({
            ("GET", XML_URL): resp((D / "xml_ugc_p3.xml").read_bytes()),
            ("GET", SEG1): resp((D / "seg_idx1.bin").read_bytes()),
            ("GET", SEG2): resp(b"", status=304),
        })
        c = collect(1, http)
        self.assertIsInstance(c, Collected)
        self.assertEqual(c.xml_count, 83)
        self.assertEqual(c.seg_count, 1215)
        self.assertEqual(len(c.danmakus), 1298)  # 两组样本无 dmid 交集
        times = [d.time for d in c.danmakus]
        self.assertEqual(times, sorted(times))


class MergeTest(unittest.TestCase):
    def test_dedupe_and_order(self):
        xml = [Danmaku(2.0, 1, 25, 0xFFFFFF, "xml-b", "b"),
               Danmaku(3.0, 1, 25, 0xFFFFFF, "xml-c", "c")]
        seg = [Danmaku(1.0, 1, 25, 0xFFFFFF, "seg-a", "a"),
               Danmaku(2.0, 5, 25, 0xFF0000, "seg-b", "b")]
        out = merge(xml, seg)
        self.assertEqual([d.text for d in out], ["seg-a", "xml-b", "xml-c"])
        self.assertEqual(out[1].mode, 1)  # 同 dmid 时 XML 优先

    def test_without_dmid(self):
        a = Danmaku(1.0, 1, 25, 0, "x")
        b = Danmaku(1.0, 1, 25, 0, "x")
        self.assertEqual(len(merge([a], [b])), 1)


if __name__ == "__main__":
    unittest.main()
