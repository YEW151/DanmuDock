"""界面文案的纯函数；不 import tkinter，便于在 WSL/Linux 侧单测。

主窗口在“没有正在播放的目标”时走 idle 分支。以前这里会直接把
``bili_state.json`` 里最后一次投屏的 URL 和原始状态码（如 ``exited``）
画出来：旧链接带签名 token、看起来像还没结束，用户会以为窗口出问题。
这里统一成三行干净文案：等待投屏 / 不显示签名 URL / 中文状态。
"""

from __future__ import annotations


def idle_texts(state) -> tuple[str, str, str, str]:
    """返回 idle 状态下的 (媒体名, URL 行, 状态行, 连接标签)。

    - 有状态但已不在播放（exited/stopped/error 等）：不显示 URL，
      只留一句“上次投屏已结束”，连接标签用“未连接”。
    - 没有任何状态：保持“等待投屏”。
    """
    if state is not None and not getattr(state, "is_playing", False):
        return "（等待投屏）", "", "上次投屏已结束", "未连接"
    return "（等待投屏）", "（没有投屏状态）", "", "未连接"
