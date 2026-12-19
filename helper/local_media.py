"""本地播放识别：从 PotPlayer 窗口标题拿到片名（纯字符串，不碰 Win32）。

用户直接双击本地视频打开 PotPlayer 时，Macast 插件不会写 ``bili_state.json``，
助手原来就“看不见”这个正在播的片子。这里只负责把窗口标题
``「[字幕组] 进击的巨人 - 05 [1080p].mkv - PotPlayer」`` 变成可搜索的片名；
枚举窗口在 :mod:`helper.win_reload`，界面流程在 :mod:`helper.ui`。

约定：带 ``.m3u8`` 的标题**不算**本地文件——那是 Macast 投的网络流。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

# PotPlayer 主窗口标题固定以 `` - PotPlayer`` 结尾（实测 1.7.x：
# ``文件名.mp4 - PotPlayer``）；播放器空着时标题就是 ``PotPlayer``。
PLAYER_SUFFIX = re.compile(r"\s+[-–—]\s+PotPlayer(?:\s*Mini)?(?:64)?\s*$", re.I)

MEDIA_EXTS = {
    ".mkv", ".mp4", ".avi", ".ts", ".m2ts", ".mts", ".flv", ".wmv", ".mov",
    ".rmvb", ".rm", ".webm", ".mpg", ".mpeg", ".vob", ".ogm", ".m4v",
    ".3gp", ".asf", ".divx", ".f4v", ".m2v", ".mp4v", ".ogv",
}

# 方括号/圆括号/【】里的东西多是字幕组、画质、语言标记，整个丢掉。
_BRACKETS = re.compile(r"[\[\(（【][^\]\)）】]{0,80}[\]\)）】]")
_BRACKET_CHARS = re.compile(r"[\[\(（【】\)）\]]")
_SPACES = re.compile(r"\s+")

# 单独出现时纯属画质/编码噪音的词（不区分大小写）。
_NOISE = {
    "1080p", "720p", "2160p", "1440p", "480p", "360p", "4k", "8k",
    "x264", "x265", "h264", "h265", "hevc", "avc", "av1", "10bit", "8bit",
    "60fps", "50fps", "30fps", "24fps", "hdr", "hdr10", "dolby", "dv",
    "aac", "ac3", "eac3", "dts", "flac", "opus", "mp3",
    "bluray", "blu-ray", "bdrip", "brrip", "web-dl", "webdl", "webrip",
    "hdtv", "dvdrip", "dvd", "remux", "repack", "proper",
    "chs", "cht", "gb", "big5", "jpn", "eng",
    "中字", "简中", "繁中", "简体", "繁体", "双语", "国粤", "内封", "内嵌",
    "外挂", "无字", "生肉", "熟肉",
}
_RESOLUTION = re.compile(r"^\d{3,4}[x×]\d{3,4}$", re.I)


@dataclass(frozen=True)
class LocalMedia:
    """一个本地文件播放实例。"""

    pid: int
    hwnd: int
    window_title: str
    name: str               # 文件名（含扩展名）
    stem: str               # 去扩展名/括号/画质词后的片名，交给 clean_search_title

    @property
    def key(self) -> str:
        """同一进程 + 同一文件名视为同一个视频，换文件就换 key。"""
        return "local:%d:%s" % (self.pid, self.name)


def is_player_title(title: str) -> bool:
    """窗口标题是不是 PotPlayer 的媒体窗口（而不是空播放器）。"""
    return bool(PLAYER_SUFFIX.search(str(title or "")))


def media_name(title: str) -> str | None:
    """从窗口标题取文件名；不是本地媒体（网络流/无扩展名）返回 None。"""
    match = PLAYER_SUFFIX.search(str(title or ""))
    if not match:
        return None
    name = str(title)[:match.start()].strip()
    if not name or "://" in name:
        return None
    ext = os.path.splitext(name)[1].lower()
    if ext not in MEDIA_EXTS:
        return None
    return name


def _clean_tokens(text: str) -> str:
    base = text.replace("_", " ").replace(".", " ").replace("\u3000", " ")
    base = _SPACES.sub(" ", base).strip(" -–—·_")
    tokens = []
    for token in base.split(" "):
        if not token or token.lower() in _NOISE or _RESOLUTION.match(token):
            continue
        tokens.append(token)
    return " ".join(tokens).strip(" -–—·_")


def clean_media_name(name: str) -> str:
    """文件名 → 片名：去扩展名、括号内容、画质词，分隔符归一成空格。"""
    raw = os.path.splitext(str(name or ""))[0]
    base = raw
    for _ in range(2):                     # 允许一层嵌套括号
        base = _BRACKETS.sub(" ", base)
    cleaned = _clean_tokens(base)
    if cleaned:
        return cleaned
    # 整个文件名都在括号里（如 【2026-12-11】【历史调研室112】.mp4）：
    # 不能把括号内容连片名一起删空，退回去只用括号里的内容。
    return _clean_tokens(_BRACKET_CHARS.sub(" ", raw))


_DATE_PREFIX = re.compile(r"^\d{4}[-._\s]\d{1,2}[-._\s]\d{1,2}[\s\-_.]*")


def search_keyword(stem: str) -> str:
    """片名 → 站内搜索关键词：去开头日期，长标题只取第一个问句。

    B 站搜索对三四十字的整句通常 0 命中，所以
    ``2026-11-11不抵抗是谁的责任？蒋介石为何…`` → ``不抵抗是谁的责任``。
    动漫文件名本来就很短（``葬送的芙莉莲 - 01``），原样返回。
    """
    text = _DATE_PREFIX.sub("", str(stem or "")).strip()
    for part in re.split(r"[？?！!｜|]+", text):
        part = part.strip()
        if len(part) >= 2:
            text = part
            break
    if len(text) > 30:
        text = text[:30].strip()
    return text


def parse_window_title(pid: int, hwnd: int, title: str) -> LocalMedia | None:
    """一条窗口记录 → LocalMedia；不是本地媒体返回 None。"""
    name = media_name(title)
    if not name:
        return None
    stem = clean_media_name(name)
    if not stem:
        return None
    return LocalMedia(pid=int(pid), hwnd=int(hwnd), window_title=str(title),
                      name=name, stem=stem)
