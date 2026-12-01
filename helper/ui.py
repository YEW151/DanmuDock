"""tkinter 界面：悬浮“弹”按钮 + 小窗（搜索/粘贴/选集/设置）。

只在真正运行 UI 时 import；无 tkinter 的环境不会碰到本模块。
"""

from __future__ import annotations

import json
import logging
import os
import queue
import sys
import re
import subprocess
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from core.dmcache import age_note as cache_age_note
from core.resolver import looks_like_bili_target
from core.search import human_count, web_search_url

from . import __author__, __version__, widgets
from .autostart import supported as autostart_supported
from .app import (GlobalHotkey, HelperError, clean_search_title,
                  marker_should_show, parse_hotkey, pick_best_hit, stream_key,
                  title_episode)
from .fab_place import place_edge_tab
from .local_media import search_keyword
from .ui_texts import idle_texts
# 颜色 / 字号 / 间距 / 字体族只有一处来源：helper/tokens.py
from .tokens import (ACCENT, ACCENT_DARK, BORDER, BORDER_STRONG, BUTTON_BG,
                     BUTTON_BG_ACTIVE, CARD, DANGER,
                     DISABLED, FONT_BODY, FONT_CAPTION, FONT_CODE, FONT_DIALOG,
                     FONT_DISPLAY, FONT_MONO, FONT_TITLE, FONT_UI, HOVER,
                     MUTED, PAGE, SELECT, SPACE_L, SPACE_M, SPACE_S, SPACE_XL,
                     SPACE_XS, SPACE_XXL, STATUS_BG, SURFACE, TEXT, TEXT_ALT,
                     WARN)
from .tokens import OK as OK_COLOR  # noqa: E402 - 旧名沿用，语义同 tokens.OK
from .tokens import THEME_LABELS, theme_accent  # noqa: E402 - 仅设置页外观分类用
from .update import CHANGELOG_URL, RELEASES_URL, REPO_URL, UpdateInfo
from .win_reload import foreground_pid, window_rect_for_pid

logger = logging.getLogger("bili.helper.ui")

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICON_PATH = os.path.join(ROOT_DIR, "assets", "icon.ico")
FAB_ALPHA_OUT = 0.30      # 贴在窗口外：能看见但不抢眼
FAB_ALPHA_IN = 0.16       # 收进窗口内（贴屏幕右沿/最大化）：几乎看不见
FAB_ALPHA_HOVER = 0.90

# 主面板 master-detail（0.7.2 P4）：左列（搜索结果 / 选集）吸收剩余宽度，
# 右列固定宽度，分段按钮常驻、切换只 pack / pack_forget。
SEGMENTS = ("results", "episodes")
SEGMENT_LABELS = {"results": "搜索结果", "episodes": "选集"}
PANEL_ROWS = ("标题", "来源", "条数", "段状态", "缓存")
PANEL_DETAIL_W = 368      # 右栏固定宽度（设计像素）：320 换行宽 + 两侧留白
# 弹窗里该参与 Tab 焦点链的控件类：显式 takefocus=True，别指望平台默认值
TAB_CLASSES = ("Entry", "TEntry", "TCombobox", "Combobox", "Button", "TButton",
               "Checkbutton", "TCheckbutton", "Radiobutton", "TRadiobutton",
               "Treeview", "Listbox", "Text", "TNotebook")

_DPI_READY = False


def enable_dpi_awareness() -> None:
    """进程级 DPI 感知：必须在创建 tk.Tk() 之前调用，失败就静默忽略。

    Win11 上 125%/150% 缩放时，不加这一步 Tk 会把界面按 96 DPI 画好后
    再被系统位图拉伸，字发虚、对话框尺寸也对不上。只影响渲染，
    不改任何窗口逻辑。
    """
    global _DPI_READY
    if _DPI_READY:
        return
    _DPI_READY = True
    try:
        import ctypes
    except Exception:  # noqa: BLE001 - 非 Windows / 精简环境
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:  # noqa: BLE001 - 老系统没有 shcore
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001 - 都失败就当没这回事
        pass


# 设计像素 → 物理像素的倍数。字号用 pt，Tk 会按系统 DPI 放大；
# 而 padx/pady/wraplength/窗口尺寸都是 px，不跟着放就会“字变大、格子不变”。
# 所有间距/尺寸都过一次 _px()，保证 100%/125%/150% 下版面比例一致。
_DESIGN_SCALE = 1.0


def dpi_scale(root) -> float:
    """当前缩放倍数：96 DPI=1.0，125%=1.25，150%=1.5。"""
    try:
        value = float(root.tk.call("tk", "scaling")) / (96.0 / 72.0)
    except (tk.TclError, TypeError, ValueError):
        return 1.0
    return max(1.0, min(value, 2.0))


def _px(value: float) -> int:
    """设计像素换算成物理像素（最小 1px）。"""
    return max(1, int(round(float(value) * _DESIGN_SCALE)))


def _apply_scale(scale: float) -> None:
    """按缩放放大间距令牌。始终从 tokens 基准值算，重复调用不会累乘。"""
    global _DESIGN_SCALE, SPACE_XS, SPACE_S, SPACE_M, SPACE_L, SPACE_XL, SPACE_XXL
    from . import tokens
    _DESIGN_SCALE = scale
    SPACE_XS = _px(tokens.SPACE_XS)
    SPACE_S = _px(tokens.SPACE_S)
    SPACE_M = _px(tokens.SPACE_M)
    SPACE_L = _px(tokens.SPACE_L)
    SPACE_XL = _px(tokens.SPACE_XL)
    SPACE_XXL = _px(tokens.SPACE_XXL)
    widgets.set_space(xs=SPACE_XS, s=SPACE_S, m=SPACE_M, l=SPACE_L,
                      xl=SPACE_XL, xxl=SPACE_XXL)


def _media_label(state) -> str:
    """当前播放显示名：有可用标题用标题，否则用 URL 最后一段文件名。"""
    try:
        title = state.usable_title() if state is not None else ""
    except Exception:
        title = ""
    if title:
        return title
    url = (getattr(state, "url", "") or "").strip()
    if not url:
        return "（未知媒体）"
    path = url.split("?")[0].rstrip("/")
    name = path.rsplit("/", 1)[-1]
    return name or url


def _human_size(size: int) -> str:
    if size >= 1024 * 1024:
        return "%.1f MB" % (size / 1024.0 / 1024.0)
    if size >= 1024:
        return "%.1f KB" % (size / 1024.0)
    return "%d B" % size


def _fmt_count(value) -> str:
    """粉丝/播放数 → 万/亿，列表里别堆一长串数字。"""
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return "0"
    if n >= 100000000:
        return "%.1f 亿" % (n / 100000000.0)
    if n >= 10000:
        return "%.1f 万" % (n / 10000.0)
    return str(n)


