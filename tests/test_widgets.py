"""helper/widgets.py：import 隔离 + 纯逻辑 + Tk 冒烟（0.7.2 P2）。"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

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
        self.assertEqual(side_btn.cget("bg"), widgets.tokens.CARD)
        self.assertEqual(str(card.cget("highlightbackground")),
                         widgets.tokens.BORDER)
        self.assertEqual(str(section.cget("highlightthickness")), "1")
        self.assertEqual(entry.cget("width"), 24)
        self.assertTrue(isinstance(left_var, self.tk.BooleanVar))
        self.assertTrue(left_var.get())
        self.assertEqual(top_box.winfo_manager(), "pack")
        self.assertEqual(str(strip_frame.cget("bg")), widgets.tokens.STATUS_BG)


if __name__ == "__main__":
    unittest.main()
