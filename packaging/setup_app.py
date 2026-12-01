"""DanmuDock 单文件安装器（PyInstaller 打包）。

内嵌 release/DanmuDock-<版本>-win64.zip；运行时解压到临时目录，调用其中的
install.ps1（备份旧文件、复制助手/渲染器、切 Macast Renderer、建快捷方式），
再把 uninstall.bat/uninstall.ps1 复制到 %LOCALAPPDATA%\\DanmuDock 供以后卸载。

0.7.0 P3：视觉与助手主界面同一套令牌（helper/tokens.py），窗口可缩放、
DPI 感知、说明文字随宽度折行；单窗口四态：准备开始 / 安装中 / 安装完成 / 安装失败。
安装逻辑（--dry-run、install()、备份、事件队列、按钮禁用与重试、对话框文案）不变。

构建：packaging/build-setup.ps1
自检：DanmuDock-0.7.0-setup.exe --dry-run（只解压校验，退出码 0）
"""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from helper.tokens import (ACCENT, ACCENT_DARK, BORDER, CARD, DANGER,  # noqa: E402
                           FONT_BODY, FONT_CAPTION, FONT_CODE, FONT_DISPLAY,
                           FONT_MONO, FONT_TITLE, FONT_UI, HOVER, MUTED, OK,
                           PAGE, SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SURFACE,
                           TEXT, TEXT_ALT)

VERSION = "0.7.0"
PAYLOAD = "DanmuDock-%s-win64.zip" % VERSION
CREATE_NO_WINDOW = 0x08000000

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


def main() -> int:
    if "--dry-run" in sys.argv:
        with tempfile.TemporaryDirectory(prefix="DanmuDock-setup-test-") as tmp:
            print("payload-ok:", extract_payload(tmp))
        return 0
    return gui()


if __name__ == "__main__":
    raise SystemExit(main())
