"""小助手配置：路径、默认值、原子读写、token。

配置文件放在本程序自己的数据目录，默认
``%LOCALAPPDATA%\\DanmuDock\\bili_helper.json``；旧版写在
Macast 目录的配置只在首次升级时迁移一次。开发/测试可用
``BILI_DANMAKU_SETTING_DIR`` 覆盖目录，或直接传 ``setting_dir``。

设计原则：

- 读配置永不崩：缺失用默认值并落盘；坏 JSON 备份成 ``.bad`` 后用默认值。
- 越界值收敛到安全范围并记录 warning，不静默吞掉。
- token 首次生成后必须持久化，否则每次重启端口鉴权都变。
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import threading
from dataclasses import asdict, dataclass, field, fields

APP_NAME = "DanmuDock"
APP_DIR_NAME = "DanmuDock"
LEGACY_APP_DIR_NAME = "BiliDanmaku4PotPlayer"
CONFIG_NAME = "bili_helper.json"
STATE_NAME = "bili_state.json"
ASS_NAME = "macast.ass"
LOG_NAME = "bili_helper.log"
LOCK_NAME = "bili_helper.lock"
SHOW_NAME = "bili_helper.show"
LAST_NAME = "last_danmaku.json"

DEFAULT_HTTP_PORT = 18920
DEFAULT_HOTKEY = "Ctrl+Alt+D"
DEFAULT_RELOAD_MODE = "drop"
RELOAD_MODES = ("drop", "off")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
SYNC_OFFSET_LIMIT = 1800.0


def _retarget_legacy_cache(new_dir: str, old_dir: str) -> None:
    """迁移后修正 cache_dir：旧配置常把绝对路径写死在旧目录。

    只处理 cache_dir 落在 old_dir 里、且相对路径不是 ``..`` 的情况；
    指向别的盘/目录的自定义缓存保持原样。
    """
    cfg_path = os.path.join(new_dir, CONFIG_NAME)
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    cache = str(data.get("cache_dir") or "").strip()
    if not cache:
        return
    try:
        rel = os.path.relpath(os.path.abspath(os.path.expanduser(cache)),
                              os.path.abspath(old_dir))
    except ValueError:
        return
    if rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return
    data["cache_dir"] = os.path.normpath(os.path.join(os.path.abspath(new_dir), rel))
    try:
        atomic_write_text(cfg_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    except OSError:
        pass


def _migrate_legacy_app_dir(new_dir: str, old_dir: str) -> None:
    """0.6 起数据目录改名为 DanmuDock；首次启动从旧目录复制一次。"""
    if os.name != "nt" or not os.path.isdir(old_dir) or os.path.isdir(new_dir):
        return
    try:
        shutil.copytree(old_dir, new_dir)
    except OSError:
        if os.path.isdir(new_dir):
            shutil.rmtree(new_dir, ignore_errors=True)
        return
    _retarget_legacy_cache(new_dir, old_dir)


def default_setting_dir() -> str:
    """本程序自己的数据目录；不再混在 Macast 的目录里。"""
    env = (os.environ.get("DANMUDOCK_SETTING_DIR")
           or os.environ.get("BILI_DANMAKU_SETTING_DIR"))
    if env:
        return os.path.abspath(os.path.expanduser(env))
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.path.join(os.path.expanduser("~"), ".local", "share")
    path = os.path.join(base, APP_DIR_NAME)
    _migrate_legacy_app_dir(path, os.path.join(base, LEGACY_APP_DIR_NAME))
    return path


def macast_setting_dir() -> str:
    """Macast 自己的设置目录（插件写 bili_state.json 的地方，位置由 Macast 决定）。"""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "xfangfang", "Macast")
    return default_setting_dir()


def legacy_config_path() -> str:
    """旧版把配置写在 Macast 目录，首次升级时迁移一次。"""
    return os.path.join(macast_setting_dir(), CONFIG_NAME)


def new_token() -> str:
    return secrets.token_urlsafe(24)


def atomic_write_text(path: str, text: str, encoding: str = "utf-8") -> str:
    """写临时文件 -> fsync -> os.replace；同一进程多线程也不撞临时名。"""
    path = os.path.abspath(path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    try:
        with open(tmp, "w", encoding=encoding, newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return path


def _as_int(value, default: int, lo: int, hi: int, label: str, warnings: list[str]) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        warnings.append("%s 不是整数（%r），用默认值 %d" % (label, value, default))
        return default
    if not lo <= n <= hi:
        warnings.append("%s 超出范围（%s），收敛到 %d" % (label, n, max(lo, min(hi, n))))
        return max(lo, min(hi, n))
    return n


def _as_float(value, default: float, lo: float, hi: float,
              label: str, warnings: list[str]) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        warnings.append("%s 不是数字（%r），用默认值 %s" % (label, value, default))
        return default
    if not lo <= n <= hi:
        warnings.append("%s 超出范围（%s），收敛到 %s" % (label, n, max(lo, min(hi, n))))
        return max(lo, min(hi, n))
    return n


def _as_offset(value, warnings: list[str]) -> list[int] | None:
    """悬浮标签的拖动偏移 [dx, dy]；None 表示自动贴右边缘。"""
    if value in (None, "", []):
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            dx, dy = int(value[0]), int(value[1])
        except (TypeError, ValueError):
            pass
        else:
            return [max(-100000, min(100000, dx)),
                    max(-100000, min(100000, dy))]
    warnings.append("fab_offset 不是 [dx, dy]（%r），改用自动贴边" % (value,))
    return None


def _as_sync_offsets(value, warnings: list[str]) -> dict[str, float]:
    """按 cid 记录的时间轴偏移（秒）；只收有限数字，键规范成十进制数字串。"""
    if not isinstance(value, dict):
        if value not in (None, "", []):
            warnings.append("sync_offsets 不是对象（%r），忽略" % (value,))
        return {}
    out: dict[str, float] = {}
    for key, raw in value.items():
        try:
            cid = str(int(str(key).strip()))
            seconds = float(raw)
        except (TypeError, ValueError):
            warnings.append("sync_offsets 跳过无效项（%r: %r）" % (key, raw))
            continue
        if seconds != seconds or seconds in (float("inf"), float("-inf")):
            warnings.append("sync_offsets 跳过非有限值（%r: %r）" % (key, raw))
            continue
        out[cid] = max(-SYNC_OFFSET_LIMIT, min(SYNC_OFFSET_LIMIT, seconds))
    if len(out) > 500:                     # 只留少量，避免配置无限膨胀
        for key in sorted(out)[:-500]:
            out.pop(key, None)
    return out


MAX_BLOCK_CIDS = 200
MAX_BLOCK_ITEMS = 500
MAX_MATCHES = 100
MAX_SERIES = 50
MAX_SERIES_EPISODES = 500
MAX_BLOCK_ITEM_LEN = 64


def _as_block_list(value, label: str, warnings: list[str]) -> list[str]:
    """屏蔽名单：去空白、去重、限长；超出上限时丢最早的。"""
    if value in (None, ""):
        return []
    if not isinstance(value, (list, tuple)):
        warnings.append("%s 不是列表（%r），忽略" % (label, value))
        return []
    out: list[str] = []
    for item in value:
        text = str(item).strip()
        if text and text not in out:
            out.append(text[:MAX_BLOCK_ITEM_LEN])
    if len(out) > MAX_BLOCK_ITEMS:
        out = out[-MAX_BLOCK_ITEMS:]
    return out


def _as_blocks(value, warnings: list[str]) -> dict[str, dict[str, list[str]]]:
    """按 cid 保存的屏蔽名单：{"914196292": {"dmids": [...], "users": [...]}}。"""
    if value in (None, "", []):
        return {}
    if not isinstance(value, dict):
        warnings.append("blocks 不是对象（%r），忽略" % (value,))
        return {}
    out: dict[str, dict[str, list[str]]] = {}
    for key, raw in value.items():
        try:
            cid = str(int(str(key).strip()))
        except (TypeError, ValueError):
            warnings.append("blocks 跳过无效 cid（%r）" % (key,))
            continue
        if not isinstance(raw, dict):
            warnings.append("blocks[%s] 不是对象，跳过" % cid)
            continue
        dmids = _as_block_list(raw.get("dmids"), "blocks[%s].dmids" % cid, warnings)
        users = _as_block_list(raw.get("users"), "blocks[%s].users" % cid, warnings)
        if dmids or users:
            out[cid] = {"dmids": dmids, "users": users}
    if len(out) > MAX_BLOCK_CIDS:
        for key in sorted(out, key=int)[:-MAX_BLOCK_CIDS]:
            out.pop(key, None)
    return out


def _as_matches(value, warnings: list[str]) -> dict[str, dict]:
    """按播放地址路径记住“上次给这个视频配过哪一集”。"""
    if value in (None, "", []):
        return {}
    if not isinstance(value, dict):
        warnings.append("matches 不是对象（%r），忽略" % (value,))
        return {}
    out: dict[str, dict] = {}
    for key, raw in value.items():
        path = str(key).strip()[:512]
        if not path or not isinstance(raw, dict):
            continue
        target = str(raw.get("target") or "")[:1024]
        try:
            cid = int(raw.get("cid") or 0)
        except (TypeError, ValueError):
            cid = 0
        if not target and not cid:
            continue
        try:
            episode = int(raw.get("episode") or 0)
        except (TypeError, ValueError):
            episode = 0
        try:
            ts = float(raw.get("ts") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        out[path] = {
            "title": str(raw.get("title") or "")[:200],
            "cid": cid,
            "target": target,
            "episode": episode,
            "ts": ts,
        }
    if len(out) > MAX_MATCHES:
        keep = sorted(out.items(), key=lambda item: item[1]["ts"],
                      reverse=True)[:MAX_MATCHES]
        out = dict(keep)
    return out


def _as_series(value, warnings: list[str]) -> dict[str, dict]:
    """按播放目录记住整部剧的集号→cid，换集也能自动匹配。"""
    if value in (None, "", []):
        return {}
    if not isinstance(value, dict):
        warnings.append("series 不是对象（%r），忽略" % (value,))
        return {}
    out: dict[str, dict] = {}
    for key, raw in value.items():
        path = str(key).strip()[:512]
        if not path or not isinstance(raw, dict):
            continue
        episodes = []
        for row in raw.get("episodes") or []:
            try:
                index, cid = int(row[0]), int(row[1])
            except (TypeError, ValueError, IndexError):
                continue
            if cid:
                episodes.append([index, cid, str(row[2] if len(row) > 2 else "")[:200]])
        if not episodes:
            continue
        try:
            ts = float(raw.get("ts") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        out[path] = {
            "title": str(raw.get("title") or "")[:200],
            "target": str(raw.get("target") or "")[:1024],
            "kind": str(raw.get("kind") or "")[:20],
            "episodes": episodes[:MAX_SERIES_EPISODES],
            "ts": ts,
        }
    if len(out) > MAX_SERIES:
        keep = sorted(out.items(), key=lambda item: item[1]["ts"],
                      reverse=True)[:MAX_SERIES]
        out = dict(keep)
    return out


def _as_text_list(value, label: str, warnings: list[str]) -> tuple[str, ...]:
    """字符串列表：去空白、去空项、限长。"""
    if value in (None, ""):
        return ()
    if isinstance(value, str):
        items = value.splitlines()
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        warnings.append("%s 不是列表（%r），忽略" % (label, value))
        return ()
    out: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in out:
            out.append(text[:120])
    return tuple(out)


def _as_bool(value, default: bool, label: str, warnings: list[str]) -> bool:
    if isinstance(value, bool):
        return value
    warnings.append("%s 不是布尔值（%r），用默认值 %s" % (label, value, default))
    return default


@dataclass
class Config:
    setting_dir: str = ""
    potplayer_path: str = ""
    width: int = 1920
    height: int = 1080
    font_name: str = "Microsoft YaHei"
    font_scale: float = 1.0
    speed: float = 230.0
    opacity: float = 0.9
    hotkey: str = DEFAULT_HOTKEY
    clipboard: bool = True
    http_enabled: bool = True
    http_port: int = DEFAULT_HTTP_PORT
    http_token: str = ""
    reload_mode: str = DEFAULT_RELOAD_MODE
    log_level: str = "INFO"
    fab_offset: list[int] | None = None
    sync_offsets: dict[str, float] = field(default_factory=dict)
    filter_keywords: list[str] = field(default_factory=list)
    filter_regex: list[str] = field(default_factory=list)
    filter_min_len: int = 0
    filter_max_len: int = 0
    filter_hide_top: bool = False
    filter_hide_bottom: bool = False
    filter_hide_scroll: bool = False
    filter_hide_color: bool = False
    filter_block_emoji: bool = False
    filter_dedupe_window: float = 0.0
    filter_merge_similar: bool = False
    filter_merge_window: float = 3.0
    max_on_screen: int = 0
    bottom_reserve: float = 0.17
    line_height: float = 1.0
    max_lanes: int = 60
    blocks: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    matches: dict[str, dict] = field(default_factory=dict)
    series: dict[str, dict] = field(default_factory=dict)
    auto_match: bool = True
    auto_search: bool = True
    cast_autostart: bool = True
    cast_popup: bool = False
    autostart: bool = False
    auto_update: bool = True       # 0.7.1 起默认开：自动下更新，装不装仍由用户点
    theme: str = "default"         # 外观配色：default / mint / peach
    state_dir: str = ""
    cache_dir: str = ""

    def __post_init__(self) -> None:
        if not self.setting_dir:
            self.setting_dir = default_setting_dir()
        self.setting_dir = os.path.abspath(os.path.expanduser(self.setting_dir))
        if not self.state_dir:
            self.state_dir = macast_setting_dir()
        self.state_dir = os.path.abspath(os.path.expanduser(self.state_dir))
        if not self.http_token:
            self.http_token = new_token()

    # ---- 路径 ----------------------------------------------------------
    @property
    def config_path(self) -> str:
        return os.path.join(self.setting_dir, CONFIG_NAME)

    @property
    def state_path(self) -> str:
        """插件写的投屏状态；位置在 Macast 目录，由插件决定。"""
        return os.path.join(self.state_dir, STATE_NAME)

    @property
    def logs_dir(self) -> str:
        return os.path.join(self.setting_dir, "logs")

    @property
    def runtime_dir(self) -> str:
        """缓存目录：默认 setting_dir/runtime，可在设置里改到别的盘/文件夹。"""
        if self.cache_dir:
            return os.path.abspath(os.path.expanduser(self.cache_dir))
        return os.path.join(self.setting_dir, "runtime")

    @property
    def local_dir(self) -> str:
        """本地播放器的 ASS/快照目录；与投屏共用文件分开，只手动清理。"""
        return os.path.join(self.runtime_dir, "local")

    @property
    def last_snapshot_path(self) -> str:
        """重启后恢复“已加载”用的原始弹幕快照（单个文件，覆盖写）。"""
        return os.path.join(self.runtime_dir, LAST_NAME)

    @property
    def ass_path(self) -> str:
        """当前投给 PotPlayer 的 ASS（本程序目录下的 runtime/current.ass）。"""
        return os.path.join(self.runtime_dir, ASS_NAME)

    @property
    def log_path(self) -> str:
        return os.path.join(self.logs_dir, LOG_NAME)

    @property
    def lock_path(self) -> str:
        return os.path.join(self.setting_dir, LOCK_NAME)

    @property
    def show_path(self) -> str:
        """第二次启动（已有实例）时写的“请弹面板”标记。"""
        return os.path.join(self.setting_dir, SHOW_NAME)

    def http_url(self, port: int | None = None) -> str:
        return "http://127.0.0.1:%d" % (self.http_port if port is None else port)

    # ---- 校验 ----------------------------------------------------------
    def normalized(self) -> tuple["Config", list[str]]:
        """返回 (收敛后的新配置, warnings)；不修改 self。"""
        warnings: list[str] = []
        out = Config(setting_dir=self.setting_dir, state_dir=self.state_dir,
                     http_token=self.http_token or new_token())
        out.potplayer_path = str(self.potplayer_path or "")[:1024]
        out.width = _as_int(self.width, 1920, 320, 7680, "width", warnings)
        out.height = _as_int(self.height, 1080, 240, 4320, "height", warnings)
        out.font_name = str(self.font_name or "Microsoft YaHei")[:64]
        out.font_scale = _as_float(self.font_scale, 1.0, 0.3, 3.0, "font_scale", warnings)
        out.speed = _as_float(self.speed, 230.0, 50.0, 600.0, "speed", warnings)
        out.opacity = _as_float(self.opacity, 0.9, 0.0, 1.0, "opacity", warnings)
        out.hotkey = str(self.hotkey or DEFAULT_HOTKEY)[:64]
        out.clipboard = _as_bool(self.clipboard, True, "clipboard", warnings)
        out.http_enabled = _as_bool(self.http_enabled, True, "http_enabled", warnings)
        out.http_port = _as_int(self.http_port, DEFAULT_HTTP_PORT, 0, 65535,
                                "http_port", warnings)
        mode = str(self.reload_mode or DEFAULT_RELOAD_MODE).lower()
        if mode not in RELOAD_MODES:
            warnings.append("reload_mode=%r 未支持（M5 只有 %s），改用 %r"
                            % (mode, "/".join(RELOAD_MODES), DEFAULT_RELOAD_MODE))
            mode = DEFAULT_RELOAD_MODE
        out.reload_mode = mode
        level = str(self.log_level or "INFO").upper()
        if level not in LOG_LEVELS:
            warnings.append("log_level=%r 不支持，改用 INFO" % (self.log_level,))
            level = "INFO"
        out.log_level = level
        out.fab_offset = _as_offset(self.fab_offset, warnings)
        out.sync_offsets = _as_sync_offsets(self.sync_offsets, warnings)
        out.filter_keywords = list(_as_text_list(self.filter_keywords,
                                                 "filter_keywords", warnings))
        out.filter_regex = list(_as_text_list(self.filter_regex,
                                              "filter_regex", warnings))
        out.filter_min_len = _as_int(self.filter_min_len, 0, 0, 200,
                                     "filter_min_len", warnings)
        out.filter_max_len = _as_int(self.filter_max_len, 0, 0, 200,
                                     "filter_max_len", warnings)
        out.filter_hide_top = _as_bool(self.filter_hide_top, False,
                                       "filter_hide_top", warnings)
        out.filter_hide_bottom = _as_bool(self.filter_hide_bottom, False,
                                          "filter_hide_bottom", warnings)
        out.filter_hide_scroll = _as_bool(self.filter_hide_scroll, False,
                                          "filter_hide_scroll", warnings)
        out.filter_hide_color = _as_bool(self.filter_hide_color, False,
                                         "filter_hide_color", warnings)
        out.filter_block_emoji = _as_bool(self.filter_block_emoji, False,
                                          "filter_block_emoji", warnings)
        out.filter_dedupe_window = _as_float(self.filter_dedupe_window, 0.0, 0.0,
                                             600.0, "filter_dedupe_window",
                                             warnings)
        out.filter_merge_similar = _as_bool(self.filter_merge_similar, False,
                                            "filter_merge_similar", warnings)
        out.filter_merge_window = _as_float(self.filter_merge_window, 3.0, 0.5,
                                            10.0, "filter_merge_window",
                                            warnings)
        out.max_on_screen = _as_int(self.max_on_screen, 0, 0, 500,
                                    "max_on_screen", warnings)
        out.bottom_reserve = _as_float(self.bottom_reserve, 0.17, 0.0, 0.45,
                                       "bottom_reserve", warnings)
        out.line_height = _as_float(self.line_height, 1.0, 0.8, 2.0,
                                    "line_height", warnings)
        out.max_lanes = _as_int(self.max_lanes, 60, 0, 200,
                                "max_lanes", warnings)
        out.blocks = _as_blocks(self.blocks, warnings)
        out.matches = _as_matches(self.matches, warnings)
        out.series = _as_series(self.series, warnings)
        out.auto_match = _as_bool(self.auto_match, True, "auto_match", warnings)
        out.auto_search = _as_bool(self.auto_search, True, "auto_search", warnings)
        out.cast_autostart = _as_bool(self.cast_autostart, True,
                                      "cast_autostart", warnings)
        out.cast_popup = _as_bool(self.cast_popup, False,
                                  "cast_popup", warnings)
        out.autostart = _as_bool(self.autostart, False, "autostart", warnings)
        theme = str(self.theme or "default").strip().lower()[:24]
        try:                          # 主题名单以 helper/tokens 为准（纯常量，无 tk）
            from helper import tokens as _tokens
            if theme not in _tokens.THEMES:
                warnings.append("theme=%r 不支持，改用 default" % (self.theme,))
                theme = "default"
        except Exception:             # noqa: BLE001 - core 单独使用时不该因导入失败报错
            theme = theme or "default"
        out.theme = theme
        out.auto_update = _as_bool(self.auto_update, True, "auto_update",
                                   warnings)
        cache = str(self.cache_dir or "").strip()
        if cache:
            cache = os.path.abspath(os.path.expanduser(cache))
        out.cache_dir = cache
        if out.filter_min_len and out.filter_max_len and out.filter_min_len > out.filter_max_len:
            warnings.append("filter_min_len 大于 filter_max_len，已交换")
            out.filter_min_len, out.filter_max_len = (out.filter_max_len,
                                                      out.filter_min_len)
        return out, warnings

    # ---- 序列化 --------------------------------------------------------
    def to_dict(self) -> dict:
        data = asdict(self)
        # 目录由运行环境决定，不写进 JSON
        data.pop("setting_dir", None)
        data.pop("state_dir", None)
        return data

    @classmethod
    def from_dict(cls, data: dict, setting_dir: str | None = None) -> "Config":
        cfg = cls(setting_dir=setting_dir or default_setting_dir(),
                  http_token=str(data.get("http_token") or ""))
        known = {f.name for f in fields(cls)} - {"setting_dir"}
        for name in known:
            if name in data:
                setattr(cfg, name, data[name])
        return cfg

    def save(self, path: str | None = None) -> str:
        cfg, _ = self.normalized()
        # normalized() 产生新对象；把收敛值同步回来，避免内存/磁盘不一致
        for f in fields(self):
            if f.name not in ("setting_dir", "state_dir"):
                setattr(self, f.name, getattr(cfg, f.name))
        target = path or self.config_path
        atomic_write_text(target, json.dumps(self.to_dict(), ensure_ascii=False,
                                             indent=2) + "\n")
        if os.name != "nt":
            try:
                os.chmod(target, 0o600)  # 配置里有 token
            except OSError:
                pass
        return target


def _migrate_legacy(target: str, setting_dir: str) -> tuple[Config, list[str]] | None:
    """旧版配置在 Macast 目录；新目录首次启动时搬过来（旧文件保留不动）。"""
    legacy = legacy_config_path()
    if os.path.abspath(legacy) == os.path.abspath(target):
        return None
    try:
        with open(legacy, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    cfg = Config.from_dict(data, setting_dir=setting_dir)
    cfg, more = cfg.normalized()
    try:
        cfg.save(target)
    except OSError as e:
        return None
    return cfg, more


def load_config(path: str | None = None,
                setting_dir: str | None = None) -> tuple[Config, list[str]]:
    """读配置；缺失/损坏返回默认值并落盘。返回 (config, warnings)。"""
    if setting_dir is None and path:
        setting_dir = os.path.dirname(os.path.abspath(path))
    setting_dir = setting_dir or default_setting_dir()
    target = path or os.path.join(setting_dir, CONFIG_NAME)
    warnings: list[str] = []

    if not os.path.exists(target):
        migrated = _migrate_legacy(target, setting_dir)
        if migrated is not None:
            cfg, more = migrated
            warnings.append("已从旧目录迁移配置到新目录：%s" % target)
            warnings.extend(more)
            return cfg, warnings
        cfg, more = Config(setting_dir=setting_dir).normalized()
        warnings.append("配置文件不存在，已用默认值创建：%s" % target)
        warnings.extend(more)
        try:
            cfg.save(target)
        except OSError as e:
            warnings.append("默认配置写入失败：%s" % e)
        return cfg, warnings

    try:
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("配置根节点不是对象")
    except (OSError, ValueError, json.JSONDecodeError) as e:
        backup = "%s.bad" % target
        try:
            os.replace(target, backup)
        except OSError:
            backup = "(备份失败)"
        cfg, more = Config(setting_dir=setting_dir).normalized()
        warnings.append("配置损坏（%s），已备份到 %s 并使用默认值" % (e, backup))
        warnings.extend(more)
        try:
            cfg.save(target)
        except OSError as e2:
            warnings.append("默认配置写入失败：%s" % e2)
        return cfg, warnings

    cfg = Config.from_dict(data, setting_dir=setting_dir)
    known = {f.name for f in fields(Config)} - {"setting_dir", "state_dir"}
    unknown = sorted(set(data) - known)
    if unknown:
        warnings.append("忽略未知配置项：%s" % ", ".join(unknown))
    cfg, more = cfg.normalized()
    warnings.extend(more)
    if not data.get("http_token"):
        warnings.append("缺少 http_token，已生成新 token")
    current = {k: data.get(k) for k in cfg.to_dict()}
    if unknown or cfg.to_dict() != current:
        try:
            cfg.save(target)  # 补 token / 收敛越界值 / 去掉未知项
        except OSError as e:
            warnings.append("配置回写失败：%s" % e)
    return cfg, warnings

