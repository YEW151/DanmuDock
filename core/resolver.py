"""任意 B 站地址/文本 → cid / 集列表。

只用标准库；网络通过 ``HttpClient``（测试注入 FakeHttp）。
接口结论来自 ``docs/research/danmaku2/bili/REPORT.md``。

用法::

    from core.resolver import resolve, ResolveError

    r = resolve("https://www.bilibili.com/video/BV1ipyUzoE3m?p=3")
    r.cid          # 43936777007
    r.episodes     # 35 个分P

    r = resolve("【分享】b23.tv/BV1ipyUzoE3m")   # 短码会过期/复用，仅示意形态
    r.kind, r.cid, r.title

命令行::

    python3 -m core.resolver "BV1GJ411x7h7"
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import asdict, dataclass, field

API = "https://api.bilibili.com"
WEB = "https://www.bilibili.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")
REFERER = "https://www.bilibili.com/"

_TRAIL = ".,;:!?)]}\uff09\uff0c\u3002\uff1b\uff1a\uff01\uff1f\u3001\u300b"
_URL_RE = re.compile(r"https?://[^\s<>\"'\uff08\uff09\uff09\u3011\]]+", re.I)
_BILI_NO_SCHEME = re.compile(
    r"(?<![\w./])((?:www\.|m\.)?bilibili\.com/[^\s<>\"'\uff08\uff09\uff09\u3011\]]+"
    r"|b23\.tv/[A-Za-z0-9]+)")
_BARE_ID = re.compile(r"(?<![0-9A-Za-z])(BV[0-9A-Za-z]{10}|av\d+)(?![0-9A-Za-z])", re.I)


class ResolveError(Exception):
    """地址无法解析。``kind``: unknown / network / live。"""

    def __init__(self, message: str, kind: str = "unknown", detail: dict | None = None):
        super().__init__(message)
        self.kind = kind
        self.detail = detail or {}


@dataclass
class Episode:
    index: int
    title: str
    cid: int
    ep_id: int | None = None
    bvid: str | None = None
    aid: int | None = None
    duration: int | None = None
    status: int | None = None       # cheese: 1 免费 / 2 付费
    section: str = ""               # 花絮等分区的标题


@dataclass
class ResolveResult:
    kind: str                       # ugc / pgc / cheese / live_error
    title: str
    cid: int | None
    episodes: list[Episode] = field(default_factory=list)
    page: int = 1
    part_title: str = ""
    bvid: str | None = None
    aid: int | None = None
    ep_id: int | None = None
    season_id: int | None = None
    media_id: int | None = None
    source_url: str | None = None
    error: str | None = None

    @property
    def multi(self) -> bool:
        return len(self.episodes) > 1

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Response:
    status: int
    headers: dict
    body: bytes


class _Redirected(Exception):
    def __init__(self, status: int, url: str):
        super().__init__("%d %s" % (status, url))
        self.status = status
        self.url = url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """把 3xx 转成异常，便于手动读 Location / 决定是否跟随。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _Redirected(code, newurl)


