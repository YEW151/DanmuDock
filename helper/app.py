"""小助手主流程：状态轮询、手动搜索/粘贴、加载管线、本地 HTTP、热键。

UI（tkinter）不在本模块 import，保证无显示器/无 tkinter 的环境也能单测。
所有回调都通过 ``listener``（UI）转发；worker 线程里的回调需要 UI 自己
marshal 回主线程。
"""

from __future__ import annotations

import argparse
import atexit
import json
import logging
import logging.handlers
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from typing import Callable

from core.ass import AssOptions, build_ass, empty_ass
from core.config import (SYNC_OFFSET_LIMIT, Config, atomic_write_text,
                         load_config)
from core import dmcache
from core.danmaku import Collected, Danmaku, DanmakuError, collect
from core.filter import (DEFAULT_MERGE_WINDOW, FilterRules, apply_filter,
                         clean_lines, compile_rules, rules_from_config)
from core.potplayer import process_alive, write_ass
from core.resolver import (Episode, HttpClient, ResolveError, ResolveResult,
                          Resolver)
from core.search import SearchError, SearchHit, search_bilibili, suggest_titles

from . import __version__, local_media, win_reload
from .bridge import ClipboardWatcher, LocalBridge
from .state import MediaState, StateStore
from .update import (RELEASES_URL, UpdateError, UpdateInfo, check_latest,
                     download, fetch_sums, pick_setup_asset, pick_sums_url,
                     verify_sha256)

logger = logging.getLogger("bili.helper.app")

# 单实例“弹面板”标记的两种来源：用户点开 / 投屏插件拉起。
CAST_MARKER = "cast"
SHOW_MARKER = "show"


class HelperError(Exception):
    """可直接展示给用户的错误。"""


def safe_filename(name) -> str:
    """把视频标题变成可以当文件名的字符串。

    去掉 Windows 不允许的 ``\\/:*?"<>|``、控制字符和首尾点/空白，压到 80 字，
    空了就退回 ``danmaku``，保证导出 ASS 永远不会写失败。
    """
    raw = str(name or "").strip()
    cleaned = []
    for ch in raw:
        if ch in '\\/:*?"<>|':
            continue
        if ord(ch) < 32 or ord(ch) == 127:
            continue
        cleaned.append(ch)
    text = "".join(cleaned).strip().strip(".").strip()
    text = text[:80].strip()
    return text or "danmaku"


@dataclass
class Preview:
    target: str
    result: ResolveResult
    suggested_title: str = ""

    @property
    def needs_choice(self) -> bool:
        return self.result.cid is None and len(self.result.episodes) > 1

    @property
    def episode_count(self) -> int:
        return len(self.result.episodes)


@dataclass
class LoadResult:
    ok: bool
    target: str
    title: str
    cid: int
    kind: str
    xml_count: int
    seg_count: int
    total: int
    events: int
    ass_path: str
    note: str
    warning: str = ""
    reloaded: bool = False
    filtered: int = 0
    cached: bool = False          # 本次弹幕是否来自本地缓存（0.6.2）
    cache_age: float = 0.0        # 缓存写入时间戳，配合 dmcache.age_note 显示
    # seg 分段容错结果（0.7.2 P4）：主面板右栏要显示“这次是不是残缺数据”，
    # 之前只在 note 字符串里，界面拿不到结构化值。
    seg_failed: int = 0           # 失败段数（请求/解析失败，已跳过）
    seg_bad: int = 0              # 坏段数（有响应但内容解不出来）
    seg_degraded: bool = False    # seg_failed / seg_bad 任一非 0 即 True


class Listener:
    """UI 接口（全部可选，缺失的方法用 getattr 跳过）。"""

    def on_state(self, state: MediaState | None): ...
    def on_preview(self, preview: Preview): ...
    def on_result(self, result: LoadResult): ...
    def on_error(self, message: str): ...
    def on_status(self, message: str): ...
    def on_clipboard_target(self, target: str): ...
    def on_search(self, hits: list): ...


def _human_size(size: int) -> str:
    if size >= 1024 * 1024:
        return "%.1f MB" % (size / 1024.0 / 1024.0)
    if size >= 1024:
        return "%.1f KB" % (size / 1024.0)
    return "%d B" % size


def stream_key(url: str) -> str:
    """播放地址的稳定键：去掉签名/时间戳参数，只留路径。"""
    try:
        parts = urllib.parse.urlsplit(url or "")
    except ValueError:
        return ""
    key = (parts.path or parts.netloc or "").strip()
    return key[:512]


def pinyin_term(path: str) -> str:
    """从播放路径猜拼音线索：文件所在目录名，去掉结尾数字。

    只做“给用户提示”用，不当成匹配依据：``/a/qingzhiluwei1592/14.m3u8``
    → ``qingzhiluwei``；含中文/下划线/纯数字目录（如 ``/a/2022/14.m3u8``）→ 空串。
    """
    path = (path or "").rstrip("/")
    name = os.path.basename(os.path.dirname(path)).lower()
    if not name:
        return ""
    stem = re.sub(r"\d+$", "", name)
    return stem if re.fullmatch(r"[a-z]{3,}", stem) else ""


_EP_SUFFIX = re.compile(r"(?:第\s*\d{1,4}\s*[集话期部]|(?:EP|ep|E)\s*\d{1,4})\s*$")
_TRAIL_DIGITS = re.compile(r"[ \-\u3000_·]*\d{1,4}\s*$")


def _strip_trailing_episode(text: str) -> str:
    """去掉尾部集号；编号 0 不当集号（``命运石之门0`` 是作品名，不是第 0 集）。"""
    match = _TRAIL_DIGITS.search(text)
    if match:
        digits = re.sub(r"\D", "", match.group(0))
        if digits and int(digits) == 0:
            return text
    return _TRAIL_DIGITS.sub("", text)


def clean_search_title(title: str) -> str:
    """去掉标题尾部集号，给站内搜索当关键词：``青之芦苇14`` → ``青之芦苇``。

    只处理尾部；编号 0 保留（``命运石之门0``）；纯数字标题不削成空
    （``86`` 本身就是片名）。
    """
    text = str(title or "").strip()
    for _ in range(2):
        stripped = _EP_SUFFIX.sub("", text).strip()
        if stripped == text:
            stripped = _strip_trailing_episode(text).strip()
        if stripped == text or not stripped:
            break
        text = stripped
    return text


def _norm_title(text: str) -> str:
    return re.sub(r"[\s·・:：\-—_]+", "", str(text or "")).casefold()


def pick_best_hit(hits, keyword: str):
    """从搜索结果里挑最像的一个：标题相等 > 前缀 > 包含，番剧/影视优先。

    没有一条沾边就返回 None——宁可只列结果，也不自动选中不相关的东西。
    """
    key = _norm_title(keyword)
    if not key:
        return None
    best = None
    best_score = 0.0
    for hit in hits or []:
        title = _norm_title(getattr(hit, "title", ""))
        if not title:
            continue
        if title == key:
            score = 3.0
        elif title.startswith(key) or key.startswith(title):
            score = 2.0
        elif key in title:
            score = 1.0
        else:
            continue
        if getattr(hit, "kind", "") in ("番剧", "影视"):
            score += 0.5
        if score > best_score:
            best, best_score = hit, score
    return best


# 投 ASS 失败后的重试（测试里把 delay 调 0 免得等）
RELOAD_RETRY_ATTEMPTS = 5
RELOAD_RETRY_DELAY = 1.0

# 分辨率/画质常见数字，不能当集号
_RESOLUTIONS = frozenset((360, 480, 540, 576, 720, 1080, 1440, 2160, 4320))


def episode_number_ok(number: int) -> bool:
    """这个数字能不能当集号：排除年份、分辨率、0 和过大值。"""
    if not (0 < number <= 2000):
        return False
    if 1900 <= number <= 2099:      # 年份（The.Matrix.1999）
        return False
    return number not in _RESOLUTIONS


def title_episode(title: str) -> int:
    """标题里的集号：``第14话``/``EP14``/``S02E14``/尾部数字。

    边界：纯数字片名（``86``）、年份（``1999``）、分辨率（``1080``）都不算集号。
    """
    text = str(title or "").strip()
    if not text:
        return 0
    bare = re.sub(r"\.(mkv|mp4|avi|ts|m2ts|flv|wmv|mov|rmvb)$", "", text,
                  flags=re.IGNORECASE).strip()
    if bare.isdigit():              # 纯数字片名：《86》《1917》
        return 0
    match = re.search(r"[Ss]\d{1,2}\s*[Ee](\d{1,4})", bare)
    if match:
        number = int(match.group(1))
        return number if episode_number_ok(number) else 0
    for pattern in (r"第\s*(\d{1,4})\s*[集话期部]",
                    r"(?:EP|ep|E)\s*(\d{1,4})",
                    r"(\d{1,4})\s*$"):
        match = re.search(pattern, bare)
        if match:
            number = int(match.group(1))
            return number if episode_number_ok(number) else 0
    return 0


def search_url(title: str) -> str:
    keyword = urllib.parse.quote((title or "").strip())
    return "https://search.bilibili.com/all?keyword=" + keyword


def local_pid_of(key: str) -> str:
    """``local:<pid>`` 或 ``local:<pid>:<文件名>`` → pid 字符串；不是本地键返回空串。"""
    key = str(key or "")
    if not key.startswith("local:"):
        return ""
    parts = key.split(":", 2)
    return parts[1].strip() if len(parts) > 1 else ""


