"""读取插件写的 ``bili_state.json``（契约见 ``docs/state.md``）。

插件是唯一写方；助手只读，避免两边并发写同一个文件。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, fields

PLAYING_STATUSES = ("starting", "playing")
VALID_STATUSES = ("starting", "playing", "stopped", "exited", "deeplink", "error")
_VIDEO_EXT = (".mp4", ".mkv", ".avi", ".ts", ".m2ts", ".flv", ".mov", ".m4v",
              ".webm", ".rmvb", ".wmv")


def clean_title(title: str) -> str:
    """DLNA 标题去扩展名/多余空白；只用于“可能的片名”建议。"""
    text = (title or "").strip()
    low = text.lower()
    for ext in _VIDEO_EXT:
        if low.endswith(ext):
            text = text[:-len(ext)]
            break
    return " ".join(text.split())


@dataclass
class MediaState:
    url: str | None = None
    title: str = ""
    title_source: str = ""
    start: int = 0
    pid: int | None = None
    ass: str = ""
    status: str = "unknown"
    ts: int = 0
    player: str = "potplayer"
    error: str | None = None

    @classmethod
    def from_dict(cls, data: dict) -> "MediaState":
        known = {f.name for f in fields(cls)}
        st = cls()
        for name in known:
            if name in data:
                setattr(st, name, data[name])
        st.title = str(st.title or "")
        st.title_source = str(st.title_source or "")
        st.ass = str(st.ass or "")
        st.player = str(st.player or "potplayer")
        st.status = str(st.status or "unknown")
        st.url = str(st.url) if st.url else None
        st.error = str(st.error) if st.error else None
        try:
            st.start = max(0, int(st.start or 0))
        except (TypeError, ValueError):
            st.start = 0
        try:
            st.ts = int(st.ts or 0)
        except (TypeError, ValueError):
            st.ts = 0
        try:
            st.pid = int(st.pid) if st.pid else None
        except (TypeError, ValueError):
            st.pid = None
        return st

    @property
    def is_playing(self) -> bool:
        return self.status in PLAYING_STATUSES and bool(self.url)

    def usable_title(self) -> str:
        """只有投屏端真的给了 ``dc:title`` 才拿来预填/建议。"""
        if self.title_source != "dlna":
            return ""
        return clean_title(self.title)

    def summary(self) -> str:
        if self.status == "playing":
            return "播放中"
        if self.status == "starting":
            return "正在打开播放器"
        if self.status == "stopped":
            return "未播放"
        if self.status == "exited":
            return "播放器已退出"
        if self.status == "deeplink":
            return "收到 B 站深链（PotPlayer 打不开）"
        if self.status == "error":
            return "插件错误：%s" % (self.error or "未知")
        return self.status or "未知"


class StateStore:
    """状态文件读取器；``read`` 对缺失/损坏返回 None，不抛异常。"""

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self.last_error: str | None = None

    def exists(self) -> bool:
        return os.path.isfile(self.path)

    def signature(self):
        try:
            st = os.stat(self.path)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def read(self) -> MediaState | None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("状态根节点不是对象")
        except FileNotFoundError:
            self.last_error = None
            return None
        except (OSError, ValueError, json.JSONDecodeError) as e:
            self.last_error = "%s: %s" % (self.path, e)
            return None
        self.last_error = None
        return MediaState.from_dict(data)

    def wait_for_change(self, last_signature, timeout: float = 2.0,
                        interval: float = 0.1) -> tuple[MediaState | None, object]:
        """阻塞等待文件变化；超时也返回当前状态/签名，交调用方判断。"""
        end = time.time() + max(0.0, timeout)
        sig = self.signature()
        while sig == last_signature and time.time() < end:
            time.sleep(interval)
            sig = self.signature()
        return self.read(), sig
