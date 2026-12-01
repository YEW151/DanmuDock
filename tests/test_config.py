"""core.config 单测：默认值、坏配置恢复、收敛、token、原子写。"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.config import (  # noqa: E402
    SYNC_OFFSET_LIMIT, Config, _retarget_legacy_cache, atomic_write_text,
    default_setting_dir, load_config,
)


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "bili_helper.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_and_paths(self):
        cfg = Config(setting_dir=str(self.dir))
        self.assertEqual(cfg.width, 1920)
        self.assertEqual(cfg.http_port, 18920)
        self.assertTrue(cfg.http_token)
        self.assertFalse(cfg.autostart)
        self.assertEqual(cfg.ass_path, str(self.dir / "runtime" / "macast.ass"))
        self.assertEqual(cfg.log_path, str(self.dir / "logs" / "bili_helper.log"))
        # 插件写的状态文件留在 Macast 目录，可用 state_dir 覆盖
        self.assertEqual(Config(setting_dir=str(self.dir),
                                state_dir=str(self.dir)).state_path,
                         str(self.dir / "bili_state.json"))
        self.assertEqual(cfg.http_url(), "http://127.0.0.1:18920")
        self.assertEqual(cfg.http_url(123), "http://127.0.0.1:123")

    def test_roundtrip_keeps_token(self):
        cfg = Config(setting_dir=str(self.dir))
        cfg.width = 1280
        cfg.height = 720
        token = cfg.http_token
        cfg.save()
        loaded, warnings = load_config(str(self.path))
        self.assertEqual(warnings, [])
        self.assertEqual(loaded.width, 1280)
        self.assertEqual(loaded.height, 720)
        self.assertEqual(loaded.http_token, token)
        self.assertEqual(loaded.setting_dir, str(self.dir))

    def test_auto_update_default_on(self):
        """0.7.1 起默认开着：装好就会自动下更新，但装不装仍由用户点。"""
        cfg = Config(setting_dir=str(self.dir))
        self.assertTrue(cfg.auto_update)
        out, warnings = cfg.normalized()
        self.assertTrue(out.auto_update)
        self.assertEqual(warnings, [])

    def test_auto_update_roundtrip(self):
        cfg = Config(setting_dir=str(self.dir))
        cfg.auto_update = True
        cfg.save()
        loaded, warnings = load_config(str(self.path))
        self.assertEqual(warnings, [])
        self.assertTrue(loaded.auto_update)
        self.assertTrue(json.loads(self.path.read_text(encoding="utf-8"))
                        ["auto_update"])

    def test_auto_update_off_roundtrip_keeps_user_choice(self):
        """用户在关于页关掉后，写盘再读回来仍然是关，升级不擅自打开。"""
        cfg = Config(setting_dir=str(self.dir))
        cfg.auto_update = False
        cfg.save()
        loaded, warnings = load_config(str(self.path))
        self.assertEqual(warnings, [])
        self.assertFalse(loaded.auto_update)

    def test_old_config_without_auto_update_defaults_on(self):
        cfg = Config(setting_dir=str(self.dir))
        data = cfg.to_dict()
        data.pop("auto_update", None)
        self.path.write_text(json.dumps(data), encoding="utf-8")
        loaded, warnings = load_config(str(self.path))
        self.assertTrue(loaded.auto_update)
        self.assertFalse(any("auto_update" in w for w in warnings))

    def test_bad_auto_update_warns_and_falls_back(self):
        cfg, warnings = Config(auto_update="yes").normalized()
        self.assertTrue(cfg.auto_update)        # 坏值回退到默认值（开）
        self.assertTrue(any("auto_update" in w for w in warnings))

    def test_missing_file_creates_defaults(self):
        cfg, warnings = load_config(str(self.path))
        self.assertTrue(self.path.exists())
        self.assertTrue(any("不存在" in w for w in warnings))
        self.assertEqual(cfg.width, 1920)
        self.assertGreaterEqual(len(cfg.http_token), 20)

    def test_corrupt_file_backed_up(self):
        self.path.write_text("{not json", encoding="utf-8")
        cfg, warnings = load_config(str(self.path))
        backup = Path(str(self.path) + ".bad")
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_text(encoding="utf-8"), "{not json")
        self.assertTrue(any("损坏" in w for w in warnings))
        self.assertEqual(cfg.width, 1920)
        self.assertTrue(self.path.exists())  # 已用默认值重建

    def test_unknown_key_warned_and_dropped(self):
        cfg = Config(setting_dir=str(self.dir))
        data = cfg.to_dict()
        data["future_option"] = 1
        self.path.write_text(json.dumps(data), encoding="utf-8")
        loaded, warnings = load_config(str(self.path))
        self.assertTrue(any("future_option" in w for w in warnings))
        self.assertNotIn("future_option", json.loads(self.path.read_text(encoding="utf-8")))

    def test_invalid_values_clamped(self):
        cfg = Config(setting_dir=str(self.dir))
        cfg.width = 1
        cfg.height = "tall"
        cfg.opacity = 5
        cfg.speed = 0
        cfg.font_scale = -1
        cfg.http_port = 99999
        cfg.reload_mode = "reopen"
        cfg.log_level = "LOUD"
        fixed, warnings = cfg.normalized()
        self.assertEqual(fixed.width, 320)
        self.assertEqual(fixed.height, 1080)
        self.assertEqual(fixed.opacity, 1.0)
        self.assertEqual(fixed.speed, 50.0)
        self.assertEqual(fixed.font_scale, 0.3)
        self.assertEqual(fixed.http_port, 65535)
        self.assertEqual(fixed.reload_mode, "drop")
        self.assertEqual(fixed.log_level, "INFO")
        self.assertGreaterEqual(len(warnings), 7)

    def test_missing_token_generated_and_saved(self):
        data = Config(setting_dir=str(self.dir)).to_dict()
        data["http_token"] = ""
        self.path.write_text(json.dumps(data), encoding="utf-8")
        cfg, warnings = load_config(str(self.path))
        self.assertTrue(cfg.http_token)
        self.assertTrue(any("token" in w for w in warnings))
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["http_token"], cfg.http_token)

    def test_reload_mode_default(self):
        cfg = Config(setting_dir=str(self.dir))
        self.assertEqual(cfg.reload_mode, "drop")

    def test_setting_dir_not_written(self):
        cfg = Config(setting_dir=str(self.dir))
        cfg.save()
        self.assertNotIn("setting_dir", json.loads(self.path.read_text(encoding="utf-8")))

    def test_env_override(self):
        with mock.patch.dict(os.environ, {"BILI_DANMAKU_SETTING_DIR": str(self.dir)}):
            self.assertEqual(default_setting_dir(), str(self.dir))

    def test_atomic_write(self):
        target = self.dir / "sub" / "x.json"
        atomic_write_text(str(target), "hello")
        self.assertEqual(target.read_text(encoding="utf-8"), "hello")
        leftovers = [p.name for p in target.parent.iterdir() if p.name != "x.json"]
        self.assertEqual(leftovers, [])
        atomic_write_text(str(target), "world")
        self.assertEqual(target.read_text(encoding="utf-8"), "world")



class FabOffsetTest(unittest.TestCase):
    def test_valid_offset_roundtrip(self):
        cfg, _ = Config(fab_offset=[12, -30]).normalized()
        self.assertEqual(cfg.fab_offset, [12, -30])
        loaded = Config.from_dict({"fab_offset": [0, 40]})
        self.assertEqual(loaded.normalized()[0].fab_offset, [0, 40])

    def test_none_means_auto_edge(self):
        cfg, warnings = Config(fab_offset=None).normalized()
        self.assertIsNone(cfg.fab_offset)
        self.assertEqual(warnings, [])

    def test_invalid_warns_and_falls_back(self):
        for bad in ("12,-30", [1], [1, "x"], {"dx": 1}):
            cfg, warnings = Config(fab_offset=bad).normalized()
            self.assertIsNone(cfg.fab_offset, bad)
            self.assertTrue(any("fab_offset" in w for w in warnings), bad)

    def test_clamped(self):
        cfg, _ = Config(fab_offset=[999999, -999999]).normalized()
        self.assertEqual(cfg.fab_offset, [100000, -100000])


class MigrationTest(unittest.TestCase):
    """旧版配置在 Macast 目录；首次启动搬到新目录，旧文件不动。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.legacy = self.dir / "legacy"
        self.legacy.mkdir()
        (self.legacy / "bili_helper.json").write_text(json.dumps(
            {"width": 1280, "height": 720, "http_token": "t" * 32}),
            encoding="utf-8")
        self.new = self.dir / "new"

    def tearDown(self):
        self.tmp.cleanup()

    def test_autostart_normalized(self):
        cfg = Config(setting_dir=str(self.dir))
        cfg.autostart = True
        out, _ = cfg.normalized()
        self.assertTrue(out.autostart)

    def test_retargets_legacy_cache_dir(self):
        old = self.dir / "BiliDanmaku4PotPlayer"
        new = self.dir / "DanmuDock"
        (old / "runtime").mkdir(parents=True)
        new.mkdir()
        data = {"cache_dir": str(old / "runtime"), "font_scale": 1.5}
        (old / "bili_helper.json").write_text(json.dumps(data), encoding="utf-8")
        (new / "bili_helper.json").write_text(json.dumps(data), encoding="utf-8")
        _retarget_legacy_cache(str(new), str(old))
        got = json.loads((new / "bili_helper.json").read_text(encoding="utf-8"))
        self.assertEqual(got["cache_dir"], str(new / "runtime"))
        self.assertEqual(got["font_scale"], 1.5)

    def test_retarget_keeps_custom_cache_dir(self):
        old = self.dir / "BiliDanmaku4PotPlayer"
        new = self.dir / "DanmuDock"
        old.mkdir()
        new.mkdir()
        custom = str(self.dir / "other-disk" / "cache")
        data = {"cache_dir": custom}
        (new / "bili_helper.json").write_text(json.dumps(data), encoding="utf-8")
        _retarget_legacy_cache(str(new), str(old))
        got = json.loads((new / "bili_helper.json").read_text(encoding="utf-8"))
        self.assertEqual(got["cache_dir"], custom)

    def test_migrates_legacy_config(self):
        # Windows 上 macast_setting_dir() 读 LOCALAPPDATA，不看
        # BILI_DANMAKU_SETTING_DIR；只 patch 环境变量会去翻真实 Macast 目录。
        with mock.patch.dict(os.environ,
                             {"BILI_DANMAKU_SETTING_DIR": str(self.legacy)}), \
             mock.patch("core.config.macast_setting_dir",
                        return_value=str(self.legacy)):
            target = self.new / "bili_helper.json"
            cfg, warnings = load_config(str(target), setting_dir=str(self.new))
        self.assertEqual(cfg.width, 1280)
        self.assertEqual(cfg.height, 720)
        self.assertTrue(any("迁移" in w for w in warnings), warnings)
        self.assertTrue(target.exists())
        self.assertTrue((self.legacy / "bili_helper.json").exists())

    def test_no_legacy_creates_defaults(self):
        empty = self.dir / "empty"
        empty.mkdir()
        # 同上：把 Macast 目录也钉在临时目录里，避免读到真实机器上的旧配置。
        with mock.patch.dict(os.environ,
                             {"BILI_DANMAKU_SETTING_DIR": str(empty)}), \
             mock.patch("core.config.macast_setting_dir",
                        return_value=str(self.dir / "no-macast")):
            cfg, warnings = load_config(str(self.new / "bili_helper.json"),
                                        setting_dir=str(self.new))
        self.assertEqual(cfg.width, 1920)
        self.assertTrue(any("不存在" in w for w in warnings))


