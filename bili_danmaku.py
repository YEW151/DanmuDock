#!/usr/bin/env python3
"""B 站点播弹幕 -> ASS（CLI；核心逻辑在 core/）。

用法::

    python3 bili_danmaku.py BV1GJ411x7h7
    python3 bili_danmaku.py --cid 1176840 --out /tmp/a.ass
    python3 bili_danmaku.py --xml comment.xml --out /tmp/a.ass      # 纯离线
    python3 bili_danmaku.py BV1GJ411x7h7 --xml comment.xml --out /tmp/a.ass
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.ass import AssOptions, build_ass, safe_filename  # noqa: E402
from core.danmaku import DanmakuError, fetch_xml, parse_xml  # noqa: E402
from core.resolver import HttpClient, ResolveError, resolve  # noqa: E402


def log(msg):
    print(msg, file=sys.stderr)


def parse_res(text):
    try:
        w, h = (int(x) for x in text.lower().split("x"))
    except Exception:
        raise SystemExit("--res 格式如 1920x1080") from None
    if w <= 0 or h <= 0:
        raise SystemExit("--res 必须为正：%s" % text)
    return w, h


def output_path(out, title):
    if not out:
        return "%s.ass" % safe_filename(title)
    if os.path.isdir(out):
        return os.path.join(out, "%s.ass" % safe_filename(title))
    if not out.lower().endswith(".ass"):
        return out + ".ass"
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="B 站点播弹幕 -> ASS（给 PotPlayer 当外挂字幕）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?", help="BV 号 / av 号 / 视频链接（含 ?p=N）")
    ap.add_argument("--cid", type=int, help="直接指定 cid，跳过查 BV")
    ap.add_argument("--xml", help="使用本地已下载的弹幕 XML（离线模式）")
    ap.add_argument("--out", help="输出 .ass 路径；给目录则自动命名")
    ap.add_argument("--res", default="1920x1080", help="画布分辨率，默认 1920x1080")
    ap.add_argument("--font-scale", type=float, default=1.3, help="字号倍率，默认 1.3")
    ap.add_argument("--speed", type=float, default=190.0, help="滚动速度 px/s（1080p），默认 190")
    ap.add_argument("--opacity", type=float, default=0.9, help="不透明度 0~1，默认 0.9")
    ap.add_argument("--font-name", default="Microsoft YaHei", help="字体名，默认 Microsoft YaHei")
    ap.add_argument("--start", type=float, default=0.0,
                    help="视频从第几秒开始播（跳集/续播时用，弹幕整体前移这么多秒）")
    args = ap.parse_args(argv)

    if not args.target and args.cid is None and not args.xml:
        ap.error("要给 BV 号/链接，或用 --cid / --xml 指定")
    width, height = parse_res(args.res)

    try:
        if args.xml:
            items = parse_xml(Path(args.xml).read_bytes())
            if args.cid is not None:
                cid, title = args.cid, "cid%d" % args.cid
            elif args.target:
                r = resolve(args.target)
                cid, title = r.cid, r.title
            else:
                cid, title = None, Path(args.xml).stem
            log("本地 XML：%s" % args.xml)
        else:
            if args.cid is not None:
                cid, title = args.cid, "cid%d" % args.cid
            else:
                r = resolve(args.target)
                if r.kind == "live_error":
                    raise SystemExit(r.error)
                cid, title = r.cid, r.title
                if r.kind == "ugc" and len(r.episodes) > 1:
                    title += "_P%d" % r.page
            items = fetch_xml(cid, HttpClient())
        log("视频：%s（%s）" % (title, ("cid=%s" % cid) if cid is not None else "cid 未知"))

        if not items:
            raise SystemExit("这个视频没有弹幕（或接口没返回数据）")

        body = build_ass(items, AssOptions(width=width, height=height,
                                           font_scale=args.font_scale,
                                           speed=args.speed, opacity=args.opacity,
                                           font_name=args.font_name,
                                           start=args.start, title=title))
        n_events = sum(1 for line in body.splitlines() if line.startswith("Dialogue: "))
        out = output_path(args.out, title)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
    except (ResolveError, DanmakuError) as e:
        raise SystemExit(str(e)) from None

    log("弹幕 %d 条，写入 %d 条 -> %s" % (len(items), n_events, os.path.abspath(out)))
    print(os.path.abspath(out))


if __name__ == "__main__":
    main()
