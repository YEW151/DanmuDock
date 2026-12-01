"""helper.app 单测：预览/选集/加载管线、设置、剪贴板、单实例、热键解析。

全部离线：FakeHttp 用调研 fixture，collector 用假弹幕，不启动真实 HTTP/UI。
"""

import argparse
import json
import logging
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.disable(logging.CRITICAL)

from core.config import Config  # noqa: E402
from core.danmaku import Collected, Danmaku  # noqa: E402
from core.resolver import API, HttpClient, Response  # noqa: E402
from helper.app import (  # noqa: E402
    HelperApp, HelperError, SingleInstance, clean_search_title, parse_hotkey,
    pick_best_hit, pinyin_term, stream_key, title_episode,
)
from core.search import SearchHit  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "resolver"
VIEW_BV = "%s/x/web-interface/view?bvid=BV1ipyUzoE3m" % API
SEASON_SS = "%s/pgc/view/web/season?season_id=324706" % API


class FakeHttp(HttpClient):
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def request(self, method, url, follow=True):
        self.calls.append((method, url))
        key = (method.upper(), url)
        if key not in self.routes:
            raise AssertionError("未预期的请求：%s %s" % (method, url))
        return self.routes[key]


def fixture(name):
    return Response(200, {"content-type": "application/json"},
                    (FIX / name).read_bytes())


class FakeCollector:
    def __init__(self, items):
        self.items = list(items)
        self.calls = []

    def __call__(self, cid, http):
        self.calls.append(cid)
        return Collected(list(self.items), len(self.items), 0)


class FakeReloader:
    def __init__(self):
        self.calls = []
        self.ok = True
        self.failures = 0          # 接下来多少次返回失败（模拟窗口未就绪）

    def __call__(self, pid, path):
        self.calls.append((pid, path))
        if self.failures > 0:
            self.failures -= 1
            return False
        return self.ok


class FakeListener:
    def __init__(self):
        self.events = []

    def on_state(self, state):
        self.events.append(("state", state))

    def on_preview(self, preview):
        self.events.append(("preview", preview))

    def on_result(self, result):
        self.events.append(("result", result))

    def on_error(self, message):
        self.events.append(("error", message))

    def on_status(self, message):
        self.events.append(("status", message))

    def on_clipboard_target(self, target):
        self.events.append(("clipboard", target))

    def on_search(self, hits):
        self.events.append(("search", hits))

    def names(self):
        return [e[0] for e in self.events]

    def wait(self, name, timeout=2.0):
        end = time.time() + timeout
        while time.time() < end:
            for event in self.events:
                if event[0] == name:
                    return event[1]
            time.sleep(0.01)
        return None


import helper.app as app_module

