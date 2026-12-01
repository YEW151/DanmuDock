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
BORDER = "#e3e9ef"        # 1px 描边、分隔线
HOVER = "#eef2f6"         # 次级按钮悬停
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
