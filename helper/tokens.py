"""设计令牌：颜色 / 字号 / 间距 / 字体族的单一来源。

只放常量，**零 tkinter 依赖**——`helper/ui.py` 与 `packaging/setup_app.py`
都从这里取值，安装器 onefile 打包时也能直接 import。

约束（0.7.0 P1）：
- 不做伪圆角 / 阴影 / 渐变，Tk 表达不了的一律不硬凹；
- 值已定稿（16 色 + 6 档字号 + 6 档间距），不得增删改值；
- 规范没覆盖的细节先问，不自创。
"""

# ---- 颜色 ----------------------------------------------------------
PAGE = "#f6f8fb"          # surface-0：窗口底
SURFACE = "#fbfcfd"       # 输入框 / 只读框底（比 CARD 略沉）
CARD = "#ffffff"          # surface-1：卡片 / 弹层
BORDER = "#e3e9ef"        # 1px 分隔线（卡片内部）
BORDER_STRONG = "#d5dee8"  # 卡片外框：比分隔线深一档，150% 下也看得出边界
HOVER = "#eef2f6"         # 次级按钮悬停
BUTTON_BG = "#eaf1f8"     # 次按钮底：白卡上也要有「能按」的块感
BUTTON_BG_ACTIVE = "#dbe7f3"  # 次按钮悬停/按下
SELECT = "#d6e9fb"        # 列表 / 表格选中行
TEXT = "#1f2937"          # 正文
TEXT_ALT = "#374151"      # 正文次级（提示行、说明段）
MUTED = "#6b7280"         # 次要文字
DISABLED = "#9aa0a6"      # 禁用文字 / 灰色保护行
ACCENT = "#4a9fe0"        # 主按钮 / 进度条 / 焦点
ACCENT_DARK = "#2f8ad0"   # 主按钮按下
STATUS_BG = "#eef3f8"     # 浅底区块 / 表头 / 禁用态底
OK = "#2e7d32"            # 成功
WARN = "#b26a00"          # 预留给 P6 内联提示（seg 降级 / 缓存过期），P1 无使用点
DANGER = "#c0392b"        # 危险（卸载、删除、不可逆）

# ---- 主题（0.7.2）：只换配色，不动排版 ------------------------------
# 一套主题 = 一个主色 + 由它兑出来的底色；名字沿用洛雪音乐助手那一套。
# 运行中换色走 HelperUI._apply_theme_live()（改常量 + 遍历控件改色）。
_PALETTE_KEYS = ("PAGE", "SURFACE", "CARD", "BORDER", "BORDER_STRONG",
                 "HOVER", "BUTTON_BG", "BUTTON_BG_ACTIVE", "SELECT",
                 "TEXT", "TEXT_ALT", "MUTED", "ACCENT", "ACCENT_DARK",
                 "STATUS_BG")
_DEFAULT_PALETTE = {key: globals()[key] for key in _PALETTE_KEYS}


def _mix(color, target, ratio):
    """把 color 往 target 方向混 ratio（0=原色，1=target）。"""
    color = color.lstrip("#")
    target = target.lstrip("#")
    out = []
    for i in (0, 2, 4):
        a = int(color[i:i + 2], 16)
        b = int(target[i:i + 2], 16)
        out.append("%02x" % round(a + (b - a) * ratio))
    return "#" + "".join(out)


_LIGHT_RATIOS = {          # 浅色主题：底色带明显色相，不再是"白里透一点"
    "PAGE": 0.90, "SURFACE": 0.94, "BORDER": 0.72, "BORDER_STRONG": 0.58,
    "HOVER": 0.82, "BUTTON_BG": 0.78, "BUTTON_BG_ACTIVE": 0.68,
    "SELECT": 0.60, "STATUS_BG": 0.86,
}
_DEEP_RATIOS = {           # 深色主题：底子明显压深
    "PAGE": 0.82, "SURFACE": 0.88, "BORDER": 0.62, "BORDER_STRONG": 0.46,
    "HOVER": 0.74, "BUTTON_BG": 0.68, "BUTTON_BG_ACTIVE": 0.56,
    "SELECT": 0.48, "STATUS_BG": 0.78,
}


