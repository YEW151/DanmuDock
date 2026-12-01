# Changelog

本项目从 0.6.0 开始按 [Semantic Versioning](https://semver.org/) 和 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 记录。

## [0.7.1] - 2026-12-01

「自己把自己升级」。

### Added
- 自动更新：启动时检查（默认开，可在关于页关）→ 后台下载 `DanmuDock-<v>-setup.exe` → 按 `SHA256SUMS.txt` 校验 → 关于页「重启并安装」→ 静默安装并自动重开。
- 安装器新增 `--silent / --wait-pid / --relaunch / --log`，无窗口也能安装；`--silent --dry-run` 供构建自检。
- 下载只放行本项目 Release 资产（含 302 后的 GitHub CDN 域名），SHA256 不符立即删包。

### Changed
- 关于页：进度条、下载百分比、失败原因红字、可重试；检查失败不再只写日志。
- `auto_update` 默认改为开；老配置里显式关掉的不覆盖。

### Fixed
- 检查更新在无网络/超时/403 时不再静默失败，状态栏给一次可见提示。

## [0.7.0] - 2026-12-01

「看得清、点得准」：界面令牌化、高 DPI 适配、设置页重构。

### Added
- `helper/tokens.py`：16 个颜色、5 档字号、6 档间距的单一来源（零 tkinter 依赖）；`tools/check_tokens.py` 扫描 `ui.py`、`setup_app.py` 的裸色值。
- 启动前 `SetProcessDpiAwareness(1)`：Windows 125%/150% 下窗口不再被系统位图拉伸。
- 设置页改为左侧分类（播放/弹幕/投屏/启动/网络/卸载）+ 右侧双列参数 + 底部固定保存栏，20 项配置全部保留。
- 安装器接同一套令牌：四态（准备/安装中/完成/失败）、窗口可缩放、DPI 感知、说明随宽度折行；`build-setup.ps1` 支持 `--paths`。

### Changed
- 间距、折行宽、表格行高/列宽、窗口尺寸、悬浮标签按 `tk scaling` 换算；100%/125%/150% 版面比例一致。
- 主窗口按内容定高，底部「怎么用」卡不再被状态栏裁切。
- 说明文字统一 9pt。

### Fixed
- 125%/150% 下主面板底部被状态栏遮挡、设置页沿用旧窗口尺寸（659×1480）打不开。

## [0.6.2] - 2026-12-01

「坏数据不崩、环境能自诊」，外加投屏行为可配置。

### Added
- 新配置 `cast_autostart`（投屏时自动启动助手，默认开）与 `cast_popup`（投屏时自动弹出面板，默认关）；设置页可改，托盘右键可一键切换。
- 关闭 `cast_popup` 时，投屏照常启动并后台自动搜索，只留右边缘小标签，不把面板怼到视频前面。
- `DanmuDock.exe --doctor`：一条命令检查 Macast 设置与渲染器、渲染器文件、PotPlayer 路径、本地 HTTP 与端口占用、数据/日志目录可写、弹幕缓存状态；每项都带修复提示。打包版没有控制台时用弹窗显示，并始终写 `logs/doctor-report.txt`。
- 弹幕响应缓存：按 cid + 分P 存本地，24 小时 TTL，`.tmp` + `os.replace` 原子替换；拉取失败（`DanmakuError` 与真实断网抛的 `ResolveError`）时回退 30 天内的过期缓存，加载提示标「弹幕来自本地缓存（N 小时/分钟前）」。
- 缓存只写“完整结果”：seg 有失败段/坏段（降级）时这次结果不入 24h 缓存，避免把残缺数据固化一整天；降级原因（`seg_errors`）写进日志。
- 主菜单新增「强制刷新弹幕（忽略缓存）」。
- 托盘右键改成分组子菜单：**投屏行为**（两个勾选项）/ **工具**（日志、数据目录、清理缓存、重置标签）；勾选态跟配置走，设置页保存后托盘同步刷新。
- 搜索结果列表新增「弹幕」列：直接显示每个视频的弹幕数（来自搜索响应本身，**零额外请求**）；番剧/影视不显示，也不逐集查询。

### Changed
- seg.so 分段拉取改为容错：单段请求失败先重试再跳过、坏段跳过，已拉到的部分保留（0.6.1 是一段失败整次失败）。
- 停止条件分两套：**连续 5 段成功但无新增**才认为到底；**连续 10 段请求/解析失败**才放弃。失败段与空段分别计数，几段网络抖动不会被当成“拉完了”。
- 同一集 24 小时内重复加载直接走缓存，不再重复请求接口，降低风控概率。

### Fixed
- **重启后助手消失**：`restart()` 复用 `sys.argv`，投屏拉起的那次带着 `--state`，新进程被 `launch_kind` 判成投屏，`cast_autostart=false` 时直接释放锁退出。改为 `--restart-wait` 一律按手动显示处理（重启是用户主动动作）。
- 托盘右键“设置… / 查看日志…”等窗口不出现：主窗收在托盘时对话框被 `transient` 连带隐藏；改为只在主窗可见时才挂 owner，并显式 `lift/focus` 提到前台。
- 设置页“保存/取消”原本在滚动内容最底部，窗口矮时要滚到底才能点；改为窗口底部固定栏，始终可见。

### CI
- 构建流程内同时产出 setup 安装包与 `SHA256SUMS.txt`，Release 一次挂 zip + setup + 校验和，不再手工补文件。
- 构建后跑一次 `--doctor --no-gui` 冒烟（显式等待 + 120s 超时 + 轮询报告），确认自检能跑通并写出报告。

### Known issues
- 安装包未签名；干净 Windows 机器验收未做。
- 安装包未签名带来的 SmartScreen 提示需手动放行。
- `Ctrl+Alt+D` 被其他程序占用时助手会静默降级为无热键（日志有记录）。

### 计划偏差说明
- ROADMAP 原计划「单段失败回退 `list/seg.so`」：2026-12-01 实测 `list/seg.so` 与 `web/seg.so` 完全同构（同 size、同 304 行为），不能作为独立的全量回退通道，遂改为「重试 + 跳过 + 空段/失败段分别计数（5 段无新增 / 10 段失败）」。

0.6.1：修复重启后进程不启动，新增关于页与更新检查，并重打安装包。

### Added
- 关于页：版本、作者、许可证、GitHub 地址；启动时检查更新（默认关闭，只检查并提示，不静默安装）；更新日志/Release/完整 CHANGELOG 入口。

### 合规
- 第三方组件与许可证：`THIRD_PARTY.md` + `licenses/PYTHON.txt`、`licenses/PYINSTALLER.txt`（CPython、Tcl/Tk、PyInstaller；Tcl/Tk 的 `_tk_data/license.terms` 在包内）。

### Fixed
- 修复打包版中“重启”把 `-c` 当成应用参数、argparse 退出后旧进程消失的问题；新进程延迟 1.5 秒接管单实例锁。

### Changed
- 公开文档中的投屏应用名称改为中性表述；安装包与便携包更新为 0.6.1。

## [0.6.0] - 2026-11-30

首个可安装的内测版。作者：YEW151。

### Added
- 安装时创建桌面快捷方式 `DanmuDock`；完成提示与文档改为“双击桌面启动”，卸载时删除。
- 开机自启开关（设置 → 启动，HKCU Run，启动参数 `--minimized`；卸载自动清理）。

- Windows 助手 `DanmuDock.exe`：Macast 渲染器 + PotPlayer 集成，投屏/本地双路。
- B 站链接解析（BV/av/分P/ep/ss/md/cheese/b23）、站内搜索、网页搜索、剪贴板导入。
- XML + seg.so 双通道合并去重，ASS 渲染、过滤、屏蔽、时间轴、字号/速度/行数设置。
- `WM_DROPFILES` 运行中重读字幕；多目标会话隔离；缓存目录可改；日志页。
- 安装器/卸载器（备份、回退、开始菜单快捷方式）；GitHub Actions 构建；使用手册/FAQ/Issue 模板。
- 单文件安装器 `DanmuDock-0.6.0-setup.exe`（内嵌 zip，调用 `install.ps1`；卸载脚本复制到 `%LOCALAPPDATA%\DanmuDock`）。

### Changed

- 产品名从临时的 `BiliDanmaku4PotPlayer` 改为 **DanmuDock 弹幕坞**；数据目录改为 `%LOCALAPPDATA%\DanmuDock`，首次启动从旧目录复制一次。
- 渲染器改为独立 `bili_danmaku.py`，不覆盖官方 `potplayer.py`。
- 默认字号/速度对齐弹弹play：`font_scale=1.0`、230 px/s。

### Fixed

- 换集留下两个 PotPlayer；本地 0 条（残留 DLNA 起播点）；回切“假已加载”；换集清空 ASS 偶发投递失败；本地播放列表换集不联动。
- 投屏退出后主窗口仍显示旧投屏链接和原始 `exited` 状态；改为“（等待投屏）/ 上次投屏已结束”，不再露出签名 URL。

### Known issues

- 安装包未签名；干净 Windows 机器验收未做。
- 热键 `Ctrl+Alt+D` 未逐项点测。
- 其他 PotPlayer 版本、暂停时重绘未验证。
- 本地快照不自动恢复。
