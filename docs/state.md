# 插件 ↔ 助手 状态契约（M3/M4/M5 + 本地播放）

插件是 Macast 主进程里的一个 Python 模块，不能 import 本仓库的 `core/`；
它只负责“感知投屏 + 启动 PotPlayer + 把状态写文件”。下载/转 ASS/运行中重载都在助手侧。

## 文件位置

**两套目录，各管各的**：Macast 目录只放插件自己的东西；本程序的数据默认在
`%LOCALAPPDATA%\DanmuDock\`（缓存目录 `cache_dir` 可在设置改到别的盘；旧版混在 Macast 目录，首次启动自动迁移配置）。

### 本程序目录（助手所有）

| 路径 | 作用 |
|---|---|
| `bili_helper.json` | 配置（设置、token、`fab_offset`、`sync_offsets`、`blocks`） |
| `logs/bili_helper.log` | 运行日志（512 KB 轮转，保留 2 份） |
| `runtime/macast.ass` | **投屏目标当前 ASS**（加载/关闭弹幕都写这里） |
| `runtime/last_danmaku.json` | 投屏目标快照（单文件、覆盖写；关闭弹幕时删除） |
| `runtime/local/` | 本地目标的 ASS 与快照（`macast-local-<pid>.ass` / `snapshot-local-<pid>.json`） |
| `runtime/ui.json` | 各窗口尺寸/位置记忆 |
| `bili_helper.lock` | 单实例锁 |
| `bili_helper.show` | 再次启动助手时写它，已运行实例看到后弹面板并删除 |
| `runtime/dmcache/<cid>[-pN].json` | 弹幕响应缓存（0.6.2）：24h TTL，`.tmp` + `os.replace` 原子写；坏了/过期当没有 |

### Macast 目录（插件所有，助手只读）

`%LOCALAPPDATA%\xfangfang\Macast\`

| 文件 | 作用 |
|---|---|
| `bili_state.json` | 插件写、助手读的状态（原子替换） |
| `macast.ass` | 插件预挂的空 ASS（首次投屏用；助手加载后 PotPlayer 改读 `runtime/macast.ass`） |
| `potplayer_debug.log` | 插件调试日志（时间 + 事件） |

## 清理缓存

`⋯ → 清理缓存…` 或托盘右键同项。会**先关闭当前弹幕**，再列出可清理项（类型/说明/大小/时间）供多选：

- 投屏 ASS 与投屏快照（`runtime/macast.ass`、`runtime/last_danmaku.json`）；
- 本地缓存（`runtime/local/` 下的 `macast-local-<pid>.ass` / `snapshot-local-<pid>.json`）；
- `logs/` 里旧轮转日志（`bili_helper.log.1/.2`，当前日志保留）；
- 旧版 `danmaku/<cid>.ass` 归档（如存在）。

正在使用的字幕灰显，选中只清空不删除；投屏快照可自动清，本地缓存手动选。
配置、屏蔽名单、时间轴偏移、`bili_helper.json`、锁文件、`bili_state.json` 都不动；
`danmaku/` 里非 `<数字>.ass` 的用户文件也不动。删除失败会重试 3 次（PotPlayer 可能短暂占用文件）。

## bili_state.json

```json
{
  "url": "http://192.168.1.10:13929/...",
  "title": "手机投屏的标题",
  "title_source": "dlna",
  "start": 0,
  "pid": 12345,
  "ass": "C:\\Users\\...\\Macast\\macast.ass",
  "status": "playing",
  "ts": 1790000000,
  "player": "potplayer"
}
```

`title_source`：`dlna` = 投屏端真的给了 `dc:title`；`fallback` = 没给，值是 Macast 设备友好名；空 = 还没标题。助手只在 `dlna` 时拿标题做建议。

`status`：

| 值 | 含义 |
|---|---|
| `starting` | 已收到 URL，PotPlayer 进程还没起来 |
| `playing` | PotPlayer 已启动，已带 `macast.ass` |
| `stopped` | 收到 stop / 新投屏替换；`url` 已清空 |
| `exited` | PotPlayer 自己退出（用户关窗） |
| `deeplink` | 收到 `bilibili://` 深链，PotPlayer 打不开，只进接收状态 |
| `error` | 找不到 PotPlayer 或启动异常；带 `error` 字段 |

## 助手约定

