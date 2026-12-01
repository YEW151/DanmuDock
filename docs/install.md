# 安装与卸载

> 安装包与脚本已落地；**干净 Windows 机器验收仍在补**。遇到问题请附日志提 Issue。

## 前置

- Windows 10/11 x64。
- [Macast](https://github.com/xfangfang/Macast) v0.7（`Macast-Windows-v0.7.exe`）。
- PotPlayer 1.7.x（`PotPlayerMini64.exe`）。
- 手机与 PC 在同一局域网。

## 安装（推荐：setup.exe）

1. 关闭正在运行的 DanmuDock 助手和 PotPlayer。
2. 双击 Release 里的 `DanmuDock-*-setup.exe`，点“开始安装”。
3. 退出并重启 Macast，在 Renderer 里选 `DanmuDock`。
4. 双击桌面 DanmuDock（或开始菜单）。

安装器调用 `install.ps1`：备份旧 `helper` 目录和 `macast_setting.json`、复制助手/渲染器、设置 Renderer、建快捷方式；`uninstall.bat` 会复制到 `%LOCALAPPDATA%\DanmuDock`。

## 安装（zip 便携方式）

1. 启动一次 Macast，确认托盘图标出现。
2. 解压 Release 里的 `DanmuDock-*-win64.zip`。
3. 双击 `install.bat`。它会：
   - 备份现有 `helper` 目录和 `macast_setting.json`；
   - 复制助手到 `%LOCALAPPDATA%\xfangfang\Macast\helper\`；
   - 复制渲染器到 `%LOCALAPPDATA%\xfangfang\Macast\renderer\bili_danmaku.py`；
   - 把 `Macast_Renderer` 设为 `DanmuDock`；
   - 创建开始菜单快捷方式。
4. 退出并重启 Macast。
5. 手机投屏或双击本地视频，点播放器右边缘“弹幕”加载。

参数：`install.bat -NoRendererSwitch` 不改渲染器；`-NoShortcut` 不建快捷方式。

## 卸载

最省事：**设置 → 卸载 DanmuDock…**（可勾选“同时删除配置、缓存和日志”），或开始菜单的 **卸载 DanmuDock**。

脚本方式（`uninstall.bat` 在 `%LOCALAPPDATA%\DanmuDock`，安装包目录也有一份）：

```bat
uninstall.bat
```

会删除助手与渲染器、恢复安装前的 Renderer、删除两个开始菜单项。加 `-Purge` 同时删除配置/缓存/日志：

```bat
uninstall.bat -Purge
```

助手正在运行时，先从托盘退出；或 `-Force` 强制结束（只匹配本程序路径）。

## 手工安装（开发/排障）

1. 退出 Macast。
2. 备份 `%LOCALAPPDATA%\xfangfang\Macast\renderer\potplayer.py`（可选，官方文件不会被覆盖）。
3. 复制 `macast_plugin/renderer/bili_danmaku.py` 到 Macast 的 `renderer\`。
4. 复制 `dist\DanmuDock\*` 到 `%LOCALAPPDATA%\xfangfang\Macast\helper\`。
5. 启动 Macast，Renderer 选 `DanmuDock`。
6. 运行助手：

```bat
"%LOCALAPPDATA%\xfangfang\Macast\helper\DanmuDock.exe" --show
```

## 从源码运行

```bat
python -m helper.app --state "%LOCALAPPDATA%\xfangfang\Macast\bili_state.json" --show
```

## 构建

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Clean
powershell -ExecutionPolicy Bypass -File packaging\package.ps1
```

## 已知限制

- 安装包未签名，SmartScreen 可能拦截；核对 SHA256。
- 本地 HTTP 需要允许 127.0.0.1 回环（通常默认允许）。
- 其他 PotPlayer 版本、全屏/最小化组合未逐一验证。

## 装完先自检（0.6.2 起）

```bat
"%LOCALAPPDATA%\xfangfang\Macast\helper\DanmuDock.exe" --doctor
```

一条命令列出 Macast 设置与渲染器、渲染器文件、PotPlayer 路径、本地 HTTP 与端口占用、
数据/日志目录可写、弹幕缓存状态；每项后面跟着“缺了该怎么做”。
没有控制台时（打包版双击）会直接弹窗显示，同一份报告也写在
`%LOCALAPPDATA%\DanmuDock\logs\doctor-report.txt`。脚本/CI 用 `--doctor --no-gui`
（不弹窗，只打印并写报告）。

退出码：全正常/只有警告是 0，有失败项是 1。
