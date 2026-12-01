"""可复用 tkinter 组件：按钮 / 卡片 / 分组 / 输入行 / 开关 / 内联提示（0.7.2 P2）。

设计约束：

- **import 时不导入 tkinter**：所有 ``import tkinter`` 都在函数内部，无图形环境
  （CI / WSL）也能 import 本模块跑纯逻辑单测。
- 颜色 / 字号 / 字体族只从 ``helper/tokens.py`` 取，本模块不出现字面色值。
- 间距默认取 tokens 基准值；UI 层按 DPI 缩放后调用 :func:`set_space` 同步，
  保证 100% / 125% / 150% 下 padx / pady 与缩放前逐项一致。
- 本轮只把 ``ui.py`` 里 5 个手写辅助函数的函数体改成委托调用，不改任何布局。
"""

from __future__ import annotations

from . import tokens

__all__ = ["BANNER_KINDS", "BANNER_MAX", "EMPTY_TEXTS", "KEY_CONTEXTS",
           "PANEL_EMPTY", "PANEL_KINDS", "PANEL_LEVELS", "banner",
           "banner_message", "banner_text", "button", "card", "empty_text",
           "field", "key_action", "normalize_kind", "panel_level",
           "panel_status", "section", "set_space", "space",
           "switch_segment", "toggle"]

# ---- tkinter 延迟导入 -------------------------------------------------
_TK = None


def _tk():
    """按需导入 tkinter（模块级 import 会造成无图形环境不可用）。"""
    global _TK
    if _TK is None:
        import tkinter as tk
        _TK = tk
    return _TK


# ---- 间距（tokens 基准值，UI 层缩放后同步） ----------------------------
_SPACE = {
    "xs": tokens.SPACE_XS,
    "s": tokens.SPACE_S,
    "m": tokens.SPACE_M,
    "l": tokens.SPACE_L,
    "xl": tokens.SPACE_XL,
    "xxl": tokens.SPACE_XXL,
}


def set_space(xs=None, s=None, m=None, l=None, xl=None, xxl=None) -> None:
    """同步缩放后的间距（只覆盖传入的项，其余保持原值）。"""
    for key, value in (("xs", xs), ("s", s), ("m", m),
                       ("l", l), ("xl", xl), ("xxl", xxl)):
        if value is not None:
            _SPACE[key] = int(value)


def space(key: str) -> int:
    """取当前生效的间距值；key 取 xs / s / m / l / xl / xxl。"""
    return _SPACE[key]


def _sp(key: str) -> int:
    return _SPACE[key]


# ---- 纯逻辑（无 tkinter，可直接单测） ----------------------------------
BANNER_MAX = 200
BANNER_KINDS = ("info", "warn", "danger")
_KIND_TOKEN = {"info": "ACCENT", "warn": "WARN", "danger": "DANGER"}


def normalize_kind(kind) -> str:
    """把 kind 规范成 info / warn / danger，未知值回落 info。"""
    if kind is None:
        return "info"
    text = str(kind).strip().lower()
    return text if text in BANNER_KINDS else "info"


def banner_text(text, limit: int = BANNER_MAX) -> str:
    """内联提示的正文：去首尾空白，空返回 ""，超长截断并加省略号。"""
    if text is None:
        return ""
    cleaned = str(text).strip()
    if not cleaned:
        return ""
    cap = BANNER_MAX if not limit or limit <= 0 else int(limit)
    if len(cleaned) > cap:
        return cleaned[:cap].rstrip() + "…"
    return cleaned


def banner_message(kind, text):
    """内联提示要显示什么：返回 ``(kind, text)``；没有内容时返回 ``None``。

    两件事在这里定死，UI 层不用各写一遍：

    - ``kind`` 统一走 :func:`normalize_kind`，未知值回落 info；
    - 正文里的换行压成「；」——提示条是单行，状态栏文案原样保留换行，
      两边不复用同一份字符串就能各取所需。
    """
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():                       # 只有空白/换行：没有可显示的内容
        return None
    body = banner_text("；".join(part for part in
                                 (line.strip() for line in raw.split("\n"))
                                 if part))
    if not body:
        return None
    return normalize_kind(kind), body


