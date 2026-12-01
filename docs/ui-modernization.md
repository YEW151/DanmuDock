# DanmuDock UI 现代化改造方案

- 版本：草案 v1，2026-12-01
- 状态：**已实施（0.7.0：P1/P3/P5；0.7.2：P2/P4/P6a + 外观主题）**
- 依据：`helper/ui.py`（2938 行）与 `packaging/setup_app.py` 的现状评审（见 `docs/ui-review.md`）

---

## 0. 目标与边界

**目标**：在不改产品功能、不改数据契约的前提下，让界面达到"2020s 桌面工具"的观感与手感——单一令牌源、明确层级、键盘可达、反馈内联、安装器与主面板同源。

**边界（重要）**：

| 类型 | 说明 |
|---|---|
| 不改 | 业务逻辑、`core/*`、状态文件契约、`macast_plugin/*`、打包链路 |
| 不改 | 现有配置键名与默认值（视觉改造不新增用户可见配置） |
| 受 Tk 限制 | **无真圆角、无阴影、无 CSS 式动画**——方案里用"留白 + 1px 描边 + 浅底层级"替代，不硬凹 |
| 文件归属 | `helper/ui.py` 由维护者主导，本方案不直接改；落地顺序里标注了实施范围 |

---

## 1. 设计令牌（单文件、单一来源）

新增 `helper/tokens.py`：**纯常量，零 tkinter 依赖**，`ui.py` 与 `setup_app.py` 都从它 import。

### 1.1 颜色（现有 9 个值全部保留，只做归并与补语义色）

| 令牌 | 值 | 状态 | 用途 |
|---|---|---|---|
| `PAGE` | `#f6f8fb` | 沿用 | surface-0 窗口底 |
| `CARD` | `#ffffff` | 沿用 | surface-1 卡片/弹层 |
| `BORDER` | `#e3e9ef` | 沿用 | 1px 描边、分隔线 |
| `TEXT` | `#1f2937` | 沿用 | 正文 |
| `MUTED` | `#6b7280` | 沿用 | 次要文字 |
| `ACCENT` | `#4a9fe0` | 沿用 | 主按钮/进度条/焦点 |
| `ACCENT_DARK` | `#2f8ad0` | 沿用 | 按下 |
| `STATUS_BG` | `#eef3f8` | 沿用 | 悬停/浅底/次级按钮按下 |
| `SURFACE` | `#fbfcfd` | **收编**（原自创） | 输入框/次级白底 |
| `TEXT_ALT` | `#374151` | **收编**（原自创） | 次级正文 |
| `HOVER` | `#eef2f6` | **收编**（原自创） | 悬停底 |
| `DISABLED` | `#9aa0a6` | **收编**（原自创） | 禁用态文字、受保护行 |
| `OK` | `#2e7d32` | 沿用 | 成功/可用 |
| `SELECT` | `#d6e9fb` | **收编**（原自创） | 列表/表格选中行 |
| `WARN` | `#b26a00` | **预留**（P6 内联提示用，P1 无使用点） | 警告（seg 降级、缓存过期） |
| `DANGER` | `#c0392b` | **新增** | 危险（卸载、删除、不可逆） |

**被消灭的自创值**：`#fbfcfd`(7) → `SURFACE`；`#374151`(3) → `TEXT_ALT`；`#d6e9fb`(2) → `SELECT`；`#f1f4f8`(2) → `STATUS_BG`；`#eef2f6`(1) → `HOVER`；`#9aa0a6`(1) → `DISABLED`。

### 1.2 排版（三级收敛）

| 名称 | 字号/字重 | 用途 | 现状对应 |
|---|---|---|---|
| `FONT_DISPLAY` | 15 bold | 产品名、当前片名 | 已有 15 bold |
| `FONT_DIALOG` | 16 bold | 对话框标题（设置/日志/清理/关于） | 新增 |
| `FONT_TITLE` | 11 semibold(=bold) | 卡片标题、分组标题 | 现在混用 10/11/12 |
| `FONT_BODY` | 10 normal | 正文、输入框、按钮 | 现在 9/10 混用 |
| `FONT_CAPTION` | 9 normal | 辅助说明、元信息 | 9 |
| `FONT_MONO` | 9 Consolas | 日志、token、cid | 已有 |
| 族 | `Microsoft YaHei UI`（**FAB 也从 `Microsoft YaHei` 改过来**） | | |

**去掉的字号**：8、14（8 是主要可读性杀手，14 与 15 重复）。

