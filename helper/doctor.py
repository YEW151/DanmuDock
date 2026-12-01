"""``DanmuDock.exe --doctor``：一条命令查清环境缺哪一步（0.6.2）。

只读检查，不改配置、不启动界面、不占单实例锁；输出人话 + 修复提示。
退出码：全部 ok/warn 返回 0，只要有一项 fail 返回 1（方便脚本/用户判断）。
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass

from core import dmcache
from core.potplayer import find_potplayer, process_alive

from . import __version__

OK = "ok"
WARN = "warn"
FAIL = "fail"

RENDERER_NAME = "DanmuDock"
MACAST_SETTING = "macast_setting.json"
RENDERER_FILE = "bili_danmaku.py"


@dataclass
class Check:
    name: str
    status: str
    detail: str
    hint: str = ""

    @property
    def ok(self) -> bool:
        return self.status != FAIL


def _md5(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_json(path: str):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def check_config(config, warnings=()) -> list[Check]:
    out: list[Check] = []
    path = config.config_path
    if not os.path.isfile(path):
        out.append(Check("配置文件", WARN,
                         "还没有配置文件：%s" % path,
                         "首次启动会自动创建；也可以直接跑一次助手"))
    else:
        try:
            _read_json(path)
            out.append(Check("配置文件", OK, path))
        except (OSError, ValueError) as e:
            out.append(Check("配置文件", FAIL, "无法解析：%s" % e,
                             "删掉坏文件或改名，首次启动会用默认值重建"))
    bad = os.path.exists(path + ".bad")
    if bad:
        out.append(Check("旧配置备份", WARN, "%s.bad 存在（曾读到坏 JSON）" % path,
                         "确认新配置正常后可以忽略这个备份"))
    for w in warnings or ():
        out.append(Check("配置告警", WARN, str(w)))
    return out


def check_dirs(config) -> list[Check]:
    out: list[Check] = []
    for name, path in (("数据目录", config.setting_dir),
                       ("运行目录", config.runtime_dir),
                       ("日志目录", config.logs_dir)):
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            out.append(Check(name, FAIL, "无法创建：%s（%s）" % (path, e),
                             "换一个有写权限的目录，或检查磁盘是否满了"))
            continue
        try:
            # 借临时文件探一次写权限；临时文件由标准库自己回收
            with tempfile.NamedTemporaryFile(dir=path, prefix=".doctor-",
                                             suffix=".tmp", delete=True) as f:
                f.write(b"ok")
            out.append(Check(name, OK, path))
        except OSError as e:
            out.append(Check(name, FAIL, "不可写：%s（%s）" % (path, e),
                             "检查目录权限/杀软拦截"))
    return out


def check_macast(config) -> list[Check]:
    out: list[Check] = []
    setting = os.path.join(config.state_dir, MACAST_SETTING)
    data = None
    if not os.path.isfile(setting):
        out.append(Check("Macast 设置", FAIL, "找不到 %s" % setting,
                         "先安装并运行一次 Macast；助手要读它来定位渲染器目录"))
    else:
        try:
            data = _read_json(setting)
            out.append(Check("Macast 设置", OK, setting))
        except (OSError, ValueError) as e:
            out.append(Check("Macast 设置", FAIL, "无法解析：%s" % e,
                             "Macast 没装好或文件损坏，重装/重开 Macast"))

    if not isinstance(data, dict):
        out.append(Check("Macast 渲染器", FAIL, "读不到 Macast 设置，无法判断当前渲染器",
                         "先装好并运行一次 Macast，再回来跑 --doctor"))
    else:
        renderer = str(data.get("Macast_Renderer") or "")
        if renderer == RENDERER_NAME:
            out.append(Check("Macast 渲染器", OK, "Macast_Renderer=%s" % renderer))
        elif renderer:
            out.append(Check("Macast 渲染器", FAIL,
                             "当前是 %r，不是 %r" % (renderer, RENDERER_NAME),
                             "在 Macast 菜单里把渲染器切到 DanmuDock（见 docs/install.md）"))
        else:
            out.append(Check("Macast 渲染器", WARN, "设置里没有 Macast_Renderer 字段",
                             "打开一次 Macast 菜单确认渲染器已被选中"))

    renderer_dir = os.path.join(config.state_dir, "renderer")
    target = os.path.join(renderer_dir, RENDERER_FILE)
    if os.path.isfile(target):
        try:
            out.append(Check("渲染器文件", OK, "%s（md5 %s）"
                             % (target, _md5(target))))
        except OSError as e:
            out.append(Check("渲染器文件", WARN, "存在但读不出：%s" % e))
    else:
        out.append(Check("渲染器文件", FAIL, "缺少 %s" % target,
                         "把 DanmuDock 的 renderer/bili_danmaku.py 放进 Macast 的 renderer 目录，"
                         "或重跑安装脚本"))
    return out


def check_potplayer(config) -> list[Check]:
    explicit = (getattr(config, "potplayer_path", "") or "").strip() or None
    try:
        found = find_potplayer(explicit)
    except Exception as e:                 # 注册表读失败不该让自检崩掉
        return [Check("PotPlayer", WARN, "查找过程出错：%s" % e)]
    if found:
        return [Check("PotPlayer", OK, found)]
    return [Check("PotPlayer", FAIL, "注册表和常见路径都没找到 PotPlayer",
                  "装 PotPlayer（DAUM 版）或在 Macast 插件设置里填 PotPlayerPath")]


def check_instance(config) -> list[Check]:
    lock = config.lock_path
    if not os.path.isfile(lock):
        return [Check("助手进程", OK, "当前没有在运行（锁文件不存在）")]
    try:
        with open(lock, "r", encoding="utf-8") as f:
            pid = int((f.read() or "0").strip() or 0)
    except (OSError, ValueError):
        return [Check("助手进程", WARN, "锁文件读不出 pid：%s" % lock,
                      "关掉助手后删掉这个锁文件")]
    if process_alive(pid):
        return [Check("助手进程", OK, "正在运行（pid %d）" % pid)]
    return [Check("助手进程", WARN, "锁文件残留（pid %d 已不在）" % pid,
                  "下次启动会自动接管；一直异常就删掉锁文件")]


def check_http(config) -> list[Check]:
    out: list[Check] = []
    if not config.http_enabled:
        out.append(Check("本地 HTTP", OK, "已关闭（http_enabled=false）"))
        return out
    token = str(getattr(config, "http_token", "") or "")
    if len(token) < 16:
        out.append(Check("本地 HTTP", FAIL, "token 太短或为空（%d 字符）" % len(token),
                         "删掉配置里的 http_token，重启助手会自动生成"))
    port = int(getattr(config, "http_port", 0) or 0)
    if not port:
        out.append(Check("本地 HTTP", WARN, "端口为 0（每次随机）",
                         "油猴脚本要填固定端口，建议设成 18920"))
        return out
    url = "http://127.0.0.1:%d/api/health" % port
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            payload = json.loads(r.read().decode("utf-8", "replace") or "{}")
        out.append(Check("本地 HTTP", OK, "%s → version %s"
                         % (url, payload.get("version"))))
    except (urllib.error.URLError, OSError, ValueError) as e:
        if os.path.isfile(config.lock_path):
            out.append(Check("本地 HTTP", WARN,
                             "助手在跑但 %s 没响应（%s）" % (url, e),
                             "可能端口被占或 HTTP 启动失败，看日志"))
        else:
            out.append(Check("本地 HTTP", OK,
                             "助手没在运行（%s 未响应属正常）" % url))
    try:
        s = socket.socket()
        s.settimeout(1)
        in_use = s.connect_ex(("127.0.0.1", port)) == 0
        s.close()
        if in_use and not os.path.isfile(config.lock_path):
            out.append(Check("端口占用", WARN, "127.0.0.1:%d 被别的程序占着" % port,
                             "改 http_port 或关掉占用它的程序"))
    except OSError:
        pass
    return out


def check_cache(config) -> list[Check]:
    try:
        rows = dmcache.entries(config.runtime_dir)
    except OSError as e:
        return [Check("弹幕缓存", WARN, "读不出缓存目录：%s" % e)]
    if not rows:
        return [Check("弹幕缓存", OK, "还没有缓存（首次加载后会生成）")]
    fresh = sum(1 for r in rows if r["fresh"])
    newest = max(r["saved_at"] for r in rows)
    return [Check("弹幕缓存", OK, "%d 份（%d 份未过期），最新 %s"
                  % (len(rows), fresh, dmcache.age_note(newest)))]


def run(config, warnings=()) -> list[Check]:
    checks: list[Check] = []
    checks.extend(check_config(config, warnings))
    checks.extend(check_dirs(config))
    checks.extend(check_macast(config))
    checks.extend(check_potplayer(config))
    checks.extend(check_instance(config))
    checks.extend(check_http(config))
    checks.extend(check_cache(config))
    return checks


def format_report(checks: list[Check], version: str = "") -> str:
    head = "DanmuDock 环境自检%s" % ("（v%s）" % version if version else "")
    lines = [head, "-" * 46]
    label = {OK: "[OK]  ", WARN: "[WARN]", FAIL: "[FAIL]"}
    for c in checks:
        lines.append("%s %s  %s" % (label.get(c.status, "[????]"), c.name, c.detail))
        if c.hint:
            lines.append("        → %s" % c.hint)
    fails = sum(1 for c in checks if c.status == FAIL)
    warns = sum(1 for c in checks if c.status == WARN)
    lines.append("-" * 46)
    if fails:
        lines.append("汇总：%d 项失败、%d 项警告 —— 先按 → 的建议修，再跑一次 --doctor"
                     % (fails, warns))
    elif warns:
        lines.append("汇总：%d 项警告（不影响使用）" % warns)
    else:
        lines.append("汇总：全部正常")
    return "\n".join(lines)


def _emit(text: str, allow_gui: bool = True) -> None:
    """有控制台就打控制台；打包成 windowed exe 且允许时弹窗（stdout 为 None）。

    CI/脚本传 ``--no-gui`` 关掉弹窗：非交互会话里没人点，模态框会挂住进程。
    """
    try:
        if sys.stdout is not None:
            print(text)
    except Exception:
        pass
    if not allow_gui or os.environ.get("DANMUDOCK_DOCTOR_NO_GUI"):
        return
    if sys.stdout is not None and not getattr(sys, "frozen", False):
        return
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo("DanmuDock 环境自检", text[:6000])
        root.destroy()
    except Exception:
        pass


def main(config, warnings=(), version: str = "", report_dir: str = "",
         gui: bool = True) -> int:
    checks = run(config, warnings)
    text = format_report(checks, version or __version__)
    try:
        target_dir = report_dir or config.logs_dir
        os.makedirs(target_dir, exist_ok=True)
        path = os.path.join(target_dir, "doctor-report.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        text = text + "\n\n报告已保存：" + path
    except OSError:
        pass
    _emit(text, allow_gui=gui)
    return 0 if all(c.ok for c in checks) else 1
