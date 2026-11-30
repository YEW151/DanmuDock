# Changelog

本项目从 0.6.0 开始按 [Semantic Versioning](https://semver.org/) 和 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 记录。

## [0.6.1] - 2026-11-30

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