def _derive(accent, deep=False):
    """主色 → 一套主题（页面/卡片/边框/按钮底都从主色兑白）。"""
    r = _DEEP_RATIOS if deep else _LIGHT_RATIOS
    return {
        "ACCENT": accent,
        "ACCENT_DARK": _mix(accent, "#000000", 0.18),
        "PAGE": _mix(accent, "#ffffff", r["PAGE"]),
        "SURFACE": _mix(accent, "#ffffff", r["SURFACE"]),
        "CARD": "#ffffff",
        "BORDER": _mix(accent, "#ffffff", r["BORDER"]),
        "BORDER_STRONG": _mix(accent, "#ffffff", r["BORDER_STRONG"]),
        "HOVER": _mix(accent, "#ffffff", r["HOVER"]),
        "BUTTON_BG": _mix(accent, "#ffffff", r["BUTTON_BG"]),
        "BUTTON_BG_ACTIVE": _mix(accent, "#ffffff", r["BUTTON_BG_ACTIVE"]),
        "SELECT": _mix(accent, "#ffffff", r["SELECT"]),
        "STATUS_BG": _mix(accent, "#ffffff", r["STATUS_BG"]),
        "TEXT": "#1f2937",
        "TEXT_ALT": "#374151",
        "MUTED": "#6b7280",
    }


# 名字 → 主色；None = 保留当前默认蓝。洛雪那批取 createThemes.js 的主色原值，
# 深色主题只借主色，底子由 _derive(deep=True) 压出来。
THEMES = {
    "default": None,
    "mint": "#45b98a",      # 薄荷果冻（自拟）
    "peach": "#df8a4e",     # 蜜桃果冻（自拟）
    "green": "#4daf7c",     # 绿意盎然
    "blue": "#3498db",      # 蓝田生玉
    "indigo": "#4d83af",    # 蛋雅深蓝
    "orange": "#f5ab35",    # 橙黄橘绿
    "red": "#d64541",       # 热情似火
    "pink": "#f1828d",      # 粉装玉琢
    "purple": "#9b59b6",    # 重斤球紫
    "gray": "#6c7a89",      # 灰常美丽
    "teal": "#336e7b",      # 青出于黑
    "qingre": "#4f62d0",    # 清热板蓝
    "ink": "#2f2f2f",       # 近墨者黑
    "wine": "#c0392b",      # 新年快乐
    "plum": "#4a3752",      # 月里嫦娥
    "forest": "#1e6b4f",    # 墨林（自拟）
    "midnight": "#1f3a5f",  # 午夜蓝（自拟）
    "steel": "#34495e",     # 铁灰（自拟）
    "coffee": "#5d4037",    # 咖啡（自拟）
}
DEEP = frozenset({"ink", "wine", "plum", "forest", "midnight", "steel",
                  "coffee"})
THEME_LABELS = {
    "default": "默认蓝", "mint": "薄荷果冻", "peach": "蜜桃果冻",
    "green": "绿意盎然", "blue": "蓝田生玉", "indigo": "蛋雅深蓝",
    "orange": "橙黄橘绿", "red": "热情似火", "pink": "粉装玉琢",
    "purple": "重斤球紫", "gray": "灰常美丽", "teal": "青出于黑",
    "qingre": "清热板蓝", "ink": "近墨者黑", "wine": "新年快乐",
    "plum": "月里嫦娥", "forest": "墨林", "midnight": "午夜蓝",
    "steel": "铁灰", "coffee": "咖啡",
}


def theme_accent(name):
    """主题的展示色（色块用）；默认主题返回原来的蓝。"""
    return THEMES.get(str(name or "")) or _DEFAULT_PALETTE["ACCENT"]


def apply_theme(name):
    """换调色板；未知名字回默认。返回实际生效的名字。"""
    key = str(name or "").strip().lower()
    if key not in THEMES:
        key = "default"
    palette = dict(_DEFAULT_PALETTE)
    if THEMES[key]:
        palette.update(_derive(THEMES[key], key in DEEP))
    for field, value in palette.items():
        globals()[field] = value
    return key


# ---- 字号（pt；bold 由使用方决定，这里只给字号） --------------------
FONT_DISPLAY = 15         # 页标题 / 产品名（15 bold）
FONT_DIALOG = 16          # 对话框标题（16 bold）
FONT_TITLE = 11           # 卡片标题（11 bold）
FONT_BODY = 10            # 正文 / 输入框 / 按钮
FONT_CAPTION = 9          # 说明 / 元信息
FONT_MONO = 9             # 日志 / 代码（配 FONT_CODE）

# ---- 间距（px） ----------------------------------------------------
SPACE_XS = 4
SPACE_S = 8
SPACE_M = 12
SPACE_L = 16
SPACE_XL = 20
SPACE_XXL = 24

# ---- 字体族 --------------------------------------------------------
FONT_UI = "Microsoft YaHei UI"
FONT_CODE = "Consolas"
