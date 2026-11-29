"""悬浮“弹”按钮的定位：贴在播放器窗口右侧边缘，通体细窄。

规则：
- 窗口可见时，竖标签贴在窗口右边缘外 2px，垂直居中；
- 右边没有空间（窗口贴屏幕右沿/最大化）时，收进窗口内侧右沿；
- 全屏（矩形等于整个屏幕）返回 ``None``：不显示，不挡画面；
- 最小化/找不到窗口也返回 ``None``。

``FabSpot.outside`` 用来决定默认透明度：窗口外可以稍明显，窗口内更淡。
坐标是 Tk/Win32 的逻辑像素（本机 150% 缩放下两边都是 1707×1067）。
"""

from __future__ import annotations

from typing import NamedTuple

FAB_W = 22
FAB_H = 48
MARGIN = 2


class FabSpot(NamedTuple):
    x: int
    y: int
    outside: bool          # True=贴在窗口外右侧；False=收进窗口内右侧


def place_edge_tab(window_rect, tab=(FAB_W, FAB_H), screen=(0, 0),
                   margin=MARGIN):
    """返回 ``FabSpot`` 或 ``None``（全屏/最小化/输入无效）。"""
    if not window_rect:
        return None
    try:
        left, top, right, bottom = (int(v) for v in window_rect)
        w, h = int(tab[0]), int(tab[1])
        sw, sh = int(screen[0]), int(screen[1])
    except (TypeError, ValueError):
        return None
    if right - left <= 0 or bottom - top <= 0 or w <= 0 or h <= 0:
        return None
    if sw > 0 and sh > 0 and (right - left) >= sw - 2 and (bottom - top) >= sh - 2:
        return None                                  # 全屏：干脆不显示
    outside = True
    x = right + margin
    if sw > 0 and x + w > sw:                        # 贴右沿：收进窗口内
        x = right - w - margin
        outside = False
    y = top + (bottom - top - h) // 2
    if sw > 0:
        x = min(max(0, x), sw - w)
    if sh > 0:
        y = min(max(0, y), sh - h)
    return FabSpot(int(x), int(y), outside)
