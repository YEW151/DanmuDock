"""开机自启：写 HKCU\\...\\Run，免管理员；仅安装版（frozen）生效。

Run 值：``"<helper>\\DanmuDock.exe" --minimized``。登录后进程起来，
面板不弹出，只留托盘；用户点托盘/开始菜单再打开。
"""
from __future__ import annotations

import os
import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "DanmuDock"


def supported() -> bool:
    """Windows 且是打包后的 exe；开发运行时 pythonw 不写注册表。"""
    return os.name == "nt" and bool(getattr(sys, "frozen", False))


def executable() -> str:
    return os.path.abspath(sys.executable)


def command() -> str:
    return '"%s" --minimized' % executable()


def _read() -> str:
    if os.name != "nt":
        return ""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
        return str(value)
    except OSError:
        return ""


def is_enabled() -> bool:
    value = _read().strip()
    return bool(value) and os.path.normcase(value) == os.path.normcase(command())


def set_enabled(enabled: bool) -> bool:
    if not supported():
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command())
            else:
                try:
                    winreg.DeleteValue(key, VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def ensure_autostart(enabled: bool) -> bool:
    """配置为开：确保 Run 值存在且指向当前 exe；配置为关：不在启动时强删。"""
    if not enabled:
        return True
    if not supported():
        return False
    if is_enabled():
        return True
    return set_enabled(True)