app_module.RELOAD_RETRY_DELAY = 0.0


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state_path = self.dir / "bili_state.json"
        self.cfg = Config(setting_dir=str(self.dir), state_dir=str(self.dir))
        # 插件初始挂载的空 ASS（Macast 目录）；助手自己的 ASS 在 runtime/
        self.state_ass = self.dir / "macast.ass"
        self.ass_path = Path(self.cfg.ass_path)
        self.cfg.http_enabled = False
        self.listener = FakeListener()
        self.http = FakeHttp({
            ("GET", VIEW_BV): fixture("ugc_view_bv.json"),
            ("GET", SEASON_SS): fixture("pgc_season_ep.json"),
        })
        self.collector = FakeCollector([
            Danmaku(1.0, 1, 25, 0xFFFFFF, "早", "1", "u1"),
            Danmaku(9.0, 1, 25, 0xFFFFFF, "晚", "2", "u2"),
        ])
        self.reloader = FakeReloader()
        self.app = HelperApp(self.cfg, listener=self.listener,
                             state_path=str(self.state_path), http=self.http,
                             collector=self.collector,
                             reloader=self.reloader)

    def tearDown(self):
        self.app.shutdown()
        self.tmp.cleanup()

    def write_state(self, **extra):
        data = {"url": "http://192.168.1.2/v.mkv", "title": "",
                "title_source": "", "start": 0, "pid": 4242,
                "ass": str(self.state_ass), "status": "playing", "ts": 1,
                "player": "potplayer"}
        data.update(extra)
        self.state_path.write_text(json.dumps(data), encoding="utf-8")

    # ---- 预览 ----
    def test_preview_ugc(self):
        self.write_state()
        p = self.app.preview("BV1ipyUzoE3m")
        self.assertEqual(p.result.kind, "ugc")
        self.assertEqual(p.result.cid, 43936778098)
        self.assertFalse(p.needs_choice)
        self.assertEqual(p.episode_count, 35)

    def test_preview_ss_needs_choice(self):
        p = self.app.preview("https://www.bilibili.com/bangumi/play/ss324706")
        self.assertIsNone(p.result.cid)
        self.assertTrue(p.needs_choice)
        self.assertEqual(p.episode_count, 37)

    def test_preview_live_rejected(self):
        with self.assertRaises(HelperError) as cm:
            self.app.preview("https://live.bilibili.com/123")
        self.assertIn("直播", str(cm.exception))

    def test_preview_empty(self):
        with self.assertRaises(HelperError):
            self.app.preview("   ")

    def test_preview_cached_per_target(self):
        """点悬浮窗刷新时，同一集的 season 请求 10 分钟内不再重发。"""
        calls = []
        real = self.app.resolver.resolve

        def counting(text):
            calls.append(text)
            return real(text)

        self.app.resolver.resolve = counting
        first = self.app.preview("BV1ipyUzoE3m")
        second = self.app.preview("BV1ipyUzoE3m")
        self.assertIs(second, first)
        self.assertEqual(calls, ["BV1ipyUzoE3m"])
        self.app.preview("BV1ipyUzoE3m", use_cache=False)
        self.assertEqual(len(calls), 2)

    # ---- 加载 ----
    def test_load_single(self):
        self.write_state(title="视频", title_source="dlna")
        p = self.app.preview("BV1ipyUzoE3m")
        result = self.app.load(p)
        self.assertTrue(result.ok)
        self.assertEqual(result.cid, 43936778098)
        self.assertEqual(result.total, 2)
        self.assertEqual(result.events, 2)
        self.assertEqual(self.collector.calls, [43936778098])
        self.assertEqual(self.reloader.calls, [(4242, str(self.ass_path))])
        self.assertTrue(result.reloaded)
        self.assertIn("WM_DROPFILES", result.note)
        self.assertIn("过滤：无过滤", result.note)
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertIn("Dialogue:", text)
        self.assertIn("早", text)
        # 不再按 cid 留档：数据目录里只保留一个当前 ASS，避免越积越多
        self.assertFalse((Path(self.cfg.setting_dir) / "danmaku").exists())

    def test_load_reload_off(self):
        self.cfg.reload_mode = "off"
        p = self.app.preview("BV1ipyUzoE3m")
        result = self.app.load(p)
        self.assertFalse(result.reloaded)
        self.assertEqual(self.reloader.calls, [])
        self.assertIn("reload_mode=off", result.note)

    def test_load_reload_failure(self):
        self.reloader.ok = False
        p = self.app.preview("BV1ipyUzoE3m")
        result = self.app.load(p)
        self.assertFalse(result.reloaded)
        self.assertIn("自动重载失败", result.note)

    def test_load_without_pid_skips_reload(self):
        self.write_state(pid=None)
        p = self.app.preview("BV1ipyUzoE3m")
        result = self.app.load(p)
        self.assertFalse(result.reloaded)
        self.assertEqual(self.reloader.calls, [])
        self.assertIn("自动重载失败", result.note)

    def test_load_start_shift(self):
        self.write_state(start=5)
        p = self.app.preview("BV1ipyUzoE3m")
        result = self.app.load(p)
        self.assertEqual(result.events, 1)
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertNotIn("早", text)
        self.assertIn("晚", text)
        self.assertIn("0:00:04.00", text)

    def test_local_target_ignores_cast_start(self):
        """本地文件不套用残留的投屏 DLNA 起播点，否则整集弹幕会被移出时间轴。"""
        self.write_state(start=5, status="exited", pid=None)
        self.app.bind_target("local:4242:蒋介石106.mp4")
        p = self.app.preview("BV1ipyUzoE3m")
        result = self.app.load(p)
        self.assertEqual(result.events, 2)
        text = (Path(self.cfg.local_dir) / "macast-local-4242.ass").read_text(
            encoding="utf-8")
        self.assertIn("早", text)
        self.assertIn("晚", text)

    def test_local_load_does_not_record_cast_match(self):
        """本地加载不写投屏 matches，否则残留的投屏键会被本地这部覆盖。"""
        self.write_state(start=5, status="exited", pid=None)
        self.app.bind_target("local:4242:蒋介石106.mp4")
        p = self.app.preview("BV1ipyUzoE3m")
        self.app.load(p)
        self.assertFalse(self.cfg.matches)

    def test_stream_key_strips_query(self):
        self.assertEqual(stream_key("http://x/a/14.m3u8?sign=1&t=2"), "/a/14.m3u8")
        self.assertEqual(stream_key(""), "")

    def test_pinyin_term_from_dir(self):
        self.assertEqual(pinyin_term("/dongman/riben/2022/qingzhiluwei1592/14.m3u8"),
                         "qingzhiluwei")
        self.assertEqual(pinyin_term("http://host/OnePiece/15.m3u8"), "onepiece")
        # 不是拼音线索：纯数字集号、含中文、带下划线、太短
        self.assertEqual(pinyin_term("/a/14.m3u8"), "")
        self.assertEqual(pinyin_term("/番剧/青之芦苇/14.m3u8"), "")
        self.assertEqual(pinyin_term("/a/qing_zhi/14.m3u8"), "")
        self.assertEqual(pinyin_term("/a/ab/14.m3u8"), "")
        self.assertEqual(pinyin_term(""), "")

    def test_hint_for_url_uses_suggester_and_caches(self):
        calls = []

        def suggester(term):
            calls.append(term)
            return ["青之芦苇", "青之芦苇第一季", "青汁芦苇"]

        app = HelperApp(self.cfg, listener=FakeListener(),
                        state_path=str(self.state_path), http=self.http,
                        collector=FakeCollector([]), reloader=FakeReloader(),
                        suggester=suggester)
        try:
            url = "http://host/dongman/riben/2022/qingzhiluwei1592/14.m3u8"
            self.assertEqual(app.hint_for_url(url), "青之芦苇")   # 取最短
            self.assertEqual(app.hint_for_url(url), "青之芦苇")   # 命中缓存
            self.assertEqual(calls, ["qingzhiluwei"])
        finally:
            app.shutdown()

    def test_hint_for_url_quiet_on_error_and_no_term(self):
        def boom(term):
            raise RuntimeError("网络炸了")

        app = HelperApp(self.cfg, listener=FakeListener(),
                        state_path=str(self.state_path), http=self.http,
                        collector=FakeCollector([]), reloader=FakeReloader(),
                        suggester=boom)
        try:
            self.assertEqual(app.hint_for_url("http://host/qingzhiluwei/14.m3u8"), "")
            self.assertEqual(app.hint_for_url("http://host/14.m3u8"), "")
        finally:
            app.shutdown()

    def test_clean_search_title_strips_episode(self):
        self.assertEqual(clean_search_title("青之芦苇14"), "青之芦苇")
        self.assertEqual(clean_search_title("青之芦苇 第14话"), "青之芦苇")
        self.assertEqual(clean_search_title("青之芦苇EP14"), "青之芦苇")
        self.assertEqual(clean_search_title("青之芦苇 第二季"), "青之芦苇 第二季")
        self.assertEqual(clean_search_title("第14集"), "第14集")   # 不削成空
        self.assertEqual(clean_search_title("命运石之门0"), "命运石之门0")  # 0 不是集号
        self.assertEqual(clean_search_title("86"), "86")          # 纯数字片名
        self.assertEqual(clean_search_title(""), "")

    def test_title_episode(self):
        self.assertEqual(title_episode("青之芦苇14"), 14)
        self.assertEqual(title_episode("青之芦苇 第15话"), 15)
        self.assertEqual(title_episode("青之芦苇EP16"), 16)
        self.assertEqual(title_episode("青之芦苇 第二季"), 0)

    def test_title_episode_boundaries(self):
        """年份、分辨率、纯数字片名都不是集号；四位集号要认。"""
        self.assertEqual(title_episode("86"), 0)              # 纯数字片名
        self.assertEqual(title_episode("The.Matrix.1999"), 0)  # 年份
        self.assertEqual(title_episode("某番 1080"), 0)        # 分辨率
        self.assertEqual(title_episode("某番 S02E03"), 3)      # 季集写法
        self.assertEqual(title_episode("海贼王 1001"), 1001)   # 四位数集号

    def test_pick_best_hit_prefers_exact_with_kind_bonus(self):
        hits = [SearchHit("青之芦苇 第14话 剪辑", "视频", "u1"),
                SearchHit("青之芦苇", "番剧", "u2", season_id=41575, ep_count=24),
                SearchHit("青汁芦苇", "番剧", "u3", season_id=1)]
        self.assertIs(pick_best_hit(hits, "青之芦苇"), hits[1])

    def test_pick_best_hit_returns_none_when_unrelated(self):
        hits = [SearchHit("完全无关的视频", "视频", "u1")]
        self.assertIsNone(pick_best_hit(hits, "青之芦苇"))
        self.assertIsNone(pick_best_hit([], "青之芦苇"))
        self.assertIsNone(pick_best_hit(hits, ""))

    def test_pick_best_hit_video_prefix_beats_nothing(self):
        hits = [SearchHit("无关", "视频", "u1"), SearchHit("青之芦苇14 片段", "视频", "u2")]
        self.assertIs(pick_best_hit(hits, "青之芦苇"), hits[1])

    def test_resolve_keyword_title_then_pinyin_then_empty(self):
        calls = []

        def suggester(term):
            calls.append(term)
            return ["青之芦苇"]

        app = HelperApp(self.cfg, listener=FakeListener(),
                        state_path=str(self.state_path), http=self.http,
                        collector=FakeCollector([]), reloader=FakeReloader(),
                        suggester=suggester)
        try:
            # 标题可用：不再请求 suggest
            keyword, number = app.resolve_keyword(
                "http://host/dongman/qingzhiluwei1592/14.m3u8", "青之芦苇14")
            self.assertEqual((keyword, number), ("青之芦苇", 14))
            self.assertEqual(calls, [])
            # 标题不可用：退回拼音 suggest，集号仍取自地址
            keyword, number = app.resolve_keyword(
                "http://host/dongman/qingzhiluwei1592/15.m3u8", "")
            self.assertEqual((keyword, number), ("青之芦苇", 15))
            self.assertEqual(calls, ["qingzhiluwei"])
            # 都拿不到：空关键词，不搜（集号仍从地址取到，但没关键词不会搜）
            keyword, number = app.resolve_keyword("http://host/14.m3u8", "")
            self.assertEqual((keyword, number), ("", 14))
        finally:
            app.shutdown()

    def test_series_auto_match_next_episode(self):
        p = self.app.preview("https://www.bilibili.com/bangumi/play/ss324706")
        first, second = p.result.episodes[0], p.result.episodes[1]
        self.write_state(url="http://host/dongman/%d.m3u8" % first.index)
        self.app.load(p, first)
        self.assertIn("/dongman", self.cfg.series)

        self.write_state(url="http://host/dongman/%d.m3u8" % second.index)
        self.app.refresh_state()
        self.assertFalse(self.app.has_loaded)          # 换集后旧缓存不再冒充已加载
        entry = self.app.auto_match_for_url(
            "http://host/dongman/%d.m3u8" % second.index)
        self.assertEqual(entry["mode"], "series")
        self.assertEqual(entry["cid"], second.cid)
        result = self.app.load_auto(entry)
        self.assertEqual(result.cid, second.cid)
        self.assertIn(second.cid, self.collector.calls)

    def test_url_change_blanks_old_ass_and_snapshot(self):
        """换集（同一 PotPlayer 进程切源）不能让上一集弹幕继续挂着。"""
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        snapshot = Path(self.cfg.last_snapshot_path)
        self.assertTrue(snapshot.exists())
        self.assertIn("Dialogue:", self.ass_path.read_text(encoding="utf-8"))

        self.write_state(url="http://192.168.1.2/other.mkv")
        self.app.refresh_state()
        self.assertFalse(self.app.has_loaded)
        self.assertNotIn("Dialogue:", self.ass_path.read_text(encoding="utf-8"))
        self.assertFalse(snapshot.exists())
        self.assertEqual(self.reloader.calls[-1], (4242, str(self.ass_path)))

    def test_cast_switch_retries_blank_reload(self):
        """换集瞬间窗口未就绪：清空 ASS 的重载要重试，不能只投一次就放弃。"""
        self.write_state(url="http://host/a/13.m3u8")
        self.app.refresh_state(force=True)
        self.assertEqual(self.reloader.calls, [])

        self.reloader.failures = 4          # 前 4 次“找不到窗口”，第 5 次成功
        self.write_state(url="http://host/a/14.m3u8")
        self.app.refresh_state(force=True)
        self.assertEqual(len(self.reloader.calls), 5)
        self.assertNotIn("Dialogue:", self.ass_path.read_text(encoding="utf-8"))

    def test_cast_switch_no_retry_when_reload_off(self):
        """reload_mode=off 时不该为“重试”白睡 5 秒：一次都不投。"""
        self.write_state(url="http://host/a/13.m3u8")
        self.app.refresh_state(force=True)
        self.cfg.reload_mode = "off"
        self.write_state(url="http://host/a/14.m3u8")
        self.app.refresh_state(force=True)
        self.assertEqual(self.reloader.calls, [])

    def test_cast_switch_back_does_not_restore_stale_loaded(self):
        """13→14→13：共用 ASS 已被清空，切回 13 不能凭旧会话冒充“已加载”。"""
        self.write_state(url="http://host/a/13.m3u8")
        self.app.refresh_state(force=True)
        self.app._last_danmakus = [Danmaku(1.0, 1, 25, 0xFFFFFF, "x", "1", "u")]
        self.write_state(url="http://host/a/14.m3u8")
        self.app.refresh_state(force=True)
        self.assertFalse(self.app.has_loaded)
        self.write_state(url="http://host/a/13.m3u8")
        self.app.refresh_state(force=True)
        self.assertFalse(self.app.has_loaded)

    def test_snapshot_restores_after_restart(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        snapshot = Path(self.cfg.last_snapshot_path)
        self.assertTrue(snapshot.exists())

        app2 = HelperApp(self.cfg, listener=FakeListener(),
                         state_path=str(self.state_path), http=self.http,
                         collector=FakeCollector([]), reloader=FakeReloader())
        try:
            info = app2.restore_last()
            self.assertIsNotNone(info)
            self.assertEqual(info["title"], "【高二数学】选择性必修二！零基础讲解！从零开始拯救学渣！")
            self.assertEqual(len(app2.danmaku_snapshot()), 2)
            # 恢复后过滤/屏蔽直接用快照重算，不再下载
            events, _ = app2.set_filters(max_on_screen=1)
            self.assertEqual(events, 1)
        finally:
            app2.shutdown()

    def test_snapshot_not_restored_for_other_url(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        self.write_state(url="http://192.168.1.2/other.mkv")
        app2 = HelperApp(self.cfg, listener=FakeListener(),
                         state_path=str(self.state_path), http=self.http,
                         collector=FakeCollector([]), reloader=FakeReloader())
        try:
            self.assertIsNone(app2.restore_last())
        finally:
            app2.shutdown()

    def test_close_removes_snapshot(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        snapshot = Path(self.cfg.last_snapshot_path)
        self.assertTrue(snapshot.exists())
        self.app.close_danmaku()
        self.assertFalse(snapshot.exists())

    def test_match_recorded_and_reloaded(self):
        self.write_state()
        first = self.app.load(self.app.preview("BV1ipyUzoE3m"))
        self.assertTrue(first.ok)
        entry = self.app.match_for_state(self.app.state)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["key"], "/v.mkv")
        self.assertEqual(entry["cid"], 43936778098)
        self.assertEqual(entry["target"], "BV1ipyUzoE3m")
        self.assertTrue(entry["title"])

        second = self.app.load_match(entry["key"])
        self.assertTrue(second.ok)
        self.assertEqual(second.cid, first.cid)
        # 0.6.2：同 cid 24h 内命中本地缓存，不再重复请求
        self.assertEqual(len(self.collector.calls), 1)
        self.assertTrue(second.cached)
        self.assertIn("本地缓存", second.note)
        # 强制刷新才会真正重拉
        third = self.app.load(self.app.preview("BV1ipyUzoE3m"), force_refresh=True)
        self.assertFalse(third.cached)
        self.assertEqual(len(self.collector.calls), 2)

    def test_clear_cache_removes_derived_keeps_config_and_user_files(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        runtime = Path(self.cfg.ass_path)
        self.assertTrue(runtime.exists())
        logs = Path(self.cfg.logs_dir)
        logs.mkdir(parents=True, exist_ok=True)
        rotated = logs / "bili_helper.log.1"
        rotated.write_text("old", encoding="utf-8")
        active = logs / "bili_helper.log"
        active.write_text("current", encoding="utf-8")
        legacy = Path(self.cfg.setting_dir) / "danmaku"
        legacy.mkdir()
        old = legacy / "123.ass"
        old.write_text("old", encoding="utf-8")
        notes = legacy / "notes.txt"
        notes.write_text("用户自己放的", encoding="utf-8")

        names = {Path(path).name for path, _size in self.app.cache_files()}
        self.assertNotIn("macast.ass", names)        # 当前字幕不删（PotPlayer 还挂着）
        self.assertIn("bili_helper.log.1", names)
        self.assertIn("123.ass", names)
        self.assertNotIn("bili_helper.log", names)   # 当前日志不删
        self.assertNotIn("notes.txt", names)         # 非程序生成的文件不碰

        count, freed = self.app.clear_cache()
        self.assertGreaterEqual(count, 2)
        self.assertGreater(freed, 0)
        self.assertTrue(runtime.exists())            # 保留空字幕，别让 PotPlayer 报错
        self.assertNotIn("Dialogue:", runtime.read_text(encoding="utf-8"))
        self.assertFalse(rotated.exists())
        self.assertTrue(active.exists())
        self.assertFalse(old.exists())
        self.assertTrue(notes.exists())
        self.assertEqual(self.app.danmaku_snapshot(), [])

    def test_clear_cache_counts_snapshot_deleted_by_close(self):
        """快照先被 close_danmaku 删掉，统计仍要算进去（曾只报 614 B）。"""
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        snapshot = Path(self.cfg.last_snapshot_path)
        self.assertTrue(snapshot.exists())
        size = snapshot.stat().st_size
        count, freed = self.app.clear_cache()
        self.assertFalse(snapshot.exists())
        self.assertGreaterEqual(freed, size)
        self.assertGreaterEqual(count, 1)     # 至少快照
        self.assertTrue(Path(self.cfg.ass_path).exists())   # 字幕文件留着（空）

    def test_local_cache_files_live_in_local_dir(self):
        """本地字幕/快照放 runtime/local/，投屏仍用 runtime 根。"""
        self.write_state(status="stopped", pid=None, url=None)
        self.app.refresh_state(force=True)
        self.app.bind_target("local:7777")
        self.assertTrue(self.app._ass_path().startswith(
            str(Path(self.cfg.local_dir))))
        self.assertTrue(self.app._snapshot_path().startswith(
            str(Path(self.cfg.local_dir))))

    def test_cache_entries_protects_current_ass_and_labels_snapshot(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        entries = {Path(e["path"]).name: e for e in self.app.cache_entries()}
        self.assertTrue(entries["macast.ass"]["protected"])
        snap = entries[Path(self.cfg.last_snapshot_path).name]
        self.assertIn("弹幕快照", snap["label"])
        self.assertFalse(snap["protected"])

    def test_cache_entries_includes_danmaku_cache(self):
        """0.6.2 弹幕响应缓存要出现在清理清单里，否则“清理缓存”清不掉。"""
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        entries = [e for e in self.app.cache_entries() if e["kind"] == "dmcache"]
        self.assertTrue(entries)
        self.assertTrue(all("dmcache" in e["path"] for e in entries))

    def test_clear_selected_only_deletes_chosen(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        snap = Path(self.cfg.last_snapshot_path)
        logs = Path(self.cfg.logs_dir)
        logs.mkdir(parents=True, exist_ok=True)
        rotated = logs / "bili_helper.log.1"
        rotated.write_text("old", encoding="utf-8")
        count, _freed = self.app.clear_selected([str(rotated)])
        self.assertEqual(count, 1)
        self.assertFalse(rotated.exists())
        self.assertTrue(snap.exists())

    def test_clear_selected_current_ass_blanks_not_deletes(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        ass = Path(self.cfg.ass_path)
        snap = Path(self.cfg.last_snapshot_path)
        self.assertTrue(snap.exists())
        self.app.clear_selected([str(ass)])
        self.assertTrue(ass.exists())
        self.assertNotIn("Dialogue:", ass.read_text(encoding="utf-8"))
        self.assertFalse(snap.exists())          # 清当前字幕时快照一起删
        self.assertFalse(self.app.has_loaded)

    def test_cast_snapshot_autocleaned_on_drop(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        self.app.drop_target(self.app.target)
        self.assertFalse(Path(self.cfg.last_snapshot_path).exists())
        self.assertNotIn("Dialogue:", Path(self.cfg.ass_path).read_text(
            encoding="utf-8"))

    def test_local_ass_not_autocleaned_on_drop(self):
        self.write_state(status="stopped", pid=None, url=None)
        self.app.refresh_state(force=True)
        self.app.bind_target("local:7777")
        ass = Path(self.app._ass_path())
        ass.parent.mkdir(parents=True, exist_ok=True)
        ass.write_text("x", encoding="utf-8")
        self.app.drop_target("local:7777")
        self.assertTrue(ass.exists())            # 本地清理交给手动

    def test_stale_cast_snapshot_autocleaned_on_bind(self):
        self.write_state(status="stopped", pid=None, url=None)
        self.app.refresh_state(force=True)
        self.app.bind_target("local:7777")
        snap = Path(self.cfg.last_snapshot_path)
        snap.parent.mkdir(parents=True, exist_ok=True)
        snap.write_text(json.dumps({"target_key": "cast:/other.m3u8"}),
                        encoding="utf-8")
        self.write_state(url="http://host/13.m3u8")
        self.app.refresh_state(force=True)       # local→cast，清不匹配的投屏快照
        self.assertFalse(snap.exists())

    def test_cache_dir_change_moves_runtime_files(self):
        """设置 cache_dir 后 runtime 切到新目录，旧字幕/快照搬过去。"""
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        old = Path(self.app.config.runtime_dir)
        self.assertTrue((old / "macast.ass").exists())
        new_dir = Path(self.dir) / "alt-cache"
        _cfg, warns = self.app.update_settings({"cache_dir": str(new_dir)})
        self.assertEqual(Path(self.app.config.runtime_dir), new_dir)
        self.assertTrue((new_dir / "macast.ass").exists())
        self.assertTrue((new_dir / Path(self.cfg.last_snapshot_path).name).exists())
        self.assertIn("缓存位置已变", "\n".join(warns))
        self.assertFalse((old / "macast.ass").exists())

    def test_restore_rerenders_with_current_settings(self):
        """重启恢复时按当前配置重写 ASS，而不是沿用快照旧字号。"""
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        self.assertTrue(self.app.has_loaded)
        self.app._last_danmakus = None
        self.app._last_cid = None
        self.app._last_title = ""
        self.app.config.font_scale = 1.0
        self.app.config.speed = 230.0
        self.app.restore_last()
        text = Path(self.cfg.ass_path).read_text(encoding="utf-8")
        self.assertIn("\\fs25", text)

    def test_repeated_load_does_not_accumulate_files(self):
        self.write_state()
        p = self.app.preview("BV1ipyUzoE3m")
        self.app.load(p)
        first = {path.relative_to(self.dir).as_posix()
                 for path in self.dir.rglob("*") if path.is_file()}
        p2 = self.app.preview("BV1ipyUzoE3m")
        self.app.load(p2)
        second = {path.relative_to(self.dir).as_posix()
                  for path in self.dir.rglob("*") if path.is_file()}
        self.assertEqual(first, second)
        self.assertIn("runtime/macast.ass", second)
        self.assertFalse(any(name.startswith("danmaku") for name in second))

    def test_load_episode_selection(self):
        p = self.app.preview("https://www.bilibili.com/bangumi/play/ss324706")
        episode = p.result.episodes[0]
        result = self.app.load(p, episode)
        self.assertEqual(result.cid, episode.cid)
        self.assertEqual(self.collector.calls, [episode.cid])
        self.assertIn(episode.title, result.title)

    def test_load_multi_without_selection(self):
        p = self.app.preview("https://www.bilibili.com/bangumi/play/ss324706")
        with self.assertRaises(HelperError) as cm:
            self.app.load(p)
        self.assertIn("选一集", str(cm.exception))
        self.assertEqual(self.collector.calls, [])

    def test_load_empty_danmaku(self):
        self.collector.items = []
        p = self.app.preview("BV1ipyUzoE3m")
        result = self.app.load(p)
        self.assertFalse(result.ok)
        self.assertIn("没有弹幕", result.warning)
        self.assertEqual(result.events, 0)
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertIn("[Events]", text)
        self.assertNotIn("Dialogue:", text)

    # ---- 站内搜索 ----
    def test_search_notifies_hits(self):
        hit = SearchHit(title="青之芦苇", kind="番剧",
                        url="https://www.bilibili.com/bangumi/play/ss41575",
                        extra="全24话", season_id=41575, ep_count=24)
        self.app.searcher = lambda keyword: [hit]
        self.app.submit_search("青之芦苇")
        hits = self.listener.wait("search")
        self.assertEqual(hits, [hit])

    def test_search_reports_error(self):
        from core.search import SearchError

        def boom(keyword):
            raise SearchError("被限速")

        self.app.searcher = boom
        self.app.submit_search("x")
        message = self.listener.wait("error")
        self.assertIn("搜索失败", message)
        self.assertIn("限速", message)

    def test_search_empty_keyword(self):
        with self.assertRaises(HelperError):
            self.app.search("   ")

    def test_search_no_hits(self):
        self.app.searcher = lambda keyword: []
        with self.assertRaises(HelperError) as cm:
            self.app.search("没有的东西")
        self.assertIn("没搜到", str(cm.exception))

    def test_search_cached_per_keyword(self):
        calls = []

        def searcher(keyword):
            calls.append(keyword)
            return [SearchHit(keyword, "番剧", "u1")]

        self.app.searcher = searcher
        first = self.app.search("青之芦苇")
        second = self.app.search("青之芦苇")
        self.assertEqual(calls, ["青之芦苇"])          # 第二次没再请求
        self.assertEqual([h.title for h in second], ["青之芦苇"])
        second.append("x")                               # 缓存返回副本，不污染
        self.assertEqual(len(self.app.search("青之芦苇")), 1)
        self.app.search("别的片")
        self.assertEqual(calls, ["青之芦苇", "别的片"])

    def test_manual_search_bypasses_cache(self):
        """手动点“搜索”必须重新拉；自动搜索才吃 10 分钟缓存。"""
        calls = []

        def searcher(keyword):
            calls.append(keyword)
            return [SearchHit(keyword, "番剧", "u1")]

        self.app.searcher = searcher
        self.app.search("青之芦苇")
        self.app.search("青之芦苇")
        self.assertEqual(calls, ["青之芦苇"])
        self.app.search("青之芦苇", use_cache=False)
        self.assertEqual(calls, ["青之芦苇", "青之芦苇"])

    # ---- 弹幕过滤 ----
    def test_filters_applied_on_load(self):
        self.app.set_filters(keywords=["早"])
        self.write_state()
        result = self.app.load(self.app.preview("BV1ipyUzoE3m"))
        self.assertEqual(result.filtered, 1)
        self.assertEqual(result.events, 1)
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertNotIn("早", text)
        self.assertIn("晚", text)

    def test_set_filters_rebuilds_from_cache(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        self.assertEqual(self.collector.calls, [43936778098])
        reloads = len(self.reloader.calls)
        events, dropped = self.app.set_filters(keywords=["早"])
        self.assertEqual((events, dropped), (1, 1))
        self.assertEqual(self.collector.calls, [43936778098])
        self.assertEqual(len(self.reloader.calls), reloads + 1)
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertNotIn("早", text)
        self.assertEqual(self.cfg.filter_keywords, ["早"])
        saved = json.loads(Path(self.cfg.config_path).read_text(encoding="utf-8"))
        self.assertEqual(saved["filter_keywords"], ["早"])

    def test_set_filters_before_load_only_saves(self):
        events, dropped = self.app.set_filters(regexes=[r"^早$"])
        self.assertEqual((events, dropped), (0, 0))
        self.assertEqual(self.cfg.filter_regex, [r"^早$"])
        self.assertEqual(self.reloader.calls, [])

    def test_set_filters_rejects_bad_regex(self):
        with self.assertRaises(HelperError) as cm:
            self.app.set_filters(regexes=["([bad"])
        self.assertIn("正则无效", str(cm.exception))
        self.assertEqual(self.cfg.filter_regex, [])

    def test_filters_survive_reload(self):
        self.app.set_filters(keywords=["早"])
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        result = self.app.load(self.app.preview("BV1ipyUzoE3m"))
        self.assertEqual(result.filtered, 1)

    def test_density_cap_applied(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        events, dropped = self.app.set_filters(max_on_screen=1)
        self.assertEqual(self.cfg.max_on_screen, 1)
        text = self.ass_path.read_text(encoding="utf-8")
        shown = sum(1 for line in text.splitlines() if line.startswith("Dialogue: "))
        self.assertEqual(shown, events)
        self.assertLessEqual(shown, 2)     # 只有 1 条同屏上限
        notes = [event[1] for event in self.listener.events
                 if event[0] == "status"]
        self.assertTrue(any("密度 1 条" in note for note in notes))

    # ---- 时间轴偏移 ----
    def test_sync_offset_needs_loaded_danmaku(self):
        with self.assertRaises(HelperError) as cm:
            self.app.set_sync_offset(2.0)
        self.assertIn("先加载", str(cm.exception))
        self.assertEqual(self.app.sync_offset, 0.0)

    def test_sync_offset_rebuilds_without_refetch(self):
        self.write_state()
        p = self.app.preview("BV1ipyUzoE3m")
        self.app.load(p)
        self.assertEqual(self.collector.calls, [43936778098])
        reloads = len(self.reloader.calls)
        applied = self.app.set_sync_offset(2.0)
        self.assertEqual(applied, 2.0)
        self.assertEqual(self.collector.calls, [43936778098])   # 没重新下载
        self.assertEqual(len(self.reloader.calls), reloads + 1)  # 又投递了一次
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertIn("0:00:03.00", text)      # 1.0s + 2.0s
        self.assertIn("0:00:11.00", text)      # 9.0s + 2.0s
        self.assertEqual(self.cfg.sync_offsets, {"43936778098": 2.0})
        saved = json.loads(Path(self.cfg.config_path).read_text(encoding="utf-8"))
        self.assertEqual(saved["sync_offsets"], {"43936778098": 2.0})

    # ---- 单条 / 用户屏蔽 ----
    def test_block_and_unblock_single(self):
        self.write_state()
        p = self.app.preview("BV1ipyUzoE3m")
        self.app.load(p)
        events, dropped = self.app.block_danmaku("1")
        self.assertEqual((events, dropped), (1, 1))
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertNotIn("早", text)
        self.assertIn("晚", text)
        self.assertEqual(self.cfg.blocks["43936778098"]["dmids"], ["1"])
        snapshot = {row["dmid"]: row for row in self.app.danmaku_snapshot()}
        self.assertEqual(snapshot["1"]["blocked"], "dmid")
        self.assertEqual(snapshot["2"]["blocked"], "")

        events, dropped = self.app.unblock_danmaku("1")
        self.assertEqual((events, dropped), (2, 0))
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertIn("早", text)
        self.assertNotIn("43936778098", self.cfg.blocks)

    def test_block_user(self):
        self.write_state()
        p = self.app.preview("BV1ipyUzoE3m")
        self.app.load(p)
        self.app.block_danmaku("2")
        events, dropped = self.app.block_user("u2")
        self.assertEqual((events, dropped), (1, 1))
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertIn("早", text)
        self.assertNotIn("晚", text)
        entry = self.cfg.blocks["43936778098"]
        self.assertEqual(entry["users"], ["u2"])
        self.assertEqual(entry["dmids"], [])      # 用户屏蔽覆盖同用户的单条屏蔽
        snapshot = {row["user"]: row for row in self.app.danmaku_snapshot()}
        self.assertEqual(snapshot["u2"]["blocked"], "user")

        events, dropped = self.app.unblock_user("u2")
        self.assertEqual((events, dropped), (2, 0))
        self.assertNotIn("43936778098", self.cfg.blocks)

    def test_blocks_apply_after_reload(self):
        self.write_state()
        p = self.app.preview("BV1ipyUzoE3m")
        self.app.load(p)
        self.app.block_danmaku("2")
        # 重新加载同一集：屏蔽名单仍然生效（按 cid 记住）
        p2 = self.app.preview("BV1ipyUzoE3m")
        result = self.app.load(p2)
        self.assertEqual(result.events, 1)
        # 0.6.2：第二次走缓存，屏蔽名单照样按 cid 生效
        self.assertEqual(len(self.collector.calls), 1)
        self.assertTrue(result.cached)
        self.assertIn("早", self.ass_path.read_text(encoding="utf-8"))
        self.assertNotIn("晚", self.ass_path.read_text(encoding="utf-8"))

    def test_block_requires_loaded(self):
        with self.assertRaises(HelperError):
            self.app.block_danmaku("1")
        with self.assertRaises(HelperError):
            self.app.block_user("u1")

    def test_filter_summary(self):
        self.assertEqual(self.app.filter_summary(), "无过滤")
        self.cfg.max_on_screen = 80
        self.cfg.filter_hide_top = True
        self.cfg.filter_hide_color = True
        self.cfg.filter_keywords = ["剧透", "广告"]
        self.cfg.filter_regex = ["^\\d+$"]
        self.cfg.filter_min_len = 2
        self.cfg.filter_max_len = 30
        self.cfg.filter_dedupe_window = 5
        summary = self.app.filter_summary()
        for part in ("密度 80 条", "屏蔽顶部、彩色弹幕", "5 秒内去重",
                     "字数 2–30", "屏蔽词 2 条", "正则 1 条"):
            self.assertIn(part, summary)

    def test_filter_summary_includes_blocks(self):
        self.write_state()
        p = self.app.preview("BV1ipyUzoE3m")
        self.app.load(p)
        self.app.block_danmaku("1")
        self.app.block_user("u2")
        summary = self.app.filter_summary()
        self.assertIn("单条屏蔽 1 条", summary)
        self.assertIn("用户屏蔽 1 个", summary)

    def test_nudge_sync(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        self.assertEqual(self.app.nudge_sync(-1.5), -1.5)
        self.assertEqual(self.app.nudge_sync(0.5), -1.0)

    def test_sync_offset_out_of_range(self):
        self.write_state()
        self.app.load(self.app.preview("BV1ipyUzoE3m"))
        with self.assertRaises(HelperError) as cm:
            self.app.set_sync_offset(99999)
        self.assertIn("±", str(cm.exception))
        self.assertEqual(self.app.sync_offset, 0.0)
        with self.assertRaises(HelperError):
            self.app.set_sync_offset("abc")

    def test_load_uses_remembered_offset(self):
        self.cfg.sync_offsets = {"43936778098": 3.0}
        self.write_state()
        result = self.app.load(self.app.preview("BV1ipyUzoE3m"))
        self.assertEqual(self.app.sync_offset, 3.0)
        self.assertIn("时间轴 +3.0s", result.note)
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertIn("0:00:04.00", text)      # 1.0s + 3.0s
        self.assertNotIn("0:00:01.00", text)

    def test_close_danmaku(self):
        self.ass_path.parent.mkdir(parents=True, exist_ok=True)
        self.ass_path.write_text("[Events]\nDialogue: x\n", encoding="utf-8")
        self.write_state()
        path = self.app.close_danmaku()
        self.assertEqual(path, str(self.ass_path))
        self.assertEqual(self.reloader.calls, [(4242, str(self.ass_path))])
        text = self.ass_path.read_text(encoding="utf-8")
        self.assertNotIn("Dialogue:", text)
        self.assertIn("placeholder", text)

    # ---- 标题 / 搜索 ----
    def test_title_suggestion_only_dlna(self):
        self.write_state(title="某番剧", title_source="fallback")
        self.app.refresh_state(force=True)
        self.assertEqual(self.app.suggested_title(), "")
        self.write_state(title="某番剧", title_source="dlna")
        self.app.refresh_state(force=True)
        self.assertEqual(self.app.suggested_title(), "某番剧")
        self.assertTrue(self.app.search_url().endswith("%E6%9F%90%E7%95%AA%E5%89%A7"))

    def test_search_url_without_title(self):
        self.app.refresh_state(force=True)
        self.assertEqual(self.app.search_url(),
                         "https://search.bilibili.com/all?keyword=")

    # ---- 设置 ----
    def test_update_settings(self):
        cfg, warnings = self.app.update_settings({
            "width": 1280, "height": 720, "font_scale": 2.0,
            "hotkey": "Ctrl+Shift+D", "clipboard": False,
            "reload_mode": "off"})
        self.assertEqual(cfg.width, 1280)
        saved = json.loads((self.dir / "bili_helper.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["width"], 1280)
        self.assertFalse(saved["clipboard"])
        self.assertEqual(saved["reload_mode"], "off")
        self.assertTrue(any("重启" in w for w in warnings))

    def test_update_settings_cast_switches(self):
        cfg, _ = self.app.update_settings({"cast_autostart": False,
                                           "cast_popup": True})
        self.assertFalse(cfg.cast_autostart)
        self.assertTrue(cfg.cast_popup)
        saved = json.loads((self.dir / "bili_helper.json").read_text(encoding="utf-8"))
        self.assertFalse(saved["cast_autostart"])
        self.assertTrue(saved["cast_popup"])

    def test_update_settings_invalid_hotkey(self):
        with self.assertRaises(HelperError):
            self.app.update_settings({"hotkey": "Ctrl+Banana"})

    def test_update_settings_port_warns(self):
        _, warnings = self.app.update_settings({"http_port": 19000})
        self.assertTrue(any("重启" in w for w in warnings))

    # ---- 剪贴板 / HTTP ----
    def test_clipboard_target(self):
        self.app.set_clipboard_reader(lambda: "看这个 BV1GJ411x7h7 复制打开")
        self.assertEqual(self.app.poll_clipboard(), "BV1GJ411x7h7")
        self.assertIn(("clipboard", "BV1GJ411x7h7"), self.listener.events)

    def test_clipboard_disabled(self):
        self.cfg.clipboard = False
        self.app.set_clipboard_reader(lambda: "BV1GJ411x7h7")
        self.assertIsNone(self.app.poll_clipboard())

    def test_http_import_triggers_preview(self):
        self.app.handle_http_import("BV1ipyUzoE3m")
        preview = self.listener.wait("preview")
        self.assertIsNotNone(preview)
        self.assertEqual(preview.result.cid, 43936778098)

    def test_start_http_disabled(self):
        self.assertIsNone(self.app.start_http())

    # ---- 状态轮询 ----
    def test_tick_notifies_on_change(self):
        self.write_state()
        self.app.tick()
        self.assertEqual(self.listener.names().count("state"), 1)
        self.app.tick()
        self.assertEqual(self.listener.names().count("state"), 1)  # 没变不重复通知
        time.sleep(0.01)
        self.write_state(status="stopped", url=None)
        self.app.tick()
        self.assertEqual(self.listener.names().count("state"), 2)

    # ---- 本地播放（直接双击视频） ----
    def test_detect_local_media(self):
        self.write_state(status="stopped", pid=None, url=None)
        self.app.refresh_state(force=True)
        self.app._player_windows = lambda: [
            (7777, 9, "[字幕组] 进击的巨人 - 05 [1080p].mkv - PotPlayer")]
        media = self.app.detect_local_media(force=True)
        self.assertIsNotNone(media)
        self.assertEqual(media.pid, 7777)
        self.assertEqual(media.stem, "进击的巨人 - 05")
        self.assertEqual(clean_search_title(media.stem), "进击的巨人")
        self.assertEqual(title_episode(media.stem), 5)

    def test_detect_local_media_ignores_macast_stream(self):
        self.write_state(status="stopped", pid=None, url=None)
        self.app.refresh_state(force=True)
        self.app._player_windows = lambda: [(1, 2, "13.m3u8 - PotPlayer")]
        self.assertIsNone(self.app.detect_local_media(force=True))

    def test_detect_local_media_skipped_while_casting(self):
        self.write_state()
        self.app.refresh_state(force=True)
        self.app._player_windows = lambda: [
            (4242, 1, "别的视频.mp4 - PotPlayer")]
        self.assertIsNone(self.app.detect_local_media(force=True))

    def test_local_loaded_kept_while_cast_starts(self):
        """本地视频的弹幕不能被投屏顶掉：两个播放器各存一份状态。"""
        self.write_state(status="stopped", pid=None, url=None)
        self.app.refresh_state(force=True)
        self.app.bind_target("local:7777")
        self.app._last_danmakus = [Danmaku(1.0, 1, 25, 0xFFFFFF, "x", "1", "u")]
        self.app._loaded_url_key = ""      # 本地加载没有 URL 键
        self.write_state()                 # 投屏开始（pid=4242）
        self.app.refresh_state()
        self.assertTrue(self.app.target.startswith("cast:"))
        self.assertFalse(self.app.has_loaded)      # 投屏这份还没加载
        self.app.bind_target("local:7777")         # 切回本地
        self.assertTrue(self.app.has_loaded)       # 本地弹幕还在
        self.assertEqual(len(self.app._last_danmakus), 1)

    def test_local_targets_excludes_cast_pid(self):
        """投屏那个 PotPlayer 不算本地目标，别的窗口才算。"""
        self.write_state()                 # 投屏 pid=4242
        self.app.refresh_state(force=True)
        self.app._player_windows = lambda: [
            (4242, 1, "13.m3u8 - PotPlayer"),
            (7777, 2, "影片 - 01.mkv - PotPlayer"),
        ]
        keys = [key for key, _media in self.app.local_targets()]
        self.assertEqual(keys, ["local:7777:影片 - 01.mkv"])

    def test_local_file_switch_discards_loaded_and_blanks_ass(self):
        """同一 PotPlayer 播放列表换集：旧弹幕作废、ASS 清空、回到待搜。"""
        self.write_state(status="stopped", pid=None, url=None)
        self.app.refresh_state(force=True)
        first = "local:7777:剧集 - 01.mp4"
        second = "local:7777:剧集 - 02.mp4"
        self.app.bind_target(first)
        self.app._last_danmakus = [Danmaku(1.0, 1, 25, 0xFFFFFF, "x", "1", "u")]
        self.app._loaded_url_key = ""
        ass = Path(self.app._ass_path())
        ass.parent.mkdir(parents=True, exist_ok=True)
        ass.write_text("Dialogue: 0,0:00:00.00,0:00:01.00\n", encoding="utf-8")

        self.assertTrue(self.app.bind_target(second))
        self.assertEqual(self.app.target, second)
        self.assertFalse(self.app.has_loaded)          # 不冒充已加载
        self.assertNotIn("Dialogue:", ass.read_text(encoding="utf-8"))

    def test_bind_target_uses_separate_ass(self):
        """本地目标写自己的 ASS，投屏目标还用原来的文件。"""
        self.write_state(status="stopped", pid=None, url=None)
        self.app.refresh_state(force=True)
        self.app.bind_target("local:7777")
        self.assertIn("local-7777", self.app._ass_path())
        self.app.bind_target("cast:/v.mkv")
        self.assertEqual(self.app._ass_path(), self.cfg.ass_path)

    def test_reload_uses_local_player(self):
        """投屏没在播时，ASS 也要能投到用户自己打开的那个 PotPlayer。"""
        self.write_state(status="stopped", pid=None, url=None)
        self.app.refresh_state(force=True)
        self.app._player_windows = lambda: [
            (7777, 9, "葬送的芙莉莲 - 01.mkv - PotPlayer")]
        self.assertEqual(self.app.player_pid(), 7777)
        self.assertTrue(self.app._reload(str(self.ass_path)))
        self.assertEqual(self.reloader.calls[-1], (7777, str(self.ass_path)))


class SingleInstanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "helper.lock"

    def tearDown(self):
        self.tmp.cleanup()

    def test_acquire_release(self):
        a = SingleInstance(str(self.path))
        b = SingleInstance(str(self.path))
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        a.release()
        self.assertFalse(self.path.exists())
        self.assertTrue(b.acquire())
        b.release()

    def test_stale_lock_taken_over(self):
        self.path.write_text("2147483647", encoding="utf-8")
        inst = SingleInstance(str(self.path))
        self.assertTrue(inst.acquire())
        self.assertEqual(self.path.read_text(encoding="utf-8"), str(__import__("os").getpid()))
        inst.release()

    def test_garbage_lock_taken_over(self):
        self.path.write_text("not-a-pid", encoding="utf-8")
        inst = SingleInstance(str(self.path))
        self.assertTrue(inst.acquire())
        inst.release()


class HotkeyTest(unittest.TestCase):
    def test_parse_valid(self):
        mods, vk = parse_hotkey("Ctrl+Alt+D")
        self.assertEqual(mods, 0x0002 | 0x0001)
        self.assertEqual(vk, ord("D"))
        self.assertEqual(parse_hotkey("shift+f5"), (0x0004, 0x74))
        self.assertEqual(parse_hotkey("space"), (0, 0x20))

    def test_parse_invalid(self):
        for spec in ("", "Ctrl", "Ctrl+Alt+Banana", "Ctrl+A+B"):
            with self.assertRaises(ValueError):
                parse_hotkey(spec)


class CastLaunchTest(unittest.TestCase):
    """投屏拉起 / 自动弹面板：纯逻辑判断，不启动 Tk。"""

    @staticmethod
    def args(state=None, show=False):
        return argparse.Namespace(state=state, show=show)

    def test_launch_kind(self):
        import helper.app as app_module
        self.assertEqual(app_module.launch_kind(self.args("/x/bili_state.json")),
                         app_module.CAST_MARKER)
        self.assertEqual(
            app_module.launch_kind(self.args("/x/bili_state.json", show=True)),
            app_module.SHOW_MARKER)
        self.assertEqual(app_module.launch_kind(self.args()),
                         app_module.SHOW_MARKER)

    def test_restart_wait_kind_is_show(self):
        """重启复用 sys.argv 时带着 --state，也不能判成投屏（否则 cast_autostart=false 直接消失）。"""
        import helper.app as app_module
        ns = argparse.Namespace(state="/x/bili_state.json", show=False,
                                restart_wait=True)
        self.assertEqual(app_module.launch_kind(ns), app_module.SHOW_MARKER)
        # 重启且 cast_autostart=false：按 show 处理，不会走“直接释放锁退出”的分支
        ns2 = argparse.Namespace(state=None, show=False, restart_wait=True)
        self.assertEqual(app_module.launch_kind(ns2), app_module.SHOW_MARKER)

    def test_cast_launch_allowed(self):
        import helper.app as app_module
        self.assertTrue(app_module.cast_launch_allowed(Config().normalized()[0]))
        cfg, _ = Config(cast_autostart=False).normalized()
        self.assertFalse(app_module.cast_launch_allowed(cfg))

    def test_marker_should_show(self):
        import helper.app as app_module
        cfg, _ = Config().normalized()            # cast_popup 默认关
        self.assertFalse(app_module.marker_should_show(cfg, "cast"))
        self.assertTrue(app_module.marker_should_show(cfg, "show"))
        self.assertTrue(app_module.marker_should_show(cfg, ""))
        on, _ = Config(cast_popup=True).normalized()
        self.assertTrue(app_module.marker_should_show(on, "cast"))

    def test_request_show_writes_kind(self):
        import helper.app as app_module
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(setting_dir=tmp)
            app_module._request_show(cfg, app_module.CAST_MARKER)
            self.assertEqual(Path(cfg.show_path).read_text(encoding="utf-8"),
                             app_module.CAST_MARKER)
            app_module._request_show(cfg)
            self.assertEqual(Path(cfg.show_path).read_text(encoding="utf-8"),
                             app_module.SHOW_MARKER)


class CacheFallbackTest(unittest.TestCase):
    """0.6.2 缓存回退：断网（ResolveError）也要能走 30 天回退；降级结果不写缓存。"""

    def setUp(self):
        from core.config import Config as _Config
        from helper.app import HelperApp as _HelperApp
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = _Config(setting_dir=str(self.dir), state_dir=str(self.dir))
        self.cfg.http_enabled = False
        self.app = _HelperApp(self.cfg, state_path=str(self.dir / "bili_state.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_stale_cache(self, cid, days=10):
        """写一份 days 天前的缓存（超出 24h TTL、但在 30 天回退窗内）。"""
        from core import dmcache
        from core.danmaku import Collected, Danmaku
        got = Collected([Danmaku(1.5, 1, 25, 0xFFFFFF, "旧弹幕", "9", "u9")], 1, 0)
        dmcache.write(self.cfg.runtime_dir, cid, None, got)
        path = Path(dmcache.path_for(self.cfg.runtime_dir, cid, None))
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["saved_at"] = payload["saved_at"] - days * 86400
        path.write_text(json.dumps(payload), encoding="utf-8")

    def test_offline_resolve_error_falls_back_to_stale_cache(self):
        """真实断网抛 ResolveError；0.6.2 之前只捕 DanmakuError，回退走不到。"""
        from core.danmaku import Collected, Danmaku
        from core.resolver import ResolveError
        self._seed_stale_cache(555)

        def boom(cid, http):
            raise ResolveError("断网：连不上 api.bilibili.com")

        self.app.collector = boom
        collected, from_cache, age = self.app._collect_cached(555, None)
        self.assertTrue(from_cache)
        self.assertEqual([d.text for d in collected.danmakus], ["旧弹幕"])
        self.assertGreater(age, 0)

    def test_offline_without_cache_reraises(self):
        from core.resolver import ResolveError
        self.app.collector = lambda cid, http: (_ for _ in ()).throw(
            ResolveError("断网"))
        with self.assertRaises(ResolveError):
            self.app._collect_cached(777, None)

    def test_degraded_result_is_not_cached(self):
        """seg 有失败/坏段时不写 24h 缓存，免得把残缺数据固化一整天。"""
        from core import dmcache
        from core.danmaku import Collected, Danmaku
        degraded = Collected([Danmaku(1.0, 1, 25, 0, "残缺", "1", "u1")], 0, 1,
                             seg_failed=2, seg_bad=1, seg_errors=["seg 2 HTTP 500"])
        self.app.collector = lambda cid, http: degraded
        collected, from_cache, _ = self.app._collect_cached(888, None)
        self.assertFalse(from_cache)
        self.assertTrue(collected.seg_degraded)
        self.assertIsNone(dmcache.read(self.cfg.runtime_dir, 888))

    def test_normal_result_is_cached_and_reused(self):
        from core import dmcache
        from core.danmaku import Collected, Danmaku
        fresh = Collected([Danmaku(1.0, 1, 25, 0, "正常", "2", "u2")], 1, 0)
        self.app.collector = lambda cid, http: fresh
        first = self.app._collect_cached(999, None)
        self.assertFalse(first[1])
        self.assertIsNotNone(dmcache.read(self.cfg.runtime_dir, 999))
        calls = []
        self.app.collector = lambda cid, http: calls.append(cid) or fresh
        second = self.app._collect_cached(999, None)
        self.assertTrue(second[1])
        self.assertEqual(calls, [])

    def _offline_preview(self, cid=424242):
        """给 load() 一个最小可用的 Preview：单测不碰 B 站网络（CI 会 412）。"""
        from core.danmaku import Collected
        from core.resolver import ResolveResult
        from helper.app import Preview
        self.app.collector = lambda cid_, http: Collected([], 0, 0)
        return Preview(target="BV1ipyUzoE3m",
                       result=ResolveResult(kind="ugc", title="离线测试",
                                            cid=cid, bvid="BV1ipyUzoE3m"))

    def test_load_result_carries_seg_counters(self):
        """seg 降级时 LoadResult 要带失败/坏段数与 degraded，右栏状态块才有得显示。"""
        from core.danmaku import Collected, Danmaku
        items = [Danmaku(1.0, 1, 25, 0, "残缺", "1", "u1"),
                 Danmaku(3.0, 1, 25, 0, "残缺二", "2", "u2")]
        degraded = Collected(items, 0, 2, seg_failed=2, seg_bad=1,
                             seg_errors=["seg 2 HTTP 500"])
        preview = self._offline_preview()
        self.app.collector = lambda cid, http: degraded
        result = self.app.load(preview)
        self.assertEqual(result.seg_failed, 2)
        self.assertEqual(result.seg_bad, 1)
        self.assertTrue(result.seg_degraded)

    def test_load_result_seg_counters_default_zero(self):
        result = self.app.load(self._offline_preview())
        self.assertEqual((result.seg_failed, result.seg_bad), (0, 0))
        self.assertFalse(result.seg_degraded)

    def test_load_result_from_cache_has_zero_seg_counters(self):
        """缓存只存 xml_count / seg_count：命中缓存时 seg 计数兜底 0，不抛异常。"""
        from core.danmaku import Collected, Danmaku
        preview = self._offline_preview()
        self.app.collector = lambda cid, http: Collected(
            [Danmaku(1.0, 1, 25, 0, "离线", "1", "u1")], 1, 1)
        first = self.app.load(preview)
        self.assertFalse(first.cached)

        def no_collect(cid, http):
            raise AssertionError("命中缓存时不该再拉网络")

        self.app.collector = no_collect
        result = self.app.load(preview)
        self.assertTrue(result.cached)
        self.assertEqual((result.seg_failed, result.seg_bad), (0, 0))
        self.assertFalse(result.seg_degraded)


if __name__ == "__main__":
    unittest.main()