class HelperApp:
    # 自动更新状态（0.7.1）：idle → checking → downloading → ready → installing
    UPDATE_IDLE = "idle"
    UPDATE_CHECKING = "checking"
    UPDATE_DOWNLOADING = "downloading"
    UPDATE_READY = "ready"
    UPDATE_INSTALLING = "installing"
    UPDATE_ERROR = "error"
    UPDATE_FOLDER = "DanmuDock-update"

    def __init__(self, config: Config, listener=None, state_path: str | None = None,
                 http: HttpClient | None = None, resolver=None, collector=None,
                 bridge_factory=LocalBridge, reloader=None, searcher=None,
                 suggester=None, player_windows=None):
        self.config = config
        self.listener = listener
        self.store = StateStore(state_path or config.state_path)
        self.state: MediaState | None = None
        self._last_sig = None
        self.http = http or HttpClient()
        self.resolver = resolver or Resolver(self.http)
        self.collector: Callable[[int, HttpClient], Collected] = collector or collect
        self.bridge_factory = bridge_factory
        self.reloader = reloader or win_reload.drop_ass_for_pid
        # 本地播放识别：直接双击视频打开 PotPlayer 时没有 Macast 状态
        self._player_windows: Callable[[], list] = (
            player_windows or win_reload.find_player_windows)
        self._local_media: local_media.LocalMedia | None = None
        self._local_ts = 0.0
        self.searcher: Callable[[str], list] = searcher or search_bilibili
        self.suggester: Callable[[str], list] = suggester or suggest_titles
        self._hint_cache: dict[str, tuple[str, float]] = {}
        self._search_cache: dict[str, tuple[list, float]] = {}
        self._preview_cache: dict[str, tuple[Preview, float]] = {}
        self._hint_lock = threading.Lock()
        self.bridge: LocalBridge | None = None
        self.http_port = config.http_port
        self._clipboard_reader: Callable[[], str] = lambda: ""
        self._clipboard = ClipboardWatcher(self._clipboard_reader,
                                           self._on_clipboard_target)
        # 最近一次加载的弹幕，时间轴微调时直接复用，不重新下载
        self._last_danmakus: list | None = None
        self._last_title = ""
        self._last_cid: int | None = None
        self._loaded_url_key = ""
        self._last_target = ""
        self._sync_offset = 0.0
        self._closed = False          # 用户点过“关闭弹幕”，别再被过滤/屏蔽动作重新点亮
        # 多播放器：每个目标（投屏 / 某个本地窗口）各存一份弹幕状态
        self._target = ""
        self._sessions: dict[str, dict] = {}
        self._locals_ts = 0.0
        self._locals_cache: list = []
        self._filter_rules = rules_from_config(config)
        # 自动更新（0.7.1）：状态、下载进度、错误原因、下好的安装包路径
        self.update_state = self.UPDATE_IDLE
        self.update_progress = 0
        self.update_error = ""
        self.update_info: UpdateInfo | None = None
        self.update_path = ""
        self._update_lock = threading.Lock()
        self._update_cancel = False

    @property
    def sync_offset(self) -> float:
        """当前视频正在使用的弹幕时间轴偏移（秒，正=延后）。"""
        return self._sync_offset

    def sync_offset_for(self, cid) -> float:
        """按 cid 取记住的偏移；没有记录用 0。"""
        try:
            key = str(int(cid))
        except (TypeError, ValueError):
            return 0.0
        try:
            return float((self.config.sync_offsets or {}).get(key, 0.0))
        except (TypeError, ValueError):
            return 0.0

    # ---- listener ------------------------------------------------------
    def set_listener(self, listener) -> None:
        self.listener = listener

    def _notify(self, name: str, *args) -> None:
        cb = getattr(self.listener, name, None) if self.listener is not None else None
        if cb is None:
            return
        try:
            cb(*args)
        except Exception:
            logger.exception("listener %s 失败", name)

    # ---- 状态 ----------------------------------------------------------
    @property
    def is_playing(self) -> bool:
        return bool(self.state and self.state.is_playing)

    def detect_local_media(self, force: bool = False):
        """当前是否在放本地文件（用户直接双击视频，没有 Macast 状态）。

        2 秒缓存，避免每秒枚举窗口；Macast 正在投屏时一律返回 None，
        因为那是插件自己起的 PotPlayer（由 ``state.pid`` 管）。
        """
        if self.is_playing:          # 投屏优先：那是插件起的播放器
            self._local_media = None
            return None
        now = time.time()
        if not force and now - self._local_ts < 2.0:
            return self._local_media
        self._local_ts = now
        try:
            windows = self._player_windows()
        except Exception:
            logger.exception("枚举 PotPlayer 窗口失败")
            windows = []
        for pid, hwnd, title in windows or []:
            try:
                media = local_media.parse_window_title(pid, hwnd, title)
            except (TypeError, ValueError):
                continue
            if media is None:
                continue
            if media != self._local_media:
                logger.info("发现本地播放：%s（pid=%s）", media.name, media.pid)
            self._local_media = media
            return media
        self._local_media = None
        return None

    def player_pid(self) -> int | None:
        """该往哪个 PotPlayer 投 ASS：按当前目标（本地 pid / 投屏 pid）。"""
        key = self._target
        if key.startswith("local:"):
            try:
                return int(local_pid_of(key))
            except ValueError:
                return None
        if key.startswith("cast:"):
            pid = getattr(self.state, "pid", None) if self.state else None
            return int(pid) if pid else None
        pid = getattr(self.state, "pid", None) if self.state else None
        if pid:
            return int(pid)
        media = self.detect_local_media()
        return media.pid if media is not None else None

    def refresh_state(self, force: bool = False) -> MediaState | None:
        sig = self.store.signature()
        if force or sig != self._last_sig:
            self._last_sig = sig
            self.state = self.store.read()
            if self.store.last_error:
                logger.warning("状态文件读取失败：%s", self.store.last_error)
            # 定位双窗口/换目标时“旧弹幕不清”的问题，先留一行现场：状态变了就打。
            key = stream_key(getattr(self.state, "url", "")) if self.state else ""
            logger.info("状态变化：status=%r key=%r 已加载=%s loaded_key=%r",
                        getattr(self.state, "status", None), key,
                        self._last_danmakus is not None, self._loaded_url_key)
            # 投屏开始/换集：切到投屏目标；各目标的弹幕状态在会话表里互不覆盖
            if self.state is not None and self.state.is_playing:
                target = self.cast_target()
                if target and target != self._target:
                    self.bind_target(target)
            self._notify("on_state", self.state)
        return self.state

    def suggested_title(self) -> str:
        return self.state.usable_title() if self.state else ""

    def search_url(self) -> str:
        return search_url(self.suggested_title())

    # ---- 剪贴板 --------------------------------------------------------
    def set_clipboard_reader(self, reader: Callable[[], str]) -> None:
        self._clipboard_reader = reader
        self._clipboard.reader = reader

    def poll_clipboard(self) -> str | None:
        if not self.config.clipboard:
            return None
        return self._clipboard.poll_once()

    def _on_clipboard_target(self, target: str) -> None:
        logger.info("剪贴板发现 B 站链接：%s", target)
        self._notify("on_clipboard_target", target)

    # ---- 预览 / 加载 ---------------------------------------------------
    PREVIEW_TTL = 600.0

    def preview(self, text: str, use_cache: bool = True) -> Preview:
        text = (text or "").strip()
        if not text:
            raise HelperError("先粘贴 B 站链接或 BV/av 号")
        cached = self._cached_preview(text) if use_cache else None
        if cached is not None:
            logger.info("预览命中缓存：%s", text)
            return cached
        try:
            result = self.resolver.resolve(text)
        except ResolveError as e:
            raise HelperError(str(e)) from None
        if result.kind == "live_error":
            raise HelperError(result.error or "直播不支持")
        if result.cid is None and not result.episodes:
            raise HelperError("没有找到可用的 cid")
        self.refresh_state()
        preview = Preview(target=text, result=result,
                          suggested_title=self.suggested_title())
        self._preview_cache[text] = (preview, time.time())
        if len(self._preview_cache) > 10:
            oldest = min(self._preview_cache,
                         key=lambda k: self._preview_cache[k][1])
            self._preview_cache.pop(oldest, None)
        return preview

    def _cached_preview(self, target: str):
        item = self._preview_cache.get(target)
        if not item:
            return None
        preview, ts = item
        if time.time() - ts > self.PREVIEW_TTL:
            self._preview_cache.pop(target, None)
            return None
        return preview

    # ---- 站内搜索 ------------------------------------------------------
    SEARCH_TTL = 600.0

    def _cached_hits(self, keyword: str):
        item = self._search_cache.get(keyword)
        if not item:
            return None
        hits, ts = item
        if time.time() - ts > self.SEARCH_TTL:
            self._search_cache.pop(keyword, None)
            return None
        return list(hits)

    def search(self, keyword: str, use_cache: bool = True) -> list[SearchHit]:
        """站内搜索；``use_cache=False`` 用于用户手动点搜索（必须真的刷新）。"""
        keyword = (keyword or "").strip()
        if not keyword:
            raise HelperError("先输入要搜的片名")
        cached = self._cached_hits(keyword) if use_cache else None
        if cached is not None:
            logger.info("搜索命中缓存：%s（%d 个结果）", keyword, len(cached))
            return cached
        try:
            hits = self.searcher(keyword)
        except SearchError as e:
            raise HelperError("搜索失败：%s" % e) from None
        if not hits:
            raise HelperError("没搜到「%s」，换个关键词试试" % keyword)
        self._search_cache[keyword] = (list(hits), time.time())
        if len(self._search_cache) > 20:
            oldest = min(self._search_cache,
                         key=lambda k: self._search_cache[k][1])
            self._search_cache.pop(oldest, None)
        return hits

    def submit_search(self, keyword: str, use_cache: bool = True) -> None:
        self._spawn(self._search_job, keyword, use_cache)

    def _search_job(self, keyword: str, use_cache: bool = True) -> None:
        try:
            hits = self.search(keyword, use_cache=use_cache)
        except Exception as e:
            self._notify("on_error", str(e))
            return
        self._notify("on_search", hits)

    def submit_preview(self, text: str) -> None:
        self._spawn(self._preview_job, text)

    def _preview_job(self, text: str) -> None:
        try:
            preview = self.preview(text)
        except Exception as e:
            self._notify("on_error", str(e))
            return
        self._notify("on_preview", preview)

    def submit_load(self, preview: Preview, episode=None,
                    force_refresh: bool = False) -> None:
        self._spawn(self._load_job, preview, episode, force_refresh)

    def submit_load_match(self, key: str) -> None:
        self._spawn(self._load_match_job, key)

    def submit_load_auto(self, entry: dict) -> None:
        self._spawn(self._load_auto_job, entry)

    def _load_job(self, preview: Preview, episode, force_refresh: bool = False) -> None:
        try:
            result = self.load(preview, episode, force_refresh)
        except Exception as e:
            self._notify("on_error", str(e))
            return
        self._notify("on_result", result)

    def load_match(self, key: str) -> LoadResult:
        """用“上次匹配”直接加载：先按 target 解析，再按 cid 选回同一集。"""
        entry = (self.config.matches or {}).get(str(key))
        if not isinstance(entry, dict) or not entry.get("target"):
            raise HelperError("这条匹配记录已失效，请重新搜索")
        preview = self.preview(str(entry["target"]))
        episode = None
        if preview.result.cid is None and preview.result.episodes:
            cid = int(entry.get("cid") or 0)
            episode = next((e for e in preview.result.episodes if e.cid == cid), None)
            if episode is None:
                index = int(entry.get("episode") or 0)
                episode = next((e for e in preview.result.episodes
                                if e.index == index), None)
            if episode is None:
                raise HelperError("匹配记录对不上这一集，请重新搜索")
        return self.load(preview, episode)

    def _load_match_job(self, key: str) -> None:
        try:
            result = self.load_match(key)
        except Exception as e:
            self._notify("on_error", str(e))
            return
        self._notify("on_result", result)

    def load_auto(self, entry: dict) -> LoadResult:
        """自动匹配：精确地址走 load_match，同剧新集直接用存的 cid。"""
        if entry.get("mode") == "match":
            return self.load_match(entry.get("key") or "")
        cid = int(entry.get("cid") or 0)
        if not cid:
            raise HelperError("自动匹配没有找到这一集的 cid")
        index = int(entry.get("episode") or 0)
        ep = Episode(index=index, title=str(entry.get("episode_title") or ""),
                     cid=cid)
        res = ResolveResult(
            kind=str(entry.get("kind") or "pgc"),
            title=str(entry.get("title") or "bilibili"),
            cid=cid, episodes=[ep], source_url=str(entry.get("target") or ""))
        return self.load(Preview(str(entry.get("target") or ""), res), ep)

    def _load_auto_job(self, entry: dict) -> None:
        try:
            result = self.load_auto(entry)
        except Exception as e:
            self._notify("on_error", str(e))
            return
        self._notify("on_result", result)

    @property
    def has_loaded(self) -> bool:
        return self._last_danmakus is not None

    def forget_loaded(self) -> None:
        self._last_danmakus = None
        self._last_title = ""
        self._last_cid = None
        self._closed = False
        self._sync_offset = 0.0
        self._loaded_url_key = ""

    # ---- 多播放器会话 --------------------------------------------------
    @property
    def target(self) -> str:
        """当前绑定的播放器：``cast:<路径>`` / ``local:<pid>`` / 空串。"""
        return self._target

    @property
    def loaded_title(self) -> str:
        return self._last_title

    @property
    def loaded_count(self) -> int:
        return len(self._last_danmakus or [])

    def _snapshot_session(self) -> dict:
        return {"danmakus": self._last_danmakus, "title": self._last_title,
                "cid": self._last_cid, "closed": self._closed,
                "offset": self._sync_offset, "loaded_key": self._loaded_url_key,
                "target": self._last_target}

    def _apply_session(self, data: dict) -> None:
        self._last_danmakus = data.get("danmakus")
        self._last_title = data.get("title", "")
        self._last_cid = data.get("cid")
        self._closed = bool(data.get("closed"))
        self._sync_offset = float(data.get("offset") or 0.0)
        self._loaded_url_key = data.get("loaded_key", "")
        self._last_target = data.get("target", "")

    def bind_target(self, key: str) -> bool:
        """切换“当前播放器”：旧目标的弹幕状态进会话表，新目标的取出来。"""
        key = key or ""
        if key == self._target:
            return False
        old = self._target
        if old:
            self._sessions[old] = self._snapshot_session()
        # 同一个 PotPlayer 进程换源（投屏换集）或换文件（本地播放列表切集）：
        # 共用的 ASS 和快照必须清掉，否则上一集的弹幕继续飘在这一集画面上。
        cast_switch = old.startswith("cast:") and key.startswith("cast:")
        same_local_pid = bool(local_pid_of(old)) and local_pid_of(old) == local_pid_of(key)
        shared_switch = cast_switch or same_local_pid
        if shared_switch:
            # ASS/快照刚被清空，旧会话已失效；新键若留着更早的会话也会冒充“已加载”，
            # 挡住自动搜索。来回切集（13→14→13）必须回到“未加载”。
            self._sessions.pop(old, None)
            self._sessions.pop(key, None)
        self._target = key
        if key.startswith("cast:"):
            self._cleanup_stale_cast_snapshot(key)
        self._apply_session(self._sessions.setdefault(key, {}))
        if shared_switch:
            self._blank_shared_ass()
        logger.info("切换播放器目标：%r（该目标已加载=%s）", key, self.has_loaded)
        self._notify("on_target", key)
        return True

    def drop_target(self, key: str) -> None:
        """播放器关了：会话作废；投屏缓存自动清，本地文件留着手动清。"""
        if not key:
            return
        self._sessions.pop(key, None)
        if key != self._target:
            return
        self._target = ""
        self._apply_session({})
        if key.startswith("cast:"):
            self._cleanup_cast_cache()
        self._notify("on_target", "")

    def _cleanup_cast_cache(self) -> None:
        """投屏快照/共用字幕自动清理；本地缓存只手动清。"""
        try:
            os.unlink(self.config.last_snapshot_path)
        except OSError:
            pass
        try:
            write_ass(self.config.ass_path, empty_ass())
        except OSError:
            logger.warning("清理投屏字幕失败", exc_info=True)

    def _cleanup_stale_cast_snapshot(self, target: str) -> None:
        """投屏快照只保留与当前投屏目标一致的一份，其余自动清掉。"""
        path = self.config.last_snapshot_path
        if not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict) and data.get("target_key") == target:
            return
        try:
            os.unlink(path)
        except OSError:
            pass

    def reassert_loaded_ass(self) -> bool:
        """切回某个播放器时把它的 ASS 再投一遍，避免那边字幕丢了/没挂上。"""
        if self._last_danmakus is None:
            return False
        ass_path = self._ass_path()
        if not os.path.isfile(ass_path):
            return False
        try:
            return bool(self._reload(ass_path))
        except Exception:
            logger.exception("重新投递 ASS 失败")
            return False

    def _snapshot_path(self) -> str:
        """快照按目标分文件：投屏单文件（自动清），本地放 local/ 下按 pid（手动清）。"""
        pid = self._local_pid()
        if pid:
            return os.path.join(self.config.local_dir,
                                "snapshot-local-%s.json" % pid)
        return self.config.last_snapshot_path

    def _reload_retry(self, ass_path: str) -> bool:
        """PotPlayer 正在切换/关窗时第一次投可能失败，隔 1 秒再试，最多 5 次。"""
        if self.config.reload_mode != "drop":
            return False        # 不自动重载就没有“窗口未就绪”可等，别白睡 4 秒
        attempts, delay = RELOAD_RETRY_ATTEMPTS, RELOAD_RETRY_DELAY
        for i in range(attempts):
            if self._reload(ass_path):
                return True
            if i + 1 < attempts:
                time.sleep(delay)
        logger.warning("连续 %d 次投递 ASS 失败：%s", attempts, ass_path)
        return False

    def _blank_shared_ass(self) -> None:
        """投屏换集：清空共用 ASS、删快照，别让上一集弹幕挂在当前画面上。

        换集瞬间新 PotPlayer 窗口可能还没就绪，单次投递会报“找不到窗口”；
        用 `_reload_retry` 等窗口起来（1 s × 5）。
        """
        try:
            ass_path = self._ass_path()
            write_ass(ass_path, empty_ass())
            self._reload_retry(ass_path)
        except OSError:
            logger.warning("换集时清空 ASS 失败", exc_info=True)
        try:
            os.unlink(self._snapshot_path())
        except OSError:
            pass

    def cast_target(self) -> str:
        """投屏目标键；没在投屏时返回空串。"""
        if not self.is_playing:
            return ""
        key = stream_key(getattr(self.state, "url", "") or "")
        return ("cast:" + key) if key else ""

    def local_targets(self) -> list[tuple[str, object]]:
        """所有本地 PotPlayer 窗口（排除投屏那个 pid），1.5 秒缓存。"""
        now = time.time()
        if now - self._locals_ts < 1.5:
            return self._locals_cache
        self._locals_ts = now
        cast_pid = getattr(self.state, "pid", None) if self.is_playing else None
        try:
            windows = self._player_windows()
        except Exception:
            logger.exception("枚举 PotPlayer 窗口失败")
            self._locals_cache = []
            return self._locals_cache
        out: list[tuple[str, object]] = []
        for pid, hwnd, title in windows or []:
            if cast_pid and int(pid) == int(cast_pid):
                continue
            try:
                media = local_media.parse_window_title(pid, hwnd, title)
            except (TypeError, ValueError):
                continue
            if media is not None:
                out.append((media.key, media))
        self._locals_cache = out
        return out

    def _collect_cached(self, cid: int, part, force_refresh: bool = False):
        """拉弹幕：优先 24h 缓存；网络失败时回退过期缓存（断网也能出弹幕）。

        返回 ``(collected, from_cache, cache_age)``。
        """
        cache_dir = self.config.runtime_dir
        if not force_refresh:
            hit = dmcache.read(cache_dir, cid, part)
            if hit is not None:
                got, saved_at = hit
                logger.info("弹幕缓存命中：cid=%s part=%s %d 条（%s）",
                            cid, part, len(got.danmakus),
                            dmcache.age_note(saved_at))
                return got, True, saved_at
        try:
            collected = self.collector(cid, self.http)
        except (DanmakuError, ResolveError) as e:
            # 真实断网抛的是 ResolveError（core/resolver.py），只捕 DanmakuError
            # 会让 30 天回退永远走不到。
            hit = dmcache.read(cache_dir, cid, part, ttl=dmcache.STALE_TTL)
            if hit is not None:
                got, saved_at = hit
                logger.warning("拉取失败（%s），回退过期缓存：cid=%s（%s）",
                               e, cid, dmcache.age_note(saved_at))
                return got, True, saved_at
            raise
        degraded = bool(getattr(collected, "seg_degraded", False))
        if degraded:
            # 降级结果不进 24h 缓存：seg 失败/坏段属于“这次网络不好”的现场，
            # 固化进缓存会让后面 24 小时都只能用残缺数据。
            logger.warning("seg 降级（失败 %d 段、坏段 %d 段），本次不写缓存；"
                           "首个原因：%s", collected.seg_failed, collected.seg_bad,
                           (collected.seg_errors or [""])[0])
        elif collected.danmakus:
            try:
                path = dmcache.write(cache_dir, cid, part, collected)
                logger.info("弹幕已写入缓存：%s", path)
            except OSError as e:
                logger.warning("写弹幕缓存失败（不影响本次加载）：%s", e)
        return collected, False, 0.0

    def load(self, preview: Preview, episode=None,
             force_refresh: bool = False) -> LoadResult:
        res = preview.result
        if episode is None and res.cid is None:
            if len(res.episodes) == 1:
                episode = res.episodes[0]
            elif res.episodes:
                raise HelperError("这个视频有 %d 集，请先选一集" % len(res.episodes))
        cid = episode.cid if episode is not None else res.cid
        if not cid:
            raise HelperError("没有找到这一集的 cid")

        title = res.title.strip() or "bilibili"
        if episode is not None and episode.title:
            if res.kind == "ugc" and len(res.episodes) > 1:
                title = "%s P%d %s" % (title, episode.index, episode.title)
            else:
                title = "%s %s" % (title, episode.title)
        elif res.kind == "ugc" and res.page > 1:
            title = "%s P%d" % (title, res.page)

        part = (getattr(episode, "index", 0) or getattr(res, "page", 0)
                or None)
        try:
            collected, from_cache, cache_age = self._collect_cached(
                cid, part, force_refresh)
        except (DanmakuError, ResolveError) as e:
            raise HelperError("拉取弹幕失败：%s" % e) from None

        self._last_danmakus = collected.danmakus
        self._last_title = title
        self._last_cid = cid
        self._closed = False
        self._sync_offset = self.sync_offset_for(cid)
        body, events, dropped = self._render_body(collected.danmakus, title)
        self._loaded_url_key = stream_key(
            getattr(self.state, "url", "") if self.state else "")
        self._last_target = preview.target

        ass_path = self._ass_path()
        try:
            write_ass(ass_path, body)
        except OSError as e:
            raise HelperError("写 ASS 失败：%s" % e) from None
        reloaded = self._reload_retry(ass_path)
        if self.config.reload_mode == "off":
            note = "已写入 %s（reload_mode=off，没有请求重载）" % ass_path
        elif reloaded:
            note = "已写入 %s；已通知 PotPlayer 重读字幕（WM_DROPFILES）" % ass_path
        else:
            note = ("已写入 %s；自动重载失败（PotPlayer 未运行/窗口不可用），"
                    "请重开视频或按 Ctrl+Alt+Y" % ass_path)
        if from_cache:
            note += "；弹幕来自本地缓存（%s）" % dmcache.age_note(cache_age)
        if getattr(collected, "seg_degraded", False):
            note += "；seg 有 %d 段失败、%d 段坏数据，已用剩余部分" % (
                collected.seg_failed, collected.seg_bad)
        if self._sync_offset:
            note += "；时间轴 %+.1fs" % self._sync_offset
        note += "；过滤：%s" % self.filter_summary(cid)
        warning = ""
        if collected.danmakus:
            self._save_snapshot(preview, episode, title, cid, collected, events)
            self._record_series(preview)
            self._record_match(preview, episode, title, cid)
            logger.info("加载成功：%s cid=%s %d 条 -> %d 条 %s",
                        title, cid, collected.xml_count + collected.seg_count,
                        events, ass_path)
        else:
            warning = "这个视频没有弹幕（或接口没返回数据）"
            logger.warning("加载无弹幕：%s cid=%s", title, cid)

        # seg 段状态随 LoadResult 一起回传：缓存命中的 Collected 只恢复
        # xml_count / seg_count（core/dmcache.py），失败/坏段计数用 getattr 兜底 0。
        seg_failed = int(getattr(collected, "seg_failed", 0) or 0)
        seg_bad = int(getattr(collected, "seg_bad", 0) or 0)
        return LoadResult(ok=bool(collected.danmakus), target=preview.target,
                          title=title, cid=cid, kind=res.kind,
                          xml_count=collected.xml_count, seg_count=collected.seg_count,
                          total=len(collected.danmakus), events=events,
                          ass_path=ass_path, note=note, warning=warning,
                          reloaded=reloaded, filtered=dropped,
                          cached=from_cache, cache_age=cache_age,
                          seg_failed=seg_failed, seg_bad=seg_bad,
                          seg_degraded=bool(seg_failed or seg_bad))

    # ---- 时间轴微调 ----------------------------------------------------
    def _local_pid(self) -> str:
        return local_pid_of(self._target)

    def _ass_path(self) -> str:
        """当前目标的 ASS：投屏用固定文件，本地放 runtime/local/ 下按 pid 分文件。"""
        pid = self._local_pid()
        if pid:
            return os.path.join(self.config.local_dir, "macast-local-%s.ass" % pid)
        return self.config.ass_path

    # ---- 导出 / 打开目录（0.7.2） ---------------------------------------
    def ass_dir(self) -> str:
        """当前 ASS 所在目录；没有可导出的内容时抛 HelperError。"""
        if self._last_danmakus is None:
            raise HelperError("还没加载过弹幕，没有可导出的 ASS")
        path = self._ass_path()
        if not os.path.isfile(path):
            raise HelperError("ASS 文件不存在，请先重新加载一次弹幕")
        folder = os.path.dirname(os.path.abspath(path))
        if not folder or not os.path.isdir(folder):
            raise HelperError("ASS 所在目录不存在：%s" % folder)
        return folder

    def export_ass(self, dest: str) -> str:
        """把当前 ASS 复制到 dest 目录，返回目标文件路径（同名覆盖）。"""
        if self._last_danmakus is None:
            raise HelperError("还没加载过弹幕，没有可导出的 ASS")
        source = self._ass_path()
        if not os.path.isfile(source):
            raise HelperError("ASS 文件不存在，请先重新加载一次弹幕")
        folder = str(dest or "").strip()
        if not folder:
            raise HelperError("先选一个导出目录")
        folder = os.path.abspath(folder)
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            raise HelperError("导出目录不可用：%s" % e) from None
        target = os.path.join(folder, safe_filename(self._last_title) + ".ass")
        try:
            shutil.copyfile(source, target)
        except OSError as e:
            raise HelperError("导出 ASS 失败：%s" % e) from None
        logger.info("已导出 ASS：%s -> %s", source, target)
        self._notify("on_status", "已导出 ASS：%s" % target)
        return target

    def open_ass_dir(self) -> str:
        """用系统文件管理器打开 ASS 目录，返回该目录。"""
        folder = self.ass_dir()
        try:
            if os.name == "nt":
                os.startfile(folder)                    # noqa: S606
            else:
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([opener, folder], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except (OSError, AttributeError, ValueError) as e:
            raise HelperError("打开目录失败：%s" % e) from None
        return folder

    def _render_body(self, danmakus, title: str) -> tuple[str, int, int]:
        """按当前过滤规则 + 单条/用户屏蔽 + 时间轴偏移生成 ASS。"""
        self.refresh_state()
        stats: dict = {}
        kept, dropped = apply_filter(danmakus, self._filter_rules, stats=stats)
        if stats.get("merged"):
            logger.debug("相似合并掉 %d 条", stats["merged"])
        dmids, users = (self.blocked_for(self._last_cid)
                        if self._last_cid is not None else (set(), set()))
        if dmids or users:
            def blocked(item) -> bool:
                dmid = getattr(item, "dmid", "") or ""
                user = getattr(item, "user", "") or ""
                return bool((dmid and dmid in dmids) or (user and user in users))
            before = len(kept)
            kept = [d for d in kept if not blocked(d)]
            dropped += before - len(kept)
        # DLNA 起播点只适用于投屏播放器；本地文件从头播，若沿用残留的投屏 start，
        # 整集弹幕会被前移出时间轴（表现为“合并 N 条 → 显示 0 条”）。
        start = (float(self.state.start)
                 if self.state and not self._local_pid() else 0.0)
        try:
            body = build_ass(kept, AssOptions(
                width=self.config.width, height=self.config.height,
                font_scale=self.config.font_scale, speed=self.config.speed,
                opacity=self.config.opacity, font_name=self.config.font_name,
                start=start, offset=self._sync_offset, title=title,
                max_on_screen=self.config.max_on_screen or 0,
                bottom_reserve=self.config.bottom_reserve,
                line_height=self.config.line_height,
                max_lanes=self.config.max_lanes))
        except ValueError as e:
            raise HelperError("生成 ASS 参数错误：%s" % e) from None
        events = sum(1 for line in body.splitlines() if line.startswith("Dialogue: "))
        return body, events, dropped

    def set_sync_offset(self, seconds: float) -> float:
        """设置当前视频的弹幕时间轴偏移（正=延后），立刻重写 ASS 并请求重载。"""
        if self._last_danmakus is None or self._last_cid is None:
            raise HelperError("先加载一次弹幕，再调时间轴")
        try:
            value = float(seconds)
        except (TypeError, ValueError):
            raise HelperError("偏移要填数字（秒）") from None
        if value != value or not (-SYNC_OFFSET_LIMIT <= value <= SYNC_OFFSET_LIMIT):
            raise HelperError("偏移需在 ±%d 秒以内" % int(SYNC_OFFSET_LIMIT))
        self._sync_offset = value
        self.config.sync_offsets = dict(self.config.sync_offsets or {})
        self.config.sync_offsets[str(self._last_cid)] = value
        try:
            self.config.save()
        except OSError:
            logger.exception("保存时间轴偏移失败")
        body, events, dropped = self._render_body(self._last_danmakus, self._last_title)
        ass_path = self._ass_path()
        try:
            write_ass(ass_path, body)
        except OSError as e:
            raise HelperError("写 ASS 失败：%s" % e) from None
        reloaded = self._reload(ass_path)
        note = "时间轴 %+.1fs：显示 %d 条（过滤 %d）%s" % (
            value, events, dropped,
            "；已通知 PotPlayer 重读字幕" if reloaded
            else "；没有重载（窗口不可用或 reload_mode=off）")
        logger.info(note)
        self._notify("on_status", note)
        return value

    # ---- 弹幕过滤 ------------------------------------------------------
    @property
    def filter_rules(self) -> FilterRules:
        return self._filter_rules

    def set_filters(self, keywords=(), regexes=(), min_len=0, max_len=0,
                    hide_top=False, hide_bottom=False, hide_scroll=False,
                    hide_color=False, block_emoji=False,
                    dedupe_window=0, max_on_screen=0,
                    merge_similar=False,
                    merge_window=DEFAULT_MERGE_WINDOW) -> tuple[int, int]:
        """校验并保存过滤规则；已加载过弹幕就立刻重算并重投。

        返回 (显示条数, 过滤条数)；还没加载过弹幕时返回 (0, 0)。
        """
        try:
            rules = compile_rules(keywords, regexes, min_len, max_len,
                                  hide_top, hide_bottom, hide_scroll, hide_color,
                                  block_emoji, dedupe_window,
                                  merge_similar=merge_similar,
                                  merge_window=merge_window)
        except ValueError as e:
            raise HelperError(str(e)) from None
        self._filter_rules = rules
        self.config.filter_keywords = list(rules.keywords)
        self.config.filter_regex = list(clean_lines(regexes))
        self.config.filter_min_len = rules.min_len
        self.config.filter_max_len = rules.max_len
        self.config.filter_hide_top = rules.hide_top
        self.config.filter_hide_bottom = rules.hide_bottom
        self.config.filter_hide_scroll = rules.hide_scroll
        self.config.filter_hide_color = rules.hide_color
        self.config.filter_block_emoji = rules.block_emoji
        self.config.filter_dedupe_window = rules.dedupe_window
        self.config.filter_merge_similar = rules.merge_similar
        self.config.filter_merge_window = rules.merge_window
        try:
            cap = int(max_on_screen or 0)
        except (TypeError, ValueError):
            raise HelperError("同屏上限要填整数") from None
        self.config.max_on_screen = max(0, min(500, cap))
        try:
            self.config.save()
        except OSError:
            logger.exception("保存过滤规则失败")
        if self._last_danmakus is None:
            self._notify("on_status", "过滤规则已保存，加载弹幕时生效")
            return 0, 0
        body, events, dropped = self._render_body(self._last_danmakus,
                                                  self._last_title)
        ass_path = self._ass_path()
        try:
            write_ass(ass_path, body)
        except OSError as e:
            raise HelperError("写 ASS 失败：%s" % e) from None
        reloaded = self._reload(ass_path)
        note = "过滤已应用：显示 %d 条，屏蔽 %d 条；%s%s" % (
            events, dropped, self.filter_summary(),
            "；已通知 PotPlayer 重读字幕" if reloaded else "；没有重载（窗口不可用）")
        logger.info(note)
        self._notify("on_status", note)
        return events, dropped

    # ---- 重启恢复 ------------------------------------------------------
    def _save_snapshot(self, preview: Preview, episode, title: str, cid: int,
                       collected: Collected, events: int) -> None:
        """把原始弹幕存一份单文件快照，重启后可直接恢复为“已加载”。

        快照按“当前目标”记账：投屏和本地两个播放器不能互相恢复对方那部。
        """
        key = self._target
        if not key:
            return
        rows = [[d.time, d.mode, d.size, d.color, d.text, d.dmid, d.user]
                for d in collected.danmakus]
        data = {
            "version": 2,
            "target_key": key,
            "url_key": key,
            "title": title,
            "cid": int(cid),
            "target": preview.target,
            "episode": int(getattr(episode, "index", 0) or 0),
            "ts": time.time(),
            "events": int(events),
            "xml_count": collected.xml_count,
            "seg_count": collected.seg_count,
            "danmakus": rows,
        }
        try:
            atomic_write_text(
                self._snapshot_path(),
                json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
        except OSError:
            logger.exception("保存弹幕快照失败")

    def restore_last(self):
        """若当前播放地址与快照一致且 ASS 还在，恢复成已加载状态。"""
        if self._last_danmakus is not None:
            return None
        self.refresh_state()
        key = self._target
        path = self._snapshot_path()
        if not key or not os.path.isfile(path) or not os.path.isfile(self._ass_path()):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            logger.warning("弹幕快照读取失败：%s", path, exc_info=True)
            return None
        if not isinstance(data, dict) or data.get("target_key") != key:
            return None
        items = []
        for row in data.get("danmakus") or []:
            try:
                items.append(Danmaku(float(row[0]), int(row[1]), int(row[2]),
                                     int(row[3]), str(row[4]), str(row[5]),
                                     str(row[6])))
            except (TypeError, ValueError, IndexError):
                continue
        if not items:
            return None
        cid = int(data.get("cid") or 0) or None
        self._last_danmakus = items
        self._last_title = str(data.get("title") or "")
        self._last_cid = cid
        self._closed = False
        self._sync_offset = self.sync_offset_for(cid) if cid else 0.0
        self._loaded_url_key = key
        events = int(data.get("events") or len(items))
        try:
            # 按当前设置重渲染：改过字号/速度后重启，恢复的弹幕也用新参数
            body, events, _dropped = self._render_body(items, self._last_title)
            write_ass(self._ass_path(), body)
            self._reload(self._ass_path())
        except (HelperError, OSError):
            logger.warning("恢复后按当前设置重写 ASS 失败", exc_info=True)
        logger.info("从快照恢复已加载：%s（%d 条）", self._last_title, len(items))
        return {
            "title": self._last_title,
            "cid": cid,
            "target": str(data.get("target") or ""),
            "events": events,
            "total": len(items),
        }

    # ---- 上次匹配 ------------------------------------------------------
    def _record_match(self, preview: Preview, episode, title: str, cid: int) -> None:
        """把“当前播放地址 → 这次加载的 B 站视频”记下来，下次直接复用。"""
        if self._local_pid():
            return          # 本地文件没有投屏地址，别把匹配记到残留的投屏键上
        url = getattr(self.state, "url", "") if self.state else ""
        key = stream_key(url)
        if not key or key == "/":
            return
        matches = dict(self.config.matches or {})
        matches[key] = {
            "title": title[:200],
            "cid": int(cid),
            "target": preview.target[:1024],
            "episode": int(getattr(episode, "index", 0) or 0),
            "ts": time.time(),
        }
        if len(matches) > 100:
            keep = sorted(matches.items(), key=lambda item: item[1].get("ts", 0),
                          reverse=True)[:100]
            matches = dict(keep)
        self.config.matches = matches
        try:
            self.config.save()
        except OSError:
            logger.exception("保存匹配记录失败")

    def _record_series(self, preview: Preview) -> None:
        """多集结果按目录收一份集号→cid，换集时不用重新搜。"""
        if self._local_pid():
            return          # 本地文件同上：没有投屏地址可记
        url = getattr(self.state, "url", "") if self.state else ""
        series_key = os.path.dirname(stream_key(url))
        episodes = preview.result.episodes
        if not series_key or series_key == "/" or len(episodes) <= 1:
            return
        rows = [[int(e.index), int(e.cid), (e.title or "")[:200]]
                for e in episodes if e.cid]
        if not rows:
            return
        series = dict(self.config.series or {})
        series[series_key] = {
            "title": preview.result.title[:200],
            "target": preview.target[:1024],
            "kind": preview.result.kind,
            "episodes": rows[:500],
            "ts": time.time(),
        }
        if len(series) > 50:
            keep = sorted(series.items(), key=lambda item: item[1].get("ts", 0),
                          reverse=True)[:50]
            series = dict(keep)
        self.config.series = series
        try:
            self.config.save()
        except OSError:
            logger.exception("保存剧集匹配失败")

    @staticmethod
    def _episode_number(path: str) -> int:
        name = os.path.basename(path)
        match = re.search(r"(\d{1,4})(?=\.[A-Za-z0-9]{1,8}$)", name)
        if not match:
            match = re.search(r"(\d{1,4})$", name)
        if not match:
            return 0
        number = int(match.group(1))
        return number if episode_number_ok(number) else 0

    def auto_match_for_url(self, url: str):
        """先找精确地址；没有就按同目录 + 集号找整剧记录。"""
        exact = self.match_for_url(url)
        if exact:
            result = dict(exact)
            result["mode"] = "match"
            return result
        key = stream_key(url)
        series_key = os.path.dirname(key)
        series = (self.config.series or {}).get(series_key)
        if not key or series_key in ("", "/") or not isinstance(series, dict):
            return None
        number = self._episode_number(key)
        if not number:
            return None
        for row in series.get("episodes") or []:
            try:
                index, cid = int(row[0]), int(row[1])
            except (TypeError, ValueError, IndexError):
                continue
            if index == number and cid:
                return {
                    "mode": "series",
                    "key": series_key,
                    "series_key": series_key,
                    "title": str(series.get("title") or ""),
                    "cid": cid,
                    "episode": number,
                    "episode_title": str(row[2] if len(row) > 2 else ""),
                    "target": str(series.get("target") or ""),
                    "kind": str(series.get("kind") or ""),
                }
        return None

    def auto_match_for_state(self, state):
        return self.auto_match_for_url(getattr(state, "url", "")) if state else None

    HINT_TTL = 3600.0

    def hint_for_url(self, url: str) -> str:
        """目录拼音 → 搜索建议里的中文名（只给提示，不加载、不绑定）。

        没有历史记录时用来把搜索框填好，省得用户自己敲片名。
        失败返回空串（不打扰用户）；结果按词缓存 1 小时。
        """
        term = pinyin_term(stream_key(url))
        if not term:
            return ""
        now = time.time()
        cached = self._hint_cache.get(term)
        if cached and now - cached[1] < self.HINT_TTL:
            return cached[0]
        with self._hint_lock:
            cached = self._hint_cache.get(term)   # 另一个线程可能刚填好
            if cached:
                return cached[0]
            try:
                titles = self.suggester(term)
            except Exception as e:  # noqa: BLE001 - 提示失败不该影响播放
                logger.info("拼音提示失败：%s", e)
                return ""
            title = ""
            for item in titles or []:
                text = str(item or "").strip()
                if text and (not title or len(text) < len(title)):
                    title = text
            self._hint_cache[term] = (title, time.time())
        logger.info("拼音提示：%s -> %s", term, title or "（无）")
        return title

    def resolve_keyword(self, url: str, title: str = "") -> tuple[str, int]:
        """自动搜索用的关键词与集号：macast 标题去集号优先，其次目录拼音。"""
        path = stream_key(url)
        number = self._episode_number(path) or title_episode(title)
        keyword = clean_search_title(title)
        if keyword:
            return keyword, number
        hint = self.hint_for_url(url)
        return (clean_search_title(hint) if hint else ""), number

    def match_for_url(self, url: str):
        key = stream_key(url)
        entry = (self.config.matches or {}).get(key)
        if not isinstance(entry, dict):
            return None
        result = dict(entry)
        result["key"] = key
        return result

    def match_for_state(self, state):
        return self.match_for_url(getattr(state, "url", "")) if state else None

    # ---- 单条 / 用户屏蔽 ------------------------------------------------
    def filter_summary(self, cid=None) -> str:
        """当前生效的过滤条件，一句话给状态栏/面板显示。"""
        cfg = self.config
        parts: list[str] = []
        try:
            cap = int(cfg.max_on_screen or 0)
        except (TypeError, ValueError):
            cap = 0
        if cap:
            parts.append("密度 %d 条" % cap)
        modes = [label for attr, label in (
            ("filter_hide_top", "顶部"), ("filter_hide_bottom", "底部"),
            ("filter_hide_scroll", "滚动"), ("filter_hide_color", "彩色"))
            if getattr(cfg, attr, False)]
        if modes:
            parts.append("屏蔽" + "、".join(modes) + "弹幕")
        if getattr(cfg, "filter_block_emoji", False):
            parts.append("屏蔽 emoji")
        try:
            window = float(cfg.filter_dedupe_window or 0)
        except (TypeError, ValueError):
            window = 0.0
        if window:
            parts.append("%g 秒内去重" % window)
        if getattr(cfg, "filter_merge_similar", False):
            try:
                gap = float(cfg.filter_merge_window or DEFAULT_MERGE_WINDOW)
            except (TypeError, ValueError):
                gap = DEFAULT_MERGE_WINDOW
            parts.append("%g 秒内合并相似" % gap)
        lo = int(cfg.filter_min_len or 0)
        hi = int(cfg.filter_max_len or 0)
        if lo and hi:
            parts.append("字数 %d–%d" % (lo, hi))
        elif lo:
            parts.append("字数 ≥%d" % lo)
        elif hi:
            parts.append("字数 ≤%d" % hi)
        words = len(cfg.filter_keywords or ())
        patterns = len(cfg.filter_regex or ())
        if words:
            parts.append("屏蔽词 %d 条" % words)
        if patterns:
            parts.append("正则 %d 条" % patterns)
        target = self._last_cid if cid is None else cid
        dmids, users = (self.blocked_for(target) if target is not None
                        else (set(), set()))
        if dmids:
            parts.append("单条屏蔽 %d 条" % len(dmids))
        if users:
            parts.append("用户屏蔽 %d 个" % len(users))
        return "；".join(parts) if parts else "无过滤"

    def blocked_for(self, cid) -> tuple[set[str], set[str]]:
        """按 cid 取当前屏蔽名单：(dmid 集合, 用户哈希集合)。"""
        try:
            key = str(int(cid))
        except (TypeError, ValueError):
            return set(), set()
        entry = (self.config.blocks or {}).get(key) or {}
        if not isinstance(entry, dict):
            return set(), set()
        return set(entry.get("dmids") or ()), set(entry.get("users") or ())

    def _block_entry(self, cid, create: bool = False) -> dict:
        try:
            key = str(int(cid))
        except (TypeError, ValueError):
            raise HelperError("当前视频没有 cid，不能保存屏蔽名单") from None
        if not isinstance(self.config.blocks, dict):
            self.config.blocks = {}
        entry = self.config.blocks.get(key)
        if not isinstance(entry, dict):
            entry = {"dmids": [], "users": []}
            if not create:
                return entry
        for name in ("dmids", "users"):
            if not isinstance(entry.get(name), list):
                entry[name] = []
        if create:
            self.config.blocks[key] = entry
        return entry

    def _drop_empty_block(self, cid) -> None:
        try:
            key = str(int(cid))
        except (TypeError, ValueError):
            return
        entry = (self.config.blocks or {}).get(key)
        if isinstance(entry, dict) and not entry.get("dmids") and not entry.get("users"):
            self.config.blocks.pop(key, None)

    def _reapply_blocks(self, label: str) -> tuple[int, int]:
        try:
            self.config.save()
        except OSError:
            logger.exception("保存屏蔽名单失败")
        body, events, dropped = self._render_body(self._last_danmakus,
                                                  self._last_title)
        if self._closed:
            note = "%s（已保存；弹幕当前是关闭的，重新加载后生效）" % label
            logger.info(note)
            self._notify("on_status", note)
            return events, dropped
        ass_path = self._ass_path()
        try:
            write_ass(ass_path, body)
        except OSError as e:
            raise HelperError("写 ASS 失败：%s" % e) from None
        reloaded = self._reload(ass_path)
        note = "%s：显示 %d 条，屏蔽 %d 条；%s%s" % (
            label, events, dropped, self.filter_summary(),
            "；已通知 PotPlayer 重读字幕" if reloaded else "；没有重载（窗口不可用或 reload_mode=off）")
        logger.info(note)
        self._notify("on_status", note)
        return events, dropped

    def _require_loaded(self) -> None:
        if self._last_danmakus is None or self._last_cid is None:
            raise HelperError("先加载一次弹幕，再屏蔽")

    def block_danmaku(self, dmid) -> tuple[int, int]:
        """屏蔽一条指定 dmid 的弹幕（只对当前视频生效）。"""
        self._require_loaded()
        value = str(dmid or "").strip()
        if not value:
            raise HelperError("这条弹幕没有 dmid，不能单独屏蔽")
        entry = self._block_entry(self._last_cid, create=True)
        if value not in entry["dmids"]:
            entry["dmids"].append(value)
        return self._reapply_blocks("已屏蔽这一条")

    def unblock_danmaku(self, dmid) -> tuple[int, int]:
        self._require_loaded()
        value = str(dmid or "").strip()
        entry = self._block_entry(self._last_cid)
        if value in entry["dmids"]:
            entry["dmids"].remove(value)
        self._drop_empty_block(self._last_cid)
        return self._reapply_blocks("已取消屏蔽这一条")

    def block_user(self, user) -> tuple[int, int]:
        """屏蔽一个用户哈希在本视频里的全部弹幕。"""
        self._require_loaded()
        value = str(user or "").strip()
        if not value:
            raise HelperError("这条弹幕没有用户哈希，不能按用户屏蔽")
        entry = self._block_entry(self._last_cid, create=True)
        if value not in entry["users"]:
            entry["users"].append(value)
        # 同一用户的单条 dmid 屏蔽被用户级屏蔽覆盖，去掉避免“解除一条仍不出现”
        for item in self._last_danmakus or []:
            if (getattr(item, "user", "") or "") == value:
                dmid = getattr(item, "dmid", "") or ""
                if dmid in entry["dmids"]:
                    entry["dmids"].remove(dmid)
        return self._reapply_blocks("已屏蔽这个用户")

    def unblock_user(self, user) -> tuple[int, int]:
        self._require_loaded()
        value = str(user or "").strip()
        entry = self._block_entry(self._last_cid)
        if value in entry["users"]:
            entry["users"].remove(value)
        self._drop_empty_block(self._last_cid)
        return self._reapply_blocks("已取消屏蔽这个用户")

    def danmaku_snapshot(self) -> list[dict]:
        """当前缓存里的全部弹幕（含屏蔽状态），给“弹幕列表”窗口用。"""
        items = self._last_danmakus or []
        dmids, users = (self.blocked_for(self._last_cid)
                        if self._last_cid is not None else (set(), set()))
        rows = []
        for item in items:
            dmid = getattr(item, "dmid", "") or ""
            user = getattr(item, "user", "") or ""
            blocked = ""
            if dmid and dmid in dmids:
                blocked = "dmid"
            elif user and user in users:
                blocked = "user"
            rows.append({
                "time": float(getattr(item, "time", 0.0) or 0.0),
                "text": getattr(item, "text", "") or "",
                "user": user,
                "dmid": dmid,
                "blocked": blocked,
            })
        return rows

    # ---- 缓存清理 ------------------------------------------------------
    # ---- 缓存清理 ------------------------------------------------------
    @staticmethod
    def _norm(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    @staticmethod
    def _snapshot_title(path: str) -> str:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return str(data.get("title") or "")
        except (OSError, ValueError):
            pass
        return ""

    def cache_entries(self) -> list[dict]:
        """缓存清单：每个文件带类型/说明/大小/时间；当前字幕标记不可删。"""
        entries: list[dict] = []
        current = self._norm(self._ass_path())

        def add(path: str, kind: str, label: str) -> None:
            try:
                st = os.stat(path)
            except OSError:
                return
            if not os.path.isfile(path):
                return
            full = os.path.abspath(path)
            entries.append({
                "path": full, "size": st.st_size, "mtime": st.st_mtime,
                "kind": kind, "label": label,
                "protected": self._norm(full) == current,
            })

        add(self.config.ass_path, "cast", "投屏 · 共用字幕")
        cast_title = self._snapshot_title(self.config.last_snapshot_path)
        add(self.config.last_snapshot_path, "cast",
            "投屏 · 《%s》 · 弹幕快照" % cast_title if cast_title
            else "投屏 · 弹幕快照（重启恢复用）")
        local_dir = self.config.local_dir
        if os.path.isdir(local_dir):
            for name in sorted(os.listdir(local_dir)):
                path = os.path.join(local_dir, name)
                if name.startswith("macast-local-") and name.endswith(".ass"):
                    pid = name[len("macast-local-"):-4]
                    title = self._snapshot_title(os.path.join(
                        local_dir, "snapshot-local-%s.json" % pid))
                    add(path, "local", "本地 · %s · 字幕"
                        % (title or ("pid %s" % pid)))
                elif name.startswith("snapshot-local-") and name.endswith(".json"):
                    pid = name[len("snapshot-local-"):-5]
                    title = self._snapshot_title(path)
                    add(path, "local", "本地 · %s · 弹幕快照"
                        % (title or ("pid %s" % pid)))
        runtime = self.config.runtime_dir
        if os.path.isdir(runtime):
            for name in os.listdir(runtime):
                if name.startswith(("macast-local-", "snapshot-local-")):
                    add(os.path.join(runtime, name), "local",
                        "旧版本地缓存 · " + name)
        logs = self.config.logs_dir
        base = os.path.basename(self.config.log_path)
        if os.path.isdir(logs):
            for name in os.listdir(logs):
                if name.startswith(base + "."):      # 当前日志不删
                    add(os.path.join(logs, name), "log", "日志 · 轮转")
        legacy = os.path.join(self.config.setting_dir, "danmaku")
        if os.path.isdir(legacy):
            for name in os.listdir(legacy):
                if re.fullmatch(r"\d+\.ass", name):  # 只列旧版自己生成的
                    add(os.path.join(legacy, name), "legacy", "旧版归档")
        # 0.6.2 弹幕响应缓存（core/dmcache.py）：列出来、可删，不保护
        for item in dmcache.entries(runtime):
            add(item.get("path", ""), "dmcache",
                "弹幕缓存 · %s" % item.get("name", ""))
        order = {"cast": 0, "local": 1, "dmcache": 2, "log": 3, "legacy": 4}
        entries.sort(key=lambda e: (order.get(e["kind"], 9), -e["mtime"]))
        return entries

    def cache_files(self) -> list[tuple[str, int]]:
        """兼容旧接口：只返回可删除的文件（当前字幕除外）。"""
        return [(e["path"], e["size"]) for e in self.cache_entries()
                if not e["protected"]]

    def clear_selected(self, paths: list[str]) -> tuple[int, int]:
        """手动清理选中文件；当前字幕只清空不删。返回 (文件数, 释放字节)。"""
        entries = {self._norm(e["path"]): e for e in self.cache_entries()}
        selected = [entries[self._norm(p)] for p in paths
                    if self._norm(p) in entries]
        reset = any(e["protected"] or self._norm(e["path"])
                    == self._norm(self._snapshot_path()) for e in selected)
        if reset:
            try:
                self.close_danmaku()          # 清空当前字幕并删当前快照
            except Exception:
                logger.exception("清理前关闭弹幕失败")
        count = 0
        freed = 0
        for e in selected:
            if e["protected"]:
                continue                      # close_danmaku 已清空；文件保留
            for attempt in range(3):
                try:
                    os.unlink(e["path"])
                except FileNotFoundError:
                    count += 1
                    freed += e["size"]
                    break
                except OSError:
                    if attempt == 2:
                        logger.warning("清理失败：%s", e["path"], exc_info=True)
                    else:
                        time.sleep(0.15)
                else:
                    count += 1
                    freed += e["size"]
                    break
        if reset:
            self.forget_loaded()
        note = "已清理 %d 个文件，释放 %s（当前字幕保留为空）" % (
            count, _human_size(freed))
        logger.info(note)
        self._notify("on_status", note)
        return count, freed

    def clear_cache(self) -> tuple[int, int]:
        """一键清理全部派生文件（保留当前字幕为空）；旧接口，保留兼容。"""
        files = self.cache_files()
        try:
            self.close_danmaku()
        except Exception:
            logger.exception("清理前关闭弹幕失败")
        count = 0
        freed = 0
        for path, size in files:
            for attempt in range(3):
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    count += 1
                    freed += size
                    break
                except OSError:
                    if attempt == 2:
                        logger.warning("清理失败：%s", path, exc_info=True)
                    else:
                        time.sleep(0.15)
                else:
                    count += 1
                    freed += size
                    break
        legacy = os.path.join(self.config.setting_dir, "danmaku")
        try:
            os.rmdir(legacy)
        except OSError:
            pass
        self.forget_loaded()
        note = "已清理 %d 个缓存文件，释放 %s（当前字幕保留为空）" % (
            count, _human_size(freed))
        logger.info(note)
        self._notify("on_status", note)
        return count, freed

    def nudge_sync(self, delta: float) -> float:
        """在当前偏移上微调；返回新偏移。"""
        return self.set_sync_offset(self._sync_offset + float(delta))

    def close_danmaku(self) -> str:
        self.refresh_state()
        self._closed = True
        ass_path = self._ass_path()
        try:
            write_ass(ass_path, empty_ass())
        except OSError as e:
            raise HelperError("关闭弹幕失败：%s" % e) from None
        try:
            os.unlink(self._snapshot_path())
        except OSError:
            pass
        reloaded = self._reload(ass_path)
        note = "已写入空 ASS（%s）" % ass_path
        if reloaded:
            note += "；已通知 PotPlayer 重读字幕"
        else:
            note += "；未通知 PotPlayer 重读（reload_mode=off 或窗口不可用）"
        logger.info(note)
        self._notify("on_status", note)
        return ass_path

    def _reload(self, ass_path: str) -> bool:
        """按 reload_mode 通知 PotPlayer；任何异常都降级为 False。"""
        if self.config.reload_mode != "drop":
            return False
        pid = self.player_pid()
        if not pid:
            logger.warning("无法自动重载：没有可用的 PotPlayer（投屏状态与本地窗口都找不到）")
            return False
        try:
            ok = bool(self.reloader(pid, ass_path))
        except Exception:
            logger.exception("自动重载失败")
            return False
        if ok:
            logger.info("已通知 PotPlayer 重读字幕：%s", ass_path)
        else:
            logger.warning("PotPlayer 未接受重载：%s", ass_path)
        return ok

    # ---- 本地 HTTP -----------------------------------------------------
    def start_http(self) -> LocalBridge | None:
        if not self.config.http_enabled:
            logger.info("本地 HTTP 已关闭（http_enabled=false）")
            return None
        if self.bridge is not None:
            return self.bridge
        bridge = self.bridge_factory(self.config.http_token,
                                     self.handle_http_import, self.http_port)
        try:
            self.http_port = bridge.start()
        except OSError as e:
            logger.warning("本地 HTTP 端口 %s 启动失败：%s", self.http_port, e)
            if self.http_port:
                try:
                    self.http_port = bridge.start(0)
                except OSError as e2:
                    logger.error("本地 HTTP 启动失败：%s", e2)
                    return None
        self.bridge = bridge
        self._notify("on_status", "本地 HTTP：%s" % bridge.url)
        return bridge

    def stop_http(self) -> None:
        if self.bridge is not None:
            self.bridge.stop()
            self.bridge = None

    def handle_http_import(self, target: str) -> None:
        logger.info("收到浏览器导入：%s", target)
        self._notify("on_status", "收到浏览器导入请求")
        self.submit_preview(target)

    # ---- 设置 ----------------------------------------------------------
    SETTING_KEYS = ("potplayer_path", "width", "height", "font_name", "font_scale",
                    "speed", "opacity", "hotkey", "clipboard", "auto_match",
                    "auto_search", "cast_autostart", "cast_popup", "autostart",
                    "auto_update", "cache_dir",
                    "bottom_reserve", "line_height", "max_on_screen", "max_lanes",
                    "http_enabled", "http_port", "reload_mode", "log_level",
                    "fab_offset", "theme")

    def update_settings(self, values: dict) -> tuple[Config, list[str]]:
        if "hotkey" in values:
            try:
                parse_hotkey(str(values["hotkey"]))
            except ValueError as e:
                raise HelperError("热键无效：%s" % e) from None
        old_runtime = self.config.runtime_dir
        for key, value in values.items():
            if key in self.SETTING_KEYS:
                setattr(self.config, key, value)
        _, warnings = self.config.normalized()
        if any(k in values for k in ("hotkey", "http_enabled", "http_port")):
            warnings.append("热键 / 本地 HTTP 改动需要重启小助手才生效")
        try:
            self.config.save()
        except OSError as e:
            raise HelperError("保存配置失败：%s" % e) from None
        if "autostart" in values:
            try:
                from .autostart import set_enabled
                if not set_enabled(self.config.autostart) and self.config.autostart:
                    warnings.append("开机自启写入失败（仅安装版支持）")
            except Exception as e:  # noqa: BLE001 - 给用户看
                warnings.append("开机自启设置失败：%s" % e)
        if "cache_dir" in values:
            new_runtime = self.config.runtime_dir
            if os.path.normcase(old_runtime) != os.path.normcase(new_runtime):
                warnings.extend(self._migrate_cache(old_runtime, new_runtime))
        logger.info("设置已保存：%s", ", ".join(sorted(values)))
        return self.config, warnings

    def _migrate_cache(self, old: str, new: str) -> list[str]:
        """切换缓存目录：搬走旧缓存；搬不动就复制并保留旧文件。"""
        warns: list[str] = []
        if not old or not new or os.path.normcase(old) == os.path.normcase(new):
            return warns
        try:
            os.makedirs(new, exist_ok=True)
        except OSError as e:
            return ["新缓存目录不可用：%s" % e]
        if not os.path.isdir(old):
            return warns
        for name in os.listdir(old):
            src = os.path.join(old, name)
            dst = os.path.join(new, name)
            if os.path.exists(dst):
                continue
            try:
                shutil.move(src, dst)
            except OSError:
                try:
                    if os.path.isdir(src):
                        shutil.copytree(src, dst)
                    else:
                        shutil.copy2(src, dst)
                    warns.append("缓存已复制但旧文件未删：%s" % src)
                except OSError:
                    warns.append("缓存迁移失败：%s" % src)
        if self.has_loaded:
            warns.append("缓存位置已变，已加载的弹幕建议重新加载一次")
        return warns

    def restart(self) -> None:
        """重启自身：新进程带 --restart-wait 稍后接管，避免单实例锁互抢。"""
        if getattr(sys, "frozen", False):
            cmd = [sys.executable] + sys.argv[1:]
        else:
            cmd = [sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:]
        cmd = [a for a in cmd if a != "--restart-wait"] + ["--restart-wait"]
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = (subprocess.DETACHED_PROCESS
                                       | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            kwargs["start_new_session"] = True
        try:
            subprocess.Popen(cmd, **kwargs)
        finally:
            instance = getattr(self, "instance", None)
            if instance is not None:
                instance.release()
            os._exit(0)

    # ---- 自动更新（0.7.1） ---------------------------------------------
    def update_folder(self) -> str:
        """安装包下载目录：系统临时目录下的固定子目录，不污染用户缓存。"""
        base = (os.environ.get("TEMP") or os.environ.get("TMP")
                or os.path.expanduser("~"))
        return os.path.join(base, self.UPDATE_FOLDER)

    def can_install(self) -> bool:
        """只有打包后的 exe 能静默安装；源码运行让用户去 Releases 手动下。"""
        return bool(getattr(sys, "frozen", False))

    def update_snapshot(self) -> dict:
        """给 UI 的一份只读快照，UI 不用到处摸内部字段。"""
        info = self.update_info
        return {
            "state": self.update_state,
            "progress": int(self.update_progress),
            "error": self.update_error,
            "version": info.version if info is not None else "",
            "newer": bool(info.newer) if info is not None else False,
            "path": self.update_path,
            "can_install": self.can_install(),
        }

    def _set_update(self, state: str, progress=None, error=None) -> None:
        self.update_state = state
        if progress is not None:
            self.update_progress = max(0, min(100, int(progress)))
        if error is not None:
            self.update_error = str(error)
        self._notify("on_update", self.update_snapshot())

    def check_update(self, auto_download: bool = True) -> None:
        """后台检查更新；``auto_download`` 时顺手把安装包下好（但不安装）。

        全程通过 ``on_update(snapshot)`` 通知 UI；正在检查/下载/安装时直接忽略。
        """
        with self._update_lock:
            busy = self.update_state in (self.UPDATE_CHECKING,
                                         self.UPDATE_DOWNLOADING,
                                         self.UPDATE_INSTALLING)
            if busy:
                return
            cached = (self.update_state == self.UPDATE_READY
                      and bool(self.update_path))
        if cached:            # 安装包已经在本地，直接把状态重报一遍
            self._notify("on_update", self.update_snapshot())
            return
        self._update_cancel = False
        self._set_update(self.UPDATE_CHECKING, progress=0, error="")
        self._spawn(self._update_worker, bool(auto_download))

    def _update_worker(self, auto_download: bool) -> None:
        try:
            info = check_latest(__version__)
        except Exception as e:  # noqa: BLE001 - 网络问题不能把助手带崩
            self._set_update(self.UPDATE_ERROR, error="检查更新失败：%s" % e)
            return
        self.update_info = info
        if not info.newer:
            self._set_update(self.UPDATE_IDLE, progress=0)
            return
        if not auto_download or not self.can_install():
            # 只要检查结果，或者源码运行不值得白下整包
            self._set_update(self.UPDATE_IDLE, progress=0)
            return
        try:
            path = self._prepare_installer(info)
        except (UpdateError, OSError) as e:
            self._set_update(self.UPDATE_ERROR, error=str(e))
            return
        except Exception as e:  # noqa: BLE001 - 兜底：原因要给用户看
            logger.exception("准备安装包失败")
            self._set_update(self.UPDATE_ERROR,
                             error="准备安装包失败：%s" % e)
            return
        self.update_path = path
        self._set_update(self.UPDATE_READY, progress=100)

    def _prepare_installer(self, info: UpdateInfo) -> str:
        """下好安装包并按 SHA256SUMS.txt 校验，返回本地路径。"""
        url, name = pick_setup_asset(info.assets, info.version)
        sums = fetch_sums(pick_sums_url(info.assets))
        expected = sums.get(name) or sums.get(os.path.basename(name)) or ""
        if not expected:
            raise UpdateError("校验清单里没有 %s，已停止下载" % name)
        folder = self.update_folder()
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, name)
        if os.path.exists(dest):
            try:
                verify_sha256(dest, expected)
                return dest          # 上次下好还没装，直接复用
            except UpdateError:
                logger.info("上次的安装包校验不通过，重新下载")
        self._set_update(self.UPDATE_DOWNLOADING, progress=0)
        download(url, dest, progress=self._on_download_progress,
                 cancel=lambda: self._update_cancel)
        verify_sha256(dest, expected)
        return dest

    def _on_download_progress(self, percent) -> None:
        """下载进度：只在整数百分比变化时通知，别把 UI 事件队列灌满。"""
        if self.update_state != self.UPDATE_DOWNLOADING:
            return
        try:
            percent = max(0, min(100, int(percent)))
        except (TypeError, ValueError):
            return
        if percent <= self.update_progress:
            return
        self.update_progress = percent
        self._notify("on_update", self.update_snapshot())

    def install_update(self) -> None:
        """起安装器再退出自己：安装器带 --wait-pid 等我们退了才覆盖文件。"""
        path = self.update_path
        if not path or not os.path.isfile(path):
            raise HelperError("还没下好安装包，请先检查更新")
        if not self.can_install():
            raise HelperError("当前是源码运行，请到 %s 手动下载安装包"
                              % RELEASES_URL)
        log_path = os.path.join(self.update_folder(), "install.log")
        cmd = [path, "--silent", "--wait-pid", str(os.getpid()),
               "--relaunch", "--log", log_path]
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = (subprocess.DETACHED_PROCESS
                                       | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            kwargs["start_new_session"] = True
        self._set_update(self.UPDATE_INSTALLING, progress=100)
        try:
            subprocess.Popen(cmd, **kwargs)
        except OSError as e:
            self._set_update(self.UPDATE_ERROR, error="启动安装器失败：%s" % e)
            raise HelperError("启动安装器失败：%s" % e) from None
        logger.info("安装器已启动：%s（日志 %s）", path, log_path)
        try:
            self.shutdown()
        except Exception:  # noqa: BLE001 - 退出前清理失败不该挡住安装
            logger.exception("安装前清理失败")
        instance = getattr(self, "instance", None)
        if instance is not None:
            instance.release()
        os._exit(0)

    # ---- 生命周期 ------------------------------------------------------
    def start(self) -> None:
        logger.info("HelperApp 启动 v%s，状态文件 %s", __version__, self.store.path)
        self.refresh_state(force=True)
        self.start_http()

    def tick(self) -> None:
        self.refresh_state()
        self.poll_clipboard()

    def shutdown(self) -> None:
        self.stop_http()
        self._clipboard.reset()

    # ---- 线程 ----------------------------------------------------------
    @staticmethod
    def _spawn(fn, *args) -> threading.Thread:
        def runner():
            try:
                fn(*args)
            except Exception:
                logger.exception("后台任务失败")
        thread = threading.Thread(target=runner, daemon=True,
                                  name="bili-helper-worker")
        thread.start()
        return thread


class SingleInstance:
    """基于 pid 锁文件；崩溃留下的锁会被下一次启动接管。"""

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self.acquired = False

    def _read_pid(self) -> int | None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return int(f.read().strip() or 0)
        except (OSError, ValueError):
            return None

    def acquire(self) -> bool:
        parent = os.path.dirname(self.path)
        if parent:
            try:
                os.makedirs(parent, exist_ok=True)
            except OSError:
                return False
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pid = self._read_pid()
                if pid and process_alive(pid):
                    return False
                try:
                    os.unlink(self.path)
                except OSError:
                    return False
                continue
            except OSError:
                return False
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
            self.acquired = True
            atexit.register(self.release)
            return True
        return False

    def release(self) -> None:
        if not self.acquired:
            return
        try:
            if self._read_pid() == os.getpid():
                os.unlink(self.path)
        except OSError:
            pass
        self.acquired = False


# ---- 全局热键（仅 Windows） ------------------------------------------------

HOTKEY_MODS = {"ctrl": 0x0002, "control": 0x0002, "alt": 0x0001,
               "shift": 0x0004, "win": 0x0008, "windows": 0x0008,
               "meta": 0x0008}
MOD_NOREPEAT = 0x4000


def parse_hotkey(spec: str) -> tuple[int, int]:
    """``"Ctrl+Alt+D"`` -> (modifiers, virtual-key)；失败抛 ValueError。"""
    parts = [p.strip().lower() for p in (spec or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("热键为空")
    mods = 0
    key = None
    for part in parts:
        if part in HOTKEY_MODS:
            mods |= HOTKEY_MODS[part]
            continue
        if key is not None:
            raise ValueError("热键只能有一个主键：%s" % spec)
        if len(part) == 1 and part.isascii() and part.isalnum():
            key = ord(part.upper())
        elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", part):
            key = 0x70 + int(part[1:]) - 1
        elif part == "space":
            key = 0x20
        else:
            raise ValueError("不认识的热键键位：%s" % part)
    if key is None:
        raise ValueError("热键缺少主键：%s" % spec)
    return mods, key


class GlobalHotkey:
    """tkinter 主循环之外注册系统热键；非 Windows 返回 False。"""

    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    HOTKEY_ID = 0xB11D

    def __init__(self, spec: str, callback: Callable[[], None]):
        self.spec = spec
        self.callback = callback
        self.mods = 0
        self.vk = 0
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._ok = False

    def start(self) -> bool:
        if os.name != "nt":
            logger.info("非 Windows 环境，跳过全局热键")
            return False
        try:
            self.mods, self.vk = parse_hotkey(self.spec)
        except ValueError as e:
            logger.warning("热键配置无效：%s", e)
            return False
        self._thread = threading.Thread(target=self._run, name="bili-hotkey",
                                        daemon=True)
        self._thread.start()
        self._ready.wait(1.5)
        if not self._ok:
            logger.warning("热键注册失败（可能被其他程序占用）：%s", self.spec)
        return self._ok

    def _run(self) -> None:
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            self._tid = kernel32.GetCurrentThreadId()
            self._ok = bool(user32.RegisterHotKey(None, self.HOTKEY_ID,
                                                  self.mods | MOD_NOREPEAT, self.vk))
            self._ready.set()
            if not self._ok:
                return
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                    try:
                        self.callback()
                    except Exception:
                        logger.exception("热键回调失败")
            user32.UnregisterHotKey(None, self.HOTKEY_ID)
        except Exception:
            logger.exception("热键线程异常")
            self._ok = False
            self._ready.set()

    def stop(self) -> None:
        if not self._tid:
            return
        try:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, self.WM_QUIT, 0, 0)
        except Exception:
            logger.debug("停止热键线程失败", exc_info=True)
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        self._tid = 0


# ---- 启动 ----------------------------------------------------------------


def setup_logging(config: Config) -> logging.Logger:
    log = logging.getLogger("bili.helper")
    log.setLevel(getattr(logging, config.log_level, logging.INFO))
    if not log.handlers:
        os.makedirs(os.path.dirname(config.log_path), exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            config.log_path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"))
        log.addHandler(handler)
    return log


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="DanmuDock 小助手")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--state", help="插件写的 bili_state.json 路径")
    ap.add_argument("--config", help="助手配置文件路径")
    ap.add_argument("--no-http", action="store_true", help="本次不启动本地 HTTP")
    ap.add_argument("--show", action="store_true",
                    help="启动后直接显示面板（手动打开时用）")
    ap.add_argument("--minimized", action="store_true",
                    help="启动后只留托盘，不弹面板（开机自启用）")
    ap.add_argument("--doctor", action="store_true",
                    help="只做环境自检并退出（Macast/渲染器/PotPlayer/本地 HTTP/日志）")
    ap.add_argument("--no-gui", action="store_true",
                    help="配合 --doctor：不弹窗，只打印/写报告（CI、脚本用）")
    ap.add_argument("--restart-wait", action="store_true",
                    help=argparse.SUPPRESS)
    return ap


def _request_show(config, kind: str = SHOW_MARKER) -> None:
    """已有实例在跑：留个标记，让它把面板弹出来。

    ``kind`` 说明这次是“用户手动打开”（show）还是“投屏拉起”（cast）：
    后者只有在 ``cast_popup=true`` 时才会真的弹面板。
    """
    try:
        with open(config.show_path, "w", encoding="utf-8") as f:
            f.write(kind)
    except OSError:
        logging.getLogger("bili.helper.app").warning(
            "写“显示面板”标记失败：%s", config.show_path)


def launch_kind(args) -> str:
    """判断这次启动是谁拉起的：带 ``--state`` 且不是用户点开 → 投屏。

    ``--restart-wait`` 是助手自己重启：``restart()`` 会复用 ``sys.argv``，投屏
    拉起的那次带 ``--state``，若继续按投屏判断，``cast_autostart=false`` 时新进程
    会直接释放锁退出，表现成“点了重启助手就没了”。重启是用户主动动作，
    一律按手动显示处理。
    """
    if getattr(args, "restart_wait", False):
        return SHOW_MARKER
    return CAST_MARKER if (args.state and not args.show) else SHOW_MARKER


def cast_launch_allowed(config) -> bool:
    """``cast_autostart``：关掉后投屏不再拉起助手。"""
    return bool(getattr(config, "cast_autostart", True))


def marker_should_show(config, kind: str) -> bool:
    """``cast_popup``：投屏拉起时是否真的弹面板（关掉只留托盘/小标签）。"""
    if (kind or SHOW_MARKER).strip() != CAST_MARKER:
        return True
    return bool(getattr(config, "cast_popup", False))


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    # 数据目录只由 --config 决定；--state 指向 Macast 目录的插件状态文件，
    # 不能让它把配置又带回 Macast 目录。
    setting_dir = (os.path.dirname(os.path.abspath(args.config))
                   if args.config else None)
    config, warnings = load_config(args.config, setting_dir=setting_dir)
    if args.no_http:
        config.http_enabled = False
    try:
        setup_logging(config)
    except OSError:
        pass
    state_path = args.state or config.state_path
    log = logging.getLogger("bili.helper.app")
    log.info("启动小助手 v%s；state=%s", __version__, state_path)
    for warning in warnings:
        log.warning("%s", warning)
    if args.doctor:
        from .doctor import main as doctor_main
        return doctor_main(config, warnings, gui=not args.no_gui)

    try:
        from .autostart import ensure_autostart
        if not ensure_autostart(config.autostart):
            log.warning("开机自启设置失败（仅安装版支持）")
    except Exception:
        log.exception("开机自启处理失败")

    instance = SingleInstance(config.lock_path)
    if args.restart_wait:
        log.info("重启接管：等待旧进程释放单实例锁")
        time.sleep(1.5)
    kind = launch_kind(args)
    if not instance.acquire():
        log.info("已有小助手在运行，请求它%s", "处理投屏" if kind == CAST_MARKER
                 else "显示面板")
        _request_show(config, kind)
        return 0
    if kind == CAST_MARKER and not cast_launch_allowed(config):
        log.info("投屏自动启动已关闭（cast_autostart=false），本次不启动助手")
        instance.release()
        return 0

    from . import tokens
    config.theme = tokens.apply_theme(config.theme)   # 必须在 import ui 之前

    app = HelperApp(config, state_path=state_path)
    app.instance = instance
    app.start()
    try:
        from .ui import HelperUI
        # 投屏拉起时只有 cast_popup=true 才直接弹面板；否则只留小标签。
        start_visible = bool(args.show or (kind == CAST_MARKER
                                           and config.cast_popup))
        ui = HelperUI(app, start_visible=start_visible,
                      start_hidden=args.minimized)
        app.set_listener(ui)
        ui.run()
    except Exception:
        log.exception("界面启动失败（缺 tkinter 或没有桌面？）")
        return 1
    finally:
        app.shutdown()
        instance.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
