# danmaku fixture

`tests/test_ass.py`、`tests/test_danmaku.py`、`tests/test_cli.py` 用的原始响应。
**逐字节复制自 `docs/research/danmaku2/bili/`，不裁剪**：ASS 黄金输出按条比、
`seg` 按二进制布局解析，改一个字节断言就变。

为什么不直接读 `docs/research/`：调研数据只在本地的 `master` 上，公开分支
（推 GitHub 的 `main`）剔除了整个 `docs/research/`，CI 拿不到——2026-11-30
的 CI 就因此 11 个 error（`FileNotFoundError: ...xml_ugc_p3.xml`）。

| 文件 | 大小 | 被谁用 |
|---|---|---|
| `xml_ugc_p3.xml` | 8 KB | 83 条弹幕黄金用例（test_ass / test_danmaku / test_cli） |
| `xml_126445964.xml` | 378 KB | 3600 条压测、3592 行 ASS 黄金输出 |
| `seg_idx1.bin` | 139 KB | protobuf 分段解析 |
| `seg_idx2.bin` | 126 KB | protobuf 分段解析（1101 条） |

重新生成（需要本机 `docs/research/` 存在）：

```bash
python3 tests/fixtures/make_fixtures.py
```

抓取时间与接口结论见 `docs/research/danmaku2/bili/REPORT.md`。
