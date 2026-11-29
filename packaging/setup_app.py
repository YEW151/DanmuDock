"""DanmuDock 单文件安装器（PyInstaller 打包）。

内嵌 release/DanmuDock-<版本>-win64.zip；运行时解压到临时目录，调用其中的
install.ps1（备份旧文件、复制助手/渲染器、切 Macast Renderer、建快捷方式），
再把 uninstall.bat/uninstall.ps1 复制到 %LOCALAPPDATA%\\DanmuDock 供以后卸载。

构建：packaging/build-setup.ps1
自检：DanmuDock-0.6.1-setup.exe --dry-run（只解压校验，退出码 0）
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

VERSION = "0.6.1"
PAYLOAD = "DanmuDock-%s-win64.zip" % VERSION
CREATE_NO_WINDOW = 0x08000000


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
    tmp = tempfile.mkdtemp(prefix="DanmuDock-setup-")
    try:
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
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def gui() -> int:
    import tkinter as tk
    from tkinter import messagebox, ttk

    root = tk.Tk()
    root.title("DanmuDock %s 安装" % VERSION)
    root.geometry("620x420")
    root.resizable(False, False)
    tk.Label(root, text="DanmuDock 弹幕坞 %s" % VERSION,
             font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w", padx=20, pady=(16, 2))
    tk.Label(
        root,
        text="安装到 %LOCALAPPDATA%\\xfangfang\\Macast\\helper，并把 Macast Renderer 设为 DanmuDock。\n"
             "安装前会备份旧 helper 目录和 macast_setting.json。",
        justify="left", fg="#555",
    ).pack(anchor="w", padx=20)
    tk.Label(root, text="作者 YEW151 · 未签名，SmartScreen 提示时选“更多信息 → 仍要运行”",
             fg="#888").pack(anchor="w", padx=20, pady=(6, 0))
    box = tk.Text(root, height=13, state="disabled", bg="#fafbfc", relief="solid", bd=1,
                  font=("Consolas", 9))
    box.pack(fill="both", expand=True, padx=20, pady=12)
    bar = ttk.Progressbar(root, mode="indeterminate")
    bar.pack(fill="x", padx=20)
    btn = tk.Button(root, text="开始安装", width=14)
    btn.pack(pady=10)

    events: "queue.Queue[tuple[str, str]]" = queue.Queue()

    def pump() -> None:
        while True:
            try:
                kind, text = events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                box.configure(state="normal")
                box.insert("end", text + "\n")
                box.see("end")
                box.configure(state="disabled")
            elif kind == "ok":
                bar.stop()
                btn.configure(state="normal", text="重新安装")
                messagebox.showinfo(
                    "安装完成",
                    "安装完成。\n\n1. 退出并重启 Macast\n2. Renderer 选 DanmuDock\n"
                    "3. 双击桌面 DanmuDock（或开始菜单）\n\n"
                    "卸载：%LOCALAPPDATA%\\DanmuDock\\uninstall.bat",
                    parent=root,
                )
            elif kind == "err":
                bar.stop()
                btn.configure(state="normal", text="重试")
                messagebox.showerror("安装失败", text, parent=root)
        if root.winfo_exists():
            root.after(100, pump)

    def work() -> None:
        try:
            install(lambda text: events.put(("log", text)))
            events.put(("ok", "安装完成。"))
        except Exception as exc:  # noqa: BLE001 - 展示给用户
            events.put(("err", str(exc)))

    def start() -> None:
        btn.configure(state="disabled", text="安装中…")
        bar.start(12)
        threading.Thread(target=work, daemon=True).start()

    btn.configure(command=start)
    root.after(100, pump)
    root.mainloop()
    return 0


def main() -> int:
    if "--dry-run" in sys.argv:
        tmp = tempfile.mkdtemp(prefix="DanmuDock-setup-test-")
        try:
            ps = extract_payload(tmp)
            print("payload-ok:", ps)
            return 0
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return gui()


if __name__ == "__main__":
    raise SystemExit(main())
