"""PyInstaller 入口：冻结后从 helper.app.main 启动。"""

from __future__ import annotations

from helper.app import main

if __name__ == "__main__":
    raise SystemExit(main())
