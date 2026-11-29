"""PotPlayer 交互的纯逻辑：查找、启动参数、进程存活、ASS 写入。

运行中重载的三组实验属于 M5，这里只提供参数构造与文件写入；
真正的重开/热键策略等实机结论出来后再接。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

DEFAULT_POTPLAYER_PATHS = (
    r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
    r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe",
    r"C:\Program Files\Pure Codec\x64\PotPlayerMini64.exe",
)

REGISTRY_KEYS = (r"Software\DAUM\PotPlayer64", r"Software\DAUM\PotPlayer")


def _valid_exe(path: str | None) -> bool:
    return bool(path) and os.path.isfile(path)


def _registry_paths() -> list[str]:
    """从 HKCU 读 PotPlayer 的 ProgramPath；非 Windows / 无 winreg 返回空。"""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:  # pragma: no cover - 非 Windows
        return []
    out: list[str] = []
    for key in REGISTRY_KEYS:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as h:
                path, _ = winreg.QueryValueEx(h, "ProgramPath")
        except OSError:
            continue
        if isinstance(path, str) and path:
            out.append(path)
    return out


def find_potplayer(explicit: str | None = None,
                   candidates: tuple[str, ...] | list[str] | None = None,
                   registry_reader=None) -> str | None:
    """显式配置 -> 注册表 -> 常见路径；都找不到返回 None。"""
    if _valid_exe(explicit):
        return explicit
    reader = registry_reader if registry_reader is not None else _registry_paths
    try:
        for path in reader():
            if _valid_exe(path):
                return path
    except Exception:
        pass
    for path in (candidates if candidates is not None else DEFAULT_POTPLAYER_PATHS):
        if _valid_exe(path):
            return path
    return None


def format_seek(seconds: float) -> str:
    """``/seek=hh:mm:ss.mmm``；负值归零。"""
    ms = max(0, int(round(float(seconds) * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d.%03d" % (h, m, s, ms)


def launch_argv(exe: str, url: str, ass: str | None = None,
                title: str = "", start: float = 0) -> list[str]:
    """首次打开：``exe <url> /sub=<ass> /autoplay [/seek=..] [/title=..]``。"""
    if not exe:
        raise ValueError("PotPlayer 路径为空")
    if not url:
        raise ValueError("媒体 URL 为空")
    argv = [exe, url]
    if ass:
        argv.append("/sub=" + ass)
    argv.append("/autoplay")
    if start and float(start) > 0:
        argv.append("/seek=" + format_seek(start))
    if title:
        argv.append("/title=" + title)
    return argv


def process_alive(pid: int | None) -> bool:
    """只判断“这个 pid 还在不在”，不碰窗口、不发信号。"""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int,
                                             ctypes.c_ulong]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED
            if not handle:
                return False
            try:
                code = ctypes.c_ulong(0)
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                # 进程已退出但句柄没释放时 OpenProcess 仍会成功，
                # 必须再看退出码（STILL_ACTIVE=259），否则僵尸 PID 会被判活。
                return bool(ok) and code.value == 259
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def write_ass(path: str, text: str) -> str:
    """原子覆写 ASS，避免 PotPlayer 读到半个文件。"""
    from .config import atomic_write_text
    return atomic_write_text(path, text, encoding="utf-8")


def write_empty_ass(path: str) -> str:
    from .ass import empty_ass
    return write_ass(path, empty_ass())


def wait_process_exit(pid: int | None, timeout: float = 5.0) -> bool:
    """最多等 ``timeout`` 秒，返回进程是否已退出。"""
    end = time.time() + max(0.0, timeout)
    while time.time() < end:
        if not process_alive(pid):
            return True
        time.sleep(0.1)
    return not process_alive(pid)


def start_player(argv: list[str]) -> subprocess.Popen:
    """启动 PotPlayer；GUI 程序不弹控制台。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    return subprocess.Popen(argv, creationflags=flags)
