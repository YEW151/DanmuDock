"""Windows：把 ASS 以 WM_DROPFILES 发给运行中的 PotPlayer。

M5 实测（PotPlayer 1.7.x，Windows 11）：
- 覆写 ASS 后 PotPlayer **不会**自动重读（默认设置）；
- ``WM_DROPFILES`` 把 ASS 拖进主窗口会立即换字幕，且不重开媒体、不抢焦点；
- ``/current /sub`` 不带媒体无效；带媒体+``/seek`` 会重开。

本模块只在 Windows 上真正调用 Win32；Linux 单测只测 ``pack_dropfiles`` 的字节布局。
"""

from __future__ import annotations

import ctypes
import logging
import os
import struct
from ctypes import wintypes

from core.potplayer import process_alive

from .local_media import is_player_title

logger = logging.getLogger("bili.helper.win_reload")

WM_DROPFILES = 0x0233
GMEM_MOVEABLE = 0x0002
GMEM_ZEROINIT = 0x0040
DROPFILES_HEADER_SIZE = 20


def pack_dropfiles(path: str) -> bytes:
    """构造 DROPFILES + UTF-16LE 路径 + 双 NUL，供 WM_DROPFILES 使用。"""
    payload = os.path.abspath(path).encode("utf-16-le") + b"\x00\x00\x00\x00"
    # DWORD pFiles; POINT pt; BOOL fNC; BOOL fWide
    header = struct.pack("<IiiII", DROPFILES_HEADER_SIZE, 0, 0, 0, 1)
    return header + payload


def _windows_for_pid(pid: int) -> list[tuple[int, int, str, tuple[int, int, int, int]]]:
    """列出该进程所有“可见、非最小化、面积够大”的顶层窗口。

    返回 ``(area, hwnd, title, (left, top, right, bottom))``，已按
    “标题带 PotPlayer 优先、面积最大”排序。
    """
    if os.name != "nt" or not pid:
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                   wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL

    found: list[tuple[int, int, str, tuple[int, int, int, int]]] = []

    def callback(hwnd, _lparam):
        window_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        if window_pid.value != pid or not user32.IsWindowVisible(hwnd):
            return True
        if user32.IsIconic(hwnd):      # 最小化时 GetWindowRect 是 (-32000,…)
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if width < 160 or height < 120:
            return True
        length = max(0, user32.GetWindowTextLengthW(hwnd))
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        found.append((width * height, int(hwnd), title.value,
                      (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    if not user32.EnumWindows(enum_proc(callback), 0):
        logger.warning("EnumWindows 失败：%s", ctypes.get_last_error())
        return []
    # 优先标题里带 PotPlayer 的窗口，否则取面积最大的
    found.sort(key=lambda item: ("PotPlayer" in item[2], item[0]), reverse=True)
    return found


def find_window_for_pid(pid: int) -> int | None:
    """找该进程最适合接收 WM_DROPFILES 的可见顶层窗口。"""
    found = _windows_for_pid(pid)
    return found[0][1] if found else None


def window_rect_for_pid(pid: int) -> tuple[int, int, int, int] | None:
    """播放器主窗口的屏幕矩形；最小化/找不到返回 None。"""
    found = _windows_for_pid(pid)
    return found[0][3] if found else None


def foreground_pid() -> int:
    """当前前台窗口所属进程；非 Windows 或取不到返回 0。"""
    if os.name != "nt":
        return 0
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def find_player_windows() -> list[tuple[int, int, str]]:
    """列出所有可见的 PotPlayer 媒体窗口：(pid, hwnd, 标题)。

    用于识别“用户直接双击本地视频”的播放（不走 Macast）。只读窗口标题，
    不读画面；标题里必须带 `` - PotPlayer`` 后缀且文件名有视频扩展名。
    """
    if os.name != "nt":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                   wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int

    found: list[tuple[int, int, str]] = []

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = max(0, user32.GetWindowTextLengthW(hwnd))
        if not length:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        text = title.value
        if not is_player_title(text):
            return True
        window_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        found.append((int(window_pid.value), int(hwnd), text))
        return True

    if not user32.EnumWindows(enum_proc(callback), 0):
        logger.warning("EnumWindows 失败：%s", ctypes.get_last_error())
        return []
    return found


def drop_ass(hwnd: int, ass_path: str) -> bool:
    """向窗口 PostMessage 一个 WM_DROPFILES；成功返回 True。"""
    if os.name != "nt":
        return False
    if not hwnd or not os.path.isfile(ass_path):
        logger.warning("drop_ass：窗口或 ASS 不存在（hwnd=%s, %s）", hwnd, ass_path)
        return False
    payload = pack_dropfiles(ass_path)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL

    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, len(payload))
    if not handle:
        logger.warning("GlobalAlloc 失败：%s", ctypes.get_last_error())
        return False
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        kernel32.GlobalFree(handle)
        logger.warning("GlobalLock 失败：%s", ctypes.get_last_error())
        return False
    try:
        ctypes.memmove(pointer, payload, len(payload))
    finally:
        kernel32.GlobalUnlock(handle)
    if not user32.PostMessageW(hwnd, WM_DROPFILES, handle, 0):
        logger.warning("PostMessageW(WM_DROPFILES) 失败：%s", ctypes.get_last_error())
        kernel32.GlobalFree(handle)
        return False
    return True


def drop_ass_for_pid(pid: int | None, ass_path: str) -> bool:
    """助手调用的入口：按状态里的 pid 找 PotPlayer 主窗口并投递 ASS。"""
    if not pid or not process_alive(int(pid)):
        logger.warning("PotPlayer pid=%s 不在运行，跳过重载", pid)
        return False
    hwnd = find_window_for_pid(int(pid))
    if not hwnd:
        logger.warning("找不到 PotPlayer 窗口（pid=%s），跳过重载", pid)
        return False
    ok = drop_ass(hwnd, ass_path)
    if ok:
        logger.info("WM_DROPFILES 已投递：pid=%s hwnd=%s %s", pid, hwnd, ass_path)
    return ok