# ---- 空状态文案（纯逻辑，无 tkinter） ----------------------------------
# 三处「什么都没有」的地方各要一句话：说什么、什么时候显示由 UI 决定，
# 文案本身集中在这里，截图验收与改字都只动这一处。
EMPTY_TEXTS = {
    "results": "没有结果：换个关键词，或粘贴 B 站链接",
    "episodes": "搜索番剧后，在这里选集",
    "danmaku": "加载后这里会列出弹幕",
}


def empty_text(name):
    """取某处的空状态文案；名字写错直接抛 KeyError（少一处是接线 bug）。"""
    return EMPTY_TEXTS[name]


# ---- 键盘导航（纯逻辑，无 tkinter） ------------------------------------
# 只列真正需要的键：弹窗 Esc 关、回车走主操作；搜索框回车搜；偏移框回车应用。
# 其余键（Tab / 方向键 / 字符输入）一律返回 None，调用方不拦截，交回 Tk。
KEY_CONTEXTS = ("dialog", "search", "offset")
_ENTER_KEYS = ("return", "kp_enter")   # 主键盘回车 + 小键盘回车


def key_action(context, keysym):
    """把 ``(上下文, 键)`` 翻译成动作名；没有对应动作返回 ``None``。

    动作名固定三个：``close``（关掉弹窗）/ ``primary``（弹窗主操作）/
    ``search``（发起搜索）/ ``load``（应用偏移）。
    """
    ctx = str(context or "").strip().lower()
    key = str(keysym or "").strip().lower()
    if not key or ctx not in KEY_CONTEXTS:
        return None
    enter = key in _ENTER_KEYS
    if ctx == "dialog":
        if key == "escape":
            return "close"
        return "primary" if enter else None
    if ctx == "search":
        return "search" if enter else None
    return "load" if enter else None


# ---- 主面板 master-detail（纯逻辑，无 tkinter） ------------------------
PANEL_KINDS = {"ugc": "UGC 投稿", "pgc": "番剧/影视", "cheese": "课程"}
PANEL_LEVELS = ("ok", "warn", "empty")
PANEL_EMPTY = "还没有加载弹幕"


def switch_segment(frames, name, pack_options=None):
    """切主面板分段：只 pack / pack_forget，**不 destroy、不重建**。

    所以切回原分段时，Treeview 选中行、Listbox 选中项与滚动位置都还在。
    ``frames`` 是 {"分段名": 容器} 映射，``name`` 不在其中直接抛 KeyError
    （少一个分段是接线 bug，不静默吞掉）；返回被显示的那一块。
    """
    if name not in frames:
        raise KeyError(name)
    options = {"fill": "both", "expand": True}
    if pack_options:
        options.update(pack_options)
    shown = frames[name]
    for key, frame in frames.items():
        if key == name:
            frame.pack(**options)
        else:
            frame.pack_forget()
    return shown


def _cache_text(result, age_text=""):
    """缓存那一行：命中带年龄（年龄由调用方算好），否则说明这次是新拉的。"""
    if bool(getattr(result, "cached", False)):
        return "命中本地缓存" + ("（%s）" % age_text if age_text else "")
    return "本次新拉取"


