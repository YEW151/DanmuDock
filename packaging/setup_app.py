"""DanmuDock 单文件安装器（PyInstaller 打包）。

内嵌 release/DanmuDock-<版本>-win64.zip；运行时解压到临时目录，调用其中的
install.ps1（备份旧文件、复制助手/渲染器、切 Macast Renderer、建快捷方式），
再把 uninstall.bat/uninstall.ps1 复制到 %LOCALAPPDATA%\\DanmuDock 供以后卸载。

0.7.0 P3（0.7.1 增加静默安装）：视觉与助手主界面同一套令牌（helper/tokens.py），窗口可缩放、
DPI 感知、说明文字随宽度折行；单窗口四态：准备开始 / 安装中 / 安装完成 / 安装失败。
安装逻辑（--dry-run、install()、备份、事件队列、按钮禁用与重试、对话框文案）不变。

构建：packaging/build-setup.ps1
自检：DanmuDock-<版本>-setup.exe --dry-run（只解压校验，退出码 0）
自动更新：DanmuDock-<版本>-setup.exe --silent --wait-pid <pid> --relaunch --log <path>
"""

from __future__ import annotations

import argparse
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from helper import __version__ as VERSION  # noqa: E402 - 单一来源，别再手写
from helper.tokens import (ACCENT, ACCENT_DARK, BORDER, CARD, DANGER,  # noqa: E402
                           FONT_BODY, FONT_CAPTION, FONT_CODE, FONT_DISPLAY,
                           FONT_MONO, FONT_TITLE, FONT_UI, HOVER, MUTED, OK,
                           PAGE, SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SURFACE,
                           TEXT, TEXT_ALT)

PAYLOAD = "DanmuDock-%s-win64.zip" % VERSION
CREATE_NO_WINDOW = 0x08000000
DEFAULT_LOG_NAME = "DanmuDock-update.log"
WAIT_PID_LIMIT = 30.0        # 等旧进程退出的最长时间（秒）
WAIT_PID_STEP = 0.25
RELAUNCH_SUBDIR = os.path.join("xfangfang", "Macast", "helper")
RELAUNCH_NAME = "DanmuDock.exe"

_DPI_READY = False


def enable_dpi_awareness() -> None:
    """进程级 DPI 感知：必须在创建 tk.Tk() 之前调用，失败就静默忽略。"""
    global _DPI_READY
    if _DPI_READY:
        return
    _DPI_READY = True
    try:
        import ctypes
    except Exception:  # noqa: BLE001 - 非 Windows / 精简环境
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:  # noqa: BLE001 - 老系统没有 shcore
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001 - 都失败就当没这回事
        pass


def _resource(name: str) -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(base, name)
    if not os.path.exists(path):
        raise FileNotFoundError("安装包缺少 %s" % name)
    return path


def extract_payload(dest: str) -> str:
    with zipfile.ZipFile(_resource(PAYLOAD)) as zf:
        zf.extractall(dest)
    script = os.path.join(dest, "install.ps1")
    if not os.path.exists(script):
        raise FileNotFoundError("安装包缺少 install.ps1")
    return script


def install(log) -> None:
    # 临时目录由标准库 TemporaryDirectory 负责创建与回收，只装本次解压出来的内容。
    with tempfile.TemporaryDirectory(prefix="DanmuDock-setup-") as tmp:
        ps = extract_payload(tmp)
        log("正在安装（备份旧文件、复制助手/渲染器、设置 Renderer）…")
        cmd = [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; & '%s' -PackageRoot '%s'" % (ps, tmp),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", creationflags=CREATE_NO_WINDOW)
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if out:
            log(out)
        if proc.returncode != 0:
            raise RuntimeError("安装脚本失败（退出码 %d）" % proc.returncode)
        dest = os.path.join(os.environ.get("LOCALAPPDATA", ""), "DanmuDock")
        os.makedirs(dest, exist_ok=True)
        for name in ("uninstall.bat", "uninstall.ps1"):
            shutil.copy2(os.path.join(tmp, name), dest)


