"""生成 assets/icon.ico / icon.png（纯标准库，不依赖 Pillow）。

图形：蓝色圆角方块 + 三条白色“弹幕条”。16/32/48 三个尺寸，
4× 超采样后缩小，边缘平滑。改完跑 ``python3 tools/make_icon.py``。
"""

from __future__ import annotations

import os
import struct
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
ACCENT = (30, 136, 229)
WHITE = (255, 255, 255)
SS = 4  # 超采样倍数


def _rounded_rect(x, y, w, h, r):
    """点 (x,y) 是否在圆角矩形内；坐标 0..1。"""
    cx = min(max(x, r), w - r)
    cy = min(max(y, r), h - r)
    dx, dy = x - cx, y - cy
    return dx * dx + dy * dy <= r * r


def _capsule(x, y, x0, x1, cy, half):
    """横向胶囊：x0..x1、中心线 y=cy、半高 half。"""
    cx = min(max(x, x0), x1)
    return (x - cx) ** 2 + (y - cy) ** 2 <= half * half


def render(size: int) -> bytes:
    """返回 size×size RGBA 像素（逐行，自上而下）。"""
    big = size * SS
    rows = []
    r = 0.22
    bars = ((0.20, 0.74, 0.33, 0.055),
            (0.30, 0.84, 0.50, 0.055),
            (0.20, 0.66, 0.67, 0.055))
    for py in range(big):
        row = []
        for px in range(big):
            # 像素中心，归一化到 0..1
            x = (px + 0.5) / big
            y = (py + 0.5) / big
            inside = _rounded_rect(x, y, 1.0, 1.0, r)
            if not inside:
                row.append((0, 0, 0, 0))
                continue
            color = ACCENT + (255,)
            for x0, x1, cy, half in bars:
                if _capsule(x, y, x0, x1, cy, half):
                    color = WHITE + (255,)
                    break
            row.append(color)
        rows.append(row)

    # 盒式降采样到目标尺寸
    out = bytearray()
    for size_y in range(size):
        for size_x in range(size):
            ar = ag = ab = aa = 0
            for dy in range(SS):
                for dx in range(SS):
                    pr, pg, pb, pa = rows[size_y * SS + dy][size_x * SS + dx]
                    # 预乘 alpha 再平均，避免透明边缘发黑
                    ar += pr * pa
                    ag += pg * pa
                    ab += pb * pa
                    aa += pa
            n = SS * SS
            if aa == 0:
                out += bytes((0, 0, 0, 0))
            else:
                out += bytes((ar // aa, ag // aa, ab // aa, aa // n))
    return bytes(out)


def _ico_image(size: int) -> bytes:
    rgba = render(size)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                         size * size * 4, 0, 0, 0, 0)
    xor = bytearray()
    for y in range(size - 1, -1, -1):          # BMP 是自下而上
        for x in range(size):
            i = (y * size + x) * 4
            r, g, b, a = rgba[i:i + 4]
            xor += bytes((b, g, r, a))
    and_row = ((size + 31) // 32) * 4
    and_mask = bytes(and_row * size)            # 全 0 = 不透明
    return header + bytes(xor) + and_mask


def _png(size: int) -> bytes:
    rgba = render(size)
    raw = bytearray()
    for y in range(size):
        raw.append(0)                            # filter: none
        raw += rgba[y * size * 4:(y + 1) * size * 4]

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def main() -> int:
    os.makedirs(ASSETS, exist_ok=True)
    sizes = (16, 24, 32, 48, 64, 128, 256)
    images = [_ico_image(s) for s in sizes]
    out = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    offset = 6 + 16 * len(sizes)
    for s, data in zip(sizes, images):
        w = 0 if s >= 256 else s
        out += struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    for data in images:
        out += data
    ico = os.path.join(ASSETS, "icon.ico")
    with open(ico, "wb") as f:
        f.write(out)
    png = os.path.join(ASSETS, "icon.png")
    with open(png, "wb") as f:
        f.write(_png(128))
    print("wrote %s (%d bytes), %s" % (ico, len(out), png))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
