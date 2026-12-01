# 第三方组件与许可证

DanmuDock 的 Windows 安装包与便携包包含下列第三方组件。**随包分发**的组件附许可证文本；用户自装的软件只做说明。

## 随包分发

| 组件 | 版本 | 许可证 | 在包里的形态 | 许可证文本 |
| --- | --- | --- | --- | --- |
| CPython | 3.14 | PSF-2.0 | `helper/_internal/python314.dll` 及标准库 | [licenses/PYTHON.txt](licenses/PYTHON.txt) |
| Tcl/Tk | 8.6 | Tcl/Tk license（BSD 风格） | `tcl86t.dll`、`tk86t.dll`、`_tk_data/` | 包内 `_tk_data/license.terms` |
| PyInstaller 引导程序 | 构建时版本 | GPL-2.0-or-later + Bootloader Exception | `DanmuDock.exe`、setup.exe 的启动部分 | [licenses/PYINSTALLER.txt](licenses/PYINSTALLER.txt) |
| Microsoft VC++ 运行库 | 14.x | Microsoft 可再分发运行库条款（专有） | `VCRUNTIME140.dll` | 不附全文，见 [微软说明](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) |
| DanmuDock | 0.7.0 | GPL-3.0 | 助手、渲染器、安装脚本 | [LICENSE](LICENSE) |

## 用户自装、不随包分发

| 组件 | 版本 | 许可证 | 用途 | 链接 |
| --- | --- | --- | --- | --- |
| Macast | v0.7 | GPL-3.0 | DLNA 接收与渲染器宿主 | https://github.com/xfangfang/Macast |
| CherryPy | Macast 自带 | BSD-3-Clause | 渲染器的本地 HTTP（经 Macast） | https://cherrypy.dev |
| PotPlayer | 1.7.x | 专有 | 播放器 | https://potplayer.daum.net/ |

B 站 Web 接口是服务，不是开源软件；本项目只按公开接口请求数据。

## 说明

- 本项目整体以 GPL-3.0 发布；渲染器作为被 Macast 主进程 import 的模块属于衍生作品，见 README「License」。
- Python 与 Tcl/Tk 的许可证要求在再分发时保留版权与许可声明；PyInstaller 的 Bootloader Exception 允许把本程序按 GPL-3.0 打包，不要求改用 GPL 以外的许可。
- 0.6.1 起，包内已含 Tcl/Tk 的 `_tk_data/license.terms`，以及 `licenses/PYTHON.txt`、`licenses/PYINSTALLER.txt`。

## 发布要求

1. 打包时把本文件与 `licenses/` 目录放进 zip 根目录（setup.exe 内嵌同一份 zip，因此只需维护一处）。
2. `packaging/DanmuDock.spec` 已包含 `(THIRD_PARTY.md, ".")` 与 `(licenses, "licenses")`；改动时保留，不要删除 `_tk_data/license.terms`。
3. 安装后许可证位于助手目录的 `_internal\THIRD_PARTY.md` 与 `_internal\licenses\`；zip 根另有副本；卸载时与助手一起删除。
