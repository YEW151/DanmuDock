"""helper/widgets.py：import 隔离 + 纯逻辑 + Tk 冒烟（0.7.2 P2）。"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from helper import widgets  # noqa: E402 - 先保证仓库根在 sys.path


class ImportIsolationTest(unittest.TestCase):
    """import helper.widgets 不能把 tkinter 带进来（无图形环境要能单测）。"""

    def test_import_does_not_load_tkinter(self):
        code = ("import helper.widgets, sys; "
                "print('tkinter' in sys.modules)")
        done = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT),
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "False")


class NormalizeKindTest(unittest.TestCase):
    def test_known_kinds(self):
        for kind in ("info", "warn", "danger"):
            self.assertEqual(widgets.normalize_kind(kind), kind)

    def test_case_and_space(self):
        self.assertEqual(widgets.normalize_kind("  WARN "), "warn")
        self.assertEqual(widgets.normalize_kind("Danger"), "danger")

    def test_unknown_falls_back_to_info(self):
        self.assertEqual(widgets.normalize_kind("error"), "info")
        self.assertEqual(widgets.normalize_kind(""), "info")

    def test_none_falls_back_to_info(self):
        self.assertEqual(widgets.normalize_kind(None), "info")


class BannerTextTest(unittest.TestCase):
    def test_strip(self):
        self.assertEqual(widgets.banner_text("  下载失败  "), "下载失败")

    def test_empty(self):
        self.assertEqual(widgets.banner_text(""), "")
        self.assertEqual(widgets.banner_text("   "), "")
        self.assertEqual(widgets.banner_text(None), "")

    def test_truncate(self):
        long = "弹" * (widgets.BANNER_MAX + 50)
        out = widgets.banner_text(long)
        self.assertEqual(len(out), widgets.BANNER_MAX + 1)
        self.assertTrue(out.endswith("…"))
        self.assertEqual(out[:3], "弹弹弹")

    def test_no_truncate_when_within_limit(self):
        text = "恰饭" * 10
        self.assertEqual(widgets.banner_text(text), text)

    def test_custom_limit(self):
        self.assertEqual(widgets.banner_text("abcdefgh", limit=3), "abc…")


class SpaceTest(unittest.TestCase):
    def test_default_from_tokens(self):
        from helper import tokens
        self.assertEqual(widgets.space("m"), tokens.SPACE_M)

    def test_set_space_overrides(self):
        before = widgets.space("l")
        try:
            widgets.set_space(l=123)
            self.assertEqual(widgets.space("l"), 123)
        finally:
            widgets.set_space(l=before)
        self.assertEqual(widgets.space("l"), before)


class WidgetSmokeTest(unittest.TestCase):
    """有 Tk 环境就真建一遍组件；无 tkinter / 无显示环境一律跳过。"""

    def setUp(self):
        try:
            import tkinter as tk
        except Exception as e:  # noqa: BLE001 - WSL 默认就没有 tkinter
            self.skipTest("无 tkinter：%s" % e)
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest("无显示环境：%s" % e)
        self.root.withdraw()
        self.tk = tk

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001 - 已在失败路径里销毁
            pass

    def test_build_all_components(self):
        root = self.root
        btn = widgets.button(root, "保存", lambda: None, primary=True)
        side_btn = widgets.button(root, "取消", lambda: None)
        card = widgets.card(root, pack=True)
        section, body = widgets.section(card, "标题", "提示", hint_wrap=640)
        # field 走 grid，单独放在自己的容器里，避免和 pack 混用
        holder = self.tk.Frame(body)
        holder.pack(fill="x")
        var = self.tk.StringVar(value="1")
        entry = widgets.field(holder, 0, "宽度", var)
        left_var = widgets.toggle(body, "屏蔽顶部弹幕", True, side="left", gap=20)
        top_box = widgets.toggle(body, "监听剪贴板", False)
        strip_frame = widgets.banner(body, " 下载失败 ", kind="DANGER")
        root.update_idletasks()

        self.assertEqual(btn.cget("bg"), widgets.tokens.ACCENT)
        self.assertEqual(side_btn.cget("bg"), widgets.tokens.BUTTON_BG)
        self.assertEqual(str(card.cget("highlightbackground")),
                         widgets.tokens.BORDER_STRONG)
        self.assertEqual(str(section.cget("highlightthickness")), "1")
        self.assertEqual(entry.cget("width"), 24)
        self.assertTrue(isinstance(left_var, self.tk.BooleanVar))
        self.assertTrue(left_var.get())
        self.assertEqual(top_box.winfo_manager(), "pack")
        self.assertEqual(str(strip_frame.cget("bg")), widgets.tokens.STATUS_BG)


class PanelStatusTest(unittest.TestCase):
    """状态块文案是纯函数：不接 Tk 也能测全部分支。"""

    def test_empty_placeholder(self):
        rows = widgets.panel_status(None)
        self.assertEqual([label for label, _ in rows],
                         ["标题", "来源", "条数", "段状态", "缓存"])
        self.assertEqual(rows[0][1], widgets.PANEL_EMPTY)
        self.assertEqual(rows[1][1], "—")

    def test_ok_rows(self):
        result = SimpleNamespace(ok=True, title="某视频", kind="ugc", total=12,
                                 events=10, seg_failed=0, seg_bad=0,
                                 cached=False, cache_age=0.0)
        rows = dict(widgets.panel_status(result))
        self.assertEqual(rows["标题"], "某视频")
        self.assertEqual(rows["来源"], "UGC 投稿")
        self.assertEqual(rows["条数"], "总 12 条 / 保留 10 条")
        self.assertEqual(rows["段状态"], "全部段正常")
        self.assertEqual(rows["缓存"], "本次新拉取")
        self.assertEqual(rows["来源"], "UGC 投稿")      # 新拉取时来源不带缓存前缀

    def test_degraded_and_cache_age(self):
        result = SimpleNamespace(ok=True, title="T", kind="pgc", total=5, events=5,
                                 seg_failed=2, seg_bad=1, cached=True,
                                 cache_age=7200.0)
        rows = dict(widgets.panel_status(result, "2 小时前"))
        self.assertIn("2 段失败", rows["段状态"])
        self.assertIn("1 段数据异常", rows["段状态"])
        self.assertEqual(rows["缓存"], "命中本地缓存（2 小时前）")
        self.assertEqual(rows["来源"], "缓存 · 番剧/影视")

    def test_failed_result_uses_warning_and_dashes(self):
        result = SimpleNamespace(ok=False, title="T", kind="ugc", total=0,
                                 events=0, warning="这个视频没有弹幕",
                                 seg_failed=0, seg_bad=0, cached=False,
                                 cache_age=0.0)
        rows = dict(widgets.panel_status(result))
        self.assertEqual(rows["标题"], "这个视频没有弹幕")
        self.assertEqual(rows["条数"], "—")
        self.assertEqual(rows["段状态"], "—")
        self.assertEqual(rows["缓存"], "—")


class PanelLevelTest(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(widgets.panel_level(None), "empty")
        self.assertEqual(widgets.panel_level(SimpleNamespace(ok=False)), "empty")
        self.assertEqual(widgets.panel_level(
            SimpleNamespace(ok=True, seg_failed=0, seg_bad=0)), "ok")
        self.assertEqual(widgets.panel_level(
            SimpleNamespace(ok=True, seg_failed=1, seg_bad=0)), "warn")


class _FakeFrame:
    """只记 pack / pack_forget；没有 destroy —— 一旦被调用就会 AttributeError。"""

    def __init__(self):
        self.log = []

    def pack(self, **kw):
        self.log.append(("pack", kw))

    def pack_forget(self):
        self.log.append(("forget",))


class SwitchSegmentTest(unittest.TestCase):
    def test_only_pack_and_forget_never_rebuild(self):
        results, episodes = _FakeFrame(), _FakeFrame()
        shown = widgets.switch_segment({"results": results, "episodes": episodes},
                                       "episodes")
        self.assertIs(shown, episodes)          # 返回同一对象：没有重建
        self.assertEqual(results.log, [("forget",)])
        self.assertEqual(episodes.log[0], ("pack", {"fill": "both", "expand": True}))

    def test_pack_options_merge(self):
        first, second = _FakeFrame(), _FakeFrame()
        widgets.switch_segment({"a": first, "b": second}, "a", {"pady": (0, 4)})
        self.assertEqual(first.log[0][1],
                         {"fill": "both", "expand": True, "pady": (0, 4)})
        self.assertEqual(second.log, [("forget",)])

    def test_unknown_segment_raises(self):
        with self.assertRaises(KeyError):
            widgets.switch_segment({"a": _FakeFrame()}, "b")


if __name__ == "__main__":
    unittest.main()
