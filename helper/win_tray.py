"""Windows 托盘图标：Shell_NotifyIcon + 自己的消息线程。

不依赖 pystray / Pillow。菜单和双击回调都在托盘线程里触发，调用方
（UI）必须只做线程安全的事——本项目统一用队列投递给 Tk 主线程。

实际运行只在 Windows 上 import；但菜单 spec 的纯函数不碰 Win32，Linux
上 import 本模块也不会炸（单测依赖这一点）。
"""

from __future__ import annotations

import ctypes
import itertools
import logging
import os
import threading
from ctypes import wintypes
from typing import NamedTuple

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
MF_CHECKED, MF_UNCHECKED = 0x0008, 0x0000
MF_POPUP, MF_BYPOSITION = 0x0010, 0x0400
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x0002, 0x0100
IDI_APPLICATION = 32512
ERROR_CLASS_ALREADY_EXISTS = 1410


# ---- 菜单 spec ---------------------------------------------------------
# 纯数据 + 纯函数：不碰 tkinter/Win32，Linux 上也能单测。
# 节点写法（``_coerce_node`` 都认）：
#   MenuNode                    由 menu_item/menu_check/menu_submenu 生成
#   "-"                         分隔符（旧版平铺写法，保留兼容）
#   ("标签", callback)           普通项；第二项是 list/tuple 时为子菜单
#   ("标签", callback, True/False) 复选项（True=勾选）
#   ("标签", [子项...])          子菜单；子项递归使用同样写法
#   {"label": ..., "items": [...]} 等 dict 写法
MENU_SEPARATOR = "-"


class MenuNode(NamedTuple):
    """编译后的一个菜单节点。

    ``kind`` 取 ``"item"`` / ``"separator"`` / ``"submenu"``；
    ``checked`` 为 ``True``/``False`` 表示复选态，``None`` 表示普通项；
    ``command_id`` 按先序从 1 连续分配（分隔符/子菜单也占一个，与旧版
    平铺菜单的「第 i 项 = i」规则一致）。
    """

    kind: str
    label: str = ""
    callback: object = None
    checked: bool | None = None
    children: tuple = ()
    command_id: int = 0


def menu_item(label: str, callback, checked: bool | None = None) -> MenuNode:
    return MenuNode("item", str(label), callback, checked)


def menu_check(label: str, callback, checked: bool) -> MenuNode:
    return MenuNode("item", str(label), callback, bool(checked))


def menu_submenu(label: str, items) -> MenuNode:
    return MenuNode("submenu", str(label), children=tuple(items))


def menu_separator() -> MenuNode:
    return MenuNode("separator")


def _coerce_node(raw) -> MenuNode:
    """把旧版平铺写法/新 spec 写法统一成 MenuNode。"""
    if isinstance(raw, MenuNode):
        return raw
    if isinstance(raw, str):
        if raw == MENU_SEPARATOR:
            return menu_separator()
        raise ValueError("菜单项缺少回调：%r" % (raw,))
    if isinstance(raw, dict):
        kind = raw.get("kind", "")
        if kind == "separator":
            return menu_separator()
        label = raw.get("label", "")
        if kind == "submenu" or "items" in raw or "children" in raw:
            return menu_submenu(label, raw.get("items", raw.get("children", ())))
        return menu_item(label, raw.get("callback"), raw.get("checked"))
    if isinstance(raw, (tuple, list)):
        if len(raw) == 2:
            label, value = raw
            if label == MENU_SEPARATOR:
                return menu_separator()
            if isinstance(value, (list, tuple)):
                return menu_submenu(label, value)
            return menu_item(label, value)
        if len(raw) == 3:
            label, value, checked = raw
            if label == MENU_SEPARATOR:
                return menu_separator()
            return menu_item(label, value, checked)
    raise ValueError("无法识别的菜单项：%r" % (raw,))


def compile_menu(spec) -> tuple:
    """spec → ``tuple[MenuNode]``，递归展开子菜单并按先序分配命令 ID。

    顶层第 i 个节点（含分隔符/子菜单）的 ID 就是 i，和老版
    ``AppendMenuW(..., index, ...)`` 的 1 起始、步进 1 规则一致；
    子节点紧随父节点之后继续编号。ID 为 0 的节点不会产生命令。
    """
    if isinstance(spec, (str, bytes, dict, MenuNode)) or not hasattr(spec, "__iter__"):
        raise ValueError("菜单 spec 必须是节点序列")
    counter = itertools.count(1)

    def walk(items) -> tuple:
        nodes = []
        for raw in items:
            node = _coerce_node(raw)._replace(command_id=next(counter))
            if node.kind == "submenu":
                node = node._replace(children=walk(node.children))
            nodes.append(node)
        return tuple(nodes)

    return walk(spec)


def tray_menu_spec(cfg, actions: dict) -> list:
    """DanmuDock 托盘菜单的布局（纯逻辑，文案/层级/勾选只在这里定义）。

    ``cfg`` 只需有 ``cast_autostart`` / ``cast_popup`` 属性；
    ``actions`` 是固定键 → 回调的映射，UI 负责填（回调仍由 UI 投递到 Tk
    线程）。缺键时该项回调为 None，菜单仍能显示。
    """
    def act(name):
        return actions.get(name)

    return [
        ("打开面板", act("open_panel")),
        ("设置…", act("settings")),
        ("投屏行为", [
            ("投屏时自动启动", act("toggle_cast_autostart"),
             bool(getattr(cfg, "cast_autostart", False))),
            ("投屏时弹出面板", act("toggle_cast_popup"),
             bool(getattr(cfg, "cast_popup", False))),
        ]),
        ("工具", [
            ("查看日志…", act("log_viewer")),
            ("打开日志文件", act("open_log")),
            ("打开数据目录", act("open_dir")),
            ("清理缓存…", act("clean_cache")),
            ("重置标签位置", act("reset_fab")),
        ]),
        ("关于", act("about")),
        ("重启", act("restart")),
        ("-", None),
        ("卸载 DanmuDock…", act("uninstall")),
        ("退出", act("quit")),
    ]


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