class FilterConfigTest(unittest.TestCase):
    def test_roundtrip(self):
        cfg, warnings = Config(filter_keywords=["广告", " 广告 ", ""],
                               filter_regex=[r"^\d+$"], filter_min_len=2,
                               filter_max_len=5, filter_hide_top=True).normalized()
        self.assertEqual(cfg.filter_keywords, ["广告"])
        self.assertEqual(cfg.filter_regex, [r"^\d+$"])
        self.assertEqual((cfg.filter_min_len, cfg.filter_max_len), (2, 5))
        self.assertTrue(cfg.filter_hide_top)
        self.assertEqual(warnings, [])
        data = cfg.to_dict()
        again, _ = Config.from_dict(data).normalized()
        self.assertEqual(again.filter_keywords, ["广告"])

    def test_clamps_and_swaps(self):
        cfg, warnings = Config(filter_min_len=9, filter_max_len=3).normalized()
        self.assertEqual((cfg.filter_min_len, cfg.filter_max_len), (3, 9))
        self.assertTrue(any("交换" in w for w in warnings))
        cfg, _ = Config(filter_min_len=9999).normalized()
        self.assertEqual(cfg.filter_min_len, 200)

    def test_new_filter_flags(self):
        cfg, _ = Config(filter_hide_scroll=True, filter_hide_color=True,
                        filter_block_emoji=True, filter_dedupe_window=30).normalized()
        self.assertTrue(cfg.filter_hide_scroll)
        self.assertTrue(cfg.filter_hide_color)
        self.assertTrue(cfg.filter_block_emoji)
        self.assertEqual(cfg.filter_dedupe_window, 30.0)
        cfg, warnings = Config(filter_dedupe_window=99999).normalized()
        self.assertEqual(cfg.filter_dedupe_window, 600.0)
        self.assertTrue(any("filter_dedupe_window" in w for w in warnings))

    def test_auto_search_switch(self):
        cfg, _ = Config().normalized()
        self.assertTrue(cfg.auto_search)          # 默认开
        cfg, _ = Config(auto_search=False).normalized()
        self.assertFalse(cfg.auto_search)
        self.assertIn("auto_search", cfg.to_dict())

    def test_cast_switches(self):
        cfg, _ = Config().normalized()
        self.assertTrue(cfg.cast_autostart)       # 默认随投屏启动
        self.assertFalse(cfg.cast_popup)          # 默认不抢前台
        cfg, warnings = Config(cast_autostart="no").normalized()
        self.assertTrue(cfg.cast_autostart)       # 坏类型回落默认值
        self.assertTrue(any("cast_autostart" in w for w in warnings))
        data = cfg.to_dict()
        self.assertIn("cast_autostart", data)
        self.assertIn("cast_popup", data)
        self.assertFalse(Config.from_dict(data).normalized()[0].cast_popup)

    def test_max_on_screen(self):
        cfg, _ = Config(max_on_screen=40).normalized()
        self.assertEqual(cfg.max_on_screen, 40)
        cfg, warnings = Config(max_on_screen=9999).normalized()
        self.assertEqual(cfg.max_on_screen, 500)
        self.assertTrue(any("max_on_screen" in w for w in warnings))

    def test_bad_types(self):
        cfg, warnings = Config(filter_keywords={"a": 1},
                               filter_hide_top="yes").normalized()
        self.assertEqual(cfg.filter_keywords, [])
        self.assertFalse(cfg.filter_hide_top)
        self.assertTrue(any("filter_keywords" in w for w in warnings))


