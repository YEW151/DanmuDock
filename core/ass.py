"""弹幕 -> ASS 字幕（迁移自已验证的 ``bili_danmaku.py``）。

保留原轨道池 / 碰撞 / 丢条策略；参数与旧 CLI 一致：
``width/height``、``font_scale``、``speed``、``opacity``、``start``、``offset``、
``font_name``。

``start``：视频从第几秒开始播（DLNA 起播点），弹幕整体**前移**。
``offset``：用户时间轴微调，正数=弹幕**延后**，负数=提前；两者相加生效。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .danmaku import Danmaku


@dataclass
class AssOptions:
    width: int = 1920
    height: int = 1080
    font_scale: float = 1.0
    speed: float = 230.0          # px/s @1080p
    opacity: float = 0.9          # 0~1
    font_name: str = "Microsoft YaHei"
    start: float = 0.0            # 视频起播秒数；弹幕整体前移
    offset: float = 0.0           # 时间轴微调秒数；正=延后，负=提前
    max_on_screen: int = 0        # 同屏弹幕上限；0=只受轨道数限制（精简模式用）
    bottom_reserve: float = 0.0   # 底部保留比例（0~0.45），躲字幕/任务栏
    line_height: float = 1.25     # 车道高度 = 字体 px × 该倍率
    max_lanes: int = 0            # 行数上限；0=按画面自动
    title: str = ""

    def validate(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("分辨率必须为正：%dx%d" % (self.width, self.height))
        if self.font_scale <= 0:
            raise ValueError("font_scale 必须 > 0")
        if self.speed <= 0:
            raise ValueError("speed 必须 > 0")
        if abs(self.offset) > 3600:
            raise ValueError("时间轴偏移超出 ±3600 秒")
        if self.max_on_screen < 0:
            raise ValueError("max_on_screen 不能为负")
        if not 0.0 <= self.bottom_reserve < 0.9:
            raise ValueError("bottom_reserve 需在 0~0.9")
        if self.line_height <= 0:
            raise ValueError("line_height 必须 > 0")
        if self.max_lanes < 0:
            raise ValueError("max_lanes 不能为负")


def fmt_time(sec: float) -> str:
    cs = max(0, int(round(sec * 100)))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return "%d:%02d:%02d.%02d" % (h, m, s, cs)


def ass_color(rgb: int) -> str:
    """B 站颜色是十进制 RGB -> ASS 是 &HBBGGRR&。"""
    return "&H%02X%02X%02X&" % (rgb & 0xFF, (rgb >> 8) & 0xFF, (rgb >> 16) & 0xFF)


def esc(text: str) -> str:
    return (text.replace("\\", "\\\\")
                .replace("{", "\\{")
                .replace("}", "\\}")
                .replace("\r", "")
                .replace("\n", "\\N"))


def text_width(text: str, size: int) -> float:
    w = 0.0
    for ch in text:
        if ch in " \t":
            w += 0.35
        elif unicodedata.east_asian_width(ch) in ("W", "F", "A", "N"):
            w += 1.0  # 全角/宽字符/东亚歧义（含 ░）按一个字宽算，宁可留宽
        else:
            w += 0.55
    return w * size


def safe_filename(name: str, limit: int = 60) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name).strip(" .")
    return (name or "danmaku")[:limit]


def empty_ass() -> str:
    """预挂/关闭弹幕用的空 ASS；与 Macast 插件里的占位文件保持一致。"""
    return (
        "[Script Info]\n"
        "; DanmuDock placeholder\n"
        "Title: DanmuDock\n"
        "ScriptType: v4.00+\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n"
        "PlayResX: 1920\n"
        "PlayResY: 1080\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
        "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        "Style: Danmaku,Microsoft YaHei,32,&H00FFFFFF,&H00FFFFFF,&H00000000,"
        "&H00000000,0,0,0,0,100,100,0,0,1,2,0,7,0,0,0,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
        "Effect, Text\n"
    )


def build_ass(items: list[Danmaku], opt: AssOptions | None = None) -> str:
    opt = opt or AssOptions()
    opt.validate()
    width, height = opt.width, opt.height
    base = max(8, round(25.0 * opt.font_scale * height / 1080.0))
    margin = max(8, int(height * 0.012))
    lane_h = max(1, int(base * opt.line_height))
    usable = height * (1.0 - opt.bottom_reserve)
    n_lanes = max(1, int((usable - 2 * margin) // lane_h))
    if opt.max_lanes:
        n_lanes = min(n_lanes, opt.max_lanes)
    gap = max(20, int(base * 1.0))
    speed = opt.speed * height / 1080.0
    alpha = "&H%02X&" % int(round((1.0 - max(0.0, min(1.0, opt.opacity))) * 255))

    raw: list[tuple[float, int, int, int, str]] = []
    for d in items:
        text = d.text.strip()
        if not text:
            continue
        if d.mode in (7, 8, 9, 10):
            continue  # 高级/代码/BAS 弹幕，不转
        if d.mode not in (1, 2, 3, 4, 5, 6):
            continue
        t = d.time - opt.start + opt.offset
        if t < 0:
            continue
        raw.append((t, d.mode, d.size, d.color, text))
    raw.sort(key=lambda x: x[0])

    cap = int(opt.max_on_screen or 0)
    active: list[float] = []          # 在屏弹幕的结束时间（cap>0 时才用）
    events: list[str] = []
    entry_ready = [-1e9] * n_lanes   # 上一条滚动弹幕尾巴离开右边缘的时间
    static_until = [-1e9] * n_lanes  # 该轨上一条固定弹幕（顶/底）结束的时间
    busy_until = [-1e9] * n_lanes    # 该轨最后一条弹幕结束的时间

    for t, mode, fsize, color, text in raw:
        if cap:
            active = [end for end in active if end > t]
            if len(active) >= cap:
                continue          # 精简模式：同屏满了直接丢，优先保留先到的
        size = max(8, round(fsize * opt.font_scale * height / 1080.0))
        wpx = text_width(text, size)

        if mode in (4, 5):  # 底部 / 顶部：底部只占下半屏，顶部只占上半屏
            dur = 5.0
            if mode == 5:
                order = range(max(1, n_lanes // 2))
            else:
                order = range(n_lanes - 1,
                              max(-1, n_lanes - 1 - max(1, n_lanes // 4)), -1)
            lane = next((i for i in order if t >= busy_until[i]), None)
            if lane is None:
                continue
            end_t = t + dur
            static_until[lane] = end_t
            busy_until[lane] = max(busy_until[lane], end_t)
            entry_ready[lane] = max(entry_ready[lane], end_t)
            x = max(0, (width - wpx) // 2)
            y = margin + lane * lane_h
            pos = "\\an7\\pos(%d,%d)" % (x, y)
            events.append("Dialogue: 0,%s,%s,Danmaku,,0,0,0,,{%s\\fs%d\\c%s\\alpha%s}%s" % (
                fmt_time(t), fmt_time(end_t), pos, size, ass_color(color), alpha, esc(text)))
            if cap:
                active.append(end_t)
            continue

        # 滚动（mode 1/2/3/6；6 是逆向，这里按普通滚动处理）
        dur = (width + wpx + 2 * margin) / speed
        lane = next((i for i in range(n_lanes)
                     if t >= entry_ready[i] and t >= static_until[i]), None)
        if lane is None:
            continue  # 轨道满了就丢，避免叠字（B 站自己的阈值未公开）
        y = margin + lane * lane_h
        end_t = t + dur
        entry_ready[lane] = t + (wpx + gap) / speed
        busy_until[lane] = max(busy_until[lane], end_t)
        events.append("Dialogue: 0,%s,%s,Danmaku,,0,0,0,,{\\an7\\move(%d,%d,%d,%d)\\fs%d\\c%s\\alpha%s}%s" % (
            fmt_time(t), fmt_time(end_t),
            width + margin, y, -wpx - margin, y,
            size, ass_color(color), alpha, esc(text)))
        if cap:
            active.append(end_t)

    header = """[Script Info]
; Generated by core.ass
Title: %s
ScriptType: v4.00+
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709
PlayResX: %d
PlayResY: %d

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Danmaku,%s,%d,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" % (opt.title.replace("\n", " "), width, height, opt.font_name, base)
    return header + "\n".join(events) + "\n"
