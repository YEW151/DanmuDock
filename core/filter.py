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
import unicodedata
from dataclasses import dataclass

logger = logging.getLogger("bili.filter")

MAX_KEYWORDS = 200
MAX_PATTERN_LEN = 120
MIN_TEXT_LIMIT = 0
MAX_TEXT_LIMIT = 200
MAX_DEDUPE_WINDOW = 600.0
MIN_MERGE_WINDOW = 0.5
MAX_MERGE_WINDOW = 10.0
DEFAULT_MERGE_WINDOW = 3.0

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
    merge_similar: bool = False
    merge_window: float = DEFAULT_MERGE_WINDOW

    @property
    def active(self) -> bool:
        return bool(self.keywords or self.regexes or self.min_len or self.max_len
                    or self.hide_top or self.hide_bottom or self.hide_scroll
                    or self.hide_color or self.block_emoji or self.dedupe_window
                    or self.merge_similar)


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
                  dedupe_window=0, merge_similar=False,
                  merge_window=DEFAULT_MERGE_WINDOW) -> FilterRules:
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
    try:
        merge_gap = float(merge_window if merge_window is not None
                          else DEFAULT_MERGE_WINDOW)
    except (TypeError, ValueError):
        raise ValueError("合并时间窗要填数字（秒）") from None
    if merge_gap != merge_gap:      # NaN
        merge_gap = DEFAULT_MERGE_WINDOW
    merge_gap = max(MIN_MERGE_WINDOW, min(MAX_MERGE_WINDOW, merge_gap))
    return FilterRules(keywords=words, regexes=tuple(patterns), min_len=lo,
                       max_len=hi, hide_top=bool(hide_top),
                       hide_bottom=bool(hide_bottom),
                       hide_scroll=bool(hide_scroll),
                       hide_color=bool(hide_color),
                       block_emoji=bool(block_emoji),
                       dedupe_window=window,
                       merge_similar=bool(merge_similar),
                       merge_window=merge_gap)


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
            getattr(config, "filter_merge_similar", False),
            getattr(config, "filter_merge_window", DEFAULT_MERGE_WINDOW),
        )
    except ValueError:
        logger.exception("配置里的过滤规则无效，先按不过滤处理")
        return FilterRules()


def merge_key(text) -> str:
    """相似合并用的归一化键：去空白、转小写、去标点与 emoji。

    只用来判断“是不是同一条弹幕的不同写法”（``哈哈哈哈`` / ``哈哈哈哈哈！``），
    不做模糊匹配：归一化后必须完全相同才算相似。
    """
    raw = str(text or "").strip()
    if not raw:
        return ""
    kept = []
    for ch in raw:
        if ch.isspace():
            continue
        if _EMOJI_RE.search(ch):
            continue
        if unicodedata.category(ch)[0] in ("P", "S", "C"):
            continue
        kept.append(ch)
    return "".join(kept).casefold()


def apply_filter(items, rules: FilterRules | None = None,
                 stats: dict | None = None) -> tuple[list, int]:
    """返回 (保留的弹幕, 被过滤掉的条数)。

    ``stats`` 可选：传字典进来会回填 ``merged``（其中因相似合并丢掉的条数），
    方便调用方单独汇报“合并 N 条”；``dropped`` 本身已包含这部分。
    """
    rules = rules or FilterRules()
    if stats is not None:
        stats["merged"] = 0
    if not rules.active:
        return list(items), 0
    words = tuple(w.casefold() for w in rules.keywords)
    kept: list = []
    dropped = 0
    merged = 0
    seen_at: dict[str, float] = {}
    merged_at: dict[str, float] = {}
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
        if rules.merge_similar and mode == 1:
            at = float(getattr(item, "time", 0.0) or 0.0)
            key = merge_key(stripped)
            last = merged_at.get(key)
            if key and last is not None and at - last <= rules.merge_window:
                merged += 1
                dropped += 1
                continue
            if key:
                merged_at[key] = at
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
    if stats is not None:
        stats["merged"] = merged
    return kept, dropped
