"""core.filter 单测：屏蔽词 / 正则 / 字数 / 顶部底部 / 坏规则。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.danmaku import Danmaku  # noqa: E402
from core.filter import (  # noqa: E402
    FilterRules, apply_filter, clean_lines, compile_rules, merge_key,
    rules_from_config,
)


def d(text, mode=1, time=1.0):
    return Danmaku(time, mode, 25, 0xFFFFFF, text, text)


class CleanLinesTest(unittest.TestCase):
    def test_splits_trims_dedupes(self):
        self.assertEqual(clean_lines("a\n b \n\n a\nc"), ("a", "b", "c"))
        self.assertEqual(clean_lines(["x", " x ", ""]), ("x",))
        self.assertEqual(clean_lines(None), ())

    def test_truncates_long_lines(self):
        (text,) = clean_lines("x" * 500)
        self.assertEqual(len(text), 120)


class CompileTest(unittest.TestCase):
    def test_invalid_regex_rejected(self):
        with self.assertRaises(ValueError) as cm:
            compile_rules(regexes=["([unclosed"])
        self.assertIn("正则无效", str(cm.exception))

    def test_min_greater_than_max(self):
        with self.assertRaises(ValueError):
            compile_rules(min_len=10, max_len=3)

    def test_bad_numbers(self):
        with self.assertRaises(ValueError):
            compile_rules(min_len="abc")

    def test_inactive_by_default(self):
        self.assertFalse(compile_rules().active)
        self.assertTrue(compile_rules(keywords=["广告"]).active)

    def test_rules_from_config_tolerates_bad_regex(self):
        class Cfg:
            filter_keywords = ["广告"]
            filter_regex = ["([bad"]
            filter_min_len = 0
            filter_max_len = 0
            filter_hide_top = False
            filter_hide_bottom = False
        rules = rules_from_config(Cfg())
        self.assertEqual(rules, FilterRules())


class ApplyTest(unittest.TestCase):
    def test_no_rules_keeps_everything(self):
        items = [d("a"), d("b")]
        kept, dropped = apply_filter(items)
        self.assertEqual(kept, items)
        self.assertEqual(dropped, 0)

    def test_keywords_case_insensitive(self):
        rules = compile_rules(keywords=["AD", "广告"])
        kept, dropped = apply_filter([d("买ad啊"), d("广告"), d("正常")], rules)
        self.assertEqual([x.text for x in kept], ["正常"])
        self.assertEqual(dropped, 2)

    def test_regex(self):
        rules = compile_rules(regexes=[r"^\d+$", r"https?://"])
        kept, dropped = apply_filter([d("12345"), d("看 http://x"), d("正常")], rules)
        self.assertEqual([x.text for x in kept], ["正常"])
        self.assertEqual(dropped, 2)

    def test_length_bounds(self):
        rules = compile_rules(min_len=2, max_len=4)
        kept, dropped = apply_filter([d("一"), d("两字"), d("五个字啊啊")], rules)
        self.assertEqual([x.text for x in kept], ["两字"])
        self.assertEqual(dropped, 2)

    def test_hide_top_and_bottom(self):
        items = [d("滚动", 1), d("顶部", 5), d("底部", 4)]
        kept, dropped = apply_filter(items, compile_rules(hide_top=True))
        self.assertEqual([x.text for x in kept], ["滚动", "底部"])
        self.assertEqual(dropped, 1)
        kept, _ = apply_filter(items, compile_rules(hide_bottom=True))
        self.assertEqual([x.text for x in kept], ["滚动", "顶部"])

    def test_hide_scroll_and_color(self):
        items = [d("滚", 1), d("彩色", 5), d("白", 5)]
        items[1].color = 0xFF0000
        kept, dropped = apply_filter(items, compile_rules(hide_scroll=True))
        self.assertEqual([x.text for x in kept], ["彩色", "白"])
        self.assertEqual(dropped, 1)
        kept, dropped = apply_filter(items, compile_rules(hide_color=True))
        self.assertEqual([x.text for x in kept], ["滚", "白"])
        self.assertEqual(dropped, 1)

    def test_block_emoji(self):
        rules = compile_rules(block_emoji=True)
        kept, dropped = apply_filter([d("笑死😄"), d("正常")], rules)
        self.assertEqual([x.text for x in kept], ["正常"])
        self.assertEqual(dropped, 1)

    def test_dedupe_window(self):
        items = [d("哈哈", time=1.0), d("哈哈", time=3.0),
                 d("哈哈", time=20.0), d("别的", time=21.0)]
        rules = compile_rules(dedupe_window=5)
        kept, dropped = apply_filter(items, rules)
        self.assertEqual([x.text for x in kept], ["哈哈", "哈哈", "别的"])
        self.assertEqual(dropped, 1)

    def test_dedupe_keeps_first(self):
        items = [d("A", time=1.0), d("A", time=2.0)]
        kept, _ = apply_filter(items, compile_rules(dedupe_window=10))
        self.assertEqual([x.time for x in kept], [1.0])

    def test_combined(self):
        rules = compile_rules(keywords=["广告"], min_len=2, hide_bottom=True)
        items = [d("广告"), d("a", 1), d("正常弹幕", 1), d("底部", 4)]
        kept, dropped = apply_filter(items, rules)
        self.assertEqual([x.text for x in kept], ["正常弹幕"])
        self.assertEqual(dropped, 3)


if __name__ == "__main__":
    unittest.main()


class MergeKeyTest(unittest.TestCase):
    def test_normalizes_whitespace_case(self):
        self.assertEqual(merge_key(" 哈哈 "), "哈哈")
        self.assertEqual(merge_key("哈 哈 哈"), "哈哈哈")
        self.assertEqual(merge_key("ABC"), "abc")

    def test_normalizes_punctuation_and_emoji(self):
        self.assertEqual(merge_key("哈哈哈！"), "哈哈哈")
        self.assertEqual(merge_key("哈哈哈,。?"), "哈哈哈")
        self.assertEqual(merge_key("哈哈😀"), "哈哈")

    def test_all_punctuation_becomes_empty(self):
        self.assertEqual(merge_key("！？…"), "")
        self.assertEqual(merge_key(""), "")
        self.assertEqual(merge_key(None), "")


class MergeCompileTest(unittest.TestCase):
    def test_defaults_off(self):
        rules = compile_rules()
        self.assertFalse(rules.merge_similar)
        self.assertEqual(rules.merge_window, 3.0)
        self.assertFalse(rules.active)

    def test_active_when_merge_on(self):
        self.assertTrue(compile_rules(merge_similar=True).active)

    def test_window_clamped(self):
        self.assertEqual(compile_rules(merge_window=0.1).merge_window, 0.5)
        self.assertEqual(compile_rules(merge_window=30).merge_window, 10.0)
        self.assertEqual(compile_rules(merge_window=4).merge_window, 4.0)

    def test_bad_window_rejected(self):
        with self.assertRaises(ValueError) as cm:
            compile_rules(merge_window="abc")
        self.assertIn("合并时间窗", str(cm.exception))

    def test_rules_from_config_reads_merge(self):
        class Cfg:
            filter_merge_similar = True
            filter_merge_window = 5
        rules = rules_from_config(Cfg())
        self.assertTrue(rules.merge_similar)
        self.assertEqual(rules.merge_window, 5.0)

    def test_rules_from_config_defaults_off(self):
        class Cfg:
            pass
        rules = rules_from_config(Cfg())
        self.assertFalse(rules.merge_similar)
        self.assertEqual(rules.merge_window, 3.0)


class MergeApplyTest(unittest.TestCase):
    def test_merges_similar_in_window(self):
        items = [d("哈哈哈哈", time=1.0), d("哈哈 哈哈", time=2.0),
                 d("哈哈哈哈！", time=2.5)]
        kept, dropped = apply_filter(items, compile_rules(merge_similar=True))
        self.assertEqual([x.time for x in kept], [1.0])
        self.assertEqual(dropped, 2)

    def test_window_boundary(self):
        items = [d("哈哈", time=1.0), d("哈哈！", time=4.0),
                 d("哈哈。", time=4.1)]
        kept, dropped = apply_filter(
            items, compile_rules(merge_similar=True, merge_window=3))
        self.assertEqual([x.time for x in kept], [1.0, 4.1])
        self.assertEqual(dropped, 1)

    def test_only_scroll_mode_merged(self):
        items = [d("哈哈", 1, 1.0), d("哈哈！", 4, 1.0), d("哈哈。", 5, 1.0)]
        kept, dropped = apply_filter(items, compile_rules(merge_similar=True))
        self.assertEqual([x.mode for x in kept], [1, 4, 5])
        self.assertEqual(dropped, 0)

    def test_different_text_not_merged(self):
        items = [d("哈哈", time=1.0), d("嘿嘿", time=1.5)]
        kept, dropped = apply_filter(items, compile_rules(merge_similar=True))
        self.assertEqual([x.text for x in kept], ["哈哈", "嘿嘿"])
        self.assertEqual(dropped, 0)

    def test_punctuation_only_survives(self):
        items = [d("！", time=1.0), d("？", time=1.5)]
        kept, dropped = apply_filter(items, compile_rules(merge_similar=True))
        self.assertEqual(len(kept), 2)
        self.assertEqual(dropped, 0)

    def test_dedupe_and_merge_no_double_count(self):
        items = [d("哈哈", time=1.0), d("哈哈", time=2.0), d("哈哈！", time=2.5)]
        stats = {}
        kept, dropped = apply_filter(
            items, compile_rules(dedupe_window=5, merge_similar=True,
                                 merge_window=5), stats=stats)
        self.assertEqual([x.time for x in kept], [1.0])
        self.assertEqual(dropped, 2)
        self.assertEqual(stats["merged"], 1)

    def test_stats_default_zero(self):
        stats = {}
        kept, _ = apply_filter([d("哈哈")], compile_rules(), stats=stats)
        self.assertEqual(len(kept), 1)
        self.assertEqual(stats["merged"], 0)

    def test_disabled_keeps_output_identical(self):
        items = [d("哈哈", time=1.0), d("哈哈！", time=1.5),
                 d("哈哈哈哈", time=9.0)]
        kept, dropped = apply_filter(items, FilterRules())
        self.assertEqual(kept, items)
        self.assertEqual(dropped, 0)
