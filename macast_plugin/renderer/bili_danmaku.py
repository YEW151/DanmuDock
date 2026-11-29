# Copyright (c) 2021 by xfangfang. All Rights Reserved.
#
# PotPlayer renderer for DanmuDock
# 独立 renderer：不覆盖 Macast 官方的 renderer/potplayer.py，新增文件并在 Macast 里选它。
#
# Macast Metadata
# <macast.title>DanmuDock</macast.title>
# <macast.renderer>PotplayerRenderer</macast.renderer>
# <macast.platform>win32</macast.platform>
# <macast.version>0.6</macast.version>
# <macast.host_version>0.7</macast.host_version>
# <macast.author>YEW151</macast.author>
# <macast.desc>PotPlayer renderer that pre-attaches an empty ASS and hands URL/title to the danmaku helper.</macast.desc>
#
# 安装：把本文件复制为 %LOCALAPPDATA%\xfangfang\Macast\renderer\bili_danmaku.py
# （新增文件，不动官方 potplayer.py；然后在 Macast 菜单里把 Renderer 选成
#  “DanmuDock”）。助手 exe 路径可用 macast_setting.json 的
# "DanmuDockHelperPath" 覆盖，默认找 SETTING_DIR\helper\DanmuDock.exe。
#
# 状态文件（与助手共享）：SETTING_DIR\bili_state.json
#   {"url", "title", "start", "pid", "ass", "status", "ts", "player"}
# status: starting / playing / stopped / exited / deeplink / error
#
# 设计约束：只负责“感知 + 启动 + 交接”；下载/转 ASS/运行中重载都在助手侧。

import json
import logging
import os
import subprocess
import threading
import time
import traceback
from contextlib import contextmanager
from urllib.parse import urlsplit
from enum import Enum

import cherrypy

from macast import gui, Setting
from macast.renderer import Renderer
from macast.utils import SETTING_DIR

try:  # 仅 Windows 有 pywin32；缺失时降级为配置/常见路径
    import win32api
    import win32con
except ImportError:  # pragma: no cover - 非 Windows 环境
    win32api = None
    win32con = None

logger = logging.getLogger("PotPlayer")
logger.setLevel(logging.INFO)

POSITION_SIM = True  # DLNA 没有真实进度，按旧插件每秒 +1 模拟；测试可关闭
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ASS_NAME = "macast.ass"
STATE_NAME = "bili_state.json"
HELPER_REL = os.path.join("helper", "DanmuDock.exe")

# set_media_title 在这个窗口内到达就认为属于本次投屏（同一 DLNA 请求里 url
# 先到、title 紧随其后，毫秒级）；更早的一律当上一部留下的。
TITLE_FRESH_S = 2.0
TITLE_WAIT_S = 0.25   # 起播前等 title 的上限；超时就用文件名兜底

DEFAULT_POTPLAYER_PATHS = (
    r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
    r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe",
    r"C:\Program Files\Pure Codec\x64\PotPlayerMini64.exe",
)


class PluginSetting(Enum):
    DanmuDockHelperPath = 0
    PotPlayerPath = 1


def _ass_path():
    return os.path.join(SETTING_DIR, ASS_NAME)


def _state_path():
    return os.path.join(SETTING_DIR, STATE_NAME)


def _log_path():
    return os.path.join(SETTING_DIR, "potplayer_debug.log")


def debug(msg):
    try:
        if not os.path.isdir(SETTING_DIR):
            return
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
    except OSError:
        pass


def _empty_ass():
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


def _atomic_write(path, text):
    # 唯一临时名：状态可能被主线程 / 播放线程 / stop 同时写
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _kill_proc(proc, pid=None):
    """杀掉自己的播放器进程；proc 优先，失败再 taskkill 同一个 pid。"""
    if proc is not None:
        try:
            proc.kill()
            return
        except Exception:
            logger.debug("kill failed, fallback taskkill", exc_info=True)
        if pid is None:
            pid = getattr(proc, "pid", None)
    if pid is not None:
        try:
            subprocess.Popen(["taskkill", "/PID", str(pid), "/F"],
                             creationflags=CREATE_NO_WINDOW).wait(timeout=5)
        except Exception:
            logger.debug("taskkill failed", exc_info=True)


def ensure_empty_ass():
    """每次开新视频都重置为空 ASS，避免上一集的弹幕残留。"""
    try:
        if not os.path.isdir(SETTING_DIR):
            os.makedirs(SETTING_DIR, exist_ok=True)
        _atomic_write(_ass_path(), _empty_ass())
        return _ass_path()
    except OSError:
        logger.exception("cannot create placeholder ass")
        return None


@contextmanager
def win32_reg_open(key, access, hive):
    handle = win32api.RegOpenKey(hive, key, 0, access)
    try:
        yield handle
    finally:
        win32api.RegCloseKey(handle)


def _valid_exe(path):
    return bool(path) and os.path.exists(path) and os.path.isfile(path)


