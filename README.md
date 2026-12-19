# DanmuDock 弹幕坞

> 把 B 站弹幕停靠到 PotPlayer。投屏、本地文件都能用。

![license](https://img.shields.io/badge/license-GPL--3.0-blue)
![python](https://img.shields.io/badge/python-3.12%2B-3776AB)
![platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4)
![version](https://img.shields.io/badge/version-0.7.4-orange)
[![build](https://github.com/YEW151/DanmuDock/actions/workflows/build.yml/badge.svg?branch=main)](https://github.com/YEW151/DanmuDock/actions/workflows/build.yml)

![DanmuDock 在 PotPlayer 上的效果](assets/potplayer_danmaku_demo.png)

**你点一下，才加载。** DanmuDock 不做自动弹幕、不改播放器安装目录；只在你需要时，把当前视频关联到 B 站弹幕，并让 PotPlayer 立刻重读字幕。

📌 [版本计划](https://github.com/YEW151/DanmuDock/blob/main/docs/ROADMAP.md)

## 下载

[![Release](https://img.shields.io/github/v/release/YEW151/DanmuDock?label=release)](https://github.com/YEW151/DanmuDock/releases/latest)

最新版 **v0.7.4**（Windows 10/11 x64）：

- [setup.exe](https://github.com/YEW151/DanmuDock/releases/latest)（推荐，单文件）
- [win64.zip](https://github.com/YEW151/DanmuDock/releases/latest)（便携）
- [SHA256SUMS](https://github.com/YEW151/DanmuDock/releases/latest)

安装包未签名，SmartScreen 提示属正常；先核对 SHA256，再选择“仍要运行”（见 [FAQ](docs/faq.md)）。

## 系统要求

- Windows 10/11 x64
- [Macast](https://github.com/xfangfang/Macast) v0.7
- PotPlayer 1.7.x
- 投屏需手机与 PC 在同一局域网；本地视频直接打开

## 3 步开始

1. 安装 [Macast](https://github.com/xfangfang/Macast) v0.7 和 PotPlayer。
2. 运行 `DanmuDock-0.7.4-setup.exe`（或解压 `DanmuDock-0.7.4-win64.zip` 后运行 `install.bat`）；重启 Macast，在 Renderer 里选 `DanmuDock`。
3. 手机投屏或双击本地视频 → 点播放器右边缘的“弹幕” → 搜片名/粘贴链接 → 点“加载”。

详细步骤见 [使用手册](docs/guide.md)；遇到问题先看 [FAQ](docs/faq.md)。

## 它能做什么

- **投屏 + 本地双路**：B 站 App 等手机投屏，或直接双击本地视频，都能识别当前在播什么。
- **手动触发**：默认不加载；标题可用时只给候选，点“加载”才发请求。
- **不打扰**：投屏默认只留右边缘小标签、不弹面板；投屏是否自动启动也能在设置或托盘右键里一键关掉。
- **多种找法**：站内搜片名、网页搜索、粘贴 BV/av/分P/ep/ss/md/cheese/b23 链接、剪贴板导入。
- **结果表带弹幕数**：每个视频后面直接显示弹幕量（UGC 视频来自搜索响应本身，不额外请求；番剧/影视不显示）。
- **弹幕处理**：XML + seg.so 双通道合并去重；ASS 滚动/顶部/底部/颜色/透明度；过滤、屏蔽单条/用户、时间轴 ±1/±5 秒、字号/速度/行数可调。
- **立即重读**：加载后通过 `WM_DROPFILES` 通知 PotPlayer，不重开、不回进度。
- **画质上限交给播放器**：弹幕坞只加弹幕、不碰视频链路；PotPlayer 挂 madVR 渲染 + LAV 解码后，缩放、色度与暗部过渡更干净，同一片源观感更接近上限（不改变分辨率/码率，组件需自行安装）。
- **多播放器**：投屏和本地 PotPlayer 同时开着也互不顶掉，各自独立字幕/快照/搜索状态。
- **可运维**：缓存目录可改、清理可多选、日志页、窗口尺寸记忆、托盘/菜单重启。
- **关于页/更新检查**：版本、GitHub、启动时检查更新（默认开）、更新日志；只检查并提示，不静默安装。

## 画质：弹幕之外，上限在 PotPlayer

弹幕坞只管弹幕；视频解码与渲染完全交给 PotPlayer。想再进一步，可在 PotPlayer 里自行配置：

- **渲染器 → madVR**（选项 → 视频 → 视频渲染器）：亮度/色度分开做高质量缩放，抖动减少暗部色带，支持 3D LUT 色彩管理与 HDR 逐帧映射。
- **解码器 → LAV Filters**（选项 → 滤镜 → 滤镜/解码器管理 → 添加外部滤镜）：基于 ffmpeg，常见封装与高位深片源兼容更全，硬解选项更清楚。

说清楚：两者都不会增加片源分辨率或码率，1080p 不会变成真 4K；收益取决于片源、屏幕和显卡，好片源配普通屏时差异可能很小。不装也能正常用。madVR 免费版多年未更新、较吃显卡；这些组件需自行安装并注册，DanmuDock 不分发、不代装。

## 界面

![助手面板：① 顶部状态 ② 搜索框 ③ 搜索/加载 ④ 设置入口 ⑤ 底部状态](assets/screenshots/panel-annotated.png)

面板是唯一入口：搜片名或粘链接 → 点“加载” → 弹幕立刻进 PotPlayer。没投屏时保持空白态，不打扰。

## 为什么是手动

手机投屏通常使用第三方 App，没有 B 站 cid，也往往没有可用标题。自动关联不可靠，所以 DanmuDock 默认零打扰：你点一下，才为当前视频请求一次弹幕。标题像片名时，只给候选，不自动加载。

## 怎么工作

```text
手机投屏 / 本地文件
        │
        ▼
Macast 渲染器（薄）──写 bili_state.json──▶ DanmuDock.exe
                                              │
                    解析链接 → XML + seg.so → 合并去重 → ASS
                                              │
                                  WM_DROPFILES → PotPlayer 立即重读
```

- 渲染器只做“感知 + 启动 + 交接”，不承载 UI 和网络重活。
- 助手是唯一 UI 宿主；运行时零第三方依赖（Python 标准库 + `ctypes` 调 Win32）。
- 本地 HTTP 只绑 `127.0.0.1`，带随机 token，不监听公网。

## 更新与卸载

- 更新：关于页「启动时检查更新」（默认开）/「检查更新」；或从 [Releases](https://github.com/YEW151/DanmuDock/releases) 下载新 setup 覆盖安装。只检查并提示，不静默安装。
- 卸载：开始菜单 → 卸载 DanmuDock，或运行 `%LOCALAPPDATA%\DanmuDock\uninstall.bat`；会备份/回退 Macast 配置，详见 [使用手册](docs/guide.md)。

## 0.7.2 新功能

> 0.7.4 修复本地视频识别（文件名整体在括号里时）；0.7.3 只做文档与许可口径对齐，无功能变更。

- **外观主题**：设置 → 外观，20 套浅色/深色配色，点色块即时换、保存后保留；换色不丢当前搜索与选中行。
- **相似弹幕合并 / 导出 ASS**：过滤弹窗可合并相似滚动弹幕；主菜单按当前规则导出 `.ass`，投递失败时手动挂载。
- **主面板 master-detail**：结果/选集分段常驻，右栏固定宽度显示加载状态和已选弹幕。
- **设置更顺手**：内容区可滚动、窗口可缩放；关于并入设置第 8 类；Esc/Enter/焦点按桌面习惯走。

## 已知限制

- 仅 Windows 10/11；实机验证的是 PotPlayer 1.7.x + Macast v0.7，其他版本未逐一测试。
- B 站 Web 接口不是公开契约，接口变动可能导致搜索/弹幕失败；失败会明确报错，不静默。
- 本地视频的快照不会在助手重启后自动恢复，需要重新搜索/加载；投屏会恢复。
- PotPlayer 最小化时自动投递可能失败，恢复窗口后重试；这是 Windows 消息机制的限制。
- 安装包未签名，SmartScreen 可能提示；Release 里附 `SHA256SUMS.txt`，校验后再运行。
- 不支持直播；不下载视频本体；不绕过付费/会员内容。
- madVR / LAV 是可选第三方组件，不在本项目支持范围内；配置与性能问题请查各自文档。

## 从源码运行

```bash
python3 -m py_compile bili_danmaku.py core/*.py helper/*.py macast_plugin/renderer/*.py
python3 -m unittest discover -s tests
```

Windows 上开发形态：

```bat
python -m helper.app --state "%LOCALAPPDATA%\xfangfang\Macast\bili_state.json" --show
```

构建安装包（Windows + PyInstaller）：

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Clean
powershell -ExecutionPolicy Bypass -File packaging\package.ps1
```

产物：`release/DanmuDock-0.7.4-setup.exe`（推荐，单文件）、`release/DanmuDock-0.7.4-win64.zip`（便携）与 `release/SHA256SUMS.txt`（校验和）。

环境自检（装完不放心就先跑这个）：

```bat
"%LOCALAPPDATA%\xfangfang\Macast\helper\DanmuDock.exe" --doctor
```

## 目录

```text
core/            解析、搜索、弹幕、ASS、过滤、配置
helper/          助手（tkinter UI、Win32 消息、多目标会话、本地 HTTP）
macast_plugin/   Macast 独立渲染器（不覆盖官方 potplayer.py）
packaging/       PyInstaller spec、安装/卸载、打包脚本
tests/           单测（`unittest`，CI 跑 3.12 / 3.14）
docs/            使用手册、FAQ、架构取舍、状态契约、安装说明、版本计划
userscript/      B 站页面一键导入
assets/          图标、界面截图与流程图
```

## 文档与项目

- [使用手册](docs/guide.md) · [FAQ](docs/faq.md) · [安装与卸载](docs/install.md) · [架构取舍](docs/architecture.md) · [版本计划](docs/ROADMAP.md)
- [CHANGELOG](CHANGELOG.md) · [CONTRIBUTING](CONTRIBUTING.md) · [SECURITY](SECURITY.md) · [LICENSE](LICENSE)
- [Releases](https://github.com/YEW151/DanmuDock/releases) · [Issues](https://github.com/YEW151/DanmuDock/issues)

## English

DanmuDock is a Windows helper that brings Bilibili danmaku to PotPlayer, both for DLNA casting (via Macast) and for local video files. It is manually triggered, uses only the Python standard library at runtime, and reloads subtitles with `WM_DROPFILES` so playback does not restart. Requires Windows 10/11, Macast v0.7 and PotPlayer. Licensed under GPL-3.0. Optionally, PotPlayer's renderer (madVR) and decoder (LAV Filters) can be configured for cleaner scaling and color; DanmuDock neither bundles nor installs them.

## 作者

由 **YEW151** 开发和维护 · https://github.com/YEW151

## License

**GPL-3.0**（见 [LICENSE](LICENSE)）。Macast 本身是 GPL-3.0；渲染器作为被其主进程 import 的模块属于衍生作品，因此整体按 GPL-3.0 发布。B 站、PotPlayer、Macast 均为其各自权利人所有，本项目与它们没有官方关联。

## 致谢

- [Macast](https://github.com/xfangfang/Macast)：DLNA 接收与渲染器框架。
- [PotPlayer](https://potplayer.daum.net/)：播放器。
- B 站开放 Web 接口与所有分享弹幕的用户。
- 第三方组件与许可证：[THIRD_PARTY.md](THIRD_PARTY.md)。
