"""B 站站内搜索（免登录）：关键词 -> 候选（视频 / 番剧 / 影视）。

接口结论来自 2026-11-29 实测（`/tmp/research-bili-search/`）：
``x/web-interface/search/type`` 不带 wbi 签名也能用；需要浏览器 UA + B 站
Referer + 任意 ``buvid3`` cookie；连发会触发 HTTP 412 风控，所以这里限速 +
短重试，失败给出可读错误，不静默。

只依赖标准库；``http_get`` 可注入，便于单测离线跑 fixture。
"""

from __future__ import annotations

import html
import json
import logging
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

logger = logging.getLogger("bili.search")

API = "https://api.bilibili.com/x/web-interface/search/type"
SUGGEST = "https://s.search.bilibili.com/main/suggest"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
REFERER = "https://www.bilibili.com/"
_TAG_RE = re.compile(r"<[^>]+>")


class SearchError(Exception):
    """搜索失败，可直接展示给用户。"""


def human_count(n) -> str:
    """弹幕数的人话显示：未知/0 → “—”，≥1 万 → “1.2万”，≥1 亿 → “1.2亿”。"""
    try:
        value = int(n)
    except (TypeError, ValueError):
        return "—"
    if value <= 0:
        return "—"
    if value >= 100_000_000:
        return "%.1f亿" % (value / 100_000_000)
    if value >= 10_000:
        return "%.1f万" % (value / 10_000)
    return str(value)