def panel_status(result, age_text=""):
    """把 ``helper.app.LoadResult`` 摊平成主面板状态块的行：[(标签, 文本)]。

    固定 5 行（标题 / 来源 / 条数 / 段状态 / 缓存），行数固定界面才好预先建好
    标签——状态更新只改 StringVar，不重建控件。``result`` 为 None（还没加载）
    或 ``ok=False``（没拉到弹幕）时给占位文案；``age_text`` 由调用方用
    ``core.dmcache.age_note`` 预先算好，纯函数本身不读时间。
    """
    if result is None:
        return [("标题", PANEL_EMPTY), ("来源", "—"), ("条数", "—"),
                ("段状态", "—"), ("缓存", "—")]
    ok = bool(getattr(result, "ok", False))
    title = str(getattr(result, "title", "") or "").strip() or "（无标题）"
    if not ok:
        title = str(getattr(result, "warning", "") or "").strip() or title
    kind = str(getattr(result, "kind", "") or "").strip()
    source = PANEL_KINDS.get(kind, kind or "未知")
    if bool(getattr(result, "cached", False)):
        source = "缓存 · " + source        # 来源三类：UGC / 番剧 / 缓存
    rows = [("标题", title), ("来源", source)]
    if ok:
        rows.append(("条数", "总 %d 条 / 保留 %d 条" % (
            int(getattr(result, "total", 0) or 0),
            int(getattr(result, "events", 0) or 0))))
    else:
        rows.append(("条数", "—"))
    failed = int(getattr(result, "seg_failed", 0) or 0)
    bad = int(getattr(result, "seg_bad", 0) or 0)
    if not ok:
        rows.extend([("段状态", "—"), ("缓存", "—")])
    elif failed or bad:
        rows.append(("段状态", "%d 段失败 / %d 段数据异常（已用剩余部分）"
                     % (failed, bad)))
        rows.append(("缓存", _cache_text(result, age_text)))
    else:
        rows.append(("段状态", "全部段正常"))
        rows.append(("缓存", _cache_text(result, age_text)))
    return rows


def panel_level(result):
    """状态块的语气：ok / warn（seg 降级）/ empty（没加载或没拉到弹幕）。"""
    if result is None or not bool(getattr(result, "ok", False)):
        return "empty"
    if int(getattr(result, "seg_failed", 0) or 0) \
            or int(getattr(result, "seg_bad", 0) or 0):
        return "warn"
    return "ok"


# ---- 组件 --------------------------------------------------------------
def button(parent, text, command, primary=False):
    """扁平按钮：primary=True 用主色底白字，否则白底描边。"""
    tk = _tk()
    return tk.Button(
        parent, text=text, command=command, bd=0, relief="flat",
        bg=tokens.ACCENT if primary else tokens.BUTTON_BG,
        fg="white" if primary else tokens.TEXT,
        activebackground=(tokens.ACCENT_DARK if primary
                          else tokens.BUTTON_BG_ACTIVE),
        activeforeground="white" if primary else tokens.TEXT,
        font=(tokens.FONT_UI, tokens.FONT_BODY, "bold" if primary else "normal"),
        padx=_sp("l"), pady=_sp("s"), cursor="hand2",
        highlightthickness=0 if primary else 1,
        highlightbackground=tokens.BORDER_STRONG, highlightcolor=tokens.BORDER_STRONG)


def card(parent, pack=False, padx=None, pady=None):
    """白底 + 1px 描边卡片；pack=True 时横向撑满打包（下留 SPACE_M）。"""
    tk = _tk()
    frame = tk.Frame(parent, bg=tokens.CARD, highlightthickness=1,
                     highlightbackground=tokens.BORDER_STRONG)
    if pack:
        options = {"fill": "x",
                   "pady": (0, _sp("m")) if pady is None else pady}
        if padx is not None:
            options["padx"] = padx
        frame.pack(**options)
    return frame


def section(parent, title, hint="", padx=None, pady=None, hint_wrap=None,
            bg=None):
    """带标题 / 提示的分组卡片，返回 ``(card, body)``；body 是内容容器。"""
    tk = _tk()
    bg = tokens.CARD if bg is None else bg
    frame = tk.Frame(parent, bg=bg, highlightthickness=1,
                     highlightbackground=tokens.BORDER_STRONG)
    frame.pack(fill="x", padx=_sp("l") if padx is None else padx,
               pady=(_sp("m"), 0) if pady is None else pady)
    tk.Label(frame, text=title, bg=bg, fg=tokens.TEXT, anchor="w",
             font=(tokens.FONT_UI, tokens.FONT_TITLE, "bold")).pack(
                 fill="x", padx=_sp("l"), pady=(_sp("m"), 0))
    if hint:
        options = {"justify": "left"}
        if hint_wrap:
            options["wraplength"] = hint_wrap
        tk.Label(frame, text=hint, bg=bg, fg=tokens.MUTED, anchor="w",
                 font=(tokens.FONT_UI, tokens.FONT_CAPTION),
                 **options).pack(fill="x", padx=_sp("l"), pady=(_sp("xs"), 0))
    body = tk.Frame(frame, bg=bg)
    body.pack(fill="x", padx=_sp("l"), pady=(_sp("s"), _sp("m")))
    return frame, body