class HttpClient:
    """urllib 薄封装：不默认跟随重定向，自行处理 gzip，错误统一成 ResolveError。"""

    def __init__(self, timeout: int = 20):
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def request(self, method: str, url: str, follow: bool = True) -> Response:
        method = method.upper()
        for _ in range(5):
            resp = self._one(method, url)
            if not follow:
                return resp
            if resp.status in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                url = urllib.parse.urljoin(url, resp.headers["location"])
                method = "GET"
                continue
            return resp
        raise ResolveError("重定向次数过多：%s" % url, kind="network")

    def get_json(self, url: str) -> dict:
        resp = self.request("GET", url)
        if resp.status != 200:
            raise ResolveError("接口返回 HTTP %d：%s" % (resp.status, url), kind="network")
        try:
            return json.loads(resp.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            snippet = resp.body[:120].decode("utf-8", "replace")
            raise ResolveError("接口返回不是 JSON（可能被风控）：%s（%s）" % (url, e),
                               kind="network") from None

    def get_text(self, url: str) -> str:
        resp = self.request("GET", url)
        if resp.status != 200:
            raise ResolveError("请求失败 HTTP %d：%s" % (resp.status, url), kind="network")
        return resp.body.decode("utf-8", "replace")

    def _one(self, method: str, url: str) -> Response:
        req = urllib.request.Request(url, method=method, headers={
            "User-Agent": UA,
            "Referer": REFERER,
            "Accept": "*/*",
            "Accept-Encoding": "gzip, deflate",
        })
        try:
            with self._opener.open(req, timeout=self.timeout) as raw:
                headers = {k.lower(): v for k, v in raw.headers.items()}
                return Response(raw.status, headers, self._decode(raw.read(), headers))
        except _Redirected as e:
            return Response(e.status, {"location": e.url}, b"")
        except urllib.error.HTTPError as e:
            headers = {k.lower(): v for k, v in (e.headers or {}).items()}
            body = e.read() if e.fp else b""
            return Response(e.code, headers, self._decode(body, headers))
        except (urllib.error.URLError, OSError) as e:
            raise ResolveError("网络请求失败：%s（%s）" % (url, e), kind="network") from None

    @staticmethod
    def _decode(data: bytes, headers: dict) -> bytes:
        if not data:
            return data
        enc = (headers.get("content-encoding") or "").lower()
        if enc == "gzip" or data[:2] == b"\x1f\x8b":
            try:
                return gzip.decompress(data)
            except OSError:
                return data
        if enc == "deflate":
            for wbits in (15, -15):
                try:
                    return zlib.decompress(data, wbits)
                except zlib.error:
                    pass
        if data[:1] == b"x":
            try:
                return zlib.decompress(data)
            except zlib.error:
                pass
        return data


def looks_like_bili_target(text: str) -> bool:
    """粗略判断输入像不像 B 站目标（链接 / BV / av / b23 / 分享文本）。

    用于 UI 区分“粘贴链接”和“输入片名去搜索”，真正校验仍在 extract_target。
    """
    s = (text or "").strip()
    if not s:
        return False
    if _BARE_ID.search(s):
        return True
    low = s.lower()
    return ("bilibili.com" in low or "b23.tv" in low
            or "bilibili://" in low)


class Resolver:
    def __init__(self, http: HttpClient | None = None):
        self.http = http or HttpClient()
        self._depth = 0

    # ---- 入口 ----------------------------------------------------------
    def resolve(self, text: str) -> ResolveResult:
        if not text or not text.strip():
            raise ResolveError("输入为空")
        token = self.extract_target(text)
        if token[0] == "bv":
            r = self._ugc(bvid=token[1])
        elif token[0] == "av":
            r = self._ugc(aid=int(token[1][2:]))
        else:
            r = self._url(token[1])
        r.source_url = text.strip()
        return r

    # ---- 文本 → 目标 ----------------------------------------------------
    @staticmethod
    def extract_target(text: str):
        """文本 -> ``("bv"|"av"|"url", 值)``；失败抛 ``ResolveError``。"""
        s = text.strip()
        if re.fullmatch(r"BV[0-9A-Za-z]{10}", s, re.I):
            return ("bv", s)
        if re.fullmatch(r"av\d+", s, re.I):
            return ("av", s)
        urls = _URL_RE.findall(s)
        for u in urls:
            u = u.rstrip(_TRAIL)
            host = (urllib.parse.urlsplit(u).hostname or "").lower()
            if host == "b23.tv" or host == "bilibili.com" or host.endswith(".bilibili.com"):
                return ("url", u)
        if urls:
            host = (urllib.parse.urlsplit(urls[0]).hostname or "").lower()
            raise ResolveError("不支持的站点：%s（只支持 bilibili.com / b23.tv）" % host)
        m = _BILI_NO_SCHEME.search(s)
        if m:
            return ("url", "https://" + m.group(1).rstrip(_TRAIL))
        m = _BARE_ID.search(s)
        if m:
            tok = m.group(1)
            return ("bv", tok) if tok.lower().startswith("bv") else ("av", tok.lower())
        raise ResolveError("没找到 B 站链接或 BV/av 号：%s" % s[:60])

    # ---- URL 分发 ------------------------------------------------------
    def _url(self, url: str) -> ResolveResult:
        self._depth += 1
        try:
            if self._depth > 5:
                raise ResolveError("跳转嵌套过深：%s" % url)
            sp = urllib.parse.urlsplit(url)
            host = (sp.hostname or "").lower()
            if host == "b23.tv":
                return self._short(url)
            if host == "live.bilibili.com" or host.endswith(".live.bilibili.com"):
                return ResolveResult(kind="live_error", title="", cid=None, source_url=url,
                                     error="直播不支持（时间轴不固定）")
            if not (host == "bilibili.com" or host.endswith(".bilibili.com")):
                raise ResolveError("不支持的站点：%s" % (host or url))
            path = sp.path
            q = dict(urllib.parse.parse_qsl(sp.query))
            m = re.search(r"/video/(BV[0-9A-Za-z]{10}|av\d+)", path, re.I)
            if m:
                tok = m.group(1)
                page = self._page_param(q)
                if tok.lower().startswith("bv"):
                    return self._ugc(bvid=tok, page=page, source_url=url)
                return self._ugc(aid=int(tok[2:]), page=page, source_url=url)
            m = re.search(r"/bangumi/play/(ep|ss)(\d+)", path, re.I)
            if m:
                kind, num = m.group(1).lower(), int(m.group(2))
                return self._pgc(ep_id=num if kind == "ep" else None,
                                 season_id=num if kind == "ss" else None,
                                 source_url=url)
            m = re.search(r"/bangumi/media/md(\d+)", path, re.I)
            if m:
                return self._pgc(media_id=int(m.group(1)), source_url=url)
            m = re.search(r"/cheese/play/(ep|ss)(\d+)", path, re.I)
            if m:
                kind, num = m.group(1).lower(), int(m.group(2))
                return self._cheese(ep_id=num if kind == "ep" else None,
                                    season_id=num if kind == "ss" else None,
                                    source_url=url)
            raise ResolveError("暂不支持的 B 站页面：%s" % url)
        finally:
            self._depth -= 1

    @staticmethod
    def _page_param(q: dict) -> int:
        if "p" not in q:
            return 1
        try:
            p = int(q["p"])
        except ValueError:
            raise ResolveError("p 参数不是整数：%r" % q["p"]) from None
        if p < 1:
            raise ResolveError("p 参数必须 ≥ 1：%d" % p)
        return p

    # ---- b23 短链 ------------------------------------------------------
    def _short(self, url: str) -> ResolveResult:
        resp = self.http.request("HEAD", url, follow=False)
        if resp.status == 405:  # 少数短链服务不支持 HEAD
            resp = self.http.request("GET", url, follow=False)
        if 300 <= resp.status < 400 and resp.headers.get("location"):
            loc = urllib.parse.urljoin(url, resp.headers["location"])
            host = (urllib.parse.urlsplit(loc).hostname or "").lower()
            if not (host == "b23.tv" or host == "bilibili.com" or host.endswith(".bilibili.com")):
                raise ResolveError("短链跳转到了非 B 站地址：%s" % loc)
            if host == "b23.tv" and loc != url:
                return self._short(loc)
            return self._url(loc)
        if resp.status == 200:
            code = str(resp.headers.get("bili-status-code") or "")
            if "-404" in code:
                raise ResolveError("短链无效或已过期（bili-status-code: -404）")
            raise ResolveError("短链没有跳转（HTTP 200），可能已失效：%s" % url)
        raise ResolveError("短链请求失败 HTTP %d：%s" % (resp.status, url), kind="network")

    # ---- 接口封装 ------------------------------------------------------
    def _api(self, url: str, key: str) -> dict:
        payload = self.http.get_json(url)
        if payload.get("code") != 0:
            raise ResolveError("接口错误 %s：%s（%s）"
                               % (payload.get("code"), payload.get("message"), url))
        data = payload.get(key)
        if not isinstance(data, dict):
            raise ResolveError("接口返回缺少 %s：%s" % (key, url))
        return data

    # ---- UGC -----------------------------------------------------------
    def _ugc(self, bvid: str | None = None, aid: int | None = None,
             page: int = 1, source_url: str | None = None) -> ResolveResult:
        q = "bvid=%s" % urllib.parse.quote(bvid) if bvid else "aid=%d" % aid
        data = self._api("%s/x/web-interface/view?%s" % (API, q), "data")
        redirect = data.get("redirect_url") or ""
        m = re.search(r"/bangumi/play/(ep|ss)(\d+)", redirect)
        if m:
            kind, num = m.group(1).lower(), int(m.group(2))
            r = self._pgc(ep_id=num if kind == "ep" else None,
                          season_id=num if kind == "ss" else None,
                          source_url=redirect)
            r.source_url = source_url or redirect
            return r
        pages = data.get("pages") or []
        if not pages:
            raise ResolveError("接口没有返回分P信息：bvid=%s" % bvid)
        if page > len(pages):
            raise ResolveError("分P %d 超出范围（共 %d P）" % (page, len(pages)))
        cur = pages[page - 1]
        episodes = [
            Episode(index=int(p.get("page") or i + 1),
                    title=p.get("part") or "",
                    cid=p.get("cid"),
                    bvid=data.get("bvid") or bvid,
                    aid=data.get("aid") or aid,
                    duration=p.get("duration"))
            for i, p in enumerate(pages)
        ]
        return ResolveResult(kind="ugc", title=data.get("title") or "",
                             cid=cur.get("cid"), episodes=episodes, page=page,
                             part_title=cur.get("part") or "",
                             bvid=data.get("bvid") or bvid,
                             aid=data.get("aid") or aid,
                             source_url=source_url)

    # ---- PGC（番剧/影视） ----------------------------------------------
    def _pgc(self, ep_id: int | None = None, season_id: int | None = None,
             media_id: int | None = None, source_url: str | None = None) -> ResolveResult:
        if media_id is not None:
            season_id = self._md_to_season(media_id)
        if ep_id is not None:
            q = "ep_id=%d" % ep_id
        elif season_id is not None:
            q = "season_id=%d" % season_id
        else:
            raise ResolveError("PGC 需要 ep_id / season_id / media_id")
        result = self._api("%s/pgc/view/web/season?%s" % (API, q), "result")
        episodes = self._pgc_episodes(result)
        selected = None
        if ep_id is not None:
            selected = next((e for e in episodes if e.ep_id == ep_id), None)
            if selected is None:
                raise ResolveError("这一季里没有 ep%d（共 %d 集）" % (ep_id, len(episodes)))
        return ResolveResult(
            kind="pgc", title=result.get("title") or "", cid=selected.cid if selected else None,
            episodes=episodes, part_title=selected.title if selected else "",
            ep_id=ep_id, season_id=result.get("season_id") or season_id,
            media_id=result.get("media_id") or media_id, source_url=source_url)

    @staticmethod
    def _pgc_episodes(result: dict) -> list[Episode]:
        out: list[Episode] = []
        for i, e in enumerate(result.get("episodes") or []):
            out.append(Episode(index=i + 1, title=e.get("long_title") or e.get("title") or "",
                               cid=e.get("cid"), ep_id=e.get("id"), aid=e.get("aid"),
                               bvid=e.get("bvid"), status=e.get("status"),
                               duration=e.get("duration")))
        for sec in result.get("section") or []:
            sec_title = sec.get("title") or ""
            for i, e in enumerate(sec.get("episodes") or []):
                out.append(Episode(index=len(out) + 1,
                                   title=e.get("long_title") or e.get("title") or "",
                                   cid=e.get("cid"), ep_id=e.get("id"), aid=e.get("aid"),
                                   bvid=e.get("bvid"), status=e.get("status"),
                                   duration=e.get("duration"), section=sec_title))
        return out

    def _md_to_season(self, media_id: int) -> int:
        url = "%s/bangumi/media/md%d" % (WEB, media_id)
        html = self.http.get_text(url)
        m = re.search(r'"season_id"\s*:\s*(\d+)', html)
        if not m:
            raise ResolveError("media 页里没找到 season_id（可能改版/风控）：%s" % url)
        return int(m.group(1))

    # ---- 课程 cheese ---------------------------------------------------
    def _cheese(self, ep_id: int | None = None, season_id: int | None = None,
                source_url: str | None = None) -> ResolveResult:
        q = "ep_id=%d" % ep_id if ep_id is not None else "season_id=%d" % season_id
        data = self._api("%s/pugv/view/web/season?%s" % (API, q), "data")
        episodes = [
            Episode(index=int(e.get("catalogue_index") or i + 1),
                    title=e.get("title") or "", cid=e.get("cid"), ep_id=e.get("id"),
                    aid=e.get("aid"), status=e.get("status"), duration=e.get("duration"))
            for i, e in enumerate(data.get("episodes") or [])
        ]
        selected = None
        if ep_id is not None:
            selected = next((e for e in episodes if e.ep_id == ep_id), None)
            if selected is None:
                raise ResolveError("课程里没有 ep%d（共 %d 集）" % (ep_id, len(episodes)))
        return ResolveResult(
            kind="cheese", title=data.get("title") or "", cid=selected.cid if selected else None,
            episodes=episodes, part_title=selected.title if selected else "",
            ep_id=ep_id, season_id=data.get("season_id") or season_id,
            source_url=source_url)


def parse_target(text: str) -> tuple[str, str]:
    """只做文本 → 目标识别，不联网；给剪贴板/本地 HTTP 校验复用。"""
    return Resolver.extract_target(text)


def resolve(text: str, http: HttpClient | None = None) -> ResolveResult:
    return Resolver(http).resolve(text)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="B 站地址 → cid / 集列表")
    ap.add_argument("text", nargs="+", help="BV/av 号、视频链接、分享文本或 b23 短链")
    args = ap.parse_args(argv)
    try:
        r = resolve(" ".join(args.text))
    except ResolveError as e:
        print("错误：%s" % e, file=sys.stderr)
        return 1
    print(json.dumps(r.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
