"""弹幕过滤：屏蔽词 / 正则 / 字数上下限 / 顶部·底部弹幕开关。

规则是“用户可改、立即生效”的：改完不用重新下载弹幕，直接用缓存重算 ASS
再投一次 ``WM_DROPFILES``（和 time axis offset 同一套重算路径）。

设计取舍：

- 屏蔽词按**不区分大小写的子串**匹配，空行忽略（弹弹play 的关键词过滤同理）。
- 正则逐条 ``re.search``，写错了在保存时报错，不静默当没写。
- 字数按 ``len(text.strip())`` 算，0 表示不限。
- 顶部/底部/滚动模式沿用 B 站 XML：5=顶部，4=底部，1=滚动。
- “彩色”指颜色不是白色（0xFFFFFF）。
- 重复弹幕按“同文本、时间窗内”判定；用户哈希已保留（XML ``p[6]`` /
  seg 字段 6），所以能“按用户屏蔽”；但跨视频的用户质量评分做不了。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger("bili.filter")

MAX_KEYWORDS = 200
MAX_PATTERN_LEN = 120
MIN_TEXT_LIMIT = 0
MAX_TEXT_LIMIT = 200
MAX_DEDUPE_WINDOW = 600.0

_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF"
    "\U0001F1E6-\U0001F1FF\uFE0F\u200d]")


@dataclass(frozen=True)
class FilterRules:
    keywords: tuple[str, ...] = ()
    regexes: tuple[re.Pattern, ...] = ()
    min_len: int = 0
    max_len: int = 0
    hide_top: bool = False
    hide_bottom: bool = False
    hide_scroll: bool = False
    hide_color: bool = False
    block_emoji: bool = False
    dedupe_window: float = 0.0

    @property
    def active(self) -> bool:
        return bool(self.keywords or self.regexes or self.min_len or self.max_len
                    or self.hide_top or self.hide_bottom or self.hide_scroll
                    or self.hide_color or self.block_emoji or self.dedupe_window)


def clean_lines(value) -> tuple[str, ...]:
    """把多行文本/列表规范成去空、去重、限长的元组。"""
    if isinstance(value, str):
        parts = value.splitlines()
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        text = str(part).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text[:MAX_PATTERN_LEN])
        if len(out) >= MAX_KEYWORDS:
            break
    return tuple(out)


def compile_rules(keywords=(), regexes=(), min_len=0, max_len=0,
                  hide_top=False, hide_bottom=False, hide_scroll=False,
                  hide_color=False, block_emoji=False,
                  dedupe_window=0) -> FilterRules:
    """校验并编译规则；正则写错抛 ValueError（给 UI 直接展示）。"""
    words = clean_lines(keywords)
    patterns: list[re.Pattern] = []
    for raw in clean_lines(regexes):
        try:
            patterns.append(re.compile(raw))
        except re.error as e:
            raise ValueError("正则无效「%s」：%s" % (raw, e)) from None
    try:
        lo = max(MIN_TEXT_LIMIT, min(MAX_TEXT_LIMIT, int(min_len or 0)))
        hi = max(MIN_TEXT_LIMIT, min(MAX_TEXT_LIMIT, int(max_len or 0)))
    except (TypeError, ValueError):
        raise ValueError("字数上下限要填数字") from None
    if lo and hi and lo > hi:
        raise ValueError("最短字数不能大于最长字数")
    try:
        window = float(dedupe_window or 0)
    except (TypeError, ValueError):
        raise ValueError("去重时间窗要填数字（秒）") from None
    window = max(0.0, min(MAX_DEDUPE_WINDOW, window))
    return FilterRules(keywords=words, regexes=tuple(patterns), min_len=lo,
                       max_len=hi, hide_top=bool(hide_top),
                       hide_bottom=bool(hide_bottom),
                       hide_scroll=bool(hide_scroll),
                       hide_color=bool(hide_color),
                       block_emoji=bool(block_emoji),
                       dedupe_window=window)


def rules_from_config(config) -> FilterRules:
    """从配置构造规则；配置里有坏正则时退回空规则并记日志。"""
    try:
        return compile_rules(
            getattr(config, "filter_keywords", ()) or (),
            getattr(config, "filter_regex", ()) or (),
            getattr(config, "filter_min_len", 0) or 0,
            getattr(config, "filter_max_len", 0) or 0,
            getattr(config, "filter_hide_top", False),
            getattr(config, "filter_hide_bottom", False),
            getattr(config, "filter_hide_scroll", False),
            getattr(config, "filter_hide_color", False),
            getattr(config, "filter_block_emoji", False),
            getattr(config, "filter_dedupe_window", 0) or 0,
        )
    except ValueError:
        logger.exception("配置里的过滤规则无效，先按不过滤处理")
        return FilterRules()


def apply_filter(items, rules: FilterRules | None = None) -> tuple[list, int]:
    """返回 (保留的弹幕, 被过滤掉的条数)。"""
    rules = rules or FilterRules()
    if not rules.active:
        return list(items), 0
    words = tuple(w.casefold() for w in rules.keywords)
    kept: list = []
    dropped = 0
    seen_at: dict[str, float] = {}
    for item in items:
        text = getattr(item, "text", "") or ""
        stripped = text.strip()
        mode = getattr(item, "mode", 0)
        if rules.hide_top and mode == 5:
            dropped += 1
            continue
        if rules.hide_bottom and mode == 4:
            dropped += 1
            continue
        if rules.hide_scroll and mode == 1:
            dropped += 1
            continue
        if rules.hide_color and getattr(item, "color", 0xFFFFFF) != 0xFFFFFF:
            dropped += 1
            continue
        if rules.dedupe_window:
            at = float(getattr(item, "time", 0.0) or 0.0)
            key = stripped.casefold()
            last = seen_at.get(key)
            seen_at[key] = at
            if key and last is not None and at - last <= rules.dedupe_window:
                dropped += 1
                continue
        if rules.block_emoji and _EMOJI_RE.search(text):
            dropped += 1
            continue
        size = len(stripped)
        if rules.min_len and size < rules.min_len:
            dropped += 1
            continue
        if rules.max_len and size > rules.max_len:
            dropped += 1
            continue
        if words and any(word in text.casefold() for word in words):
            dropped += 1
            continue
        if rules.regexes and any(r.search(text) for r in rules.regexes):
            dropped += 1
            continue
        kept.append(item)
    return kept, dropped