def field(parent, row, label, var, width=24, col=0, label_font=None, bg=None):
    """grid 布局的“标签 + 输入框”一行；col 支持一行放两组。"""
    tk = _tk()
    bg = tokens.CARD if bg is None else bg
    font = (tokens.FONT_UI, tokens.FONT_CAPTION if label_font is None
            else label_font)
    tk.Label(parent, text=label, anchor="w", bg=bg, fg=tokens.MUTED,
             font=font).grid(row=row, column=col * 2, sticky="w",
                             pady=_sp("xs"))
    entry = tk.Entry(parent, textvariable=var, width=width, bd=0,
                     relief="flat", bg=tokens.SURFACE, fg=tokens.TEXT,
                     insertbackground=tokens.TEXT, highlightthickness=1,
                     highlightbackground=tokens.BORDER,
                     highlightcolor=tokens.ACCENT,
                     font=(tokens.FONT_UI, tokens.FONT_CAPTION))
    entry.grid(row=row, column=col * 2 + 1, sticky="w",
               padx=(_sp("l"), _sp("xxl") if col == 0 else 0),
               pady=_sp("xs"), ipady=_sp("xs"))
    return entry


def toggle(parent, text, value_or_var, side="top", gap=None, bg=None,
           font_size=None, selectcolor=None):
    """开关（Checkbutton）。接受 bool 或 tk.BooleanVar。

    - ``side="left"``：过滤弹窗用法，横排、右侧留 gap，**返回 BooleanVar**；
    - ``side="top"``：设置页用法，竖排整行，**返回 Checkbutton**。
    """
    tk = _tk()
    bg = tokens.CARD if bg is None else bg
    var = (value_or_var if isinstance(value_or_var, tk.Variable)
           else tk.BooleanVar(value=bool(value_or_var)))
    if font_size is None:
        font_size = tokens.FONT_BODY if side == "left" else tokens.FONT_CAPTION
    options = {}
    if selectcolor is not None:
        options["selectcolor"] = selectcolor
    elif side == "top":
        options["selectcolor"] = bg
    box = tk.Checkbutton(parent, text=text, variable=var, bg=bg,
                         activebackground=bg, fg=tokens.TEXT, anchor="w",
                         font=(tokens.FONT_UI, font_size), **options)
    if side == "left":
        box.pack(side="left",
                 padx=(0, _sp("xl") if gap is None else gap))
    else:
        box.pack(fill="x", pady=_sp("xs"))
    return var if side == "left" else box


def banner(parent, text, kind="info", wraplength=None, bg=None):
    """内联提示条：kind 只认 info / warn / danger，未知回落 info。

    说明：``tokens`` 未定义 INFO，info 级用主色 ``ACCENT``（不新增令牌）。
    """
    tk = _tk()
    kind = normalize_kind(kind)
    bg = tokens.STATUS_BG if bg is None else bg
    frame = tk.Frame(parent, bg=bg, highlightthickness=1,
                     highlightbackground=tokens.BORDER)
    body = banner_text(text)
    if body:
        options = {}
        if wraplength:
            options["wraplength"] = wraplength
        tk.Label(frame, text=body, bg=bg,
                 fg=getattr(tokens, _KIND_TOKEN[kind]), anchor="w",
                 justify="left", font=(tokens.FONT_UI, tokens.FONT_CAPTION),
                 **options).pack(fill="x", padx=_sp("m"), pady=_sp("s"))
    return frame