1. 启动参数：`DanmuDock.exe --state <bili_state.json>`。
2. 轮询/监听状态文件；`status=playing` 时显示悬浮按钮并记住当前 URL/标题。
3. 用户点“加载”后：解析 URL → 取 cid → 拉弹幕 → 生成 ASS → 覆写 `macast.ass`。
4. 运行中让 PotPlayer 重载：M5 已选 `WM_DROPFILES`（见下）；备用 `Ctrl+Alt+Y`；
   失败退路是重开 + `/seek`。
5. 助手不得杀不是自己启动的 PotPlayer 进程；插件只杀自己记录的 pid。

## 本地播放（不走 Macast）

用户直接双击视频打开 PotPlayer 时没有 `bili_state.json`。助手每秒枚举一次可见窗口
（结果缓存 2 秒，`HelperApp.detect_local_media`），只认标题形如
`「… 文件名.mkv - PotPlayer」` 且扩展名在白名单里的窗口：

- 片名 = 去扩展名、方括号内容、画质词后的文件名（`helper/local_media.py`，纯函数）；
- 关键词 = `clean_search_title(片名)`，集号 = `title_episode(片名)`，只搜不加载；
- 加载/过滤/时间轴/关闭弹幕的 WM_DROPFILES 目标用该窗口的 pid（`HelperApp.player_pid`）；
- 本地播放没有 URL，不写 `matches`/`series`；快照写 `runtime/local/snapshot-local-<pid>.json`；
  同一 PotPlayer 里换文件时清空上一部弹幕
  （目标键是 `local:<pid>:<文件名>`，换文件即换目标，不能只用 pid 当身份）；
- 标题带 `.m3u8` 或 `://` 的不算本地文件（那是投屏流）。

## 插件配置（macast_setting.json）

| 键 | 含义 | 默认 |
|---|---|---|
| `PotPlayerPath` | PotPlayer 可执行文件 | 注册表 → 设置 → 常见路径 |
| `DanmuDockHelperPath` | 助手 exe | `SETTING_DIR\helper\DanmuDock.exe` |

## 助手配置（bili_helper.json）

同目录的 `bili_helper.json` 由助手读写；插件不碰。首次启动自动创建，坏 JSON 会备份成 `.bad` 后用默认值。

| 键 | 含义 | 默认 |
|---|---|---|
| `potplayer_path` | 保留字段：当前助手不读取；播放器由渲染器按注册表/设置查找，改它不会改变启动路径 | 空 |
| `width` / `height` | ASS 画布 | 1920×1080 |
| `font_name` / `font_scale` | 字体/字号倍率 | Microsoft YaHei / 1.0 |
| `speed` / `opacity` | 滚动速度 px/s、不透明度 | 230 / 0.9 |
| `hotkey` | 全局热键 | Ctrl+Alt+D |
| `clipboard` | 剪贴板监听 | true |
| `http_enabled` | 本地 HTTP | true |
| `http_port` | 本地 HTTP 端口；0=随机 | 18920 |
| `http_token` | 本地 HTTP token（自动生成） | 32 字符随机串 |
| `cache_dir` | 缓存目录（绝对路径；空 = 默认 `runtime/`） | 空 |
| `reload_mode` | `drop`=写完后 WM_DROPFILES 通知 PotPlayer；`off`=只写文件 | drop |
| `fab_offset` | 悬浮标签拖动偏移 `[dx, dy]`（相对播放器窗口）；`null`=自动贴右边缘 | null |
| `sync_offsets` | 按 cid 记住的弹幕时间轴偏移（秒，正=延后）；上限 ±1800 | {} |
| `filter_keywords` / `filter_regex` | 自定义过滤：包含即屏蔽的文本 / 正则 | [] / [] |
| `filter_min_len` / `filter_max_len` | 弹幕字数上下限（0=不限） | 0 / 0 |
| `filter_hide_top` / `filter_hide_bottom` / `filter_hide_scroll` | 按弹幕模式屏蔽（5 顶部 / 4 底部 / 1 滚动） | false |
| `filter_hide_color` | 屏蔽非白色弹幕 | false |
| `filter_block_emoji` | 屏蔽含 emoji 的弹幕 | false |
| `filter_dedupe_window` | 屏蔽 N 秒内重复出现的相同弹幕（0=关闭，上限 600） | 0 |
| `max_on_screen` | 同屏弹幕上限（精简弹幕）：0=只受轨道数限制；界面里 全部/适中 80/精简 40/极简 20 | 0 |
| `bottom_reserve` | 底部保留比例（给进度条/控制栏让位，0~0.45） | 0.17 |
| `line_height` | 行高倍率（0.8~2） | 1.0 |
| `max_lanes` | 轨道数上限（0=自动，上限 200） | 60 |
| `autostart` | 开机自启（HKCU Run，仅安装版生效） | false |
| `auto_update` | 启动时检查更新（只提示，不静默安装） | false |
| `blocks` | 按 cid 的屏蔽名单：`{"<cid>": {"dmids": [...], "users": [...]}}`；单条按 dmid、用户按哈希 | {} |
| `matches` | 按播放地址路径记住“上次配过哪一集”：`{"<path>": {"title", "cid", "target", "episode", "ts"}}`，最多 100 条 | {} |
| `series` | 按播放目录记住整部剧的集号→cid：`{"<dir>": {"title", "target", "kind", "episodes": [[index, cid, title], ...]}}`，最多 50 部 | {} |
| `auto_match` | 有精确地址/同剧集号记录时显示“可加载”候选；点加载才请求 | true |
| `auto_search` | **播放地址变化（换集）**或点悬浮窗时后台自动搜一次并选中候选（只搜不加载，面板隐藏时不弹出）；关掉则完全手动 | true |
| `cast_autostart` | 投屏（插件带 `--state` 拉起）时是否自动启动助手；关掉后投屏只开播放器，要弹幕时自己从托盘/开始菜单打开 | true |
| `cast_popup` | 投屏拉起时是否把面板弹到前台；关掉只留右边缘小标签，自动搜索照常在后台跑 | false |
| `log_level` | 日志级别 | INFO |