class SyncOffsetsTest(unittest.TestCase):
    """按 cid 记住的时间轴偏移：坏键丢弃、越界收敛、可序列化。"""

    def test_roundtrip(self):
        cfg, warnings = Config(sync_offsets={"914196292": -12.5}).normalized()
        self.assertEqual(cfg.sync_offsets, {"914196292": -12.5})
        self.assertEqual(warnings, [])
        data = cfg.to_dict()
        self.assertEqual(Config.from_dict(data).normalized()[0].sync_offsets,
                         {"914196292": -12.5})

    def test_bad_entries_dropped(self):
        cfg, warnings = Config(sync_offsets={"914196292": "x", "abc": 1.0,
                                             "123": 2.5}).normalized()
        self.assertEqual(cfg.sync_offsets, {"123": 2.5})
        self.assertTrue(any("sync_offsets" in w for w in warnings))

    def test_clamped_and_nonfinite(self):
        cfg, _ = Config(sync_offsets={"1": 99999, "2": -99999.0,
                                      "3": float("nan")}).normalized()
        self.assertEqual(cfg.sync_offsets["1"], SYNC_OFFSET_LIMIT)
        self.assertEqual(cfg.sync_offsets["2"], -SYNC_OFFSET_LIMIT)
        self.assertNotIn("3", cfg.sync_offsets)

    def test_not_a_dict(self):
        cfg, warnings = Config(sync_offsets=[1, 2]).normalized()
        self.assertEqual(cfg.sync_offsets, {})
        self.assertTrue(any("sync_offsets" in w for w in warnings))