# Linux 上没有 ctypes.WINFUNCTYPE；回退到 CFUNCTYPE 只为让本模块能 import
# （菜单 spec 的纯函数要单测）。真正的窗口过程只在 Windows 上创建。
WNDPROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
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

    ``menu`` 是可嵌套的菜单 spec（写法见模块顶部 ``MENU_SEPARATOR`` 附近），
    赋值即生效——UI 在 Tk 线程里整体替换它，托盘线程下次右键时编译。
    ``on_activate`` 对应左键单击/双击。回调里不能直接碰 Tk。
    """

    def __init__(self, tooltip: str, menu, on_activate=None,
                 icon_path: str | None = None, uID: int = 1):
        self.tooltip = tooltip[:127]
        self.menu = list(menu)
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
        u32.DestroyMenu.restype = wintypes.BOOL
        u32.RemoveMenu.argtypes = [wintypes.HMENU, wintypes.UINT,
                                   wintypes.UINT]
        u32.RemoveMenu.restype = wintypes.BOOL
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
        """在本线程弹出菜单；回调在销毁菜单之后、仍在托盘线程里执行。"""
        u32 = self._u32
        if u32 is None:
            return
        try:
            nodes = compile_menu(self.menu)
        except (TypeError, ValueError):
            logger.exception("托盘菜单 spec 无法解析")
            return
        root = u32.CreatePopupMenu()
        if not root:
            logger.warning("CreatePopupMenu 失败：%s", ctypes.get_last_error())
            return
        subs = []                 # [(父菜单, 位置, 子菜单), ...] 仅内部使用
        callbacks = {}            # command_id -> callback
        cmd = 0
        try:
            self._build_nodes(u32, root, nodes, subs, callbacks)
            pt = wintypes.POINT()
            if not u32.GetCursorPos(ctypes.byref(pt)):
                logger.warning("GetCursorPos 失败：%s", ctypes.get_last_error())
                return
            u32.SetForegroundWindow(hwnd)
            cmd = u32.TrackPopupMenu(root, TPM_RETURNCMD | TPM_RIGHTBUTTON,
                                     pt.x, pt.y, 0, hwnd, None)
            u32.PostMessageW(hwnd, WM_NULL, 0, 0)
        except Exception:
            logger.exception("弹出托盘菜单失败")
            cmd = 0
        finally:
            self._destroy_menu_tree(u32, root, subs)
        self._safe(callbacks.get(cmd))

    def _build_nodes(self, u32, parent, nodes, subs, callbacks) -> None:
        """把编译后的节点追加到 ``parent``；子菜单失败只跳过，不影响整张菜单。"""
        position = 0
        for node in nodes:
            if node.kind == "separator":
                if u32.AppendMenuW(parent, MF_SEPARATOR, 0, None):
                    position += 1
                else:
                    logger.warning("追加分隔符失败：%s", ctypes.get_last_error())
                continue
            if node.kind == "submenu":
                sub = u32.CreatePopupMenu()
                if not sub:
                    logger.warning("CreatePopupMenu 失败：%s",
                                   ctypes.get_last_error())
                    continue
                # 先挂到父菜单再填内容：若挂接失败，sub 还是空的，直接销毁即可。
                if not u32.AppendMenuW(parent, MF_POPUP, sub, node.label):
                    logger.warning("挂接子菜单失败：%s（%s）",
                                   node.label, ctypes.get_last_error())
                    u32.DestroyMenu(sub)
                    continue
                subs.append((parent, position, sub))
                position += 1
                self._build_nodes(u32, sub, node.children, subs, callbacks)
                continue
            flags = MF_STRING
            if node.checked is True:
                flags |= MF_CHECKED
            elif node.checked is False:
                flags |= MF_UNCHECKED
            if not u32.AppendMenuW(parent, flags, node.command_id, node.label):
                logger.warning("追加菜单项失败：%s", node.label)
                continue
            position += 1
            if node.callback is not None:
                callbacks[node.command_id] = node.callback

    @staticmethod
    def _destroy_menu_tree(u32, root, subs) -> None:
        """销毁子菜单句柄：先 RemoveMenu 摘下来再 DestroyMenu，避免父菜单重复回收。"""
        for parent, position, handle in reversed(subs):
            try:
                if u32.RemoveMenu(parent, position, MF_BYPOSITION):
                    u32.DestroyMenu(handle)
                else:
                    # 摘不下来就交给父菜单一起销毁（DestroyMenu 会回收挂接的子菜单）。
                    logger.warning("RemoveMenu 失败：%s", ctypes.get_last_error())
            except Exception:
                logger.exception("销毁子菜单失败")
        try:
            u32.DestroyMenu(root)
        except Exception:
            logger.exception("销毁托盘菜单失败")

    @staticmethod
    def _safe(callback) -> None:
        if callback is None:
            return
        try:
            callback()
        except Exception:
            logger.exception("托盘回调失败")