def _as_count(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


@dataclass
class SearchHit:
    title: str
    kind: str                  # 番剧 / 影视 / 视频
    url: str
    extra: str = ""            # 集数、时长、UP 主等，给列表做副标题
    bvid: str = ""
    season_id: int = 0
    ep_count: int = 0
    # 搜索结果自带的弹幕数（UGC 有；番剧/影视为 0）。只显示，不下载弹幕。
    danmaku: int = 0

    def row(self) -> str:
        tail = "　·　".join(x for x in (self.kind, self.extra) if x)
        return "%s　—　%s" % (self.title, tail) if tail else self.title


def clean_title(text: str) -> str:
    """去掉 <em class="keyword"> 高亮并反转义 HTML 实体。"""
    if not text:
        return ""
    return html.unescape(_TAG_RE.sub("", str(text))).strip()


def _buvid3() -> str:
    rid = lambda: "%08X" % random.getrandbits(32)  # noqa: E731
    return "-".join([rid(), rid()[:4], rid()[:4], rid()[:4], rid() + rid()[:4]])


def _default_get(url: str, timeout: float = 15.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": REFERER,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Cookie": "buvid3=" + _buvid3(),
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as raw:
            return raw.status, raw.read()
    except urllib.error.HTTPError as e:
        return e.code, (e.read() if e.fp else b"")
    except (urllib.error.URLError, OSError) as e:
        raise SearchError("网络请求失败：%s" % e) from None


def _search_one(search_type: str, keyword: str, http_get, retries: int = 2) -> list[dict]:
    params = urllib.parse.urlencode({"search_type": search_type, "keyword": keyword})
    url = "%s?%s" % (API, params)
    last = ""
    for attempt in range(retries + 1):
        status, body = http_get(url)
        if status == 412:
            last = "被 B 站限速（HTTP 412）"
        elif status != 200:
            last = "接口返回 HTTP %d" % status
        else:
            try:
                data = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                last = "接口返回不是 JSON"
            else:
                code = data.get("code")
                if code == 0:
                    return list((data.get("data") or {}).get("result") or [])
                if code == -412:
                    last = "被 B 站限速（code -412）"
                else:
                    last = "接口返回 code=%s（%s）" % (code, data.get("message") or "")
        if attempt < retries:
            logger.info("搜索 %s 失败（%s），%.1fs 后重试", search_type, last,
                        1.0 + attempt)
            time.sleep(1.0 + attempt)
    raise SearchError("%s；换个关键词或稍后再试" % last)


def _video_hit(item: dict) -> SearchHit | None:
    bvid = str(item.get("bvid") or "")
    title = clean_title(item.get("title") or "")
    if not bvid or not title:
        return None
    bits = [str(item.get("duration") or ""), str(item.get("author") or "")]
    return SearchHit(title=title, kind="视频",
                     url="https://www.bilibili.com/video/%s" % bvid,
                     extra="　".join(x for x in bits if x),
                     bvid=bvid,
                     danmaku=_as_count(item.get("danmaku")
                                       or item.get("video_review")))


def _media_hit(item: dict, kind: str) -> SearchHit | None:
    season_id = int(item.get("season_id") or 0)
    title = clean_title(item.get("title") or "")
    if not season_id or not title:
        return None
    ep_size = int(item.get("ep_size") or 0)
    show = str(item.get("index_show") or "")
    extra = show or ("%d 集" % ep_size if ep_size else "")
    return SearchHit(title=title, kind=kind,
                     url="https://www.bilibili.com/bangumi/play/ss%d" % season_id,
                     extra=extra, season_id=season_id, ep_count=ep_size)


def search_bilibili(keyword: str, http_get=None, limit: int = 20) -> list[SearchHit]:
    """搜索视频与番剧/影视；返回去重后的候选列表（番剧排在前面）。"""
    keyword = (keyword or "").strip()
    if not keyword:
        raise SearchError("先输入片名")
    get = http_get or _default_get
    out: list[SearchHit] = []
    seen: set[str] = set()

    for search_type, kind, parse in (
            ("media_bangumi", "番剧", lambda item: _media_hit(item, "番剧")),
            ("media_ft", "影视", lambda item: _media_hit(item, "影视")),
            ("video", "视频", _video_hit)):
        try:
            items = _search_one(search_type, keyword, get)
        except SearchError as e:
            if search_type == "video":
                raise
            logger.info("搜索 %s 失败，跳过：%s", search_type, e)
            continue
        for item in items:
            hit = parse(item) if isinstance(item, dict) else None
            if hit is None or hit.url in seen:
                continue
            seen.add(hit.url)
            out.append(hit)
            if len(out) >= limit:
                break
        time.sleep(0.35)      # 连发容易触发 412
    return out


def suggest_titles(term: str, http_get=None, limit: int = 6) -> list[str]:
    """B 站搜索建议：认拼音（实测 ``qingzhiluwei`` → 青之芦苇）。

    只返回中文候选标题，带不出 season_id；用于给用户提示，不代替搜索。
    失败抛 ``SearchError``，由调用方决定是否静默。
    """
    term = (term or "").strip()
    if not term:
        return []
    get = http_get or _default_get
    params = urllib.parse.urlencode({"term": term, "main_ver": "v1"})
    status, body = get("%s?%s" % (SUGGEST, params))
    if status != 200:
        raise SearchError("搜索建议返回 HTTP %d" % status)
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SearchError("搜索建议返回不是 JSON") from None
    code = data.get("code")
    if code not in (0, None):
        raise SearchError("搜索建议返回 code=%s" % code)
    tags = ((data.get("result") or {}).get("tag") or [])
    out: list[str] = []
    seen: set[str] = set()
    for item in tags:
        if not isinstance(item, dict):
            continue
        title = clean_title(item.get("value") or item.get("name") or "")
        if not title or title in seen:
            continue
        seen.add(title)
        out.append(title)
        if len(out) >= limit:
            break
    return out


WEB_SEARCH = "https://search.bilibili.com/all?keyword=%s"


def web_search_url(keyword: str) -> str:
    """搜索框关键词 → B 站网页搜索页（综合，不限类型）；空关键词给首页。"""
    keyword = (keyword or "").strip()
    if not keyword:
        return "https://search.bilibili.com/"
    return WEB_SEARCH % urllib.parse.quote(keyword)
