"""Windows 开发启动器：从仓库根目录跑 ``python tools\\win_run_helper.py``。

用于没有 PyInstaller exe 的 M4/M5 实机验证；正式入口仍是
``helper\\app.py``（M6 打包）。本文件只把仓库根目录加进 ``sys.path``，
不改变任何行为。
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from helper.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