### 1.3 间距与栅格

`SPACE_XS=4 / S=8 / M=12 / L=16 / XL=20 / XXL=24`，规则：

- 窗口外边距 `XL(20)`；卡片之间 `M(12)`；卡片内边距 `L(16)`
- 控件纵向间距 `S(8)`；同组元素 `XS(4)`
- 现有 `pady` 的 2/3/6/7/10/14 全部归到上面 6 档

### 1.4 层级表达（Tk 下的"现代感"替代）

无阴影可用，改用三层可辨的层级：

```
层 0  PAGE(#f6f8fb)          ← 窗口底
层 1  CARD(#ffffff)+BORDER   ← 卡片
层 2  STATUS_BG(#eef3f8)     ← 卡片内的次级区块 / 表格表头 / 内联提示底
```

规则：**同层不相邻堆叠**（卡片里再放卡片 → 改用层 2 底色 + 无描边），避免"框中框"。

### 1.5 禁用态（统一规则）

- 文字色用 `DISABLED`，容器底用 `STATUS_BG`；禁用期间**无 hover**（`activebackground` 与常态同值，不进 `HOVER`）
- 主按钮禁用时保留 `ACCENT` 底，文字降到 `DISABLED`，不用透明度模拟
- 表格里的"受保护/不可操作"行同样用 `DISABLED` 前景，不另造新色

---

## 2. 组件规范（新增 `helper/widgets.py`）

把现在散在 `ui.py` 里的 `_btn`、`_card` 与各处手写控件收成 6 个组件，两处界面（主面板 + 安装器）共用：

| 组件 | 签名 | 规范 |
|---|---|---|
| `card(parent, level=1)` | 返回 Frame | level1=CARD+BORDER 1px；level2=STATUS_BG 无描边 |
| `button(parent, text, cmd, kind="secondary")` | kind ∈ primary/secondary/ghost/danger | primary=ACCENT 底白字 bold；secondary=CARD+BORDER；ghost=无底无框 hover 变 STATUS_BG；danger=DANGER 底白字 |
| `section(parent, title)` | 分组标题 + 右侧可选操作 | TITLE 字号 + MUTED，标题下方 8px 留白 |
| `field(parent, label, var)` | 标签 + 输入框 | 输入框：CARD 底 + BORDER 描边 + ACCENT 焦点环（**消灭 `#fbfcfd`**） |
| `toggle(parent, text, var)` | 复选框行 | 行内左对齐，整行可点（现在只有小方块可点） |
| `banner(parent, kind)` | 内联提示条（**P6 再做**；P1 不建 `*_BG` 令牌，只留 `WARN`/`DANGER` 前景色） | kind ∈ ok/warn/danger，左侧色条 3px |

**验收**：`ui.py` 中不再出现裸 `#` 色值（除 `tokens.py`），用 `tools/check_tokens.py` 强制。

---

## 3. 布局改造

### 3.1 主面板：master-detail（替代现在的"一个洞口两副面孔"）

现状问题：搜索结果表与选集共用同一空间，`pack_forget()` 互斥，阶段不可见。

**方案**：

```
┌ 工具栏 ────────────────────────────────────────────────┐
│ [弹] DanmuDock 弹幕坞        ● 已连接    [设置] [⋯]   │
├────────────────────┬──────────────────────────────────┤
│ 左：常驻列表 (60%)  │ 右：详情/操作 (40%，固定 360)     │
│                    │                                  │
│ [搜索结果][选集]    │  当前目标：相棒25-6              │
│ ← 分段控件常驻      │  已加载 23 条 · 来源：缓存 2h    │
│                    │  ────────────────────────────    │
│ ▸ 标题 来源 集数 弹幕│  [加载] [关闭弹幕] [强制刷新]   │
│ ▸ …                │  偏移 [−1][+1][−5][+5][归零]    │
│                    │  过滤：无过滤                     │
├────────────────────┴──────────────────────────────────┤
│ 内联提示条（成功/警告/错误，不弹模态）                  │
└───────────────────────────────────────────────────────┘
```

要点：

1. **搜索与选集改为分段控件（Segmented）常驻**，不再消失；空状态给引导文案。
2. **右栏固定宽度**，操作区不随内容长度跳动（现在是 `wraplength` 自适应，长标题会把按钮挤下去）。
3. **状态块持久化**：`已加载 23 条 · 来源：缓存（2 小时前） · seg 缺失 1 段` 常驻右栏，而不是在一次 note 里闪掉。
4. 工具栏把「设置/关于」从文字链接改成 ghost 按钮（有 hover 底、可聚焦），可发现性提升。

