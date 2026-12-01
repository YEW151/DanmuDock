"""从 CHANGELOG.md 抽出指定版本的段落，作为 GitHub Release 的正文。

CI 在打 tag 时调用；本地也可用来补写历史 Release：
    python tools/release_notes.py --version 0.7.1 --out notes.md
"""

from __future__ import annotations

import argparse
import re
import sys


def extract_section(text: str, version: str) -> str:
    """返回 ``## [version]`` 到下一个 ``## `` 之间的内容（含标题）。"""
    pattern = re.compile(r"^##\s*\[?" + re.escape(version) + r"\]?(\s|$)")
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if pattern.match(line):
            start = index
            break
    if start is None:
        return ""
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].startswith("## "):
            end = index
            break
    return "\n".join(lines[start:end]).strip()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="从 CHANGELOG 抽 Release 说明")
    parser.add_argument("--version", required=True, help="如 0.7.1（不带 v）")
    parser.add_argument("--changelog", default="CHANGELOG.md")
    parser.add_argument("--out", default="", help="写到文件；默认 stdout")
    args = parser.parse_args(argv)

    with open(args.changelog, encoding="utf-8") as f:
        text = f.read()
    section = extract_section(text, args.version.strip().lstrip("vV"))
    if not section:
        print("CHANGELOG.md 里没有版本 %s 的段落" % args.version,
              file=sys.stderr)
        return 1
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(section + "\n")
        print("written:", args.out)
    else:
        print(section)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