def get_potplayer_path():
    """注册表 -> macast 设置 -> 常见路径。找不到返回 None。"""
    if win32api is not None:
        for key in (r"Software\DAUM\PotPlayer64", r"Software\DAUM\PotPlayer"):
            try:
                with win32_reg_open(key,
                                    win32con.KEY_QUERY_VALUE,
                                    win32con.HKEY_CURRENT_USER) as h:
                    path = win32api.RegQueryValueEx(h, "ProgramPath")[0]
                if _valid_exe(path):
                    return path
            except Exception:
                pass
    path = Setting.get(PluginSetting.PotPlayerPath, None)
    if _valid_exe(path):
        return path
    for cand in DEFAULT_POTPLAYER_PATHS:
        if _valid_exe(cand):
            return cand
    return None


def url_basename(url):
    """投屏地址最后一段（``…/13.m3u8?sign=…`` → ``13.m3u8``）。"""
    try:
        path = urlsplit(str(url or "")).path
    except ValueError:
        path = ""
    return os.path.basename(path.rstrip("/"))


def player_title(url, title):
    """PotPlayer 窗口标题：真标题优先，否则用文件名，绝不用 Macast 设备名。"""
    title = (title or "").strip()
    if title and title != friendly_name():
        return title
    return url_basename(url) or ""


def parse_start(value):
    """把 DLNA 的 start 转成秒：0 / "30" / "00:10:00" / "+56"。失败返回 0。"""
    s = str(value or "0").strip()
    if s.startswith("+"):
        s = s[1:]
    try:
        if ":" in s:
            total = 0
            for part in s.split(":"):
                total = total * 60 + float(part)
            return max(0, int(total))
        return max(0, int(float(s)))
    except (TypeError, ValueError):
        return 0


def friendly_name():
    try:
        return Setting.get_friendly_name() or ""
    except Exception:
        return ""


def get_helper_path():
    path = Setting.get(PluginSetting.DanmuDockHelperPath, None)
    if _valid_exe(path):
        return path
    cand = os.path.join(SETTING_DIR, HELPER_REL)
    return cand if _valid_exe(cand) else None


