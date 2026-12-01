# DanmuDock 版本计划

> 当前版本：**0.7.2（已发布）**。计划项必须带验收；发布后该节移入 [CHANGELOG](../CHANGELOG.md)。
> 状态只用：未开始 / 进行中 / 已完成 / 阻塞。

## 版本总览

| 版本 | 状态 | 主题 |
|---|---|---|
| 0.6.1 | 已发布 | 重启修复、关于页/更新日志、第三方许可、公开脱敏 |
| 0.6.2 | 已发布 | 坏数据不崩、环境能自诊；投屏开关、托盘菜单、弹幕数 |
| 0.7.0 | 已发布 | UI 现代化：令牌、安装器、设置导航（P1/P3/P5） |
| 0.7.1 | 已发布 | 自动更新（检查 → 下载 → SHA256 → 重启并安装） |
| 0.7.2 | 已发布 | UI 收尾：组件化、master-detail、键盘反馈；相似弹幕合并、导出 ASS、外观主题 |
| 0.8.0 | 未开始 | macOS 适配（方向，未排期） |
| 1.0.0 | 未开始 | 稳定发布 |

## 0.6.2 — 坏数据不崩、环境能自诊（已实现，待发布）

> 2026-12-01 实现完成；单测 **418 项**通过（Linux/WSL；Windows 实机待复核）。发布后本节变更并入 [CHANGELOG](../CHANGELOG.md)。

- [x] **seg 分段容错**：单段请求失败先重试再跳过，坏段跳过，连续 5 段无新增才停，已拉到的部分保留。
      验收：`tests/test_seg_resilience.py` 覆盖 500 / 截断 / 乱序重复 / 连续空段 / 全段失败，均不崩且部分结果可用。
      偏差：原计划“回退 `list/seg.so`”——实测该端点与 `web/seg.so` 同构（同 size、同 304），无法作为独立通道，改为重试 + 跳过。
- [x] **`--doctor`**：检查 Macast 设置与渲染器名、渲染器文件（含 md5）、PotPlayer 路径、本地 HTTP 与端口占用、数据/日志目录可写、弹幕缓存状态；每项带修复提示。
      验收：`tests/test_doctor.py` 19 项；打包版无控制台时弹窗 + 写 `logs/doctor-report.txt`。
- [x] **CI 构建 setup + SHA256SUMS**：CI 内构建 setup、生成 `SHA256SUMS.txt`，Release 一次挂 zip + setup + 校验和。
      验收：`build.yml` 新增 Build setup installer / Smoke test --doctor / Checksums 三步，Release 文件列表含三件套。
- [x] **弹幕响应缓存**：cid + 分P，24h TTL，`.tmp` + `os.replace` 原子替换，损坏回退，强制刷新。
      验收：`tests/test_dmcache.py` 10 项；断网重载同一集时回退过期缓存在 `test_helper_app` 覆盖并标「来自本地缓存」。

**本期额外实现**（原计划外，变更见 CHANGELOG）：

- [x] **投屏行为开关**：`cast_autostart`（默认开）/ `cast_popup`（默认关），设置页与托盘均可改。
      验收：真机投屏时关弹窗只出右边缘小标签、自动搜索照跑；关自动启动只开 PotPlayer。
- [x] **托盘右键层级菜单**：投屏行为 ▸ / 工具 ▸ 两组子菜单，勾选态随配置，设置页保存后同步刷新。
      验收：`tests/test_tray_menu.py` 16 项；真机右键层级与勾选见验收清单。
- [x] **搜索结果弹幕数**：UGC 视频行显示弹幕数（搜索响应自带，零额外请求；番剧/影视不显示、不逐集查询）。
      验收：`tests/test_search.py` 21 项（含解析、回退、坏值、格式化）。
- [x] **清理缓存纳入 `runtime/dmcache/`**：清理清单可见、可删。
      验收：`tests/test_helper_app.py::test_cache_entries_includes_danmaku_cache`。

## 0.7.0 — UI 现代化

> 目标：不改业务逻辑、不改配置契约；在 tkinter 内统一视觉与交互，不引入新 UI 框架（不做 WinUI/WebView）。
> 方案：`docs/ui-modernization.md`；执行与验收：维护者 + 用户实机。
> **计划偏差**：原 0.7.0「体验增强」三项移至 **0.7.1**（原文标注“可整条砍”），0.7.0 主题改为 UI 现代化。
>
> **进度（2026-12-01）**：P1/P3/P5 随 0.7.0 发布；P2 组件化、P4 master-detail、P6a 键盘与反馈随 0.7.2 发布。三阶段的验收（真机截图、单测、允许文件范围）已在 0.7.2 发布前复核。

