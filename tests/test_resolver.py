"""core.resolver 单测：用调研抓到的真实响应当 fixture，不打网络。"""

import gzip
import json
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.resolver import (  # noqa: E402
    API, Episode, HttpClient, ResolveError, Response, looks_like_bili_target,
    resolve,
)

FIX = Path(__file__).resolve().parent / "fixtures" / "resolver"

VIEW_BV = "%s/x/web-interface/view?bvid=BV1ipyUzoE3m" % API
VIEW_AID = "%s/x/web-interface/view?aid=117681567047275" % API
VIEW_EP_BVID = "%s/x/web-interface/view?bvid=BV1sbxF6CEs2" % API
SEASON_EP = "%s/pgc/view/web/season?ep_id=7332806" % API
SEASON_SS = "%s/pgc/view/web/season?season_id=324706" % API
SEASON_MD = "%s/pgc/view/web/season?season_id=28324" % API
CHEESE_EP = "%s/pugv/view/web/season?ep_id=1451035" % API
CHEESE_PAID = "%s/pugv/view/web/season?ep_id=1451037" % API
CHEESE_SS = "%s/pugv/view/web/season?season_id=718743221" % API
MD_PAGE = "https://www.bilibili.com/bangumi/media/md28222083"
B23 = "https://b23.tv/XYzsqGa"
B23_BAD = "https://b23.tv/badcode"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def json_resp(payload, status=200, headers=None):
    h = {"content-type": "application/json"}
    h.update(headers or {})
    return Response(status, h, json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def file_resp(name):
    return Response(200, {"content-type": "application/json"}, (FIX / name).read_bytes())


class FakeHttp(HttpClient):
    """只替换传输层；get_json/get_text 沿用 HttpClient，走 self.request。"""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def request(self, method, url, follow=True):
        self.calls.append((method.upper(), url, follow))
        key = (method.upper(), url)
        if key not in self.routes:
            raise AssertionError("未预期的请求：%s %s" % (method.upper(), url))
        return self.routes[key]


class ResolverTest(unittest.TestCase):
    def setUp(self):
        self.http = FakeHttp({
            ("GET", VIEW_BV): file_resp("ugc_view_bv.json"),
            ("GET", VIEW_AID): file_resp("ugc_view_aid.json"),
            ("GET", VIEW_EP_BVID): file_resp("view_ep_bvid.json"),
            ("GET", SEASON_EP): file_resp("pgc_season_ep.json"),
            ("GET", SEASON_SS): file_resp("pgc_season_ep.json"),
            ("GET", SEASON_MD): file_resp("pgc_season_md.json"),
            ("GET", CHEESE_EP): file_resp("cheese_season.json"),
            ("GET", CHEESE_PAID): file_resp("cheese_season.json"),
            ("GET", CHEESE_SS): file_resp("cheese_season.json"),
            ("GET", MD_PAGE): Response(200, {"content-type": "text/html"},
                                       (FIX / "media_md28222083.html").read_bytes()),
            ("HEAD", B23): Response(302, {"location":
                "https://www.bilibili.com/video/BV1ipyUzoE3m?p=1&share_source=COPY"}, b""),
            ("HEAD", B23_BAD): Response(200, {"bili-status-code": "-404"}, b"{}"),
        })

    def res(self, text):
        return resolve(text, self.http)

    # ---- UGC ----
    def test_bv(self):
        r = self.res("BV1ipyUzoE3m")
        self.assertEqual(r.kind, "ugc")
        self.assertEqual(r.cid, 43936778098)
        self.assertEqual(r.bvid, "BV1ipyUzoE3m")
        self.assertEqual(r.aid, 117681567047275)
        self.assertIn("高二数学", r.title)
        self.assertEqual(len(r.episodes), 35)
        self.assertEqual(r.page, 1)

    def test_av(self):
        r = self.res("av117681567047275")
        self.assertEqual(r.kind, "ugc")
        self.assertEqual(r.bvid, "BV1ipyUzoE3m")
        self.assertEqual(r.cid, 43936778098)

    def test_av_uppercase(self):
        r = self.res("AV117681567047275")
        self.assertEqual(r.cid, 43936778098)

    def test_p3(self):
        r = self.res("https://www.bilibili.com/video/BV1ipyUzoE3m"
                     "?p=3&spm_id_from=333.788&vd_source=x")
        self.assertEqual(r.cid, 43936777007)
        self.assertEqual(r.page, 3)
        self.assertEqual(r.part_title, "【数列】2等差数列定义（易）")
        self.assertEqual(r.episodes[2].cid, 43936777007)

    def test_p_out_of_range(self):
        with self.assertRaises(ResolveError) as cm:
            self.res("https://www.bilibili.com/video/BV1ipyUzoE3m?p=36")
        self.assertIn("超出范围（共 35 P）", str(cm.exception))

    def test_p_zero(self):
        with self.assertRaises(ResolveError) as cm:
            self.res("https://www.bilibili.com/video/BV1ipyUzoE3m?p=0")
        self.assertIn("≥ 1", str(cm.exception))

    def test_share_text(self):
        text = "【【高二数学】选择性必修二】 https://www.bilibili.com/video/BV1ipyUzoE3m?p=3 复制打开"
        r = self.res(text)
        self.assertEqual(r.cid, 43936777007)
        self.assertEqual(r.page, 3)

    def test_url_wins_over_bare_id(self):
        text = "BV1GJ411x7h7 https://www.bilibili.com/video/BV1ipyUzoE3m"
        r = self.res(text)
        self.assertEqual(r.bvid, "BV1ipyUzoE3m")

    # ---- b23 ----
    def test_short_link_schemeless(self):
        r = self.res("b23.tv/XYzsqGa 复制打开")
        self.assertEqual(r.kind, "ugc")
        self.assertEqual(r.cid, 43936778098)
        self.assertEqual(r.source_url, "b23.tv/XYzsqGa 复制打开")

    def test_short_link_invalid(self):
        with self.assertRaises(ResolveError) as cm:
            self.res("https://b23.tv/badcode")
        self.assertIn("无效", str(cm.exception))

    # ---- PGC ----
    def test_ep(self):
        r = self.res("https://www.bilibili.com/bangumi/play/ep7332806")
        self.assertEqual(r.kind, "pgc")
        self.assertEqual(r.cid, 43149165350)
        self.assertEqual(r.ep_id, 7332806)
        self.assertEqual(r.season_id, 324706)
        self.assertEqual(r.media_id, 489152079)
        self.assertEqual(r.part_title, "为什么橙子里会有籽儿")
        self.assertIn("好奇心俱乐部", r.title)
        self.assertEqual(r.episodes[0].ep_id, 7332806)
        sections = {e.section for e in r.episodes if e.section}
        self.assertEqual(sections, {"花絮"})

    def test_ss_list(self):
        r = self.res("https://www.bilibili.com/bangumi/play/ss324706")
        self.assertEqual(r.kind, "pgc")
        self.assertIsNone(r.cid)
        self.assertEqual(r.season_id, 324706)
        self.assertEqual(len(r.episodes), 37)  # 23 正片 + 14 花絮
        self.assertEqual(r.part_title, "")

    def test_md(self):
        r = self.res("https://www.bilibili.com/bangumi/media/md28222083")
        self.assertEqual(r.kind, "pgc")
        self.assertIsNone(r.cid)
        self.assertEqual(r.title, "犬夜叉")
        self.assertEqual(r.season_id, 28324)
        self.assertEqual(r.media_id, 28222083)
        self.assertEqual(len(r.episodes), 169)  # 167 正片 + 2 主题曲

    def test_pgc_bvid_redirect(self):
        r = self.res("BV1sbxF6CEs2")
        self.assertEqual(r.kind, "pgc")
        self.assertEqual(r.cid, 43149165350)
        self.assertEqual(r.ep_id, 7332806)

    # ---- cheese ----
    def test_cheese_ep(self):
        r = self.res("https://www.bilibili.com/cheese/play/ep1451035")
        self.assertEqual(r.kind, "cheese")
        self.assertEqual(r.cid, 43622139983)
        self.assertEqual(r.season_id, 718743221)
        self.assertEqual(r.episodes[0].status, 1)
        self.assertIn("课程介绍", r.part_title)

    def test_cheese_paid_ep_status(self):
        r = self.res("https://www.bilibili.com/cheese/play/ep1451037")
        self.assertEqual(r.cid, 28095218756)
        self.assertEqual(r.part_title, r.episodes[2].title)
        self.assertEqual(r.episodes[2].status, 2)

    def test_cheese_ss_list(self):
        r = self.res("https://www.bilibili.com/cheese/play/ss718743221")
        self.assertEqual(r.kind, "cheese")
        self.assertIsNone(r.cid)
        self.assertEqual(r.season_id, 718743221)
        self.assertEqual(len(r.episodes), 4)
        self.assertEqual({e.status for e in r.episodes}, {1, 2})

    # ---- 错误 ----
    def test_live_is_explicit(self):
        r = self.res("https://live.bilibili.com/123456")
        self.assertEqual(r.kind, "live_error")
        self.assertIn("直播不支持", r.error)
        self.assertEqual(self.http.calls, [])

    def test_garbage(self):
        with self.assertRaises(ResolveError) as cm:
            self.res("这不是一个链接")
        self.assertIn("没找到", str(cm.exception))

    def test_foreign_host(self):
        with self.assertRaises(ResolveError) as cm:
            self.res("https://example.com/video/BV1GJ411x7h7")
        self.assertIn("不支持的站点", str(cm.exception))

    def test_unsupported_page(self):
        with self.assertRaises(ResolveError) as cm:
            self.res("https://www.bilibili.com/read/cv123")
        self.assertIn("暂不支持", str(cm.exception))

    def test_http_500(self):
        self.http.routes[("GET", VIEW_BV)] = Response(500, {}, b"oops")
        with self.assertRaises(ResolveError) as cm:
            self.res("BV1ipyUzoE3m")
        self.assertIn("HTTP 500", str(cm.exception))

    def test_api_code_error(self):
        self.http.routes[("GET", VIEW_BV)] = json_resp(
            {"code": -404, "message": "啥都木有"})
        with self.assertRaises(ResolveError) as cm:
            self.res("BV1ipyUzoE3m")
        self.assertIn("-404", str(cm.exception))
        self.assertIn("啥都木有", str(cm.exception))


class DecodeTest(unittest.TestCase):
    def test_gzip(self):
        raw = gzip.compress(b'{"code":0}')
        self.assertEqual(HttpClient._decode(raw, {"content-encoding": "gzip"}),
                         b'{"code":0}')

    def test_zlib(self):
        raw = zlib.compress(b'{"code":0}')
        self.assertEqual(HttpClient._decode(raw, {"content-encoding": "deflate"}),
                         b'{"code":0}')

    def test_raw_deflate(self):
        c = zlib.compressobj(wbits=-15)
        raw = c.compress(b'{"code":0}') + c.flush()
        self.assertEqual(HttpClient._decode(raw, {"content-encoding": "deflate"}),
                         b'{"code":0}')

    def test_plain(self):
        self.assertEqual(HttpClient._decode(b'{"code":0}', {}), b'{"code":0}')


if __name__ == "__main__":
    unittest.main()


class LooksLikeTargetTest(unittest.TestCase):
    def test_targets(self):
        for text in ("BV1GJ411x7h7", "av12345",
                     "https://www.bilibili.com/video/BV1GJ411x7h7?p=2",
                     "【分享】b23.tv/abc123", "bilibili://video/123"):
            self.assertTrue(looks_like_bili_target(text), text)

    def test_keywords(self):
        for text in ("青之芦苇", "第 14 集", "", "   ", "https://example.com/x"):
            self.assertFalse(looks_like_bili_target(text), text)