时间轴偏移不写进 ASS 生成以外的任何地方：加载时按 `cid` 查 `sync_offsets`，没有记录用 0；界面上 ±1/±5/归零会重写 ASS 并再次 `WM_DROPFILES`，不重新下载弹幕。

投屏生成只写 `runtime/macast.ass` 和 `runtime/last_danmaku.json`（都覆盖写），不再按 cid 留档；本地目标写 `runtime/local/` 下按 pid 分文件。快照只保留最近一次成功加载，用于重启后恢复成“已加载”（本地快照不自动恢复，需重搜/重载）。

## 自动匹配

加载成功后记两层：

1. `matches`：**当前播放地址路径**（去掉签名参数）→ 本次 B 站 `target` / `cid` / 标题 / 集数；
2. `series`：如果是多集结果，按**播放目录**记整部剧的 `集号 → cid`。

之后：

- 同一路径再投屏：精确命中，左栏显示“上次匹配”候选（`auto_match=true`）；
- 同一目录换集（如 `.../14.m3u8` → `.../15.m3u8`）：从路径提集号，在 `series` 里找对应 cid，显示“同剧匹配”候选；候选不点不发请求；
- **打开面板（悬浮窗/热键/托盘/二次启动）或播放地址变化（换集）自动搜一次**：关键词优先用 Macast 标题去尾部集号（`青之芦苇14` → `青之芦苇`；编号 0 不当集号，`命运石之门0` 保留），标题不可用就用目录拼音走 `suggest` 反查中文名；搜到后按“标题相等 > 前缀 > 包含、番剧/影视优先”挑一个，再自动选中集号（地址 `14.m3u8` 或标题数字），等用户点“加载选中的一集”；
- 点悬浮窗/热键等于**刷新**：同一地址也会再搜一次（自动搜索走缓存，通常不打接口）；手动点“搜索”一定绕过缓存重新拉；
- 候选和自动搜索都**不会静默加载**：自动搜索命中的即使是单集 UGC，也停在“点加载确认”；已加载弹幕时不自动搜；自动流程在面板隐藏时不弹面板、不抢焦点；
- **换集会作废旧弹幕**：清掉内存里的已加载状态、写空 ASS 并重投、删快照，避免上一集弹幕继续挂在新一集画面（含 PotPlayer 同一进程切源的情况）；
- 搜索按关键词缓存 10 分钟（自动搜索用；手动搜索不命中缓存）、预览/season 结果按 target 缓存 10 分钟、`suggest` 结果缓存 1 小时；搜索接口连发会 412，代码限速 + 重试；
- 加载失败只提示一次；自动搜索/自动匹配失败只写状态栏、不抢焦点，下次打开会重试；`auto_match=false` 只关“上次匹配/同剧匹配”候选，**不关自动搜索**；自动搜索由 `auto_search=false` 单独关闭。

拼音只用于**搜索提示/关键词**（`suggest` 实测认拼音，`search/type` 不认）；**不用于把地址绑定到 B 站视频**——绑定仍然只来自成功加载过的 `matches`/`series` 记录。