class PotplayerRenderer(Renderer):
    def __init__(self):
        super(PotplayerRenderer, self).__init__()
        self.pid = None
        self.proc = None
        self.url = None
        self.title = ""
        self._title_ts = 0.0          # title 到达时间，用来判断是不是本次投屏的
        self.start_pos = 0
        self.sub_file = None
        self._position_stop = False
        self._position_thread = None
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._token = 0
        if POSITION_SIM:
            self._position_thread = threading.Thread(
                target=self._position_tick, daemon=True)
            self._position_thread.start()

    # ---- 状态文件 --------------------------------------------------
    def _state(self, status, **extra):
        data = {
            "url": self.url,
            "title": self.title,
            "title_source": ("dlna" if self.title and self.title != friendly_name()
                             else ("fallback" if self.title else "")),
            "start": self.start_pos,
            "pid": self.pid,
            "ass": self.sub_file or _ass_path(),
            "status": status,
            "ts": int(time.time()),
            "player": "potplayer",
        }
        data.update(extra)
        return data

    def _write_state(self, status, token=None, **extra):
        try:
            with self._state_lock:
                if token is not None and token != self._token:
                    return  # 已被 stop / 新投屏替代，别用旧状态覆盖
                if not os.path.isdir(SETTING_DIR):
                    os.makedirs(SETTING_DIR, exist_ok=True)
                _atomic_write(_state_path(),
                              json.dumps(self._state(status, **extra),
                                         ensure_ascii=False, indent=1) + "\n")
        except OSError:
            logger.exception("cannot write state")

    # ---- 定位 ------------------------------------------------------
    def _position_tick(self):
        while not self._position_stop:
            time.sleep(1)
            try:
                if self.pid is None or not self.url:
                    continue
                self.start_pos += 1
                sec = int(self.start_pos)
                self.set_state_position("%d:%02d:%02d" % (sec // 3600,
                                                          (sec % 3600) // 60,
                                                          sec % 60))
            except Exception:
                logger.debug("position tick failed", exc_info=True)

    # ---- 播放器 / 助手 --------------------------------------------
    def _launch_helper(self):
        helper = get_helper_path()
        if not helper:
            logger.info("helper not found, skip")
            return None
        try:
            proc = subprocess.Popen([helper, "--state", _state_path()],
                                    creationflags=CREATE_NO_WINDOW)
            debug("helper started pid=%s" % proc.pid)
            return proc
        except Exception:
            logger.exception("cannot start helper")
            return None

    def _start_player(self, url, ass, token):
        if token != self._token:
            return
        path = get_potplayer_path()
        if path is None:
            logger.error("PotPlayer not found")
            self._write_state("error", error="PotPlayer not found")
            try:
                cherrypy.engine.publish(
                    "app_notify", "Error",
                    "找不到 PotPlayer：请在 macast_setting.json 里设置 PotPlayerPath")
            except Exception:
                pass
            return
        # 没有 title 时先等一个请求周期：DLNA 里 title 比 url 晚几毫秒到，
        # 抢跑会让真标题退化成文件名/上一部片名。
        if not self.title:
            deadline = time.time() + TITLE_WAIT_S
            while not self.title and token == self._token and time.time() < deadline:
                time.sleep(0.01)
        args = [path, url, "/sub=" + ass, "/autoplay"]
        # DLNA 没有真标题时 self.title 是 Macast 设备名；窗口标题改用文件名
        display = player_title(url, self.title)
        if display:
            args.append("/title=" + display)
        debug("start_player %r" % (args,))
        proc = None
        try:
            proc = subprocess.Popen(args, creationflags=CREATE_NO_WINDOW)
            with self._lock:
                stale = token != self._token   # 启动期间已被 stop / 新投屏替代
                if not stale:
                    self.proc = proc
                    self.pid = proc.pid
            if stale:
                _kill_proc(proc)               # 只杀自己这个进程，别碰新播放器
                return
            self._write_state("playing", token=token)
            proc.wait()
        except Exception:
            logger.exception("cannot start potplayer")
            if token == self._token:
                self._write_state("error", token=token,
                                  error=traceback.format_exc(limit=2))
        finally:
            # 只有“当前登记的还是自己”才清理；旧线程退出时不能把新播放器
            # 的 pid/proc 清掉（否则下一次换集就杀不到旧窗口，出现多个窗口）。
            with self._lock:
                mine = proc is not None and self.proc is proc
                if mine:
                    self.proc = None
                    self.pid = None
            if mine and token == self._token and self.url:
                self._write_state("exited", token=token)
                try:
                    self.set_state_transport("STOPPED")
                except Exception:
                    pass
            debug("potplayer exited")

    def _kill_own_player(self):
        with self._lock:
            proc, pid = self.proc, self.pid
            self.proc = None
            self.pid = None
        _kill_proc(proc, pid)

    # ---- Renderer 接口 --------------------------------------------
    def set_media_url(self, url, start=0):
        debug("set_media_url url=%r start=%r" % (url, start))
        try:
            # Macast 的 DLNA 在同一个请求里先 url 后 title（protocol.py
            # AVTransport_SetAVTransportURI），所以刚到的 title 才可能属于这次
            # 投屏；上一部留下的旧 title 不能沿用到新窗口，否则真发 dc:title
            # 的端会顶上上一部的片名。
            fresh = self.title and (time.time() - self._title_ts) <= TITLE_FRESH_S
            title = self.title if fresh else ""
            self.set_media_stop()
            self._token += 1
            self.title = title
            self._title_ts = self._title_ts if fresh else 0.0
            token = self._token
            self.url = url
            self.start_pos = parse_start(start)
            if url is None:
                logger.error("media url is None, skip")
                return
            if isinstance(url, str) and url.startswith("bilibili://"):
                # TV 端深链，PotPlayer 打不开；只进入接收状态
                self._write_state("deeplink")
                self.set_state_transport("PLAYING")
                cherrypy.engine.publish("renderer_av_uri", url)
                return
            ass = ensure_empty_ass()
            self.sub_file = ass
            self._write_state("starting")
            threading.Thread(target=self._start_player, args=(url, ass, token),
                             daemon=True).start()
            self.set_state_transport("PLAYING")
            cherrypy.engine.publish("renderer_av_uri", url)
            self._launch_helper()
        except Exception:
            logger.exception("set_media_url failed")
            self._write_state("error", error=traceback.format_exc(limit=2))

    def set_media_title(self, title):
        try:
            self.title = title or ""
            self._title_ts = time.time()
            debug("set_media_title %r" % (self.title,))
            if self.url:
                self._write_state("playing" if self.pid else "starting")
        except Exception:
            logger.exception("set_media_title failed")

    def set_media_sub_file(self, data):
        """助手写入 ASS 后可通过此接口交接路径；运行中重载在 M5 实验后接。"""
        try:
            if isinstance(data, dict):
                self.sub_file = data.get("url") or _ass_path()
            elif data:
                self.sub_file = str(data)
            debug("set_media_sub_file %r" % (self.sub_file,))
            if self.url:
                self._write_state("playing" if self.pid else "starting")
        except Exception:
            logger.exception("set_media_sub_file failed")

    def set_media_stop(self):
        try:
            self._token += 1
            self._kill_own_player()
            self.url = None
            self.title = ""
            self.start_pos = 0
            self.sub_file = None
            self.set_state_transport("STOPPED")
            self._write_state("stopped")
            cherrypy.engine.publish("renderer_av_stop")
        except Exception:
            logger.exception("set_media_stop failed")

    def stop(self):
        super(PotplayerRenderer, self).stop()
        self._position_stop = True
        self.set_media_stop()

    def start(self):
        super(PotplayerRenderer, self).start()
