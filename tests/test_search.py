"""core.search 单测：真实接口 fixture（2026-11-29 采集）+ 风控重试。"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.search import (  # noqa: E402
    SearchError, _media_hit, _video_hit, clean_title, human_count,
    search_bilibili, suggest_titles, web_search_url,
)

FIX = ROOT / "tests" / "fixtures" / "search"


def fixture(name):
    return (FIX / name).read_bytes()


class FakeGet:
    """按 search_type 返回 fixture；记录调用，便于断言限速/去重。"""

    def __init__(self, status=200, bangumi=True, video=True, fails=0):
        self.calls = []
        self.status = status
        self.bangumi = bangumi
        self.video = video
        self.fails = fails

    def __call__(self, url):
        self.calls.append(url)
        if self.fails > 0:
            self.fails -= 1
            return 412, b"<html>412</html>"
        if "search_type=media_bangumi" in url:
            return (200, fixture("bangumi.json")) if self.bangumi else (200, b'{"code":0,"data":{"result":[]}}')
        if "search_type=media_ft" in url:
            return 200, b'{"code":0,"data":{"result":[]}}'
        return (200, fixture("video.json")) if self.video else (200, b'{"code":0,"data":{"result":[]}}')


class CleanTitleTest(unittest.TestCase):
    def test_strips_em_and_unescapes(self):
        self.assertEqual(clean_title('<em class="keyword">青之芦苇</em> 第二季'),
                         "青之芦苇 第二季")
        self.assertEqual(clean_title("A&amp;B"), "A&B")
        self.assertEqual(clean_title(""), "")


class SearchTest(unittest.TestCase):
    def test_parses_bangumi_first(self):
        get = FakeGet()
        with mock.patch("core.search.time.sleep"):
            hits = search_bilibili("青之芦苇", http_get=get)
        self.assertGreater(len(hits), 3)
        first = hits[0]
        self.assertEqual(first.title, "青之芦苇")
        self.assertEqual(first.kind, "番剧")
        self.assertEqual(first.season_id, 41575)
        self.assertEqual(first.ep_count, 24)
        self.assertEqual(first.url, "https://www.bilibili.com/bangumi/play/ss41575")
        videos = [h for h in hits if h.kind == "视频"]
        self.assertTrue(videos)
        self.assertTrue(videos[0].bvid.startswith("BV"))
        self.assertEqual(videos[0].url,
                         "https://www.bilibili.com/video/%s" % videos[0].bvid)

    def test_retries_on_412(self):
        get = FakeGet(fails=1)
        with mock.patch("core.search.time.sleep"):
            hits = search_bilibili("青之芦苇", http_get=get)
        self.assertTrue(hits)
        self.assertGreaterEqual(len(get.calls), 2)

    def test_gives_up_with_readable_error(self):
        get = FakeGet(fails=99)
        with mock.patch("core.search.time.sleep"):
            with self.assertRaises(SearchError) as cm:
                search_bilibili("青之芦苇", http_get=get)
        self.assertIn("限速", str(cm.exception))

    def test_empty_keyword(self):
        with self.assertRaises(SearchError):
            search_bilibili("   ")

    def test_no_hits_is_empty_list(self):
        get = FakeGet(bangumi=False, video=False)
        with mock.patch("core.search.time.sleep"):
            self.assertEqual(search_bilibili("没有的东西", http_get=get), [])

    def test_dedupes_and_limits(self):
        get = FakeGet()
        with mock.patch("core.search.time.sleep"):
            hits = search_bilibili("青之芦苇", http_get=get, limit=3)
        urls = [h.url for h in hits]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertEqual(len(hits), 3)

    def test_broken_json_is_readable(self):
        def get(url):
            return 200, b"<html>not json</html>"
        with mock.patch("core.search.time.sleep"):
            with self.assertRaises(SearchError) as cm:
                search_bilibili("x", http_get=get)
        self.assertIn("JSON", str(cm.exception))


class SuggestTest(unittest.TestCase):
    """suggest 接口（认拼音）：2026-11-29 实测响应做 fixture。"""

    def test_parses_values_in_order(self):
        calls = []

        def get(url):
            calls.append(url)
            return 200, fixture("suggest.json")

        titles = suggest_titles("qingzhiluwei", http_get=get)
        self.assertEqual(titles[:3], ["青之芦苇", "青之芦苇第一季", "青之芦苇 第二季"])
        self.assertIn("term=qingzhiluwei", calls[0])
        self.assertIn("s.search.bilibili.com", calls[0])

    def test_empty_term_does_not_request(self):
        calls = []
        self.assertEqual(suggest_titles("  ", http_get=lambda u: calls.append(u)), [])
        self.assertEqual(calls, [])

    def test_dedupes_and_limits(self):
        body = json.dumps({"code": 0, "result": {"tag": [
            {"value": "A"}, {"value": "A"}, {"value": "B"}, {"value": "C"}]}},
            ensure_ascii=False).encode("utf-8")
        titles = suggest_titles("x", http_get=lambda u: (200, body), limit=2)
        self.assertEqual(titles, ["A", "B"])

    def test_http_error_is_readable(self):
        with self.assertRaises(SearchError) as cm:
            suggest_titles("x", http_get=lambda u: (412, b"<html>412</html>"))
        self.assertIn("412", str(cm.exception))

    def test_broken_json_is_readable(self):
        with self.assertRaises(SearchError) as cm:
            suggest_titles("x", http_get=lambda u: (200, b"<html>"))
        self.assertIn("JSON", str(cm.exception))

    def test_no_tags_is_empty(self):
        body = json.dumps({"code": 0, "result": {}}).encode("utf-8")
        self.assertEqual(suggest_titles("x", http_get=lambda u: (200, body)), [])



class WebSearchUrlTest(unittest.TestCase):
    def test_keyword_becomes_browser_search(self):
        url = web_search_url("蒋介石 黄埔")
        self.assertTrue(url.startswith("https://search.bilibili.com/all?keyword="))
        self.assertIn("%E8%92%8B%E4%BB%8B%E7%9F%B3", url)
        self.assertIn("%20", url)

    def test_empty_opens_search_home(self):
        self.assertEqual(web_search_url("  "), "https://search.bilibili.com/")


if __name__ == "__main__":
    unittest.main()


class DanmakuCountTest(unittest.TestCase):
    """搜索结果自带弹幕数：只解析/显示，不发额外请求。"""

    def test_video_hit_reads_danmaku(self):
        hit = _video_hit({"bvid": "BV1xx411c7mD", "title": "<em>标题</em>",
                          "duration": "10:00", "author": "UP", "danmaku": 272})
        self.assertEqual(hit.danmaku, 272)
        self.assertEqual(hit.extra, "10:00\u3000UP")

    def test_video_hit_falls_back_to_video_review(self):
        hit = _video_hit({"bvid": "BV1xx", "title": "t", "video_review": "1234"})
        self.assertEqual(hit.danmaku, 1234)

    def test_video_hit_bad_count_is_zero(self):
        for value in ("abc", None, -5, [1], {"x": 1}):
            hit = _video_hit({"bvid": "BV1xx", "title": "t", "danmaku": value})
            self.assertEqual(hit.danmaku, 0, value)

    def test_media_hit_has_no_count(self):
        hit = _media_hit({"season_id": 324706, "title": "番", "ep_size": 12}, "番剧")
        self.assertEqual(hit.danmaku, 0)

    def test_human_count(self):
        self.assertEqual(human_count(0), "—")
        self.assertEqual(human_count(860), "860")
        self.assertEqual(human_count(9999), "9999")
        self.assertEqual(human_count(10000), "1.0万")
        self.assertEqual(human_count(123456), "12.3万")
        self.assertEqual(human_count(100_000_000), "1.0亿")
        self.assertEqual(human_count(None), "—")