注意：`bili_state.json` 的 `title` 经常是 `Macast(主机名)` 这类兜底值，不能当片名；地址路径里的拼音/集数（如 `qingzhiluwei1592/14.m3u8`）只是线索，不是 B 站元数据。真正的对应关系来自你上次手动加载成功的那次。

右栏“弹幕列表”可查看当前缓存的全部弹幕（时间 / 内容 / 用户 / 状态），选中后可屏蔽单条（`dmid`）或该用户（哈希）在本视频的全部弹幕；按 `cid` 记住，重算 ASS + `WM_DROPFILES`，不重新下载。用户哈希来自 XML `p[6]` / seg 字段 6（`midHash`），不是明文 mid。

热键 / 端口 / HTTP 开关改动需要重启助手。路径都在 `SETTING_DIR`，不写注册表。

## M4 加载流程

1. 助手每 1 秒读一次 `bili_state.json`；`status=playing` 时显示悬浮“弹幕”。
2. 用户点弹/热键 → 小窗；输入片名直接**站内搜索**（结果列表双击加载），或粘贴 B 站链接/BV/av/分享文本；剪贴板里的 B 站链接也可以直接导入。
3. 解析出 cid（多集先选集）→ XML + seg 拉弹幕 → 生成 ASS。
4. 覆写状态里的 `ass` 路径（通常是 `SETTING_DIR\macast.ass`）。
5. 写完 ASS 后按 `reload_mode`（默认 `drop`）把 ASS 以 `WM_DROPFILES` 投给 `state.pid` 对应的 PotPlayer 窗口；**立即换字幕、不重开、不抢焦点、进度不回 0**。
6. “关闭弹幕”写入空 ASS 后同样 drop；若 `reload_mode=off` 或窗口不可用，提示重开视频/按 `Ctrl+Alt+Y`。
7. M5 实测：覆写 **不会** 自动重读；`Ctrl+Alt+Y` 可重载；`/current /sub`（不带媒体）无效；`/current + 媒体 + /sub + /seek` 可重开并挂载（网络 m3u8 的 seek 不可靠）。

## 本地 HTTP（只绑 127.0.0.1）

- `GET /api/health`：无需 token，返回 `{"ok":true,"app":...,"version":...,"port":N}`，用于油猴探测。
- `POST /api/import`：必须带 token；只接受 B 站目标；请求体 ≤8 KB。
  - token 三种带法：`X-Bili-Token` 头（油猴用这个）、`?token=`、JSON 里的 `"token"`。
  - 目标字段：`{"target": "..."}`（也接受 `url` / `text`）；纯文本 body 也可。
  - 成功：`{"ok":true,"target":"..."}`；token 错 403，非 B 站 400，非 JSON 对象 400，过大 413。
- 收到导入后助手自动走“预览 → 单集直接加载 / 多集等选集”；面板已显示时提到前面，隐藏时不抢前台。
- 端口被占用时自动退到随机端口；实际端口见助手“关于”/日志。

## 油猴脚本

`userscript/danmudock.user.js`：B 站视频/番剧/课程页右下角“投弹幕到 PotPlayer”，POST 当前 `location.href`。
脚本菜单可设端口（默认 18920）和 token（从小助手“设置”里复制）；token 只存在浏览器脚本存储里。

## 弹幕缓存（0.6.2）

- 位置：`<cache_dir>/dmcache/<cid>.json`，同 cid 的不同分P 是 `<cid>-p<序号>.json`。
- TTL：24 小时。命中就直接用，不再请求接口。
- 拉取失败时回退 **30 天内**的过期缓存，并在加载提示里标「弹幕来自本地缓存」。
- 写盘走 `.tmp` + `os.replace`；读盘任何异常（坏 JSON、schema 不符、字段缺失）都当没缓存，
  不会把加载流程带崩。
- 主菜单「强制刷新弹幕（忽略缓存）」等同 `App.load(..., force_refresh=True)`。

## 环境自检（0.6.2）

`DanmuDock.exe --doctor` 只读诊断下面这些（会确保数据/日志目录存在），逐项给修复提示，并把报告写到
`<logs_dir>/doctor-report.txt`：

Macast 设置可解析 → `Macast_Renderer` 是否为 `DanmuDock` → 渲染器文件是否存在（含 md5）
→ PotPlayer 路径 → 助手进程与锁文件 → 本地 HTTP（token/端口占用/`/api/health`）→ 弹幕缓存概况。
退出码：有 FAIL 返回 1，否则 0。脚本/CI 加 `--no-gui` 关掉打包版的弹窗（非交互会话里模态框会挂住进程）。
