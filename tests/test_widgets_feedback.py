"""helper/widgets.py 新增纯逻辑：banner_message / empty_text / key_action（0.7.2 P6a）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from helper import widgets  # noqa: E402 - 先保证仓库根在 sys.path


class BannerMessageTest(unittest.TestCase):
    def test_empty_returns_none(self):
        for text in ("", "   ", "\n\n", None):
            self.assertIsNone(widgets.banner_message("info", text))

    def test_kind_normalized(self):
        self.assertEqual(widgets.banner_message("WARN", "磁盘快满了"),
                         ("warn", "磁盘快满了"))
        self.assertEqual(widgets.banner_message("error", "已复制"),
                         ("info", "已复制"))

    def test_newlines_become_semicolon(self):
        self.assertEqual(widgets.banner_message("warn", "第一行\r\n第二行"),
                         ("warn", "第一行；第二行"))
        self.assertEqual(widgets.banner_message("info", "一\n\n二"),
                         ("info", "一；二"))

    def test_outer_whitespace_stripped_inner_kept(self):
        # 提示条是单行：首尾空白与空行去掉，正文里用户自己的空格不动。
        self.assertEqual(widgets.banner_message("info", "  已  复制 \n"),
                         ("info", "已  复制"))

    def test_truncated_to_one_line_cap(self):
        body = "长" * (widgets.BANNER_MAX + 50)
        kind, text = widgets.banner_message("info", body)
        self.assertEqual(kind, "info")
        self.assertTrue(text.endswith("…"))
        self.assertLessEqual(len(text), widgets.BANNER_MAX + 1)


class EmptyTextTest(unittest.TestCase):
    def test_three_states_present(self):
        self.assertEqual(set(widgets.EMPTY_TEXTS),
                         {"results", "episodes", "danmaku"})
        for name in widgets.EMPTY_TEXTS:
            self.assertTrue(widgets.empty_text(name).strip())

    def test_expected_wording(self):
        self.assertEqual(widgets.empty_text("results"),
                         "没有结果：换个关键词，或粘贴 B 站链接")
        self.assertEqual(widgets.empty_text("episodes"),
                         "搜索番剧后，在这里选集")
        self.assertEqual(widgets.empty_text("danmaku"),
                         "加载后这里会列出弹幕")

    def test_unknown_name_raises(self):
        with self.assertRaises(KeyError):
            widgets.empty_text("no-such-place")


class KeyActionTest(unittest.TestCase):
    def test_dialog_escape_closes(self):
        self.assertEqual(widgets.key_action("dialog", "Escape"), "close")

    def test_dialog_enter_is_primary(self):
        for keysym in ("Return", "KP_Enter"):
            self.assertEqual(widgets.key_action("dialog", keysym), "primary")

    def test_dialog_other_keys_pass_through(self):
        for keysym in ("Tab", "Down", "a", "F5"):
            self.assertIsNone(widgets.key_action("dialog", keysym))

    def test_search_enter(self):
        for keysym in ("Return", "KP_Enter"):
            self.assertEqual(widgets.key_action("search", keysym), "search")
        self.assertIsNone(widgets.key_action("search", "Escape"))

    def test_offset_enter(self):
        for keysym in ("Return", "KP_Enter"):
            self.assertEqual(widgets.key_action("offset", keysym), "load")
        self.assertIsNone(widgets.key_action("offset", "Escape"))

    def test_unknown_context_or_key(self):
        self.assertIsNone(widgets.key_action("pane", "Return"))
        self.assertIsNone(widgets.key_action("dialog", ""))
        self.assertIsNone(widgets.key_action(None, "Return"))
        self.assertIsNone(widgets.key_action("dialog", None))

    def test_context_and_key_case_insensitive(self):
        self.assertEqual(widgets.key_action(" DIALOG ", " return "), "primary")
        self.assertEqual(widgets.key_action("Search", "RETURN"), "search")


if __name__ == "__main__":
    unittest.main()