### 3.2 设置页：左侧分类导航 + 右侧内容 + 底部固定保存栏

现状：20+ 项平铺一张卡片，找一项要整页滚。

**方案**（920×680 不变）：

```
┌ 设置 ───────────────────────────────────────────┐
│ 播放    │  播放                                         │
│ 弹幕    │  ┌────────────────────────────────────────┐  │
│ 投屏    │  │ 宽度 / 高度 / 底部保留 / 行高 …        │  │
│ 启动    │  └────────────────────────────────────────┘  │
│ 网络    │                                              │
│ 危险区  │                                              │
├─────────┴──────────────────────────────────────────────┤
│ 改完点保存；热键/端口需要重启助手      [取消] [保存]   │
└────────────────────────────────────────────────────────┘
```

分组映射（现有 21 项 + 2 个投屏开关一次归位）：

| 分类 | 现有项 |
|---|---|
| 播放 | width、height、bottom_reserve、line_height、max_on_screen、max_lanes、font_name、font_scale、speed、opacity |
| 弹幕 | clipboard、auto_match、auto_search、reload_mode、filter（入口） |
| 投屏 | `cast_autostart`、`cast_popup`（**这两个本来就该在一起**） |
| 启动 | autostart、auto_update |
| 网络 | http_enabled、http_port、http_token、cache_dir |
| 危险区 | 卸载（现有独立卡片，保留） |

### 3.3 安装器：单窗口三态，与主面板同源

现状：默认 tk 脸 + 自创色 + 默认绿进度条。

**方案**（640×480 不变）：

| 态 | 内容 |
|---|---|
| ① 欢迎 | 白卡片：产品名（DISPLAY）+ 一段说明 + 「安装位置」「会备份什么」两行 caption + 主按钮「开始安装」 + ghost「取消」 |
| ② 安装中 | 进度条（ACCENT）+ 当前步骤一行大字 + 日志区（层 2 底、可折叠，默认 6 行） |
| ③ 完成 | OK 色对勾 + 「安装完成」+ 三条下一步（重启 Macast / 选 Renderer / 打开 DanmuDock） + 主按钮「立即打开 DanmuDock」 + ghost「关闭」 |
| 失败 | DANGER 色 + 失败原因 + 「查看日志」「重试」 |

---

## 4. 交互现代化清单

| 项 | 现在 | 改为 |
|---|---|---|
| 反馈 | 12 处 `showerror` 模态 + 状态栏双播报 | **内联 banner**（ok/warn/danger）承担常规反馈；仅"安装失败/写 ASS 失败"这类致命错误用模态 |
| 键盘 | 只有 `<Return>` 3 处 | `Ctrl+K` 聚焦搜索、`Enter` 搜索/加载、`Esc` 关闭对话框、`F5` 强制刷新、`Tab` 全流程可达且有焦点环 |
| 双击 | 结果/选集双击加载，无提示 | 列表首行下方灰字「双击加载」；或选中后主按钮文案变「加载第 3 集」 |
| 忙碌 | 按钮禁用 + 文案变化 | 增加**局部骨架**（列表区淡出 + "搜索中…"），避免整窗僵住感 |
| 空状态 | 无（一片空） | 三种空状态文案：未投屏 / 无搜索结果 / 未加载弹幕，各带一个主行动 |
| 危险 | 卸载/清理二次确认 | 保留；补「结果回执」（清了几个文件、省了多少 MB） |
| 时间轴 | 输入框 + 步进 | 加 `Scale` 滑块（−5~+5s，步进 0.1）+ 输入框同步，调完立刻回执「已应用 +2.0s」 |
| 列表选择 | 单击选中、双击加载 | 保留，但增加右键菜单（加载/复制链接/加入屏蔽） |

**不做**（Tk 成本过高/收益低）：真圆角、阴影、页面切换动画、自定义标题栏。

---

## 5. 分阶段落地（每阶段独立提交、可回滚）

