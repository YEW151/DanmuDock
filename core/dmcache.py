"""弹幕响应的本地缓存（0.6.2）：cid + 分P 粒度，24h TTL，原子替换。

设计要点：
- 键是 ``cid`` 加可选的分P序号（同一 cid 的不同分P不会互相覆盖）；
- 只缓存**成功拿到弹幕**的结果，空结果不入缓存（避免风控期把空结果固化）；
- 写盘走 ``.tmp`` + ``os.replace``，断电/被杀不会留下半个 JSON；
- 读盘任何异常（JSON 坏、schema 不符、字段缺失）都当没缓存返回 None，
  绝不让缓存文件把加载流程带崩；
- 过期缓存仍可被显式回退（``STALE_TTL``），断网重载同一片子还能出弹幕。
"""

from __future__ import annotations

import json
import logging
import os
import time

from .danmaku import Collected, Danmaku

logger = logging.getLogger("bili.core.dmcache")

SCHEMA = 2
DEFAULT_TTL = 24 * 3600          # 24 小时：这之内直接用缓存，不发请求
STALE_TTL = 30 * 24 * 3600       # 拉取失败时最多回退 30 天的缓存
DIR_NAME = "dmcache"


def cache_root(cache_dir: str) -> str:
    return os.path.join(cache_dir, DIR_NAME)


def key_for(cid: int, part: int | None = None) -> str:
    return "%s" % int(cid) if not part else "%s-p%s" % (int(cid), int(part))


def path_for(cache_dir: str, cid: int, part: int | None = None) -> str:
    return os.path.join(cache_root(cache_dir), "%s.json" % key_for(cid, part))


def _dump(collected: Collected, cid: int, part: int | None) -> dict:
    return {
        "schema": SCHEMA,
        "cid": int(cid),
        "part": int(part) if part else None,
        "saved_at": time.time(),
        "xml_count": int(collected.xml_count),
        "seg_count": int(collected.seg_count),
        "danmakus": [[d.time, d.mode, d.size, d.color, d.text, d.dmid, d.user]
                     for d in collected.danmakus],
    }


def _load(payload: dict) -> Collected | None:
    """把 JSON 还原成 Collected；任何结构问题都返回 None（当没缓存）。"""
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        return None
    rows = payload.get("danmakus")
    if not isinstance(rows, list):
        return None
    out: list[Danmaku] = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 7:
            return None
        try:
            out.append(Danmaku(time=float(row[0]), mode=int(row[1]),
                               size=int(row[2]), color=int(row[3]),
                               text=str(row[4]), dmid=str(row[5]),
                               user=str(row[6])))
        except (TypeError, ValueError):
            return None
    try:
        # xml_count / seg_count 是坏标量时（合法 JSON + "abc"）同样当没缓存，
        # 不能让 int() 的 ValueError 穿到 read() 外面。
        return Collected(out, int(payload.get("xml_count") or 0),
                         int(payload.get("seg_count") or 0))
    except (TypeError, ValueError):
        return None


def read(cache_dir: str, cid: int, part: int | None = None,
         ttl: int = DEFAULT_TTL, now: float | None = None,
         ) -> tuple[Collected, float] | None:
    """读缓存：命中返回 ``(collected, saved_at)``，过期或损坏返回 None。"""
    path = path_for(cache_dir, cid, part)
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        logger.warning("缓存不可用（%s）：%s", path, e)
        return None
    saved_at = payload.get("saved_at") if isinstance(payload, dict) else None
    if not isinstance(saved_at, (int, float)):
        return None
    now = time.time() if now is None else now
    if now - float(saved_at) > ttl:
        return None
    try:
        got = _load(payload)
    except (TypeError, ValueError) as e:   # 兜底：任何坏结构都当没缓存
        logger.warning("缓存内容异常，忽略（%s）：%s", path, e)
        return None
    if got is None:
        logger.warning("缓存结构不符，忽略：%s", path)
    return (got, float(saved_at)) if got is not None else None


def write(cache_dir: str, cid: int, part: int | None,
          collected: Collected) -> str:
    """原子写缓存（``.tmp`` + ``os.replace``），失败只记日志，不影响本次加载。"""
    path = path_for(cache_dir, cid, part)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    data = json.dumps(_dump(collected, cid, part), ensure_ascii=False)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return path


def entries(cache_dir: str, ttl: int = DEFAULT_TTL) -> list[dict]:
    """列出缓存文件（给清理界面显示大小/时间用）；不删任何东西。"""
    root = cache_root(cache_dir)
    out: list[dict] = []
    if not os.path.isdir(root):
        return out
    now = time.time()
    for name in sorted(os.listdir(root)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(root, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        out.append({"name": name, "path": path, "size": st.st_size,
                    "saved_at": st.st_mtime,
                    "fresh": (now - st.st_mtime) <= ttl})
    return out


def age_note(saved_at: float, now: float | None = None) -> str:
    """给界面用的一句话："3 小时前的缓存"。"""
    now = time.time() if now is None else now
    mins = max(0, int((now - float(saved_at)) // 60))
    if mins < 60:
        return "%d 分钟前" % mins
    hours = mins // 60
    if hours < 24:
        return "%d 小时前" % hours
    return "%d 天前" % (hours // 24)