class BlocksTest(unittest.TestCase):
    def test_roundtrip(self):
        blocks = {"914196292": {"dmids": ["111", "222"], "users": ["abc12345"]}}
        cfg, warnings = Config(blocks=blocks).normalized()
        self.assertEqual(cfg.blocks, blocks)
        self.assertEqual(warnings, [])
        data = cfg.to_dict()
        self.assertEqual(Config.from_dict(data).normalized()[0].blocks, blocks)

    def test_cleans_and_dedupes(self):
        cfg, warnings = Config(blocks={
            "914196292": {"dmids": [" 111 ", "111", ""], "users": []},
            "bad": {"dmids": ["x"]},
            "123": "not-a-dict",
        }).normalized()
        self.assertEqual(cfg.blocks, {"914196292": {"dmids": ["111"], "users": []}})
        self.assertTrue(any("blocks" in w for w in warnings))

    def test_not_a_dict(self):
        cfg, warnings = Config(blocks=[1, 2]).normalized()
        self.assertEqual(cfg.blocks, {})
        self.assertTrue(any("blocks" in w for w in warnings))


class SeriesTest(unittest.TestCase):
    def test_roundtrip(self):
        series = {"/dongman/qingzhiluwei": {
            "title": "青之芦苇", "target": "ss41575", "kind": "pgc",
            "episodes": [[14, 914196292, "第14话"], [15, 914196293, "第15话"]],
            "ts": 1.5}}
        cfg, warnings = Config(series=series).normalized()
        self.assertEqual(cfg.series, series)
        self.assertEqual(warnings, [])
        self.assertEqual(Config.from_dict(cfg.to_dict()).normalized()[0].series,
                         series)

    def test_bad_episodes_dropped(self):
        series = {"/d": {"title": "x", "episodes": [[1, 0, "no cid"],
                                                   ["bad", 2, "x"],
                                                   [2, 3, "ok"]]}}
        cfg, _ = Config(series=series).normalized()
        self.assertEqual(cfg.series["/d"]["episodes"], [[2, 3, "ok"]])

    def test_auto_match_defaults_true_and_can_disable(self):
        self.assertTrue(Config().normalized()[0].auto_match)
        cfg, _ = Config(auto_match=False).normalized()
        self.assertFalse(cfg.auto_match)


class MatchesTest(unittest.TestCase):
    def test_roundtrip(self):
        matches = {"/dongman/14.m3u8": {
            "title": "青之芦苇 第14集", "cid": 914196292,
            "target": "BV1ipyUzoE3m", "episode": 14, "ts": 1.5}}
        cfg, warnings = Config(matches=matches).normalized()
        self.assertEqual(cfg.matches, matches)
        self.assertEqual(warnings, [])
        data = cfg.to_dict()
        self.assertEqual(Config.from_dict(data).normalized()[0].matches, matches)

    def test_bad_entries_dropped(self):
        matches = {"/good.m3u8": {"title": "x", "cid": 1, "target": "BV1"},
                   "/empty.m3u8": {"title": "no target"},
                   "": {"target": "BV1"}}
        cfg, _ = Config(matches=matches).normalized()
        self.assertEqual(list(cfg.matches), ["/good.m3u8"])

    def test_not_a_dict(self):
        cfg, warnings = Config(matches=[1, 2]).normalized()
        self.assertEqual(cfg.matches, {})
        self.assertTrue(any("matches" in w for w in warnings))


if __name__ == "__main__":
    unittest.main()
