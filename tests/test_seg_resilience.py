"""0.6.2「坏数据不崩」：seg 分段容错单测（全用内存构造的 protobuf）。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.danmaku import (  # noqa: E402
    SEG_MAX_EMPTY_STREAK, SEG_MAX_FAIL_STREAK, Collected, DanmakuError,
    SegReport, collect, fetch_seg,
)
from core.resolver import HttpClient, Response  # noqa: E402

SEG = ("https://api.bilibili.com/x/v2/dm/web/seg.so"
       "?type=1&oid=1&segment_index=%d")
XML_URL = "https://comment.bilibili.com/1.xml"


def varint(n: int) -> bytes:
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def fld_v(fn: int, val: int) -> bytes:
    return varint((fn << 3) | 0) + varint(val)


def fld_s(fn: int, val: str) -> bytes:
    raw = val.encode("utf-8")
    return varint((fn << 3) | 2) + varint(len(raw)) + raw


def elem(dmid: str, text: str, ms: int = 1000, mode: int = 1) -> bytes:
    body = (fld_v(1, int(dmid) if dmid.isdigit() else 1) + fld_v(2, ms)
            + fld_v(3, mode) + fld_v(4, 25) + fld_v(5, 16777215)
            + fld_s(6, "hash") + fld_s(7, text) + fld_s(12, dmid))
    return varint((1 << 3) | 2) + varint(len(body)) + body


def seg_body(*items) -> bytes:
    return b"".join(items)


def resp(body, status=200):
    return Response(status, {}, body)


class FakeHttp(HttpClient):
    """按 URL 返回固定响应；记录每次请求，便于断言重试次数。"""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def request(self, method, url, follow=True):
        self.calls.append(url)
        if url not in self.routes:
            raise ConnectionError("未预期请求：%s" % url)
        r = self.routes[url]
        if isinstance(r, Exception):
            raise r
        return r

    def hits(self, idx):
        return sum(1 for u in self.calls if u.endswith("segment_index=%d" % idx))


class SegResilienceTest(unittest.TestCase):
    def test_middle_segment_500_is_skipped(self):
        """中间一段 500：重试后跳过，后面段照常拿，已拉到的保留。"""
        http = FakeHttp({
            SEG % 1: resp(seg_body(elem("1", "a"), elem("2", "b"))),
            SEG % 2: resp(b"", 500),
            SEG % 3: resp(seg_body(elem("3", "c"))),
            SEG % 4: resp(b"", 304),
        })
        rep = SegReport()
        items = fetch_seg(1, http, report=rep)
        self.assertEqual([d.text for d in items], ["a", "b", "c"])
        self.assertEqual(rep.segments_failed, 1)
        self.assertEqual(rep.segments_bad, 0)
        self.assertTrue(rep.degraded)
        self.assertEqual(http.hits(2), 2, "失败段应重试一次")

    def test_truncated_segment_is_skipped(self):
        """截断的 protobuf 只影响这一段，不炸整次加载。"""
        good = seg_body(elem("10", "x"))
        http = FakeHttp({
            SEG % 1: resp(good),
            SEG % 2: resp(b"\x0a\xff\xff\xff\xff\x0f"),   # 长度远超实际
            SEG % 3: resp(seg_body(elem("11", "y"))),
            SEG % 4: resp(b"", 304),
        })
        rep = SegReport()
        items = fetch_seg(1, http, report=rep)
        self.assertEqual([d.text for d in items], ["x", "y"])
        self.assertEqual(rep.segments_bad, 1)
        self.assertTrue(rep.errors)

    def test_out_of_order_and_duplicated_dmid(self):
        """乱序 + 同 dmid 重复出现：去重且顺序按到达顺序合并。"""
        http = FakeHttp({
            SEG % 1: resp(seg_body(elem("5", "late", ms=9000), elem("4", "early", ms=10))),
            SEG % 2: resp(seg_body(elem("5", "late", ms=9000), elem("6", "mid", ms=4000))),
            SEG % 3: resp(b"", 304),
        })
        items = fetch_seg(1, http)
        self.assertEqual([d.text for d in items], ["late", "early", "mid"])

    def test_stops_after_n_consecutive_empty(self):
        """连续 SEG_MAX_EMPTY_STREAK 段没有新弹幕才停，不因单段空提前收尾。"""
        routes = {SEG % 1: resp(seg_body(elem("1", "a")))}
        for i in range(2, 12):
            routes[SEG % i] = resp(b"")          # 空段（不是 304）
        http = FakeHttp(routes)
        items = fetch_seg(1, http)
        self.assertEqual(len(items), 1)
        # 1 段有数据 + 5 段连续空 → 停；第 7 段起不应再请求
        self.assertEqual(http.hits(6), 1)
        self.assertEqual(http.hits(7), 0)

    def test_empty_segment_does_not_stop_immediately(self):
        """偶然一个空段后还能继续拿到后续段（0.6.1 会在这里提前停）。"""
        http = FakeHttp({
            SEG % 1: resp(b""),
            SEG % 2: resp(seg_body(elem("2", "after-gap"))),
            SEG % 3: resp(b"", 304),
        })
        items = fetch_seg(1, http)
        self.assertEqual([d.text for d in items], ["after-gap"])

    def test_all_segments_fail_returns_empty_without_raise(self):
        routes = {SEG % i: resp(b"", 429) for i in range(1, 20)}
        rep = SegReport()
        items = fetch_seg(1, FakeHttp(routes), report=rep)
        self.assertEqual(items, [])
        # 失败段有自己的阈值，不与“空段”共用 5 段
        self.assertEqual(rep.segments_failed, SEG_MAX_FAIL_STREAK)
        self.assertGreater(SEG_MAX_FAIL_STREAK, SEG_MAX_EMPTY_STREAK)
        self.assertTrue(rep.degraded)

    def test_failure_streak_does_not_borrow_empty_budget(self):
        """连续 5 段失败不该像空段那样收尾：还能继续往后拉。"""
        routes = {SEG % i: resp(b"", 500) for i in range(1, 6)}
        routes[SEG % 6] = resp(seg_body(elem("60", "late-ok")))
        routes[SEG % 7] = resp(b"", 304)
        rep = SegReport()
        items = fetch_seg(1, FakeHttp(routes), report=rep)
        self.assertEqual([d.text for d in items], ["late-ok"])
        self.assertEqual(rep.segments_failed, 5)

    def test_network_exception_is_retried_then_skipped(self):
        http = FakeHttp({
            SEG % 1: resp(seg_body(elem("1", "a"))),
            SEG % 2: ConnectionResetError("boom"),
            SEG % 3: resp(seg_body(elem("3", "c"))),
            SEG % 4: resp(b"", 304),
        })
        rep = SegReport()
        items = fetch_seg(1, http, report=rep)
        self.assertEqual([d.text for d in items], ["a", "c"])
        self.assertEqual(rep.segments_failed, 1)
        self.assertEqual(http.hits(2), 2)


class CollectDegradedTest(unittest.TestCase):
    def test_xml_ok_seg_partial_keeps_both(self):
        http = FakeHttp({
            XML_URL: resp(b"<i><d p='1,1,25,16777215,0,0,hash1,100'>xml</d></i>"),
            SEG % 1: resp(seg_body(elem("200", "seg"))),
            SEG % 2: resp(b"", 500),
            SEG % 3: resp(b"", 304),
        })
        got = collect(1, http)
        self.assertEqual(len(got.danmakus), 2)
        self.assertEqual(got.xml_count, 1)
        self.assertEqual(got.seg_count, 1)
        self.assertEqual(got.seg_failed, 1)
        self.assertTrue(got.seg_degraded)

    def test_seg_only_still_usable_when_xml_blocked(self):
        http = FakeHttp({
            XML_URL: resp(b"<html>risk</html>"),
            SEG % 1: resp(seg_body(elem("1", "a"), elem("2", "b"))),
            SEG % 2: resp(b"", 304),
        })
        got = collect(1, http)
        self.assertEqual(len(got.danmakus), 2)
        self.assertEqual(got.xml_count, 0)
        self.assertFalse(got.seg_degraded)

    def test_both_empty_and_broken_raises(self):
        http = FakeHttp({
            XML_URL: resp(b"<html>risk</html>"),
            SEG % 1: resp(b"", 500),
            SEG % 2: resp(b"", 500),
            SEG % 3: resp(b"", 500),
            SEG % 4: resp(b"", 500),
            SEG % 5: resp(b"", 500),
        })
        with self.assertRaises(DanmakuError):
            collect(1, http)

    def test_collected_defaults_keep_backward_compat(self):
        c = Collected()
        self.assertEqual((c.seg_failed, c.seg_bad, c.seg_errors), (0, 0, []))
        self.assertFalse(c.seg_degraded)


if __name__ == "__main__":
    unittest.main()
