#!/usr/bin/env python3
"""从 docs/research/danmaku2/bili 的真实响应裁出测试 fixture。

原始文件只保留代码读取的字段；不改值。XML / seg 这类要逐字节比对的
fixture 原样复制到 ``tests/fixtures/danmaku``，测试不直接读 docs/research
（公开分支不含调研数据）。重新生成::

    python3 tests/fixtures/make_fixtures.py

来源与抓取时间见 docs/research/danmaku2/bili/REPORT.md。
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "docs" / "research" / "danmaku2" / "bili"
OUT = Path(__file__).resolve().parent / "resolver"
DANMAKU_OUT = Path(__file__).resolve().parent / "danmaku"

# 逐字节复制：ASS 黄金输出与 seg 解析都按原始字节断言，不能裁剪。
RAW_FIXTURES = ("xml_ugc_p3.xml", "xml_126445964.xml",
                "seg_idx1.bin", "seg_idx2.bin")


def _dump(obj, name):
    path = OUT / name
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("%6d B  %s" % (path.stat().st_size, path.relative_to(ROOT)))


def trim_view(src_name, dst_name):
    data = json.loads((SRC / src_name).read_text(encoding="utf-8"))["data"]
    keep = ("bvid", "aid", "cid", "title", "videos", "redirect_url")
    out = {"code": 0, "data": {k: data[k] for k in keep if k in data}}
    out["data"]["pages"] = [
        {k: p.get(k) for k in ("cid", "page", "part", "duration")}
        for p in data.get("pages") or []
    ]
    if data.get("ugc_season"):
        out["data"]["ugc_season"] = {
            k: data["ugc_season"].get(k) for k in ("id", "title")
        }
    _dump(out, dst_name)


def trim_pgc(src_name, dst_name):
    result = json.loads((SRC / src_name).read_text(encoding="utf-8"))["result"]
    keep = ("media_id", "season_id", "title")
    out = {"code": 0, "result": {k: result.get(k) for k in keep}}
    fields = ("id", "cid", "title", "long_title", "aid", "bvid", "status", "duration")
    out["result"]["episodes"] = [
        {k: e.get(k) for k in fields} for e in result.get("episodes") or []
    ]
    out["result"]["section"] = [
        {"title": sec.get("title"),
         "episodes": [{k: e.get(k) for k in fields} for e in sec.get("episodes") or []]}
        for sec in result.get("section") or []
    ]
    _dump(out, dst_name)


def trim_cheese():
    data = json.loads((SRC / "cheese_season.json").read_text(encoding="utf-8"))["data"]
    eps = data.get("episodes") or []
    free = [e for e in eps if e.get("status") == 1][:2]
    paid = [e for e in eps if e.get("status") == 2][:2]
    fields = ("id", "cid", "title", "status", "aid", "catalogue_index", "duration")
    out = {"code": 0, "data": {
        "season_id": data.get("season_id"),
        "title": data.get("title"),
        "episodes": [{k: e.get(k) for k in fields} for e in free + paid],
    }}
    _dump(out, "cheese_season.json")


def trim_view_ep_bvid():
    data = json.loads((SRC / "view_ep_bvid.json").read_text(encoding="utf-8"))["data"]
    out = {"code": 0, "data": {
        "bvid": data.get("bvid"),
        "redirect_url": data.get("redirect_url"),
        "pages": [{"cid": p.get("cid"), "page": p.get("page"), "part": p.get("part")}
                  for p in data.get("pages") or []],
    }}
    _dump(out, "view_ep_bvid.json")


def copy_raw():
    DANMAKU_OUT.mkdir(parents=True, exist_ok=True)
    for name in RAW_FIXTURES:
        data = (SRC / name).read_bytes()
        (DANMAKU_OUT / name).write_bytes(data)
        print("%6d B  %s" % (len(data), (DANMAKU_OUT / name).relative_to(ROOT)))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    trim_view("view_bvid_BV1ipyUzoE3m.json", "ugc_view_bv.json")
    trim_view("view_aid.json", "ugc_view_aid.json")
    trim_pgc("season_ep_id.json", "pgc_season_ep.json")
    trim_pgc("season_28324.json", "pgc_season_md.json")
    trim_cheese()
    trim_view_ep_bvid()
    html = (SRC / "media_md28222083.html").read_bytes()
    (OUT / "media_md28222083.html").write_bytes(html)
    print("%6d B  %s" % (len(html), (OUT / "media_md28222083.html").relative_to(ROOT)))
    copy_raw()


if __name__ == "__main__":
    main()
