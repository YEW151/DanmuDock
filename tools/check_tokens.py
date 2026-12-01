"""检查界面代码里有没有裸 #色值（颜色必须走 helper/tokens.py）。

用法：
    python tools/check_tokens.py              # 扫默认目标
    python tools/check_tokens.py a.py b.py    # 只扫指定文件

默认目标：helper/ui.py、helper/widgets.py、packaging/setup_app.py（`helper/tokens.py` 是唯一
允许出现字面色值的文件，永远跳过）。退出码 0 = 干净，1 = 有裸色值。
"""

from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_TARGETS = ("helper/ui.py", "helper/widgets.py",
                   "packaging/setup_app.py")
ALLOWED = ("helper/tokens.py",)

# #rgb / #rrggbb / #rrggbbaa，前后不能紧贴十六进制字符
HEX_RE = re.compile(r"(?<![0-9A-Za-z_])#([0-9a-fA-F]{3,8})(?![0-9A-Za-z_])")


def scan_text(text: str) -> list[tuple[int, str]]:
    """返回 [(行号, 命中的色值)]；行号从 1 开始。"""
    hits = []
    for index, line in enumerate(text.splitlines(), start=1):
        for match in HEX_RE.finditer(line):
            hits.append((index, match.group(0)))
    return hits


def rel(path: str) -> str:
    try:
        return os.path.relpath(path, ROOT).replace(os.sep, "/")
    except ValueError:
        return path


def check(paths: list[str]) -> int:
    bad = 0
    checked = 0
    for path in paths:
        name = rel(path)
        if name in ALLOWED:
            continue
        if not os.path.isfile(path):
            print("跳过（不存在）：%s" % name)
            continue
        checked += 1
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError as e:
            print("读不到 %s：%s" % (name, e))
            bad += 1
            continue
        hits = scan_text(text)
        if hits:
            for line_no, value in hits:
                print("%s:%d: 裸色值 %s" % (name, line_no, value))
            print("%s：%d 处裸色值" % (name, len(hits)))
            bad += len(hits)
        else:
            print("%s：0 处裸色值" % name)
    print("---")
    print("扫描 %d 个文件，裸色值共 %d 处" % (checked, bad))
    return 0 if bad == 0 else 1


def main(argv: list[str]) -> int:
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    targets = argv or [os.path.join(ROOT, p) for p in DEFAULT_TARGETS]
    return check(list(targets))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