### P1 令牌与 DPI

- [x] 新建 `helper/tokens.py`（零 tkinter 依赖）与 `tools/check_tokens.py`；`ui.py` 的颜色/字号/间距改用令牌；主程序加 `SetProcessDpiAwareness`。
- 验收：`check_tokens.py` 报 0 处裸色值；418 项单测不红；Windows 125%/150% 下发虚消失。

### P2 组件化

- [x] 新建 `helper/widgets.py`（card / button / section / field / toggle / banner），`ui.py` 内替换手写控件。
- 验收：6 个组件的纯逻辑单测；无 tkinter 环境 `import helper.widgets` 不报错；`ui.py` 无裸色值。

### P3 安装器

- [x] `setup_app.py` 接 tokens/widgets，单窗口三态（欢迎 / 安装中 / 完成 / 失败）+ 可缩放 + DPI；`build-setup.ps1` 加 `--paths`。
- 验收：`--dry-run` 退出码 0；100% / 125% / 最小窗口三张截图；与主面板色值一致。

### P4 主面板 master-detail

- [x] 搜索结果与选集改分段控件常驻；右栏固定宽度；持久状态块（`LoadResult` 带段状态）。
- 验收：投屏→搜索→选集→加载→关闭全流程；1000×680 与最小尺寸不裁切；新增 app 层测试覆盖新字段。

### P5 设置分类导航

- [x] 设置页左侧 6 分类（播放/弹幕/投屏/启动/网络/卸载）+ 右侧内容 + 底部固定保存栏。
- 验收：6 分类可切；现有 20+ 项全部可改可存；920×680 与最小尺寸不裁切。

### P6a 键盘与反馈

- [x] Esc 关闭、Tab 顺序与焦点环、Enter 默认动作；常规反馈改内联 banner；三种空状态。
- 验收：不碰鼠标走通主流程一次；banner 4 秒自动消失；不新增模态弹窗。

### 暂不做（0.7.x 之后，单独立项）

- 结果表右键菜单、时间轴滑块、骨架屏、深色模式。

### 验收总则

- 每阶段：Windows 真机截图（100% / 125% / 最小窗口）+ 全量单测 + `git diff --stat` 只含允许文件。
- 每阶段独立可回滚。

## 0.7.1 — 体验增强（可整条砍）

- [x] **自动更新**（0.7.1 追加）：发现新版后台下载 setup，SHA256 校验，关于页「重启并安装」，装完自动重开；源码运行只提示手动下载。
- [x] **相似弹幕合并**（可选，默认关，0.7.2 落地）：验收：开启后密度下降且不丢关键弹幕。
- [x] **导出 ASS / 打开所在目录兜底**（0.7.2 落地）：`WM_DROPFILES` 失败时可手动挂载。
- [ ] **winget / 签名评估**（未做，留到 1.0 前评估）：验收：SmartScreen 提示减少，或可验证签名。

## 0.8.0 — macOS 适配（方向，未排期）

> PotPlayer 是 Windows 独占；macOS 需要新的播放器目标和系统集成，不是简单打包。此节只写方向，不承诺日期。

- [ ] **Macast 渲染器 + 助手 UI 可启动**：macOS 13+，托盘/设置/关于可用；验收：启动后能识别 Macast 投屏。
- [ ] **播放器目标改为 IINA/VLC/mpv**：ASS 挂载/重载用 AppleScript/文件监听；验收：投屏/本地各一次出弹幕。
- [ ] **系统集成**：LaunchAgents 开机自启、卸载、`.app`/`.dmg` 打包；验收：干净 Mac 一次装成。
- [ ] **签名/公证**：Developer ID + notarization；验收：Gatekeeper 通过。

## 1.0.0 — 稳定发布

- [ ] 无未决 P0/P1。
- [ ] 干净 Windows 10/11 按 README 一次装成并出弹幕。
- [ ] 安装包签名（0.7.1 的 winget/签名评估未完成则阻塞 1.0）；macOS 不阻塞 1.0，按 0.8.0 另线。

## 分工

- **ROADMAP**：未发布计划与验收；已发布版本移入 CHANGELOG。
- **GitHub Release**：每个版本的发布说明，正文从 CHANGELOG 对应版本段抽取。
- **CHANGELOG**：全量历史；0.6.2 见 [CHANGELOG](../CHANGELOG.md)。

## 规则

- 写不出验收方式的条目不进表。
- 版本只承诺最近 2–3 个；远期只写方向，不写日期。
- 状态变更以实际发布/测试为准，不以“代码写完”代替验收。
- 计划主题变更必须写“计划偏差”，并说明原条目的去向。