class HelperUI:
    FAB_W = 22
    FAB_H = 48

    def __init__(self, app, start_visible: bool = False,
                 start_hidden: bool = False):
        self.app = app
        self._start_visible = start_visible
        self._start_hidden = start_hidden
        self._preview = None
        self._state = None
        self._local = None            # 本地播放（直接双击视频）的 LocalMedia
        self._local_key = ""
        self._tray = None
        self._about_win = None
        self._about_apply = None
        self._about_update = None
        self._latest_update = None
        self._fab_hover = False
        self._fab_idle_alpha = FAB_ALPHA_OUT
        self._fab_dragging = False
        self._fab_moved = False
        self._fab_drag = None
        self._fab_manual = self._saved_offset(app.config.fab_offset)
        if self._fab_manual:
            logger.info("悬浮标签使用记忆位置：%s", self._fab_manual)
        self._fab_reason = None
        self._hits: list = []
        self._match_entry = None
        self._pinyin_key = ""
        self._pinyin_title = ""
        self._auto_search_key = ""
        self._auto_keyword = ""
        self._auto_episode = 0
        self._auto_preview = False
        self._state_key = ""
        self._targets: dict[str, str] = {}   # 目标键 -> 下拉里显示的名字
        self._locals: dict[str, object] = {}
        self._painted_target = ""
        self._auto_retry = False
        self._search_pending = False
        self._restore_tried = False
        self._events: queue.Queue = queue.Queue()

        enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.title("DanmuDock 弹幕坞")
        self.scale = dpi_scale(self.root)
        _apply_scale(self.scale)
        self.root.configure(bg=PAGE)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        if os.path.isfile(ICON_PATH):
            try:
                self.root.iconbitmap(default=ICON_PATH)
            except tk.TclError:
                pass

        self._setup_style()
        self._build_window()
        # 布局建完再定尺寸：内容（含 9pt 说明行）比写死的 680 高时自动长高，
        # 不再把底部卡片裁在状态栏后面。
        self._fit_window(self.root, 1000, 680, 900, 600, key="main",
                         content=self.root)
        self._refresh_filter_state()
        self._build_fab()
        self._menu = self._build_menu()
        self._tray = self._build_tray()
        self._hotkey = GlobalHotkey(app.config.hotkey, self.show)
        self._hotkey_ok = self._hotkey.start()

        app.set_clipboard_reader(self._read_clipboard)
        self.root.withdraw()
        self.root.after(100, self._first_show)
        self.root.after(100, self._drain_events)
        self.root.after(400, self._fab_tick)
        self.root.after(1000, self._tick)
        if getattr(app.config, "auto_update", False):
            # 启动后延迟检查并自动下好安装包，不阻塞首屏；装不装仍由用户点。
            self.root.after(3000, self._auto_check_update)

    # ---- 构建 ----------------------------------------------------------
    @staticmethod
    def _btn(parent, text, command, primary=False):
        return widgets.button(parent, text, command, primary=primary)

    def _ui_state_path(self) -> str:
        return os.path.join(self.app.config.runtime_dir, "ui.json")

    def _ui_state(self) -> dict:
        try:
            with open(self._ui_state_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _remember_geometry(self, win, key: str) -> None:
        """窗口被移动/缩放后记住尺寸，下次按同一位置打开。"""
        if not key:
            return

        def save():
            try:
                state = self._ui_state()
                state[key] = win.winfo_geometry()
                path = self._ui_state_path()
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(state, f, ensure_ascii=False)
            except OSError:
                logger.debug("保存窗口尺寸失败", exc_info=True)

        def on_configure(event):
            if event.widget is not win:
                return
            job = getattr(win, "_geo_job", None)
            if job:
                try:
                    win.after_cancel(job)
                except tk.TclError:
                    pass
            win._geo_job = win.after(800, save)

        win.bind("<Configure>", on_configure)

    def _fit_window(self, win, width: int, height: int,
                    min_width: int = 0, min_height: int = 0,
                    key: str | None = None, content=None) -> None:
        """自适应：有记忆尺寸就恢复；否则按内容高度和屏幕夹紧并居中。

        传进来的 width/height/min_* 都是设计像素，按当前 DPI 缩放后再用；
        content 的实际需求尺寸永远优先——宁可窗口大一点，也不裁内容。
        """
        sw = max(640, win.winfo_screenwidth())
        sh = max(480, win.winfo_screenheight())
        max_w = max(320, sw - _px(80))
        max_h = max(240, sh - _px(120))
        req_w = req_h = 0
        if content is not None:
            try:
                win.update_idletasks()
                req_w = content.winfo_reqwidth()
                req_h = content.winfo_reqheight() + _px(12)
            except tk.TclError:
                req_w = req_h = 0
        base_w = _px(width) if width else req_w
        base_h = _px(height) if height else req_h
        base_w = max(base_w, req_w)
        base_h = max(base_h, req_h)
        min_w = min(_px(min_width), max_w) if min_width else 0
        min_h = min(_px(min_height), max_h) if min_height else 0
        w = max(min_w, min(int(base_w), max_w))
        h = max(min_h, min(int(base_h), max_h))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 20)
        saved = self._ui_state().get(key) if key else None
        if isinstance(saved, str):
            m = re.fullmatch(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", saved)
            if m:
                sw2, sh2, sx, sy = (int(g) for g in m.groups())
                w = max(min_w, min(sw2, max_w))
                h = max(min_h, min(sh2, max_h))
                x = max(0, min(sx, sw - w))
                y = max(0, min(sy, sh - h))
                # 旧尺寸可能是在 100% 下存的；换到高 DPI 后按内容重新撑开
                w = max(w, min(req_w, max_w))
                h = max(h, min(req_h, max_h))
        win.geometry("%dx%d+%d+%d" % (w, h, x, y))
        if min_w or min_h:
            win.minsize(min_w or 200, min_h or 160)
        if key:
            self._remember_geometry(win, key)

    def _card(self, parent):
        # 下留白用缩放后的 SPACE_M，与改前的物理像素一致
        return widgets.card(parent, pack=True, pady=(0, SPACE_M))

    def _setup_style(self) -> None:
        """ttk 只用于结果表格；换成 clam 主题才能改行高/底色。"""
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Results.Treeview", background=CARD, fieldbackground=CARD,
                        foreground=TEXT, rowheight=_px(30), borderwidth=0,
                        font=(FONT_UI, FONT_BODY))
        style.configure("Results.Treeview.Heading", background=STATUS_BG,
                        foreground=MUTED, relief="flat",
                        font=(FONT_UI, FONT_CAPTION))
        style.map("Results.Treeview",
                  background=[("selected", SELECT)],
                  foreground=[("selected", TEXT)])
        style.layout("Results.Treeview", [("Results.Treeview.treearea", {"sticky": "nswe"})])
        style.configure("TScrollbar", background=STATUS_BG, troughcolor=PAGE,
                        bordercolor=BORDER, arrowcolor=TEXT_ALT,
                        lightcolor=STATUS_BG, darkcolor=BORDER_STRONG)

    def _apply_theme_live(self, name: str) -> None:
        """立即换色：改 tokens/ui 的调色板常量，再走一遍现有控件树改色。

        不重建界面——重建会丢搜索结果的滚动位置和选中行，也更容易出岔子。
        """
        from . import tokens
        module = sys.modules[__name__]
        old = {key: getattr(module, key) for key in tokens._PALETTE_KEYS}
        tokens.apply_theme(name)
        new = {key: getattr(tokens, key) for key in tokens._PALETTE_KEYS}
        mapping = {}
        for key in tokens._PALETTE_KEYS:
            if old[key].lower() != new[key].lower():
                mapping[old[key].lower()] = new[key]
        for key in tokens._PALETTE_KEYS:
            setattr(module, key, new[key])
        if mapping:
            self._recolor_tree(self.root, mapping)
        self._setup_style()

    @staticmethod
    def _recolor_tree(widget, mapping) -> None:
        if getattr(widget, "_theme_swatch", False):
            return
        for option in ("bg", "fg", "activebackground", "activeforeground",
                       "highlightbackground", "highlightcolor", "selectcolor",
                       "insertbackground", "disabledforeground"):
            try:
                current = str(widget.cget(option)).lower()
            except tk.TclError:
                continue
            target = mapping.get(current)
            if not target:
                continue
            try:
                widget.configure(**{option: target})
            except tk.TclError:
                pass
        try:
            children = widget.winfo_children()
        except tk.TclError:
            return
        for child in children:
            HelperUI._recolor_tree(child, mapping)

    def _build_window(self) -> None:
        self.root.configure(bg=PAGE)

        # ---- 顶栏 ----
        header = tk.Frame(self.root, bg=CARD)
        header.pack(fill="x")
        logo = tk.Label(header, text="弹", bg=ACCENT, fg="white",
                        font=(FONT_UI, FONT_DISPLAY, "bold"), width=2, height=1)
        logo.pack(side="left", padx=(SPACE_XL, SPACE_M), pady=SPACE_M)
        title_box = tk.Frame(header, bg=CARD)
        title_box.pack(side="left")
        tk.Label(title_box, text="弹幕助手", bg=CARD, fg=TEXT,
                 font=(FONT_UI, FONT_DISPLAY, "bold")).pack(anchor="w")
        tk.Label(title_box, text="DanmuDock 弹幕坞", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(anchor="w")
        self.conn_var = tk.StringVar(value="未连接")
        self.conn_label = tk.Label(header, textvariable=self.conn_var, bg=CARD,
                                   fg=MUTED, font=(FONT_UI, FONT_BODY))
        self.conn_label.pack(side="right", padx=(0, SPACE_XL))
        self.settings_link = tk.Label(header, text="设置", bg=CARD, fg=MUTED,
                                      font=(FONT_UI, FONT_BODY), cursor="hand2",
                                      padx=SPACE_M)
        self.settings_link.pack(side="right", padx=(0, SPACE_M))
        self.settings_link.bind("<Button-1>", lambda _e: self.open_settings())
        self.settings_link.bind("<Enter>", lambda _e: self.settings_link.configure(fg=ACCENT))
        self.settings_link.bind("<Leave>", lambda _e: self.settings_link.configure(fg=MUTED))
        self.about_link = tk.Label(header, text="关于", bg=CARD, fg=MUTED,
                                   font=(FONT_UI, FONT_BODY), cursor="hand2",
                                   padx=SPACE_M)
        self.about_link.pack(side="right", padx=(0, 0))
        self.about_link.bind("<Button-1>", lambda _e: self.open_about())
        self.about_link.bind("<Enter>", lambda _e: self.about_link.configure(fg=ACCENT))
        self.about_link.bind("<Leave>", lambda _e: self.about_link.configure(fg=MUTED))
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")

        # ---- 状态栏 ----
        status = tk.Frame(self.root, bg=STATUS_BG)
        status.pack(side="bottom", fill="x")
        self.status_var = tk.StringVar(value="就绪")
        tk.Label(status, textvariable=self.status_var, bg=STATUS_BG, fg=TEXT_ALT,
                 anchor="w", padx=SPACE_XL, pady=SPACE_S,
                 font=(FONT_UI, FONT_CAPTION)).pack(fill="x")

        body = tk.Frame(self.root, bg=PAGE)
        body.pack(fill="both", expand=True, padx=SPACE_XL, pady=SPACE_L)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=0, minsize=_px(PANEL_DETAIL_W))

        left = tk.Frame(body, bg=PAGE)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, SPACE_M))
        right = tk.Frame(body, bg=PAGE)
        right.grid(row=0, column=1, sticky="nsew", padx=(SPACE_M, 0))

        # ---- 左：当前播放 ----
        card = self._card(left)
        self.play_card = card
        tk.Label(card, text="当前播放", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(anchor="w", padx=SPACE_L, pady=(SPACE_M, 0))
        self.target_frame = tk.Frame(card, bg=CARD)
        self.target_var = tk.StringVar(value="")
        self.target_box = ttk.Combobox(self.target_frame, textvariable=self.target_var,
                                       state="readonly", width=34,
                                       font=(FONT_UI, FONT_CAPTION))
        self.target_box.pack(side="left")
        self.target_box.bind("<<ComboboxSelected>>", self._on_target_pick)
        tk.Label(self.target_frame, text="切换播放器", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="right", padx=(SPACE_S, 0))
        self.media_var = tk.StringVar(value="（等待投屏）")
        tk.Label(card, textvariable=self.media_var, bg=CARD, fg=TEXT, anchor="w",
                 wraplength=_px(520), justify="left",
                 font=(FONT_UI, FONT_DISPLAY, "bold")).pack(fill="x", padx=SPACE_L, pady=(SPACE_XS, 0))
        self.url_var = tk.StringVar(value="")
        self.url_label = tk.Label(card, textvariable=self.url_var, bg=CARD,
                                  fg=MUTED, anchor="w", justify="left",
                                  wraplength=_px(520), font=(FONT_UI, FONT_CAPTION))
        self.url_label.pack(fill="x", padx=SPACE_L, pady=(SPACE_XS, 0))
        self.state_var = tk.StringVar(value="")
        tk.Label(card, textvariable=self.state_var, bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(anchor="w", padx=SPACE_L, pady=(SPACE_XS, SPACE_M))

        self.suggest_frame = tk.Frame(card, bg=CARD)
        self.suggest_var = tk.StringVar(value="")
        self.suggest_label = tk.Label(self.suggest_frame, textvariable=self.suggest_var,
                                      bg=CARD, fg=OK_COLOR, anchor="w",
                                      wraplength=_px(360), justify="left",
                                      font=(FONT_UI, FONT_CAPTION))
        self.suggest_label.pack(side="left", fill="x", expand=True)
        self.suggest_btn = self._btn(self.suggest_frame, "用片名搜", self._on_search)
        self.suggest_btn.pack(side="right")

        self.match_frame = tk.Frame(card, bg=CARD)
        self.match_var = tk.StringVar(value="")
        self.match_label = tk.Label(self.match_frame, textvariable=self.match_var,
                                    bg=CARD, fg=OK_COLOR, anchor="w",
                                    wraplength=_px(360), justify="left",
                                    font=(FONT_UI, FONT_CAPTION))
        self.match_label.pack(side="left", fill="x", expand=True)
        self.match_btn = self._btn(self.match_frame, "加载上次匹配",
                                   self._on_load_match)
        self.match_btn.pack(side="right")

        # ---- 左：搜索 ----
        card = self._card(left)
        card.pack_configure(fill="both", expand=True)
        tk.Label(card, text="搜索片名，或粘贴 B 站链接 / BV / ep / ss / 分享文本",
                 bg=CARD, fg=MUTED, font=(FONT_UI, FONT_CAPTION),
                 anchor="w").pack(fill="x", padx=SPACE_L, pady=(SPACE_M, SPACE_S))
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=SPACE_L)
        self.input = tk.Entry(row, font=(FONT_UI, FONT_BODY), bd=0, relief="flat",
                              bg=SURFACE, fg=TEXT, insertbackground=TEXT,
                              highlightthickness=1, highlightbackground=BORDER,
                              highlightcolor=ACCENT)
        self.input.pack(side="left", fill="x", expand=True, ipady=SPACE_S)
        self._bind_key(self.input, "search", self._on_search)
        self.search_btn = self._btn(row, "搜索", self._on_search, primary=True)
        self.search_btn.configure(font=(FONT_UI, FONT_TITLE, "bold"), padx=SPACE_XXL, pady=SPACE_S)
        self.search_btn.pack(side="right", padx=(SPACE_S, 0))
        self.web_btn = self._btn(row, "网页搜索", self._on_web_search)
        self.web_btn.configure(font=(FONT_UI, FONT_BODY), padx=SPACE_M, pady=SPACE_S)
        self.web_btn.pack(side="right", padx=(SPACE_S, 0))
        self.paste_btn = self._btn(row, "粘贴", self._on_paste)
        self.paste_btn.configure(font=(FONT_UI, FONT_BODY), padx=SPACE_L, pady=SPACE_S)
        self.paste_btn.pack(side="right", padx=(SPACE_S, 0))

        self.info_var = tk.StringVar(value="")
        self.info_label = tk.Label(card, textvariable=self.info_var, bg=CARD, fg=TEXT_ALT,
                                   anchor="w", wraplength=_px(520), justify="left",
                                   font=(FONT_UI, FONT_CAPTION))
        self.info_label.pack(fill="x", padx=SPACE_L, pady=(SPACE_S, 0))
        # 信息行与分段区之间的分隔线：没有它，摘要和表格像连在一起
        tk.Frame(card, bg=BORDER, height=1).pack(fill="x", pady=(SPACE_S, 0))
        # 内联提示条：挂在左栏顶部（header 与 body 之间），默认不显示，4 秒自动收起
        self.notice_holder = tk.Frame(left, bg=PAGE)

        # 分段控件（常驻）：结果表格与选集两块都建好，切换不销毁不重建
        self.seg_bar = tk.Frame(card, bg=CARD)
        self.seg_bar.pack(fill="x", padx=SPACE_L, pady=(SPACE_S, 0))
        self._segment = SEGMENTS[0]
        self._segment_frames = {}
        self.seg_buttons = {}
        for name in SEGMENTS:
            button = widgets.button(self.seg_bar, SEGMENT_LABELS[name],
                                    lambda n=name: self._show_segment(n))
            button.configure(font=(FONT_UI, FONT_CAPTION), padx=SPACE_L,
                             pady=SPACE_XS, highlightthickness=0)
            button.pack(side="left", padx=(0, SPACE_S))
            self.seg_buttons[name] = button
        # 分段条下沿：tab 条与内容区之间的界线
        tk.Frame(card, bg=BORDER, height=1).pack(fill="x", pady=(SPACE_S, 0))

        # 结果表格
        self.result_frame = tk.Frame(card, bg=CARD)
        self.result_tree = ttk.Treeview(
            self.result_frame,
            columns=("title", "source", "info", "danmaku"),
            show="headings", style="Results.Treeview", height=8)
        for col, text, width, anchor in (
                ("title", "标题", _px(330), "w"),
                ("source", "来源", _px(80), "center"),
                ("info", "集数 / 时长", _px(150), "w"),
                ("danmaku", "弹幕", _px(80), "center")):
            self.result_tree.heading(col, text=text, anchor=anchor)
            self.result_tree.column(col, width=width, anchor=anchor,
                                    stretch=(col == "title"))
        rscroll = ttk.Scrollbar(self.result_frame, orient="vertical",
                                command=self.result_tree.yview)
        self.result_tree.configure(yscrollcommand=rscroll.set)
        self.result_tree.pack(side="left", fill="both", expand=True)
        rscroll.pack(side="right", fill="y")
        self.result_tree.bind("<Double-Button-1>", self._on_pick_result)
        self.result_tree.bind("<Return>", self._on_pick_result)
        # 空状态盖在表格中间：有没有结果显示由 _refresh_empty_states 统一管
        self.results_empty = tk.Label(self.result_frame,
                                      text=widgets.empty_text("results"),
                                      bg=CARD, fg=MUTED, justify="left",
                                      wraplength=_px(300),
                                      font=(FONT_UI, FONT_BODY))

        # 选集
        self.list_frame = tk.Frame(card, bg=CARD)
        tk.Label(self.list_frame, text="选集", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(anchor="w", pady=(SPACE_S, SPACE_XS))
        self.episode_list = tk.Listbox(self.list_frame, height=8, bd=0,
                                       relief="flat", bg=CARD, fg=TEXT,
                                       selectbackground=SELECT,
                                       selectforeground=TEXT,
                                       font=(FONT_UI, FONT_BODY), highlightthickness=0,
                                       activestyle="none")
        escroll = ttk.Scrollbar(self.list_frame, orient="vertical",
                                command=self.episode_list.yview)
        self.episode_list.configure(yscrollcommand=escroll.set)
        self.episode_list.pack(side="left", fill="both", expand=True)
        escroll.pack(side="right", fill="y")
        self.episode_list.bind("<Double-Button-1>", lambda e: self._on_load())
        self.episodes_empty = tk.Label(self.list_frame,
                                       text=widgets.empty_text("episodes"),
                                       bg=CARD, fg=MUTED, justify="left",
                                       wraplength=_px(300),
                                       font=(FONT_UI, FONT_BODY))

        self._segment_frames = {"results": self.result_frame,
                                "episodes": self.list_frame}
        self._show_segment(self._segment)
        self._refresh_empty_states()

        # ---- 右：加载状态（固定宽度右栏顶部，分段/搜索切换都不动它） ----
        self.status_card, status_body = widgets.section(
            right, "加载状态", "当前这集从哪来、几段正常",
            padx=0, pady=(0, SPACE_M), hint_wrap=_px(320))
        self.status_vars = {}
        self.status_labels = {}
        for label in PANEL_ROWS:
            line = tk.Frame(status_body, bg=CARD)
            line.pack(fill="x", pady=(0, SPACE_XS))
            tk.Label(line, text=label, bg=CARD, fg=MUTED, width=5, anchor="w",
                     font=(FONT_UI, FONT_CAPTION)).pack(side="left")
            var = tk.StringVar(value="—")
            value = tk.Label(line, textvariable=var, bg=CARD, fg=TEXT_ALT,
                             anchor="w", justify="left",
                             wraplength=_px(320) - _px(56),
                             font=(FONT_UI, FONT_CAPTION))
            value.pack(side="left", fill="x", expand=True)
            self.status_vars[label] = var
            self.status_labels[label] = value
        self._render_status(None)

        # ---- 右：已选弹幕 ----
        card = self._card(right)
        head = tk.Frame(card, bg=CARD)
        head.pack(fill="x", padx=SPACE_L, pady=(SPACE_M, SPACE_XS))
        tk.Label(head, text="已选弹幕", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left")
        filter_link = tk.Label(head, text="弹幕过滤", bg=CARD, fg=MUTED,
                               font=(FONT_UI, FONT_CAPTION), cursor="hand2", padx=SPACE_XS)
        filter_link.pack(side="right")
        filter_link.bind("<Button-1>", lambda _e: self.open_filters())
        filter_link.bind("<Enter>", lambda _e: filter_link.configure(fg=ACCENT))
        filter_link.bind("<Leave>", lambda _e: filter_link.configure(fg=MUTED))
        list_link = tk.Label(head, text="弹幕列表", bg=CARD, fg=MUTED,
                             font=(FONT_UI, FONT_CAPTION), cursor="hand2", padx=SPACE_XS)
        list_link.pack(side="right", padx=(0, SPACE_XS))
        list_link.bind("<Button-1>", lambda _e: self.open_danmaku_list())
        list_link.bind("<Enter>", lambda _e: list_link.configure(fg=ACCENT))
        list_link.bind("<Leave>", lambda _e: list_link.configure(fg=MUTED))
        self.sel_title_var = tk.StringVar(value="未加载")
        tk.Label(card, textvariable=self.sel_title_var, bg=CARD, fg=TEXT,
                 anchor="w", wraplength=_px(320), justify="left",
                 font=(FONT_UI, FONT_DIALOG, "bold")).pack(fill="x", padx=SPACE_L)
        self.sel_url_var = tk.StringVar(value="")
        tk.Label(card, textvariable=self.sel_url_var, bg=CARD, fg=MUTED,
                 anchor="w", wraplength=_px(320), justify="left",
                 font=(FONT_UI, FONT_CAPTION)).pack(fill="x", padx=SPACE_L, pady=(SPACE_XS, SPACE_XS))
        self.filter_state_var = tk.StringVar(value="")
        tk.Label(card, textvariable=self.filter_state_var, bg=CARD, fg=MUTED,
                 anchor="w", wraplength=_px(320), justify="left",
                 font=(FONT_UI, FONT_CAPTION)).pack(fill="x", padx=SPACE_L, pady=(0, SPACE_S))
        tk.Frame(card, bg=BORDER, height=1).pack(fill="x", padx=SPACE_L)

        tk.Label(card, text="弹幕偏移（延迟）", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(anchor="w", padx=SPACE_L, pady=(SPACE_M, SPACE_XS))
        sync_row = tk.Frame(card, bg=CARD)
        sync_row.pack(fill="x", padx=SPACE_L)
        self.sync_var = tk.StringVar(value="+0.0s")
        self.sync_entry = tk.Entry(sync_row, textvariable=self.sync_var, width=9,
                                   bd=0, relief="flat", bg=SURFACE, fg=TEXT,
                                   insertbackground=TEXT, justify="center",
                                   highlightthickness=1,
                                   highlightbackground=BORDER,
                                   highlightcolor=ACCENT,
                                   font=(FONT_UI, FONT_BODY))
        self.sync_entry.pack(side="left", ipady=SPACE_XS)
        self._bind_key(self.sync_entry, "offset", self._on_sync_entry)
        tk.Label(sync_row, text="正 = 延后", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left", padx=(SPACE_S, 0))

        steps = tk.Frame(card, bg=CARD)
        steps.pack(fill="x", padx=SPACE_L, pady=(SPACE_S, 0))
        for label, delta in (("-5", -5), ("-1", -1), ("+1", 1), ("+5", 5)):
            btn = self._btn(steps, label, lambda d=delta: self._nudge_sync(d))
            btn.configure(padx=SPACE_M, pady=SPACE_XS, font=(FONT_UI, FONT_BODY))
            btn.pack(side="left", padx=(0, SPACE_S))
        reset = self._btn(steps, "归零", self._on_sync_reset)
        reset.configure(padx=SPACE_M, pady=SPACE_XS, font=(FONT_UI, FONT_BODY))
        reset.pack(side="left")

        actions = tk.Frame(card, bg=CARD)
        actions.pack(fill="x", padx=SPACE_L, pady=(SPACE_M, SPACE_M))
        self.load_btn = self._btn(actions, "加载", self._on_load, primary=True)
        self.load_btn.configure(padx=SPACE_XL, pady=SPACE_S, font=(FONT_UI, FONT_TITLE, "bold"))
        self.load_btn.pack(side="left")
        self.close_btn = self._btn(actions, "关闭弹幕", self._on_close)
        self.close_btn.configure(padx=SPACE_M, pady=SPACE_S, font=(FONT_UI, FONT_BODY))
        self.close_btn.pack(side="left", padx=(SPACE_S, 0))
        self.menu_button = tk.Menubutton(actions, text="⋯", relief="flat", bd=0,
                                         bg=CARD, fg=MUTED, cursor="hand2",
                                         font=(FONT_UI, FONT_TITLE), padx=SPACE_S)
        self.menu_button.pack(side="right")

        # ---- 右：使用提示 ----
        card = self._card(right)
        tk.Label(card, text="怎么用", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(anchor="w", padx=SPACE_L,
                                                    pady=(SPACE_M, SPACE_XS))
        for line in ("1. 投屏后这里显示正在播的视频",
                     "2. 搜片名，双击结果（番剧先选集）",
                     "3. 弹幕没对上就调偏移，按视频记住"):
            tk.Label(card, text=line, bg=CARD, fg=TEXT_ALT, anchor="w",
                     justify="left", wraplength=_px(320),
                     font=(FONT_UI, FONT_CAPTION)).pack(fill="x", padx=SPACE_L,
                                                        pady=(0, SPACE_XS))
        tk.Frame(card, bg=CARD, height=_px(10)).pack()

        self.suggest_frame.pack(fill="x", padx=SPACE_L, pady=(0, SPACE_M))
        self.suggest_frame.pack_forget()

    def _paint_empty(self, label, show: bool) -> None:
        """空状态：没内容时盖在列表正中，有内容时收起来（不 destroy）。"""
        try:
            if show:
                label.place(relx=0.5, rely=0.5, anchor="center")
            else:
                label.place_forget()
        except tk.TclError:
            pass

    def _refresh_empty_states(self) -> None:
        """结果 / 选集两处空状态跟着数据显隐；弹幕列表的空状态在自己窗口里管。"""
        hits = list(self._hits or [])
        self._paint_empty(self.results_empty, not hits)
        try:
            empty_episodes = self.episode_list.size() == 0
        except tk.TclError:
            empty_episodes = True
        self._paint_empty(self.episodes_empty, empty_episodes)

    def _paint_segments(self) -> None:
        """选中分段用主色（白字），其余用浅底——按钮常驻，只改配色不重建。"""
        for name, button in self.seg_buttons.items():
            active = name == self._segment
            button.configure(bg=ACCENT if active else BUTTON_BG,
                             fg="white" if active else TEXT,
                             activebackground=(ACCENT_DARK if active
                                               else BUTTON_BG_ACTIVE),
                             activeforeground="white" if active else TEXT)

    def _show_segment(self, name: str) -> None:
        """切主面板分段：只 pack / pack_forget，不销毁不重建。

        结果表格与选集列表一直活着，切回来时选中行、滚动位置都还在。
        """
        if name not in self._segment_frames:
            return
        self._segment = name
        self._paint_segments()
        widgets.switch_segment(self._segment_frames, name,
                               {"pady": (0, SPACE_S)})

    def _render_status(self, result, age_text: str = "") -> None:
        """把 LoadResult 写进右栏状态块：只改 StringVar，不动控件。"""
        for label, text in widgets.panel_status(result, age_text):
            var = self.status_vars.get(label)
            if var is not None:
                var.set(text)
        note = self.status_labels.get("段状态")
        if note is not None:
            note.configure(fg=WARN if widgets.panel_level(result) == "warn"
                           else TEXT_ALT)

    def _build_fab(self) -> None:
        self.fab = tk.Toplevel(self.root)
        self.fab.overrideredirect(True)
        self.fab.attributes("-topmost", True)
        self.fab.attributes("-alpha", FAB_ALPHA_OUT)
        self.fab.configure(bg=ACCENT, cursor="hand2")
        self.fab_label = tk.Label(self.fab, text="弹\n幕", bg=ACCENT,
                                  fg="white", justify="center",
                                  font=(FONT_UI, FONT_CAPTION),
                                  cursor="hand2")
        self.fab_label.pack(fill="both", expand=True)
        self.fab.geometry("%dx%d" % (_px(self.FAB_W), _px(self.FAB_H)))
        for widget in (self.fab, self.fab_label):
            widget.bind("<ButtonPress-1>", self._fab_press)
            widget.bind("<B1-Motion>", self._fab_motion)
            widget.bind("<ButtonRelease-1>", self._fab_release)
            widget.bind("<Enter>", self._fab_enter)
            widget.bind("<Leave>", self._fab_leave)
        self.fab.withdraw()

    def _fab_enter(self, _event=None) -> None:
        self._fab_hover = True
        try:
            self.fab.attributes("-alpha", FAB_ALPHA_HOVER)
        except tk.TclError:
            pass

    def _fab_leave(self, _event=None) -> None:
        self._fab_hover = False
        try:
            self.fab.attributes("-alpha", self._fab_idle_alpha)
        except tk.TclError:
            pass

    def _tray_menu_entries(self) -> list:
        """托盘菜单 spec：文案/层级/勾选由 win_tray.tray_menu_spec 定义。

        这里只填动作回调（仍走 ``self._post`` 投递给 Tk 线程）；整体赋值给
        ``tray.menu`` 即生效，托盘线程下次右键重读。
        """
        from .win_tray import tray_menu_spec
        return tray_menu_spec(self.app.config, {
            "open_panel": self.show,
            "settings": lambda: self._post(self.open_settings),
            "toggle_cast_autostart": lambda: self._post(
                self._toggle_cast, "cast_autostart", "投屏时自动启动"),
            "toggle_cast_popup": lambda: self._post(
                self._toggle_cast, "cast_popup", "投屏时弹出面板"),
            "log_viewer": lambda: self._post(self.open_log_viewer),
            "open_log": lambda: self._post(self._open_log),
            "open_dir": lambda: self._post(self._open_dir),
            "clean_cache": lambda: self._post(self.open_cache_cleaner),
            "reset_fab": lambda: self._post(self._reset_fab),
            "about": lambda: self._post(self.open_about),
            "restart": lambda: self._post(self.app.restart),
            "uninstall": lambda: self._post(self._confirm_uninstall, False),
            "quit": lambda: self._post(self.quit),
        })

    def _refresh_tray_menu(self) -> None:
        """配置变了就整体替换 tray.menu，保证下次右键的标签/勾选是最新的。"""
        tray = getattr(self, "_tray", None)
        if tray is None:
            return
        try:
            tray.menu = self._tray_menu_entries()
        except Exception:
            logger.exception("刷新托盘菜单失败")

    def _toggle_cast(self, key: str, label: str) -> None:
        """托盘一键开关：写配置并立刻刷新菜单勾选（在 Tk 线程里跑）。"""
        new = not bool(getattr(self.app.config, key, False))
        try:
            self.app.update_settings({key: new})
        except HelperError as e:
            self._set_status("保存失败：%s" % e)
            return
        self._set_status("%s：%s" % (label, "开" if new else "关"))
        self._refresh_tray_menu()

    def _build_tray(self):
        if os.name != "nt":
            return None
        try:
            from .win_tray import TrayIcon
        except Exception:
            logger.exception("托盘模块不可用")
            return None
        tray = TrayIcon("DanmuDock 弹幕坞 · 弹幕助手", self._tray_menu_entries(),
                        on_activate=self.show,
                        icon_path=ICON_PATH)
        if not tray.start():
            return None
        return tray

    def _build_menu(self):
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="设置…", command=self.open_settings)
        menu.add_command(label="弹幕过滤…", command=self.open_filters)
        menu.add_command(label="查看日志…", command=self.open_log_viewer)
        menu.add_command(label="打开日志文件", command=self._open_log)
        menu.add_command(label="打开数据目录", command=self._open_dir)
        menu.add_command(label="导出 ASS…", command=self._export_ass)
        menu.add_command(label="打开 ASS 目录", command=self._open_ass_dir)
        menu.add_command(label="清理缓存…", command=self.open_cache_cleaner)
        menu.add_command(label="强制刷新弹幕（忽略缓存）",
                         command=self._on_force_reload)
        menu.add_command(label="重启", command=self.app.restart)
        menu.add_separator()
        menu.add_command(label="卸载 DanmuDock…", command=lambda: self._confirm_uninstall(False))
        menu.add_command(label="关于", command=self.open_about)
        menu.add_command(label="退出", command=self.quit)
        self.menu_button.configure(menu=menu)
        return menu

    # ---- 生命周期 ------------------------------------------------------
    def run(self) -> None:
        self.root.mainloop()

    def _first_show(self) -> None:
        self.app.refresh_state(force=True)
        if self._start_hidden:
            self.root.withdraw()
            return
        if self._start_visible or not self.app.is_playing:
            self._show_now()
            self._maybe_auto_search()
        else:
            # 投屏拉起但不弹面板：只留小标签，自动搜索照跑（用户要的“不弹也搜”）。
            self._place_fab()
            self._maybe_auto_search()

    def _tick(self) -> None:
        try:
            self.app.tick()
            self._tick_local()
            self._check_show_request()
        except Exception:
            logger.exception("tick 失败")
        finally:
            try:
                self.root.after(1000, self._tick)
            except tk.TclError:
                pass

    def _check_show_request(self) -> None:
        """第二次启动（单实例已存在）会写标记文件；这里消费并按来源决定是否弹面板。

        投屏拉起时标记里写 ``cast``：``cast_popup=false`` 就只当一次“有投屏了”，
        保持后台（自动搜索照常），不把窗口怼到正在播的视频前面。
        """
        flag = getattr(self.app.config, "show_path", "")
        if not flag or not os.path.exists(flag):
            return
        try:
            with open(flag, "r", encoding="utf-8") as f:
                kind = f.read(32).strip()
        except OSError:
            kind = ""
        try:
            os.unlink(flag)
        except OSError:
            return
        if not marker_should_show(self.app.config, kind):
            logger.info("投屏拉起，但“投屏时自动弹面板”已关，保持后台")
            return
        self.show()

    def _post(self, fn, *args) -> None:
        self._events.put((fn, args))

    def _drain_events(self) -> None:
        while True:
            try:
                fn, args = self._events.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args)
            except Exception:
                logger.exception("UI 事件处理失败")
        try:
            self.root.after(100, self._drain_events)
        except tk.TclError:
            pass

    def show(self) -> None:
        """线程安全：热键线程/HTTP 线程也可以调用（只入队）。"""
        self._post(self._show_now)
        self._post(self._maybe_auto_search, True)   # 点悬浮窗=刷新当前视频
        self._post(self._maybe_local_search, True)

    def _surface(self) -> None:
        """面板本来就在显示时才提到前面；后台自动流程（换集自动搜）不抢屏。"""
        try:
            if self.root.state() == "normal":
                self._show_now()
        except tk.TclError:
            pass

    def _show_now(self) -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.attributes("-topmost", True)
            self.root.after(1200, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass
        self.input.focus_set()

    def _msg_parent(self):
        """messagebox 的 parent：主窗收在托盘时给 None，免得提示框也跟着藏起来。"""
        try:
            return self.root if self.root.state() != "withdrawn" else None
        except tk.TclError:
            return None

    def _pop_dialog(self, win) -> None:
        """从托盘/后台打开对话框时把窗口真正摆到前台。

        两个坑一起处理：
        - 主窗收在托盘（withdrawn）时不给对话框挂 transient——部分平台上
          transient 子窗会跟着 owner 一起隐藏，看起来就是“点了设置/查看日志没反应”；
        - 新窗口没有焦点，会被全屏播放器压在下面，所以显式 lift + 短暂置顶。
        """
        try:
            if self.root.state() != "withdrawn":
                win.transient(self.root)
            else:
                win.transient()
        except tk.TclError:
            pass
        try:
            win.deiconify()
            win.lift()
            win.attributes("-topmost", True)

            def drop_topmost() -> None:
                try:
                    win.attributes("-topmost", False)
                except tk.TclError:
                    pass

            win.after(300, drop_topmost)
            win.focus_force()
        except tk.TclError:
            pass
        self._bind_dialog_keys(win)

    def _bind_key(self, widget, context: str, handler) -> None:
        """输入框回车：走 ``widgets.key_action``，主键盘与小键盘回车都认。

        只拦回车；其它键返回 None 交回 Tk，不影响字符输入和 Tab。
        """
        def on_key(event):
            if widgets.key_action(context, getattr(event, "keysym", "")) is None:
                return None
            try:
                handler()
            except Exception:  # noqa: BLE001 - 回车不能把界面带崩
                logger.exception("回车动作失败：%s", context)
            return "break"

        for sequence in ("<Return>", "<KP_Enter>"):
            try:
                widget.bind(sequence, on_key, add="+")
            except tk.TclError:
                pass

    def _bind_dialog_keys(self, win) -> None:
        """弹窗键盘：Esc 关窗、回车走主操作（窗口上挂 ``primary_action``）。

        只认这两个键，Tab / 方向键 / 字符输入全部交回 Tk，不改默认焦点链。
        """
        def on_key(event):
            action = widgets.key_action("dialog", getattr(event, "keysym", ""))
            if action is None:
                return None
            if action == "close":
                try:
                    win.destroy()
                except tk.TclError:
                    pass
                return "break"
            primary = getattr(win, "primary_action", None)
            if primary is None:
                return None
            try:
                primary()
            except Exception:
                logger.exception("弹窗主操作失败")
            return "break"

        for sequence in ("<Escape>", "<Return>", "<KP_Enter>"):
            try:
                win.bind(sequence, on_key, add="+")
            except tk.TclError:
                pass
        self._ensure_tab_order(win)

    def _focus_first_input(self, win) -> None:
        """弹窗打开后把焦点交给当前可见页的第一个输入框；没有就留给窗口本身。

        只沿「已被布局管理」的子树找，避免焦点落到隐藏页的控件上（设置页切类时）。
        """
        try:
            win.update_idletasks()
        except tk.TclError:
            return
        queue = [win]
        while queue:
            parent = queue.pop(0)
            try:
                children = parent.winfo_children()
            except tk.TclError:
                continue
            for child in children:
                try:
                    if not child.winfo_manager():
                        continue
                    cls = child.winfo_class()
                except tk.TclError:
                    continue
                if cls in ("Entry", "TEntry", "TCombobox", "Combobox"):
                    try:
                        child.focus_set()
                    except tk.TclError:
                        pass
                    return
                queue.append(child)
        try:
            win.focus_set()
        except tk.TclError:
            pass

    def _ensure_tab_order(self, win) -> None:
        """弹窗里能聚焦的控件显式 ``takefocus=True``，Tab 一定走得到。"""
        stack = [win]
        while stack:
            parent = stack.pop()
            try:
                children = parent.winfo_children()
            except tk.TclError:
                continue
            for child in children:
                try:
                    cls = child.winfo_class()
                    current = str(child.cget("takefocus")).strip().lower()
                except tk.TclError:
                    stack.append(child)
                    continue
                if cls in TAB_CLASSES and current in ("", "0", "false"):
                    try:
                        child.configure(takefocus=True)
                    except tk.TclError:
                        pass
                stack.append(child)

    def hide(self) -> None:
        # 有托盘/热键/正在播放时，关窗只是收起；否则退出，避免没有入口
        if (self._tray is not None or self._hotkey_ok
                or self.app.is_playing or self._local is not None):
            self.root.withdraw()
        else:
            self.quit()

    def quit(self) -> None:
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        tray, self._tray = self._tray, None
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                logger.exception("关闭托盘失败")
        try:
            self._hotkey.stop()
        finally:
            self.app.shutdown()
            self.root.destroy()

    # ---- 悬浮按钮 ------------------------------------------------------
    def _fab_tick(self) -> None:
        try:
            if self.app.is_playing:
                self._place_fab()
            elif self._local is not None:
                self._place_fab(self._local.pid)
        except Exception:
            logger.exception("悬浮按钮定位失败")
        finally:
            try:
                self.root.after(400, self._fab_tick)
            except tk.TclError:
                pass

    def _place_fab(self, pid: int | None = None) -> None:
        """贴着播放器；播放器最小化/不在前台/全屏时直接隐藏。"""
        if self._fab_dragging:            # 拖动中不要抢位置
            return
        if not pid:
            state = self._state
            pid = getattr(state, "pid", None) if state is not None else None
        rect = window_rect_for_pid(pid) if pid else None
        if rect is None:
            self._hide_fab("no-window")
            return
        fg = foreground_pid()
        if fg not in (int(pid or 0), os.getpid()):
            self._hide_fab("not-foreground")
            return
        screen = (self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        size = (_px(self.FAB_W), _px(self.FAB_H))
        sw, sh = screen
        if sw > 0 and sh > 0 and (rect[2] - rect[0]) >= sw - 2 and (rect[3] - rect[1]) >= sh - 2:
            self._hide_fab("fullscreen")
            return
        if self._fab_manual is not None:  # 用户拖过：保持相对窗口的位置
            dx, dy = self._fab_manual
            x = rect[0] + dx
            y = rect[1] + dy
            sw, sh = screen
            x = min(max(0, x), max(0, sw - size[0]))
            y = min(max(0, y), max(0, sh - size[1]))
            outside = x >= rect[2]
            spot = (x, y)
        else:
            placed = place_edge_tab(rect, size, screen)
            if placed is None:            # 全屏：不挡画面
                self._hide_fab("fullscreen")
                return
            spot = (placed.x, placed.y)
            outside = placed.outside
        self._fab_idle_alpha = FAB_ALPHA_OUT if outside else FAB_ALPHA_IN
        try:
            self.fab.geometry("+%d+%d" % spot)
            if not self._fab_hover:
                self.fab.attributes("-alpha", self._fab_idle_alpha)
        except tk.TclError:
            return
        self._show_fab()

    def _show_fab(self) -> None:
        self._fab_reason = None
        try:
            self.fab.deiconify()
            self.fab.attributes("-topmost", True)
        except tk.TclError:
            pass

    def _hide_fab(self, reason: str = "") -> None:
        self._fab_hover = False
        if reason and reason != self._fab_reason:
            self._fab_reason = reason
            logger.info("悬浮标签隐藏：%s", reason)
        else:
            self._fab_reason = reason or self._fab_reason
        try:
            self.fab.withdraw()
        except tk.TclError:
            pass

    # ---- 拖动 ----------------------------------------------------------
    @staticmethod
    def _saved_offset(value):
        try:
            if value and len(value) == 2:
                return (int(value[0]), int(value[1]))
        except (TypeError, ValueError):
            pass
        return None

    def _remember_offset(self, offset) -> None:
        """把拖动偏移写进配置；失败只记日志，不影响当前操作。"""
        try:
            if offset != self._saved_offset(self.app.config.fab_offset):
                self.app.update_settings({"fab_offset": list(offset) if offset else None})
        except Exception:
            logger.exception("保存悬浮标签位置失败")

    def _fab_press(self, event) -> None:
        self._fab_drag = (event.x_root, event.y_root,
                          self.fab.winfo_x(), self.fab.winfo_y())
        self._fab_moved = False
        self._fab_dragging = True

    def _fab_motion(self, event) -> None:
        if not self._fab_drag:
            return
        x0, y0, wx, wy = self._fab_drag
        dx = event.x_root - x0
        dy = event.y_root - y0
        if abs(dx) + abs(dy) > 4:
            self._fab_moved = True
        if self._fab_moved:
            try:
                self.fab.geometry("+%d+%d" % (wx + dx, wy + dy))
            except tk.TclError:
                pass

    def _fab_release(self, event) -> None:
        self._fab_dragging = False
        if not self._fab_moved:
            self.show()
            return
        pid = self.app.player_pid()
        rect = window_rect_for_pid(pid) if pid else None
        if rect is not None:
            x, y = self.fab.winfo_x(), self.fab.winfo_y()
            self._fab_manual = (x - rect[0], y - rect[1])
            self._fab_idle_alpha = FAB_ALPHA_OUT if x >= rect[2] else FAB_ALPHA_IN
            try:
                self.fab.attributes("-alpha", self._fab_idle_alpha)
            except tk.TclError:
                pass
            self._remember_offset(self._fab_manual)
        self._fab_drag = None

    def _reset_fab(self) -> None:
        self._fab_manual = None
        self._remember_offset(None)
        self._place_fab()

    # ---- 按钮 ----------------------------------------------------------
    def _read_clipboard(self) -> str:
        try:
            return self.root.clipboard_get()
        except tk.TclError:
            return ""

    def _on_paste(self) -> None:
        text = self._read_clipboard().strip()
        if not text:
            self._set_status("剪贴板里没有文本")
            return
        self.input.delete(0, tk.END)
        self.input.insert(0, text)
        if looks_like_bili_target(text):
            self._start_preview(text)
        else:
            self._on_search()

    def _refresh_match(self) -> None:
        """只出候选，不自动请求；用户点“加载”才真正加载。"""
        state = self._state
        entry = (self.app.auto_match_for_state(state)
                 if state is not None and state.is_playing
                 and self.app.config.auto_match else None)
        self._match_entry = entry
        if entry is None:
            self.match_var.set("")
            self.match_frame.pack_forget()
            return
        title = entry.get("title") or "未知视频"
        if entry.get("mode") == "series":
            label = "同剧匹配：%s 第%d集" % (title, int(entry.get("episode") or 0))
            self.match_btn.configure(text="加载这一集")
        else:
            label = "上次匹配：%s" % title
            self.match_btn.configure(text="加载上次匹配")
        self.match_var.set(label)
        if not self.match_frame.winfo_ismapped():
            self.match_frame.pack(fill="x", padx=SPACE_M, pady=(0, SPACE_S))

    def _on_load_match(self) -> None:
        entry = self._match_entry
        if not entry:
            return
        self._set_load_state("加载中…", enabled=False)
        self._set_status("正在加载匹配：%s" % (entry.get("title") or ""))
        if entry.get("mode") == "match":
            self.app.submit_load_match(entry.get("key") or "")
        else:
            self.app.submit_load_auto(entry)

    def _on_search(self) -> None:
        text = self.input.get().strip()
        if not text:
            text = self.app.suggested_title()
            if text:
                self.input.insert(0, text)
        if not text:
            self._set_status("先输入片名，或粘贴 B 站链接")
            return
        if looks_like_bili_target(text):
            self._start_preview(text)
            return
        self._hits = []
        self._auto_keyword = ""
        self._auto_episode = 0
        self._auto_preview = False
        for iid in self.result_tree.get_children():
            self.result_tree.delete(iid)
        self.episode_list.delete(0, tk.END)
        self._show_segment("results")
        self.info_var.set("正在搜索「%s」…" % text)
        self._set_status("正在搜索…")
        self._search_pending = True
        self.app.submit_search(text, use_cache=False)   # 手动搜索一定重新拉

    def _on_web_search(self) -> None:
        """用搜索框关键词打开 B 站网页搜索；框里是链接/BV 时先换成视频标题。"""
        text = self.input.get().strip()
        if text and looks_like_bili_target(text):
            # 把 URL 原样丢给站内搜索搜不出东西，用解析到的标题/当前片名当关键词
            preview = self._preview
            title = (getattr(getattr(preview, "result", None), "title", "")
                     if preview is not None else "")
            text = title or self.app.suggested_title() or text
        if not text:
            text = self.app.suggested_title()
            if text:
                self.input.insert(0, text)
        url = web_search_url(text)
        try:
            webbrowser.open(url)
        except Exception:
            logger.exception("打开浏览器失败")
            self._set_status("打开浏览器失败：%s" % url)
            return
        self._set_status("已用浏览器搜索「%s」" % text if text
                         else "已打开 B 站搜索")

    def _on_pick_result(self, _event=None) -> None:
        selection = self.result_tree.selection()
        if not selection or not self._hits:
            return
        try:
            index = int(selection[0])
        except (TypeError, ValueError):
            return
        if not 0 <= index < len(self._hits):
            return
        hit = self._hits[index]
        self._auto_episode = 0
        self._auto_preview = False
        self.input.delete(0, tk.END)
        self.input.insert(0, hit.url)
        self._start_preview(hit.url)

    def _start_preview(self, text: str) -> None:
        self._preview = None
        self.episode_list.delete(0, tk.END)
        self._set_load_state("加载")
        self.info_var.set("解析中…")
        self._set_status("解析中…")
        self.app.submit_preview(text)

    def _on_load(self) -> None:
        preview = self._preview
        if preview is not None and self._segment == "episodes":
            selection = self.episode_list.curselection()
            if not selection:
                self._set_status("先在列表里选一集")
                return
            episode = preview.result.episodes[selection[0]]
            self._set_status("正在加载第 %s 集…" % episode.index)
            self._set_load_state("加载中…", enabled=False)
            self.app.submit_load(preview, episode)
            return
        text = self.input.get().strip()
        if not text:
            self._set_status("先粘贴 B 站链接，或输入片名搜索")
            return
        if not looks_like_bili_target(text):
            self._on_search()          # 输的是片名：直接站内搜索
            return
        self._start_preview(text)

    def _on_force_reload(self) -> None:
        """忽略 24h 弹幕缓存，重新拉一次当前这集（0.6.2）。"""
        preview = self._preview
        if preview is None:
            self._set_status("先搜索或选中一集，再强制刷新")
            return
        episode = None
        if self._segment == "episodes":
            selection = self.episode_list.curselection()
            if selection:
                episode = preview.result.episodes[selection[0]]
        if episode is None and preview.result.cid is None:
            self._set_status("先在列表里选一集，再强制刷新")
            return
        self._set_status("正在强制刷新弹幕（忽略本地缓存）…")
        self._set_load_state("加载中…", enabled=False)
        self.app.submit_load(preview, episode, force_refresh=True)

    def _on_close(self) -> None:
        try:
            path = self.app.close_danmaku()
            self._set_load_state("加载")
            self._set_status("已关闭弹幕（空 ASS：%s）" % path)
        except HelperError as e:
            messagebox.showerror("关闭弹幕失败", str(e), parent=self.root)

    # ---- 时间轴 --------------------------------------------------------
    def _set_sync_label(self, seconds: float) -> None:
        text = "%+.1fs" % float(seconds)
        self.sync_var.set(text)

    def _apply_sync(self, value: float) -> None:
        try:
            applied = self.app.set_sync_offset(value)
        except HelperError as e:
            self._set_status("时间轴：%s" % e)
            try:
                self.sync_var.set("%+.1fs" % self.app.sync_offset)
            except tk.TclError:
                pass
            return
        self._set_sync_label(applied)

    def _nudge_sync(self, delta: float) -> None:
        self._apply_sync(self.app.sync_offset + float(delta))

    def _on_sync_reset(self) -> None:
        self._apply_sync(0.0)

    def _on_sync_entry(self) -> None:
        text = self.sync_var.get().strip().rstrip("sS")
        try:
            value = float(text)
        except ValueError:
            self._set_status("时间轴：请填数字，例如 -1.5")
            self._set_sync_label(self.app.sync_offset)
            return
        self._apply_sync(value)

    # ---- listener ------------------------------------------------------
    def on_state(self, state) -> None:
        self._post(self._apply_state, state)

    def _apply_state(self, state) -> None:
        self._state = state
        key = stream_key(state.url or "") if state is not None else ""
        changed = key != self._state_key
        if changed:
            logger.info("界面切目标：key=%r 已加载=%s", key, self.app.has_loaded)
            # 上一集自动填进输入框的关键词/链接，换集后是过期的，清掉让自动搜索重填；
            # 用户自己敲/粘的内容不碰（下面 _maybe_auto_search 也不会抢）。
            stale = self.input.get().strip()
            drop_input = bool(stale) and (
                looks_like_bili_target(stale) or stale == self._last_auto_text)
            self._state_key = key
            self._auto_episode = 0
            self._auto_preview = False
            self._auto_keyword = ""
            self._last_auto_text = ""
            if key:
                self._clear_results()
                if drop_input:
                    self.input.delete(0, tk.END)
        # 面板只画“当前目标”；本地播放时不拿投屏状态去覆盖它
        if self.app.target.startswith("cast:") or not self._targets:
            self._paint_target()
        if state is not None and state.is_playing and self.app.target.startswith("cast:"):
            self._restore_once()
            self._maybe_pinyin_hint(state)
            if changed:
                self._maybe_auto_search()   # 换集也自动搜一次（只搜不加载）

    def on_target(self, key) -> None:
        self._post(self._paint_target)

    def _refresh_target_box(self) -> None:
        labels = list(self._targets.values())
        self.target_box.configure(values=labels)
        if len(labels) > 1:
            if not self.target_frame.winfo_ismapped():
                self.target_frame.pack(fill="x", padx=SPACE_L, pady=(SPACE_XS, 0))
        else:
            self.target_frame.pack_forget()
        self.target_var.set(self._targets.get(self.app.target, ""))

    def _on_target_pick(self, _event=None) -> None:
        label = self.target_var.get()
        for key, shown in self._targets.items():
            if shown == label:
                if self.app.bind_target(key):
                    self._paint_target()
                break

    def _paint_target(self) -> None:
        """按“当前目标”重画左栏；换目标时才刷新“已选弹幕”卡片，避免每秒覆盖状态文字。"""
        key = self.app.target
        switched = key != self._painted_target
        self._painted_target = key
        self._local = None
        self._local_key = ""
        if key.startswith("cast:") and self._state is not None and self._state.is_playing:
            self.url_var.set(self._state.url or "（没有 URL）")
            self.media_var.set(_media_label(self._state))
            self.state_var.set(self._state.summary())
            self._set_conn("● 播放中", OK_COLOR)
            self._place_fab()
        elif key.startswith("local:") and key in self._locals:
            media = self._locals[key]
            self._local = media
            self._local_key = media.key
            stem = media.stem
            self.media_var.set(stem if len(stem) <= 36 else stem[:35] + "…")
            self.url_var.set("（本地文件）")
            self.state_var.set("本地播放")
            self._set_conn("● 本地播放", OK_COLOR)
            self._place_fab(media.pid)
        else:
            self._apply_idle()
            if switched:
                self._reset_loaded_view()
            return
        if switched:
            # 换播放器 = 换一份上下文：上一个目标的搜索结果/选集不能留着，
            # 否则会出现“当前是本地片、选集却是投屏那部”的串味。
            self._clear_results()
            self.input.delete(0, tk.END)
            self._last_auto_text = ""
            self._auto_keyword = ""
            self._auto_episode = 0
            self._auto_preview = False
            self._auto_search_key = ""
            if self.app.has_loaded:
                self._show_loaded_summary()
                self.app.reassert_loaded_ass()
            else:
                self._reset_loaded_view()
        self._refresh_suggest()
        self._refresh_match()

    def _show_loaded_summary(self) -> None:
        """切回一个已经加载过弹幕的播放器：把上次的片子信息放回去。"""
        self.sel_title_var.set(self.app.loaded_title or "已加载")
        self.sel_url_var.set(getattr(self.app, "_last_target", "") or "")
        self.info_var.set("已加载 %d 条" % self.app.loaded_count)
        self._set_load_state("重新加载")
        self._set_sync_label(self.app.sync_offset)
        self._refresh_filter_state()

    def _reset_loaded_view(self) -> None:
        """旧弹幕已被丢弃（换集）：把“已选弹幕”卡片和按钮恢复成未加载。"""
        self.sel_title_var.set("未加载")
        self.sel_url_var.set("")
        self.info_var.set("")
        self._set_load_state("加载")
        self._set_sync_label(0.0)
        self._refresh_filter_state()

    def _clear_results(self) -> None:
        self._hits = []
        self._preview = None
        for iid in self.result_tree.get_children():
            self.result_tree.delete(iid)
        self.episode_list.delete(0, tk.END)
        self._render_status(None)      # 换目标/清空：右栏状态块跟着回占位
        self._refresh_empty_states()

    def _refresh_suggest(self) -> None:
        """顶部提示行：优先用 Macast 片名，其次用目录拼音猜到的片名。"""
        state = self._state
        title = state.usable_title() if state is not None and state.is_playing else ""
        if self._local is not None:
            keyword = clean_search_title(search_keyword(self._local.stem))
            text = "本地文件：按文件名搜「%s」" % (keyword or self._local.stem)
        elif title:
            text = "可能是《%s》" % title
        elif self._pinyin_title:
            text = "目录拼音像《%s》，已填搜索框" % self._pinyin_title
        else:
            text = ""
        self.suggest_var.set(text)
        if text:
            if not self.suggest_frame.winfo_ismapped():
                self.suggest_frame.pack(fill="x", padx=SPACE_M, pady=(0, SPACE_S))
        else:
            self.suggest_frame.pack_forget()

    def _maybe_pinyin_hint(self, state) -> None:
        """没有历史匹配时，用目录拼音查一次中文名填进搜索框（只提示）。"""
        if self._match_entry is not None or not self.app.config.auto_match:
            self._pinyin_title = ""
            return
        if state.usable_title():
            return
        key = stream_key(state.url or "")
        if not key or key == self._pinyin_key:
            return
        self._pinyin_key = key
        self._pinyin_title = ""
        url = state.url or ""
        threading.Thread(target=self._pinyin_worker, args=(key, url),
                         name="pinyin-hint", daemon=True).start()

    def _pinyin_worker(self, key: str, url: str) -> None:
        try:
            title = self.app.hint_for_url(url)
        except Exception:
            logger.info("拼音提示失败", exc_info=True)
            title = ""
        self._post(self._on_pinyin_hint, key, title)

    def _on_pinyin_hint(self, key: str, title: str) -> None:
        state = self._state
        if not title or state is None:
            return
        if key != stream_key(state.url or ""):
            return
        self._pinyin_title = title
        if not self.input.get().strip():
            self.input.delete(0, tk.END)
            self.input.insert(0, title)
            self._last_auto_text = title
        self._refresh_suggest()

    # ---- 打开面板即自动搜索 --------------------------------------------
    def _maybe_auto_search(self, refresh: bool = False) -> None:
        """打开面板就按规则搜一次（只搜索，不加载）；同一地址只自动搜一次。

        ``refresh`` 由用户主动点悬浮窗/热键/托盘触发：允许同一地址再搜一次，
        当作“刷新”，但仍受手填关键词和请求在途的保护。
        """
        state = self._state
        if state is None:
            # 刚启动还没读到状态：稍后再试一次，别在这里空转
            if not self._auto_retry:
                self._auto_retry = True
                self.root.after(1000, self._retry_auto_search)
            return
        if not state.is_playing:
            return
        if not self.app.config.auto_search or self.app.has_loaded:
            return
        key = stream_key(state.url or "")
        if self._search_pending:
            return                  # 上一次搜索还没回来，别叠请求
        if not key or (key == self._auto_search_key and not refresh):
            return
        text = self.input.get().strip()
        if text and text != self._last_auto_text:
            return              # 用户自己填过/粘过，别抢
        if looks_like_bili_target(text):
            return
        self._auto_search_key = key
        self._search_pending = True
        url = state.url or ""
        title = state.usable_title()
        threading.Thread(target=self._auto_search_worker,
                         args=(key, url, title),
                         name="auto-search", daemon=True).start()

    def _retry_auto_search(self) -> None:
        self._auto_retry = False
        self._maybe_auto_search()

    def _auto_search_worker(self, key: str, url: str, title: str) -> None:
        try:
            keyword, episode = self.app.resolve_keyword(url, title)
        except Exception:
            logger.info("自动搜索关键词解析失败", exc_info=True)
            self._post(self._on_auto_fail, key)
            return
        self._post(self._on_auto_keyword, key, keyword, int(episode or 0))

    def _on_auto_fail(self, key: str) -> None:
        """自动流程在发请求前就失败了：放开 key，别让同一地址永远不再自动搜。"""
        self._search_pending = False
        if self._auto_search_key == key:
            self._auto_search_key = ""
        self._set_status("自动搜索跳过：解析不了关键词（可手动输入片名）")

    # ---- 本地播放（直接双击视频，没有 Macast 状态） --------------------
    def _tick_local(self) -> None:
        """每秒一次：把所有 PotPlayer 窗口登记成可切换的目标，并让面板跟着当前目标。"""
        try:
            locals_ = self.app.local_targets()
        except Exception:
            logger.exception("枚举本地播放失败")
            return
        self._locals = {key: media for key, media in locals_}
        targets: dict[str, str] = {}
        cast = self.app.cast_target()
        state = self._state
        if cast:
            label = _media_label(state) if state is not None else "投屏"
            targets[cast] = "%s（投屏）" % (label or "投屏")
        for key, media in locals_:
            targets[key] = "%s（本地）" % media.stem
        # 同一个本地 PotPlayer 换了文件（播放列表切集）：目标键变但窗口没关，
        # 先按“换源”绑定，别让下面的清理把它当成窗口关闭。
        old_pid = self.app._local_pid()
        if old_pid and self.app.target not in targets:
            for key, media in locals_:
                if str(getattr(media, "pid", "")) == old_pid:
                    self.app.bind_target(key)
                    break
        for key in set(self._targets) - set(targets):
            self.app.drop_target(key)          # 播放器关了，会话跟着结束
        self._targets = targets
        # 目标跟随“你正在看的那个 PotPlayer 窗口”（前台窗口），不自动抢：
        # 前台换到哪个播放器，面板就切到哪个；没有前台播放器时保持不动。
        try:
            fg = int(foreground_pid() or 0)
        except Exception:
            fg = 0
        desired = ""
        if fg:
            for key, media in locals_:
                if int(getattr(media, "pid", 0) or 0) == fg:
                    desired = key
                    break
            if not desired and cast and state is not None:
                if int(getattr(state, "pid", 0) or 0) == fg:
                    desired = cast
        if desired and desired != self.app.target:
            self.app.bind_target(desired)
        elif self.app.target not in targets:
            # 当前目标真的没了（窗口被关）：投屏优先，其次任意一个本地
            pick = cast if cast in targets else next(iter(targets), "")
            if pick:
                self.app.bind_target(pick)
            elif self.app.target:
                self.app.bind_target("")
        self._refresh_target_box()
        self._paint_target()
        key = self.app.target
        if not self.app.has_loaded:
            if key.startswith("local:") and key in self._locals:
                self._maybe_local_search()     # 新本地窗口：按文件名自动搜一次
            elif key.startswith("cast:"):
                self._maybe_auto_search()

    def _apply_idle(self) -> None:
        """本地文件关了、Macast 也没播：恢复成“等待投屏”。"""
        media, url, state_text, conn = idle_texts(self._state)
        self.media_var.set(media)
        self.url_var.set(url)
        self.state_var.set(state_text)
        self._set_conn(conn, MUTED)
        self._refresh_suggest()
        self._hide_fab("not-playing")

    def _maybe_local_search(self, refresh: bool = False) -> None:
        """本地文件按文件名自动搜一次：只搜索，不加载。"""
        media = self._local
        if media is None:
            return
        if not self.app.config.auto_search or self.app.has_loaded:
            return
        if self._search_pending:
            return                  # 上一次搜索还没回来，别叠请求
        if not refresh and self._auto_search_key == media.key:
            return
        keyword = clean_search_title(search_keyword(media.stem))
        if not keyword:
            return
        text = self.input.get().strip()
        if text and text != self._last_auto_text:
            return              # 用户自己填过/粘过，别抢
        if looks_like_bili_target(text):
            return
        self._auto_search_key = media.key
        self._search_pending = True
        self._post(self._on_auto_keyword, media.key, keyword,
                   int(title_episode(media.stem) or 0), True)

    def _on_auto_keyword(self, key: str, keyword: str, episode: int,
                         local: bool = False) -> None:
        self._search_pending = False        # 关键词已解析；下面真要搜时再置位
        if local:
            if self._local is None or self._local.key != key:
                return
        else:
            state = self._state
            if state is None or stream_key(state.url or "") != key:
                return
        if not keyword or self.app.has_loaded:
            return
        self.input.delete(0, tk.END)
        self.input.insert(0, keyword)
        self._last_auto_text = keyword
        self._pinyin_title = ""
        self._refresh_suggest()
        self._auto_keyword = keyword
        self._auto_episode = episode
        self._set_status("已自动搜索「%s」…" % keyword)
        self._search_pending = True
        self.app.submit_search(keyword)

    def _auto_pick(self, keyword: str) -> None:
        hit = pick_best_hit(self._hits, keyword)
        if hit is None:
            self._set_status("自动搜索「%s」：%d 个结果，请挑一个"
                             % (keyword, len(self._hits)))
            return
        try:
            index = self._hits.index(hit)
        except ValueError:
            return
        self.result_tree.selection_set(str(index))
        self.result_tree.focus(str(index))
        self.result_tree.see(str(index))
        self._auto_preview = True
        self._preview = None
        self.info_var.set("自动匹配：%s（%s）；不对就改关键词再搜" % (hit.title, hit.kind))
        self._start_preview(hit.url)

    def _restore_once(self) -> None:
        """重启后第一次看到播放状态时，尝试从快照恢复成“已加载”。"""
        if self._restore_tried:
            return
        self._restore_tried = True
        try:
            info = self.app.restore_last()
        except Exception:
            logger.exception("恢复上次加载失败")
            return
        if not info:
            return
        self.sel_title_var.set(info.get("title") or "已加载")
        self.sel_url_var.set(info.get("target") or "")
        self._pinyin_title = ""
        self._refresh_suggest()
        if info.get("target"):
            self.input.delete(0, tk.END)
            self.input.insert(0, info["target"])
        self._set_load_state("重新加载")
        message = "已恢复重启前的弹幕：%s（%d 条）" % (
            info.get("title") or "未知视频", info.get("total") or 0)
        self.info_var.set(message)
        self._set_status(message)
        self._refresh_filter_state()

    def on_preview(self, preview) -> None:
        self._post(self._show_preview, preview)

    def _show_preview(self, preview) -> None:
        self._preview = preview
        self._surface()
        if self.input.get().strip() != preview.target:
            self.input.delete(0, tk.END)
            self.input.insert(0, preview.target)
        result = preview.result
        title = result.title or "（无标题）"
        kind = {"ugc": "投稿", "pgc": "番剧/影视", "cheese": "课程"}.get(
            result.kind, result.kind)
        auto = self._auto_preview
        self._auto_preview = False
        if preview.needs_choice:
            self.info_var.set("找到：%s（%s，共 %d 集）" % (title, kind, preview.episode_count))
            self.episode_list.delete(0, tk.END)
            for ep in result.episodes:
                label = "%d. %s" % (ep.index, ep.title or "未命名")
                if ep.section:
                    label += "  [%s]" % ep.section
                self.episode_list.insert(tk.END, label)
            self._show_segment("episodes")
            self._refresh_empty_states()
            self._set_load_state("加载选中的一集")
            self._set_status("共 %d 集：双击或点“加载选中的一集”" % preview.episode_count)
            self._notice("info", "共 %d 集：双击一集，或点“加载选中的一集”"
                         % preview.episode_count)
            number, self._auto_episode = self._auto_episode, 0
            if number:
                index = next((i for i, ep in enumerate(result.episodes)
                              if int(getattr(ep, "index", 0) or 0) == number), None)
                if index is not None:
                    self.episode_list.selection_clear(0, tk.END)
                    self.episode_list.selection_set(index)
                    self.episode_list.activate(index)
                    self.episode_list.see(index)
                    self._set_status("已选中第 %d 集：确认后点“加载选中的一集”" % number)
            return
        self._show_segment("results")
        if auto:
            # 自动搜索来的：只显示，等用户点“加载”，绝不静默加载
            self._auto_episode = 0
            self._set_load_state("加载")
            self.info_var.set("自动找到：%s（%s）；确认后点“加载”" % (title, kind))
            self._set_status("自动搜索命中，点“加载”确认")
            return
        self._set_load_state("加载中…", enabled=False)
        self.info_var.set("找到：%s（%s）" % (title, kind))
        self._set_status("正在加载…")
        self.app.submit_load(preview)

    def on_search(self, hits) -> None:
        self._post(self._apply_search, hits)

    @staticmethod
    def _hit_count(hit) -> str:
        """搜索结果自带的弹幕数：只给 UGC 视频显示；番剧/影视不查也不显示。"""
        if getattr(hit, "kind", "") != "视频":
            return ""
        return human_count(getattr(hit, "danmaku", 0))

    def _apply_search(self, hits) -> None:
        self._hits = list(hits or [])
        self._search_pending = False
        self._surface()
        for iid in self.result_tree.get_children():
            self.result_tree.delete(iid)
        for i, hit in enumerate(self._hits):
            self.result_tree.insert("", "end", iid=str(i), values=(
                hit.title, hit.kind, hit.extra, self._hit_count(hit)))
        if self._hits:
            first = str(0)
            self.result_tree.selection_set(first)
            self.result_tree.focus(first)
        self._show_segment("results")
        self._refresh_empty_states()
        self.info_var.set("找到 %d 个结果：双击加载；番剧会先列集数" % len(self._hits))
        self._set_status("搜索完成：%d 个结果" % len(self._hits))
        if self._hits:
            self._notice("info", "找到 %d 个结果：挑一个双击加载" % len(self._hits))
        else:
            self._notice("warn", widgets.empty_text("results"))
        keyword, self._auto_keyword = self._auto_keyword, ""
        if keyword and self._hits:
            self._auto_pick(keyword)

    def on_result(self, result) -> None:
        self._post(self._apply_result, result)

    def _apply_result(self, result) -> None:
        self._preview = None
        self._render_status(result,
                            cache_age_note(result.cache_age) if result.cached else "")
        self._show_segment("results")
        self._set_load_state("重新加载" if result.ok else "加载")
        self.sel_title_var.set(result.title if result.ok else "未加载")
        self.sel_url_var.set(result.target or "")
        if result.ok:
            extra = "（过滤 %d 条）" % result.filtered if result.filtered else ""
            self._pinyin_title = ""
            self._refresh_suggest()
            self.info_var.set("《%s》弹幕：XML %d + seg %d，合并 %d 条 → 显示 %d 条%s"
                              % (result.title, result.xml_count, result.seg_count,
                                 result.total, result.events, extra))
            self._set_sync_label(self.app.sync_offset)
            self._refresh_filter_state()
            self._set_status("已加载；%s" % result.note)
            self._notice("info" if not result.filtered else "warn",
                         "已加载 %d 条弹幕" % result.events)
        else:
            self.info_var.set(result.warning or "没有弹幕")
            self._set_status(result.warning or "没有弹幕")
            messagebox.showwarning("没有弹幕", result.warning, parent=self.root)

    def on_error(self, message: str) -> None:
        self._post(self._show_error, message)

    def _show_error(self, message: str) -> None:
        # 自动搜索/自动预览失败：只写状态栏，不抢焦点；并放开 key 让下次打开能重试
        searching = bool(self._auto_keyword)
        auto = searching or bool(self._auto_preview)
        self._search_pending = False
        self._auto_keyword = ""
        self._auto_episode = 0
        self._auto_preview = False
        if auto:
            self._auto_search_key = ""
            self._set_load_state("加载")
            text = "%s失败：%s（再点悬浮窗可重试）" % (
                "自动搜索" if searching else "自动匹配", message)
            self._set_status(text)
            self.info_var.set(text)
            return
        self._show_now()
        self._set_load_state("加载")
        self._set_status("错误：%s" % message)
        self.info_var.set("错误：%s" % message)

    def on_status(self, message: str) -> None:
        self._post(self._set_status, message)

    def on_clipboard_target(self, target: str) -> None:
        self._post(self._apply_clipboard, target)

    def _apply_clipboard(self, target: str) -> None:
        self._show_now()
        self.input.delete(0, tk.END)
        self.input.insert(0, target)
        self._set_status("剪贴板检测到 B 站链接，点“加载”确认导入")

    def _set_conn(self, text: str, color: str) -> None:
        try:
            self.conn_var.set(text)
            self.conn_label.configure(fg=color)
        except tk.TclError:
            pass

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)
        logger.info("%s", text)

    def _notice(self, kind: str, message: str) -> None:
        """内联提示条：4 秒后自动收起；新消息覆盖旧的并重新计时。

        状态栏照旧写（日志与长文案靠它），这里是“刚做完什么”的即时反馈：
        不抢焦点、不弹模态框，同一条消息只留一份。
        """
        payload = widgets.banner_message(kind, message)
        if payload is None:
            return
        kind, body = payload
        holder = getattr(self, "notice_holder", None)
        if holder is None:                    # 窗口还没建好：退化成状态栏
            self._set_status(body)
            return
        for child in holder.winfo_children():
            child.destroy()
        widgets.banner(holder, body, kind).pack(fill="x")
        holder.pack(fill="x", pady=(0, SPACE_M), before=self.play_card)
        self._notice_seq = getattr(self, "_notice_seq", 0) + 1
        seq = self._notice_seq
        job = getattr(self, "_notice_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass
        try:
            self._notice_job = self.root.after(4000, lambda: self._hide_notice(seq))
        except tk.TclError:
            self._notice_job = None

    def _hide_notice(self, seq: int = 0) -> None:
        """收起内联提示；``seq`` 与当前序号不符说明已被新消息顶掉，别误收。"""
        if seq and seq != getattr(self, "_notice_seq", 0):
            return
        self._notice_job = None
        holder = getattr(self, "notice_holder", None)
        if holder is None:
            return
        try:
            holder.pack_forget()
        except tk.TclError:
            return
        for child in holder.winfo_children():
            child.destroy()

    def _refresh_filter_state(self) -> None:
        """把当前过滤条件固定显示在“已选弹幕”卡片里，不只靠一次性状态栏。"""
        try:
            self.filter_state_var.set("过滤：%s" % self.app.filter_summary())
        except Exception:
            logger.exception("刷新过滤状态失败")

    def _set_load_state(self, text: str, enabled: bool = True) -> None:
        """加载按钮的三态：加载 / 加载中… / 重新加载；避免点完没反馈、重复点。"""
        try:
            self.load_btn.configure(text=text,
                                    state="normal" if enabled else "disabled")
        except tk.TclError:
            pass

    # ---- 弹幕列表 ------------------------------------------------------
    def open_danmaku_list(self) -> None:
        rows = self.app.danmaku_snapshot()
        if not rows:
            self._set_status("先加载一次弹幕，再看弹幕列表")
            return
        win = tk.Toplevel(self.root)
        # 先 withdraw：控件没建完就 deiconify，Win11 会先给一帧黑客户区
        win.withdraw()
        win.title("弹幕列表")
        win.configure(bg=PAGE)

        tk.Label(win, text="弹幕列表", bg=PAGE, fg=TEXT,
                 font=(FONT_UI, FONT_DIALOG, "bold")).pack(anchor="w", padx=SPACE_XL, pady=(SPACE_L, 0))
        tk.Label(win, text="选中一行：可屏蔽这一条；也可屏蔽这个用户（本视频内他的全部弹幕）；右键可操作",
                 bg=PAGE, fg=MUTED, font=(FONT_UI, FONT_CAPTION)).pack(anchor="w", padx=SPACE_XL)

        search_row = tk.Frame(win, bg=PAGE)
        search_row.pack(fill="x", padx=SPACE_XL, pady=(SPACE_M, SPACE_S))
        tk.Label(search_row, text="搜索", bg=PAGE, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left")
        search_var = tk.StringVar()
        search_entry = tk.Entry(search_row, textvariable=search_var, bd=0, relief="flat",
                                bg=CARD, fg=TEXT, insertbackground=TEXT,
                                highlightthickness=1, highlightbackground=BORDER,
                                highlightcolor=ACCENT, font=(FONT_UI, FONT_BODY))
        search_entry.pack(side="left", fill="x", expand=True,
                          padx=(SPACE_S, SPACE_M), ipady=SPACE_XS)
        count_var = tk.StringVar()
        tk.Label(search_row, textvariable=count_var, bg=PAGE, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="right")

        # 底部按钮先占位，表格再长也不会把按钮裁掉。
        footer = tk.Frame(win, bg=PAGE)
        footer.pack(side="bottom", fill="x", padx=SPACE_XL, pady=(SPACE_S, SPACE_M))
        msg_var = tk.StringVar(value="")
        tk.Label(footer, textvariable=msg_var, bg=PAGE, fg=OK_COLOR,
                 anchor="w", font=(FONT_UI, FONT_CAPTION)).pack(fill="x", pady=(0, SPACE_S))
        bar = tk.Frame(footer, bg=PAGE)
        bar.pack(fill="x")

        table = tk.Frame(win, bg=CARD, highlightthickness=1,
                         highlightbackground=BORDER)
        table.pack(fill="both", expand=True, padx=SPACE_XL)
        tree = ttk.Treeview(table, columns=("time", "text", "user", "state"),
                            show="headings", style="Results.Treeview", height=14)
        tree.heading("time", text="时间", anchor="w")
        tree.heading("text", text="弹幕内容", anchor="w")
        tree.heading("user", text="用户", anchor="w")
        tree.heading("state", text="状态", anchor="w")
        tree.column("time", width=_px(64), stretch=False, anchor="w")
        tree.column("text", width=_px(560), anchor="w")
        tree.column("user", width=_px(100), stretch=False, anchor="w")
        tree.column("state", width=_px(110), stretch=False, anchor="w")
        tree.tag_configure("blocked", foreground=MUTED)
        tscroll = ttk.Scrollbar(table, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=tscroll.set)
        tree.pack(side="left", fill="both", expand=True)
        tscroll.pack(side="right", fill="y")
        empty_label = tk.Label(table, text=widgets.empty_text("danmaku"),
                               bg=CARD, fg=MUTED, justify="left",
                               wraplength=_px(320), font=(FONT_UI, FONT_BODY))

        state_text = {"dmid": "已屏蔽（这条）", "user": "已屏蔽（用户）"}

        def fmt_time(value: float) -> str:
            total = int(value)
            h, rem = divmod(total, 3600)
            m, s = divmod(rem, 60)
            return "%d:%02d:%02d" % (h, m, s) if h else "%d:%02d" % (m, s)

        def refresh() -> None:
            for iid in tree.get_children():
                tree.delete(iid)
            keyword = search_var.get().strip().casefold()
            shown = 0
            for index, row in enumerate(rows):
                if keyword and keyword not in row["text"].casefold() \
                        and keyword not in row["user"].casefold():
                    continue
                blocked = row["blocked"]
                tree.insert("", "end", iid=str(index), values=(
                    fmt_time(row["time"]), row["text"],
                    row["user"][:8] or "—", state_text.get(blocked, "")),
                    tags=("blocked",) if blocked else ())
                shown += 1
            count_var.set("共 %d 条 · 显示 %d 条" % (len(rows), shown))
            self._paint_empty(empty_label, shown == 0)

        self._bind_key(search_entry, "search", refresh)

        def selected_row():
            selection = tree.selection()
            if not selection:
                return None
            try:
                return rows[int(selection[0])]
            except (IndexError, ValueError):
                return None

        def refresh_rows() -> None:
            nonlocal rows
            rows = self.app.danmaku_snapshot()
            refresh()
            self._refresh_filter_state()

        def block_one() -> None:
            row = selected_row()
            if row is None:
                msg_var.set("先在列表里选一行")
                return
            if row["blocked"]:
                msg_var.set("这一条已经在屏蔽名单里了")
                return
            try:
                events, dropped = self.app.block_danmaku(row["dmid"])
            except HelperError as e:
                msg_var.set(str(e))
                return
            msg_var.set("已屏蔽这一条；显示 %d 条，屏蔽 %d 条" % (events, dropped))
            refresh_rows()

        def block_user() -> None:
            row = selected_row()
            if row is None:
                msg_var.set("先在列表里选一行")
                return
            if not row["user"]:
                msg_var.set("这条弹幕没有用户哈希，不能按用户屏蔽")
                return
            if row["blocked"] == "user":
                msg_var.set("这个用户已经屏蔽了")
                return
            try:
                events, dropped = self.app.block_user(row["user"])
            except HelperError as e:
                msg_var.set(str(e))
                return
            msg_var.set("已屏蔽这个用户；显示 %d 条，屏蔽 %d 条" % (events, dropped))
            refresh_rows()

        def unblock() -> None:
            row = selected_row()
            if row is None:
                msg_var.set("先在列表里选一行")
                return
            if not row["blocked"]:
                msg_var.set("这一条没有被屏蔽")
                return
            try:
                if row["blocked"] == "user":
                    events, dropped = self.app.unblock_user(row["user"])
                else:
                    events, dropped = self.app.unblock_danmaku(row["dmid"])
            except HelperError as e:
                msg_var.set(str(e))
                return
            msg_var.set("已解除屏蔽；显示 %d 条，屏蔽 %d 条" % (events, dropped))
            refresh_rows()

        def copy_text() -> None:
            row = selected_row()
            if row is None:
                msg_var.set("先在列表里选一行")
                return
            try:
                win.clipboard_clear()
                win.clipboard_append(row["text"])
            except tk.TclError:
                return
            msg_var.set("已复制这条弹幕")

        self._btn(bar, "屏蔽这条", block_one).pack(side="left")
        self._btn(bar, "屏蔽这个用户", block_user).pack(side="left", padx=(SPACE_S, 0))
        self._btn(bar, "解除屏蔽", unblock).pack(side="left", padx=(SPACE_S, 0))
        self._btn(bar, "关闭", win.destroy).pack(side="right")

        menu = tk.Menu(win, tearoff=0)
        menu.add_command(label="屏蔽这条", command=block_one)
        menu.add_command(label="屏蔽这个用户", command=block_user)
        menu.add_separator()
        menu.add_command(label="解除屏蔽", command=unblock)
        menu.add_separator()
        menu.add_command(label="复制弹幕文本", command=copy_text)

        def popup(event):
            iid = tree.identify_row(event.y)
            if iid:
                tree.selection_set(iid)
                tree.focus(iid)
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

        tree.bind("<Button-3>", popup)

        search_var.trace_add("write", lambda *_a: refresh())
        refresh()

        win.primary_action = refresh       # 回车 = 按当前关键词重新过滤
        # 控件齐了、尺寸定了，再显示（_pop_dialog 内部 deiconify）
        self._fit_window(win, 920, 680, 720, 440, key="preview")
        self._pop_dialog(win)
        win.after(0, search_entry.focus_set)   # 等窗口映射后再聚焦搜索框

    # ---- 设置 ----------------------------------------------------------
    def open_filters(self) -> None:
        """按弹弹play 的分组方式做：类型 / 高级 / 自定义规则表。"""
        cfg = self.app.config
        win = tk.Toplevel(self.root)
        # 先 withdraw：控件没建完就 deiconify，Win11 会先给一帧黑客户区
        win.withdraw()
        win.title("弹幕过滤")
        win.configure(bg=PAGE)
        tk.Label(win, text="弹幕过滤", bg=PAGE, fg=TEXT,
                 font=(FONT_UI, FONT_DIALOG, "bold")).pack(anchor="w", padx=SPACE_XXL, pady=(SPACE_L, 0))
        tk.Label(win, text="保存后用缓存重算并重投字幕，不需要重新下载弹幕",
                 bg=PAGE, fg=MUTED, font=(FONT_UI, FONT_CAPTION)).pack(anchor="w", padx=SPACE_XXL)

        # 底部按钮区先占位：内容再长也不会把“保存并应用”裁掉。
        footer = tk.Frame(win, bg=PAGE)
        footer.pack(side="bottom", fill="x", padx=SPACE_XL, pady=(SPACE_S, SPACE_L))
        apply_var = tk.StringVar(value="")
        tk.Label(footer, textvariable=apply_var, bg=PAGE, fg=OK_COLOR,
                 anchor="w", justify="left", wraplength=_px(700),
                 font=(FONT_UI, FONT_CAPTION)).pack(fill="x", pady=(0, SPACE_S))

        # 中间可滚动，避免高 DPI / 小屏把下半截吃掉。
        host = tk.Frame(win, bg=PAGE)
        host.pack(fill="both", expand=True)
        canvas = tk.Canvas(host, bg=PAGE, highlightthickness=0, bd=0)
        vbar = ttk.Scrollbar(host, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vbar.set)
        vbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=PAGE)
        inner_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfigure(inner_id, width=e.width))

        def _on_wheel(event):
            if not event.delta:
                return
            canvas.yview_scroll(int(-event.delta / 120), "units")

        def section(title, hint=""):
            return widgets.section(inner, title, hint, padx=SPACE_XL,
                                   pady=(SPACE_L, 0), hint_wrap=_px(640))

        def check(parent, text, value):
            return widgets.toggle(parent, text, value, side="left",
                                  gap=SPACE_XL)

        # 按弹幕类型过滤
        _, types = section("按弹幕类型过滤", "顶部/底部/滚动按 B 站弹幕模式区分；彩色=非白色弹幕")
        top_var = check(types, "屏蔽顶部弹幕", cfg.filter_hide_top)
        bottom_var = check(types, "屏蔽底部弹幕", cfg.filter_hide_bottom)
        scroll_var = check(types, "屏蔽滚动弹幕", cfg.filter_hide_scroll)
        color_var = check(types, "屏蔽彩色弹幕", cfg.filter_hide_color)

        # 弹幕密度（精简弹幕）
        _, dens = section("弹幕密度（精简弹幕）",
                          "同屏最多显示多少条；越低越清爽。参考：这集弹幕峰值约 97 条同屏")
        density_var = tk.StringVar(value=str(cfg.max_on_screen or 0))
        for label, value in (("全部", "0"), ("适中 80 条", "80"),
                             ("精简 40 条", "40"), ("极简 20 条", "20")):
            tk.Radiobutton(dens, text=label, value=value, variable=density_var,
                           bg=CARD, activebackground=CARD, fg=TEXT, anchor="w",
                           font=(FONT_UI, FONT_BODY),
                           selectcolor=CARD).pack(side="left", padx=(0, SPACE_L))

        # 高级过滤
        _, adv = section("高级过滤", "按内容和重复度过滤，可能误伤正常弹幕，酌情开启")
        adv_row1 = tk.Frame(adv, bg=CARD)
        adv_row1.pack(fill="x")
        emoji_var = check(adv_row1, "屏蔽包含 emoji 的弹幕", cfg.filter_block_emoji)
        tk.Label(adv_row1, text="屏蔽", bg=CARD, fg=TEXT,
                 font=(FONT_UI, FONT_BODY)).pack(side="left", padx=(0, SPACE_XS))
        dedupe_var = tk.StringVar(
            value=str(cfg.filter_dedupe_window) if cfg.filter_dedupe_window else "")
        tk.Entry(adv_row1, textvariable=dedupe_var, width=6, bd=0, relief="flat",
                 bg=SURFACE, fg=TEXT, justify="center", highlightthickness=1,
                 highlightbackground=BORDER, font=(FONT_UI, FONT_BODY)).pack(side="left",
                                                                     ipady=SPACE_XS)
        tk.Label(adv_row1, text="秒内重复的相同弹幕（0/空=关闭）", bg=CARD, fg=TEXT,
                 font=(FONT_UI, FONT_BODY)).pack(side="left", padx=(SPACE_XS, 0))
        merge_row = tk.Frame(adv, bg=CARD)
        merge_row.pack(fill="x", pady=(SPACE_XS, 0))
        merge_var = tk.BooleanVar(value=bool(cfg.filter_merge_similar))
        tk.Checkbutton(merge_row, text="合并相似滚动弹幕", variable=merge_var,
                       bg=CARD, activebackground=CARD, fg=TEXT, anchor="w",
                       font=(FONT_UI, FONT_BODY)).pack(side="left")
        tk.Label(merge_row, text="窗口", bg=CARD, fg=TEXT,
                 font=(FONT_UI, FONT_BODY)).pack(side="left", padx=(SPACE_L, SPACE_XS))
        merge_win_var = tk.StringVar(value="%g" % (cfg.filter_merge_window or 3))
        tk.Entry(merge_row, textvariable=merge_win_var, width=6, bd=0, relief="flat",
                 bg=SURFACE, fg=TEXT, justify="center", highlightthickness=1,
                 highlightbackground=BORDER, font=(FONT_UI, FONT_BODY)).pack(
                     side="left", ipady=SPACE_XS)
        tk.Label(merge_row, text="秒内（0.5–10，只合并滚动）", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left", padx=(SPACE_XS, 0))

        nums = tk.Frame(inner, bg=CARD, highlightthickness=1,
                        highlightbackground=BORDER)
        nums.pack(fill="x", padx=SPACE_XL, pady=(SPACE_L, 0))
        tk.Label(nums, text="字数", bg=CARD, fg=TEXT, font=(FONT_UI, FONT_TITLE, "bold")).pack(
            side="left", padx=SPACE_L, pady=SPACE_M)
        tk.Label(nums, text="最短", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left", padx=(0, SPACE_XS))
        min_var = tk.StringVar(value=str(cfg.filter_min_len or ""))
        tk.Entry(nums, textvariable=min_var, width=6, bd=0, relief="flat",
                 bg=SURFACE, fg=TEXT, justify="center", highlightthickness=1,
                 highlightbackground=BORDER, font=(FONT_UI, FONT_BODY)).pack(side="left",
                                                                     ipady=SPACE_XS)
        tk.Label(nums, text="最长", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left", padx=(SPACE_M, SPACE_XS))
        max_var = tk.StringVar(value=str(cfg.filter_max_len or ""))
        tk.Entry(nums, textvariable=max_var, width=6, bd=0, relief="flat",
                 bg=SURFACE, fg=TEXT, justify="center", highlightthickness=1,
                 highlightbackground=BORDER, font=(FONT_UI, FONT_BODY)).pack(side="left",
                                                                     ipady=SPACE_XS)
        tk.Label(nums, text="0 / 留空 = 不限", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left", padx=(SPACE_M, 0))

        # 自定义规则表
        card, _ = section("自定义过滤规则", "双击一行编辑；“过滤文本”是包含即屏蔽，“正则表达式”按正则匹配")
        table = tk.Frame(card, bg=CARD)
        table.pack(fill="both", expand=True, padx=SPACE_L, pady=(0, SPACE_M))
        tree = ttk.Treeview(table, columns=("text", "regex"), show="headings",
                            style="Results.Treeview", height=8)
        tree.heading("text", text="过滤文本", anchor="w")
        tree.heading("regex", text="正则表达式", anchor="w")
        tree.column("text", width=_px(300), anchor="w")
        tree.column("regex", width=_px(320), anchor="w")
        tscroll = ttk.Scrollbar(table, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=tscroll.set)
        tree.pack(side="left", fill="both", expand=True)
        tscroll.pack(side="right", fill="y")

        rows: list[list[str]] = []
        for text, pattern in zip(list(cfg.filter_keywords or []),
                                 list(cfg.filter_regex or [])):
            rows.append([text, pattern])
        longer = max(len(cfg.filter_keywords or []), len(cfg.filter_regex or []))
        for i in range(len(rows), longer):
            words = list(cfg.filter_keywords or [])
            pats = list(cfg.filter_regex or [])
            rows.append([words[i] if i < len(words) else "",
                         pats[i] if i < len(pats) else ""])

        def refresh_rows():
            for iid in tree.get_children():
                tree.delete(iid)
            for i, (text, pattern) in enumerate(rows):
                tree.insert("", "end", iid=str(i), values=(text, pattern))

        def edit_row(index):
            top = tk.Toplevel(win)
            top.title("过滤规则")
            self._fit_window(top, 460, 230, 420, 200)
            top.configure(bg=PAGE)
            top.transient(win)
            tk.Label(top, text="过滤文本（包含即屏蔽）", bg=PAGE, fg=TEXT,
                     font=(FONT_UI, FONT_BODY)).pack(anchor="w", padx=SPACE_L, pady=(SPACE_L, SPACE_XS))
            text_var = tk.StringVar(value=rows[index][0] if index is not None else "")
            tk.Entry(top, textvariable=text_var, font=(FONT_UI, FONT_BODY)).pack(
                fill="x", padx=SPACE_L, ipady=SPACE_XS)
            tk.Label(top, text="正则表达式（可留空）", bg=PAGE, fg=TEXT,
                     font=(FONT_UI, FONT_BODY)).pack(anchor="w", padx=SPACE_L, pady=(SPACE_M, SPACE_XS))
            regex_var = tk.StringVar(value=rows[index][1] if index is not None else "")
            tk.Entry(top, textvariable=regex_var, font=(FONT_UI, FONT_BODY)).pack(
                fill="x", padx=SPACE_L, ipady=SPACE_XS)
            bar = tk.Frame(top, bg=PAGE)
            bar.pack(fill="x", padx=SPACE_L, pady=SPACE_M)

            def commit():
                text = text_var.get().strip()
                pattern = regex_var.get().strip()
                if not text and not pattern:
                    top.destroy()
                    return
                if pattern:
                    try:
                        re.compile(pattern)
                    except re.error as e:
                        messagebox.showerror("正则无效", "%s\n%s" % (pattern, e),
                                             parent=top)
                        return
                if index is None:
                    rows.append([text, pattern])
                else:
                    rows[index] = [text, pattern]
                top.destroy()
                refresh_rows()

            self._btn(bar, "取消", top.destroy).pack(side="left")
            self._btn(bar, "确定", commit, primary=True).pack(side="right")

        def add_row():
            edit_row(None)

        def del_row():
            selection = tree.selection()
            if not selection:
                return
            index = int(selection[0])
            if 0 <= index < len(rows):
                rows.pop(index)
            refresh_rows()

        def on_double(_event=None):
            selection = tree.selection()
            if selection:
                edit_row(int(selection[0]))

        tree.bind("<Double-Button-1>", on_double)

        bar = tk.Frame(card, bg=CARD)
        bar.pack(fill="x", padx=SPACE_L, pady=(0, SPACE_L))
        self._btn(bar, "添加", add_row).pack(side="left")
        self._btn(bar, "删除选中", del_row).pack(side="left", padx=(SPACE_S, 0))

        def export_rules():
            path = filedialog.asksaveasfilename(
                parent=win, title="导出自定义规则", defaultextension=".json",
                filetypes=[("JSON", "*.json")], initialfile="bili-filter.json")
            if not path:
                return
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"rules": rows}, f, ensure_ascii=False, indent=2)
            except OSError as e:
                messagebox.showerror("导出失败", str(e), parent=win)
                return
            message = "规则已导出：%s" % path
            self._set_status(message)
            self._notice("info", message)

        def import_rules():
            path = filedialog.askopenfilename(
                parent=win, title="导入自定义规则",
                filetypes=[("JSON", "*.json"), ("所有文件", "*.*")])
            if not path:
                return
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                loaded = data.get("rules") if isinstance(data, dict) else data
                new_rows = []
                for item in loaded or []:
                    if isinstance(item, (list, tuple)) and len(item) >= 2:
                        new_rows.append([str(item[0]), str(item[1])])
                if not new_rows:
                    raise ValueError("文件里没有 rules 列表")
            except (OSError, ValueError, json.JSONDecodeError) as e:
                messagebox.showerror("导入失败", str(e), parent=win)
                return
            rows[:] = new_rows
            refresh_rows()
            message = "已导入 %d 条规则，点“保存并应用”生效" % len(rows)
            self._set_status(message)
            self._notice("info", message)

        self._btn(bar, "导入", import_rules).pack(side="right")
        self._btn(bar, "导出", export_rules).pack(side="right", padx=(0, SPACE_S))
        refresh_rows()

        # 让滚轮在卡片/标签上也能滚；规则表自己保留滚轮行为。
        def bind_wheel(widget):
            if isinstance(widget, ttk.Treeview):
                return
            widget.bind("<MouseWheel>", _on_wheel)
            for child in widget.winfo_children():
                bind_wheel(child)

        bind_wheel(inner)

        def reset_all():
            top_var.set(False)
            bottom_var.set(False)
            scroll_var.set(False)
            color_var.set(False)
            emoji_var.set(False)
            dedupe_var.set("")
            merge_var.set(False)
            merge_win_var.set("3")
            density_var.set("0")
            min_var.set("")
            max_var.set("")
            rows.clear()
            refresh_rows()

        def save():
            def num(var, label):
                text = var.get().strip()
                if not text:
                    return 0
                try:
                    return int(text)
                except ValueError:
                    raise ValueError("%s 要填整数" % label) from None
            keywords = [r[0] for r in rows if r[0]]
            regexes = [r[1] for r in rows if r[1]]
            try:
                events, dropped = self.app.set_filters(
                    keywords=keywords, regexes=regexes,
                    min_len=num(min_var, "最短字数"),
                    max_len=num(max_var, "最长字数"),
                    hide_top=bool(top_var.get()),
                    hide_bottom=bool(bottom_var.get()),
                    hide_scroll=bool(scroll_var.get()),
                    hide_color=bool(color_var.get()),
                    block_emoji=bool(emoji_var.get()),
                    dedupe_window=dedupe_var.get().strip() or 0,
                    max_on_screen=density_var.get(),
                    merge_similar=bool(merge_var.get()),
                    merge_window=merge_win_var.get().strip() or 0)
            except (HelperError, ValueError) as e:
                messagebox.showerror("过滤规则无效", str(e), parent=win)
                return
            if events or dropped:
                msg = "已应用：显示 %d 条，屏蔽 %d 条" % (events, dropped)
                self.info_var.set("过滤后显示 %d 条（屏蔽 %d 条）" % (events, dropped))
            else:
                msg = "已保存：当前没有已加载的弹幕，下次加载时生效"
            apply_var.set(msg)
            self._refresh_filter_state()

        self._btn(footer, "重置", reset_all).pack(side="left")
        self._btn(footer, "关闭", win.destroy).pack(side="left", padx=(SPACE_M, 0))
        self._btn(footer, "保存并应用", save, primary=True).pack(side="right")

        win.primary_action = save        # 回车 = 保存并应用
        self._fit_window(win, 760, 860, 680, 520, key="filters")
        self._pop_dialog(win)
        self._focus_first_input(win)     # 打开就能直接输入

    def open_settings(self, initial: str = None) -> None:
        """设置页：左侧分类导航 + 右侧单页内容 + 底部固定保存栏。

        原来是 20+ 项平铺一张长卡（100% 下整页 1480px，1080p 放不下），
        现在一屏只放一类，最长的「播放」也不到窗口高度，不用滚。
        ``initial`` 指定进来落在哪一类（「关于」走这条：关于页已并入设置）。
        """
        existing = getattr(self, "_settings_win", None)
        if existing is not None:
            try:
                alive = bool(existing.winfo_exists())
            except tk.TclError:
                alive = False
            if alive:
                show = getattr(self, "_settings_show", None)
                if show is not None:
                    # 没指定类别就回默认页：从「关于」进过设置后，主界面点「设置」
                    # 不应该还停在关于页
                    try:
                        show(initial or "播放")
                    except (KeyError, tk.TclError):
                        pass
                existing.deiconify()
                existing.lift()
                existing.focus_force()
                self._focus_first_input(existing)
                return
            self._settings_win = None
            self._settings_show = None

        win = tk.Toplevel(self.root)
        self._settings_win = win
        # 先 withdraw：控件没建完就 deiconify，Win11 会先给一帧黑客户区
        win.withdraw()
        win.title("设置")
        win.configure(bg=PAGE)

        bottom = tk.Frame(win, bg=PAGE)
        bottom.pack(side="bottom", fill="x")
        if os.path.isfile(ICON_PATH):
            try:
                win.iconbitmap(default=ICON_PATH)
            except tk.TclError:
                pass

        cfg = self.app.config
        header = tk.Frame(win, bg=PAGE)
        header.pack(fill="x")
        tk.Label(header, text="设置", bg=PAGE, fg=TEXT,
                 font=(FONT_UI, FONT_DIALOG, "bold")).pack(
                     anchor="w", padx=SPACE_XL, pady=(SPACE_L, SPACE_S))
        tk.Frame(win, bg=BORDER, height=1).pack(fill="x")

        body = tk.Frame(win, bg=PAGE)
        body.pack(fill="both", expand=True)
        nav = tk.Frame(body, bg=PAGE)
        nav.pack(side="left", fill="y", padx=(SPACE_XL, SPACE_M))
        # 左栏与内容之间拉一条竖线：7 类导航不再和内容区糊在一起
        tk.Frame(body, bg=BORDER, width=1).pack(side="left", fill="y",
                                                pady=(0, SPACE_S))
        # 内容区：Canvas + 自动滚动条。窗口可自由缩放，内容高出视口就出现
        # 滚动条，不超出就收起，不占地方。
        content = tk.Frame(body, bg=PAGE)
        content.pack(side="left", fill="both", expand=True,
                     padx=(0, SPACE_XL), pady=(0, SPACE_S))
        canvas = tk.Canvas(content, bg=PAGE, highlightthickness=0, bd=0)
        vbar = ttk.Scrollbar(content, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        host = tk.Frame(canvas, bg=PAGE)
        host_id = canvas.create_window((0, 0), window=host, anchor="nw")

        def _fit_width(_event=None):
            canvas.itemconfigure(host_id, width=canvas.winfo_width())

        def _sync_scroll(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all") or (0, 0, 0, 0))
            overflow = host.winfo_reqheight() > canvas.winfo_height() + 1
            if overflow and not vbar.winfo_ismapped():
                vbar.pack(side="right", fill="y")
            elif not overflow and vbar.winfo_ismapped():
                vbar.pack_forget()

        def _on_wheel(event):
            if not vbar.winfo_ismapped():
                return
            # 列表/文本框自己会滚，别再让外层跟着动
            if event.widget.winfo_class() in ("Text", "Treeview", "Listbox"):
                return
            canvas.yview_scroll(-3 if event.delta > 0 else 3, "units")

        host.bind("<Configure>", _sync_scroll)
        canvas.bind("<Configure>", lambda _e: (_fit_width(), _sync_scroll()))
        win.bind("<MouseWheel>", _on_wheel)
        win.after_idle(_fit_width)

        def card(parent, title):
            frame = tk.Frame(parent, bg=CARD, highlightthickness=1,
                             highlightbackground=BORDER_STRONG)
            frame.pack(fill="x", pady=(0, SPACE_M))
            tk.Label(frame, text=title, bg=CARD, fg=TEXT, anchor="w",
                     font=(FONT_UI, FONT_TITLE, "bold")).pack(
                         fill="x", padx=SPACE_L, pady=(SPACE_M, SPACE_S))
            inner = tk.Frame(frame, bg=CARD)
            inner.pack(fill="x", padx=SPACE_L, pady=(0, SPACE_M))
            return inner

        def field(parent, row, label, var, width=24, col=0):
            return widgets.field(parent, row, label, var, width=width,
                                 col=col)

        def toggle(parent, text, var):
            return widgets.toggle(parent, text, var)

        def hint(parent, text):
            label = tk.Label(parent, text=text, bg=CARD, fg=MUTED, anchor="w",
                             justify="left", wraplength=_px(440),
                             font=(FONT_UI, FONT_CAPTION))
            label.pack(fill="x", pady=(0, SPACE_S))
            return label

        # 先建变量：不管当前显示哪一页，保存时都要读到全部值
        vars_ = {
            "width": tk.StringVar(value=str(cfg.width)),
            "height": tk.StringVar(value=str(cfg.height)),
            "font_scale": tk.StringVar(value=str(cfg.font_scale)),
            "speed": tk.StringVar(value=str(cfg.speed)),
            "opacity": tk.StringVar(value=str(cfg.opacity)),
            "bottom_reserve": tk.StringVar(value=str(cfg.bottom_reserve)),
            "line_height": tk.StringVar(value=str(cfg.line_height)),
            "max_on_screen": tk.StringVar(value=str(cfg.max_on_screen)),
            "max_lanes": tk.StringVar(value=str(cfg.max_lanes)),
            "font_name": tk.StringVar(value=cfg.font_name),
            "hotkey": tk.StringVar(value=cfg.hotkey),
            "http_port": tk.StringVar(value=str(cfg.http_port)),
            "token": tk.StringVar(value=cfg.http_token),
            "cache_dir": tk.StringVar(value=self.app.config.runtime_dir),
        }
        clip = tk.BooleanVar(value=cfg.clipboard)
        auto = tk.BooleanVar(value=cfg.auto_match)
        auto_search = tk.BooleanVar(value=cfg.auto_search)
        cast_start = tk.BooleanVar(value=cfg.cast_autostart)
        cast_pop = tk.BooleanVar(value=cfg.cast_popup)
        http_on = tk.BooleanVar(value=cfg.http_enabled)
        drop = tk.BooleanVar(value=cfg.reload_mode == "drop")
        autostart_var = tk.BooleanVar(value=bool(cfg.autostart))
        purge_var = tk.BooleanVar(value=False)

        panes = {}

        # ---- 播放 ----
        page = tk.Frame(host, bg=PAGE)
        panes["播放"] = page
        inner = card(page, "字幕渲染参数")
        for i, (key, label) in enumerate((
                ("width", "宽度"), ("height", "高度"),
                ("bottom_reserve", "底部保留 0~0.45"),
                ("line_height", "行高倍率 0.8~2"),
                ("max_on_screen", "同屏上限 0=不限"),
                ("max_lanes", "行数上限 0=自动"),
                ("font_name", "字体"),
                ("font_scale", "字号倍率"),
                ("speed", "滚动速度 px/s"),
                ("opacity", "不透明度 0~1"))):
            field(inner, i // 2, label, vars_[key], col=i % 2)

        # ---- 弹幕 ----
        page = tk.Frame(host, bg=PAGE)
        panes["弹幕"] = page
        inner = card(page, "自动匹配与读取")
        toggle(inner, "监听剪贴板（复制 B 站链接就自动识别）", clip)
        toggle(inner, "自动匹配候选（点加载才请求）", auto)
        toggle(inner, "自动搜索（只搜不加载，关掉就纯手动）", auto_search)
        toggle(inner, "加载后让 PotPlayer 重读字幕（WM_DROPFILES）", drop)
        self._btn(inner, "打开弹幕过滤…", self.open_filters).pack(
            anchor="w", pady=(SPACE_S, 0))

        # ---- 投屏 ----
        page = tk.Frame(host, bg=PAGE)
        panes["投屏"] = page
        inner = card(page, "投屏行为")
        toggle(inner, "投屏时自动启动助手（关掉后投屏不拉起弹幕坞）", cast_start)
        toggle(inner, "投屏时自动弹出面板（关掉只留小标签，仍会后台搜索）", cast_pop)
        hint(inner, "这两项也可以从托盘右键快速切换。")

        # ---- 启动 ----
        page = tk.Frame(host, bg=PAGE)
        panes["启动"] = page
        inner = card(page, "开机与热键")
        boot_cb = toggle(inner, "随 Windows 启动（登录后在托盘运行）", autostart_var)
        if autostart_supported():
            hint(inner, "写 HKCU Run，不需要管理员；卸载时自动删除。")
        else:
            boot_cb.configure(state="disabled")
            hint(inner, "仅安装版可用（开发运行不写注册表）")
        hot_row = tk.Frame(inner, bg=CARD)
        hot_row.pack(fill="x", pady=SPACE_XS)
        tk.Label(hot_row, text="全局热键（重启生效）", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left")
        tk.Entry(hot_row, textvariable=vars_["hotkey"], width=18, bd=0,
                 relief="flat", bg=SURFACE, fg=TEXT, insertbackground=TEXT,
                 highlightthickness=1, highlightbackground=BORDER,
                 highlightcolor=ACCENT,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left",
                                                    padx=(SPACE_L, 0),
                                                    ipady=SPACE_XS)

        # ---- 网络 ----
        page = tk.Frame(host, bg=PAGE)
        panes["网络"] = page
        inner = card(page, "本地接口与缓存")
        tk.Checkbutton(inner, text="启用本地 HTTP（油猴接口）", variable=http_on,
                       bg=CARD, activebackground=CARD, fg=TEXT, anchor="w",
                       selectcolor=CARD,
                       font=(FONT_UI, FONT_CAPTION)).grid(
                           row=0, column=0, columnspan=2, sticky="w",
                           pady=SPACE_XS)
        field(inner, 1, "本地端口（重启生效）", vars_["http_port"])
        token_entry = field(inner, 2, "token（油猴脚本里填这个）", vars_["token"])
        token_entry.configure(state="readonly", readonlybackground=STATUS_BG,
                              font=(FONT_CODE, FONT_MONO), width=34)
        tk.Label(inner, text="缓存目录", anchor="w", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).grid(
                     row=3, column=0, sticky="w", pady=SPACE_XS)
        path_row = tk.Frame(inner, bg=CARD)
        path_row.grid(row=3, column=1, sticky="ew", padx=(SPACE_L, 0),
                      pady=SPACE_XS)
        tk.Entry(path_row, textvariable=vars_["cache_dir"], state="readonly",
                 readonlybackground=STATUS_BG, fg=TEXT,
                 font=(FONT_UI, FONT_CAPTION), width=30).pack(
                     side="left", fill="x", expand=True)

        def choose_cache():
            chosen = filedialog.askdirectory(
                parent=win, initialdir=vars_["cache_dir"].get(),
                title="选择缓存目录")
            if chosen:
                vars_["cache_dir"].set(os.path.abspath(chosen))

        self._btn(path_row, "更改…", choose_cache).pack(side="left",
                                                        padx=SPACE_XS)
        entries = self.app.cache_entries()
        cache_size = sum(e["size"] for e in entries)
        tk.Label(inner, text="当前占用：%s（%d 个文件）" % (
                     _human_size(cache_size), len(entries)),
                 anchor="w", bg=CARD, fg=TEXT,
                 font=(FONT_UI, FONT_CAPTION)).grid(
                     row=4, column=1, sticky="w", padx=(SPACE_L, 0),
                     pady=(0, SPACE_S))
        cache_bar = tk.Frame(inner, bg=CARD)
        cache_bar.grid(row=5, column=0, columnspan=2, sticky="w", pady=SPACE_XS)
        self._btn(cache_bar, "清理缓存…",
                  self.open_cache_cleaner).pack(side="left")
        self._btn(cache_bar, "打开缓存目录",
                  self._open_cache_dir).pack(side="left", padx=SPACE_S)
        self._btn(cache_bar, "查看日志…",
                  self.open_log_viewer).pack(side="left")

        # ---- 外观 ----
        page = tk.Frame(host, bg=PAGE)
        panes["外观"] = page
        inner = card(page, "外观主题")
        hint(inner, "换配色不动排版：点色块即时预览，保存后保留；取消或关窗恢复原样。")
        theme_var = tk.StringVar(value=cfg.theme or "default")
        original_theme = cfg.theme or "default"
        swatch_grid = tk.Frame(inner, bg=CARD)
        swatch_grid.pack(fill="x", pady=(SPACE_XS, SPACE_S))
        swatches = {}

        def _paint_swatches():
            current = theme_var.get()
            for key, (chip, _label) in swatches.items():
                chip.configure(highlightbackground=TEXT if key == current else CARD)

        def _pick_theme(key):
            theme_var.set(key)
            _paint_swatches()
            self._apply_theme_live(key)

        for index, (theme_key, theme_label) in enumerate(THEME_LABELS.items()):
            cell = tk.Frame(swatch_grid, bg=CARD)
            cell.grid(row=index // 5, column=index % 5, sticky="w",
                      padx=(0, SPACE_L), pady=(0, SPACE_M))
            chip = tk.Frame(cell, bg=theme_accent(theme_key),
                            width=_px(46), height=_px(30), cursor="hand2",
                            highlightthickness=2, highlightbackground=CARD)
            chip.pack(anchor="w")
            chip.pack_propagate(False)
            chip._theme_swatch = True   # 换色时跳过，否则会跟着主色变
            name = tk.Label(cell, text=theme_label, bg=CARD, fg=TEXT_ALT,
                            font=(FONT_UI, FONT_CAPTION), cursor="hand2")
            name.pack(anchor="w", pady=(SPACE_XS, 0))
            chip.bind("<Button-1>", lambda _e, k=theme_key: _pick_theme(k))
            name.bind("<Button-1>", lambda _e, k=theme_key: _pick_theme(k))
            swatches[theme_key] = (chip, name)
        _paint_swatches()

        # ---- 卸载 ----
        page = tk.Frame(host, bg=PAGE)
        panes["卸载"] = page
        inner = card(page, "卸载")
        hint(inner, "退出助手，删除助手/渲染器/快捷方式，并把 Macast 渲染器恢复为安装前的值。")
        toggle(inner, "同时删除配置、缓存和日志", purge_var)
        self._btn(inner, "卸载 DanmuDock…",
                  lambda: self._confirm_uninstall(purge_var.get())).pack(
                      anchor="w", pady=(SPACE_S, 0))

        # ---- 关于 ----
        page = tk.Frame(host, bg=PAGE)
        panes["关于"] = page
        self._build_about_page(page)   # 句柄挂在 self._about_apply/_update 上

        nav_buttons = {}
        order = ("播放", "弹幕", "投屏", "启动", "网络", "外观", "卸载", "关于")
        primary = {"save": None}      # save 定义在后面，show 里按当前页取

        def show(name):
            for frame in panes.values():
                frame.pack_forget()
            panes[name].pack(fill="both", expand=True)
            canvas.yview_moveto(0)   # 换页回到顶部，不继承上一页的滚动位置
            for key, button in nav_buttons.items():
                active = key == name
                button.configure(bg=STATUS_BG if active else PAGE,
                                 fg=ACCENT if active else TEXT_ALT)
            # 关于页只有只读信息和更新操作，底部「保存」整条不出现
            if name == "关于":
                win.primary_action = None
                bottom.pack_forget()
            else:
                win.primary_action = primary["save"]
                if not bottom.winfo_ismapped():
                    bottom.pack(side="bottom", fill="x", before=body)

        for name in order:
            if name == "关于":
                tk.Frame(nav, bg=BORDER, height=1).pack(
                    fill="x", pady=(SPACE_S, SPACE_S))
            button = tk.Button(nav, text=name, anchor="w", relief="flat",
                               bd=0, bg=PAGE, fg=TEXT_ALT,
                               activebackground=STATUS_BG, activeforeground=TEXT,
                               cursor="hand2", font=(FONT_UI, FONT_BODY),
                               padx=SPACE_M, pady=SPACE_S,
                               command=lambda n=name: show(n))
            button.pack(fill="x", pady=(0, SPACE_XS))
            nav_buttons[name] = button
        show("播放")

        def save():
            values = {}
            try:
                for key in ("width", "height", "http_port", "max_on_screen",
                            "max_lanes"):
                    values[key] = int(vars_[key].get())
                for key in ("font_scale", "speed", "opacity",
                            "bottom_reserve", "line_height"):
                    values[key] = float(vars_[key].get())
            except ValueError:
                messagebox.showerror("设置无效", "数字项请填数字", parent=win)
                return
            values["font_name"] = vars_["font_name"].get().strip() or "Microsoft YaHei"
            values["hotkey"] = vars_["hotkey"].get().strip()
            try:
                parse_hotkey(values["hotkey"])
            except ValueError as e:
                messagebox.showerror("热键无效", str(e), parent=win)
                return
            values["clipboard"] = bool(clip.get())
            values["auto_match"] = bool(auto.get())
            values["auto_search"] = bool(auto_search.get())
            values["cast_autostart"] = bool(cast_start.get())
            values["cast_popup"] = bool(cast_pop.get())
            values["autostart"] = bool(autostart_var.get())
            values["cache_dir"] = vars_["cache_dir"].get().strip()
            values["http_enabled"] = bool(http_on.get())
            values["theme"] = theme_var.get()
            values["reload_mode"] = "drop" if drop.get() else "off"
            try:
                _, warnings = self.app.update_settings(values)
            except HelperError as e:
                messagebox.showerror("保存失败", str(e), parent=win)
                return
            self._refresh_tray_menu()   # 设置页改了开关，托盘勾选要同步
            win.destroy()
            messagebox.showinfo("已保存", "\n".join(warnings) or "设置已保存",
                                parent=self._msg_parent())

        primary["save"] = save
        if panes and win.primary_action is None:
            win.primary_action = save

        tk.Label(bottom, text="改完点保存；热键/端口需要重启助手",
                 bg=PAGE, fg=MUTED, font=(FONT_UI, FONT_CAPTION)).pack(
            side="left", padx=SPACE_L, pady=(SPACE_XS, SPACE_M))
        def _cancel():
            if theme_var.get() != original_theme:
                self._apply_theme_live(original_theme)
            win.destroy()

        self._btn(bottom, "取消", _cancel).pack(
            side="right", padx=(0, SPACE_L), pady=(SPACE_XS, SPACE_M))
        self._btn(bottom, "保存", save, primary=True).pack(
            side="right", padx=(0, SPACE_S), pady=(SPACE_XS, SPACE_M))

        self._settings_show = show

        def on_destroy(event):
            if event.widget is not win:
                return
            try:
                if theme_var.get() != original_theme:
                    self._apply_theme_live(original_theme)
            except Exception:  # noqa: BLE001 - 关窗路径不能把异常抛给 Tk
                logger.debug("恢复原主题失败", exc_info=True)
            if getattr(self, "_settings_win", None) is win:
                self._settings_win = None
                self._settings_show = None
            # 关于页跟着设置窗一起没了，更新状态别再往旧控件上写
            self._about_apply = None
            self._about_update = None
            self._about_win = None

        win.bind("<Destroy>", on_destroy)
        win.primary_action = save        # 回车 = 保存
        # 高度一次定死（取最高一页「关于」的量）：切分类时窗口不再跳，
        # 各页下方留白，边界和基线稳定
        self._fit_window(win, 920, 620, 720, 480, key="settings-v2")
        self._pop_dialog(win)
        if initial:
            try:
                show(initial)
            except (KeyError, tk.TclError):
                pass
        self._focus_first_input(win)

    def _confirm_uninstall(self, purge: bool) -> None:
        """设置/托盘里的卸载入口：确认后交给独立进程，本进程退出。"""
        if not messagebox.askyesno(
                "卸载 DanmuDock",
                "确定卸载？\n\n助手会退出，Macast 渲染器恢复为安装前的值。\n"
                + ("配置、缓存和日志也会删除。" if purge else "配置、缓存和日志会保留。"),
                parent=self.root):
            return
        script = os.path.join(self.app.config.setting_dir, "uninstall.ps1")
        if not os.path.isfile(script):
            messagebox.showerror(
                "找不到卸载脚本",
                "缺少：%s\n请用安装包目录里的 uninstall.bat 卸载。" % script,
                parent=self.root)
            return
        purge_arg = " -Purge" if purge else ""
        cmd = (
            "Start-Sleep -Seconds 2; "
            "try { & '%s' -Force%s; $m = '卸载完成，请重启 Macast。' } "
            "catch { $m = '卸载失败：' + $_.Exception.Message }; "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "[System.Windows.Forms.MessageBox]::Show($m, 'DanmuDock')"
        ) % (script.replace("'", "''"), purge_arg)
        try:
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-WindowStyle", "Hidden", "-Command", cmd],
                creationflags=0x08000000, close_fds=True)
        except OSError as e:
            messagebox.showerror("启动卸载失败", str(e), parent=self.root)
            return
        self.root.destroy()

    def _open_log(self) -> None:
        path = self.app.config.log_path
        if not os.path.exists(path):
            self._set_status("日志还没有生成：%s" % path)
            return
        self._open_path(path)

    def open_log_viewer(self) -> None:
        """日志页：助手日志 / 插件日志 / Macast 日志，各标签页可刷新、打开文件。"""
        win = tk.Toplevel(self.root)
        # 先 withdraw：控件没建完就 deiconify，Win11 会先给一帧黑客户区
        win.withdraw()
        win.title("日志")
        win.configure(bg=PAGE)
        macast_dir = os.path.dirname(self.app.store.path)
        sources = [
            ("助手日志", self.app.config.log_path),
            ("插件日志", os.path.join(macast_dir, "potplayer_debug.log")),
            ("Macast 日志", os.path.join(macast_dir, "macast.log")),
        ]
        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=SPACE_M, pady=(SPACE_S, 0))
        for title, path in sources:
            tab = tk.Frame(nb, bg=CARD)
            nb.add(tab, text=title)
            text = tk.Text(tab, wrap="none", bg=CARD, fg=TEXT, bd=0,
                           font=(FONT_CODE, FONT_MONO))
            ys = ttk.Scrollbar(tab, orient="vertical", command=text.yview)
            xs = ttk.Scrollbar(tab, orient="horizontal", command=text.xview)
            text.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
            text.grid(row=0, column=0, sticky="nsew")
            ys.grid(row=0, column=1, sticky="ns")
            xs.grid(row=1, column=0, sticky="ew")
            tab.rowconfigure(0, weight=1)
            tab.columnconfigure(0, weight=1)

            def load(p=path, widget=text):
                try:
                    with open(p, "r", encoding="utf-8",
                              errors="replace") as f:
                        lines = f.readlines()[-300:]
                except OSError as e:
                    lines = ["读不到日志：%s\n%s\n" % (p, e)]
                widget.configure(state="normal")
                widget.delete("1.0", "end")
                widget.insert("end", "".join(lines) or "（空）\n")
                widget.see("end")
                widget.configure(state="disabled")

            load()
            bar = tk.Frame(tab, bg=CARD)
            bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=SPACE_XS)
            self._btn(bar, "刷新", load).pack(side="left")
            self._btn(bar, "打开文件",
                      lambda p=path: self._open_path(p)).pack(side="left", padx=SPACE_S)
            self._btn(bar, "打开目录",
                      lambda p=path: self._open_path(os.path.dirname(p))
                      ).pack(side="left")
        self._btn(win, "关闭", win.destroy).pack(pady=SPACE_S)
        self._fit_window(win, 760, 520, 640, 360, key="logs", content=nb)
        self._pop_dialog(win)

    def _open_cache_dir(self) -> None:
        path = self.app.config.runtime_dir
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            self._set_status("缓存目录不可用：%s" % e)
            return
        self._open_path(path)

    def _open_dir(self) -> None:
        self._open_path(self.app.config.setting_dir)

    def _export_ass(self) -> None:
        """把当前 ASS 导到用户选的目录；没有弹幕/文件缺失由 app 抛中文原因。"""
        folder = filedialog.askdirectory(parent=self.root, title="选择 ASS 导出目录")
        if not folder:
            return
        try:
            target = self.app.export_ass(folder)
        except HelperError as e:
            messagebox.showerror("导出 ASS", str(e), parent=self._msg_parent())
            return
        message = "已导出 ASS：%s" % target
        self._set_status(message)
        self._notice("info", "已导出 ASS 到 %s" % os.path.dirname(target))

    def _open_ass_dir(self) -> None:
        try:
            folder = self.app.open_ass_dir()
        except HelperError as e:
            messagebox.showerror("打开 ASS 目录", str(e), parent=self._msg_parent())
            return
        message = "已打开 ASS 目录：%s" % folder
        self._set_status(message)
        self._notice("info", "已打开 ASS 目录")

    def open_cache_cleaner(self) -> None:
        """手动选择要清理的缓存：每个文件标明类型/用途，当前字幕只清空不删。"""
        entries = self.app.cache_entries()
        if not entries:
            messagebox.showinfo(
                "清理缓存",
                "没有可清理的缓存文件。\n\n配置、屏蔽名单、时间轴偏移都会保留。",
                parent=self._msg_parent())
            return
        win = tk.Toplevel(self.root)
        # 先 withdraw：控件没建完就 deiconify，Win11 会先给一帧黑客户区
        win.withdraw()
        win.title("清理缓存")
        outer = ttk.Frame(win, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="选择要清理的文件（Ctrl/Shift 多选；灰色为当前字幕，只清空不删除）：").pack(anchor="w")
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(SPACE_S, SPACE_S))
        cols = ("kind", "label", "size", "mtime")
        tree = ttk.Treeview(body, columns=cols, show="headings",
                            selectmode="extended", height=12)
        for name, text, width, anchor in (
                ("kind", "类型", 60, "center"),
                ("label", "说明", 340, "w"),
                ("size", "大小", 80, "e"),
                ("mtime", "修改时间", 120, "center")):
            tree.heading(name, text=text)
            tree.column(name, width=width, anchor=anchor)
        tree.tag_configure("protected", foreground=DISABLED)
        kinds = {"cast": "投屏", "local": "本地", "dmcache": "弹幕缓存",
                 "log": "日志", "legacy": "旧版"}
        for e in entries:
            tree.insert("", "end", iid=e["path"],
                        values=(kinds.get(e["kind"], e["kind"]), e["label"],
                                _human_size(e["size"]),
                                time.strftime("%m-%d %H:%M",
                                              time.localtime(e["mtime"]))),
                        tags=("protected",) if e["protected"] else ())
        scroll = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        def do_clean() -> None:
            chosen = list(tree.selection())
            if not chosen:
                messagebox.showinfo("清理缓存", "先选中要清理的文件。", parent=win)
                return
            picked = [e for e in entries if e["path"] in chosen]
            lines = ["· %s（%s）" % (e["label"], _human_size(e["size"]))
                     for e in picked[:10]]
            if len(picked) > 10:
                lines.append("· …共 %d 个文件" % len(picked))
            text = ("将清理以下 %d 个文件：\n\n%s\n\n"
                    "当前字幕会被清空但文件保留。配置、屏蔽名单、时间轴偏移不动。\n\n继续？"
                    % (len(picked), "\n".join(lines)))
            if not messagebox.askyesno("清理缓存", text, parent=win):
                return
            try:
                count, freed = self.app.clear_selected(chosen)
            except Exception as e:
                messagebox.showerror("清理失败", str(e), parent=win)
                return
            win.destroy()
            if not self.app.has_loaded:
                self.sel_title_var.set("未加载")
                self.sel_url_var.set("")
                self.info_var.set("缓存已清理")
                self._set_load_state("加载")
                self._refresh_filter_state()
            message = "已清理 %d 个文件，释放 %s" % (count, _human_size(freed))
            self._set_status(message)
            self._notice("info", message)

        btns = ttk.Frame(outer)
        btns.pack(fill="x")
        self._btn(btns, "全选",
                  lambda: tree.selection_set(tree.get_children())).pack(side="left")
        self._btn(btns, "清理选中", do_clean, primary=True).pack(side="right")
        self._btn(btns, "取消", win.destroy).pack(side="right", padx=SPACE_S)
        self._fit_window(win, 680, 0, 560, 320, key="cache", content=outer)
        win.primary_action = do_clean    # 回车 = 清理选中（仍走确认弹窗）
        self._pop_dialog(win)   # 先显示再 grab：withdrawn 时 grab 会抛 TclError
        win.after(0, tree.focus_set)   # 等窗口映射后再把焦点交给列表
        try:
            win.grab_set()
        except tk.TclError:
            logger.debug("清理缓存窗口 grab 失败", exc_info=True)

    @staticmethod
    def _open_path(path: str) -> None:
        try:
            if os.name == "nt":
                os.startfile(path)  # noqa: S606 - 用户主动点“打开”
            else:
                webbrowser.open("file://" + path)
        except OSError as e:
            logger.warning("打开 %s 失败：%s", path, e)

    # ---- 关于 / 更新检查 -----------------------------------------------
    def _auto_check_update(self) -> None:
        """启动时的后台检查：交给 app 统一管，失败原因会进状态栏。"""
        try:
            self.app.check_update(auto_download=True)
        except Exception:  # noqa: BLE001 - 后台线程里不能把异常抛出去
            logger.exception("启动时检查更新失败")
            self._set_status("启动时检查更新失败，可到关于页手动重试")

    def on_update(self, snapshot: dict) -> None:
        """app 的更新状态变了（检查/下载进度/失败）：一律回主线程处理。"""
        self._post(self._apply_update_state, snapshot)

    def _apply_update_state(self, snapshot: dict) -> None:
        snap = snapshot or {}
        state = snap.get("state", "")
        version = snap.get("version") or ""
        message = snap.get("error") or ""
        if state == "error":
            self._set_status("更新失败：%s" % (message or "原因未知"))
        elif state == "ready":
            self._set_status("新版本 v%s 已下好，关于页可“重启并安装”" % version)
        elif state == "installing":
            self._set_status("正在安装 v%s，助手会自己重启" % version)
        elif state == "idle" and snap.get("newer"):
            self._set_status("发现新版本 v%s，关于页可看更新日志" % version)
        refresh = self._about_update
        if refresh is None:
            return
        try:
            refresh(snap)          # 关于页正好开着：同步进度条与按钮
        except tk.TclError:
            self._about_update = None

    def open_about(self) -> None:
        """兼容旧调用：关于页已并入设置，这里直接把设置页切到「关于」类。"""
        self.open_settings(initial="关于")

    def _build_about_page(self, parent, notes_height: int = 3) -> dict:
        """在 ``parent`` 里搭「关于」页：只读信息在上，更新卡片在下。

        内容原先是独立模态窗，现在整块搬进设置页；返回更新卡片的句柄，
        并把 ``apply_info`` / ``apply_snapshot`` 挂回 ``self``——
        app 推更新状态时照旧能找到当前这一份界面。
        """
        inner = tk.Frame(parent, bg=PAGE)
        inner.pack(fill="both", expand=True)

        head = tk.Frame(inner, bg=CARD, highlightthickness=1,
                        highlightbackground=BORDER)
        head.pack(fill="x", pady=(0, SPACE_M))
        tk.Label(head, text="弹", bg=ACCENT, fg="white",
                 font=(FONT_UI, FONT_DIALOG, "bold"), width=2, height=1).pack(
                     side="left", padx=(SPACE_L, SPACE_M), pady=SPACE_L)
        name_box = tk.Frame(head, bg=CARD)
        name_box.pack(side="left", pady=SPACE_M)
        tk.Label(name_box, text="DanmuDock 弹幕坞 小助手", bg=CARD, fg=TEXT,
                 font=(FONT_UI, FONT_DISPLAY, "bold")).pack(anchor="w")
        tk.Label(name_box, text="版本 v%s" % __version__, bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(anchor="w")

        def link(parent, text: str, url: str):
            label = tk.Label(parent, text=text, bg=CARD, fg=ACCENT,
                             cursor="hand2", anchor="w",
                             font=(FONT_UI, FONT_CAPTION, "underline"))
            label.bind("<Button-1>", lambda _e, u=url: webbrowser.open(u))
            return label

        info = tk.Frame(inner, bg=CARD, highlightthickness=1,
                        highlightbackground=BORDER)
        info.pack(fill="x", pady=(0, SPACE_M))
        for label, value in (("作者", __author__), ("许可证", "GPL-3.0")):
            row = tk.Frame(info, bg=CARD)
            row.pack(fill="x", padx=SPACE_L, pady=(SPACE_S, 0))
            tk.Label(row, text=label, bg=CARD, fg=MUTED, width=6, anchor="w",
                     font=(FONT_UI, FONT_CAPTION)).pack(side="left")
            tk.Label(row, text=value, bg=CARD, fg=TEXT, anchor="w",
                     font=(FONT_UI, FONT_CAPTION)).pack(side="left")
        row = tk.Frame(info, bg=CARD)
        row.pack(fill="x", padx=SPACE_L, pady=(SPACE_S, SPACE_M))
        tk.Label(row, text="项目地址", bg=CARD, fg=MUTED, width=6, anchor="w",
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left")
        link(row, REPO_URL, REPO_URL).pack(side="left")

        update_card = tk.Frame(inner, bg=CARD, highlightthickness=1,
                               highlightbackground=BORDER)
        update_card.pack(fill="both", expand=True, pady=(0, SPACE_M))
        tk.Label(update_card, text="更新", bg=CARD, fg=TEXT,
                 font=(FONT_UI, FONT_TITLE, "bold")).pack(anchor="w", padx=SPACE_L,
                                                  pady=(SPACE_M, SPACE_XS))

        auto_var = tk.BooleanVar(
            value=bool(getattr(self.app.config, "auto_update", False)))

        def toggle_auto() -> None:
            try:
                self.app.update_settings({"auto_update": bool(auto_var.get())})
            except HelperError as e:
                auto_var.set(bool(getattr(self.app.config, "auto_update", False)))
                messagebox.showerror("保存失败", str(e), parent=self._msg_parent())
                return
            self._set_status("启动时检查更新：%s"
                             % ("已开启" if auto_var.get() else "已关闭"))

        tk.Checkbutton(
            update_card, text="启动时检查更新", variable=auto_var,
            command=toggle_auto, bg=CARD, activebackground=CARD, fg=TEXT,
            selectcolor=CARD, anchor="w", font=(FONT_UI, FONT_CAPTION)).pack(
                anchor="w", padx=SPACE_M, pady=(SPACE_XS, 0))
        tk.Label(update_card, text="发现新版会先下好并校验，等你点“重启并安装”。",
                 bg=CARD, fg=MUTED, font=(FONT_UI, FONT_CAPTION)).pack(
                     anchor="w", padx=SPACE_XXL, pady=(0, SPACE_XS))

        status_var = tk.StringVar(value="")
        update_url = [RELEASES_URL]

        action = tk.Frame(update_card, bg=CARD)
        action.pack(fill="x", padx=SPACE_L, pady=(SPACE_XS, SPACE_XS))
        check_btn = self._btn(action, "检查更新", lambda: start_check())
        check_btn.pack(side="left")
        install_btn = self._btn(action, "重启并安装", lambda: on_install(),
                                primary=True)
        status_label = tk.Label(action, textvariable=status_var, bg=CARD,
                                fg=MUTED, anchor="w", justify="left",
                                wraplength=_px(360), font=(FONT_UI, FONT_CAPTION))
        status_label.pack(side="left", fill="x", expand=True, padx=(SPACE_M, 0))

        bar_row = tk.Frame(update_card, bg=CARD)
        bar = ttk.Progressbar(bar_row, mode="determinate", maximum=100,
                              value=0)
        bar.pack(side="left", fill="x", expand=True)
        percent_var = tk.StringVar(value="")
        tk.Label(bar_row, textvariable=percent_var, bg=CARD, fg=MUTED, width=5,
                 anchor="e", font=(FONT_UI, FONT_CAPTION)).pack(
                     side="left", padx=(SPACE_S, 0))

        error_var = tk.StringVar(value="")
        error_label = tk.Label(update_card, textvariable=error_var, bg=CARD,
                               fg=DANGER, anchor="w", justify="left",
                               wraplength=_px(360),
                               font=(FONT_UI, FONT_CAPTION))

        links = tk.Frame(update_card, bg=CARD)
        links.pack(fill="x", padx=SPACE_L, pady=(SPACE_XS, SPACE_XS))
        download_label = link(links, "打开下载页", RELEASES_URL)
        download_label.pack(side="left")
        tk.Label(links, text="·", bg=CARD, fg=MUTED,
                 font=(FONT_UI, FONT_CAPTION)).pack(side="left", padx=SPACE_S)
        link(links, "Releases 页", RELEASES_URL).pack(side="left")

        notes_head = tk.Frame(update_card, bg=CARD)
        notes_head.pack(fill="x", padx=SPACE_L)
        tk.Label(notes_head, text="更新日志", bg=CARD, fg=TEXT,
                 font=(FONT_UI, FONT_TITLE, "bold")).pack(side="left")
        link(notes_head, "查看完整更新日志（CHANGELOG.md）",
             CHANGELOG_URL).pack(side="left", padx=(SPACE_M, 0))

        notes_box = tk.Frame(update_card, bg=CARD)
        notes_box.pack(fill="both", expand=True, padx=SPACE_L, pady=(SPACE_XS, SPACE_M))
        notes_text = tk.Text(notes_box, height=notes_height, wrap="word", bg=SURFACE,
                             fg=TEXT, bd=0, relief="flat", padx=SPACE_S, pady=SPACE_S,
                             font=(FONT_UI, FONT_CAPTION), highlightthickness=1,
                             highlightbackground=BORDER)
        notes_scroll = ttk.Scrollbar(notes_box, orient="vertical",
                                     command=notes_text.yview)
        notes_text.configure(yscrollcommand=notes_scroll.set)
        notes_text.pack(side="left", fill="both", expand=True)
        notes_scroll.pack(side="right", fill="y")

        def set_notes(text: str) -> None:
            notes_text.configure(state="normal")
            notes_text.delete("1.0", "end")
            notes_text.insert("1.0", text)
            notes_text.configure(state="disabled")

        def bind_download(url: str) -> None:
            update_url[0] = url or RELEASES_URL
            download_label.bind(
                "<Button-1>",
                lambda _e: webbrowser.open(update_url[0]))

        def apply_info(release: UpdateInfo) -> None:
            self._latest_update = release
            bind_download(release.url)
            notes = (release.notes or "").strip()
            if release.newer:
                status_var.set("发现新版本 v%s" % release.version)
                download_label.configure(text="打开下载页 v%s" % release.version)
                heading = "新版本 v%s 的更新日志\n\n" % release.version
            else:
                status_var.set("当前已是最新 v%s" % __version__)
                download_label.configure(text="打开下载页")
                heading = "当前已是最新 v%s\n\n" % __version__
            set_notes(heading + (notes or "暂无更新日志"))

        def set_error(text: str) -> None:
            """错误行只在真有原因时出现，平时不白占位置。"""
            error_var.set(text)
            if text:
                if not error_label.winfo_ismapped():
                    error_label.pack(fill="x", padx=SPACE_L,
                                     pady=(0, SPACE_XS), before=links)
            elif error_label.winfo_ismapped():
                error_label.pack_forget()

        def apply_snapshot(snapshot: dict) -> None:
            """把 app 的更新状态映射到界面：进度条、主按钮、错误行。"""
            if not inner.winfo_exists():
                return
            snap = snapshot or {}
            state = snap.get("state") or "idle"
            progress = int(snap.get("progress") or 0)
            version = snap.get("version") or ""
            busy = state in ("checking", "downloading", "installing")
            if state in ("downloading", "installing"):
                bar.configure(value=progress)
                percent_var.set("%d%%" % progress)
                if not bar_row.winfo_ismapped():
                    bar_row.pack(fill="x", padx=SPACE_L, pady=(0, SPACE_XS),
                                 before=links)
            else:
                bar.configure(value=0)
                percent_var.set("")
                if bar_row.winfo_ismapped():
                    bar_row.pack_forget()
            check_btn.configure(
                state="disabled" if busy else "normal",
                text="正在检查…" if state == "checking" else "检查更新")
            if state == "ready":
                install_btn.configure(text=("重启并安装 v%s" % version
                                           if version else "重启并安装"))
                if not install_btn.winfo_ismapped():
                    install_btn.pack(side="left", padx=(0, SPACE_M),
                                     before=check_btn)
            elif install_btn.winfo_ismapped():
                install_btn.pack_forget()
            set_error((snap.get("error") or "") if state == "error" else "")
            if state == "checking":
                status_var.set("正在检查…")
            elif state == "downloading":
                status_var.set("正在下载安装包…")
            elif state == "installing":
                status_var.set("正在安装，助手会自己重启…")
            elif state == "ready":
                status_var.set("新版本 v%s 已下好，点“重启并安装”" % version)
            elif state == "error":
                status_var.set("更新没成功，可点“检查更新”重试")
            release = self.app.update_info or self._latest_update
            if release is not None:
                apply_info(release)

        def on_install() -> None:
            """点“重启并安装”：安装器起来后本进程就退出，这里只负责报错。"""
            try:
                self.app.install_update()
            except HelperError as e:
                set_error(str(e))
                status_var.set("安装没能开始，原因见下方红字")

        def start_check() -> None:
            set_error("")
            status_var.set("正在检查…")
            check_btn.configure(state="disabled", text="正在检查…")
            try:
                self.app.check_update(auto_download=True)
            except Exception as e:  # noqa: BLE001 - 离线也不能把界面带崩
                logger.exception("检查更新失败")
                check_btn.configure(state="normal", text="检查更新")
                set_error("检查更新失败：%s" % e)

        bind_download(RELEASES_URL)
        self._about_apply = apply_info
        self._about_update = apply_snapshot
        cached = self.app.update_info or self._latest_update
        if cached is not None:
            apply_info(cached)
        else:
            set_notes("点击“检查更新”查看最新更新日志。\n\n"
                      "发现新版会先下好并校验，等你点“重启并安装”。")
        apply_snapshot(self.app.update_snapshot())

        # 底部「保存并应用」栏在关于页是藏起来的，这里留一个显式出口（Esc 也能关）
        footer = tk.Frame(parent, bg=PAGE)
        footer.pack(fill="x", pady=(0, SPACE_S))
        self._btn(footer, "关闭", parent.winfo_toplevel().destroy).pack(side="right")

        return {"apply_info": apply_info, "apply_snapshot": apply_snapshot,
                "start_check": start_check, "set_notes": set_notes,
                "auto_var": auto_var}
