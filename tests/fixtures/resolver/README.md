# resolver fixtures 说明

这些 JSON/HTML 是 **2026-11-29 的快照**，由 `make_fixtures.py` 从
`docs/research/danmaku2/bili/` 的抓取响应裁剪而来（只删字段、不改值）。
测试断言的是「快照值」，不是「今天的线上值」。

## 已知漂移（2026-11-29 冒烟时发现）

- `pgc_season_ep.json`：快照 23 正片 + 14 花絮 = 37 集；
  线上已新增 `ep7332922`（第 24 集），实际 38 集。测试仍按快照断言 37，
  解析器行为（含花絮分区标记）与线上一致。
- `b23.tv/XYzsqGa`：调研时跳数学视频，冒烟时已指向另一视频（短码回收）。
  单测里的 b23 路由是 FakeHttp 写死的，不依赖线上短码；需要真实短链时
  优先用 `b23.tv/BV<号>` 形态。

## 重新生成

```bash
python3 tests/fixtures/make_fixtures.py
```

原始抓取与结论见 `docs/research/danmaku2/bili/REPORT.md`。
