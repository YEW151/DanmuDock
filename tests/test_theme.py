"""主题调色板：换色不改结构，未知名字回默认。"""

import unittest

from helper import tokens


class ThemeTest(unittest.TestCase):
    def tearDown(self):
        tokens.apply_theme("default")

    def test_mint_changes_accent(self):
        self.assertEqual(tokens.apply_theme("mint"), "mint")
        self.assertEqual(tokens.ACCENT, "#45b98a")
        self.assertNotEqual(tokens.PAGE, "#f6f8fb")

    def test_unknown_falls_back(self):
        self.assertEqual(tokens.apply_theme("nope"), "default")
        self.assertEqual(tokens.ACCENT, "#4a9fe0")

    def test_apply_twice_is_stable(self):
        tokens.apply_theme("peach")
        first = (tokens.ACCENT, tokens.BUTTON_BG)
        tokens.apply_theme("peach")
        self.assertEqual((tokens.ACCENT, tokens.BUTTON_BG), first)

    def test_palette_keys_all_exist(self):
        for name, accent in tokens.THEMES.items():
            self.assertTrue(name in tokens.THEME_LABELS, "%s 缺中文名" % name)
            if accent is None:
                continue
            for key in tokens._derive(accent):
                self.assertTrue(hasattr(tokens, key),
                                "%s 缺令牌 %s" % (name, key))

    def test_every_theme_applies(self):
        for name in tokens.THEMES:
            self.assertEqual(tokens.apply_theme(name), name)
            self.assertTrue(tokens.PAGE.startswith("#"))
            self.assertEqual(len(tokens.PAGE), 7)
        tokens.apply_theme("default")

    def test_default_restores_original(self):
        tokens.apply_theme("peach")
        tokens.apply_theme("default")
        self.assertEqual(tokens.ACCENT, "#4a9fe0")
        self.assertEqual(tokens.PAGE, "#f6f8fb")