| 阶段 | 内容 | 改的文件 | 预估 | 实施 |
|---|---|---|---|---|
| **P1** | 令牌收口：`helper/tokens.py` 新建；6 个自创色归一；字号收敛三级；间距归 6 档；FAB 字体改 `FONT_UI`；加 `tools/check_tokens.py` | `tokens.py`(新)、`ui.py`、`tools/` | 半天 | 本次 |
| **P2** | 组件化：`helper/widgets.py`（card/button/section/field/toggle/banner），ui.py 内替换 | `widgets.py`(新)、`ui.py` | 1 天 | 本次 |
| **P3** | 安装器同源：`setup_app.py` import tokens/widgets，单窗口三态 | `setup_app.py`、`DanmuDock.spec`(如需 hiddenimport) | 半天 | 本次 |
| **P4** | 主面板 master-detail：分段控件 + 固定右栏 + 持久状态块；`helper/app.py` 的 `LoadResult` 增加 `seg_failed` / `seg_bad` / `seg_degraded`（状态块据此显示 seg 降级） | `ui.py`、`helper/app.py` | 1~2 天 | 本次 |
| **P5** | 设置页分类导航 | `ui.py` | 1 天 | 本次 |
| **P6** | 快捷键 + 内联 banner + 空状态 + 时间轴滑块 | `ui.py` | 1 天 | 本次 |
| **P7**（可选） | 深色模式令牌双套（读 `AppsUseLightTheme`）+ 高 DPI（`tk scaling`） | `tokens.py`、`ui.py` | 1~2 天 | 本次 |

**依赖**：P2 依赖 P1；P3 依赖 P1（不依赖 P2，可并行）；P4/P5/P6 依赖 P2。

---

## 6. 每阶段验收方式

| 阶段 | 验收 |
|---|---|
| P1 | `tools/check_tokens.py` 全过（无裸色值）；`test_ui_names.py` 等既有用例不红；同分辨率截图前后对比 |
| P2 | 同上 + 六个组件各有单测（纯逻辑：kind→颜色映射）；无 tkinter 环境下 `import helper.widgets` 不报错 |
| P3 | `setup.exe --dry-run` rc 0；安装器三态各截一张图；与主面板并排比对色值一致 |
| P4 | 主面板手动走通：投屏→搜索→选集→加载→关闭；分段控件状态不丢；窗口 1000×680 / 最小尺寸下无裁切 |
| P5 | 设置页 6 个分类都能切，保存栏始终固定底部；20 项全部可改可存 |
| P6 | 键盘全流程不碰鼠标走通一次；banner 出现后 4s 自动淡出（或点击关闭） |
| P7 | 切换系统深浅色，重启助手后令牌跟随；150% 缩放下 9pt 仍清晰 |

---

## 7. 评审关注的 9 个点

1. **令牌冲突**：`tokens.py` 的 9 个沿用值是否与 `ui.py` 现状逐字一致？新增的 `SELECT_BG/WARN/DANGER/*_BG` 是否与既有设计冲突？
2. **依赖方向**：`tokens.py` 必须零 tkinter 依赖（安装器 onefile 也要 import），是否接受？`widgets.py` 可以依赖 tkinter，但 `ui.py` 之外不应有第二个 UI 框架入口。
3. **打包影响**：`setup_app.py` import `helper.tokens` 需要给 `DanmuDock.spec` / `build-setup.ps1` 加 `hiddenimports` 或 `--paths`，是否可行？
4. **测试影响**：`tests/test_ui_names.py`、`test_ui_texts.py`、`test_fab_place.py`、`test_helper_app.py` 里依赖控件名/文案的用例，P2/P4/P5 会不会红？
5. **几何记忆**：`_ui_state` / `_remember_geometry` 按 `key` 存窗口尺寸，P4/P5 改布局后旧尺寸是否需要一次性重置？
6. **快捷键冲突**：`Ctrl+K`/`F5` 是否与 PotPlayer 全局热键、`Ctrl+Alt+D` 冲突？
7. **深色模式**：读 `HKCU\...\Personalize\AppsUseLightTheme` 是否引入权限/异常面？纯浅色是否先不做？
8. **高 DPI**：把字号全改 pt + `tk scaling` 后，现有 `wraplength`（写死 320/520/360）是否需要同步改？
9. **工作量与顺序**：P1→P6 的顺序是否与你手上的改动（投屏开关、doctor、CI）冲突？建议把 P1/P3 先做（低风险、收益立竿见影），P4 放最后。

---

## 8. 交付物

- 本方案：`docs/ui-modernization.md`
- 现状评审：`docs/ui-review.md`
- 落地后预期：`helper/tokens.py`、`helper/widgets.py`、`tools/check_tokens.py`、改造后的 `setup_app.py` 与 `ui.py`
