# Contributing

欢迎提 Issue / PR。先看 [FAQ](docs/faq.md) 和 [使用手册](docs/guide.md)；设计原因见 [架构取舍](docs/architecture.md)。

## 开发

- Python 3.12+（Windows 上 UI 需要 tkinter）。
- 运行时只用标准库；新增第三方依赖前请先开 Issue 讨论。
- 测试：`python -m unittest discover -s tests`（当前 342 项）。
- 语法检查：`python -m py_compile bili_danmaku.py core/*.py helper/*.py macast_plugin/renderer/*.py`。

## 提交

- 提交信息用 `type: 摘要`，例如 `fix: 本地换集不联动`。
- 一个 PR 只做一件事；行为变更带测试。
- 不提交 `dist/`、`build/`、`release/`、日志、配置。

## 兼容性

- Windows 10/11；PotPlayer 1.7.x + Macast v0.7 是当前验证组合。
- 渲染器不覆盖官方 `potplayer.py`；不要改回覆盖式安装。

## 许可

贡献即同意按 GPL-3.0 发布。
