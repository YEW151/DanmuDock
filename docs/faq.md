# DanmuDock FAQ

## 为什么点“加载”才有弹幕？

手机投屏通常使用第三方 App，没有 B 站 cid，也往往没有可用标题。自动关联不可靠，所以默认不加载；你点一下，才为当前视频请求一次。

## 自动搜索会偷偷加载吗？

不会。`auto_search` 只搜并选中候选，加载必须你点。可以在设置里关掉自动搜索。

## 投屏没有标题怎么办？

直接搜片名，或粘贴 B 站链接。标题不可用时，DanmuDock 不会拿设备名当片名。

## 显示“0 条”怎么办？

先确认片名/链接对，再换一部视频试。本地视频固定从 0 秒对齐；投屏用 DLNA 起播点。仍为 0 就看日志里的“合并 N 条 → 显示 0 条”，把日志附到 Issue。

## 字幕加载了但 PotPlayer 不刷新？

DanmuDock 用 `WM_DROPFILES` 通知重读。没反应时按 `Ctrl+Alt+Y`，或关掉弹幕再加载。PotPlayer 最小化时可能投递失败，恢复窗口后重试。

## Macast 里找不到 DanmuDock？

确认 `%LOCALAPPDATA%\xfangfang\Macast\renderer\bili_danmaku.py` 存在；重启 Macast；检查 `macast_setting.json` 的 `Macast_Renderer` 是否为 `DanmuDock`。

## 支持 B 站 App 直投吗？

支持，但属于加分项。没有标题时走手动搜索/粘贴。

## 支持直播吗？

不支持。直播时间轴不固定，需要另一套实时方案。

## 支持 macOS / Linux 吗？

暂不支持，Windows 优先。Macast 本身跨平台，但本项目的 Win32 消息、托盘、热键是 Windows 实现。

## 本地视频重启助手后会自动恢复弹幕吗？

不会。本地没有 URL 键，快照按 pid 分文件保存但重启不自动恢复；重新搜/加载即可。投屏会按上次地址恢复。

## 缓存和日志在哪？

默认 `%LOCALAPPDATA%\DanmuDock\`：`logs/bili_helper.log`、`runtime/`。缓存目录可在设置里改。

## 为什么安装包没签名？

> exe 属性里的作者/版权只是元数据，不是 Authenticode 签名；要减少 SmartScreen 提示需要代码签名证书（EV 证书见效最快）。

0.6.1 暂无代码签名证书。SmartScreen 提示时核对 Release 的 SHA256，再选择“仍要运行”。

## 会收集我的数据吗？

不会。没有遥测，不上传播放记录；本地 HTTP 只绑 127.0.0.1 且带 token。

## 可以商用/闭源分发吗？

不可以。项目是 GPL-3.0；衍生作品需按 GPL 开源。B 站、PotPlayer、Macast 的商标与接口归各自权利人。

## 怎么提 Bug？

用 GitHub Issue 模板，附版本、系统、播放器版本、复现步骤和脱敏日志。见 [反馈模板](../.github/ISSUE_TEMPLATE/bug_report.yml)。
