"""Windows 托盘图标：Shell_NotifyIcon + 自己的消息线程。

不依赖 pystray / Pillow。菜单和双击回调都在托盘线程里触发，调用方
（UI）必须只做线程安全的事——本项目统一用队列投递给 Tk 主线程。

Linux 上不要 import 本模块；调用方只在 ``os.name == "nt"`` 时导入。
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
from ctypes import wintypes

logger = logging.getLogger("bili.helper.tray")

WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIM_ADD, NIM_DELETE = 0, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x0002, 0x0100
IDI_APPLICATION = 32512
ERROR_CLASS_ALREADY_EXISTS = 1410


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


def _make_int_resource(value: int) -> ctypes.c_wchar_p:
    return ctypes.cast(ctypes.c_void_p(value), wintypes.LPCWSTR)


class TrayIcon:
    """一个托盘图标 + 右键菜单。

    ``menu`` 是 ``[(label, callback), ...]``；``label == "-"`` 表示分隔线。
    ``on_activate`` 对应左键单击/双击。回调里不能直接碰 Tk。
    """

    def __init__(self, tooltip: str, menu, on_activate=None,
                 icon_path: str | None = None, uID: int = 1):
        self.tooltip = tooltip[:127]
        self.menu = [(label, cb) for label, cb in menu]
        self.on_activate = on_activate
        self.icon_path = icon_path or ""
        self.uID = uID
        self._hwnd = 0
        self._nid = NOTIFYICONDATAW()
        self._ready = threading.Event()
        self._ok = False
        self._thread: threading.Thread | None = None
        self._proc = None          # 必须留引用，否则 WNDPROC 被回收
        self._u32 = None
        self._shell32 = None

    # ---- 对外 ----------------------------------------------------------
    def start(self, timeout: float = 2.0) -> bool:
        if os.name != "nt":
            logger.info("非 Windows，跳过托盘图标")
            return False
        self._thread = threading.Thread(target=self._run, name="bili-tray",
                                        daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        if not self._ok:
            logger.warning("托盘图标创建失败")
        return self._ok

    def stop(self) -> None:
        if not self._hwnd:
            return
        try:
            if self._ok and self._shell32 is not None:
                self._shell32.Shell_NotifyIconW(NIM_DELETE,
                                                ctypes.byref(self._nid))
            self._u32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        except Exception:
            logger.exception("移除托盘图标失败")
        self._ok = False

    # ---- 线程内 --------------------------------------------------------
    def _run(self) -> None:
        try:
            self._loop()
        except Exception:
            logger.exception("托盘线程异常")
        finally:
            self._ready.set()

    def _bind(self) -> ctypes.WinDLL:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                       wintypes.WPARAM, wintypes.LPARAM]
        u32.DefWindowProcW.restype = ctypes.c_ssize_t
        u32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        u32.RegisterClassW.restype = wintypes.ATOM
        u32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        u32.CreateWindowExW.restype = wintypes.HWND
        u32.DestroyWindow.argtypes = [wintypes.HWND]
        u32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR,
                                   wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                   wintypes.UINT]
        u32.LoadImageW.restype = wintypes.HANDLE
        u32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        u32.LoadIconW.restype = wintypes.HICON
        u32.CreatePopupMenu.argtypes = []
        u32.CreatePopupMenu.restype = wintypes.HMENU
        u32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT,
                                    ctypes.c_size_t, wintypes.LPCWSTR]
        u32.AppendMenuW.restype = wintypes.BOOL
        u32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       wintypes.HWND, ctypes.c_void_p]
        u32.TrackPopupMenu.restype = ctypes.c_int
        u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u32.GetCursorPos.restype = wintypes.BOOL
        u32.SetForegroundWindow.argtypes = [wintypes.HWND]
        u32.SetForegroundWindow.restype = wintypes.BOOL
        u32.DestroyMenu.argtypes = [wintypes.HMENU]
        u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM]
        u32.PostMessageW.restype = wintypes.BOOL
        u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                    wintypes.UINT, wintypes.UINT]
        u32.GetMessageW.restype = ctypes.c_int
        u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u32.DispatchMessageW.restype = ctypes.c_ssize_t
        u32.PostQuitMessage.argtypes = [ctypes.c_int]
        return u32

    def _loop(self) -> None:
        u32 = self._bind()
        self._u32 = u32
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.Shell_NotifyIconW.argtypes = [
            wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        self._shell32 = shell32
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        hinst = kernel32.GetModuleHandleW(None)
        class_name = "DanmuDockTrayWnd-%d" % os.getpid()
        self._proc = WNDPROC(self._wndproc)
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.hCursor = None
        wc.lpszClassName = class_name
        if not u32.RegisterClassW(ctypes.byref(wc)):
            if ctypes.get_last_error() != ERROR_CLASS_ALREADY_EXISTS:
                logger.warning("RegisterClassW 失败：%s", ctypes.get_last_error())
                return
        hwnd = u32.CreateWindowExW(0, class_name, "DanmuDock tray", 0,
                                   0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            logger.warning("CreateWindowExW 失败：%s", ctypes.get_last_error())
            return
        self._hwnd = int(hwnd)

        icon = 0
        if self.icon_path and os.path.isfile(self.icon_path):
            icon = u32.LoadImageW(None, self.icon_path, IMAGE_ICON, 0, 0,
                                  LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if not icon:
            icon = u32.LoadIconW(None, _make_int_resource(IDI_APPLICATION))

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = self.uID
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = icon
        nid.szTip = self.tooltip
        nid.uVersion = 0
        self._nid = nid
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            logger.warning("Shell_NotifyIconW(NIM_ADD) 失败")
            return
        self._ok = True
        self._ready.set()
        logger.info("托盘图标已创建（hwnd=%s）", self._hwnd)

        msg = wintypes.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        self._hwnd = 0

    # ---- 消息处理（托盘线程） -----------------------------------------
    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                event = int(lparam) & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._safe(self.on_activate)
                elif event == WM_RBUTTONUP:
                    self._popup(int(hwnd))
                return 0
            if msg == WM_CLOSE:
                self._u32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self._u32.PostQuitMessage(0)
                return 0
            return self._u32.DefWindowProcW(hwnd, msg, wparam, lparam)
        except Exception:
            logger.exception("托盘窗口过程异常")
            return 0

    def _popup(self, hwnd: int) -> None:
        u32 = self._u32
        menu = u32.CreatePopupMenu()
        if not menu:
            logger.warning("CreatePopupMenu 失败")
            return
        for index, (label, _cb) in enumerate(self.menu, start=1):
            if label == "-":
                u32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            else:
                u32.AppendMenuW(menu, MF_STRING, index, label)
        pt = wintypes.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        u32.SetForegroundWindow(hwnd)
        cmd = u32.TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON,
                                 pt.x, pt.y, 0, hwnd, None)
        u32.PostMessageW(hwnd, WM_NULL, 0, 0)
        u32.DestroyMenu(menu)
        if 1 <= cmd <= len(self.menu):
            self._safe(self.menu[cmd - 1][1])

    @staticmethod
    def _safe(callback) -> None:
        if callback is None:
            return
        try:
            callback()
        except Exception:
            logger.exception("托盘回调失败")
