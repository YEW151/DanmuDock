"""手动测试：把 ASS 以 WM_DROPFILES 投给 PotPlayer。

用法（Windows）::

    python tools\\win_drop_ass.py --pid 40732 C:\\path\\macast.ass
    python tools\\win_drop_ass.py --hwnd 723516 C:\\path\\macast.ass
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from helper.win_reload import (  # noqa: E402
    drop_ass, drop_ass_for_pid, find_window_for_pid,
)


def main(argv: list[str]) -> int:
    if len(argv) != 4 or argv[1] not in ("--pid", "--hwnd"):
        print("用法: win_drop_ass.py --pid <pid> <ass> | --hwnd <hwnd> <ass>",
              file=sys.stderr)
        return 2
    path = argv[3]
    if argv[1] == "--pid":
        pid = int(argv[2])
        print("pid=%s hwnd=%s" % (pid, find_window_for_pid(pid)))
        ok = drop_ass_for_pid(pid, path)
    else:
        ok = drop_ass(int(argv[2], 0), path)
    print("ok=%s path=%s" % (ok, path))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