def gui() -> int:
    import tkinter as tk
    from tkinter import messagebox, ttk

    enable_dpi_awareness()
    root = tk.Tk()
    root.title("DanmuDock %s 安装" % VERSION)
    root.configure(bg=PAGE)
    root.minsize(560, 430)

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("Setup.Horizontal.TProgressbar", troughcolor=SURFACE,
                    background=ACCENT, bordercolor=BORDER, lightcolor=ACCENT,
                    darkcolor=ACCENT_DARK)

    body = tk.Frame(root, bg=PAGE)
    body.pack(fill="both", expand=True, padx=SPACE_XL, pady=SPACE_L)

    tk.Label(body, text="DanmuDock 弹幕坞 %s" % VERSION, bg=PAGE, fg=TEXT,
             anchor="w", justify="left",
             font=(FONT_UI, FONT_DISPLAY, "bold")).pack(fill="x")
    desc = tk.Label(
        body,
        text="安装到 %LOCALAPPDATA%\\xfangfang\\Macast\\helper，并把 Macast Renderer 设为 DanmuDock。\n"
             "安装前会备份旧 helper 目录和 macast_setting.json。",
        bg=PAGE, fg=TEXT_ALT, anchor="w", justify="left",
        font=(FONT_UI, FONT_BODY))
    desc.pack(fill="x", pady=(SPACE_S, 0))
    author = tk.Label(body, text="作者 YEW151 · 未签名，SmartScreen 提示时选“更多信息 → 仍要运行”",
                      bg=PAGE, fg=MUTED, anchor="w", justify="left",
                      font=(FONT_UI, FONT_CAPTION))
    author.pack(fill="x", pady=(SPACE_S, 0))

    card = tk.Frame(body, bg=CARD, highlightthickness=1,
                    highlightbackground=BORDER)
    card.pack(fill="both", expand=True, pady=(SPACE_M, 0))
    inner = tk.Frame(card, bg=CARD)
    inner.pack(fill="both", expand=True, padx=SPACE_L, pady=SPACE_M)

    status = tk.Label(inner, text="准备开始", bg=CARD, fg=TEXT, anchor="w",
                      justify="left", font=(FONT_UI, FONT_TITLE, "bold"))
    status.pack(fill="x")

    box = tk.Text(inner, height=4, state="disabled", wrap="word", bg=SURFACE,
                  fg=TEXT, bd=0, relief="flat", padx=SPACE_S, pady=SPACE_S,
                  font=(FONT_CODE, FONT_MONO), highlightthickness=1,
                  highlightbackground=BORDER)
    box.pack(fill="both", expand=True, pady=(SPACE_S, SPACE_S))

    bar = ttk.Progressbar(inner, mode="indeterminate",
                          style="Setup.Horizontal.TProgressbar")
    bar.pack(fill="x")

    foot = tk.Frame(body, bg=PAGE)
    foot.pack(fill="x", pady=(SPACE_M, 0))

    def make_button(text, command, primary=False):
        return tk.Button(
            foot, text=text, command=command, bd=0, relief="flat",
            bg=ACCENT if primary else CARD,
            fg="white" if primary else TEXT,
            activebackground=ACCENT_DARK if primary else HOVER,
            activeforeground="white" if primary else TEXT,
            highlightthickness=0 if primary else 1,
            highlightbackground=BORDER, padx=SPACE_L, pady=SPACE_S,
            cursor="hand2",
            font=(FONT_UI, FONT_BODY, "bold" if primary else "normal"))

    ghost = make_button("退出", root.destroy)
    ghost.pack(side="right")
    main_btn = make_button("开始安装", None, primary=True)
    main_btn.pack(side="right", padx=(0, SPACE_S))

    events = queue.Queue()

    def log_line(text):
        box.configure(state="normal")
        box.insert("end", text + "\n")
        box.see("end")
        box.configure(state="disabled")

    def set_primary(text, command, enabled=True):
        main_btn.configure(
            text=text, command=command,
            state="normal" if enabled else "disabled",
            bg=ACCENT if enabled else SURFACE,
            activebackground=ACCENT_DARK if enabled else SURFACE,
            cursor="hand2" if enabled else "arrow")

    def show_welcome():
        status.configure(text="准备开始", fg=TEXT)
        set_primary("开始安装", start)
        ghost.configure(text="退出", command=root.destroy)

    def show_busy():
        status.configure(text="正在安装…", fg=ACCENT)
        set_primary("安装中…", None, enabled=False)
        ghost.configure(text="关闭", command=root.destroy)

    def show_done():
        status.configure(text="安装完成", fg=OK)
        set_primary("重新安装", start)
        ghost.configure(text="关闭", command=root.destroy)

    def show_failed():
        status.configure(text="安装失败", fg=DANGER)
        set_primary("重试", start)
        ghost.configure(text="关闭", command=root.destroy)

    def pump():
        while True:
            try:
                kind, text = events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                log_line(text)
            elif kind == "ok":
                bar.stop()
                show_done()
                messagebox.showinfo(
                    "安装完成",
                    "安装完成。\n\n1. 退出并重启 Macast\n2. Renderer 选 DanmuDock\n"
                    "3. 双击桌面 DanmuDock（或开始菜单）\n\n"
                    "卸载：%LOCALAPPDATA%\\DanmuDock\\uninstall.bat",
                    parent=root,
                )
            elif kind == "err":
                bar.stop()
                show_failed()
                messagebox.showerror("安装失败", text, parent=root)
        if root.winfo_exists():
            root.after(100, pump)

    def work():
        try:
            install(lambda text: events.put(("log", text)))
            events.put(("ok", "安装完成。"))
        except Exception as exc:  # noqa: BLE001 - 原因直接展示给用户
            events.put(("err", str(exc)))

    def start():
        show_busy()
        bar.start(12)
        threading.Thread(target=work, daemon=True).start()

    def on_resize(event=None):
        if event is not None and event.widget is not root:
            return
        width = max(320, root.winfo_width() - 2 * SPACE_XL - 2 * SPACE_L)
        for widget in (desc, author, status):
            widget.configure(wraplength=width)

    show_welcome()
    # 先按基准宽度排一遍（wraplength 才会生效），再按内容需求定初始尺寸。
    root.geometry("620x460")
    root.update_idletasks()
    on_resize()
    root.update_idletasks()
    width = max(560, min(root.winfo_reqwidth(), 760))
    height = max(430, min(root.winfo_reqheight(), 560))
    root.bind("<Configure>", on_resize)
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry("%dx%d+%d+%d" % (width, height,
                                   max(0, (screen_w - width) // 2),
                                   max(0, (screen_h - height) // 3)))
    root.after(100, pump)
    root.mainloop()
    return 0


# ---- 静默安装（供小助手自动更新调用） -----------------------------------


def default_log_path() -> str:
    """没给 --log 时写系统临时目录：安装器可能被小助手从任何目录拉起。"""
    return os.path.join(tempfile.gettempdir(), DEFAULT_LOG_NAME)


def make_file_log(path: str):
    """返回 ``log(text)``：同时写日志文件与 stdout。

    打包成无控制台程序时 stdout 不存在，打印失败不影响安装。
    """

    def log(text: str) -> None:
        line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text)
        try:
            print(text)
        except Exception:  # noqa: BLE001 - 无控制台时 sys.stdout 为 None
            pass
        try:
            folder = os.path.dirname(os.path.abspath(path))
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass        # 日志写不进去也要把安装做完
    return log


def pid_alive(pid) -> bool:
    """判断进程是否还活着（不依赖 psutil）。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
        except Exception:  # noqa: BLE001 - 极端精简环境
            return False
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x00100000, False, pid)   # SYNCHRONIZE
        if not handle:
            return False
        try:
            # WAIT_TIMEOUT(0x102) = 还活着；WAIT_OBJECT_0(0) = 已退出
            return kernel32.WaitForSingleObject(handle, 0) == 0x00000102
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def wait_pid(pid, limit: float = WAIT_PID_LIMIT,
             step: float = WAIT_PID_STEP) -> bool:
    """等旧进程退出；超时返回 False，不无限等（否则永远装不上）。"""
    deadline = time.monotonic() + max(0.0, float(limit))
    while pid_alive(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(step)
    return True


def relaunch_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, RELAUNCH_SUBDIR, RELAUNCH_NAME)


def relaunch(log) -> bool:
    """装完把助手拉起来；找不到 exe 只记日志，不算安装失败。"""
    exe = relaunch_path()
    if not os.path.exists(exe):
        log("没有找到 %s，跳过重启" % exe)
        return False
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW
        subprocess.Popen([exe, "--show"], **kwargs)
    except OSError as e:
        log("重启助手失败：%s" % e)
        return False
    log("已重新启动助手")
    return True


def silent_install(args) -> int:
    """``--silent`` 主流程：不建窗口，日志写文件，返回进程退出码。"""
    log_path = args.log or default_log_path()
    log = make_file_log(log_path)
    log("DanmuDock %s 静默安装开始（日志：%s）" % (VERSION, log_path))
    if args.wait_pid:
        log("等待旧进程 %s 退出…" % args.wait_pid)
        if not wait_pid(args.wait_pid):
            log("等待旧进程退出超时（%g 秒），安装中止" % WAIT_PID_LIMIT)
            return 1
        log("旧进程已退出")
    try:
        install(log)
    except Exception as exc:  # noqa: BLE001 - 失败原因写进日志给用户看
        log("安装失败：%s" % exc)
        return 1
    log("安装完成")
    if args.relaunch:
        relaunch(log)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="DanmuDock 安装器")
    ap.add_argument("--dry-run", action="store_true",
                    help="只解压校验内嵌安装包，不安装")
    ap.add_argument("--silent", action="store_true",
                    help="静默安装：不显示窗口，日志写文件")
    ap.add_argument("--log", default="", help="静默安装的日志路径")
    ap.add_argument("--wait-pid", type=int, default=0, metavar="PID",
                    help="安装前等待该进程退出（最多 %g 秒）" % WAIT_PID_LIMIT)
    ap.add_argument("--relaunch", action="store_true",
                    help="安装完成后重新启动小助手")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.dry_run:      # --silent --dry-run 也走这里：只解压校验
        with tempfile.TemporaryDirectory(prefix="DanmuDock-setup-test-") as tmp:
            print("payload-ok:", extract_payload(tmp))
        return 0
    if args.silent:
        return silent_install(args)
    return gui()


if __name__ == "__main__":
    raise SystemExit(main())
